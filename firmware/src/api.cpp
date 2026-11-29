#include "api.h"

#include <ArduinoJson.h>
#include <HTTPClient.h>
#include <WiFiClientSecure.h>
#include <mbedtls/md.h>
#include <mbedtls/sha256.h>

#include "config.h"
#include "timesync.h"

namespace {

// One client for the whole wake: the frame and the heartbeat share the TLS
// session, which is the dominant energy cost (PLAN.md §9).
WiFiClientSecure tls;

void configure_tls() {
#if PERRON_TLS_INSECURE
  tls.setInsecure();  // dev builds only
#else
  tls.setCACert(PERRON_ROOT_CA);
#endif
  tls.setTimeout(8000);
}

String to_hex(const uint8_t *buf, size_t len) {
  static const char digits[] = "0123456789abcdef";
  String out;
  out.reserve(len * 2);
  for (size_t i = 0; i < len; i++) {
    out += digits[buf[i] >> 4];
    out += digits[buf[i] & 0x0F];
  }
  return out;
}

String sha256_hex(const uint8_t *data, size_t len) {
  uint8_t out[32];
  mbedtls_sha256(data, len, out, 0);
  return to_hex(out, 32);
}

// key = sha256("perron-device-key|" + token)   (same derivation as the server)
String hmac_hex(const String &token, const String &message) {
  String salted = "perron-device-key|" + token;
  uint8_t key[32];
  mbedtls_sha256(reinterpret_cast<const uint8_t *>(salted.c_str()), salted.length(), key, 0);
  uint8_t out[32];
  const mbedtls_md_info_t *info = mbedtls_md_info_from_type(MBEDTLS_MD_SHA256);
  if (info == nullptr) return String();
  mbedtls_md_hmac(info, key, sizeof(key),
                  reinterpret_cast<const uint8_t *>(message.c_str()), message.length(), out);
  return to_hex(out, 32);
}

String random_nonce() {
  uint8_t buf[12];
  for (size_t i = 0; i < sizeof(buf); i += 4) {
    uint32_t r = esp_random();
    memcpy(buf + i, &r, 4);
  }
  return to_hex(buf, sizeof(buf));
}

// Adds X-Perron-Time / -Nonce / -Signature over method, path, query, timestamp,
// nonce and the SHA-256 of the body. See app/device_auth.py for the server half.
void add_signature(HTTPClient &http, const char *method, const String &path,
                   const String &query, const String &body, const String &token) {
  if (token.length() == 0) return;
  timesync::ensure();
  String stamp = String(static_cast<long>(time(nullptr)));
  String nonce = random_nonce();
  String digest = sha256_hex(reinterpret_cast<const uint8_t *>(body.c_str()), body.length());
  String canonical = String(method) + "\n" + path + "\n" + query + "\n" + stamp + "\n" +
                     nonce + "\n" + digest;
  http.addHeader("X-Perron-Time", stamp);
  http.addHeader("X-Perron-Nonce", nonce);
  http.addHeader("X-Perron-Signature", hmac_hex(token, canonical));
}

// ESP32's HTTPClient stores **only** the headers it was told about: the parser
// keeps Location, Set-Cookie and Transfer-Encoding for itself and drops the rest
// unless they were registered with collectHeaders(). Without this call
// http.header("ETag") is always "" — so the board re-downloaded all 26 928 bytes
// and repainted on every single wake, and X-Next-Wake silently fell back to the
// 120 s default. That is the whole battery story (PLAN.md §9) lost to one missing
// registration; found 2026-11-24 by watching "sleep=120s" on a 60 s page.
const char *kResponseHeaders[] = {
    "ETag",        "X-Next-Wake", "X-Frame-Kind",
    "X-Frame-Bytes", "X-Frame-Etag", "X-Server-Time", "X-Frame-Page",
};

void collect_response_headers(HTTPClient &http) {
  http.collectHeaders(kResponseHeaders,
                      sizeof(kResponseHeaders) / sizeof(kResponseHeaders[0]));
}

int header_int(HTTPClient &http, const char *name, int fallback) {
  String value = http.header(name);
  if (value.length() == 0) return fallback;
  int parsed = value.toInt();
  return parsed > 0 ? parsed : fallback;
}

}  // namespace

void Api::begin(const String &server, const String &token) {
  server_ = server;
  token_ = token;
  configure_tls();
}

String Api::url(const String &path) const {
  String base = server_;
  while (base.endsWith("/")) base.remove(base.length() - 1);
  return base + path;
}

bool Api::prepare(bool with_auth) {
  if (WiFi.status() != WL_CONNECTED) {
    error_ = "wifi down";
    return false;
  }
  return true;
}

FrameResult Api::fetchFrame(uint8_t *buf, size_t cap, const String &etag,
                            const String &page, uint16_t skip) {
  FrameResult result;
  if (!prepare(true)) return result;

  HTTPClient http;
  http.setReuse(true);  // keep the TLS session for the heartbeat that follows
  http.setTimeout(15000);
  String path = "/api/v1/device/frame";
  // `skip` = how many times MENU/EXIT was pressed since pairing; the server adds
  // it to the rotation index. Sent every wake so it survives a server restart.
  String query = page.length() ? "page=" + page : "";
  if (skip > 0) {
    query += (query.length() ? "&" : "");
    query += "skip=" + String(skip);
  }
  String target = url(path) + (query.length() ? "?" + query : "");

  if (!http.begin(tls, target)) {
    error_ = "begin failed";
    return result;
  }
  collect_response_headers(http);
  add_signature(http, "GET", path, query, "", token_);
  http.addHeader("Authorization", "Bearer " + token_);
  http.addHeader("Accept", "application/octet-stream");
  if (etag.length()) http.addHeader("If-None-Match", etag);

  int status = http.GET();
  result.status = status;
  if (status == 304) {
    result.next_wake_s = header_int(http, "X-Next-Wake", SLEEP_FALLBACK_S);
    result.etag = http.header("ETag");
    http.end();
    return result;
  }
  if (status == 401 || status == 410) {
    result.unauthorized = true;
    error_ = "token rejected";
    http.end();
    return result;
  }
  if (status != 200) {
    error_ = "frame HTTP " + String(status);
    http.end();
    return result;
  }

  int length = http.getSize();
  if (length != EPD_BYTES) {
    // a wrong-sized frame would paint garbage; refuse rather than blit
    error_ = "frame size " + String(length);
    http.end();
    return result;
  }

  WiFiClient *stream = http.getStreamPtr();
  size_t read = 0;
  uint32_t deadline = millis() + 15000;
  while (read < static_cast<size_t>(length) && millis() < deadline) {
    if (stream->available()) {
      int n = stream->read(buf + read, static_cast<int>(cap) - static_cast<int>(read));
      if (n > 0) read += static_cast<size_t>(n);
    } else {
      delay(2);
    }
  }
  result.bytes = read;
  result.next_wake_s = header_int(http, "X-Next-Wake", SLEEP_FALLBACK_S);
  result.full_refresh = http.header("X-Frame-Kind") == "full";
  result.page = http.header("X-Frame-Page");
  result.etag = http.header("ETag");
  http.end();
  if (read != static_cast<size_t>(EPD_BYTES)) {
    result.status = -1;
    error_ = "short read " + String(read);
  }
  return result;
}

bool Api::heartbeat(int battery_mv, int rssi, const String &wake_reason,
                    const String &frame_etag, int config_version,
                    HeartbeatOut &out) {
  if (WiFi.status() != WL_CONNECTED) return false;

  JsonDocument doc;
  if (battery_mv > 0) doc["battery_mv"] = battery_mv;
  if (rssi < 0) doc["rssi"] = rssi;
  doc["fw_version"] = PERRON_FW_VERSION;
  doc["wake_reason"] = wake_reason;
  if (frame_etag.length()) doc["frame_etag"] = frame_etag;
  doc["config_version"] = config_version;
  doc["uptime_s"] = static_cast<int>(millis() / 1000);
  String body;
  serializeJson(doc, body);

  HTTPClient http;
  http.setReuse(true);
  http.setTimeout(8000);
  const char *path = "/api/v1/device/heartbeat";
  if (!http.begin(tls, url(path))) return false;
  collect_response_headers(http);
  add_signature(http, "POST", path, "", body, token_);
  http.addHeader("Authorization", "Bearer " + token_);
  http.addHeader("Content-Type", "application/json");
  int status = http.POST(body);
  if (status != 200) {
    error_ = "heartbeat HTTP " + String(status);
    http.end();
    return false;
  }

  JsonDocument response;
  DeserializationError err = deserializeJson(response, http.getString());
  http.end();
  if (err) {
    error_ = "heartbeat json";
    return false;
  }
  out.ok = true;
  out.config_version = response["config_version"] | 0;
  out.config_changed = response["config_changed"] | false;
  out.next_wake_s = response["next_wake_s"] | SLEEP_FALLBACK_S;
  out.pages = response["pages"] | 1;
  out.locale = String(response["locale"] | "de");
  out.epd_partial = response["epd_partial"] | false;
  return true;
}

EnrollOut Api::enroll(const String &hardware_id, const String &fw, const String &label) {
  EnrollOut out;
  if (WiFi.status() != WL_CONNECTED) {
    out.error = "wifi down";
    return out;
  }
  JsonDocument doc;
  doc["hardware_id"] = hardware_id;
  doc["chip_model"] = "esp32-s3";
  doc["fw_version"] = fw;
  if (label.length() > 0) doc["label"] = label;  // becomes the first device label
  String body;
  serializeJson(doc, body);

  HTTPClient http;
  http.setTimeout(10000);
  if (!http.begin(tls, url("/api/v1/device/enroll"))) {
    out.error = "begin failed";
    return out;
  }
  http.addHeader("Content-Type", "application/json");
  int status = http.POST(body);
  String payload = http.getString();
  http.end();

  if (status == 409) {
    out.error = "already paired";
    return out;
  }
  if (status != 200) {
    out.error = "enroll HTTP " + String(status);
    return out;
  }
  JsonDocument response;
  if (deserializeJson(response, payload)) {
    out.error = "enroll json";
    return out;
  }
  out.ok = true;
  out.code = String(response["code"] | "");
  out.poll_token = String(response["poll_token"] | "");
  out.expires_in = response["expires_in"] | 900;
  return out;
}

PollOut Api::poll(const String &poll_token) {
  PollOut out;
  out.status = "unknown";
  if (WiFi.status() != WL_CONNECTED) return out;

  // the poll token goes in the body, not the query string (proxy logs)
  JsonDocument request;
  request["token"] = poll_token;
  String body;
  serializeJson(request, body);

  HTTPClient http;
  http.setTimeout(8000);
  if (!http.begin(tls, url("/api/v1/device/enroll/poll"))) return out;
  http.addHeader("Content-Type", "application/json");
  int status = http.POST(body);
  String payload = http.getString();
  http.end();
  if (status != 200) {
    out.status = "unknown";
    return out;
  }
  JsonDocument response;
  if (deserializeJson(response, payload)) return out;
  out.status = String(response["status"] | "unknown");
  out.token = String(response["device_token"] | "");
  out.label = String(response["label"] | "");
  out.config_version = response["config_version"] | 0;
  out.retry_in = response["retry_in"] | 5;
  return out;
}

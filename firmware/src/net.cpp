#include "net.h"

#include <DNSServer.h>
#include <Preferences.h>
#include <WiFi.h>
#include <WebServer.h>

#include "config.h"
#include "epd.h"

namespace {

Preferences prefs;
DNSServer dns;
WebServer *server = nullptr;
bool portal_done = false;
DeviceConfig *portal_cfg = nullptr;

String random_password() {
  // 8 characters from an unambiguous alphabet — printed on the panel.
  static const char alphabet[] = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
  String out;
  for (int i = 0; i < 8; i++) out += alphabet[esp_random() % 32];
  return out;
}

String html_escape(const String &in) {
  String out;
  for (size_t i = 0; i < in.length(); i++) {
    char c = in[i];
    if (c == '<') out += "&lt;";
    else if (c == '>') out += "&gt;";
    else if (c == '&') out += "&amp;";
    else if (c == '"') out += "&quot;";
    else out += c;
  }
  return out;
}

void handle_root() {
  String options;
  int found = WiFi.scanNetworks();
  for (int i = 0; i < found && i < 12; i++) {
    String ssid = WiFi.SSID(i);
    options += "<option value=\"" + html_escape(ssid) + "\">" + html_escape(ssid) + " (" +
               String(WiFi.RSSI(i)) + " dBm)</option>";
  }
  WiFi.scanDelete();

  String page =
      "<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'>"
      "<style>body{font:16px system-ui;margin:24px;max-width:420px}"
      "input,select,button{width:100%;padding:10px;margin:6px 0;font:inherit}"
      "button{background:#111;color:#fff;border:0}</style>"
      "<h2>Perron</h2><p>Connect this board to your Wi-Fi.</p><form method=post action=/save>"
      "<label>Netzwerk<select name=ssid>" +
      options +
      "</select></label>"
      "<input name=pass type=password placeholder='Wi-Fi-Passwort'>"
      "<details><summary>Erweitert</summary>"
      "<input name=server value='" +
      html_escape(portal_cfg ? portal_cfg->server : String(PERRON_SERVER_DEFAULT)) +
      "' placeholder='Server-URL'></details>"
      "<button>Speichern</button></form>";
  server->send(200, "text/html; charset=utf-8", page);
}

void handle_save() {
  String ssid = server->arg("ssid");
  String pass = server->arg("pass");
  String url = server->arg("server");
  String label = server->arg("label");
  label.trim();
  if (ssid.length() == 0) {
    server->send(400, "text/plain", "ssid required");
    return;
  }
  if (url.length() > 0) portal_cfg->server = url;
  portal_cfg->ssid = ssid;
  portal_cfg->pass = pass;
  if (label.length() > 0) portal_cfg->label = label;

  server->send(200, "text/html; charset=utf-8",
               "<meta http-equiv=refresh content='4;url=/>"
               "<h3>Gespeichert</h3><p>Das Board verbindet sich und startet neu.</p>");

  // give the response a moment to leave the socket, then persist + reboot
  delay(600);
  netcfg::save(*portal_cfg);
  ESP.restart();
}

// Any URL the captive portal probe asks for lands on the form.
void handle_captive() { server->sendHeader("Location", "/", true); server->send(302); }

}  // namespace

namespace netcfg {

void load(DeviceConfig &cfg) {
  prefs.begin(NVS_NAMESPACE, true);
  cfg.ssid = prefs.getString("ssid", "");
  cfg.pass = prefs.getString("pass", "");
  cfg.server = prefs.getString("server", PERRON_SERVER_DEFAULT);
  cfg.token = prefs.getString("token", "");
  cfg.page = prefs.getString("page", "");
  cfg.locale = prefs.getString("locale", "de");
  cfg.label = prefs.getString("label", "");
  cfg.config_version = prefs.getInt("cfgv", 0);
  cfg.pages = prefs.getInt("pages", 1);
  cfg.battery_cal = prefs.getFloat("batcal", BATTERY_CAL_DEFAULT);
  cfg.epd_partial = prefs.getBool("partial", false);
  prefs.end();

#ifdef PERRON_WIFI_SSID
  // Bench fallback from wifi_dev.h (see config.h). NVS always wins, so a
  // network entered through the portal is never overwritten by a reflash.
  if (cfg.ssid.length() == 0) {
    cfg.ssid = PERRON_WIFI_SSID;
    cfg.pass = PERRON_WIFI_PASS;
  }
#endif
}

void save(const DeviceConfig &cfg) {
  prefs.begin(NVS_NAMESPACE, false);
  prefs.putString("ssid", cfg.ssid);
  prefs.putString("pass", cfg.pass);
  prefs.putString("server", cfg.server);
  prefs.putString("token", cfg.token);
  prefs.putString("page", cfg.page);
  prefs.putString("locale", cfg.locale);
  prefs.putString("label", cfg.label);
  prefs.putInt("cfgv", cfg.config_version);
  prefs.putInt("pages", cfg.pages);
  prefs.putFloat("batcal", cfg.battery_cal);
  prefs.putBool("partial", cfg.epd_partial);
  prefs.end();
}

void clear() {
  prefs.begin(NVS_NAMESPACE, false);
  prefs.clear();
  prefs.end();
}

bool connect(const DeviceConfig &cfg, uint32_t timeout_ms) {
  if (!cfg.hasWifi()) return false;
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(true);  // modem sleep: short wake, big battery win
  WiFi.begin(cfg.ssid.c_str(), cfg.pass.c_str());
  uint32_t deadline = millis() + timeout_ms;
  while (WiFi.status() != WL_CONNECTED && millis() < deadline) delay(100);
  return WiFi.status() == WL_CONNECTED;
}

void run_portal(DeviceConfig &cfg) {
  portal_cfg = &cfg;
  portal_done = false;

  String password = random_password();
  String ssid = "UBAHN-" + mac().substring(12);  // last 4 hex of the MAC
  WiFi.mode(WIFI_AP);
  WiFi.softAP(ssid.c_str(), password.c_str());

  // The panel is the setup screen: it holds this without power.
  String hint = "WLAN " + ssid + "  ·  http://192.168.4.1";
  epd::show_code(password.c_str(), hint.c_str());

  dns.start(53, "*", WiFi.softAPIP());
  server = new WebServer(80);
  server->on("/", HTTP_GET, handle_root);
  server->on("/save", HTTP_POST, handle_save);
  server->onNotFound(handle_captive);
  server->begin();

  uint32_t deadline = millis() + 10UL * 60UL * 1000UL;  // 10 min, then retry
  while (!portal_done && millis() < deadline) {
    dns.processNextRequest();
    server->handleClient();
    delay(2);
  }
  // no credentials were entered: sleep and try again later without drawing
  ESP.restart();
}

String mac() {
  uint64_t chip = ESP.getEfuseMac();
  char buf[18];
  snprintf(buf, sizeof(buf), "%02X:%02X:%02X:%02X:%02X:%02X", static_cast<uint8_t>(chip),
           static_cast<uint8_t>(chip >> 8), static_cast<uint8_t>(chip >> 16),
           static_cast<uint8_t>(chip >> 24), static_cast<uint8_t>(chip >> 32),
           static_cast<uint8_t>(chip >> 40));
  return String(buf);
}

int rssi() { return WiFi.status() == WL_CONNECTED ? WiFi.RSSI() : 0; }

}  // namespace netcfg

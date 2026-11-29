// Perron firmware — one wake, one frame, one sleep.
//
// The server renders 792x272 1-bit and tells us when to come back
// (X-Next-Wake). We never render, never parse HTML, never keep a clock beyond
// the RTC counter. That is the whole battery strategy (PLAN.md §9).

#include <Arduino.h>
#include <WiFi.h>
#include <algorithm>
#include <cstring>
#include <esp_sleep.h>

#include "api.h"
#include "config.h"
#include "enroll.h"
#include "epd.h"
#include "net.h"
#include "timesync.h"

// Survives deep sleep: the ETag is what turns a 27 KB download into a 304.
RTC_DATA_ATTR char rtc_etag[40] = {0};
RTC_DATA_ATTR uint32_t rtc_boot_count = 0;
RTC_DATA_ATTR uint8_t rtc_misses = 0;
// Consecutive 401s. One rejection is not proof of a revoked token (a clock jump
// before SNTP lands, a proxy hiccup); three in a row 5 min apart is.
RTC_DATA_ATTR uint8_t rtc_unauth = 0;
//: the panel still holds the frame we painted, so a partial refresh is valid
RTC_DATA_ATTR bool rtc_panel_valid = false;
//: partials since the last full refresh — e-ink accumulates ghosting
RTC_DATA_ATTR uint8_t rtc_partials = 0;
//: page id of the frame on the glass — switching pages must repaint fully
RTC_DATA_ATTR char rtc_page[24] = {0};
//: how often MENU/EXIT was tapped: the server adds it to the rotation index, so a
//: press shows the next page without the server keeping per-device state
RTC_DATA_ATTR uint16_t rtc_skip = 0;
//: the glass currently shows the "plug me in" wall, not a frame
RTC_DATA_ATTR bool rtc_warning = false;

static uint8_t frame_buf[EPD_BYTES];

// --------------------------------------------------------------------- power
static int read_battery_mv(const DeviceConfig &cfg) {
  // -1 = this board has no divider (see config.h): report "unknown" rather than a
  // floating pin, so nothing pretends to know the charge level.
  if (PIN_BATTERY_ADC < 0) return 0;
  // BAT+ -> 100k -> ADC -> 100k -> GND: the pin sees half the cell voltage.
  uint32_t raw = analogReadMilliVolts(PIN_BATTERY_ADC);
  if (raw == 0) return 0;
  return static_cast<int>(raw * 2.0f * cfg.battery_cal);
}

// 3.30 V empty .. 4.20 V full, the usual single-cell approximation.
static int lipo_percent(int millivolts) {
  if (millivolts <= 0) return -1;
  const float span = 4200.0f - 3300.0f;
  float pct = (millivolts - 3300.0f) * 100.0f / span;
  return static_cast<int>(std::max(0.0f, std::min(100.0f, pct)));
}

static const char *wake_reason() {
  switch (esp_sleep_get_wakeup_cause()) {
    case ESP_SLEEP_WAKEUP_TIMER:
      return "timer";
    case ESP_SLEEP_WAKEUP_EXT0:
    case ESP_SLEEP_WAKEUP_EXT1:
      return "button";
    case ESP_SLEEP_WAKEUP_UNDEFINED:
      return "power_on";
    default:
      return "other";
  }
}

static uint32_t clamp_sleep(int seconds) {
  if (seconds <= 0) return SLEEP_FALLBACK_S * 1000UL;
  uint32_t s = std::clamp(static_cast<uint32_t>(seconds), SLEEP_FLOOR_S, SLEEP_CEIL_S);
  uint32_t ms = s * 1000UL;
  return ms;
}

//: whether the panel must stay powered across this sleep (partial mode)
static bool g_keep_panel = false;

static void sleep_for(uint32_t ms) {
  WiFi.disconnect(true);
  WiFi.mode(WIFI_OFF);
  if (g_keep_panel) {
    epd::keep_alive();
  } else {
    // cutting the rail costs the controller its image, so the next wake must not
    // attempt a partial update against content that is no longer there
    epd::power_off();
    rtc_panel_valid = false;
  }
  esp_sleep_enable_timer_wakeup(static_cast<uint64_t>(ms) * 1000ULL);
  esp_deep_sleep_start();
}

// A held button at boot: 5 s reopens the portal (keeping the token), 10 s wipes
// NVS (factory reset). Returns how long MENU or EXIT was held, capped at the
// factory-reset threshold.
//
// MENU/EXIT are active-LOW against 4.7k pull-ups (config.h cites the Eagle nets),
// so an untouched pin reads HIGH and a floating/unbuilt board cannot trigger a
// wipe by accident. That matters: this function can erase the pairing.
static uint32_t button_hold_ms() {
  pinMode(PIN_BTN_A, INPUT_PULLUP);
  pinMode(PIN_BTN_B, INPUT_PULLUP);
  const bool a = digitalRead(PIN_BTN_A) == LOW;
  const bool b = digitalRead(PIN_BTN_B) == LOW;
  if (!a && !b) return 0;

  uint32_t start = millis();
  while (digitalRead(PIN_BTN_A) == LOW || digitalRead(PIN_BTN_B) == LOW) {
    if (millis() - start >= FACTORY_HOLD_MS) return FACTORY_HOLD_MS;
    delay(20);
  }
  return millis() - start;
}

// ---------------------------------------------------------------------- main
void setup() {
  Serial.begin(115200);
  rtc_boot_count++;

  DeviceConfig cfg;
  netcfg::load(cfg);
  cfg.server = cfg.server.length() ? cfg.server : PERRON_SERVER_DEFAULT;

  // One line per wake. The board is silent otherwise, which is exactly how two
  // bugs (empty token after pairing, a blit() that drew nothing) stayed
  // invisible while the server happily answered 200.
  Serial.printf("\n[perron] boot #%u wake=%s fw=%s\n", rtc_boot_count, wake_reason(),
                PERRON_FW_VERSION);

  // --- physical reset paths, before any network work
  const uint32_t held_ms = button_hold_ms();
  Serial.printf("[perron] buttons MENU=%d EXIT=%d held=%ums\n",
                digitalRead(PIN_BTN_A), digitalRead(PIN_BTN_B), held_ms);

  if (held_ms >= FACTORY_HOLD_MS) {
    netcfg::clear();
    epd::show_message("Factory reset", "Wi-Fi and token erased", "Restarting setup…");
    delay(1500);
    ESP.restart();
  }
  if (held_ms > 0 && held_ms < SETUP_HOLD_MS) {
    // a tap (not a hold): advance to the next page this wake
    rtc_skip = static_cast<uint16_t>(rtc_skip + 1);
    Serial.printf("[perron] button tap %ums -> page skip %u\n", held_ms, rtc_skip);
  }

  if (held_ms >= SETUP_HOLD_MS) {
    // keep the token: this is the on-site way to enter a new Wi-Fi network
    epd::show_message("Setup", "Open the portal", "UBAHN-… on your phone");
    netcfg::run_portal(cfg);  // saves the new network, never returns
  }

  if (!cfg.hasWifi()) {
    netcfg::run_portal(cfg);  // draws the SSID + password, never returns
  }

  if (!netcfg::connect(cfg, WIFI_CONNECT_TIMEOUT_MS)) {
    // No network: keep whatever is on the panel, try again soon.
    Serial.printf("[perron] wifi failed ssid=%s misses=%u\n", cfg.ssid.c_str(), rtc_misses + 1);
    rtc_misses++;
    sleep_for(clamp_sleep(SLEEP_FALLBACK_S));
  }
  Serial.printf("[perron] wifi ok ssid=%s ip=%s rssi=%d\n", WiFi.SSID().c_str(),
                WiFi.localIP().toString().c_str(), WiFi.RSSI());

  // TLS needs a valid clock for certificate dates, signing needs one for the
  // timestamp; both are satisfied by one SNTP sync a day.
  timesync::ensure();

  Api api;
  api.begin(cfg.server, cfg.token);

  // --- battery wall, before spending radio time on a frame we would overwrite
  int battery_mv = read_battery_mv(cfg);
  int battery_pct = lipo_percent(battery_mv);
  if (battery_pct >= 0 && battery_pct <= BATTERY_LOW_PCT) {
    Serial.printf("[perron] battery low: %d%% (%d mV) — drawing the plug-me-in wall\n",
                  battery_pct, battery_mv);
    epd::show_low_battery(battery_pct, battery_mv);
    rtc_warning = true;
    rtc_panel_valid = false;  // the wall is not a frame
    HeartbeatOut beat;
    api.heartbeat(battery_mv, netcfg::rssi(), wake_reason(), "", cfg.config_version, beat);
    Serial.println("[perron] heartbeat sent; sleeping 300 s");
    Serial.flush();
    sleep_for(300000UL);
  }
  if (rtc_warning) {
    // recovered above the clear threshold: the next frame must repaint the glass
    rtc_warning = false;
    rtc_etag[0] = '\0';
    Serial.println("[perron] battery recovered — repainting the frame");
  }

  if (!cfg.hasToken()) {
    String token = enroll::run(api, cfg, netcfg::mac(), PERRON_FW_VERSION);
    if (token.length() == 0) {
      sleep_for(clamp_sleep(60));
    }
    // enroll::run() writes the fresh token into cfg, but the Api object was
    // begun above with the *old* (empty) token — without this the first frame
    // request after pairing goes out as `Bearer ` and the server answers 401.
    api.begin(cfg.server, cfg.token);
  }

  const int rssi = netcfg::rssi();
  if (cfg.epd_partial) {
    // keep the panel alive across sleep so the next refresh can be partial
    g_keep_panel = true;
  }

  // --- the frame
  String etag(rtc_etag);
  FrameResult frame = api.fetchFrame(frame_buf, sizeof(frame_buf), etag, cfg.page, rtc_skip);

  if (frame.status == 200) {
    // Full waveform when the panel cannot be trusted to hold the old image:
    // cold boot, after a message was painted, or every EPD_PARTIAL_LIMIT frames
    // to clear accumulated ghosting. Otherwise the partial waveform, which is
    // what stops the black flash on every refresh.
    const bool cold = esp_sleep_get_wakeup_cause() == ESP_SLEEP_WAKEUP_UNDEFINED;
    // A different page on the same glass means the old layout's pixels linger
    // through a partial refresh (rotation made this visible 2026-11-25).
    const bool page_changed = frame.page.length() > 0 && strcmp(frame.page.c_str(), rtc_page) != 0;
    if (page_changed) {
      Serial.printf("[perron] page %s -> %s (full refresh)\n", rtc_page,
                    frame.page.c_str());
    }
    const bool want_full = cold || !rtc_panel_valid || !cfg.epd_partial ||
                           frame.full_refresh || page_changed ||
                           rtc_partials >= EPD_PARTIAL_LIMIT;
    const uint32_t paint_start = millis();
    epd::blit(frame_buf, want_full);
    const uint32_t paint_ms = millis() - paint_start;
    if (want_full) {
      rtc_partials = 0;
    } else {
      rtc_partials++;
    }
    rtc_panel_valid = true;
    if (frame.page.length()) {
      strncpy(rtc_page, frame.page.c_str(), sizeof(rtc_page) - 1);
      rtc_page[sizeof(rtc_page) - 1] = '\0';
    }
    g_keep_panel = cfg.epd_partial;
    if (frame.etag.length()) {
      strncpy(rtc_etag, frame.etag.c_str(), sizeof(rtc_etag) - 1);
      rtc_etag[sizeof(rtc_etag) - 1] = '\0';
    }
    Serial.printf("[perron] frame 200 (%u bytes) %s in %ums etag=%s\n", frame.bytes,
                  want_full ? "full refresh" : "partial refresh", unsigned(paint_ms), rtc_etag);
    rtc_misses = 0;
    rtc_unauth = 0;
  } else if (frame.status == 304) {
    // nothing to paint — but only if the glass really still shows this frame. If
    // the panel lost its image (rail was cut), drop the ETag so the next wake
    // fetches the bytes and repaints instead of believing a 304 forever.
    if (!rtc_panel_valid) {
      rtc_etag[0] = '\0';
      Serial.println("[perron] 304 but the panel has no image — etag dropped");
    }
    g_keep_panel = cfg.epd_partial && rtc_panel_valid;
    Serial.printf("[perron] frame 304 (unchanged, no refresh) etag=%s\n", rtc_etag);
  } else if (frame.unauthorized) {
    rtc_unauth++;
    if (rtc_unauth >= 3) {
      cfg.token = "";
      netcfg::save(cfg);
      epd::show_message("Unpaired", "The server revoked this board.", "Restart to pair again.");
      rtc_panel_valid = false;
    } else {
      epd::show_message("Not authorised", api.lastError().c_str(), "Retrying automatically.");
      rtc_panel_valid = false;
    }
    sleep_for(clamp_sleep(300));
  } else {
    rtc_misses++;
    // first miss: draw nothing (the old frame is better than an apology).
    if (rtc_misses >= 3) {
      epd::show_message("Offline", api.lastError().c_str(), "Retrying automatically.");
      rtc_panel_valid = false;
    }
  }

  // --- heartbeat: battery, RSSI, config version
  HeartbeatOut beat;
  if (api.heartbeat(battery_mv, rssi, wake_reason(),
                    String(rtc_etag), cfg.config_version, beat)) {
    cfg.config_version = beat.config_version;
    cfg.pages = beat.pages;
    cfg.locale = beat.locale;
    if (beat.epd_partial != cfg.epd_partial) {
      cfg.epd_partial = beat.epd_partial;
      Serial.printf("[perron] partial refresh %s (power=%s)\n",
                    cfg.epd_partial ? "enabled" : "disabled", cfg.epd_partial ? "usb" : "battery");
      g_keep_panel = cfg.epd_partial;
    }
    netcfg::save(cfg);
  }

  const int next = frame.next_wake_s > 0 ? frame.next_wake_s
                                         : (beat.next_wake_s > 0 ? beat.next_wake_s
                                                                 : SLEEP_FALLBACK_S);
  if (frame.status != 200) {
    Serial.printf("[perron] frame status=%d err=%s\n", frame.status, api.lastError().c_str());
  }
  Serial.printf("[perron] heartbeat=%s sleep=%ds\n", beat.ok ? "ok" : "failed", next);
  Serial.flush();
  sleep_for(clamp_sleep(next));
}

void loop() {
  // never reached: setup() always ends in deep sleep
  delay(1000);
}

// Wi-Fi, NVS and the captive portal.
//
// Credentials and the device token live in NVS, so a Wi-Fi change (portal,
// button hold) never requires re-pairing. Factory reset wipes NVS.

#pragma once

#include <Arduino.h>

struct DeviceConfig {
  String ssid;
  String pass;
  String server;
  String token;
  String page;      // page id the board shows, empty = first page
  String locale;    // de | en
  String label;     // name typed in the portal, sent once at enrolment
  int config_version = 0;
  int pages = 1;
  float battery_cal = 1.0f;
  // learned from the heartbeat: the server says whether this device is on mains
  // power and may therefore keep the panel alive for partial refreshes
  bool epd_partial = false;

  bool hasWifi() const { return ssid.length() > 0; }
  bool hasToken() const { return token.length() > 0; }
};

namespace netcfg {

void load(DeviceConfig &cfg);
void save(const DeviceConfig &cfg);
void clear();

// Connect with the stored credentials; false on timeout (portal time).
bool connect(const DeviceConfig &cfg, uint32_t timeout_ms);

// Blocking: starts SoftAP + DNS + HTTP, draws the credentials on the panel,
// and restarts the board once Wi-Fi is saved. `cfg` keeps the token.
void run_portal(DeviceConfig &cfg);

String mac();
int rssi();

}  // namespace netcfg

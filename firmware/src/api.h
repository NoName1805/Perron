// HTTPS client for the device API: one TLS connection per wake, ETag-aware.

#pragma once

#include <Arduino.h>

struct FrameResult {
  int status = -1;        // 200 | 304 | 401 | -1 network/TLS failure
  int next_wake_s = 0;
  size_t bytes = 0;
  bool full_refresh = false;
  String page;  // which page the server rendered (for ghosting control)
  bool unauthorized = false;  // token revoked → must re-pair
  String etag;                // store in RTC memory, send as If-None-Match
};

struct HeartbeatOut {
  bool ok = false;
  int config_version = 0;
  bool config_changed = false;
  int next_wake_s = 0;
  int pages = 0;
  String locale;
  bool epd_partial = false;
};

struct EnrollOut {
  bool ok = false;
  String code;
  String poll_token;
  int expires_in = 0;
  String error;
};

struct PollOut {
  String status;  // pending | claimed | expired | unknown
  String token;   // delivered exactly once
  String label;
  int config_version = 0;
  int retry_in = 5;
};

class Api {
 public:
  void begin(const String &server, const String &token);

  // GET /api/v1/device/frame — writes into `buf`, never past `cap`.
  FrameResult fetchFrame(uint8_t *buf, size_t cap, const String &etag,
                         const String &page, uint16_t skip = 0);

  // POST /api/v1/device/heartbeat (reuses the same TCP connection)
  bool heartbeat(int battery_mv, int rssi, const String &wake_reason,
                 const String &frame_etag, int config_version, HeartbeatOut &out);

  // POST /api/v1/device/enroll
  EnrollOut enroll(const String &hardware_id, const String &fw, const String &label = "");
  // GET /api/v1/device/enroll/poll?token=…
  PollOut poll(const String &poll_token);

  String lastError() const { return error_; }

 private:
  String url(const String &path) const;
  bool prepare(bool with_auth);

  String server_;
  String token_;
  String error_;
};

#include "timesync.h"

#include <time.h>

namespace {

// 2023-01-01: anything older means the clock was never set.
constexpr time_t SANITY_EPOCH = 1672531200;
constexpr uint32_t RESYNC_AFTER_S = 24 * 3600;
constexpr uint32_t SNTP_WAIT_MS = 5000;

RTC_DATA_ATTR time_t rtc_last_sync = 0;

}  // namespace

namespace timesync {

bool ensure() {
  time_t now = time(nullptr);
  bool fresh = rtc_last_sync > 0 && (now - rtc_last_sync) < static_cast<time_t>(RESYNC_AFTER_S);
  if (now >= SANITY_EPOCH && fresh) return true;

  configTime(0, 0, "pool.ntp.org", "time.cloudflare.com");
  uint32_t deadline = millis() + SNTP_WAIT_MS;
  while (millis() < deadline) {
    now = time(nullptr);
    if (now >= SANITY_EPOCH) {
      rtc_last_sync = now;
      return true;
    }
    delay(100);
  }
  // A stale clock still signs; the server will say "signature_stale" rather
  // than the board silently sending unsigned requests.
  return now >= SANITY_EPOCH;
}

}  // namespace timesync

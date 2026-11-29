// Wall clock for request signing.
//
// Deep sleep keeps the RTC running, so `time()` usually survives a wake. It
// still has to be re-anchored: the RTC drifts, and a signature timestamp that
// is 6 minutes off is rejected by the server (PERRON_SIGNATURE_SKEW_S=300).
// We therefore SNTP-sync on first boot and once a day.

#pragma once

#include <Arduino.h>

namespace timesync {

// True when `time()` is usable. Syncs (up to ~5 s) when needed.
bool ensure();

}  // namespace timesync

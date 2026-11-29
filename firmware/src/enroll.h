// Pairing: enroll → code on the panel → poll → token.
//
// The board shows an 8-character code and polls every 3 s. The user types the
// code into the web UI; the server then hands the token over exactly once.

#pragma once

#include <Arduino.h>

#include "api.h"
#include "net.h"

namespace enroll {

// Blocking (seconds to a few minutes at most). Returns the device token, or an
// empty string when the code expired / the network failed.
String run(Api &api, DeviceConfig &cfg, const String &hardware_id, const String &fw);

}  // namespace enroll

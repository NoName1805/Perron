#include "enroll.h"

#include "config.h"
#include "epd.h"

namespace enroll {

String run(Api &api, DeviceConfig &cfg, const String &hardware_id, const String &fw) {
  EnrollOut started = api.enroll(hardware_id, fw, cfg.label);
  if (!started.ok) {
    epd::show_message("Pairing failed", started.error.c_str(), "Retrying in a minute.");
    return "";
  }

  epd::show_code(started.code.c_str(), PERRON_ENROLL_HINT);

  uint32_t deadline = millis() + ENROLL_TIMEOUT_MS;
  uint32_t expires = millis() + static_cast<uint32_t>(started.expires_in) * 1000UL;

  while (millis() < deadline) {
    delay(ENROLL_POLL_MS);
    PollOut poll = api.poll(started.poll_token);

    if (poll.status == "claimed") {
      if (poll.token.length() == 0) {
        // token was already delivered once; the only fix is a fresh enroll
        epd::show_message("Almost paired", "Restart the board", "to get a new code.");
        return "";
      }
      cfg.token = poll.token;
      cfg.config_version = poll.config_version;
      netcfg::save(cfg);
      epd::show_message("Paired", poll.label.length() ? poll.label.c_str() : "Ready",
                       "Fetching the first frame…");
      return poll.token;
    }
    if (poll.status == "expired" || millis() > expires) {
      epd::show_message("Code expired", "Restart to try again", "or check the server.");
      return "";
    }
    // pending: keep polling quietly (the code stays on the panel)
  }

  epd::show_message("Pairing timed out", "Restart the board", "for a new code.");
  return "";
}

}  // namespace enroll

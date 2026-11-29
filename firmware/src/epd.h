// Panel driver wrapper: rail, init, blit, hibernate.
//
// The renderer lives on the server (decision D1); this file knows three things:
// power the rail, hand 26 928 bytes to GxEPD2, cut the rail again.

#pragma once

#include <cstdint>

namespace epd {

// Power the rail, init the panel, wake it from hibernate.
bool power_on();

// Draw a frame. `full_refresh` true = the slow waveform that flashes the whole
// panel black/white; false = a partial refresh that only drives the pixels that
// changed. A partial refresh is only valid when the controller still holds the
// previous image: the rail must have stayed up (see power_off).
void blit(const uint8_t *frame, bool full_refresh);

// Hibernate and cut the rail (full-refresh mode).
void power_off();

// Keep the rail powered and the controller awake so the *next* wake can do a
// partial refresh. Costs the panel's idle current; only for mains-powered units.
void keep_alive();

// Draw arbitrary 1-bit content (setup screens) using the built-in font.
void show_message(const char *line1, const char *line2 = nullptr,
                  const char *line3 = nullptr);

// Draw the pairing code large — it is read off the panel by a human.
void show_code(const char *code, const char *hint);

// Full-screen "plug me in" wall shown when the cell is nearly empty.
void show_low_battery(int percent, int millivolts);

}  // namespace epd

// Build-time defaults. Everything that can change at runtime lives in NVS and
// is set through the captive portal; this file only holds what a reflash would
// change anyway.

#pragma once

#include <cstdint>

// ---------------------------------------------------------------- identity
#define PERRON_FW_VERSION_DEFAULT "0.1.0"

// The server a fresh unit points at until someone sets one in the portal under
// "Advanced", so a domain change does not require a reflash. A build for a real
// deployment overrides the placeholder without touching the repo: put
// `#define PERRON_SERVER_DEFAULT "https://your.host"` (and optionally
// `PERRON_ENROLL_HINT`) into include/server_dev.h — git-ignored, like wifi_dev.h.
#if __has_include("server_dev.h")
#include "server_dev.h"
#endif
#ifndef PERRON_SERVER_DEFAULT
#define PERRON_SERVER_DEFAULT "https://perron.example.org"
#endif

// Second line under the pairing code. Keep it short; the panel is 1-bit and
// this is drawn at the small size.
#ifndef PERRON_ENROLL_HINT
#define PERRON_ENROLL_HINT "open the web app  ·  /enroll"
#endif

// ISRG Root X1 (Let's Encrypt) — pinned. Replace only together with the cert
// chain on the server; a wrong pin means the board never speaks HTTPS again.
extern const char PERRON_ROOT_CA[];

// Dev only: 1 skips certificate validation. Never ship a build with this on.
#ifndef PERRON_TLS_INSECURE
#define PERRON_TLS_INSECURE 0
#endif

// Dev convenience: `wifi_dev.h` is a symlink to ~/.config/perron/wifi_dev.h
// (0600, outside the repo) holding PERRON_WIFI_SSID / PERRON_WIFI_PASS. When it
// is present, netcfg::load() uses those credentials if NVS has none, so a bench
// unit joins a known network without the portal. Remove the symlink to get the
// portal-only behaviour back — production units never ship with it.
#if __has_include("wifi_dev.h")
#include "wifi_dev.h"
#endif

// ----------------------------------------------------------------- display
// 792 x 272, 1 bpp, MSB first, 99 bytes per row (D11). The server renders,
// the board only blits: no fonts, no layout code on the MCU.
static constexpr int EPD_W = 792;
static constexpr int EPD_H = 272;
static constexpr int EPD_ROW_BYTES = EPD_W / 8;
static constexpr int EPD_BYTES = EPD_ROW_BYTES * EPD_H;  // 26928

// The panel rail: GPIO7 HIGH before init, LOW after hibernate (PLAN.md §9).
// Confirmed: 5.79_PWR.ino says "set the screen power pin high to turn on power".
static constexpr int PIN_EPD_PWR = 7;

// SPI to the panel. CONFIRMED for unit 01 from Elecrow's own 5.79 example
// sources (example/arduino/Examples/5.79_*/spi.h in
// Elecrow-RD/CrowPanel-ESP32-5.79-E-paper-HMI-Display-with-272-792):
//   SCK 12, MOSI 11, RES 47, DC 46, CS 45, BUSY 48
// The earlier 10/9/8/6 guesses came from a different CrowPanel revision.
static constexpr int PIN_EPD_SCK = 12;
static constexpr int PIN_EPD_MOSI = 11;
static constexpr int PIN_EPD_CS = 45;
static constexpr int PIN_EPD_DC = 46;
static constexpr int PIN_EPD_RST = 47;
static constexpr int PIN_EPD_BUSY = 48;

// ------------------------------------------------------------------ battery
// BAT+ -> 100k -> node -> 100k -> GND, node -> IO3 (pad 1), 100 nF to GND
// NO BATTERY SENSING EXISTS ON THIS MODULE — verified in Elecrow's schematic
// (2026-11-29, crow579.sch): the BAT net reaches only the battery connector, the
// PMOS power path (Q3), a diode (D3), the TP4054 charger (U6: VCC/BAT/GND/PROG)
// and the +BAT pad. There is no divider and no fuel gauge, and the charger's
// CHRG/STDBY pins are not wired to anything. `docs/BATTERY_DIVIDER.md` assumed a
// divider that this board does not have, which is why GPIO3 read a floating
// ~3.06 V and the heartbeat reported a nonsense 6.12 V.
//
// To enable it, solder two equal resistors (e.g. 100k/100k) from +BAT to GND with
// the midpoint on the **GPIO3** pad (P28/U5 on the top header), then set
// PIN_BATTERY_ADC to 3. The firmware multiplies the pin by 2, so a 4.2 V cell
// reads 2.1 V at the pin — comfortably inside the ADC range.
static constexpr int PIN_BATTERY_ADC = -1;  // -1 = no sensing hardware present
static constexpr float BATTERY_CAL_DEFAULT = 1.00f;

// Full-screen "plug me in" wall: at or below LOW, above CLEAR it goes away again.
// Hysteresis, because a lithium cell sags under load and would otherwise flicker.
static constexpr int BATTERY_LOW_PCT = 15;
static constexpr int BATTERY_CLEAR_PCT = 25;

// -------------------------------------------------------------------- sleep
static constexpr uint32_t SLEEP_FLOOR_S = 20;     // never hammer the server
static constexpr uint32_t SLEEP_CEIL_S = 3600;    // a night without a plan
static constexpr uint32_t SLEEP_FALLBACK_S = 120; // before the first frame

// e-ink partial refreshes leave ghosting; every Nth frame is a full one. 20 at a
// 60 s cadence is a clean sweep every 20 minutes, which is invisible in practice
// and keeps the panel from accumulating grey smudges around the numbers.
static constexpr uint8_t EPD_PARTIAL_LIMIT = 20;

// ---------------------------------------------------------------- buttons
// Confirmed from Elecrow's own Eagle schematic (repo CrowPanel-ESP32-5.79,
// "Eagle_SCH&PCB/…/CrowPanel ESP32 Display-5.79(E) Inch.sch"), net by net:
//
//   K3 -> IO2_MENU -> GPIO2, R27 4.7k pull-up to 3V3
//   K4 -> IO1_EXIT -> GPIO1, R28 4.7k pull-up
//   K? -> IO6_UP   -> GPIO6, R29 4.7k pull-up
//   K? -> IO4_DOWN -> GPIO4, R30 4.7k pull-up
//   K1 -> BOOT (GPIO0 strap)      K2 -> EN_RESET (hardware reset)
//
// All four are active-LOW against an external pull-up, so the firmware reads
// LOW = pressed and INPUT_PULLUP on top is harmless. The previous values here
// (0 and 14) were guesses: GPIO0 is the **BOOT strap**, so holding it through a
// reset drops the chip into the ROM loader instead of running the app — the
// documented hold-to-reset could never have worked.
//
// A 5 s hold on MENU or EXIT reopens the portal and **keeps the device token**,
// so changing Wi-Fi on site does not cost a re-pair; 10 s wipes NVS.
static constexpr int PIN_BTN_A = 2;  // MENU
static constexpr int PIN_BTN_B = 1;  // EXIT
static constexpr int PIN_BTN_UP = 6;
static constexpr int PIN_BTN_DOWN = 4;
static constexpr uint32_t SETUP_HOLD_MS = 5000;
static constexpr uint32_t FACTORY_HOLD_MS = 10000;

// --------------------------------------------------------------------- misc
static constexpr const char *NVS_NAMESPACE = "perron";
static constexpr uint32_t WIFI_CONNECT_TIMEOUT_MS = 20000;
static constexpr uint32_t ENROLL_POLL_MS = 3000;
static constexpr uint32_t ENROLL_TIMEOUT_MS = 15UL * 60UL * 1000UL;

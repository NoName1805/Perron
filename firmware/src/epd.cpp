#include "epd.h"

#include <Fonts/FreeSans9pt7b.h>
#include <Fonts/FreeSans12pt7b.h>
#include <Fonts/FreeSansBold24pt7b.h>
#include <GxEPD2_BW.h>
#include <algorithm>
#include <SPI.h>
#include <driver/gpio.h>

#include "config.h"

namespace {

// GxEPD2_579_GDEY0579T93 is the 792x272 panel of the CrowPanel 5.79
// (verified to exist in GxEPD2 src/gdey/). Full-height buffer, no paging:
// 26 928 bytes fit comfortably in the S3's SRAM.
GxEPD2_BW<GxEPD2_579_GDEY0579T93, GxEPD2_579_GDEY0579T93::HEIGHT> display(
    GxEPD2_579_GDEY0579T93(PIN_EPD_CS, PIN_EPD_DC, PIN_EPD_RST, PIN_EPD_BUSY));

bool initialised = false;
bool rail_up = false;

// GxEPD2's `initial` flag is the whole story for partial refresh: `true` runs the
// full-waveform clear (the black flash you see), `false` keeps whatever the
// controller already holds so the next update can be a partial one.
void init_once(bool for_partial) {
  if (initialised) return;
  SPI.begin(PIN_EPD_SCK, -1, PIN_EPD_MOSI, PIN_EPD_CS);
  display.init(0, !for_partial, 2, false);
  display.setRotation(0);
  display.setTextColor(GxEPD_BLACK);
  initialised = true;
}

void centre_text(const char *text, int16_t y, const GFXfont *font = nullptr) {
  if (!text) return;
  display.setFont(font);
  int16_t x1, y1;
  uint16_t w, h;
  display.getTextBounds(text, 0, y, &x1, &y1, &w, &h);
  display.setCursor((EPD_W - static_cast<int16_t>(w)) / 2 - x1, y);
  display.print(text);
}

}  // namespace

namespace epd {

bool power_on() {
  if (!rail_up) {
    // a hold from the previous wake must be released before the pin obeys us again
    gpio_hold_dis(static_cast<gpio_num_t>(PIN_EPD_PWR));
    pinMode(PIN_EPD_PWR, OUTPUT);
    digitalWrite(PIN_EPD_PWR, HIGH);
    delay(10);
    rail_up = true;
  }
  return true;
}

void blit(const uint8_t *frame, bool full_refresh) {
  // Two bugs lived here until 2026-11-24 and both were invisible from the server
  // side (frames were served with 200 the whole time):
  //
  //  1. the display was never initialised on this path, so on any boot that
  //     did not first paint a message the driver talked to an unconfigured
  //     panel rail and a cold SPI bus;
  //  2. `writeImage(frame, 0, 0, EPD_W, EPD_H, false, false, false, false)`
  //     passes four bools where GxEPD2 1.6.9 takes three, so it silently bound
  //     to the *two-bitmap* overload: black plane = frame, colour plane = null,
  //     x = 0, y = 792, w = 272, h = false. Nothing was ever drawn.
  //
  // The pattern below is the one proven by epd_test on this exact panel: with a
  // full-height buffer `firstPage()` hands out `_buffer`, the drawing calls fill
  // it, and `nextPage()` writes it out and refreshes once.
  power_on();  // rail up, idempotent
  const bool partial = !full_refresh;
  init_once(partial);
  if (partial) {
    // whole-screen window, partial waveform: the controller compares and only
    // drives the pixels that actually differ — no black flash
    display.setPartialWindow(0, 0, EPD_W, EPD_H);
  } else {
    display.setFullWindow();
  }
  display.firstPage();
  do {
    display.fillScreen(GxEPD_WHITE);  // 1 = black on the wire, so start white
    display.drawBitmap(0, 0, frame, EPD_W, EPD_H, GxEPD_BLACK);
  } while (display.nextPage());
}

void power_off() {
  display.hibernate();
  digitalWrite(PIN_EPD_PWR, LOW);
  pinMode(PIN_EPD_PWR, INPUT);  // no leakage through the rail
  rail_up = false;
  initialised = false;
}

void keep_alive() {
  // No hibernate, no rail cut: the controller keeps both RAM planes, which is
  // exactly what a partial update needs on the next wake. It also means the
  // panel draws its idle current while the ESP32 sleeps, so this is only for
  // units on USB power.
  //
  // GPIO7 must be *held* through deep sleep, or the pin floats, the rail sags and
  // the controller loses the image — which would turn the next "partial" update
  // into garbage on the panel.
  gpio_hold_en(static_cast<gpio_num_t>(PIN_EPD_PWR));
  gpio_deep_sleep_hold_en();
}

void show_message(const char *line1, const char *line2, const char *line3) {
  power_on();
  init_once(false);  // a message is new content: full init, never the partial path
  display.setFullWindow();
  display.firstPage();
  do {
    display.fillScreen(GxEPD_WHITE);
    display.setFont(&FreeSansBold24pt7b);
    centre_text(line1, 110);
    display.setFont(&FreeSans12pt7b);
    centre_text(line2, 160);
    display.setFont(&FreeSans9pt7b);
    centre_text(line3, 196);
  } while (display.nextPage());
}

void show_code(const char *code, const char *hint) {
  power_on();
  init_once(false);
  display.setFullWindow();
  display.firstPage();
  do {
    display.fillScreen(GxEPD_WHITE);
    display.setFont(&FreeSans9pt7b);
    centre_text("Perron", 40);
    display.setFont(&FreeSansBold24pt7b);
    centre_text("Pair this board", 90);
    // the code: wide spacing, big glyphs, no ambiguity (no O/0/I/1)
    display.setFont(&FreeSansBold24pt7b);
    centre_text(code, 160);
    display.setFont(&FreeSans9pt7b);
    centre_text(hint, 210);
  } while (display.nextPage());
}

void show_low_battery(int percent, int millivolts) {
  power_on();
  init_once(false);
  display.setFullWindow();
  display.firstPage();
  do {
    display.fillScreen(GxEPD_WHITE);
    // a drawn battery, empty — legible from across the room, no font needed
    const int16_t w = 150, h = 70;
    int16_t x = (EPD_W - w) / 2 - 60, y = 40;
    display.drawRect(x, y, w, h, GxEPD_BLACK);
    display.drawRect(x, y, w, h, GxEPD_BLACK);
    display.fillRect(x + w, y + h / 3, 10, h / 3, GxEPD_BLACK);
    display.fillRect(x + 6, y + 6, (w - 12) * std::max(0, std::min(100, percent)) / 100, h - 12,
                     GxEPD_BLACK);

    display.setFont(&FreeSansBold24pt7b);
    centre_text("AKKU LEER", 150);
    display.setFont(&FreeSansBold24pt7b);
    centre_text(percent > 0 ? "BITTE EINSTECKEN" : "BITTE LADEN", 200);
    char detail[40];
    snprintf(detail, sizeof(detail), "%d%%  ·  %.2f V", percent, millivolts / 1000.0f);
    display.setFont(&FreeSans12pt7b);
    centre_text(detail, 240);
  } while (display.nextPage());
}

}  // namespace epd

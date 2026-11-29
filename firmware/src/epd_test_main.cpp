// Bring-up sketch for unit 01 — paints text, nothing else.
//
//   pio run -e epd_test -t upload
//   pio device monitor -e epd_test
//
// Purpose: prove three things in this order.
//   1. the panel rail (GPIO7) switches and the panel accepts SPI
//   2. the driver is GxEPD2_579_GDEY0579T93 and the rotation is right
//   3. the pin map in include/config.h matches this module
//
// If the panel stays blank but the serial log reaches "blit done", the pin map
// is wrong: change the PIN_EPD_* values in include/config.h and reflash.

#include <Arduino.h>
#include <Fonts/FreeSans12pt7b.h>
#include <Fonts/FreeSansBold24pt7b.h>
#include <GxEPD2_BW.h>
#include <SPI.h>

#include "config.h"

GxEPD2_BW<GxEPD2_579_GDEY0579T93, GxEPD2_579_GDEY0579T93::HEIGHT> display(
    GxEPD2_579_GDEY0579T93(PIN_EPD_CS, PIN_EPD_DC, PIN_EPD_RST, PIN_EPD_BUSY));

void setup() {
  Serial.begin(115200);
  delay(600);  // USB-CDC-less CH340 bridge needs a beat before the first print
  Serial.println();
  Serial.println(F("=== Perron epd_test ==="));
  Serial.printf("chip=%s cores=%d fw=%s\n", ESP.getChipModel(), ESP.getChipCores(),
                PERRON_FW_VERSION_DEFAULT);
  Serial.printf("flash=%u MB psram=%u MB heap=%u\n", ESP.getFlashChipSize() / (1024 * 1024),
                ESP.getPsramSize() / (1024 * 1024), ESP.getFreeHeap());
  Serial.printf("pins  pwr=%d sck=%d mosi=%d cs=%d dc=%d rst=%d busy=%d\n", PIN_EPD_PWR,
                PIN_EPD_SCK, PIN_EPD_MOSI, PIN_EPD_CS, PIN_EPD_DC, PIN_EPD_RST, PIN_EPD_BUSY);

  pinMode(PIN_EPD_PWR, OUTPUT);
  digitalWrite(PIN_EPD_PWR, HIGH);
  Serial.println(F("panel rail HIGH (3.3 V on the panel VCC)"));
  delay(50);

  SPI.begin(PIN_EPD_SCK, -1, PIN_EPD_MOSI, PIN_EPD_CS);
  display.init(115200, true, 2, false);
  Serial.println(F("display.init() returned -> SPI + driver are talking"));

  display.setRotation(0);
  display.setTextColor(GxEPD_BLACK);
  display.setFullWindow();
  display.firstPage();
  do {
    display.fillScreen(GxEPD_WHITE);
    display.setFont(&FreeSansBold24pt7b);
    display.setCursor(60, 110);
    display.print("Perron");
    display.setFont(&FreeSans12pt7b);
    display.setCursor(60, 160);
    display.print("unit 01 / 792x272 / epd_test");
    display.setCursor(60, 200);
    display.printf("%s  cpv %u MHz", ESP.getChipModel(), getCpuFrequencyMhz());
    // frame corners: if these are not where you expect, the rotation or the
    // offset is off, not the wiring
    display.drawRect(0, 0, EPD_W, EPD_H, GxEPD_BLACK);
  } while (display.nextPage());
  Serial.println(F("blit done — look at the panel"));

  display.hibernate();
  digitalWrite(PIN_EPD_PWR, LOW);
  pinMode(PIN_EPD_PWR, INPUT);
  Serial.println(F("panel hibernated, rail off"));
}

void loop() {
  static uint32_t n = 0;
  Serial.printf("alive %lu  heap %u\n", (unsigned long)++n, ESP.getFreeHeap());
  delay(2000);
}

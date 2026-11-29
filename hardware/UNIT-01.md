# Unit 01 — what actually arrived (2026-11-24)

Photos: `/tmp/perron_hw/` (extracted from `immich-20261124_143642.zip`).

## RESOLVED (2026-11-24, measured over USB)

| Question | Answer |
| --- | --- |
| USB | **yes** — USB-C → CH340C → `/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0`. No UART0 bridge needed, no dev board needed |
| MCU | **ESP32-S3 (QFN56) rev v0.2**, 338 KB RAM visible, **8 MB flash**, **8 MB embedded PSRAM** (`esptool flash-id`) |
| MAC | `b8:1f:3f:xx:xx:xx` |
| Partition table (factory) | nvs 0x9000/20K, otadata 0xe000/8K, app0 0x10000/**3 MB**, spiffs 0x310000/0.88 MB, coredump 0x3f0000 — **no OTA slot**, and `default_16MB.csv` would not fit |
| EPD pins | SCK 12, MOSI 11, **CS 45, DC 46, RES 47, BUSY 48** (from Elecrow's own `5.79_*/spi.h`) |
| Panel rail | **GPIO7 = panel power**, `5.79_PWR.ino`: "set the screen power pin high to turn on power" |
| Panel driver | UC8179 command set (`0x12` SWRESET, `0x22/0x20` activation, `0x91/0xC4/0xC5` partial RAM) → matches `GxEPD2_579_GDEY0579T93` |

`epd_test` flashed and ran: `_Update_Full : 1667000` µs, "blit done". RAM 14.1 %,
flash 9.3 %. The main firmware also builds for this target (30.9 % RAM /
29.0 % of the 3.19 MB OTA slot).

## Identified

| Part | Identification | Verdict |
| --- | --- | --- |
| Display | 5.79" e-paper HMI module, **792 × 272**, self-contained (MCU on board), back plate silk `YRD`, buttons `MENU` / `EXIT` / `BOOT` / `RESET`, microSD slot, pads `UART0` and `+ BAT −` on the bottom edge | **the right panel** — CrowPanel-class, same 2×10 GPIO header the plan assumes |
| Board A | generic 30-pin ESP32 devkit, CP2102, micro-USB | not needed for the product |
| Board B | `ZY-ESP32 WiFi+BT MODEL`, ESP32-WROOM-32, CH340C, micro-USB, 30-pin | **use as USB-UART programmer** |
| Board C/D | 2 × Raspberry Pi Pico W (`RP2-B2`) | unrelated |

~~No USB connector anywhere on the display module~~ — wrong, the USB-C sits on the
other edge; it was out of frame. The `UART0` pads are only a fallback.

## Consequence for the firmware

The pin remap advice for a bare ESP32-WROOM board **does not apply**: the display
carries its own ESP32-S3, so `firmware/platformio.ini`
(`board = esp32-s3-devkitc-1`) and the pin map in `include/config.h` stay as they
are — they still need verifying against this unit, nothing more.

## Header labels as photographed (rotated silkscreen, may be misread)

```
outer row:  IO3  IO5  IO7  IO9  IO12  GND  GND  GND  GND
inner row:  IO8  IO4  IO6  IO10 IO20  IO38 3V3  3V3  3V3  3V3
```

This does **not** match the 2×10 map in `docs/BATTERY_DIVIDER.md` §2
(`IO3 IO9 IO15 IO17 IO19 IO21 / GND×4 / 3V3×4 / IO38 IO20 IO18 IO16 IO14 IO8`),
so that document's *pad numbers* must not be trusted for this unit. The divider
circuit itself is still valid.

## Still open

1. Which MCU is under the back cover (expect `ESP32-S3-WROOM-1-N8R8`)? Flash size
   decides the partition table (`default_16MB.csv` vs a 4 MB OTA table).
2. Exact `UART0` pad order (`3V3 / TX / RX / GND`?) — confirm by continuity to the
   module, not by assumption.
3. Is one of the header `3V3` pads a safe power **input**? Check with a meter.
4. Panel driver pins (SCK/MOSI/CS/DC/RST/BUSY) and the `GPIO7` rail — verify
   against the board, do not trust `config.h` guesses.

## Flash-without-USB wiring (draft, unverified)

```
ZY-ESP32 (USB to laptop)          display UART0 / header
3V3  ────────────────────────────► 3V3      (never 5 V)
GND  ────────────────────────────► GND
GPIO1 (TX) ──────────────────────► RX
GPIO3 (RX) ◄─────────────────────  TX
EN → GND   (hold the bridge's own ESP32 in reset so it stops driving TX)
```

Hold the display's `BOOT` while `esptool` starts, release after "Connecting…".
Never power the module from the 5 V pin of the devkit — the header only carries
3.3 V logic and no 5 V rail is exposed.

### PSRAM is octal (verified 2026-11-24)

The 8 MB PSRAM answers only in OPI mode: with the quad default the core logs
`E psram: PSRAM ID read error: 0x00ffffff` at every boot. `platformio.ini` now
sets `board_build.arduino.memory_type = qio_opi`; boot log is clean. Nothing
allocates from PSRAM today — the 26 928-byte frame buffer is static DRAM.


### Battery sensing does NOT exist on this module (2026-11-29)

Read out of Elecrow's schematic (`crow579.sch`, net by net):

* the `BAT` net reaches only the battery connector **B1**, the PMOS power path
  **Q3**, a diode **D3**, the charger **U6 = TP4054 (DFN8_4054A: VCC/BAT/GND/PROG)**,
  the caps C5/C6 and the `+ BAT −` pad **P5**;
* the charger's CHRG/STDBY pins are **not wired** to any GPIO;
* there is no divider, no fuel gauge, and no ADC net anywhere near the battery.

So `PIN_BATTERY_ADC` measured nothing: GPIO3 is a bare header pad (U5/P28) that
floats at ~3.06 V, and the firmware's ×2 turned that into the nonsense 6.12 V the
dashboard showed. `docs/BATTERY_DIVIDER.md` assumed a divider this board does not
have. The firmware now reports "unknown" (`PIN_BATTERY_ADC = -1`).

**To get a real reading, two resistors:** from `+ BAT` to GND, two equal values
(100 kΩ/100 kΩ is fine, ~0.04 mA drain), midpoint to the **GPIO3** pad on the top
header — then set `PIN_BATTERY_ADC = 3`. The firmware doubles the pin, so a 4.2 V
cell reads 2.1 V, well inside the ADC range. After that, `batcal` can be trimmed
against a multimeter (default 1.00).

### Buttons — pins verified from the schematic (2026-11-24)

Back plate: `MENU` / `EXIT` / `BOOT` / `RESET`. Read out of Elecrow's own Eagle
schematic (`Eagle_SCH&PCB/CrowPanel-ESP32-Display-5.79E-Inch/*.sch`, net by net,
then confirmed on the board by the boot log):

| Button | Net | GPIO | Pull-up |
| --- | --- | --- | --- |
| MENU  | `IO2_MENU` | **2** | R27 4.7 kΩ |
| EXIT  | `IO1_EXIT` | **1** | R28 4.7 kΩ |
| UP    | `IO6_UP`   | 6 | R29 4.7 kΩ |
| DOWN  | `IO4_DOWN` | 4 | R30 4.7 kΩ |
| BOOT  | `BOOT`     | 0 | strap, **not** a user button |
| RESET | `EN_RESET` | — | hardware reset |

All four are active-LOW against the external pull-up, so `INPUT_PULLUP` on top is
harmless and an untouched pin reads HIGH. Measured idle on unit 01:
`[perron] buttons MENU=1 EXIT=1`.

The firmware used to assume `PIN_BTN_A = 0` and `PIN_BTN_B = 14` — a guess. GPIO0
is the **BOOT strap**, so holding it through a reset entered the ROM loader
instead of the app, which is why the documented 5 s/10 s hold never worked.
Now: 5 s hold on MENU or EXIT reopens the captive portal **keeping the device
token** (the on-site way to join a new Wi-Fi network), 10 s wipes NVS.

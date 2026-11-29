# Battery divider

> [!danger] This board has no divider (verified 2026-11-29, Elecrow schematic)
> The `BAT` net touches only the battery connector, the PMOS power path, a diode,
> the TP4054 charger and the `+ BAT −` pad — there is **no** sense divider and no
> fuel gauge. The layout described below is a **modification you would have to
> solder** (two 100 kΩ resistors, midpoint to GPIO3), not something the module
> ships with. Until then the firmware reports no battery voltage at all.


> **Unit 01 caveat (2026-11-24):** this module is a 5.79" CrowPanel-class board
> with USB-C and an ESP32-S3R8, not the exact unit this doc was written against.
> Confirmed on the real board: panel SPI is SCK 12 / MOSI 11 / CS 45 / DC 46 /
> RES 47 / BUSY 48, panel power is GPIO7, and the 2×10 header silkscreen reads
> `IO3 IO5 IO7 IO9 IO12 · GND×4` / `IO8 IO4 IO6 IO10 IO20 IO38 · 3V3×4` — which
> is **not** the pad map in §2 below. Check the pads with a meter before trusting
> the numbers; the divider circuit itself is unaffected. See `hardware/UNIT-01.md`.

Goal: let the firmware report the LiPo voltage so the board can show
`▲ 3.87 V` in the footer and the web UI can warn you before a dead board.

The CrowPanel has **no** battery-sense circuit. It has a free ADC pin on the
2×10 GPIO header, so it is a 2-resistor + 1-capacitor job.

---

## 1. Parts

| Qty | Part | Note |
| --- | --- | --- |
| 1 | Resistor **100 kΩ, 1 %**, 0.25 W | R1 (upper leg) |
| 1 | Resistor **100 kΩ, 1 %**, 0.25 W | R2 (lower leg) |
| 1 | Capacitor **100 nF**, 25 V, X7R | across R2, kills ADC noise |
| 1 | 15 × 10 mm piece of perfboard | or solder it inline in heat-shrink |
| 3 | 10 cm wires, 26–28 AWG, silicone | BAT+, GPIO3, GND |
| 1 | option: 4.7 kΩ resistor in series to the ADC pin | cheap insurance for the pin |

Why 100 k / 100 k: 4.2 V × 100k/(100k+100k) = **2.1 V** — safely inside the
ESP32-S3's 3.3 V / 12 dB attenuation range, and it only drains
4.2 V / 200 kΩ ≈ **21 µA** (that is 0.02 % of your 1000 mAh per day).

## 2. Where the pins are

The 2×10 header (`U5`) is the big IDC-style header on the board. Pad numbers
and functions, taken from Elecrow's Eagle file:

```
  pad  1 = IO3    ◄── ADC1_CH2  ── our sense input
  pad  2 = IO9        pad 11..14 = 3V3 (4 pads)
  pad  3 = IO15       pad 15 = IO38
  pad  4 = IO17       pad 16 = IO20
  pad  5 = IO19       pad 17 = IO18
  pad  6 = IO21       pad 18 = IO16
  pad  7 = GND    ◄── our ground
  pad  8 = GND        pad 19 = IO14
  pad  9 = GND        pad 20 = IO8
  pad 10 = GND
```

`IO3` (pad 1) and `GND` (pad 7) sit on the **same row**, ~15 mm apart —
that is where the divider goes. IO2/4/5/6/7 are taken by the buttons and the
rotary encoder, IO1/2 by MENU/EXIT, IO10–13/39/40 by the microSD slot, and
IO11–20 are unusable for the ADC while Wi-Fi is on (ADC2 conflict). So **IO3**.
IO9 would also work if IO3 is somehow taken; change `PIN_BATTERY_ADC` then.

BAT+ is the **red** pad of the `BAT` JST-SH connector at the bottom right of the
board (silk `B1`).

## 3. Schematic

```
   BAT+ (red, B1) ─────[ R1 100k ]────┬──────────────► IO3  (pad 1)
                                      │
                                  [ C 100nF ]      (optional 4.7k in series
                                      │             between this node and IO3)
   GND (pad 7) ───────────────────────┴──────────────► GND
                        [ R2 100k ]
                             │
                            GND
```

i.e. R1 from BAT+ to the sense node, R2 from the sense node to GND, C across R2,
sense node to IO3.

## 4. Build order (10 minutes)

1. **Unplug the battery.** Nothing gets soldered with the cell connected.
2. Solder R1 and R2 onto the perfboard in series (end to end), with the middle
   junction on its own pad.
3. Solder the capacitor across R2 (it is not polarised, orientation free).
4. Solder the three wires: BAT+ → R1 free end, GND → R2 free end, IO3 → middle
   junction.
5. Heat-shrink the board, leave ~8 mm of wire at each end.
6. Tin + solder the free ends: BAT+ pad of `B1`, header pad 7 (GND), header
   pad 1 (IO3). Use a fine tip, 320 °C, 2 s per joint. Keep the wire clear of
   the display ribbon.
7. Re-check with a multimeter **before** plugging the battery: BAT+ to GND
   should read the cell voltage on one side and *half* of it at the node.
8. Plug the battery back in, then measure at the node again while charging:
   must stay below 2.2 V.

## 5. Firmware side

```c
#define PIN_BATTERY_ADC 3
// 12 dB attenuation, ~0..3.1 V; 16 slow samples, median
adc_oneshot_chan_cfg_t cfg = {.atten = ADC_ATTEN_DB_12, .bitwidth = 12};
// vbat_mv = median(mV) * 2 * BATTERY_CAL      // BATTERY_CAL starts at 1.0
```

Calibration (30 seconds, once per device): read the ADC value, measure the same
cell with a multimeter, set `BATTERY_CAL = v_meter / v_adc`. Store it in the
device config (`battery_cal`), not in firmware, so both boards can share a build.

Report it in the heartbeat → the web UI shows voltage + a "good / low / charge me"
state, and the device footer shows `▲ 3.87 V`.

LiPo→percent mapping the backend uses (rest voltage, no load):

| mV | 4200 | 4100 | 4000 | 3900 | 3800 | 3700 | 3600 | 3500 | 3400 | ≤3300 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| % | 100 | 92 | 80 | 68 | 55 | 42 | 28 | 15 | 6 | 0 |

Note this only works while the battery is *not* charging (USB plugged in pulls
the reading up to ~4.2 V). Keep the divider permanently connected — 21 µA is
irrelevant next to the 20 µA deep-sleep draw.

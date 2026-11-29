# Perron firmware

ESP32-S3 firmware for the Elecrow CrowPanel 5.79" (792 × 272 e-paper). It does
**not render**: it fetches a 26 928-byte 1-bit frame, blits it, sends a
heartbeat, and deep-sleeps for as long as the server tells it to.

```
boot → wake reason → load NVS → Wi-Fi → frame (If-None-Match) → blit → heartbeat → sleep
                                    ↘ no Wi-Fi  → captive portal (password on the panel)
                                    ↘ no token  → enroll → 8-char code on the panel → poll
```

## Status

| Piece | State |
| --- | --- |
| state machine, NVS schema, API contract | **compiles** (`pio run`, ESP32-S3, 30.9 % RAM / 14.7 % flash); not yet run on hardware |
| GxEPD2 driver choice (`GxEPD2_579_GDEY0579T93`) | confirmed to exist in GxEPD2 `src/gdey/`; not yet run on the panel |
| **SPI pin map** (`config.h`) | **unverified** — confirm against `hardware/ref/board.brd` at bring-up |
| captive portal | written; needs a phone test |
| battery divider | `docs/BATTERY_DIVIDER.md`, solder first, then check `battery_cal` |
| OTA | not implemented (v2) |

Nothing here has touched hardware yet. Treat every pin as a hypothesis until
`pio device monitor` says otherwise. The build was verified with
`-DPERRON_TLS_INSECURE=1`; a normal build fails on purpose until the root
certificate is pasted in.

## Build

```bash
cd firmware
pio run                     # compile
pio run -t upload           # flash over USB-C
pio device monitor          # 115200 baud
```

The build **fails until you paste the certificate** into `src/certs.cpp`
(see the comment there). That is deliberate.

## Files

| File | Purpose |
| --- | --- |
| `src/main.cpp` | wake → frame → blit → heartbeat → sleep, button holds, battery ADC |
| `src/epd.{h,cpp}` | GPIO7 rail, GxEPD2 init, 1-bit blit, hibernate, setup screens |
| `src/api.{h,cpp}` | TLS client, ETag/304, `X-Next-Wake`, enroll/poll/heartbeat |
| `src/net.{h,cpp}` | NVS config, Wi-Fi connect, SoftAP + captive portal |

**Bench Wi-Fi shortcut:** `include/config.h` includes `wifi_dev.h` if it exists
(`__has_include`). That file is a symlink to `~/.config/perron/wifi_dev.h` (mode 600,
outside this repo) holding `PERRON_WIFI_SSID` / `PERRON_WIFI_PASS`. When NVS has
no credentials, `netcfg::load()` uses them, so a bench unit joins a known network
without the portal. NVS always wins — a network entered through the portal is
never overwritten by a reflash. Remove the symlink for production units.
| `src/enroll.{h,cpp}` | pairing loop, token storage (delivered once) |
| `src/certs.cpp` | ISRG Root X1 pin |
| `include/config.h` | pins, sizes, sleep bounds, server default |

## What the board sends

Every wake is the same two requests on one TLS session:

```
GET  /api/v1/device/frame?page=<id>
     Authorization: Bearer <token>
     If-None-Match: "<etag from RTC memory>"
  → 200  26 928 bytes, X-Next-Wake, X-Frame-Kind: full|partial, ETag
  → 304  nothing to paint (most wakes)
POST /api/v1/device/heartbeat
     {battery_mv, rssi, fw_version, wake_reason, frame_etag, config_version}
  → {config_version, config_changed, next_wake_s, pages, locale}
```

The ETag survives deep sleep in `RTC_DATA_ATTR`, so after the first frame most
wakes cost one 304 instead of 27 KB — that is roughly a 4× battery win.

## Offline behaviour

* 1–2 failed wakes: draw nothing. The old frame is still on the panel and is
  better than an apology.
* 3+ failed wakes: draw an "Offline" screen with the last error so you know the
  board is stale rather than showing 20-minute-old trains as if they were live.
* Unpaired/revoked (`401`): clear the token, show "Unpaired", sleep 5 min so a
  human can notice.

## Bring-up checklist (T-070/T-071)

Done on unit 01, 2026-11-24: 1–5 verified on the real panel.

1. ✅ `pio run -t upload`, open the monitor, confirm the chip and flash size
   (ESP32-S3 rev v0.2, 8 MB flash, **octal** PSRAM → `memory_type = qio_opi`).
2. ✅ Panel rail GPIO7 high, then low + `hibernate()` before deep sleep.
3. ✅ Pins confirmed from Elecrow's own 5.79 sources (SCK 12, MOSI 11, CS 45,
   DC 46, RES 47, BUSY 48).
4. ✅ Text renders the right way up, no shift.
5. ✅ A server frame blits and matches `/preview.png`.
6. ⏳ Disconnect Wi-Fi mid-wake: the board must sleep, not hang (>20 s = bug).
6b. ✅ Buttons: MENU=GPIO2, EXIT=GPIO1, UP=6, DOWN=4, all active-LOW with 4.7 kΩ
    pull-ups (Eagle schematic). Idle reads HIGH, measured in the boot log.
    ⏳ Press-test pending: 5 s = portal (token kept), 10 s = factory reset.
7. ⏳ Measure: sleep current (<50 µA expected), wake duration, mAh per wake.

**Watch the sleep value in the log.** It reveals the header bug below: if a page
that should wake every 60 s reports `sleep=120s`, the ETag/next-wake headers are
not reaching the firmware.

> [!warning] `HTTPClient` only stores headers you register
> `http.header("ETag")` returns `""` unless the key was passed to
> `collectHeaders()` — the core keeps only `Location`, `Set-Cookie` and
> `Transfer-Encoding` for itself. That silently disabled the whole
> 304 optimisation (a full 27 KB download + repaint on every wake) and pinned the
> sleep to the 120 s fallback until `collect_response_headers()` was added to
> every client in `src/api.cpp`.
>
> Regression check: `scripts/check_device_api.py` (enrol → claim → signed frame →
> **304 with 0 bytes** → unsigned 401) from the repo root.

# Project Specification: Live U-Bahn E-Ink Departure Board

> **Target Audience:** AI Coding / Hardware Agent  
> **Goal:** Build firmware for a battery-powered, ultra-wide e-ink transit departure board that displays live U-Bahn arrival times over Wi-Fi.

---

## 1. Hardware Bill of Materials (BOM)

| Component | Model / Spec | Notes |
| :--- | :--- | :--- |
| **Display + MCU** | **Elecrow CrowPanel E-Paper HMI 5.79"** | 792 × 272 px, Monochrome (B&W), supports partial & fast refresh. Includes an **onboard Wi-Fi ESP32-S3-WROOM-1** (8 MB Flash, 8 MB PSRAM). |
| **Battery** | **LaskaKit LiPol 902545** | 3.7V, 1000 mAh, pre-terminated with **JST-SH 1.0 mm 2-pin** connector. |
| **Cable** | USB-C **data** cable | Used for flashing firmware and charging the LiPo via the board's built-in charger. |

### Agent Note on ESP Model Detection
The user noted they are unsure of the exact ESP chip variant beyond it having **Wi-Fi**.
* **Expected chip:** The Elecrow CrowPanel 5.79" ships with an integrated **ESP32-S3-WROOM-1** (Wi-Fi + BLE).
* **Verification step:** Before locking in `platformio.ini` or board definitions, run `esptool.py chip_id` (or inspect the connected USB serial device) to confirm the exact chip model, flash size, and PSRAM availability.

---

## 2. Hardware Assembly & Safety Checklist (User / Pre-Flight)

1. **CRITICAL — Verify Battery Polarity:** Before plugging the LaskaKit LiPol 902545 into the CrowPanel's `BAT` socket, visually confirm that **red (`+`)** aligns with `+` and **black (`-`)** aligns with `-` on the PCB. JST-SH 1.0 cables do not have a universal wire order; reversed polarity will destroy the onboard charging IC. If swapped, lift the plastic retaining tabs with a needle and swap the two pins.
2. **Mount Battery:** Attach the 902545 cell to the back of the board with double-sided foam tape, keeping it clear of the ESP32-S3 PCB Wi-Fi antenna at the edge of the module.
3. **Initial Charge:** Connect USB-C to top up the battery before unplugging for battery-only testing.

---

## 3. Hardware Quirks & Pinout (CrowPanel 5.79" ESP32-S3)

* **Display Power Gate (`GPIO 7`):** The e-ink panel's power rail is switched via `GPIO 7`. Firmware **must** set `GPIO 7` to `OUTPUT` and pull it `HIGH` before initializing the display driver. Pull `GPIO 7` `LOW` before entering deep sleep.
* **Dual-Chip Display Controller (`2× SSD1683`):** Because the panel is 792 px wide, it uses two cascaded SSD1683 chips (split at `x = 396`). Use **`GxEPD2`** with the **`GxEPD2_579_GDEY0579T93`** class so the seam is handled automatically.
* **Onboard Physical Controls (Active `LOW` with internal pull-ups):**
  * **Menu Button:** `GPIO 2`
  * **Exit Button:** `GPIO 1`
  * **Rotary Dial:** `GPIO 6` (Up), `GPIO 4` (Down), `GPIO 5` (Press)

---

## 4. Software Architecture

### Recommended Approach: Standalone ESP32 (PlatformIO / Arduino)
* **Framework:** Arduino (via PlatformIO recommended)
* **Board Target:** `esp32-s3-devkitc-1` / `ESP32S3 Dev Module` (verify via `esptool.py`)
* **Partition Scheme:** `huge_app.csv` (3 MB App / 1 MB SPIFFS)
* **Core Libraries:**
  * `zinggjm/GxEPD2` (and `adafruit/Adafruit GFX Library`)
  * `bblanchon/ArduinoJson` (v7+)
  * Built-in `WiFi.h`, `WiFiClientSecure.h`, `HTTPClient.h`

*(Optional Alternative: If the user prefers HTML/CSS rendering later, the ESP32 can be switched to a "dumb display" client that fetches a pre-rendered 792 × 272 1-bit BMP/PNG from a local server.)*

---

## 5. Transit API Integration (Wiener Linien OGD Realtime)

* **Endpoint:**
  ```text
  https://www.wienerlinien.at/ogd_realtime/monitor?stopId=<ID1>&stopId=<ID2>
  ```
* **Finding `stopId`:** Look up platform `RBL_NUMMER` values in the official Wiener Linien OGD CSVs (`wienerlinien-ogd-haltepunkte.csv` / `wienerlinien-ogd-steige.csv` from `data.gv.at`).
* **Fair-Use Polling:** Do not poll faster than once every 15 seconds. Target **60 seconds** during active hours.
* **Memory-Efficient Parsing:** Use an `ArduinoJson` **filter document** to extract only required fields:
  * `data.monitors[].lines[].name` — Line badge (e.g., `U1`, `U3`, `U6`)
  * `data.monitors[].lines[].towards` — Destination text (e.g., `Ottakring`, `Leopoldau`)
  * `data.monitors[].lines[].departures.departure[].departureTime.countdown` — Minutes until arrival
  * `data.trafficInfos[].title` *(optional)* — Disruption alert ticker

---

## 6. UI Layout & Refresh Strategy (792 × 272, 1-Bit Monochrome)

### Visual Layout
Design for crisp 1-bit high contrast (pure black and pure white only; avoid thin fonts):
* **Rows (2–4 departures visible):**
  * **Left Column (`x: 10–90`):** Solid black rounded rectangle with bold white text for the line badge (`U3`).
  * **Middle Column (`x: 110–560`):** Destination name in a bold sans-serif or crisp dot-matrix font.
  * **Right Column (`x: 580–780`):** Next two departure countdowns in large bold numerals (e.g., `2'  7'`).
* **Bottom Status Strip (`y: 240–272`):** Thin 1–2 px horizontal divider, last-updated timestamp, Wi-Fi/battery indicator, or short disruption message.

### Refresh Logic
* **Normal Update (every 60s):** Use **partial refresh** to avoid full-screen flashing.
* **Anti-Ghosting (every 15–30 updates):** Track refresh count in `RTC_DATA_ATTR` memory; trigger a **full refresh** every 15–30 cycles to clear ghosting.

---

## 7. Power Management (1000 mAh LiPo Optimization)

1. **Active Cycle:** Boot → Pull `GPIO 7` `HIGH` → Connect Wi-Fi (use static IP or fast reconnect if possible) → Fetch & parse JSON → Partial/Full display update → `display.hibernate()` → Pull `GPIO 7` `LOW` → Disconnect Wi-Fi → `esp_deep_sleep_start()`.
2. **Daytime Sleep:** 60 seconds between wakeups.
3. **Nighttime Deep Sleep:** Sync clock via NTP or API response timestamp. Between **00:30 and 06:00** (configurable), sleep in 1-hour intervals without refreshing the screen or hitting the API.
4. **Manual Wake / Controls:** Configure `GPIO 1` / `GPIO 2` (or rotary dial) as ext1 wakeup or active-mode controls to force an immediate refresh or switch between preset station groups.

---

## 8. Agent Implementation Roadmap

- [ ] **Phase 1 — Environment & Hardware Verification**
  - Detect connected ESP chip via `esptool.py` and scaffold `platformio.ini`.
  - Create `secrets.h.example` (Wi-Fi SSID, password, list of `stopId`s, timezone/night-sleep hours).
- [ ] **Phase 2 — Display Bring-Up**
  - Implement `GPIO 7` power-rail control and `GxEPD2_579_GDEY0579T93` initialization.
  - Render a test pattern spanning `x = 396` to confirm zero seam misalignment between the two SSD1683 drivers.
- [ ] **Phase 3 — API Client & Parser**
  - Implement HTTPS GET to Wiener Linien OGD endpoint with `ArduinoJson` filtering and graceful error handling (e.g., Wi-Fi timeout or empty departures).
- [ ] **Phase 4 — UI Renderer**
  - Build the 3-column departure layout + bottom status bar using bold `Adafruit_GFX` fonts.
  - Implement `RTC_DATA_ATTR` partial/full refresh counter.
- [ ] **Phase 5 — Deep Sleep & Controls**
  - Add `display.hibernate()`, `GPIO 7` shutdown, 60s daytime sleep, and nighttime sleep schedule.
  - Wire up side buttons / rotary dial for manual refresh or station switching.

---

## 9. Acceptance & Validation Checklist

- [ ] **Battery Boot:** Device boots and updates cleanly on the 1000 mAh LiPo without USB-C attached.
- [ ] **Seam Integrity:** Characters crossing the horizontal center (`x = 396`) align cleanly with no gap or vertical shift.
- [ ] **Ghosting Control:** After 15 partial updates, a full refresh restores a clean white background.
- [ ] **Sleep Power:** Display power (`GPIO 7`) drops `LOW` and Wi-Fi disconnects cleanly between 60-second updates.
- [ ] **Error Resilience:** Temporary Wi-Fi loss displays a subtle status indicator in the bottom bar and retries on the next wake cycle without hanging.
# Stops — how stations are configured (and what is already verified)

## The short answer

**You pick stations in the web app. Nothing is hardcoded, ever.** The device
knows zero station names; it asks the backend for "page 0" and gets a frame.
Adding, removing or switching a station is a config edit → `config_version`
bumps → the device notices on its next heartbeat (≤ its current wake interval,
i.e. 30 s … 2 min) and re-fetches the frame.

Where you type it:

```
/devices/{id} → page "Wien" → widget transit.monitor → [ + Watch ]
   search "Nestroyplatz"  → results:  Nestroyplatz U (Wien, DIVA 60200916)
   → tick lines ☑ U1   ☐ N25      → direction: ◉ any  ○ towards Oberlaa
   → rows: 3                      → Save
```

Search works against a local copy of the OGD stop list (5 125 stops), so it
works even when the realtime API is down. ÖBB and Salzburg searches go to their
own adapter (`docs/DATA_SOURCES.md`).

## The one real gotcha: DIVA ≠ stopId

`monitor?stopId=` wants the **RBL platform number**, *not* the DIVA station
number. Verified live on 2026-11-20 01:51:

| what you pass | result |
| --- | --- |
| `stopId=60200916` (DIVA, one per station) | `{"monitors": []}` — silently empty |
| `stopId=5708` (RBL, one per platform) | N25 → Kai, `countdown: 20`, `timeReal` ✅ |

In `wienerlinien-ogd-haltepunkte.csv` the confusingly named **`StopID` column is
the RBL**, and `DIVA` is the station. One station = N platforms = N RBLs:

```
2395;60200916;Nestroyplatz U;Wien;…   ← RBL 2395, DIVA 60200916
4114;60200916;Nestroyplatz;Wien;…
4115;60200916;Nestroyplatz;Wien;…
5708;60200916;Nestroyplatz;Wien;…     ← N25 night bus, verified live
5709;60200916;Nestroyplatz;Wien;…     ← N25 night bus, verified live
```

So the UI works with **stations** (DIVA) and the backend expands them to **all
their platforms** (RBL) — you never see an RBL number unless you ask for it.

## Self-learning platform map

The OGD stop list has no line information per platform, and the realtime API
returns nothing for an unknown/closed platform. Chicken-and-egg, solved by
observation instead of a magic table:

1. user picks station *Nestroyplatz U* → we take its N RBLs;
2. each poll stores `(rbl → {observed line names, type})` in `platform_lines`;
3. after one active hour the map is complete, and the UI can show
   "RBL 5708 · N25 · night bus" and filter rows *before* they are rendered.

Practical consequence: **a newly added U1 station may look empty until trains
run.** At 01:50 the U1 platforms at Nestroyplatz return zero monitors because
the U-Bahn is closed — that is not a bug, and the frame says
`kein Betrieb` / `no service` instead of looking broken.

## Verified seed — Nestroyplatz

`data/seed/nestroyplatz.json` (used to pre-fill the picker and as the default
page for first boot):

| field | value |
| --- | --- |
| name | Nestroyplatz U |
| DIVA | 60200916 |
| coordinates | 48.2148, 16.3842 |
| platform RBLs | 2395, 4114, 4115, 5708, 5709 |
| lines observed | N25 (night bus, both directions) — confirmed live |
| lines expected | U1 (both directions) — *confirm in daytime* |
| sample payload | `tests/fixtures/wl_nestroyplatz_night.json` |

That fixture is a real response and is what M1's adapter tests run against, so
the parser is developed offline and deterministically.

## Adding stations later (checklist for the UI, ~30 s each)

- [ ] Wien: search the station name, tick the lines you care about, save.
- [ ] ÖBB *(v2)*: search e.g. Wien Hbf, tick `RJ/RJX/S3/S7` or leave empty = all
      lines. Blocked until the ÖBB realtime decision in `docs/EXTENDING.md`.
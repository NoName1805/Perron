# Perron — case

Two generations live here:

| file | what |
| --- | --- |
| `perron_case.scad` (v0.3) | screw-together bezel + shell, desk stand, back-button tappets. Kept for reference |
| **`perron_case_v2.scad`** | **current**: clean box, no stand, no wall mount, **no screws**, slide-in bezel, USB-C + battery cut-outs, reachable side buttons |

## v2 design (2026-11-25)

* **Slide-in, no screws.** The bezel's two rails drop into grooves in the tray and
  a friction detent holds it. Push the bezel up 3 mm to open the case.
* **USB-C**: 14 × 8 mm opening on the bottom edge **plus a 4 mm relief** for the
  cable overmold — v0.3 had no opening at all, so the cased board could not be
  powered.
* **Battery**: 10 × 7 mm opening left of the USB-C and a 26 × 12 mm pocket behind
  it, because the JST plug sits on the bottom edge and the cable has to bend.
* **Buttons**: the two side buttons (MENU = GPIO2, EXIT = GPIO1) get a 7 × 14 mm
  opening and the wall is thinned to 1.2 mm around them with a 45° lead-in, so a
  fingertip works. They are wired to switch pages (short press = next page).
* **No back-button mechanism.** The module's two rear membrane buttons are not
  used: they never stayed attached to a printed tappet, and reset/pairing are
  reachable from the front buttons.

## Printing

* 0.4 nozzle, 0.16–0.2 mm layers, 4 perimeters, 15 % gyroid, PETG or ASA.
* Every part prints flat on its back face — **no supports**.
* **Bambu Lab A1 (256 × 256 × 256): fits comfortably.** The largest part is about
  180 × 75 × 26 mm. An A1 **mini** (180 × 180) is too small for the tray at that
  orientation — print on the A1, or split the tray along X.

## Battery: LaskaKit LiPol 902545 (1000 mAh)

The size code is the spec: **9.0 mm thick × 25 mm wide × 45 mm long**, JST-SH 1.0
plug. `cell_d`/`cell_w`/`cell_h` are set to that, so the tray is **25.4 mm** deep:

```
back wall 2.4 + chamber 10.5 (cell 9 + 1.5 air) + module 9.7 + bezel lip 1.6 + 1.2 slack
```

The module is pushed forward and held by the bezel; the cell sits behind it, held
by two symmetric ribs (1.2 mm off each side) on a 1 mm pad. Set
`with_battery = false` for the 14.9 mm thin body if the cell ever moves outside.

**JST-SH 1.0 is small** (2 pins, ~4 × 3 mm), so the battery opening is 6 × 5 mm,
not the 10 × 7 the first draft allowed. If the board turns out to have a JST-PH
2.0 socket (~7 mm), set `bat_w = 9` — it is one parameter.

## Rendered (OpenSCAD 2021.01, 2026-11-25)

`stl_v2/` holds freshly exported parts. Measured bounding boxes:

| part | size (mm) | note |
| --- | --- | --- |
| `tray.stl` | **173.8 × 62.8 × 25.4** | back shell, module pocket, battery chamber, USB-C + battery openings |
| `bezel.stl` | **174.4 × 62.8 × 3.5** | front frame + window + slide rails + detent |
| `dryfit.stl` | both side by side | print this first (~25 min) |

**Bambu Lab A1 (256³) and even an A1 mini (180 × 180) both fit** — the longest
dimension is 174.4 mm. Print flat on the back face, 0.2 mm layers, 4 perimeters,
15 % gyroid, no supports. PETG or ASA.

Still to check by hand: press-fit of the module (0.4 mm/side clearance), rail
sliding (0.25 mm slop), and whether a fingertip really reaches the two side
buttons through the 1.2 mm wall with the 45° lead-in.

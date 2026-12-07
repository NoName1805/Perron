# Perron — case

Two generations live here:

| file | what |
| --- | --- |
| `perron_case.scad` (v0.3) | screw-together bezel + shell, desk stand, back-button tappets. Kept for reference |
| `perron_case_v2.scad` | slide-in bezel, USB-C cut-out — **no room for the battery plug**, bezel rails not held in Z |
| **`perron_case_v3.scad`** | **current**: battery behind the module, 8 mm cable gallery along the USB edge, USB-C tunnel, dovetail bezel with snap latch, no screws |

## v3 design (2026-11-30)

Why v2 had to go: the JST-SH battery plug sits in the bottom edge next to the USB-C
and sticks out ~4 mm, but v2 kept the module 0.4 mm from that wall — its "cable
pocket" was cut inside the module's own footprint, so it added no space.

* **Cable gallery**: the bottom wall sits 8 mm (`gal`) away from the module over the
  full length, from the floor to the bezel. The plug, the lead's bend and ~2 cm of
  spare lead live there. Two end fins and the USB-C boss hold the module's edge so
  it cannot drop into the gallery.
* **Battery behind the module**: bay 26 × 46.5 × 9.8 mm for the 902545 cell
  (45 × 25 × 9), long side vertical, at the **left end** (x −79…−53) right beside
  the BAT socket; its lead end is open into the gallery. 1.5 mm of air between the
  bay and the module's back plate clears the screw heads and the GPIO header stub.
* **USB-C**: 12.8 × 9.2 mm tunnel (full module height, because the socket's depth
  position is not published) through the boss and wall, 11 mm long, flared mouth.
  Fits a normal cable overmold.
* **No screws — dovetail bezel**: undercut grooves in both long walls (0.4 mm at the
  front, 1.4 mm at the back → 0.8 mm hold per side after 0.2 mm slop). The bezel
  slides in from the **left** end; a flexing tab with a ridge clicks into a dimple in
  the left end wall. **Open**: thumb against the window's right edge, push left.
* **Right end**: 38 mm U-notch, open to the front, over MENU / dial / EXIT (the dial
  knob sticks out ~1.9 mm, so a closed wall would block dropping the module in).
* **Module seat**: perimeter ledges with reliefs for the 4 corner screw heads and a
  gap under the GPIO header; inner ribs stop short of the back plate.
* **Outer size 175.0 × 72.0 × 25.3 mm**. Fits a Bambu A1 and A1 mini.

### Where the numbers come from (2026-11-30)

Measured from Elecrow's DIS08792E *hardware overview* drawing (167.91 × 56.94 mm
dimension line, 3.70 px/mm) and the back-plate product photo. Front view, X = 0 at
the module centre:

| feature | position |
| --- | --- |
| USB-C | bottom edge, 47.2 mm from the left end → `usb_x = -36.9` |
| BAT (JST-SH 1.0, side entry) | bottom edge, 31.3 mm from the left end → x −52.8, **left** of the USB-C (v2 had it on the right) |
| TF slot | bottom edge, x ≈ +37 |
| MENU / dial / EXIT | right edge, y +13.9 / +0.9 / −11.7 |
| back plate | flat acrylic; screws at (±80.2, ±25.5) and (±50.3, +1); GPIO header cut-out x −14…+13, y +17.5…+28.5 |

Print: PETG/ASA, 0.2 mm, 4 perimeters, no supports. Tray on its back, bezel
**front face down** — `part = "bezel"` turns it over with a 180° rotation, never
a mirror: the outline is asymmetric in Y, so a mirrored lid does not fit.
(EXPORT fixed 2026-12-07; the earlier STLs were mirrored and would not latch.)
STLs in `stl_v3/`.
Interactive check: `render_v3/viewer.html` (serve it over http; toggle parts,
section cut, explode).

**Still not proven**: the drawing is a marketing image (±0.5 mm), the USB-C depth
position, how far the header and screw heads stand proud, and which end of the cell
the lead leaves. Print `stl_v3/dryfit.stl` first.

---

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

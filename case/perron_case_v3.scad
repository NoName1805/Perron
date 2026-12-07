// =====================================================================
//  PERRON — case v3  ("battery behind, cable gallery, dovetail bezel")
//  Elecrow CrowPanel E-Paper 5.79"  (DIS08792E, ESP32-S3, 792 x 272)
//  LaskaKit LiPol 902545 (45 x 25 x 9 mm, 1000 mAh, JST-SH 1.0, 5 cm lead)
//
//  What changed vs v2 and why (2026-11-30):
//    * v2 had NO room for the battery plug. The module sat 0.4 mm from the
//      bottom wall, and the JST-SH plug sticks out of that same edge, right
//      next to the USB-C. v2's "cable pocket" was cut inside the module's own
//      footprint, so it added nothing. v3 moves the bottom wall 8 mm away from
//      the module: a CABLE GALLERY running the full length of the bottom edge,
//      open from the floor to the bezel, joined to the battery bay.
//    * The module is located in that direction by two end fins and the USB-C
//      boss, so it cannot slide into the gallery.
//    * USB-C: a tunnel through the boss and wall, full module height, flared
//      mouth, so a normal cable overmold reaches the socket for charging.
//    * Battery: a bay BEHIND the module (under it, seen from the front), long
//      side vertical, lead end open into the gallery right next to the BAT
//      socket. ~1.5 cm of lead reaches the plug, the rest loops in the gallery.
//    * No screws, and no rails that only "sit" in a step (v2's could lift off):
//      the bezel is a DOVETAIL plate. It slides in from the left end, the
//      undercut grooves in the long walls hold it in Z, and a flexing tab with
//      a ridge clicks into a dimple in the left end wall. To open: press a
//      thumb against the window's right edge and push the bezel to the left.
//    * The right end has a U-notch, open to the front, over MENU / dial / EXIT
//      (the dial knob sticks out ~1.9 mm, so the module could not drop in past
//      a closed wall).
//
//  Positions measured 2026-11-30 from Elecrow's "hardware overview" drawing
//  (DIS08792E, 167.91 x 56.94 mm dimension line, 3.70 px/mm) and the back-plate
//  photo. Seen from the FRONT, X = 0 at the module centre, +X right, +Y up:
//    USB-C      bottom edge, 47.2 mm from the left end   -> x = -36.9
//    BAT (SH1.0) bottom edge, 31.3 mm from the left end  -> x = -52.8 (side entry)
//    TF slot    bottom edge, x ~ +37 (not opened; reachable via the gallery)
//    MENU / dial / EXIT  right edge, y = +13.9 / +0.9 / -11.7
//    back plate: flat acrylic, 6 screw heads (4 corners ~(+-80.2, +-25.5),
//      2 middle ~(+-50.3, +1)), GPIO header cut-out x -14..+13, y +17.5..+28.5,
//      BOOT/RESET/LED holes ~ y +25 at x -28 / -41 / -54.5
//  Not in any public source: the USB-C's depth position (so the tunnel spans the
//  whole module height) and how far the header/screw heads stand proud (so the
//  module sits on a perimeter ledge with reliefs and 1.5 mm of air behind it).
//
//  Parts:  tray | bezel | dryfit | preview | section
//  Print:  PETG (or ASA), 0.4 nozzle, 0.2 mm layers, 4 perimeters, 15 % gyroid.
//          tray on its back, bezel FRONT FACE DOWN. No supports.
// =====================================================================

/* [Part] */
part = "preview";  // [preview, tray, bezel, dryfit, section]

/* [Module] */
mod_w = 168.2;        // Elecrow STEP; the drawing says 167.91 — 0.3 mm extra room
mod_h = 57.2;         // drawing: 56.94
mod_d = 9.7;
clear = 0.4;          // per side

/* [Battery] */
cell_w = 25.0;        // along X
cell_h = 45.0;        // along Y (long side vertical, lead end down)
cell_d = 9.0;         // thickness
bay_air = 0.8;        // over the cell's thickness (pouch tolerance)
bay_cx = -66.0;       // bay centre X: left of the BAT socket, clear of the
                      // middle screw at x -50.3 and of the GPIO header
back_gap = 1.5;       // air between the bay/ribs and the module's back plate
                      // (screw heads, header stub)

/* [Cable gallery] */
gal = 8.0;            // gap between the module's bottom edge and the wall:
                      // JST-SH plug ~4.3 mm + a bend in the 28 AWG lead
bat_x = -52.8;        // BAT socket (only used by the mock-up)

/* [Walls] */
wall_l = 3.0;         // long walls (carry the dovetail grooves)
wall_e = 3.0;         // end walls
back_t = 2.0;
radius = 5.0;         // outer corner radius

/* [Bezel] */
bez_t = 2.0;          // plate thickness
bez_gap = 0.3;        // air between module front and bezel back
dv_front = 0.4;       // groove depth at the front face
dv_back = 1.4;        // groove depth at the bezel's back face (undercut)
dv_slop = 0.2;        // per side, so a printed plate slides
win_w = 146.0;
win_h = 51.4;
win_r = 3.0;
win_dx = 0.0;         // window offset in X from the module centre
win_cham = 0.8;       // chamfer on the window's front edge

/* [Latch] */
tab_l = 12.0;         // flexing tab at the bezel's left end
tab_w = 10.0;
tab_slot = 0.8;
tab_thin = 0.6;       // tab thinned from the back so it flexes
ridge = 0.5;          // how far the ridge sticks out below the bezel back

/* [USB-C] */
usb_x = -36.9;        // centre, module coords (measured)
usb_w = 12.8;         // overmold of a normal USB-C cable
usb_z0 = 0.8;         // tunnel from this far above the module's back ...
                      // ... up to the bezel: covers any depth position
boss_w = 18.0;

/* [Side controls, right end] */
side_dy = 1.1;        // centre of MENU (+13.9) .. EXIT (-11.7)
side_len = 38.0;      // both buttons + dial + a fingertip
side_z0 = 1.0;        // notch floor above the module's back; open to the front

/* [Back plate reliefs] */
screw_xy = [[-80.2, -25.5], [-80.2, 25.5], [80.2, -25.5], [80.2, 25.5]];
screw_r = 3.5;
hdr_x0 = -16.0;       // GPIO header cut-out + 2 mm
hdr_x1 = 15.0;

$fn = 48;

// ---------------------------------------------------------------- geometry
in_w = mod_w + 2 * clear;                 // 169.0
yt = mod_h / 2 + clear;                   // cavity top        29.0
ym = -(mod_h / 2 + clear);                // module bottom    -29.0
yb = ym - gal;                            // cavity bottom    -37.0
out_w = in_w + 2 * wall_e;                // 175.0
oy0 = yb - wall_l;                        // outer bottom     -40.0
oy1 = yt + wall_l;                        // outer top         32.0
out_h = oy1 - oy0;                        // 72.0
bay_d = cell_d + bay_air;                 // 9.8
z_rib = back_t + bay_d;                   // top of bay ribs   11.8
z_m = z_rib + back_gap;                   // module back       13.3
z_top = z_m + mod_d + bez_gap + bez_t;    // 25.3
z_bz = z_top - bez_t;                     // bezel back        23.3
bay_x0 = bay_cx - (cell_w + 1) / 2;
bay_x1 = bay_cx + (cell_w + 1) / 2;
bay_y1 = ym + cell_h + 1.5;
x_left = -out_w / 2;

echo(str("PERRON v3 outer: ", out_w, " x ", out_h, " x ", z_top, " mm"));
echo(str("USB tunnel: ", usb_w, " x ", z_bz - (z_m + usb_z0), " mm, ", gal + wall_l, " mm long"));
assert(bay_y1 + 1.6 <= yt, "battery bay longer than the cavity");
assert(bay_x0 - 1.6 >= -in_w / 2, "battery bay outside the cavity");
assert(bat_x + 3 < usb_x - boss_w / 2, "BAT plug would sit inside the USB boss");

module rrect(x0, y0, x1, y1, r) {
    translate([x0, y0])
        offset(r = r) offset(delta = -r) square([x1 - x0, y1 - y0]);
}

// dovetail prism: y extents grow from dv_front (at z_top) to dv_back (at z_bz)
module dovetail(x0, x1, s = 0, over = 0) {
    hull() {
        translate([x0, yb - (dv_back - s), z_bz])
            cube([x1 - x0, yt - yb + 2 * (dv_back - s), 0.01]);
        translate([x0, yb - (dv_front - s), z_top - 0.01 + over])
            cube([x1 - x0, yt - yb + 2 * (dv_front - s), 0.01]);
    }
}

// ---------------------------------------------------------------- tray
module internals() {
    h = z_m - back_t;       // seat ledges reach the module's back plate
    hr = z_rib - back_t;    // ribs stop back_gap short of it
    difference() {
        union() {
            // module seat: perimeter ledges
            translate([-in_w / 2, yt - 3, back_t]) cube([in_w, 3, h]);
            for (s = [-1, 1])
                translate([s > 0 ? in_w / 2 - 4 : -in_w / 2, ym, back_t])
                    cube([4, yt - ym, h]);
            translate([-in_w / 2, ym, back_t]) cube([in_w, 3, h]);
        }
        // the bay's lead end must be open into the gallery
        translate([bay_x0, ym - 1, back_t - 1]) cube([bay_x1 - bay_x0, 6, h + 2]);
        // the GPIO header sticks through the back plate: no ledge under it
        translate([hdr_x0, yt - 4, back_t]) cube([hdr_x1 - hdr_x0, 5, h + 1]);
        // corner screw heads
        for (p = screw_xy)
            translate([p[0], p[1], z_m - 2]) cylinder(r = screw_r, h = 3);
    }
    // stiffening ribs (do not touch the module)
    for (x = [-28, 30, 62])
        translate([x - 0.8, ym, back_t]) cube([1.6, yt - ym, hr]);
    // battery bay: two side ribs + an end rib, open toward the gallery
    for (x = [bay_x0 - 1.6, bay_x1])
        translate([x, ym, back_t]) cube([1.6, yt - ym, hr]);
    translate([bay_x0, bay_y1, back_t]) cube([bay_x1 - bay_x0, 1.6, hr]);
    // fins in the gallery: they hold the module's bottom edge. The left one is
    // only 4 mm so the battery lead can drop straight down beside it.
    translate([-in_w / 2, yb, back_t]) cube([4, gal, z_m + mod_d - back_t]);
    translate([in_w / 2 - 8, yb, back_t]) cube([8, gal, z_m + mod_d - back_t]);
    // USB-C boss: wall material right up to the module, so the plug reaches
    translate([usb_x - boss_w / 2, yb, back_t])
        cube([boss_w, gal, z_m + mod_d - back_t]);
}

module tray() {
    difference() {
        union() {
            difference() {
                linear_extrude(height = z_top) rrect(-out_w / 2, oy0, out_w / 2, oy1, radius);
                translate([0, 0, back_t])
                    linear_extrude(height = z_top) rrect(-in_w / 2, yb, in_w / 2, yt, 1.0);
            }
            internals();
        }
        // bezel envelope: dovetail grooves in both long walls + the entry notch
        // through the left end wall. It stops at the right wall's inner face.
        dovetail(x_left - 1, in_w / 2, 0, 1);
        translate([x_left - 1, yb - dv_front, z_top - 0.01])
            cube([in_w / 2 - x_left + 1, yt - yb + 2 * dv_front, 2]);
        // latch dimple in the left end wall, + a lead-in chamfer for the ridge
        translate([x_left + wall_e / 2, (yb + yt) / 2, z_bz + 0.7])
            rotate([90, 0, 0]) cylinder(r = 1.3, h = tab_w, center = true);
        translate([x_left, (yb + yt) / 2, z_bz])
            rotate([0, 45, 0]) cube([1.0, tab_w + 2, 1.0], center = true);
        // USB-C tunnel through wall + boss, full module height, flared mouth
        translate([usb_x - usb_w / 2, oy0 - 1, z_m + usb_z0])
            cube([usb_w, gal + wall_l + 1.2, z_bz - z_m - usb_z0 + 0.01]);
        hull() {
            translate([usb_x - usb_w / 2 - 1, oy0 - 0.01, z_m + usb_z0 - 1])
                cube([usb_w + 2, 0.01, z_bz - z_m - usb_z0 + 1]);
            translate([usb_x - usb_w / 2, oy0 + 1, z_m + usb_z0])
                cube([usb_w, 0.01, z_bz - z_m - usb_z0]);
        }
        // right end: U-notch over the side controls, open to the front
        translate([in_w / 2 - 1, side_dy - side_len / 2, z_m + side_z0])
            cube([wall_e + 2, side_len, z_top]);
    }
}

// ---------------------------------------------------------------- bezel
module bezel() {
    s = dv_slop;
    cy = (yb + yt) / 2;
    intersection() {
    // stay inside the tray's rounded outline at the left end
    linear_extrude(height = 50) rrect(-out_w / 2, oy0, out_w / 2, oy1, radius);
    difference() {
        union() {
            dovetail(x_left, in_w / 2 - s, s, 0);
            // the latch ridge under the tab
            intersection() {
                translate([x_left + wall_e / 2, cy, z_bz + 0.7])
                    rotate([90, 0, 0]) cylinder(r = 1.2, h = tab_w - 2, center = true);
                translate([x_left + 0.2, cy - tab_w, z_bz - ridge])
                    cube([wall_e, 2 * tab_w, 2]);
            }
        }
        // window, chamfered on the front edge
        hull() {
            translate([win_dx, 0, z_bz - 1])
                linear_extrude(height = bez_t + 1 - win_cham)
                    rrect(-win_w / 2, -win_h / 2, win_w / 2, win_h / 2, win_r);
            translate([win_dx, 0, z_top - 0.01])
                linear_extrude(height = 1)
                    rrect(-win_w / 2 - win_cham, -win_h / 2 - win_cham,
                          win_w / 2 + win_cham, win_h / 2 + win_cham, win_r + win_cham);
        }
        // the tab: two slots open at the left edge, thinned from the back
        for (sy = [-1, 1])
            translate([x_left - 1, cy + sy * (tab_w / 2 + tab_slot / 2) - tab_slot / 2, z_bz - 1])
                cube([tab_l + 1, tab_slot, bez_t + 2]);
        difference() {
            translate([x_left - 1, cy - tab_w / 2, z_bz - 1])
                cube([tab_l + 1, tab_w, tab_thin + 1]);
            translate([x_left + wall_e / 2, cy, z_bz + 0.7])
                rotate([90, 0, 0]) cylinder(r = 1.2, h = tab_w, center = true);
        }
    }
    }
}

// ---------------------------------------------------------------- mock-ups
module module_mock() {
    color("gainsboro", 0.6) {
        translate([-mod_w / 2, -mod_h / 2, z_m]) cube([mod_w, mod_h, mod_d]);
        // dial knob on the right edge, ~1.9 mm proud
        translate([mod_w / 2, 0.9, z_m + mod_d / 2]) rotate([0, 90, 0]) cylinder(d = 7, h = 1.9);
        // GPIO header stub through the back plate (height unknown: 3 mm shown)
        translate([-14, 17.5, z_m - 3]) cube([27, 11, 3]);
    }
}
module battery_mock() {
    lz = back_t + 4;
    color("orange")
        translate([bay_cx - cell_w / 2, ym + 0.5, back_t]) cube([cell_w, cell_h, cell_d]);
    // lead: out of the cell's bottom end, down into the gallery, along it to the
    // JST-SH plug in the BAT socket
    color("red") {
        translate([bay_cx - 1, ym - 5, lz]) cube([2, 5.5, 1.5]);
        translate([bay_cx - 1, ym - 5, lz]) cube([bat_x - bay_cx + 2, 2, 1.5]);
        translate([bat_x - 1, ym - 5, lz]) cube([2, 2, z_m + 5 - lz]);
        translate([bat_x - 2.2, ym - 4.3, z_m + 3.5]) cube([4.4, 4.3, 3]);   // plug
    }
}

module preview() {
    color("white") tray();
    color("dimgray") bezel();
    module_mock();
    battery_mock();
}

module dryfit() {
    tray();
    // bezel turned over (front face down), beside the tray. A rotate, not a
    // mirror: the outline is asymmetric in Y, and a mirrored lid would not fit.
    translate([0, out_h + 10 - (oy0 + oy1), z_top]) rotate([180, 0, 0]) bezel();
}

if (part == "tray") tray();
else if (part == "bezel") translate([0, 0, z_top]) rotate([180, 0, 0]) bezel();
else if (part == "dryfit") dryfit();
else if (part == "bezel_in_place") bezel();      // for external renderers
else if (part == "module_mock") module_mock();
else if (part == "battery_mock") battery_mock();
else if (part == "section")
    difference() { preview(); translate([-200, -100, -1]) cube([200 + usb_x, 200, 50]); }
else preview();

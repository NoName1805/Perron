// =====================================================================
//  PERRON — case v2  ("clean, no screws, slide-in")
//  Elecrow CrowPanel E-Paper 5.79"  (ESP32-S3, 792 x 272)
//
//  What changed vs v0.3 and why (2026-11-25):
//    * no stand, no wall mount — just the box
//    * USB-C cut-out widened and moved to the *bottom edge*, with a 4 mm
//      overmold relief so a normal cable can seat (v0.3 had none: you could not
//      plug the board in while it was cased)
//    * a second cut-out for the battery connector, left of the USB-C, plus a
//      12 mm cable pocket behind it — the JST plug is on the bottom edge and the
//      cable needs room to bend
//    * zero screws: the front bezel slides down two side rails and locks on a
//      friction detent; open the case by pushing the bezel up 3 mm
//    * the 2 back buttons are gone (they never stayed attached anyway — reset and
//      pairing are reachable from the front buttons, and the panel + Wi-Fi are
//      the real interface)
//    * the 2 side buttons (MENU=GPIO2, EXIT=GPIO1) are *reachable*: the wall is
//      thinned to 1.2 mm there and a 45° chamfer guides a fingertip in, so a
//      short press is possible without a tool
//
//  Parts:  bezel | tray | dryfit | preview
//  Print:  0.4 nozzle, 0.16-0.2 layers, 4 perimeters, 15 % gyroid, PETG or ASA
//          no supports; every part prints flat on its back face
//  Bambu Lab A1 (256 x 256 x 256): fits with room to spare — the largest part is
//          ~180 x 75 x 26 mm, so it also fits an A1 mini's 180 x 180 bed *only*
//          if you rotate the long axis diagonally (not recommended; print on the
//          A1, or split the tray in two along X)
//
//  Dimensions come from Elecrow's STEP + Eagle files (hardware/ref/):
//    module 168.2 x 57.2 x 9.7 · glass 152.2 x 56.9 · active 139.0 x 47.74
//    buttons on the right edge, z 4.7..9.9 · USB-C bottom edge, x -36
// =====================================================================

/* [Part] */
part = "preview";  // [preview, bezel, tray, dryfit]

/* [Module] */
mod_w = 168.2;
mod_h = 57.2;
mod_d = 9.7;
clear = 0.4;          // per side, so the module drops in without force

/* [Battery] */
// 0 = no battery bay (14.9 mm thin). >0 = a chamber behind the module for a
// LiPo pouch: the module is pushed forward against the bezel and the cell sits
// behind it, which is the only place a 168 mm wide module leaves free.
with_battery = true;
// LaskaKit LiPol 902545, 1000 mAh, 3.7 V, JST-SH 1.0 plug.
// "902545" is the size code: 9.0 mm thick, 25 mm wide, 45 mm long.
cell_d = 9.0;         // real thickness; the chamber adds 1.5 mm of air
cell_w = 25.0;
cell_h = 45.0;

/* [Walls] */
wall = 2.4;           // outer wall
thin = 1.2;           // wall over the side buttons (has to flex under a finger)
back_t = 2.4;
lip_t = 1.6;          // bezel front plate
radius = 6.0;         // outer corner radius

/* [Front window] */
win_w = 146.0;        // 3.1 mm of glass border each side
win_h = 51.4;
win_r = 3.0;

/* [Slide-in rails] */
rail_w = 3.0;         // rail width on the bezel
rail_d = 1.4;         // rail depth (fits the tray's groove)
rail_slop = 0.25;     // so a printed rail actually slides

/* [Cut-outs on the bottom edge] */
// Vertical positions are in MODULE coordinates: the USB-C on this board sits
// 4.3..8.5 mm above the module's bottom edge (Elecrow STEP). Everything is then
// offset by back_t + chamber_d, which is where the module actually sits — the
// first version cut these at z = 0, i.e. through the floor, and they were useless.
usb_x = -30.0;        // centre of the USB-C opening (module coords)
usb_w = 14.0;
usb_h = 8.0;
usb_z = 6.4;          // module coords, centre of the USB-C opening
// The cell's plug is JST-SH 1.0 (2 pins, ~4 x 3 mm) — much smaller than the
// JST-PH the first draft allowed for. The opening is 6 x 5: enough for the plug
// body and a little tolerance, small enough not to look like a hole.
bat_x = -6.0;         // battery connector, right of the USB-C on the board
bat_w = 6.0;
bat_h = 5.0;
bat_z = 6.0;
pocket_w = 26.0;      // cable pocket inside, behind both openings
pocket_d = 12.0;

/* [Side buttons] */
btn_z = 7.3;          // centre height of the buttons above the module's bottom
btn_pitch = 20.0;     // MENU / EXIT spacing
btn_hole = 7.0;       // opening height: a fingertip, not a pinhole
btn_slot = 14.0;      // opening length along the edge

/* [Detent] */
detent = 0.8;         // bulge that holds the bezel down

// ---------------------------------------------------------------- geometry
// The module sits with its bottom edge on z = 0 in the tray.
out_w = mod_w + 2 * (clear + wall);
out_h = mod_h + 2 * (clear + wall);
in_w  = mod_w + 2 * clear;
in_h  = mod_h + 2 * clear;
chamber_d = with_battery ? cell_d + 1.5 : 0;
// back wall + battery chamber + module + bezel lip + slack
tray_d = back_t + chamber_d + mod_d + lip_t + 1.2;
$fn = 48;

module rounded_square(w, h, r) {
    offset(r = r) offset(r = -r) square([w, h], center = true);
}

module rounded_box(w, h, d, r) {
    linear_extrude(height = d) rounded_square(w, h, r);
}

// ---------------------------------------------------------------- the tray
module tray() {
    difference() {
        rounded_box(out_w, out_h, tray_d, radius);
        // the module pocket, open to the front
        translate([0, 0, back_t])
            linear_extrude(height = tray_d)
                rounded_square(in_w, in_h, radius - wall + 0.6);
        // bottom edge: USB-C, battery, and the cable pocket behind them
        translate([usb_x, -out_h / 2, back_t + chamber_d + usb_z])
            cube([usb_w, wall * 2 + 6, usb_h], center = true);
        translate([bat_x, -out_h / 2, back_t + chamber_d + bat_z])
            cube([bat_w, wall * 2 + 6, bat_h], center = true);
        // the plugs sit on the bottom edge and their cables have to bend back
        // into the chamber, so the pocket runs from the wall to the module
        translate([(usb_x + bat_x) / 2, -out_h / 2 + wall + pocket_d / 2,
                   back_t + (chamber_d + mod_d) / 2 - 2])
            cube([pocket_w, pocket_d, chamber_d + mod_d - 4], center = true);
        // right edge: the two buttons, wall thinned to 1.2 mm with a chamfer
        for (i = [-0.5, 0.5])
            translate([out_w / 2 - thin / 2, i * btn_pitch, back_t + chamber_d + btn_z])
                rotate([0, 90, 0])
                    cylinder(h = thin + 0.2, d = btn_hole, center = true);
        for (i = [-0.5, 0.5])
            translate([out_w / 2 - thin, i * btn_pitch, back_t + btn_z])
                rotate([0, 90, 0])
                    cylinder(h = thin, d1 = btn_hole, d2 = btn_hole + 3, center = true);
        // thin the wall from the outside over the buttons, so a finger reaches
        // the switch without the wall eating the travel (must be a subtraction!)
        for (s = [-1, 1])
            translate([s * (out_w / 2 - (wall - thin) / 2), 0, back_t + chamber_d + btn_z])
                cube([wall - thin + 0.2, btn_slot * 2.2, btn_hole * 2.4], center = true);
        // battery chamber: two ribs that stop a pouch from sliding sideways,
        // and a 1 mm pad so the cell does not sit on the bare floor
        if (with_battery) {
            // two ribs, symmetric about the centre, 1.2 mm off each side of the
            // cell, and a 1 mm pad so it does not sit on the bare floor
            for (s = [-1, 1])
                translate([s * (cell_w / 2 + 1.2 + 1.2), 0, back_t + chamber_d / 2])
                    cube([2.4, cell_h + 4, chamber_d], center = true);
            translate([0, 0, back_t - 0.9])
                cube([cell_w + 2, cell_h + 2, 1.0], center = true);
        }
        // grooves for the bezel rails, left and right
        for (s = [-1, 1])
            translate([s * (out_w / 2 - wall / 2), 0, tray_d - rail_d])
                cube([wall + 0.2, out_h, rail_d * 2], center = true);
    }
}

// ---------------------------------------------------------------- the bezel
module bezel() {
    difference() {
        union() {
            rounded_box(out_w, out_h, lip_t, radius);
            // rails on the back of the bezel, they slide in the tray's grooves
            for (s = [-1, 1])
                translate([s * (out_w / 2 - wall / 2), 0, -rail_d + rail_slop])
                    cube([rail_w, out_h - 4 * wall, rail_d], center = true);
            // detent bulge near the bottom
            translate([0, -out_h / 2 + wall, -detent])
                cube([out_w - 4 * wall, wall, detent * 2], center = true);
        }
        // the window
        translate([0, 0, -1])
            linear_extrude(height = lip_t + 2)
                rounded_square(win_w, win_h, win_r);
    }
}

module dryfit() {
    // 25-minute check: does the module drop into the pocket and do the rails slide?
    tray();
    translate([0, out_h + 12, -lip_t]) bezel();
}

module preview() {
    color("white") tray();
    translate([0, 0, tray_d]) color("silver") bezel();
}

if (part == "tray") tray();
else if (part == "bezel") bezel();
else if (part == "dryfit") dryfit();
else preview();

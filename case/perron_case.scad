// =====================================================================
//  PERRON  —  U-Bahn e-ink board, printable case
//  Elecrow CrowPanel E-Paper 5.79"  (ESP32-S3, 792 x 272)
//  parametric OpenSCAD · v0.3 · 2026-11-20
//
//  All dimensions derived from Elecrow's official STEP + Eagle files
//  in hardware/ref/ :
//    module block   168.2 x 57.2 x 9.7 mm  (its own front frame and
//                   back cover included; the 2 side buttons poke 0.5)
//    glass          152.2 x 56.9 mm, front face flush with the module
//    active area    139.0 x 47.74 mm  (792 x 272 px @ 0.1755 mm)
//    PCB            167.9 x 56.9 mm, 6 x O3.2 mounting holes
//    rotary + 2 side buttons on the module's right edge, z 4.7..9.9
//    USB-C on the bottom edge, x -36, z 4.3..8.5
//    2 membrane buttons on the module's BACK at (-54.2 | -40.5, +23.3)
//
//  Parts:  bezel | shell | tappet | stand | dryfit | preview
//  Print:  0.4 nozzle · 0.2 layers · 4 perimeters · 20 % gyroid
//          PETG or ASA, no supports anywhere
//  Hardware: 4 x M3x16 countersunk; optional 4 x O6x2 magnets
// =====================================================================

/* [Part to render] */
part = "preview";      // [preview, bezel, shell, tappet, stand, dryfit]

/* [Module] */
mod_w      = 168.2;    // module width
mod_h      = 57.2;     // module height
mod_d      = 9.7;      // module depth (incl. back cover)
mod_clear  = 0.35;     // side clearance
chamber_d  = 23.0;     // interior depth behind the module (battery space)

/* [Bezel] */
out_w   = 178.2;       // case width   (border 17.8 left/right)
out_h   = 72.0;        // case height  (border 10.6 top/bottom)
out_r   = 10.0;
lip_t   = 2.2;         // front plate thickness
win_w   = 146.0;       // window: 3.1 mm of glass border, 3.5 mm of black border
win_h   = 51.4;        //        2.65 mm of glass border, 1.8 mm of black border
win_r   = 3.0;
edge_ch = 0.6;         // chamfer on the window edge

/* [Shell] */
inset     = 0.4;       // shell is inset vs. bezel -> shadow seam
back_t    = 2.4;       // back wall
back_ch   = 3.0;       // back edge chamfer
rib_w     = 4.0;       // module support rib width
rib_y     = 28.0;      // module support rib centre offset
standoff  = 0.3;       // rib top vs. module back face
bat_y     = 19.5;      // battery cradle rail centre offset
bat_stop_x= 27.0;      // battery end stops

/* [Screws] */
scr_x = 75.0;          // 4 x M3 from the front into posts
scr_y = 31.6;
scr_d = 5.4;           // post diameter
pilot_d = 2.5;
pilot_l = 11.0;

/* [Hardware features] */
usb_x   = -36.0;  usb_w = 13.5;  usb_z0 = 3.2;  usb_z1 = 10.6;   // overmold fits
slot_y  = 34.0;   slot_z0 = 4.6; slot_z1 = 9.2;
btn_x1  = -54.2;  btn_x2 = -40.5;  btn_y = 23.3;
keyhole_x = 46.0;
magnet_d = 6.4;   magnet_t = 2.0;

$fn = 48;

// -------------------------------------------------------------- derived
pw      = mod_w + 2*mod_clear;          // 168.9
ph      = mod_h + 2*mod_clear;          // 57.9
s_w     = out_w - 2*inset;              // shell OD 177.4
s_h     = out_h - 2*inset;              // shell OD  71.2
s_r     = out_r - inset;
z_body  = lip_t;                        // 2.2
z_mod   = lip_t + mod_d;                // 11.9 module back face
z_int   = lip_t + chamber_d;            // 25.2 inner face of back wall
z_back  = z_int + back_t;               // 27.6 total depth
body_d  = z_back;

// -------------------------------------------------------------- helpers
module rr(w, h, r) { offset(r = r) square([w - 2*r, h - 2*r], center = true); }

module slab(w, h, r, z0, z1) {
    translate([0, 0, z0]) linear_extrude(z1 - z0) rr(w, h, r);
}

module ring(w1, h1, r1, w2, h2, r2, z0, z1) {
    translate([0, 0, z0]) linear_extrude(z1 - z0)
        difference() { rr(w1, h1, r1); rr(w2, h2, r2); }
}

// ============================================================== BEZEL
module bezel() {
    difference() {
        union() {
            slab(out_w, out_h, out_r, 0, lip_t);
            // 2 alignment pins on the back face (into the shell's side walls)
            for (sx = [1, -1])
                translate([sx*86.0, 0, lip_t - 0.01])
                    cylinder(d = 3.0, h = 1.2);
        }
        // window with a chamfered edge (no sharp edge on the e-paper glass)
        translate([0, 0, -1]) linear_extrude(lip_t + 2) rr(win_w, win_h, win_r);
        translate([0, 0, lip_t - 0.01])
            linear_extrude(0.7) rr(win_w + 2*edge_ch, win_h + 2*edge_ch, win_r);
        // 4 x M3 countersunk from the front
        for (sx = [1, -1], sy = [1, -1])
            translate([sx*scr_x, sy*scr_y, 0]) {
                cylinder(d = 3.4, h = lip_t + 0.5);
                translate([0, 0, -0.01]) cylinder(d1 = 6.4, d2 = 3.4, h = 1.3);
            }
        // pin holes
        for (sx = [1, -1])
            translate([sx*86.0, 0, -1]) cylinder(d = 3.3, h = lip_t + 0.5);
    }
}

// ============================================================== SHELL
module shell_body() {
    hull() {
        slab(s_w, s_h, s_r, z_body, z_back - back_ch);
        slab(s_w - 2*back_ch*0.92, s_h - 2*back_ch*0.92, s_r - back_ch*0.92,
             z_back - back_ch, z_back);
    }
}

module shell() {
    difference() {
        union() {
            shell_body();
            // 4 screw posts: inner back wall -> bezel
            for (sx = [1, -1], sy = [1, -1])
                translate([sx*scr_x, sy*scr_y, z_body])
                    cylinder(d = scr_d, h = z_int - z_body + 0.1);
            // keyhole stiffeners
            for (sx = [1, -1])
                translate([sx*keyhole_x, 0, z_int - 2.0])
                    cylinder(d = 20, h = 2.1);
        }

        // ---- interior: module + components + battery, one continuous pocket
        translate([0, 0, z_body]) linear_extrude(chamber_d + 0.05) rr(pw, ph, 1.2);

        // ---- screw pilot holes ----
        for (sx = [1, -1], sy = [1, -1])
            translate([sx*scr_x, sy*scr_y, z_body - 0.1])
                cylinder(d = pilot_d, h = pilot_l + 0.1);

        // ---- USB-C, bottom edge (cut the full wall thickness) ----
        translate([usb_x, -(s_h/2 + 3), (usb_z0 + usb_z1)/2])
            cube([usb_w, 12, usb_z1 - usb_z0], center = true);
        // outward cable relief: 45 deg flare on the outside of the bottom wall
        translate([usb_x, -(s_h/2) - 0.01, (usb_z0 + usb_z1)/2])
            rotate([45, 0, 0]) cube([usb_w + 3, 7, 7], center = true);

        // ---- right edge slot: rotary encoder + reset / boot ----
        translate([(s_w/2 - 3), 0, (slot_z0 + slot_z1)/2])
            cube([12, slot_y, slot_z1 - slot_z0], center = true);

        // ---- tappet guides for the module's 2 back buttons ----
        for (x = [btn_x1, btn_x2]) {
            translate([x, btn_y, z_int - 0.01]) cylinder(d = 5.0, h = back_t + 2);
            translate([x, btn_y, z_back - magnet_t - 0.7]) cylinder(d = 11.0, h = 4.0);
        }

        // ---- keyholes ----
        for (sx = [1, -1]) {
            translate([sx*keyhole_x, 0, z_back - 1]) cylinder(d = 12.5, h = 4);
            translate([sx*keyhole_x, 3.8, z_back - 1]) cube([5.2, 12, 4]);
        }

        // ---- magnet pockets (4 x O6 x 2) ----
        for (sx = [1, -1], sy = [1, -1])
            translate([sx*(s_w/2 - 11), sy*(s_h/2 - 9), z_back - magnet_t - 0.01])
                cylinder(d = magnet_d, h = magnet_t + 0.1);

        // ---- alignment pin holes ----
        for (sx = [1, -1])
            translate([sx*86.0, 0, z_body - 1]) cylinder(d = 3.3, h = 2.6);

        // ---- label recess on the back ----
        translate([0, -22.0, z_back - 0.7])
            linear_extrude(0.8) rr(118, 13, 2);
    }

    // ---- module support ribs (added AFTER the pocket is cut) ----
    for (sy = [1, -1])
        translate([-84.0, sy*rib_y - rib_w/2, z_mod - standoff])
            cube([168.0, rib_w, z_int - z_mod + standoff + 0.4]);

    // ---- battery cradle: side rails + end stops ----
    for (sy = [1, -1])
        translate([-bat_stop_x - 3, sy*bat_y - 1.5, z_int - 6.0])
            cube([2*bat_stop_x + 6, 3.0, 6.0]);
    for (sx = [1, -1])
        translate([sx*bat_stop_x + (sx > 0 ? 0 : -3), -bat_y - 1.5, z_int - 8.0])
            cube([3.0, 2*bat_y + 3, 8.0]);
}

// ============================================================== TAPPET
// printed push-rod for the module's 2 back buttons
module tappet() {
    shaft_l = z_int - (z_mod - 0.5);
    cylinder(d = 4.6, h = shaft_l);
    translate([0, 0, shaft_l]) cylinder(d = 9.2, h = 2.2);
    translate([0, 0, shaft_l + 2.2]) cylinder(d1 = 9.2, d2 = 6.6, h = 0.8);
    translate([0, 0, -0.7]) cylinder(d = 3.0, h = 1.0);
}

// ============================================================== STAND
// desk stand: case leans back 15 deg, back face on the back rest,
// bottom edge behind the front lip
module stand() {
    tilt = 15; bw = 190; th = 4;
    y0 = -16;  base_d = 62;      // base spans y0 .. y0+base_d
    difference() {
        union() {
            // base plate
            translate([0, y0 + base_d/2, 0]) linear_extrude(th) rr(bw, base_d, 8);
            // front lip (catches the case's bottom edge)
            translate([0, y0 + 5.5, 0]) linear_extrude(20) rr(bw, 11, 4);
            // back rest
            translate([0, 22, th]) rotate([tilt, 0, 0])
                translate([-(bw - 40)/2, -4, 0]) cube([bw - 40, 4, 92]);
            // load-bearing strut
            hull() {
                translate([-(bw - 100)/2, 26, th]) cube([bw - 100, 8, 4]);
                translate([0, 22, th]) rotate([tilt, 0, 0])
                    translate([-(bw - 100)/2, -4, 62]) cube([bw - 100, 4, 4]);
            }
        }
        // cable slot: aligned with the USB-C port (x = usb_x), full height,
        // open at the front so a plugged cable can leave the stand
        translate([usb_x - 6.5, y0 - 1.5, -1]) cube([13, 14, 30]);
        // lightening recess in the base
        translate([0, y0 + base_d/2, th - 1])
            linear_extrude(3) rr(bw - 70, base_d - 26, 4);
    }
}

// ============================================================== DRYFIT
// cheap 15-minute fit test before printing the real parts
module dryfit() {
    difference() {
        union() {
            slab(out_w, out_h, out_r, 0, 2.0);
            ring(out_w, out_h, out_r, out_w - 13, out_h - 13, out_r - 4, 2.0, 7.0);
        }
        translate([0, 0, -1]) linear_extrude(10) rr(pw, ph, 1.2);
        translate([0, 0, -1]) linear_extrude(3) rr(win_w, win_h, win_r);
    }
}

// ============================================================== ASSEMBLY
module assembly() {
    color([0.1,0.1,0.11]) bezel();
    color([0.55,0.55,0.58]) shell();
    for (x = [btn_x1, btn_x2])
        color([0.9,0.4,0.1]) translate([x, btn_y, z_mod - 0.5]) tappet();
}

// ============================================================== RENDER
if      (part == "bezel")  bezel();
else if (part == "shell")  shell();
else if (part == "tappet") tappet();
else if (part == "stand")  stand();
else if (part == "dryfit") dryfit();
else                       assembly();

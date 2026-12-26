#!/usr/bin/env python3
"""
roBa v2 PCB Generator (SuperMini nRF52840, one reversible PCB for both hands)

  schematic -> netlist -> placement (keys copied from the old XIAO right half,
  free parts by simulated annealing) -> .kicad_pcb -> route_pcb.py
build.py runs everything from the schematic to the checked fabrication files.

Usage:
    python3 gen_pcb_roba.py              # place, write .kicad_pcb and roba.pretty
    python3 gen_pcb_roba.py --route      # + routing and GND pour, see route_pcb.py
    ... --reroute                        # never the saved routing (implies --route)
    python3 gen_pcb_roba.py --pins       # place, then print a better GPIO map for
                                         #   GPIO_NETS in gen_schematic_roba.py
    ... --cost=hpwl                      # placement by wire length alone (comparison)

Right hand: F side up. Left hand: the same PCB flipped, B side up. "Upper" is the
side with the key switches, "lower" the side with the sockets.
  SW1-20  sockets on the lower side: holes and pads for both orientations. Pad 1 of SW1 on F is
          shorter towards U1 (SW1_PAD1_TRIM)
  D1-20   on the lower side: pads on both sides, joined by vias
  U1      on the upper side, parts up on both hands, soldered flat on the PCB without headers:
          its own set of SMD pads on each side, the one on B mirrored in x. Under the two bare
          charge current pads of the module no copper on that side (CHARGE_PADS_*,
          the pour further away: CHARGE_POUR_*)
  J2      on the lower side: pads on both sides, 1 and 2 swapped in x. Seen from the side it sits
          on, opening up, + (contact 1) is on the right; on the old board it was on the left
  SW21    on the lower side: pads on both sides, lever over the same board edge
  RSW1    through-hole, can be fitted from either side
  C1, C2  always on B, so clear of the key switches there too
  Q1, R1, JP1  always on B: option for the battery current, see gen_schematic_roba.py
  J1      right half only
  H1-H6   2.2 mm case holes for M2 screws, not plated
  notes   one text on the silkscreen of each face: which hand it is for, and that its sockets and
          diodes are on the other face (add_notes)

Fixed parts : SW1-20 (old key centres), D1-20, SW21, J1 (old position), H1-H6 (old
              positions, moved as little as the pads allow), U1 (MODULE_TO_CAP above the keycap
              below it; the PCB's top edge is in line with the module's USB end, and the board is
              cut away under the USB shell and its feet, see NOTCH_*), RSW1, Q1, R1,
              JP1 (between SW17 and the thumb keys, clear of the switch bodies)
Free parts  : J2, C1, C2 (kept at KEEP while nothing is in the way)
Run check_reversible.py afterwards for an independent check of both hands.
"""
import math
import os
import random
import re
import subprocess
import sys
from collections import defaultdict

import numpy as np
import pcbnew

import route_pcb
from route_pcb import (CLEARANCE, EDGE_CLEARANCE, GND, LIVE_NETS, PCB_FILE, POWER_NETS, SIGNAL_WIDTH,
                       VIA_DRILL, mm, mm_to_nm, setup_design_rules, vec)

# ── Paths ──
HERE = os.path.dirname(os.path.abspath(__file__))
SCH_FILE = os.path.join(HERE, "roba_supermini.kicad_sch")
NET_FILE = os.path.join(HERE, "roba_supermini.net")
FP_LIB = os.path.join(HERE, "roba.pretty")
CUSTOM_FP = os.path.join(HERE, "custom36_roba/_kicad_footprints")
OLD_PCB = os.path.join(HERE, "custom36_roba/roBa_R/roba_R.kicad_pcb")

# ── Matrix ──
N_ROWS, N_COLS = 4, 5

# ── SuperMini mechanics (mm) ──
# 33 x 18 mm module with 13 holes per side. Pins 1 and 24 are the second ones from the USB
# end, 25 (B-) and 26 (B+) the first ones.
SM_PIN_PITCH = 2.54
SM_ROW_SPACING = 15.24
SM_WIDTH = 18.0               # 17.8 mm module, rounded up
# From the maker's board file, as the KiCad footprint
# https://github.com/Silico-Biomancer/supermini-nrf52840-kicad: distances from the
# centre of pin 1 to the module's edge and to the end of the USB shell, and from pin 12
# to the other edge; from the centres of a column of holes to the module's long edge.
SM_PIN1_TO_PCB = 4.03
SM_PIN1_TO_USB = 4.55
SM_PIN12_TO_PCB = 1.05
SM_ROW_TO_PCB = 1.28
SM_PIN1_Y = -SM_PIN_PITCH * 11 / 2.0
SM_TOP = SM_PIN1_Y - SM_PIN1_TO_PCB          # also the PCB's top edge
SM_BOTTOM = -SM_PIN1_Y + SM_PIN12_TO_PCB
# USB-C socket: it sinks 1.6 mm into the module's board, so the bottom of its metal shell (GND)
# is level with the module's underside, and the 4 solder feet of the shell show on the underside
# too. How far they stick out and how thick the board is cannot be measured, so there is no PCB
# under them: see NOTCH_*. The shell and feet (drawing 918-418K2024S40000, LCSC C168688; the feet
# and the shell's tip agree with the photos in github.com/sasodoma/nRF52840-ProMicro), from the
# module's centre line (x) and from y0, the row of pads 25 and 26 (y, towards the module):
#   shell: x +-4.47, y0-2.01 to y0+4.49;  solder of the feet: x 4.94 to 6.14, to y0+5.08 at most.
SM_Y0 = SM_PIN1_Y - SM_PIN_PITCH
# Two bare pads on the module's underside (R7 of its board, one of them is the PROG pin of the
# charger): a scratch in the solder mask under them must not connect PROG to GND, or the battery
# is charged with too much current. From an enthusiasts' reverse engineering of the module
# (promicro.kicad_pcb of github.com/sasodoma/nRF52840-ProMicro; not the maker's data), seen with
# parts up and USB up, x from the centre line, y from y0 = SM_Y0 (the row of pads 25 and 26):
# pads 0.95 (x) x 0.8 (y) mm at (+4.19, y0+8.95) and (+4.19, y0+10.60). Measured on photos of
# the module, they are 0.2 to 0.4 mm further from the USB end and a little nearer the centre
# line. On the side of the module, no tracks or vias in CHARGE_PADS_* (the two pads with 0.4 mm
# around them or a little more) and no pour in CHARGE_POUR_*, which is larger by that offset;
# the other layer is free. The area for tracks cannot grow: /BATIN and /SCLK pass just outside.
CHARGE_PADS_X = (3.31, 5.07)
CHARGE_PADS_Y = (8.075, 11.475)
CHARGE_POUR_X = (3.05, 5.07)
CHARGE_POUR_Y = (8.075, 11.8)
MODULE_TO_CAP = 1.02          # from the module's end to the keycap of SW16 below it
# SMD pads under the holes of the module (1.0 mm, ring about 1.6 mm): solder flows through the
# hole onto the pad, and the pad sticks out beside the module for the iron. PAD_WIDTH leaves
# room for one 0.4 mm track between two pads.
PAD_WIDTH = 1.7
PAD_INSIDE = 1.0              # from the hole's centre towards the middle of the module
# The three rows beside the notch (pads 25/26, 1/24, 2/23) stop earlier: the hole (1.0 mm) stays
# inside the pad with 0.15 mm to spare, and the notch's wall is 0.47 mm from the pad.
PAD_INSIDE_NOTCH = 0.65
NOTCH_ROWS = 3
NOTCH_PADS = ("25", "1", "2", "26", "24", "23")
NOTCH_PAD_EDGE = 0.45         # copper to the board's edge for these six pads (EDGE_CLEARANCE elsewhere)
PAD_OUTSIDE = 0.8             # beyond the module's long edge
# In the column on the right (seen from F) the pads of rows 2 to 6, counted without the B pads,
# stop earlier, with their outer corners cut: RSW1 pin 1 is beside rows 2 and 3, pad 1 of SW1
# (on F) beside rows 5 and 6, C1 (on B) beside row 4.
PAD_OUTSIDE_SHORT = 0.5
SHORT_ROWS = (2, 3, 4, 5, 6)
PAD_CHAMFER = 0.45

# The chip antenna sits at the end away from the USB socket (product photo). That end is
# the same for both hands, because the module is only turned over sideways.
SM_ANTENNA = 6.0              # mm of the module's end kept free of copper
KEYCAP = 18.0                 # keycap footprint; tall parts stay outside
SWITCH_BODY = 15.0            # Choc V2 housing with its rim; 13.9 mm at the PCB

# ── Outline: straight edges between corners, clockwise from the top left ──
# y = None is the top edge, in line with the module's USB end: the shell and the cable's plug
# stay beyond the PCB. The notch is cut into it at U1 (outline_corners). A corner can have its
# own radius as a third number. Edges are straight lines; the top runs level over U1 and RSW1 and then
# slopes down over the keys, and the lower corners are cut by 45 degree lines of about 4 mm
# instead of right angles. Nearly straight corners (see rounded_outline) stay sharp.
CORNER_R = 2.0
# The notch under the USB-C shell and its feet (x from U1's centre line, y from the row of pads
# 25 and 26): wider than the feet's solder by 0.36 mm to the wall (the solder reaches x 6.14),
# down to NOTCH_DEPTH below that row (the solder ends at 5.08). The two corners at the bottom
# are rounded with a router bit's radius, the two at the top edge a little.
NOTCH_HALF = 6.5
NOTCH_DEPTH = 5.95
NOTCH_R_INSIDE, NOTCH_R_OUTSIDE = 1.0, 0.5
# The slide switch SW21 sits at this x (its lever sticks out of the board's edge by a set
# amount), so the edge stays at this x beside it, between the corners JOIN_Y and (SW21_EDGE_X, 129.3).
SW21_EDGE_X = 99.871
MCU_POCKET = (SW21_EDGE_X, 120.317)   # U1 is centred in this x range
# From the top left corner the edge runs straight down to SW21_EDGE_X at JOIN_Y: one slanted line.
TOP_LEFT_X = 96.5
JOIN_Y = 108.0
OUTLINE = [
    (TOP_LEFT_X, None), (143.52, None), (179.5, 55.0), (209.5, 64.2), (215.65, 70.4),
    (215.65, 138.4), (211.7, 142.363), (191.0, 142.363), (187.128, 138.4),
    # right half: the sensor's notch (the trackball's cup is in it). Its back stays at y=115.113,
    # the old board's depth: the ball's position is known to about 1 mm only, and at the back
    # 117.613 the ball would have 0.5 mm to spare in the worst case.
    (187.128, 119.1), (183.1, 115.113), (135.7, 115.113),
    (131.754, 119.1),
    # thumb cluster
    (134.3, 136.9), (131.9, 140.8), (114.0, 144.0),
    (98.6, 149.6), (93.4, 147.2), (88.9, 134.8),
    (91.0, 132.6), (SW21_EDGE_X, 129.3), (SW21_EDGE_X, JOIN_Y),
]


# ── Helpers ──
def rotate(x, y, deg):
    """Footprint coordinates -> board coordinates (KiCad: y down, angle CCW)."""
    a = math.radians(deg)
    return x * math.cos(a) + y * math.sin(a), -x * math.sin(a) + y * math.cos(a)


def new_footprint(name, smd=False):
    fp = pcbnew.FOOTPRINT(None)
    fp.SetFPID(pcbnew.LIB_ID("roba", name))
    fp.SetAttributes(pcbnew.FP_SMD if smd else pcbnew.FP_THROUGH_HOLE)
    fp.SetReference("REF**")
    fp.Reference().SetVisible(False)
    fp.Value().SetVisible(False)
    return fp


FRONT = (pcbnew.F_Cu, pcbnew.F_Paste, pcbnew.F_Mask)
BACK = (pcbnew.B_Cu, pcbnew.B_Paste, pcbnew.B_Mask)
# pcbnew does not export these bit values to Python
CHAMFER_TOP_LEFT, CHAMFER_TOP_RIGHT, CHAMFER_BOTTOM_LEFT, CHAMFER_BOTTOM_RIGHT = 1, 2, 4, 8


def add_smd(fp, number, x, y, w, h, layers, chamfer=None):
    """Rectangular pad; chamfer = (length, corner constant)."""
    pad = pcbnew.PAD(fp)
    pad.SetNumber(number)
    pad.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
    pad.SetShape(pcbnew.PAD_SHAPE_RECT)
    pad.SetSize(vec(w, h))
    if chamfer:
        pad.SetShape(pcbnew.PAD_SHAPE_CHAMFERED_RECT)
        pad.SetRoundRectRadiusRatio(0)
        pad.SetChamferRectRatio(chamfer[0] / min(w, h))
        pad.SetChamferPositions(chamfer[1])
    lset = pcbnew.LSET()
    for layer in layers:
        lset.AddLayer(layer)
    pad.SetLayerSet(lset)
    pad.SetPosition(vec(x, y))
    fp.Add(pad)


# Plated hole that joins the two sides of a part's pads. JLCPCB counts it as a component
# hole: ring at least 0.18 mm, 0.25 mm recommended (2 layers, 1 oz;
# jlcpcb.com/capabilities/pcb-capabilities)
JOINT_DIAMETER = VIA_DRILL + 2 * 0.25


def add_pth(fp, number, x, y, size, drill, shape=pcbnew.PAD_SHAPE_CIRCLE):
    pad = pcbnew.PAD(fp)
    pad.SetNumber(number)
    pad.SetAttribute(pcbnew.PAD_ATTRIB_PTH)
    pad.SetShape(shape)
    pad.SetSize(vec(size, size))
    pad.SetDrillSize(vec(drill, drill))
    pad.SetLayerSet(pad.PTHMask())
    pad.SetPosition(vec(x, y))
    fp.Add(pad)


def add_npth(fp, x, y, dia):
    """Unplated hole."""
    pad = pcbnew.PAD(fp)
    pad.SetAttribute(pcbnew.PAD_ATTRIB_NPTH)
    pad.SetShape(pcbnew.PAD_SHAPE_CIRCLE)
    pad.SetSize(vec(dia, dia))
    pad.SetDrillSize(vec(dia, dia))
    pad.SetLayerSet(pad.UnplatedHoleMask())
    pad.SetPosition(vec(x, y))
    fp.Add(pad)


def add_line(fp, layer, x1, y1, x2, y2, width=0.15):
    seg = pcbnew.PCB_SHAPE(fp)
    seg.SetShape(pcbnew.SHAPE_T_SEGMENT)
    seg.SetStart(vec(x1, y1))
    seg.SetEnd(vec(x2, y2))
    seg.SetLayer(layer)
    seg.SetWidth(mm_to_nm(width))
    fp.Add(seg)


def add_rect(fp, layer, x1, y1, x2, y2, width):
    corners = [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
    for a, b in zip(corners, corners[1:] + corners[:1]):
        add_line(fp, layer, *a, *b, width)


def add_text(fp, text, x, y, layers=(pcbnew.F_SilkS, pcbnew.B_SilkS), size=1.0, angle=0):
    """Text readable from its own side (mirrored on B)."""
    for layer in layers:
        t = pcbnew.PCB_TEXT(fp)
        t.SetText(text)
        t.SetLayer(layer)
        t.SetTextSize(vec(size, size))
        t.SetTextThickness(mm_to_nm(max(0.12, size * 0.15)))
        t.SetMirrored(layer == pcbnew.B_SilkS)
        t.SetTextAngleDegrees(angle)
        t.SetPosition(vec(x, y))
        fp.Add(t)


# Pad 2 of SW21 is 0.2 mm shorter at its outer end than KiCad's MSK12C02 pad (1.1 of 1.3 mm
# left): the hole of the third Choc V2 leg of SW17 would be 0.10 mm from it, 0.25 are needed.
PAD2_TRIM = 0.2
# Pad 1 of SW1 on F is 0.3 mm shorter at its end towards U1 (2.35 instead of 2.65 mm): else it
# is 0.27 mm from pads 19 and 20 of U1, and a solder bridge there while soldering U1 by hand (the
# right hand does not use this pad) shorts a row to a column. The socket's terminal of the left
# hand still ends on the pad. Only SW1 has this footprint (gen_schematic_roba.py).
SW1_PAD1_TRIM = 0.3


# ── Footprints (origin = part centre, coordinates as seen from F) ──
def switch_footprint(name="SW_Choc_reversible", trim=0.0):
    """Reversible Kailh Choc hot-swap socket (CPG135001S30) for Choc V1 and V2.

    Geometry from marbastlib, SW_choc_v2_HS_CPG135001S30_1u. B carries the socket of the
    right hand, F the same mirrored in x (left hand). Pad 1 = column, pad 2 = diode, on
    both sides. trim shortens pad 1 on F at its outer end, towards -x (SW1, see
    SW1_PAD1_TRIM). The holes are not plated, because each one also serves the other hand.
    Holes at +-5.5: side posts of Choc V1. Holes of 1.6 mm at (+-5.0, +5.15): the third
    (locating) leg of Choc V2 (marbastlib's MP pad at (-5.0, -5.15) as seen from the socket;
    Kailh CPG135301D03: hole 1.60, 5.00 and 5.15 from the centre). One of the two serves each
    hand, the other is a spare hole.
    """
    fp = new_footprint(name, smd=True)
    add_npth(fp, 0, 0, 5.0)
    add_npth(fp, 0, -5.95, 3.0)
    for s, layers in ((1, BACK), (-1, FRONT)):
        add_npth(fp, s * 5.0, -3.75, 3.0)
        add_npth(fp, s * 5.5, 0, 1.9)
        add_npth(fp, s * 5.0, 5.15, 1.6)
        cut = trim if layers == FRONT else 0.0
        add_smd(fp, "1", s * 8.245 + cut / 2, -3.75, 2.65 - cut, 2.6, layers)
        # corner cut off towards the other orientation's hole
        add_smd(fp, "2", -s * 3.245, -5.95, 2.65, 2.6, layers,
                (1.25, CHAMFER_BOTTOM_LEFT if s > 0 else CHAMFER_BOTTOM_RIGHT))
    h = SWITCH_BODY / 2
    for layer in (pcbnew.F_Fab, pcbnew.B_Fab):
        add_rect(fp, layer, -h, -h, h, h, 0.1)
    add_text(fp, "${REFERENCE}", 0, 3.55)
    return fp


def diode_footprint():
    """SOD-123 with pads on both sides, joined by vias. Pad 1 = cathode."""
    fp = new_footprint("D_SOD-123_reversible", smd=True)
    for number, s in (("1", -1), ("2", 1)):
        for layers in (FRONT, BACK):
            add_smd(fp, number, s * 1.725, 0, 1.2, 0.95, layers)
        add_pth(fp, number, s * 2.55, 0, JOINT_DIAMETER, VIA_DRILL)
    for layer in (pcbnew.F_SilkS, pcbnew.B_SilkS):
        for y in (-0.8, 0.8):
            add_line(fp, layer, -3.25, y, 1.1, y)
        add_line(fp, layer, -3.25, -0.8, -3.25, 0.8)      # closed end = cathode
        add_line(fp, layer, -0.55, -0.45, -0.55, 0.45, 0.2)
        for y in (-0.45, 0.45):                           # arrow towards the cathode
            add_line(fp, layer, -0.45, 0, 0.55, y)
        add_line(fp, layer, 0.55, -0.45, 0.55, 0.45)
    return fp


# Silkscreen below the notch, from the PCB's top edge (SM_TOP): the tips of the arrows, the five
# lines of text. The notch ends at SM_TOP + (NOTCH_DEPTH + SM_Y0 - SM_TOP) = 7.44.
ARROW_Y = 8.0
TEXT_Y = 11.4


def supermini_footprint():
    """SuperMini nRF52840, parts up, flat on the PCB: 2 x 13 holes, 2.54 mm pitch, 15.24 mm rows.

    Each side has its own 26 pads for a module on that side. Seen from there with the USB end
    up, 1-12 run down the left column, 13 is bottom right and 24 top right, with 25 above 1 and
    26 above 24 (USB end). So a number is on the left on F and on the right on B, both seen
    from F. No solder paste: soldered by hand, through the module's holes.
    """
    fp = new_footprint("SuperMini_nRF52840_SMD_reversible", smd=True)
    column = SM_ROW_SPACING / 2
    left = ["25", *map(str, range(1, 13))]
    right = ["26", *map(str, range(24, 12, -1))]
    for s, layers in ((1, FRONT), (-1, BACK)):
        for numbers, side in ((left, -s), (right, s)):        # side: seen from F
            for row, number in enumerate(numbers):
                short = side > 0 and row in SHORT_ROWS
                outside = SM_ROW_TO_PCB + (PAD_OUTSIDE_SHORT if short else PAD_OUTSIDE)
                inside = PAD_INSIDE_NOTCH if row < NOTCH_ROWS else PAD_INSIDE
                add_smd(fp, number, side * (column + (outside - inside) / 2), SM_PIN1_Y + (row - 1) * SM_PIN_PITCH,
                        inside + outside, PAD_WIDTH, (layers[0], layers[2]),
                        (PAD_CHAMFER, CHAMFER_TOP_RIGHT | CHAMFER_BOTTOM_RIGHT) if short else None)
    w = SM_WIDTH / 2
    gap = SM_PIN_PITCH / 2                                    # the outline shows between the pads
    dash = (SM_PIN_PITCH - PAD_WIDTH) / 2 - 0.2
    for s, fab, silk in ((1, pcbnew.F_Fab, pcbnew.F_SilkS), (-1, pcbnew.B_Fab, pcbnew.B_SilkS)):
        add_rect(fp, fab, -w, SM_TOP, w, SM_BOTTOM, 0.1)
        add_rect(fp, fab, -4.5, SM_PIN1_Y - SM_PIN1_TO_USB, 4.5, SM_TOP + 6.0, 0.1)  # USB-C
        for x in (-w, w):
            for row in range(12):
                y = SM_PIN1_Y + (row - 1) * SM_PIN_PITCH + gap
                add_line(fp, silk, x, y - dash, x, y + dash)
        add_line(fp, silk, -w, SM_BOTTOM, w, SM_BOTTOM)
        for x in (-4.2, 4.2):                                 # arrows to the USB end, below the notch
            for side in (-0.8, 0.8):
                add_line(fp, silk, x, SM_TOP + ARROW_Y, x + side, SM_TOP + ARROW_Y + 1.0)
            add_line(fp, silk, x - 0.8, SM_TOP + ARROW_Y + 1.0, x + 0.8, SM_TOP + ARROW_Y + 1.0)
        # Pin 1: a triangle beside the module that points at the pad, and a "1" outside it
        tip = -s * (column + SM_ROW_TO_PCB + PAD_OUTSIDE + 0.35)
        for a, b in (((tip, 0), (tip - s * 0.8, 0.5)), ((tip, 0), (tip - s * 0.8, -0.5)),
                     ((tip - s * 0.8, 0.5), (tip - s * 0.8, -0.5))):
            add_line(fp, silk, a[0], SM_PIN1_Y + a[1], b[0], SM_PIN1_Y + b[1])
        # raised towards the USB end: level with the pad, it touches "RESET" on B
        add_text(fp, "1", tip - s * 1.6, SM_PIN1_Y - 0.6, (silk,))
        # To be read before the module covers it
        for k, line in enumerate(("RIGHT HAND" if s > 0 else "LEFT HAND", "PARTS UP", "SOLDER FLAT", "ON THE PCB",
                                  "NO HEADERS")):
            add_text(fp, line, 0, SM_TOP + TEXT_Y + 1.7 * k, (silk,))
    add_text(fp, "USB END", 0, SM_TOP + ARROW_Y + 0.55)
    add_text(fp, "ANTENNA", 0, SM_BOTTOM - 1.5)
    return fp


def battery_footprint():
    """JST S2B-PH-SM4-TB on either side, opening towards -y.

    The pads have JST's contact numbers, as KiCad's JST_PH_S2B-PH-SM4-TB (turned by 180 degrees
    here): seen from the side it sits on, opening up, contact 1 is on the right, so 1 and 2 are
    swapped in x between F and B. Contact 1 = battery +, as on the plugs of batteries on sale
    (PHR, red wire in 1). The old board had + on the left: its batteries do not fit here.
    """
    fp = new_footprint("JST_S2B-PH-SM4-TB_reversible", smd=True)
    for s, layers, silk, fab in ((1, FRONT, pcbnew.F_SilkS, pcbnew.F_Fab),
                                 (-1, BACK, pcbnew.B_SilkS, pcbnew.B_Fab)):
        add_smd(fp, "1", s, 0, 1.0, 3.5, layers)
        add_smd(fp, "2", -s, 0, 1.0, 3.5, layers)
        for x in (-3.35, 3.35):
            add_smd(fp, "", x, -5.75, 1.5, 3.4, layers)
        add_rect(fp, fab, -3.95, -7.25, 3.95, 0.35, 0.1)
        add_line(fp, silk, -2.3, -7.25, 2.3, -7.25)
        for x in (-3.95, 3.95):
            add_line(fp, silk, x, -3.7, x, 0.35)
        add_text(fp, "+", s * 2.5, 1.3, (silk,), 1.2)
        add_text(fp, "-", -s * 2.5, 1.3, (silk,), 1.2)
    return fp


def power_switch_footprint():
    """MSK-12C02 slide switch on either side, lever towards +y.

    Pads and peg holes of KiCad's SW_SPDT_Shouhan_MSK12C02, on B mirrored in x. The two
    throws are interchangeable, so they are numbered by position instead of by the
    maker's numbers: pad 1 is the throw at x = +2.25 on both sides (maker's contact 1 on
    B, 3 on F). That way the lever has the same ON direction on both hands.
    """
    fp = new_footprint("MSK-12C02_reversible", smd=True)
    for x in (-1.5, 1.5):
        add_npth(fp, x, 0, 0.85)
    for s, layers, silk, fab in ((1, FRONT, pcbnew.F_SilkS, pcbnew.F_Fab),
                                 (-1, BACK, pcbnew.B_SilkS, pcbnew.B_Fab)):
        for number, x in (("1", 2.25), ("2", s * 0.75), ("3", -2.25)):
            if number == "2":      # shortened at the outer end: the 3rd leg hole of SW17 is beside it
                add_smd(fp, number, x, -1.95 + PAD2_TRIM / 2, 0.6, 1.3 - PAD2_TRIM, layers)
            else:
                add_smd(fp, number, x, -1.95, 0.6, 1.3, layers)
        for x in (-3.675, 3.675):
            for y in (-1.1, 1.1):
                add_smd(fp, "", x, y, 1.05, 0.7, layers)
        add_rect(fp, fab, -3.35, -1.4, 3.35, 1.4, 0.1)
        add_rect(fp, fab, -1.45, 1.4, 1.45, 2.85, 0.1)       # travel of the lever
        for x in (-3.45, 3.45):
            add_line(fp, silk, x, -0.4, x, 0.4)
    # The lever connects the common contact to the throw on its own side
    add_text(fp, "ON", 2.6, -3.9, angle=90)
    add_text(fp, "OFF", -2.6, -4.3, angle=90)
    return fp


def capacitor_footprint():
    """0603 on B."""
    fp = new_footprint("C_0603_back", smd=True)
    for number, x in (("1", -0.8), ("2", 0.8)):
        add_smd(fp, number, x, 0, 0.95, 1.0, BACK)
    add_rect(fp, pcbnew.B_CrtYd, -1.5, -0.75, 1.5, 0.75, 0.05)
    add_text(fp, "${REFERENCE}", 1.9, 0, (pcbnew.B_SilkS,), angle=90)
    return fp


def resistor_footprint():
    """0603 on B, name beside pad 1."""
    fp = new_footprint("R_0603_back", smd=True)
    for number, x in (("1", -0.8), ("2", 0.8)):
        add_smd(fp, number, x, 0, 0.95, 1.0, BACK)
    add_rect(fp, pcbnew.B_CrtYd, -1.5, -0.75, 1.5, 0.75, 0.05)
    add_text(fp, "${REFERENCE}", -2.1, 0, (pcbnew.B_SilkS,), angle=90)
    return fp


def mosfet_footprint():
    """SOT-23 on B, pads of KiCad's SOT-23_Handsoldering. As seen from F, so mirrored in x."""
    fp = new_footprint("SOT-23_back", smd=True)
    for number, x, y in (("1", 1.5, -0.95), ("2", 1.5, 0.95), ("3", -1.5, 0)):
        add_smd(fp, number, x, y, 1.9, 0.8, BACK)
    add_rect(fp, pcbnew.B_Fab, -0.65, -1.45, 0.65, 1.45, 0.1)
    add_rect(fp, pcbnew.B_CrtYd, -2.7, -1.7, 2.7, 1.7, 0.05)
    for y in (-1.65, 1.65):
        add_line(fp, pcbnew.B_SilkS, -0.65, y, 0.65, y)
    add_text(fp, "${REFERENCE}", 0, 3.3, (pcbnew.B_SilkS,), angle=90)
    return fp


def jumper_footprint():
    """Open solder jumper on B: KiCad's SolderJumper-2_P1.3mm_Open_Pad1.0x1.5mm."""
    fp = new_footprint("SolderJumper_back", smd=True)
    fp.SetAttributes(pcbnew.FP_SMD | pcbnew.FP_EXCLUDE_FROM_BOM | pcbnew.FP_EXCLUDE_FROM_POS_FILES
                     | pcbnew.FP_ALLOW_SOLDERMASK_BRIDGES)
    for number, x in (("1", -0.65), ("2", 0.65)):
        add_smd(fp, number, x, 0, 1.0, 1.5, (pcbnew.B_Cu, pcbnew.B_Mask))
    gap = pcbnew.PCB_SHAPE(fp)                   # no solder mask between the pads
    gap.SetShape(pcbnew.SHAPE_T_RECT)
    gap.SetStart(vec(-0.15, -0.75))
    gap.SetEnd(vec(0.15, 0.75))
    gap.SetFilled(True)
    gap.SetWidth(0)
    gap.SetLayer(pcbnew.B_Mask)
    fp.Add(gap)
    add_rect(fp, pcbnew.B_CrtYd, -1.65, -1.25, 1.65, 1.25, 0.05)
    add_text(fp, "${REFERENCE}", 0, -1.6, (pcbnew.B_SilkS,))
    add_text(fp, "BRIDGE IF", 1.2, 1.9, (pcbnew.B_SilkS,))
    add_text(fp, "NO Q1", 1.2, 3.4, (pcbnew.B_SilkS,))
    return fp


def reset_footprint():
    """2-pin through-hole tactile switch, 6 x 3.5 mm body, 6.5 mm pin pitch.

    Rings of 0.3 mm instead of KiCad's 0.475: pads of U1 are beside pin 1.
    """
    fp = new_footprint("SW_PUSH_6x3.5mm_reversible")
    for number, x in (("1", -3.25), ("2", 3.25)):
        add_pth(fp, number, x, 0, 1.9, 1.3)
    for fab, silk in ((pcbnew.F_Fab, pcbnew.F_SilkS), (pcbnew.B_Fab, pcbnew.B_SilkS)):
        add_rect(fp, fab, -3, -1.75, 3, 1.75, 0.1)
        for y in (-1.75, 1.75):
            add_line(fp, silk, -3, y, 3, y)
    add_text(fp, "RESET", 0, -2.7)
    return fp


def old_footprint(name):
    """Through-hole footprint of the old board, unchanged except for the texts."""
    fp = pcbnew.FootprintLoad(CUSTOM_FP, name)
    fp.SetFPID(pcbnew.LIB_ID("roba", name))
    fp.SetReference("REF**")
    fp.Reference().SetVisible(False)
    fp.Value().SetVisible(False)
    add_text(fp, "SENSOR (RIGHT ONLY)", 3.9, 0, angle=90)
    return fp


FOOTPRINTS = {fp_name: factory for fp_name, factory in (
    ("SW_Choc_reversible", switch_footprint),
    ("SW_Choc_reversible_SW1", lambda: switch_footprint("SW_Choc_reversible_SW1", SW1_PAD1_TRIM)),
    ("D_SOD-123_reversible", diode_footprint),
    ("SuperMini_nRF52840_SMD_reversible", supermini_footprint),
    ("JST_S2B-PH-SM4-TB_reversible", battery_footprint),
    ("C_0603_back", capacitor_footprint),
    ("R_0603_back", resistor_footprint),
    ("SOT-23_back", mosfet_footprint),
    ("SolderJumper_back", jumper_footprint),
    ("SW_PUSH_6x3.5mm_reversible", reset_footprint),
    ("pmw3610_connector", lambda: old_footprint("pmw3610_connector")),
    ("MSK-12C02_reversible", power_switch_footprint),
)}


def write_library():
    """Write the footprints of this generator; others in roba.pretty (made by hand) stay."""
    os.makedirs(FP_LIB, exist_ok=True)
    io = pcbnew.PCB_IO_KICAD_SEXPR()
    for name, factory in FOOTPRINTS.items():
        old = os.path.join(FP_LIB, name + ".kicad_mod")
        if os.path.exists(old):
            os.remove(old)
        io.FootprintSave(FP_LIB, factory())


# ── Old board: everything that is mechanically fixed ──
def read_old_board():
    board = pcbnew.LoadBoard(OLD_PCB)

    def where(ref):
        fp = board.FindFootprintByReference(ref)
        p = fp.GetPosition()
        return mm(p.x), mm(p.y), fp.GetOrientationDegrees()

    keys = {}
    for row in range(N_ROWS):
        for col in range(N_COLS):
            # Old numbering is column-major, new numbering is row-major.
            new, old = N_COLS * row + col + 1, N_ROWS * col + row + 1
            sw, d = (board.FindFootprintByReference(f"{p}{old}") for p in ("SW", "D"))
            nets = (next(p.GetNetname() for p in sw.Pads() if p.GetNumber() == "1"),
                    next(p.GetNetname() for p in d.Pads() if p.GetNumber() == "1"))
            if nets != (f"Col{col}", f"Row{row}"):
                raise SystemExit(f"old SW{old} is {nets}, expected Col{col}/Row{row}")
            x, y, rot = where(f"SW{old}")
            dx, dy = rotate(0, -0.025, rot)      # the old origin is off the key centre
            keys[f"SW{new}"] = (x + dx, y + dy, rot)
    return {"keys": keys, "J1": where("J1"),
            "holes": [where(f"J{n}") for n in range(2, 8)]}


# ── Outline ──
def outline_corners(ux, uy):
    """OUTLINE with the height of U1's centre filled in, and the notch under its USB-C socket
    cut into the top edge (U1's centre at ux, uy). Corners are (x, y) or (x, y, radius)."""
    top = round(uy + SM_TOP, 3)
    bottom = round(uy + SM_Y0 + NOTCH_DEPTH, 3)
    left, right = round(ux - NOTCH_HALF, 3), round(ux + NOTCH_HALF, 3)
    pts = [(c[0], top if c[1] is None else c[1], *c[2:]) for c in OUTLINE]
    return pts[:1] + [(left, top, NOTCH_R_OUTSIDE), (left, bottom, NOTCH_R_INSIDE),
                      (right, bottom, NOTCH_R_INSIDE), (right, top, NOTCH_R_OUTSIDE)] + pts[1:]


def rounded_outline(pts):
    """The corners as edges: lines [start, end] and corner arcs [start, mid, end]."""
    n = len(pts)
    corners = []
    for i, p in enumerate(pts):
        a, b = pts[i - 1], pts[(i + 1) % n]
        radius = p[2] if len(p) > 2 else CORNER_R
        u = [((q[0] - p[0]) / math.dist(q[:2], p[:2]), (q[1] - p[1]) / math.dist(q[:2], p[:2])) for q in (a, b)]
        half = math.acos(u[0][0] * u[1][0] + u[0][1] * u[1][1]) / 2
        if half > math.radians(85):              # nearly straight: no arc
            corners.append([p[:2]])
            continue
        r = min(radius, 0.45 * math.tan(half) * min(math.dist(p[:2], a[:2]), math.dist(p[:2], b[:2])))
        cut = r / math.tan(half)
        bisector = (u[0][0] + u[1][0], u[0][1] + u[1][1])
        k = (r / math.sin(half) - r) / math.hypot(*bisector)
        corners.append([(p[0] + cut * u[0][0], p[1] + cut * u[0][1]),
                        (p[0] + k * bisector[0], p[1] + k * bisector[1]),
                        (p[0] + cut * u[1][0], p[1] + cut * u[1][1])])
    edges = []
    for i, corner in enumerate(corners):
        if len(corner) == 3:
            edges.append(corner)
        edges.append([corner[-1], corners[(i + 1) % n][0]])
    return edges


def add_board_outline(board, edges):
    for e in edges:
        seg = pcbnew.PCB_SHAPE(board)
        if len(e) == 3:
            seg.SetShape(pcbnew.SHAPE_T_ARC)
            seg.SetArcGeometry(vec(*e[0]), vec(*e[1]), vec(*e[2]))
        else:
            seg.SetShape(pcbnew.SHAPE_T_SEGMENT)
            seg.SetStart(vec(*e[0]))
            seg.SetEnd(vec(*e[1]))
        seg.SetLayer(pcbnew.Edge_Cuts)
        seg.SetWidth(mm_to_nm(0.1))
        board.Add(seg)


def outline_polygon(edges):
    """Edges in order -> closed polygon (arcs as start-mid-end)."""
    return [p for e in edges for p in e[:-1]]


def add_antenna_keepout(board, x, y):
    """No copper at the module's antenna end (x, y = module centre).

    Under the antenna, between the pin columns, and 1 mm beyond the module's end: no tracks and
    no pour on either layer. Beside it the pads of pins 11 and 12 are on the left on F and on
    the right on B. There a bar between pins 10 and 11 stops everything that would run down
    beside the module, so that only these two leave from there; the other column of the same
    layer (pins 13 and 14, not used) is closed. The pour stays out of the full width.
    """
    top, end = SM_BOTTOM - SM_ANTENNA, SM_BOTTOM + 1.0
    inner = SM_ROW_SPACING / 2 - PAD_WIDTH / 2 - 0.45
    left = TOP_LEFT_X - x - 0.5                          # to the board's edge
    below = SM_PIN1_Y + 9 * SM_PIN_PITCH + PAD_WIDTH / 2 + 0.2       # pins 10 and 15
    bar = below + 0.44
    F, B = route_pcb.COPPER
    for layers, no_tracks, area in (((F, B), True, rect(-inner, top, inner, end)),
                                    ((F, B), False, rect(left, top, 11.5, end)),
                                    ((F,), True, rect(left, below, -inner, bar)),
                                    ((F,), True, rect(inner, below, 9.4, end)),
                                    ((F,), True, rect(9.4, below, 11.5, SM_BOTTOM - 0.3)),
                                    ((B,), True, rect(inner, below, 11.5, bar)),
                                    ((B,), True, rect(left, below, -inner, end))):
        add_keepout(board, "antenna", place(area, x, y, 0), no_tracks, layers=layers)


def add_charge_pad_keepouts(board, x, y):
    """No copper under the module's bare charge current pads (x, y = module centre), on the layer
    the module lies on: F on the right hand, B on the left, where +x of the module is -x here.
    Two rule areas a side: no tracks, vias or pour, and a larger one without pour alone."""
    F, B = route_pcb.COPPER
    for layer, s in ((F, 1), (B, -1)):
        for name, (x1, x2), (y1, y2), no_tracks in (
                ("module charge pads", CHARGE_PADS_X, CHARGE_PADS_Y, True),
                ("module charge pads pour", CHARGE_POUR_X, CHARGE_POUR_Y, False)):
            area = rect(min(s * x1, s * x2), SM_Y0 + y1, max(s * x1, s * x2), SM_Y0 + y2)
            add_keepout(board, name, place(area, x, y, 0), no_tracks, layers=(layer,))


def add_keepout(board, name, area, no_tracks=True, no_pour=True, layers=route_pcb.COPPER):
    """Rule area. Without tracks, vias and pour; or without pour alone, or without vias alone."""
    z = pcbnew.ZONE(board)
    z.SetIsRuleArea(True)
    z.SetZoneName(name)
    z.SetDoNotAllowTracks(no_tracks)
    z.SetDoNotAllowVias(no_tracks or not no_pour)
    z.SetDoNotAllowCopperPour(no_pour)
    z.SetDoNotAllowPads(False)
    z.SetDoNotAllowFootprints(False)
    lset = pcbnew.LSET()
    for layer in layers:
        lset.AddLayer(layer)
    z.SetLayerSet(lset)
    z.Outline().NewOutline()
    for p in area:
        z.Outline().Append(vec(*p))
    board.Add(z)


# ── Netlist ──
def read_netlist():
    """({(ref, pad): net}, {ref: (footprint, value, symbol id, not fitted)})"""
    subprocess.run(["kicad-cli", "sch", "export", "netlist", "-o", NET_FILE, SCH_FILE],
                   check=True, capture_output=True, text=True)
    with open(NET_FILE) as f:
        text = f.read().replace(HERE + os.sep, "")      # the file is published: no folder names of this PC
    with open(NET_FILE, "w") as f:
        f.write(text)
    pad_nets = {}
    for block in re.split(r'(?=\(net \(code)', text[text.index("(nets"):])[1:]:
        name = re.search(r'\(name\s+"([^"]*)"', block).group(1)
        for ref, pin in re.findall(r'\(node\s+\(ref\s+"([^"]*)"\)\s+\(pin\s+"([^"]*)"', block):
            pad_nets[(ref, pin)] = name
    parts = {}
    for block in re.split(r'(?=\(comp \(ref)', text[:text.index("(libparts")])[1:]:
        ref = re.search(r'\(ref "([^"]*)"', block).group(1)
        value = re.search(r'\(value "([^"]*)"', block).group(1)
        footprint = re.search(r'\(footprint "roba:([^"]*)"', block).group(1)
        parts[ref] = (footprint, value, re.findall(r'\(tstamps "([^"]*)"', block)[-1],
                      '(name "dnp")' in block)
    return pad_nets, parts


def assign_nets(board, pad_nets):
    """Assign nets to pads and check that every netlist pin found a pad."""
    items = {}
    for name in sorted(set(pad_nets.values())):
        items[name] = pcbnew.NETINFO_ITEM(board, name)
        board.Add(items[name])
    found = set()
    for fp in board.GetFootprints():
        for pad in fp.Pads():
            key = (fp.GetReference(), pad.GetNumber())
            if key in pad_nets:
                pad.SetNet(items[pad_nets[key]])
                found.add(key)
    missing = sorted(set(pad_nets) - found)
    print(f"  Netlist pins mapped to pads: {len(found)}/{len(pad_nets)}, "
          f"missing: {missing or 'none'}")
    if missing:
        raise SystemExit("netlist pins without a pad")


# ── Geometry: convex polygons as point lists ──
GAP = 0.3                     # mm between occupied areas
EDGE_GAP = 0.6                # mm between occupied areas and the outline


def rect(x1, y1, x2, y2):
    return [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]


def disc(x, y, r, n=16):
    r /= math.cos(math.pi / n)               # circumscribed
    return [(x + r * math.cos(2 * math.pi * i / n), y + r * math.sin(2 * math.pi * i / n))
            for i in range(n)]


def place(poly, x, y, rot):
    return [(x + dx, y + dy) for dx, dy in (rotate(*p, rot) for p in poly)]


def separation(a, b):
    """Largest gap along any edge normal; never more than the true distance."""
    best = -1e9
    for poly in (a, b):
        for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
            length = math.hypot(x2 - x1, y2 - y1)
            if length < 1e-6:
                continue
            nx, ny = (y2 - y1) / length, (x1 - x2) / length
            pa = [nx * x + ny * y for x, y in a]
            pb = [nx * x + ny * y for x, y in b]
            best = max(best, min(pb) - max(pa), min(pa) - max(pb))
    return best


def boxes_apart(a, b, gap):
    """Quick test: are the bounding boxes at least gap apart?"""
    return any(max(p[k] for p in a) + gap <= min(p[k] for p in b)
               or max(p[k] for p in b) + gap <= min(p[k] for p in a) for k in (0, 1))


def segment_distance(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = max(0, min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy)))
    return math.dist(p, (a[0] + t * dx, a[1] + t * dy))


def disc_gap(x, y, radius, poly):
    """Distance between a disc and a convex polygon; negative when its centre is inside."""
    if separation([(x, y), (x + 1e-3, y), (x, y + 1e-3)], poly) < 0:
        return -radius
    return min(segment_distance((x, y), a, b)
               for a, b in zip(poly, poly[1:] + poly[:1]) if a != b) - radius


def edge_margin(outline, poly):
    """Distance of a convex polygon to the outline, negative when not inside it."""
    def side(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    pairs = list(zip(outline, outline[1:] + outline[:1]))
    mine = [(c, d) for c, d in zip(poly, poly[1:] + poly[:1]) if c != d]
    x, y = poly[0]
    hit = False
    for (x1, y1), (x2, y2) in pairs:
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            hit = not hit
    if not hit or any(side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0
                      for a, b in pairs for c, d in mine):
        return -1.0
    return min(min(segment_distance(p, a, b) for p in poly for a, b in pairs),
               min(segment_distance(q, c, d) for q in outline for c, d in mine))


def pad_polygons(fp):
    """Copper or hole of every pad, as convex polygons in board coordinates."""
    polys = []
    for pad in fp.Pads():
        shape = pcbnew.SHAPE_POLY_SET()
        pad.TransformShapeToPolygon(shape, pad.GetPrincipalLayer(), 0, mm_to_nm(0.02),
                                    pcbnew.ERROR_OUTSIDE)
        line = shape.Outline(0)
        polys.append([(mm(line.CPoint(i).x), mm(line.CPoint(i).y))
                      for i in range(line.PointCount())])
    return polys


# ── Placement cost ──
class RouteCost:
    """How hard is a placement to route? After dash-mini-v2/placement/v2/place_v2.py.

    cost = 1.0 HPWL of the pins (power nets x 2) + 4 per crossing of the ratsnest
           + 0.6 pin direction (length of ratsnest lines leaving a pin backwards,
             across its own part) + 0.05 RUDY (wiring demand above half the capacity
             of a 1 mm cell)
    GND is left out: the pour carries it. Weights as in place_v2.py.
    """
    WEIGHTS = {"full": (1.0, 4.0, 0.6, 0.05), "hpwl": (1.0, 0.0, 0.0, 0.0)}
    CELL = 1.0

    def __init__(self, outline, mode="full"):
        self.w = self.WEIGHTS[mode]
        self.x0, self.y0 = min(p[0] for p in outline), min(p[1] for p in outline)
        self.shape = (int(max(p[0] for p in outline) - self.x0) + 2,
                      int(max(p[1] for p in outline) - self.y0) + 2)
        self.capacity = 2 * self.CELL / (SIGNAL_WIDTH + CLEARANCE) * self.CELL * 0.5

    def net(self, name, pins):
        """pins: [(x, y, escape x, escape y)] -> (hpwl, segments, direction, box)."""
        xs, ys = [p[0] for p in pins], [p[1] for p in pins]
        hpwl = (max(xs) - min(xs) + max(ys) - min(ys)) * (2 if name in POWER_NETS else 1)
        segments, direction = [], 0.0
        dist = {i: (abs(p[0] - pins[0][0]) + abs(p[1] - pins[0][1]), 0)
                for i, p in enumerate(pins) if i}
        while dist:                          # minimum spanning tree, Manhattan
            b = min(dist, key=dist.get)
            a = dist.pop(b)[1]
            (ax, ay, ex, ey), (bx, by, fx, fy) = pins[a], pins[b]
            segments.append((ax, ay, bx, by))
            direction += max(0.0, -(ex * (bx - ax) + ey * (by - ay)))
            direction += max(0.0, fx * (bx - ax) + fy * (by - ay))
            for i in dist:
                d = abs(pins[i][0] - bx) + abs(pins[i][1] - by)
                if d < dist[i][0]:
                    dist[i] = (d, b)
        return hpwl, segments, direction, (min(xs), min(ys), max(xs), max(ys))

    def total(self, nets, static=None):
        """nets: {name: pins}. static: result of prepare() for nets that never move."""
        done = [self.net(n, pins) for n, pins in nets.items() if len(pins) > 1]
        hpwl, direction = sum(d[0] for d in done), sum(d[2] for d in done)
        seg = np.array([s for d in done for s in d[1]], float).reshape(-1, 4)
        ids = np.array([i for i, d in enumerate(done) for _ in d[1]], int)
        cross = self.crossings(seg, seg, ids, ids) // 2
        demand = np.zeros(self.shape) if static is None else static[2].copy()
        for d in done:
            x1, y1, x2, y2 = d[3]
            w, h = max(x2 - x1, self.CELL), max(y2 - y1, self.CELL)
            i, j = int(x1 - self.x0), int(y1 - self.y0)
            demand[max(i, 0):int(x2 - self.x0) + 1, max(j, 0):int(y2 - self.y0) + 1] += \
                (w + h) / (w * h)
        if static is not None:
            hpwl, direction = hpwl + static[0], direction + static[1]
            cross += static[4] + self.crossings(seg, static[3], ids, np.full(len(static[3]), -1))
        rudy = float(np.clip(demand - self.capacity, 0, None).sum())
        value = sum(w * v for w, v in zip(self.w, (hpwl, cross, direction, rudy)))
        return value, (hpwl, cross, direction, rudy), demand, seg

    def prepare(self, nets):
        _, (hpwl, cross, direction, _), demand, seg = self.total(nets)
        return hpwl, direction, demand, seg, cross

    @staticmethod
    def crossings(a, b, na, nb):
        """crossings_ab() from place_v2.py."""
        if not len(a) or not len(b):
            return 0

        def o(px, py, qx, qy, rx, ry):
            return (qx - px) * (ry - py) - (qy - py) * (rx - px)
        ax, ay, bx, by = (a[:, k, None] for k in range(4))
        cx, cy, dx, dy = (b[None, :, k] for k in range(4))
        x = (o(ax, ay, bx, by, cx, cy) * o(ax, ay, bx, by, dx, dy) < -1e-9) & \
            (o(cx, cy, dx, dy, ax, ay) * o(cx, cy, dx, dy, bx, by) < -1e-9) & \
            (na[:, None] != nb[None, :])
        return int(x.sum())


def routing_pins(fp):
    """[(pad number, x, y, escape x, escape y)] in board coordinates.

    An SMD pad right next to a plated hole of the same number is left out: the hole
    stands for it on both layers. The escape direction points from the part's centre
    to the pad along the larger axis; single-row connectors have none.
    """
    pads = [p for p in fp.Pads() if p.GetNumber()]
    holes = [p for p in pads if p.GetAttribute() == pcbnew.PAD_ATTRIB_PTH]
    origin = fp.GetPosition()
    pins = []
    for p in pads:
        pos = p.GetPosition()
        if p not in holes and any(h.GetNumber() == p.GetNumber()
                                  and (h.GetPosition() - pos).EuclideanNorm() < mm_to_nm(1)
                                  for h in holes):
            continue
        ex = ey = 0.0
        if fp.GetReference() not in ("J1", "SW21"):
            lx, ly = rotate(mm(pos.x - origin.x), mm(pos.y - origin.y), -fp.GetOrientationDegrees())
            local = (math.copysign(1, lx), 0) if abs(lx) >= abs(ly) else (0, math.copysign(1, ly))
            if fp.GetReference() == "U1":
                local = (math.copysign(1, lx), 0)
            ex, ey = rotate(*local, fp.GetOrientationDegrees())
        pins.append((p.GetNumber(), mm(pos.x), mm(pos.y), ex, ey))
    return pins


# ── Placement ──
# Socket body of both orientations together; its contacts lie on the pads
SOCKET = (rect(-7.55, -6.2, 7.55, -1.45), rect(-2.5, -8.35, 2.5, -3.6))
SW21_Y = 117.3
DIODE_Y = 5.45                # diode below the key centre, opposite the socket
POWER_SWITCH = rect(-4.25, -2.7, 4.25, 2.9)
CAP_MAX_DIST = 5.0            # mm from capacitor VCC pad to the VCC pin it serves
CAP_SERVES = {"C1": ("U1", "21"), "C2": ("J1", "4")}
RESET = ((123.83, 57.80, 0), rect(-4.4, -3.3, 4.4, 2.0))      # RSW1: position, occupied area
# Case holes: 2.2 mm, not plated, for M2 screws. Their seats (copper-free areas, keepouts) are
# the size they had for the M4 holes of the earlier board, and the holes did not move.
MOUNT_FOOTPRINT = "MountingHole_2.2mm_M2"   # KiCad standard footprint
HOLE_EDGE_R = 2.15            # edge distance of a hole is measured from this radius, as before
SPACER_RADII = (3.5, 3.0, 2.6)   # spacer or screw head on either side
# Copper stays this far from the centre of a case hole: a screw head, nut or spacer (the M4
# nut of the earlier board was 8 mm across corners) that scratches the solder mask must not touch the battery.
HOLE_KEEPOUT = 4.25
QUARTERS = (0, 90, 180, 270)

# Occupied area of the free parts, relative to the part
BODIES = {
    "J2": rect(-4.5, -7.6, 4.5, 2.4),        # its cable leaves over the board's edge
    "C1": rect(-1.4, -0.8, 2.4, 0.8),
    "C2": rect(-1.4, -0.8, 2.4, 0.8),
}
# Where they are. Only a part that touches something is moved. J2 opens towards the top edge.
KEEP = {"J2": (133.1, 58.12, 0), "C1": (120.65, 62.6, 90), "C2": (191.58, 130.51, 90)}
# Optional parts on B: position, and occupied area relative to the part. Outside the
# switch bodies, so that an iron reaches them on both hands.
OPTION = {"Q1": ((116.0, 122.9, 90), rect(-2.45, -1.45, 2.45, 1.45)),
          "R1": ((113.4, 122.2, -90), rect(-1.3, -0.5, 1.3, 0.5)),
          "JP1": ((110.45, 122.4, 0), rect(-1.15, -0.75, 1.15, 0.75))}


def place_holes(holes, pads, live, others, outline):
    """Move each M2 hole as little as possible until its spacer clears all pads, and
    HOLE_KEEPOUT the live ones (battery and VCC); add_keepout() does it for tracks.

    Where a full-size spacer finds no room within 5 mm, a smaller one is tried; the
    smallest still keeps the hole itself 0.5 mm away from copper.
    """
    ring = [(0.0, 0.0)] + [(r / 10 * math.cos(a / 18 * math.pi), r / 10 * math.sin(a / 18 * math.pi))
                           for r in range(2, 51, 2) for a in range(36)]
    result = []
    for i, (x0, y0, _) in enumerate(holes, 1):
        near = [p for p in pads if math.dist(p[0], (x0, y0)) < 20]

        def fits(x, y, radius):
            return (all(disc_gap(x, y, radius, p) >= 0.1 for p in near)
                    and all(disc_gap(x, y, HOLE_KEEPOUT, p) >= 0 for p in live)
                    and all(disc_gap(x, y, radius, p) >= 0.25 for p in others)
                    and edge_margin(outline, disc(x, y, HOLE_EDGE_R)) >= 1.5)
        for radius in SPACER_RADII:
            spot = next(((x0 + dx, y0 + dy) for dx, dy in ring if fits(x0 + dx, y0 + dy, radius)), None)
            if spot:
                break
        else:
            raise SystemExit(f"no room for H{i}")
        print(f"    H{i}: ({spot[0]:.2f}, {spot[1]:.2f}), moved {math.dist(spot, (x0, y0)):.1f} mm, "
              f"free diameter {2 * radius:.1f} mm")
        result.append((round(spot[0], 2), round(spot[1], 2)))
    return result


def optimise_placement(fixed, makers, blocks, outline, pad_nets, mode,
                       seeds=(1, 2, 3, 4), steps=12000):
    """Simulated annealing over {ref: (x, y, rot)} for the free parts, RouteCost.

    blocks: areas no free part may touch. They hold for both PCB sides, because
    each side is the upper one on one of the hands.
    """
    refs = list(makers)
    model = RouteCost(outline, mode)
    fixed_pins, spots = defaultdict(list), defaultdict(list)
    for fp in fixed:
        for num, *pin in routing_pins(fp):
            spots[(fp.GetReference(), num)].append(pin[:2])
            net = pad_nets.get((fp.GetReference(), num))
            if net and net != GND:
                fixed_pins[net].append(tuple(pin))
    free_pins = defaultdict(list)            # net -> [(ref, local pin)]
    pad1 = {}
    for ref in refs:
        fp = makers[ref]()
        fp.SetReference(ref)
        for num, *pin in routing_pins(fp):
            pad1.setdefault(ref, pin[:2])
            net = pad_nets.get((ref, num))
            if net and net != GND:
                free_pins[net].append((ref, pin))
    static = model.prepare({n: p for n, p in fixed_pins.items() if n not in free_pins})

    def clear(a, b):
        return boxes_apart(a, b, GAP) or separation(a, b) >= GAP

    def nets_at(pl):
        result = {}
        for net, pins in free_pins.items():
            moved = []
            for ref, (px, py, ex, ey) in pins:
                x, y, rot = pl[ref]
                dx, dy = rotate(px, py, rot)
                moved.append((x + dx, y + dy, *rotate(ex, ey, rot)))
            result[net] = fixed_pins[net] + moved
        return result

    def cap_distance(pl, ref):
        dx, dy = rotate(*pad1[ref], pl[ref][2])
        return min(math.dist((pl[ref][0] + dx, pl[ref][1] + dy), spot) for spot in spots[CAP_SERVES[ref]])

    def cost(pl):
        return model.total(nets_at(pl), static)[0] + 3 * sum(cap_distance(pl, r) for r in CAP_SERVES)

    def legal(pl, ref):
        mine = place(BODIES[ref], *pl[ref])
        if ref in CAP_SERVES and cap_distance(pl, ref) > CAP_MAX_DIST:
            return False
        return (all(clear(mine, b) for b in blocks)
                and edge_margin(outline, mine) >= EDGE_GAP
                and all(clear(mine, place(BODIES[o], *pl[o])) for o in pl if o != ref))

    xs, ys = [p[0] for p in outline], [p[1] for p in outline]
    centre = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
    start_at = {"C1": (spots[CAP_SERVES["C1"]][0], 6), "C2": (spots[CAP_SERVES["C2"]][0], 6),
                "J2": (KEEP["J2"][:2], 5)}
    rotations = {"J2": (0,)}                 # opening towards the top edge

    kept = {ref: KEEP[ref] for ref in refs if legal(KEEP, ref)}
    free = [ref for ref in refs if ref not in kept]
    print(f"    kept in place: {', '.join(kept) or 'none'}; to place: {', '.join(free) or 'none'}")
    if not free:
        return kept

    def anneal(seed):
        rng = random.Random(seed)
        pl = dict(kept)
        for ref in free:
            (cx, cy), r = start_at.get(ref, (centre, max(xs) - min(xs)))
            for _ in range(20000):
                pl[ref] = (cx + rng.uniform(-r, r), cy + rng.uniform(-r, r),
                           rng.choice(rotations.get(ref, QUARTERS)))
                if legal(pl, ref):
                    break
            else:
                raise SystemExit(f"no legal start position for {ref}")
        cur = best_c = start = cost(pl)
        best = dict(pl)
        for step in range(steps):
            t = 20.0 * (0.02 / 20.0) ** (step / steps)
            ref = rng.choice(free)
            x, y, rot = pl[ref]
            if rng.random() < 0.25:
                rot = rng.choice(rotations.get(ref, QUARTERS))
            reach = 0.2 + 25.0 * (t / 20.0) ** 0.5
            trial = dict(pl)
            trial[ref] = (round(x + rng.gauss(0, reach), 2), round(y + rng.gauss(0, reach), 2), rot)
            if not legal(trial, ref):
                continue
            new = cost(trial)
            if new < cur or rng.random() < math.exp((cur - new) / t):
                pl, cur = trial, new
                if cur < best_c:
                    best, best_c = dict(pl), cur
        print(f"    seed {seed}: cost {start:.0f} -> {best_c:.0f}")
        return best_c, best

    _, best = min((anneal(seed) for seed in seeds), key=lambda r: r[0])
    for ref in refs:
        print("    {:<4} x={:7.2f} y={:7.2f} rot={}".format(ref, *best[ref]))
    return best


# ── Notes on the board: which hand is up, and where its parts are ──
# Each face tells the builder what lies on the other face for the hand that has this face up.
NOTES = ((pcbnew.F_SilkS, "RIGHT HAND: SOCKETS +\nDIODES ON OTHER SIDE"),
         (pcbnew.B_SilkS, "LEFT HAND: SOCKETS +\nDIODES ON OTHER SIDE"))
NOTE_SIZE, NOTE_THICKNESS = 1.0, 0.15
NOTE_CLEARANCE = 0.4         # mm to everything else, and to the outline


def note_text(board, layer, text, x, y, angle):
    t = pcbnew.PCB_TEXT(board)
    t.SetText(text)
    t.SetLayer(layer)
    t.SetTextSize(vec(NOTE_SIZE, NOTE_SIZE))
    t.SetTextThickness(mm_to_nm(NOTE_THICKNESS))
    t.SetMirrored(layer == pcbnew.B_SilkS)       # readable from its own side
    t.SetTextAngleDegrees(angle)
    t.SetPosition(vec(x, y))
    return t


def text_box(t):
    box = t.GetBoundingBox()
    return rect(mm(box.GetLeft()), mm(box.GetTop()), mm(box.GetRight()), mm(box.GetBottom()))


def silk_boxes(board):
    """Boxes of the silkscreen drawings and texts of all footprints."""
    boxes = []
    for fp in board.GetFootprints():
        for g in fp.GraphicalItems():
            if g.GetLayer() in (pcbnew.F_SilkS, pcbnew.B_SilkS) and (g.GetClass() != "PCB_TEXT" or g.IsVisible()):
                box = g.GetBoundingBox()
                boxes.append(rect(mm(box.GetLeft()), mm(box.GetTop()), mm(box.GetRight()), mm(box.GetBottom())))
    return boxes


def find_note_spot(board, layer, text, taken, outline):
    """(x, y, angle) of the anchor of the first free place, or None."""
    xs, ys = [p[0] for p in outline], [p[1] for p in outline]
    for angle in (0, 90):
        box = note_text(board, layer, text, 0, 0, angle).GetBoundingBox()
        w, h = mm(box.GetWidth()), mm(box.GetHeight())
        cx0, cy0 = mm(box.GetCenter().x), mm(box.GetCenter().y)          # centre of the box, from the anchor
        for iy in range(int((max(ys) - min(ys)) / 0.5) + 1):
            for ix in range(int((max(xs) - min(xs)) / 0.5) + 1):
                x, y = min(xs) + ix * 0.5, min(ys) + iy * 0.5             # centre of the box
                mine = rect(x - w / 2 - NOTE_CLEARANCE, y - h / 2 - NOTE_CLEARANCE,
                            x + w / 2 + NOTE_CLEARANCE, y + h / 2 + NOTE_CLEARANCE)
                if edge_margin(outline, rect(x - w / 2, y - h / 2, x + w / 2, y + h / 2)) >= NOTE_CLEARANCE \
                        and all(boxes_apart(mine, b, 0) or separation(mine, b) > 0 for b in taken):
                    return x - cx0, y - cy0, angle
    return None


def add_notes(board, blocked, outline):
    """One text of two lines on each face, in the first free place found: clear of everything
    in `blocked` (pads, holes, switch bodies, sockets, the seats of the case holes, other
    parts and their silkscreen) and of the outline by NOTE_CLEARANCE. The two faces get
    different places if there are two, else the same one (they cannot touch: other faces).
    Horizontal or vertical, searched in steps of 0.5 mm from the top left."""
    base = list(blocked) + silk_boxes(board)
    placed = []
    for layer, text in NOTES:
        spot = find_note_spot(board, layer, text, base + placed, outline) or \
            find_note_spot(board, layer, text, base, outline)
        if not spot:
            raise SystemExit(f"no room for the note on {board.GetLayerName(layer)}")
        t = note_text(board, layer, text, *spot)
        board.Add(t)
        placed.append(text_box(t))
        print(f"  Note on {board.GetLayerName(layer)}: anchor ({spot[0]:.1f}, {spot[1]:.1f}), {spot[2]} degrees, "
              f"box {mm(t.GetBoundingBox().GetWidth()):.1f} x {mm(t.GetBoundingBox().GetHeight()):.1f} mm")


def board_nets(board):
    nets = defaultdict(list)
    for fp in board.GetFootprints():
        names = {p.GetNumber(): p.GetNetname() for p in fp.Pads()}
        for num, *pin in routing_pins(fp):
            if names[num] and names[num] != GND:
                nets[names[num]].append(tuple(pin))
    return nets


def print_cost(board, outline):
    _, (hpwl, cross, direction, rudy), _, _ = RouteCost(outline).total(board_nets(board))
    print(f"  Estimate: HPWL {hpwl:.0f} mm, {cross} crossings, pin direction {direction:.0f}, "
          f"RUDY overflow {rudy:.0f}")


def suggest_pins(board, outline, mode, steps=30000):
    """Annealing over the GPIO map with the placement's cost; prints GPIO_NETS."""
    from gen_schematic_roba import FAST_PINS, GPIO_NETS, U1_PORTS
    u1 = defaultdict(list)                   # two pads per number, one on each side
    for num, *pin in routing_pins(board.FindFootprintByReference("U1")):
        u1[int(num)].append(tuple(pin))
    usable = [n for n, port in U1_PORTS.items() if port.startswith("P") and n not in (13, 14)]
    nets = board_nets(board)
    mine = {pin for pins in u1.values() for pin in pins}
    rest = {net: [p for p in nets["/" + net] if p not in mine] for net in GPIO_NETS.values()}
    model = RouteCost(outline, mode)
    static = model.prepare({n: p for n, p in nets.items() if n.strip("/") not in rest})

    def cost(pins):
        return model.total({n: rest[n] + u1[p] for p, n in pins.items() if n}, static)[0]

    def allowed(pins):
        return all(n not in ("SCLK", "SDIO") or p in FAST_PINS for p, n in pins.items())
    now = {p: GPIO_NETS.get(p) for p in usable}
    before, best = cost(now), None
    for seed in range(3):
        rng = random.Random(seed)
        cur, c = dict(now), before
        for step in range(steps):
            t = 40.0 * (0.05 / 40.0) ** (step / steps)
            a, b = rng.sample(usable, 2)
            trial = dict(cur)
            trial[a], trial[b] = cur[b], cur[a]
            if not allowed(trial):
                continue
            new = cost(trial)
            if new < c or rng.random() < math.exp((c - new) / t):
                cur, c = trial, new
                if best is None or c < best[0]:
                    best = (c, dict(cur))
    print(f"GPIO map: cost {before:.0f} -> {best[0]:.0f}")
    print("  GPIO_NETS =", {p: n for p, n in best[1].items() if n})


# ── Main ──
def generate_pcb(mode):
    write_library()
    print("Reading the schematic and the old board...")
    pad_nets, symbols = read_netlist()
    old = read_old_board()
    board = pcbnew.BOARD()

    def put(ref, x, y, rot=0):
        footprint, value, symbol_id, dnp = symbols[ref]
        fp = pcbnew.FootprintLoad(FP_LIB, footprint)
        fp.SetFPID(pcbnew.LIB_ID("roba", footprint))
        fp.SetReference(ref)
        fp.SetValue(value)
        fp.SetDNP(dnp)
        fp.SetPath(pcbnew.KIID_PATH("/" + symbol_id))
        board.Add(fp)
        fp.SetOrientationDegrees(rot)
        fp.SetPosition(vec(x, y))
        return fp

    fixed, blocks, caps, sockets = [], [], [], []
    half, cap = SWITCH_BODY / 2, KEYCAP / 2
    for ref, (x, y, rot) in old["keys"].items():
        # All 18 main keys the same way round, sockets above the centre; the thumb keys
        # keep the angle of the old Choc sockets
        rot = rot if rot % 180 else 0
        fixed.append(put(ref, x, y, rot))
        blocks.append(place(rect(-half, -half, half, half), x, y, rot))
        sockets += [place(area, x, y, rot) for area in SOCKET]
        caps.append(place(rect(-cap, -cap, cap, cap), x, y, rot))
        dx, dy = rotate(0, DIODE_Y, rot)
        fixed.append(put("D" + ref[2:], x + dx, y + dy, rot))

    fixed.append(put("J1", *old["J1"]))
    # SW21: at the old height, as close to the left edge as its pads may be
    fixed.append(put("SW21", SW21_EDGE_X + 1.45 + EDGE_CLEARANCE + 0.03, SW21_Y, -90))
    where = fixed[-1].GetPosition()
    switch_area = place(POWER_SWITCH, mm(where.x), mm(where.y), -90)

    # U1: centred in the pocket, its antenna end MODULE_TO_CAP above the keycap below it
    ux = round(sum(MCU_POCKET) / 2, 3)
    cap_top = min(y for c in caps for x, y in c if abs(x - ux) < cap + 0.5)
    uy = round(cap_top - MODULE_TO_CAP - SM_BOTTOM, 3)
    fixed.append(put("U1", ux, uy))
    module = rect(-SM_WIDTH / 2, SM_TOP, SM_WIDTH / 2, SM_BOTTOM)
    u1_area = place(module, ux, uy, 0)
    if any(separation(u1_area, c) < 0.1 for c in caps):
        raise SystemExit("U1 collides with a keycap")
    print(f"  U1 at ({ux}, {uy}), top edge of the board at y={uy + SM_TOP:.3f}")
    add_antenna_keepout(board, ux, uy)
    # The module lies on the PCB, and its underside has bare pads: no vias there
    add_keepout(board, "module", u1_area, no_tracks=False, no_pour=False)
    add_charge_pad_keepouts(board, ux, uy)
    fixed.append(put("RSW1", *RESET[0]))
    reset_area = place(RESET[1], *RESET[0])
    if any(separation(reset_area, c) < GAP for c in caps):
        raise SystemExit("RSW1 collides with a keycap")

    edges = rounded_outline(outline_corners(ux, uy))
    outline = outline_polygon(edges)
    add_board_outline(board, edges)
    pads, live = [], []
    for fp in fixed:
        for pad, poly in zip(fp.Pads(), pad_polygons(fp)):
            pads.append(poly)
            if pad_nets.get((fp.GetReference(), pad.GetNumber())) in LIVE_NETS:
                live.append(poly)
            margin = edge_margin(outline, poly)
            beside_notch = fp.GetReference() == "U1" and pad.GetNumber() in NOTCH_PADS
            if margin < (NOTCH_PAD_EDGE if beside_notch else EDGE_CLEARANCE):
                raise SystemExit(f"{fp.GetReference()} pad {pad.GetNumber()} is {margin:.2f} mm "
                                 "from the board edge: adjust OUTLINE")
    print("  Case holes:")
    holes = place_holes(old["holes"], pads, live, [u1_area, switch_area] + sockets, outline)
    for i, (x, y) in enumerate(holes, 1):
        fp = pcbnew.FootprintLoad("/usr/share/kicad/footprints/MountingHole.pretty", MOUNT_FOOTPRINT)
        fp.SetFPID(pcbnew.LIB_ID("MountingHole", MOUNT_FOOTPRINT))
        fp.SetReference(f"H{i}")
        fp.Reference().SetVisible(False)
        fp.SetAttributes(pcbnew.FP_BOARD_ONLY | pcbnew.FP_EXCLUDE_FROM_BOM
                         | pcbnew.FP_EXCLUDE_FROM_POS_FILES)
        board.Add(fp)
        fp.SetPosition(vec(x, y))
        # under the screw head or spacer
        add_keepout(board, "case hole", disc(x, y, HOLE_KEEPOUT, 48))
    blocks += [switch_area, u1_area, reset_area] + sockets + pads + [disc(x, y, 4.55) for x, y in holes]
    for ref, (where, area) in OPTION.items():
        area = place(area, *where)
        if min(separation(area, b) for b in blocks) < GAP or edge_margin(outline, area) < EDGE_GAP:
            raise SystemExit(f"{ref} touches something: change OPTION")
        fixed.append(put(ref, *where))
        blocks.append(area)

    print(f"Optimising the free parts (cost: {mode})...")
    makers = {ref: FOOTPRINTS[symbols[ref][0]] for ref in BODIES}
    placement = optimise_placement(fixed, makers, blocks, outline, pad_nets, mode)
    for ref, where in placement.items():
        put(ref, *where)
        blocks.append(place(BODIES[ref], *where))
    add_notes(board, blocks, outline)

    assign_nets(board, pad_nets)
    board.Save(PCB_FILE)
    board = pcbnew.LoadBoard(PCB_FILE)
    setup_design_rules(board)
    board.Save(PCB_FILE)
    xs, ys = [p[0] for p in outline], [p[1] for p in outline]
    print(f"PCB saved to: {PCB_FILE} ({len(board.GetFootprints())} footprints, "
          f"{max(xs) - min(xs):.1f} x {max(ys) - min(ys):.1f} mm)")
    print_cost(board, outline)
    return board, outline


def main():
    route_pcb.stay_small()
    route_pcb.wait_for_room()
    args = set(sys.argv[1:])
    mode = "hpwl" if "--cost=hpwl" in args else "full"
    # KiCad writes everything in the order of its random ids; with a seed, the same input gives
    # the same files, and so does Freerouting's input.
    pcbnew.KIID.SeedGenerator(1)
    board, outline = generate_pcb(mode)
    if "--pins" in args:
        suggest_pins(board, outline, mode)
    if not args & {"--route", "--reroute"}:
        return 0
    print("Routing...")
    open_items, vias, length = route_pcb.finish(outline, "--reroute" in args)
    print(f"  Routed: {open_items} open; besides GND {vias} vias and {length:.0f} mm")
    return 1 if open_items else 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""
roBa v2 Schematic Generator (reversible PCB, SuperMini nRF52840)
Output: roba_supermini.kicad_sch, plus the project's symbol library roba.kicad_sym
and the library tables (gen_pcb_roba.py fills roba.pretty). ERC and the schematic
parity check compare against these libraries.

One PCB serves both hands. Right hand: F side up. Left hand: the same PCB
flipped, B side up. Nothing is selected by jumpers:
  - U1 sits on the upper side of each half, parts up, soldered flat on the PCB. Each
    side has its own pads for it, both sets on the same nets.
  - Key sockets, diodes and the battery connector have pads on both PCB sides.
  - J1 (trackball sensor) is only fitted on the right half.
ZMK builds the left and right firmware separately, so no pin detects the side.

Components (per half):
  U1         : SuperMini nRF52840 (2 x 13 pins, 2.54 mm). Pins 25 and 26 are
               the module's B- and B+ holes at the USB end
  J1         : trackball sensor board, 7 pins, same order as the old roBa
  J2         : battery, JST PH 2-pin
  SW21       : battery power switch, MSK-12C02. Common (pin 2) = BATT = J2+,
               ON throw (pin 1) = SWON, OFF throw (pin 3) = GATE
  JP1        : solder jumper SWON - BATIN. Bridge it while Q1 is not fitted: then the
               switch carries the battery current itself (rated 50 mA)
               BATIN = module pin 24; it is the same net (VBAT) as the module's B+ pad
  Q1, R1     : option, not fitted: P-MOSFET AO3401A and 1 Mohm, always both. Then leave
               JP1 open. OFF ties the gate to the source (off), ON leaves it to R1 (on)
  RSW1       : reset button (RST -> GND)
  C1, C2     : 100 nF decoupling capacitors
  SW1-SW20   : key switches (4 x 5 matrix)
  D1-D20     : 1N4148 SOD-123, COLn -> SW -> D -> ROWn (col2row)

The GPIO map is GPIO_NETS below. It is the only place that defines it; the PCB
generator reads it from the exported netlist.
"""

import os
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_FILE = os.path.join(HERE, "roba_supermini.kicad_sch")
SYM_LIB = os.path.join(HERE, "roba.kicad_sym")


_uid_count = 0


def uid():
    """Same ids on every run, so an unchanged schematic gives an unchanged file."""
    global _uid_count
    _uid_count += 1
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"roba_supermini/{_uid_count}"))


# ─── GPIO map ────────────────────────────────────────────────────────────────
# U1 pin -> port. DIP numbering, component side up, USB at the top:
# 1-12 down the left column, 13 bottom right, 24 top right. The module has one more hole
# at the USB end of each column: 25 (B-) next to pin 1, 26 (B+) next to pin 24.
U1_PORTS = {
    1: "P0.06", 2: "P0.08", 3: "GND", 4: "GND", 5: "P0.17", 6: "P0.20",
    7: "P0.22", 8: "P0.24", 9: "P1.00", 10: "P0.11", 11: "P1.04", 12: "P1.06",
    13: "P0.09", 14: "P0.10", 15: "P1.11", 16: "P1.13", 17: "P1.15", 18: "P0.02",
    19: "P0.29", 20: "P0.31", 21: "VCC", 22: "RST", 23: "GND", 24: "BATIN",
    25: "B-", 26: "B+",
}
U1_NETS = {"GND": "GND", "VCC": "VCC", "RST": "RST", "BATIN": "BATIN", "B-": "GND", "B+": "BATIN"}
# Chosen for short routing (gen_pcb_roba.py --pins). Limits:
#   - pins 13/14 (P0.09/P0.10) are the NFC pins: not used
#   - SCLK/SDIO only on FAST_PINS; the other ports are low-frequency I/O
FAST_PINS = (1, 2, 5, 6, 7, 8, 9, 10)
GPIO_NETS = {
    1: "COL2", 2: "SCLK", 8: "SDIO", 9: "ROW3", 10: "COL3", 11: "COL0", 12: "COL1",
    15: "ROW2", 16: "ROW1", 17: "MOTION", 18: "CS", 19: "ROW0", 20: "COL4",
}

# ─── Layout constants (multiples of 1.27 mm, KiCad's connection grid) ────────
U1_X,  U1_Y  = 80.01,  170.18
SM_BW, SM_PL  = 7.62,  2.54
SM_PX          = SM_BW + SM_PL   # centre to pin tip
SM_Y0, SM_STEP = 13.97, 2.54

J1_X,  J1_Y  = 250.19, 160.02    # trackball sensor
J2_X,  J2_Y  = 350.52, 149.86    # battery
SW21_X, SW21_Y = 350.52, 180.34  # power switch
BOX_BW, BOX_PL = 3.81, 5.08
BOX_PX         = BOX_BW + BOX_PL

RSW_X, RSW_Y = 165.10, 170.18    # reset button

C_PY = 3.81                      # capacitor centre to pin tip
C1_X, C1_Y = 175.26, 240.03
C2_X, C2_Y = 195.58, 240.03
Q1_X,  Q1_Y  = 340.36, 210.82    # optional battery MOSFET
R1_X,  R1_Y  = 382.27, 210.82
JP1_X, JP1_Y = 382.27, 180.34

MX0, MY0    = 50.80, 30.48       # first cell (row 0, col 0)
CELL_DX     = 35.56
CELL_DY     = 17.78
SW_PX  = 5.08                    # switch centre to pin tip
D_DX   = 15.24                   # switch centre to diode centre
D_PX   = 3.81                    # diode centre to pin tip
SL     = 5.08                    # stub wire length

N_ROWS, N_COLS = 4, 5

# ─── Coordinate helpers ──────────────────────────────────────────────────────
def u1_pin(n):
    """(x, y, left?) of a U1 pin tip on the sheet."""
    left = n <= 12 or n == 25
    row = 12 if n > 24 else (n - 1) % 12
    y = U1_Y - SM_Y0 + row * SM_STEP
    return U1_X + (-SM_PX if left else SM_PX), y, left

def box_pin_y(n, count):
    """Pin n of a one-sided box symbol, relative to its centre, y up."""
    return ((count - 1) // 2 - (n - 1)) * 2.54

# ─── Symbol helpers ──────────────────────────────────────────────────────────
def pin(angle, x, y, length, name, number, ptype="passive"):
    return (
        f'        (pin {ptype} line (at {x:.4f} {y:.4f} {angle}) (length {length:.4f})\n'
        f'          (name "{name}" (effects (font (size 1.016 1.016))))\n'
        f'          (number "{number}" (effects (font (size 1.016 1.016)))))\n'
    )

def wire(x1, y1, x2, y2):
    return (f'  (wire (pts (xy {x1:.4f} {y1:.4f}) (xy {x2:.4f} {y2:.4f}))\n'
            f'    (stroke (width 0) (type default)) (uuid "{uid()}"))\n')

def label(text, x, y, rot=0):
    return (f'  (label "{text}" (at {x:.4f} {y:.4f} {rot})\n'
            f'    (effects (font (size 1.27 1.27))) (uuid "{uid()}"))\n')

def no_connect(x, y):
    return f'  (no_connect (at {x:.4f} {y:.4f}) (uuid "{uid()}"))\n'

def junction(x, y):
    return f'  (junction (at {x:.4f} {y:.4f}) (diameter 0) (color 0 0 0 0) (uuid "{uid()}"))\n'

def pwr_flag(x, y, flg_id, rot=0):
    return (f'  (symbol (lib_id "roba:PWR_FLAG") (at {x:.4f} {y:.4f} {rot}) (unit 1)\n'
            f'    (in_bom yes) (on_board yes) (dnp no) (uuid "{uid()}")\n'
            f'    (property "Reference" "{flg_id}" (at {x:.4f} {y:.4f} {rot})\n'
            f'      (effects (font (size 1.27 1.27)) (hide yes)))\n'
            f'    (property "Value" "PWR_FLAG" (at {x:.4f} {y:.4f} {rot})\n'
            f'      (effects (font (size 1.27 1.27))))\n'
            f'  )\n')

def power_sym(x, y, value, pwr_id, rot=0):
    return (f'  (symbol (lib_id "roba:{value}") (at {x:.4f} {y:.4f} {rot}) (unit 1)\n'
            f'    (in_bom yes) (on_board yes) (dnp no) (uuid "{uid()}")\n'
            f'    (property "Reference" "{pwr_id}" (at {x:.4f} {y:.4f} {rot})\n'
            f'      (effects (font (size 1.27 1.27)) (hide yes)))\n'
            f'    (property "Value" "{value}" (at {x:.4f} {y:.4f} {rot})\n'
            f'      (effects (font (size 1.27 1.27))))\n'
            f'  )\n')

# Footprints in roba.pretty, by reference; the PCB generator uses the same names
FOOTPRINTS = {"U1": "SuperMini_nRF52840_SMD_reversible", "J1": "pmw3610_connector",
              "J2": "JST_S2B-PH-SM4-TB_reversible", "SW21": "MSK-12C02_reversible",
              "RSW1": "SW_PUSH_6x3.5mm_reversible", "C1": "C_0603_back", "C2": "C_0603_back",
              "SW1": "SW_Choc_reversible_SW1",      # pad 1 on F shorter, towards U1
              "Q1": "SOT-23_back", "R1": "R_0603_back", "JP1": "SolderJumper_back"}


def footprint_of(ref):
    default = {"SW": "SW_Choc_reversible", "D": "D_SOD-123_reversible"}
    return "roba:" + FOOTPRINTS.get(ref, default.get(ref.rstrip("0123456789"), ""))


# ─── Library symbol definitions ──────────────────────────────────────────────
def lib_supermini():
    bh = SM_Y0 + SM_STEP / 2
    ptype = {"GND": "power_in", "VCC": "power_out", "BATIN": "passive", "RST": "passive",
             "B-": "passive", "B+": "passive"}
    L = ['    (symbol "roba:SuperMini_nRF52840"\n'
         '      (in_bom yes) (on_board yes)\n'
         '      (property "Reference" "U" (at 0 0 0)\n'
         '        (effects (font (size 1.27 1.27))))\n'
         '      (property "Value" "SuperMini_nRF52840" (at 0 -2.54 0)\n'
         '        (effects (font (size 1.27 1.27))))\n'
         '      (property "Footprint" "" (at 0 0 0)\n'
         '        (effects (font (size 1.27 1.27)) (hide yes)))\n'
         '      (symbol "SuperMini_nRF52840_0_1"\n'
         f'        (rectangle (start {-SM_BW:.4f} {-bh - SM_STEP:.4f}) (end {SM_BW:.4f} {bh:.4f})\n'
         '          (stroke (width 0)) (fill (type background)))\n']
    for n, port in U1_PORTS.items():
        x, y, left = u1_pin(n)
        L.append(pin(0 if left else 180, x - U1_X, U1_Y - y, SM_PL, port, str(n),
                     ptype.get(port, "bidirectional")))
    L.append('      )\n    )\n')
    return "".join(L)


def lib_box(name, ref, pins):
    """Box symbol with all pins on the left; pins = [(name, type), ...]."""
    ys = [box_pin_y(n, len(pins)) for n in range(1, len(pins) + 1)]
    L = [f'    (symbol "roba:{name}"\n'
         '      (in_bom yes) (on_board yes)\n'
         f'      (property "Reference" "{ref}" (at 0 0 0)\n'
         '        (effects (font (size 1.27 1.27))))\n'
         f'      (property "Value" "{name}" (at 0 -2.54 0)\n'
         '        (effects (font (size 1.27 1.27))))\n'
         '      (property "Footprint" "" (at 0 0 0)\n'
         '        (effects (font (size 1.27 1.27)) (hide yes)))\n'
         f'      (symbol "{name}_0_1"\n'
         f'        (rectangle (start {-BOX_BW:.4f} {ys[-1] - 1.27:.4f}) '
         f'(end {BOX_BW:.4f} {ys[0] + 1.27:.4f})\n'
         '          (stroke (width 0)) (fill (type background)))\n']
    for n, (pname, ptype) in enumerate(pins, 1):
        L.append(pin(0, -BOX_PX, ys[n - 1], BOX_PL, pname, str(n), ptype))
    L.append('      )\n    )\n')
    return "".join(L)


# Pin order of the old roBa's 7-pin sensor board. Net None = no connection.
J1_PINS = [("SCLK", "SCLK"), ("CS", "CS"), ("GND", "GND"), ("VCC", "VCC"),
           ("NC", None), ("SDIO", "SDIO"), ("MOTION", "MOTION")]
J2_PINS = [("B+", "BATT"), ("B-", "GND")]
SW21_PINS = [("ON", "SWON"), ("COM", "BATT"), ("OFF", "GATE")]
Q1_PINS = [("G", "GATE"), ("S", "BATT"), ("D", "BATIN")]     # 1, 2, 3: AO3401A in SOT-23


def lib_sw_push():
    """Simple key switch symbol (2-pin passive, horizontal)."""
    BW, PL = 1.524, 3.556
    px = BW + PL   # 5.08mm
    L = []
    L.append('    (symbol "roba:SW_Push"\n')
    L.append('      (in_bom yes) (on_board yes)\n')
    L.append('      (property "Reference" "SW" (at 0 2.032 0)\n'
             '        (effects (font (size 1.27 1.27))))\n')
    L.append('      (property "Value" "SW_Push" (at 0 -2.032 0)\n'
             '        (effects (font (size 1.27 1.27))))\n')
    L.append('      (property "Footprint" "" (at 0 0 0)\n'
             '        (effects (font (size 1.27 1.27)) (hide yes)))\n')
    L.append('      (symbol "SW_Push_0_1"\n')
    L.append('        (circle (center -1.524 0) (radius 0.508)\n'
             '          (stroke (width 0)) (fill (type none)))\n')
    L.append('        (circle (center 1.524 0) (radius 0.508)\n'
             '          (stroke (width 0)) (fill (type none)))\n')
    L.append('        (polyline (pts (xy -1.524 1.524) (xy 1.524 1.524))\n'
             '          (stroke (width 0.254)) (fill (type none)))\n')
    L.append('        (polyline (pts (xy -3.556 0) (xy -2.032 0))\n'
             '          (stroke (width 0)) (fill (type none)))\n')
    L.append('        (polyline (pts (xy 2.032 0) (xy 3.556 0))\n'
             '          (stroke (width 0)) (fill (type none)))\n')
    L.append(pin(0,   -px, 0, PL, "A", "1", "passive"))
    L.append(pin(180,  px, 0, PL, "B", "2", "passive"))
    L.append('      )\n    )\n')
    return "".join(L)


def lib_diode():
    """1N4148 diode symbol: pin 2 = anode, left; pin 1 = cathode, right."""
    PL = 2.54
    BW = 1.27
    px = BW + PL   # 3.81mm
    L = []
    L.append('    (symbol "roba:D_1N4148"\n')
    L.append('      (in_bom yes) (on_board yes)\n')
    L.append('      (property "Reference" "D" (at 0 2.032 0)\n'
             '        (effects (font (size 1.27 1.27))))\n')
    L.append('      (property "Value" "1N4148" (at 0 -2.032 0)\n'
             '        (effects (font (size 1.27 1.27))))\n')
    L.append('      (property "Footprint" "" (at 0 0 0)\n'
             '        (effects (font (size 1.27 1.27)) (hide yes)))\n')
    L.append('      (symbol "D_1N4148_0_1"\n')
    L.append('        (polyline (pts (xy -1.27 1.27) (xy -1.27 -1.27) (xy 1.27 0) (xy -1.27 1.27))\n'
             '          (stroke (width 0.254)) (fill (type background)))\n')
    L.append('        (polyline (pts (xy 1.27 -1.27) (xy 1.27 1.27))\n'
             '          (stroke (width 0.254)) (fill (type none)))\n')
    L.append('        (polyline (pts (xy -3.81 0) (xy -1.27 0))\n'
             '          (stroke (width 0)) (fill (type none)))\n')
    L.append('        (polyline (pts (xy 1.27 0) (xy 3.81 0))\n'
             '          (stroke (width 0)) (fill (type none)))\n')
    L.append(pin(0,   -px, 0, PL, "A", "2", "passive"))
    L.append(pin(180,  px, 0, PL, "K", "1", "passive"))
    L.append('      )\n    )\n')
    return "".join(L)


def lib_symbol(name, ref, body, pins):
    """Symbol from drawing commands and ready-made pins."""
    return (f'    (symbol "roba:{name}"\n'
            '      (in_bom yes) (on_board yes)\n'
            f'      (property "Reference" "{ref}" (at 0 2.54 0)\n'
            '        (effects (font (size 1.27 1.27))))\n'
            f'      (property "Value" "{name}" (at 0 -2.54 0)\n'
            '        (effects (font (size 1.27 1.27))))\n'
            '      (property "Footprint" "" (at 0 0 0)\n'
            '        (effects (font (size 1.27 1.27)) (hide yes)))\n'
            f'      (symbol "{name}_0_1"\n{body}{"".join(pins)}      )\n    )\n')


def polyline(points, width=0.0, fill="none"):
    pts = " ".join(f"(xy {x} {y})" for x, y in points)
    return f'        (polyline (pts {pts})\n          (stroke (width {width})) (fill (type {fill})))\n'


def lib_pmos():
    """P-channel MOSFET with body diode, drawn like KiCad's TP0610T / AO3401A."""
    body = "".join((
        polyline([(0.254, 1.905), (0.254, -1.905)], 0.254), polyline([(0.254, 0), (-2.54, 0)]),
        *(polyline([(0.762, y + 0.508), (0.762, y - 0.508)], 0.254) for y in (1.778, 0, -1.778)),
        polyline([(0.762, 1.778), (3.302, 1.778), (3.302, -1.778), (0.762, -1.778)]),
        polyline([(2.286, 0), (1.27, 0.381), (1.27, -0.381), (2.286, 0)], fill="outline"),
        polyline([(2.54, 2.54), (2.54, 1.778)]),
        polyline([(2.54, -2.54), (2.54, 0), (0.762, 0)]),
        polyline([(2.794, -0.381), (3.81, -0.381)]),
        polyline([(3.302, -0.381), (2.921, 0.254), (3.683, 0.254), (3.302, -0.381)])))
    at = {"G": (0, -5.08, 0), "S": (90, 2.54, -5.08), "D": (270, 2.54, 5.08)}
    return lib_symbol("Q_PMOS_GSD", "Q", body, [
        pin(*at[name], 2.54, name, str(n)) for n, (name, _) in enumerate(Q1_PINS, 1)])


def lib_two_pins(name, ref, body):
    return lib_symbol(name, ref, body, [pin(0, -D_PX, 0, 1.27, "~", "1"),
                                        pin(180, D_PX, 0, 1.27, "~", "2")])


def lib_resistor():
    return lib_two_pins("R", "R", polyline(
        [(-2.54, 1.016), (2.54, 1.016), (2.54, -1.016), (-2.54, -1.016), (-2.54, 1.016)], 0.254))


def lib_jumper():
    """Two solder pads with a gap: open."""
    return lib_two_pins("SolderJumper_Open", "JP", "".join(
        polyline([(s * x, y) for x, y in ((0.381, 1.016), (1.27, 1.016), (2.54, 0), (1.27, -1.016),
                                          (0.381, -1.016), (0.381, 1.016))], fill="outline")
        for s in (-1, 1)))


def lib_capacitor():
    """100nF capacitor symbol (vertical, pin1 top / pin2 bottom)."""
    PL = 1.27
    py = C_PY      # must match the wiring in generate()
    L = []
    L.append('    (symbol "roba:C_100nF"\n')
    L.append('      (in_bom yes) (on_board yes)\n')
    L.append('      (property "Reference" "C" (at 1.905 0.508 0)\n'
             '        (effects (font (size 1.27 1.27)) (justify left)))\n')
    L.append('      (property "Value" "100nF" (at 1.905 -0.508 0)\n'
             '        (effects (font (size 1.27 1.27)) (justify left)))\n')
    L.append('      (property "Footprint" "" (at 0 0 0)\n'
             '        (effects (font (size 1.27 1.27)) (hide yes)))\n')
    L.append('      (symbol "C_100nF_0_1"\n')
    L.append('        (polyline (pts (xy -2.032 0.508) (xy 2.032 0.508))\n'
             '          (stroke (width 0.508)) (fill (type none)))\n')
    L.append('        (polyline (pts (xy -2.032 -0.508) (xy 2.032 -0.508))\n'
             '          (stroke (width 0.508)) (fill (type none)))\n')
    L.append('        (polyline (pts (xy 0 0.508) (xy 0 2.54))\n'
             '          (stroke (width 0)) (fill (type none)))\n')
    L.append('        (polyline (pts (xy 0 -0.508) (xy 0 -2.54))\n'
             '          (stroke (width 0)) (fill (type none)))\n')
    L.append(pin(270, 0,  py, PL, "+", "1", "passive"))
    L.append(pin(90,  0, -py, PL, "-", "2", "passive"))
    L.append('      )\n    )\n')
    return "".join(L)


def lib_power_vcc():
    return """    (symbol "roba:VCC"
      (power) (pin_names (offset 0)) (in_bom yes) (on_board yes)
      (property "Reference" "#PWR" (at 0 -1.905 0)
        (effects (font (size 1.27 1.27)) (hide yes)))
      (property "Value" "VCC" (at 0 1.905 0)
        (effects (font (size 1.27 1.27))))
      (symbol "VCC_0_1"
        (pin power_in line (at 0 0 270) (length 0)
          (name "~" (effects (font (size 1.27 1.27))))
          (number "1" (effects (font (size 1.27 1.27))))))
      (symbol "VCC_1_1"
        (polyline (pts (xy -0.762 0.508) (xy 0 1.778) (xy 0.762 0.508))
          (stroke (width 0)) (fill (type none)))
        (polyline (pts (xy 0 0) (xy 0 1.016))
          (stroke (width 0)) (fill (type none))))
    )
"""

def lib_pwr_flag():
    return """    (symbol "roba:PWR_FLAG"
      (power) (pin_names (offset 0)) (in_bom yes) (on_board yes)
      (property "Reference" "#FLG" (at 0 1.905 0)
        (effects (font (size 1.27 1.27)) (hide yes)))
      (property "Value" "PWR_FLAG" (at 0 3.429 0)
        (effects (font (size 1.27 1.27))))
      (symbol "PWR_FLAG_0_0"
        (pin power_out line (at 0 0 90) (length 0)
          (name "pwr" (effects (font (size 1.27 1.27))))
          (number "1" (effects (font (size 1.27 1.27))))))
      (symbol "PWR_FLAG_1_0"
        (polyline (pts (xy 0 0) (xy 0 1.27) (xy -1.016 1.905)
                       (xy 0 2.54) (xy 1.016 1.905) (xy 0 1.27))
          (stroke (width 0)) (fill (type none))))
    )
"""

def lib_power_gnd():
    return """    (symbol "roba:GND"
      (power) (pin_names (offset 0)) (in_bom yes) (on_board yes)
      (property "Reference" "#PWR" (at 0 -1.905 0)
        (effects (font (size 1.27 1.27)) (hide yes)))
      (property "Value" "GND" (at 0 -3.81 0)
        (effects (font (size 1.27 1.27))))
      (symbol "GND_0_1"
        (pin power_in line (at 0 0 90) (length 0)
          (name "~" (effects (font (size 1.27 1.27))))
          (number "1" (effects (font (size 1.27 1.27))))))
      (symbol "GND_1_1"
        (polyline (pts (xy 0 0) (xy 0 -1.016) (xy 1.016 -1.016)
                       (xy 0 -2.54) (xy -1.016 -1.016) (xy 0 -1.016))
          (stroke (width 0)) (fill (type none))))
    )
"""

# ─── Component instance helpers ──────────────────────────────────────────────

def inst(lib_id, ref, value, x, y, rot=0, ref_dy=-2.54, val_dy=2.54,
         extra_props="", dnp=False, in_bom=True):
    return (f'  (symbol (lib_id "{lib_id}") (at {x:.4f} {y:.4f} {rot}) (unit 1)\n'
            f'    (in_bom {"yes" if in_bom else "no"}) (on_board yes) (dnp {"yes" if dnp else "no"}) '
            f'(uuid "{uid()}")\n'
            f'    (property "Reference" "{ref}" (at {x:.4f} {y+ref_dy:.4f} {rot})\n'
            f'      (effects (font (size 1.27 1.27))))\n'
            f'    (property "Value" "{value}" (at {x:.4f} {y+val_dy:.4f} {rot})\n'
            f'      (effects (font (size 1.27 1.27))))\n'
            f'    (property "Footprint" "{footprint_of(ref)}" (at {x:.4f} {y:.4f} {rot})\n'
            f'      (effects (font (size 1.27 1.27)) (hide yes)))\n'
            f'{extra_props}'
            f'  )\n')



# ─── Main generate ───────────────────────────────────────────────────────────
def generate():
    used = [p for p in GPIO_NETS if U1_PORTS[p] in ("P0.09", "P0.10", *U1_NETS)]
    slow = [p for p, net in GPIO_NETS.items() if net in ("SCLK", "SDIO") and p not in FAST_PINS]
    if used or slow or len(set(GPIO_NETS.values())) != N_ROWS + N_COLS + 4:
        raise SystemExit(f"bad GPIO_NETS: reserved pins {used}, slow SPI pins {slow}")

    P = [f"""(kicad_sch (version 20231120) (generator eeschema) (generator_version "9.0")
  (paper "A3")
  (title_block
    (title "roBa v2 Custom PCB (SuperMini nRF52840, reversible)")
    (date "2026-12-23")
    (rev "2.0")
    (comment 1 "One half. Right hand: F side up. Left hand: same PCB flipped, B side up")
    (comment 2 "U1 parts up on both halves, soldered flat on the PCB. J1 fitted on the right half only")
    (comment 3 "Matrix 4x5, COL->SW->D->ROW. Diode: 1N4148 SOD-123")
    (comment 4 "Battery: J2 -> SW21 -> JP1 (bridged) -> BATIN. Option: Q1 + R1 fitted, JP1 open")
  )
"""]
    symbols = [lib_supermini(),
         lib_box("Trackball_Sensor", "J",
                 [(n, "no_connect" if net is None else "passive") for n, net in J1_PINS]),
         lib_box("Battery_Connector", "J", [(n, "passive") for n, _ in J2_PINS]),
         lib_box("Power_Switch", "SW",
                 [(n, "no_connect" if net is None else "passive") for n, net in SW21_PINS]),
         lib_sw_push(), lib_diode(), lib_capacitor(), lib_pmos(), lib_resistor(), lib_jumper(),
         lib_power_vcc(), lib_power_gnd(), lib_pwr_flag()]
    P += ["  (lib_symbols\n", *symbols, "  )\n\n"]
    pwr_count = 0

    def power(x, y, value, rot=0):
        nonlocal pwr_count
        pwr_count += 1
        P.append(power_sym(x, y, value, f"#PWR{pwr_count:03d}", rot))

    def connect(x, y, left, net):
        """Wire a horizontal pin to a power symbol, a net label or no-connect."""
        d = -1 if left else 1
        if net is None:
            P.append(no_connect(x, y))
        elif net in ("GND", "VCC"):
            power(x + d * 2.54, y, net)
            P.append(wire(x, y, x + d * 2.54, y))
        else:
            P.append(wire(x, y, x + d * SL, y))
            P.append(label(net, x + d * SL, y, 180 if left else 0))

    # ── U1 ───────────────────────────────────────────────────────────────────
    bh = SM_Y0 + SM_STEP / 2
    P.append(inst("roba:SuperMini_nRF52840", "U1", "SuperMini_nRF52840",
                  U1_X, U1_Y, ref_dy=-(bh + 2.0), val_dy=(bh + SM_STEP + 1.5)))
    for n, port in U1_PORTS.items():
        connect(*u1_pin(n), U1_NETS.get(port) or GPIO_NETS.get(n))

    # ── J1, J2, SW21 ─────────────────────────────────────────────────────────
    for lib, ref, value, x, y, pins in (
            ("Trackball_Sensor", "J1", "Trackball sensor (right half only)", J1_X, J1_Y, J1_PINS),
            ("Battery_Connector", "J2", "JST-PH_2pin", J2_X, J2_Y, J2_PINS),
            ("Power_Switch", "SW21", "MSK-12C02", SW21_X, SW21_Y, SW21_PINS)):
        P.append(inst(f"roba:{lib}", ref, value, x, y,
                      ref_dy=-box_pin_y(1, len(pins)) - 3.3,
                      val_dy=-box_pin_y(len(pins), len(pins)) + 3.3))
        for n, (_, net) in enumerate(pins, 1):
            connect(x - BOX_PX, y - box_pin_y(n, len(pins)), True, net)

    # ── RSW1: reset button ───────────────────────────────────────────────────
    P.append(inst("roba:SW_Push", "RSW1", "RESET", RSW_X, RSW_Y, ref_dy=-2.0, val_dy=2.0))
    connect(RSW_X - SW_PX, RSW_Y, True, "RST")
    connect(RSW_X + SW_PX, RSW_Y, False, "GND")

    # ── C1, C2 ───────────────────────────────────────────────────────────────
    for ref, x, y in (("C1", C1_X, C1_Y), ("C2", C2_X, C2_Y)):
        P.append(inst("roba:C_100nF", ref, "100nF", x, y, ref_dy=-0.5, val_dy=0.5))
        power(x, y - C_PY - 2.54, "VCC")
        P.append(wire(x, y - C_PY - 2.54, x, y - C_PY))
        power(x, y + C_PY + 2.54, "GND", rot=180)
        P.append(wire(x, y + C_PY, x, y + C_PY + 2.54))
    P.append(pwr_flag(C1_X + 2.54, C1_Y + C_PY + 2.54, "#FLG01"))     # GND is driven
    P.append(wire(C1_X, C1_Y + C_PY + 2.54, C1_X + 2.54, C1_Y + C_PY + 2.54))

    # ── Key matrix ───────────────────────────────────────────────────────────
    for row in range(N_ROWS):
        for col in range(N_COLS):
            n = N_COLS * row + col + 1
            cx, cy = MX0 + col * CELL_DX, MY0 + row * CELL_DY
            dx = cx + D_DX
            P.append(inst("roba:SW_Push", f"SW{n}", "SW_Push", cx, cy, ref_dy=-2.0, val_dy=2.0))
            P.append(inst("roba:D_1N4148", f"D{n}", "1N4148", dx, cy, ref_dy=-2.0, val_dy=2.0))
            P.append(label(f"COL{col}", cx - SW_PX, cy, 180))
            P.append(label(f"SWD{n}", cx + SW_PX, cy, 0))
            P.append(wire(cx + SW_PX, cy, dx - D_PX, cy))
            P.append(label(f"ROW{row}", dx + D_PX, cy, 0))

    # ── Q1, R1, JP1: battery current through a MOSFET instead of SW21 ────────
    P.append(inst("roba:Q_PMOS_GSD", "Q1", "AO3401A", Q1_X, Q1_Y, ref_dy=-7.62, val_dy=7.62, dnp=True))
    connect(Q1_X - 5.08, Q1_Y, True, Q1_PINS[0][1])
    connect(Q1_X + 2.54, Q1_Y + 5.08, False, Q1_PINS[1][1])
    connect(Q1_X + 2.54, Q1_Y - 5.08, False, Q1_PINS[2][1])
    P.append(inst("roba:R", "R1", "1M", R1_X, R1_Y, dnp=True))
    connect(R1_X - D_PX, R1_Y, True, "GATE")
    connect(R1_X + D_PX, R1_Y, False, "GND")
    P.append(inst("roba:SolderJumper_Open", "JP1", "bridge if no Q1", JP1_X, JP1_Y, in_bom=False))
    connect(JP1_X - D_PX, JP1_Y, True, "SWON")
    connect(JP1_X + D_PX, JP1_Y, False, "BATIN")
    P.append(f'  (text "Without Q1 and R1 (as built first): bridge JP1.\\n'
             'With Q1 and R1 (always both): leave JP1 open." '
             f'(at 332.74 227.33 0)\n    (effects (font (size 1.27 1.27)) (justify left)) (uuid "{uid()}"))\n')

    P.append(")\n")
    library = "".join(symbols).replace('(symbol "roba:', '(symbol "')
    return "".join(P), f"(kicad_symbol_lib (version 20231120) (generator roba)\n{library})\n"


def write(path, text):
    with open(path, "w") as f:
        f.write(text)


if __name__ == "__main__":
    schematic, library = generate()
    write(OUT_FILE, schematic)
    write(SYM_LIB, library)
    write(os.path.join(HERE, "sym-lib-table"),
          '(sym_lib_table (version 7)\n  (lib (name "roba")(type "KiCad")'
          '(uri "${KIPRJMOD}/roba.kicad_sym")(options "")(descr ""))\n)\n')
    write(os.path.join(HERE, "fp-lib-table"),
          '(fp_lib_table (version 7)\n  (lib (name "roba")(type "KiCad")'
          '(uri "${KIPRJMOD}/roba.pretty")(options "")(descr ""))\n)\n')
    print(f"Schematic written to: {OUT_FILE}")
    print("GPIO map (U1 pin, port, net):")
    for n, net in GPIO_NETS.items():
        print(f"  {n:>2}  {U1_PORTS[n]}  {net}")

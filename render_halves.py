#!/usr/bin/env python3
"""
Pictures of both halves with the parts whose 3D models exist (KiCad's library, and
reference/marbastlib for the hot-swap socket). The board file is not changed: the
models go onto a temporary copy, once as right half and once as left half.

Usage: python3 render_halves.py    ->  right_half_top.png, left_half_top.png (as used),
                                       right_half_bottom.png, left_half_bottom.png,
                                       battery_option_empty.png (B side around SW21, Q1,
                                       R1 and JP1), battery_option_fitted.png (with Q1, R1),
                                       module_right.png, module_left.png (upper side at the
                                       SuperMini, without parts)
Not shown, because there is no model: key switches and caps, SuperMini module (only its
pin headers are), slide switch SW21, battery connector J2, trackball sensor.
"""
import math
import os
import subprocess
import tempfile

import pcbnew

from route_pcb import stay_small, wait_for_room

HERE = os.path.dirname(os.path.abspath(__file__))
PCB_FILE = os.path.join(HERE, "roba_supermini.kicad_pcb")
KICAD_FP = "/usr/share/kicad/footprints"
KICAD_3D = "/usr/share/kicad/3dmodels"
SOCKET = os.path.join(HERE, "reference", "marbastlib")
F, B = pcbnew.F_Cu, pcbnew.B_Cu


def vec(x, y):
    return pcbnew.VECTOR2I(pcbnew.FromMM(x), pcbnew.FromMM(y))


def local_model(text):
    """KiCad's and marbastlib's 3D model folders -> the ones on this machine."""
    return text.replace("${KICAD9_3DMODEL_DIR}", KICAD_3D).replace(
        "${KICAD8_3RD_PARTY}/3dmodels/com_github_ebastler_marbastlib", SOCKET)


def add_model(board, part, side, lib, name, turn=0, origin=(0, 0)):
    """Put the 3D model of a library footprint on a part.

    turn, origin: library footprint -> footprint of the part, seen from the side the
    part sits on; origin is the library point that lies on the part's origin.
    """
    fp = pcbnew.FootprintLoad(lib, name)
    for item in list(fp.Pads()) + list(fp.GraphicalItems()):
        fp.Delete(item)
    fp.Reference().SetVisible(False)
    fp.Value().SetVisible(False)
    for m in fp.Models():
        path = local_model(m.m_Filename)
        if not os.path.exists(path):
            raise SystemExit(f"no 3D model {path}")
    if side == B:                            # mirrored: the angle counts the other way
        fp.SetOrientationDegrees(turn - part.GetOrientationDegrees())
    else:
        fp.SetOrientationDegrees(turn + part.GetOrientationDegrees())
    a, (x, y) = math.radians(fp.GetOrientationDegrees()), origin
    offset = vec(x * math.cos(a) + y * math.sin(a), y * math.cos(a) - x * math.sin(a))
    if side == B:
        offset.x = -offset.x
    fp.SetPosition(part.GetPosition() - offset)
    board.Add(fp)                            # before Flip(), which needs the board
    if side == B:
        fp.Flip(fp.GetPosition(), pcbnew.FLIP_DIRECTION_LEFT_RIGHT)


def populate(hand):
    board = pcbnew.LoadBoard(PCB_FILE)
    upper, lower = (F, B) if hand == "right" else (B, F)
    parts = {fp.GetReference(): fp for fp in board.GetFootprints()}
    for n in range(1, 21):
        add_model(board, parts[f"SW{n}"], lower, SOCKET, "SW_choc_v2_HS_CPG135001S30_1u", 180)
        add_model(board, parts[f"D{n}"], lower, f"{KICAD_FP}/Diode_SMD.pretty", "D_SOD-123")
    for ref in ("C1", "C2"):
        add_model(board, parts[ref], B, f"{KICAD_FP}/Capacitor_SMD.pretty", "C_0603_1608Metric")
    add_model(board, parts["RSW1"], upper, f"{KICAD_FP}/Button_Switch_THT.pretty",
              "SW_PUSH_1P1T_6x3.5mm_H4.3_APEM_MJTP1243", 0, (3.25, 0))
    for x in (-7.62, 7.62):
        add_model(board, parts["U1"], upper, f"{KICAD_FP}/Connector_PinHeader_2.54mm.pretty",
                  "PinHeader_1x13_P2.54mm_Vertical", 0, (-x, 13.97 + 2.54))
    return board


def render(board, name, side, *options):
    """Board -> temporary file with local model paths -> picture next to the PCB."""
    wait_for_room()
    out = os.path.join(HERE, name)
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "board.kicad_pcb")
        board.Save(path)
        with open(path) as f:
            text = f.read()
        with open(path, "w") as f:
            f.write(local_model(text))
        subprocess.run(["kicad-cli", "pcb", "render", "--side", side, "--quality", "high",
                        "--background", "opaque", *options, "-o", out, path],
                       check=True, capture_output=True)
    print(out)


def main():
    stay_small()
    for hand, top, bottom in (("right", "top", "bottom"), ("left", "bottom", "top")):
        for name, side in (("top", top), ("bottom", bottom)):
            render(populate(hand), f"{hand}_half_{name}.png", side, "--width", "2000", "--height", "1650")
    # Part of the B side: cm from the board centre, x towards the left as seen from F
    # (the space keeps kicad-cli from taking the minus for an option)
    detail = ("--width", "1600", "--height", "1200", "--zoom", "5.2", "--pan", " -4.25,1.85,0")
    board = pcbnew.LoadBoard(PCB_FILE)
    render(board, "module_right.png", "top", *detail[:4], "--zoom", "3.4", "--pan", "4.2,-3.4,0")
    render(board, "module_left.png", "bottom", *detail[:4], "--zoom", "3.4", "--pan", " -4.2,-3.4,0")
    render(board, "battery_option_empty.png", "bottom", *detail)
    parts = {fp.GetReference(): fp for fp in board.GetFootprints()}
    # The library's pin 1 is on the left, Q1's and R1's seen from B as well
    add_model(board, parts["Q1"], B, f"{KICAD_FP}/Package_TO_SOT_SMD.pretty", "SOT-23_Handsoldering")
    add_model(board, parts["R1"], B, f"{KICAD_FP}/Resistor_SMD.pretty", "R_0603_1608Metric")
    render(board, "battery_option_fitted.png", "bottom", *detail)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
One command from the generators to checked fabrication files:

    python3 build.py              # about 1 minute and the pictures (5), plus the routing if
                                  #   its input has changed (see route_pcb.py)
    python3 build.py --reroute    # new routing in any case

schematic -> ERC -> placement, routing, GND pour, DRC -> check_reversible.py -> the
firmware's check_pcb.py -> fab/ -> comparison of fab/ with the board -> pictures.
Stops at the first step that fails, with exit code 1. fab/ is emptied at the start, so
Gerbers in it always belong to a board that passed. Prints the time of each step.
"""
import math
import os
import re
import subprocess
import sys
import time
import zipfile
from collections import Counter

import pcbnew

import route_pcb

HERE = os.path.dirname(os.path.abspath(__file__))
SCH_FILE = os.path.join(HERE, "roba_supermini.kicad_sch")
FIRMWARE = os.path.join(HERE, "firmware", "zmk-config-roba-supermini", "tools", "check_pcb.py")
TIMES = []


def step(name, work):
    print(f"\n### {name}", flush=True)
    route_pcb.wait_for_room()
    start = time.time()
    ok = work()
    TIMES.append((name, time.time() - start))
    print(f"### {name}: {'ok' if ok else 'FAILED'}, {TIMES[-1][1]:.1f} s", flush=True)
    if not ok:
        finish(1)


def finish(code):
    print("\nTimes:")
    for name, seconds in TIMES + [("total", sum(t for _, t in TIMES))]:
        print(f"  {name:<28}{seconds:7.1f} s")
    sys.exit(code)


def script(name, *args, show=r"."):
    """Run a Python script of this project; print the lines that match."""
    def work():
        run = subprocess.Popen([sys.executable, "-u", "-B", os.path.join(HERE, name), *args], cwd=HERE, text=True,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for line in run.stdout:
            if re.search(show, line) and "Debug: Adding duplicate" not in line:      # wx noise
                print(line, end="", flush=True)
        return run.wait() == 0
    return work


def erc():
    report = os.path.join(HERE, "erc-report.txt")
    return subprocess.run(["kicad-cli", "sch", "erc", "--severity-all", "--exit-code-violations",
                           "-o", report, SCH_FILE]).returncode == 0


def clear_fab():
    path = os.path.join(route_pcb.FAB_DIR, f"{route_pcb.NAME}-gerber.zip")
    if os.path.exists(path):
        os.remove(path)


def fab():
    route_pcb.make_fab()
    return True


def compare_fab():
    """Drill files against the holes of the board, and all files there."""
    board = pcbnew.LoadBoard(route_pcb.PCB_FILE)
    mm = pcbnew.ToMM
    want = {"PTH": Counter(), "NPTH": Counter()}

    def note(kind, pos, size):
        want[kind][round(mm(pos.x), 2), round(mm(pos.y), 2), round(mm(size), 2)] += 1
    for t in board.GetTracks():
        if t.Type() == pcbnew.PCB_VIA_T:
            note("PTH", t.GetPosition(), t.GetDrillValue())
    for p in board.GetPads():
        if p.HasHole():
            note("NPTH" if p.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH else "PTH", p.GetPosition(),
                 p.GetDrillSize().x)
    ok = True
    with zipfile.ZipFile(os.path.join(route_pcb.FAB_DIR, f"{route_pcb.NAME}-gerber.zip")) as z:
        names = z.namelist()
        for kind, holes in want.items():
            text = z.read(f"{route_pcb.NAME}-{kind}.drl").decode()
            tools = dict(re.findall(r"^T(\d+)C([\d.]+)", text, re.M))
            tool, got = None, []
            for line in text[text.index("%\n"):].splitlines():
                if m := re.fullmatch(r"T(\d+)", line):
                    tool = m.group(1)
                elif m := re.fullmatch(r"X(-?[\d.]+)Y(-?[\d.]+)", line):
                    got.append((float(m.group(1)), -float(m.group(2)), float(tools[tool])))
            left = list(holes.elements())
            for x, y, d in got:
                near = min(left, key=lambda h: math.dist(h[:2], (x, y)) + abs(h[2] - d), default=None)
                if near and math.dist(near[:2], (x, y)) < 0.02 and abs(near[2] - d) < 0.01:
                    left.remove(near)
                else:
                    ok = False
            ok = ok and not left
            print(f"  {kind}: {len(got)} holes in the file, {sum(holes.values())} on the board, {len(left)} missing")
    print(f"  {len(names)} files")
    return ok and len(names) == 12


def main():
    unknown = [a for a in sys.argv[1:] if a != "--reroute"]
    if unknown:
        print(__doc__)
        sys.exit(0 if unknown[0] in ("-h", "--help") else f"unknown argument: {unknown[0]}")
    route_pcb.stay_small()
    clear_fab()
    step("schematic", script("gen_schematic_roba.py", show="written"))
    step("ERC", erc)
    args = ["--reroute"] if "--reroute" in sys.argv else ["--route"]
    step("placement and routing", script("gen_pcb_roba.py", *args))
    step("DRC with schematic parity", route_pcb.run_drc)
    step("check_reversible.py", script("check_reversible.py", show=r"^(NG|注意|==)|Error"))
    if os.path.exists(FIRMWARE):
        step("firmware check_pcb.py", script(FIRMWARE, show=r"^\[NG|Error|ALL"))
    else:       # firmware/ is not in the public repository
        print("\n### firmware check_pcb.py: SKIPPED, firmware/ is not here. Pins NOT compared with the firmware.")
    step("fabrication files", fab)
    step("fabrication files = board", compare_fab)
    step("pictures", script("render_halves.py"))
    finish(0)


if __name__ == "__main__":
    main()

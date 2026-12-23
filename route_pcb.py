#!/usr/bin/env python3
"""
Routing, ground pour, DRC and fabrication files for roba_supermini.kicad_pcb.
Used by gen_pcb_roba.py; the placement is final before anything here runs.

  DSN -> Freerouting (several net orders, best result) -> SES -> repair of narrow
  tracks -> GND pour on both layers with stitching vias -> DRC with schematic parity

The saved SES is a good result and is used again (keep_routing); it is from the board
before Q1, R1 and JP1, whose tracks are in REWORK. --reroute starts Freerouting.

The flow follows the electrical team's boards (27pro-denso/hardware); functions
taken from there name their source.
"""
import json
import math
import os
import random
import re
import shutil
import subprocess
import tempfile
import time
import zipfile
from collections import Counter

import pcbnew

HERE = os.path.dirname(os.path.abspath(__file__))
NAME = "roba_supermini"
PCB_FILE = os.path.join(HERE, f"{NAME}.kicad_pcb")
DSN_FILE = os.path.join(HERE, f"{NAME}.dsn")
SES_FILE = os.path.join(HERE, f"{NAME}.ses")
LOG_FILE = os.path.join(HERE, "freerouting.log")
DRC_FILE = os.path.join(HERE, "drc-report.txt")
FAB_DIR = os.path.join(HERE, "fab")
FREEROUTING_JAR = os.path.expanduser("~/.local/share/freerouting/freerouting-2.5.0.jar")
FREEROUTING_JAVA = os.path.expanduser("~/.local/share/freerouting/jdk-25.0.4.1+1-jre/bin/java")

# ── Design rules (mm) ──
SIGNAL_WIDTH = 0.25
POWER_WIDTH = 0.5
MIN_WIDTH = 0.2
CLEARANCE = 0.2
VIA_DIAMETER, VIA_DRILL = 0.6, 0.3
EDGE_CLEARANCE = 0.5
HOLE_CLEARANCE = 0.25
# Freerouting necks tracks down to 75 % at tight pads and gets much worse results
# without that. Routing signals this wide keeps the necks at MIN_WIDTH or more.
ROUTING_WIDTH = max(SIGNAL_WIDTH, MIN_WIDTH / 0.75 + 0.002)
POWER_NETS = ["VCC", "/BATIN", "/BATT", "/SWON"]
GND = "GND"                   # carried by the pour, never given to Freerouting
STITCH_PITCH = 5.0
COPPER = (pcbnew.F_Cu, pcbnew.B_Cu)

mm = pcbnew.ToMM


def mm_to_nm(v):
    return int(round(v * 1e6))


def vec(x, y):
    return pcbnew.VECTOR2I(mm_to_nm(x), mm_to_nm(y))


def setup_design_rules(board):
    """Board minimums and netclasses. board.Save() writes them to the .kicad_pro.

    Saving a BOARD() that was not loaded from disk keeps the minimums of an
    existing .kicad_pro, so this is applied again to the loaded board.
    """
    ds = board.GetDesignSettings()
    ds.SetCopperLayerCount(2)
    ds.m_TrackMinWidth = mm_to_nm(MIN_WIDTH)
    ds.m_MinClearance = mm_to_nm(CLEARANCE)
    ds.m_ViasMinSize = mm_to_nm(VIA_DIAMETER)
    ds.m_MinThroughDrill = mm_to_nm(VIA_DRILL)
    ds.m_CopperEdgeClearance = mm_to_nm(EDGE_CLEARANCE)
    ds.m_HoleClearance = mm_to_nm(HOLE_CLEARANCE)

    nets = ds.m_NetSettings
    power = pcbnew.NETCLASS("Power")
    power.SetPriority(0)
    for netclass, width in ((nets.GetDefaultNetclass(), SIGNAL_WIDTH), (power, POWER_WIDTH)):
        netclass.SetTrackWidth(mm_to_nm(width))
        netclass.SetClearance(mm_to_nm(CLEARANCE))
        netclass.SetViaDiameter(mm_to_nm(VIA_DIAMETER))
        netclass.SetViaDrill(mm_to_nm(VIA_DRILL))
    nets.SetNetclass("Power", power)
    for net in POWER_NETS + [GND]:
        nets.SetNetclassPatternAssignment(net, "Power")


# ── Load on the machine (shared with other work: keep these limits) ──
MIN_FREE_GB, MAX_LOAD = 8, 24


def stay_small():
    """Lowest priority and only CPUs 0-3, for this process and everything it starts."""
    os.nice(19 - os.nice(0))
    os.sched_setaffinity(0, set(range(4)) & os.sched_getaffinity(0) or {0})


def wait_for_room():
    """Wait until there is memory and CPU time for a heavy job."""
    while True:
        with open("/proc/meminfo") as f:
            free = int(re.search(r"MemAvailable:\s+(\d+)", f.read()).group(1)) / 1024 ** 2
        load = os.getloadavg()[0]
        if free >= MIN_FREE_GB and load <= MAX_LOAD:
            return
        print(f"  waiting: {free:.0f} GB free, load {load:.0f}", flush=True)
        time.sleep(30)


# ── DSN ──
def keepout_wall(board, a, b, half_width):
    """Rule area (no tracks, no vias) along the segment a-b, both copper layers."""
    length = math.dist(a, b)
    ux, uy = (b[0] - a[0]) / length * half_width, (b[1] - a[1]) / length * half_width
    cap = 0.42                               # overlap neighbours at the corners
    outline = pcbnew.SHAPE_LINE_CHAIN()
    for (x, y), along, across in ((a, -cap, 1), (b, cap, 1), (b, cap, -1), (a, -cap, -1)):
        outline.Append(vec(x + ux * along - uy * across, y + uy * along + ux * across))
    outline.SetClosed(True)
    zone = pcbnew.ZONE(board)
    zone.SetIsRuleArea(True)
    zone.SetDoNotAllowTracks(True)
    zone.SetDoNotAllowVias(True)
    zone.SetLayerSet(pcbnew.LSET.AllCuMask(2))
    zone.AddPolygon(outline)
    return zone


def export_dsn(outline, path=DSN_FILE, shuffle=0):
    """Export the DSN from a copy of the board prepared for Freerouting.

    - Freerouting 2.5.0 leaves nets unrouted inside this concave outline, even a
      single net on an empty board, but not inside a plain box. So the copy has a
      box outline, and the real outline becomes a closed wall of keepouts.
    - The exporter grows unplated holes by the board's hole clearance and
      Freerouting adds the netclass clearance on top, so only the part that the
      netclass does not cover is set here.
    - Signals are routed at ROUTING_WIDTH; import_ses() narrows them again.
    - GND pads have no net here, so they stay obstacles but are not routed.
    - shuffle > 0 reorders the nets: Freerouting always gives the same answer for the
      same file. From dash-mini-v2/placement/v2/fr4.py, export_dsn() / FR_SHUFFLE.
    """
    board = pcbnew.LoadBoard(PCB_FILE)
    for d in [d for d in board.GetDrawings() if d.GetLayer() == pcbnew.Edge_Cuts]:
        board.Delete(d)
    # The exporter turns a "no pour" area into a keepout for tracks
    for z in [z for z in board.Zones() if z.GetIsRuleArea() and not z.GetDoNotAllowTracks()]:
        board.Delete(z)
    xs, ys = [p[0] for p in outline], [p[1] for p in outline]
    x0, y0, x1, y1 = min(xs) - 3, min(ys) - 3, max(xs) + 3, max(ys) + 3
    box = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    for a, b in zip(box, box[1:] + box[:1]):
        seg = pcbnew.PCB_SHAPE(board)
        seg.SetShape(pcbnew.SHAPE_T_SEGMENT)
        seg.SetStart(vec(*a))
        seg.SetEnd(vec(*b))
        seg.SetLayer(pcbnew.Edge_Cuts)
        board.Add(seg)
    # 0.08 mm: how far the two-segment arcs can lie outside the real ones
    wall = EDGE_CLEARANCE - CLEARANCE + 0.08
    for a, b in zip(outline, outline[1:] + outline[:1]):
        board.Add(keepout_wall(board, a, b, wall))
    extra = HOLE_CLEARANCE - CLEARANCE + 0.02
    for pad in board.GetPads():
        if pad.GetNetname() == GND:
            pad.SetNetCode(0)
    ds = board.GetDesignSettings()
    ds.m_HoleClearance = mm_to_nm(extra)
    ds.m_NetSettings.GetDefaultNetclass().SetTrackWidth(mm_to_nm(ROUTING_WIDTH))
    if not pcbnew.ExportSpecctraDSN(board, path):
        raise SystemExit("DSN export failed")
    if shuffle:
        with open(path) as f:
            text = f.read()
        blocks = list(re.finditer(r'\(net \S+\s*\(pins[^)]*\)\s*\)', text))
        order = [m.group(0) for m in blocks]
        random.Random(shuffle).shuffle(order)
        out, last = [], 0
        for m, block in zip(blocks, order):
            out += [text[last:m.start()], block]
            last = m.end()
        with open(path, "w") as f:
            f.write("".join(out) + text[last:])


# ── Freerouting ──
def run_freerouting(dsn, ses):
    """Run the auto-router."""
    if os.path.exists(ses):
        os.remove(ses)                       # never import a stale result
    # Never more than one at a time. Without a heap limit it grows to 5 GB, although it
    # needs 0.3 GB; three at once have brought the machine to a standstill.
    cmd = ["nice", "-n", "19", "taskset", "-c", "0-3",
           FREEROUTING_JAVA, "-Xmx1g", "-XX:ActiveProcessorCount=4", "-XX:+UseSerialGC",
           "-jar", FREEROUTING_JAR, "--gui.enabled=false",
           "--usage_and_diagnostic_data.disable_analytics=true",
           "-de", dsn, "-do", ses, "-mp", "30", "-mt", "1",      # one thread: same result every time
           # The second pass of the optimiser ran for more than 5 minutes without result.
           "--router.optimizer.max_passes=1"]
    wait_for_room()
    # Freerouting saves every command line setting to its user config, which would
    # change later runs. A throwaway config directory keeps runs reproducible.
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, **{f"XDG_{k}_HOME": tmp
                                  for k in ("CONFIG", "STATE", "DATA", "CACHE")})
        with open(LOG_FILE, "w") as log:
            code = subprocess.run(cmd, stdout=log, stderr=log, timeout=1800, env=env).returncode
    if code != 0 or not os.path.exists(ses):
        raise SystemExit(f"Freerouting failed (exit {code}), see {LOG_FILE}")


def import_ses(ses):
    """Placed board + SES routing. Not saved."""
    board = pcbnew.LoadBoard(PCB_FILE)
    for t in list(board.GetTracks()):
        board.Delete(t)
    if not pcbnew.ImportSpecctraSES(board, ses):
        raise SystemExit("SES import failed")
    for t in board.GetTracks():
        if t.Type() == pcbnew.PCB_TRACE_T and \
                abs(t.GetWidth() - mm_to_nm(ROUTING_WIDTH)) < mm_to_nm(0.002):
            t.SetWidth(mm_to_nm(SIGNAL_WIDTH))
    board.BuildConnectivity()
    return board


def statistics(board):
    """(open connections besides GND, vias, track length in mm)"""
    gnd = board.FindNet(GND)
    tracks = [t for t in board.GetTracks() if t.GetNetname() != GND]
    vias = sum(t.Type() == pcbnew.PCB_VIA_T for t in tracks)
    length = sum(mm(t.GetLength()) for t in tracks if t.Type() == pcbnew.PCB_TRACE_T)
    # GND has no copper before the pour: leave its pads out of the count
    pads = [p for p in board.GetPads() if p.GetNetname() == GND]
    for p in pads:
        p.SetNetCode(0)
    board.BuildConnectivity()
    open_items = board.GetConnectivity().GetUnconnectedCount(False)
    for p in pads:
        p.SetNet(gnd)
    board.BuildConnectivity()
    return open_items, vias, length


def route(outline, tries=4):
    """Freerouting with one net order after the other, until one leaves nothing open and
    no track under MIN_WIDTH, and the GND pour in one piece. Otherwise the best of them;
    DSN and SES of it are kept. The board comes back with the pour.

    Several net orders: fr4.py, FR_TRIES; one after the other. The optimiser stops by
    time, so a second run gives another board: keep the SES of a good one.
    """
    best = None
    with tempfile.TemporaryDirectory() as tmp:
        for k in range(tries):
            dsn, ses = os.path.join(tmp, f"{k}.dsn"), os.path.join(tmp, f"{k}.ses")
            export_dsn(outline, dsn, shuffle=k)
            run_freerouting(dsn, ses)
            board = import_ses(ses)
            widened, below, thin = restore_widths(board)
            open_items, vias, length = statistics(board)
            print(f"  net order {k}: {open_items} open, {vias} vias, {length:.0f} mm; narrow tracks: "
                  f"{widened} widened, {below} left below their netclass, "
                  f"{len(thin)} below {MIN_WIDTH} mm", flush=True)
            # Tracks can fence off a part of the pour so that no via gets it out again.
            gnd_groups = pour_ground(board, outline)
            result = (len(thin), open_items, gnd_groups, vias, length, k)
            if best is None or result < best[0]:
                best = (result, board)
                shutil.copy(dsn, DSN_FILE)
                shutil.copy(ses, SES_FILE)
            if not thin and not open_items and gnd_groups == 1:
                break
    (thin, *_, k), board = best
    if thin:
        raise SystemExit("every net order leaves tracks that are too narrow")
    print(f"  using net order {k}")
    return board


# ── Saved routing ──
F, B = COPPER
# Tracks of the battery nets around SW21, Q1, R1 and JP1. The saved routing led BATIN to
# SW21 pad 1, which is SWON now: what touches CUT is dropped, the rest of it is kept.
CUT = ("/BATIN", (103.0, 119.0, 105.5, 120.5))
_Y = 119.6135                                # BATIN on F along the lower edge of SW17
REWORK_TRACKS = [                            # net, layer, width, points
    ("/SWON", F, 0.5, [(103.801, 119.55), (104.9027, 119.55), (104.9662, _Y), (109.8, _Y)]),
    ("/SWON", B, 0.5, [(103.801, 119.55), (104.9027, 119.55), (104.9662, _Y)]),
    ("/SWON", B, 0.5, [(109.8, _Y), (109.8, 122.4)]),                         # JP1 pad 1
    ("/BATIN", F, 0.5, [(111.1, _Y), (129.0091, _Y)]),
    ("/BATIN", B, 0.5, [(111.1, _Y), (111.1, 123.0), (112.5, 124.4), (116.0, 124.4)]),   # JP1, Q1 D
    ("/BATT", B, 0.5, [(116.95, 116.3327), (116.95, 121.4)]),                 # Q1 S
    ("/GATE", F, 0.25, [(102.65, 114.95), (103.801, 115.05), (104.9, 115.05), (105.3, 115.45),
                        (115.05, 115.45)]),
    ("/GATE", B, 0.25, [(102.65, 114.95), (103.801, 115.05)]),
    ("/GATE", B, 0.25, [(115.05, 115.45), (115.05, 121.4), (113.4, 121.4)]),  # Q1 G, R1
    (GND, B, 0.3, [(113.4, 122.9), (112.4, 122.9)]),        # R1
]
REWORK_VIAS = [("/SWON", 104.9662, _Y), ("/SWON", 109.8, _Y), ("/BATIN", 111.1, _Y),
               ("/BATT", 116.95, 116.3327), ("/GATE", 102.65, 114.95), ("/GATE", 115.05, 115.45),
               (GND, 112.4, 122.9)]


def keep_routing(outline):
    """The saved SES on the present placement, with REWORK. Same result every time."""
    placed = {fp.GetReference(): fp.GetPosition() for fp in pcbnew.LoadBoard(PCB_FILE).GetFootprints()}
    board = import_ses(SES_FILE)                    # moves parts to where the SES has them
    moved = [fp.GetReference() for fp in board.GetFootprints()
             if (fp.GetPosition() - placed[fp.GetReference()]).EuclideanNorm() > 1000]
    if moved:
        raise SystemExit(f"the saved SES is for another placement ({moved}): use --reroute")
    net, (x1, y1, x2, y2) = CUT
    for t in list(board.GetTracks()):
        if t.GetNetname() == net and any(x1 <= mm(p.x) <= x2 and y1 <= mm(p.y) <= y2
                                         for p in (t.GetStart(), t.GetEnd())):
            board.Delete(t)
    widened, below, thin = restore_widths(board)
    for net, layer, width, points in REWORK_TRACKS:
        for a, b in zip(points, points[1:]):
            t = pcbnew.PCB_TRACK(board)
            t.SetStart(vec(*a))
            t.SetEnd(vec(*b))
            t.SetWidth(mm_to_nm(width))
            t.SetLayer(layer)
            t.SetNet(board.FindNet(net))
            board.Add(t)
    for net, x, y in REWORK_VIAS:
        add_via(board, x, y, net)
    open_items, vias, length = statistics(board)
    print(f"  saved routing + {len(REWORK_TRACKS)} reworked tracks: {open_items} open, {vias} vias, "
          f"{length:.0f} mm; {widened} widened, {below} left below their netclass")
    if thin or open_items:
        raise SystemExit("the saved routing does not fit this board: use --reroute")
    pour_ground(board, outline)
    return board


# ── Repair and ground pour ──
def collides(shape, layers, net, board, clearance):
    """Does copper of that net on these layers come too close to anything else?"""
    box = shape.BBox(mm_to_nm(1))
    for item in list(board.GetTracks()) + list(board.GetPads()):
        if not item.GetBoundingBox().Intersects(box):
            continue
        if item.Type() == pcbnew.PCB_PAD_T and item.HasHole() and \
                item.GetEffectiveHoleShape().Collide(shape, mm_to_nm(HOLE_CLEARANCE)) and \
                item.GetNetname() != net:
            return True
        if item.GetNetname() == net:
            continue
        for layer in layers:
            if item.IsOnLayer(layer) and \
                    item.GetEffectiveShape(layer).Collide(shape, mm_to_nm(clearance)):
                return True
    return False


def edge_distance(edge, a, b):
    """mm between the segment a-b and the board outline (edge: outline polygon)."""
    seg, line = pcbnew.SEG(a, b), edge.Outline(0)
    return mm(min(line.CSegment(i).Distance(seg) for i in range(line.SegmentCount())))


def restore_widths(board):
    """Give tracks that Freerouting necked down their netclass width where it fits.

    After widen_power() in logger-ext/gen_pcb.py; here for all nets. Returns (widened,
    left below their netclass, nets of tracks still under MIN_WIDTH).
    """
    edge = pcbnew.SHAPE_POLY_SET()
    board.GetBoardPolygonOutlines(edge)
    fixed = kept = 0
    thin = []
    for t in board.GetTracks():
        if t.Type() != pcbnew.PCB_TRACE_T:
            continue
        old = t.GetWidth()
        want = POWER_WIDTH if t.GetNetname() in POWER_NETS else SIGNAL_WIDTH
        steps = [w for w in (want, 0.4, 0.3, 0.25, 0.2) if old + 10 < mm_to_nm(w) <= mm_to_nm(want)]
        for w in steps:
            t.SetWidth(mm_to_nm(w))
            shape = t.GetEffectiveShape()
            if not collides(shape, [t.GetLayer()], t.GetNetname(), board, CLEARANCE + 0.005) and \
                    edge_distance(edge, t.GetStart(), t.GetEnd()) >= EDGE_CLEARANCE + w / 2:
                fixed += 1
                break
        else:
            t.SetWidth(old)
            kept += bool(steps)
        if t.GetWidth() < mm_to_nm(MIN_WIDTH):
            thin.append(t.GetNetname())
    return fixed, kept, thin


def can_stitch(board, x, y, edge):
    """Room for a GND via? After _via_ok() in logger-ext/work/gnd_funcs.py."""
    pos = vec(x, y)
    if not edge.Contains(pos) or \
            edge_distance(edge, pos, pos) < VIA_DIAMETER / 2 + EDGE_CLEARANCE + 0.05:
        return False
    for z in board.Zones():
        if z.GetIsRuleArea() and z.Outline().Collide(pos, mm_to_nm(VIA_DIAMETER / 2 + 0.05)):
            return False
    via = pcbnew.SHAPE_CIRCLE(pos, mm_to_nm(VIA_DIAMETER / 2))
    if collides(via, COPPER, GND, board, CLEARANCE + 0.05):
        return False
    for item in list(board.GetTracks()) + list(board.GetPads()):     # not on GND pads or vias
        if item.GetNetname() == GND and item.Type() != pcbnew.PCB_TRACE_T:
            for layer in COPPER:
                if item.IsOnLayer(layer) and \
                        item.GetEffectiveShape(layer).Collide(via, mm_to_nm(0.25)):
                    return False
    return True


def add_via(board, x, y, net=GND):
    via = pcbnew.PCB_VIA(board)
    via.SetPosition(vec(x, y))
    via.SetWidth(mm_to_nm(VIA_DIAMETER))
    via.SetDrill(mm_to_nm(VIA_DRILL))
    via.SetNet(board.FindNet(net))
    board.Add(via)
    return via


def fill(board):
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    board.BuildConnectivity()


def pour_pieces(board):
    """Filled GND areas as [(layer, polygon)], and how vias and plated holes join them.

    Returns (pieces, group number per piece). After heal_gnd() in
    logger-ext/work/gnd_funcs.py.
    """
    pieces = []
    for z in board.Zones():
        if z.GetIsRuleArea():
            continue
        polys = z.GetFilledPolysList(z.GetLayer())
        for i in range(polys.OutlineCount()):
            one = pcbnew.SHAPE_POLY_SET()
            one.AddOutline(polys.Outline(i))
            for h in range(polys.HoleCount(i)):
                one.AddHole(polys.Hole(i, h))
            pieces.append((z.GetLayer(), one))
    parent = list(range(len(pieces)))

    def find(i):
        while parent[i] != i:
            i = parent[i]
        return i
    joints = [(t, 0) for t in board.GetTracks()
              if t.Type() == pcbnew.PCB_VIA_T and t.GetNetname() == GND]
    joints += [(p, 1.6) for p in board.GetPads()
               if p.GetNetname() == GND and p.GetAttribute() == pcbnew.PAD_ATTRIB_PTH]
    for item, reach in joints:               # a thermal pad is an island in the pour: reach out
        hit = [k for k, (_, poly) in enumerate(pieces)
               if poly.Collide(item.GetPosition(), mm_to_nm(reach))]
        for k in hit[1:]:
            parent[find(k)] = find(hit[0])
    return pieces, [find(i) for i in range(len(pieces))]


def pour_ground(board, outline):
    """GND pour on both layers, stitched on a grid; joins the pieces left isolated.

    stitch() and heal_gnd() from logger-ext/work/gnd_funcs.py, reduced to vias: a piece
    that no via can join is reported and shows up in the DRC as unconnected. Returns the
    number of groups that are not joined to each other (1 = all of GND is one).
    """
    for layer in COPPER:
        z = pcbnew.ZONE(board)
        z.SetLayer(layer)
        z.SetNet(board.FindNet(GND))
        z.Outline().NewOutline()
        for p in outline:
            z.Outline().Append(vec(*p))
        z.SetMinThickness(mm_to_nm(0.25))
        z.SetLocalClearance(mm_to_nm(0.25))
        z.SetThermalReliefGap(mm_to_nm(0.3))
        z.SetThermalReliefSpokeWidth(mm_to_nm(0.4))
        z.SetPadConnection(pcbnew.ZONE_CONNECTION_THERMAL)
        z.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_NEVER)   # until all are joined
        board.Add(z)
    edge = pcbnew.SHAPE_POLY_SET()
    board.GetBoardPolygonOutlines(edge)
    xs, ys = [p[0] for p in outline], [p[1] for p in outline]
    vias = []
    y = min(ys) + 1.2
    while y < max(ys):
        x = min(xs) + 1.2
        while x < max(xs):
            if can_stitch(board, x, y, edge):
                vias.append(add_via(board, x, y))
            x += STITCH_PITCH
        y += STITCH_PITCH
    fill(board)
    stitched = len(vias)

    healed = 0
    for _ in range(4):
        pieces, group = pour_pieces(board)
        if len(set(group)) == 1:
            break
        area = Counter()
        for (_, poly), g in zip(pieces, group):
            area[g] += poly.Area()
        main = area.most_common(1)[0][0]
        added = 0
        for g in set(group) - {main}:
            spot = None
            for (layer, poly), h in zip(pieces, group):
                if h != g or spot:
                    continue
                box = poly.BBox()
                others = [q for (l2, q), h2 in zip(pieces, group) if h2 == main and l2 != layer]
                for ix in range(int(mm(box.GetWidth()) / 0.25)):
                    for iy in range(int(mm(box.GetHeight()) / 0.25)):
                        x, y = mm(box.GetX()) + 0.25 * ix, mm(box.GetY()) + 0.25 * iy
                        p = vec(x, y)
                        if poly.Contains(p) and any(q.Contains(p) for q in others) and \
                                can_stitch(board, x, y, edge):
                            spot = (x, y)
                            break
                    if spot:
                        break
            if spot:
                vias.append(add_via(board, *spot))
                added += 1
        healed += added
        if not added:
            break
        fill(board)

    # vias that do not land on the pour on both layers join nothing
    pieces, group = pour_pieces(board)
    useless = [v for v in vias
               if {l for l, poly in pieces if poly.Contains(v.GetPosition())} != set(COPPER)]
    for v in useless:
        board.Delete(v)
    for z in board.Zones():
        if not z.GetIsRuleArea():
            z.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_ALWAYS)
    fill(board)
    pieces, group = pour_pieces(board)
    print(f"  GND pour: {stitched} stitching vias + {healed} for isolated pieces - "
          f"{len(useless)} without effect; {len(pieces)} areas in {len(set(group))} group(s)",
          flush=True)
    return len(set(group))


# ── DRC and fabrication files ──
def run_drc():
    """DRC with schematic parity. Returns True without errors or open connections."""
    wait_for_room()
    print("Running DRC (all severities, schematic parity)...")
    cmd = ["kicad-cli", "pcb", "drc", "--severity-all", "--schematic-parity"]
    subprocess.run(cmd + ["-o", DRC_FILE, PCB_FILE], check=True, capture_output=True)
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "drc.json")
        subprocess.run(cmd + ["--format", "json", "-o", path, PCB_FILE],
                       check=True, capture_output=True)
        with open(path) as f:
            report = json.load(f)
    for severity in ("error", "warning"):
        counts = Counter(v["type"] for v in report["violations"] if v["severity"] == severity)
        print(f"  {severity}s: {sum(counts.values())}")
        for vtype, count in counts.most_common():
            print(f"    {vtype}: {count}")
    unconnected, parity = report["unconnected_items"], report["schematic_parity"]
    print(f"  unconnected items: {len(unconnected)}")
    print(f"  schematic parity issues: {len(parity)}")
    return not (unconnected or parity
                or any(v["severity"] == "error" for v in report["violations"]))


def make_fab():
    """Renders, and Gerber + drill files as fab/roba_supermini-gerber.zip.

    After fab_pcb.py of logger-ext, without the assembly files (hand-soldered board).
    """
    def cli(*args):
        subprocess.run(["kicad-cli", "pcb", *args], check=True, capture_output=True)
    for side in ("top", "bottom"):
        wait_for_room()
        cli("render", "--side", side, "--width", "1800", "--height", "1500", "--background",
            "opaque", "-o", os.path.join(HERE, f"{NAME}_{side}.png"), PCB_FILE)
    gerber = os.path.join(FAB_DIR, "gerber")
    shutil.rmtree(gerber, ignore_errors=True)
    os.makedirs(gerber)
    cli("export", "gerbers", "-l", "F.Cu,B.Cu,F.Paste,B.Paste,F.SilkS,B.SilkS,F.Mask,B.Mask,"
        "Edge.Cuts", "--subtract-soldermask", "-o", gerber + "/", PCB_FILE)
    cli("export", "drill", "--format", "excellon", "--excellon-units", "mm",
        "--excellon-separate-th", "-o", gerber + "/", PCB_FILE)
    files = sorted(os.listdir(gerber))
    with zipfile.ZipFile(os.path.join(FAB_DIR, f"{NAME}-gerber.zip"), "w",
                         zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(os.path.join(gerber, f), f)
    shutil.rmtree(gerber)
    print(f"  fab/{NAME}-gerber.zip: {len(files)} files")


RULES = """(version 1)
# One spoke is enough for a GND pad: the pours are joined by many vias.
# From the electrical team's logger-ext.kicad_dru.
(rule "thermal_spokes"
  (condition "A.Type == 'Zone'")
  (constraint min_resolved_spokes 1))
"""


def finish(outline, reroute=False):
    """Route the placed board (or take the saved routing), repair, pour, save."""
    board = route(outline) if reroute or not os.path.exists(SES_FILE) else keep_routing(outline)
    setup_design_rules(board)
    board.Save(PCB_FILE)
    with open(os.path.join(HERE, f"{NAME}.kicad_dru"), "w") as f:
        f.write(RULES)
    _, vias, length = statistics(board)
    return board.GetConnectivity().GetUnconnectedCount(False), vias, length    # GND included

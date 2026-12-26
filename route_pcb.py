#!/usr/bin/env python3
"""
Routing, ground pour, DRC and fabrication files for roba_supermini.kicad_pcb.
Used by gen_pcb_roba.py; the placement is final before anything here runs.

  DSN -> Freerouting -> SES -> repair of narrow tracks -> GND pour on both layers with
  stitching vias -> DRC with schematic parity; again with another net order until all passes

All constraints are rules, and Freerouting and grid_router place the tracks (two exceptions in the
saved tracks, see below): the areas around the case holes and the antenna, under the module (no
vias) and under its bare charge current pads (no copper on that side) are rule areas on the board
(the USB shell and its feet have no board under them: the outline has a notch there), the outline
becomes a wall in the DSN, and the widths are net classes (setup_design_rules, export_dsn, RULES).

The passing tracks are saved in roba_supermini.tracks.csv with a fingerprint of the DSN.
While placement, nets and rules stay the same they are used again, so that a build gives
the same board every time (Freerouting stops by time and may not). After any change of them
they are tried once: if the DRC finds nothing at all they stay, otherwise Freerouting starts
by itself; --reroute forces it.

The first exception: for the keepouts under the module's charge current pads, Freerouting left nets open
(net orders 2 and 0 tried), so the saved tracks of before were changed: /SCLK on B led around the
keepout by hand, one corner of /COL2 on F moved by 0.01 mm, the rest routed again by repair().
The second: when + and - of J2 were swapped, the /BATT and GND tracks at its pads were changed by
hand (x 128 to 136, y 56 to 63), with one new via each, at (134.1, 60.4) and (130.8, 57.2).
--reroute throws both away.

The flow follows the electrical team's boards (27pro-denso/hardware); functions
taken from there name their source.
"""
import hashlib
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from collections import Counter

import numpy as np
import pcbnew

import grid_router

HERE = os.path.dirname(os.path.abspath(__file__))
NAME = "roba_supermini"
PCB_FILE = os.path.join(HERE, f"{NAME}.kicad_pcb")
TRACKS_FILE = os.path.join(HERE, f"{NAME}.tracks.csv")
LOG_FILE = os.path.join(HERE, "freerouting.log")
DRC_FILE = os.path.join(HERE, "drc-report.txt")
FAB_DIR = os.path.join(HERE, "fab")
FREEROUTING_JAR = os.path.expanduser("~/.local/share/freerouting/freerouting-2.5.0.jar")
FREEROUTING_JAVA = os.path.expanduser("~/.local/share/freerouting/jdk-25.0.4.1+1-jre/bin/java")

# ── Design rules (mm) ──
SIGNAL_WIDTH = 0.25
POWER_WIDTH = 0.5
POWER_MIN_WIDTH = 0.4         # battery and VCC
MIN_WIDTH = 0.2
CLEARANCE = 0.2
VIA_DIAMETER, VIA_DRILL = 0.6, 0.3
EDGE_CLEARANCE = 0.5
HOLE_CLEARANCE = 0.25
# Freerouting necks tracks down to 75 % at tight pads and gets much worse results
# without that. Routing signals this wide keeps the necks at MIN_WIDTH or more.
ROUTING_WIDTH = max(SIGNAL_WIDTH, MIN_WIDTH / 0.75 + 0.002)
POWER_ROUTING_WIDTH = max(POWER_WIDTH, POWER_MIN_WIDTH / 0.75 + 0.002)
# Net orders (seeds of the shuffle in export_dsn), one after the other until one passes. Of 0 to 11
# number 2 gave the shortest battery tracks and the shortest routing, with all but 2 mm2 of the
# pour in one piece (a track joins that rest).
ORDERS = (2, 0, 1, 3, 4, 5)
POWER_NETS = ["VCC", "/BATIN", "/BATT", "/SWON"]
LIVE_NETS = POWER_NETS + ["/GATE"]       # never near a case hole, see place_holes()
GND = "GND"                   # carried by the pour ...
# ... but all its pads are also joined by signal tracks, under another name because GND is
# in the Power class. Otherwise the tracks of the other nets can cut the pour in two.
GND_TRACKS = "GND_TRACKS"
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


def export_dsn(outline, path, shuffle=0):
    """Export the DSN from a copy of the board prepared for Freerouting.

    - Freerouting 2.5.0 leaves nets unrouted inside this concave outline, even a
      single net on an empty board, but not inside a plain box. So the copy has a
      box outline, and the real outline becomes a closed wall of keepouts.
    - The exporter grows unplated holes by the board's hole clearance and
      Freerouting adds the netclass clearance on top, so only the part that the
      netclass does not cover is set here.
    - Tracks are routed at (POWER_)ROUTING_WIDTH; import_ses() narrows them again.
    - GND is routed as a signal called GND_TRACKS, see there.
    - The power nets come first: they are wide. shuffle > 0 reorders the rest, for another
      result. From dash-mini-v2/placement/v2/fr4.py, export_dsn() / FR_SHUFFLE.
    """
    board = pcbnew.LoadBoard(PCB_FILE)
    for d in [d for d in board.GetDrawings() if d.GetLayer() == pcbnew.Edge_Cuts]:
        board.Delete(d)
    # The exporter turns a "no pour" area into a keepout for tracks
    for z in [z for z in board.Zones() if z.GetIsRuleArea() and not z.GetDoNotAllowVias()]:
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
    gnd = pcbnew.NETINFO_ITEM(board, GND_TRACKS)
    board.Add(gnd)
    for pad in board.GetPads():
        if pad.GetNetname() == GND:
            pad.SetNet(gnd)
    ds = board.GetDesignSettings()
    ds.m_HoleClearance = mm_to_nm(extra)
    ds.m_NetSettings.GetDefaultNetclass().SetTrackWidth(mm_to_nm(ROUTING_WIDTH))
    ds.m_NetSettings.GetNetClassByName("Power").SetTrackWidth(mm_to_nm(POWER_ROUTING_WIDTH))
    if not pcbnew.ExportSpecctraDSN(board, path):
        raise SystemExit("DSN export failed")
    with open(path) as f:
        text = f.read()
    blocks = list(re.finditer(r'\(net \S+\s*\(pins[^)]*\)\s*\)', text))
    order = [m.group(0) for m in blocks]
    if shuffle:
        random.Random(shuffle).shuffle(order)
    order.sort(key=lambda block: block.split()[1] not in POWER_NETS)     # stable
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
    with open(ses) as f:
        text = f.read()
    with open(ses, "w") as f:
        f.write(text.replace(GND_TRACKS, GND))
    if not pcbnew.ImportSpecctraSES(board, ses):
        raise SystemExit("SES import failed")
    for t in board.GetTracks():
        for routed, width in ((ROUTING_WIDTH, SIGNAL_WIDTH), (POWER_ROUTING_WIDTH, POWER_WIDTH)):
            if t.Type() == pcbnew.PCB_TRACE_T and abs(mm(t.GetWidth()) - routed) < 0.002:
                t.SetWidth(mm_to_nm(width))
    board.BuildConnectivity()
    return board


def statistics(board):
    """(open connections, vias and track length besides GND)"""
    tracks = [t for t in board.GetTracks() if t.GetNetname() != GND]
    vias = sum(t.Type() == pcbnew.PCB_VIA_T for t in tracks)
    length = sum(mm(t.GetLength()) for t in tracks if t.Type() == pcbnew.PCB_TRACE_T)
    board.BuildConnectivity()
    return board.GetConnectivity().GetUnconnectedCount(False), vias, length


def repair(board, rounds=12):
    """Tracks that the DRC objects to (too narrow, too close, loose ends) are taken out, and
    everything that is open is routed again with the widths of the rules (grid_router).
    A net without a way through pushes others aside; they are routed again in the next round.
    Returns the nets that stay open."""
    rules = sys.modules[__name__]
    open_nets = []
    for _ in range(rounds):
        save(board)
        tracks = {t.m_Uuid.AsString(): t for t in board.GetTracks()}
        bad = {}
        for v in drc_report()["violations"]:
            mine = [tracks[i["uuid"]] for i in v["items"] if i["uuid"] in tracks]
            if mine:
                t = min(mine, key=lambda t: t.GetLength())
                bad[t.m_Uuid.AsString()] = t
        cut = {t.GetNetname() for t in bad.values()}
        for t in bad.values():
            board.Delete(t)
        for net in cut:
            grid_router.prune(board, net)
        nets = sorted({p.GetNetname() for p in board.GetPads() if p.GetNetname()})
        open_nets = [net for net in nets if len(grid_router.net_groups(board, net)) > 1]
        if not bad and not open_nets:
            break
        pushed = []
        for net in open_nets:
            widths = (POWER_WIDTH, POWER_MIN_WIDTH) if net in POWER_NETS else (SIGNAL_WIDTH, MIN_WIDTH)
            if not any(grid_router.join_net(board, rules, net, widths, margin=margin) for margin in (10, 35)):
                grid_router.join_net(board, rules, net, widths, push=True, margin=35)
                pushed.append(net)
        print(f"    repair: {len(bad)} tracks taken out; joined again: {', '.join(open_nets) or 'none'}"
              + (f"; pushed others aside: {', '.join(pushed)}" if pushed else ""), flush=True)
    return open_nets


def route(outline):
    """Freerouting with one net order after the other until everything passes: nothing open,
    no track under its minimum, the GND pour in one piece, DRC clean. All of ORDERS, one at a
    time. Saves the board and its tracks; stops the program when no order passes.
    """
    mark = fingerprint(outline)
    for k in ORDERS:
        start = time.time()
        with tempfile.TemporaryDirectory() as tmp:
            dsn, ses = os.path.join(tmp, "in.dsn"), os.path.join(tmp, "out.ses")
            export_dsn(outline, dsn, shuffle=k)
            run_freerouting(dsn, ses)
            routed = time.time()
            board = import_ses(ses)
        widened, below = restore_widths(board)
        print(f"  net order {k}: Freerouting {routed - start:.0f} s; narrow tracks: {widened} widened, "
              f"{below} left below their netclass", flush=True)
        placed = open(PCB_FILE).read()
        stuck = repair(board)
        restore_widths(board)                # the new tracks too, wherever there is room
        open_items, vias, length = statistics(board)
        print(f"  net order {k}: {open_items} open {', '.join(stuck)}, {vias} vias, {length:.0f} mm", flush=True)
        tracks = track_lines(board)
        with open(PCB_FILE, "w") as f:       # back to the placed board
            f.write(placed)
        good = not open_items and not stuck
        if good:
            # Tracks can fence off a part of the pour so that nothing gets it out again: then
            # the DRC finds open connections.
            board = keep_routing(outline, [line.strip().split(",") for line in tracks])
            good = run_drc()
            if not good:                     # the next order starts from the placed board
                with open(PCB_FILE, "w") as f:
                    f.write(placed)
        print(f"  net order {k}: {'passed' if good else 'failed'} after {time.time() - start:.0f} s", flush=True)
        if good:
            with open(TRACKS_FILE, "w") as f:
                f.writelines([f"# {mark}\n", *tracks])
            return board
    raise SystemExit(f"none of the {len(ORDERS)} net orders passed")


# ── Saved routing ──
def fingerprint(outline):
    """Hash of all that Freerouting gets to see: placement, nets, widths, keepouts."""
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "in.dsn")
        export_dsn(outline, path)
        with open(path) as f:
            text = f.read()
    return hashlib.sha256(text[text.index("(parser"):].encode()).hexdigest()


def track_lines(board):
    """Everything on a board that has no pour yet: one line per track (net, layer, width, x1, y1,
    x2, y2) or via (net, "via", x, y), in mm."""
    lines = []
    for t in board.GetTracks():
        at = [f"{mm(v):.4f}" for p in (t.GetStart(), t.GetEnd()) for v in (p.x, p.y)]
        if t.Type() == pcbnew.PCB_VIA_T:
            lines.append([t.GetNetname(), "via", *at[:2]])
        else:
            lines.append([t.GetNetname(), board.GetLayerName(t.GetLayer()), f"{mm(t.GetWidth()):.4g}", *at])
    return [",".join(line) + "\n" for line in sorted(lines)]


def keep_routing(outline, rows):
    """The placed board with the saved tracks. Same result every time."""
    pcbnew.KIID.SeedGenerator(2)         # the ids too, see gen_pcb_roba.main()
    board = pcbnew.LoadBoard(PCB_FILE)
    layers = {board.GetLayerName(layer): layer for layer in COPPER}
    for net, kind, *values in rows:
        values = [float(v) for v in values]
        if kind == "via":
            add_via(board, *values, net)
        else:
            width, x1, y1, x2, y2 = values
            add_track(board, net, layers[kind], width, (x1, y1), (x2, y2))
    open_items, vias, length = statistics(board)
    print(f"  saved routing: {open_items} open, {vias} vias, {length:.0f} mm")
    pour_ground(board, outline)
    save(board)
    return board


# ── Repair and ground pour ──
def collides(shape, layers, net, board, clearance):
    """Does copper of that net on these layers come too close to anything else, or into a
    keepout for tracks?"""
    box = shape.BBox(mm_to_nm(1))
    for z in board.Zones():
        if z.GetIsRuleArea() and z.GetDoNotAllowTracks() and any(z.IsOnLayer(layer) for layer in layers) \
                and z.Outline().Collide(shape, 0):
            return True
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
    left below their netclass).
    """
    edge = pcbnew.SHAPE_POLY_SET()
    board.GetBoardPolygonOutlines(edge)
    fixed = kept = 0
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
    return fixed, kept


def add_track(board, net, layer, width, a, b):
    t = pcbnew.PCB_TRACK(board)
    t.SetStart(vec(*a))
    t.SetEnd(vec(*b))
    t.SetWidth(mm_to_nm(width))
    t.SetLayer(layer)
    t.SetNet(board.FindNet(net))
    board.Add(t)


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


def join_ground(board):
    """Tracks for what stitching vias could not join: pieces of the pour, and SMD pads that
    the pour does not reach. Returns how many were added."""
    pieces, group = pour_pieces(board)
    area = Counter()
    for (_, poly), g in zip(pieces, group):
        area[g] += poly.Area()
    best = area.most_common(1)[0][0]
    main = [piece for piece, g in zip(pieces, group) if g == best]
    added = 0
    for g in set(group) - {best}:
        largest = sorted((piece for piece, h in zip(pieces, group) if h == g), key=lambda p: -p[1].Area())
        added += any(grid_router.join_pour(board, sys.modules[__name__], GND, layer, poly, main)
                     for layer, poly in largest[:3])
    for pad in board.GetPads():
        if pad.GetNetname() == GND and not pad.HasHole():
            layer = next(l for l in COPPER if pad.IsOnLayer(l))
            shape = pad.GetEffectiveShape(layer)
            if not any(l == layer and poly.Collide(shape, mm_to_nm(0.01)) for l, poly in pieces) \
                    and not any(t.GetNetname() == GND and t.IsOnLayer(layer)
                                and t.GetEffectiveShape(layer).Collide(shape, 0) for t in board.GetTracks()):
                added += grid_router.join_pour(board, sys.modules[__name__], GND, layer, pad, main)
    return added


def pour_ground(board, outline):
    """GND pour on both layers, stitched on a grid; joins the pieces left isolated.

    stitch() and heal_gnd() from logger-ext/work/gnd_funcs.py, on a grid_router.Window;
    join_ground() for what no via can join. Returns the number of groups that are not joined
    to each other (1 = all of GND is one).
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
    window = grid_router.Window(board, sys.modules[__name__], outline, 0.5)
    taken = window.no_via(GND, 0.05)
    vias = []

    def stitch(i, j):
        x, y = window.gx[i], window.gy[j]
        vias.append(add_via(board, x, y))
        window.near(taken, (x, y), (x, y), VIA_DIAMETER + 0.02)
    pitch = round(STITCH_PITCH / window.pitch)
    first = round(1.7 / window.pitch)                              # 1.2 mm inside the outline
    for j in range(first, window.h, pitch):
        for i in range(first, window.w, pitch):
            if not taken[j, i]:
                stitch(i, j)
    fill(board)
    stitched = len(vias)

    healed = 0
    for _ in range(4):
        pieces, group = pour_pieces(board)
        if len(set(group)) == 1:
            break
        masks = [window.inside(grid_router.rings(poly)) for _, poly in pieces]
        area = Counter()
        for mask, g in zip(masks, group):
            area[g] += int(mask.sum())
        best = area.most_common(1)[0][0]
        main = {layer: np.any([m for m, (l, _), g in zip(masks, pieces, group) if g == best and l == layer]
                              or [np.zeros_like(taken)], axis=0) for layer in COPPER}
        added = 0
        for g in set(group) - {best}:
            for mask, (layer, _), h in zip(masks, pieces, group):
                spots = np.argwhere(mask & main[COPPER[1 - COPPER.index(layer)]] & ~taken) if h == g else ()
                if len(spots):
                    j, i = spots[len(spots) // 2]
                    stitch(i, j)
                    added += 1
                    break
        healed += added
        fill(board)
        if not added:
            break

    def on_pour(via):
        """Does it land on the pour on both layers? If not, it joins nothing."""
        return {layer for layer, poly in pieces if poly.Contains(via.GetPosition())} == set(COPPER)
    useless = 0
    for last in (False, True):               # without the islands some more vias are left alone
        if last:
            for z in board.Zones():
                if not z.GetIsRuleArea():
                    z.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_ALWAYS)
            fill(board)
        pieces, group = pour_pieces(board)
        kept = [on_pour(v) for v in vias]
        for v, keep in zip(vias, kept):
            if not keep:
                board.Delete(v)
        vias = [v for v, keep in zip(vias, kept) if keep]
        useless += kept.count(False)
    fill(board)
    bridged = 0
    for _ in range(3):
        added = join_ground(board)
        if not added:
            break
        bridged += added
        fill(board)
    pieces, group = pour_pieces(board)
    print(f"  GND pour: {stitched} stitching vias + {healed} for isolated pieces + {bridged} tracks - "
          f"{useless} without effect; {len(pieces)} areas in {len(set(group))} group(s)",
          flush=True)
    if len(set(group)) > 1:
        main = Counter(group).most_common(1)[0][0]
        for (layer, poly), g in zip(pieces, group):
            if g != main:
                box = poly.BBox()
                print(f"    not joined: {board.GetLayerName(layer)}, x {mm(box.GetLeft()):.1f} to {mm(box.GetRight()):.1f}, "
                      f"y {mm(box.GetTop()):.1f} to {mm(box.GetBottom()):.1f}")
    return len(set(group))


# ── DRC and fabrication files ──
DRC = ["kicad-cli", "pcb", "drc", "--severity-all", "--schematic-parity"]


def drc_report():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "drc.json")
        subprocess.run([*DRC, "--format", "json", "-o", path, PCB_FILE], check=True, capture_output=True)
        with open(path) as f:
            return json.load(f)


def run_drc():
    """DRC with schematic parity. Returns True when it finds nothing at all, warnings included."""
    wait_for_room()
    print("Running DRC (all severities, schematic parity)...")
    subprocess.run([*DRC, "-o", DRC_FILE, PCB_FILE], check=True, capture_output=True)
    report = drc_report()
    for severity in ("error", "warning"):
        counts = Counter(v["type"] for v in report["violations"] if v["severity"] == severity)
        print(f"  {severity}s: {sum(counts.values())}")
        for vtype, count in counts.most_common():
            print(f"    {vtype}: {count}")
    unconnected, parity = report["unconnected_items"], report["schematic_parity"]
    print(f"  unconnected items: {len(unconnected)}")
    print(f"  schematic parity issues: {len(parity)}")
    return not (unconnected or parity or report["violations"])


def cli(*args):
    subprocess.run(["kicad-cli", "pcb", *args], check=True, capture_output=True)


def export_gerbers(folder):
    """Gerber, drill and job files of PCB_FILE into folder; returns their names."""
    cli("export", "gerbers", "-l", "F.Cu,B.Cu,F.Paste,B.Paste,F.SilkS,B.SilkS,F.Mask,B.Mask,"
        "Edge.Cuts", "--subtract-soldermask", "-o", folder + "/", PCB_FILE)
    cli("export", "drill", "--format", "excellon", "--excellon-units", "mm",
        "--excellon-separate-th", "-o", folder + "/", PCB_FILE)
    return sorted(os.listdir(folder))


def make_fab():
    """Renders, and Gerber + drill files as fab/roba_supermini-gerber.zip.

    After fab_pcb.py of logger-ext, without the assembly files (hand-soldered board).
    """
    for side in ("top", "bottom"):
        wait_for_room()
        cli("render", "--side", side, "--width", "1800", "--height", "1500", "--background",
            "opaque", "-o", os.path.join(HERE, f"{NAME}_{side}.png"), PCB_FILE)
    gerber = os.path.join(FAB_DIR, "gerber")
    shutil.rmtree(gerber, ignore_errors=True)
    os.makedirs(gerber)
    files = export_gerbers(gerber)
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
# The six pads of U1 beside the USB notch (25, 1, 2, 26, 24, 23) stop 0.45 mm from the edge.
(rule "usb_notch_pads"
  (condition "A.Parent == 'U1' && A.Type == 'Pad' && (A.Pad_Number == '25' || A.Pad_Number == '1' || A.Pad_Number == '2' || A.Pad_Number == '26' || A.Pad_Number == '24' || A.Pad_Number == '23')")
  (constraint edge_clearance (min 0.45mm)))
(rule "power_width"
  (condition "A.Type == 'Track' && A.NetClass == 'Power' && A.NetName != 'GND'")
  (constraint track_width (min %gmm)))
""" % POWER_MIN_WIDTH


def save(board):
    setup_design_rules(board)
    with open(os.path.join(HERE, f"{NAME}.kicad_dru"), "w") as f:
        f.write(RULES)
    board.Save(PCB_FILE)


def finish(outline, reroute=False):
    """Tracks (saved or new), repair, pour, save."""
    rows = []
    if os.path.exists(TRACKS_FILE) and not reroute:
        with open(TRACKS_FILE) as f:
            mark, *rows = f.read().splitlines()
    if not rows:
        return statistics(route(outline))
    now = f"# {fingerprint(outline)}"
    with open(PCB_FILE) as f:
        placed = f.read()
    known = pcbnew.LoadBoard(PCB_FILE).GetNetsByName().has_key
    if mark == now:
        board = keep_routing(outline, [r.split(",") for r in rows])
    elif all(known(r.split(",")[0]) for r in rows):
        print("  placement, nets or rules have changed: trying the saved tracks")
        board = keep_routing(outline, [r.split(",") for r in rows])
        if run_drc():
            with open(TRACKS_FILE, "w") as f:
                f.write("\n".join([now, *rows]) + "\n")
        else:
            with open(PCB_FILE, "w") as f:
                f.write(placed)
            board = route(outline)
    else:
        board = route(outline)
    return statistics(board)

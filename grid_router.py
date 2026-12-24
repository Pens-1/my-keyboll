"""
Small maze router for what Freerouting leaves behind: tracks that are too narrow, single
open connections, and pieces of the GND pour that no via can join. Used by route_pcb.py,
which holds the design rules. Where there is no way through, join_net() goes across other
nets' tracks and deletes them; route_pcb.repair() then joins those nets again.

A window of the board becomes a grid (two layers). Cells are blocked where copper
of the wanted width would break a rule; the cheapest path (length, bends, vias) is found
with Dijkstra's algorithm.
"""
import heapq
import math

import numpy as np
import pcbnew
from scipy.ndimage import binary_erosion

PITCH = 0.127                 # mm per cell: 1/20 of the pin pitch, and the grid starts on a pad of
                              # U1. So the middle between two pads, the only way through for a
                              # 0.4 mm track, is always a cell.
SPARE = 0.005                 # mm added to every clearance, for rounding
VIA_COST, BEND_COST = 40, 1   # in cells
PUSH_COST = 15                # per cell in the way of another net's track
F, B = LAYERS = (pcbnew.F_Cu, pcbnew.B_Cu)
STEPS = [(1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1)]
mm = pcbnew.ToMM


def xy(v):
    return mm(v.x), mm(v.y)


def chain(line):
    return [xy(line.CPoint(i)) for i in range(line.PointCount())]


def rings(poly):
    """All outlines and holes of a SHAPE_POLY_SET as point lists."""
    result = []
    for i in range(poly.OutlineCount()):
        result.append(chain(poly.Outline(i)))
        result += [chain(poly.Hole(i, h)) for h in range(poly.HoleCount(i))]
    return result


def segment_distance(x, y, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length2 = dx * dx + dy * dy
    t = np.clip(((x - a[0]) * dx + (y - a[1]) * dy) / length2, 0, 1) if length2 else 0
    return np.hypot(x - a[0] - t * dx, y - a[1] - t * dy)


def pad_outline(pad, layer):
    shape = pcbnew.SHAPE_POLY_SET()
    pad.TransformShapeToPolygon(shape, layer, 0, 5000, pcbnew.ERROR_OUTSIDE)
    return chain(shape.Outline(0))


class Window:
    """Part of the board as a grid. rules: route_pcb (clearances in mm)."""

    def __init__(self, board, rules, points, margin, pitch=PITCH):
        self.board, self.rules, self.pitch = board, rules, pitch
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        pin = xy(board.FindFootprintByReference("U1").FindPadByNumber("1").GetPosition())
        self.x0, self.y0 = (p - math.ceil((p - v + margin) / pitch) * pitch
                            for p, v in zip(pin, (min(xs), min(ys))))
        self.w = int((max(xs) + margin - self.x0) / self.pitch) + 1
        self.h = int((max(ys) + margin - self.y0) / self.pitch) + 1
        self.gx, self.gy = self.x0 + self.pitch * np.arange(self.w), self.y0 + self.pitch * np.arange(self.h)
        edge = pcbnew.SHAPE_POLY_SET()
        board.GetBoardPolygonOutlines(edge)
        self.edge = rings(edge)

    def cell(self, p):
        """(column, row) of a point, None outside the window."""
        i, j = round((p[0] - self.x0) / self.pitch), round((p[1] - self.y0) / self.pitch)
        return (i, j) if 0 <= i < self.w and 0 <= j < self.h else None

    def part(self, points, reach):
        """The cells around some points: (rows, columns) as slices."""
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        i1 = min(self.w, max(0, int((min(xs) - reach - self.x0) / self.pitch)))
        i2 = max(i1, min(self.w, int((max(xs) + reach - self.x0) / self.pitch) + 2))
        j1 = min(self.h, max(0, int((min(ys) - reach - self.y0) / self.pitch)))
        j2 = max(j1, min(self.h, int((max(ys) + reach - self.y0) / self.pitch) + 2))
        return slice(j1, j2), slice(i1, i2)

    def inside(self, polygons, rows=slice(None), columns=slice(None)):
        """Cells inside point lists (even-odd, so holes work)."""
        gx, gy = self.gx[columns], self.gy[rows]
        flips = np.zeros((len(gy), len(gx) + 1), int)
        for ring in polygons:
            a = np.array(ring)
            b = np.roll(a, -1, axis=0)
            for (x1, y1), (x2, y2) in zip(a, b):
                j1, j2 = np.searchsorted(gy, (min(y1, y2), max(y1, y2)))
                if j1 < j2:
                    at = x1 + (gy[j1:j2] - y1) * (x2 - x1) / (y2 - y1)
                    flips[np.arange(j1, j2), np.searchsorted(gx, at)] += 1
        return np.cumsum(flips, axis=1)[:, :-1] % 2 == 1

    def near(self, mask, a, b, reach):
        """Mark the cells closer than reach to the segment a-b."""
        rows, columns = self.part((a, b), reach)
        if mask[rows, columns].size:
            mask[rows, columns] |= segment_distance(self.gx[columns][None, :], self.gy[rows][:, None], a, b) < reach

    def near_polygon(self, mask, points, reach):
        rows, columns = self.part(points, reach)
        if mask[rows, columns].size:
            for a, b in zip(points, points[1:] + points[:1]):
                self.near(mask, a, b, reach)
            mask[rows, columns] |= self.inside([points], rows, columns)

    def blocked(self, net, radius, tracks=True):
        """Cells where copper of this net with this radius breaks a rule, per layer.
        tracks=False: leaving out the tracks of the other nets."""
        rules, extra = self.rules, radius + SPARE
        both = ~self.inside(self.edge)
        for ring in self.edge:
            for a, b in zip(ring, ring[1:] + ring[:1]):
                self.near(both, a, b, rules.EDGE_CLEARANCE + extra)
        masks = [both, both.copy()]
        for zone in self.board.Zones():
            if zone.GetIsRuleArea() and zone.GetDoNotAllowTracks():
                for layer, mask in zip(LAYERS, masks):
                    if zone.IsOnLayer(layer):
                        self.near_polygon(mask, chain(zone.Outline().Outline(0)), extra)
        for pad in self.board.GetPads():
            if pad.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH:
                for mask in masks:
                    self.near(mask, xy(pad.GetPosition()), xy(pad.GetPosition()),
                              mm(pad.GetDrillSize().x) / 2 + rules.HOLE_CLEARANCE + extra)
            elif pad.GetNetname() != net or not net:
                for layer, mask in zip(LAYERS, masks):
                    if not pad.IsOnLayer(layer):
                        continue
                    if pad.GetShape() == pcbnew.PAD_SHAPE_CIRCLE:
                        self.near(mask, xy(pad.GetPosition()), xy(pad.GetPosition()),
                                  mm(pad.GetSize().x) / 2 + rules.CLEARANCE + extra)
                    else:
                        self.near_polygon(mask, pad_outline(pad, layer), rules.CLEARANCE + extra)
        for t in self.board.GetTracks() if tracks else ():
            if t.GetNetname() != net:
                via = t.Type() == pcbnew.PCB_VIA_T
                for layer, mask in zip(LAYERS, masks):
                    if via or t.GetLayer() == layer:
                        width = t.GetWidth(layer) if via else t.GetWidth()
                        self.near(mask, xy(t.GetStart()), xy(t.GetEnd()), mm(width) / 2 + rules.CLEARANCE + extra)
        return np.array(masks)

    def no_via(self, net, spare=0.0, tracks=True):
        """Cells without room for a via (spare: mm more than the rules ask for); also not in
        the net's own pads or on its vias."""
        radius = self.rules.VIA_DIAMETER / 2
        mask = self.blocked(net, radius + spare, tracks).any(0)
        for zone in self.board.Zones():
            if zone.GetIsRuleArea() and zone.GetDoNotAllowVias():
                self.near_polygon(mask, chain(zone.Outline().Outline(0)), radius + SPARE)
        for pad in self.board.GetPads():
            if pad.GetNetname() == net:
                layer = F if pad.IsOnLayer(F) else B
                self.near_polygon(mask, pad_outline(pad, layer), radius + 0.1)
        for t in self.board.GetTracks():
            if t.GetNetname() == net and t.Type() == pcbnew.PCB_VIA_T:
                self.near(mask, xy(t.GetPosition()), xy(t.GetPosition()), 2 * radius + 0.02)
        return mask

    def path(self, blocked, no_via, sources, targets, extra=None):
        """Cheapest [(layer index, column, row)] from sources to targets (cell sets), or None.
        extra: added cost per cell."""
        size, w = self.w * self.h, self.w
        free = (~blocked).reshape(-1).tolist()
        extra = extra.reshape(-1).tolist() if extra is not None else [0] * (2 * size)
        via_ok = (~no_via).reshape(-1).tolist()
        goal = {n * size + j * w + i for n, i, j in targets}
        cost = {n * size + j * w + i: 0.0 for n, i, j in sources}
        queue = [(0.0, c, -1) for c in cost if free[c]]
        heapq.heapify(queue)
        parent, done = {}, set()
        while queue:
            c, at, heading = heapq.heappop(queue)
            if at in done:
                continue
            done.add(at)
            if at in goal:
                cells = [at]
                while at in parent:
                    at = parent[at]
                    cells.append(at)
                return [(k // size, k % size % w, k % size // w) for k in reversed(cells)]
            i, j = at % size % w, at % size // w
            for k, (di, dj) in enumerate(STEPS):
                turn = 0 if heading < 0 else min((heading - k) % 8, (k - heading) % 8)
                if turn > 2 or not (0 <= i + di < w and 0 <= j + dj < self.h):
                    continue
                to = at + di + dj * w
                new = c + math.hypot(di, dj) + turn * BEND_COST + extra[to]
                if free[to] and to not in done and new < cost.get(to, 1e9):
                    cost[to], parent[to] = new, at
                    heapq.heappush(queue, (new, to, k))
            to = (at + size) % (2 * size)
            if via_ok[at % size] and free[to] and to not in done and c + VIA_COST < cost.get(to, 1e9):
                cost[to], parent[to] = c + VIA_COST, at
                heapq.heappush(queue, (c + VIA_COST, to, -1))
        return None

    def draw(self, cells, net, width, first=None, last=None):
        """Path -> tracks and vias on the board. first, last: exact end points."""
        points = [(n, self.x0 + self.pitch * i, self.y0 + self.pitch * j) for n, i, j in cells]
        if first:
            points[0] = (points[0][0], *first)
        if last:
            points[-1] = (points[-1][0], *last)
        k = 0
        while k < len(cells) - 1:
            m = k + 1
            step = tuple(q - p for p, q in zip(cells[k], cells[m]))
            if step[0]:
                self.rules.add_via(self.board, *points[k][1:], net)
            else:
                while m + 1 < len(cells) and tuple(q - p for p, q in zip(cells[m], cells[m + 1])) == step:
                    m += 1
                self.rules.add_track(self.board, net, LAYERS[points[k][0]], width, points[k][1:], points[m][1:])
            k = m


# ── Tracks of a signal ──
def net_groups(board, net, without=None):
    """The net's pads and tracks (but for one) as groups that are joined."""
    items = [t for t in board.GetTracks() if t.GetNetname() == net and t.m_Uuid.AsString() != without] + \
            [p for p in board.GetPads() if p.GetNetname() == net]
    parent = list(range(len(items)))

    def find(i):
        while parent[i] != i:
            i = parent[i]
        return i
    for i, a in enumerate(items):
        for j in range(i):
            if find(i) != find(j) and any(
                    a.IsOnLayer(n) and items[j].IsOnLayer(n) and
                    a.GetEffectiveShape(n).Collide(items[j].GetEffectiveShape(n), 0) for n in LAYERS):
                parent[find(i)] = find(j)
    groups = {}
    for i, item in enumerate(items):
        groups.setdefault(find(i), []).append(item)
    return list(groups.values())


def anchors(group):
    """[(layer index, point)] where a new track may start: pad centres and along tracks."""
    result = []
    for item in group:
        a, b = (xy(item.GetPosition()),) * 2 if item.Type() == pcbnew.PCB_PAD_T else \
            (xy(item.GetStart()), xy(item.GetEnd()))
        n = max(1, int(math.dist(a, b) / 0.3))
        result += [(k, (a[0] + (b[0] - a[0]) * m / n, a[1] + (b[1] - a[1]) * m / n))
                   for k, layer in enumerate(LAYERS) if item.IsOnLayer(layer) for m in range(n + 1)]
    return result


def loose_ends(board, net):
    """The net's tracks with an end, and vias with a side, that joins nothing on its centre."""
    pads = [p for p in board.GetPads() if p.GetNetname() == net]
    tracks = [t for t in board.GetTracks() if t.GetNetname() == net]

    def joined(t, p, layer):
        for o in tracks + pads:
            if o is t or not o.IsOnLayer(layer):
                continue
            if o.Type() == pcbnew.PCB_PAD_T:
                if o.GetEffectiveShape(layer).Collide(p, 0):
                    return True
            elif pcbnew.SEG(o.GetStart(), o.GetEnd()).Distance(p) < pcbnew.FromMM(0.02):
                return True
        return False
    return [t for t in tracks if not all(
        joined(t, p, layer)
        for layer in (LAYERS if t.Type() == pcbnew.PCB_VIA_T else (t.GetLayer(),))
        for p in (t.GetStart(), t.GetEnd()))]


def prune(board, net):
    """Delete tracks and vias that end nowhere, unless the net's pads need them."""
    def parts(without=None):
        return sum(any(i.Type() == pcbnew.PCB_PAD_T for i in g) for g in net_groups(board, net, without))
    needed = set()
    while True:
        loose = [t for t in loose_ends(board, net) if t.m_Uuid.AsString() not in needed]
        if not loose:
            return
        t = min(loose, key=lambda t: t.GetLength())
        name = t.m_Uuid.AsString()
        if parts(name) > parts():
            needed.add(name)
        else:
            board.Delete(t)


def clear_way(board, rules, net):
    """Delete the other nets' tracks that are too close to this net's."""
    mine = [t for t in board.GetTracks() if t.GetNetname() == net]
    reach = pcbnew.FromMM(rules.CLEARANCE)
    for t in [t for t in board.GetTracks() if t.GetNetname() != net]:
        if any(t.IsOnLayer(n) and m.IsOnLayer(n) and
               t.GetEffectiveShape(n).Collide(m.GetEffectiveShape(n), reach) for m in mine for n in LAYERS):
            board.Delete(t)


def join_net(board, rules, net, widths, push=False, margin=10.0):
    """Join the groups of a net with new tracks, the widest that fits. True when it is one.
    push: across the tracks of other nets, which are deleted."""
    groups = net_groups(board, net)
    while len(groups) > 1:
        small = min(groups, key=lambda g: len(anchors(g)))
        mine = anchors(small)
        others = [a for g in groups if g is not small for a in anchors(g)]
        near = min(((p, q) for _, p in mine for _, q in others), key=lambda pq: math.dist(*pq))
        window = Window(board, rules, near, margin)
        ends = []
        for side in (mine, others):
            ends.append({(k, *window.cell(p)): p for k, p in side if window.cell(p)})
        no_via = window.no_via(net, tracks=not push)
        for width in widths:
            blocked = window.blocked(net, width / 2, tracks=not push)
            extra = PUSH_COST * window.blocked(net, width / 2) if push else None
            cells = window.path(blocked, no_via, *ends, extra)
            if cells:
                window.draw(cells, net, width, ends[0][cells[0]], ends[1][cells[-1]])
                if push:
                    clear_way(board, rules, net)
                break
        else:
            return False
        groups = net_groups(board, net)
    prune(board, net)
    return True


# ── Pieces of the pour ──
def join_pour(board, rules, net, layer, start, main, margin=8.0):
    """Track from a piece of the pour (SHAPE_POLY_SET) or a pad to the main part of the pour,
    given as [(layer, SHAPE_POLY_SET)]. True when there is one."""
    width = rules.SIGNAL_WIDTH
    if isinstance(start, pcbnew.PAD):
        points = [xy(start.GetPosition())]
    else:
        box = start.BBox()
        points = [xy(box.GetOrigin()), xy(box.GetEnd())]
    window = Window(board, rules, points, margin, 2 * PITCH)
    core = np.ones((3, 3), bool)

    def cells(k, mask):
        return {(k, int(i), int(j)) for j, i in zip(*np.nonzero(mask))}
    k = LAYERS.index(layer)
    if isinstance(start, pcbnew.PAD):
        sources = {(k, *window.cell(points[0]))}
    else:
        area = window.inside(rings(start))
        sources = cells(k, binary_erosion(area, core)) or cells(k, area)
    targets = set()
    for n, side in enumerate(LAYERS):
        area = window.inside([r for l, poly in main if l == side for r in rings(poly)])
        targets |= cells(n, binary_erosion(area, core))
    path = window.path(window.blocked(net, width / 2), window.no_via(net), sources, targets)
    if path:
        window.draw(path, net, width)
    return bool(path)

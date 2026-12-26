#!/usr/bin/env python3
"""両用基板が、右手（F 面が上）と左手（裏返して B 面が上）の両方で成り立つかの確かめ（読むだけ）。
生成器（gen_pcb_roba.py・route_pcb.py）の関数は使わない。比べる相手は、旧基板 roBa_R / roBa_L、
marbastlib の Choc V2 ソケット（reference/marbastlib）、SuperMini の 26 個の穴の実測
（reference/supermini）と下に書いたピンの表、USB Type-C の規格、KiCad 付属の MSK12C02 と
JST PH の足型、回路図のネットリスト、下に書いた部品の寸法。
  1. キー: 中心（右 = 旧右基板、左 = 旧左基板の 20 キー）、向き、行と列
  2. ソケット: 穴とパッドが、ソケット側から見て marbastlib の足型に合うか。ソケットの端子がパッド 1 に全部載るか
     （SW1 の F 面だけは、U1 から離すためにパッドの外側の端が SW1_TRIM 短い）
  3. ダイオード: 両面とも パッド 1 = カソード = ROW、印の向き
  4. 電池: 両面とも、付ける面から見て挿し口を上にしたとき、パッド 1（JST の 1 番 = ＋）が KiCad の JST PH の足型と
     同じ側か（旧基板とは逆になる）。パッドの番号・ネット・＋ と − の印。電源スイッチのパッド・端子・レバー
  5. マイコン: 両手とも部品面が上で、基板にじかに付ける。各面のパッドが番号・位置・ネットともモジュールの穴に合うか、
     穴の輪を受けて外へ出ているか、ほかの部品のパッドから U1_OTHERS 以上離れているか、モジュールの下にむき出しの銅とビアがないか、
     モジュールの裏の充電電流用パッド（R7）の下に、その面の銅が塗膜の下も含めて何もないか、全面が基板に載るか、
     USB のプラグが奥まで入るか、USB の殻と足の下に基板がない（切り欠き）か、キャップ・RSW1・C1・J2 に当たらないか。J2 のケーブルの出口
  6. センサ・コンデンサ・リセット・アンテナ・線幅・文字・長穴
  7. 部品どうしの当たり: 左右それぞれ、上の面と下の面で、一番せまいすき間
  8. 後付けの MOSFET（Q1・R1・JP1、全部 B 面）: 足型の向き、つなぎ方、
     付ける・付けない と SW21 の入・切 の全部の組み合わせで電池がショートしないこと
  9. 取り付け穴（H1〜H6）のまわりの銅と、めっき穴の輪の幅
  7 にも: 取り付け穴 2.2 mm × 6（めっきなし）に M2 のねじが通ること、各面の「反対の面にソケットとダイオード」の
     文字がパッド・穴・外形・ほかの文字・ソケットにかからないこと
使い方: python3 -B check_reversible.py [基板のパス]   （NG があれば終了コード 1）
書き方は電装の logger-ext/verify.py（OK / NG の行、最後に全体の合否）にそろえた。
"""
import math
import os
import re
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
import pcbnew

HERE = os.path.dirname(os.path.abspath(__file__))
PCB = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "roba_supermini.kicad_pcb")
SCH = os.path.join(HERE, "roba_supermini.kicad_sch")
OLD = os.path.join(HERE, "custom36_roba")
F, B = pcbnew.F_Cu, pcbnew.B_Cu
mm = pcbnew.ToMM
ok_all = True

KICAD_FP = "/usr/share/kicad/footprints"
# Choc の端子の位置（スイッチの上から見て。marbastlib の SW_choc_v1+v2_1u と Kailh PG1350/PG1353 で共通）
CHOC_PINS = [(-5.0, 3.8), (0.0, 5.9)]
KEY_TURN = 180          # 足型の向き: 参照の足型はソケットが下（y 正）、この基板は上
MIN_GAP = 0.2           # 部品どうしのすき間の下限
# モジュールの基板データのネット名 -> 回路図の U1 のピン名（同じ名前の物は書かない）
SM_NAMES = {"TXD": "P0.06", "RXD": "P0.08", "EXTVCC": "VCC", "RESET": "RST", "VBAT": "BATIN"}
# JLCPCB の下限（jlcpcb.com/capabilities/pcb-capabilities、2 層 1 oz）
JLC_RING, JLC_EDGE = 0.18, 0.2           # めっき穴の輪（推奨 0.25）、銅から外形
HOLE_KEEPOUT = 4.25                      # 取り付け穴の中心から銅まで（ナット・スペーサー・ねじ頭が塗膜を傷つけても触れない距離）
# 取り付け穴（M2 のねじ）: 穴の直径と数、頭と軸の太さ + 余裕。基板の面でのスイッチ本体と、縁の高さのスイッチ（ひさし）
MOUNT_DIA, MOUNT_COUNT, M2_HEAD, M2_SHAFT, SCREW_PLAY = 2.2, 6, 4.0, 2.0, 0.4
SWITCH_AT_PCB, SWITCH_RIM = 13.95, 15.0
LIVE = ("/BATT", "/BATIN", "/SWON", "/GATE", "VCC")
# SuperMini の穴（部品面が上、USB が上。USB の側から順に、番号とピン名）。並びは実測の reference/supermini/pins.csv と照らし合わせる。
# 番号は回路図のピン番号。生成器の表は使わない
SM_LEFT = [("25", "GND"), ("1", "P0.06"), ("2", "P0.08"), ("3", "GND"), ("4", "GND"), ("5", "P0.17"), ("6", "P0.20"), ("7", "P0.22"),
           ("8", "P0.24"), ("9", "P1.00"), ("10", "P0.11"), ("11", "P1.04"), ("12", "P1.06")]
SM_RIGHT = [("26", "BATIN"), ("24", "BATIN"), ("23", "GND"), ("22", "RST"), ("21", "VCC"), ("20", "P0.31"), ("19", "P0.29"), ("18", "P0.02"),
            ("17", "P1.15"), ("16", "P1.13"), ("15", "P1.11"), ("14", "P0.10"), ("13", "P0.09")]
# モジュールの寸法。穴の列の間隔、穴の輪の直径、列の中心から長い辺まで。1 番ピンの中心から USB 側の端 / USB の先、12 番から反対の端
# （github.com/Silico-Biomancer/supermini-nrf52840-kicad）。SM_HALF は当たりを見るときの半幅
SM_COLUMNS, SM_RING, SM_LONG_EDGE = 15.24, 1.6, 1.28
SM_PCB, SM_USB, SM_END, SM_HALF = 4.03, 4.55, 1.05, 9.02
PAD_OUT, PAD_GAP = (0.5, 1.0), 0.5       # パッドがモジュールの長い辺から外へ出る長さ、U1 のパッドどうしの間
U1_OTHERS = 0.4                          # U1 のパッドから、ほかの部品のパッドまで（手はんだのブリッジが届かないように）
# ソケットの端子（marbastlib の F.Fab の外形。参照の足型の座標、mm）: パッド 1 の側。SW1 の F 面のパッド 1 だけは幅が SW1_TRIM 狭い
TERMINAL_1 = (7.25, 2.775, 9.104, 4.725)
CHOC_PAD_W, SW1_TRIM = 2.65, 0.3
# モジュールの裏のむき出しのパッド R7.1（充電 IC の PROG）と R7.2。部品面が上・USB が上で、x は中心線から右が +、y は 25・26 番の段から
# （github.com/sasodoma/nRF52840-ProMicro の promicro.kicad_pcb を読んだ値。x 方向 0.95・y 方向 0.8 mm）
CHARGE_PADS = (("R7.1", 4.19, 8.95), ("R7.2", 4.19, 10.60))
CHARGE_PAD_W, CHARGE_PAD_H = 0.95, 0.8
CHARGE_ROOM = 0.35                       # パッドから銅まで（モジュールの置きずれ 0.15 込み）
CAP_ROOM = 0.8                           # モジュールの端から SW16 のキャップまで
J2_ROOM, CABLE = 0.5, 8.0                # J2 からモジュールの外形まで、J2 の口の前の空き
# ケーブルのプラグの樹脂: 幅 12.35 以下 × 厚さ 6.5 以下。金属の先から樹脂まで 6.65 ± 0.10、受け口の奥行きは参考値 6.20
# （USB Type-C Cable and Connector Specification R2.0、図 3-1 と 3-3、usb.org）。奥まで挿すと樹脂の面は USB の先から
# 0.45 mm 手前で止まる計算。ここでは一番きびしく、USB の先に当たる所まで来るとする
PLUG_HALF, PLUG_THICK, PLUG_LONG = 12.35 / 2, 6.5, 35
SHELL_HIGH = 3.2                         # USB の金属の高さ。モジュールの基板の上に載る
PAD2_TRIM = 0.2                          # SW21 のパッド 2 の外側の端を短くした分（gen_pcb_roba.py と同じ）
# USB-C の金属の殻（GND）は底がモジュールの裏と面一で、殻と足 4 本のはんだも裏に出る。どれだけ出るか、基板の厚さも
# 測れないので、その真下には基板を置かない（切り欠き）。
# 図面 918-418K2024S40000（LCSC C168688）、足と殻の先は github.com/sasodoma/nRF52840-ProMicro の写真と一致。
# 中心線からの x、25・26 番の穴の列から外へ SHELL_TIP の所が殻の先。足の y は先から
SHELL_HALF, SHELL_LONG, SHELL_TIP = 4.47, 6.5, 2.01
FOOT_X, FOOT_Y, FOOT_W, FOOT_LONG = 5.54, (2.09, 6.09), 1.2, (2.4, 2.0)
SHELL_ROOM = 0.33                        # 殻と足から基板まで: 外形公差 0.2 + 置きずれ 0.15 をほぼ見込む
# 切り欠き（設計値。生成器の定数は使わない）: 中心線から ±NOTCH_HALF、25・26 番の段から NOTCH_DEPTH まで。
# その横の 6 個のパッド（25・1・2・26・24・23）だけは、内側の端を穴の輪（直径 1.0 + NOTCH_RING_PLAY）まで短くし、
# 縁から NOTCH_PAD_EDGE まで寄せてよい。
NOTCH_HALF, NOTCH_DEPTH = 6.5, 5.95
NOTCH_PADS = ("25", "1", "2", "26", "24", "23")
NOTCH_RING_PLAY, HOLE_DIA = 0.15, 1.0
EDGE_ROOM, NOTCH_PAD_EDGE = 0.5, 0.45
CUT_TOL, PLACE_PLAY = 0.2, 0.15          # 外形の公差（JLCPCB ± 0.2）、モジュールを手で置くときのずれ


def check(cond, msg):
    global ok_all
    print(("OK  " if cond else "NG  ") + msg)
    ok_all &= bool(cond)


def report(bad, msg):
    """bad = 合わない物の一覧"""
    check(not bad, msg + ("" if not bad else f" … 合わない物 {len(bad)}: {bad[:4]}"))


class View:
    """基板を、上になる面から見た座標（x 右、y 下）。左手は左右が逆になる。"""
    def __init__(self, hand):
        self.hand = hand
        self.sx = 1 if hand == "右" else -1
        self.lower = B if hand == "右" else F          # ソケット・ダイオード・電池の面
        self.lower_silk = pcbnew.B_SilkS if hand == "右" else pcbnew.F_SilkS

    def pt(self, v):
        return self.sx * mm(v.x), mm(v.y)

    def rot(self, deg):
        return self.sx * deg


def turn(x, y, deg):
    """画面で反時計回りに deg だけ回す（y 下）"""
    a = math.radians(deg)
    return x * math.cos(a) + y * math.sin(a), -x * math.sin(a) + y * math.cos(a)


def local(view, fp, v, centre=None):
    """部品の中心から見た位置。部品の回転を戻す"""
    cx, cy = view.pt(centre if centre is not None else fp.GetPosition())
    x, y = view.pt(v)
    return turn(x - cx, y - cy, -view.rot(fp.GetOrientationDegrees()))


def key_centre(fp):
    """真ん中の穴の中心"""
    big = max((p for p in fp.Pads() if p.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH
               and p.GetDrillSize().x == p.GetDrillSize().y), key=lambda p: p.GetDrillSize().x)
    return big.GetPosition()


def netlist():
    """{(部品, ピン番号): (ネット, ピンの名前)}"""
    out = os.path.join(tempfile.mkdtemp(), "n.net")
    subprocess.run(["kicad-cli", "sch", "export", "netlist", "-o", out, SCH], check=True, capture_output=True)
    s = open(out, encoding="utf-8").read()
    N = {}
    for blk in s[s.index("(nets"):].split("(net (code")[1:]:
        name = re.search(r'\(name "([^"]*)"', blk).group(1)
        for r, p, f in re.findall(r'\(node \(ref "([^"]+)"\) \(pin "([^"]+)"\)(?: \(pinfunction "([^"]*)"\))?', blk):
            N[(r, p)] = (name, f)
    return N


def nets_of(fp, layer=None):
    return {p.GetNumber(): p.GetNetname() for p in fp.Pads()
            if p.GetNumber() and (layer is None or p.IsOnLayer(layer))}


def same_net(name, want):
    if want is None or want.startswith("unconnected-"):
        return name == "" or name.startswith("unconnected-")
    return name == want


def box(x1, y1, x2, y2):
    return [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]


def circle(x, y, r):
    return [(x + r * math.cos(k * math.pi / 12), y + r * math.sin(k * math.pi / 12)) for k in range(24)]


def gap(p, q):
    """凸多角形どうしの距離。重なれば負（重なりの深さ）"""
    deep = -1e9
    for a in (p, q):
        for (x1, y1), (x2, y2) in zip(a, a[1:] + a[:1]):
            n = math.hypot(x2 - x1, y2 - y1)
            u, v = (y2 - y1) / n, (x1 - x2) / n
            pp, qq = [u * x + v * y for x, y in p], [u * x + v * y for x, y in q]
            deep = max(deep, min(qq) - max(pp), min(pp) - max(qq))
    if deep <= 0:
        return deep

    def near(pt, a, c):
        dx, dy = c[0] - a[0], c[1] - a[1]
        t = max(0, min(1, ((pt[0] - a[0]) * dx + (pt[1] - a[1]) * dy) / (dx * dx + dy * dy)))
        return math.dist(pt, (a[0] + t * dx, a[1] + t * dy))
    return min(near(pt, a, c) for m, n in ((p, q), (q, p)) for pt in m for a, c in zip(n, n[1:] + n[:1]))


def edge_gap(board, pad):
    """パッドの銅から基板の縁まで"""
    line, shape = board.Outline(0), pcbnew.SHAPE_POLY_SET()
    pad.TransformShapeToPolygon(shape, F, 0, 5000, pcbnew.ERROR_OUTSIDE)
    pts = [shape.Outline(0).CPoint(i) for i in range(shape.Outline(0).PointCount())]
    return mm(min(line.CSegment(i).Distance(p) for i in range(line.SegmentCount()) for p in pts))


def polygon(shape_poly):
    line = shape_poly.Outline(0)
    pts = [(mm(line.CPoint(i).x), mm(line.CPoint(i).y)) for i in range(line.PointCount())]
    return [p for i, p in enumerate(pts) if math.dist(p, pts[i - 1]) > 1e-6]        # 重なった点は除く


def pad_shape(pad, layer):
    q = pcbnew.SHAPE_POLY_SET()
    pad.TransformShapeToPolygon(q, layer, 0, 2000, pcbnew.ERROR_INSIDE)
    return polygon(q)


def sits(p, area):
    """点が凸多角形の中か（縁から 1 µm までは中とみなす）"""
    side = [(x2 - x1) * (p[1] - y1) - (y2 - y1) * (p[0] - x1) for (x1, y1), (x2, y2) in zip(area, area[1:] + area[:1])]
    return min(side) >= -0.005 or max(side) <= 0.005


def module_place(u1, face):
    """その面のパッドから、モジュールの中心の x と 1 番ピンの y（基板の座標）。左右の列のパッドの内側の端の真ん中"""
    boxes = {p.GetNumber(): p.GetBoundingBox() for p in u1.Pads() if p.IsOnLayer(face)}
    middle = sum(mm(b.GetCenter().x) for b in boxes.values()) / len(boxes)
    inner = [max(mm(b.GetRight()) for b in boxes.values() if mm(b.GetCenter().x) < middle),
             min(mm(b.GetLeft()) for b in boxes.values() if mm(b.GetCenter().x) > middle)]
    return sum(inner) / 2, mm(boxes["1"].GetCenter().y)


def module_area(x, y1, more=0.0):
    """モジュールの外形（基板の座標）"""
    return box(x - SM_HALF - more, y1 - SM_PCB - more, x + SM_HALF + more, y1 + 11 * 2.54 + SM_END + more)


def supermini(b, part, keys, N, board):
    """== 5. SuperMini: 両手とも部品面が上、基板にじかに付ける"""
    print("== 5. SuperMini（両手とも部品面が上。モジュールの穴の下の SMD パッド）")
    u1 = part["U1"]
    # 照合先の表: 部品面から見た実測の穴（pins.csv）と、番号つきの表が同じか
    with open(f"{HERE}/reference/supermini/pins.csv", encoding="utf-8") as f:
        rows = [r.strip().split(",") for r in f if not r.startswith("#")]
    x_mid, y_top = sum(float(r[2]) for r in rows) / len(rows), min(float(r[3]) for r in rows)
    real = {(round(float(r[2]) - x_mid, 2), round(float(r[3]) - y_top, 2)): SM_NAMES.get(r[5], r[5]) for r in rows}
    module = {n: (s * SM_COLUMNS / 2, 2.54 * k, name) for s, column in ((-1, SM_LEFT), (1, SM_RIGHT)) for k, (n, name) in enumerate(column)}
    check(len(real) == 26 and real == {(round(x, 2), round(y, 2)): name for x, y, name in module.values()},
          "照合に使う表（26 個の穴の番号・位置・名前）が、モジュールの実測 reference/supermini/pins.csv と一致")
    want = {n: None for n in module}
    for (r, p), (net, fn) in N.items():
        if r == "U1" and p in module:
            want[p] = net
            if (fn, module[p][2]) not in (("B-", "GND"), ("B+", "BATIN")) and fn != module[p][2]:
                want[p] = f"回路図のピン名は {fn}"
    report([(p, want[p]) for p, net in (("24", "/BATIN"), ("26", "/BATIN"), ("25", "GND"), ("3", "GND"), ("4", "GND"), ("23", "GND"), ("21", "VCC"), ("22", "/RST"))
            if want[p] != net], "回路図の電源のピン: 24・26 = BATIN、25・3・4・23 = GND、21 = VCC、22 = RST")

    def compare(view, face, flip=1):
        """その面から見て、部品面が上のモジュールを置く。パッドの番号・ネットが合わない穴と、置いた場所。flip = -1 は裏返しに置いた場合"""
        x0, y1 = module_place(u1, face)
        pads = [(p, pad_shape(p, face)) for p in u1.Pads() if p.IsOnLayer(face)]
        bad, found = [], {}
        for n, (dx, dy, name) in module.items():
            x, y = x0 + view.sx * flip * dx, y1 - 2.54 + dy
            hit = [(p, q) for p, q in pads if sits((x, y), q)]
            if len(hit) != 1 or hit[0][0].GetNumber() != n or not same_net(hit[0][0].GetNetname(), want[n]) \
                    or abs(mm(hit[0][0].GetPosition().y) - y) > 0.02:
                bad.append((n, name, [(p.GetNumber(), p.GetNetname()) for p, _ in hit]))
            else:
                found[n] = (*hit[0], x, y)
        return bad, found, (x0, y1), pads
    places = {}
    for view, up in ((View("右"), F), (View("左"), B)):
        hand, side = view.hand, b.GetLayerName(up)[0]
        bad, found, places[hand], pads = compare(view, up)
        report(bad + ([] if len(pads) == 26 else [("数", len(pads))]),
               f"{hand}手: {side} 面が上、部品面が上、USB が上で、{side} 面の 26 個のパッドの番号・位置・ネットがモジュールの穴と一致")
        wrong = compare(view, up, -1)[0]
        check(len(wrong) == 26, f"（この確かめが効くことの確認）モジュールを裏返しに置くと {len(wrong)} 個が合わない")
        short, out = [], []
        for n, (p, q, x, y) in found.items():
            ring = HOLE_DIA / 2 + NOTCH_RING_PLAY if n in NOTCH_PADS else SM_RING / 2
            rim = [(x + ring * math.cos(k * math.pi / 18), y + ring * math.sin(k * math.pi / 18)) for k in range(36)]
            if not all(sits(r, q) for r in rim):
                short.append(n)
            away = 1 if x > places[hand][0] else -1
            reach = max(away * (qx - x) for qx, _ in q) - SM_LONG_EDGE
            out.append((round(reach, 3), n))
        report(short + [n for n in module if n not in found], f"{hand}手: 穴の輪（直径 {SM_RING} mm）が全部パッドの中。切り欠きの横の 6 個だけ 直径 {HOLE_DIA} の穴 + {NOTCH_RING_PLAY} がパッドの中")
        check(out and min(out)[0] >= PAD_OUT[0] - 0.0005 and max(out)[0] <= PAD_OUT[1] + 0.0005,
              f"{hand}手: パッドがモジュールの長い辺から外へ {min(out)[0] if out else 0:.2f}〜{max(out)[0] if out else 0:.2f} mm（{PAD_OUT[0]}〜{PAD_OUT[1]}）")
        close = min((gap(q, r), f"{p.GetNumber()}/{o.GetNumber()}") for i, (p, q) in enumerate(pads) for o, r in pads[i + 1:])
        others = min((gap(q, pad_shape(o, up)), f"{p.GetNumber()} {p.GetNetname() or '空き'} / {o.GetParentFootprint().GetReference()}.{o.GetNumber()} {o.GetNetname()}")
                     for p, q in pads for o in b.GetPads()
                     if o.GetParentFootprint().GetReference() != "U1" and o.IsOnLayer(up) and o.GetAttribute() != pcbnew.PAD_ATTRIB_NPTH
                     and (o.GetPosition() - p.GetPosition()).EuclideanNorm() < pcbnew.FromMM(8))
        check(close[0] >= PAD_GAP and others[0] >= U1_OTHERS, f"{hand}手: U1 のパッドどうし {close[0]:.2f} mm（{close[1]}。{PAD_GAP} 以上）、ほかの部品のパッドまで {others[0]:.2f} mm（{others[1]}。{U1_OTHERS} 以上）")
        edges = [(edge_gap(board, p), p.GetNumber()) for p, _ in pads]
        near_notch = min(e for e in edges if e[1] in NOTCH_PADS)
        elsewhere = min(e for e in edges if e[1] not in NOTCH_PADS)
        check(near_notch[0] >= NOTCH_PAD_EDGE - 0.0005 and elsewhere[0] >= EDGE_ROOM - 0.0005,
              f"{hand}手: U1 の銅から基板の縁まで 切り欠きの横の 6 個 {near_notch[0]:.2f} mm（{near_notch[1]}。{NOTCH_PAD_EDGE} 以上）、"
              f"ほか {elsewhere[0]:.2f} mm（{elsewhere[1]}。{EDGE_ROOM} 以上）。JLCPCB の下限 {JLC_EDGE}")
    (xr, yr), (xl, yl) = places["右"], places["左"]
    check(math.dist((xr, yr), (xl, yl)) < 0.01, f"モジュールの場所が両面で同じ（中心の x {xr:.3f}・1 番ピンの y {yr:.3f}）")
    report([p.GetNumber() for p in u1.Pads() if p.HasHole() or p.IsOnLayer(pcbnew.F_Paste) or p.IsOnLayer(pcbnew.B_Paste)
            or not p.IsOnLayer(pcbnew.F_Mask if p.IsOnLayer(F) else pcbnew.B_Mask)], "U1 のパッドは穴なし、塗膜の窓あり、ペーストなし（手はんだ）")

    # ---- モジュールの下
    body = {"右": module_area(xr, yr), "左": module_area(xl, yl)}
    for hand, face, mask in (("右", F, pcbnew.F_Mask), ("左", B, pcbnew.B_Mask)):
        bare = [f"{p.GetParentFootprint().GetReference()}.{p.GetNumber() or '固定用'}" for p in b.GetPads()
                if p.GetParentFootprint().GetReference() != "U1" and p.IsOnLayer(mask) and p.GetAttribute() != pcbnew.PAD_ATTRIB_NPTH
                and gap(pad_shape(p, face), body[hand]) < MIN_GAP]
        for f in [*b.GetFootprints(), b]:                # 塗膜の窓になる図形
            for g in (f.GraphicalItems() if f is not b else b.GetDrawings()):
                if g.GetLayer() == mask:
                    c = g.GetBoundingBox()
                    if gap(box(mm(c.GetLeft()), mm(c.GetTop()), mm(c.GetRight()), mm(c.GetBottom())), body[hand]) < MIN_GAP:
                        bare.append("塗膜の窓")
        report(sorted(set(bare)), f"{hand}手: モジュールの下（まわり {MIN_GAP} mm も）に、U1 のパッド以外のむき出しの銅なし")
    charge_pads(b, places)
    vias = [t for t in b.GetTracks() if t.GetClass() == "PCB_VIA"]
    windows = [(p, layer) for p in b.GetPads() for layer, mask in ((F, pcbnew.F_Mask), (B, pcbnew.B_Mask)) if p.IsOnLayer(mask) and p.IsOnLayer(layer)]
    bare = [("塗膜なし", v.GetNetname()) for v in vias if not (v.IsTented(pcbnew.F_Mask) and v.IsTented(pcbnew.B_Mask))]
    for p, layer in windows:
        bare += [(f"{p.GetParentFootprint().GetReference()}.{p.GetNumber()} の窓の中", v.GetNetname()) for v in vias
                 if (v.GetPosition() - p.GetPosition()).EuclideanNorm() < pcbnew.FromMM(4)
                 and p.GetEffectiveShape(layer).Collide(v.GetEffectiveShape(layer), 0)]
    report(bare, f"ビア {len(vias)} 個が全部、両面とも塗膜で覆われる（パッドの窓にもかからない）")
    under = [v.GetNetname() for v in vias if gap(circle(mm(v.GetPosition().x), mm(v.GetPosition().y), mm(v.GetWidth(F)) / 2), body["右"]) < 0]
    report(under, "モジュールの真下にビアなし")

    # ---- 基板に載るか、プラグ
    line = board.Outline(0)
    rim = [line.CSegment(i) for i in range(line.SegmentCount())]

    def solid(x, y):
        return board.Contains(pcbnew.VECTOR2I(pcbnew.FromMM(x), pcbnew.FromMM(y)))
    x1, y1 = body["右"][0]
    x2, y2 = body["右"][2]
    off = [(round(x1 + (x2 - x1) * i / 36, 1), round(y1 + (y2 - y1) * k / 66, 1)) for i in range(37) for k in range(67)
           if not solid(min(max(x1 + (x2 - x1) * i / 36, x1 + 0.005), x2 - 0.005), min(max(y1 + (y2 - y1) * k / 66, y1 + 0.005), y2 - 0.005))]
    holes = [p.GetParentFootprint().GetReference() for p in b.GetPads() if p.HasHole()
             and gap(circle(mm(p.GetPosition().x), mm(p.GetPosition().y), mm(p.GetDrillSize().x) / 2), body["右"]) < 0]
    notch = lambda p: abs(p[0] - xr) <= NOTCH_HALF + 0.05 and p[1] <= yr - 2.54 + NOTCH_DEPTH + 0.05
    report([p for p in off if not notch(p)] + holes,
           f"モジュールは切り欠き（中心線から ±{NOTCH_HALF}、25・26 番の段から {NOTCH_DEPTH} mm まで）以外は全部が基板に載る（下に穴もない）。切り欠きの中の載らない格子点 {sum(map(notch, off))} 個")
    tip = yr - SM_USB                                       # USB の受け口の先
    top = mm(line.BBox().GetTop())
    xs = [xr + d for d in (k * 0.25 for k in range(-int(SM_HALF / 0.25) + 1, int(SM_HALF / 0.25))) if abs(d) > NOTCH_HALF + 0.5]
    level = []
    for x in xs:                                            # 切り欠きの外（角の R の分 0.5 も除く）で、上から見て最初の基板
        y = tip - 1.0
        while not solid(x, y) and y < tip + 3.0:
            y += 0.01
        level.append(y)
    check(top - tip >= CUT_TOL and level and max(level) - min(level) < 0.03,
          f"基板の上の縁は切り欠きの外ではモジュールの幅でまっすぐ（{len(level)} 点、ばらつき {max(level) - min(level):.3f}）。USB の先より {top - tip:.2f} mm 内側（公差 {CUT_TOL} が悪い向きでも外へ出ない）、モジュールの基板の端より {yr - SM_PCB - top:.2f} mm 外")
    plug = box(xr - PLUG_HALF, tip - PLUG_LONG, xr + PLUG_HALF, tip)
    room = min([gap(plug, [(mm(s.A.x), mm(s.A.y)), (mm(s.B.x), mm(s.B.y)), (mm(s.B.x) + 1e-4, mm(s.B.y) + 1e-4)]) for s in rim])
    into = any(solid(x, y) for x in (xr - PLUG_HALF, xr, xr + PLUG_HALF) for y in (tip, tip - 1, tip - PLUG_LONG))
    check(room >= CUT_TOL + PLACE_PLAY and not into,
          f"ケーブルのプラグの樹脂（幅 {2 * PLUG_HALF:.2f} × 厚さ {PLUG_THICK} mm）を USB の先まで奥へ入れても、基板まで {room:.2f} mm（公差 + ずれ {CUT_TOL + PLACE_PLAY:.2f} 以上）")
    # 殻と足 4 本の真下に基板がない。実際の外形（角の R も）から、殻と足の形（置きずれ分をまだ足さない）までの距離
    y0 = yr - 2.54
    sy = y0 - SHELL_TIP
    shapes = [("殻", box(xr - SHELL_HALF, sy, xr + SHELL_HALF, sy + SHELL_LONG))]
    for side, name in ((-1, "左"), (1, "右")):
        for k, (fy, length) in enumerate(zip(FOOT_Y, FOOT_LONG)):
            shapes.append((f"{name}足{k + 1}", box(xr + side * FOOT_X - FOOT_W / 2, sy + fy - length / 2,
                                                   xr + side * FOOT_X + FOOT_W / 2, sy + fy + length / 2)))
    room = {}
    for name, shape in shapes:
        d = min(gap(shape, [(mm(s.A.x), mm(s.A.y)), (mm(s.B.x), mm(s.B.y)), (mm(s.B.x) + 1e-4, mm(s.B.y) + 1e-4)]) for s in rim)
        x1s, y1s, x2s, y2s = shape[0][0], shape[0][1], shape[2][0], shape[2][1]
        inside = any(solid(x1s + (x2s - x1s) * i / 20, y1s + (y2s - y1s) * k / 20) for i in range(21) for k in range(21))
        room[name] = -abs(d) if inside else d
    worst = min(room, key=room.get)
    check(room[worst] >= SHELL_ROOM, "USB の殻と足 4 本の真下に基板がない。実際の外形までの余裕 "
          + "、".join(f"{n} {v:.2f}" for n, v in room.items()) + f" mm（全部 {SHELL_ROOM} 以上 = 外形公差 {CUT_TOL} + 置きずれ {PLACE_PLAY} をほぼ見込む。一番せまいのは {worst}）")
    print("      高さ: モジュールの基板の厚さが 1.0〜1.6 mm のとき、樹脂の下の面はこの基板の上の面より "
          + "〜".join(f"{t + SHELL_HIGH / 2 - PLUG_THICK / 2:+.2f}" for t in (1.0, 1.6)) + " mm。基板の面より下に来るので、上のすき間は高さでは逃げない向きで見ている")

    # ---- まわりの部品とのすき間。上から見た外形で見る（重ならなければ、高さがどうでも当たらない）
    def cap(fp, view):
        cx, cy = view.pt(key_centre(fp))
        return [(cx + u, cy + v) for u, v in (turn(x, y, view.rot(fp.GetOrientationDegrees())) for x, y in box(-9, -9, 9, 9))]
    for view in (View("右"), View("左")):
        mine = [(view.sx * x, y) for x, y in body[view.hand]]
        caps = {fp.GetReference(): gap(mine, cap(fp, view)) for fp in keys}
        near = sorted(caps, key=caps.get)[:3]
        check(caps["SW16"] >= CAP_ROOM and min(caps.values()) >= 0.3 and {"SW16", "SW1", "SW6"} == set(near),
              f"{view.hand}手: モジュールから 18 mm 角のキャップまで " + "、".join(f"{r} {caps[r]:.2f} mm" for r in near) + f"（SW16 は {CAP_ROOM} 以上、ほかは 0.3 以上）")
    around = []
    for hand, up in (("右", F), ("左", B)):
        for r in ("RSW1", "C1", "C2", "Q1", "R1", "JP1", "J1"):
            f = part[r]
            if r in ("RSW1", "J1") or up == B:
                shapes = [pad_shape(p, up) for p in f.Pads() if p.IsOnLayer(up)]
                shapes += [polygon_box(g) for g in f.GraphicalItems() if g.GetLayer() == (pcbnew.F_Fab if up == F else pcbnew.B_Fab) and g.GetClass() == "PCB_SHAPE"]
                around.append((round(min(gap(q, body[hand]) for q in shapes), 2), f"{hand}手 {r}"))
    around.sort()
    check(around[0][0] >= MIN_GAP, "モジュールから上の面の部品（RSW1・C1・C2・Q1・R1・JP1・J1）まで: " + "、".join(f"{r} {v:.2f}" for v, r in around[:4]) + f" mm（{MIN_GAP} 以上）")
    vcc = {hand: min(math.dist(View(hand).pt(p.GetPosition()), View(hand).pt(q.GetPosition())) for p in part["C1"].Pads() if p.GetNetname() == "VCC"
                     for q in u1.Pads() if q.GetNumber() == "21" and q.IsOnLayer(up)) for hand, up in (("右", F), ("左", B))}
    check(min(vcc.values()) <= 5.0, f"C1 の VCC から 21 番のパッドまで 右手 {vcc['右']:.1f}・左手 {vcc['左']:.1f} mm（近い方が 5 以下）")
    marks(b, u1, places)
    battery_socket(b, part, body, places, board)


def charge_pads(b, places):
    """モジュールの裏の充電電流用パッドの下（+ CHARGE_ROOM）に、その面の線・ビア・ベタ・パッドがないこと。
    塗膜が傷ついて PROG が GND につながると、充電電流が増えすぎる"""
    zones = [z for z in b.Zones() if not z.GetIsRuleArea()]
    for view, face in ((View("右"), F), (View("左"), B)):
        x0, y1 = places[view.hand]
        for name, x, y in CHARGE_PADS:
            cx, cy = x0 + view.sx * x, y1 - 2.54 + y
            w, h = CHARGE_PAD_W / 2 + CHARGE_ROOM, CHARGE_PAD_H / 2 + CHARGE_ROOM
            area = pcbnew.SHAPE_RECT(pcbnew.VECTOR2I(pcbnew.FromMM(cx - w), pcbnew.FromMM(cy - h)),
                                     pcbnew.FromMM(2 * w), pcbnew.FromMM(2 * h))
            found = [f"{'ビア' if t.GetClass() == 'PCB_VIA' else '線'} {t.GetNetname()}" for t in b.GetTracks()
                     if t.IsOnLayer(face) and t.GetEffectiveShape(face).Collide(area, 0)]
            found += [f"ベタ {z.GetNetname()}" for z in zones if z.IsOnLayer(face) and z.GetFilledPolysList(face).Collide(area, 0)]
            found += [f"パッド {p.GetParentFootprint().GetReference()}.{p.GetNumber()}" for p in b.GetPads()
                      if p.IsOnLayer(face) and p.GetAttribute() != pcbnew.PAD_ATTRIB_NPTH and p.GetEffectiveShape(face).Collide(area, 0)]
            report(sorted(set(found)), f"{view.hand}手: モジュールの裏の {name} の下（まわり {CHARGE_ROOM} mm も）に、{b.GetLayerName(face)[0]} 面の銅なし")


def polygon_box(g):
    c = g.GetBoundingBox()
    return box(mm(c.GetLeft()), mm(c.GetTop()), mm(c.GetRight()), mm(c.GetBottom()))


def one_room(b, u1, silk, layer):
    """U1 の「1」の字の外形から、同じ面のほかのシルクの文字・線（どの部品の物も、基板の物も）とパッドまでの一番せまい所"""
    def outline(item):
        q = pcbnew.SHAPE_POLY_SET()
        if item.GetClass() == "PAD":
            item.TransformShapeToPolygon(q, layer, 0, 5000, pcbnew.ERROR_OUTSIDE)
        elif item.GetClass() in ("PCB_TEXT", "PCB_FIELD"):
            item.TransformTextToPolySet(q, 0, 5000, pcbnew.ERROR_OUTSIDE)
        else:
            item.TransformShapeToPolygon(q, silk, 0, 5000, pcbnew.ERROR_OUTSIDE)
        rings = [q.Outline(i) for i in range(q.OutlineCount())]
        return q, [pcbnew.SEG(r.CPoint(k), r.CPoint((k + 1) % r.PointCount())) for r in rings for k in range(r.PointCount())]
    ones = [t for t in u1.GraphicalItems() if t.GetClass() == "PCB_TEXT" and t.GetLayer() == silk and t.GetText() == "1"]
    if len(ones) != 1:
        return -1.0, "「1」がない"
    mine, edges = outline(ones[0])
    items = [(f.GetReference(), g) for f in b.GetFootprints() for g in [*f.GraphicalItems(), f.Reference(), f.Value()]]
    items += [("基板", g) for g in b.GetDrawings()]
    items = [(r, g) for r, g in items if g.GetLayer() == silk and g.m_Uuid != ones[0].m_Uuid
             and (g.GetClass() not in ("PCB_TEXT", "PCB_FIELD") or g.IsVisible())]
    items += [(p.GetParentFootprint().GetReference(), p) for p in b.GetPads() if p.IsOnLayer(layer)]
    best = (99.0, "")
    for ref, g in items:
        if (g.GetBoundingBox().GetCenter() - ones[0].GetPosition()).EuclideanNorm() > pcbnew.FromMM(30):
            continue
        q, other = outline(g)
        if any(q.Collide(e.A) for e in edges) or any(mine.Collide(e.A) for e in other):
            d = 0.0
        else:
            d = mm(min(e.Distance(o) for e in edges for o in other))
        name = f"パッド {g.GetNumber()}" if g.GetClass() == "PAD" else g.GetText() if hasattr(g, "GetText") else "線"
        best = min(best, (d, f"{ref} の {name}"))
    return best


def marks(b, u1, places):
    """U1 の文字と印: 両面とも同じ付け方。外形線と 1 番ピンの印"""
    for view, face, silk in ((View("右"), F, pcbnew.F_SilkS), (View("左"), B, pcbnew.B_SilkS)):
        x0, y1 = places[view.hand]
        x0 *= view.sx
        texts = [t for t in u1.GraphicalItems() if t.GetClass() == "PCB_TEXT" and t.GetLayer() == silk]
        words = {t.GetText(): view.pt(t.GetPosition()) for t in texts}
        need = {"USB END", "PARTS UP", "SOLDER FLAT", "ON THE PCB", "NO HEADERS", "ANTENNA", view.hand == "右" and "RIGHT HAND" or "LEFT HAND"}
        middle = y1 + 5.5 * 2.54
        notch_end = y1 - 2.54 + NOTCH_DEPTH               # 切り欠きの下の縁
        lines_y = [words[w][1] for w in need if w in words and w not in ("USB END", "ANTENNA")]
        check(need <= set(words) and "PARTS DOWN" not in words and all(t.IsMirrored() == (face == B) for t in texts)
              and notch_end < words["USB END"][1] < min(lines_y) and words["USB END"][1] < middle < words["ANTENNA"][1] and max(lines_y) < words["ANTENNA"][1],
              f"{b.GetLayerName(face)[0]} 面の文字: {' / '.join(sorted(need))}。USB の文字と 5 行は切り欠きの下（USB END {words['USB END'][1] - notch_end:+.2f} mm）に順に並び、ANTENNA は反対の側、その面から読める向き")
        lines = [(view.pt(g.GetStart()), view.pt(g.GetEnd())) for g in u1.GraphicalItems() if g.GetClass() == "PCB_SHAPE" and g.GetLayer() == silk]
        one = words.get("1", (99, 99))
        # 矢印（x が中心線から ±4.2 の線）: 先が上（USB の側）で切り欠きの下、USB の文字より上
        arrow = [k for k in lines if all(abs(abs(x - x0) - 4.2) < 1.0 for x, _ in k)]
        tips = sorted(min(y for _, y in k) for k in arrow)
        check(len(arrow) == 6 and tips and notch_end < tips[0] < words["USB END"][1]
              and all(sum(1 for k in arrow if abs(((k[0][0] + k[1][0]) / 2 - x0) - s_) < 1.0 and min(k[0][1], k[1][1]) == tips[0]) == 2 for s_ in (-4.2, 4.2)),
              f"{b.GetLayerName(face)[0]} 面の矢印 2 つ: 先が USB の側（上）を向き、先は切り欠きの下 {tips[0] - notch_end if tips else 0:+.2f} mm")
        # 三角: 1 番のパッドの外側（この面から見て左）、横 3 mm・縦 1 mm の中の線
        tri = [k for k in lines if all(-SM_COLUMNS / 2 - SM_LONG_EDGE - 3 < x - x0 < -SM_COLUMNS / 2 - SM_LONG_EDGE and abs(y - y1) < 1 for x, y in k)]
        left_end = min(x - x0 for k in tri for x, _ in k) if tri else 0
        check(abs(one[1] - y1) <= 0.75 and one[0] - x0 < left_end and len(tri) == 3, f"{b.GetLayerName(face)[0]} 面の 1 番ピンの印: 左の列の 2 段目に三角、「1」の文字はその外側（三角の端から {left_end - (one[0] - x0):.2f} mm 外）")
        room, what = one_room(b, u1, silk, face)
        check(room >= 0.2, f"{b.GetLayerName(face)[0]} 面の「1」の字の外形から、ほかのシルクの文字・線とパッドの窓まで {room:.2f} mm（{what}。0.2 以上）")
        sides = [sum(abs(a[0] - x0 - s * 9.0) < 0.15 and abs(c[0] - x0 - s * 9.0) < 0.15 for a, c in lines) for s in (-1, 1)]
        end = any(abs(a[1] - c[1]) < 0.01 and abs(a[1] - (y1 + 11 * 2.54 + SM_END)) < 0.1 and abs(a[0] - c[0]) > 17.5 for a, c in lines)
        check(min(sides) >= 12 and end, f"{b.GetLayerName(face)[0]} 面のモジュールの外形線: 長い辺（パッドの間 {sides[0]}・{sides[1]} 本）とアンテナ側の端。USB 側の端は基板の縁")


def battery_socket(b, part, body, places, board):
    """J2: モジュールの外、口の前が空いている、アンテナから離れている"""
    j2 = part["J2"]
    for hand, face, silk in (("右", B, pcbnew.B_Fab), ("左", F, pcbnew.F_Fab)):
        pads = [p for p in j2.Pads() if p.IsOnLayer(face)]
        shape = [polygon_box(g) for g in j2.GraphicalItems() if g.GetLayer() == silk]
        # 本体は KiCad の S2B-PH-SM4-TB: 口の側の面が補強パッドより 0.05 内側、横 7.9。ここではパッドも入れた箱
        xs = [x for q in [*shape, *(pad_shape(p, face) for p in pads)] for x, _ in q]
        ys = [y for q in [*shape, *(pad_shape(p, face) for p in pads)] for _, y in q]
        whole = box(min(xs), min(ys), max(xs), max(ys))
        both = min(gap(whole, m) for m in body.values())
        x0, y1 = places[hand]
        aerial = box(x0 - 9, y1 + 11 * 2.54 + SM_END - 6, x0 + 9, y1 + 11 * 2.54 + SM_END)
        check(both >= J2_ROOM, f"{hand}手: J2（{b.GetLayerName(face)[0]} 面のパッドと本体）からモジュールの外形まで {both:.2f} mm（{J2_ROOM} 以上）、アンテナまで {gap(whole, aerial):.1f} mm")
        con = [p.GetPosition() for p in pads if p.GetNumber()]
        tab = [p.GetPosition() for p in pads if not p.GetNumber()]
        up = sum(p.y for p in tab) / len(tab) < sum(p.y for p in con) / len(con)
        turned = j2.GetOrientationDegrees() % 360
        mouth = box(min(xs), min(ys) - CABLE, max(xs), min(ys) - 0.01)
        block = []
        for f in b.GetFootprints():
            if f.GetReference() == "J2":
                continue
            for q in [pad_shape(p, face) for p in f.Pads() if p.IsOnLayer(face)] + \
                    [polygon_box(g) for g in f.GraphicalItems() if g.GetLayer() == silk and g.GetClass() == "PCB_SHAPE"]:
                if gap(q, mouth) < 0:
                    block.append(f.GetReference())
        line = board.Outline(0)
        rim = [mm(line.CSegment(i).Distance(pcbnew.VECTOR2I(pcbnew.FromMM(x), pcbnew.FromMM(min(ys))))) for i in range(line.SegmentCount()) for x in (min(xs), max(xs))]
        check(up and turned == 0 and not block and min(rim) <= 2.0,
              f"{hand}手: J2 の口は基板の上の縁を向き、縁まで {min(rim):.2f} mm。口の前 {CABLE:.0f} mm に部品なし{'' if not block else ' … ' + '、'.join(sorted(set(block)))}")


def case_holes(b, part):
    """== 9. ねじ・ナット・スペーサーが下の塗膜を傷つけても、電源の銅に触れないこと"""
    print("== 9. 取り付け穴のまわりの銅と、めっき穴の輪")
    live, other, pads, pour = [], [], [], []
    near = {}
    for r, f in sorted(part.items()):
        if r[0] != "H":
            continue
        c = f.GetPosition()
        disc = pcbnew.SHAPE_CIRCLE(c, pcbnew.FromMM(HOLE_KEEPOUT) - 1000)
        for t in b.GetTracks():
            net, what = t.GetNetname(), "ビア" if t.GetClass() == "PCB_VIA" else b.GetLayerName(t.GetLayer())
            d = mm(pcbnew.SEG(t.GetStart(), t.GetEnd()).Distance(c)) - mm(t.GetWidth(F) if what == "ビア" else t.GetWidth()) / 2
            if net in LIVE:
                near[r] = min(near.get(r, (99, "")), (d, net))
            if d < HOLE_KEEPOUT - 0.001:
                (live if net in LIVE else other).append((r, net, what, round(d, 2)))
        for p in b.GetPads():
            for layer in (F, B):
                if p.GetParentFootprint() is not f and p.IsOnLayer(layer) and p.GetAttribute() != pcbnew.PAD_ATTRIB_NPTH \
                        and p.GetEffectiveShape(layer).Collide(disc, 0):
                    who = (r, f"{p.GetParentFootprint().GetReference()}.{p.GetNumber() or '固定用'}", p.GetNetname() or "ネットなし", b.GetLayerName(layer))
                    (live if p.GetNetname() in LIVE else pads).append(who)
        for z in b.Zones():
            if not z.GetIsRuleArea() and z.GetFilledPolysList(z.GetLayer()).Collide(disc, 0):
                pour.append((r, z.GetNetname(), b.GetLayerName(z.GetLayer())))
    report(live, f"H1〜H6 の中心から {HOLE_KEEPOUT} mm 以内に BATT・BATIN・SWON・GATE・VCC の銅なし（両面。一番近い線: "
           + "、".join(f"{r} {n.strip('/')} {d:.2f}" for r, (d, n) in sorted(near.items())) + "）")
    report(other, "同じ範囲に、ほかの信号と GND の線・ビアもなし")
    report(pour, "同じ範囲に GND のベタもなし（両面）")
    print("      同じ範囲に残るパッド: " + ("、".join(sorted({f"{r} {w}（{n}、{l}）" for r, w, n, l in pads})) or "なし"))
    b.BuildConnectivity()
    left = b.GetConnectivity().GetUnconnectedCount(False)
    check(left == 0, f"全部のネットが 1 つながり（GND も。未接続 {left}）")
    rings = {}
    for p in b.GetPads():
        if p.GetAttribute() == pcbnew.PAD_ATTRIB_PTH:
            ring = mm(min(p.GetSize().x, p.GetSize().y) - p.GetDrillSize().x) / 2
            key = p.GetParentFootprint().GetReference().rstrip("0123456789") + f" 穴 {mm(p.GetDrillSize().x):.2f}"
            rings[key] = min(ring, rings.get(key, 9))
    check(min(rings.values()) >= JLC_RING, f"部品のめっき穴の輪 {JLC_RING} mm 以上（JLCPCB の下限。推奨 0.25）: " + "、".join(f"{k} 輪 {v:.2f}" for k, v in sorted(rings.items())))
    size = {(mm(t.GetDrillValue()), mm(t.GetWidth(F))) for t in b.GetTracks() if t.GetClass() == "PCB_VIA"}
    check(all(d >= 0.2 and w - d >= 0.15 for d, w in size), "ビア（穴 / 外径）: " + "、".join(f"{d:.2f} / {w:.2f}" for d, w in sorted(size)) + " mm")


def option_shapes(fp, put):
    """Q1・R1・JP1 の外形: 本体と、実際のパッド（B 面から見た形にして put に渡す）"""
    body = {"Q1": box(-1.45, -1.52, 1.45, 1.52), "R1": box(-0.875, -0.475, 0.875, 0.475), "JP1": box(-1.15, -0.75, 1.15, 0.75)}
    shapes = [put(fp, B, body[fp.GetReference()])]
    for p in fp.Pads():
        q = pcbnew.SHAPE_POLY_SET()
        p.TransformShapeToPolygon(q, B, 0, 5000, pcbnew.ERROR_OUTSIDE)
        shapes.append([(mm(q.Outline(0).CPoint(i).x), mm(q.Outline(0).CPoint(i).y)) for i in range(q.Outline(0).PointCount())])
    return shapes


def option(b, part, lever, N):
    """== 8. 後付けの MOSFET。Q1 = P チャネル（AO3401A: 1 G、2 S、3 D）、R1 = 1 MΩ、JP1 = はんだジャンパ"""
    print("== 8. 後付けの MOSFET（Q1・R1・JP1）")
    pads = {(r, p.GetNumber()): p for r in ("Q1", "R1", "JP1") for p in part[r].Pads()}
    net = {k: p.GetNetname() for k, p in pads.items()}
    want = {("Q1", "1"): "/GATE", ("Q1", "2"): "/BATT", ("Q1", "3"): "/BATIN", ("R1", "1"): "/GATE", ("R1", "2"): "GND",
            ("JP1", "1"): "/SWON", ("JP1", "2"): "/BATIN"}
    report([(k, net.get(k)) for k in want if net.get(k) != want[k]] + [k for k in net if k not in want],
           "Q1: G = GATE・S = BATT・D = BATIN、R1: GATE - GND、JP1: SWON - BATIN")
    names = {p: N[("Q1", p)][1] for p in "123"}
    lib = open(f"{KICAD_FP}/../symbols/Transistor_FET.kicad_sym", encoding="utf-8").read()
    base = re.search(r'\(symbol "AO3401A"\s*\(extends "(\w+)"\)', lib).group(1)
    at = lib.index(f'(symbol "{base}_1_1"')
    kicad = {n: a for a, n in re.findall(r'\(name "([^"]+)".*?\(number "([^"]+)"', lib[at:lib.index("(embedded_fonts", at)], re.S)}
    check(names == kicad, f"Q1 のピンの番号と名前が KiCad の AO3401A と同じ {names}")
    report([r for r in ("Q1", "R1", "JP1") if any(p.IsOnLayer(F) or p.HasHole() for p in part[r].Pads())], "3 つとも B 面だけ")
    check(part["Q1"].IsDNP() and part["R1"].IsDNP() and not part["JP1"].IsDNP(), "Q1・R1 は「付けない」（DNP）の印つき")
    # 足型: KiCad の SOT-23 を B 面に裏返して重ねる（B 面から見て正しい並びか）
    ref = pcbnew.FootprintLoad(f"{KICAD_FP}/Package_TO_SOT_SMD.pretty", "SOT-23_Handsoldering")
    board = pcbnew.BOARD()
    board.Add(ref)
    ref.Flip(pcbnew.VECTOR2I(0, 0), pcbnew.FLIP_DIRECTION_LEFT_RIGHT)
    best = 9
    for quarter in range(4):
        ref.SetOrientationDegrees(90 * quarter)
        c = part["Q1"].GetPosition()
        best = min(best, max(mm((q.GetPosition() + c - pads[("Q1", q.GetNumber())].GetPosition()).EuclideanNorm()) for q in ref.Pads()))
    check(best < 0.01, f"Q1 のパッドが、B 面から見て KiCad の SOT-23_Handsoldering と同じ並び（ずれ {best:.3f} mm）")
    d = mm(pads[("JP1", "1")].GetEffectiveShape(B).GetClearance(pads[("JP1", "2")].GetEffectiveShape(B)))
    check(0.2 <= d <= 0.4, f"JP1 のパッドの間 {d:.2f} mm（こてで橋渡しできる幅）")
    widths = {}
    for (r, n), p in pads.items():
        if p.GetNetname() in ("/BATT", "/BATIN", "/SWON"):
            widths[f"{r}.{n}"] = max((mm(t.GetWidth()) for t in b.GetTracks() if t.GetClass() == "PCB_TRACK" and t.GetNetname() == p.GetNetname()
                                      and t.IsOnLayer(B) and t.GetEffectiveShape().Collide(p.GetEffectiveShape(B), 0)), default=0)
    check(min(widths.values()) >= 0.4, "電池の線の幅: " + "、".join(f"{k} {v:.2f}" for k, v in widths.items()) + " mm（0.4 以上）")
    silk = [t.GetText() for r in ("Q1", "R1", "JP1") for t in part[r].GraphicalItems()
            if t.GetClass() == "PCB_TEXT" and t.GetLayer() == pcbnew.B_SilkS]
    check(silk.count("${REFERENCE}") == 3 and "BRIDGE IF" in silk and "NO Q1" in silk, "B 面に Q1・R1・JP1 の名前と「BRIDGE IF NO Q1」の文字")

    def joined(edges, start):
        """start から辺（a, b, 逆も通れるか）をたどって届くネット"""
        seen, todo = {start}, [start]
        while todo:
            n = todo.pop()
            for a, c, both in edges:
                for x, y in ((a, c),) + (((c, a),) if both else ()):
                    if x == n and y not in seen:
                        seen.add(y)
                        todo.append(y)
        return seen
    pin = net.get
    short, table = [], {}
    for hand, throw in lever.items():
        for q1 in (0, 1):
            for r1 in (0, 1):
                for jp in (0, 1):
                    fixed = [(pin(("JP1", "1")), pin(("JP1", "2")), True)] if jp else []
                    # 切り替えの途中で 3 つの端子が全部つながった場合も見る
                    for pos, touch in (("入", ["入"]), ("切", ["切"]), ("途中", ["入", "切"])):
                        wires = fixed + [("/BATT", throw[t], True) for t in touch if throw.get(t)]
                        # ショート: Q1 は S と D が（壊れて G も）つながった一番悪い場合とする。1 MΩ は線とみなさない
                        worst = wires + ([(pin(("Q1", "2")), pin(("Q1", "3")), True), (pin(("Q1", "2")), pin(("Q1", "1")), True)] if q1 else [])
                        if "GND" in joined(worst, "/BATT"):
                            short.append((hand, f"Q1={q1} R1={r1} JP1={jp} SW21={pos}"))
                        if pos == "途中":
                            continue
                        # ゲートの電圧: 電池の ＋（G = S なら切れる）、GND（R1 を通して。入る）、どこにもつながらない
                        power = joined(wires, "/BATT")
                        gate, source, drain = (pin(("Q1", k)) for k in "123")
                        pull = r1 and "GND" in (pin(("R1", "1")), pin(("R1", "2"))) and any(
                            pin(("R1", k)) in joined(wires, gate) for k in "12")
                        state = "なし" if not q1 else "切" if gate in power and source in power else "入" if pull else "不定"
                        live = wires + ([(drain, source, state == "入")] if q1 else [])        # 内蔵ダイオードは D -> S
                        on = "/BATIN" in joined(live, "/BATT")
                        charge = "/BATT" in joined(live, "/BATIN")
                        by_switch = "/BATIN" in joined(wires, "/BATT")       # 電流が SW21 を通る
                        table.setdefault((q1, r1, jp), {})[hand, pos] = (
                            "不定" if state == "不定" and not on else "出る" if on else "出ない",
                            "SW21" if by_switch else "Q1" if on else "-", "できる" if charge else "できない")
    report(short, "左右 × Q1 × R1 × JP1（各 有・無）× SW21（入・切・途中）の 48 通りで、BATT が GND とつながらない（Q1 が全端子ショートに壊れた場合も）")
    report([k for k, v in table.items() if any(v["右", p] != v["左", p] for p in ("入", "切"))], "左右で動きが同じ")
    print("      Q1 R1 JP1 | SW21 入: 電源・通り道・充電 | SW21 切")
    for (q1, r1, jp), v in sorted(table.items()):
        print(f"      {'有' if q1 else '無'} {'有' if r1 else '無'} {'橋' if jp else '開'}  | {'・'.join(v['右', '入'])} | {'・'.join(v['右', '切'])}")
    check(all(table[0, 0, 1][h, "入"] == ("出る", "SW21", "できる") and table[0, 0, 1][h, "切"] == ("出ない", "-", "できない") for h in lever),
          "Q1・R1 なし + JP1 橋渡し: 前の基板と同じ（入で SW21 を通って出る、切で切り離し）")
    check(all(table[1, 1, 0][h, "入"] == ("出る", "Q1", "できる") and table[1, 1, 0][h, "切"] == ("出ない", "-", "できる") for h in lever),
          "Q1・R1 あり + JP1 開: 入で Q1 を通って出る（SW21 に電池の電流は流れない）、切で出ない、切でも充電の向きはダイオードで通る")


def collisions(b, part, keys, socket):
    """== 7. 部品の外形どうし。高さは見ない（上から見て重ならなければよいとする、きつい側の見方）"""
    print("== 7. 部品どうしのすき間（左右それぞれ、上の面と下の面）")

    def put(fp, side, poly, extra=0, centre=None):
        """付ける面から見た外形 -> 基板の座標"""
        c = centre if centre is not None else fp.GetPosition()
        s = -1 if side == B else 1
        done = []
        for x, y in poly:
            x, y = turn(x, y, extra)
            x, y = turn(s * x, y, fp.GetOrientationDegrees())
            done.append((mm(c.x) + x, mm(c.y) + y))
        return done

    def fab_box(path, name, layer=pcbnew.F_Fab):
        fp = pcbnew.FootprintLoad(f"{KICAD_FP}/{path}.pretty", name)
        pts = [v for g in fp.GraphicalItems() if g.GetLayer() == layer and g.GetClass() == "PCB_SHAPE" for v in (g.GetStart(), g.GetEnd())]
        return min(mm(v.x) for v in pts), min(mm(v.y) for v in pts), max(mm(v.x) for v in pts), max(mm(v.y) for v in pts)
    # ソケット: marbastlib の F.Fab / F.CrtYd の線から。本体 2 つ + 端子 2 つ
    socket_shape = [box(-2.304, 3.65, 2.446, 8.3), box(-1.5, 1.5, 7.504, 6.15), box(-4.104, 4.975, -2.3, 6.925), box(7.25, 2.775, 9.104, 4.725)]
    jx1, jy1, jx2, jy2 = fab_box("Connector_JST", "JST_PH_S2B-PH-SM4-TB_1x02-1MP_P2.00mm_Horizontal")
    row = 2.85                                       # その足型の信号パッドの列（y = -2.85）。この基板とは 180° 逆向き
    holes = [(f.GetReference(), circle(mm(p.GetPosition().x), mm(p.GetPosition().y), mm(p.GetDrillSize().x) / 2))
             for f in b.GetFootprints() for p in f.Pads() if p.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH]
    screws = [(r, circle(mm(f.GetPosition().x), mm(f.GetPosition().y), 3.5)) for r, f in part.items() if r[0] == "H"]

    def tails(ref):
        return [circle(mm(p.GetPosition().x), mm(p.GetPosition().y), mm(p.GetSize().x) / 2) for p in part[ref].Pads()]
    u1, best = part["U1"], []
    module_box = {up: module_area(*module_place(u1, up)) for up in (F, B)}
    for hand, up, low in (("右", F, B), ("左", B, F)):
        lower, upper = [], []
        for fp in keys:
            c, ref = key_centre(fp), fp.GetReference()
            lower.append((ref, "ソケット", [put(fp, low, p, KEY_TURN, c) for p in socket_shape]))
            upper.append((ref, "スイッチ", [put(fp, up, box(-7.5, -7.5, 7.5, 7.5), 0, c)]))
            d = part["D" + ref[2:]]
            lower.append((d.GetReference(), "ダイオード", [put(d, low, box(-1.925, -0.9, 1.925, 0.9))]))       # SOD-123
            lower.append((ref, "足", [put(fp, low, circle(-5.0, -5.15, 0.8), KEY_TURN, c)]))                # Choc V2 の 3 本目の足（下の面に出る 1.6 mm）
        lower.append(("SW21", "SW21", [put(part["SW21"], low, p) for p in (box(-4.2, -1.45, 4.2, 1.45), box(-2.55, -2.6, -1.95, -1.4), box(1.95, -2.6, 2.55, -1.4), box(-1.95, -2.6 + PAD2_TRIM, 1.95, -1.4), box(-1.45, 1.4, 1.45, 2.85))]))   # 端子のパッド 3 つ。真ん中（パッド 2）だけ外側の端が PAD2_TRIM 短い
        lower.append(("J2", "J2", [put(part["J2"], low, box(jx1, -jy2 - row, jx2, -jy1 - row)),
                                   put(part["J2"], low, box(-1.5, -1.75, 1.5, 1.75)), put(part["J2"], low, box(-4.1, -7.45, 4.1, -4.05))]))
        lower.append(("U1", "U1 の使わないパッド", [pad_shape(p, low) for p in u1.Pads() if p.IsOnLayer(low)]))
        upper.append(("U1", "U1", [module_box[up]]))
        for group in (lower, upper):
            group.append(("RSW1", "RSW1", [put(part["RSW1"], F, box(-3, -1.75, 3, 1.75))] + tails("RSW1")))    # どちらの面にも付く
            if hand == "右":
                group.append(("J1", "J1", tails("J1")))
            if (group is lower) == (low == B):
                group += [(r, "Q1・R1・JP1", option_shapes(part[r], put)) for r in ("Q1", "R1", "JP1")]
                group += [(r, "C1・C2", [put(part[r], B, box(-0.8, -0.4, 0.8, 0.4))] + [put(part[r], B, box(x - .475, -.5, x + .475, .5)) for x in (-.8, .8)])
                          for r in ("C1", "C2")]
        # 各面の文字は、その面が下になる手ではソケット・ダイオード・端子の下に、上になる手ではスイッチ・U1 の下に隠れない。
        # 取り付け穴の座（7 mm）の下にも隠さない
        for face, group, what in ((low, lower, "下"), (up, upper, "上")):
            for t in note_texts(b, face):
                box_ = t.GetBoundingBox()
                area = box(mm(box_.GetLeft()), mm(box_.GetTop()), mm(box_.GetRight()), mm(box_.GetBottom()))
                hidden = sorted({f"{r}/{k}" for r, k, shapes in group if k in ("ソケット", "ダイオード", "スイッチ", "U1", "U1 の使わないパッド", "SW21", "J2", "RSW1", "Q1・R1・JP1", "C1・C2", "J1")
                                 and min(gap(area, q) for q in shapes) <= 0})
                seat = [r for r, h in screws if gap(area, h) <= 0]
                report(hidden[:6] + seat, f"{hand}手で{what}になる面の文字「{t.GetText()[:11]}…」が、{'ソケット・ダイオード・' if what == '下' else 'スイッチ・'}ほかの部品と取り付け穴の座の下に隠れない")
        for name, group in (("下の面", lower), ("上の面", upper)):
            least = {}

            def note(kind, value, who):
                if kind not in least or value < least[kind][0]:
                    least[kind] = (value, who)
            for i, (r1, k1, s1) in enumerate(group):
                for r2, k2, s2 in group[i + 1:]:
                    if r1 == r2 and "足" in (k1, k2):           # 自分のスイッチの足
                        continue
                    note(" - ".join(sorted((k1, k2))), min(gap(p, q) for p in s1 for q in s2), f"{r1}/{r2}")
                if k1 not in ("ソケット", "スイッチ"):         # ほかの部品の穴（スイッチの軸や端子が通る）
                    for r2, h in holes:
                        if r2 != r1 and r2[0] != "H":
                            note(f"{k1} - 穴", min(gap(p, h) for p in s1), f"{r1}/{r2}")
                elif k1 == "ソケット":
                    for r2, h in holes:
                        if r2 != r1 and r2[0] != "H":
                            note("ソケット - ほかの穴", min(gap(p, h) for p in s1), f"{r1}/{r2}")
                if group is lower or k1 == "Q1・R1・JP1":
                    for r2, h in screws:
                        note(f"{k1} - 取り付け穴の座（7 mm）", min(gap(p, h) for p in s1), f"{r1}/{r2}")
            rows = sorted((v, k, w) for k, (v, w) in least.items())
            bad = [(k, w, round(v, 2)) for v, k, w in rows if v < MIN_GAP]
            report(bad, f"{hand}手 {name}: 一番せまいのは {rows[0][1]} の {rows[0][0]:.2f} mm（{rows[0][2]}）、{MIN_GAP} mm 以上")
            print("      " + "、".join(f"{k} {v:.2f}（{w}）" for v, k, w in rows[1:9]))
            best.append(rows[0])
    # 取り付け穴: 直径 2.2 mm・めっきなし・6 個。上の面のねじは、スイッチの間（基板の面では 13.95 mm 角、回転も入れる）を通る。
    # 頭 4.0 + 0.4 が基板の面で、軸 2.0 + 0.4 が縁の高さ（15.0 mm 角）で、スイッチに当たらずに入ること
    mounts = {r: f for r, f in part.items() if r[0] == "H"}
    drills = [(r, p.GetAttribute(), round(mm(p.GetDrillSize().x), 3), round(mm(p.GetDrillSize().y), 3)) for r, f in mounts.items() for p in f.Pads()]
    check(len(mounts) == MOUNT_COUNT and len(drills) == MOUNT_COUNT and all(a == pcbnew.PAD_ATTRIB_NPTH and abs(x - MOUNT_DIA) < 0.001 and abs(y - MOUNT_DIA) < 0.001
                                                                          for _, a, x, y in drills),
          f"取り付け穴は {len(mounts)} 個、全部めっきなしで直径 {MOUNT_DIA} mm: " + "、".join(sorted({f'{x}' for _, _, x, _ in drills})) + " mm")

    def free_diameter(side):
        body = [put(fp, F, box(-side / 2, -side / 2, side / 2, side / 2), 0, key_centre(fp)) for fp in keys]
        return {r: 2 * min(gap(p, circle(mm(f.GetPosition().x), mm(f.GetPosition().y), 0.01)) for p in body) for r, f in mounts.items()}
    at_pcb, at_rim = free_diameter(SWITCH_AT_PCB), free_diameter(SWITCH_RIM)
    need_head, need_shaft = M2_HEAD + SCREW_PLAY, M2_SHAFT + SCREW_PLAY
    check(min(at_pcb.values()) >= need_head, f"上の面で M2 の頭（{M2_HEAD} + {SCREW_PLAY} = {need_head:.1f} mm）が、基板の面のスイッチ（{SWITCH_AT_PCB} mm 角）に当たらない直径: "
          + "、".join(f"{r} {v:.2f}" for r, v in sorted(at_pcb.items())))
    check(min(at_rim.values()) >= need_shaft, f"縁の高さ（{SWITCH_RIM} mm 角）で M2 の軸（{M2_SHAFT} + {SCREW_PLAY} = {need_shaft:.1f} mm）が通る直径: "
          + "、".join(f"{r} {v:.2f}" for r, v in sorted(at_rim.items())))
    cap = [put(fp, F, box(-9, -9, 9, 9), 0, key_centre(fp)) for fp in keys]            # 18 mm のキーキャップ
    tall = {"U1": module_box[F], "RSW1": put(part["RSW1"], F, box(-3, -1.75, 3, 1.75))}
    room = {r: min(gap(p, c) for c in cap) for r, p in tall.items()}
    check(min(room.values()) >= 0.3, "キーキャップ（18 mm 角）とのすき間: " + "、".join(f"{r} {v:.2f} mm" for r, v in room.items()))
    lap = min(gap(p, q) for i, p in enumerate(cap) for q in cap[i + 1:])
    check(lap >= 0, f"キーキャップどうしのすき間 {lap:.2f} mm")


def note_texts(b, face):
    """基板に直接書いた文字（足型に付いていない物）。face = B なら B 面のシルク"""
    silk = pcbnew.B_SilkS if face == B else pcbnew.F_SilkS
    return [t for t in b.GetDrawings() if t.GetClass() == "PCB_TEXT" and t.GetLayer() == silk]


NOTES = {F: "RIGHT HAND: SOCKETS + DIODES ON OTHER SIDE", B: "LEFT HAND: SOCKETS + DIODES ON OTHER SIDE"}


def notes(b, board):
    """== 6. 各面の「ソケットとダイオードは反対の面」の文字: 内容・向き・太さ・まわりの物とのすき間"""
    around = 0.2
    for face, want in NOTES.items():
        mine = note_texts(b, face)
        check(len(mine) == 1 and " ".join(mine[0].GetText().split()) == want, f"{b.GetLayerName(face)[0]} 面の文字は「{want}」の 1 つ")
        if len(mine) != 1:
            continue
        t = mine[0]
        box_ = t.GetBoundingBox()
        rect_ = pcbnew.SHAPE_RECT(box_.GetPosition(), box_.GetWidth(), box_.GetHeight())
        crowd = []
        for f in b.GetFootprints():
            for p in f.Pads():
                if any(p.IsOnLayer(layer) for layer in (F, B)) and p.GetEffectiveShape(face).Collide(rect_, pcbnew.FromMM(around)):
                    crowd.append((f.GetReference(), p.GetNumber() or "穴"))
            for g in f.GraphicalItems():
                if g.GetLayer() == t.GetLayer() and (g.GetClass() != "PCB_TEXT" or g.IsVisible()) and g.GetBoundingBox().Intersects(box_):
                    crowd.append((f.GetReference(), "文字・線"))
        crowd += [("基板", "文字") for o in b.GetDrawings() if o.m_Uuid != t.m_Uuid and o.GetLayer() == t.GetLayer() and o.GetBoundingBox().Intersects(box_)]
        line = board.Outline(0)
        near = mm(min(line.CSegment(i).Distance(c) for i in range(line.SegmentCount())
                      for c in (box_.GetPosition(), box_.GetEnd(), pcbnew.VECTOR2I(box_.GetLeft(), box_.GetBottom()), pcbnew.VECTOR2I(box_.GetRight(), box_.GetTop()))))
        inside = all(board.Contains(c) for c in (box_.GetPosition(), box_.GetEnd(), pcbnew.VECTOR2I(box_.GetLeft(), box_.GetBottom()), pcbnew.VECTOR2I(box_.GetRight(), box_.GetTop())))
        rim = any(line.CSegment(i).Distance(pcbnew.VECTOR2I(box_.GetLeft() + box_.GetWidth() * k // 20, y)) < pcbnew.FromMM(0.3)
                  for i in range(line.SegmentCount()) for k in range(21) for y in (box_.GetTop(), box_.GetBottom()))
        report(crowd, f"{b.GetLayerName(face)[0]} 面の文字が、パッド・穴・ほかの文字・線にかからない（{around} mm のすき間つき）")
        check(inside and not rim and near >= 0.3, f"{b.GetLayerName(face)[0]} 面の文字の箱が基板の中で、外形から {near:.2f} mm（0.3 以上）")
        check(t.IsMirrored() == (face == B) and mm(t.GetTextSize().y) >= 1.0 and mm(t.GetTextThickness()) >= 0.15 - 1e-6 and t.GetTextAngleDegrees() % 90 == 0,
              f"{b.GetLayerName(face)[0]} 面の文字: その面から読める向き{'（鏡文字）' if face == B else ''}、高さ {mm(t.GetTextSize().y):.2f} mm・線 {mm(t.GetTextThickness()):.2f} mm（1.0・0.15 以上）")


def main():
    b = pcbnew.LoadBoard(PCB)
    old = {"右": pcbnew.LoadBoard(f"{OLD}/roBa_R/roba_R.kicad_pcb"),
           "左": pcbnew.LoadBoard(f"{OLD}/roBa_L/roba_L.kicad_pcb")}
    socket = pcbnew.FootprintLoad(f"{HERE}/reference/marbastlib", "SW_choc_v2_HS_CPG135001S30_1u")
    N = netlist()
    part = {f.GetReference(): f for f in b.GetFootprints()}
    keys = [part[f"SW{n}"] for n in range(1, 21)]
    views = [View("右"), View("左")]

    # ---- 1. キー
    print("== 1. キーの位置・向き・行列")
    for view in views:
        olds = [f for f in old[view.hand].GetFootprints()
                if str(f.GetFPID().GetLibItemName()).startswith("SW_MX")]
        opos = [(mm(key_centre(f).x), mm(key_centre(f).y), f) for f in olds]
        npos = [view.pt(key_centre(f)) for f in keys]
        # 右はそのまま。左は基板の原点が違うので、全キーに共通の平行移動を 1 つだけ許す
        shift = (0.0, 0.0)
        if view.hand == "左":
            def hits(s):
                return sum(min(math.dist((x + s[0], y + s[1]), o[:2]) for o in opos) < 0.3 for x, y in npos)
            shift = max(((o[0] - npos[0][0], o[1] - npos[0][1]) for o in opos), key=hits)
        worst, bad = 0.0, []
        for fp, (x, y) in zip(keys, npos):
            o = min(opos, key=lambda o: math.dist((x + shift[0], y + shift[1]), o[:2]))
            d = math.dist((x + shift[0], y + shift[1]), o[:2])
            # 向き: 親指の 2 つは旧 Choc と同じ角度、ほかの 18 個は全部同じ
            thumb = str(o[2].GetFPID().GetLibItemName()) == "SW_MX_Choc"
            turned = (view.rot(fp.GetOrientationDegrees()) - (o[2].GetOrientationDegrees() if thumb else 0) + 180) % 360 - 180
            worst = max(worst, d)
            if d > (0.01 if view.hand == "右" else 0.3) or \
                    abs(turned) > (0.01 if view.hand == "右" else 1.01):
                bad.append((fp.GetReference(), round(d, 3), round(turned, 1)))
            if view.hand == "右":
                num = o[2].GetReference()[2:]
                col = nets_of(o[2])["1"]
                row = nets_of(old["右"].FindFootprintByReference("D" + num))["1"]
                d_new = part["D" + fp.GetReference()[2:]]
                if (nets_of(fp)["1"].strip("/").upper(), nets_of(d_new)["1"].strip("/").upper()) != (col.upper(), row.upper()):
                    bad.append((fp.GetReference(), "行列", col, row))
        extra = "、行列" if view.hand == "右" else f"（旧左は {len(olds)} 個。残りはボール側の追加キー）"
        report(bad, f"{view.hand}手: 20 キーの中心が旧{view.hand}基板と一致、向きは 18 個が 0°・親指が旧と同じ{extra}、最大のずれ {worst:.3f} mm")

    # ---- 2. ソケット
    print("== 2. ソケットの穴とパッド（スイッチの面から見て、ソケットは反対の面）")
    ref_pad = {n: [q for q in socket.Pads() if q.GetNumber() == n and q.IsOnLayer(pcbnew.F_Mask)
                   and q.GetAttribute() == pcbnew.PAD_ATTRIB_SMD] for n in "12"}
    ref_hole = [(mm(q.GetPosition().x), mm(q.GetPosition().y), mm(q.GetDrillSize().x) / 2) for q in socket.Pads()
                if q.HasHole()]
    # 旧 SW_MX_Choc との比較は Choc V1 の穴だけ。MP = Choc V2 の 3 本目の足（1.6 mm）は下の穴の検査で見る
    mp_hole = [h for h, q in zip(ref_hole, [q for q in socket.Pads() if q.HasHole()]) if q.GetNumber() == "MP"]
    ref_hole_v1 = [h for h in ref_hole if h not in mp_hole]
    old_fp = pcbnew.FootprintLoad(f"{OLD}/_kicad_footprints", "SW_MX_Choc")
    old_at = [(mm(q.GetPosition().x), mm(q.GetPosition().y) + 0.025) for q in old_fp.Pads()]   # 原点は 0.025 ずれ
    want = [(mm(q.GetPosition().x), -mm(q.GetPosition().y)) for n in "12" for q in ref_pad[n]] + \
           [(x, -y) for x, y, _ in ref_hole_v1]
    far = max(min(math.dist(w, o) for o in old_at) for w in want)
    check(len(want) == 5 and len(mp_hole) == 1 and abs(mp_hole[0][2] - 0.8) < 0.01 and far < 0.1, f"参照の足型（marbastlib）と旧 SW_MX_Choc の Choc 部分が一致、最大の差 {far:.3f} mm")

    def spot(view, fp, x, y, seen_from_socket=True):
        """参照の足型の座標 -> 基板の座標"""
        x = -x if seen_from_socket else x
        vx, vy = turn(x, y, KEY_TURN + view.rot(fp.GetOrientationDegrees()))
        c = key_centre(fp)
        return pcbnew.VECTOR2I(c.x + pcbnew.FromMM(view.sx * vx), c.y + pcbnew.FromMM(vy))

    for view in views:
        bad_pad, bad_hole, bad_net, least = [], [], [], 1.0
        for fp in keys:
            ref = fp.GetReference()
            pads = [p for p in fp.Pads() if p.GetNumber() and p.IsOnLayer(view.lower)]
            holes = [p.GetEffectiveHoleShape() for p in fp.Pads() if p.HasHole()]
            if len(pads) != 2:
                bad_pad.append((ref, "パッドの数"))
            for n in "12":
                for q in ref_pad[n]:
                    # 参照のパッドの面積のうち、新しいパッドが覆う割合（10 × 10 の升で数える）
                    mine, hit = [p for p in pads if p.GetNumber() == n], 0
                    for i in range(10):
                        for j in range(10):
                            pos = spot(view, fp, mm(q.GetPosition().x) + mm(q.GetSize().x) * (i - 4.5) / 10,
                                       mm(q.GetPosition().y) + mm(q.GetSize().y) * (j - 4.5) / 10)
                            hit += any(p.GetEffectiveShape(view.lower).Collide(pos, 0) for p in mine)
                    least = min(least, hit / 100)
                    if hit < 85:
                        bad_pad.append((ref, n, f"{hit} %"))
            for x, y, rad in ref_hole:
                if not all(any(h.Collide(spot(view, fp, x + (rad - .02) * math.cos(k * math.pi / 12),
                                              y + (rad - .02) * math.sin(k * math.pi / 12)), 0) for h in holes)
                           for k in range(24)):
                    bad_hole.append((ref, x, y))
            for x, y in CHOC_PINS:          # 端子の中心から半径 1 mm が穴の中（ソケットの筒が入る）
                if not all(any(h.Collide(spot(view, fp, x + math.cos(k), y + math.sin(k), False), 0) for h in holes)
                           for k in range(6)):
                    bad_hole.append((ref, "端子", x, y))
            on = nets_of(fp, view.lower)
            if on.get("1") != N[(ref, "1")][0] or on.get("2") != N[(ref, "2")][0] or \
                    not on["1"].startswith("/COL") or on["2"] != nets_of(part["D" + ref[2:]])["2"]:
                bad_net.append((ref, on))
        x1, y1_, x2, y2 = TERMINAL_1
        short, outer = [], {}
        for fp in keys:
            ref = fp.GetReference()
            mine = [p for p in fp.Pads() if p.GetNumber() == "1" and p.IsOnLayer(view.lower)]
            corners = [spot(view, fp, x, y) for x in (x1, x2) for y in (y1_, y2)]
            if len(mine) != 1 or not all(mine[0].GetEffectiveShape(view.lower).Collide(c, 0) for c in corners):
                short.append(ref)
                continue
            size = mine[0].GetSize()
            want_w = CHOC_PAD_W - (SW1_TRIM if ref == "SW1" and view.lower == F else 0)
            if abs(mm(size.x) - want_w) > 0.001 or abs(mm(size.y) - 2.6) > 0.001:
                outer[ref] = (round(mm(size.x), 3), round(mm(size.y), 3))
        report(short, f"{view.hand}手: ソケットの端子（パッド 1 の側、中心から {x2} mm まで）がパッドに全部載る")
        report(sorted(outer.items()), f"{view.hand}手: パッド 1 は {CHOC_PAD_W} × 2.6 mm" + (f"、SW1 だけ {CHOC_PAD_W - SW1_TRIM:.2f} × 2.6" if view.lower == F else ""))
        report(bad_pad, f"{view.hand}手: 参照のパッドを同じ番号で覆う（一番少ない所で {100 * least:.0f} %、85 % 以上）")
        report(bad_hole, f"{view.hand}手: 参照の穴（中央 5.0、端子 3.0 × 2、3 本目の足 MP 1.6）と Choc の端子の位置が全部開いている")
        report(bad_net, f"{view.hand}手: パッド 1 = COL、パッド 2 = ダイオードのアノード")
    left_over = [(p.GetParentFootprint().GetReference()) for f in keys for p in f.Pads()
                 if p.HasHole() and p.GetAttribute() != pcbnew.PAD_ATTRIB_NPTH]
    report(left_over, "ソケットの穴は全部めっきなし（反対の手の端子と導通しない）")
    near = []
    for fp in b.GetFootprints():
        for h in fp.Pads():
            if h.GetAttribute() != pcbnew.PAD_ATTRIB_NPTH:
                continue
            for p in b.GetPads():
                if p.GetNumber() and (p.GetPosition() - h.GetPosition()).EuclideanNorm() < pcbnew.FromMM(12):
                    for L in (F, B):
                        if p.IsOnLayer(L) and p.GetEffectiveShape(L).Collide(h.GetEffectiveHoleShape(), pcbnew.FromMM(0.249)):
                            near.append((fp.GetReference(), p.GetParentFootprint().GetReference(), p.GetNumber()))
    report(near, "めっきなしの穴とすべてのパッドの間隔 0.25 mm 以上（両面）")

    # ---- 3. ダイオード
    print("== 3. ダイオードの向き")
    for view in views:
        bad = []
        for n in range(1, 21):
            fp = part[f"D{n}"]
            smd = {p.GetNumber(): p for p in fp.Pads()
                   if p.GetAttribute() == pcbnew.PAD_ATTRIB_SMD and p.IsOnLayer(view.lower)}
            k, a = smd["1"], smd["2"]
            if not (k.GetNetname() == N[(f"D{n}", "1")][0] and N[(f"D{n}", "1")][1] == "K" and k.GetNetname().startswith("/ROW")
                    and a.GetNetname() == N[(f"D{n}", "2")][0] == N[(f"SW{n}", "2")][0]):
                bad.append((f"D{n}", "ネット"))
            # 印: 部品の軸に直角な線のうち一番外の線（閉じた端）がカソード側
            ax = [local(view, fp, p.GetPosition())[0] for p in (k, a)]
            ends = []
            for g in fp.GraphicalItems():
                if g.GetLayer() == view.lower_silk and g.GetClass() == "PCB_SHAPE":
                    (x1, _), (x2, _) = (local(view, fp, v) for v in (g.GetStart(), g.GetEnd()))
                    if abs(x1 - x2) < 0.01:
                        ends.append(x1)
            if not ends or max(ends, key=abs) * ax[0] <= 0 or ax[0] * ax[1] >= 0:
                bad.append((f"D{n}", "印"))
        report(bad, f"{view.hand}手: 20 個とも、付ける面でパッド 1 = カソード = ROW、カソードの印も同じ側")

    # ---- 4. 電池
    print("== 4. 電池と電源スイッチ")

    def side_of(pads, sx, wanted):
        """付ける面から見て挿し口（補強パッドの側）を上にしたとき、wanted に合う信号パッドが左なら -1、右なら +1"""
        pt = lambda p: (sx * mm(p.GetPosition().x), mm(p.GetPosition().y))
        con = [p for p in pads if mm(max(p.GetSize().x, p.GetSize().y)) == 3.5]
        tab = [p for p in pads if p not in con]
        cx, cy = (sum(pt(p)[i] for p in con) / 2 for i in (0, 1))
        ux, uy = (sum(pt(p)[i] for p in tab) / 2 - (cx, cy)[i] for i in (0, 1))
        px, py = pt(next(p for p in con if wanted(p)))
        right = (-uy, ux)                       # 上向き (ux, uy) に対する右（y 下）
        return math.copysign(1, (px - cx) * right[0] + (py - cy) * right[1])
    # 市販の電池（PHR のプラグ、1 番 = 赤 = ＋）に合わせる。JST の 1 番の側は KiCad の足型（F 面）から
    jst = pcbnew.FootprintLoad(f"{KICAD_FP}/Connector_JST.pretty", "JST_PH_S2B-PH-SM4-TB_1x02-1MP_P2.00mm_Horizontal")
    want = side_of(list(jst.Pads()), 1, lambda p: p.GetNumber() == "1")
    was = side_of(list(old["右"].FindFootprintByReference("BT1").Pads()), -1, lambda p: p.GetNetname() == "Bat")   # 旧は B 面
    name = {-1: "左", 1: "右"}
    for view in views:
        j2 = part["J2"]
        pads = [p for p in j2.Pads() if p.IsOnLayer(view.lower)]
        one = side_of(pads, -view.sx, lambda p: p.GetNumber() == "1")          # 下の面を、その面の側から見る
        plus = side_of(pads, -view.sx, lambda p: p.GetNetname() == "/BATT")
        check(one == want, f"{view.hand}手: 挿し口を上にして、パッド 1 は{name[one]}（KiCad の JST PH の足型の 1 番は{name[want]}）")
        check(plus == want and plus == -was,
              f"{view.hand}手: 挿し口を上にして、＋（BATT）は{name[plus]}（JST の 1 番は{name[want]}、旧基板の ＋ は{name[was]}。旧基板とは逆になる）")
        nets = sorted((p.GetNumber(), p.GetNetname()) for p in pads if p.GetNumber())
        check(nets == [("1", "/BATT"), ("2", "GND")] == [(n, N[("J2", n)][0]) for n in "12"],
              f"{view.hand}手: パッド 1 = BATT、2 = GND（回路図も同じ。{nets}）")
        signs = {t.GetText(): t.GetPosition() for t in j2.GraphicalItems()
                 if t.GetClass() == "PCB_TEXT" and t.GetLayer() == view.lower_silk and t.GetText() in ("+", "-")}
        beside = {sign: min((p for p in pads if p.GetNumber()), key=lambda p: (p.GetPosition() - pos).EuclideanNorm()).GetNumber()
                  for sign, pos in signs.items()}
        check(beside == {"+": "1", "-": "2"}, f"{view.hand}手: 「+」の印はパッド 1、「-」はパッド 2 の横（{beside}）")
    # 電源スイッチ: 付ける面から見た KiCad の足型を、レバーが基板の左の縁（F から見て -x）を向くように置く
    msk = pcbnew.FootprintLoad(f"{KICAD_FP}/Button_Switch_SMD.pretty", "SW_SPDT_Shouhan_MSK12C02")
    sw21 = part["SW21"]
    pegs = [p for p in sw21.Pads() if p.HasHole()]
    mid = pcbnew.VECTOR2I(sum(p.GetPosition().x for p in pegs) // 2, sum(p.GetPosition().y for p in pegs) // 2)
    left_edge = mm(b.GetBoardEdgesBoundingBox().GetCenter().x)
    for d in b.GetDrawings():                       # スイッチの高さで一番近い縁
        if d.GetLayer() == pcbnew.Edge_Cuts and min(d.GetStart().y, d.GetEnd().y) <= mid.y <= max(d.GetStart().y, d.GetEnd().y):
            left_edge = min(left_edge, mm(d.GetStart().x))
    side, lever = {}, {}
    for view in views:
        m = -1 if view.lower == B else 1

        def at(x, y):
            """足型の座標（レバーは +y）-> 基板: +y が -x になる。B 面なら x が裏返る"""
            return pcbnew.VECTOR2I(mid.x - pcbnew.FromMM(y), mid.y + pcbnew.FromMM(m * x))
        bad, nets = [], {}
        for q in msk.Pads():
            x, y, w, h = (mm(v) for v in (*q.GetPosition(), *q.GetSize()))
            if q.HasHole():
                hit = [p for p in pegs if (p.GetPosition() - at(x, y)).EuclideanNorm() < 20000 and p.GetDrillSize().x >= q.GetDrillSize().x]
            else:
                # パッド 2 だけ外側の端を PAD2_TRIM 短くしてある（SW17 の 3 本目の足の穴との間隔のため）。残る範囲は全部覆う
                lo = -.45 if q.GetNumber() != "2" else -.45 + (PAD2_TRIM + .05) / h
                hit = [p for p in sw21.Pads() if p.IsOnLayer(view.lower) and not p.HasHole() and all(
                    p.GetEffectiveShape(view.lower).Collide(at(x + w * i, y + h * j), 0) for i in (-.45, .45) for j in (lo, .45))]
                nets[q.GetNumber()] = hit[0].GetNetname() if hit else None
            if len(hit) != 1:
                bad.append((q.GetNumber() or "穴", x, y))
        report(bad, f"{view.hand}手: SW21 の穴とパッドが KiCad の MSK12C02 と一致（レバーは基板の左の縁の側）")
        throws = [n for n in "13" if nets.get(n) == "/SWON"]
        check(nets.get("2") == "/BATT" and len(throws) == 1 and nets["1" if throws == ["3"] else "3"] == "/GATE",
              f"{view.hand}手: 共通端子（2）= BATT、片方の端子 = SWON、もう片方 = GATE（{nets}）")
        throws = throws or ["3" if view.lower == F else "1"]
        # 端子のある側（基板の y）-> ネット。レバーを倒した側の端子が共通端子とつながる
        lever[view.hand] = {("入" if at({"1": -2.25, "3": 2.25}[n], 0).y > mid.y else "切"): nets.get(n) for n in "13"}
        side[view.hand] = at({"1": -2.25, "3": 2.25}[throws[0]], 0).y - mid.y if throws else None
        tip = left_edge - mm(at(0.8, 2.85).x)
        words = {t.GetText(): t.GetPosition() for t in sw21.GraphicalItems()
                 if t.GetClass() == "PCB_TEXT" and t.GetLayer() == view.lower_silk}
        on_y = at({"1": -2.25, "3": 2.25}[throws[0]], 0).y if throws else mid.y
        check({"ON", "OFF"} <= set(words) and (words["ON"].y - mid.y) * (on_y - mid.y) > 0
              and (words["OFF"].y - mid.y) * (on_y - mid.y) < 0, f"{view.hand}手: ON の文字が SWON の端子の側、OFF が反対の側")
        check(0.5 <= tip <= 1.6, f"{view.hand}手: レバーの先が縁から {tip:.2f} mm 出る")
    check(side["右"] == side["左"], "SWON の端子は左右とも同じ側（レバーの入の向きが左右で同じ）")
    check({p.GetNetname() for p in part["U1"].Pads() if p.GetNumber() == "24"} == {"/BATIN"}, "BATIN → U1.24（両面とも）")
    check(all(p.GetAttribute() == pcbnew.PAD_ATTRIB_PTH for r in ("RSW1", "J1") for p in part[r].Pads()),
          "RSW1・J1 はスルーホール（どちらの面からも挿せる）")

    # ---- 5. マイコン
    u1 = part["U1"]
    board = pcbnew.SHAPE_POLY_SET()
    b.GetBoardPolygonOutlines(board)
    supermini(b, part, keys, N, board)

    # ---- 6. そのほか
    print("== 6. センサ・小物・アンテナ・線")
    oj = {p.GetNumber(): p for p in old["右"].FindFootprintByReference("J1").Pads()}
    name = {"3.3V": "VCC", "GND": "GND"}
    bad = [n for n, p in oj.items() for q in part["J1"].Pads() if q.GetNumber() == n and not (
        (p.GetPosition() - q.GetPosition()).EuclideanNorm() < 1000 and
        same_net(q.GetNetname(), None if p.GetNetname().startswith("unc") else name.get(p.GetNetname(), "/" + p.GetNetname())))]
    report(bad, "J1: 7 ピンとも旧右基板と同じ位置・同じ信号")
    bad = []
    for r in ("C1", "C2", "RSW1", "Q1", "R1", "JP1"):
        for p in part[r].Pads():
            for k in keys:
                x, y = local(views[0], k, p.GetPosition(), key_centre(k))
                if max(abs(x) - 7.5, abs(y) - 7.5) < mm(p.GetBoundingRadius()) * 0.7:
                    bad.append((r, k.GetReference()))
    report(sorted(set(bad)), "C1・C2・RSW1・Q1・R1・JP1 はスイッチの本体（15 × 15）の外（どちらの面でも当たらない）")
    y1 = max(mm(p.GetPosition().y) for p in u1.Pads()) + SM_END
    x0 = mm(u1.GetPosition().x)

    def zone(x1, x2):
        return pcbnew.SHAPE_RECT(pcbnew.VECTOR2I(pcbnew.FromMM(x0 + x1), pcbnew.FromMM(y1 - 5.9)),
                                 pcbnew.FromMM(x2 - x1), pcbnew.FromMM(5.9))
    fills = [z for z in b.Zones() if not z.GetIsRuleArea()]

    def copper(area):
        items = [t for t in b.GetTracks() if t.GetEffectiveShape().Collide(area, 0)]
        return items, [z.GetNetname() for z in fills if z.GetFilledPolysList(z.GetLayer()).Collide(area, 0)]
    items, poured = copper(zone(-6.2, 6.2))
    report([t.GetNetname() for t in items] + poured, "アンテナ側の端 5.9 mm、ピンの列の間に銅なし（両面、USB の反対の端 = 商品写真で確認）")
    band = [y1 - 5.9 + 5.9 * k / 10 for k in range(11)]       # 左の縁は斜め: この高さの帯で一番左
    left_edge_dx = min(dx / 20 for dx in range(-400, 1) for y in band[::10]
                       if board.Contains(pcbnew.VECTOR2I(pcbnew.FromMM(x0 + dx / 20), pcbnew.FromMM(y)))) - 0.1
    items, poured = copper(zone(left_edge_dx, 9.0))
    escape = {p.GetNetname() for p in u1.Pads() if p.GetNumber() in ("10", "11", "12", "15") and p.GetNetname()}
    report(sorted({t.GetNetname() for t in items} - escape) + poured,
           "同じ高さで左は基板の縁まで・右はモジュールの縁まで、10〜15 番ピンの引き出し以外の銅なし（両面）")
    inner = zone(-6.2, 6.2)
    near = {}
    for t in b.GetTracks():
        d = mm(t.GetEffectiveShape().GetClearance(inner))
        near[t.GetNetname()] = min(d, near.get(t.GetNetname(), 99))
    print("      その範囲の縁から線まで（近い順、上の辺の外も含む）: " +
          "、".join(f"{n} {d:.1f}" for n, d in sorted(near.items(), key=lambda v: v[1])[:7]) + " mm")
    items, _ = copper(zone(-10.2, 11.0))
    left = {}
    for t in items:
        key = (t.GetNetname(), "ビア" if t.GetClass() == "PCB_VIA" else b.GetLayerName(t.GetLayer()))
        x = [mm(t.GetStart().x) - x0, mm(t.GetEnd().x) - x0]
        n, a, c = left.get(key, (0, 99, -99))
        left[key] = (n + mm(t.GetLength()) if key[1] != "ビア" else n, min(a, *x), max(c, *x))
    print("      残る銅（右はモジュールの外 2 mm まで、U1 の中心からの x）: " + ("、".join(f"{n} {l} {v:.1f} mm x {a:+.1f}〜{c:+.1f}" for (n, l), (v, a, c) in sorted(left.items())) or "なし"))
    far = min((abs(mm(t.GetPosition().x) - x0) for t in b.GetTracks() if t.GetNetname() == "/BATIN"
               and t.GetEffectiveShape().Collide(zone(-30, 30), 0)), default=None)
    print("      BATIN: " + ("この高さを通らない" if far is None else f"この高さでは U1 の中心から {far:.1f} mm"))
    tracks = [t for t in b.GetTracks() if t.GetClass() == "PCB_TRACK"]
    thin = min((mm(t.GetWidth()) for t in tracks), default=0)
    check(tracks and thin >= 0.1999, f"配線の一番細い所 {thin:.3f} mm ≥ 0.2 mm（{len(tracks)} 本）")
    narrow = {n: min(mm(t.GetWidth()) for t in tracks if t.GetNetname() == n) for n in LIVE if n != "/GATE"}
    check(min(narrow.values()) >= 0.3999, "電源の線の一番細い所: " + "、".join(f"{n.strip('/')} {w:.2f}" for n, w in narrow.items()) + " mm（0.4 以上）")
    slots = [(f.GetReference(), p.GetNumber()) for f in b.GetFootprints() for p in f.Pads()
             if p.HasHole() and p.GetDrillSize().x != p.GetDrillSize().y]
    report(slots, "長穴なし（めっきあり・なしとも。JLCPCB の下限はめっきあり 0.5 mm）")
    small = [(t.GetText(), round(mm(t.GetTextSize().y), 2)) for f in [*b.GetFootprints(), b]
             for t in (list(f.GraphicalItems()) + [f.Reference(), f.Value()] if f is not b else list(b.GetDrawings())) if t.GetClass() in ("PCB_TEXT", "PCB_FIELD") and t.IsVisible()
             and t.GetLayer() in (pcbnew.F_SilkS, pcbnew.B_SilkS) and (t.GetTextSize().y < 999999 or t.GetTextThickness() < 149999)]
    report(sorted(set(small)), "シルクの文字は全部 高さ 1.0 mm・線 0.15 mm 以上")
    notes(b, board)
    collisions(b, part, keys, socket)
    option(b, part, lever, N)
    case_holes(b, part)
    print("== " + ("全部 OK" if ok_all else "NG あり"))
    sys.exit(0 if ok_all else 1)


if __name__ == "__main__":
    main()

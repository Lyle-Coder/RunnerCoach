# -*- coding: utf-8 -*-
"""全息扇形表盘（照片海报的风格化模板）：静态 SVG 叠加层。

设计来源：`preview/photo-share/holo/` 原型 v4。照片仍由 photocard 的 `<img>`
渲染，这里只输出叠在照片上的 1080×1350 透明 SVG 层（自带压暗、投影光束与品牌角标）。
数值全部来自 `actfacts.facts()`，与活动图 / 照片海报其他组件同一口径；缺数据的区块
直接不画，布局按剩余区块重新分配，不编造占位。纯函数、无网络/无数据库。
"""
from __future__ import annotations

import html
import math

from . import actfacts

W, H = 1080, 1350
ANCHOR = (398.0, 861.0)
R0 = 114.0
RAD = math.pi / 180.0

MONO = "Bahnschrift,'DIN Alternate',Consolas,'Segoe UI','PingFang SC',sans-serif"
SANS = "Bahnschrift,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif"

DEFAULTS = {
    "on": False,
    "spread": 100.0, "base": 48.0, "tilt": 32.0, "yaw": 14.0, "roll": -4.0,
    "radius": 640.0, "focal": 1700.0, "alpha": 1.0, "dim": 0.42,
    "scan": True, "particles": True, "curve": True, "glow": True,
}
_RANGES = {
    "spread": (60.0, 130.0), "base": (20.0, 80.0), "tilt": (0.0, 62.0),
    "yaw": (-35.0, 35.0), "roll": (-25.0, 25.0), "radius": (440.0, 700.0),
    "focal": (1100.0, 3200.0), "alpha": (0.5, 1.25), "dim": (0.0, 0.65),
}
_BOOLS = ("scan", "particles", "curve", "glow")

# 模板展示信息（photocard._all_templates 用）
TEMPLATE = {
    "id": "holo", "name": "全息投影",
    "desc": "把跑表当投影源：扇形全息表盘 + 弧形心率区间柱",
    "scrim": "none", "holo": True,
}

RINGS = [
    {"g0": .012, "g1": .400, "gap": 2.8, "margin": 1.4, "hiMax": 48},
    {"g0": .440, "g1": .720, "gap": 3.0, "margin": 1.4, "hiMax": 64},
    {"g0": .750, "g1": .985, "gap": 2.8, "margin": 1.2, "hiMax": 58},
]
# ring / side / orient / cw,ch 设计盒 / off 径向错落 / pad 内边距（数值同原型 v4）
BLOCKS = [
    {"id": "dist", "ring": 0, "side": "low", "orient": "rad", "cw": 236, "ch": 136,
     "maxS": 1.02, "off": 0.55, "pad": 6},
    {"id": "route", "ring": 0, "side": "high", "orient": "tan", "cw": 106, "ch": 168,
     "maxS": 1.04, "off": -0.10, "pad": 6},
    {"id": "pace", "ring": 1, "side": "low", "orient": "rad", "cw": 150, "ch": 180,
     "maxS": 1.08, "off": 0.70, "pad": 6},
    {"id": "zones", "ring": 1, "side": "high", "orient": "tan", "cw": 372, "ch": 126,
     "maxS": 1.06, "off": 0.05, "pad": 6, "polar": True},
    {"id": "time", "ring": 2, "side": "low", "orient": "rad", "cw": 124, "ch": 110,
     "maxS": 1.0, "off": 0.60, "pad": 5},
    {"id": "cad", "ring": 2, "side": "low", "orient": "rad", "cw": 132, "ch": 110,
     "maxS": 1.0, "off": -0.20, "pad": 5},
    {"id": "elev", "ring": 2, "side": "low", "orient": "rad", "cw": 140, "ch": 110,
     "maxS": 1.0, "off": -0.55, "pad": 5},
    {"id": "title", "ring": 2, "side": "high", "orient": "tan", "cw": 246, "ch": 64,
     "maxS": 1.42, "off": 0.15, "pad": 5},
    {"id": "hr", "ring": 2, "side": "high", "orient": "tan", "cw": 166, "ch": 136,
     "maxS": 1.04, "off": -0.45, "pad": 5},
]
ZONE_COLORS = ("#38BDF8", "#34D399", "#FBBF24", "#FB923C", "#F87171")
ZONE_NAMES = ("Z1", "Z2", "Z3", "Z4", "Z5")


def _clamp(v, lo, hi, default):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return float(default)
    if x != x:
        return float(default)
    return max(float(lo), min(float(hi), x))


def normalize_params(raw, *, on=None) -> dict:
    """收一份合法参数；缺省用默认值，`on` 显式给出时优先。"""
    out = dict(DEFAULTS)
    if isinstance(raw, dict):
        for k, (lo, hi) in _RANGES.items():
            if k in raw:
                out[k] = _clamp(raw.get(k), lo, hi, DEFAULTS[k])
        for k in _BOOLS:
            if k in raw:
                out[k] = bool(raw.get(k))
        if on is None and "on" in raw:
            out["on"] = bool(raw.get("on"))
    if on is not None:
        out["on"] = bool(on)
    return out


def is_holo(layout) -> bool:
    return bool(isinstance(layout, dict) and (layout.get("holo") or {}).get("on"))


def _esc(s) -> str:
    return html.escape(str(s if s is not None else ""), quote=True)


def _f1(v) -> str:
    return f"{float(v):.1f}"


def _f2(v) -> str:
    return f"{float(v):.2f}"


# ---------------------------------------------------------------- 投影数学
class _Proj:
    def __init__(self, params: dict):
        self.f = float(params["focal"])
        self.yaw = float(params["yaw"]) * RAD
        self.tilt = -float(params["tilt"]) * RAD
        self.roll = float(params["roll"]) * RAD
        self.ax, self.ay = ANCHOR

    def at(self, u: float, v: float):
        cy, sy = math.cos(self.yaw), math.sin(self.yaw)
        ct, stn = math.cos(self.tilt), math.sin(self.tilt)
        cr, sr = math.cos(self.roll), math.sin(self.roll)
        x1 = u * cy
        z1 = -u * sy
        y2 = v * ct + z1 * stn
        z2 = -v * stn + z1 * ct
        x3 = x1 * cr - y2 * sr
        y3 = x1 * sr + y2 * cr
        k = self.f / (self.f - z2)
        return self.ax + x3 * k, self.ay - y3 * k

    def P(self, r: float, phi_deg: float):
        a = phi_deg * RAD
        return self.at(r * math.cos(a), r * math.sin(a))


def _arc_pts(proj: _Proj, r: float, a0: float, a1: float, n: int):
    return [proj.P(r, a0 + (a1 - a0) * i / max(1, n)) for i in range(n + 1)]


def _path_of(pts) -> str:
    return " ".join(("M" if i == 0 else "L") + _f1(x) + " " + _f1(y)
                    for i, (x, y) in enumerate(pts))


def _sector(proj: _Proj, r0: float, r1: float, a0: float, a1: float, n: int = 56) -> str:
    outer = _arc_pts(proj, r1, a0, a1, n)
    inner = list(reversed(_arc_pts(proj, r0, a0, a1, n)))
    return _path_of(outer) + " " + " ".join("L" + _f1(x) + " " + _f1(y) for x, y in inner) + " Z"


# ---------------------------------------------------------------- 布局
def _measure_block(defn, s, D, rm):
    rext = (defn["cw"] if defn["orient"] == "rad" else defn["ch"]) * s
    wext = (defn["ch"] if defn["orient"] == "rad" else defn["cw"]) * s
    free = max(0.0, D - rext)
    rc = rm + defn["off"] * free / 2.0
    inner = max(8.0, rc - rext / 2.0 - defn["pad"])
    ang = 2.0 * math.atan((wext / 2.0 + defn["pad"]) / inner) / RAD
    return {"def": defn, "s": s, "Rext": rext, "Wext": wext, "rc": rc, "ang": ang}


def _width(items, gap):
    return sum(it["ang"] for it in items) + max(0, len(items) - 1) * gap


def _layout_cells(proj, a0, a1, r1, block_ids):
    span = a1 - a0
    rr = r1 - R0
    out = []
    blocks = [b for b in BLOCKS if b["id"] in block_ids]
    for ri, R in enumerate(RINGS):
        rA0 = R0 + R["g0"] * rr
        rB0 = R0 + R["g1"] * rr
        D = rB0 - rA0
        rm = (rA0 + rB0) / 2.0
        base = []
        for defn in blocks:
            if defn["ring"] != ri:
                continue
            lim = (D - 2 * defn["pad"]) / (defn["cw"] if defn["orient"] == "rad" else defn["ch"])
            base.append({"def": defn, "s0": min(defn["maxS"], lim, 1.3)})
        if not base:
            continue

        def measure(lst, f):
            return [_measure_block(b["def"], b["s0"] * f, D, rm) for b in lst]

        def width_of(items, gap):
            return _width(items, gap)

        base_low = [b for b in base if b["def"]["side"] == "low"]
        base_high = [b for b in base if b["def"]["side"] == "high"]
        avail = span - 2 * R["margin"]
        gap = R["gap"]
        f_high = 1.0
        if base_high and R["hiMax"]:
            if width_of(measure(base_high, 1.0), gap) > R["hiMax"]:
                lo, hi = 0.25, 1.0
                for _ in range(30):
                    mid = (lo + hi) / 2.0
                    if width_of(measure(base_high, mid), gap) <= R["hiMax"]:
                        lo = mid
                    else:
                        hi = mid
                f_high = lo
        both = bool(base_low and base_high)

        def ring_width(g):
            return (width_of(measure(base_low, g), gap)
                    + width_of(measure(base_high, f_high * g), gap)
                    + (gap if both else 0.0))

        g_scale = 1.0
        if ring_width(1.0) > avail:
            lo, hi = 0.2, 1.0
            for _ in range(32):
                mid = (lo + hi) / 2.0
                if ring_width(mid) <= avail:
                    lo = mid
                else:
                    hi = mid
            g_scale = lo
        lows = measure(base_low, g_scale)
        highs = measure(base_high, f_high * g_scale)
        phi = a0 + R["margin"]
        for it in lows:
            it["phi0"] = phi
            it["phi1"] = phi + it["ang"]
            it["phim"] = (it["phi0"] + it["phi1"]) / 2.0
            phi = it["phi1"] + gap
        if highs:
            wh = width_of(highs, gap)
            hp = a1 - R["margin"] - wh
            for it in highs:
                it["phi0"] = hp
                it["phi1"] = hp + it["ang"]
                it["phim"] = (it["phi0"] + it["phi1"]) / 2.0
                hp = it["phi1"] + gap
        for it in lows + highs:
            it["rA"] = it["rc"] - it["Rext"] / 2.0
            it["rB"] = it["rc"] + it["Rext"] / 2.0
        out.extend(lows)
        out.extend(highs)
    return out


# ---------------------------------------------------------------- 排版 token（全息层唯一一套）
# 字号/字距/字重/字色都从这儿取，各区块不再各写各的（之前 10~13 号、.9~1.9 字距、
# 四种描边色混着用，同一个层级在不同区块长得不一样）。
C_INK = "#F4FEFF"        # 主数字
C_UNIT = "#A6F2FF"       # 单位 / 副文案
C_LABEL = "#D8FBFF"      # 区块标签
C_IDX = "#9BEEFF"        # 区号 / 弱信息
C_LINE = "#7FE9FF"       # 线、描边
C_ACCENT = "#FFD08A"     # 强调点

FS_LABEL = 12.5          # 区块标签 / 区间标题
FS_IDX = 10.0            # 区号 01..07
FS_SUB = 13.0            # 副文案（日期、每公里…）
FS_VAL = {"xl": 72.0, "lg": 48.0, "md": 44.0, "sm": 36.0}
FS_UNIT = {"xl": 22.0, "lg": 15.0, "md": 14.0, "sm": 15.0}
FW_VAL = {"xl": 700, "lg": 700, "md": 700, "sm": 650}
FW_UNIT = 600

# 字宽表（em）：逐字贴面、标题定宽都要靠它，宁可比真实字宽略宽一点（留缝不叠字）
_AW = {
    **dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ",
               (.68, .62, .68, .70, .57, .55, .72, .72, .27, .52, .62, .53, .88,
                .72, .74, .60, .74, .65, .61, .60, .70, .65, .94, .64, .62, .61))),
    **dict(zip("abcdefghijklmnopqrstuvwxyz",
               (.55, .57, .53, .57, .55, .34, .55, .56, .25, .25, .53, .25, .85,
                .56, .57, .57, .57, .36, .50, .35, .56, .51, .73, .51, .51, .49))),
    **{c: .57 for c in "0123456789"},
    " ": .28, ".": .28, ",": .28, ":": .28, ";": .28, "-": .36, "/": .40,
    "'": .24, '"': .38, "@": .74, "·": .50, "_": .57, "+": .58, "%": .81,
    "!": .28, "?": .51, "(": .33, ")": .33, "#": .62, "&": .66, "…": 1.0, "—": 1.0,
    "（": 1.0, "）": 1.0, "，": 1.0, "、": 1.0, "。": 1.0,
}


def _adv(ch: str) -> float:
    if ord(ch) > 0x2E80:
        return 1.0
    return _AW.get(ch, 0.56)


def _text_width(txt: str, size: float, ls: float = 0.0) -> float:
    t = str(txt or "")
    if not t:
        return 0.0
    return sum(_adv(ch) for ch in t) * float(size) + ls * (len(t) - 1)


def _glyph_svg(matrix, ch, o):
    """单个字：用自己的仿射矩阵贴到扇面平面上（透视形变就靠这个）。"""
    s = (f'transform="matrix({matrix[0]:.4f} {matrix[1]:.4f} {matrix[2]:.4f} '
         f'{matrix[3]:.4f} {_f1(matrix[4])} {_f1(matrix[5])})" '
         f'font-size="{_f2(o.get("size", 12))}" font-weight="{o.get("w", 500)}" '
         f'fill="{o.get("fill", C_INK)}" fill-opacity="{o.get("op", 1)}" '
         f'font-family="{MONO if o.get("mono") else SANS}"')
    halo = o.get("halo")
    if halo:
        s += (f' stroke="#03111a" stroke-opacity="{o.get("halo_op", .45)}" '
              f'stroke-width="{_f2(halo)}" stroke-linejoin="round" paint-order="stroke"')
    return "<text " + s + ">" + _esc(ch) + "</text>"


def _wrap_text(body: str, txt: str, o: dict) -> str:
    """整串文字的外层 <g>：带 data-t（整串原文，给自检/无障碍读）+ 一次 glow 滤镜。"""
    t = " ".join(str(txt or "").split())
    attrs = f' data-t="{_esc(t)}"' if len(t) > 1 else ""
    gv = o.get("glow")
    if gv:
        gid = "#hc-glowBig" if gv == "big" else ("#hc-glowSoft" if gv == "soft" else "#hc-glow")
        return f'<g{attrs} filter="url({gid})">{body}</g>'
    return f"<g{attrs}>{body}</g>" if attrs else body


def _polar_aff(proj: "_Proj", r: float, phi: float):
    """极坐标处的一阶仿射：+x 沿顺时针切线，+y 朝圆心（向下阅读）。"""
    a = phi * RAD
    cph, sph = math.cos(a), math.sin(a)
    u0, v0 = r * cph, r * sph
    b1 = (sph, -cph)
    b2 = (-cph, -sph)
    p0 = proj.at(u0, v0)
    px = proj.at(u0 + b1[0], v0 + b1[1])
    py = proj.at(u0 + b2[0], v0 + b2[1])
    return (px[0] - p0[0], px[1] - p0[1], py[0] - p0[0], py[1] - p0[1], p0[0], p0[1])


def _pTxt(proj, r, phi, txt, o, glow_f=""):
    """极坐标文字（心率区间标签）：逐字贴着弧的切线摆，每个字用自己的透视仿射。"""
    o = o or {}
    txt = str(txt or "")
    if not txt:
        return ""
    size = float(o.get("size", 12))
    ls = float(o.get("ls", 0))
    total = _text_width(txt, size, ls)
    anchor = o.get("anchor", "start")
    off = -(total / 2.0 if anchor == "middle" else total if anchor == "end" else 0.0)
    parts = []
    arc = off
    for ch in txt:
        a = _adv(ch) * size
        if ch.strip():
            # 字的前进方向是顺时针（phi 减小的方向），别写反，否则整串读出来是镜像
            parts.append(_glyph_svg(_polar_aff(proj, r, phi - arc / max(1.0, r) / RAD), ch, o))
        arc += a + ls
    return _wrap_text("".join(parts), txt, o)


class _Cell:
    def __init__(self, defn, measure, phi0, phi1, rA, rB, proj, params):
        self.id = defn["id"]
        self.orient = defn["orient"]
        self.polar = bool(defn.get("polar"))
        self.cw = float(defn["cw"])
        self.ch = float(defn["ch"])
        self.s = measure["s"]
        self.phi0 = phi0
        self.phi1 = phi1
        self.phim = (phi0 + phi1) / 2.0
        self.rA = rA
        self.rB = rB
        self.rc = (rA + rB) / 2.0
        self.proj = proj
        self.params = params
        a = self.phim * RAD
        cph, sph = math.cos(a), math.sin(a)
        if self.orient == "rad":
            self.b1 = (cph, sph)
            self.b2 = (sph, -cph)
        else:
            self.b1 = (sph, -cph)
            self.b2 = (-cph, -sph)
        self.cu = self.rc * cph
        self.cv = self.rc * sph
        self.sector = _sector(proj, rA, rB, phi0, phi1, 44)
        self.arc_out = _path_of(_arc_pts(proj, rB, phi0, phi1, 40))
        self.arc_in = _path_of(_arc_pts(proj, rA, phi0, phi1, 40))
        p0, q0 = proj.P(rA, phi0), proj.P(rB, phi0)
        p1, q1 = proj.P(rA, phi1), proj.P(rB, phi1)
        self.edge0 = "M" + _f1(p0[0]) + " " + _f1(p0[1]) + " L" + _f1(q0[0]) + " " + _f1(q0[1])
        self.edge1 = "M" + _f1(p1[0]) + " " + _f1(p1[1]) + " L" + _f1(q1[0]) + " " + _f1(q1[1])

    def plane(self, x, y):
        dx = (x - self.cw / 2.0) * self.s
        dy = (y - self.ch / 2.0) * self.s
        return (self.cu + self.b1[0] * dx + self.b2[0] * dy,
                self.cv + self.b1[1] * dx + self.b2[1] * dy)

    def pt(self, x, y):
        u, v = self.plane(x, y)
        return self.proj.at(u, v)

    def aff(self, x, y):
        p = self.plane(x, y)
        pu = self.plane(x + 1, y)
        pv = self.plane(x, y + 1)
        p0 = self.proj.at(p[0], p[1])
        px = self.proj.at(pu[0], pu[1])
        py = self.proj.at(pv[0], pv[1])
        return (px[0] - p0[0], px[1] - p0[1], py[0] - p0[0], py[1] - p0[1], p0[0], p0[1])

    def text(self, x, y, txt, o=None):
        """逐字贴面：每个字用自己的仿射（x,y 处的一阶投影），整串会随扇面透视
        产生近大远小/梯形收敛；只用一个仿射时整串像一张平贴的贴纸。"""
        o = dict(o or {})
        txt = str(txt or "")
        if not txt:
            return ""
        if o.get("glow") and not self.params.get("glow"):
            o.pop("glow", None)
        if o.get("glow") and "halo" not in o:
            o.pop("halo", None)
        elif o.get("halo") is None:
            o["halo"] = 2.0
            o["halo_op"] = .58
        size = float(o.get("size", 12))
        ls = float(o.get("ls", 0))
        total = _text_width(txt, size, ls)
        anchor = o.get("anchor", "start")
        cx = x - (total / 2.0 if anchor == "middle" else total if anchor == "end" else 0.0)
        parts = []
        for ch in txt:
            a = _adv(ch) * size
            if ch.strip():
                parts.append(_glyph_svg(self.aff(cx, y), ch, o))
            cx += a + ls
        return _wrap_text("".join(parts), txt, o)

    def tw(self, txt, size, ls=0.0):
        """设计盒坐标下的字宽（单位同设计盒，用于把单位紧跟数字 / 标签排版）。"""
        return _text_width(txt, size, ls)

    def line(self, x1, y1, x2, y2, o=None):
        o = o or {}
        p, q = self.pt(x1, y1), self.pt(x2, y2)
        s = (f'x1="{_f1(p[0])}" y1="{_f1(p[1])}" x2="{_f1(q[0])}" y2="{_f1(q[1])}" '
             f'stroke="{o.get("stroke", "#7FE9FF")}" stroke-width="{o.get("w", 1)}" '
             f'opacity="{o.get("op", 1)}"')
        if o.get("dash"):
            s += f' stroke-dasharray="{o["dash"]}"'
        if o.get("cap"):
            s += f' stroke-linecap="{o["cap"]}"'
        if o.get("glow") and self.params.get("glow"):
            s += ' filter="url(#hc-glow)"'
        return "<line " + s + "/>"

    def path(self, pts, o=None):
        o = o or {}
        d = " ".join(("M" if i == 0 else "L") + _f1(p[0]) + " " + _f1(p[1])
                     for i, p in enumerate(self.pt(x, y) for x, y in pts))
        s = f'd="{d}" fill="{o.get("fill", "none")}"'
        if o.get("stroke"):
            s += (f' stroke="{o["stroke"]}" stroke-width="{o.get("w", 1)}" '
                  f'opacity="{o.get("op", 1)}"')
        if o.get("cap"):
            s += f' stroke-linecap="{o["cap"]}"'
        if o.get("join"):
            s += f' stroke-linejoin="{o["join"]}"'
        if o.get("dash"):
            s += f' stroke-dasharray="{o["dash"]}"'
        if o.get("glow") and self.params.get("glow"):
            s += ' filter="url(#hc-glow)"'
        return "<path " + s + "/>"

    def dot(self, x, y, r, attrs):
        p = self.pt(x, y)
        return (f'<circle cx="{_f1(p[0])}" cy="{_f1(p[1])}" r="{_f2(r)}" {attrs}/>')

    # ---- 切线区块（orient=tan：与径向垂直的文字）的极坐标贴面 ----
    # 以前这些区块整块用中点处的切平面铺：中间贴弧、两头离弧，看起来像贴在扇面上
    # 的矩形横条。这里把设计盒 (x,y) 直接映射成 (弧角, 半径)：x 沿弧、y 沿半径，
    # 文字/分隔线/图表一起随扇面弯，和心率区间的 _pTxt 同一套投影。
    def _polar_map(self, x, y):
        r = self.rc - (y - self.ch / 2.0) * self.s
        phi = self.phim - (x - self.cw / 2.0) * self.s / max(1.0, self.rc) / RAD
        return r, phi

    def pol_pt(self, x, y):
        r, phi = self._polar_map(x, y)
        return self.proj.P(r, phi)

    def pol_text(self, x, y, txt, o=None):
        """沿弧排布的文字：x 定起始角、y 定基线半径；逐字用各自位置的极坐标仿射。"""
        o = dict(o or {})
        txt = str(txt or "")
        if not txt:
            return ""
        if o.get("glow") and not self.params.get("glow"):
            o.pop("glow", None)
        if o.get("glow") and "halo" not in o:
            o.pop("halo", None)
        elif o.get("halo") is None:
            o["halo"] = 2.0
            o["halo_op"] = .58
        # 设计盒里的字号是相对区块尺度的，贴到扇面上要乘区块缩放 s
        size = float(o.get("size", 12)) * self.s
        ls = float(o.get("ls", 0)) * self.s
        o["size"] = size
        r, phi = self._polar_map(x, y)
        total = _text_width(txt, size, ls)
        anchor = o.get("anchor", "start")
        off = -(total / 2.0 if anchor == "middle" else total if anchor == "end" else 0.0)
        parts = []
        arc = off
        for ch in txt:
            a = _adv(ch) * size
            if ch.strip():
                # 阅读方向是顺时针（phi 减小），写反整串会镜像
                parts.append(_glyph_svg(
                    _polar_aff(self.proj, r, phi - arc / max(1.0, r) / RAD), ch, o))
            arc += a + ls
        return _wrap_text("".join(parts), txt, o)

    def _stroke_attr(self, o):
        s = (f' stroke="{o.get("stroke", C_LINE)}" stroke-width="{o.get("w", 1)}" '
             f'opacity="{o.get("op", 1)}"')
        if o.get("cap"):
            s += f' stroke-linecap="{o["cap"]}"'
        if o.get("join"):
            s += f' stroke-linejoin="{o["join"]}"'
        if o.get("dash"):
            s += f' stroke-dasharray="{o["dash"]}"'
        if o.get("glow") and self.params.get("glow"):
            s += ' filter="url(#hc-glow)"'
        return s

    def pol_line(self, x1, y1, x2, y2, o=None):
        """极坐标直线：同一半径的横线走弧，同一角度的竖线走半径，斜线按极坐标插值。"""
        o = o or {}
        if abs(y1 - y2) < 1e-6:
            r, p1 = self._polar_map(x1, y1)
            _, p2 = self._polar_map(x2, y2)
            lo, hi = (p2, p1) if p1 > p2 else (p1, p2)
            n = max(6, min(48, int((hi - lo) * 1.4) + 4))
            pts = _arc_pts(self.proj, r, lo, hi, n)
        elif abs(x1 - x2) < 1e-6:
            pts = [self.pol_pt(x1, y1), self.pol_pt(x2, y2)]
        else:
            n = 16
            pts = []
            for i in range(n + 1):
                t = i / float(n)
                pts.append(self.pol_pt(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t))
        return f'<path d="{_path_of(pts)}" fill="none"{self._stroke_attr(o)}/>'

    def pol_path(self, pts, o=None):
        """折线/填充区：每个顶点先落到极坐标再到投影面（HR 曲线、路线、填充面）。"""
        o = o or {}
        pp = [self.pol_pt(x, y) for x, y in pts]
        s = f'<path d="{_path_of(pp)}" fill="{o.get("fill", "none")}"'
        if o.get("stroke"):
            s += self._stroke_attr(o)
        return s + "/>"

    def pol_dot(self, x, y, r, attrs):
        p = self.pol_pt(x, y)
        return f'<circle cx="{_f1(p[0])}" cy="{_f1(p[1])}" r="{_f2(r)}" {attrs}/>'


def _fit_title(t: str, max_w: float = 222.0):
    """把活动名排进 title 区块（设计盒宽 max_w）：一行放得下就用一行（21→14 号），
    放不下折两行，第二行还放不下才省略 —— 不再靠「18 字截断」猜宽度（会溢出边界）。"""
    t = " ".join(str(t or "").split()) or "跑步记录"
    for fs in (21.0, 19.0, 17.0, 15.0, 14.0):
        if _text_width(t, fs) <= max_w:
            return [t], fs
    fs = 14.0
    cut, acc = 0, 0.0
    for i, ch in enumerate(t):
        w = _adv(ch) * fs
        if acc + w > max_w:
            break
        acc += w
        cut = i + 1
    cut = max(1, cut)
    if cut >= len(t):
        return [t], fs
    l1 = t[:cut].rstrip()
    l2 = t[cut:].lstrip()
    if _text_width(l2, fs) > max_w:
        while l2 and _text_width(l2 + "…", fs) > max_w:
            l2 = l2[:-1]
        l2 = l2.rstrip() + "…"
    return [l1, l2], fs


def _norm_series(vals, n=34):
    vv = [float(v) for v in (vals or []) if v is not None]
    if len(vv) < 4:
        return []
    if len(vv) > 48:
        step = max(1, len(vv) // 48)
        vv = vv[::step]
        if len(vv) < 4:
            return []
    lo, hi = min(vv), max(vv)
    if hi - lo <= 1e-9:
        return [0.5 for _ in vv]
    m = len(vv)
    return [0.12 + 0.82 * (v - lo) / (hi - lo) for v in vv]


# ---------------------------------------------------------------- 主渲染
def build_svg(facts: dict, params: dict | None = None) -> str:
    """返回叠在照片上的全息扇形表盘 SVG（1080×1350，透明背景）。"""
    P = normalize_params(params, on=True)
    proj = _Proj(P)
    a0 = float(P["base"]) - float(P["spread"]) / 2.0
    a1 = float(P["base"]) + float(P["spread"]) / 2.0
    span = a1 - a0
    r1 = float(P["radius"])
    alpha = float(P["alpha"])
    dim = float(P["dim"])
    glow_on = bool(P["glow"])

    f = facts if isinstance(facts, dict) else {}
    vals = f.get("values") or {}
    charts = f.get("charts") or {}
    avail = f.get("avail") or {}
    text = f.get("text") or {}

    def val(k):
        d = vals.get(k) or {}
        return str(d.get("value") or "—"), str(d.get("unit") or "")

    title = str(text.get("title") or "").strip()
    dt_txt = str(text.get("datetime") or "").strip()
    dist_v, dist_u = val("distance")
    pace_v, pace_u = val("pace")
    dur_v, _ = val("duration")
    elev_v, elev_u = val("elevation")
    hr_v, hr_u = val("hr")
    cad_v, cad_u = val("cadence")
    is_bike = (pace_u == "km/h")

    # 哪些区块有数据
    active = {"title"}
    if avail.get("distance"):
        active.add("dist")
    if avail.get("pace"):
        active.add("pace")
    if avail.get("duration"):
        active.add("time")
    if avail.get("elevation"):
        active.add("elev")
    if avail.get("hr"):
        active.add("hr")
    if avail.get("cadence"):
        active.add("cad")
    if avail.get("track") and len(charts.get("track") or []) >= 2:
        active.add("route")
    zr = charts.get("zones") or []
    ztot = sum(float(z or 0) for z in zr[:5])
    zones = []
    if avail.get("hrzones") and ztot > 0:
        for i, z in enumerate(zr[:5]):
            v = float(z or 0)
            if v > 0:
                zones.append((ZONE_NAMES[i], v / ztot, ZONE_COLORS[i]))
    if zones:
        active.add("zones")

    items = _layout_cells(proj, a0, a1, r1, active)
    cells = []
    for it in items:
        defn = it["def"]
        cells.append(_Cell(defn, it, it["phi0"], it["phi1"], it["rA"], it["rB"], proj, P))
    cell_by_id = {c.id: c for c in cells}

    # ---------- 各区块内容 ----------
    def draw_block(c: _Cell) -> str:
        s = c.s
        # 与径向垂直的区块（tan：title / hr / route）：文字、分隔线、图表整块贴合
        # 扇面弧度；rad 区块的阅读方向本来就是半径方向，仍走原来的切平面。
        curv = c.orient == "tan" and not c.polar
        T = c.pol_text if curv else c.text
        L = c.pol_line if curv else c.line
        PTH = c.pol_path if curv else c.path
        DOT = c.pol_dot if curv else c.dot
        g = ""

        # 统一排版：标签 / 区号 / 主数字+单位 各只有一个写法
        def tag(x, y, txt, anchor="start"):
            return T(x, y, txt, {"size": FS_LABEL, "ls": 1.0, "fill": C_LABEL,
                                 "op": .96, "anchor": anchor})

        def no(x, y, n):
            return T(x, y, n, {"size": FS_IDX, "mono": True, "ls": 1.0, "fill": C_IDX,
                               "op": .66, "anchor": "end"})

        def big(x, y, v, key, unit="", glow="soft", gap=6, max_w=0.0):
            """主数字 + 紧跟单位；超出区块可用宽度时整体等比缩（不再各自写死字号）。"""
            size = FS_VAL[key]
            us = FS_UNIT[key]
            full = c.tw(v, size) + ((gap + c.tw(unit, us)) if unit else 0.0)
            if max_w and full > max_w:
                k = max(0.62, max_w / full)
                size *= k
                us *= k
                gap *= k
            out = T(x, y, v, {"size": size, "w": FW_VAL[key], "mono": True,
                              "fill": C_INK, "glow": glow})
            if unit:
                out += T(x + c.tw(v, size) + gap, y, unit,
                         {"size": us, "w": FW_UNIT, "mono": True, "fill": C_UNIT, "op": .95})
            return out

        if c.id == "dist":
            g += tag(2, 19, "DISTANCE · 本次距离")
            g += no(234, 19, "01")
            g += L(2, 29, 234, 29, {"stroke": C_LINE, "w": 1.1, "op": .4})
            g += big(0, 106, dist_v, "xl", dist_u, glow="big", gap=7, max_w=232)
            g += L(2, 122, 112, 122, {"stroke": C_LINE, "w": 1, "op": .32})

        elif c.id == "pace":
            lab, sub = ("AVG SPEED · 平均速度", "") if is_bike else ("AVG PACE · 平均配速", "每公里")
            g += tag(2, 46, lab)
            g += no(140, 46, "02")
            g += L(2, 58, 148, 58, {"stroke": C_LINE, "w": 1.1, "op": .38})
            g += big(0, 118, pace_v, "lg", pace_u, glow=True, gap=6, max_w=146)
            if sub:
                g += T(2, 142, sub, {"size": FS_SUB, "ls": .7, "fill": C_UNIT, "op": .92})
            g += L(2, 156, 148, 156, {"stroke": C_LINE, "w": 1, "op": .28})

        elif c.id == "route":
            g += tag(53, 16, "ROUTE · 路线", "middle")
            g += no(98, 160, "03")
            track = charts.get("track") or []
            step = max(1, len(track) // 80)
            keep = track[::step]
            if keep[-1] != track[-1]:
                keep.append(track[-1])
            xy = []
            try:
                from .activity import project as _proj_track
                xy = _proj_track(keep, 92, 126, pad=0)
            except Exception:      # noqa: BLE001
                xy = []
            if len(xy) >= 2:
                xs = [p[0] for p in xy]
                ys = [p[1] for p in xy]
                minx, maxx = min(xs), max(xs)
                miny, maxy = min(ys), max(ys)
                sx = 92.0 / (maxx - minx) if maxx - minx > 1e-9 else 0.0
                sy = 126.0 / (maxy - miny) if maxy - miny > 1e-9 else 0.0
                k = min(sx, sy) if (sx and sy) else 0.0
                ox = 6 + (92 - (maxx - minx) * k) / 2.0
                oy = 26 + (126 - (maxy - miny) * k) / 2.0
                pts = [(ox + (x - minx) * k, oy + (y - miny) * k) for x, y in xy]
            else:
                pts = []
            g += L(6, 26, 6, 152, {"stroke": C_LINE, "w": .8, "op": .2})
            g += L(98, 26, 98, 152, {"stroke": C_LINE, "w": .8, "op": .2})
            g += L(6, 26, 98, 26, {"stroke": C_LINE, "w": .7, "op": .16, "dash": "2 4"})
            if pts:
                g += PTH(pts, {"stroke": "rgba(126,240,255,.30)", "w": 8.5 * s,
                               "cap": "round", "join": "round"})
                g += PTH(pts, {"stroke": "#E9FDFF", "w": 2.2 * s, "cap": "round",
                               "join": "round", "glow": True})
                p0, p1 = pts[0], pts[-1]
                gf = ' filter="url(#hc-glow)"' if glow_on else ""
                g += DOT(p0[0], p0[1], 3.8 * s, f'fill="{C_LINE}"{gf}')
                g += DOT(p0[0], p0[1], 7.4 * s,
                         f'fill="none" stroke="{C_LINE}" stroke-width="1.1" opacity=".55"')
                g += DOT(p1[0], p1[1], 3.9 * s, f'fill="{C_ACCENT}"{gf}')
                g += DOT(p1[0], p1[1], 7.8 * s,
                         f'fill="none" stroke="{C_ACCENT}" stroke-width="1.1" opacity=".6"')

        elif c.id == "hr":
            g += tag(5, 19, "HEART RATE · 心率")
            g += no(158, 19, "04")
            g += big(4, 66, hr_v, "md", hr_u, glow=True, gap=5, max_w=154)
            series = _norm_series(charts.get("hr")) if P.get("curve") else []
            if series:
                x0, x1, yb, yt = 6, 160, 126, 88
                g += L(x0, yb, x1, yb, {"stroke": C_LINE, "w": 1, "op": .36})
                g += L(x0, (yb + yt) / 2, x1, (yb + yt) / 2,
                       {"stroke": C_LINE, "w": .8, "op": .18, "dash": "3 5"})
                g += L(x0, yt, x1, yt, {"stroke": C_LINE, "w": .8, "op": .18, "dash": "3 5"})
                n = len(series)
                pts = [(x0 + (x1 - x0) * i / (n - 1), yb - v * (yb - yt))
                       for i, v in enumerate(series)]
                # 填充底边沿基线弧多采样几段：切线区块里一条直弦会切进扇形内侧
                area = pts + [(x1, yb)] + [(x1 + (x0 - x1) * i / 12.0, yb)
                                            for i in range(13)]
                g += PTH(area, {"fill": "url(#hc-hrArea)"})
                g += PTH(pts, {"stroke": "#E9FDFF", "w": 2.1 * s, "join": "round",
                               "cap": "round", "glow": True})
                ep = pts[-1]
                gf = ' filter="url(#hc-glow)"' if glow_on else ""
                g += DOT(ep[0], ep[1], 3.3 * s, f'fill="{C_ACCENT}"{gf}')

        elif c.id == "time":
            g += tag(3, 36, "TIME · 用时")
            g += no(112, 36, "05")
            g += big(2, 76, dur_v, "sm", glow="soft", max_w=116)

        elif c.id == "cad":
            g += tag(3, 36, "CADENCE · 步频")
            g += no(120, 36, "06")
            g += big(2, 76, cad_v, "sm", cad_u, glow="soft", gap=4, max_w=122)

        elif c.id == "elev":
            g += tag(3, 35, "ELEV · 爬升")
            g += no(128, 35, "07")
            series = _norm_series(charts.get("elev")) if P.get("curve") else []
            sx0 = 96 if (not series or len(elev_v) <= 3) else 104
            g += big(2, 77, elev_v, "sm", elev_u, glow="soft", gap=5, max_w=sx0 - 6)
            if series:
                x0, x1, yb, yt = sx0, 136, 86, 58
                g += L(x0, yb, x1, yb, {"stroke": C_LINE, "w": 1, "op": .32})
                n = len(series)
                pts = [(x0 + (x1 - x0) * i / (n - 1), yb - v * (yb - yt))
                       for i, v in enumerate(series)]
                area = pts + [(x1, yb), (x0, yb)]
                g += PTH(area, {"fill": "url(#hc-elevArea)"})
                g += PTH(pts, {"stroke": "#DDFBFF", "w": 1.7 * s, "join": "round",
                               "cap": "round", "glow": True})

        elif c.id == "title":
            lines, t_fs = _fit_title(title)
            g += L(4, 10, 4, 56, {"stroke": C_LINE, "w": 2.2, "op": .78})
            gf = ' filter="url(#hc-glow)"' if glow_on else ""
            g += c.dot(4, 7, 2.6, f'fill="{C_ACCENT}"{gf}')
            if len(lines) == 1:
                g += T(16, 26, lines[0], {"size": t_fs, "w": 700, "fill": C_INK})
                dy = 49
            else:
                g += T(16, 20, lines[0], {"size": t_fs, "w": 700, "fill": C_INK})
                g += T(16, 37, lines[1], {"size": t_fs, "w": 700, "fill": C_INK})
                dy = 54
            if dt_txt:
                g += T(16, dy, dt_txt, {"size": FS_SUB, "mono": True, "ls": 1.0,
                                        "fill": C_UNIT, "op": .96})

        elif c.id == "zones" and c.polar:
            g += _draw_zones(c, proj, zones, P, glow_on)
        return g

    def _draw_zones(c: _Cell, proj: _Proj, zlist, params, glow_on) -> str:
        g = ""
        s = c.s
        gf = ' filter="url(#hc-glow)"' if glow_on else ""
        r_in = c.rA + 9 * s
        r_out = c.rB - 8 * s
        r_title = r_out - 16 * s
        g += _pTxt(proj, r_title, c.phim, "HR ZONES · 心率区间",
                   {"size": FS_LABEL * 1.12 * s, "ls": 1.0 * s, "fill": C_LABEL, "op": .96,
                    "anchor": "middle", "halo": 2.4 * s, "halo_op": .8}, "")
        bars_top = r_out - 27 * s
        bars_bot = r_in + 3 * s
        n = len(zlist)
        band = (bars_top - bars_bot) / max(1, n)
        bar_w = max(4.0, min(11.0 * s, band * .52))
        phi_bar0 = c.phi0 + 3.0
        phi_bar_end = c.phi1 - 12.0
        max_share = max(z[1] for z in zlist) or 1.0
        bar_span = max(2.0, phi_bar_end - phi_bar0)
        lab_size = FS_LABEL * 0.92 * s
        for i, (zname, share, color) in enumerate(zlist):
            rc = bars_bot + band * (i + .5)
            ang1 = phi_bar0 + (share / max_share) * bar_span
            arc = _arc_pts(proj, rc, phi_bar0, ang1, 16)
            track = _path_of(_arc_pts(proj, rc, phi_bar0, phi_bar_end, 20))
            d = _path_of(arc)
            g += (f'<path d="{track}" fill="none" stroke="rgba(127,233,255,.26)" '
                  f'stroke-width="{_f2(bar_w)}" stroke-linecap="round"/>')
            g += (f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{_f2(bar_w + 4)}" '
                  f'stroke-linecap="round" opacity=".22" filter="url(#hc-soft)"/>')
            g += (f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{_f2(bar_w)}" '
                  f'stroke-linecap="round" opacity=".96"{gf}/>')
            e = proj.P(rc, ang1)
            g += (f'<circle cx="{_f1(e[0])}" cy="{_f1(e[1])}" r="{_f2(2.4 * s)}" '
                  f'fill="#F4FEFF" opacity=".92"{gf}/>')
            # 标签跟着柱端走；每行半径不同（band > 字高）所以不会互相压住，
            # 只需要保证不出区块边界
            txt = f"{zname} {round(share * 100)}%"
            w_ang = (_text_width(txt, lab_size) + 8.0) / max(60.0, rc) / RAD
            # 字往 phi 减小方向读：起点（左端）角 = 柱端 + 缝 + 整串角宽
            phi = ang1 + 1.7 + w_ang
            if phi > c.phi1 - 1.0:
                phi = c.phi1 - 1.0
            if phi - w_ang < ang1 + 0.6:         # 柱太长放不下 → 收进柱内右对齐
                g += _pTxt(proj, rc, ang1 - 1.4, txt,
                           {"size": lab_size, "mono": True, "fill": C_INK, "op": .98,
                            "anchor": "end", "halo": 2.0 * s, "halo_op": .8}, "")
                continue
            g += _pTxt(proj, rc, phi, txt,
                       {"size": lab_size, "mono": True, "fill": C_INK, "op": .98,
                        "halo": 2.0 * s, "halo_op": .8}, "")
        return g

    # ---------- defs ----------
    defs = []
    # 区块底：从「浅青雾面」改成「深色玻璃」，亮底照片上文字才立得住
    defs.append(
        f'<radialGradient id="hc-cellFillA" gradientUnits="userSpaceOnUse" cx="{ANCHOR[0]}" '
        f'cy="{ANCHOR[1]}" r="{_f1(r1 + 40)}">'
        '<stop offset="0%" stop-color="#0E4256" stop-opacity=".34"/>'
        '<stop offset="30%" stop-color="#0B3446" stop-opacity=".28"/>'
        '<stop offset="66%" stop-color="#09293A" stop-opacity=".24"/>'
        '<stop offset="100%" stop-color="#082230" stop-opacity=".20"/></radialGradient>')
    defs.append(
        f'<radialGradient id="hc-cellFillB" gradientUnits="userSpaceOnUse" cx="{ANCHOR[0]}" '
        f'cy="{ANCHOR[1]}" r="{_f1(r1 + 40)}">'
        '<stop offset="0%" stop-color="#104A60" stop-opacity=".30"/>'
        '<stop offset="30%" stop-color="#0C3A4E" stop-opacity=".25"/>'
        '<stop offset="66%" stop-color="#0A2E40" stop-opacity=".21"/>'
        '<stop offset="100%" stop-color="#082536" stop-opacity=".18"/></radialGradient>')
    defs.append(
        f'<radialGradient id="hc-beamGrad" gradientUnits="userSpaceOnUse" cx="{ANCHOR[0]}" '
        f'cy="{ANCHOR[1]}" r="{_f1(r1 + 30)}">'
        '<stop offset="0%" stop-color="#D6FCFF" stop-opacity=".46"/>'
        '<stop offset="18%" stop-color="#7FE9FF" stop-opacity=".22"/>'
        '<stop offset="46%" stop-color="#40CFFF" stop-opacity=".09"/>'
        '<stop offset="100%" stop-color="#2FA8FF" stop-opacity="0"/></radialGradient>')
    defs.append(
        f'<radialGradient id="hc-spill" gradientUnits="userSpaceOnUse" cx="{ANCHOR[0]}" '
        f'cy="{ANCHOR[1]}" r="300">'
        '<stop offset="0%" stop-color="#CFFAFF" stop-opacity=".40"/>'
        '<stop offset="22%" stop-color="#6FE6FF" stop-opacity=".24"/>'
        '<stop offset="55%" stop-color="#33C4FF" stop-opacity=".08"/>'
        '<stop offset="100%" stop-color="#33C4FF" stop-opacity="0"/></radialGradient>')
    # 表盘光源：只留一圈柔光，表盘内容要透得出来（投影源得看得见）
    defs.append(
        f'<radialGradient id="hc-flare" gradientUnits="userSpaceOnUse" cx="{ANCHOR[0]}" '
        f'cy="{ANCHOR[1]}" r="92">'
        '<stop offset="0%" stop-color="#F2FEFF" stop-opacity=".16"/>'
        '<stop offset="46%" stop-color="#A6F4FF" stop-opacity=".12"/>'
        '<stop offset="74%" stop-color="#7FE9FF" stop-opacity=".30"/>'
        '<stop offset="88%" stop-color="#4FD8FF" stop-opacity=".16"/>'
        '<stop offset="100%" stop-color="#3EC8FF" stop-opacity="0"/></radialGradient>')
    defs.append(
        f'<radialGradient id="hc-dimGrad" gradientUnits="userSpaceOnUse" cx="{ANCHOR[0]}" '
        f'cy="{ANCHOR[1]}" r="900">'
        '<stop offset="0%" stop-color="#02060C" stop-opacity="0"/>'
        '<stop offset="20%" stop-color="#02060C" stop-opacity="0"/>'
        '<stop offset="52%" stop-color="#02060C" stop-opacity=".55"/>'
        '<stop offset="100%" stop-color="#02060C" stop-opacity="1"/></radialGradient>')
    defs.append(
        '<linearGradient id="hc-hrArea" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0%" stop-color="#63E8FF" stop-opacity=".46"/>'
        '<stop offset="100%" stop-color="#63E8FF" stop-opacity=".02"/></linearGradient>')
    defs.append(
        '<linearGradient id="hc-elevArea" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0%" stop-color="#63E8FF" stop-opacity=".40"/>'
        '<stop offset="100%" stop-color="#63E8FF" stop-opacity=".02"/></linearGradient>')
    defs.append(
        '<linearGradient id="hc-sheen" x1="0" y1="0" x2="1" y2="1">'
        '<stop offset="0%" stop-color="#9BEEFF" stop-opacity="0"/>'
        '<stop offset="34%" stop-color="#B9F8FF" stop-opacity=".10"/>'
        '<stop offset="48%" stop-color="#FFFFFF" stop-opacity=".06"/>'
        '<stop offset="64%" stop-color="#7FE9FF" stop-opacity=".03"/>'
        '<stop offset="100%" stop-color="#7FE9FF" stop-opacity="0"/></linearGradient>')
    defs.append(
        '<filter id="hc-glow" x="-80%" y="-80%" width="260%" height="260%">'
        '<feGaussianBlur in="SourceGraphic" stdDeviation="3.6" result="b1"/>'
        '<feGaussianBlur in="SourceGraphic" stdDeviation="8" result="b2"/>'
        '<feMerge><feMergeNode in="b2"/><feMergeNode in="b1"/>'
        '<feMergeNode in="b1"/><feMergeNode in="SourceGraphic"/></feMerge></filter>')
    defs.append(
        '<filter id="hc-glowBig" x="-90%" y="-90%" width="280%" height="280%">'
        '<feGaussianBlur in="SourceGraphic" stdDeviation="4.2" result="b1"/>'
        '<feGaussianBlur in="SourceGraphic" stdDeviation="13" result="b2"/>'
        '<feMerge><feMergeNode in="b2"/><feMergeNode in="b2"/>'
        '<feMergeNode in="b1"/><feMergeNode in="SourceGraphic"/></feMerge></filter>')
    defs.append(
        '<filter id="hc-glowSoft" x="-80%" y="-80%" width="260%" height="260%">'
        '<feGaussianBlur in="SourceGraphic" stdDeviation="2.2" result="b1"/>'
        '<feGaussianBlur in="SourceGraphic" stdDeviation="4.6" result="b2"/>'
        '<feMerge><feMergeNode in="b2"/><feMergeNode in="b1"/>'
        '<feMergeNode in="SourceGraphic"/></feMerge></filter>')
    defs.append(
        '<filter id="hc-soft" x="-40%" y="-40%" width="180%" height="180%">'
        '<feGaussianBlur in="SourceGraphic" stdDeviation="5"/></filter>')
    defs.append(
        '<filter id="hc-bloomBig" x="-25%" y="-25%" width="150%" height="150%">'
        '<feGaussianBlur in="SourceGraphic" stdDeviation="12"/></filter>')
    defs.append(
        '<filter id="hc-haze" x="-30%" y="-30%" width="160%" height="160%">'
        '<feGaussianBlur in="SourceGraphic" stdDeviation="26"/></filter>')
    defs.append(
        '<pattern id="hc-scan" width="5" height="5" patternUnits="userSpaceOnUse">'
        '<rect y="0" width="5" height="1.25" fill="#9BEEFF" fill-opacity=".6"/></pattern>')
    defs.append(
        '<pattern id="hc-bands" width="920" height="150" patternUnits="userSpaceOnUse" '
        'patternTransform="rotate(-14)">'
        '<rect width="920" height="44" fill="#9BEEFF" opacity=".06"/>'
        '<rect y="78" width="920" height="16" fill="#FFFFFF" opacity=".04"/></pattern>')
    for c in cells:
        defs.append(f'<clipPath id="hc-cp-{c.id}"><path d="{c.sector}"/></clipPath>')
    all_cells = " ".join(c.sector for c in cells) if cells else "M0 0"
    defs.append(f'<clipPath id="hc-cellsClip"><path d="{all_cells}"/></clipPath>')
    # 扇面羽化遮罩：把两条径向直边和内外缘都糊掉，扇面不再是「一块玻璃板」
    defs.append(
        f'<filter id="hc-feather" filterUnits="userSpaceOnUse" x="0" y="0" '
        f'width="{W}" height="{H}"><feGaussianBlur stdDeviation="15"/></filter>')
    fan_d = _sector(proj, R0 + 4, r1 + 22, a0 - 3.0, a1 + 3.0, 64)
    defs.append(
        f'<mask id="hc-fanMask" maskUnits="userSpaceOnUse" x="0" y="0" '
        f'width="{W}" height="{H}"><rect x="0" y="0" width="{W}" height="{H}" fill="#000"/>'
        f'<path d="{fan_d}" fill="#fff" filter="url(#hc-feather)"/></mask>')

    # ---------- 输出 ----------
    out = ["<defs>" + "".join(defs) + "</defs>"]
    glow_f = ' filter="url(#hc-glow)"' if glow_on else ""

    # 照片压暗 + 扇面内局部压暗（只压扇面，扇面外照片保持原样）
    if dim > 0:
        out.append(f'<rect x="0" y="0" width="{W}" height="{H}" fill="url(#hc-dimGrad)" '
                   f'opacity="{dim:.3f}"/>')
    scrim_op = min(0.58, (0.18 + 0.42 * dim)) * min(1.0, alpha)
    out.append(f'<rect x="0" y="0" width="{W}" height="{H}" fill="#04202C" '
               f'opacity="{scrim_op:.3f}" mask="url(#hc-fanMask)"/>')
    out.append(f'<circle cx="{ANCHOR[0]}" cy="{ANCHOR[1]}" r="300" fill="url(#hc-spill)" '
               f'style="mix-blend-mode:screen" opacity="{.5 * min(1.15, alpha + .1):.3f}"/>')

    out.append(f'<g opacity="{alpha:.3f}">')

    # 1) 投影光束 + 雾化光晕 + 光丝（整组走羽化遮罩，没有硬直边）
    beam = _sector(proj, 70, r1 + 26, a0 - 0.8, a1 + 0.8, 64)
    out.append('<g mask="url(#hc-fanMask)">')
    out.append(f'<path d="{_sector(proj, R0, r1 + 6, a0 - 2, a1 + 2, 56)}" fill="#3FD2FF" '
               f'opacity=".14" filter="url(#hc-haze)" style="mix-blend-mode:screen"/>')
    out.append(f'<path d="{beam}" fill="url(#hc-beamGrad)" '
               f'style="mix-blend-mode:screen" opacity=".7"/>')
    out.append("</g>")
    if P.get("particles"):
        import random
        rnd = random.Random(99117)
        for _ in range(9):
            phi = a0 + 5 + rnd.random() * max(1.0, span - 10)
            p = proj.P(R0 + 30 + rnd.random() * 40, phi)
            q = proj.P(r1 * (.55 + rnd.random() * .45), phi)
            out.append(f'<line x1="{_f1(p[0])}" y1="{_f1(p[1])}" x2="{_f1(q[0])}" '
                       f'y2="{_f1(q[1])}" stroke="#B9F8FF" stroke-width="{0.8 + rnd.random():.1f}" '
                       f'opacity="{.08 + rnd.random() * .1:.2f}" style="mix-blend-mode:screen"/>')

    # 2) 表盘发射光环（只画环，不糊表盘）
    out.append(f'<circle cx="{ANCHOR[0]}" cy="{ANCHOR[1]}" r="118" fill="none" '
               f'stroke="#7FE9FF" stroke-width="10" opacity=".18" filter="url(#hc-soft)"/>')
    out.append(f'<circle cx="{ANCHOR[0]}" cy="{ANCHOR[1]}" r="92" fill="url(#hc-flare)"/>')
    out.append(f'<circle cx="{ANCHOR[0]}" cy="{ANCHOR[1]}" r="96" fill="none" stroke="#CFFAFF" '
               f'stroke-width="1.9" opacity=".9"{glow_f}/>')
    out.append(f'<circle cx="{ANCHOR[0]}" cy="{ANCHOR[1]}" r="105" fill="none" stroke="#9BF1FF" '
               f'stroke-width="1.2" opacity=".55" stroke-dasharray="2 9" stroke-linecap="round"/>')
    out.append(f'<circle cx="{ANCHOR[0]}" cy="{ANCHOR[1]}" r="112" fill="none" stroke="#FFD08A" '
               f'stroke-width="1.1" opacity=".42" stroke-dasharray="34 150"/>')
    ticks = []
    for i in range(36):
        phi = i * 10
        ra = 99 + (0 if i % 3 == 0 else 2)
        rb = 102.5
        aa = phi * RAD
        x1, y1 = ANCHOR[0] + math.cos(aa) * ra, ANCHOR[1] + math.sin(aa) * ra
        x2, y2 = ANCHOR[0] + math.cos(aa) * rb, ANCHOR[1] + math.sin(aa) * rb
        ticks.append(f'<line x1="{_f1(x1)}" y1="{_f1(y1)}" x2="{_f1(x2)}" y2="{_f1(y2)}" '
                     f'stroke="#BFF8FF" stroke-width="{1.2 if i % 3 == 0 else .8}" '
                     f'opacity="{.55 if i % 3 == 0 else .28}"/>')
    out.append("".join(ticks))

    # 3) 导引弧 + 极坐标网格 + 表盘基环
    out.append(f'<path d="{_path_of(_arc_pts(proj, r1, a0, a1, 64))}" fill="none" '
               f'stroke="#8AEBFF" stroke-width="6" opacity=".14" filter="url(#hc-soft)"/>')
    grid = []
    n_rad = int(round(span / 5.0))
    for i in range(n_rad + 1):
        phi = a0 + span * i / max(1, n_rad)
        p = proj.P(R0 + 12, phi)
        q = proj.P(r1 - 4, phi)
        grid.append(f'<line x1="{_f1(p[0])}" y1="{_f1(p[1])}" x2="{_f1(q[0])}" y2="{_f1(q[1])}" '
                    f'stroke="#8AEBFF" stroke-width="{1 if i % 3 == 0 else .7}" '
                    f'opacity="{.085 if i % 3 == 0 else .045}"/>')
    n_ring = max(3, int(round((r1 - R0) / 66.0)))
    for i in range(1, n_ring):
        rr = R0 + (r1 - R0) * i / n_ring
        grid.append(f'<path d="{_path_of(_arc_pts(proj, rr, a0 + .6, a1 - .6, 60))}" fill="none" '
                    f'stroke="#8AEBFF" stroke-width=".8" opacity=".055" stroke-dasharray="1 7"/>')
    out.append("".join(grid))
    base_arc = _path_of(_arc_pts(proj, R0 + 4, a0, a1, 64))
    out.append(f'<path d="{base_arc}" fill="none" stroke="#7FE9FF" stroke-width="7" '
               f'opacity=".20" filter="url(#hc-soft)"/>')
    out.append(f'<path d="{base_arc}" fill="none" stroke="#B9F8FF" stroke-width="1.4" '
               f'opacity=".42" stroke-dasharray="26 7"/>')
    gr1 = R0 + (r1 - R0) * .44
    gr2 = R0 + (r1 - R0) * .75
    out.append(f'<path d="{_path_of(_arc_pts(proj, gr1, a0 + 1, a1 - 1, 56))}" fill="none" '
               f'stroke="#7FE9FF" stroke-width="1" opacity=".10" stroke-dasharray="2 10"/>')
    out.append(f'<path d="{_path_of(_arc_pts(proj, gr2, a0 + 1, a1 - 1, 56))}" fill="none" '
               f'stroke="#7FE9FF" stroke-width="1" opacity=".10" stroke-dasharray="2 10"/>')

    # 4) 背景粒子
    if P.get("particles"):
        import random
        rnd = random.Random(424242)
        dots = []
        for _ in range(58):
            rr = R0 + 10 + rnd.random() * max(1.0, r1 - R0 - 26)
            phi = a0 + 2 + rnd.random() * max(1.0, span - 4)
            p = proj.P(rr, phi)
            rad = .7 + rnd.random() * 1.9
            warm = rnd.random() > .86
            dots.append(f'<circle cx="{_f1(p[0])}" cy="{_f1(p[1])}" r="{rad:.2f}" '
                        f'fill="{"#FFD08A" if warm else "#C8FAFF"}" '
                        f'opacity="{.18 + rnd.random() * .58:.2f}" style="mix-blend-mode:screen"/>')
        out.append("".join(dots))

    # 5) 扇环区块
    bloom_paths = []
    for idx, c in enumerate(cells):
        fill = "hc-cellFillB" if idx % 2 else "hc-cellFillA"
        out.append(f'<path d="{c.sector}" fill="url(#{fill})"/>')
        out.append(f'<g clip-path="url(#hc-cp-{c.id})">{draw_block(c)}</g>')
        out.append(f'<path d="{c.arc_out}" fill="none" stroke="#6FE6FF" stroke-width="9" '
                   f'opacity=".30" filter="url(#hc-soft)"/>')
        out.append(f'<path d="{c.arc_out}" fill="none" stroke="#E0FDFF" stroke-width="2.1" '
                   f'opacity=".98" stroke-linecap="round"{glow_f}/>')
        out.append(f'<path d="{c.arc_in}" fill="none" stroke="#7FE9FF" stroke-width="1.1" '
                   f'opacity=".38"/>')
        # 两条径向直边只留很淡的细线：扇面外轮廓靠弧线，不靠直边
        out.append(f'<path d="{c.edge0}" fill="none" stroke="rgba(155,238,255,.16)" stroke-width="1"/>')
        out.append(f'<path d="{c.edge1}" fill="none" stroke="rgba(155,238,255,.16)" stroke-width="1"/>')
        out.append(f'<path d="{c.arc_in}" fill="none" stroke="#CFFAFF" stroke-width="3.2" '
                   f'opacity=".42" filter="url(#hc-soft)"/>')
        q0, q1 = proj.P(c.rB, c.phi0), proj.P(c.rB, c.phi1)
        out.append(f'<circle cx="{_f1(q0[0])}" cy="{_f1(q0[1])}" r="2.8" fill="#E6FCFF" '
                   f'opacity=".9"{glow_f}/>')
        out.append(f'<circle cx="{_f1(q1[0])}" cy="{_f1(q1[1])}" r="2.8" fill="#E6FCFF" '
                   f'opacity=".9"{glow_f}/>')
        bloom_paths.append(f'<path d="{c.arc_out}" fill="none" stroke="#9BEEFF" stroke-width="4.5" opacity=".9"/>'
                           f'<path d="{c.arc_in}" fill="none" stroke="#57DCFF" stroke-width="2.6" opacity=".7"/>')
    if glow_on:
        out.append('<g style="mix-blend-mode:screen" opacity=".7" filter="url(#hc-bloomBig)">'
                   + "".join(bloom_paths)
                   + f'<circle cx="{ANCHOR[0]}" cy="{ANCHOR[1]}" r="96" fill="none" stroke="#7FE9FF" '
                     'stroke-width="7" opacity=".7"/>'
                   + f'<path d="{_path_of(_arc_pts(proj, r1, a0, a1, 64))}" fill="none" '
                     'stroke="#4FD8FF" stroke-width="4" opacity=".7"/></g>')

    # 6) 扫描线 / 干涉光带 / 斜向流光（只铺在区块内）
    if P.get("scan"):
        out.append('<g clip-path="url(#hc-cellsClip)">'
                   + f'<rect x="{_f1(ANCHOR[0] - 280)}" y="{_f1(ANCHOR[1] - 840)}" '
                     'width="1120" height="990" fill="url(#hc-scan)" opacity=".16"/>'
                   + f'<rect x="0" y="0" width="{W}" height="{H}" fill="url(#hc-bands)" '
                     'opacity=".7" style="mix-blend-mode:screen"/>'
                   + f'<rect x="0" y="0" width="{W}" height="{H}" fill="url(#hc-sheen)" '
                     'opacity=".7" style="mix-blend-mode:screen"/></g>')

    # 7) 外缘刻度 + 断口支架弧
    n_t = int(round(span / 2.5))
    ticks = []
    for i in range(n_t + 1):
        phi = a0 + span * i / max(1, n_t)
        major = (i % 5 == 0)
        p1 = proj.P(r1 + 2, phi)
        p2 = proj.P(r1 + (16 if major else 8), phi)
        ticks.append(f'<line x1="{_f1(p1[0])}" y1="{_f1(p1[1])}" x2="{_f1(p2[0])}" '
                     f'y2="{_f1(p2[1])}" stroke="#A6F4FF" stroke-width="{1.6 if major else .9}" '
                     f'opacity="{.72 if major else .34}"/>')
    out.append("".join(ticks))
    for fa, fb in ((.03, .22), (.25, .47), (.50, .70), (.73, .965)):
        A0, B0 = a0 + span * fa, a0 + span * fb
        out.append(f'<path d="{_path_of(_arc_pts(proj, r1 + 22, A0, B0, 22))}" fill="none" '
                   f'stroke="#8AEBFF" stroke-width="2.6" stroke-linecap="round" '
                   f'opacity=".8"{glow_f}/>')
        e1, e2 = proj.P(r1 + 12, A0), proj.P(r1 + 31, A0)
        e3, e4 = proj.P(r1 + 12, B0), proj.P(r1 + 31, B0)
        out.append(f'<line x1="{_f1(e1[0])}" y1="{_f1(e1[1])}" x2="{_f1(e2[0])}" '
                   f'y2="{_f1(e2[1])}" stroke="#CFFAFF" stroke-width="1.5" opacity=".7"/>')
        out.append(f'<line x1="{_f1(e3[0])}" y1="{_f1(e3[1])}" x2="{_f1(e4[0])}" '
                   f'y2="{_f1(e4[1])}" stroke="#CFFAFF" stroke-width="1.5" opacity=".7"/>')

    # 8) 右下角品牌角标（唯一留在扇面外的信息）
    out.append('<g opacity=".58"><circle cx="744" cy="1300" r="5" fill="none" stroke="#CFFAFF" '
               'stroke-width="1.8"/><circle cx="744" cy="1300" r="1.6" fill="#FFD08A"/>'
               f'<text x="1038" y="1306" text-anchor="end" font-size="17" letter-spacing="4" '
               f'fill="#E6FCFF" font-family="{MONO}">RUNNERCOACH // HOLO</text></g>')

    out.append("</g>")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" '
            f'width="{W}" height="{H}">' + "".join(out) + "</svg>")


def overlay_html(facts: dict, params: dict | None = None) -> str:
    """编辑器 / 成图共用的叠加层（外包一层 .holo 定位 div）。"""
    return '<div class="holo">' + build_svg(facts, params) + "</div>"

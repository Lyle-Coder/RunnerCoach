# -*- coding: utf-8 -*-
"""同类训练对比页（/compare?g=…）与历史页「同类」分段的组卡片。

服务端渲染：A/B 选择、指标切换、快速对比全部走查询参数（`?g=&a=&b=&metric=`），
图表是 Python 生成的 inline SVG，不依赖前端脚本，离线可用。
样式全部收在 `.cmp` 作用域内、颜色取主题 CSS 变量（浅色/方舟皮肤也能看）。
"""
from __future__ import annotations

import html
import math
from urllib.parse import urlencode

from . import artbase as _ARB
from . import comparegroups as CG
from . import similar as SM
from . import ui

# ---- 指标词表（所有训练类型共用，组里用 metrics[] 挑） ---------------------
METRICS = {
    "v": {"label": "垂直速度", "unit": "m/min", "dp": 1, "hint": "单趟爬升 ÷ 用时，爬楼的「速度」"},
    "dur": {"label": "用时", "unit": "s", "dp": 0, "hint": "单趟从一楼爬到顶层的耗时"},
    "pace": {"label": "配速", "unit": "/km", "dp": 0, "hint": "每公里用时（自动圈），越低越快"},
    "hr": {"label": "均心率", "unit": "bpm", "dp": 0, "hint": "单元平均心率：看趋势，不追单点"},
    "hrmax": {"label": "峰值心率", "unit": "bpm", "dp": 0, "hint": "单元最高心率，反映最吃力处"},
    "pwr": {"label": "功率", "unit": "W", "dp": 0, "hint": "单元平均功率（需手表支持跑步功率）"},
    "cad": {"label": "步频", "unit": "spm", "dp": 0, "hint": "爬楼步频 150–170；巡航跑约 185–190"},
    "stride": {"label": "步幅", "unit": "cm", "dp": 0, "hint": "步幅 = 速度 ÷ 步频，变大不一定好，要看配速"},
    "sets": {"label": "组数", "unit": "组", "dp": 0, "hint": "该动作类别的力量组数"},
    "reps": {"label": "次数", "unit": "次", "dp": 0, "hint": "该动作类别的总次数（reps）"},
}

C_A = "var(--ink-3,#8296AE)"
C_B = "var(--cyan,#4EC4D6)"
C_TXT = "var(--ink-3,#8296AE)"
C_GRID = "var(--line,#26303c)"
C_BG = "var(--surface,#0C151B)"


def _esc(v) -> str:
    return html.escape(str(v if v is not None else ""), quote=True)


def _one(qs: dict, key: str, default: str = "") -> str:
    vals = qs.get(key) or [default]
    return str(vals[0] if vals and vals[0] is not None else default).strip()


def _q(**kw) -> str:
    return urlencode({k: v for k, v in kw.items() if v not in (None, "")})


def _idx(qs: dict, key: str, n: int, default: int) -> int:
    try:
        v = int(_one(qs, key, ""))
    except (TypeError, ValueError):
        return default
    return v if 0 <= v < n else default


def _md2(date: str) -> str:
    return date[5:].replace("-", "/") if len(date or "") >= 10 else str(date or "")


# ---- 数字格式（与原型 JS 对齐） --------------------------------------------
def _f0(v) -> str:
    if v is None:
        return "—"
    try:
        return str(int(math.floor(float(v) + 0.5)))
    except (TypeError, ValueError):
        return "—"


def _f1(v) -> str:
    if v is None:
        return "—"
    try:
        return f"{float(v):.1f}"
    except (TypeError, ValueError):
        return "—"


def _f2(v) -> str:
    if v is None:
        return "—"
    try:
        return f"{float(v):.2f}"
    except (TypeError, ValueError):
        return "—"


def _fmt_pace(sec) -> str:
    if sec is None:
        return "—"
    try:
        s = int(math.floor(float(sec) + 0.5))
    except (TypeError, ValueError):
        return "—"
    return f"{s // 60}′{s % 60:02d}″"


def _fmt_dur(sec) -> str:
    return _fmt_pace(sec)


def _fmt_tick(t) -> str:
    try:
        f = float(t)
    except (TypeError, ValueError):
        return str(t)
    return str(int(f)) if f.is_integer() else f"{f:.1f}"


def _axis_fmt(key: str, t) -> str:
    return _fmt_pace(t) if key == "pace" else _fmt_tick(t)


def _mfmt(key: str, v) -> str:
    if v is None:
        return "—"
    if key == "pace":
        return _fmt_pace(v)
    m = METRICS.get(key) or {}
    dp = int(m.get("dp") or 0)
    try:
        return f"{float(v):.{dp}f}" if dp else _f0(v)
    except (TypeError, ValueError):
        return "—"


def _unit_label(g: dict, n: int) -> str:
    return str(g.get("axisTpl") or "{n}").replace("{n}", str(n))


# ---- SVG 工具 --------------------------------------------------------------
def _nice_ticks(mn: float, mx: float, n: int):
    if mn == mx:
        mn -= 1
        mx += 1
    span = mx - mn
    mag = 10 ** math.floor(math.log10(span / n))
    best = mag * 10
    for c in (1, 2, 5):
        st = c * mag
        if span / st <= n * 1.35:
            best = st
            break
    lo = math.floor(mn / best) * best
    hi = math.ceil(mx / best) * best
    ticks = []
    k = 0
    while True:
        v = round(lo + k * best, 6)
        if v > hi + best * 0.001:
            break
        ticks.append(v)
        k += 1
    return lo, hi, ticks


def _svg(w: int, h: int, inner: str) -> str:
    return (f'<svg viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" '
            f'preserveAspectRatio="xMidYMid meet">{inner}</svg>')


def _best_of(sess: dict, kind: str):
    us = sess.get("units") or []
    if kind in ("steady", "interval"):
        vals = [u.get("pace") for u in us if u.get("pace") is not None]
        return min(vals) if vals else None
    if kind == "strength":
        return None
    vals = [u.get("v") for u in us if u.get("v") is not None]
    return max(vals) if vals else None


# ---- 逐单元折线（爬楼 / 巡航跑） ------------------------------------------
def _focus_line(A: dict, B: dict, g: dict, key: str) -> str:
    m = METRICS.get(key) or METRICS["v"]
    W, H, L, R, T, Bm = 480, 226, 34, 8, 26, 26
    pw, ph = W - L - R, H - T - Bm
    ua, ub = A.get("units") or [], B.get("units") or []
    n_max = max(len(ua), len(ub))
    vals = []
    for u in ua + ub:
        v = u.get(key)
        if v is not None:
            vals.append(float(v))
    if not vals or n_max == 0:
        return '<p class="cmp-hint">该指标没有数据</p>'
    vmin, vmax = min(vals), max(vals)
    pad = max((vmax - vmin) * 0.14, vmax * 0.025 or 1)
    lo, hi, ticks = _nice_ticks(vmin - pad, vmax + pad, 3)

    def X(i):
        return L + (i + 0.5) / n_max * pw

    def Y(v):
        return T + (1 - (v - lo) / (hi - lo)) * ph

    s = []
    for t in ticks:
        y = Y(t)
        s.append(f'<line x1="{L}" y1="{y:.1f}" x2="{W - R}" y2="{y:.1f}" '
                 f'stroke="{C_GRID}" stroke-width="1"/>')
        s.append(f'<text x="{L - 5}" y="{y + 3:.1f}" font-size="9.5" fill="{C_TXT}" '
                 f'text-anchor="end">{_esc(_axis_fmt(key, t))}</text>')
    for i in range(n_max):
        s.append(f'<text x="{X(i):.1f}" y="{H - 7}" font-size="9.5" fill="{C_TXT}" '
                 f'text-anchor="middle">{_esc(_unit_label(g, i + 1))}</text>')
    s.append(f'<text x="{L}" y="11" font-size="9.5" fill="{C_TXT}">'
             f'{_esc(m["label"])} · {_esc(m["unit"])}</text>')

    def draw(sess, color, is_a):
        out, path, pts = [], [], []
        for i, u in enumerate(sess.get("units") or []):
            v = u.get(key)
            if v is None:
                continue
            x, y = X(i), Y(float(v))
            pts.append((x, y, float(v), i))
            path.append((" L" if path else "M") + f"{x:.1f},{y:.1f}")
        if not path:
            return ""
        d = "".join(path)
        out.append(f'<path d="{d}" fill="none" stroke="{color}" '
                   f'stroke-width="{1.8 if is_a else 2.3}"'
                   + (' stroke-dasharray="4 3"' if is_a else "")
                   + ' stroke-linejoin="round" stroke-linecap="round"/>')
        for x, y, v, i in pts:
            val = _mfmt(key, v)
            tip = (f"{_unit_label(g, i + 1)} · {sess['week']} {sess['date'][5:]}："
                   f"{val} {m['unit']}")
            out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{3.1 if is_a else 3.5}" '
                       f'fill="{C_BG if is_a else color}" stroke="{color}" stroke-width="1.7">'
                       f'<title>{_esc(tip)}</title></circle>')
            if not is_a:
                out.append(f'<text x="{x:.1f}" y="{y - 9:.1f}" font-size="9.5" '
                           f'fill="{color}" text-anchor="middle">{_esc(val)}</text>')
        return "".join(out)

    s.append(draw(A, C_A, True))
    s.append(draw(B, C_B, False))
    return _svg(W, H, "".join(s))


# ---- 力量：逐动作分组柱状图 ------------------------------------------------
def _focus_bars(A: dict, B: dict, g: dict, key: str) -> str:
    m = METRICS.get(key) or METRICS["sets"]
    cats, seen = [], set()
    for sess in (A, B):
        for u in sess.get("units") or []:
            nm = u.get("name") or ""
            if nm not in seen:
                seen.add(nm)
                cats.append(nm)
    if not cats:
        return '<p class="cmp-hint">该指标没有数据</p>'
    W, H, L, R, T, Bm = 480, 252, 30, 6, 28, 52
    pw, ph = W - L - R, H - T - Bm

    def val(sess, name):
        for u in sess.get("units") or []:
            if (u.get("name") or "") == name:
                return float(u.get(key) or 0)
        return 0.0

    vmax = 1.0
    for c in cats:
        vmax = max(vmax, val(A, c), val(B, c))
    _, hi, ticks = _nice_ticks(0, vmax * 1.15, 3)
    slot = pw / len(cats)
    bw = min(16.0, slot * 0.3)
    gap = min(3.0, slot * 0.08)

    def Y(v):
        return T + (1 - v / hi) * ph

    s = []
    for t in ticks:
        y = Y(t)
        s.append(f'<line x1="{L}" y1="{y:.1f}" x2="{W - R}" y2="{y:.1f}" '
                 f'stroke="{C_GRID}" stroke-width="1"/>')
        s.append(f'<text x="{L - 5}" y="{y + 3:.1f}" font-size="9.5" fill="{C_TXT}" '
                 f'text-anchor="end">{_esc(_fmt_tick(t))}</text>')
    s.append(f'<text x="{L}" y="11" font-size="9.5" fill="{C_TXT}">'
             f'{_esc(m["label"])} · {_esc(m["unit"])}</text>')
    for i, c in enumerate(cats):
        cx = L + slot * i + slot / 2
        va, vb = val(A, c), val(B, c)
        xa = cx - bw - gap / 2
        xb = cx + gap / 2

        def bar(x, v, is_a):
            if v <= 0:
                return ""
            y = Y(v)
            h = max(1.0, T + ph - y)
            sess = A if is_a else B
            out = (f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw:.1f}" height="{h:.1f}" '
                   f'fill="{C_A if is_a else C_B}"'
                   + (' fill-opacity=".55"' if is_a else "") + '>'
                   f'<title>{_esc(c)} · {_esc(sess["week"])}：{_esc(_fmt_tick(v))} '
                   f'{_esc(m["unit"])}</title></rect>')
            out += (f'<text x="{x + bw / 2:.1f}" y="{y - 4:.1f}" font-size="9" '
                    f'fill="{C_A if is_a else C_B}" text-anchor="middle">'
                    f'{_esc(_mfmt(key, v))}</text>')
            return out

        s.append(bar(xa, va, True))
        s.append(bar(xb, vb, False))
        s.append(f'<text x="{cx:.1f}" y="{H - 32}" font-size="9.5" fill="{C_A}" '
                 f'text-anchor="middle">{_esc(c)}</text>')
    # 图例
    x2 = L + 16 + max(30, len(str(A.get("week") or "")) * 6) + 16
    s.append(f'<rect x="{L}" y="{H - 15}" width="8" height="8" fill="{C_A}" fill-opacity=".55"/>'
             f'<text x="{L + 12}" y="{H - 8}" font-size="9" fill="{C_A}">A · {_esc(A.get("week") or "")}</text>'
             f'<rect x="{x2:.0f}" y="{H - 15}" width="8" height="8" fill="{C_B}"/>'
             f'<text x="{x2 + 12:.0f}" y="{H - 8}" font-size="9" fill="{C_B}">B · {_esc(B.get("week") or "")}</text>')
    return _svg(W, H, "".join(s))


# ---- 趋势小图 --------------------------------------------------------------
def _mini_line(vals: list, labels: list, spec: dict, hollows: list) -> str:
    W, H, L, R, Tp, Bm = 226, 152, 30, 8, 20, 20
    pw, ph = W - L - R, H - Tp - Bm
    key = spec.get("key") or ""
    is_pace = key == "pace"
    dp = int(spec.get("dp") or 0)
    try:
        vals = [float(v or 0) for v in vals]
    except (TypeError, ValueError):
        return ""
    if not vals:
        return ""
    vmin, vmax = min(vals), max(vals)
    pad = max((vmax - vmin) * 0.22, abs(vmax) * 0.02)
    lo, hi, ticks = _nice_ticks(vmin - pad, vmax + pad, 2)

    def X(i):
        # 左右各留 10px：第一个/最后一个点的数值标签以点为中心居中，
        # 贴着 y 轴刻度或右边框时会把刻度字压住（"40" 和 "42" 叠一起）。
        if len(vals) == 1:
            return L + pw / 2
        return L + 10 + i / (len(vals) - 1) * (pw - 20)

    def Y(v):
        return Tp + (1 - (v - lo) / (hi - lo)) * ph

    def fmtv(v):
        return _fmt_pace(v) if is_pace else (f"{float(v):.{dp}f}" if dp else _f0(v))

    s = []
    for t in ticks:
        y = Y(t)
        s.append(f'<line x1="{L}" y1="{y:.1f}" x2="{W - R}" y2="{y:.1f}" '
                 f'stroke="{C_GRID}" stroke-width="1"/>')
        s.append(f'<text x="{L - 4}" y="{y + 3:.1f}" font-size="9" fill="{C_TXT}" '
                 f'text-anchor="end">{_esc(_axis_fmt(key, t))}</text>')
    path = []
    for i, v in enumerate(vals):
        path.append((" L" if path else "M") + f"{X(i):.1f},{Y(v):.1f}")
    s.append(f'<path d="{"".join(path)}" fill="none" stroke="{C_B}" stroke-width="2" '
             f'stroke-linejoin="round"/>')
    for i, v in enumerate(vals):
        x, y = X(i), Y(v)
        hollow = bool(hollows[i]) if i < len(hollows) else False
        s.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.3" '
                 f'fill="{C_BG if hollow else C_B}" stroke="{C_B}" stroke-width="1.6"/>')
        s.append(f'<text x="{x:.1f}" y="{y - 8:.1f}" font-size="9" fill="{C_B}" '
                 f'text-anchor="middle">{_esc(fmtv(v))}</text>')
        lab = labels[i] if i < len(labels) else ""
        s.append(f'<text x="{x:.1f}" y="{H - 6}" font-size="9" fill="{C_TXT}" '
                 f'text-anchor="middle">{_esc(lab)}</text>')
    return _svg(W, H, "".join(s))


# ---- 效率散点图 ------------------------------------------------------------
def _scatter(S: list, g: dict) -> str:
    pts = [s for s in S if s.get("avg_hr") is not None and s.get("v") is not None]
    if len(pts) < 2:
        return ""
    W, H, L, R, T, Bm = 480, 212, 38, 16, 22, 26
    pw, ph = W - L - R, H - T - Bm
    xs = [float(s["avg_hr"]) for s in pts]
    ys = [float(s["v"]) for s in pts]
    xmin, xmax = min(xs), max(xs)
    ymin, ymax = min(ys), max(ys)
    xp = max((xmax - xmin) * 0.18, 2)
    yp = max((ymax - ymin) * 0.22, abs(ymax) * 0.02)
    xlo, xhi, xticks = _nice_ticks(xmin - xp, xmax + xp, 3)
    ylo, yhi, yticks = _nice_ticks(ymin - yp, ymax + yp, 3)

    def X(v):
        return L + (v - xlo) / (xhi - xlo) * pw

    def Y(v):
        return T + (1 - (v - ylo) / (yhi - ylo)) * ph

    s = []
    for t in yticks:
        y = Y(t)
        s.append(f'<line x1="{L}" y1="{y:.1f}" x2="{W - R}" y2="{y:.1f}" '
                 f'stroke="{C_GRID}" stroke-width="1"/>')
        s.append(f'<text x="{L - 5}" y="{y + 3:.1f}" font-size="9.5" fill="{C_TXT}" '
                 f'text-anchor="end">{_esc(_axis_fmt(g.get("scatterYAxis") or "v", t))}</text>')
    for t in xticks:
        x = X(t)
        s.append(f'<text x="{x:.1f}" y="{H - 8}" font-size="9.5" fill="{C_TXT}" '
                 f'text-anchor="middle">{_esc(_fmt_tick(t))}</text>')
    s.append(f'<text x="{L + 2}" y="11" font-size="9.5" fill="{C_TXT}">'
             f'{_esc(g.get("scatter") or "输出")} ↑</text>')
    s.append(f'<text x="{W - R}" y="{H - 2}" font-size="9.5" fill="{C_TXT}" '
             f'text-anchor="end">平均心率 bpm →</text>')
    lp = []
    for sc in pts:
        lp.append((" L" if lp else "M") + f"{X(float(sc['avg_hr'])):.1f},{Y(float(sc['v'])):.1f}")
    s.append(f'<path d="{"".join(lp)}" fill="none" stroke="{C_B}" stroke-opacity=".28" '
             f'stroke-width="1.2" stroke-dasharray="3 3"/>')

    min_sets = min((sc.get("sets") or 0) for sc in pts)
    lpts = []
    for i, sc in enumerate(pts):
        x, y = X(float(sc["avg_hr"])), Y(float(sc["v"]))
        # 空心点 = 单元数最少的那几节（不管是 8km 还是 6 趟还是 2 段）
        hollow = (sc.get("sets") or 0) == min_sets
        is_last = i == len(pts) - 1
        tip = (f"{sc.get('week')} {sc.get('date')} · 平均心率 {_f0(sc.get('avg_hr'))} bpm · "
               f"{g.get('scatter') or ''} {_mfmt('v', sc.get('v'))}")
        if hollow:
            fill = C_BG
        elif is_last:
            fill = C_B
        else:
            fill = C_B
        opa = ' fill-opacity=".55"' if (not hollow and not is_last) else ""
        s.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{5 if is_last else 4}" '
                 f'fill="{fill}"{opa} stroke="{C_B}" stroke-width="1.8">'
                 f'<title>{_esc(tip)}</title></circle>')
        lpts.append({"x": x, "y": y, "is_last": is_last,
                     "lab": str(sc.get("week") or "") + (f" · {_md2(sc.get('date') or '')}" if is_last else "")})

    # 标签避让：依次尝试 右上/右下/左上/左下/上/下，避开已放标签与数据点
    placed = []

    def _hit(r):
        for b in placed:
            if not (r[0] + r[2] < b[0] or b[0] + b[2] < r[0]
                    or r[1] + r[3] < b[1] or b[1] + b[3] < r[1]):
                return True
        return False

    for p in lpts:
        w = len(p["lab"]) * 5.7 + 2
        h = 11
        cand = [(p["x"] + 7, p["y"] - 16), (p["x"] + 7, p["y"] + 4),
                (p["x"] - 7 - w, p["y"] - 16), (p["x"] - 7 - w, p["y"] + 4),
                (p["x"] - w / 2, p["y"] - 22), (p["x"] - w / 2, p["y"] + 12)]
        chosen = None
        for cx, cy in cand:
            rx = max(L, min(W - R - w, cx))
            ry = max(12, min(H - Bm - h, cy))
            r = (rx, ry, w, h)
            bad = _hit(r)
            if not bad:
                for q in lpts:
                    if (abs(q["x"] - (rx + w / 2)) < w / 2 + 5
                            and ry - 3 <= q["y"] <= ry + h + 3):
                        bad = True
                        break
            if not bad:
                chosen = r
                break
        if chosen is None:
            chosen = (max(L, min(W - R - w, p["x"] + 7)),
                      max(12, min(H - Bm - h, p["y"] - 16)), w, h)
        placed.append(chosen)
        s.append(f'<text x="{chosen[0]:.1f}" y="{chosen[1] + 9:.1f}" font-size="9.5" '
                 f'fill="{C_B if p["is_last"] else C_A}">{_esc(p["lab"])}</text>')
    return _svg(W, H, "".join(s))


# ---- 明细表 ----------------------------------------------------------------
def _table_for(sess: dict, side: str, g: dict) -> str:
    kind = g.get("kind") or ""
    if kind == "strength":
        title = (f'<div class="cmp-tbl-h"><b>{side} · {_esc(sess.get("week"))}</b><span>'
                 f'{_esc(_md2(sess.get("date") or ""))} · {_f0(sess.get("sets_total"))} 组 · '
                 f'总次数 {_f0(sess.get("reps_total"))} · {_f0((sess.get("dur_s") or 0) / 60)} 分 · '
                 f'均心率 {_f0(sess.get("avg_hr"))}</span></div>')
        cols = ('<colgroup><col style="width:34%"><col style="width:20%">'
                '<col style="width:22%"><col style="width:24%"></colgroup>')
        head = '<thead><tr><th>动作类别</th><th>组数</th><th>次数</th><th>总时长 s</th></tr></thead>'
        rows = "".join(
            f'<tr><td>{_esc(u.get("name"))}</td><td>{_f0(u.get("sets"))}</td>'
            f'<td>{_f0(u.get("reps"))}</td><td class="cmp-dim">{_f0(u.get("dur"))}</td></tr>'
            for u in sess.get("units") or [])
        rows += (f'<tfoot><tr><td>合计</td><td>{_f0(sess.get("sets_total"))}</td>'
                 f'<td>{_f0(sess.get("reps_total"))}</td><td>{_f0(sess.get("dur_total"))}</td></tr></tfoot>')
        return f'{title}<table>{cols}{head}<tbody>{rows}</tbody></table>'

    if kind == "interval":
        best = _best_of(sess, kind)
        title = (f'<div class="cmp-tbl-h"><b>{side} · {_esc(sess.get("week"))}</b><span>'
                 f'{_esc(_md2(sess.get("date") or ""))} · {sess.get("sets")} 段 · '
                 f'段均配速 {_fmt_pace(sess.get("pace"))} · 工作段 {_f2(sess.get("dist_km"))} km · '
                 f'工作段心率 {_f0(sess.get("avg_hr"))}</span></div>')
        cols = ('<colgroup><col style="width:14%"><col style="width:15%"><col style="width:12%">'
                '<col style="width:12%"><col style="width:12%"><col style="width:12%">'
                '<col style="width:11%"><col style="width:12%"></colgroup>')
        head = ('<thead><tr><th>段</th><th>配速</th><th>用时 s</th><th>距离 km</th><th>均心率</th>'
                '<th>峰值</th><th>步频</th><th>功率 W</th></tr></thead>')
        rows = "".join(
            f'<tr><td>第 {u.get("n")} 段</td>'
            f'<td class="{"cmp-best" if (best is not None and u.get("pace") == best) else ""}">{_fmt_pace(u.get("pace"))}</td>'
            f'<td>{_f0(u.get("dur"))}</td><td>{_f2(u.get("dist_km"))}</td>'
            f'<td>{_f0(u.get("hr"))}</td><td>{_f0(u.get("hrmax"))}</td>'
            f'<td>{_f0(u.get("cad"))}</td><td>{_f0(u.get("pwr"))}</td></tr>'
            for u in sess.get("units") or [])
        return f'{title}<table>{cols}{head}<tbody>{rows}</tbody></table>'

    if kind == "steady":
        best = _best_of(sess, kind)
        title = (f'<div class="cmp-tbl-h"><b>{side} · {_esc(sess.get("week"))}</b><span>'
                 f'{_esc(_md2(sess.get("date") or ""))} · {sess.get("sets")} 个整公里 · '
                 f'均配速 {_fmt_pace(sess.get("pace"))} · 均心率 {_f0(sess.get("avg_hr"))} · '
                 f'距离 {_f1(sess.get("dist_km"))} km</span></div>')
        cols = ('<colgroup><col style="width:14%"><col style="width:15%"><col style="width:12%">'
                '<col style="width:12%"><col style="width:12%"><col style="width:12%">'
                '<col style="width:11%"><col style="width:12%"></colgroup>')
        head = ('<thead><tr><th>公里</th><th>配速</th><th>均心率</th><th>峰值</th><th>步频</th>'
                '<th>步幅</th><th>功率</th><th>爬升 m</th></tr></thead>')
        rows = "".join(
            f'<tr><td>第 {u.get("n")} km</td>'
            f'<td class="{"cmp-best" if (best is not None and u.get("pace") == best) else ""}">{_fmt_pace(u.get("pace"))}</td>'
            f'<td>{_f0(u.get("hr"))}</td><td>{_f0(u.get("hrmax"))}</td><td>{_f0(u.get("cad"))}</td>'
            f'<td>{_f0(u.get("stride"))}</td><td>{_f0(u.get("pwr"))}</td>'
            f'<td class="cmp-dim">{_f0(u.get("gain"))}</td></tr>'
            for u in sess.get("units") or [])
        return f'{title}<table>{cols}{head}<tbody>{rows}</tbody></table>'

    best = _best_of(sess, "stair")
    title = (f'<div class="cmp-tbl-h"><b>{side} · {_esc(sess.get("week"))}</b><span>'
             f'{_esc(_md2(sess.get("date") or ""))} · {sess.get("sets")} 趟 · '
             f'总趟时 {_fmt_dur(sess.get("work_dur"))} · 垂速 {_f1(sess.get("v"))} m/min · '
             f'均心率 {_f0(sess.get("avg_hr"))}</span></div>')
    cols = ('<colgroup><col style="width:15%"><col style="width:11%"><col style="width:11%">'
            '<col style="width:14%"><col style="width:11%"><col style="width:11%">'
            '<col style="width:11%"><col style="width:14%"></colgroup>')
    head = ('<thead><tr><th>趟</th><th>用时 s</th><th>爬升 m</th><th>垂速</th><th>均心率</th>'
            '<th>峰值</th><th>功率 W</th><th>恢复</th></tr></thead>')
    rows = "".join(
        f'<tr><td>第 {u.get("n")} 趟</td><td>{_f0(u.get("dur"))}</td><td>{_f0(u.get("gain"))}</td>'
        f'<td class="{"cmp-best" if (best is not None and u.get("v") == best) else ""}">{_f1(u.get("v"))}</td>'
        f'<td>{_f0(u.get("hr"))}</td><td>{_f0(u.get("hrmax"))}</td><td>{_f0(u.get("pwr"))}</td>'
        f'<td class="cmp-dim">{("—" if u.get("rest_dur") is None else _f0(u.get("rest_dur")) + "s")}</td></tr>'
        for u in sess.get("units") or [])
    return f'{title}<table>{cols}{head}<tbody>{rows}</tbody></table>'


# ---- 判读卡 ----------------------------------------------------------------
def _kpi(label: str, va, vb, fmt, unit: str, pv, better_up) -> str:
    d = pv
    if better_up is None or d is None:
        cls = "neu"
    elif d > 0.05:
        cls = "up" if better_up else "down"
    elif d < -0.05:
        cls = "down" if better_up else "up"
    else:
        cls = "neu"
    if d is None:
        dl = ""
    else:
        arrow = "↑" if d > 0 else ("↓" if d < 0 else "→")
        dl = f'<em class="cmp-dl {cls}">{arrow} {abs(d):.1f}%</em>'
    return (f'<div class="cmp-kpi"><div class="cmp-kl"><span>{_esc(label)}</span>{dl}</div>'
            f'<b>{_esc(fmt(va))} <i>→</i> {_esc(fmt(vb))}</b> <small>{_esc(unit)}</small></div>')


def _pace_kpi(v):
    return _fmt_pace(3600.0 / v) if v else "—"


def _judge_html(A: dict, B: dict, g: dict) -> str:
    kind = g.get("kind") or ""
    j = SM.judge(A, B, g)
    head = (f'<div class="cmp-vrow"><div>对比 <b>{_esc(A.get("week"))}</b> → '
            f'<b>{_esc(B.get("week"))}</b> <span class="cmp-muted">'
            f'{_esc(_md2(A.get("date") or ""))} → {_esc(_md2(B.get("date") or ""))}</span></div>'
            f'<span class="cmp-pill {_esc(j["cls"])}">{_esc(j["tag"])}</span></div>'
            f'<p class="cmp-verdict">{_esc(j["text"])}</p>')
    if kind == "strength":
        kpis = (
            _kpi("总组数", A.get("sets_total"), B.get("sets_total"), _f0, "组",
                 SM.pct(B.get("sets_total"), A.get("sets_total")), None) +
            _kpi("总次数", A.get("reps_total"), B.get("reps_total"), _f0, "次",
                 SM.pct(B.get("reps_total"), A.get("reps_total")), None) +
            _kpi("训练时长", A.get("dur_s"), B.get("dur_s"),
                 lambda x: f"{_f0((x or 0) / 60)} 分", "",
                 SM.pct(B.get("dur_s"), A.get("dur_s")), None) +
            _kpi("平均心率", A.get("avg_hr"), B.get("avg_hr"), _f0, "bpm",
                 SM.pct(B.get("avg_hr"), A.get("avg_hr")), None)
        )
        note = (f'<p class="cmp-note">动作重叠 <b>{round((j.get("overlap") or 0) * 100)}%</b>'
                f'（Jaccard：共有动作类别 ÷ 并集）。力量课没有重量字段（手表只记录组数·次数·类别），'
                f'所以「容量」= 组数与次数，不折算「吨位」。</p>')
        return f'<div class="card">{head}<div class="cmp-kpis">{kpis}</div>{note}</div>'

    if kind in ("steady", "interval"):
        pace_label = "均配速" if kind == "steady" else "段均配速"
        kpis = (
            _kpi(pace_label, A.get("v"), B.get("v"), _pace_kpi, "/km",
                 SM.pct(B.get("v"), A.get("v")), True) +
            _kpi("平均心率", A.get("avg_hr"), B.get("avg_hr"), _f0, "bpm",
                 SM.pct(B.get("avg_hr"), A.get("avg_hr")), False) +
            _kpi("训练负荷", A.get("load"), B.get("load"), _f0, "",
                 SM.pct(B.get("load"), A.get("load")), None) +
            _kpi("平均步频", A.get("cad"), B.get("cad"), _f0, "spm",
                 SM.pct(B.get("cad"), A.get("cad")), None)
        )
    else:
        kpis = (
            _kpi("趟均垂直速度", A.get("v"), B.get("v"), _f1, "m/min",
                 SM.pct(B.get("v"), A.get("v")), True) +
            _kpi("趟均用时", (A.get("work_dur") or 0) / max(1, A.get("sets") or 1),
                 (B.get("work_dur") or 0) / max(1, B.get("sets") or 1), _f0, "s",
                 SM.pct((B.get("work_dur") or 0) / max(1, B.get("sets") or 1),
                        (A.get("work_dur") or 0) / max(1, A.get("sets") or 1)), False) +
            _kpi("平均心率", A.get("avg_hr"), B.get("avg_hr"), _f0, "bpm",
                 SM.pct(B.get("avg_hr"), A.get("avg_hr")), False) +
            _kpi("训练负荷", A.get("load"), B.get("load"), _f0, "",
                 SM.pct(B.get("load"), A.get("load")), None)
        )
    ea, eb = SM.eff(A), SM.eff(B)
    de = j.get("de")
    eff_txt = (f'<b>{ea:.3f} → {eb:.3f}</b>' if (ea is not None and eb is not None)
               else f'<b>{("—" if ea is None else f"{ea:.3f}")} → '
                    f'{("—" if eb is None else f"{eb:.3f}")}</b>')
    de_txt = f'（{de:+.1f}%）' if de is not None else ""
    cond = SM.cond_line(A, B)
    note = (f'<p class="cmp-note">效率指数（{"均速" if kind in ("steady", "interval") else "垂速"} ÷ 心率）：'
            f'{eff_txt}{de_txt}。{_esc(cond)}</p>')
    return f'<div class="card">{head}<div class="cmp-kpis">{kpis}</div>{note}</div>'


# ---- 条件表 ----------------------------------------------------------------
def _cond_table(A: dict, B: dict) -> str:
    def row(k, fn):
        return (f'<div class="k">{_esc(k)}</div><div class="a">{_esc(fn(A))}</div>'
                f'<div class="b">{_esc(fn(B))}</div>')

    def sleep_score(s):
        return "—" if s.get("sleep_score") is None else f'{s["sleep_score"]} 分'

    def sleep_h(s):
        return "—" if s.get("sleep_h") is None else f'{s["sleep_h"]} h'

    def hrv(s):
        return "—" if s.get("hrv") is None else _f0(s.get("hrv"))

    def rhr(s):
        return "—" if s.get("rhr") is None else f'{s["rhr"]} bpm'

    def temp(s):
        if s.get("temp_c") is None:
            return "—"
        w = s.get("weather") or ""
        return f'{s["temp_c"]} ℃ {w}'.strip()

    def te(s):
        if s.get("te_aero") is None:
            return "—"
        return f'有氧 {s.get("te_aero")} / 无氧 {s.get("te_anaero")}'

    return ('<div class="cmp-cond">'
            '<div class="h">指标</div>'
            f'<div class="h a" style="text-align:right">A · {_esc(A.get("week"))}</div>'
            f'<div class="h b" style="text-align:right">B · {_esc(B.get("week"))}</div>'
            + row("睡眠评分", sleep_score) + row("睡眠时长", sleep_h)
            + row("夜间 HRV", hrv) + row("静息心率", rhr)
            + row("气温", temp) + row("训练效果", te) + '</div>')


def _how_body(g: dict) -> str:
    h = g.get("how") or {}
    out = "".join(f'<div class="cmp-it"><b>{_esc(it.get("k"))}</b>'
                  f'<span>{_esc(it.get("v"))}</span></div>'
                  for it in (h.get("items") or []))
    excl = h.get("excluded") or []
    if excl:
        out += '<h4>没有并进这组的课</h4>' + "".join(
            f'<div class="cmp-it"><b>{_esc(x.get("date"))}</b><span>{_esc(x.get("name"))}'
            f' —— <span class="cmp-dim">{_esc(x.get("why"))}</span></span></div>'
            for x in excl)
    return out


def _notes_body(g: dict) -> str:
    return "".join(f'<div class="cmp-it"><b>{_esc(n.get("k"))}</b>'
                   f'<span>{_esc(n.get("v"))}</span></div>'
                   for n in (g.get("notes") or []))


def _strength_weeks(S: list) -> str:
    out = ['<div class="cmp-wklist">']
    for s in S:
        cats = " · ".join(f'{u.get("name")} {u.get("sets") or 0}'
                          for u in sorted(s.get("units") or [],
                                          key=lambda u: -(u.get("sets") or 0))[:4])
        more = " …" if len(s.get("units") or []) > 4 else ""
        out.append(f'<div><b>{_esc(s.get("week"))}</b><span>{_esc(_md2(s.get("date") or ""))}</span>'
                   f'{_esc(cats + more)}</div>')
    out.append('</div>')
    return "".join(out)


# ---- 组卡片（历史页「同类」分段） ------------------------------------------
def _pair_line(g: dict, A: dict, B: dict) -> str:
    kind = g.get("kind") or ""
    if kind == "strength":
        main = (f'总组数 {_f0(A.get("sets_total"))} → {_f0(B.get("sets_total"))} · '
                f'总次数 {_f0(A.get("reps_total"))} → {_f0(B.get("reps_total"))}')
    elif kind in ("steady", "interval"):
        main = (f'{"均配速" if kind == "steady" else "段均配速"} '
                f'{_fmt_pace(A.get("pace"))} → {_fmt_pace(B.get("pace"))} · '
                f'心率 {_f0(A.get("avg_hr"))} → {_f0(B.get("avg_hr"))}')
    else:
        main = (f'垂直速度 {_f1(A.get("v"))} → {_f1(B.get("v"))} · '
                f'心率 {_f0(A.get("avg_hr"))} → {_f0(B.get("avg_hr"))}')
    return f'最近对比 {A.get("week")} → {B.get("week")}：{main}'


def _user_group_card(ug: dict) -> str:
    g = SM.build_user_group(ug)
    uid = _esc(ug.get("id"))
    kind_lbl = SM.KIND_LABEL.get(ug.get("kind") or "", "对比组")
    name = _esc(ug.get("name") or "对比组")
    if not g or len(g.get("sessions") or []) < 2:
        n_aids = len(ug.get("aids") or [])
        return (f'<div class="card cmp-gcard">'
                f'<div class="cmp-vrow"><a class="cmp-gc-t" href="/compare?u={uid}">{name}</a>'
                f'<span class="cmp-pill flat">待补充</span></div>'
                f'<div class="cmp-gc-s">{_esc(kind_lbl)} · {n_aids} 次记录（其中可对齐活动不足 2 次）</div>'
                f'<div class="cmp-gc-foot"><span class="cmp-muted">手动对比组</span>'
                f'<a class="cmp-gc-go" href="/compare?u={uid}">查看 / 管理 ›</a></div></div>')
    S = g["sessions"]
    a, b = SM.find_indexes(g)
    j = SM.judge(S[a], S[b], g)
    return (f'<div class="card cmp-gcard">'
            f'<div class="cmp-vrow"><a class="cmp-gc-t" href="/compare?u={uid}">{name}</a>'
            f'<span class="cmp-pill {_esc(j["cls"])}">{_esc(j["tag"])}</span></div>'
            f'<div class="cmp-gc-s">{_esc(g.get("subline") or "")}</div>'
            f'<div class="cmp-gc-k">{_esc(_pair_line(g, S[a], S[b]))}</div>'
            f'<div class="cmp-gc-foot"><span class="cmp-muted">手动对比组</span>'
            f'<a class="cmp-gc-go" href="/compare?u={uid}">查看对比 ›</a></div></div>')


def _suggest_card(g: dict) -> str:
    S = g.get("sessions") or []
    if len(S) < 2:
        return ""
    a, b = SM.find_indexes(g)
    j = SM.judge(S[a], S[b], g)
    href = f'/compare?{_q(g=g.get("id"))}'
    return (f'<div class="card cmp-gcard">'
            f'<div class="cmp-vrow"><a class="cmp-gc-t" href="{_esc(href)}">{_esc(g.get("head"))}</a>'
            f'<span class="cmp-pill {_esc(j["cls"])}">{_esc(j["tag"])}</span></div>'
            f'<div class="cmp-gc-s">{_esc(g.get("subline") or "")}</div>'
            f'<div class="cmp-gc-k">{_esc(_pair_line(g, S[a], S[b]))}</div>'
            f'<div class="cmp-gc-foot">'
            f'<form method="post" action="/__compare/adopt" class="cmp-inline">'
            f'<input type="hidden" name="g" value="{_esc(g.get("id"))}">'
            f'<input type="hidden" name="next" value="/history?mode=compare">'
            f'<button class="cmp-btn-mini" type="submit">采纳为我的对比组</button></form>'
            f'<a class="cmp-gc-go" href="{_esc(href)}">查看对比 ›</a></div></div>')


def groups_list_html(data: dict | None = None) -> str:
    """历史页 `mode=compare`：我的对比组（用户注册）+ 系统建议（结构指纹）。"""
    data = data or SM.groups()
    gs = data.get("groups") or []
    ugs = CG.list_groups()
    parts = ['<div class="cmp">']
    parts.append('<div class="cmp-topbar">'
                 '<a class="chip" href="/history?mode=list&pick=1">＋ 从活动列表挑活动建组</a>'
                 '<span class="cmp-muted">自己挑成员、自己起名，不依赖活动名称</span></div>')
    parts.append('<div class="cmp-sec-h">我的对比组</div>')
    if ugs:
        parts.append('<div class="cmp-glist">'
                     + "".join(_user_group_card(u) for u in ugs) + '</div>')
    else:
        parts.append('<div class="card"><div class="empty">还没有自己的对比组。'
                     '可以采纳下面的建议组，或点「从活动列表挑活动建组」自己勾选 2 次以上结构相近的训练。</div></div>')
    parts.append('<div class="cmp-sec-h">系统建议（按结构指纹自动发现，与活动名称无关；采纳后可改名 / 增删）</div>')
    if gs:
        parts.append('<div class="cmp-glist">'
                     + "".join(_suggest_card(g) for g in gs
                               if len(g.get("sessions") or []) >= 2) + '</div>')
    else:
        parts.append('<div class="card"><div class="empty">暂无系统建议：有至少 2 次同结构训练'
                     '（爬楼间歇 / 间歇跑 / 整公里巡航跑 / 同动作构成的力量课）时会自动出现。</div></div>')
    parts.append('</div>')
    return "".join(parts)


# ---- 整页 ------------------------------------------------------------------
def _missing_page(title: str, lede: str, msg: str, is_user: bool = False,
                  extra_link: str = "") -> str:
    body = (f'<div class="cmp"><div class="card"><div class="empty">{_esc(msg)}</div>'
            '<div class="cmp-topbar"><a class="chip" href="/history?mode=compare">← 同类训练</a>'
            + extra_link + '</div></div></div>')
    return ui.page("COMPARE · 同类训练", title, lede, body,
                   ui.chip("我的对比组" if is_user else "只读本地数据 · 离线可用"),
                   back=("返回同类训练", "/history?mode=compare"), css=CSS)


def compare_page(qs: dict) -> str:
    uid = _one(qs, "u")
    is_user = bool(uid)
    ug = None
    data = {}
    if is_user:
        ug = CG.get(uid)
        g = SM.build_user_group(ug) if ug else None
        if not ug or not g:
            return _missing_page(
                "对比组不存在", "这个对比组可能已删除。",
                "返回「同类」可以重新采纳建议组，或从活动列表自己挑活动建组。", True,
                '<a class="chip" href="/history?mode=list&pick=1">＋ 从活动列表挑活动建组</a>')
    else:
        g, data = SM.get_group(_one(qs, "g"))
        if not g:
            return _missing_page(
                "同类训练对比", "可以自己挑活动建组，或等系统按结构发现建议组。",
                "还没有可对比的同类训练：去「历史 → 活动列表」选择 2 次以上结构相近的活动（任何名字都行）就能建自己的对比组。",
                False,
                '<a class="chip" href="/history?mode=list&pick=1">＋ 从活动列表挑活动建组</a>')

    S = g.get("sessions") or []
    n = len(S)
    if n < 2:
        extra = (f'<a class="chip" href="/history?mode=list&pick=1&addto={_esc(uid)}">＋ 添加活动</a>'
                 if is_user else '')
        return _missing_page(
            g.get("name") or g.get("head") or "对比组",
            "至少需要 2 次可对齐的活动才能对比。",
            "这个对比组里可对齐的活动不足 2 次（活动可能已被删除）。可以添加活动，或删除这个对比组。",
            is_user, extra)

    da, db = SM.find_indexes(g)
    a = _idx(qs, "a", n, da)
    b = _idx(qs, "b", n, db)
    key = _one(qs, "metric")
    metrics = g.get("metrics") or []
    if key not in metrics:
        key = g.get("metric_default") or (metrics[0] if metrics else "v")
    A, B = S[a], S[b]
    kind = g.get("kind") or ""
    m = METRICS.get(key) or METRICS["v"]

    msg = _one(qs, "msg")
    msg_html = f'<div class="cmp-msg">{_esc(msg)}</div>' if msg else ""
    ref_key = "u" if is_user else "g"
    ref_val = ug["id"] if is_user else g.get("id")
    keep = {ref_key: ref_val}

    # 顶部：用户组=返回/添加/管理；自动组=组切换 + 采纳按钮
    if is_user:
        top = ('<div class="cmp-topbar">'
               '<a class="chip" href="/history?mode=compare">← 全部对比组</a>'
               f'<a class="chip" href="/history?mode=list&pick=1&addto={_esc(ug["id"])}">＋ 添加活动</a>'
               '</div>')
        members = []
        for s in sorted(S, key=lambda x: x.get("date") or "", reverse=True):
            members.append(
                f'<div class="cmp-mit"><span>{_esc(s.get("week"))} · '
                f'{_esc(_md2(s.get("date") or ""))} · {_esc(s.get("short") or s.get("name") or "")}</span>'
                f'<form method="post" action="/__compare/remove_act" class="cmp-inline">'
                f'<input type="hidden" name="u" value="{_esc(uid)}">'
                f'<input type="hidden" name="aid" value="{_esc(s.get("id"))}">'
                f'<input type="hidden" name="next" value="/compare?u={_esc(uid)}">'
                f'<button class="cmp-btn-mini" type="submit">移出</button></form></div>')
        manage = (
            '<details class="cmp-manage"><summary>管理这个对比组（改名 / 成员 / 删除）</summary>'
            '<div class="cmp-fold">'
            '<form method="post" action="/__compare/rename" class="cmp-rename">'
            f'<input type="hidden" name="u" value="{_esc(uid)}">'
            f'<input type="hidden" name="next" value="/compare?u={_esc(uid)}">'
            f'<label>组名 <input type="text" name="name" maxlength="40" required '
            f'value="{_esc(g.get("name"))}"></label>'
            '<button class="btn" type="submit">保存</button></form>'
            f'<div class="cmp-mht">成员（{n} 次，按时间倒序）</div>' + "".join(members) +
            '<form method="post" action="/__compare/delete" class="cmp-del" '
            "onsubmit=\"return confirm('删除这个对比组？不会删除活动记录。')\">"
            f'<input type="hidden" name="u" value="{_esc(uid)}">'
            '<input type="hidden" name="next" value="/history?mode=compare">'
            '<button class="btn cmp-danger" type="submit">删除对比组</button></form>'
            '</div></details>')
        head_block = msg_html + top + manage
    else:
        groups = data.get("groups") or []
        seg = ('<div class="seg cmp-groups">' + "".join(
            f'<a class="{"ok" if gg.get("id") == g.get("id") else ""}" '
            f'href="/compare?{_q(g=gg.get("id"))}" data-nopush>{_esc(gg.get("chips"))}</a>'
            for gg in groups) + '</div>')
        adopt = ('<form method="post" action="/__compare/adopt" class="cmp-inline">'
                 f'<input type="hidden" name="g" value="{_esc(g.get("id"))}">'
                 f'<input type="hidden" name="next" value="/compare?{_esc(_q(g=g.get("id")))}">'
                 '<button class="cmp-btn-mini" type="submit">采纳为我的对比组</button></form>')
        head_block = msg_html + f'<div class="cmp-topbar">{seg}{adopt}</div>'

    # 逐单元对比
    if kind == "strength":
        sec_title = "逐动作对比"
        sec_side = "按动作类别对齐：A 灰 · B 青（组数 / 次数）"
    else:
        sec_title = f'逐{g.get("unitName")}对比'
        sec_side = f'按{g.get("unitName")}序对齐，看后程掉没掉'

    def sess_label(s):
        return f'{s.get("week")} · {_md2(s.get("date") or "")} · {s.get("short") or ""}'

    def opts(sel):
        return "".join(
            f'<option value="{i}"{" selected" if i == sel else ""}>{_esc(sess_label(s))}</option>'
            for i, s in enumerate(S))

    metric_links = "".join(
        f'<a class="{"ok" if k == key else ""}" '
        f'href="/compare?{_q(**dict(keep, a=a, b=b, metric=k))}" data-nopush>'
        f'{_esc((METRICS.get(k) or {}).get("label") or k)}</a>'
        for k in metrics)

    metric_hint = (g.get("metric_hints") or {}).get(key) or m.get("hint") or ""
    if kind == "strength":
        chart = _focus_bars(A, B, g, key)
        legend = f'<span class="cmp-muted">{_esc(metric_hint)}</span>'
    else:
        chart = _focus_line(A, B, g, key)
        legend = (f'<span><i style="background:{C_A}"></i>A · {_esc(A.get("week"))} '
                  f'{_esc((A.get("date") or "")[5:])}</span>'
                  f'<span><i style="background:{C_B}"></i>B · {_esc(B.get("week"))} '
                  f'{_esc((B.get("date") or "")[5:])}</span>'
                  f'<span class="cmp-muted">{_esc(metric_hint)}</span>')

    focus = (
        '<div class="card" id="cmp-focus">'
        f'<div class="cmp-hrow"><h3>{_esc(sec_title)}</h3>'
        f'<span class="cmp-muted">{_esc(sec_side)}</span></div>'
        f'<form class="cmp-abl" method="get" action="/compare" data-nopush>'
        f'<input type="hidden" name="{ref_key}" value="{_esc(ref_val)}">'
        f'<input type="hidden" name="metric" value="{_esc(key)}">'
        f'<label><span>A</span><select name="a" '
        f'onchange="if(this.form.requestSubmit)this.form.requestSubmit();else this.form.submit()">'
        f'{opts(a)}</select></label>'
        f'<span class="cmp-to">→</span>'
        f'<label><span>B</span><select name="b" '
        f'onchange="if(this.form.requestSubmit)this.form.requestSubmit();else this.form.submit()">'
        f'{opts(b)}</select></label>'
        f'<button class="btn primary" type="submit">对比</button></form>'
        f'<div class="seg cmp-metrics">{metric_links}</div>'
        f'<div class="cmp-chart">{chart}</div>'
        f'<div class="cmp-legend">{legend}</div>'
        f'<p class="cmp-hint">{_esc(g.get("focusHint") or "")}</p>'
        f'<div class="cmp-quick">'
        f'<a class="chip" href="/compare?{_q(**dict(keep, a=max(0, n - 2), b=n - 1, metric=key))}" data-nopush>最近两次</a>'
        f'<a class="chip" href="/compare?{_q(**dict(keep, a=0, b=n - 1, metric=key))}" data-nopush>首尾对比</a>'
        f'<span class="cmp-muted">快速对比</span></div></div>')

    # 趋势卡
    trends = g.get("trend") or []
    min_sets = min((s.get("sets") or 0) for s in S)
    mini_cells = []
    for sp in trends[:2]:
        vals = [s.get(sp.get("key")) for s in S]
        if kind == "strength":
            hollow = [False] * len(S)
        else:
            hollow = [(s.get("sets") or 0) == min_sets for s in S]
        svg = _mini_line(vals, [s.get("week") for s in S], sp, hollow)
        mini_cells.append(
            f'<div><div class="cmp-mini-h">{_esc(sp.get("label"))}'
            f'<em>{_esc(sp.get("unit"))}</em></div>{svg}</div>')
    if kind == "strength":
        sub_head = '每周练了什么<em>动作类别 + 组数（前 4）</em>'
        sub_body = _strength_weeks(S)
    else:
        sub_head = (f'效率图<em>{_esc(g.get("scatterTip") or "越靠左上 = 用更低心率跑出更高输出")}'
                    f'</em>')
        sub_body = _scatter(S, g)
    trend = (
        '<div class="card">'
        f'<div class="cmp-hrow"><h3>全部 {n} 次 · 趋势</h3>'
        f'<span class="cmp-muted">{_esc(g.get("hollowTip") or "")}</span></div>'
        f'<div class="cmp-mini-grid">{"".join(mini_cells)}</div>'
        f'<div class="cmp-mini-h" style="margin-top:10px">{sub_head}</div>'
        f'<div class="cmp-scatter">{sub_body}</div></div>')

    # 明细表
    tbl = (
        '<div class="card">'
        f'<div class="cmp-hrow"><h3>{"动作明细" if kind == "strength" else "每" + _esc(g.get("unitName")) + "明细"}</h3>'
        '<span class="cmp-muted">选中对比的 A / B 两次</span></div>'
        f'{_table_for(A, "A", g)}{_table_for(B, "B", g)}</div>')

    # 条件
    cond = ('<div class="card"><h3>当次条件</h3>' + _cond_table(A, B) +
            '<p class="cmp-hint">判断训练效果前先看条件：如果本次睡眠/HRV 更差却练得更好，提升更可信；'
            '如果条件明显更好，进步可能要打折扣。</p></div>')

    fold_q = "手动对比组" if is_user else f'这 {n} 次是怎么归到一组的？'
    folds = (
        f'<div class="card"><details class="fold">'
        f'<summary>{_esc(fold_q)}<span class="fx">›</span></summary>'
        f'<div class="foldbody cmp-fold">{_how_body(g)}</div></details></div>'
        '<div class="card"><details class="fold">'
        '<summary>判定口径与局限<span class="fx">›</span></summary>'
        f'<div class="foldbody cmp-fold">{_notes_body(g)}</div></details></div>')

    body = (f'<div class="cmp">{head_block}{_judge_html(A, B, g)}{focus}{trend}{tbl}{cond}{folds}</div>'
            + SCROLL_JS)
    return ui.page(
        "COMPARE · 同类训练", g.get("head") or "同类训练对比",
        g.get("subline") or "",
        body, ui.chip("我的对比组 · 当前端保存" if is_user else "系统建议 · 只读本地数据"),
        back=("返回同类训练", "/history?mode=compare"), css=CSS)

# 同页参数切换（指标 / A-B / 快速对比 / 切组）走 location.replace 整页刷新，
# 刷新后浏览器默认回到顶部。这里在离开前记住「逐单元对比卡」相对视口的偏移，
# 回来时按它重算 scrollY —— 视觉上就是锚在原地，判断卡变长变短也不会跳。
SCROLL_JS = '''<script>
(function(){
  var K = 'rcCmpPos';
  try { if ('scrollRestoration' in history) history.scrollRestoration = 'manual'; } catch (e) {}
  function focusEl(){ return document.getElementById('cmp-focus'); }
  function save(){
    try {
      if ((window.scrollY || 0) <= 0) { sessionStorage.removeItem(K); return; }
      var el = focusEl();
      sessionStorage.setItem(K, JSON.stringify({
        y: window.scrollY || 0,
        top: el ? el.getBoundingClientRect().top : null
      }));
    } catch (e) {}
  }
  document.addEventListener('click', function(e){
    var t = e.target;
    var a = (t && t.closest) ? t.closest('a[data-nopush]') : null;
    if (a && a.closest('.cmp')) save();
  }, true);
  document.addEventListener('submit', function(e){
    var f = e.target;
    if (!f || !f.closest || !f.closest('.cmp')) return;
    var act = (f.getAttribute && f.getAttribute('action')) || '';
    if (act.indexOf('/delete') >= 0) return;   // 删组后回列表，别留旧锚点
    save();
  }, true);
  // 兜底：旧 WebView 没有 requestSubmit，onchange 调 form.submit() 不触发 submit 事件
  document.addEventListener('change', function(e){
    var t = e.target;
    if (t && t.tagName === 'SELECT' && t.closest && t.closest('.cmp')) save();
  }, true);
  try {
    var raw = sessionStorage.getItem(K);
    if (raw) {
      sessionStorage.removeItem(K);
      var st = JSON.parse(raw);
      if (st && st.y > 0) {
        var y = st.y;
        var el = focusEl();
        if (el && st.top !== null && st.top !== undefined) {
          y = el.getBoundingClientRect().top + (window.scrollY || 0) - st.top;
        }
        y = Math.max(0, y);
        requestAnimationFrame(function(){ window.scrollTo(0, y); });
        setTimeout(function(){ window.scrollTo(0, y); }, 60);
      }
    }
  } catch (e) {}
})();
</script>'''


# ---- 页面样式（收在 .cmp 里，颜色全取主题变量） ---------------------------
CSS = """
/* ===== 同类训练对比：只作用于 .cmp，避免和公共样式串味 ===== */
.cmp{font-size:13px;line-height:1.5;color:var(--ink,#EDF3FA)}
/* 分段/指标多行换行：360 宽手机上 7 个指标、多组切换也不会冲出卡片 */
.cmp .seg{width:auto;max-width:100%;flex-wrap:wrap;height:auto;border-radius:14px;gap:4px}
.cmp .seg a{min-height:36px;padding:0 10px;flex:0 0 auto}
.cmp .cmp-groups{margin-bottom:10px}
.cmp .cmp-hrow{display:flex;align-items:baseline;justify-content:space-between;gap:10px;flex-wrap:wrap}
.cmp .cmp-hrow h3{margin:0}
.cmp .cmp-muted{color:var(--ink-3,#8296AE);font-size:11.5px}
.cmp .cmp-vrow{display:flex;align-items:center;justify-content:space-between;gap:10px;font-size:12px;color:var(--ink-2,#AFC0D6)}
.cmp .cmp-vrow b{color:var(--ink,#EDF3FA)}
.cmp .cmp-pill{display:inline-block;font-size:11px;font-weight:600;padding:2px 8px;white-space:nowrap;
  clip-path:polygon(0 0,100% 0,100% 100%,6px 100%,0 calc(100% - 6px))}
.cmp .cmp-pill.good{background:var(--cyan,#4EC4D6);color:#08151B}
.cmp .cmp-pill.warn{background:var(--warn-soft,rgba(245,165,36,.15));color:var(--warn,#F5A524)}
.cmp .cmp-pill.bad{background:var(--bad-soft,rgba(242,85,90,.15));color:var(--bad,#F2555A)}
.cmp .cmp-pill.flat{background:var(--surface-2,#141F32);color:var(--ink-2,#AFC0D6)}
.cmp .cmp-verdict{font-size:14px;line-height:1.6;color:var(--ink,#EDF3FA);margin:9px 0 10px}
.cmp .cmp-kpis{display:grid;grid-template-columns:1fr 1fr;gap:7px}
.cmp .cmp-kpi{background:var(--surface-2,#141F32);border:1px solid var(--line,#26303c);
  border-radius:var(--r-2,10px);padding:7px 9px 6px;min-width:0}
.cmp .cmp-kl{display:flex;justify-content:space-between;align-items:baseline;gap:4px}
.cmp .cmp-kl span{font-size:11px;color:var(--ink-3,#8296AE);white-space:nowrap}
.cmp .cmp-kpi b{font-size:17px;font-weight:700;letter-spacing:-.2px;white-space:nowrap}
.cmp .cmp-kpi b i{font-style:normal;color:var(--ink-3,#8296AE);font-weight:400;font-size:12px;margin:0 2px}
.cmp .cmp-dl{font-size:11px;font-weight:600;white-space:nowrap;font-style:normal}
.cmp .cmp-dl.up{color:var(--cyan,#4EC4D6)}
.cmp .cmp-dl.down{color:var(--bad,#F2555A)}
.cmp .cmp-dl.neu{color:var(--ink-2,#AFC0D6)}
.cmp .cmp-kpi small{font-size:11px;color:var(--ink-3,#8296AE);font-weight:400;margin-left:2px}
.cmp .cmp-note{font-size:11px;color:var(--ink-3,#8296AE);line-height:1.55;margin:9px 0 0;padding-top:8px;
  border-top:1px solid var(--line,#26303c)}
.cmp .cmp-note b{color:var(--ink-2,#AFC0D6);font-weight:600}
.cmp .cmp-abl{display:flex;align-items:center;gap:8px;margin:8px 0;flex-wrap:wrap;font-size:12px;color:var(--ink-2,#AFC0D6)}
.cmp .cmp-abl label{display:flex;align-items:center;gap:6px;flex:1;min-width:0;margin:0}
.cmp .cmp-abl select{flex:1;min-width:0;background:var(--surface-2,#141F32);color:var(--ink,#EDF3FA);
  border:1px solid var(--line,#26303c);border-radius:8px;font-family:inherit;font-size:12px;line-height:1.4;
  padding:6px;outline:none;min-height:36px}
.cmp .cmp-abl .cmp-to{color:var(--cyan,#4EC4D6);flex:none}
.cmp .cmp-abl .btn{flex:none;min-height:36px;padding:0 12px}
.cmp .cmp-metrics{margin:4px 0 2px}
.cmp .cmp-chart{margin-top:4px}
.cmp .cmp-chart svg,.cmp .cmp-mini-grid svg,.cmp .cmp-scatter svg{display:block;width:100%;height:auto}
.cmp .cmp-legend{display:flex;flex-wrap:wrap;gap:12px;font-size:11px;color:var(--ink-3,#8296AE);margin-top:2px}
.cmp .cmp-legend i{display:inline-block;width:14px;height:3px;vertical-align:2px;margin-right:5px;border-radius:0}
.cmp .cmp-hint{font-size:11.5px;color:var(--ink-3,#8296AE);line-height:1.55;margin-top:8px}
.cmp .cmp-quick{display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin-top:8px}
.cmp .cmp-mini-grid{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:8px}
.cmp .cmp-mini-h{font-size:11.5px;color:var(--ink-2,#AFC0D6);margin:2px 0}
.cmp .cmp-mini-h em{font-style:normal;color:var(--ink-3,#8296AE);font-size:11px;margin-left:4px}
.cmp .cmp-tbl-h{display:flex;align-items:baseline;gap:6px;font-size:11.5px;color:var(--ink-2,#AFC0D6);
  margin:10px 0 4px;flex-wrap:wrap}
.cmp .cmp-tbl-h b{color:var(--cyan,#4EC4D6);font-size:13px}
.cmp .cmp-tbl-h span{color:var(--ink-3,#8296AE);font-size:11px}
.cmp table{width:100%;border-collapse:collapse;table-layout:fixed;font-size:11.5px;margin:0;background:transparent}
.cmp th,.cmp td{text-align:right;padding:4px 1px;border-bottom:1px solid var(--line,#26303c);
  white-space:nowrap;background:transparent}
.cmp th{color:var(--ink-3,#8296AE);font-weight:500;font-size:11px}
.cmp th:first-child,.cmp td:first-child{text-align:left}
.cmp td{color:var(--ink,#EDF3FA)}
.cmp td.cmp-dim{color:var(--ink-3,#8296AE)}
.cmp td.cmp-best{color:var(--cyan,#4EC4D6);font-weight:700}
.cmp table tr:last-child td{border-bottom:none}
.cmp table tfoot td{color:var(--ink-2,#AFC0D6);border-top:1px solid var(--line,#26303c);
  border-bottom:none;padding-top:5px}
.cmp .cmp-cond{display:grid;grid-template-columns:1.15fr 1fr 1fr;font-size:12px;margin-top:6px}
.cmp .cmp-cond>div{padding:4px 2px;border-bottom:1px solid var(--line,#26303c)}
.cmp .cmp-cond .k{color:var(--ink-3,#8296AE);font-size:11px}
.cmp .cmp-cond .a{color:var(--ink-2,#AFC0D6);text-align:right}
.cmp .cmp-cond .b{color:var(--ink,#EDF3FA);text-align:right;font-weight:600}
.cmp .cmp-cond .h{font-size:11px;color:var(--ink-3,#8296AE);padding-bottom:2px;
  border-bottom:1px solid var(--line,#26303c)}
.cmp .cmp-cond .h.b{color:var(--cyan,#4EC4D6);font-weight:600}
.cmp .cmp-fold{padding-top:9px;font-size:11.5px;color:var(--ink-3,#8296AE);line-height:1.65}
.cmp .cmp-fold .cmp-it{display:grid;grid-template-columns:60px 1fr;gap:8px;padding:4px 0;
  border-bottom:1px solid var(--line,#26303c)}
.cmp .cmp-fold .cmp-it b{color:var(--ink-2,#AFC0D6);font-weight:600;font-size:11px}
.cmp .cmp-fold h4{color:var(--ink-2,#AFC0D6);font-size:11px;font-weight:600;margin:8px 0 2px}
.cmp .cmp-wklist{font-size:11.5px;line-height:1.7;color:var(--ink-3,#8296AE)}
.cmp .cmp-wklist div{padding:3px 0;border-bottom:1px solid var(--line,#26303c)}
.cmp .cmp-wklist b{color:var(--cyan,#4EC4D6);font-weight:600;margin-right:5px}
.cmp .cmp-wklist span{color:var(--ink-2,#AFC0D6);margin-right:6px}
.cmp .cmp-gcard{display:block;text-decoration:none;color:inherit;margin-top:10px}
.cmp .cmp-gcard:active{opacity:.85}
.cmp .cmp-gc-t{font-size:14px;font-weight:600;color:var(--ink,#EDF3FA)}
.cmp .cmp-gc-s{font-size:11.5px;color:var(--ink-2,#AFC0D6);margin-top:5px;line-height:1.55}
.cmp .cmp-gc-k{font-size:11.5px;color:var(--ink-3,#8296AE);margin-top:4px;line-height:1.55}
.cmp .cmp-gc-go{font-size:11.5px;color:var(--brand-ink,#9CC6FF);margin-top:6px;text-align:right}
/* 用户对比组：顶栏 / 管理区 / 弹层 */
.cmp .cmp-topbar{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;margin-bottom:8px}
.cmp .cmp-topbar .seg{margin-bottom:0}
.cmp .cmp-sec-h{font-size:12px;font-weight:600;letter-spacing:1px;color:var(--muted,#8296AE);margin:14px 0 2px}
.cmp .cmp-gc-foot{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-top:6px;flex-wrap:wrap}
.cmp .cmp-gc-t{text-decoration:none}
.cmp .cmp-inline{display:inline;margin:0}
.cmp .cmp-btn-mini{background:var(--surface-2,#141F32);border:1px solid var(--line,#26303c);
  color:var(--ink-2,#AFC0D6);border-radius:999px;font-family:inherit;font-size:11px;line-height:1;
  padding:6px 10px;cursor:pointer;min-height:32px}
.cmp .cmp-msg{background:var(--brand-soft,rgba(37,99,235,.15));border:1px solid var(--line-brand,rgba(96,165,250,.28));
  color:var(--brand-ink,#9CC6FF);border-radius:10px;padding:8px 10px;font-size:12px;margin:0 0 8px;line-height:1.5}
.cmp .cmp-manage{margin:0 0 10px;font-size:12px}
.cmp .cmp-manage>summary{cursor:pointer;color:var(--brand-ink,#9CC6FF);min-height:36px;
  display:flex;align-items:center;gap:6px;list-style:none}
.cmp .cmp-manage>summary::-webkit-details-marker{display:none}
.cmp .cmp-manage>summary::after{content:"›";color:var(--ink-3,#8296AE);margin-left:2px}
.cmp .cmp-manage[open]>summary::after{content:"⌄"}
.cmp .cmp-rename{display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin:0 0 8px}
.cmp .cmp-rename label{display:flex;align-items:center;gap:6px;flex:1;min-width:140px;margin:0}
.cmp .cmp-rename input{flex:1;min-width:100px;background:var(--surface-2,#141F32);color:var(--ink,#EDF3FA);
  border:1px solid var(--line,#26303c);border-radius:8px;font-family:inherit;font-size:12px;
  padding:6px 8px;min-height:36px;outline:none}
.cmp .cmp-mht{font-size:11px;color:var(--ink-3,#8296AE);margin:6px 0 2px}
.cmp .cmp-mit{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:4px 0;
  border-bottom:1px solid var(--line,#26303c);font-size:11.5px;color:var(--ink-2,#AFC0D6)}
.cmp .cmp-del{margin-top:10px}
.cmp .cmp-danger{color:var(--bad,#F2555A);border-color:var(--bad-line,rgba(242,85,90,.28))}
/* 历史活动列表「挑活动建对比组」模式（不进 .cmp 容器，独立前缀） */
.cmp-pickbar{display:flex;flex-wrap:wrap;align-items:center;gap:6px;background:var(--surface,#0E1624);
  border:1px solid var(--line,#26303c);border-radius:12px;padding:10px;margin-top:10px;
  font-size:12px;color:var(--ink-2,#AFC0D6)}
.cmp-pickbar select,.cmp-pickbar input[type=text]{flex:1;min-width:108px;background:var(--surface-2,#141F32);
  color:var(--ink,#EDF3FA);border:1px solid var(--line,#26303c);border-radius:8px;font-family:inherit;
  font-size:12px;padding:6px 8px;min-height:36px;outline:none}
.cmp-pickbar .btn{flex:none;min-height:36px;padding:0 12px}
.cmp-pickrow{cursor:pointer;gap:10px}
.cmp-pickrow .cmp-pick-cb{width:18px;height:18px;flex:none;accent-color:var(--brand,#2563EB);margin:0}
.cmp-pickrow .cmp-pick-main{min-width:0;flex:1;display:flex;flex-direction:column}
.cmp-pickrow .cmp-pick-t{font-size:14px;font-weight:600;color:var(--ink,#EDF3FA);
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.cmp-pickrow .cmp-pick-d{font-size:11px;color:var(--ink-3,#8296AE);margin-top:2px;
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
@media (max-width:380px){.cmp .cmp-mini-grid{grid-template-columns:1fr}}
"""
CSS = _ARB.wrap(CSS)

# -*- coding: utf-8 -*-
"""跑者能力评估（六维画像）：教练页「评估」tab 的页面片段 + 首页评估模块共用渲染。

计算口径全部来自 `garmin_cn/assess.py`（build/锚点/建议文案），这里只做服务端
HTML/SVG。页面样式作用域 `.abp-*`（注入教练页，颜色全部取主题变量，深浅皮肤
与方舟自动跟随）；首页模块只复用 `radar_svg()`。
"""
from __future__ import annotations

import datetime as dt
import html as _html
import math

from . import artbase as _ARB
from . import assess as AB

RADAR_ORDER = ["aerobic", "speed", "climb", "endurance", "late", "recovery"]
SHORT = {"aerobic": "有氧", "speed": "速度", "climb": "爬升",
         "endurance": "耐力", "late": "后程", "recovery": "恢复"}
AXIS_SUB = {
    "aerobic": "最大摄氧 + 有氧效率（同心率下跑多快）",
    "speed": "1 km 最高速 · 无氧储备 · 阈值/最大速度比",
    "climb": "每趟垂直速度 VAM（爬楼 / 坡道）",
    "endurance": "长距离容量 + 有氧漂移（跑久不掉效率）",
    "late": "长距离比赛 / 高配速下的后程保持",
    "recovery": "HRV、静息心率、睡眠与高负荷后回弹",
}


def esc(x) -> str:
    return _html.escape(str(x if x is not None else ""), quote=True)


def _sc(v) -> str:
    return "—" if v is None else str(int(round(float(v))))


def _short(s, n: int = 12) -> str:
    s = str(s or "")
    return s if len(s) <= n else s[:n] + "…"


def _f(v, d: int = 1) -> str:
    try:
        return "—" if v is None else f"{float(v):.{d}f}"
    except (TypeError, ValueError):
        return "—"


# ---------------------------------------------------------------------------
# 雷达（服务端 SVG；颜色写 inline style + CSS 变量，深浅皮肤自动跟随）
# ---------------------------------------------------------------------------
def radar_svg(axes: dict, weak_key: str | None = None, *, home: bool = False) -> str:
    if home:
        vw, vh, cx, cy, R, RL = 280.0, 210.0, 140.0, 104.0, 62.0, 76.0
        fs_n, fs_v, one_line = 15.0, 18.0, True
    else:
        vw, vh, cx, cy, R, RL = 340.0, 290.0, 170.0, 140.0, 96.0, 116.0
        fs_n, fs_v, one_line = 11.5, 13.5, False
    n = len(RADAR_ORDER)

    def pt(i: int, r: float):
        a = -math.pi / 2 + i * 2 * math.pi / n
        return cx + r * math.cos(a), cy + r * math.sin(a)

    def ring(r: float) -> str:
        return " ".join(f"{x:.1f},{y:.1f}" for x, y in (pt(i, r) for i in range(n)))

    vals = []
    for k in RADAR_ORDER:
        v = ((axes or {}).get(k) or {}).get("score")
        try:
            vals.append(None if v is None else max(0.0, min(100.0, float(v))))
        except (TypeError, ValueError):
            vals.append(None)
    pts = [pt(i, R * (vals[i] or 0.0) / 100.0) for i in range(n)]
    out = [f'<svg class="abp-radar-svg" viewBox="0 0 {vw:.0f} {vh:.0f}" role="img" '
           f'aria-label="六维能力雷达">']
    for f in (0.2, 0.4, 0.6, 0.8, 1.0):
        if abs(f - 0.6) < 1e-9:
            st = ("fill:none;stroke:var(--brand);stroke-opacity:.55;"
                  "stroke-width:1.2;stroke-dasharray:4 4")
        else:
            st = "fill:none;stroke:var(--line);stroke-width:1"
        out.append(f'<polygon points="{ring(R * f)}" style="{st}"/>')
    for i in range(n):
        x, y = pt(i, R)
        out.append(f'<line x1="{cx:.1f}" y1="{cy:.1f}" x2="{x:.1f}" y2="{y:.1f}" '
                   f'style="stroke:var(--line);stroke-width:1"/>')
    # 多边形只连有证据的维度：缺证据（None）不能画到圆心，否则看起来像 0 分
    _valid = [(i, pts[i]) for i in range(n) if vals[i] is not None]
    if len(_valid) >= 2:
        out.append('<polygon points="'
                   + " ".join(f"{x:.1f},{y:.1f}" for _, (x, y) in _valid)
                   + '" style="fill:var(--brand);fill-opacity:.16;stroke:var(--brand);'
                     'stroke-width:2.2;stroke-linejoin:round"/>')
    elif len(_valid) == 1:
        _x, _y = _valid[0][1]
        out.append(f'<circle cx="{_x:.1f}" cy="{_y:.1f}" r="4" '
                   'style="fill:var(--brand);fill-opacity:.16;stroke:var(--brand);'
                   'stroke-width:2"/>')
    for i, k in enumerate(RADAR_ORDER):
        v = vals[i]
        if v is None:
            continue
        x, y = pts[i]
        weak = (k == weak_key) or v < 45
        col = "var(--bad)" if weak else "var(--brand-ink)"
        out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{4.4 if weak else 3.7}" '
                   f'style="fill:{col};stroke:var(--surface);stroke-width:1.6"/>')
    anchors = ["middle", "start", "start", "middle", "end", "end"]
    for i, k in enumerate(RADAR_ORDER):
        p = pt(i, RL)
        a = -math.pi / 2 + i * 2 * math.pi / n
        cos = math.cos(a)
        anchor = "middle" if abs(cos) < 0.25 else ("start" if cos > 0 else "end")
        dx = 0 if abs(cos) < 0.25 else (4 if cos > 0 else -4)
        x = p[0] + dx
        v = vals[i]
        weak = (k == weak_key) or (v is not None and v < 45)
        col = "var(--bad)" if weak else "var(--brand-ink)"
        vt = "—" if v is None else str(int(round(v)))
        if one_line:
            y = p[1] + (2 if i == 0 else (16 if i == 3 else 4))
            out.append(
                f'<text x="{x:.1f}" y="{y:.1f}" text-anchor="{anchor}">'
                f'<tspan style="fill:var(--ink-2);font-size:{fs_n:.1f}px;font-weight:600">'
                f'{SHORT[k]}</tspan>'
                f'<tspan dx="4" style="fill:{col};font-size:{fs_v:.1f}px;font-weight:700">'
                f'{vt}</tspan></text>')
        else:
            y = p[1] + (-6 if i == 0 else (8 if i == 3 else 0))
            out.append(
                f'<text x="{x:.1f}" y="{y:.1f}" text-anchor="{anchor}" '
                f'style="fill:var(--ink-2);font-size:{fs_n:.1f}px;font-weight:600">'
                f'{SHORT[k]}</text>')
            out.append(
                f'<text x="{x:.1f}" y="{y + 15:.1f}" text-anchor="{anchor}" '
                f'style="fill:{col};font-size:{fs_v:.1f}px;font-weight:700;'
                f'font-variant-numeric:tabular-nums">{vt}</text>')
    if not home:
        out.append(f'<text x="{cx:.0f}" y="{cy - 3:.0f}" text-anchor="middle" '
                   f'style="fill:var(--ink-3);font-size:11px;letter-spacing:1px">0–100</text>')
        out.append(f'<text x="{cx:.0f}" y="{cy + 10:.0f}" text-anchor="middle" '
                   f'style="fill:var(--ink-3);font-size:11px">虚线 60 良好线</text>')
    out.append("</svg>")
    return "".join(out)


# ---------------------------------------------------------------------------
# 小件
# ---------------------------------------------------------------------------
def _state_tiles(state: dict) -> str:
    rd = state.get("readiness")
    tsb = state.get("tsb")
    acwr = state.get("acwr")
    hrv = state.get("hrv")
    hrv_st = state.get("hrv_status") or "—"
    hrv_map = {"BALANCED": "平衡", "UNBALANCED": "失衡", "LOW": "偏低"}
    rd_cls = "cy" if (rd or 0) >= 75 else ("am" if (rd or 0) >= 60 else "rd")
    tsb_cls = "am" if (tsb is not None and tsb < -10) else "cy"
    acwr_cls = "cy" if (acwr is not None and 0.8 <= acwr <= 1.3) else "am"
    tiles = [
        ("今日恢复度", f"{rd}" if rd is not None else "—",
         f"{state.get('readiness_level') or '—'}", rd_cls),
        ("训练平衡 TSB", f"{tsb:+.1f}" if tsb is not None else "—",
         f"CTL {state.get('ctl'):.0f} / ATL {state.get('atl'):.0f}"
         if state.get("ctl") is not None and state.get("atl") is not None else "—", tsb_cls),
        ("负荷比 ACWR", f"{acwr:.2f}" if acwr is not None else "—",
         str(state.get("acwr_state") or "—"), acwr_cls),
        ("夜间 HRV", f"{hrv:.0f} ms" if hrv is not None else "—",
         f"{hrv_map.get(str(hrv_st).upper(), hrv_st)} · 7 日均值", "cy"),
    ]
    return "".join(
        f'<div class="abp-st-tile"><span>{esc(lab)}</span>'
        f'<b class="{cls}">{esc(val)}</b><small>{esc(sub)}</small></div>'
        for lab, val, sub, cls in tiles)


def _axis_card(key: str, a: dict) -> str:
    score = a.get("score")
    weak = score is not None and score < 45
    mid = score is not None and 45 <= score < 65
    cls = "abp-axis weak" if weak else ("abp-axis mid" if mid else "abp-axis")
    sub = AXIS_SUB[key] + (" · 当前短板" if weak else (" · 需关注" if mid else ""))
    metrics = "".join(
        f'<div class="abp-kpi"><span>{esc(m[0])}</span><b>{esc(m[1])}</b>'
        f'<small>{esc(m[2])}</small></div>'
        for m in (a.get("metrics") or []) if len(m) >= 3)
    conf = a.get("confidence") or "中"
    conf_cls = "hi" if conf == "高" else "mid"
    tag = a.get("next_tag") or "建议"
    next_head = "主攻" if tag == "主攻" else (
        "怎么练" if tag in ("保持", "恢复", "维持") else tag)
    trend = a.get("trend") or "flat"
    return (
        f'<article class="{cls}" data-axis="{esc(key)}">'
        f'<div class="abp-ax-head">'
        f'<div class="abp-ax-badge">{esc(a.get("icon") or "")}</div>'
        f'<div class="abp-ax-title"><h3>{esc(a.get("name") or SHORT[key])}'
        f'<small>{esc(a.get("en") or "")}</small></h3>'
        f'<div class="abp-ax-sub">{esc(sub)}</div></div>'
        f'<div class="abp-ax-score"><span class="n">{_sc(score)}</span>'
        f'<span class="of">/100</span>'
        f'<div><span class="abp-pill {esc(a.get("cls") or "l2")}">'
        f'{esc(a.get("label") or "—")}</span></div></div>'
        f'</div>'
        f'<div class="abp-trend {esc(trend)}">{esc(a.get("trend_text") or "")}</div>'
        f'<p class="abp-ax-one">{esc(a.get("one") or "")}</p>'
        f'<div class="abp-kpis{" four" if len(a.get("metrics") or []) >= 4 else ""}">'
        f'{metrics}</div>'
        f'<div class="abp-evi"><span class="abp-conf {conf_cls}">置信度 {esc(conf)}</span>'
        f'<span>{esc(a.get("evidence") or "")}</span></div>'
        f'<div class="abp-next"><b>{esc(next_head)}</b>{esc(a.get("next") or "")}</div>'
        f'<p class="abp-basis"><b>口径</b> {esc(a.get("basis") or "")}</p>'
        f'</article>'
    )


def _week_bars(weeks: list[dict]) -> str:
    weeks = weeks or []
    mx = max([float(w.get("km") or 0) for w in weeks] + [1.0])
    out = []
    for i, w in enumerate(weeks):
        km = float(w.get("km") or 0)
        h = max(3.0, km / mx * 70.0)
        now = " now" if i == len(weeks) - 1 else ""
        out.append(f'<div class="abp-wcol{now}"><span class="v">{km:.0f}</span>'
                   f'<div class="bar" style="height:{h:.1f}px"></div>'
                   f'<span class="l">{esc(w.get("label") or "")}</span></div>')
    return "".join(out)


def _race_rows(races: list[dict]) -> str:
    rows = []
    for r in reversed(races or []):
        fade = r.get("fade")
        warn = fade is not None and float(fade) < 0.85
        b = r.get("b")
        rows.append(
            f'<tr class="{"warnrow" if warn else ""}">'
            f'<td class="num">{esc(str(r.get("date") or "")[5:])}</td>'
            f'<td>{esc(r.get("category") or "")}</td>'
            f'<td class="num">{_f(r.get("km"), 1)}</td>'
            f'<td class="num">{esc(r.get("dur") or "—")}</td>'
            f'<td class="num">{esc(r.get("hr") if r.get("hr") is not None else "—")}</td>'
            f'<td class="num">{_f(fade, 2)}×</td>'
            f'<td class="num">{("%.3f" % float(b)) if b else "—"}</td></tr>')
    return "".join(rows)


def _long_rows(longs: list[dict]) -> str:
    rows = []
    for r in (longs or [])[:6]:
        rows.append(
            f'<tr><td class="num">{esc(str(r.get("date") or "")[5:])}</td>'
            f'<td>{esc(_short(r.get("name"), 14))}</td>'
            f'<td class="num">{_f(r.get("km"), 1)}</td>'
            f'<td class="num">{esc(r.get("min") if r.get("min") is not None else "—")}/'
            f'{esc(r.get("elapsed") if r.get("elapsed") is not None else "—")}</td>'
            f'<td class="num">{("%+.1f%%" % float(r.get("decoup"))) if r.get("decoup") is not None else "—"}</td>'
            f'<td class="num">{("%.0f%%" % float(r.get("late"))) if r.get("late") is not None else "—"}</td></tr>')
    return "".join(rows)


def _plan_block(data: dict, order: list[str], zones: list[float]) -> str:
    """8 周成长方向：P0 主攻当前最弱一维，P1 保持强项，P2 恢复。"""
    axes = data["axes"]
    state = data.get("state") or {}
    meta = data.get("meta") or {}
    p0 = order[0]
    p0_a = axes.get(p0) or {}
    p0_score = p0_a.get("score")
    tgt, _lbl = AB._imp_next_level(p0_score)
    if tgt is None and p0_score is not None:
        tgt = min(100, int(round(p0_score)) + 10)
    tgt_txt = f"→ 目标 ≥ {int(tgt)}（8 周）" if tgt is not None else "→ 保持当前水平"
    # P1：除了 P0 之外分数最高的两维（优先不含恢复）；P2：恢复（若没被前两行占用）
    rest = [k for k in reversed(order) if k != p0]
    keep = [k for k in rest if k != "recovery"][:2]
    if not keep:
        keep = rest[:2]
    p2 = "recovery" if ("recovery" != p0 and "recovery" not in keep) else (
        next((k for k in rest if k not in keep), None))
    rows = []
    rows.append(
        '<div class="abp-plan-row"><span class="abp-prio p0">P0</span>'
        '<div class="abp-plan-body">'
        f'<h4>{esc(p0_a.get("name") or SHORT[p0])} <em>{_sc(p0_score)} {tgt_txt}</em></h4>'
        f'<p>{esc(p0_a.get("next") or "")}</p>'
        '<p><b>验证：</b>4 周后复评该维分数与趋势；连续两次复评都改善，再抬下一档。</p>'
        '</div></div>')
    if keep:
        keep_txt = " / ".join(
            f'{SHORT[k]} {_sc(((axes.get(k) or {}).get("score")))}' for k in keep)
        keep_next = ((axes.get(keep[0]) or {}).get("next") or "")
        rows.append(
            '<div class="abp-plan-row"><span class="abp-prio p1">P1</span>'
            '<div class="abp-plan-body">'
            f'<h4>{esc(keep_txt)} <em>保持，不追增量</em></h4>'
            f'<p>{esc(keep_next)} 其余时间保持真正低强度，不额外加量。</p>'
            '</div></div>')
    if p2:
        a2 = axes.get(p2) or {}
        rows.append(
            '<div class="abp-plan-row"><span class="abp-prio p2">P2</span>'
            '<div class="abp-plan-body">'
            f'<h4>{esc(a2.get("name") or SHORT[p2])} <em>{_sc(a2.get("score"))}</em></h4>'
            f'<p>{esc(a2.get("next") or "")}</p>'
            '</div></div>')
    # 护栏 + 配速纪律（从数据生成，不写死）
    bits = []
    acwr = state.get("acwr")
    tsb = state.get("tsb")
    bits.append(f'负荷护栏：ACWR 0.8–1.3'
                f'{("（现 %.2f）" % acwr) if acwr is not None else ""}、周量增幅 ≤10%'
                + (f'、TSB < −20 不加质量课；当前 TSB {tsb:+.1f}' if tsb is not None else "。"))
    if tsb is not None and tsb < -10:
        bits.append("先安排 2–3 天低强度或休息，再做质量课。")
    pc = (meta.get("pacing_case") or {})
    if pc:
        try:
            bits.append(
                f'配速纪律：{esc(pc.get("label") or "长距离")} 前段均 '
                f'{esc(AB.fmt_pace(pc["first_pace"]))}/km，末段均 '
                f'{esc(AB.fmt_pace(pc["last_pace"]))}/km（后/前 {float(pc["fade"]):.2f}×）；'
                '下次比赛前 10 km 压到目标配速 +3–5 s/km。')
        except Exception:          # noqa: BLE001 - 缺 pacing_case 字段就不写
            pass
    else:
        hi = float(zones[2] or 0) if len(zones) > 2 else 0.0
        if hi < 5:
            bits.append(f"近 28 天高强度只有 {hi:.1f}%：恢复后补回一条质量课，而不是加更多轻松跑。")
    return ('<section class="abp-card abp-plan">'
            + "".join(rows)
            + f'<div class="abp-guard"><b>护栏与配速纪律</b> · {" ".join(bits)}</div>'
            + '</section>')


# ---------------------------------------------------------------------------
# 整个评估 tab 的 HTML 片段
# ---------------------------------------------------------------------------
def render(data: dict) -> str:
    meta = data.get("meta") or {}
    p = data.get("profile") or {}
    axes = data.get("axes") or {}
    state = data.get("state") or {}
    rec = data.get("recovery") or {}
    audit = data.get("audit") or {}
    zones = meta.get("zones28") or [0, 0, 0]
    scores = data.get("scores") or {}
    order = sorted(RADAR_ORDER,
                   key=lambda k: ((axes.get(k) or {}).get("score")
                                  if (axes.get(k) or {}).get("score") is not None else 999))
    weak_key = order[0]
    strong_keys = sorted([k for k in RADAR_ORDER if scores.get(k) is not None],
                         key=lambda k: -float(scores[k]))[:2]
    wl = "、".join(f"{SHORT[k]} {_sc(scores[k])}" for k in strong_keys) or "—"
    ww = f"{SHORT[weak_key]} {_sc((axes.get(weak_key) or {}).get('score'))}"
    # 缺证据的维度（score=None）：雷达显示「—」，综合分按剩余权重归一，不按 0 分扣
    missing = [SHORT[k] for k in RADAR_ORDER if scores.get(k) is None]
    _miss_note = (f"；缺证据不计入综合：{'、'.join(missing)}" if missing else "")

    def wtxt(w):
        return " / ".join(f"{SHORT[k]}{int(round(float(w.get(k) or 0) * 100))}"
                          for k in RADAR_ORDER)

    trail_exact = p.get("overall_exact_trail")
    road_exact = p.get("overall_exact_road")
    trail_lbl, trail_cls = AB.level_of(trail_exact)
    road_lbl, road_cls = AB.level_of(road_exact)

    b5c = ((data.get("b5") or {}).get("current")) or {}
    best5 = AB.fmt_time(b5c.get("t")) if b5c.get("t") else "—"
    tsb = state.get("tsb")
    hi_zone = float(zones[2] or 0) if len(zones) > 2 else 0.0
    state_note = (
        f'<b>能力</b>是长期底子（{meta.get("window_days", 90)} 天证据）；'
        '<b>状态</b>是今天能不能练（1–7 天）。')
    if tsb is not None and tsb < -10:
        state_note += f'当前 TSB {tsb:+.1f}（疲劳偏深），先补恢复，再上质量课。'
    elif tsb is not None and tsb < -5:
        state_note += f'当前 TSB {tsb:+.1f}（略疲劳），训练以轻松有氧为主。'
    else:
        state_note += '当前训练平衡正常，可按计划训练。'
    if hi_zone < 5:
        state_note += f'近 28 天高强度仅 {hi_zone:.1f}%：恢复后补回一条质量课，而不是加更多轻松跑。'

    parts = ['<div class="abp">']

    # ---- 头卡：综合分 + 路跑/越野切换 + 导出一图流
    export_url_js = ("(location.pathname.indexOf('/app/')===0?"
                     "'/app/ability-share':'/ability-share')")
    parts.append(
        '<section class="abp-card abp-hero">'
        '<div class="abp-hero-top">'
        '<div class="abp-scorebox">'
        f'<span class="abp-score" id="abp-score">{_sc(p.get("overall_road"))}</span>'
        '<span class="abp-score-of">/100 · 路跑综合</span></div>'
        '<button type="button" class="abp-btn abp-export" '
        f'onclick="if(window.GC&amp;&amp;GC.action){{GC.action(\'abilityExport\');}}'
        f'else{{location.href={export_url_js};}}">⇪ 导出一图流</button>'
        '</div>'
        '<div class="abp-goal-row">'
        f'<button type="button" class="abp-goal on" data-ab-goal="road" '
        f'data-score="{_sc(p.get("overall_road"))}" data-level="{esc(p.get("level") or "—")}" '
        f'data-cls="{esc(road_cls)}" data-note="{esc("路跑权重：" + wtxt(p.get("weights_road") or {}) + _miss_note)}">'
        f'路跑 <b>{_sc(p.get("overall_road"))}</b></button>'
        f'<button type="button" class="abp-goal" data-ab-goal="trail" '
        f'data-score="{_sc(p.get("overall_trail"))}" data-level="{esc(trail_lbl)}" '
        f'data-cls="{esc(trail_cls)}" data-note="{esc("越野权重：" + wtxt(p.get("weights_trail") or {}) + _miss_note)}">'
        f'越野 <b>{_sc(p.get("overall_trail"))}</b></button>'
        f'<span class="abp-goal-note" id="abp-goal-note">'
        f'{esc("路跑权重：" + wtxt(p.get("weights_road") or {}) + _miss_note)}</span>'
        '</div>'
        f'<div class="abp-headline">{esc(p.get("headline") or "")}</div>'
        f'<div class="abp-summary">{esc(p.get("summary") or "")}</div>'
        '<div class="abp-meta">'
        f'<span>近 {int(meta.get("window_days") or 90)} 天 <b>{int(meta.get("n_runs_90") or 0)}</b> 次跑 · '
        f'<b>{_f(meta.get("total_km_90"), 1)}</b> km · <b>{_f(meta.get("total_h_90"), 1)}</b> h</span>'
        f'<span>HRmax <b>{_f(meta.get("hrmax"), 0)}</b> · 静息 <b>{_f(meta.get("rhr"), 1)}</b> bpm</span>'
        f'<span>最佳连续 5 km <b>{esc(best5)}</b></span>'
        '</div>'
        f'<div class="abp-verline"><span class="abp-pill {esc(p.get("cls") or "")}" '
        f'id="abp-level">{esc(p.get("level") or "—")}</span>'
        '<span class="abp-pill soft">六维加权 · 能力 90 天</span></div>'
        '</section>')

    # ---- 今日状态条
    parts.append('<div class="abp-state-strip">' + _state_tiles(state) + '</div>')
    parts.append(f'<div class="abp-st-note">{state_note}</div>')

    # ---- 01 雷达
    parts.append(
        '<div class="abp-sec-head"><div><div class="abp-k">01 · ABILITY RADAR</div>'
        '<h2>六维能力雷达</h2>'
        '<p>0–100，越高越强；锚点来自训练学区间与本人历史校准，不是人群百分位</p></div>'
        '<span class="abp-pill soft">能力 · 90d</span></div>')
    parts.append(
        '<section class="abp-card abp-radar-card">'
        f'<div class="abp-radar-wrap">{radar_svg(axes, weak_key)}</div>'
        '<div class="abp-radar-foot"><span><i></i><b>六维当前分</b></span>'
        f'<span>强项：{esc(wl)}</span><span>短板：{esc(ww)}</span>'
        + (f'<span>缺证据：{esc("、".join(missing))}（显示 —，不计入综合）</span>'
           if missing else '')
        + '<span>六维并非正交；看的是不同证据</span></div></section>')

    # ---- 02 分项卡（按分数升序）
    parts.append(
        '<div class="abp-sec-head"><div><div class="abp-k">02 · DIMENSIONS</div>'
        '<h2>分项评估</h2>'
        '<p>按当前分数从低到高排：先看红色短板，再看强项如何保持</p></div>'
        '<span class="abp-pill soft">先补短板</span></div>')
    for k in order:
        if axes.get(k):
            parts.append(_axis_card(k, axes[k]))

    # ---- 03 成长方向
    parts.append(
        '<div class="abp-sec-head"><div><div class="abp-k">03 · GROWTH PLAN</div>'
        '<h2>8 周成长方向</h2>'
        '<p>不是「什么都练」：只把最弱的一维当主攻，其余保持或恢复</p></div>'
        '<span class="abp-pill main">P0 主攻</span></div>')
    parts.append(_plan_block(data, order, zones))

    # ---- 04 状态与训练结构
    zlow, zmod, zhigh = (list(zones) + [0, 0, 0])[:3]
    parts.append(
        '<div class="abp-sec-head"><div><div class="abp-k">04 · STATE &amp; LOAD</div>'
        '<h2>状态与训练结构</h2>'
        '<p>状态差 ≠ 能力差；负荷和强度分布解释「为什么现在是这个分」</p></div>'
        '<span class="abp-pill soft">状态 · 1–28d</span></div>')
    parts.append(
        '<section class="abp-card">'
        '<div class="abp-subh"><span>近 8 个 7 天跑量</span>'
        '<span class="abp-unit">km / 7d</span></div>'
        f'<div class="abp-week-bars">{_week_bars(meta.get("weeks") or [])}</div>'
        '<div class="abp-hr"></div>'
        '<div class="abp-subh"><span>强度分布（近 28 天）</span>'
        '<span class="abp-unit">HRmax 80% / 88% 三区</span></div>'
        f'<div class="abp-zbar"><i class="low" style="width:{float(zlow):.1f}%"></i>'
        f'<i class="mod" style="width:{float(zmod):.1f}%"></i>'
        f'<i class="high" style="width:{float(zhigh):.1f}%"></i></div>'
        '<div class="abp-zlegend">'
        f'<span><i class="dot low"></i>低强度 <b>{float(zlow):.1f}%</b></span>'
        f'<span><i class="dot mod"></i>中强度 <b>{float(zmod):.1f}%</b></span>'
        f'<span><i class="dot high"></i>高强度 <b>{float(zhigh):.1f}%</b></span></div>'
        '<p class="abp-st-note2">按 HRmax 的 80% / 88% 近似 Seiler 三区；'
        f'近 28 天低强度占 {float(zlow):.0f}%，高强度 {float(zhigh):.1f}%。'
        '有氧底子与质量课的配比看这两条线，而不是只看总跑量。</p>'
        '<div class="abp-mini-grid">'
        f'<div class="abp-mini"><span>近 90 天跑量</span>'
        f'<b>{_f(meta.get("total_km_90"), 0)} km</b>'
        f'<small>{_f(meta.get("total_h_90"), 1)} h</small></div>'
        f'<div class="abp-mini"><span>力量（28 天）</span>'
        f'<b>{int(meta.get("strength_28") or 0)} 次</b>'
        f'<small>{int(meta.get("strength_28_min") or 0)} min</small></div>'
        f'<div class="abp-mini"><span>长跑 ≥90 min</span>'
        f'<b>{int(meta.get("long_90") or 0)} 次</b>'
        f'<small>≥2h {int(meta.get("long_2h") or 0)} 次</small></div>'
        '</div>'
        + ('<div class="abp-st-note2">今日恢复度构成：' + " · ".join(
            f'{esc(x.get("name"))} {x.get("score")}'
            for x in (state.get("parts") or [])) + '</div>'
           if state.get("parts") else '')
        + '</section>')

    # ---- 05 证据与口径
    parts.append(
        '<div class="abp-sec-head"><div><div class="abp-k">05 · EVIDENCE &amp; AUDIT</div>'
        '<h2>证据、审计与依据</h2>'
        '<p>先看数据可不可信，再看分数；估计值不是实验室测量</p></div>'
        '<span class="abp-pill soft">透明口径</span></div>')
    race_list = meta.get("race_list") or []
    long_list = meta.get("long_list") or []
    race_tbl = (
        '<div class="abp-subh"><span>比赛 / 高努力长距离'
        f'（{int(meta.get("race_window_days") or 270)} 天，{len(race_list)} 场）</span></div>'
        '<div class="abp-tbl-wrap"><table class="abp-tbl"><thead><tr>'
        '<th>日期</th><th>类型</th><th class="num">km</th><th class="num">用时</th>'
        '<th class="num">均HR</th><th class="num">后/前</th><th class="num">Riegel b</th>'
        f'</tr></thead><tbody>{_race_rows(race_list)}</tbody></table></div>'
        if race_list else '')
    long_tbl = (
        '<div class="abp-subh"><span>近 90 天长跑（≥90 min 移动）</span></div>'
        '<div class="abp-tbl-wrap"><table class="abp-tbl"><thead><tr>'
        '<th>日期</th><th>名称</th><th class="num">km</th>'
        '<th class="num">移动/总 min</th><th class="num">漂移</th>'
        '<th class="num">末段/前段 EF</th>'
        f'</tr></thead><tbody>{_long_rows(long_list)}</tbody></table></div>'
        if long_list else '')
    basis_items = "".join(
        f'<li><b>{esc((axes.get(k) or {}).get("name") or SHORT[k])}</b>：'
        f'{esc((axes.get(k) or {}).get("basis") or "")}</li>'
        for k in RADAR_ORDER if axes.get(k))
    parts.append(
        '<section class="abp-card">'
        '<div class="abp-subh"><span>数据审计（本次评估实际处理的坑）</span></div>'
        '<ul class="abp-audit">'
        f'<li><b>覆盖：</b>近 {int(meta.get("window_days") or 90)} 天 '
        f'{int(meta.get("n_runs_90") or 0)} 次跑步 · {_f(meta.get("total_km_90"), 1)} km · '
        f'{_f(meta.get("total_h_90"), 1)} h；≥90 min 移动长跑 {int(meta.get("long_90") or 0)} 次；'
        f'近 90 天有 {int(rec.get("status_n") or 0)} 个有效 HRV 夜晚。</li>'
        f'<li><b>GPS/字段异常：</b>全年 raw 最快分段中有 {int(audit.get("bad_splits") or 0)} 次不可信值'
        '（已丢弃，不用来算 1 km / 5 km）。</li>'
        '<li><b>休息圈陷阱：</b>间歇去掉组间休息后不能算连续 5 km；最佳连续 5 km 只用连续整公里圈。</li>'
        '<li><b>停走长距离：</b>移动占比过低的长距离不计入长跑漂移；长距离表用移动时长，不用含停表总时长。</li>'
        '<li><b>短圈心率：</b>短圈/爬楼的单趟心率均值与序列常对不齐，VAM 只用「爬升 ÷ 用时」。</li>'
        + (f'<li><b>设备 VO₂max：</b>手表 raw 约 {_f(audit.get("garmin_vo2"), 0)}，'
           f'与实测 VDOT 差约 {_f(audit.get("watch_vs_vdot"), 1)}；Uth 心率比值法约 '
           f'{_f(meta.get("uth_vo2"), 1)}，只作交叉校验，不作为锚点。</li>'
           if audit.get("garmin_vo2") else '')
        + '<li><b>未纳入：</b>乳酸、功率计、主观 RPE/疼痛、天气与海拔标准化。'
        '六维分数是训练参考，不是医疗或选材结论。</li>'
        '</ul>'
        + race_tbl + long_tbl +
        '<details class="abp-refs"><summary>口径与理论依据（展开）</summary>'
        '<div class="abp-refs-body">'
        '<ul class="abp-basis-list">' + basis_items + '</ul>'
        '<p><b>核心公式</b>：VDOT = VO₂(v) ÷ %VO₂max(t)；有氧解耦 = (EF₁−EF₂)/EF₁ × 100%；'
        'Riegel T₂ = T₁·(D₂/D₁)^b；临界速度 D = CS·t + D′；'
        '坡度代价 C(i) 取 Minetti (2002)；心率比值 VO₂max ≈ 15.3×HRmax/HRrest（仅校验）。</p>'
        '<p>评分锚点与权重为 v0.1 校准，仅作训练参考；完整口径见 docs/跑者能力评估体系.md。</p>'
        '</div></details>'
        '</section>')

    parts.append(
        '<div class="abp-foot">只读本机数据 · 无网络 · 仅作训练参考，不构成医疗建议</div>')
    parts.append('</div>')
    return "".join(parts)


# ---------------------------------------------------------------------------
# 样式（全部 .abp-* 作用域；颜色只取主题变量，深/浅/方舟皮肤自动跟随）
# ---------------------------------------------------------------------------
CSS = r"""
.abp{font-size:13px;line-height:1.6;color:var(--ink);padding-bottom:4px}
.abp *{box-sizing:border-box}
.abp-card{position:relative;overflow:hidden;background:var(--surface);
  border:1px solid var(--line);border-radius:16px;padding:14px;margin-top:12px;
  box-shadow:var(--e1)}
.abp-card.hero{border-color:var(--line-brand);
  background:linear-gradient(180deg,var(--surface-2),var(--surface) 72%)}
.abp-hero-top{display:flex;align-items:flex-start;justify-content:space-between;gap:10px}
.abp-scorebox{display:flex;align-items:flex-end;gap:7px;flex-wrap:wrap;min-width:0}
.abp-score{font-weight:700;font-size:56px;line-height:.9;letter-spacing:-2px;
  color:var(--brand-ink);font-variant-numeric:tabular-nums}
.abp-score-of{font-size:11px;color:var(--ink-3);padding-bottom:7px}
.abp-btn{border:1px solid var(--line-strong);background:var(--surface-2);color:var(--ink);
  border-radius:10px;padding:9px 12px;font-size:12px;font-weight:600;font-family:inherit;
  cursor:pointer;white-space:nowrap;min-height:40px;display:inline-flex;align-items:center;gap:5px}
.abp-btn:active{opacity:.82;transform:scale(.98)}
.abp-export{border-color:var(--line-brand);background:var(--brand-soft);color:var(--brand-ink)}
.abp-goal-row{display:flex;align-items:center;gap:6px;margin-top:10px;flex-wrap:wrap}
.abp-goal{appearance:none;background:var(--surface-2);border:1px solid var(--line);
  color:var(--ink-2);font-family:inherit;font-size:11px;padding:6px 10px;
  border-radius:9px;cursor:pointer;line-height:1;display:inline-flex;align-items:center;gap:5px}
.abp-goal b{font-size:12px;font-variant-numeric:tabular-nums}
.abp-goal.on{color:var(--ink-inv);background:var(--brand);border-color:var(--brand);font-weight:600}
.abp-goal-note{font-size:11px;color:var(--ink-3);margin-left:2px}
.abp-verline{display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin-top:10px}
.abp-pill{display:inline-flex;align-items:center;gap:4px;border:1px solid var(--line);
  border-radius:999px;font-size:11px;line-height:1;padding:5px 9px;color:var(--ink-2);
  white-space:nowrap}
.abp-pill.l5,.abp-pill.l4{color:var(--ok);border-color:var(--ok);background:var(--ok-soft)}
.abp-pill.l3{color:var(--brand-ink);border-color:var(--line-brand);background:var(--brand-soft)}
.abp-pill.l2{color:var(--warn);border-color:var(--warn);background:var(--warn-soft)}
.abp-pill.l1{color:var(--bad);border-color:var(--bad);background:var(--bad-soft)}
.abp-pill.main{color:var(--bad);border-color:var(--bad);background:var(--bad-soft)}
.abp-pill.soft{color:var(--ink-3);border-color:var(--line);background:transparent}
.abp-headline{font-size:13.5px;line-height:1.65;color:var(--ink);margin-top:10px;font-weight:600}
.abp-summary{font-size:12px;line-height:1.7;color:var(--ink-2);margin-top:6px}
.abp-meta{display:flex;flex-wrap:wrap;gap:5px 12px;margin-top:10px;padding-top:9px;
  border-top:1px dashed var(--line);font-size:11px;color:var(--ink-3)}
.abp-meta b{color:var(--ink-2);font-weight:600;font-variant-numeric:tabular-nums}

.abp-state-strip{display:grid;grid-template-columns:repeat(4,1fr);gap:6px;margin-top:10px}
.abp-st-tile{background:var(--surface);border:1px solid var(--line);border-radius:12px;
  padding:9px 8px 8px;min-width:0}
.abp-st-tile span{display:block;font-size:11px;color:var(--ink-3);white-space:nowrap;
  overflow:hidden;text-overflow:ellipsis}
.abp-st-tile b{display:block;font-size:18px;line-height:1.2;margin-top:3px;font-weight:600;
  white-space:nowrap;font-variant-numeric:tabular-nums}
.abp-st-tile small{display:block;font-size:11px;color:var(--ink-3);margin-top:1px;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.abp-st-tile b.cy{color:var(--brand-ink)}
.abp-st-tile b.am{color:var(--warn)}
.abp-st-tile b.rd{color:var(--bad)}
.abp-st-note{font-size:11px;color:var(--ink-3);line-height:1.55;margin-top:8px;padding:0 2px}
.abp-st-note b{color:var(--ink-2);font-weight:600}

.abp-sec-head{display:flex;align-items:flex-end;justify-content:space-between;gap:10px;
  margin:22px 3px 0}
.abp-sec-head .abp-k{font-size:11px;letter-spacing:1.8px;color:var(--brand);font-weight:600}
.abp-sec-head h2{font-size:16px;line-height:1.3;margin-top:2px;font-weight:700}
.abp-sec-head p{font-size:11px;color:var(--ink-3);margin-top:3px;line-height:1.5}

.abp-radar-card{padding-bottom:8px}
.abp-radar-wrap{margin-top:2px}
.abp-radar-svg{display:block;width:100%;height:auto;overflow:visible}
.abp-radar-foot{display:flex;flex-wrap:wrap;gap:6px 12px;align-items:center;
  font-size:11px;color:var(--ink-3);padding:2px 4px 4px}
.abp-radar-foot i{display:inline-block;width:8px;height:8px;border-radius:2px;
  background:var(--brand);margin-right:5px;vertical-align:-1px}
.abp-radar-foot b{color:var(--ink-2);font-weight:500}

.abp-axis{position:relative;overflow:hidden;background:var(--surface);
  border:1px solid var(--line);border-radius:16px;padding:14px;margin-top:12px}
.abp-axis::before{content:"";position:absolute;left:0;top:0;bottom:0;width:3px;
  background:var(--brand);opacity:.75}
.abp-axis.weak{border-color:var(--bad);background:var(--surface)}
.abp-axis.weak::before{background:var(--bad)}
.abp-axis.mid::before{background:var(--warn)}
.abp-ax-head{display:flex;align-items:flex-start;gap:10px}
.abp-ax-badge{flex:none;width:38px;height:38px;border-radius:10px;border:1px solid var(--line);
  background:var(--surface-2);display:flex;align-items:center;justify-content:center;
  font-size:11px;font-weight:700;letter-spacing:.6px;color:var(--brand-ink)}
.abp-axis.weak .abp-ax-badge{color:var(--bad);border-color:var(--bad);background:var(--bad-soft)}
.abp-ax-title{flex:1;min-width:0}
.abp-ax-title h3{font-size:15px;line-height:1.3;display:flex;align-items:baseline;
  gap:7px;flex-wrap:wrap;font-weight:600}
.abp-ax-title h3 small{font-size:11px;letter-spacing:1.2px;color:var(--ink-3);font-weight:400}
.abp-ax-sub{font-size:11px;color:var(--ink-3);margin-top:2px}
.abp-ax-score{flex:none;text-align:right;line-height:1}
.abp-ax-score .n{font-size:30px;font-weight:700;color:var(--brand-ink);letter-spacing:-1px;
  font-variant-numeric:tabular-nums}
.abp-axis.weak .abp-ax-score .n{color:var(--bad)}
.abp-ax-score .of{font-size:11px;color:var(--ink-3);margin-left:1px}
.abp-ax-score .abp-pill{margin-top:5px}
.abp-trend{display:inline-flex;align-items:center;gap:5px;margin-top:10px;font-size:11px;
  line-height:1.45;padding:4px 8px;border-radius:8px;background:var(--surface-2);
  border:1px solid var(--line);color:var(--ink-2)}
.abp-trend.up{color:var(--ok);border-color:var(--ok);background:var(--ok-soft)}
.abp-trend.down{color:var(--bad);border-color:var(--bad);background:var(--bad-soft)}
.abp-trend.flat{color:var(--ink-3)}
.abp-ax-one{font-size:12.5px;line-height:1.68;color:var(--ink-2);margin-top:9px}
.abp-kpis{display:grid;grid-template-columns:repeat(3,1fr);gap:6px;margin-top:10px}
.abp-kpis.four{grid-template-columns:repeat(2,1fr)}
.abp-kpi{background:var(--surface-2);border:1px solid var(--line);border-radius:10px;
  padding:8px 8px 7px;min-width:0}
.abp-kpi span{display:block;font-size:11px;color:var(--ink-3);white-space:nowrap;
  overflow:hidden;text-overflow:ellipsis}
.abp-kpi b{display:block;font-size:15px;font-weight:600;color:var(--ink);line-height:1.25;
  margin-top:2px;white-space:nowrap;font-variant-numeric:tabular-nums}
.abp-kpi small{display:block;font-size:11px;color:var(--ink-3);margin-top:1px;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.abp-evi{display:flex;align-items:flex-start;gap:6px;flex-wrap:wrap;font-size:11px;
  color:var(--ink-3);line-height:1.5;margin-top:9px}
.abp-conf{display:inline-flex;align-items:center;gap:3px;border:1px solid var(--line);
  border-radius:6px;padding:2px 5px;font-size:11px;color:var(--ink-2);flex:none}
.abp-conf.hi{color:var(--ok);border-color:var(--ok)}
.abp-conf.mid{color:var(--warn);border-color:var(--warn)}
.abp-next{margin-top:9px;background:var(--brand-soft);border:1px solid var(--line-brand);
  border-radius:10px;padding:9px 10px;font-size:11.5px;line-height:1.65;color:var(--ink-2)}
.abp-next b{color:var(--brand-ink);font-weight:600;margin-right:4px}
.abp-axis.weak .abp-next{background:var(--bad-soft);border-color:var(--bad)}
.abp-axis.weak .abp-next b{color:var(--bad)}
.abp-basis{font-size:11px;line-height:1.55;color:var(--ink-3);margin-top:8px;
  padding-top:7px;border-top:1px dashed var(--line)}
.abp-basis b{color:var(--ink-2);font-weight:500}

.abp-plan{padding-top:8px}
.abp-plan-row{display:flex;gap:9px;padding:10px 0;border-top:1px solid var(--line)}
.abp-plan-row:first-child{border-top:0;padding-top:4px}
.abp-prio{flex:none;width:26px;height:22px;border-radius:6px;display:flex;align-items:center;
  justify-content:center;font-size:11px;font-weight:700;letter-spacing:.4px}
.abp-prio.p0{background:var(--bad-soft);border:1px solid var(--bad);color:var(--bad)}
.abp-prio.p1{background:var(--brand-soft);border:1px solid var(--line-brand);color:var(--brand-ink)}
.abp-prio.p2{background:var(--warn-soft);border:1px solid var(--warn);color:var(--warn)}
.abp-plan-body{flex:1;min-width:0}
.abp-plan-body h4{font-size:13px;font-weight:600;display:flex;align-items:baseline;
  gap:8px;flex-wrap:wrap}
.abp-plan-body h4 em{font-style:normal;font-size:11px;font-weight:500;color:var(--ink-3)}
.abp-plan-body p{font-size:12px;color:var(--ink-2);margin-top:4px;line-height:1.65}
.abp-plan-body p b{color:var(--ink);font-weight:600}
.abp-guard{margin-top:8px;padding:9px 10px;border-radius:10px;background:var(--surface-2);
  border:1px dashed var(--line);font-size:11px;line-height:1.65;color:var(--ink-2)}
.abp-guard b{color:var(--ink);font-weight:600}

.abp-subh{display:flex;align-items:baseline;justify-content:space-between;gap:8px;
  font-size:12px;color:var(--ink-2);font-weight:600;margin:2px 0 8px}
.abp-unit{font-size:11px;color:var(--ink-3);font-weight:400}
.abp-week-bars{display:flex;align-items:flex-end;gap:6px;height:104px}
.abp-wcol{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;
  gap:3px;min-width:0;height:100%}
.abp-wcol .v{font-size:11px;color:var(--ink-3);font-variant-numeric:tabular-nums;line-height:1}
.abp-wcol .bar{width:72%;max-width:32px;border-radius:5px 5px 2px 2px;background:var(--brand);
  opacity:.72;min-height:3px}
.abp-wcol.now .bar{opacity:1}
.abp-wcol .l{font-size:11px;color:var(--ink-3);white-space:nowrap}
.abp-hr{height:1px;background:var(--line);margin:12px 0 10px}
.abp-zbar{display:flex;height:10px;border-radius:5px;overflow:hidden;background:var(--surface-2)}
.abp-zbar i{display:block;height:100%}
.abp-zbar .low{background:var(--brand);opacity:.65}
.abp-zbar .mod{background:var(--warn)}
.abp-zbar .high{background:var(--bad)}
.abp-zlegend{display:flex;gap:12px;flex-wrap:wrap;font-size:11px;color:var(--ink-3);margin-top:6px}
.abp-zlegend span{display:inline-flex;align-items:center;gap:4px}
.abp-zlegend .dot{width:7px;height:7px;border-radius:2px;display:inline-block}
.abp-zlegend .dot.low{background:var(--brand);opacity:.65}
.abp-zlegend .dot.mod{background:var(--warn)}
.abp-zlegend .dot.high{background:var(--bad)}
.abp-zlegend b{color:var(--ink-2);font-weight:600}
.abp-st-note2{font-size:11px;color:var(--ink-3);line-height:1.6;margin-top:8px}
.abp-mini-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:7px;margin-top:10px}
.abp-mini{background:var(--surface-2);border:1px solid var(--line);border-radius:10px;
  padding:8px 9px;min-width:0}
.abp-mini span{display:block;font-size:11px;color:var(--ink-3);white-space:nowrap;
  overflow:hidden;text-overflow:ellipsis}
.abp-mini b{display:block;font-size:14px;font-weight:600;margin-top:2px;
  font-variant-numeric:tabular-nums}
.abp-mini small{display:block;font-size:11px;color:var(--ink-3);margin-top:1px}

.abp-audit{padding-left:16px;margin:0;display:flex;flex-direction:column;gap:5px;
  font-size:11px;color:var(--ink-3);line-height:1.6}
.abp-audit b{color:var(--ink-2);font-weight:600}
.abp-audit code{font-size:11px;color:var(--ink-2)}
.abp-tbl-wrap{overflow-x:auto;margin-top:4px}
.abp-tbl{width:100%;border-collapse:collapse;font-size:11px;color:var(--ink-2)}
.abp-tbl th{text-align:left;font-weight:600;color:var(--ink-3);padding:5px 4px;
  border-bottom:1px solid var(--line);white-space:nowrap}
.abp-tbl td{padding:5px 4px;border-bottom:1px solid var(--line);white-space:nowrap}
.abp-tbl .num{text-align:right;font-variant-numeric:tabular-nums}
.abp-tbl .warnrow td{color:var(--bad)}
.abp-refs{margin-top:10px;border-top:1px solid var(--line);padding-top:8px}
.abp-refs>summary{cursor:pointer;font-size:11px;color:var(--ink-3);list-style:none}
.abp-refs>summary::-webkit-details-marker{display:none}
.abp-refs>summary::after{content:" ›"}
.abp-refs[open]>summary::after{content:" ⌄"}
.abp-refs-body{font-size:11px;line-height:1.65;color:var(--ink-3);margin-top:8px}
.abp-refs-body p{margin:6px 0 0}
.abp-refs-body b{color:var(--ink-2);font-weight:600}
.abp-basis-list{margin:0;padding-left:16px;display:flex;flex-direction:column;gap:4px}
.abp-foot{text-align:center;font-size:11px;color:var(--ink-3);margin-top:18px;line-height:1.6}
/* 评估页懒补历史明细提示（aiui viewAbility 循环调 ability_topup 时插在顶部） */
.abp-topup{margin:0 0 10px;padding:9px 12px;border:1px solid var(--line);
  border-radius:10px;background:var(--surface-2);font-size:12px;line-height:1.55;
  color:var(--ink-2)}
"""
CSS = _ARB.wrap(CSS)

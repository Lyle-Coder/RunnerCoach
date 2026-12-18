#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""跑者能力评估原型（v0.1）· HTML 渲染层。

计算口径已迁入产品层 `garmin_cn/assess.py`（唯一来源）：
  build() / fmt_time / fmt_pace / 锚点 / 六维口径都从 assess 复用，避免两份漂移。
本文件只保留预览页 HTML/SVG/JS 渲染，输出 preview/ability/index.html（自包含，无外链）。
"""
from __future__ import annotations

import datetime as dt
import html as _html
import json
import math
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garmin_cn.assess import *  # noqa: E402,F401,F403
from garmin_cn.assess import DB_PATH, build, fmt_time, fmt_pace  # noqa: E402


# ---------------------------------------------------------------------------
# 渲染入口（由 render 函数或 main 调用）
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# HTML 渲染（服务端生成主体；JS 只负责雷达与目标切换）
# ---------------------------------------------------------------------------
AXIS_SUB = {
    "aerobic": "最大摄氧 + 有氧效率（同心率下跑多快）",
    "speed": "1 km 最高速 · 无氧储备 · 阈值/最大速度比",
    "climb": "每趟垂直速度 VAM（爬楼 / 坡道）",
    "endurance": "长距离容量 + 有氧漂移（跑久不掉效率）",
    "late": "长距离比赛 / 高配速下的后程保持",
    "recovery": "HRV、静息心率、睡眠与高负荷后回弹",
}
SHORT_W = {"aerobic": "有氧", "speed": "速度", "climb": "爬升", "endurance": "耐力", "late": "后程", "recovery": "恢复"}


def esc(x):
    return _html.escape(str(x), quote=True)


def _sc(v):
    return "—" if v is None else str(int(round(v)))


def _short(s, n=11):
    s = str(s or "")
    return s if len(s) <= n else s[:n] + "…"


def _state_tiles(state):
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
        ("今日恢复度", f"{rd}" if rd is not None else "—", f"{state.get('readiness_level') or '—'}", rd_cls),
        ("训练平衡 TSB", f"{tsb:+.1f}" if tsb is not None else "—",
         f"CTL {state.get('ctl'):.0f} / ATL {state.get('atl'):.0f}" if state.get("ctl") is not None else "—", tsb_cls),
        ("负荷比 ACWR", f"{acwr:.2f}" if acwr is not None else "—", str(state.get("acwr_state") or "—"), acwr_cls),
        ("夜间 HRV", f"{hrv:.0f} ms" if hrv is not None else "—",
         f"{hrv_map.get(str(hrv_st).upper(), hrv_st)} · 7 日均值", "cy"),
    ]
    out = []
    for label, val, sub, cls in tiles:
        out.append(f'<div class="st-tile"><span>{esc(label)}</span>'
                   f'<b class="{cls}">{esc(val)}</b><small>{esc(sub)}</small></div>')
    return "".join(out)


def _axis_card(key, a):
    score = a.get("score")
    weak = score is not None and score < 45
    mid = score is not None and 45 <= score < 65
    cls = "axis-card weak" if weak else ("axis-card mid" if mid else "axis-card")
    sub = AXIS_SUB[key] + (" · 当前短板" if weak else (" · 需关注" if mid else ""))
    piv = "weak" if weak else ("mid" if mid else "ok")
    metrics = "".join(
        f'<div class="kpi"><span>{esc(m[0])}</span><b>{esc(m[1])}</b><small>{esc(m[2])}</small></div>'
        for m in a.get("metrics") or [])
    conf = a.get("confidence") or "中"
    conf_cls = "hi" if conf == "高" else "mid"
    tag = a.get("next_tag") or "建议"
    next_head = "主攻" if tag == "主攻" else ("怎么练" if tag in ("保持", "恢复", "维持") else tag)
    trend = a.get("trend") or "flat"
    return (
        f'<article class="{cls}" data-axis="{esc(key)}">'
        f'<div class="ax-head">'
        f'<div class="ax-badge">{esc(a.get("icon") or "")}</div>'
        f'<div class="ax-title"><h3>{esc(a["name"])}<small>{esc(a.get("en") or "")}</small></h3>'
        f'<div class="ax-sub">{esc(sub)}</div></div>'
        f'<div class="ax-score"><span class="n">{_sc(score)}</span><span class="of">/100</span>'
        f'<div><span class="pill {esc(a.get("cls") or "l2")}">{esc(a.get("label") or "")}</span></div></div>'
        f'</div>'
        f'<div class="trend {trend}">{esc(a.get("trend_text") or "")}</div>'
        f'<p class="ax-one">{esc(a.get("one") or "")}</p>'
        f'<div class="kpis{" four" if len(a.get("metrics") or []) >= 4 else ""}">{metrics}</div>'
        f'<div class="evi"><span class="conf {conf_cls}">置信度 {esc(conf)}</span>'
        f'<span>{esc(a.get("evidence") or "")}</span></div>'
        f'<div class="next"><b>{esc(next_head)}</b>{esc(a.get("next") or "")}</div>'
        f'<p class="basis"><b>口径</b> {esc(a.get("basis") or "")}</p>'
        f'</article>'
    )


def _week_bars(weeks):
    mx = max([w["km"] for w in weeks] + [1.0])
    out = []
    for i, w in enumerate(weeks):
        h = max(3.0, w["km"] / mx * 70.0)
        now = " now" if i == len(weeks) - 1 else ""
        out.append(f'<div class="wcol{now}"><span class="v">{w["km"]:.0f}</span>'
                   f'<div class="bar" style="height:{h:.1f}px"></div>'
                   f'<span class="l">{esc(w["label"])}</span></div>')
    return "".join(out)


def _race_rows(races):
    rows = []
    for r in reversed(races):
        warn = r["fade"] < 0.85
        rows.append(
            f'<tr class="{"warnrow" if warn else ""}">'
            f'<td class="num">{esc(r["date"][5:])}</td>'
            f'<td>{esc(r["category"])}</td>'
            f'<td class="num">{r["km"]:.1f}</td>'
            f'<td class="num">{esc(r["dur"])}</td>'
            f'<td class="num">{r["hr"]}</td>'
            f'<td class="num">{r["fade"]:.2f}×</td>'
            f'<td class="num">{("%.3f" % r["b"]) if r.get("b") else "—"}</td></tr>')
    return "".join(rows)


def _long_rows(longs):
    rows = []
    for r in longs[:6]:
        rows.append(
            f'<tr><td class="num">{esc(r["date"][5:])}</td>'
            f'<td>{esc(_short(r["name"], 14))}</td>'
            f'<td class="num">{r["km"]:.1f}</td>'
            f'<td class="num">{r["min"]}/{r["elapsed"]}</td>'
            f'<td class="num">{r["decoup"]:+.1f}%</td>'
            f'<td class="num">{r["late"]:.0f}%</td></tr>')
    return "".join(rows)


def _render_body(data):
    meta = data["meta"]
    p = data["profile"]
    axes = data["axes"]
    state = data["state"]
    rec = data["recovery"]
    audit = data["audit"]
    zones = meta.get("zones28") or [0, 0, 0]
    scores = data["scores"]
    order = sorted(RADAR_ORDER, key=lambda k: (axes[k]["score"] if axes[k]["score"] is not None else 999))
    weak_key = order[0]
    strong_keys = sorted([k for k in RADAR_ORDER if scores.get(k) is not None],
                         key=lambda k: -scores[k])[:2]
    wl = "、".join(f"{SHORT_W[k]} {_sc(scores[k])}" for k in strong_keys)
    ww = f"{SHORT_W[weak_key]} {_sc(scores[weak_key])}"

    # 权重说明
    def wtxt(w):
        return " / ".join(f"{SHORT_W[k]}{int(round(w[k] * 100))}" for k in RADAR_ORDER)
    w_road = wtxt(p["weights_road"])

    # ---- 头部 / 综合
    parts = []
    parts.append(
        '<div class="topline"><span><b>RUNNERCOACH</b> · 教练 / 主动评估</span>'
        '<span>PROTOTYPE v0.1</span></div>')
    parts.append('<h1>跑者能力画像</h1>')
    parts.append(
        f'<div class="sub"><span>数据截至 <i>{esc(meta["date"])}</i></span><span class="dot"></span>'
        f'<span>训练证据 <i>近 {meta["window_days"]} 天</i></span><span class="dot"></span>'
        f'<span>比赛回看 <i>{meta["race_window_days"]} 天</i></span><span class="dot"></span>'
        f'<span>只读本机数据</span></div>')

    parts.append(
        '<section class="card hero">'
        '<div class="hero-top"><div class="scorebox">'
        f'<span class="score-num" id="hero-score">{p["overall_road"]}</span>'
        '<span class="score-of">/100 · 路跑综合</span></div>'
        f'<div class="score-side"><span class="pill {esc(p["cls"])}" id="hero-level">{esc(p["level"])}</span>'
        '<span class="pill soft">六维加权</span></div></div>'
        '<div class="goal-row">'
        f'<button type="button" class="goal-btn on" data-goal="road">路跑 <b>{p["overall_road"]}</b></button>'
        f'<button type="button" class="goal-btn" data-goal="trail">越野 <b>{p["overall_trail"]}</b></button>'
        f'<span class="goal-note" id="goal-note">{esc(w_road)}</span></div>'
        f'<div class="hero-headline">{esc(p["headline"])}</div>'
        f'<div class="hero-summary">{esc(p["summary"])}</div>'
        '<div class="hero-meta">'
        f'<span>近 90 天 <b>{meta["n_runs_90"]}</b> 次跑 · <b>{meta["total_km_90"]:.1f}</b> km · <b>{meta["total_h_90"]:.1f}</b> h</span>'
        f'<span>HRmax <b>{meta["hrmax"]:.0f}</b> · 静息 <b>{meta["rhr"]:.1f}</b> bpm</span>'
        f'<span>最佳连续 5 km <b>{fmt_time(data["b5"]["current"]["t"]) if data["b5"].get("current") else "—"}</b></span>'
        '</div></section>')

    # ---- 状态条
    parts.append('<div class="state-strip">' + _state_tiles(state) + '</div>')
    parts.append(
        '<div class="st-note"><b>能力</b>是长期底子（90 天证据）；<b>状态</b>是今天能不能练（1–7 天）。'
        f'今天恢复度 {state.get("readiness")}（{state.get("readiness_level")}），但 TSB {state.get("tsb"):+.1f}（疲劳偏深）、'
        f'近 28 天高强度仅 {zones[2]:.1f}% —— 先把恢复补上，再上后程主攻课。</div>')

    # ---- 01 雷达
    parts.append(
        '<div class="sec-head"><div><div class="k">01 · ABILITY RADAR</div>'
        '<h2>六维能力雷达</h2>'
        '<p>0–100，越高越强；锚点来自训练学区间与本人历史校准，不是人群百分位</p></div>'
        '<span class="pill soft">能力 · 90d</span></div>')
    parts.append(
        '<section class="card radar-card">'
        '<div class="radar-wrap"><div id="radar"></div></div>'
        f'<div class="radar-foot"><span><i></i><b>六维当前分</b></span>'
        f'<span>强项：{esc(wl)}</span><span>短板：{esc(ww)}</span>'
        '<span>六维并非正交；速度与有氧共享上限，但看的是不同证据</span></div></section>')

    # ---- 02 分项卡（按分数升序，先看短板）
    parts.append(
        '<div class="sec-head"><div><div class="k">02 · DIMENSIONS</div>'
        '<h2>分项评估</h2>'
        '<p>按当前分数从低到高排：先看红色短板，再看强项如何保持</p></div>'
        '<span class="pill soft">先补短板</span></div>')
    for k in order:
        parts.append(_axis_card(k, axes[k]))

    # ---- 03 成长路线
    pc = meta.get("pacing_case") or {}
    guard = (
        f'负荷护栏：ACWR 0.8–1.3（现 {state.get("acwr"):.2f}）、周量增幅 ≤10%、TSB < −20 不加质量课；'
        f'当前 TSB {state.get("tsb"):+.1f}，先 2–3 天低强度/休息再做主攻课。'
        if state.get("tsb") is not None else "负荷护栏：ACWR 0.8–1.3，周量增幅 ≤10%。")
    pace_txt = ""
    if pc:
        pace_txt = (f' 比赛配速纪律：{esc(pc.get("label") or "全马")} '
                    f'前 15 km 均 {fmt_pace(pc["first_pace"])}/km，最后 10 km 均 {fmt_pace(pc["last_pace"])}/km'
                    f'（后/前 {pc["fade"]:.2f}×）；下次全马前 10 km 压到目标配速 +3–5 s/km。')
    parts.append(
        '<div class="sec-head"><div><div class="k">03 · GROWTH PLAN</div>'
        '<h2>8 周成长方向</h2>'
        '<p>不是「什么都练」：只把最弱的一维当主攻，其余保持或恢复</p></div>'
        '<span class="pill main">P0 主攻</span></div>')
    parts.append(
        '<section class="card plan">'
        '<div class="plan-row"><span class="prio p0">P0</span><div class="plan-body">'
        f'<h4>后程维持 <em>{_sc(scores["late"])} → 目标 ≥ 55（8 周）</em></h4>'
        f'<p>{esc(axes["late"]["next"])}</p>'
        '<p><b>验证：</b>4 周后长跑末段/前段 ≥ 0.90；全马配速模拟末段 20 min 衰减 < 5%；Riegel b 往 ≤ 1.10 靠。</p>'
        '</div></div>'
        '<div class="plan-row"><span class="prio p1">P1</span><div class="plan-body">'
        f'<h4>有氧 / 速度保持 <em>{_sc(scores["aerobic"])} / {_sc(scores["speed"])}，不追增量</em></h4>'
        f'<p>每周总量不加大；每 10–14 天 1 次 4–5×3–4 min 的 VO₂max 刺激（3:30–3:40/km 或 HR 90–95% HRmax），其余 85% 真正低强度。'
        f'近 28 天高强度只有 {zones[2]:.1f}%：不是加更多轻松跑，而是恢复后补回一条质量课。</p>'
        '</div></div>'
        '<div class="plan-row"><span class="prio p2">P2</span><div class="plan-body">'
        f'<h4>恢复 / 睡眠 <em>{_sc(scores["recovery"])}，睡眠是瓶颈</em></h4>'
        f'<p>睡眠满足率 {rec["sleep_ratio"]:.0f}% → 目标 ≥90%（每天多 30–45 min）；高强度课后 24–48 h 只做轻松跑或休息；'
        f'维持每周 2 次力量（近 28 天 {meta["strength_28"]} 次 / {meta["strength_28_min"]} min，做得好）。</p>'
        '</div></div>'
        f'<div class="guard"><b>护栏与配速纪律</b> · {guard}{pace_txt}</div>'
        '</section>')

    # ---- 04 状态与结构
    parts.append(
        '<div class="sec-head"><div><div class="k">04 · STATE &amp; LOAD</div>'
        '<h2>状态与训练结构</h2>'
        '<p>状态差 ≠ 能力差；负荷和强度分布解释「为什么现在是这个分」</p></div>'
        '<span class="pill soft">状态 · 1–28d</span></div>')
    zlow, zmod, zhigh = zones
    parts.append(
        '<section class="card">'
        '<div class="cmp-subh" style="font-size:12px;color:var(--ink2);font-weight:600;display:flex;justify-content:space-between;align-items:baseline">'
        '<span>近 8 个 7 天跑量</span><span style="font-size:10px;color:var(--ink3);font-family:var(--mono)">km / 7d</span></div>'
        f'<div class="week-bars">{_week_bars(meta["weeks"])}</div>'
        '<div style="height:1px;background:var(--line);margin:12px 0 10px"></div>'
        '<div style="font-size:12px;color:var(--ink2);font-weight:600">强度分布（近 28 天）</div>'
        f'<div class="zbar"><i class="zlow" style="width:{zlow}%"></i><i class="zmod" style="width:{zmod}%"></i><i class="zhigh" style="width:{zhigh}%"></i></div>'
        f'<div class="zlegend"><span><i class="dot-legend" style="background:rgba(78,196,214,.62)"></i>低强度 <b>{zlow:.1f}%</b></span>'
        f'<span><i class="dot-legend" style="background:rgba(217,164,65,.75)"></i>中强度 <b>{zmod:.1f}%</b></span>'
        f'<span><i class="dot-legend" style="background:var(--red)"></i>高强度 <b>{zhigh:.1f}%</b></span></div>'
        '<p class="st-note" style="margin-top:8px">按 HRmax 的 80% / 88% 近似 Seiler 三区；'
        '近 28 天低强度占 ' + f'{zlow:.0f}%' + '，高强度只有 ' + f'{zhigh:.1f}%' + '。有氧底子已经够厚，'
        '缺的是高质量刺激与恢复平衡（TSB ' + (f'{state.get("tsb"):+.1f}' if state.get("tsb") is not None else '—') + '）。</p>'
        '<div class="mini-grid">'
        f'<div class="mini"><span>近 90 天跑量</span><b>{meta["total_km_90"]:.0f} km</b><small>{meta["total_h_90"]:.1f} h</small></div>'
        f'<div class="mini"><span>力量（28 天）</span><b>{meta["strength_28"]} 次</b><small>{meta["strength_28_min"]} min</small></div>'
        f'<div class="mini"><span>长跑 ≥90 min</span><b>{meta["long_90"]} 次</b><small>≥2h {meta["long_2h"]} 次</small></div>'
        '</div>'
        '<div class="st-note" style="margin-top:9px">今日恢复度构成：' +
        " · ".join(f'{esc(x["name"])} {x["score"]}' for x in (state.get("parts") or [])) +
        '</div>'
        '</section>')

    # ---- 05 审计
    parts.append(
        '<div class="sec-head"><div><div class="k">05 · EVIDENCE &amp; AUDIT</div>'
        '<h2>证据、审计与依据</h2>'
        '<p>先看数据可不可信，再看分数；估计值不是实验室测量</p></div>'
        '<span class="pill soft">透明口径</span></div>')
    race_list = meta.get("race_list") or []
    long_list = meta.get("long_list") or []
    parts.append('<section class="card">'
                 '<div style="font-size:12px;color:var(--ink2);font-weight:600">数据审计（本次评估实际处理的坑）</div>'
                 '<ul class="audit-list">'
                 f'<li><b>覆盖：</b>近 90 天 {meta["n_runs_90"]} 次跑步（含短恢复跑）· {meta["total_km_90"]:.1f} km · {meta["total_h_90"]:.1f} h；'
                 f'心率/配速序列齐全；≥90 min 移动长跑 {meta["long_90"]} 次；近 90 天有 {rec["status_n"]} 个有效 HRV 夜晚（HRV/睡眠自 2026-01 起可用）。</li>'
                 f'<li><b>GPS/字段异常：</b>全年 raw <code>fastestSplit_1000</code> 有 {audit["bad_splits"]} 次 &lt;150 s（最小 80 s）、'
                 '<code>fastestSplit_5000</code> 出现 9:26 的不可信值——全部丢弃，不用来算 1 km / 5 km。</li>'
                 '<li><b>休息圈陷阱：</b>07-15 的 5×1 km 间歇去掉组间休息后不能算连续 5 km；最佳连续 5 km 只用连续整公里圈，取 09-23 的 18:11。</li>'
                 f'<li><b>停走长距离：</b>如 21 km / 7.8 h（移动占比 15%）不计入长跑漂移；长距离表用移动时长，不用含停表总时长。</li>'
                 '<li><b>短圈心率：</b>12 层爬楼的单趟心率均值与序列对不齐（光学心率 + 采样间隔），VAM 只用「爬升 ÷ 用时」；'
                 'HRR60 实测 60 s 降幅 0–7 bpm，不可靠，不进评分。</li>'
                 f'<li><b>设备 VO₂max：</b>手表 raw <code>vO2MaxValue</code> 约 {audit.get("garmin_vo2") or 0:.0f}，实测 VDOT {data["b5"]["current"]["vdot"]:.1f}（差 {audit.get("watch_vs_vdot") or 0:.1f}）；'
                 f'Uth 心率比值法 15.3×HRmax/RHR ≈ {meta.get("uth_vo2") or 0:.1f}，进一步偏高——只作交叉校验，不作为锚点。</li>'
                 '<li><b>Riegel 口径：</b>只纳入平均心率 ≥80% HRmax 的高努力长距离（2 全马 + 2 半马）；成都 4:01、乌兰察布 3:44 等低心率长距离未计入，避免把训练跑当比赛。</li>'
                 '<li><b>未纳入：</b>乳酸、功率计、主观 RPE/疼痛、天气与海拔标准化；比赛未标「是否全力」。六维分数是训练参考，不是医疗或选材结论。</li>'
                 '</ul>'
                 '<div style="font-size:11px;color:var(--ink2);font-weight:600;margin-top:12px">比赛 / 高努力长距离（270 天，4 场）</div>'
                 '<div class="tbl-wrap"><table class="tbl"><thead><tr>'
                 '<th>日期</th><th>类型</th><th class="num">km</th><th class="num">用时</th>'
                 '<th class="num">均HR</th><th class="num">后/前5k</th><th class="num">Riegel b</th>'
                 f'</tr></thead><tbody>{_race_rows(race_list)}</tbody></table></div>'
                 '<div style="font-size:11px;color:var(--ink2);font-weight:600;margin-top:12px">近 90 天长跑（≥90 min 移动）</div>'
                 '<div class="tbl-wrap"><table class="tbl"><thead><tr>'
                 '<th>日期</th><th>名称</th><th class="num">km</th><th class="num">移动/总 min</th>'
                 '<th class="num">漂移</th><th class="num">末段/前段 EF</th>'
                 f'</tr></thead><tbody>{_long_rows(long_list)}</tbody></table></div>'
                 '<div class="formula-box">'
                 '<b>核心公式（节选）</b><br>'
                 '① VDOT = VO₂(v) ÷ %VO₂max(t)；VO₂(v)=−4.60+0.182258v+0.000104v²；%VO₂max(t)=0.8+0.1894393e^(−0.012778t)+0.2989558e^(−0.1932605t)（v=m/min, t=min）<br>'
                 '② 有氧解耦 = (EF₁−EF₂)/EF₁ × 100%，EF = GAP 等效速度 ÷ 心率；5% 常用参考线，>10% 明显漂移<br>'
                 '③ 比赛耐力衰减：Riegel T₂ = T₁·(D₂/D₁)^b；b 由两场成绩反解（1.06 世界纪录/高跑量；大众 1.07–1.09）<br>'
                 '④ 临界速度 D = CS·t + D′；D′ = (v₁ₖₘ − CS)·t₁ₖₘ；CS/vVO₂max = 可持续比例（本例 88%）<br>'
                 '⑤ 坡度代价 C(i)=155.4i⁵−30.4i⁴−43.3i³+46.3i²+19.5i+3.6 J·kg⁻¹·m⁻¹；VAM = 爬升 ÷ 用时 × 3600<br>'
                 '⑥ 心率比值 VO₂max ≈ 15.3×HRmax/HRrest（仅校验）；Garmin/Firstbeat 误差约 3–5（胸带）/ 5–8（腕部）ml/kg/min'
                 '</div>'
                 '<details class="refs"><summary>理论依据与参考文献（展开）</summary><div class="refs-body">'
                 '<p><b>能力定义</b>：Joyner 模型（VO₂max × 可持续比例 ÷ 跑步经济性）；Jones 2024/2025 生理韧性（durability）为第四维。</p>'
                 '<p><b>VDOT</b>：Daniels &amp; Gilbert (1979)；Daniels 训练配速表。VDOT 是表现分，不是实验室 VO₂max。</p>'
                 '<p><b>VO₂max 估算</b>：Uth et al. (2004) Eur J Appl Physiol 91:111–115（15.3×HRmax/HRrest，训练男性 r=0.97，普通人群显著下降）；'
                 'Garmin Firstbeat 综述（2025）MAE 3–5 ml/kg/min（胸带）、5–8（腕部），HRmax 误差 15 bpm 可带来 ~7–9% 偏差。</p>'
                 '<p><b>有氧解耦</b>：Friel（EF / Pa:HR）；Coyle &amp; González-Alonso (2001) Exerc Sport Sci Rev 29(2):88–92（心血管漂移）。</p>'
                 '<p><b>耐力/后程维持</b>：Riegel (1981) American Scientist 69:285–290；Vickers &amp; Vertosick (2016) BMC Sports Sci Med Rehabil 8:26（2303 名大众跑者，Riegel 对半马内校准好、全马偏乐观）；'
                 'Nuuttila et al. (2025) Eur J Appl Physiol 125:697–705（90 min 低强度后 LT1 速度下降 男 −5.3% / 女 −5.8%）；'
                 'Zanini et al. (2025) SJMSS（120 min 后阈值速度 −6.6%，90 min 时 −3.0%，跑步经济性 −5.8%）；Jones (2025) SJMSS 生理韧性综述（长时、疲劳下配速、力量/增强式可训练）。</p>'
                 '<p><b>临界速度/速度</b>：Monod &amp; Scherrer (1965)；Jones et al. (2010) Med Sci Sports Exerc（CS 与 MLSS 相关但不等同，CS 可持续约 20–30 min）；'
                 'Poole et al. (2016)；Billat et al. (2000) Eur J Appl Physiol 82:178–187（vVO₂max 间歇，约 50% 时间达到 VO₂max）。</p>'
                 '<p><b>坡度/爬升</b>：Minetti et al. (2002) J Appl Physiol（C(i) 多项式）；GAP 以 C(i)/3.6 折算。</p>'
                 '<p><b>恢复</b>：Plews et al. (2013) Sports Med 43:773–781 / (2012)；Buchheit (2014) Front Physiol 5:73（Ln rMSSD 日间变异 10–20%，用 7 天均值/至少 3–4 晚）；'
                 'Daanen et al. (2012) IJSPP 7:251–260（HRR 与训练状态）；Cole et al. (1999) NEJM 341:1351–1357（HRR 预后，非运动员截点）。</p>'
                 '<p><b>负荷/强度分布</b>：Banister (1991) TRIMP（男 0.64e^(1.92x)，女 0.86e^(1.67x)）；Seiler (2010) 80/20 两极化；'
                 'Gabbett (2016) BJSM ACWR 0.8–1.3；Impellizzeri et al. (2020/2021) 对 ACWR 的因果/数学耦合批评（故这里只当护栏，不当伤病预测）。</p>'
                 '<p><b>力量/技术</b>：Blagrove et al. (2018) 24 项研究：2–3 次/周力量使跑步经济性提高 2–8%、1.5–10 km 计时提高 2–4%；'
                 'Zanini et al. (2025)：力量训练可减轻 90 min 疲劳后摄氧成本；Folland et al. (2017) MSSE 49:1412–1423（技术解释 39% 经济性变异）。</p>'
                 '<p><b>心率-摄氧量</b>：Swain et al. (1994)（%HRmax ≈ 0.64×%VO₂max + 37，用于强度区间近似）。</p>'
                 '</div></details>'
                 '</section>')

    parts.append(
        '<div class="footer"><b>跑者能力评估 · 原型 v0.1</b><br>'
        '只读 data/garmin.db · 无网络 · 评分锚点与权重为 v0.1 校准，待真实用户回测<br>'
        '口径与公式全文：<b>docs/跑者能力评估体系.md</b> · 仅作训练参考，不构成医疗建议</div>')
    return "".join(parts)


def render(data, out_dir=HERE):
    out_dir = Path(out_dir)
    tpl = (out_dir / "template.html").read_text(encoding="utf-8")
    css = (out_dir / "style.css").read_text(encoding="utf-8")
    js = (out_dir / "app.js").read_text(encoding="utf-8")
    body = _render_body(data)
    data_js = json.dumps(data, ensure_ascii=False, indent=1).replace("</", "<\\/")
    html = (tpl.replace("{{CSS}}", css).replace("{{BODY}}", body)
               .replace("{{DATA}}", data_js).replace("{{JS}}", js))
    out = out_dir / "index.html"
    out.write_text(html, encoding="utf-8")
    return out


def main(argv=None):
    data = build()
    out = render(data)
    print("== 跑者能力评估（真实库）", data["meta"]["date"], "HRmax", data["meta"]["hrmax"],
          "RHR", data["meta"]["rhr"], "refHR", data["meta"]["ref_hr"])
    for k in RADAR_ORDER:
        a = data["axes"][k]
        print(f"  {a['name']:6s} {a['score']:>4}  {a['label']:8s}  trend={a['trend']:5s} | {a['trend_text']}")
    p = data["profile"]
    print(f"  综合 路跑 {p['overall_road']} / 越野 {p['overall_trail']} | {p['level']}")
    print("  ", p["summary"])
    print("  state:", {k: data["state"].get(k) for k in ("readiness", "readiness_level", "ctl", "atl", "tsb", "acwr", "acwr_state")})
    print("  wrote", out, f"({out.stat().st_size} bytes)")
    return data


if __name__ == "__main__":
    main()

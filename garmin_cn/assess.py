#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""跑者能力评估 · 计算层（v0.1，产品层唯一口径）。

设计口径见 docs/跑者能力评估体系.md：
  能力（90 天训练证据）≠ 状态（今日/7 天）≠ 负荷（28 天）
  六维：有氧引擎 / 速度储备 / 爬坡能力 / 耐力底盘 / 后程维持 / 恢复韧性

对外接口：
  build(db_path=None, today=None, data=None)  -> dict（六维分 + axes + meta + state，同原型）
  impact(db_path=None, date=None, res=None) -> dict（今日训练 → 能力画像影响，三层）
  trend(db_path=None, ends=None) -> list（周报/月报的多期快照，带磁盘缓存）
  cached(db_path=None, today=None) -> dict（build() 的磁盘/内存缓存版：首页/评估页/分享图共用）
  default_db() -> Path（GARMIN_HOME/data/garmin.db 或仓库 data/garmin.db）

只读本地库、零网络；preview/ability/build.py（渲染）、share.py（分享图）、
report.py（今日看板）都从这里取数，不再各算一份。
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import re
import sqlite3
import statistics as st
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN_TYPES = ("running", "trail_running", "track_running")


def default_db() -> Path:
    """库路径：GARMIN_HOME/data/garmin.db（App/网页版子进程会设）；否则仓库 data/。"""
    home = os.environ.get("GARMIN_HOME")
    base = Path(home).expanduser() if home else ROOT
    return base / "data" / "garmin.db"


DB_PATH = default_db()


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def mean(vals):
    vals = [v for v in vals if v is not None]
    return sum(vals) / len(vals) if vals else None


def median(vals):
    vals = [v for v in vals if v is not None]
    return float(st.median(vals)) if vals else None


def clamp(v, lo=0.0, hi=100.0):
    return max(lo, min(hi, float(v)))


def anchor(v, points):
    """分段线性锚点：[(值, 分数), ...]，超出两端取端点。"""
    if v is None:
        return None
    pts = sorted(points)
    if v <= pts[0][0]:
        return float(pts[0][1])
    if v >= pts[-1][0]:
        return float(pts[-1][1])
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x0 <= v <= x1:
            return y0 + (y1 - y0) * (v - x0) / (x1 - x0)
    return float(pts[-1][1])


def fmt_time(sec):
    sec = int(round(sec))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def fmt_pace(sec):
    if not sec:
        return "—"
    sec = int(round(sec))
    return f"{sec // 60}′{sec % 60:02d}″"


def fmt_km(v):
    return f"{v:.1f}" if v is not None else "—"


# ---------------------------------------------------------------------------
# 评分锚点（v0.1：文献区间 + 个人数据校准；不是人群百分位；后续可按真实用户回测）
# ---------------------------------------------------------------------------
ANCHORS = {
    # VDOT：30=入门 40=健康跑者 50=良好 60=强 70=精英
    "vdot": [(30, 10), (35, 20), (40, 32), (45, 46), (50, 60), (55, 73), (60, 84), (65, 92), (70, 97)],
    # 65% 心率储备下的等效速度 km/h（有氧效率：越快越省）
    "ef_kph": [(8.5, 10), (9.5, 25), (10.5, 42), (11.0, 52), (11.5, 62), (12.0, 70), (12.5, 78), (13.0, 85), (14.0, 93), (15.0, 97)],
    # 最佳 1 km 等效速度 km/h
    "km1_kph": [(12.0, 8), (13.0, 20), (14.0, 34), (15.0, 48), (16.0, 62), (17.0, 76), (17.5, 84), (18.0, 90), (19.0, 96)],
    # 无氧距离储备 D′（m）
    "dprime": [(50, 20), (100, 40), (150, 60), (200, 78), (250, 90), (300, 96)],
    # CS / vVO2max：阈值速度占最大摄氧速度的百分比（%，Joyner 可持续比例）
    "cs_frac": [(75, 15), (80, 35), (83, 52), (85, 64), (88, 78), (90, 86), (92, 93), (95, 97)],
    # 爬楼每趟 VAM（垂直米/小时）
    "vam": [(700, 10), (900, 25), (1100, 40), (1300, 55), (1500, 68), (1700, 78), (1900, 86), (2100, 92), (2400, 97)],
    # 有氧漂移/解耦（%（越低越好）：5% 是常用参考线，>10% 明显漂移
    "decoup": [(-2, 96), (0, 95), (2, 90), (4, 80), (5, 72), (6, 66), (8, 52), (10, 40), (12, 30), (15, 18), (20, 8)],
    # 长跑容量（最长连续时长，min）
    "long_min": [(60, 15), (90, 30), (120, 45), (150, 58), (180, 68), (210, 78), (240, 85), (300, 93), (360, 97)],
    # 比赛后程/前段速度比（1.00 = 匀速；>1 = 负分段）
    "race_fade": [(0.60, 5), (0.70, 14), (0.75, 24), (0.80, 36), (0.85, 48), (0.90, 62), (0.95, 76), (1.00, 88), (1.05, 95)],
    # Riegel 疲劳指数 b（1.06 世界纪录/高跑量；1.07–1.09 大众跑者；越大越不耐久）
    "riegel": [(1.04, 95), (1.06, 85), (1.08, 70), (1.10, 52), (1.12, 35), (1.14, 20), (1.16, 10), (1.18, 4)],
    # 间歇组间 EF 衰减（%（越接近 0 越好）
    "int_fade": [(-8, 97), (-4, 93), (-2, 89), (0, 84), (2, 76), (4, 66), (6, 55), (8, 44), (12, 24), (20, 8)],
    # 恢复：HRV 平衡日占比 %
    "balanced": [(50, 35), (65, 55), (75, 68), (85, 80), (95, 90)],
    # 恢复：28 天 HRV 相对 120 天基线 %
    "hrv_delta": [(-10, 25), (-5, 45), (0, 65), (3, 78), (6, 86)],
    # 恢复：28 天静息心率相对基线（+bpm，越低越好）
    "rhr_delta": [(0, 86), (1, 80), (2, 65), (3, 55), (4, 45), (6, 25)],
    # 恢复：睡眠满足需求 %
    "sleep_need": [(60, 25), (70, 40), (80, 58), (85, 65), (90, 75), (100, 90)],
    # 恢复：高强度日次日 HRV 跌幅（负 %，越接近 0 越稳）
    "hard_drop": [(-20, 25), (-12, 45), (-9, 60), (-6, 72), (-3, 82), (0, 88)],
}

ROAD_W = {"aerobic": 0.25, "speed": 0.15, "climb": 0.05, "endurance": 0.20, "late": 0.20, "recovery": 0.15}
TRAIL_W = {"aerobic": 0.20, "speed": 0.10, "climb": 0.25, "endurance": 0.15, "late": 0.15, "recovery": 0.15}

AXIS_META = {
    "aerobic": {"name": "有氧引擎", "short": "有氧", "en": "AEROBIC", "icon": "O2"},
    "speed": {"name": "速度储备", "short": "速度", "en": "SPEED", "icon": "SPD"},
    "climb": {"name": "爬坡能力", "short": "爬升", "en": "CLIMB", "icon": "VAM"},
    "endurance": {"name": "耐力底盘", "short": "耐力", "en": "ENDURANCE", "icon": "END"},
    "late": {"name": "后程维持", "short": "后程", "en": "DURABILITY", "icon": "FIN"},
    "recovery": {"name": "恢复韧性", "short": "恢复", "en": "RECOVERY", "icon": "REC"},
}
RADAR_ORDER = ["aerobic", "speed", "climb", "endurance", "late", "recovery"]

# 评分下方那句话的结论尾巴：必须跟着最弱项走。以前尾巴固定写「跑得快，
# 不等于比赛后程也快」，最弱项是有氧 / 恢复 / 爬坡的人看到的也是同一句。
_WEAK_TAIL = {
    "aerobic": "速度是门票，有氧引擎决定能跑多远——先把长距离底子垫起来。",
    "speed": "耐力够用，缺的是把配速提起来的上限——补几条间歇/阈值课见效最快。",
    "climb": "平路已经够用，爬坡是最直接能提分的那一维。",
    "endurance": "速度有了，但距离一拉长就掉档——耐力底盘还得再垫厚。",
    "late": "跑得快，不等于比赛后程也快。",
    "recovery": "练得下去还要恢复得回来——先把恢复底盘补上，训练才吃得下。",
}


def _sv(v) -> str:
    return "—" if v is None else str(int(round(float(v))))


def _weak_tail(weak_key: str, top_val=None, weak_val=None) -> str:
    k = weak_key if weak_key in _WEAK_TAIL else "late"
    if (top_val is not None and weak_val is not None
            and (float(top_val) - float(weak_val)) < 8):
        return "六维比较均衡，把最弱项再抬一档就是最直接的提分点。"
    return _WEAK_TAIL[k]


def headline_text(strong, weak) -> str:
    """评分下方的一句话：强项/最弱项 + 按最弱维度给出的结论。

    `strong` 是不含最弱项的前两名 `[(分数, key), (分数, key)]`，
    `weak` 是最弱项 `(分数, key)`。
    """
    (v1, k1), (v2, k2) = strong[0], strong[1]
    wv, wk = weak
    return (f"{AXIS_META[k1]['short']} {_sv(v1)}、{AXIS_META[k2]['short']} {_sv(v2)} 是底盘，"
            f"{AXIS_META[wk]['short']} {_sv(wv)} 是天花板："
            + _weak_tail(wk, v1, wv))


# ---------------------------------------------------------------------------
# 理论公式
# ---------------------------------------------------------------------------
def vdot_from_perf(dist_m, t_s):
    """Daniels & Gilbert (1979) 的 VDOT：VO2(v) / %VO2max(t)。v=m/min, t=min。"""
    v = dist_m / (t_s / 60.0)
    t = t_s / 60.0
    vo2 = -4.60 + 0.182258 * v + 0.000104 * v * v
    frac = (0.8 + 0.1894393 * math.exp(-0.012778 * t)
            + 0.2989558 * math.exp(-0.1932605 * t))
    return vo2 / frac


def v_vo2max_from_vdot(vdot):
    """由 VO2max 反解 Daniels 速度方程：m/min → m/s。"""
    # 0.000104 v² + 0.182258 v - (4.60 + vdot) = 0
    a, b, c = 0.000104, 0.182258, -(4.60 + vdot)
    disc = b * b - 4 * a * c
    return (-b + math.sqrt(disc)) / (2 * a) / 60.0


# ---------------------------------------------------------------------------
# 数据加载
# ---------------------------------------------------------------------------
def _minetti_cost(grade: float) -> float:
    """Minetti (2002) 单位距离能量代价 C(i)，J/(kg·m)；平地 C(0)=3.6。"""
    i = max(-0.30, min(0.30, grade))
    return (155.4 * i ** 5 - 30.4 * i ** 4 - 43.3 * i ** 3
            + 46.3 * i ** 2 + 19.5 * i + 3.6)


def _ensure_gap(pts: list) -> None:
    """给没有 gap（坡度等效速度）的时序补 GAP，原地写入。

    佳明明细自带 `directGradeAdjustedSpeed`（build_series 写进点里的 `gap`）；
    高驰的 frequencyList 没有这一列（coros_activity 写成 `gap=None`）。
    不补的话 `clean_steady_runs` / `moving_long_metrics` 会整条跳过——
    高驰用户的表现就是「长跑 ≥90 min 0 次」、有氧效率回归没样本、
    后程维持没有高努力长跑。有 ele/dist 时按 Minetti 坡度代价换算
    v_gap = v·C(i)/C(0)；没有高程就按平地（gap=spd），不丢这条课。
    """
    if not pts or any(num(x.get("gap")) is not None for x in pts[:60]):
        return                       # 佳明已自带 gap，不动
    pe = pd = None
    for x in pts:
        g = num(x.get("gap"))
        s = num(x.get("spd"))
        en, dn = num(x.get("ele")), num(x.get("dist"))
        if g is None and s is not None and s > 0:
            grade = 0.0
            if pe is not None and pd is not None and en is not None and dn is not None:
                dd = dn - pd
                if 4 <= dd <= 400:
                    grade = (en - pe) / dd
            x["gap"] = s * (_minetti_cost(grade) / 3.6)
        if en is not None and dn is not None:
            pe, pd = en, dn
        else:
            pe = pd = None


def load_all(db_path):
    con = sqlite3.connect(str(db_path))
    con.row_factory = sqlite3.Row
    daily = [dict(r) for r in con.execute(
        "select * from daily where date >= '2026-01-01' order by date")]
    acts = []
    for r in con.execute(
            "select a.activity_id,a.date,a.start_ts,a.name,a.type,a.duration_s,a.distance_m,"
            "a.avg_hr,a.max_hr,a.load,a.ascent,a.raw,a.source,d.payload "
            "from activities a left join activity_detail d on d.activity_id=a.activity_id "
            "where a.date >= '2026-01-01' order by a.date, a.start_ts"):
        d = dict(r)
        try:
            d["_raw"] = json.loads(d.get("raw") or "{}")
        except ValueError:
            d["_raw"] = {}
        try:
            d["_p"] = json.loads(d.get("payload") or "{}")
        except ValueError:
            d["_p"] = {}
        # 高驰列表接口没有 maxHr（只有 avgHr）→ 入库时 activities.max_hr 是 NULL；
        # 明细 summary（row_metrics）里其实有。这里补上缺的列，否则
        # robust_hrmax 永远回落到 190，心率分区 / 最佳 1 km / 后程筛选全跟着错。
        rm = (d["_p"] or {}).get("row_metrics")
        if isinstance(rm, dict):
            for k in ("avg_hr", "max_hr", "ascent", "distance_m", "duration_s",
                      "pace_s_km", "load", "calories", "aerobic_te",
                      "anaerobic_te"):
                v = rm.get(k)
                if v is not None and d.get(k) in (None, 0, ""):
                    d[k] = v
        pts = ((d["_p"] or {}).get("series") or {}).get("points") or []
        if pts:
            _ensure_gap(pts)
        acts.append(d)
    con.close()
    return daily, acts


def robust_hrmax(runs):
    vals = sorted(num(r.get("max_hr")) for r in runs
                  if num(r.get("max_hr")) and (num(r.get("duration_s")) or 0) >= 600)
    if not vals:
        # 高驰列表没有 maxHr、又还没补到明细时：退回逐点心率的最高值
        for r in runs:
            pts = ((r.get("_p") or {}).get("series") or {}).get("points") or []
            m = max((num(x.get("hr")) or 0 for x in pts), default=0)
            if m > 0:
                vals.append(float(m))
        vals.sort()
    if not vals:
        return 190.0
    idx = max(0, int(len(vals) * 0.995) - 1)
    return float(vals[idx])


def runs_in(runs, lo, hi, types=RUN_TYPES):
    return [r for r in runs if lo <= r["date"] <= hi and r["type"] in types]


# ---------------------------------------------------------------------------
# 各维度的指标提取
# ---------------------------------------------------------------------------
def full_km_laps(r):
    out = []
    for l in (r["_p"].get("laps") or []):
        d = num(l.get("dist_m")) or 0
        t = num(l.get("dur_s")) or 0
        if 950 <= d <= 1050 and t > 0 and not l.get("is_partial"):
            out.append({"idx": l.get("idx") or 0, "dist": d, "dur": t,
                        "hr_avg": num(l.get("hr_avg")), "hr_max": num(l.get("hr_max"))})
    return out


def best_contiguous_km(runs, lo, hi, km):
    """连续 km 个整公里圈（不允许中间夹休息圈）。"""
    best = None
    for r in runs_in(runs, lo, hi, ("running",)):
        ks = full_km_laps(r)
        for i in range(len(ks) - km + 1):
            w = ks[i:i + km]
            if not all(w[j + 1]["idx"] == w[j]["idx"] + 1 for j in range(km - 1)):
                continue
            dd = sum(x["dist"] for x in w)
            tt = sum(x["dur"] for x in w)
            if not (0.95 * km * 1000 <= dd <= 1.05 * km * 1000):
                continue
            if not all(160 <= x["dur"] / (x["dist"] / 1000) <= 480 for x in w):
                continue
            cand = {"t": tt, "dist": dd, "pace": tt / (dd / 1000),
                    "date": r["date"], "name": r["name"], "act_hr": r.get("avg_hr"),
                    "vdot": vdot_from_perf(dd, tt)}
            if best is None or cand["t"] < best["t"]:
                best = cand
    return best


def best_1km_lap(runs, lo, hi, hrmax):
    best = None
    for r in runs_in(runs, lo, hi, ("running",)):
        act_hr = num(r.get("avg_hr")) or 0
        for l in (r["_p"].get("laps") or []):
            d = num(l.get("dist_m")) or 0
            t = num(l.get("dur_s")) or 0
            if not (950 <= d <= 1050 and 170 <= t <= 360) or l.get("is_partial"):
                continue
            lap_hr = num(l.get("hr_avg")) or 0
            lap_max = num(l.get("hr_max")) or 0
            if not (lap_max >= 0.90 * hrmax or lap_hr >= 0.78 * hrmax or act_hr >= 0.85 * hrmax):
                continue
            cand = {"t": t, "speed": d / t, "date": r["date"], "name": r["name"]}
            if best is None or cand["t"] < best["t"]:
                best = cand
    return best


def clean_steady_runs(runs, lo, hi):
    """用于心速率拟合的稳态跑：整段连续、无楼梯/间歇、移动占比 ≥90%、配速 CV ≤10%。"""
    out = []
    for r in runs_in(runs, lo, hi, ("running",)):
        dur = num(r.get("duration_s")) or 0
        if not (1500 <= dur <= 7200):
            continue
        pts = (r["_p"].get("series") or {}).get("points") or []
        if len(pts) < 100:
            continue
        laps = r["_p"].get("laps") or []
        if any((num(l.get("ele_gain")) or 0) >= 35 and (num(l.get("dur_s")) or 0) <= 220
               for l in laps):
            continue
        arr = []
        for x in pts:
            s, g, h = num(x.get("spd")), num(x.get("gap")), num(x.get("hr"))
            if s is None or g is None or h is None:
                continue
            if s < 1.9 or g <= 0 or h < 90:
                continue
            arr.append((s, g, h))
        if len(arr) < 80 or len(arr) / len(pts) < 0.9:
            continue
        speeds = [x[0] for x in arr]
        gaps = [x[1] for x in arr]
        hrs = [x[2] for x in arr]
        med_speed, med_gap, med_hr = st.median(speeds), st.median(gaps), st.median(hrs)
        if not (2.1 <= med_speed <= 4.2) or not (122 <= med_hr <= 166):
            continue
        if st.pstdev(gaps) / med_gap > 0.10:
            continue
        out.append({"hr": med_hr, "gap": med_gap, "n": len(arr), "date": r["date"],
                    "name": r["name"]})
    return out


def ef_fit(runs, lo, hi, ref_hr):
    sel = clean_steady_runs(runs, lo, hi)
    if len(sel) < 5:
        return None
    w = [m["n"] for m in sel]
    xs = [m["hr"] for m in sel]
    ys = [m["gap"] * 3.6 for m in sel]  # km/h
    sw = sum(w)
    mx = sum(x * wi for x, wi in zip(xs, w)) / sw
    my = sum(y * wi for y, wi in zip(ys, w)) / sw
    den = sum(wi * (x - mx) ** 2 for x, wi in zip(xs, w))
    b = sum(wi * (x - mx) * (y - my) for x, y, wi in zip(xs, ys, w)) / den if den else 0
    a = my - b * mx
    kph = clamp(a + b * ref_hr, 7.0, 17.0)
    return {"kmh": kph, "pace": 3600.0 / kph, "n": len(sel), "slope": b,
            "hr_min": min(xs), "hr_max": max(xs)}


def moving_long_metrics(r, min_speed=1.4):
    pts = (r["_p"].get("series") or {}).get("points") or []
    if len(pts) < 50:
        return None
    arr = []
    for x in pts:
        g, s, h = num(x.get("gap")), num(x.get("spd")), num(x.get("hr"))
        if g is None or g <= 0 or g > 6:
            continue
        sp = s if s is not None else g
        if sp is None or sp < min_speed:
            continue
        if h is None or h < 80:
            continue
        arr.append((g, h))
    if len(arr) < 60:
        return None

    def ef(a):
        return (sum(x[0] for x in a) / len(a)) / (sum(x[1] for x in a) / len(a))

    n = len(arr)
    half = n // 2
    q = max(5, n // 4)
    e1, e2 = ef(arr[:half]), ef(arr[half:])
    ea, ez = ef(arr[:q]), ef(arr[-q:])
    dur = num(r.get("duration_s")) or 0
    ratio = n / len(pts)
    return {"n": n, "decoup": (e1 - e2) / e1 * 100.0,
            "late": ez / ea * 100.0,
            "hr1": mean([x[1] for x in arr[:half]]),
            "hr2": mean([x[1] for x in arr[half:]]),
            "ratio": ratio, "moving_min": dur / 60.0 * ratio}


def long_runs_stats(runs, lo, hi):
    rows = []
    for r in runs_in(runs, lo, hi, ("running",)):
        dur = num(r.get("duration_s")) or 0
        if dur < 5400:  # ≥90 min
            continue
        m = moving_long_metrics(r)
        if not m:
            continue
        # 严重停走/徒步式长距离（移动占比 <45% 或移动时长 <90min）不计入耐力对比
        if m["ratio"] < 0.45 or m["moving_min"] < 90:
            continue
        rows.append({"date": r["date"], "name": r["name"], "dur": dur,
                     "km": (num(r.get("distance_m")) or 0) / 1000.0,
                     "avg_hr": num(r.get("avg_hr")), **m})
    return rows


def stair_vam_sessions(runs, lo, hi):
    out = []
    for r in runs_in(runs, lo, hi, ("running", "trail_running")):
        reps = []
        for l in (r["_p"].get("laps") or []):
            g = num(l.get("ele_gain")) or 0
            t = num(l.get("dur_s")) or 0
            if g >= 30 and 45 <= t <= 220:
                reps.append({"gain": g, "dur": t, "vam": g / t * 3600.0})
        if len(reps) >= 3:
            out.append({"date": r["date"], "name": r["name"], "reps": len(reps),
                        "vam": median([x["vam"] for x in reps])})
    return sorted(out, key=lambda x: x["date"])


def interval_fade_sessions(runs, lo, hi):
    """T 课工作段（ACTIVE / 长间歇）首末组 EF 衰减。"""
    out = []
    for r in runs_in(runs, lo, hi, ("running",)):
        if "层" in (r.get("name") or ""):
            continue
        works = []
        for l in (r["_p"].get("laps") or []):
            dur = num(l.get("dur_s")) or 0
            dist = num(l.get("dist_m")) or 0
            it = str(l.get("intensity") or "").upper()
            pace_km = dur / (dist / 1000.0) if dist else 9999
            is_work = (it == "ACTIVE" and 400 <= dur <= 700 and dist >= 1800)
            is_t_work = (not it and "@T" in (r.get("name") or "")
                         and 400 <= dur <= 650 and dist >= 1800 and pace_km <= 300)
            if is_work or is_t_work:
                hr = num(l.get("hr_avg"))
                if not hr:
                    continue
                works.append({"ef": (dist / dur) / hr, "pace": pace_km, "hr": hr})
        if len(works) >= 2:
            fade = (works[-1]["ef"] / works[0]["ef"] - 1) * 100.0
            out.append({"date": r["date"], "name": r["name"], "n": len(works),
                        "fade": fade, "first_ef": works[0]["ef"], "last_ef": works[-1]["ef"],
                        "paces": [round(w["pace"]) for w in works]})
    return sorted(out, key=lambda x: x["date"])


_AUTO_SPORT_TAIL = re.compile(
    r"^(.+?)\s+(跑步机跑步|跑步机|室内跑步|越野跑|越野|路跑|跑步)$")
_PLACE_SUFFIX = ("白族自治州", "自治州", "地区", "市")


def effort_label(name: str) -> str:
    """「高努力长距离」的展示名：用活动真实名字，不把普通长距离拼成比赛名。

    佳明 / 高驰的自动活动名是「城市 + 运动类型」（如「西安市 跑步」）。
    以前展示名取首词再按距离套「全马 / 半马」，普通长距离就成了
    「上海全马」「合肥半马」——看起来像没跑过的比赛（真机反馈）。
    """
    n = str(name or "").strip()
    if not n:
        return "长距离"
    if " - " in n:                 # 佳明自定义名：「西安市 - W4 周六 41.8km@E」
        n = n.split(" - ", 1)[1].strip()
    m = _AUTO_SPORT_TAIL.match(n)
    if m:
        city = m.group(1).strip()
        for suf in _PLACE_SUFFIX:
            if city.endswith(suf) and len(city) > len(suf):
                city = city[: -len(suf)]
                break
        return (city + "长距离") if city else "长距离"
    return n


def race_fade_efforts(runs, lo, hi, hrmax, best5k_t):
    """高努力长距离（≥19km 且平均心率 ≥80% HRmax）的 5km 分段衰减 + Riegel b。"""
    out = []
    for r in runs_in(runs, lo, hi, ("running", "trail_running")):
        dist = num(r.get("distance_m")) or 0
        dur = num(r.get("duration_s")) or 0
        hr = num(r.get("avg_hr")) or 0
        if dist < 19000 or dur <= 0 or hr < 0.80 * hrmax:
            continue
        blocks = []
        cur_d = cur_t = 0.0
        for l in (r["_p"].get("laps") or []):
            d, t = num(l.get("dist_m")) or 0, num(l.get("dur_s")) or 0
            if not (800 <= d <= 1050 and t > 0):
                continue
            cur_d += d
            cur_t += t
            if cur_d >= 5000:
                blocks.append((cur_d, cur_t))
                cur_d = cur_t = 0.0
        if len(blocks) < 2:
            continue
        p_first = blocks[0][1] / (blocks[0][0] / 1000.0)
        p_last = blocks[-1][1] / (blocks[-1][0] / 1000.0)
        ratio = p_first / p_last  # 末段速度 / 首段速度
        b = None
        if best5k_t and dist > 5000:
            b = math.log(dur / best5k_t) / math.log(dist / 5000.0)
        out.append({"date": r["date"], "name": r["name"], "km": dist / 1000.0,
                    "dur": dur, "avg_hr": hr, "fade": ratio, "b": b,
                    "block_paces": [round(x[1] / (x[0] / 1000.0)) for x in blocks]})
    return sorted(out, key=lambda x: x["date"])


def recovery_metrics(daily, acts, today, lo90, lo120):
    def iso(x):
        return x.isoformat() if isinstance(x, dt.date) else str(x)

    def dvals(key, lo):
        lo_s = iso(lo)
        return [num(r.get(key)) for r in daily if r["date"] >= lo_s and num(r.get(key)) is not None]

    d28 = iso(today - dt.timedelta(days=27))
    hrv28 = mean(dvals("hrv_night", d28))
    hrv120 = mean(dvals("hrv_night", lo120))
    rhr28 = mean(dvals("resting_hr", d28))
    rhr120 = mean(dvals("resting_hr", lo120))
    sleep28_t = sum(dvals("sleep_total_min", d28) or [])
    sleep28_n = sum(dvals("sleep_need_min", d28) or [])
    sleep_ratio = sleep28_t / sleep28_n * 100.0 if sleep28_n else None
    d90 = [r for r in daily if r["date"] >= lo90]
    statuses = [r.get("hrv_status") for r in d90 if r.get("hrv_status")]
    balanced_share = (sum(1 for s in statuses if str(s).upper() == "BALANCED") / len(statuses) * 100.0
                      if statuses else None)

    # 高强度日次日 HRV 变化：按日总 load 的前 25% 定义高强度日
    byday = {r["date"]: r for r in daily}
    load_by_day = {}
    for a in acts:
        if a["date"] >= lo90 and num(a.get("load")):
            load_by_day[a["date"]] = load_by_day.get(a["date"], 0.0) + num(a["load"])
    vals = sorted(load_by_day.values())
    thr = vals[int(len(vals) * 0.75)] if vals else 0
    drops = []
    for d, ld in load_by_day.items():
        if ld < thr:
            continue
        d0 = dt.date.fromisoformat(d)
        d1 = (d0 + dt.timedelta(days=1)).isoformat()
        h0 = num((byday.get(d) or {}).get("hrv_night"))
        h1 = num((byday.get(d1) or {}).get("hrv_night"))
        if h0 and h1:
            drops.append((h1 / h0 - 1) * 100.0)
    hard_drop = median(drops) if drops else None
    hard_share = (sum(1 for x in drops if x < -10) / len(drops) * 100.0) if drops else None
    return {
        "hrv28": hrv28, "hrv120": hrv120,
        "hrv_delta": (hrv28 / hrv120 - 1) * 100.0 if hrv28 and hrv120 else None,
        "rhr28": rhr28, "rhr120": rhr120,
        "rhr_delta": (rhr28 - rhr120) if rhr28 and rhr120 else None,
        "sleep_ratio": sleep_ratio,
        "balanced_share": balanced_share, "status_n": len(statuses),
        "hard_drop": hard_drop, "hard_share": hard_share, "hard_n": len(drops),
    }


# ---------------------------------------------------------------------------
# 状态层（直接复用现有 metrics.derive 的口径，避免第二套 readiness）
# ---------------------------------------------------------------------------
def state_layer(today_iso, db_path=None):
    try:
        from .store import Store
        from .metrics import derive
        store = Store(str(db_path if db_path is not None else default_db()))
        res = derive(store, today_iso)
        rd = res.get("readiness") or {}
        ld = res.get("load") or {}
        today = res.get("today") or {}
        return {
            "readiness": rd.get("score"), "readiness_level": rd.get("level"),
            "parts": rd.get("parts") or [],
            "ctl": ld.get("ctl"), "atl": ld.get("atl"), "tsb": ld.get("tsb"),
            "acwr": ld.get("acwr"), "acwr_state": ld.get("acwr_state"),
            "sleep_min": num(today.get("sleep_total_min")),
            "sleep_need_min": num(today.get("sleep_need_min")),
            "hrv": num(today.get("hrv_night")), "rhr": num(today.get("resting_hr")),
            "hrv_status": today.get("hrv_status"),
        }
    except Exception as e:  # noqa: BLE001
        return {"error": f"{type(e).__name__}: {e}"}


# ---------------------------------------------------------------------------
# 组装评估
# ---------------------------------------------------------------------------
def level_of(score):
    if score is None:
        return "数据不足", "na"
    if score >= 85:
        return "L5 突出", "l5"
    if score >= 75:
        return "L4 强", "l4"
    if score >= 60:
        return "L3 良好", "l3"
    if score >= 45:
        return "L2 发展中", "l2"
    return "L1 待补强", "l1"


def _day_of(daily, acts) -> str:
    """评估基准日 = daily 表最新一天（与首页 `home_model` 的 `day` 同口径）。

    以前取「最近一次跑步日」：当天只做力量/步行，或只同步了睡眠/HRV 时，
    能力画像的状态会停在更早的跑步日，和首页「今日状态」对不上。
    daily 为空时退回最近活动日 / 今天。
    """
    dmax = max((str(d.get("date") or "")[:10] for d in daily
                if d.get("date")), default="")
    if dmax:
        return dmax
    amax = max((str(a.get("date") or "")[:10] for a in acts
                if a.get("date")), default="")
    return amax or dt.date.today().isoformat()


def latest_day(db_path=None) -> str:
    """quick 版基准日（只查库，不 load_all）：给 cached() 拼 key 用。"""
    db = Path(db_path or default_db())
    try:
        con = sqlite3.connect(str(db))
        try:
            d = con.execute("select max(date) from daily").fetchone()
            if d and d[0]:
                return str(d[0])[:10]
            a = con.execute("select max(date) from activities").fetchone()
            if a and a[0]:
                return str(a[0])[:10]
        finally:
            con.close()
    except sqlite3.Error:
        pass
    return dt.date.today().isoformat()


def build(db_path=None, today=None, data=None):
    """`data=(daily, acts)` 允许调用方复用一次 load_all 的结果连续算多期快照
    （周报/月报的能力趋势）；不传 today 时基准日 = daily 最新一天（同首页）。"""
    if db_path is None:
        db_path = default_db()
    daily, acts = data if data is not None else load_all(db_path)
    runs = [a for a in acts if a["type"] in ("running", "trail_running", "track_running")]
    if today is None:
        today = _day_of(daily, acts)
    today_d = dt.date.fromisoformat(today)
    cur_lo = (today_d - dt.timedelta(days=89)).isoformat()
    prev_hi = (today_d - dt.timedelta(days=90)).isoformat()
    prev_lo = (today_d - dt.timedelta(days=179)).isoformat()
    base_lo = (today_d - dt.timedelta(days=119)).isoformat()
    race_lo = (today_d - dt.timedelta(days=269)).isoformat()

    hrmax = robust_hrmax(runs)
    rhr = median([num(r.get("resting_hr")) for r in daily if r["date"] >= base_lo and num(r.get("resting_hr"))])
    if not rhr:
        rhr = 50.0
    ref_hr = rhr + 0.65 * (hrmax - rhr)

    # ---------------- 有氧引擎 ----------------
    b5_cur = best_contiguous_km(runs, cur_lo, today, 5) or best_contiguous_km(runs, base_lo, today, 5)
    b5_prev = best_contiguous_km(runs, prev_lo, prev_hi, 5)
    vdot_cur = b5_cur["vdot"] if b5_cur else None
    vdot_prev = b5_prev["vdot"] if b5_prev else None
    garmin_vo2 = None
    for r in reversed([x for x in runs if x["date"] <= today]):
        v = num(r["_raw"].get("vO2MaxValue"))
        if v:
            garmin_vo2 = v
            break
    ef_cur = ef_fit(runs, cur_lo, today, ref_hr)
    ef_prev = ef_fit(runs, prev_lo, prev_hi, ref_hr)
    sc_vdot = anchor(vdot_cur, ANCHORS["vdot"]) if vdot_cur else None
    sc_ef = anchor(ef_cur["kmh"], ANCHORS["ef_kph"]) if ef_cur else None
    if sc_vdot is not None and sc_ef is not None:
        sc_aer = 0.6 * sc_vdot + 0.4 * sc_ef
    else:
        sc_aer = sc_vdot or sc_ef
    prev_aer = None
    if vdot_prev and ef_prev:
        prev_aer = 0.6 * anchor(vdot_prev, ANCHORS["vdot"]) + 0.4 * anchor(ef_prev["kmh"], ANCHORS["ef_kph"])
    aer_dir = "up" if (prev_aer is not None and sc_aer - prev_aer >= 2) else (
        "down" if (prev_aer is not None and prev_aer - sc_aer >= 2) else "flat")

    # ---------------- 速度储备 ----------------
    km1_cur = best_1km_lap(runs, cur_lo, today, hrmax) or best_1km_lap(runs, base_lo, today, hrmax)
    km1_prev = best_1km_lap(runs, prev_lo, prev_hi, hrmax)
    # CS 代理：近 90 天 T 课工作段（≥400s、≥1.8km 的 ACTIVE 圈）的总距离/总时间
    t_dist = t_time = 0.0
    t_dates = []
    for r in runs_in(runs, cur_lo, today, ("running",)):
        if "@T" not in (r.get("name") or ""):
            continue
        used = False
        for l in (r["_p"].get("laps") or []):
            dur, dist = num(l.get("dur_s")) or 0, num(l.get("dist_m")) or 0
            it = str(l.get("intensity") or "").upper()
            pace_km = dur / (dist / 1000.0) if dist else 9999
            is_work = (it == "ACTIVE" and 400 <= dur <= 700 and dist >= 1800)
            is_t_work = (not it and "@T" in (r.get("name") or "")
                         and 550 <= dur <= 650 and dist >= 1800 and pace_km <= 300)
            if is_work or is_t_work:
                t_dist += dist
                t_time += dur
                used = True
        if used:
            t_dates.append(r["date"])
    cs = (t_dist / t_time) if t_time > 0 else None
    vvo2 = v_vo2max_from_vdot(vdot_cur) if vdot_cur else None
    cs_frac = (cs / vvo2 * 100.0) if cs and vvo2 else None
    dprime = ((1000.0 / km1_cur["t"] - cs) * km1_cur["t"]) if (km1_cur and cs and 1000.0 / km1_cur["t"] > cs) else None
    sc_1k = anchor(km1_cur["speed"] * 3.6 if km1_cur else None, ANCHORS["km1_kph"])
    sc_dp = anchor(dprime, ANCHORS["dprime"]) if dprime else None
    sc_csf = anchor(cs_frac, ANCHORS["cs_frac"]) if cs_frac else None
    parts_speed = [(sc_1k, .40), (sc_dp, .35), (sc_csf, .25)]
    parts_speed = [(v, w) for v, w in parts_speed if v is not None]
    sc_spd = sum(v * w for v, w in parts_speed) / sum(w for _, w in parts_speed) if parts_speed else None
    spd_dir = "flat"
    if km1_prev and km1_cur and (km1_cur["t"] - km1_prev["t"]) / km1_prev["t"] > 0.02:
        spd_dir = "down"
    elif km1_prev and km1_cur and (km1_prev["t"] - km1_cur["t"]) / km1_prev["t"] > 0.02:
        spd_dir = "up"

    # ---------------- 爬坡能力 ----------------
    stair = stair_vam_sessions(runs, cur_lo, today)
    stair_vams = [s["vam"] for s in stair]
    if len(stair_vams) >= 3:
        vam_use = median(stair_vams[-3:])
        vam_early = median(stair_vams[:max(1, len(stair_vams) - 3)])
    elif stair_vams:
        vam_use = median(stair_vams)
        vam_early = None
    else:
        vam_use = vam_early = None
    sc_clm = anchor(vam_use, ANCHORS["vam"]) if vam_use else None
    clm_dir = "up" if (vam_early and vam_use and (vam_use / vam_early - 1) > 0.08) else (
        "down" if (vam_early and vam_use and (1 - vam_use / vam_early) > 0.08) else "flat")

    # ---------------- 耐力底盘 ----------------
    lng_cur = long_runs_stats(runs, cur_lo, today)
    lng_prev = long_runs_stats(runs, prev_lo, prev_hi)
    dec_cur = median([x["decoup"] for x in lng_cur]) if lng_cur else None
    dec_prev = median([x["decoup"] for x in lng_prev]) if lng_prev else None
    dur_cur = max((x["moving_min"] * 60.0 for x in lng_cur), default=None)
    dur_prev = max((x["moving_min"] * 60.0 for x in lng_prev), default=None)
    if dur_cur is None:
        all_long_cur = [num(r.get("duration_s")) or 0 for r in runs_in(runs, cur_lo, today, ("running",))
                        if (num(r.get("duration_s")) or 0) >= 4200]
        dur_cur = max(all_long_cur) if all_long_cur else None
    sc_dec = anchor(dec_cur, ANCHORS["decoup"]) if dec_cur is not None else None
    sc_dur = anchor(dur_cur / 60.0, ANCHORS["long_min"]) if dur_cur else None
    if sc_dec is not None and sc_dur is not None:
        sc_end = 0.55 * sc_dec + 0.45 * sc_dur
    else:
        sc_end = sc_dec or sc_dur
    prev_end = None
    if dec_prev is not None and dur_prev:
        prev_end = 0.55 * anchor(dec_prev, ANCHORS["decoup"]) + 0.45 * anchor(dur_prev / 60.0, ANCHORS["long_min"])
    end_dir = "up" if (prev_end is not None and sc_end - prev_end >= 2) else (
        "down" if (prev_end is not None and prev_end - sc_end >= 2) else "flat")

    # ---------------- 后程维持 ----------------
    interval_sessions = interval_fade_sessions(runs, cur_lo, today)
    int_fade = median([x["fade"] for x in interval_sessions]) if interval_sessions else None
    # 比赛/高努力长距离：270 天窗口（稀缺证据跨赛季回看）；长距离（≥30km）权重更高
    races = race_fade_efforts(runs, race_lo, today, hrmax, b5_cur["t"] if b5_cur else None)
    long_races = [x for x in races if x["km"] >= 30]
    half_races = [x for x in races if 19 <= x["km"] < 30]
    late_fade = median([x["fade"] for x in long_races]) if long_races else None
    late_b = median([x["b"] for x in long_races if x.get("b")]) if long_races else None
    half_fade = median([x["fade"] for x in half_races]) if half_races else None
    all_fade = median([x["fade"] for x in races]) if races else None
    all_b = median([x["b"] for x in races if x.get("b")]) if races else None
    sc_rf = anchor(late_fade if late_fade is not None else all_fade, ANCHORS["race_fade"])
    sc_rb = anchor(late_b if late_b is not None else all_b, ANCHORS["riegel"])
    sc_hf = anchor(half_fade, ANCHORS["race_fade"]) if half_fade is not None else None
    sc_if = anchor(int_fade, ANCHORS["int_fade"]) if int_fade is not None else None
    if late_fade is not None:
        late_parts = [("longfade", sc_rf, .40), ("riegel", sc_rb, .30),
                      ("halffade", sc_hf, .15), ("intfade", sc_if, .15)]
    else:
        late_parts = [("racefade", sc_rf, .50), ("riegel", sc_rb, .30),
                      ("intfade", sc_if, .20)]
    late_parts = [(k, v, w) for k, v, w in late_parts if v is not None]
    sc_late = (sum(v * w for _, v, w in late_parts) / sum(w for _, _, w in late_parts)
               if late_parts else None)
    late_dir = "down" if (late_fade is not None and late_fade < 0.85) else "flat"

    # ---------------- 恢复韧性 ----------------
    rec = recovery_metrics(daily, acts, today_d, cur_lo, base_lo)
    sc_bal = anchor(rec["balanced_share"], ANCHORS["balanced"]) if rec["balanced_share"] is not None else None
    sc_hrv = anchor(rec["hrv_delta"], ANCHORS["hrv_delta"]) if rec["hrv_delta"] is not None else None
    sc_rhr = anchor(rec["rhr_delta"], ANCHORS["rhr_delta"]) if rec["rhr_delta"] is not None else None
    sc_slp = anchor(rec["sleep_ratio"], ANCHORS["sleep_need"]) if rec["sleep_ratio"] is not None else None
    sc_hdr = anchor(rec["hard_drop"], ANCHORS["hard_drop"]) if rec["hard_drop"] is not None else None
    parts_rec = [(sc_bal, .25), (sc_hrv, .20), (sc_rhr, .15), (sc_slp, .20), (sc_hdr, .20)]
    parts_rec = [(v, w) for v, w in parts_rec if v is not None]
    sc_rec = sum(v * w for v, w in parts_rec) / sum(w for _, w in parts_rec) if parts_rec else None
    rec_dir = "up" if ((rec["sleep_ratio"] is not None and rec["sleep_ratio"] >= 82)
                       and (rec["hrv_delta"] is not None and rec["hrv_delta"] > 0.5)) else "flat"

    scores = {"aerobic": sc_aer, "speed": sc_spd, "climb": sc_clm,
              "endurance": sc_end, "late": sc_late, "recovery": sc_rec}

    def overall(w):
        have = {k: v for k, v in scores.items() if v is not None}
        ws = sum(w[k] for k in have)
        return sum(have[k] * w[k] for k in have) / ws if ws else None

    ov_road = overall(ROAD_W)
    ov_trail = overall(TRAIL_W)
    directions = {"aerobic": aer_dir, "speed": spd_dir, "climb": clm_dir,
                  "endurance": end_dir, "late": late_dir, "recovery": rec_dir}

    # ---------------- 状态 / 负荷 ----------------
    state = state_layer(today, db_path)

    # 三区间强度分布（近 28 天，按 HRmax 的 80% / 88% 近似 Seiler 三区；移动中）
    z_lo = (today_d - dt.timedelta(days=27)).isoformat()
    z = [0.0, 0.0, 0.0]
    prev_t = None
    for r in runs_in(runs, z_lo, today, ("running", "trail_running", "track_running")):
        pts = (r["_p"].get("series") or {}).get("points") or []
        arr = []
        for x in pts:
            h, s = num(x.get("hr")), num(x.get("spd"))
            if h and h >= 80 and s is not None and s >= 1.0:
                arr.append((num(x.get("t")), h))
        for i, (t, h) in enumerate(arr):
            dt_s = (arr[i + 1][0] - t) if i + 1 < len(arr) else (t - arr[i - 1][0] if i > 0 else 1)
            dt_s = max(1.0, min(float(dt_s), 60.0))
            p = h / hrmax
            k = 0 if p <= 0.80 else (1 if p <= 0.88 else 2)
            z[k] += dt_s
    z_tot = sum(z) or 1.0
    zones = [round(x / z_tot * 100.0, 1) for x in z]

    # 近 8 个 7 天窗口跑量
    weeks = []
    for i in range(7, -1, -1):
        end = today_d - dt.timedelta(days=7 * i)
        start = end - dt.timedelta(days=6)
        rs = runs_in(runs, start.isoformat(), end.isoformat(), ("running", "trail_running", "track_running"))
        km = sum((num(r.get("distance_m")) or 0) for r in rs) / 1000.0
        weeks.append({"label": start.strftime("%m/%d"), "km": round(km, 1),
                      "runs": len(rs), "end": end.isoformat()})

    strength_28 = [a for a in acts if a["type"] == "strength_training"
                   and a["date"] >= z_lo and a["date"] <= today]
    long_75_90 = [x for x in lng_cur]  # ≥90min
    total_km_90 = sum((num(r.get("distance_m")) or 0) for r in runs_in(runs, cur_lo, today, RUN_TYPES)) / 1000.0
    total_h_90 = sum((num(r.get("duration_s")) or 0) for r in runs_in(runs, cur_lo, today, RUN_TYPES)) / 3600.0

    # 数据审计发现
    bad_splits = 0
    for r in runs_in(runs, "2026-01-01", today, ("running",)):
        v = num(r["_raw"].get("fastestSplit_1000"))
        if v is not None and v < 150:
            bad_splits += 1
    audit = {
        "bad_splits": bad_splits,
        "watch_vs_vdot": (garmin_vo2 - vdot_cur) if (garmin_vo2 and vdot_cur) else None,
        "garmin_vo2": garmin_vo2,
    }

    # ---------------- 文案与卡片 ----------------
    def sc(v):
        return None if v is None else int(round(v))

    def level_pack(v):
        lbl, cls = level_of(v)
        return {"score": sc(v), "label": lbl, "cls": cls, "trend": None}

    axes = {}

    # 有氧
    axes["aerobic"] = {
        **AXIS_META["aerobic"], **level_pack(sc_aer), "trend": directions["aerobic"],
        "score_exact": sc_aer,
        "one": (f"5 km 最佳 {fmt_time(b5_cur['t'])}（实测 VDOT {vdot_cur:.1f}）；"
                f"在 {ref_hr:.0f} bpm（65% 心率储备）下等效配速 {fmt_pace(ef_cur['pace'])}/km。"
                + (f"手表 VO2max 约 {garmin_vo2:.0f}，比实测表现乐观 {garmin_vo2 - vdot_cur:.1f} 分，仅拿来做一个趋势参照。"
                   if garmin_vo2 and vdot_cur else ""))
        if b5_cur and ef_cur and vdot_cur else "证据不足：需要一次连续 5 km 或 10 km 的尽力跑。",
        "metrics": [
            ["实测 VDOT", f"{vdot_cur:.1f}" if vdot_cur else "—",
             f"5 km {fmt_time(b5_cur['t'])}" if b5_cur else "—"],
            [f"速度 @ {ref_hr:.0f} bpm", f"{ef_cur['kmh']:.1f} km/h" if ef_cur else "—",
             f"{fmt_pace(ef_cur['pace'])}/km" if ef_cur else "—"],
            ["手表 VO2max", f"{garmin_vo2:.0f}" if garmin_vo2 else "—",
             f"高 {garmin_vo2 - vdot_cur:.1f}" if (garmin_vo2 and vdot_cur) else "—"],
        ],
        "trend_text": (f"↑ 5 km {fmt_time(b5_prev['t'])} → {fmt_time(b5_cur['t'])}（VDOT {vdot_prev:.1f}→{vdot_cur:.1f}）"
                       if b5_prev and b5_cur and b5_cur["t"] < b5_prev["t"] - 15
                       else "→ 有氧效率与上季持平"),
        "evidence": f"高 · {ef_cur['n'] if ef_cur else 0} 次稳态跑回归 + 5 km 连续实测 + 长跑 {len(lng_cur)} 次",
        "confidence": "高",
        "basis": "VDOT = VO₂(v) ÷ f(t)（Daniels & Gilbert 1979）；EF = 坡度等效速度 ÷ 心率（Friel）",
        "next": "保持 80% 低强度；每 10–14 天加一次 4–5×3–4 min VO₂max 刺激（HR 90–95% HRmax），用 5 km 测试或同心率配速复评。",
        "next_tag": "保持",
    }

    # 速度
    axes["speed"] = {
        **AXIS_META["speed"], **level_pack(sc_spd), "trend": directions["speed"],
        "score_exact": sc_spd,
        "one": (f"1 km 最佳 {fmt_pace(km1_cur['t'])}（{km1_cur['speed'] * 3.6:.1f} km/h）；"
                f"阈值速度约 {fmt_pace(3600.0 / (cs * 3.6)) if cs else '—'}/km；"
                f"无氧距离储备 D′ ≈ {dprime:.0f} m。"
                if km1_cur and cs and dprime else "证据不足：需要 1 km 级别的快速跑或 T/I 间歇课。"),
        "metrics": [
            ["最佳 1 km", fmt_pace(km1_cur["t"]) if km1_cur else "—",
             f"{km1_cur['speed'] * 3.6:.1f} km/h" if km1_cur else "—"],
            ["无氧储备 D′", f"{dprime:.0f} m" if dprime else "—",
             f"CS {fmt_pace(3600.0 / (cs * 3.6))}/km" if cs else "—"],
            ["CS / vVO₂max", f"{cs_frac:.0f}%" if cs_frac else "—",
             f"vVO₂max {vvo2 * 3.6:.1f} km/h" if vvo2 else "—"],
        ],
        "trend_text": "→ 最高速度持平；5 km 提升主要来自有氧上限，不是短冲",
        "evidence": f"中 · 最佳 1 km 圈 + {len(t_dates)} 次 T 课（{', '.join(d[5:] for d in t_dates[-3:])}）；没有专门 1 km 全力测试",
        "confidence": "中",
        "basis": "D = CS·t + D′（Monod & Scherrer 1965；Jones 2010）；vVO₂max 由 Daniels 速度方程反解；CS/vVO₂max 为可持续比例（Joyner 模型）",
        "next": "不必追短冲；每 2 周 1 次 4–6×3 min @ vVO₂max（3:30–3:40/km）保持高速端，同时避免在重要比赛前 7 天做全速 1 km / 5 km 测试。",
        "next_tag": "保持",
    }

    # 爬升
    axes["climb"] = {
        **AXIS_META["climb"], **level_pack(sc_clm), "trend": directions["climb"],
        "score_exact": sc_clm,
        "one": (f"12 层爬楼：近 3 次每趟垂直速度中位 {vam_use:.0f} m/h（约 {vam_use / 60:.1f} m/min）；"
                f"较 11 月初提升约 {(vam_use / vam_early - 1) * 100:.0f}%。样本仅同一楼梯，不能外推到长坡。"
                if vam_use and vam_early else "证据不足：需要爬楼或坡度重复课。"),
        "metrics": [
            ["爬楼 VAM", f"{vam_use:.0f} m/h" if vam_use else "—", f"{len(stair)} 次 / {sum(s['reps'] for s in stair)} 趟"],
            ["每趟爬升", "42–48 m" if stair else "—", "12 层 · 2–6 趟/课"],
            ["趋势", f"+{(vam_use / vam_early - 1) * 100:.0f}%" if (vam_use and vam_early) else "—", "近 3 周"],
        ],
        "trend_text": (f"↑ VAM {vam_early:.0f} → {vam_use:.0f} m/h（近 3 周 +{(vam_use / vam_early - 1) * 100:.0f}%）"
                       if (vam_use and vam_early) else "→ 样本不足"),
        "evidence": f"中 · {len(stair)} 次爬楼课、{sum(s['reps'] for s in stair)} 个上行趟；无长坡/越野专项测试",
        "confidence": "中",
        "basis": "VAM = 爬升(m) ÷ 用时(h)；坡度能量代价 C(i) 取 Minetti (2002)，GAP = 实际配速 ÷ (C(i)/3.6)",
        "next": "维持每周 1 次爬楼；加 8×60 s、5–6% 坡的坡道重复（走/慢跑下坡恢复）与提踵/股四离心力量；越野目标再加 1500 m+ 爬升长距离。",
        "next_tag": "维持",
    }

    # 耐力
    long_list = sorted(lng_cur, key=lambda x: -x["moving_min"])
    longest = long_list[0] if long_list else None
    n_long2h = sum(1 for x in lng_cur if x["moving_min"] >= 120)
    axes["endurance"] = {
        **AXIS_META["endurance"], **level_pack(sc_end), "trend": directions["endurance"],
        "score_exact": sc_end,
        "one": (f"近 90 天最长一次移动 {longest['moving_min']:.0f} min（{longest['km']:.1f} km，含停表总用时 {longest['dur'] / 60:.0f} min）；"
                f"{len(lng_cur)} 次 ≥90 min 移动长跑的中位有氧漂移 {dec_cur:.1f}%"
                f"（5% 内稳、>10% 明显退化）。长距离容量强，但效率保持只算中等：你跑得下来，却不一定跑得省。"
                if longest and dec_cur is not None else "证据不足：需要 90 min 以上连续长跑。"),
        "metrics": [
            ["最长移动时长", f"{longest['moving_min']:.0f} min" if longest else "—",
             f"{longest['km']:.1f} km" if longest else "—"],
            ["有氧漂移", f"{dec_cur:.1f}%" if dec_cur is not None else "—", "≥90 min 中位"],
            ["≥90 min 长跑", f"{len(lng_cur)} 次", f"其中 ≥2h {n_long2h} 次"],
        ],
        "trend_text": (f"↑ 最长移动 {dur_prev / 60:.0f} → {dur_cur / 60:.0f} min；漂移 {dec_prev:.1f}% → {dec_cur:.1f}%"
                       if (end_dir == "up" and dur_prev and dur_cur and dec_prev is not None and dec_cur is not None)
                       else (f"↓ 漂移 {dec_prev:.1f}% → {dec_cur:.1f}%（更长，但效率保持变差）"
                             if (end_dir == "down" and dec_prev is not None and dec_cur is not None)
                             else (f"→ 漂移 {dec_prev:.1f}% → {dec_cur:.1f}%" if dec_prev is not None and dec_cur is not None else "→ 持平"))),
        "evidence": f"高 · 近 90 天 {len(lng_cur)} 次 ≥90 min 连续跑（{n_long2h} 次 ≥2 h）+ 连续心率/坡度速度",
        "confidence": "高",
        "basis": "有氧解耦 = (EF₁−EF₂)/EF₁；EF = GAP 等效速度 ÷ 心率（Friel；Coyle & González-Alonso 2001 心血管漂移）；GAP 取 Minetti (2002) 坡度代价",
        "next": "每 2–3 周一次 120–150 min 移动长跑；至少一半在末段加 20–30 min 马拉松配速（先练效率，再加时长）；热天只看 GAP 与漂移，不追配速。",
        "next_tag": "保持",
    }

    # 后程维持
    race_sorted = sorted(races, key=lambda x: x["date"])
    long_times = "、".join(sorted({fmt_time(x["dur"]) for x in long_races}))
    half_times = "、".join(sorted({fmt_time(x["dur"]) for x in half_races}))
    if late_fade is not None and late_b is not None:
        late_one = (f"5 km {fmt_time(b5_cur['t'])}；全马 {long_times}：Riegel 疲劳指数 b≈{late_b:.2f}"
                    f"（理想 1.06，越大越不耐久）；{len(long_races)} 场全马后半程只剩前段约 {late_fade * 100:.0f}% 的速度。"
                    + (f" 半马 {half_times} 后段却稳（{half_fade:.2f}×）——" if half_fade is not None else " ")
                    + "短板不是有氧天花板，而是长距离高配速下的抗疲劳与配速控制。")
    else:
        late_one = "证据不足：需要一场 ≥半马的高努力比赛或长距离测试。"
    leaf_metrics = [
        ["全马后/前段速度", f"{late_fade:.2f}×" if late_fade is not None else "—",
         f"{len(long_races)} 场全马中位"],
        ["半马后/前段", f"{half_fade:.2f}×" if half_fade is not None else "—",
         f"{len(half_races)} 场半马中位"],
        ["Riegel 疲劳指数", f"{late_b:.3f}" if late_b is not None else "—", "理想 1.06 · 全马"],
        ["T 课末段衰减", f"{int_fade:+.1f}%" if int_fade is not None else "—",
         f"{len(interval_sessions)} 次"],
    ]
    axes["late"] = {
        **AXIS_META["late"], **level_pack(sc_late), "trend": directions["late"],
        "score_exact": sc_late,
        "one": late_one,
        "metrics": leaf_metrics,
        "trend_text": (f"↓ 全马后段/前段 {min(x['fade'] for x in long_races):.2f}–{max(x['fade'] for x in long_races):.2f}×；半马 1.00–1.07×（稳）"
                       if long_races and half_races and late_fade is not None and late_fade < 0.85 else "→ 长距离后程掉速，未见改善"),
        "evidence": f"中 · 高努力长距离 {len(races)} 场（全马 {len(long_races)} / 半马 {len(half_races)}）+ {len(interval_sessions)} 次 T 课；比赛未标 RPE，天气/补给/赛道未标准化",
        "confidence": "中",
        "basis": "Riegel T₂ = T₁·(D₂/D₁)^b（Riegel 1981；Vickers & Vertosick 2016：大众 b≈1.07–1.09）；生理韧性/耐久（Jones 2024；Nuuttila 2025；Zanini 2025）",
        "next": "主攻 8 周：① 每周 1 次疲劳下配速（90 min 轻松 + 末段 20–30 min @MP，或 3×8 min @MP）；② 每 2 周 150–180 min 长跑；③ 力量 2 次/周（重蹲/硬拉/提踵 + 增强式跳）；④ 前 10 km 比目标慢 3–5 s/km；赛前 7 天不跑全速 5 km / 1 km。",
        "next_tag": "主攻",
    }

    # 恢复
    axes["recovery"] = {
        **AXIS_META["recovery"], **level_pack(sc_rec), "trend": directions["recovery"],
        "score_exact": sc_rec,
        "one": (f"HRV 28 天均值 {rec['hrv28']:.1f} ms（120 天基线 {rec['hrv120']:.1f}）；"
                f"近 90 天 {rec['balanced_share']:.0f}% 的夜晚 HRV 平衡；静息心率 {rec['rhr28']:.1f} bpm（基线 {rec['rhr120']:.1f}）。"
                f"睡眠只满足需求的 {rec['sleep_ratio']:.0f}%；高强度日次日 HRV 有 {rec['hard_share']:.0f}% 概率掉 >10% —— 恢复底盘中上，睡眠是瓶颈。"
                if (rec["hrv28"] and rec["hrv120"] and rec["balanced_share"] is not None
                    and rec["rhr28"] and rec["rhr120"] and rec["sleep_ratio"] is not None
                    and rec["hard_share"] is not None)
                else "证据不足：需要连续 HRV/睡眠/静息心率。"),
        "metrics": [
            ["HRV 28 天", f"{rec['hrv28']:.1f}" if rec["hrv28"] else "—",
             f"基线 {rec['hrv120']:.1f}" if rec["hrv120"] else "—"],
            ["睡眠满足率", f"{rec['sleep_ratio']:.0f}%" if rec["sleep_ratio"] is not None else "—", "近 28 天"],
            ["高强日后 HRV", f"{rec['hard_drop']:+.1f}%" if rec["hard_drop"] is not None else "—",
             f"掉>10% 占 {rec['hard_share']:.0f}%" if rec["hard_share"] is not None else "—"],
        ],
        "trend_text": (f"↑ HRV 基线 {rec['hrv_delta']:+.1f}%、睡眠满足率 {rec['sleep_ratio']:.0f}%；近 28 天 {rec['balanced_share']:.0f}% 平衡"
                       if (rec["hrv_delta"] is not None and rec["sleep_ratio"] is not None
                           and rec["balanced_share"] is not None) else "→ 基线稳定"),
        "evidence": f"高 · 近 90 天 {rec['status_n']} 个 HRV 夜晚 + {rec['hard_n']} 个高负荷日配对；无主观 RPE/疼痛",
        "confidence": "高",
        "basis": "HRV 用 7 天均值/个人基线（Plews 2013；Buchheit 2014）；静息心率同口径基线；高强度日恢复参照 Daanen 2012",
        "next": "睡眠拉到需求的 ≥90%（约 7.5–8 h）；高强度课后 24–48 h 只做轻松跑；每周 2 次力量 + 1 个完全休/低压力日；每日只看 7 天均值，不追单晚 HRV。",
        "next_tag": "恢复",
    }

    # 综合与摘要
    ov = sc(ov_road)
    ov_level, ov_cls = level_of(ov_road)
    _scored = sorted([(v, k) for k, v in scores.items() if v is not None])
    weak = _scored[0] if _scored else (None, "late")
    strong = sorted([(v, k) for k, v in scores.items() if v is not None], reverse=True)[:2] \
        or [(None, "aerobic")]
    if len(strong) < 2:                 # 只算出一个维度时不炸 headline：第二项复用第一项
        strong = strong + [strong[0]]
    _desc = sorted([(v, k) for k, v in scores.items() if v is not None], reverse=True)
    _rest = [x for x in _desc if x[1] != weak[1]]     # 去掉最弱项后的强项顺序
    if len(_rest) >= 2:
        headline = headline_text(_rest[:2], weak)
    elif len(_rest) == 1:
        headline = (f"{AXIS_META[_rest[0][1]]['short']} {_sv(_rest[0][0])} 领先，"
                    f"{AXIS_META[weak[1]]['short']} {_sv(weak[0])} 落后："
                    + _weak_tail(weak[1], _rest[0][0], weak[0]))
    else:
        headline = (f"目前只有{AXIS_META[weak[1]]['short']} {_sv(weak[0])} 有足够证据；"
                    "再攒几次跑步，其他维度才评得出来。")
    if weak[1] == "late" and long_races and half_races and late_fade is not None and b5_cur:
        summary = (f"{AXIS_META[strong[0][1]]['short']}（{sc(strong[0][0])}）和 {AXIS_META[strong[1][1]]['short']}（{sc(strong[1][0])}）是强项；"
                   f"后程维持只有 {sc(weak[0])} 分，是当前最值得投入的短板——"
                   f"5 km {fmt_time(b5_cur['t'])}、半马 {half_times} 后段都稳，但全马 {long_times} 后半程只剩前段约 {late_fade * 100:.0f}% 的速度。")
    else:
        _gap = ((float(strong[0][0]) - float(weak[0]))
                if (strong[0][0] is not None and weak[0] is not None) else None)
        summary = (f"综合 {ov} 分（{ov_level}）；当前最弱项是{AXIS_META[weak[1]]['short']}（{sc(weak[0])}）"
                   + (f"，比最强的{AXIS_META[strong[0][1]]['short']}（{sc(strong[0][0])}）低 {_gap:.0f} 分。"
                      if _gap is not None and _gap >= 1 else "。"))

    profile = {
        "overall_road": ov, "overall_trail": sc(ov_trail),
        "overall_exact_road": ov_road, "overall_exact_trail": ov_trail,
        "level": ov_level, "cls": ov_cls, "summary": summary,
        "weights_road": ROAD_W, "weights_trail": TRAIL_W, "headline": headline,
        "late_fade": late_fade, "late_b": late_b, "half_fade": half_fade,
        "long_times": long_times, "half_times": half_times,
    }
    pacing_case = None
    if long_races:
        _m = sorted(long_races, key=lambda x: x["date"])[-1]
        _bp = _m["block_paces"]
        if len(_bp) >= 4:
            pacing_case = {"date": _m["date"], "name": _m["name"],
                           "label": effort_label(_m["name"]),
                           "first_pace": round(mean(_bp[:3])),
                           "last_pace": round(mean(_bp[-2:])),
                           "fade": round(_m["fade"], 2), "blocks": _bp}
    meta = {
        "date": today, "window_days": 90, "race_window_days": 270,
        "hrmax": round(hrmax, 1), "rhr": round(rhr, 1), "ref_hr": round(ref_hr, 1),
        "uth_vo2": round(15.3 * hrmax / rhr, 1) if hrmax and rhr else None,
        "pacing_case": pacing_case,
        "total_km_90": round(total_km_90, 1), "total_h_90": round(total_h_90, 1),
        "n_runs_90": len(runs_in(runs, cur_lo, today, RUN_TYPES)),
        "long_90": len(lng_cur), "long_2h": n_long2h,
        "strength_28": len(strength_28),
        "strength_28_min": round(sum((num(a.get("duration_s")) or 0) for a in strength_28) / 60),
        "zones28": zones, "weeks": weeks, "audit": audit,
        "race_list": [{"date": x["date"], "name": x["name"], "km": round(x["km"], 1),
                       "dur": fmt_time(x["dur"]), "hr": round(x["avg_hr"]),
                       "fade": round(x["fade"], 2), "b": round(x["b"], 3) if x["b"] else None,
                       "category": "全马" if x["km"] >= 30 else "半马",
                       "paces": x["block_paces"]} for x in race_sorted],
        "long_list": [{"date": x["date"], "name": x["name"], "km": round(x["km"], 1),
                       "min": round(x["moving_min"]), "elapsed": round(x["dur"] / 60),
                       "decoup": round(x["decoup"], 1), "late": round(x["late"], 1),
                       "ratio": round(x["ratio"], 2)} for x in long_list[:6]],
        "speed_sessions": [{"date": x["date"], "name": x["name"], "n": x["n"],
                            "fade": round(x["fade"], 1), "paces": x["paces"]}
                           for x in interval_sessions],
        "stair_list": [{"date": x["date"], "vam": round(x["vam"]), "reps": x["reps"]} for x in stair],
    }
    return {"meta": meta, "profile": profile, "axes": axes,
            "radar": RADAR_ORDER, "state": state, "recovery": rec,
            "ef": {"current": ef_cur, "prev": ef_prev},
            "b5": {"current": b5_cur, "prev": b5_prev, "km1": km1_cur, "cs": cs,
                   "vvo2": vvo2, "dprime": dprime, "cs_frac": cs_frac},
            "audit": audit, "scores": scores}



# ---------------------------------------------------------------------------
# 今日训练 → 能力画像影响（impact；读同一份 build()，确定性输出，供看板/活动图/教练复用）
# ---------------------------------------------------------------------------
IMP_SHORT = {"aerobic": "有氧", "speed": "速度", "climb": "爬升",
             "endurance": "耐力", "late": "后程", "recovery": "恢复"}
IMP_KIND_LABEL = {"stair": "爬楼间歇", "interval": "间歇跑", "race": "比赛 / 高努力长距离",
                  "long": "长距离跑", "strength": "力量训练", "steady": "巡航 / 有氧跑",
                  "other": "其他活动"}
# 课型 → 主指向维度（证据层；P0 打击另算）
IMP_KIND_AXES = {"stair": ["climb"], "interval": ["speed", "aerobic"],
                 "race": ["late", "endurance"], "long": ["endurance", "aerobic"],
                 "strength": ["late", "recovery"], "steady": ["aerobic"], "other": []}
_IMPACT_CACHE: dict = {}
_IMP_PRIORITY = {"race": 7, "stair": 6, "interval": 5, "long": 4,
                 "strength": 4, "steady": 3, "other": 0}


def _imp_kind(act, hrmax=190.0):
    """按活动结构判课型（同评分口径；不靠名字，只有「层」保留为防误判）。"""
    typ = act.get("type") or ""
    name = act.get("name") or ""
    laps = ((act.get("_p") or {}).get("laps")) or []
    dur = num(act.get("duration_s")) or 0.0
    dist = num(act.get("distance_m")) or 0.0
    hr = num(act.get("avg_hr")) or 0.0
    if typ == "strength_training":
        return "strength"
    if typ in ("running", "trail_running", "track_running"):
        reps = [l for l in laps
                if (num(l.get("ele_gain")) or 0) >= 30
                and 45 <= (num(l.get("dur_s")) or 0) <= 220]
        if len(reps) >= 3:
            return "stair"
        if "层" not in name:
            works = 0
            for l in laps:
                dd, tt = num(l.get("dist_m")) or 0.0, num(l.get("dur_s")) or 0.0
                it = str(l.get("intensity") or "").upper()
                pace_km = tt / (dd / 1000.0) if dd else 9999.0
                is_w = (it == "ACTIVE" and 400 <= tt <= 700 and dd >= 1800)
                is_t = (not it and "@T" in name and 400 <= tt <= 650
                        and dd >= 1800 and pace_km <= 300)
                if is_w or is_t:
                    works += 1
            if works >= 2:
                return "interval"
        if dist >= 19000 and hr >= 0.8 * hrmax:
            return "race"
        if dur >= 4500:
            return "long"
        full_km = sum(1 for l in laps
                      if 950 <= (num(l.get("dist_m")) or 0) <= 1050 and not l.get("is_partial"))
        if full_km >= 3 or dur >= 1500:
            return "steady"
    return "other"


def _imp_course_short(name, kind):
    n = str(name or "")
    m = re.search(r"(\d+)\s*层\s*[×xX*]\s*(\d+)", n)
    if m:
        return f"{m.group(1)} 层 × {m.group(2)}"
    m = re.search(r"(\d+)\s*[×xX*]\s*(\d+)\s*min", n)
    if m:
        return f"{m.group(1)}×{m.group(2)} min"
    m = re.search(r"W\d+\s*周[一二三四五六日天]\s*(.+)$", n)
    if m:
        return m.group(1).strip()[:14]
    return n[:16] or IMP_KIND_LABEL.get(kind, "活动")


def _imp_ewma(seq, span):
    a = 2.0 / (span + 1.0)
    p = None
    for v in seq:
        p = v if p is None else a * v + (1.0 - a) * p
    return p


def _imp_signed(v, digits=1):
    return (f"{v:+.{digits}f}").replace("-", "−")


def _imp_next_level(score):
    if score is None:
        return None, None
    s = float(score)
    if s < 45:
        return 45, "L2 发展中"
    if s < 60:
        return 60, "L3 良好"
    if s < 75:
        return 75, "L4 强"
    if s < 85:
        return 85, "L5 突出"
    return None, None


def _imp_state(res, date):
    """含今日 vs 把今日 TRIMP 置 0：CTL/ATL/TSB/ACWR 前后值（与 derive 同一序列，不另算）。"""
    out = {"available": False}
    try:
        L = (res or {}).get("load") or {}
        dates = L.get("series_dates") or []
        loads = L.get("loads") or {}
        if dates and dates[-1] == date and date in loads:
            seq = [float(loads.get(x) or 0.0) for x in dates]
            trimp = seq[-1]
            seq0 = seq[:-1] + [0.0]
            ctl0 = _imp_ewma(seq0, 42)
            atl0 = _imp_ewma(seq0, 7)
            tsb0 = ctl0 - atl0
            ch0 = sum(seq0[-28:])
            acwr0 = (sum(seq0[-7:]) / (ch0 / 4.0)) if ch0 > 0 else None
            tsb = float(L.get("tsb") or 0.0)
            atl = float(L.get("atl") or 0.0)
            ctl = float(L.get("ctl") or 0.0)
            out = {"available": True, "partial": False, "trimp": round(trimp, 1),
                   "tsb": round(tsb, 1), "tsb_before": round(tsb0, 1),
                   "tsb_delta": round(tsb - tsb0, 1),
                   "atl": round(atl, 1), "atl_before": round(atl0, 1),
                   "atl_delta": round(atl - atl0, 1),
                   "ctl": round(ctl, 1), "ctl_before": round(ctl0, 1),
                   "ctl_delta": round(ctl - ctl0, 1),
                   "acwr": L.get("acwr"),
                   "acwr_before": round(acwr0, 2) if acwr0 is not None else None,
                   "acwr_state": L.get("acwr_state")}
    except Exception as e:  # noqa: BLE001
        out["error"] = f"{type(e).__name__}: {e}"
    return out


def impact(db_path=None, date=None, res=None):
    """今日训练 → 能力画像影响（三层：① 状态 ② 证据 ③ 分数）。

    - ① 状态：今日 TRIMP → ATL/CTL/TSB/ACWR（含今日 vs 把今日 TRIMP 置 0，同 derive 序列）。
    - ② 证据：主课型（结构判定）→ 主指向维度 + 本次关键值 vs 近 3 次/本季 + 与 P0 关系。
    - ③ 分数：90 天滚动不因单次课改分（默认 今日 ±0）；仅当刷新最佳（5km/1km/VAM）列 new_best。
    只读本地库；无训练时 has_training=False（看板据此隐藏整块）。
    `res` 可传已 derive 的结果（/view 已算过），不传则内部算一次。
    """
    db = Path(db_path) if db_path is not None else default_db()
    date = str(date)[:10] if date else None

    def _cache_key(dt_str):
        try:
            stt_ = os.stat(db)
            return (str(db.resolve()), dt_str, stt_.st_mtime_ns, stt_.st_size)
        except OSError:
            return None

    # 给定日期时先查缓存（命中 = 只做一次 stat，不读库）
    if date:
        _ck = _cache_key(date)
        if _ck is not None and _ck in _IMPACT_CACHE:
            return _IMPACT_CACHE[_ck]
    try:
        _daily, acts = load_all(db)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}", "has_training": False}
    if not date:
        date = max((a["date"] for a in acts), default=dt.date.today().isoformat())
        _ck = _cache_key(date)
        if _ck is not None and _ck in _IMPACT_CACHE:
            return _IMPACT_CACHE[_ck]
    try:
        d = build(db, date)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}", "has_training": False}
    todays = [a for a in acts if a["date"] == date]
    if not todays:
        _res0 = {"ok": True, "date": date, "has_training": False}
        if _ck is not None:
            _IMPACT_CACHE[_ck] = _res0
        return _res0

    hrmax = float(d["meta"].get("hrmax") or 190.0)
    kinds = [(_imp_kind(a, hrmax), a) for a in todays]
    main_kind, main = max(kinds, key=lambda x: (_IMP_PRIORITY.get(x[0], 0),
                                                 num(x[1].get("load")) or 0.0))
    main_short = _imp_course_short(main.get("name"), main_kind)
    sc = {k: float(v) for k, v in (d.get("scores") or {}).items() if v is not None}
    axes = {k: round(v, 2) for k, v in sc.items()}
    p0 = min(sc, key=lambda k: sc[k]) if sc else "late"
    targets = list(IMP_KIND_AXES.get(main_kind) or [])
    new_best, evidence = [], []

    if main_kind == "stair":
        laps = ((main.get("_p") or {}).get("laps")) or []
        reps = [l for l in laps if (num(l.get("ele_gain")) or 0) >= 30
                and 45 <= (num(l.get("dur_s")) or 0) <= 220]
        vams = [(num(l.get("ele_gain")) / num(l.get("dur_s")) * 3600.0) for l in reps]
        vam = median(vams) if vams else None
        sl = d["meta"].get("stair_list") or []
        prev = [x for x in sl if x.get("date") != date and x.get("vam") is not None]
        prev_v = [float(x["vam"]) for x in prev]
        base3 = median(prev_v[-3:]) if prev_v else None
        hist_max = max([float(x["vam"]) for x in sl if x.get("vam") is not None] or [0.0]) or None
        n_s = len(sl)
        n_reps = sum(int(x.get("reps") or 0) for x in sl)
        if vam is not None and base3:
            chg = (vam / base3 - 1.0) * 100.0
            evidence.append({"label": "本次 VAM", "value": f"{vam:.0f} m/h",
                             "note": f"近 3 次中位 {base3:.0f} · {chg:+.0f}%",
                             "short": f"近 3 次中位 {base3:.0f} · {chg:+.0f}%"})
        if prev_v and vam is not None:
            higher = sum(1 for v in prev_v if v > vam)
            rank = "本季最高" if higher == 0 else f"本季第 {higher + 1} 高"
            evidence.append({"label": "爬楼证据", "value": f"第 {n_s} 次 · {n_reps} 趟",
                             "note": f"本次 {len(reps)} 趟 · {rank}",
                             "short": f"{rank} · 本季 {n_s} 次 / {n_reps} 趟（本次 {len(reps)} 趟）"})
            if higher == 0 and hist_max is not None and vam >= hist_max - 0.5:
                new_best.append(f"爬楼 VAM 新高 {vam:.0f} m/h")
        elif vam is not None:
            evidence.append({"label": "本次 VAM", "value": f"{vam:.0f} m/h",
                             "note": f"本次 {len(reps)} 趟", "short": f"本次 {len(reps)} 趟"})

    elif main_kind == "interval":
        ss = [x for x in (d["meta"].get("speed_sessions") or []) if x.get("date") == date]
        if ss:
            x = ss[-1]
            paces = list(x.get("paces") or [])
            avg_p = mean(paces) if paces else None
            n = int(x.get("n") or len(paces) or 0)
            fade = float(x.get("fade") or 0.0)
            evidence.append({"label": "工作段", "value": f"{n} 段",
                             "note": ("段均配速 " + fmt_pace(avg_p)) if avg_p else "无配速",
                             "short": f"{n} 段 · 段均配速 {fmt_pace(avg_p) if avg_p else '—'}"})
            evidence.append({"label": "末段衰减", "value": f"{fade:+.1f}%",
                             "note": "首末工作段 EF 比",
                             "short": f"末段 EF {fade:+.1f}%（负 = 未衰减）"})
        else:
            w = [l for l in (((main.get("_p") or {}).get("laps")) or [])
                 if str(l.get("intensity") or "").upper() == "ACTIVE"]
            evidence.append({"label": "工作段", "value": f"{len(w)} 段", "note": "ACTIVE 圈"})

    elif main_kind == "race":
        rr = [x for x in (d["meta"].get("race_list") or []) if x.get("date") == date]
        if rr:
            x = rr[0]
            fade = float(x.get("fade") or 0.0)
            b = x.get("b")
            direction = "后段 +" if fade >= 1 else "后段 −"
            evidence.append({"label": "后 / 前段速度", "value": f"{fade:.2f}×",
                             "note": direction + f"{abs(fade - 1) * 100:.0f}% 速度",
                             "short": f"后/前段 {fade:.2f}×"})
            if b is not None:
                evidence.append({"label": "Riegel 疲劳指数", "value": f"{float(b):.3f}",
                                 "note": "理想 1.06",
                                 "short": f"Riegel b {float(b):.2f}（理想 1.06）"})

    elif main_kind == "long":
        ll = [x for x in (d["meta"].get("long_list") or []) if x.get("date") == date]
        if ll:
            x = ll[0]
            evidence.append({"label": "移动时长", "value": f"{int(x.get('min') or 0)} min",
                             "note": f"{float(x.get('km') or 0):.1f} km",
                             "short": f"移动 {int(x.get('min') or 0)} min / {float(x.get('km') or 0):.1f} km"})
            evidence.append({"label": "有氧漂移", "value": f"{float(x.get('decoup') or 0):+.1f}%",
                             "note": "≥90 min 口径",
                             "short": f"有氧漂移 {float(x.get('decoup') or 0):+.1f}%"})
        else:
            dur = num(main.get("duration_s")) or 0.0
            dist = num(main.get("distance_m")) or 0.0
            evidence.append({"label": "本次", "value": f"{dur / 60:.0f} min",
                             "note": f"{dist / 1000:.1f} km", "short": f"{dur / 60:.0f} min · {dist / 1000:.1f} km"})

    elif main_kind == "strength":
        raw = main.get("_raw") or {}
        ss = raw.get("summarizedExerciseSets") or []
        sets = sum(int(it.get("sets") or 0) for it in ss)
        reps_n = sum(int(it.get("reps") or 0) for it in ss)
        cats = []
        for it in ss:
            c = str(it.get("category") or "")
            if c and c != "UNKNOWN" and c not in cats:
                cats.append(c)
        evidence.append({"label": "总组数", "value": f"{sets} 组",
                         "note": f"{len(cats)} 类动作 · {reps_n} 次",
                         "short": f"{sets} 组 / {reps_n} 次 · {len(cats)} 类动作"})
        if cats:
            evidence.append({"label": "动作类别", "value": f"{len(cats)} 类",
                             "note": " · ".join(cats[:3]), "short": " · ".join(cats[:3])})

    elif main_kind == "steady":
        dist = num(main.get("distance_m")) or 0.0
        dur = num(main.get("duration_s")) or 0.0
        pace = dur / (dist / 1000.0) if dist > 0 else None
        evidence.append({"label": "本次", "value": f"{dist / 1000:.1f} km",
                         "note": (f"均配速 {fmt_pace(pace)} · {dur / 60:.0f} min") if pace else f"{dur / 60:.0f} min",
                         "short": (f"{dist / 1000:.1f} km · 均配速 {fmt_pace(pace)}") if pace else f"{dur / 60:.0f} min"})

    else:
        dur = num(main.get("duration_s")) or 0.0
        dist = num(main.get("distance_m")) or 0.0
        evidence.append({"label": "主活动", "value": f"{dur / 60:.0f} min",
                         "note": f"{dist / 1000:.1f} km", "short": f"{dur / 60:.0f} min · {dist / 1000:.1f} km"})

    # 刷新最佳（与 build 同源；只有这些会让分数在下次刷新时动）
    b5 = d.get("b5") or {}
    cur5 = b5.get("current") or {}
    if cur5.get("date") == date:
        new_best.append(f"5 km 最佳 {fmt_time(cur5.get('t'))}（VDOT {float(cur5.get('vdot') or 0):.1f}）")
    k1 = b5.get("km1") or {}
    if k1.get("date") == date:
        new_best.append(f"1 km 最佳 {fmt_pace(k1.get('t'))}")
    seen = set()
    new_best = [x for x in new_best if not (x in seen or seen.add(x))]

    # 状态层（含今日 vs 今日置 0）
    stt = _imp_state(res, date) if res is not None else {"available": False}
    if not stt.get("available"):
        if res is None:
            try:
                from .store import Store as _Store
                from .metrics import derive as _derive
                stt = _imp_state(_derive(_Store(db), date), date)
            except Exception:  # noqa: BLE001
                stt = {"available": False}
        if not stt.get("available"):
            st = d.get("state") or {}
            if st.get("tsb") is not None:
                stt = {"available": True, "partial": True, "trimp": None,
                       "tsb": st.get("tsb"), "tsb_before": None, "tsb_delta": None,
                       "atl": st.get("atl"), "atl_before": None, "atl_delta": None,
                       "ctl": st.get("ctl"), "ctl_before": None, "ctl_delta": None,
                       "acwr": st.get("acwr"), "acwr_before": None,
                       "acwr_state": st.get("acwr_state")}

    p0_score = int(round(sc.get(p0, 0)))
    p0_name = IMP_SHORT.get(p0, p0)
    if p0 in targets:
        p0_txt = f"对准 P0 主攻（{p0_name}）"
    elif main_kind == "strength" and p0 == "late":
        p0_txt = "支撑 P0（后程抗疲劳 · 力量课）"
    else:
        p0_txt = f"本次不推进 P0（{p0_name} {p0_score}）"

    tgt = targets[0] if targets else None
    next_parts = []
    if tgt and axes.get(tgt) is not None:
        lo, lab = _imp_next_level(axes[tgt])
        if lo is not None:
            next_parts.append(f"{IMP_SHORT.get(tgt, tgt)} {axes[tgt]:.0f} 距 {lab} 差 {lo - axes[tgt]:.0f} 分")
    if new_best:
        score_big = "今日刷新"
        score_note = "；".join(new_best)
    else:
        score_big = "今日 ±0"
        score_note = "90 天滚动：单次课不改分"
    target_note = "；".join(next_parts)

    t_load = sum(num(a.get("load")) or 0.0 for a in todays)
    t_km = sum(num(a.get("distance_m")) or 0.0 for a in todays) / 1000.0
    t_min = sum(num(a.get("duration_s")) or 0.0 for a in todays) / 60.0

    # 一句话（看板说明 / AI 教练只能引用这个）
    head = [f"{main_short}（{IMP_KIND_LABEL.get(main_kind, '活动')}）→ "
            + (f"主指向{IMP_SHORT.get(tgt, '')}：{evidence[0]['label']} {evidence[0]['value']}"
               f"（{evidence[0]['note']}）" if tgt and evidence
               else (evidence[0]["short"] if evidence else "辅助活动"))]
    if stt.get("available") and stt.get("tsb_before") is not None:
        head.append(f"TSB {_imp_signed(stt['tsb_before'])} → {_imp_signed(stt['tsb'])}"
                    f"（ATL {_imp_signed(stt['atl_delta'])}）")
    elif stt.get("available") and stt.get("tsb") is not None:
        head.append(f"TSB {_imp_signed(stt['tsb'])} · ACWR {stt.get('acwr')}")
    head.append(score_big if new_best else "能力分今日 ±0")
    head.append(p0_txt)
    headline = "；".join(head) + "。"

    out = {
        "ok": True, "date": date, "has_training": True,
        "n_acts": len(todays),
        "load": round(t_load, 1), "km": round(t_km, 1), "min": round(t_min),
        "main": {"aid": main.get("activity_id"), "name": main.get("name"),
                 "short": main_short, "kind": main_kind,
                 "kind_label": IMP_KIND_LABEL.get(main_kind, main_kind),
                 "load": round(num(main.get("load")) or 0.0, 1),
                 "km": round((num(main.get("distance_m")) or 0.0) / 1000.0, 1),
                 "min": round((num(main.get("duration_s")) or 0.0) / 60.0)},
        "axes": axes, "targets": targets,
        "p0": p0, "p0_score": p0_score, "p0_hit": p0 in targets, "p0_txt": p0_txt,
        "evidence": evidence[:2],
        "new_best": new_best,
        "score": {"big": score_big, "note": score_note, "next": target_note},
        "state": stt,
        "headline": headline,
    }
    if _ck is not None:
        if len(_IMPACT_CACHE) >= 16:
            _IMPACT_CACHE.clear()
        _IMPACT_CACHE[_ck] = out
    return out


# ---------------------------------------------------------------------------
# 周报 / 月报：按期取六维能力快照（能力雷达 + 六维趋势）
# ---------------------------------------------------------------------------
def _trend_fps(db_path: Path, ends: list[str]) -> dict[str, str]:
    """截至各日的库指纹：只认 date<=该日的数据，之后新增的活动不会让历史期失效。"""
    con = sqlite3.connect(str(db_path))
    try:
        out: dict[str, str] = {}
        for e in ends:
            try:
                a = con.execute(
                    "select count(*), coalesce(sum(distance_m),0),"
                    " coalesce(max(activity_id),'') from activities where date <= ?",
                    (e,)).fetchone()
                d = con.execute(
                    "select count(*), coalesce(sum(coalesce(resting_hr,0)),0)"
                    " from daily where date <= ?", (e,)).fetchone()
                out[e] = (f"{int(a[0] or 0)}:{float(a[1] or 0):.1f}:{a[2] or ''}"
                          f":{int(d[0] or 0)}:{float(d[1] or 0):.1f}")
            except sqlite3.Error:
                out[e] = ""
        return out
    finally:
        con.close()


def _snap_of(daily, acts, db_path, date: str) -> dict | None:
    """单日能力快照（复用一个已加载的库，连续算多期不重复 load_all）。"""
    b = build(db_path, date, data=(daily, acts))
    axes: dict[str, float | None] = {}
    for k in RADAR_ORDER:
        ax = (b.get("axes") or {}).get(k) or {}
        try:
            sc = ax.get("score")
            axes[k] = None if sc is None else round(float(sc), 1)
        except (TypeError, ValueError):
            axes[k] = None
    if all(v is None for v in axes.values()):
        return None
    ov = (b.get("profile") or {}).get("overall_exact_road")
    try:
        ov = None if ov is None else round(float(ov), 1)
    except (TypeError, ValueError):
        ov = None
    return {"date": date, "overall": ov, "axes": axes}


def trend(db_path=None, ends=None):
    """按日期序列返回六维能力快照（周报/月报的能力雷达 + 六维趋势）。

    `ends` 是升序 ISO 日期列表（周末 / 月末）；每个位置返回快照 dict 或 None。
    每期只看 `date <= 该期` 的数据，所以历史期不随新活动变化；磁盘缓存
    （库旁边的 ability_snapshots.json）按「截至该日的指纹」校验，
    一次 load_all 连续算缺失的期，过期/缺期才重算。
    """
    db_path = Path(db_path or default_db())
    ends = [str(x)[:10] for x in (ends or []) if x]
    if not ends or not db_path.is_file():
        return [None] * len(ends)
    try:
        fps = _trend_fps(db_path, ends)
    except Exception:              # noqa: BLE001 - 库坏了就当没有快照
        fps = {e: "" for e in ends}
    # 按库名分文件：自检/多档案同目录时不会互相串缓存
    cache_file = db_path.parent / f"ability_snapshots_{db_path.stem}.json"
    disk: dict = {}
    try:
        raw = json.loads(cache_file.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            disk = raw
    except (OSError, ValueError):
        pass

    resolved: dict[str, object] = {}
    need: list[str] = []
    for e in ends:
        fp = fps.get(e) or ""
        ent = disk.get(e) if isinstance(disk.get(e), dict) else None
        if fp and ent is not None and ent.get("fp") == fp and "snap" in ent:
            resolved[e] = ent.get("snap")
        elif e not in need:
            need.append(e)

    if need:
        data = None
        try:
            data = load_all(db_path)
        except Exception:          # noqa: BLE001
            data = None
        dirty = False
        for e in need:
            snap = None
            if data is not None:
                try:
                    snap = _snap_of(data[0], data[1], db_path, e)
                except Exception:  # noqa: BLE001 - 早期无数据/缺列不拖垮整张报表
                    snap = None
            resolved[e] = snap
            fp = fps.get(e) or ""
            if fp:
                disk[e] = {"fp": fp, "snap": snap}
                dirty = True
        if dirty:
            try:
                # 重读再合并，别把另一进程刚写入的其它日期覆盖掉
                try:
                    cur = json.loads(cache_file.read_text(encoding="utf-8"))
                    if isinstance(cur, dict):
                        cur.update(disk)
                        disk = cur
                except (OSError, ValueError):
                    pass
                tmp = cache_file.with_name(f".ability-{os.getpid()}.tmp")
                tmp.write_text(json.dumps(disk, ensure_ascii=False,
                                          separators=(",", ":")), encoding="utf-8")
                tmp.replace(cache_file)
            except OSError:
                pass
    return [resolved.get(e) for e in ends]


# ---------------------------------------------------------------------------
# build() 的磁盘/内存缓存（首页评估模块 / 教练页评估 tab / 能力分享图共用）
# ---------------------------------------------------------------------------
_BUILD_MEM: dict = {}


def _has_eval_detail(payload) -> bool:
    """评估真正要用的活动明细：分圈 laps + 时序 series.points。

    缺任一（payload 不存在、或只有列表摘要）时，5km 连续跑 / 爬楼 VAM /
    比赛后段 / 漂移都拿不到证据，评估分会偏乐观。手机端的活动详情平时只在
    *点开某次活动* 时才抓，旧课大多没点开过——真机「网页 63、手机 73」就是
    这个差（网页库几乎每条活动都有明细）。
    """
    if not isinstance(payload, dict):
        return False
    laps = payload.get("laps") or []
    pts = ((payload.get("series") or {}).get("points")) or []
    return bool(laps) and len(pts) >= 2


def detail_gaps(db_path=None, today=None, days: int = 270, max_try: int = 2) -> list[dict]:
    """评估窗口内缺活动明细的跑步课（近→远），只读库、不联网。

    `days=270` 覆盖能力 90 天窗口 + 趋势 180 天 + 比赛 270 天窗口；
    只算 RUN_TYPES 且 ≥1 km / ≥60 s 的跑步（短热身碎片评估不用）。
    已试过 `max_try` 次仍拿不到明细的（跑步机无时序等）由 `adtop:<aid>`
    计数跳过。返回 [{"aid","date","try","stale"}]；`stale=True` 表示有
    旧 payload 但缺 laps/series，补抓时应 `force=True` 重拉一次。
    """
    db = Path(db_path or default_db())
    try:
        con = sqlite3.connect(str(db))
        con.row_factory = sqlite3.Row
    except sqlite3.Error:
        return []
    rows: list = []
    meta: dict = {}
    try:
        day = str(today)[:10] if today else latest_day(db)
        try:
            lo = (dt.date.fromisoformat(day)
                  - dt.timedelta(days=max(1, int(days)) - 1)).isoformat()
        except ValueError:
            lo = ""
        if not lo:
            return []
        ph = ",".join("?" * len(RUN_TYPES))
        rows = con.execute(
            "select a.activity_id, a.date, d.payload as _det,"
            " coalesce(a.source, 'garmin') as src"
            " from activities a left join activity_detail d"
            " on d.activity_id = a.activity_id"
            " where a.date >= ? and a.date <= ?"
            " and a.distance_m >= 1000 and a.duration_s >= 60"
            f" and a.type in ({ph})"
            " order by a.date desc, a.start_ts desc",
            (lo, day, *RUN_TYPES)).fetchall()
        try:
            meta = {str(r["key"]): str(r["value"] or "")
                    for r in con.execute(
                        "select key, value from meta where key like 'adtop:%'")}
        except sqlite3.Error:
            meta = {}
    except sqlite3.Error:
        return []
    finally:
        con.close()
    out: list[dict] = []
    # 直接扫字符串跳过「明细齐全」的行，避免把 200KB 的 payload 全 json.loads
    # （120 条就是 20MB，0.7s；评估页每轮都会问一次缺口，不能这么慢）。
    _laps_re = re.compile(r'"laps"\s*:\s*\[\s*\{')
    _pts_re = re.compile(r'"points"\s*:\s*\[\s*\{')
    for r in rows:
        raw = r["_det"]
        if raw and len(raw) > 200 and _laps_re.search(raw) and _pts_re.search(raw):
            continue
        payload = {}
        if raw:
            try:
                payload = json.loads(raw)
            except (TypeError, ValueError):
                payload = {}
        if _has_eval_detail(payload):
            continue
        aid = str(r["activity_id"])
        mv = meta.get(f"adtop:{aid}", "")
        if mv == "ok":
            continue
        try:
            n = int(mv) if mv else 0
        except ValueError:
            n = 0
        if n >= max_try:
            continue
        out.append({"aid": aid, "date": str(r["date"] or "")[:10],
                    "src": str(r["src"] or "garmin"), "try": n,
                    "stale": bool(raw)})
    return out


# 评估口径/算法版本：改 assess 的计算逻辑（补 gap、hrmax 兜底……）时 +1，
# 让各端磁盘里的 `ability_build_*.json` 旧快照立刻失效（指纹里不含它时，
# 库文件没变就会一直命中旧结果——2026-12-23 高驰修复后必须重算）。
BUILD_REV = 6      # 6：derive 统一注入赛事豁免与画像睡眠需求（state.readiness 口径变了）；5：恢复度 v2 默认启用；4：headline 尾巴按最弱维度


def _build_fp(db_path: Path) -> str:
    """整库指纹：SQL 关键统计（活动条数/总距离/最大 id + 日数据条数/静息心率合计）
    + 库文件状态（mtime_ns/size，含 SQLite 的 -wal/-shm）+ 评估口径版本。

    为什么还要文件状态：同步补齐心率/分圈/睡眠/HRV 等**明细**时，条数与合计
    可能全都不变，只靠 SQL 统计会让 `cached()` 把旧快照当成新数据（真机现象：
    能力画像停在上一版、和首页「今日」对不上）。
    """
    con = sqlite3.connect(str(db_path))
    try:
        a = con.execute(
            "select count(*), coalesce(sum(distance_m),0),"
            " coalesce(max(activity_id),'') from activities").fetchone()
        d = con.execute(
            "select count(*), coalesce(sum(coalesce(resting_hr,0)),0)"
            " from daily").fetchone()
        base = (f"{int(a[0] or 0)}:{float(a[1] or 0):.1f}:{a[2] or ''}"
                f":{int(d[0] or 0)}:{float(d[1] or 0):.1f}")
    finally:
        con.close()
    st_parts = []
    for suf in ("", "-wal", "-shm"):
        try:
            st = os.stat(str(db_path) + suf)
            st_parts.append(f"{st.st_mtime_ns}:{st.st_size}")
        except OSError:
            pass
    # 恢复度口径版本进指纹：v1/v2 切换（RC_READINESS_V2 / readiness_v2.json）时
    # 旧快照必须失效，否则画像里的 readiness 会和首页对不上（2026-12-24）。
    try:
        from . import readiness2 as _R2

        _rv = "r2" if _R2.is_enabled() else "r1"
    except Exception:              # noqa: BLE001
        _rv = "r1"
    # 决策上下文也进指纹：最近赛事倒计时（赛前减量豁免）与画像的睡眠需求 /
    # 伤病都会改变恢复度或建议——用户改了画像/赛事日期，旧快照必须失效，
    # 否则画像里的 readiness 又会和首页对不上（2026-12-24 统一口径）。
    try:
        from . import event as _EV
        from . import memory as _MEM

        _prof = _MEM.profile() or {}
        _race = _EV.nearest_upcoming()
        _ctx = (f"{(_race or {}).get('days')}:"
                f"{_MEM.parse_sleep_need(_prof.get('sleep_need_h'))}:"
                f"{str(_prof.get('injury') or '')[:20]}")
    except Exception:              # noqa: BLE001 - 读不到上下文按没填
        _ctx = ""
    return f"r{BUILD_REV}|{_rv}|{_ctx}|" + base + "|" + ",".join(st_parts)


def cached(db_path=None, today=None):
    """build() 的缓存版：首次 ~1.3s，之后内存/磁盘命中 ~0.02s。

    缓存按「基准日 + 整库指纹」失效：`today` 默认 `latest_day()`（= daily 最新一天，
    与首页 `home_model` 的 day、恢复度/TSB/ACWR/HRV 完全同口径；不再出现「首页是
    今日、画像停在更早的跑步日」）。同步明细后文件状态变化也会重算。磁盘文件
    `data/ability_build_<库名>.json` 让网页版每次起子进程渲染首页时不用再算一遍。
    """
    db_path = Path(db_path or default_db())
    day = str(today)[:10] if today else latest_day(db_path)
    try:
        fp = _build_fp(db_path)
    except Exception:              # noqa: BLE001 - 库不可用就别读缓存
        return build(db_path, day)
    key = f"{day}|{fp}"
    ck = (str(db_path), key)
    hit = _BUILD_MEM.get(ck)
    if hit is not None:
        return hit
    cache_file = db_path.parent / f"ability_build_{db_path.stem}.json"
    try:
        raw = json.loads(cache_file.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and raw.get("key") == key and isinstance(raw.get("data"), dict):
            data = raw["data"]
            if len(_BUILD_MEM) >= 8:
                _BUILD_MEM.clear()
            _BUILD_MEM[ck] = data
            return data
    except (OSError, ValueError):
        pass
    data = build(db_path, day)
    if len(_BUILD_MEM) >= 8:
        _BUILD_MEM.clear()
    _BUILD_MEM[ck] = data
    try:
        tmp = cache_file.with_name(f".ability-build-{os.getpid()}.tmp")
        tmp.write_text(json.dumps({"key": key, "data": data}, ensure_ascii=False,
                                  separators=(",", ":")), encoding="utf-8")
        tmp.replace(cache_file)
    except (OSError, TypeError, ValueError):
        pass
    return data

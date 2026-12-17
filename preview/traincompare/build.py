#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""同类训练对比 · 样例生成器（多训练类型）。

从 data/garmin.db 读真实活动，自动切出「单元」并归组，生成自包含的
preview/traincompare/index.html（模板在 template.html，只用 __DATA__ 一个占位符）。

三种训练类型（同一套框架，不同对齐单元 / 指标 / 判读规则）：
    stair     爬楼间歇：单元=上行趟（laps ele_gain≥28m & dur≤300s），输出=垂直速度 m/min
    steady    巡航跑  ：单元=每公里自动圈，输出=均速（配速 mm′ss″/km 展示）
    strength  力量课  ：单元=动作类别（raw.summarizedExerciseSets），看容量与内容重叠

用法：
    python preview/traincompare/build.py
    python preview/traincompare/build.py --db data/garmin.db --out preview/traincompare/index.html
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sqlite3
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEF_DB = ROOT / "data" / "garmin.db"
DEF_OUT = Path(__file__).resolve().parent / "index.html"
TPL = Path(__file__).resolve().parent / "template.html"

DOW = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
DOW1 = ["一", "二", "三", "四", "五", "六", "日"]
TE_LABEL = {
    "AEROBIC_BASE": "有氧基础",
    "TEMPO": "节奏",
    "RECOVERY": "恢复",
    "ANAEROBIC_BASE": "无氧基础",
}
WEATHER_LABEL = {
    "Clear": "晴", "Cloudy": "多云", "Mostly Clear": "大部晴",
    "Partly Cloudy": "局部多云", "Rain": "雨", "Fog": "雾", "Overcast": "阴",
}
WINDOW_DAYS = 120

# 爬楼：一趟 12 层约 44–48 m 爬升，阈值取一半多；时长上限排除「连续爬」
UP_GAIN_MIN = 28.0
UP_DUR_MAX = 300.0
UNIT_TOL = 0.25
# 巡跑：整公里自动圈判定
KM_MIN_M = 950.0

# 力量：动作类别中文名（优先用 garmin_cn.exercise.CAT_LABEL）
try:
    sys.path.insert(0, str(ROOT))
    from garmin_cn.exercise import CAT_LABEL as _EX_LABEL  # type: ignore
except Exception:  # noqa: BLE001
    _EX_LABEL = {}
CAT_LABEL = {
    "LUNGE": "弓步", "SQUAT": "深蹲", "DEADLIFT": "硬拉", "CALF_RAISE": "提踵",
    "CURL": "弯举", "PUSH_UP": "俯卧撑", "LATERAL_RAISE": "侧平举",
    "BENCH_PRESS": "卧推", "ROW": "划船", "PLANK": "平板支撑", "CRUNCH": "卷腹",
    "GLUTE_BRIDGE": "臀桥", "HIP_RAISE": "臀桥", "LEG_PRESS": "腿举",
    "LEG_CURL": "腿弯举", "LEG_EXTENSION": "腿屈伸", "LEG_RAISE": "举腿",
    "SHOULDER_PRESS": "肩推", "DIP": "臂屈伸", "PULL_UP": "引体向上",
    "PULL_DOWN": "下拉", "HYPEREXTENSION": "下背伸展",
}
CAT_LABEL.update({k: v for k, v in _EX_LABEL.items() if k not in CAT_LABEL})


def _num(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _opt(v, nd: int = 1):
    if v is None or v == "":
        return None
    try:
        return round(float(v), nd)
    except (TypeError, ValueError):
        return None


def _norm(name: str) -> str:
    """活动名去机器部分：城市前缀 / W 周次 / 周几 → 留下主题。"""
    s = re.sub(r"^.*?-\s*", "", name or "")
    s = re.sub(r"W\d+\s*", "", s)
    s = re.sub(r"周[一二三四五六日天]\s*", "", s)
    return re.sub(r"\s+", " ", s).strip()


def _week_raw(name: str):
    m = re.search(r"W(\d+)", name or "")
    return f"W{int(m.group(1))}" if m else None


def _common(row, raw: dict, payload: dict, daily: dict) -> dict:
    date = row["date"]
    d = dt.date.fromisoformat(date)
    drow = daily.get(date) or {}
    w = (payload or {}).get("weather") or {}
    return {
        "id": str(row["activity_id"]),
        "date": date,
        "week": _week_raw(row["name"]) or "",
        "dow": DOW[d.weekday()],
        "name": row["name"],
        "short": "",
        "avg_hr": _opt(row["avg_hr"], 0),
        "max_hr": _opt(row["max_hr"], 0),
        "load": round(_num(row["load"]), 1),
        "dur_s": round(_num(row["duration_s"]), 0),
        "dist_m": round(_num(row["distance_m"]), 0),
        "asc_m": round(_num(row["ascent"]), 0),
        "cal": round(_num(raw.get("calories")), 0),
        "steps": raw.get("steps"),
        "te_aero": _opt(raw.get("aerobicTrainingEffect"), 1),
        "te_anaero": _opt(raw.get("anaerobicTrainingEffect"), 1),
        "te_label": TE_LABEL.get(str(raw.get("trainingEffectLabel") or ""),
                                  str(raw.get("trainingEffectLabel") or "")),
        "sleep_score": drow.get("sleep_score"),
        "sleep_h": (round(drow["sleep_total_min"] / 60.0, 1)
                    if drow.get("sleep_total_min") else None),
        "hrv": drow.get("hrv_night"),
        "rhr": drow.get("resting_hr"),
        "temp_c": _opt(w.get("temp_c"), 1),
        "weather": WEATHER_LABEL.get(str(w.get("text") or ""), w.get("text") or ""),
    }


def _daily_map(con, since: str, until: str) -> dict:
    return {r["date"]: dict(r) for r in con.execute(
        "select date, sleep_score, sleep_total_min, hrv_night, resting_hr "
        "from daily where date >= ? and date <= ?", (since, until))}


def _fix_dup_weeks(sessions: list[dict]) -> None:
    """同一周有两次（周三+周五）时，周次后面补个星期简写，避免图轴重名。"""
    cnt = Counter(s["week"] for s in sessions)
    for s in sessions:
        if s["week"] and cnt[s["week"]] > 1:
            s["week"] = s["week"] + DOW1[dt.date.fromisoformat(s["date"]).weekday()]


# ============================================================ 1. 爬楼间歇
def _stair_is_up(lap: dict) -> bool:
    return (_num(lap.get("ele_gain")) >= UP_GAIN_MIN
            and 0 < _num(lap.get("dur_s")) <= UP_DUR_MAX)


def build_stair(con, daily, today: dt.date) -> dict:
    since = (today - dt.timedelta(days=WINDOW_DAYS)).isoformat()
    rows = con.execute(
        """select a.activity_id, a.date, a.name, a.type, a.duration_s, a.distance_m,
                  a.ascent, a.avg_hr, a.max_hr, a.load, a.calories, a.raw, d.payload
           from activities a join activity_detail d on d.activity_id = a.activity_id
           where (a.name like '%爬楼%' or a.name like '%楼梯%' or a.name like '%层%'
                  or a.name like '%跑楼%' or a.name like '%stair%')
             and a.date >= ? and a.date <= ? order by a.date, a.start_ts""",
        (since, today.isoformat())).fetchall()

    parsed = []
    for r in rows:
        p = json.loads(r["payload"] or "{}")
        raw = json.loads(r["raw"] or "{}")
        laps = p.get("laps") or []
        seq = []
        for i, l in enumerate(laps):
            if _stair_is_up(l):
                nxt = laps[i + 1] if i + 1 < len(laps) else {}
                rest = {} if (nxt and _stair_is_up(nxt)) else (nxt or {})
                seq.append((l, rest))
        m = re.search(r"(\d+)\s*层", r["name"] or "")
        parsed.append({"row": r, "p": p, "raw": raw, "seq": seq,
                       "topic": (f"{m.group(1)}层" if m else None)})
    if not parsed:
        raise SystemExit("库里没有爬楼类活动")
    seed = next((it for it in reversed(parsed)
                 if len(it["seq"]) >= 2 and it["topic"]), None)
    if seed is None:
        raise SystemExit("找不到可归组的爬楼间歇课（需要 ≥2 趟）")
    topic = seed["topic"]
    seed_med = statistics.median([_num(l.get("ele_gain")) for l, _ in seed["seq"]])

    group, others = [], []
    for it in parsed:
        med = (statistics.median([_num(l.get("ele_gain")) for l, _ in it["seq"]])
               if it["seq"] else 0.0)
        if len(it["seq"]) >= 2 and it["topic"] == topic and abs(med / seed_med - 1) <= UNIT_TOL:
            group.append((it, med))
        else:
            why = "few" if len(it["seq"]) < 2 else ("unit" if it["topic"] == topic else "topic")
            others.append((it, med, why))
    if len(group) < 2:
        raise SystemExit(f"主题 {topic} 只有一次课，无法做对比")

    sessions = []
    for idx, (it, _) in enumerate(group):
        r, raw, p = it["row"], it["raw"], it["p"]
        s = _common(r, raw, p, daily)
        laps = []
        for n, (u, rt) in enumerate(it["seq"], 1):
            dur = _num(u.get("dur_s"))
            gain = _num(u.get("ele_gain"))
            laps.append({
                "n": n, "dur": round(dur, 1), "gain": round(gain, 1),
                "v": round(gain / (dur / 60.0), 1) if dur > 0 else None,
                "hr": _opt(u.get("hr_avg"), 0), "hrmax": _opt(u.get("hr_max"), 0),
                "pwr": _opt(u.get("pwr_avg"), 0), "cad": _opt(u.get("cad"), 1),
                "rest_dur": round(_num(rt.get("dur_s")), 1) if rt else None,
                "rest_hr": _opt(rt.get("hr_avg"), 0) if rt else None,
            })
        sets = len(laps)
        work_dur = round(sum(x["dur"] for x in laps), 1)
        work_gain = round(sum(x["gain"] for x in laps), 1)
        half = max(1, sets // 2)

        def _vs(part):
            d = sum(x["dur"] for x in part)
            return sum(x["gain"] for x in part) / d * 60.0 if d else None

        front, back = _vs(laps[:half]), _vs(laps[-half:])
        mm = re.search(r"(\d+层)\s*[×xX*]\s*(\d+)", r["name"] or "")
        s.update({
            "week": s["week"] or f"第 {idx + 1} 次",
            "short": (f"{mm.group(1)}×{mm.group(2)}" if mm else topic),
            "sets": sets, "units": laps,
            "work_dur": work_dur, "work_gain": work_gain,
            "per_gain": round(work_gain / sets, 1) if sets else None,
            "v": round(work_gain / (work_dur / 60.0), 2) if work_dur else None,
            "front_v": round(front, 2) if front else None,
            "back_v": round(back, 2) if back else None,
            "decay": round(back / front, 3) if (front and back) else None,
        })
        sessions.append(s)
    sessions.sort(key=lambda s: s["date"])
    if len(sessions) < 2:
        raise SystemExit("爬楼组不足两次")

    sets_min = min(s["sets"] for s in sessions)
    sets_max = max(s["sets"] for s in sessions)
    gains = [u["gain"] for s in sessions for u in s["units"]]
    gmin, gmax = min(gains), max(gains)
    group_med = statistics.median([s["per_gain"] for s in sessions])
    d0, d1 = sessions[0]["date"], sessions[-1]["date"]
    excl = []
    for it, med, why in others:
        r = it["row"]
        if why == "few":
            txt = f"只有 {len(it['seq'])} 趟，不构成间歇组"
        elif med:
            txt = (f"每趟中位 {med:.0f} m，比本组（≈{group_med:.0f} m）大 "
                   f"{abs(med / group_med - 1) * 100:.0f}% → 单位不同，另立一组")
        else:
            txt = f"主题与本组（{topic}）不同 → 另立一组"
        excl.append({"date": r["date"][5:].replace("-", "/"), "name": r["name"], "why": txt})
    excl.sort(key=lambda x: x["date"])

    return {
        "id": "stair", "kind": "stair",
        "chips": f"爬楼 · {topic}",
        "head": f"{sessions[0]['dow']} · 爬楼间歇 {topic}", "hl": topic,
        "subline": (f"{len(sessions)} 次课 · {d0[5:7]}/{d0[8:10]} → {d1[5:7]}/{d1[8:10]} · "
                    f"每次 {sets_min}–{sets_max} 趟 · 每趟约 {gmin:.0f}–{gmax:.0f} m 爬升 · 趟间下楼恢复"),
        "n": len(sessions),
        "unitName": "趟", "outName": "垂直速度", "speedWord": "垂直速度",
        "axisTpl": "第{n}趟",
        "metrics": ["v", "dur", "hr", "hrmax", "pwr", "cad"], "metric_default": "v",
        "focusHint": "垂直速度 = 单趟爬升 ÷ 单趟用时 × 60。同趟序对齐后，两条线的垂直距离就是「同疲劳下的效率差」。",
        "scatter": "趟均垂直速度 m/min", "scatterYAxis": "v",
        "scatterTip": "越靠左上 = 用更低心率跑出更高垂直速度",
        "hollowTip": f"空心点 = {min(sets_min, 4)} 趟课 · 实心点 = {max(sets_max, 6)} 趟课",
        "trend": [
            {"key": "v", "label": "趟均垂直速度", "unit": "m/min", "dp": 1},
            {"key": "avg_hr", "label": "平均心率", "unit": "bpm", "dp": 0},
        ],
        "notes": [
            {"k": "垂直速度", "v": "单趟爬升 ÷ 单趟用时 × 60（m/min）。爬楼课的距离是楼层折算的，配速/步幅没有意义，所以用垂速作为「输出」。"},
            {"k": "效率指数", "v": "趟均垂直速度 ÷ 课程平均心率。越高 = 同样心率产出越多，同结构课之间可比。"},
            {"k": "判读规则", "v": "趟数相同才做「同样 N 趟」直接对比：垂速 ≥ +1.5% 且心率不升 → 进步·效率提升；垂速 ≤ −1.5% 且心率不降 → 退步；其余按心率/负荷变化归到持平或强度变化。趟数不同只做趟均趋势参考。"},
            {"k": "局限", "v": "单次数据受睡眠、气温、饮水、手表心率采样影响；建议连续 2–3 次同向变化再下结论。旧课的分圈可能由手表事后补全，与课表标记不一致时按实测结构（每趟爬升）识别；名字里的 ×N 与实测趟数对不上（如 ×3 实测 4 趟），一律按实测。"},
        ],
        "how": {
            "items": [
                {"k": "结构指纹",
                 "v": f"每趟爬升 {gmin:.0f}–{gmax:.0f} m（≈ {topic} 楼梯），每趟后跟下楼恢复段；{len(sessions)} 次都是「{sets_min}–{sets_max} 趟 + 恢复」的间歇结构。"},
                {"k": "名称归一",
                 "v": f"「西安市 - W7 周四 {topic}×6」去掉 城市 / W7 / 周四 → 主题「{topic}」；组内 {len(sessions)} 次主题一致。"},
                {"k": "同星期",
                 "v": f"{len(sessions)} 次全部落在{sessions[0]['dow']}，间隔约 7 天 → 自动命名为「{sessions[0]['dow']} · 爬楼间歇 {topic}」。"},
                {"k": "单位校验", "v": f"每趟爬升中位数相差 ≤ {int(UNIT_TOL * 100)}% 才并入一组（组内中位 ≈ {group_med:.0f} m），不同长度的楼梯/混合课不混在一起。"},
            ],
            "excluded": excl,
        },
        "sessions": sessions,
    }


# ============================================================ 2. 巡航跑 km@E
def _steady_units(laps: list[dict]) -> list[dict]:
    out = []
    for l in laps:
        dist = _num(l.get("dist_m"))
        if dist < KM_MIN_M or l.get("is_partial"):
            continue
        pace = l.get("pace_s")
        if pace is None:
            d = _num(l.get("dur_s"))
            pace = round(d / (dist / 1000.0)) if d > 0 else None
        out.append({
            "n": len(out) + 1,
            "pace": round(_num(pace)) if pace is not None else None,
            "hr": _opt(l.get("hr_avg"), 0), "hrmax": _opt(l.get("hr_max"), 0),
            "cad": _opt(l.get("cad"), 1), "stride": _opt(l.get("stride"), 1),
            "pwr": _opt(l.get("pwr_avg"), 0), "gain": _opt(l.get("ele_gain"), 0),
        })
    return out


def build_steady(con, daily, today: dt.date) -> dict:
    since = (today - dt.timedelta(days=WINDOW_DAYS)).isoformat()
    rows = con.execute(
        """select a.activity_id, a.date, a.name, a.type, a.duration_s, a.distance_m,
                  a.ascent, a.avg_hr, a.max_hr, a.load, a.calories, a.raw, d.payload
           from activities a left join activity_detail d on d.activity_id = a.activity_id
           where a.name like '%km@E%' and a.date >= ? and a.date <= ?
           order by a.date, a.start_ts""",
        (since, today.isoformat())).fetchall()

    cands = []
    for r in rows:
        nm = _norm(r["name"])
        m = re.search(r"(\d+(?:\.\d+)?km@E)", nm)
        cands.append({"row": r, "topic": (m.group(1) if m else None), "nm": nm})
    if not cands:
        raise SystemExit("库里没有 km@E 巡航课")
    # 选「出现次数最多的 km@E 主题」做样板组（并列取最近一次更晚的）
    counts = Counter(c["topic"] for c in cands if c["topic"])
    if not counts:
        raise SystemExit("找不到 km@E 主题")
    lastd = {t: max(c["row"]["date"] for c in cands if c["topic"] == t) for t in counts}
    topic = sorted(counts, key=lambda t: (counts[t], lastd[t]), reverse=True)[0]
    group = [c for c in cands if c["topic"] == topic]
    if len(group) < 2:
        raise SystemExit(f"{topic} 只有一次课，无法对比")

    sessions = []
    for idx, c in enumerate(group):
        r = c["row"]
        p = json.loads(r["payload"] or "{}")
        raw = json.loads(r["raw"] or "{}")
        s = _common(r, raw, p, daily)
        units = _steady_units(p.get("laps") or [])
        if not units:
            continue
        km = _num(r["distance_m"]) / 1000.0
        dur_s = _num(r["duration_s"])
        pace_course = round(dur_s / km) if km > 0 else None
        avg_spd = raw.get("averageSpeed")
        gap_spd = raw.get("avgGradeAdjustedSpeed")
        cads = [u["cad"] for u in units if u["cad"]]
        s.update({
            "week": s["week"] or f"第 {idx + 1} 次",
            "short": topic,
            "sets": len(units), "units": units,
            "dist_km": round(km, 1),
            "pace": int(pace_course) if pace_course else (round(1000 / avg_spd) if avg_spd else None),
            "gap": round(1000 / gap_spd) if gap_spd else None,
            "cad": round(statistics.mean(cads)) if cads else None,
        })
        s["v"] = round(3600.0 / s["pace"], 2) if s["pace"] else None  # 判定输出：均速 km/h
        sessions.append(s)
    if len(sessions) < 2:
        raise SystemExit("巡航跑组不足两次")
    sessions.sort(key=lambda s: s["date"])
    _fix_dup_weeks(sessions)

    sets_min = min(s["sets"] for s in sessions)
    sets_max = max(s["sets"] for s in sessions)
    d0, d1 = sessions[0]["date"], sessions[-1]["date"]
    other_topics = defaultdict(list)
    for c in cands:
        if c["topic"] != topic:
            other_topics[c["topic"] or c["nm"]].append(c["row"])
    excl = []
    for tp, rs in sorted(other_topics.items(), key=lambda kv: -len(kv[1]))[:4]:
        r = rs[-1]
        excl.append({
            "date": r["date"][5:].replace("-", "/"), "name": r["name"],
            "why": f"主题是 {tp}（共 {len(rs)} 次），长度与 {topic} 不同 → 另立一组",
        })
    excl.sort(key=lambda x: x["date"])

    return {
        "id": "steady", "kind": "steady",
        "chips": f"轻松跑 · {topic}",
        "head": f"巡航跑 {topic}", "hl": topic,
        "subline": (f"{len(sessions)} 次课 · {d0[5:7]}/{d0[8:10]} → {d1[5:7]}/{d1[8:10]} · "
                    f"每次 {sets_min}–{sets_max} 个整公里 · 按每公里自动圈对齐 · 配速 / 心率 / 步频"),
        "n": len(sessions),
        "unitName": "公里", "outName": "速度", "speedWord": "速度",
        "axisTpl": "第{n}km",
        "metrics": ["pace", "hr", "hrmax", "cad", "stride", "pwr"], "metric_default": "pace",
        "focusHint": "按每公里自动圈对齐：同一公里序上比配速 / 心率 / 步频——同一位置的纵向差就是同路段的效率差。尾段不足 1 km 的零头不计入单元。",
        "scatter": "均速 km/h", "scatterYAxis": "v",
        "scatterTip": "越靠左上 = 用更低心率跑出更高均速",
        "hollowTip": f"空心点 = {sets_min} 公里课 · 实心点 = {sets_max} 公里课",
        "trend": [
            {"key": "v", "label": "均速", "unit": "km/h", "dp": 1},
            {"key": "avg_hr", "label": "平均心率", "unit": "bpm", "dp": 0},
        ],
        "notes": [
            {"k": "均配速", "v": "整课 距离 ÷ 用时（含最后不足 1 km 的尾段）；逐公里单元只取自动圈 1000 m 整圈（dist ≥ 950 m 且非 partial）。"},
            {"k": "判读规则", "v": "公里数相同才做「同样 N 公里」直接对比：配速更快（速度 ≥ +1.5%）且心率不升 → 进步·效率提升；更快但心率升 → 能力提升；更慢且心率升 → 退步；其余按心率 / 负荷变化给强度提示。公里数不同（如 8 vs 10）只给单元均值作趋势参考。"},
            {"k": "效率指数", "v": "均速（km/h）÷ 平均心率：每 bpm 跑多快，同结构、相近配速区间才可比。"},
            {"k": "局限", "v": "E 配速课偶尔会被跑成加速跑（样例里 W2 周三那次均配速 4′55″、TE 进了 TEMPO、负荷 165）——看 TE / 心率标签就能识别；单次受睡眠、气温、风影响，连续 2–3 次同向再下结论。"},
        ],
        "how": {
            "items": [
                {"k": "名称归一", "v": "「西安市 - W5 周五 8km@E」去掉 城市 / W 周次 / 周几 → 主题「8km@E」；精确匹配，41.8km@E（长距离）不会被当成 8km。"},
                {"k": "结构指纹", "v": f"每公里一个自动圈（1000 m 整圈）× {sets_min}–{sets_max} 圈 → 按「第 1 公里 → 第 N 公里」对齐；同周两次（周三 / 周五）用周次+星期区分。"},
                {"k": "同主题", "v": f"{len(sessions)} 次全是「{topic}」（W1–W6，11/04 起），周与周间隔 1–7 天 → 一组；6km / 10km / 12km@E 是别的长度，各自成组。"},
                {"k": "排除", "v": "不同长度的 E 跑各自成组，不混进 8km 的比较；同组里跑超的（如 12-11 实际 10.0 km）会在对比时因公里数不同自动判「结构不同 · 仅看单元均值」。"},
            ],
            "excluded": excl,
        },
        "sessions": sessions,
    }


# ============================================================ 3. 力量课 力量A 臀腿
def _cat_label(cat) -> str:
    if not cat or cat == "UNKNOWN":
        return "未识别动作"
    return CAT_LABEL.get(cat, str(cat))


def build_strength(con, daily, today: dt.date) -> dict:
    since = (today - dt.timedelta(days=WINDOW_DAYS)).isoformat()
    rows = con.execute(
        """select a.activity_id, a.date, a.name, a.type, a.duration_s, a.distance_m,
                  a.ascent, a.avg_hr, a.max_hr, a.load, a.calories, a.raw, d.payload
           from activities a left join activity_detail d on d.activity_id = a.activity_id
           where a.type = 'strength_training' and a.date >= ? and a.date <= ?
           order by a.date, a.start_ts""",
        (since, today.isoformat())).fetchall()
    if not rows:
        raise SystemExit("库里没有力量课")
    seed = None
    for r in reversed(rows):
        nm = _norm(r["name"])
        if nm and nm != "力量训练":
            seed = nm
            break
    if seed is None:
        raise SystemExit("找不到可归组的力量课")
    group = [r for r in rows if _norm(r["name"]) == seed]
    if len(group) < 2:
        raise SystemExit(f"力量主题 {seed} 不足两次")

    sessions = []
    for idx, r in enumerate(group):
        raw = json.loads(r["raw"] or "{}")
        p = json.loads(r["payload"] or "{}") if r["payload"] else {}
        s = _common(r, raw, p, daily)
        ss = raw.get("summarizedExerciseSets") or []
        agg = {}
        for it in ss:
            cat = it.get("category") or "UNKNOWN"
            a = agg.setdefault(cat, {"sets": 0, "reps": 0, "dur_ms": 0.0})
            a["sets"] += int(_num(it.get("sets")))
            a["reps"] += int(_num(it.get("reps")))
            a["dur_ms"] += _num(it.get("duration"))
        units = []
        for cat, a in agg.items():
            units.append({"cat": cat, "name": _cat_label(cat),
                          "sets": a["sets"], "reps": a["reps"],
                          "dur": round(a["dur_ms"] / 1000.0) if a["dur_ms"] else 0})
        units.sort(key=lambda u: (-u["sets"], -u["reps"]))
        for i, u in enumerate(units, 1):
            u["n"] = i
        s.update({
            "week": s["week"] or f"第 {idx + 1} 次",
            "short": f"{sum(u['sets'] for u in units)} 组",
            "sets": len(units), "units": units,
            "sets_total": sum(u["sets"] for u in units),
            "reps_total": sum(u["reps"] for u in units),
            "dur_total": sum(u["dur"] for u in units),
        })
        sessions.append(s)
    sessions.sort(key=lambda s: s["date"])
    if len(sessions) < 2:
        raise SystemExit("力量组不足两次")

    sets_min = min(s["sets_total"] for s in sessions)
    sets_max = max(s["sets_total"] for s in sessions)
    d0, d1 = sessions[0]["date"], sessions[-1]["date"]
    others = defaultdict(list)
    for r in rows:
        nm = _norm(r["name"])
        if nm != seed:
            others[nm or r["name"]].append(r)
    excl = []
    for nm, rs in sorted(others.items(), key=lambda kv: -len(kv[1]))[:4]:
        r = rs[-1]
        excl.append({
            "date": r["date"][5:].replace("-", "/"), "name": r["name"],
            "why": f"主题是「{nm}」（共 {len(rs)} 次），与本组「{seed}」不同 → 另成一组",
        })
    excl.sort(key=lambda x: x["date"])

    return {
        "id": "strength", "kind": "strength",
        "chips": "力量A · 臀腿",
        "head": f"{sessions[0]['dow']} · 力量A 臀腿", "hl": "力量A",
        "subline": (f"{len(sessions)} 次课 · {d0[5:7]}/{d0[8:10]} → {d1[5:7]}/{d1[8:10]} · "
                    f"每次 {sets_min}–{sets_max} 组 · 按动作类别对齐 · 容量（组数 / 次数）"),
        "n": len(sessions),
        "unitName": "动作", "outName": "容量", "speedWord": "容量",
        "axisTpl": "{n}",
        "metrics": ["sets", "reps"], "metric_default": "sets",
        "focusHint": "按动作类别并排：A 灰 / B 青。「未识别动作」= 手表没分类的组（多是器械热身、拉伸、核心），单列一项，不算错。",
        "scatter": "", "scatterYAxis": "v", "scatterTip": "",
        "hollowTip": "按周次看容量",
        "trend": [
            {"key": "sets_total", "label": "总组数", "unit": "组", "dp": 0},
            {"key": "reps_total", "label": "总次数", "unit": "次", "dp": 0},
        ],
        "notes": [
            {"k": "总组数 / 次数", "v": "activities.raw.summarizedExerciseSets 逐项求和（含未识别项）；重量字段为空（maxWeight=0），没有「吨位」，容量只算组数与次数。"},
            {"k": "内容重叠", "v": "两次课动作类别集合的 Jaccard 重叠：≥ 50% 才算同一内容、才比容量；否则判「内容不同 · 不可比」——样例 12-09 名字写力量A 臀腿，实际内容是俯卧撑 / 侧平举，自动拦住。"},
            {"k": "判读规则", "v": "内容相近时看总组数：≥ +10% → 容量提升 · 加量；≤ −10% → 容量下降 · 减量；其间为容量持平（再看次数）。力量课的心率/负荷不代表好坏，只展示不评判。"},
            {"k": "局限", "v": "没有重量与 RPE，强度只能看心率/时长/次数；动作类别按手表分类，细分子动作（弓步 vs 行走弓步）合并到类别；未识别动作占比高时容量口径偏粗。"},
        ],
        "how": {
            "items": [
                {"k": "名称归一", "v": "「W7 周三 力量A 臀腿」去掉 W7 / 周三 → 主题「力量A 臀腿」；力量B 核心、早期未按计划命名的力量课各自成组。"},
                {"k": "结构指纹", "v": "按 raw.summarizedExerciseSets 的动作类别聚合（组数 / 次数 / 时长），不靠趟也不靠公里——每节课的「单元」是动作类别。"},
                {"k": "内容校验", "v": "对比前先算两次动作类别的重叠率（Jaccard ≥ 50% 才算同一内容）：12-09 虽名为力量A 臀腿，内容却是俯卧撑 3 组 / 侧平举 3 组 → 对比时自动判「内容不同 · 不可比」。"},
                {"k": "排除", "v": "不同主题的力量课（力量B 核心等）另立一组；同一主题内的课都会展示在组里，内容差异交给对比时的「内容重叠」规则处理。"},
            ],
            "excluded": excl,
        },
        "sessions": sessions,
    }


def build_all(db_path: Path, today: dt.date | None = None) -> dict:
    today = today or dt.date.today()
    con = sqlite3.connect(str(db_path))
    con.row_factory = sqlite3.Row
    try:
        since = (today - dt.timedelta(days=WINDOW_DAYS)).isoformat()
        daily = _daily_map(con, since, today.isoformat())
        groups, errs = [], []
        for fn in (build_stair, build_steady, build_strength):
            try:
                groups.append(fn(con, daily, today))
            except SystemExit as e:
                errs.append(f"{fn.__name__}: {e}")
    finally:
        con.close()
    if not groups:
        raise SystemExit("没有任何训练组：" + "；".join(errs))
    if errs:
        print("跳过：" + "；".join(errs))
    return {"generated": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "groups": groups}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DEF_DB))
    ap.add_argument("--out", default=str(DEF_OUT))
    ap.add_argument("--tpl", default=str(TPL))
    args = ap.parse_args(argv)
    data = build_all(Path(args.db))
    tpl = Path(args.tpl).read_text(encoding="utf-8")
    assert "__DATA__" in tpl, "模板里没有 __DATA__ 占位符"
    html = tpl.replace("__DATA__", json.dumps(data, ensure_ascii=False))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    info = "，".join(f"{g['id']}({g['n']}次)" for g in data["groups"])
    print(f"写出 {out}（{len(html)} 字节）：{info}")


if __name__ == "__main__":
    main()

# -*- coding: utf-8 -*-
"""同类训练对比：自动找出同一主题的多次训练，并给出可对比的指标与判读。

三种训练类型共用一套框架（对齐单元 → 逐单元对比 → 全组趋势 → 条件 → 判读）：

    stair     爬楼间歇：单元 = 上行趟（lap ele_gain≥28m 且 dur≤300s），输出 = 垂直速度 m/min
    steady    巡航跑  ：单元 = 每公里自动圈（dist≥950m 且非 partial），输出 = 均速 km/h
    strength  力量课  ：单元 = 动作类别（raw.summarizedExerciseSets），看容量与内容重叠

只读本地库、不联网。页面渲染在 `compare.py`，这里只算数据与判读，方便以后给
活动图/原生弹窗复用（`similar_of(aid)`）。

归组口径（与 `docs/同类训练对比设计.md` 一致）：
  · 活动名归一：去掉「城市 - 」「W7 周几」，留下主题（12层 / 8km@E / 力量A 臀腿）
  · 爬楼：主题一致 + 每趟爬升中位数相差 ≤ 25% + 120 天窗口 + 至少 2 趟
  · 巡航跑：主题精确一致（41.8km@E 不会被当成 8km）+ 至少 2 个整公里圈
  · 力量：主题一致 + 至少 2 次课
  · 名字里的 ×N 与实测趟数对不上时，一律按实测结构（laps / 动作组）算
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import re
import sqlite3
import statistics
from collections import Counter, defaultdict
from pathlib import Path

from .exercise import CAT_LABEL as _EX_LABEL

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


class _NoGroup(Exception):
    """这一类型没有可归组的课（不是错误，跳过即可）。"""


def _default_db() -> Path:
    env_home = os.environ.get("GARMIN_HOME")
    home = (Path(env_home).expanduser() if env_home
            else Path(__file__).resolve().parent.parent)
    return home / "data" / "garmin.db"


def _num(v, default: float = 0.0) -> float:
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


def normalize_name(name: str) -> str:
    """活动名去机器部分：城市前缀 / W 周次 / 周几 → 留下主题。"""
    s = re.sub(r"^.*?-\s*", "", name or "")
    s = re.sub(r"W\d+\s*", "", s)
    s = re.sub(r"周[一二三四五六日天]\s*", "", s)
    return re.sub(r"\s+", " ", s).strip()


_norm = normalize_name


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
    out = {}
    for r in con.execute(
            "select date, sleep_score, sleep_total_min, hrv_night, resting_hr "
            "from daily where date >= ? and date <= ?", (since, until)):
        d = dict(zip(r.keys(), r))
        out[str(d.get("date") or "")] = d
    return out


def _fix_dup_weeks(sessions: list[dict]) -> None:
    """同一周有两次（周三+周五）时，周次后面补个星期简写，避免图轴重名。"""
    cnt = Counter(s["week"] for s in sessions)
    for s in sessions:
        if s["week"] and cnt[s["week"]] > 1:
            s["week"] = s["week"] + DOW1[dt.date.fromisoformat(s["date"]).weekday()]


def _md(date: str) -> str:
    return f"{date[5:7]}/{date[8:10]}" if len(date) >= 10 else date


def _md2(date: str) -> str:
    return date[5:].replace("-", "/") if len(date) >= 10 else date


# ============================================================ 1. 爬楼间歇
def _stair_is_up(lap: dict) -> bool:
    return (_num(lap.get("ele_gain")) >= UP_GAIN_MIN
            and 0 < _num(lap.get("dur_s")) <= UP_DUR_MAX)


def _group_stair(con, daily: dict, today: dt.date) -> dict:
    since = (today - dt.timedelta(days=WINDOW_DAYS)).isoformat()
    rows = list(con.execute(
        """select a.activity_id, a.date, a.name, a.type, a.duration_s, a.distance_m,
                  a.ascent, a.avg_hr, a.max_hr, a.load, a.calories, a.raw, d.payload
           from activities a join activity_detail d on d.activity_id = a.activity_id
           where (a.name like '%爬楼%' or a.name like '%楼梯%' or a.name like '%层%'
                  or a.name like '%跑楼%' or a.name like '%stair%')
             and a.date >= ? and a.date <= ? order by a.date, a.start_ts""",
        (since, today.isoformat())))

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
        raise _NoGroup("近期没有爬楼类课程")
    seed = next((it for it in reversed(parsed)
                 if len(it["seq"]) >= 2 and it["topic"]), None)
    if seed is None:
        raise _NoGroup("没有构成间歇结构（≥2 趟）的爬楼课")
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
        raise _NoGroup(f"「{topic}」爬楼间歇只有一次课，暂无可对比的组")

    sessions = []
    for idx, (it, _med) in enumerate(group):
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
        raise _NoGroup("爬楼组不足两次")

    sets_min = min(s["sets"] for s in sessions)
    sets_max = max(s["sets"] for s in sessions)
    gains = [u["gain"] for s in sessions for u in s["units"]]
    gmin, gmax = min(gains), max(gains)
    group_med = statistics.median([s["per_gain"] for s in sessions])
    d0, d1 = sessions[0]["date"], sessions[-1]["date"]
    dows = sorted({s["dow"] for s in sessions}, key=DOW.index)
    excl = []
    for it, med, why in others:
        r = it["row"]
        if why == "few":
            txt = f"只有 {len(it['seq'])} 趟，不构成间歇组"
        elif med:
            txt = (f"每趟中位 {med:.0f} m，比本组（≈{group_med:.0f} m）"
                   f"相差 {abs(med / group_med - 1) * 100:.0f}% → 单位不同，另立一组")
        else:
            txt = f"主题与本组（{topic}）不同 → 另立一组"
        excl.append({"date": _md2(r["date"]), "name": r["name"], "why": txt})
    excl.sort(key=lambda x: x["date"])

    head = (f"{dows[0]} · 爬楼间歇 {topic}" if len(dows) == 1
            else f"爬楼间歇 {topic}")
    return {
        "id": "stair", "kind": "stair",
        "chips": f"爬楼 · {topic}",
        "head": head, "hl": topic,
        "subline": (f"{len(sessions)} 次课 · {_md(d0)} → {_md(d1)} · "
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
            {"k": "局限", "v": "单次数据受睡眠、气温、饮水、手表心率采样影响；建议连续 2–3 次同向变化再下结论。旧课的分圈可能由手表事后补全，与课表标记不一致时按实测结构（每趟爬升）识别；名字里的 ×N 与实测趟数对不上时，一律按实测。"},
        ],
        "how": {
            "items": [
                {"k": "结构指纹",
                 "v": f"每趟爬升 {gmin:.0f}–{gmax:.0f} m（≈ {topic} 楼梯），每趟后跟下楼恢复段；{len(sessions)} 次都是「{sets_min}–{sets_max} 趟 + 恢复」的间歇结构。"},
                {"k": "名称归一",
                 "v": f"活动名去掉 城市 / 周次(W 几) / 周几 → 主题「{topic}」；组内 {len(sessions)} 次主题一致。"},
                {"k": "同星期" if len(dows) == 1 else "分布",
                 "v": (f"{len(sessions)} 次全部落在{dows[0]}，间隔约 7 天 → 命名为「{head}」。"
                       if len(dows) == 1 else
                       f"{len(sessions)} 次分布在 {'、'.join(dows)}，按时间顺序排成一列对比。")},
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


def _group_steady(con, daily: dict, today: dt.date) -> dict:
    since = (today - dt.timedelta(days=WINDOW_DAYS)).isoformat()
    rows = list(con.execute(
        """select a.activity_id, a.date, a.name, a.type, a.duration_s, a.distance_m,
                  a.ascent, a.avg_hr, a.max_hr, a.load, a.calories, a.raw, d.payload
           from activities a left join activity_detail d on d.activity_id = a.activity_id
           where a.name like '%km@E%' and a.date >= ? and a.date <= ?
           order by a.date, a.start_ts""",
        (since, today.isoformat())))
    if not rows:
        raise _NoGroup("近期没有 km@E 巡航课")

    cands = []
    for r in rows:
        nm = normalize_name(r["name"])
        m = re.search(r"(\d+(?:\.\d+)?km@E)", nm)
        cands.append({"row": r, "topic": (m.group(1) if m else None), "nm": nm})
    # 选「出现次数最多的 km@E 主题」做样板组（并列取最近一次更晚的）
    counts = Counter(c["topic"] for c in cands if c["topic"])
    if not counts:
        raise _NoGroup("找不到 km@E 主题")
    lastd = {t: max(c["row"]["date"] for c in cands if c["topic"] == t) for t in counts}
    topic = sorted(counts, key=lambda t: (counts[t], lastd[t]), reverse=True)[0]
    group = [c for c in cands if c["topic"] == topic]
    if len(group) < 2:
        raise _NoGroup(f"{topic} 只有一次课，暂无可对比的组")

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
        raise _NoGroup("巡航跑组不足两次")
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
            "date": _md2(r["date"]), "name": r["name"],
            "why": f"主题是 {tp}（共 {len(rs)} 次），长度与 {topic} 不同 → 另立一组",
        })
    excl.sort(key=lambda x: x["date"])

    return {
        "id": "steady", "kind": "steady",
        "chips": f"轻松跑 · {topic}",
        "head": f"巡航跑 {topic}", "hl": topic,
        "subline": (f"{len(sessions)} 次课 · {_md(d0)} → {_md(d1)} · "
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
            {"k": "局限", "v": "E 配速课偶尔会被跑成加速跑（均配速明显更快、TE 进了 TEMPO）——看 TE / 心率标签就能识别，不当作进步；单次受睡眠、气温、风影响，连续 2–3 次同向再下结论。"},
        ],
        "how": {
            "items": [
                {"k": "名称归一", "v": "活动名去掉 城市 / 周次(W 几) / 周几 → 主题（如 8km@E）；精确匹配，41.8km@E 这类长距离不会被当成 8km。"},
                {"k": "结构指纹", "v": f"每公里一个自动圈（1000 m 整圈）× {sets_min}–{sets_max} 圈 → 按「第 1 公里 → 第 N 公里」对齐；同周两次用周次+星期区分。"},
                {"k": "同主题", "v": f"{len(sessions)} 次全是「{topic}」（{_md(d0)} → {_md(d1)}）→ 一组；其它长度的 E 跑各自成组。"},
                {"k": "排除", "v": "不同长度的 E 跑各自成组，不混进比较；同组里跑超的（公里数更多）会在对比时因公里数不同自动判「结构不同 · 仅看单元均值」。"},
            ],
            "excluded": excl,
        },
        "sessions": sessions,
    }


# ============================================================ 3. 力量课
def _cat_label(cat) -> str:
    if not cat or cat == "UNKNOWN":
        return "未识别动作"
    return CAT_LABEL.get(cat, str(cat))


def _group_strength(con, daily: dict, today: dt.date) -> dict:
    since = (today - dt.timedelta(days=WINDOW_DAYS)).isoformat()
    rows = list(con.execute(
        """select a.activity_id, a.date, a.name, a.type, a.duration_s, a.distance_m,
                  a.ascent, a.avg_hr, a.max_hr, a.load, a.calories, a.raw, d.payload
           from activities a left join activity_detail d on d.activity_id = a.activity_id
           where a.type = 'strength_training' and a.date >= ? and a.date <= ?
           order by a.date, a.start_ts""",
        (since, today.isoformat())))
    if not rows:
        raise _NoGroup("近期没有力量课")
    seed = None
    for r in reversed(rows):
        nm = normalize_name(r["name"])
        if nm and nm != "力量训练":
            seed = nm
            break
    if seed is None:
        raise _NoGroup("找不到可归组的力量课")
    group = [r for r in rows if normalize_name(r["name"]) == seed]
    if len(group) < 2:
        raise _NoGroup(f"力量主题「{seed}」不足两次")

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
        raise _NoGroup("力量组不足两次")

    sets_min = min(s["sets_total"] for s in sessions)
    sets_max = max(s["sets_total"] for s in sessions)
    d0, d1 = sessions[0]["date"], sessions[-1]["date"]
    others = defaultdict(list)
    for r in rows:
        nm = normalize_name(r["name"])
        if nm != seed:
            others[nm or r["name"]].append(r)
    excl = []
    for nm, rs in sorted(others.items(), key=lambda kv: -len(kv[1]))[:4]:
        r = rs[-1]
        excl.append({
            "date": _md2(r["date"]), "name": r["name"],
            "why": f"主题是「{nm}」（共 {len(rs)} 次），与本组「{seed}」不同 → 另成一组",
        })
    excl.sort(key=lambda x: x["date"])

    return {
        "id": "strength", "kind": "strength",
        "chips": f"力量 · {seed}",
        "head": f"{sessions[0]['dow']} · {seed}", "hl": seed,
        "subline": (f"{len(sessions)} 次课 · {_md(d0)} → {_md(d1)} · "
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
            {"k": "内容重叠", "v": "两次课动作类别集合的 Jaccard 重叠：≥ 50% 才算同一内容、才比容量；否则判「内容不同 · 不可比」——名字相同但实际动作构成差很多的课会被自动拦住。"},
            {"k": "判读规则", "v": "内容相近时看总组数：≥ +10% → 容量提升 · 加量；≤ −10% → 容量下降 · 减量；其间为容量持平（再看次数）。力量课的心率/负荷不代表好坏，只展示不评判。"},
            {"k": "局限", "v": "没有重量与 RPE，强度只能看心率/时长/次数；动作类别按手表分类，细分子动作（弓步 vs 行走弓步）合并到类别；未识别动作占比高时容量口径偏粗。"},
        ],
        "how": {
            "items": [
                {"k": "名称归一", "v": f"活动名去掉 周次(W 几) / 周几 → 主题「{seed}」；其它主题的力量课各自成组。"},
                {"k": "结构指纹", "v": "按 raw.summarizedExerciseSets 的动作类别聚合（组数 / 次数 / 时长），不靠趟也不靠公里——每节课的「单元」是动作类别。"},
                {"k": "内容校验", "v": "对比前先算两次动作类别的重叠率（Jaccard ≥ 50% 才算同一内容）：名字相同但内容不同的课会在对比时自动判「内容不同 · 不可比」。"},
                {"k": "排除", "v": "不同主题的力量课另立一组；同一主题内的课都会展示在组里，内容差异交给对比时的「内容重叠」规则处理。"},
            ],
            "excluded": excl,
        },
        "sessions": sessions,
    }


# ============================================================ 入口
def groups(db_path: str | Path | None = None,
           today: dt.date | None = None) -> dict:
    """扫描本地库，返回全部可对比的训练组。

    `{"generated": "YYYY-MM-DD HH:MM", "groups": [...], "errors": [...]}`
    没有可归组的数据时 `groups` 为空、`errors` 说明各类型为什么跳过。
    """
    path = Path(db_path) if db_path else _default_db()
    today = today or dt.date.today()
    if not path.exists():
        return {"generated": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
                "groups": [], "errors": ["数据库不存在"]}
    con = sqlite3.connect(str(path))
    con.row_factory = sqlite3.Row
    try:
        since = (today - dt.timedelta(days=WINDOW_DAYS)).isoformat()
        daily = _daily_map(con, since, today.isoformat())
        out, errs = [], []
        for fn in (_group_stair, _group_steady, _group_strength):
            try:
                out.append(fn(con, daily, today))
            except _NoGroup as e:
                errs.append(str(e))
            except Exception as e:      # noqa: BLE001 - 一类坏了不连累其它类型
                errs.append(f"{type(e).__name__}: {e}")
        return {"generated": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
                "groups": out, "errors": errs}
    finally:
        con.close()


def get_group(gid: str = "", db_path: str | Path | None = None,
              today: dt.date | None = None) -> tuple[dict | None, dict]:
    """按 `g` 取组；`g` 不存在时退回第一组。返回 `(group, data)`。"""
    data = groups(db_path, today)
    gs = data.get("groups") or []
    for g in gs:
        if g.get("id") == gid:
            return g, data
    return (gs[0] if gs else None), data


def find_indexes(g: dict) -> tuple[int, int]:
    """默认对比哪两次：最近一次「结构兼容」的相邻两课（没有就取最后两次）。"""
    S = g.get("sessions") or []
    n = len(S)
    if n < 2:
        return 0, max(0, n - 1)
    for i in range(n - 1, 0, -1):
        for j in range(i - 1, -1, -1):
            if compatible(S[j], S[i], g.get("kind") or ""):
                return j, i
    return max(0, n - 2), n - 1


def session_of(aid: str, db_path: str | Path | None = None) -> dict | None:
    """给定活动 id，返回它所属的对比组与位置（给活动菜单/深链用）。"""
    data = groups(db_path)
    for g in data.get("groups") or []:
        for i, s in enumerate(g.get("sessions") or []):
            if str(s.get("id")) == str(aid):
                a, b = find_indexes(g)
                return {"ok": True, "g": g.get("id"), "index": i, "a": a, "b": b,
                        "head": g.get("head"), "n": g.get("n")}
    return {"ok": False}


# ---- 判读 -----------------------------------------------------------------
def pct(b, a):
    if a is None or b is None or not a:
        return None
    return (float(b) / float(a) - 1) * 100


def eff(s):
    return (s["v"] / s["avg_hr"]) if (s and s.get("v") and s.get("avg_hr")) else None


def names_of(s) -> list[str]:
    return [str(u.get("name") or u.get("n")) for u in (s.get("units") or [])]


def jaccard(a: list[str], b: list[str]) -> float:
    sa, sb = set(a), set(b)
    uni = len(sa | sb)
    return (len(sa & sb) / uni) if uni else 0.0


def compatible(x: dict, y: dict, kind: str) -> bool:
    if kind == "strength":
        return jaccard(names_of(x), names_of(y)) >= 0.5
    return x.get("sets") == y.get("sets")


def _sgn(n, dp: int = 0) -> str:
    v = f"{float(n):.{dp}f}"
    return ("+" if float(n) > 0 else "") + v


def judge_general(A: dict, B: dict, G: dict) -> dict:
    """爬楼 / 巡航跑判读：同单元数才做直接对比。"""
    dv = pct(B.get("v"), A.get("v"))
    dh = (B.get("avg_hr") or 0) - (A.get("avg_hr") or 0)
    dl = pct(B.get("load"), A.get("load"))
    de = pct(eff(B), eff(A))
    same = A.get("sets") == B.get("sets")
    U = G.get("unitName") or "趟"
    W = G.get("speedWord") or "速度"
    pct_txt = "—" if dv is None else (f"{_sgn(dv, 1)}%")
    kind = G.get("kind") or ""

    if not same:
        tag, cls = "结构不同 · 仅看单元均值", "warn"
        s = (f"两次课{U}数不同（{A.get('sets')} vs {B.get('sets')}），总量不可直接比；单元平均"
             f"{G.get('outName') or '输出'} {pct_txt}、平均心率 {_sgn(dh, 0)} bpm，仅作趋势参考。")
    elif dv is not None and dv >= 1.5 and dh <= 0:
        tag, cls = "进步 · 效率提升", "good"
        s = f"同样 {A.get('sets')} {U}，{W}更快且心率不升 —— 在更低的生理成本下完成相同刺激。"
    elif dv is not None and dv >= 1.5 and dh > 0:
        tag, cls = "进步 · 能力提升", "good"
        s = (f"同样 {A.get('sets')} {U}，{W} +{abs(dv):.1f}%，但平均心率高 {abs(dh):.0f} bpm → 强度也更高，"
             f"留意恢复{'（若不是刻意加速，也可能是没压住 E 配速）' if kind == 'steady' else ''}。")
    elif dv is not None and dv <= -1.5 and dh >= 0:
        tag, cls = "退步 · 需恢复", "bad"
        s = (f"同样 {A.get('sets')} {U}，{W}慢了 {abs(dv):.1f}%，心率还没降（{_sgn(dh, 0)} bpm）"
             f"→ 可能疲劳或状态欠佳，先睡够再练。")
    elif dv is not None and dv <= -1.5 and dh < 0:
        tag, cls = "降量 · 主动控强度", "warn"
        s = (f"{W}慢 {abs(dv):.1f}%，但心率低 {abs(dh):.0f} bpm → 更像刻意控强度；"
             f"看同期睡眠 / HRV 再判断。")
    elif dh <= -3:
        tag, cls = "强度下降 · 更轻松", "warn"
        s = (f"{W}基本持平（{pct_txt}），心率低 {abs(dh):.0f} bpm → 同样"
             f"{'配速' if kind == 'steady' else '速度'}更轻松。")
    elif dh >= 3:
        tag, cls = "强度升高 · 更吃力", "warn"
        s = (f"{W}基本持平（{pct_txt}），心率高 {abs(dh):.0f} bpm → 同样"
             f"{'配速' if kind == 'steady' else '速度'}更吃力。")
    else:
        tag, cls = "持平", "flat"
        s = f"同样 {A.get('sets')} {U}，{G.get('outName') or '输出'} {pct_txt}、心率 {_sgn(dh, 0)} bpm → 基本持平。"
    return {"tag": tag, "cls": cls, "text": s, "dv": dv, "dh": dh, "dl": dl,
            "de": de, "same": same}


def _top_cats(s: dict, k: int = 2) -> str:
    us = sorted(s.get("units") or [], key=lambda u: -(u.get("sets") or 0))[:k]
    return " · ".join(f"{u.get('name')} {u.get('sets') or 0}" for u in us)


def judge_strength(A: dict, B: dict) -> dict:
    """力量课判读：先看内容重叠（Jaccard），够才比容量。"""
    j = jaccard(names_of(A), names_of(B))
    d_sets = pct(B.get("sets_total"), A.get("sets_total"))
    d_reps = pct(B.get("reps_total"), A.get("reps_total"))
    if j < 0.5:
        return {
            "tag": "内容不同 · 不可比", "cls": "warn", "overlap": j,
            "dSets": d_sets, "dReps": d_reps,
            "text": (f"两次课的动作构成差异大（重叠 {round(j * 100)}%）：A 以 {_top_cats(A)} 为主，"
                     f"B 以 {_top_cats(B)} 为主 → 不做容量对比，只看时长 / 心率。"),
        }
    if d_sets is not None and d_sets >= 10:
        tag, cls = "容量提升 · 加量", "good"
        tail = "是一次加量课：总量上升了，接下来 48 小时留意恢复（静息心率 / 睡眠）。"
    elif d_sets is not None and d_sets <= -10:
        tag, cls = "容量下降 · 减量", "warn"
        tail = "总量下降，若刻意减量属正常；否则可能是时间被压缩或没练完。"
    else:
        tag, cls = "容量持平", "flat"
        tail = ("组数基本持平" + (f"，次数 {_sgn(d_reps, 1)}%" if d_reps is not None else "") + "。")
    return {
        "tag": tag, "cls": cls, "overlap": j, "dSets": d_sets, "dReps": d_reps,
        "text": (f"动作构成相近（重叠 {round(j * 100)}%）：总组数 {A.get('sets_total')} → "
                 f"{B.get('sets_total')}、总次数 {A.get('reps_total')} → {B.get('reps_total')}、时长 "
                 f"{round((A.get('dur_s') or 0) / 60)} → {round((B.get('dur_s') or 0) / 60)} 分 → {tail}"),
    }


def judge(A: dict, B: dict, G: dict) -> dict:
    if G.get("kind") == "strength":
        return judge_strength(A, B)
    return judge_general(A, B, G)


def cond_line(A: dict, B: dict) -> str:
    a, b = [], []
    if A.get("sleep_score") is not None:
        a.append(f"睡眠 {A['sleep_score']} 分")
    if B.get("sleep_score") is not None:
        b.append(f"睡眠 {B['sleep_score']} 分")
    if A.get("hrv") is not None:
        a.append(f"HRV {A['hrv']}")
    if B.get("hrv") is not None:
        b.append(f"HRV {B['hrv']}")
    if A.get("temp_c") is not None:
        a.append(f"气温 {A['temp_c']}℃")
    if B.get("temp_c") is not None:
        b.append(f"气温 {B['temp_c']}℃")
    if not a:
        return ""
    return f"当次条件｜A：{' · '.join(a)}；B：{' · '.join(b)}。"

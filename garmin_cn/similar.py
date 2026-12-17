# -*- coding: utf-8 -*-
"""同类训练对比：自动找出同一主题的多次训练，并给出可对比的指标与判读。

四种训练类型共用一套框架（对齐单元 → 逐单元对比 → 全组趋势 → 条件 → 判读）：

    stair     爬楼间歇：单元 = 上行趟（lap ele_gain≥28m 且 dur≤300s），输出 = 垂直速度 m/min
    interval  间歇跑  ：单元 = 工作段（laps intensity=ACTIVE；无标注时按课名 N×Mmin/距离匹配），输出 = 均速 km/h
    steady    巡航跑  ：单元 = 每公里自动圈（dist≥950m 且非 partial），输出 = 均速 km/h
    strength  力量课  ：单元 = 动作类别（raw.summarizedExerciseSets），看容量与内容重叠

**一个类型可以有多组**：同类型下的每个主题各自成组（如 8km@E / 10km@E / 力量A 臀腿 / 力量B 核心），
组 id 为 `kind:topic`；旧的 `kind`（stair/steady/strength/interval）由 `get_group` 兜底解析到该类型第一组。

只读本地库、不联网。页面渲染在 `compare.py`，这里只算数据与判读，方便以后给
活动图/原生弹窗复用（`session_of(aid)`）。
"""
from __future__ import annotations

import datetime as dt
import json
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

# 间歇跑课名：`2×10min@T` / `6×800m` / `4×1km@I`（「12层×3」「St24×3」不会命中）
_IV_NAME = re.compile(
    r"(?:(\d+)\s*[×xX*]\s*)?(\d+(?:\.\d+)?)\s*(min|km|m|s)\s*(?:@([A-Za-z]+))?")
_IV_TAGS = ("T", "I", "M", "R")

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


def _head_with_dow(dows: list[str], label: str) -> str:
    return f"{dows[0]} · {label}" if len(dows) == 1 else label


# ============================================================ 1. 爬楼间歇
def _stair_is_up(lap: dict) -> bool:
    return (_num(lap.get("ele_gain")) >= UP_GAIN_MIN
            and 0 < _num(lap.get("dur_s")) <= UP_DUR_MAX)


def _groups_stair(con, daily: dict, today: dt.date) -> list[dict]:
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

    by_topic = defaultdict(list)
    for it in parsed:
        if it["topic"]:
            by_topic[it["topic"]].append(it)

    out = []
    for topic, items in by_topic.items():
        # seed：该主题最近一次 ≥2 趟的课，用来定「每趟爬升」基准
        seed = next((it for it in reversed(items) if len(it["seq"]) >= 2), None)
        if seed is None:
            continue
        seed_med = statistics.median([_num(l.get("ele_gain")) for l, _ in seed["seq"]])

        group, others = [], []
        for it in items:
            med = (statistics.median([_num(l.get("ele_gain")) for l, _ in it["seq"]])
                   if it["seq"] else 0.0)
            if len(it["seq"]) >= 2 and abs(med / seed_med - 1) <= UNIT_TOL:
                group.append((it, med))
            else:
                why = "few" if len(it["seq"]) < 2 else "unit"
                others.append((it, med, why))
        if len(group) < 2:
            continue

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
            continue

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
                txt = "主题与本组不同 → 另立一组"
            excl.append({"date": _md2(r["date"]), "name": r["name"], "why": txt})
        excl.sort(key=lambda x: x["date"])

        head = _head_with_dow(dows, f"爬楼间歇 {topic}")
        out.append({
            "id": f"stair:{topic}", "kind": "stair",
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
            "hollowTip": f"空心点 = {sets_min} 趟课 · 实心点 = {sets_max} 趟课",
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
        })
    if not out:
        raise _NoGroup("没有构成间歇结构（≥2 趟）且可成组的爬楼课")
    return out


# ============================================================ 2. 间歇跑（N×距离/时间）
def _iv_topic_fmt(value: float, unit: str, tag: str) -> str:
    v = int(value) if float(value).is_integer() else value
    return f"{v}{unit}{('@' + tag.upper()) if tag else ''}"


def _iv_work_laps(laps: list, reps, target: float, unit: str, tag: str) -> list:
    """挑出「工作段」lap：有 intensity=ACTIVE 用标注；否则按课名 N×Mmin / N×距离匹配。"""
    clean = [l for l in (laps or []) if not l.get("is_partial")]
    act = [l for l in clean if str(l.get("intensity") or "").upper() == "ACTIVE"]
    if act:
        return act[:reps] if reps else act
    if not reps:
        return []
    if unit in ("min", "s"):
        want = target * (60.0 if unit == "min" else 1.0)
        tol = max(8.0, want * 0.12)
        hit = [l for l in clean if abs(_num(l.get("dur_s")) - want) <= tol]
    else:
        want = target * (1000.0 if unit == "km" else 1.0)
        tol = max(40.0, want * 0.12)
        hit = [l for l in clean if abs(_num(l.get("dist_m")) - want) <= tol]
    return hit[:reps]


def _groups_interval(con, daily: dict, today: dt.date) -> list[dict]:
    since = (today - dt.timedelta(days=WINDOW_DAYS)).isoformat()
    rows = list(con.execute(
        """select a.activity_id, a.date, a.name, a.type, a.duration_s, a.distance_m,
                  a.ascent, a.avg_hr, a.max_hr, a.load, a.calories, a.raw, d.payload
           from activities a join activity_detail d on d.activity_id = a.activity_id
           where a.date >= ? and a.date <= ?
             and (a.name like '%×%' or lower(a.name) like '%x%'
                  or a.name like '%@T%' or a.name like '%@I%'
                  or a.name like '%@M%' or a.name like '%@R%'
                  or lower(a.name) like '%interval%')
           order by a.date, a.start_ts""",
        (since, today.isoformat())))

    cands = []
    for r in rows:
        nm = normalize_name(r["name"])
        m = _IV_NAME.search(nm)
        if not m:
            continue
        reps = int(m.group(1)) if m.group(1) else None
        target = float(m.group(2))
        unit = m.group(3)
        tag = (m.group(4) or "").upper()
        # 必须带「×N」或是 T/I/M/R 强度课；E 配速（8km@E）归 steady，不进这里
        if reps is None and tag not in _IV_TAGS:
            continue
        if reps is not None and reps < 2:
            continue
        if unit in ("m", "km") and not (0.1 <= target <= 10):
            continue
        if unit in ("min", "s") and not (0.5 <= target <= 60):
            continue
        cands.append({"row": r, "nm": nm, "topic": _iv_topic_fmt(target, unit, tag),
                      "reps": reps, "target": target, "unit": unit, "tag": tag})
    if not cands:
        raise _NoGroup("近期没有间歇跑课程（N×距离/时间@强度）")

    by_topic = defaultdict(list)
    for c in cands:
        by_topic[c["topic"]].append(c)

    out = []
    for topic, items in by_topic.items():
        sessions, others = [], []
        idx = 0
        for c in items:
            r = c["row"]
            p = json.loads(r["payload"] or "{}")
            raw = json.loads(r["raw"] or "{}")
            work = _iv_work_laps(p.get("laps") or [], c["reps"], c["target"],
                                 c["unit"], c["tag"])
            if len(work) < 2:
                others.append((c, f"只识别出 {len(work)} 个工作段，不构成间歇"))
                continue
            idx += 1
            s = _common(r, raw, p, daily)
            units = []
            for n, l in enumerate(work, 1):
                dur = _num(l.get("dur_s"))
                dist = _num(l.get("dist_m"))
                pace = l.get("pace_s")
                if pace is None and dur > 0 and dist > 0:
                    pace = round(dur / (dist / 1000.0))
                units.append({
                    "n": n,
                    "pace": round(_num(pace)) if pace is not None else None,
                    "dur": round(dur, 0),
                    "dist_km": round(dist / 1000.0, 2),
                    "hr": _opt(l.get("hr_avg"), 0), "hrmax": _opt(l.get("hr_max"), 0),
                    "cad": _opt(l.get("cad"), 1), "stride": _opt(l.get("stride"), 1),
                    "pwr": _opt(l.get("pwr_avg"), 0), "gain": _opt(l.get("ele_gain"), 0),
                })
            work_dur = sum(u["dur"] for u in units)
            work_dist = sum(u["dist_km"] for u in units) * 1000.0
            pace_course = (round(work_dur / (work_dist / 1000.0))
                           if work_dist > 0 and work_dur > 0 else None)
            hrs = [u["hr"] for u in units if u["hr"] is not None]
            hrmaxs = [u["hrmax"] for u in units if u["hrmax"] is not None]
            cads = [u["cad"] for u in units if u["cad"]]
            s.update({
                "week": s["week"] or f"第 {idx} 次",
                "short": c["nm"] or f"{len(units)}×{topic}",
                "sets": len(units), "units": units,
                "dist_km": round(work_dist / 1000.0, 2) if work_dist > 0 else None,
                "work_dur": round(work_dur, 1),
                "work_dist": round(work_dist, 1),
                "pace": int(pace_course) if pace_course else None,
                "cad": round(statistics.mean(cads)) if cads else None,
                "hr_work": round(statistics.mean(hrs)) if hrs else None,
                "hrmax_work": max(hrmaxs) if hrmaxs else None,
            })
            # 间歇课看「工作段」心率：热身/冷身会把整课均心率冲淡
            s["avg_hr"] = s["hr_work"] if s["hr_work"] is not None else s.get("avg_hr")
            s["max_hr"] = s["hrmax_work"] if s["hrmax_work"] is not None else s.get("max_hr")
            s["v"] = (round(work_dist / work_dur * 3.6, 2)
                      if work_dur > 0 and work_dist > 0 else None)
            sessions.append(s)
        if len(sessions) < 2:
            continue
        sessions.sort(key=lambda s: s["date"])
        _fix_dup_weeks(sessions)

        sets_min = min(s["sets"] for s in sessions)
        sets_max = max(s["sets"] for s in sessions)
        d0, d1 = sessions[0]["date"], sessions[-1]["date"]
        dows = sorted({s["dow"] for s in sessions}, key=DOW.index)
        excl = sorted(
            ({"date": _md2(c["row"]["date"]), "name": c["row"]["name"], "why": why}
             for c, why in others), key=lambda x: x["date"])
        head = _head_with_dow(dows, f"间歇跑 {topic}")
        out.append({
            "id": f"interval:{topic}", "kind": "interval",
            "chips": f"间歇跑 · {topic}",
            "head": head, "hl": topic,
            "subline": (f"{len(sessions)} 次课 · {_md(d0)} → {_md(d1)} · "
                        f"每次 {sets_min}–{sets_max} 段 · 工作段 {topic} · 热身/恢复/冷身不计"),
            "n": len(sessions),
            "unitName": "段", "outName": "速度", "speedWord": "速度",
            "axisTpl": "第{n}段",
            "metrics": ["pace", "hr", "hrmax", "dur", "cad", "stride", "pwr"],
            "metric_default": "pace",
            "metric_hints": {
                "pace": "工作段每公里用时（越低越快）",
                "hr": "工作段平均心率：看趋势，不追单点",
                "hrmax": "工作段最高心率，反映最吃力处",
                "dur": "工作段用时（秒）",
                "cad": "工作段平均步频，约 185–195",
                "stride": "步幅 = 速度 ÷ 步频，变大不一定好，要看配速",
                "pwr": "工作段平均功率（需手表支持跑步功率）",
            },
            "focusHint": "按工作段（间歇段）对齐：同序比较每段配速 / 心率 / 步频——同一段序的纵向差就是同强度下的效率差。热身、恢复与冷身不计入单元；段数不同只比单元均值。",
            "scatter": "工作段均速 km/h", "scatterYAxis": "v",
            "scatterTip": "越靠左上 = 用更低心率跑出更高段均速",
            "hollowTip": f"空心点 = {sets_min} 段课 · 实心点 = {sets_max} 段课",
            "trend": [
                {"key": "v", "label": "工作段均速", "unit": "km/h", "dp": 1},
                {"key": "avg_hr", "label": "工作段均心率", "unit": "bpm", "dp": 0},
            ],
            "notes": [
                {"k": "工作段", "v": "只取间歇的工作段（手表标 ACTIVE 的圈；没标强度时按课名 N×Mmin / N×距离匹配目标时长/距离的圈，取前 N 个）。热身 / 恢复 / 冷身不计入单元，也不进均心率与均速。"},
                {"k": "段均配速", "v": "工作段总距离 ÷ 工作段总用时；段均速 = 工作段总距离 ÷ 工作段总用时（km/h）。"},
                {"k": "判读规则", "v": "段数相同才做「同样 N 段」直接对比：配速更快（速度 ≥ +1.5%）且心率不升 → 进步·效率提升；更快但心率升 → 能力提升；更慢且心率升 → 退步；其余按心率 / 负荷变化给强度提示。段数不同（如 2×10min vs 4×10min）只给单元均值作趋势参考。"},
                {"k": "局限", "v": "间歇强度高，单段心率受起步延迟与恢复影响较大；看整组趋势与工作段均值，不追单段。部分课的圈没有强度标记，按课名匹配目标时长可能把同长的冷身圈算进来（取前 N 个已尽量避开）。"},
            ],
            "how": {
                "items": [
                    {"k": "名称归一", "v": "活动名去掉 城市 / 周次(W 几) / 周几 → 主题（如 2×10min@T → 10min@T）；同一工作段时长+强度归一组，2× 与 4× 段数差异交给对比时的「结构不同」规则处理。"},
                    {"k": "结构指纹", "v": f"每个工作段一个圈：优先取 intensity=ACTIVE 的分圈；无标注时按课名 N×Mmin/@T 或 N×距离 匹配目标时长/距离的圈，取前 N 个。{len(sessions)} 次每次 {sets_min}–{sets_max} 段。"},
                    {"k": "对齐方式", "v": "按「第 1 段 → 第 N 段」同序对齐；热身、恢复、冷身段不参与比较。"},
                    {"k": "限制", "v": "同主题但段数不同的课（如 2×10min vs 4×10min）不会被踢出组，但对比时因段数不同自动判「结构不同 · 仅看单元均值」。"},
                ],
                "excluded": excl,
            },
            "sessions": sessions,
        })
    if not out:
        raise _NoGroup("间歇跑课不足两次，暂无可对比的组")
    return out


# ============================================================ 3. 巡航跑 km@E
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


def _groups_steady(con, daily: dict, today: dt.date) -> list[dict]:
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
        if m:
            cands.append({"row": r, "topic": m.group(1)})
    if not cands:
        raise _NoGroup("找不到 km@E 主题")

    by_topic = defaultdict(list)
    for c in cands:
        by_topic[c["topic"]].append(c)

    out = []
    for topic, items in by_topic.items():
        sessions, others = [], []
        idx = 0
        for c in items:
            r = c["row"]
            p = json.loads(r["payload"] or "{}")
            raw = json.loads(r["raw"] or "{}")
            units = _steady_units(p.get("laps") or [])
            if not units:
                others.append((r, "没有整公里自动圈（只有尾段 / 缺分圈），未计入"))
                continue
            idx += 1
            s = _common(r, raw, p, daily)
            km = _num(r["distance_m"]) / 1000.0
            dur_s = _num(r["duration_s"])
            pace_course = round(dur_s / km) if km > 0 else None
            avg_spd = raw.get("averageSpeed")
            gap_spd = raw.get("avgGradeAdjustedSpeed")
            cads = [u["cad"] for u in units if u["cad"]]
            s.update({
                "week": s["week"] or f"第 {idx} 次",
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
            continue
        sessions.sort(key=lambda s: s["date"])
        _fix_dup_weeks(sessions)

        sets_min = min(s["sets"] for s in sessions)
        sets_max = max(s["sets"] for s in sessions)
        d0, d1 = sessions[0]["date"], sessions[-1]["date"]
        dows = sorted({s["dow"] for s in sessions}, key=DOW.index)
        excl = sorted(
            ({"date": _md2(r["date"]), "name": r["name"], "why": why}
             for r, why in others), key=lambda x: x["date"])
        head = _head_with_dow(dows, f"巡航跑 {topic}")
        out.append({
            "id": f"steady:{topic}", "kind": "steady",
            "chips": f"轻松跑 · {topic}",
            "head": head, "hl": topic,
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
                    {"k": "名称归一", "v": "活动名去掉 城市 / 周次(W 几) / 周几 → 主题（如 8km@E）；精确匹配，8km 与 10km / 41.8km 各自成组，不会互相当成同一课。"},
                    {"k": "结构指纹", "v": f"每公里一个自动圈（1000 m 整圈）× {sets_min}–{sets_max} 圈 → 按「第 1 公里 → 第 N 公里」对齐；同周两次用周次+星期区分。"},
                    {"k": "同主题", "v": f"{len(sessions)} 次全是「{topic}」（{_md(d0)} → {_md(d1)}）→ 一组；其它长度的 E 跑各自成组。"},
                    {"k": "排除", "v": "不同长度的 E 跑各自成组（顶部可切换），不混进本组；同组里跑超的（公里数更多）会在对比时因公里数不同自动判「结构不同 · 仅看单元均值」。"},
                ],
                "excluded": excl,
            },
            "sessions": sessions,
        })
    if not out:
        raise _NoGroup("巡航跑课不足两次，暂无可对比的组")
    return out


# ============================================================ 4. 力量课
def _cat_label(cat) -> str:
    if not cat or cat == "UNKNOWN":
        return "未识别动作"
    return CAT_LABEL.get(cat, str(cat))


def _groups_strength(con, daily: dict, today: dt.date) -> list[dict]:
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

    by_name = defaultdict(list)
    for r in rows:
        nm = normalize_name(r["name"])
        if nm and nm != "力量训练":
            by_name[nm].append(r)

    out = []
    for seed, items in by_name.items():
        if len(items) < 2:
            continue
        sessions = []
        for idx, r in enumerate(items):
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
            continue

        sets_min = min(s["sets_total"] for s in sessions)
        sets_max = max(s["sets_total"] for s in sessions)
        d0, d1 = sessions[0]["date"], sessions[-1]["date"]
        dows = sorted({s["dow"] for s in sessions}, key=DOW.index)
        head = _head_with_dow(dows, seed)
        out.append({
            "id": f"strength:{seed}", "kind": "strength",
            "chips": f"力量 · {seed}",
            "head": head, "hl": seed,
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
                    {"k": "排除", "v": "不同主题的力量课各自成组（顶部可切换）；同一主题内的课都会展示在组里，内容差异交给对比时的「内容重叠」规则处理。"},
                ],
                "excluded": [],
            },
            "sessions": sessions,
        })
    if not out:
        raise _NoGroup("力量课不足两次，暂无可对比的组")
    return out


# ============================================================ 入口
def groups(db_path: str | Path | None = None,
           today: dt.date | None = None) -> dict:
    """扫描本地库，返回全部可对比的训练组（同类型多组各自列出，按最近一次课倒序）。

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
        for fn in (_groups_stair, _groups_interval, _groups_steady, _groups_strength):
            try:
                out.extend(fn(con, daily, today) or [])
            except _NoGroup as e:
                errs.append(str(e))
            except Exception as e:      # noqa: BLE001 - 一类坏了不连累其它类型
                errs.append(f"{type(e).__name__}: {e}")
        # 最近练的组排前面；同日按课次数、id 兜底保持稳定
        out.sort(key=lambda g: (g["sessions"][-1]["date"], g["n"], g["id"]), reverse=True)
        return {"generated": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
                "groups": out, "errors": errs}
    finally:
        con.close()


def resolve_group(gid: str, gs: list[dict]) -> dict | None:
    """`g` 解析：先精确匹配 id（`kind:topic`），再按 kind 找第一组，最后回退第一组。"""
    if gid:
        for g in gs:
            if g.get("id") == gid:
                return g
        for g in gs:
            if g.get("kind") == gid or str(g.get("id") or "").split(":")[0] == gid:
                return g
    return gs[0] if gs else None


def get_group(gid: str = "", db_path: str | Path | None = None,
              today: dt.date | None = None) -> tuple[dict | None, dict]:
    """按 `g` 取组；`g` 不存在时回退到第一组。返回 `(group, data)`。"""
    data = groups(db_path, today)
    gs = data.get("groups") or []
    return resolve_group(gid, gs), data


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
    """爬楼 / 巡航跑 / 间歇跑判读：同单元数才做直接对比。"""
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

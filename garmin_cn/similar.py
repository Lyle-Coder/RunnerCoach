# -*- coding: utf-8 -*-
"""同类训练对比：自动发现「结构相似」的训练建议组，并提供对比指标与判读。

四种训练类型共用一套框架（对齐单元 → 逐单元对比 → 全组趋势 → 条件 → 判读）：

    stair     爬楼间歇：单元 = 上行趟（lap ele_gain≥28m 且 dur≤300s），输出 = 垂直速度 m/min
    interval  间歇跑  ：单元 = 工作段（laps intensity=ACTIVE；无标注时按课名 N×Mmin/距离匹配），输出 = 均速 km/h
    steady    巡航跑  ：单元 = 每公里自动圈（dist≥950m 且非 partial），输出 = 均速 km/h
    strength  力量课  ：单元 = 动作类别（raw.summarizedExerciseSets），看容量与内容重叠

两层数据：
  1. **自动建议组** `groups()`：按结构指纹聚类，**不看活动名称、不按距离拆组**
     - 爬楼：每趟爬升中位档（±25%）一簇（`stair:g45m`）
     - 间歇跑：工作段时长/距离 + 强度标签一簇（`interval:10min@T` / `interval:800m`）
     - 巡航跑：≥3 个整公里自动圈、非间歇/非爬楼一簇；≥25 km 的长距离另出一簇
       （`steady:e` / `steady:long`），不再把 8km/10km/12km 拆成多组
     - 力量课：动作类别集合 Jaccard ≥ 50% 聚成一簇（`strength:LUNGE-SQUAT`），
       同内容不同名字能归到一起、同名字不同内容自动分开
  2. **用户对比组**（`comparegroups.py` 存 json）：用户从历史活动里自己挑成员、起名；
     `build_user_group()` 用同一套 per-activity 会话构建器产出对比页数据。

只读本地库、不联网。页面渲染在 `compare.py`；写操作在 `compareact.py`。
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
RUN_TYPES = ("running", "trail_running", "treadmill_running")

KIND_LABEL = {
    "stair": "爬楼间歇",
    "interval": "间歇跑",
    "steady": "巡航跑",
    "strength": "力量训练",
}
KIND_UNIT = {"stair": "趟", "interval": "段", "steady": "公里", "strength": "动作"}

# 爬楼：一趟 12 层约 44–48 m 爬升，阈值取一半多；时长上限排除「连续爬」
UP_GAIN_MIN = 28.0
UP_DUR_MAX = 300.0
UNIT_TOL = 0.25
# 巡跑：整公里自动圈判定
KM_MIN_M = 950.0
STEADY_MIN_KM = 3.0       # 自动建议至少 3 个整公里圈，避免把短冲刺当巡航
LONG_KM = 25.0            # 长距离另出建议组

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
    """活动名去机器部分：城市前缀 / W 周次 / 周几 → 留下主题（只用于显示，不用于匹配）。"""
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


def _nonzero_weeks(sessions: list[dict]) -> None:
    """给没有 W 周次的课补「第 N 次」占位，保证图轴/下拉有标签。"""
    for i, s in enumerate(sessions):
        if not s.get("week"):
            s["week"] = f"第 {i + 1} 次"


# ============================================================ per-activity 会话构建
def _enrich(row) -> dict:
    d = dict(zip(row.keys(), row))
    d["p"] = {}
    d["raw_d"] = {}
    try:
        d["p"] = json.loads(d.get("payload") or "{}") if d.get("payload") else {}
    except ValueError:
        d["p"] = {}
    try:
        d["raw_d"] = json.loads(d.get("raw") or "{}") if d.get("raw") else {}
    except ValueError:
        d["raw_d"] = {}
    return d


_ROW_COLS = """a.activity_id, a.date, a.start_ts, a.name, a.type, a.duration_s,
               a.distance_m, a.ascent, a.avg_hr, a.max_hr, a.load, a.calories,
               a.raw, d.payload"""


def _load_rows(con, since: str, until: str) -> list[dict]:
    out = []
    for r in con.execute(
            f"select {_ROW_COLS} from activities a "
            "left join activity_detail d on d.activity_id = a.activity_id "
            "where a.date >= ? and a.date <= ? order by a.date, a.start_ts",
            (since, until)):
        out.append(_enrich(r))
    return out


def _load_rows_by_ids(con, aids: list[str]) -> dict:
    ids = [str(a) for a in aids if str(a).strip()]
    if not ids:
        return {}
    marks = ",".join("?" for _ in ids)
    out = {}
    for r in con.execute(
            f"select {_ROW_COLS} from activities a "
            "left join activity_detail d on d.activity_id = a.activity_id "
            f"where a.activity_id in ({marks})", ids):
        d = _enrich(r)
        out[str(d["activity_id"])] = d
    return out


def _load_rows_map(con, since: str, until: str) -> dict:
    return {r["activity_id"]: r for r in _load_rows(con, since, until)}


# ---- 1. 爬楼 ---------------------------------------------------------------
def _stair_is_up(lap: dict) -> bool:
    return (_num(lap.get("ele_gain")) >= UP_GAIN_MIN
            and 0 < _num(lap.get("dur_s")) <= UP_DUR_MAX)


def _stair_seq(laps) -> list:
    laps = laps or []
    seq = []
    for i, l in enumerate(laps):
        if _stair_is_up(l):
            nxt = laps[i + 1] if i + 1 < len(laps) else {}
            rest = {} if (nxt and _stair_is_up(nxt)) else (nxt or {})
            seq.append((l, rest))
    return seq


def build_stair(r: dict, daily: dict, idx: int = 0):
    """从一条活动构造爬楼间歇会话数据；没有上行趟返回 None。"""
    p = r.get("p") or {}
    seq = _stair_seq(p.get("laps") or [])
    if not seq:
        return None
    s = _common(r, r.get("raw_d") or {}, p, daily)
    laps = []
    for n, (u, rt) in enumerate(seq, 1):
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
    s.update({
        "week": s["week"] or f"第 {idx + 1} 次",
        "short": (f"{sets} 趟 · 每趟{gain:.0f}m" if sets else ""),
        "sets": sets, "units": laps,
        "work_dur": work_dur, "work_gain": work_gain,
        "per_gain": round(work_gain / sets, 1) if sets else None,
        "v": round(work_gain / (work_dur / 60.0), 2) if work_dur else None,
        "front_v": round(front, 2) if front else None,
        "back_v": round(back, 2) if back else None,
        "decay": round(back / front, 3) if (front and back) else None,
        "gain_med": round(statistics.median([x["gain"] for x in laps]), 1),
    })
    return s


# ---- 2. 间歇跑 -------------------------------------------------------------
def _iv_topic_fmt(value: float, unit: str, tag: str) -> str:
    v = int(value) if float(value).is_integer() else value
    return f"{v}{unit}{('@' + tag.upper()) if tag else ''}"


def _parse_iv_name(name: str):
    """课名解析：`2×10min@T` → reps=2, target=10, unit=min, tag=T, topic=10min@T。

    必须有「×N」或 @T/I/M/R 强度标签；`8km@E`（巡航）与 `12层×3`（爬楼）不会命中。
    """
    nm = normalize_name(name)
    m = _IV_NAME.search(nm)
    if not m:
        return None
    reps = int(m.group(1)) if m.group(1) else None
    target = float(m.group(2))
    unit = m.group(3)
    tag = (m.group(4) or "").upper()
    if reps is None and tag not in _IV_TAGS:
        return None
    if reps is not None and reps < 2:
        return None
    if unit in ("m", "km") and not (0.1 <= target <= 10):
        return None
    if unit in ("min", "s") and not (0.5 <= target <= 60):
        return None
    return {"reps": reps, "target": target, "unit": unit, "tag": tag,
            "nm": nm, "topic": _iv_topic_fmt(target, unit, tag)}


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


def _interval_spec(name: str, laps) -> dict | None:
    """识别间歇跑结构：优先课名 N×Mmin/距离；否则退化到 laps 的 ACTIVE 标注。"""
    laps = laps or []
    parsed = _parse_iv_name(name)
    if parsed:
        work = _iv_work_laps(laps, parsed["reps"], parsed["target"],
                             parsed["unit"], parsed["tag"])
        if work:
            return {**parsed, "laps": work}
    act = [l for l in laps
           if str(l.get("intensity") or "").upper() == "ACTIVE"
           and not l.get("is_partial")]
    if len(act) < 2:
        return None
    # 普通 E 跑/长距离的自动公里圈也常整条标 ACTIVE —— 必须有「非 ACTIVE」的
    # 分圈标注（热身/恢复/冷身）才当作结构化间歇课，否则会把 8km@E 误当间歇。
    labels = [str(l.get("intensity") or "").upper() for l in laps if l.get("intensity")]
    if not any(x and x != "ACTIVE" for x in labels):
        return None
    # 工作段时长（或距离）要相对一致，避免把自由跑的圈当工作段
    durs = [_num(l.get("dur_s")) for l in act if _num(l.get("dur_s")) > 0]
    if durs and max(durs) / max(1.0, min(durs)) > 1.35:
        return None
    # 无课名格式（或课名对不上）：直接用强度标注，按时长/距离中位数归类
    tag = ""
    mm = re.search(r"@([A-Za-z])", name or "")
    if mm and mm.group(1).upper() in _IV_TAGS:
        tag = mm.group(1).upper()
    durs = [_num(l.get("dur_s")) for l in act if _num(l.get("dur_s")) > 0]
    if durs and statistics.median(durs) >= 60:
        target = round(statistics.median(durs) / 60.0, 1)
        unit = "min"
    else:
        dists = [_num(l.get("dist_m")) for l in act if _num(l.get("dist_m")) > 0]
        if not dists:
            return None
        med = statistics.median(dists)
        if med >= 950:
            target, unit = round(med / 1000.0, 1), "km"
        else:
            target, unit = round(med / 10.0) * 10.0, "m"
    return {"reps": len(act), "target": target, "unit": unit, "tag": tag,
            "nm": normalize_name(name), "topic": _iv_topic_fmt(target, unit, tag),
            "laps": act}


def build_interval(r: dict, daily: dict, idx: int = 0):
    """从一条活动构造间歇跑会话数据；工作段 <1 返回 None。"""
    p = r.get("p") or {}
    spec = _interval_spec(r["name"], p.get("laps") or [])
    if not spec:
        return None
    work = spec["laps"]
    if not work:
        return None
    s = _common(r, r.get("raw_d") or {}, p, daily)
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
    short = spec["nm"] if spec["nm"] and spec["nm"] != "跑步" else f"{len(units)}×{spec['topic']}"
    s.update({
        "week": s["week"] or f"第 {idx + 1} 次",
        "short": short,
        "sets": len(units), "units": units,
        "dist_km": round(work_dist / 1000.0, 2) if work_dist > 0 else None,
        "work_dur": round(work_dur, 1),
        "work_dist": round(work_dist, 1),
        "pace": int(pace_course) if pace_course else None,
        "cad": round(statistics.mean(cads)) if cads else None,
        "hr_work": round(statistics.mean(hrs)) if hrs else None,
        "hrmax_work": max(hrmaxs) if hrmaxs else None,
        "iv_topic": spec["topic"],
    })
    # 间歇课看「工作段」心率：热身/冷身会把整课均心率冲淡
    s["avg_hr"] = s["hr_work"] if s["hr_work"] is not None else s.get("avg_hr")
    s["max_hr"] = s["hrmax_work"] if s["hrmax_work"] is not None else s.get("max_hr")
    s["v"] = (round(work_dist / work_dur * 3.6, 2)
              if work_dur > 0 and work_dist > 0 else None)
    return s


# ---- 3. 巡航跑 -------------------------------------------------------------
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


def build_steady(r: dict, daily: dict, idx: int = 0):
    """从一条活动构造巡航跑会话数据；没有整公里自动圈返回 None。"""
    p = r.get("p") or {}
    units = _steady_units(p.get("laps") or [])
    if not units:
        return None
    s = _common(r, r.get("raw_d") or {}, p, daily)
    raw = r.get("raw_d") or {}
    km = _num(r["distance_m"]) / 1000.0
    dur_s = _num(r["duration_s"])
    pace_course = round(dur_s / km) if km > 0 else None
    avg_spd = raw.get("averageSpeed")
    gap_spd = raw.get("avgGradeAdjustedSpeed")
    cads = [u["cad"] for u in units if u["cad"]]
    nm = normalize_name(r["name"])
    short = nm if nm and nm not in ("跑步", "跑步机", "越野跑") else f"{len(units)} km"
    s.update({
        "week": s["week"] or f"第 {idx + 1} 次",
        "short": short,
        "sets": len(units), "units": units,
        "dist_km": round(km, 1),
        "pace": int(pace_course) if pace_course else (round(1000 / avg_spd) if avg_spd else None),
        "gap": round(1000 / gap_spd) if gap_spd else None,
        "cad": round(statistics.mean(cads)) if cads else None,
    })
    s["v"] = round(3600.0 / s["pace"], 2) if s["pace"] else None  # 判定输出：均速 km/h
    return s


# ---- 4. 力量课 -------------------------------------------------------------
def _cat_label(cat) -> str:
    if not cat or cat == "UNKNOWN":
        return "未识别动作"
    return CAT_LABEL.get(cat, str(cat))


def build_strength(r: dict, daily: dict, idx: int = 0):
    """从一条力量活动构造会话数据；没有动作组返回 None。"""
    raw = r.get("raw_d") or {}
    p = r.get("p") or {}
    s = _common(r, raw, p, daily)
    ss = raw.get("summarizedExerciseSets") or []
    agg = {}
    for it in ss:
        cat = it.get("category") or "UNKNOWN"
        a = agg.setdefault(cat, {"sets": 0, "reps": 0, "dur_ms": 0.0})
        a["sets"] += int(_num(it.get("sets")))
        a["reps"] += int(_num(it.get("reps")))
        a["dur_ms"] += _num(it.get("duration"))
    if not agg:
        return None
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
    return s


_SESSION_BUILDERS = {
    "stair": build_stair,
    "interval": build_interval,
    "steady": build_steady,
    "strength": build_strength,
}


def _kind_meta(kind: str) -> dict:
    """每种对比类型共用的展示/口径字段（不含成员与命名）。返回新 dict。"""
    if kind == "stair":
        return {
            "unitName": "趟", "outName": "垂直速度", "speedWord": "垂直速度",
            "axisTpl": "第{n}趟",
            "metrics": ["v", "dur", "hr", "hrmax", "pwr", "cad"], "metric_default": "v",
            "focusHint": "垂直速度 = 单趟爬升 ÷ 单趟用时 × 60。同趟序对齐后，两条线的垂直距离就是「同疲劳下的效率差」。",
            "scatter": "趟均垂直速度 m/min", "scatterYAxis": "v",
            "scatterTip": "越靠左上 = 用更低心率跑出更高垂直速度",
            "hollowTip": "空心点 = 较少趟的课 · 实心点 = 较多趟的课",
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
        }
    if kind == "interval":
        return {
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
            "hollowTip": "空心点 = 较少段的课 · 实心点 = 较多段的课",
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
        }
    if kind == "steady":
        return {
            "unitName": "公里", "outName": "速度", "speedWord": "速度",
            "axisTpl": "第{n}km",
            "metrics": ["pace", "hr", "hrmax", "cad", "stride", "pwr"],
            "metric_default": "pace",
            "focusHint": "按每公里自动圈对齐：同一公里序上比配速 / 心率 / 步频——同一位置的纵向差就是同路段的效率差。尾段不足 1 km 的零头不计入单元。",
            "scatter": "均速 km/h", "scatterYAxis": "v",
            "scatterTip": "越靠左上 = 用更低心率跑出更高均速",
            "hollowTip": "空心点 = 较少公里的课 · 实心点 = 较多公里的课",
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
        }
    if kind == "strength":
        return {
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
        }
    return {}


def _hollow_tip(kind: str, sets_min: int, sets_max: int) -> str:
    unit = KIND_UNIT.get(kind) or "单元"
    if kind == "strength":
        return "按周次看容量"
    if sets_min == sets_max:
        return f"每次都是 {sets_min} {unit}"
    return f"空心点 = {sets_min} {unit} 的课 · 实心点 = {sets_max} {unit} 的课"


# ============================================================ 自动建议组
def _cluster_by_tol(items: list[dict], key: str, tol: float = UNIT_TOL) -> list[list[dict]]:
    """按数值档聚类（±tol）：先按最近时间倒序，依次并入最接近的簇。"""
    out: list[dict] = []
    for it in sorted(items, key=lambda x: x["row"]["date"], reverse=True):
        v = it[key]
        hit = None
        for cl in out:
            if abs(v / cl["med"] - 1) <= tol:
                hit = cl
                break
        if hit is None:
            out.append({"med": v, "items": [it]})
        else:
            hit["items"].append(it)
    return out


def _suggest_stair(rows: list[dict], daily: dict) -> list[dict]:
    cands = []
    for r in rows:
        seq = _stair_seq((r.get("p") or {}).get("laps") or [])
        if not seq:
            continue
        med = statistics.median([_num(l.get("ele_gain")) for l, _ in seq])
        cands.append({"row": r, "seq": seq, "med": med})
    if not cands:
        raise _NoGroup("近期没有爬楼间歇结构（每趟爬升 ≥ 28 m 且 ≤ 300 s）")

    out = []
    for cl in _cluster_by_tol(cands, "med"):
        group = [c for c in cl["items"] if len(c["seq"]) >= 2]
        if len(group) < 2:
            continue
        sessions = []
        for idx, c in enumerate(sorted(group, key=lambda x: x["row"]["date"])):
            s = build_stair(c["row"], daily, idx)
            if s:
                sessions.append(s)
        if len(sessions) < 2:
            continue
        sets_min = min(s["sets"] for s in sessions)
        sets_max = max(s["sets"] for s in sessions)
        gains = [u["gain"] for s in sessions for u in s["units"]]
        gmin, gmax = min(gains), max(gains)
        group_med = statistics.median([s["per_gain"] for s in sessions])
        d0, d1 = sessions[0]["date"], sessions[-1]["date"]
        dows = sorted({s["dow"] for s in sessions}, key=DOW.index)
        med_label = int(round(group_med / 5.0) * 5.0)
        head = _head_with_dow(dows, f"爬楼间歇（每趟≈{med_label} m）")
        excl = [{"date": _md2(c["row"]["date"]), "name": c["row"]["name"],
                 "why": f"只有 {len(c['seq'])} 趟，不构成间歇组"}
                for c in cl["items"] if len(c["seq"]) < 2]
        excl.sort(key=lambda x: x["date"])
        g = _kind_meta("stair")
        g.update({
            "id": f"stair:g{med_label}m", "kind": "stair",
            "chips": f"爬楼 · 每趟≈{med_label}m",
            "head": head, "hl": "",
            "subline": (f"{len(sessions)} 次课 · {_md(d0)} → {_md(d1)} · "
                        f"每次 {sets_min}–{sets_max} 趟 · 每趟约 {gmin:.0f}–{gmax:.0f} m 爬升 · 按结构（爬升档）归组，不按名称"),
            "n": len(sessions),
            "hollowTip": _hollow_tip("stair", sets_min, sets_max),
            "how": {
                "items": [
                    {"k": "结构指纹",
                     "v": f"每趟爬升 {gmin:.0f}–{gmax:.0f} m（中位 ≈ {group_med:.0f} m），每趟后跟下楼恢复段；{len(sessions)} 次都是「{sets_min}–{sets_max} 趟 + 恢复」的间歇结构。"},
                    {"k": "按档归组",
                     "v": f"每趟爬升中位数相差 ≤ {int(UNIT_TOL * 100)}% 并入同一建议组（不看活动名称；不同楼层/爬升档另成组）。"},
                    {"k": "同星期" if len(dows) == 1 else "分布",
                     "v": (f"{len(sessions)} 次全部落在{dows[0]}，间隔约 7 天。"
                           if len(dows) == 1 else
                           f"{len(sessions)} 次分布在 {'、'.join(dows)}，按时间顺序排成一列对比。")},
                    {"k": "控制权", "v": "自动组只是「建议」——可在上面「采纳为我的对比组」后自由增删成员、改名；或直接在「从活动列表挑选」自己建组。"},
                ],
                "excluded": excl,
            },
            "sessions": sessions,
        })
        out.append(g)
    if not out:
        raise _NoGroup("爬楼间歇不足两次，暂无可对比的组")
    return out


def _suggest_interval(rows: list[dict], daily: dict) -> list[dict]:
    cands = []
    for r in rows:
        if r.get("type") not in RUN_TYPES:
            continue
        laps = (r.get("p") or {}).get("laps") or []
        # 爬楼课的 ACTIVE 是上楼趟（每趟 1–5 分钟），不能被当成间歇工作段
        if _stair_seq(laps):
            continue
        spec = _interval_spec(r["name"], laps)
        if not spec:
            continue
        cands.append({"row": r, "spec": spec, "sets": len(spec["laps"])})
    if not cands:
        raise _NoGroup("近期没有间歇跑结构（N×距离/时间@强度 或 ACTIVE 工作段）")

    by_topic = defaultdict(list)
    for c in cands:
        by_topic[c["spec"]["topic"]].append(c)

    out = []
    for topic, items in by_topic.items():
        group = [c for c in items if c["sets"] >= 2]
        if len(group) < 2:
            continue
        sessions = []
        for idx, c in enumerate(sorted(group, key=lambda x: x["row"]["date"])):
            s = build_interval(c["row"], daily, idx)
            if s:
                sessions.append(s)
        if len(sessions) < 2:
            continue
        _fix_dup_weeks(sessions)
        sets_min = min(s["sets"] for s in sessions)
        sets_max = max(s["sets"] for s in sessions)
        d0, d1 = sessions[0]["date"], sessions[-1]["date"]
        dows = sorted({s["dow"] for s in sessions}, key=DOW.index)
        excl = sorted(
            ({"date": _md2(c["row"]["date"]), "name": c["row"]["name"],
              "why": f"只识别出 {c['sets']} 个工作段，不构成间歇"}
             for c in items if c["sets"] < 2), key=lambda x: x["date"])
        head = _head_with_dow(dows, f"间歇跑 {topic}")
        g = _kind_meta("interval")
        g.update({
            "id": f"interval:{topic}", "kind": "interval",
            "chips": f"间歇跑 · {topic}",
            "head": head, "hl": "",
            "subline": (f"{len(sessions)} 次课 · {_md(d0)} → {_md(d1)} · "
                        f"每次 {sets_min}–{sets_max} 段 · 工作段 {topic} · 热身/恢复/冷身不计 · 按结构归组"),
            "n": len(sessions),
            "hollowTip": _hollow_tip("interval", sets_min, sets_max),
            "how": {
                "items": [
                    {"k": "结构指纹",
                     "v": f"工作段时长/距离 + 强度档 = {topic}；工作段优先取 intensity=ACTIVE 的圈，无标注时按课名 N×Mmin/距离匹配（取前 N 个）。{len(sessions)} 次每次 {sets_min}–{sets_max} 段。"},
                    {"k": "不按次数拆组",
                     "v": "同工作段档（如 2×10min 与 4×10min）归在同一建议组——段数不同在对比时会提示「结构不同 · 仅看单元均值」，不会硬给进步/退步结论。"},
                    {"k": "对齐方式", "v": "按「第 1 段 → 第 N 段」同序对齐；热身、恢复、冷身段不参与比较。"},
                    {"k": "控制权", "v": "自动组只是建议——可采纳后增删成员/改名，或从活动列表自己挑活动建组（不依赖活动命名）。"},
                ],
                "excluded": excl,
            },
            "sessions": sessions,
        })
        out.append(g)
    if not out:
        raise _NoGroup("间歇跑课不足两次，暂无可对比的组")
    return out


def _suggest_steady(rows: list[dict], daily: dict) -> list[dict]:
    buckets = defaultdict(list)
    for r in rows:
        if r.get("type") not in RUN_TYPES:
            continue
        laps = (r.get("p") or {}).get("laps") or []
        if not laps:
            continue
        # 爬楼 / 间歇结构不混进巡航跑
        if _stair_seq(laps):
            continue
        if _interval_spec(r["name"], laps):
            continue
        units = _steady_units(laps)
        km = _num(r.get("distance_m")) / 1000.0
        if len(units) < int(STEADY_MIN_KM) or km < STEADY_MIN_KM:
            continue
        buckets["long" if km >= LONG_KM else "e"].append(r)
    if not buckets:
        raise _NoGroup("近期没有带整公里自动圈的巡航跑")

    out = []
    for bucket, items in buckets.items():
        if len(items) < 2:
            continue
        sessions = []
        for idx, r in enumerate(sorted(items, key=lambda x: x["date"])):
            s = build_steady(r, daily, idx)
            if s:
                sessions.append(s)
        if len(sessions) < 2:
            continue
        _fix_dup_weeks(sessions)
        sets_min = min(s["sets"] for s in sessions)
        sets_max = max(s["sets"] for s in sessions)
        d0, d1 = sessions[0]["date"], sessions[-1]["date"]
        dows = sorted({s["dow"] for s in sessions}, key=DOW.index)
        kms = [s["dist_km"] for s in sessions if s.get("dist_km")]
        lo_km, hi_km = min(kms), max(kms)
        if bucket == "long":
            gid = "steady:long"
            label = f"长距离跑 {lo_km:.0f}–{hi_km:.0f} km" if lo_km != hi_km else f"长距离跑 {lo_km:.0f} km"
            chips = "长距离 · 25km+"
            head = _head_with_dow(dows, label)
            sub = (f"{len(sessions)} 次课 · {_md(d0)} → {_md(d1)} · "
                   f"整公里自动圈 {sets_min}–{sets_max} 个 · ≥{LONG_KM:.0f} km 单独一档 · 不按名称拆组")
        else:
            gid = "steady:e"
            label = f"巡航跑 {lo_km:.0f}–{hi_km:.0f} km" if lo_km != hi_km else f"巡航跑 {lo_km:.0f} km"
            chips = "巡航跑 · 整公里"
            head = _head_with_dow(dows, label)
            sub = (f"{len(sessions)} 次课 · {_md(d0)} → {_md(d1)} · "
                   f"每次 {sets_min}–{sets_max} 个整公里 · 不按距离/名称拆组")
        g = _kind_meta("steady")
        g.update({
            "id": gid, "kind": "steady",
            "chips": chips, "head": head, "hl": "",
            "subline": sub, "n": len(sessions),
            "hollowTip": _hollow_tip("steady", sets_min, sets_max),
            "how": {
                "items": [
                    {"k": "结构指纹",
                     "v": f"整公里自动圈（1000 m 整圈，dist ≥ 950 m 且非 partial）× {sets_min}–{sets_max} 个；没有爬楼趟、没有间歇工作段。{len(sessions)} 次落在 {lo_km:.0f}–{hi_km:.0f} km 区间。"},
                    {"k": "不按距离拆组",
                     "v": "8 km / 10 km / 12 km 等不同距离归在同一个巡航建议组里，不再每组只有 2–4 次课；对比时公里数不同会提示「结构不同 · 仅看单元均值」，默认配对优先找同公里数的两次课。"},
                    {"k": "不依赖名称",
                     "v": "成员由分圈结构（整公里自动圈）识别，不看活动名（不管叫 8km@E、跑步还是自定义名字）。"},
                    {"k": "控制权", "v": "自动组只是建议——可采纳后改名/筛选成员，或从活动列表自己挑活动建组。"},
                ],
                "excluded": [],
            },
            "sessions": sessions,
        })
        out.append(g)
    if not out:
        raise _NoGroup("巡航跑课不足两次，暂无可对比的组")
    return out


def _unit_names(s: dict) -> list[str]:
    return [str(u.get("name") or u.get("n")) for u in (s.get("units") or [])]


def _jaccard(a: list[str], b: list[str]) -> float:
    sa, sb = set(a), set(b)
    uni = len(sa | sb)
    return (len(sa & sb) / uni) if uni else 0.0


def _suggest_strength(rows: list[dict], daily: dict) -> list[dict]:
    cands = []
    for r in rows:
        if r.get("type") != "strength_training":
            continue
        s = build_strength(r, daily, 0)
        if s and s.get("sets_total", 0) > 0:
            cands.append((r, s))
    if not cands:
        raise _NoGroup("近期没有含动作组的力量课")

    # 按动作类别集合聚簇（Jaccard ≥ 50%）：同内容不同名字归一簇，同名字不同内容自动分开。
    # UNKNOWN（未识别动作）只留在明细表，不参与聚簇与命名——否则人人都有的大堆
    # UNKNOWN 会把内容完全不同的课「粘」在一起。
    def _sig(s: dict) -> list[str]:
        known = [str(u.get("cat")) for u in (s.get("units") or [])
                 if u.get("cat") and u.get("cat") != "UNKNOWN"]
        return known or _unit_names(s)

    order = sorted(cands, key=lambda x: x[0]["date"])
    sigs = [_sig(s) for _r, s in order]
    parent = list(range(len(order)))

    def _find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(order)):
        for j in range(i + 1, len(order)):
            if _jaccard(sigs[i], sigs[j]) >= 0.5:
                ri, rj = _find(i), _find(j)
                if ri != rj:
                    parent[rj] = ri
    comp = {}
    for i, item in enumerate(order):
        comp.setdefault(_find(i), []).append(item)

    out = []
    for items in comp.values():
        if len(items) < 2:
            continue
        sessions = []
        for idx, (r, _s) in enumerate(sorted(items, key=lambda x: x[0]["date"])):
            s = build_strength(r, daily, idx)
            if s:
                sessions.append(s)
        if len(sessions) < 2:
            continue
        sets_min = min(s["sets_total"] for s in sessions)
        sets_max = max(s["sets_total"] for s in sessions)
        d0, d1 = sessions[0]["date"], sessions[-1]["date"]
        dows = sorted({s["dow"] for s in sessions}, key=DOW.index)
        tot = defaultdict(int)
        for s in sessions:
            for u in s["units"]:
                cat = u.get("cat") or "UNKNOWN"
                if cat != "UNKNOWN":
                    tot[cat] += u.get("sets") or 0
        if not tot:      # 整组都是未识别动作时再退回用 UNKNOWN
            for s in sessions:
                for u in s["units"]:
                    tot[u.get("cat") or "UNKNOWN"] += u.get("sets") or 0
        tops = sorted(tot.items(), key=lambda kv: (-kv[1], kv[0]))
        top_codes = [k for k, _ in tops[:2]]
        top_names = [_cat_label(k) for k, _ in tops[:3]]
        label = " / ".join(top_names)
        gid = "strength:" + "-".join(str(c).replace(" ", "").replace("_", "") for c in top_codes)
        head = _head_with_dow(dows, f"力量课（{label} 为主）")
        g = _kind_meta("strength")
        g.update({
            "id": gid, "kind": "strength",
            "chips": f"力量 · {top_names[0]}为主",
            "head": head, "hl": "",
            "subline": (f"{len(sessions)} 次课 · {_md(d0)} → {_md(d1)} · "
                        f"每次 {sets_min}–{sets_max} 组 · 按动作类别相似度聚组，不按名称"),
            "n": len(sessions),
            "hollowTip": "按周次看容量",
            "how": {
                "items": [
                    {"k": "结构指纹", "v": f"按动作类别集合聚簇（Jaccard 重叠 ≥ 50%）；本簇以 {label} 为主，共 {len(sessions)} 次课。"},
                    {"k": "不看名称", "v": "只要动作构成相近，名字不同（或没按计划命名）也能归到同一建议组；名字相同但动作构成差很多的课会自动分到别的簇。"},
                    {"k": "内容校验", "v": "簇内对比时仍会逐对算重叠率：重叠 < 50% 判「内容不同 · 不可比」，不会误报容量退步。"},
                    {"k": "控制权", "v": "自动组只是建议——可采纳后增删成员/改名；只有 1 次的力量构成不成组、不展示。"},
                ],
                "excluded": [],
            },
            "sessions": sessions,
        })
        out.append(g)
    if not out:
        raise _NoGroup("力量课不足两次，暂无可对比的组")
    return out


def groups(db_path: str | Path | None = None,
           today: dt.date | None = None) -> dict:
    """扫描本地库，返回全部自动建议组（按最近一次课倒序）。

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
        rows = _load_rows(con, since, today.isoformat())
        out, errs = [], []
        for fn in (_suggest_stair, _suggest_interval, _suggest_steady, _suggest_strength):
            try:
                out.extend(fn(rows, daily) or [])
            except _NoGroup as e:
                errs.append(str(e))
            except Exception as e:      # noqa: BLE001 - 一类坏了不连累其它类型
                errs.append(f"{type(e).__name__}: {e}")
        out.sort(key=lambda g: (g["sessions"][-1]["date"], g["n"], g["id"]), reverse=True)
        return {"generated": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
                "groups": out, "errors": errs}
    finally:
        con.close()


def resolve_group(gid: str, gs: list[dict]) -> dict | None:
    """`g` 解析：精确 id → 旧 kind 前缀（`stair` / `stair:12层`）→ 第一组。"""
    if gid:
        for g in gs:
            if g.get("id") == gid:
                return g
        kind = gid.split(":", 1)[0]
        for g in gs:
            if g.get("kind") == gid or g.get("kind") == kind:
                return g
    return gs[0] if gs else None


def get_group(gid: str = "", db_path: str | Path | None = None,
              today: dt.date | None = None) -> tuple[dict | None, dict]:
    """按 `g` 取自动建议组；不存在时回退到第一组。返回 `(group, data)`。"""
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
    """给定活动 id，返回它所属的自动建议组与位置（给活动菜单/深链用）。"""
    data = groups(db_path)
    for g in data.get("groups") or []:
        for i, s in enumerate(g.get("sessions") or []):
            if str(s.get("id")) == str(aid):
                a, b = find_indexes(g)
                return {"ok": True, "g": g.get("id"), "index": i, "a": a, "b": b,
                        "head": g.get("head"), "n": g.get("n")}
    return {"ok": False}


# ============================================================ 用户对比组
def classify_row(r: dict) -> str | None:
    """按结构判断一条活动可归入哪种对比类型；不可对齐返回 None。"""
    if r.get("type") == "strength_training":
        s = build_strength(r, {}, 0)
        return "strength" if (s and s.get("sets_total", 0) > 0) else None
    laps = (r.get("p") or {}).get("laps") or []
    if not laps:
        return None
    if len(_stair_seq(laps)) >= 2:
        return "stair"
    spec = _interval_spec(r["name"], laps)
    if spec and len(spec["laps"]) >= 2:
        return "interval"
    if len(_steady_units(laps)) >= 2:
        return "steady"
    return None


def _eligible(kind: str, s: dict | None) -> bool:
    if not s:
        return False
    if kind == "strength":
        return (s.get("sets_total") or 0) > 0
    return (s.get("sets") or 0) >= 2 and s.get("v") is not None


def infer_kind_for_aids(aids: list[str], db_path: str | Path | None = None) -> dict:
    """给一组待建组活动推断类型；混合或不可对齐返回 `{ok: False, error}`。"""
    aids = [str(a) for a in dict.fromkeys(aids) if str(a).strip()]
    if len(aids) < 2:
        return {"ok": False, "error": "至少选 2 次活动才能建对比组"}
    path = Path(db_path) if db_path else _default_db()
    if not path.exists():
        return {"ok": False, "error": "数据库不存在"}
    con = sqlite3.connect(str(path))
    con.row_factory = sqlite3.Row
    try:
        rows = _load_rows_by_ids(con, aids)
    finally:
        con.close()
    missing = [a for a in aids if a not in rows]
    if missing:
        return {"ok": False, "error": f"有 {len(missing)} 次活动已不在本地库里"}
    kinds = {}
    bad = []
    for a in aids:
        k = classify_row(rows[a])
        if not k:
            bad.append(a)
        else:
            kinds[a] = k
    if bad:
        return {"ok": False,
                "error": f"有 {len(bad)} 次活动没有可对齐的结构（需要整公里分圈 / 工作段 / 爬楼趟 / 动作组），不能放进同类对比"}
    uniq = list(dict.fromkeys(kinds.values()))
    if len(uniq) > 1:
        names = "、".join(KIND_LABEL.get(k, k) for k in uniq)
        return {"ok": False, "error": f"所选活动类型不一致（{names}），请分到不同的对比组"}
    kind = uniq[0]
    val = validate_aids_for_kind(kind, aids, db_path)
    if not val.get("ok"):
        return {"ok": False, "error": val.get("error") or "所选活动结构不符"}
    return {"ok": True, "kind": kind}


def validate_aids_for_kind(kind: str, aids: list[str],
                           db_path: str | Path | None = None) -> dict:
    """校验这些活动能否按 `kind` 的结构对齐（≥2 个单元 / ≥1 组力量动作）。"""
    if kind not in KIND_LABEL:
        return {"ok": False, "error": "未知的对比类型"}
    aids = [str(a) for a in dict.fromkeys(aids) if str(a).strip()]
    if not aids:
        return {"ok": False, "error": "没有选择活动"}
    path = Path(db_path) if db_path else _default_db()
    if not path.exists():
        return {"ok": False, "error": "数据库不存在"}
    con = sqlite3.connect(str(path))
    con.row_factory = sqlite3.Row
    try:
        rows = _load_rows_by_ids(con, aids)
    finally:
        con.close()
    builder = _SESSION_BUILDERS[kind]
    bad = 0
    for a in aids:
        r = rows.get(a)
        if not r or classify_row(r) != kind:
            bad += 1
            continue
        if not _eligible(kind, builder(r, {}, 0)):
            bad += 1
    if bad:
        label = KIND_LABEL.get(kind, kind)
        need = ("含动作组" if kind == "strength"
                else "至少 2 个整公里圈" if kind == "steady"
                else "至少 2 个工作段" if kind == "interval" else "至少 2 趟上楼")
        return {"ok": False,
                "error": f"有 {bad} 次活动不符合「{label}」的对齐结构（需要{need}），未加入"}
    return {"ok": True, "bad": []}


def build_user_group(ug: dict, db_path: str | Path | None = None,
                     today: dt.date | None = None) -> dict | None:
    """把用户对比组 `{id, name, kind, aids}` 构造成对比页可用的组对象。"""
    kind = str(ug.get("kind") or "")
    if kind not in KIND_LABEL:
        return None
    aids = [str(a) for a in (ug.get("aids") or []) if str(a).strip()]
    if not aids:
        return None
    path = Path(db_path) if db_path else _default_db()
    if not path.exists():
        return None
    con = sqlite3.connect(str(path))
    con.row_factory = sqlite3.Row
    try:
        rows_map = _load_rows_by_ids(con, aids)
        if not rows_map:
            return None
        dates = [r["date"] for r in rows_map.values() if r.get("date")]
        daily = _daily_map(con, min(dates), max(dates)) if dates else {}
    finally:
        con.close()
    builder = _SESSION_BUILDERS[kind]
    rows = sorted(rows_map.values(), key=lambda r: (r["date"], r.get("start_ts") or ""))
    sessions = []
    for idx, r in enumerate(rows):
        s = builder(r, daily, idx)
        if s is not None:
            sessions.append(s)
    sessions.sort(key=lambda s: s["date"])
    n = len(sessions)
    meta = _kind_meta(kind)
    name = str(ug.get("name") or KIND_LABEL.get(kind, "对比组"))
    if not n:
        return {"id": f"u:{ug.get('id')}", "uid": ug.get("id"), "user": True,
                "kind": kind, "name": name, "head": name, "hl": "", "n": 0,
                "sessions": [], "subline": "这个对比组里还没有可对齐的活动",
                "how": {"items": [], "excluded": []}, **meta}
    d0, d1 = sessions[0]["date"], sessions[-1]["date"]
    sets = [s.get("sets") or 0 for s in sessions]
    g = dict(meta)
    g.update({
        "id": f"u:{ug.get('id')}", "uid": ug.get("id"), "user": True,
        "kind": kind, "name": name, "head": name, "hl": "",
        "chips": KIND_LABEL.get(kind, kind),
        "n": n, "sessions": sessions,
        "subline": (f"{n} 次课 · {_md(d0)} → {_md(d1)} · 手动对比组 · "
                    f"按{meta.get('unitName', '单元')}对齐"),
        "hollowTip": _hollow_tip(kind, min(sets), max(sets)) if n else "按周次看容量",
        "how": {
            "items": [
                {"k": "成员来源", "v": "由你从历史活动里手动挑选，不依赖活动名称、距离或主题；组名自定。"},
                {"k": "对齐方式", "v": meta.get("focusHint") or ""},
                {"k": "判读", "v": "对比仍按结构对齐：单元数/公里数/段数不同会提示「结构不同 · 仅看单元均值」；力量课先看动作类别重叠。"},
                {"k": "保存范围", "v": "对比组保存在当前端（App 与网页版各自独立）；换端不会自动带着走。"},
            ],
            "excluded": [],
        },
    })
    return g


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
    return _jaccard(a, b)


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

# -*- coding: utf-8 -*-
"""年报数据层：只算数、只给结论，不碰任何 HTML。

为什么单独一层
--------------
年报最容易翻车的不是视觉，是「这个数字怎么算的」。所以所有口径集中在
这里，页面只负责排版：计算层给每屏 `data` 和 `skip` 原因，渲染层不做判断。
这样 App、网页、分享长图三处才能保证是同一份数。

关键词（年度标签）也在这里：规则可解释、能回指数据，不做玄学测试。
阈值见 `docs/年报美术与动效规约.md` §9，改阈值要同步改文档和 selftest。
"""
from __future__ import annotations

import datetime as dt
import statistics
from dataclasses import dataclass, field

# 跑步类活动：佳明/华米/导入来源的 type 写法不完全一致，用前缀认领。
# 漏一个就会把越野或跑步机算进「其他运动」，年报到手就少几百公里。
RUN_PREFIX = ("run", "trail", "treadmill", "track", "indoor_run", "ultra")

MIN_ACTIVITIES = 3          # 少于 3 次不出年报（Strava 同门槛）
PB_DISTANCES = (5.0, 10.0, 21.0975, 42.195)
PB_TOL = 0.02               # 距离误差 2% 以内才认
PACE_MIN, PACE_MAX = 150.0, 600.0   # 2:30–10:00 /km，超出就是脏数据

# 关键词判定阈值（与美术规约 §9 一一对应）
KW = {
    "first_marathon": {"label": "首马年", "accent": "warn"},
    "return":         {"label": "回归年", "accent": "ok"},
    "mountain":       {"label": "山路型", "accent": "warn"},
    "long":           {"label": "长距离型", "accent": "cyan"},
    "speed":          {"label": "速度型", "accent": "bad"},
    "frequent":       {"label": "高频型", "accent": "ok"},
    "weekend":        {"label": "周末战士", "accent": "brand"},
    "night":          {"label": "夜跑型", "accent": "blue"},
    "morning":        {"label": "晨跑型", "accent": "warn"},
    "steady":         {"label": "稳定型", "accent": "brand"},
    "start":          {"label": "起步年", "accent": "muted"},
}


def _d(v: str | None) -> dt.date | None:
    try:
        return dt.date.fromisoformat((v or "")[:10])
    except ValueError:
        return None


def _num(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def is_run(row: dict) -> bool:
    t = str(row.get("type") or "")
    return t.startswith(RUN_PREFIX)


def _pace(row: dict) -> float:
    """自己算配速，不信库里存的 pace_s_km（不同来源口径不一）。"""
    km = _num(row.get("distance_m")) / 1000.0
    sec = _num(row.get("duration_s"))
    if km < 0.2 or sec <= 0:
        return 0.0
    return sec / km


@dataclass
class Facts:
    year: int
    days: int = 0
    activities: int = 0
    runs: int = 0
    run_km: float = 0.0
    all_km: float = 0.0
    ascent: float = 0.0
    hours: float = 0.0
    active_days: int = 0
    run_days: int = 0
    monthly: list = field(default_factory=list)
    longest: dict = field(default_factory=dict)
    climb_max: dict = field(default_factory=dict)
    max_gap: int = 0
    gap_after: int = 0              # 空档之后跑了多少次
    night: float = 0.0              # 19 点后出发占比
    morning: float = 0.0            # 05–08 点出发占比
    weekend_km: float = 0.0         # 周末里程占比
    climb_per_km: float = 0.0
    long25: int = 0
    long30: int = 0
    quality: int = 0                # 无氧效果 ≥2.5 的次数
    pb: list = field(default_factory=list)
    pb_improved: int = 0            # 比去年快的距离数（真·PB）
    same_day: bool = False          # 最长与最陡是同一天
    first_marathon: bool = False
    weekly_cv: float = 0.0
    weeks: int = 0
    trail: int = 0
    note: str = ""

    def as_dict(self) -> dict:
        return dict(self.__dict__)


def collect(store, year: int, today: dt.date | None = None) -> Facts:
    """读本地库算一年的数字。不联网、不碰轨迹（除最长/最陡两条的摘要）。"""
    today = today or dt.date.today()
    start = dt.date(year, 1, 1)
    end = dt.date(year, 12, 31)
    last = min(today, end)
    f = Facts(year=year, days=max(0, (last - start).days + 1))
    if last < start:
        return f

    rows = [dict(r) for r in store.activities(start.isoformat(), end.isoformat())]
    f.activities = len(rows)
    if not rows:
        return f
    runs = [r for r in rows if is_run(r)]
    f.runs = len(runs)
    f.all_km = sum(_num(r.get("distance_m")) for r in rows) / 1000.0
    f.run_km = sum(_num(r.get("distance_m")) for r in runs) / 1000.0
    f.ascent = sum(_num(r.get("ascent")) for r in runs)
    f.hours = sum(_num(r.get("duration_s")) for r in rows) / 3600.0
    f.active_days = len({r.get("date") for r in rows if r.get("date")})
    run_days = sorted({r.get("date") for r in runs if r.get("date")})
    f.run_days = len(run_days)
    f.climb_per_km = f.ascent / max(1.0, f.run_km)
    f.long25 = sum(1 for r in runs if _num(r.get("distance_m")) >= 25_000)
    f.long30 = sum(1 for r in runs if _num(r.get("distance_m")) >= 30_000)
    f.trail = sum(1 for r in runs if str(r.get("type")) == "trail_running")
    f.quality = sum(1 for r in runs if _num(r.get("anaerobic_te")) >= 2.5)

    # 月度节奏
    months = {m: {"month": m, "count": 0, "km": 0.0} for m in range(1, 13)}
    for r in rows:
        d = _d(r.get("date"))
        if not d:
            continue
        months[d.month]["count"] += 1
        months[d.month]["km"] += _num(r.get("distance_m")) / 1000.0
    f.monthly = [months[m] for m in range(1, 13)
                 if months[m]["count"] or m <= last.month]

    if runs:
        lo = max(runs, key=lambda r: _num(r.get("distance_m")))
        f.longest = {"date": lo.get("date"),
                     "km": round(_num(lo.get("distance_m")) / 1000.0, 1),
                     "hours": round(_num(lo.get("duration_s")) / 3600.0, 2),
                     "ascent": round(_num(lo.get("ascent"))),
                     "id": lo.get("activity_id"), "name": lo.get("name")}
        hi = max(runs, key=lambda r: _num(r.get("ascent")))
        f.climb_max = {"date": hi.get("date"),
                       "km": round(_num(hi.get("distance_m")) / 1000.0, 1),
                       "ascent": round(_num(hi.get("ascent"))),
                       "id": hi.get("activity_id"), "name": hi.get("name")}

    # 空档：只看跑步日，避免「骑车不算训练」的误判
    for a, b in zip(run_days, run_days[1:]):
        da, db = _d(a), _d(b)
        if da and db and (db - da).days > f.max_gap:
            f.max_gap = (db - da).days
            f.gap_after = sum(1 for x in run_days if x > a)

    # 出发时段：靠 start_ts；没有就记 0（该屏会降级）
    night = morning = timed = 0
    for r in runs:
        ts = str(r.get("start_ts") or "")
        try:
            h = dt.datetime.fromisoformat(ts.replace("Z", "+00:00")).hour
        except ValueError:
            continue
        timed += 1
        if h >= 19 or h < 3:
            night += 1
        if 5 <= h < 9:
            morning += 1
    if timed:
        f.night = night / timed
        f.morning = morning / timed

    # 周末里程占比
    tot = wk = 0.0
    for r in runs:
        d = _d(r.get("date"))
        if not d:
            continue
        km = _num(r.get("distance_m")) / 1000.0
        tot += km
        if d.weekday() >= 5:
            wk += km
    f.weekend_km = wk / max(1.0, tot)

    # 周里程变异系数（衡量「稳不稳」）
    weekly: dict[tuple, float] = {}
    for r in runs:
        d = _d(r.get("date"))
        if not d:
            continue
        key = d.isocalendar()[:2]
        weekly[key] = weekly.get(key, 0.0) + _num(r.get("distance_m")) / 1000.0
    vals = list(weekly.values())
    f.weeks = len(vals)
    if len(vals) >= 4 and statistics.mean(vals) > 0:
        f.weekly_cv = statistics.pstdev(vals) / statistics.mean(vals)

    f.pb = _best_efforts(store, runs, year)
    # 「PB」不能只数「今年跑过这几个距离」——那样任何有 5/10/半马/全马的人
    # 都会得到 4 个，永远是「速度型」。要和**去年之前**的最好成绩比。
    try:
        prev = [dict(r) for r in store.activities("2000-01-01", f"{year - 1}-12-31")]
        prior = _best_paces(prev)
        f.pb_improved = sum(
            1 for p in f.pb
            if p["distance"] in prior and p["pace"] < prior[p["distance"]] - 0.5)
    except Exception:            # noqa: BLE001 - 没有历史就当今年没有突破
        f.pb_improved = 0
    f.same_day = bool(f.longest.get("id") and
                      f.longest.get("id") == f.climb_max.get("id"))
    f.first_marathon = _first_marathon(store, runs, year)
    return f


def _best_efforts(store, runs: list, year: int) -> list:
    """每个距离挑一条。**必须过滤脏数据**：

    实测本机「5 km 最佳」按距离 ±6% + 最快配速算出来是 112 s/km——那是间歇
    被当成了 5 km，物理上不可能。所以配速限制在 2:30–10:00，距离误差 ≤2%，
    官方成绩（race_results）优先，并在结果里标明来源。
    """
    out = []
    official: dict[float, dict] = {}
    try:
        for r in store.conn.execute(
                "SELECT date,event,net_s,gun_s,distance_km FROM race_results"
                " WHERE date BETWEEN ? AND ?",
                (f"{year}-01-01", f"{year}-12-31")):
            km = _num(r["distance_km"])
            sec = _num(r["net_s"]) or _num(r["gun_s"])
            for want in PB_DISTANCES:
                if abs(km - want) / want <= 0.03 and sec > 0:
                    pace = sec / km
                    if PACE_MIN <= pace <= PACE_MAX:
                        old = official.get(want)
                        if old is None or pace < old["pace"]:
                            official[want] = {"date": r["date"], "event": r["event"],
                                              "km": km, "sec": sec, "pace": pace,
                                              "source": "official"}
    except Exception:            # noqa: BLE001 - 老库没有这张表
        pass

    for want in PB_DISTANCES:
        if want in official:
            o = official[want]
            out.append({"distance": want, "km": round(o["km"], 2),
                        "sec": int(o["sec"]), "pace": round(o["pace"], 1),
                        "date": o["date"], "event": o.get("event") or "",
                        "source": "official"})
            continue
        best = None
        for r in runs:
            km = _num(r.get("distance_m")) / 1000.0
            if km <= 0 or abs(km - want) / want > PB_TOL:
                continue
            sec = _num(r.get("duration_s"))
            pace = _pace(r)
            if sec <= 0 or not (PACE_MIN <= pace <= PACE_MAX):
                continue
            if best is None or pace < best["pace"]:
                best = {"date": r.get("date"), "km": round(km, 2), "sec": int(sec),
                        "pace": round(pace, 1), "source": "activity",
                        "event": str(r.get("name") or "")[:24]}
        if best:
            best["distance"] = want
            out.append(best)
    return out


def _best_paces(rows: list) -> dict[float, float]:
    """各距离的历史最好配速（同一套过滤，脏数据不进）。"""
    out: dict[float, float] = {}
    for r in rows:
        if not is_run(r):
            continue
        km = _num(r.get("distance_m")) / 1000.0
        pace = _pace(r)
        if km <= 0 or not (PACE_MIN <= pace <= PACE_MAX):
            continue
        for want in PB_DISTANCES:
            if abs(km - want) / want <= PB_TOL:
                if want not in out or pace < out[want]:
                    out[want] = pace
    return out


def _first_marathon(store, runs: list, year: int) -> bool:
    """今年首次全马：今年有 ≥42.2 km，且之前从没有过。"""
    if not any(_num(r.get("distance_m")) >= 42_000 for r in runs):
        return False
    prev = [dict(r) for r in store.activities("2000-01-01", f"{year - 1}-12-31")]
    return not any(is_run(r) and _num(r.get("distance_m")) >= 42_000 for r in prev)


def _kw_items(f: Facts) -> list[tuple[str, str]]:
    """按优先级返回 (id, 证据文案)。只放成立的，顺序即优先级。"""
    out = []
    if f.first_marathon:
        mar = next((p for p in f.pb if p["distance"] == 42.195), None)
        ev = (f"第一次完成全马，{mar['sec'] // 3600} 小时 "
              f"{mar['sec'] % 3600 // 60} 分") if mar else "第一次完成全马"
        out.append(("first_marathon", ev))
    if f.max_gap >= 60 and f.gap_after >= 10:
        out.append(("return", f"最长停了 {f.max_gap} 天，之后又跑了 {f.gap_after} 次"))
    if f.climb_per_km >= 18 and f.trail >= 5:
        out.append(("mountain", f"平均每公里爬升 {f.climb_per_km:.0f} m，越野 {f.trail} 次"))
    if f.long25 >= 12 or f.long30 >= 8:
        out.append(("long", f"{f.long25} 次 ≥25 km，最长 {f.longest.get('km', 0)} km"))
    if f.quality >= 20 and f.pb_improved >= 2:
        out.append(("speed", f"{f.quality} 次高强度，{f.pb_improved} 个距离比去年快"))
    if f.active_days / max(1, f.days) >= 0.55:
        out.append(("frequent",
                    f"{f.active_days} 天在动，占 {f.active_days / f.days * 100:.0f}%"))
    if f.weekend_km >= 0.55:
        out.append(("weekend", f"周末跑了 {f.weekend_km * 100:.0f}% 的里程"))
    if f.night >= 0.45:
        out.append(("night", f"{f.night * 100:.0f}% 的跑步在 19 点后出发"))
    if f.morning >= 0.45:
        out.append(("morning", f"{f.morning * 100:.0f}% 的跑步在早上 9 点前出发"))
    if f.weeks >= 30 and 0 < f.weekly_cv <= 0.35:
        out.append(("steady", f"{f.weeks} 周里每周都跑，波动只有 {f.weekly_cv:.2f}"))
    return out


def keywords(f: Facts) -> dict:
    """一个主标签 + 最多两个副标签。`night`/`morning` 互斥。"""
    items = _kw_items(f)
    if not items:
        return {"primary": {"id": "start", "label": KW["start"]["label"],
                            "accent": KW["start"]["accent"],
                            "evidence": "今年开始记录，明年这时候会有更多故事"},
                "secondary": []}
    primary_id, primary_ev = items[0]
    picked = []
    seen = {primary_id}            # 主标签也要参与互斥判断
    for kid, ev in items[1:]:
        if kid in ("night", "morning") and (seen & {"night", "morning"}):
            continue
        picked.append({"id": kid, "label": KW[kid]["label"],
                       "accent": KW[kid]["accent"], "evidence": ev})
        seen.add(kid)
        if len(picked) >= 2:
            break
    return {"primary": {"id": primary_id, "label": KW[primary_id]["label"],
                        "accent": KW[primary_id]["accent"], "evidence": primary_ev},
            "secondary": picked}


def build(store, year: int, today: dt.date | None = None) -> dict:
    """年报入口：返回一份可直接写 JSON 的结果。数据不足时 `ok=False`。"""
    f = collect(store, year, today)
    if f.activities < MIN_ACTIVITIES:
        return {"ok": False, "year": year,
                "error": f"今年只有 {f.activities} 次活动，先跑几次再看年报"}
    return {"ok": True, "year": year, "facts": f.as_dict(),
            "keywords": keywords(f)}

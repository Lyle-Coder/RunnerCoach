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
import json
import math
import re
import statistics
from dataclasses import dataclass, field
from pathlib import Path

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
    run_hours: float = 0.0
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
    # ---- 明细层（series / track / weather / daily）----
    coverage: dict = field(default_factory=dict)
    zones: dict = field(default_factory=dict)       # easy/thr/it 时间占比
    zones_reason: str = ""                          # 强度屏为空时的原因码
    hr_zones: list = field(default_factory=list)    # 手表口径心率五区占比 Z1..Z5（和=1）
    hr_zone_names: list = field(default_factory=list)  # Z1..Z5 中文名（佳明官方/用户自定义）
    hr_profile: dict = field(default_factory=dict)  # 心率档案 {lthr,max_hr,estimated}
    cells: int = 0                                  # 今年跑过的主片区 500 m 格
    map_cells: list = field(default_factory=list)   # 主片区的格子 id（i:j）
    map_other: int = 0                              # 主片区之外还有几片
    map_far: int = 0                                # 主片区里离家 30 km 外的格子
    map_km2: float = 0.0                            # 主片区覆盖面积
    map_bbox: list = field(default_factory=list)    # [lat0, lon0, lat1, lon1]
    big_day: dict = field(default_factory=dict)     # 轨迹 + 海拔剖面
    weather: dict = field(default_factory=dict)     # 最热/最冷/低温天数
    start_hours: list = field(default_factory=list) # 24 小时出发分布
    earliest: str = ""                              # 最早出发时刻
    latest: str = ""                                # 最晚出发时刻
    weekday: list = field(default_factory=list)     # 周一..周日次数
    load_weekly: list = field(default_factory=list) # 周 km / load / CTL
    body: dict = field(default_factory=dict)        # 睡眠/HRV/RHR/体重
    memory: dict = field(default_factory=dict)      # 全年建议/回应（memory.period_summary）
    cities: list = field(default_factory=list)       # [{name, km, count}] 按里程倒序
    races: list = field(default_factory=list)        # [{date, city, name, km, hours}] 按日期
    provinces: list = field(default_factory=list)     # 今年跑过的省级行政区（短名，按区划码顺序）
    first_year: int = 0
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
    try:
        row = store.conn.execute("SELECT MIN(date) d FROM activities").fetchone()
        f.first_year = int(str(row["d"])[:4]) if row and row["d"] else year
    except Exception:            # noqa: BLE001
        f.first_year = year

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
    f.run_hours = sum(_num(r.get("duration_s")) for r in runs) / 3600.0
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
    # 当月是「到今天」的残月，不能拿去比「最闲的一个月」
    if f.monthly and f.monthly[-1]["month"] == last.month and last.day < 28:
        f.monthly[-1]["partial"] = True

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
    except Exception:            # noqa: BLE001 - 没有历史就当今年没有突破
        prior = {}
    # 每项单独标「比去年快」，一图流才能标出是哪几个距离、哪几场比赛突破
    for p in f.pb:
        p["improved"] = bool(p["distance"] in prior
                             and p["pace"] < prior[p["distance"]] - 0.5)
    f.pb_improved = sum(1 for p in f.pb if p["improved"])
    f.same_day = bool(f.longest.get("id") and
                      f.longest.get("id") == f.climb_max.get("id"))
    f.first_marathon = _first_marathon(store, runs, year)
    _scan_details(store, year, f, rows)
    _body_stats(store, year, f)
    _places(rows, f, events_dir=store.path.parent / "events", year=year, today=today)
    # 全年建议回放（周复盘同一条链：decision_log + decision_feedback）。
    # 读不到 memory 就给空 dict，年报其余屏照常出。
    try:
        from . import memory as _MEM

        end = min(f"{year}-12-31", today.isoformat())
        f.memory = _MEM.period_summary(f"{year}-01-01", end,
                                       db=getattr(store, "path", None))
    except Exception:              # noqa: BLE001 - 没有记忆层不影响年报
        f.memory = {}
    return f


# 城市/赛事：活动名是佳明自动命名（「福州市 - 2026福州马拉松」/「西安市 跑步」），
# 首段是城市，` - ` 后是自定义/赛事名。只做字符串解析，不做逆地理编码。
_PLACE_SUF = ("自治州", "市", "县", "区", "盟", "州")
_ETHNIC = re.compile("(?:" + "|".join((
    "维吾尔", "哈萨克", "柯尔克孜", "乌孜别克", "塔吉克", "塔塔尔", "俄罗斯",
    "鄂温克", "鄂伦春", "达斡尔", "蒙古", "回", "藏", "苗", "彝", "壮",
    "布依", "朝鲜", "满", "侗", "瑶", "白", "土家", "哈尼", "傣", "黎",
    "傈僳", "佤", "畲", "高山", "拉祜", "水", "东乡", "纳西", "景颇",
    "仫佬", "羌", "布朗", "撒拉", "毛南", "仡佬", "锡伯", "阿昌", "普米",
    "怒", "德昂", "保安", "裕固", "京", "独龙", "赫哲", "门巴", "珞巴", "基诺",
)) + ")族$")
_RACE_KW = ("马拉松", "半马", "全马", "半程", "挑战赛", "越野赛", "越野跑",
            "接力", "路跑", "精英赛", "公开赛", "山径", "跑山", "杯")


def city_of(name: str) -> str:
    """活动名首段的城市名：「扬州市 - 2026中国银行扬州半程马拉松」→「扬州」。"""
    n = str(name or "").strip()
    if not n:
        return ""
    head = re.split(r"\s+-\s+|\s+", n, maxsplit=1)[0]
    for suf in _PLACE_SUF:
        if head.endswith(suf) and len(head) > len(suf):
            head = head[: -len(suf)]
            if suf == "自治州":
                while _ETHNIC.search(head):
                    head = _ETHNIC.sub("", head, count=1)
            return head if 1 < len(head) <= 8 else ""
    return ""


def race_of(name: str) -> str:
    """赛事名：` - ` 后的名字里带赛事关键词才算（「W1 周二 10km@E」不算）。"""
    n = str(name or "")
    if " - " not in n:
        return ""
    ev = n.split(" - ", 1)[1].strip()
    return ev if ev and any(k in ev for k in _RACE_KW) else ""


def _auto_run_name(nm: str) -> bool:
    """佳明自动命名（「大理白族自治州 跑步」）：两段、第二段只有 跑步/越野跑。"""
    parts = str(nm or "").strip().split()
    return len(parts) == 2 and parts[1] in ("跑步", "越野跑")


def _auto_race_suffix(km: float) -> str:
    """自动命名活动的距离落在标准赛距上 → 推断赛事后缀；否则不算。"""
    if 20.5 <= km <= 22.3:
        return "半程马拉松"
    if 41.0 <= km <= 44.0:
        return "马拉松"
    return ""


def _load_events(events_dir, year: int, today: dt.date | None = None) -> list[dict]:
    """用户赛事档案（data/events/<slug>/event.json）里落在本年的比赛。

    用户在赛事页确认过的比赛，哪怕活动是佳明自动命名（如「2026 秦岭山地
    马拉松」），也该进年报的赛事清单。取消的不算；晚于 today 的未发生不算。
    """
    out: list[dict] = []
    try:
        root = Path(events_dir) if events_dir else None
    except (TypeError, ValueError):
        root = None
    if not root or not root.is_dir():
        return out
    for d in sorted(root.iterdir()):
        fj = d / "event.json"
        if not d.is_dir() or not fj.is_file():
            continue
        try:
            ev = json.loads(fj.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(ev, dict):
            continue
        day = str(ev.get("date") or "")[:10]
        if not day.startswith(f"{year}-"):
            continue
        if str(ev.get("status") or "").lower() in ("cancelled", "canceled", "cancel"):
            continue
        if today is not None and day > today.isoformat():
            continue
        nm = str(ev.get("name") or ev.get("short") or d.name).strip()
        km = _num(ev.get("distance_km"))
        short = str(ev.get("short") or "").strip()
        city = city_of(str(ev.get("venue") or ""))
        if not city and short:
            city = short.split()[0]
        out.append({"date": day, "city": city, "name": nm, "km": round(km, 1),
                    "hours": 0.0, "aid": "", "source": "event"})
    return out


def _day_diff(a: str, b: str) -> int:
    try:
        return abs((dt.date.fromisoformat(a[:10]) - dt.date.fromisoformat(b[:10])).days)
    except ValueError:
        return 999


def _places(rows: list, f: Facts, *, events_dir=None, year: int = 0,
            today: dt.date | None = None) -> None:
    """全年城市账（按里程倒序）与比赛清单（按日期）。

    赛事三条来源（都是真实记录，不编造）：
    1) 活动名「城市 - 赛事名」带赛事关键词（用户自己命名的，如「2026福州马拉松」）；
    2) 佳明自动命名（「大理白族自治州 跑步」）且跑出半马/全马标准距离，且**不在常驻
       城市**（常驻城市里的 21/42 km 是自己拉的长距离，不是比赛；2026 踩过：
       西安 8-30 43.6 km、9-13 46.0 km 都是训练，大理/乌兰察布/太原/安康/西宁才是赛）；
    3) 赛事页里本年确认的赛事档案（data/events，如「2026 秦岭山地马拉松 · 43K」），
       和 1/2 同日期同距离的视为同一场，不重复。
    """
    km: dict[str, float] = {}
    cnt: dict[str, int] = {}
    races: dict[tuple, dict] = {}
    for r in rows:
        nm = str(r.get("name") or "")
        c = city_of(nm)
        if c:
            km[c] = km.get(c, 0.0) + _num(r.get("distance_m")) / 1000.0
            cnt[c] = cnt.get(c, 0) + 1
    home = max(cnt, key=lambda k: cnt[k]) if cnt else ""
    for r in rows:
        nm = str(r.get("name") or "")
        c = city_of(nm)
        d = _num(r.get("distance_m")) / 1000.0
        day = str(r.get("date") or "")[:10]
        ev = race_of(nm)
        if not ev and c and c != home and str(r.get("type") or "") == "running" \
                and _auto_run_name(nm):
            suf = _auto_race_suffix(d)
            if suf:
                ev = f"{c}{suf}"
        if ev:
            key = (day, ev)
            if key not in races:
                races[key] = {"date": day, "city": c, "name": ev,
                              "km": round(d, 1),
                              "hours": round(_num(r.get("duration_s")) / 3600.0, 2),
                              "aid": str(r.get("activity_id") or "")}
    f.cities = [{"name": k, "km": round(km[k], 1), "count": cnt[k]}
                for k in sorted(km, key=lambda x: (-km[x], x))]
    f.races = [races[k] for k in sorted(races)]

    # 赛事档案：跟活动推出来的同一场（±1 天且距离接近）就不重复加
    for ev in _load_events(events_dir, int(year or f.year), today):
        dup = False
        for r in f.races:
            if _day_diff(r.get("date") or "", ev["date"]) <= 1:
                if r.get("name") == ev["name"]:
                    dup = True
                    break
                rk, ek = _num(r.get("km")), _num(ev.get("km"))
                if rk and ek and abs(rk - ek) <= max(3.0, ek * 0.15):
                    dup = True
                    break
        # 档案里没填距离也照样列（年报卡片本来就不显示 km，不能因为缺一个
        # 字段就把整场比赛吞掉——2026-12-28 排查「少了秦岭」时发现的隐患）
        if not dup:
            f.races.append(ev)
    f.races.sort(key=lambda x: (str(x.get("date") or ""), str(x.get("name") or "")))

    # 比赛卡片 PB 角标：这场是今年某距离最好成绩（pb），是否比去年快（pb_improved）
    pm: dict[tuple, dict] = {}
    pm_aid: dict[str, dict] = {}
    for p in (f.pb or []):
        aid = str(p.get("aid") or "")
        if aid:
            pm_aid[aid] = p
        nm = str(p.get("event") or "")
        evn = nm.split(" - ", 1)[1].strip() if " - " in nm else nm
        pm[(str(p.get("date") or "")[:10], evn)] = p
    for r in f.races:
        p = pm_aid.get(str(r.get("aid") or ""))
        if p is None:
            p = pm.get((r["date"], r["name"]))
        if p:
            r["pb"] = True
            r["pb_improved"] = bool(p.get("improved"))
            r["pb_distance"] = p.get("distance")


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
                        "aid": str(r.get("activity_id") or ""),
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


def _thin(seq: list, n: int = 160) -> list:
    """抽稀到 n 个点，保留首尾。年报是示意，不需要 600 个点。"""
    if len(seq) <= n:
        return list(seq)
    step = len(seq) / float(n)
    out = [seq[int(i * step)] for i in range(n)]
    out.append(seq[-1])
    return out


def _zone(hr: float, lthr: float, hrmax: float) -> str | None:
    """与 trainload 同一套切点：LTHR 89% 以下轻松、89–100% 阈值、以上间歇。"""
    base = lthr if lthr > 0 else (hrmax * 0.90 if hrmax else 0)
    if not hr or hr <= 0 or not base:
        return None
    r = hr / base
    if r < 0.89:
        return "easy"
    if r <= 1.005:
        return "thr"
    return "it"


def _scan_details(store, year: int, f: Facts, rows: list) -> None:
    """过一遍全年明细：心率分区、地图格子、大日子轨迹、天气、出发习惯。

    这些都在 `activity_detail` 里（series.points / track / weather），
    2026 年实测 550/550 都有 series 与 weather，444/550 有 GPS 轨迹
    （室内跑步没有）。所以年报不需要只做「汇总层」，强度、剖面、天气都能出。
    """
    from . import explore

    def prof() -> tuple[float, float]:
        try:
            from . import sports

            p = (sports.config().get("sport_profiles", {})
                 .get("run", {}))
            return float(p.get("lthr") or 0), float(p.get("max_hr") or 0)
        except Exception:        # noqa: BLE001 - 没配运动档案就跳过强度
            return 0.0, 0.0

    lthr, hrmax = prof()
    # 运动设置（LTHR/最大心率）是**每台设备本地的 config.json**，不跟着同步走：
    # 手机没填过的话这里就是 0，以前强度屏只能空着并误报「没有心率数据」。
    # 退回用今年跑步记录里最高的 max_hr 作基准（*0.90，与 trainload 口径一致），
    # 并在界面上写明是估算值。
    est = False
    if not (lthr or hrmax):
        best = 0.0
        for r in rows:
            if is_run(r):
                v = _num(r.get("max_hr"))
                if 120 <= v <= 230:
                    best = max(best, v)
        if best:
            hrmax, est = best, True
    f.hr_profile = {"lthr": round(lthr, 1), "max_hr": round(hrmax, 1),
                    "estimated": est}
    cov = {"activities": len(rows), "detail": 0, "series": 0,
           "track": 0, "weather": 0, "daily": 0}
    zone = {"easy": 0.0, "thr": 0.0, "it": 0.0}
    cells: set[str] = set()
    lats: list[float] = []
    lons: list[float] = []
    places: set[tuple[float, float]] = set()     # 0.01° 去重后的落点（判省份用）
    temps: list[tuple[float, str]] = []
    big_id = str(f.longest.get("id") or "")
    big_payload = None
    hour = [0] * 24
    wday = [0] * 7
    starts: list[tuple[int, str]] = []

    # 出发时段用 activities.start_ts（明细里没有本地时区信息）
    for r in rows:
        ts = str(r.get("start_ts") or "")
        try:
            t = dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
        except ValueError:
            continue
        hour[t.hour] += 1
        wday[t.weekday()] += 1
        starts.append((t.hour * 60 + t.minute, t.strftime("%H:%M")))
    f.start_hours = hour
    f.weekday = wday
    if starts:
        f.earliest = min(starts)[1]
        f.latest = max(starts)[1]

    z5 = [0.0] * 5          # 手表口径心率五区（Z1–Z5）秒数：佳明 raw.hrTimeInZone_1..5
    q = store.conn.execute(
        "SELECT a.activity_id, a.type, a.raw, d.payload"
        " FROM activities a LEFT JOIN activity_detail d"
        "   ON d.activity_id = a.activity_id"
        " WHERE a.date BETWEEN ? AND ?",
        (f"{year}-01-01", f"{year}-12-31"))
    for r in q:
        run = is_run({"type": r["type"]})
        raw_z = None
        if run and r["raw"]:
            try:
                _rj = json.loads(r["raw"]) if isinstance(r["raw"], str) else r["raw"]
            except ValueError:
                _rj = None
            if isinstance(_rj, dict):
                _hv, _hit = [], False
                for i in range(1, 6):
                    _x = _rj.get(f"hrTimeInZone_{i}")
                    if _x is not None:
                        _hit = True
                    _hv.append(max(0.0, _num(_x)))
                if _hit and sum(_hv) > 0:
                    raw_z = _hv
                    for i in range(5):
                        z5[i] += _hv[i]
        if not r["payload"]:
            continue
        cov["detail"] += 1
        try:
            p = json.loads(r["payload"])
        except ValueError:
            continue
        pts = ((p.get("series") or {}).get("points") or [])
        if pts:
            cov["series"] += 1
        tr = p.get("track") or []
        if tr:
            cov["track"] += 1
        if p.get("weather"):
            cov["weather"] += 1

        if not run:
            continue

        # 高驰明细里的心率区间（秒数）兜底：佳明 raw 有 hrTimeInZone_1..5，
        # 高驰只有 detail.hr_zones；两边都是「手表按用户设置算出来的五区」
        if raw_z is None:
            _hz = p.get("hr_zones") if isinstance(p, dict) else None
            if isinstance(_hz, list) and _hz:
                _cv = [max(0.0, _num(z.get("seconds") if isinstance(z, dict) else z))
                       for z in _hz[:5]]
                _cv += [0.0] * (5 - len(_cv))
                if sum(_cv) > 0:
                    for i in range(5):
                        z5[i] += _cv[i]

        # 心率分区：按相邻点时间加权；断档 >30 s 跳过（暂停/信号丢）
        if pts and (lthr or hrmax):
            for a, b in zip(pts, pts[1:]):
                try:
                    gap = float(b.get("t") or 0) - float(a.get("t") or 0)
                except (TypeError, ValueError):
                    continue
                if gap <= 0 or gap > 30:
                    continue
                z = _zone(float(a.get("hr") or 0), lthr, hrmax)
                if z:
                    zone[z] += gap

        # 探索格子（只算跑步轨迹）
        for pt in tr:
            try:
                lat, lon = float(pt[0]), float(pt[1])
            except (TypeError, ValueError, IndexError):
                continue
            cells.add(explore.cell_of(lat, lon))
            lats.append(lat)
            lons.append(lon)
            places.add((round(lat, 2), round(lon, 2)))

        w = p.get("weather") or {}
        temp = w.get("temp_c")
        if temp is not None:
            try:
                temps.append((float(temp), str(r["activity_id"])))
            except (TypeError, ValueError):
                pass

        if big_id and str(r["activity_id"]) == big_id:
            big_payload = p

    tot5 = sum(z5)
    if tot5 >= 600:
        f.hr_zones = [round(v / tot5, 3) for v in z5]
        try:
            from . import hrzones as _HZ
            f.hr_zone_names = list(_HZ.zone_descriptions())
        except Exception:        # noqa: BLE001 - 没名字就退回默认中文名
            f.hr_zone_names = []
    total = sum(zone.values())
    if total >= 600:
        f.zones = {k: round(v / total, 3) for k, v in zone.items()}
    elif not (lthr or hrmax):
        # 没有心率档案、也没有任何可估算的最高心率
        f.zones_reason = "no_profile"
    elif not cov["series"]:
        f.zones_reason = "no_detail"     # 明细还没拉（没逐点序列）
    elif total > 0:
        f.zones_reason = "too_little"    # 有心率但全年不到 10 分钟
    else:
        f.zones_reason = "no_hr"         # 明细里没有心率字段
    # 图上的格子要**分片**：2026 跨了西安、陇南、云南、北京……全画进去
    # 取景要装 1400 km，每格不到一个像素，等于什么都没有。取最大的一片，
    # 其余只报「还去过 N 片」。
    groups = explore.cluster_cells(sorted(cells), step=0.5) if cells else []
    main = groups[0] if groups else []
    f.map_other = max(0, len(groups) - 1)
    if main:
        pts = [explore.cell_center(c) for c in main]
        # 主片区可能沿走廊连到邻市（西安→铜川 100 km），全画进去格子会小到
        # 看不见。以格子中位数为中心，只留 30 km 内，其余的单独报数量。
        mla = statistics.median(a for a, _ in pts)
        mlo = statistics.median(b for _, b in pts)

        def near(a, b):
            dy = (a - mla) * 111.32
            dx = (b - mlo) * 111.32 * math.cos(math.radians(mla))
            return (dx * dx + dy * dy) ** 0.5 <= 30.0

        local = [c for c in main
                 if near(*explore.cell_center(c))]
        f.map_far = len(main) - len(local)
        f.map_cells = local or main
        f.cells = len(f.map_cells)
        lp = [explore.cell_center(c) for c in f.map_cells]
        f.map_bbox = [round(min(a for a, _ in lp), 3),
                      round(min(b for _, b in lp), 3),
                      round(max(a for a, _ in lp), 3),
                      round(max(b for _, b in lp), 3)]
        side = explore.CELL_M / explore.M_PER_DEG * 111.32
        f.map_km2 = round(len(f.map_cells) * side * side
                          * math.cos(math.radians(mla)), 1)
    f.coverage = cov

    # 今年跑过的省级行政区：用轨迹落点套简化省界（chinamap，纯本机、不联网）
    if places:
        from . import chinamap
        lit: set[str] = set()
        for _la, _lo in places:
            _p = chinamap.province_of(_la, _lo)
            if _p:
                lit.add(_p)
        f.provinces = [k for k in chinamap.ORDER if k in lit]

    if temps:
        hot = max(temps, key=lambda x: x[0])
        cold = min(temps, key=lambda x: x[0])
        f.weather = {
            "hot": {"temp": round(hot[0], 1), "date": _date_of(store, hot[1])},
            "cold": {"temp": round(cold[0], 1), "date": _date_of(store, cold[1])},
            "freeze_days": sum(1 for t, _ in temps if t <= 0),
            "hot_days": sum(1 for t, _ in temps if t >= 30),
            "days": len(temps),
        }

    if big_payload:
        pts = ((big_payload.get("series") or {}).get("points") or [])
        prof_pts = []
        for pt in _thin(pts, 180):
            try:
                prof_pts.append([round(float(pt.get("dist") or 0) / 1000.0, 2),
                                 round(float(pt.get("ele") or 0))])
            except (TypeError, ValueError):
                continue
        f.big_day = {
            "id": big_id, "date": f.longest.get("date"),
            "km": f.longest.get("km"), "hours": f.longest.get("hours"),
            "ascent": f.longest.get("ascent"),
            "name": f.longest.get("name") or "",
            "same_day": f.same_day,
            "track": [[round(a, 5), round(b, 5)] for a, b in _thin(
                [(pt[0], pt[1]) for pt in (big_payload.get("track") or [])
                 if len(pt) >= 2], 160)],
            "profile": prof_pts,
        }

    # 周里程 / 周负荷 / CTL（42 天指数）
    daily_load: dict[str, float] = {}
    weekly: dict[tuple, dict] = {}
    for r in rows:
        d = _d(r.get("date"))
        if not d:
            continue
        key = d.isocalendar()[:2]
        w = weekly.setdefault(key, {"start": d.isoformat(), "km": 0.0, "load": 0.0})
        if d.isoformat() < w["start"]:
            w["start"] = d.isoformat()
        if is_run(r):
            w["km"] += _num(r.get("distance_m")) / 1000.0
        load = _num(r.get("load"))
        w["load"] += load
        daily_load[d.isoformat()] = daily_load.get(d.isoformat(), 0.0) + load
    ctl = 0.0
    cur = dt.date(year, 1, 1)
    last = max([_d(r.get("date")) or cur for r in rows] or [cur])
    rows_out = []
    while cur <= last:
        ctl += (daily_load.get(cur.isoformat(), 0.0) - ctl) / 42.0
        wk = weekly.get(cur.isocalendar()[:2])
        if wk is not None and (not rows_out or rows_out[-1]["start"] != wk["start"]):
            pass
        cur += dt.timedelta(days=1)
    for key in sorted(weekly):
        wk = weekly[key]
        # 用该周最后一天的 CTL 近似：结算到周起点再滚 7 天
        d0 = _d(wk["start"])
        c = 0.0
        if d0:
            dd = dt.date(year, 1, 1)
            while dd <= d0 + dt.timedelta(days=6) and dd <= last:
                c += (daily_load.get(dd.isoformat(), 0.0) - c) / 42.0
                dd += dt.timedelta(days=1)
        rows_out.append({"start": wk["start"], "km": round(wk["km"], 1),
                         "load": round(wk["load"]), "ctl": round(c, 1)})
    f.load_weekly = rows_out


def _date_of(store, aid: str) -> str:
    try:
        row = store.conn.execute(
            "SELECT date FROM activities WHERE activity_id=?", (aid,)).fetchone()
        return str(row["date"]) if row else ""
    except Exception:            # noqa: BLE001
        return ""


def _body_stats(store, year: int, f: Facts) -> None:
    """身体账本。样本不够就标 ok=False，页面整屏跳过，不拿 5 天数据画趋势。"""
    q = store.conn.execute(
        "SELECT date, sleep_score, resting_hr, hrv_night, weight_kg,"
        "       body_fat_pct, vo2max FROM daily"
        " WHERE date BETWEEN ? AND ? ORDER BY date",
        (f"{year}-01-01", f"{year}-12-31")).fetchall()
    f.coverage["daily"] = len(q)
    sleep = [r["sleep_score"] for r in q if r["sleep_score"]]
    rhr = [(r["date"], r["resting_hr"]) for r in q if r["resting_hr"]]
    hrv = [r["hrv_night"] for r in q if r["hrv_night"]]
    weight = [(r["date"], r["weight_kg"]) for r in q if r["weight_kg"]]
    vo2 = [(r["date"], r["vo2max"]) for r in q if r["vo2max"]]
    out = {
        "sleep_avg": round(statistics.mean(sleep), 1) if sleep else 0,
        "sleep_days": len(sleep),
        "hrv_avg": round(statistics.mean(hrv), 1) if hrv else 0,
        "hrv_days": len(hrv),
        "rhr_days": len(rhr),
        "weight_days": len(weight),
        "vo2_days": len(vo2),
    }
    # 月度三条线（睡眠/静息心率/HRV），身体屏画 sparkline 用
    by_month: dict[int, dict] = {}
    for r in q:
        m = int(str(r["date"])[5:7])
        b = by_month.setdefault(m, {"sleep": [], "rhr": [], "hrv": []})
        if r["sleep_score"]:
            b["sleep"].append(r["sleep_score"])
        if r["resting_hr"]:
            b["rhr"].append(r["resting_hr"])
        if r["hrv_night"]:
            b["hrv"].append(r["hrv_night"])
    out["monthly"] = [
        {"m": m,
         "sleep": round(statistics.mean(v["sleep"]), 1) if v["sleep"] else None,
         "rhr": round(statistics.mean(v["rhr"]), 1) if v["rhr"] else None,
         "hrv": round(statistics.mean(v["hrv"]), 1) if v["hrv"] else None}
        for m, v in sorted(by_month.items())]

    if rhr:
        # **首尾用月均，不用单日**：单日静息心率受前一天强度、睡眠、酒精影响
        # 能差 5–8 次，拿 1 月 1 日和 12 月 10 日两点相减，会得出「全年 -6」
        # 这种吓人又不真实的结论（实际月均是 51 → 50）。
        rms = [m["rhr"] for m in out["monthly"] if m["rhr"]]
        out["rhr_start"] = round(rms[0]) if rms else rhr[0][1]
        out["rhr_end"] = round(rms[-1]) if rms else rhr[-1][1]
        out["rhr_delta"] = out["rhr_end"] - out["rhr_start"]
    if weight:
        out["weight_start"] = round(weight[0][1], 1)
        out["weight_end"] = round(weight[-1][1], 1)
        out["weight_delta"] = round(weight[-1][1] - weight[0][1], 1)
    if vo2:
        out["vo2_start"] = vo2[0][1]
        out["vo2_end"] = vo2[-1][1]
    # 门槛：睡眠/HRV ≥120 天、体重 ≥60 天。分享图默认不显示体重绝对值。
    out["ok"] = bool(out["sleep_days"] >= 120 or out["hrv_days"] >= 90)
    out["weight_ok"] = out["weight_days"] >= 60
    f.body = out


def missing_details(store, year: int) -> list[dict]:
    """这一年里缺明细（没有 series.points）的活动。

    年报的强度、地图、大日子都依赖明细；新装/换机时库里只有活动摘要，
    必须先补。`tools/year_backfill.py` 按这个清单逐条抓，带限速。
    """
    out = []
    for r in store.activities(f"{year}-01-01", f"{year}-12-31"):
        det = store.get_detail(str(r.get("activity_id") or "")) or {}
        if not (det.get("series") or {}).get("points"):
            out.append(dict(r))
    return out


def build(store, year: int, today: dt.date | None = None) -> dict:
    """年报入口：返回一份可直接写 JSON 的结果。数据不足时 `ok=False`。"""
    f = collect(store, year, today)
    if f.activities < MIN_ACTIVITIES:
        return {"ok": False, "year": year,
                "error": f"今年只有 {f.activities} 次活动，先跑几次再看年报"}
    return {"ok": True, "year": year, "facts": f.as_dict(),
            "keywords": keywords(f)}

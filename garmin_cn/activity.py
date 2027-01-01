"""单次活动明细：抓分圈 / 1Hz 时序 / 轨迹 / 天气，修正步频与步幅后落库。

为什么要自己重算步频和步幅
------------------------
佳明 /gc-api 的字段定义与直觉不同：

* ``directRunCadence``      —— **单侧**步频（一步/单腿），一路是总步频的 1/2
* ``directDoubleCadence``   —— 总步频（steps/min），这个才是我们看的「步频」

实测 3 次活动，``doubleCadence / runCadence`` 的中位数都是 2.00。用户在
Connect 上看到的 93–98，就是单侧值被当成总步频显示了。

更麻烦的是活动级汇总 ``averageRunningCadenceInStepsPerMinute``：它是全样本
（含停顿、走、单侧值）的混合平均，同样不可信。例：2026-09-03 那次 13.51km
@4'48"，汇总步频 116.9、步幅 157cm；按配速反推真实值应约 180 spm / 116cm。

因此本模块的原则是：**汇总字段一律不用，全部从 1Hz 时序重算**。
步幅也不再采信 ``directStrideLength``，直接用 speed / cadence 推：
    stride_cm = speed(m/s) * 60 / cadence(spm) * 100
"""
from __future__ import annotations

import datetime as dt
import json
import math
import statistics
from typing import Any

from .metrics import num

# 跑步判定：低于这个速度视为走或停（m/s）
SPEED_RUN = 2.2
# 合法跑步步频区间，超出视为脏数据
CAD_LO, CAD_HI = 120.0, 235.0
# 合法步幅区间（cm）
STRIDE_LO, STRIDE_HI = 55.0, 240.0
# 落库时序点数上限（1Hz 全量对 42km 是 3000+ 点，压到 600 足够画图）
SERIES_POINTS = 600
# 轨迹点数上限。原来是 420，但**抽稀方式错了**：按索引等分（每 N 个取 1），
# 曲线被拉直——同一条 4.7 km 的跑步，420 个等分点连起来只有 3.1 km，
# 形状已经不是他跑的那条路了（用户反馈「离真实形状差很远」）。
# 现在改成 Douglas-Peucker 保拐点抽稀，上限提到 900；典型跑步 500–900 点，
# 42 km 马拉松按 1Hz 也压得住。
#
# 超长活动（2027-01-02 用户报「203 km 接力轨迹糊成一片」）固定 900 点不够：
# 900 点摊到 203 km 上 225 m 才一个点，折线把弯道全切掉，上百圈叠在一起
# 就成了实心糊团。改成按里程给预算（每 TRACK_STEP_M 米一个点），
# 下限 900 保持短活动口径不变，封顶 TRACK_POINTS_MAX。
TRACK_POINTS = 900
TRACK_POINTS_MAX = 4000      # 203 km 接力也够每 ~50 m 一个点
TRACK_STEP_M = 10.0          # 理想点距（米）
# 抽稀容差：占 bbox 长边的比例。0.15% 在 390px 宽的卡片上不到 0.6px，
# 肉眼分辨不出，但能把 3000 点的原始轨迹压到几百点。
TRACK_TOL = 0.0015


# ---------------------------------------------------------------- 时序解析
def _cols(details: dict) -> dict[str, list]:
    desc = {m["key"]: m["metricsIndex"] for m in details.get("metricDescriptors") or []}
    rows = details.get("activityDetailMetrics") or []
    out: dict[str, list] = {}
    for key, idx in desc.items():
        out[key] = [r["metrics"][idx] if idx < len(r["metrics"]) else None for r in rows]
    return out


def _fix_cadence(cad: float | None, dcad: float | None,
                 speed: float | None) -> tuple[float | None, bool]:
    """取总步频，并标记这个采样点是否做过单位换算。

    ``directRunCadence`` 是单侧步频（比值实测恒为 2.00），``directDoubleCadence``
    才是总步频。返回 (步频, 是否换算过)，后者用于在图上报出「校准了多少点」。
    """
    fixed = False
    if num(dcad):
        v = num(dcad)
    elif num(cad):
        v, fixed = num(cad) * 2, True
    else:
        return None, False
    # 双保险：速度明显是跑动，但步频落在单侧区间 → 判定为未翻倍
    if v < CAD_LO and (num(speed) or 0) >= 2.5:
        v, fixed = v * 2, True
    return (v, fixed) if CAD_LO <= v <= CAD_HI else (None, fixed)


def build_series(details: dict, *, keep: int | None = None, sport: str = "") -> dict:
    """把 details 展开并清洗成绘图用的序列。

    ``directTimestamp`` 是**毫秒**，这里统一换算成秒（与分圈 startTimeGMT 对齐）。
    ``keep=None`` 保留全量，供统计与分圈计算；给定值时均匀抽稀，供落库。
    """
    c = _cols(details)
    n = len(c.get("directTimestamp") or [])
    ts = c.get("directTimestamp") or [None] * n
    spd = c.get("directSpeed") or [None] * n
    hr = c.get("directHeartRate") or [None] * n
    ele = c.get("directElevation") or [None] * n
    dist = c.get("sumDistance") or [None] * n
    cad_raw = c.get("directRunCadence") or [None] * n
    dcad = c.get("directDoubleCadence") or [None] * n
    pwr = c.get("directPower") or [None] * n
    from .sports import family
    bike = family(sport) == "bike" or (not sport and "directBikeCadence" in c)
    bike_cad = c.get("directBikeCadence") or c.get("directCadence") or [None] * n
    bb = c.get("directBodyBattery") or [None] * n
    gap = c.get("directGradeAdjustedSpeed") or [None] * n

    rows: list[dict] = []
    rescaled = 0
    for i in range(n):
        s = num(spd[i])
        if bike:
            v = num(bike_cad[i])
            cad, scaled = (v if v is not None and 0 <= v <= 250 else None), False
        else:
            cad, scaled = _fix_cadence(cad_raw[i], dcad[i], s)
        rescaled += 1 if scaled else 0
        stride = None
        if not bike and s and cad and s > 0:
            stride = s * 60.0 / cad * 100.0
            if not (STRIDE_LO <= stride <= STRIDE_HI):
                stride = None
        t = num(ts[i])
        if t and t > 1e11:          # 毫秒 → 秒
            t = t / 1000.0
        rows.append({
            "t": t, "spd": s, "hr": num(hr[i]), "cad": cad, "stride": stride,
            "ele": num(ele[i]), "dist": num(dist[i]), "pwr": num(pwr[i]),
            "bb": num(bb[i]), "gap": num(gap[i]),
        })

    if keep and len(rows) > keep:
        step = len(rows) / keep
        rows = [rows[min(int(i * step), len(rows) - 1)] for i in range(keep)]
    # 修正过的点保留 fixed 标记，出图时可以标出来（用户要求「修正而非置空」要可见）
    rows_fixed = _repair_outliers(rows)
    return {"points": rows, "repaired": rows_fixed, "rescaled": rescaled}


def _repair_outliers(rows: list[dict], tol: float = 0.30) -> int:
    """修正步幅离群点（不丢弃）。

    速度与步频来自不同通道，起停切换时会错位，算出 186cm/129spm 这种自洽但
    物理上说不通的组合。以全活动步幅中位数为基准：

    * 步幅 ≈ 2 倍中位数 → 该段步频被记成单侧值，步频 ×2、步幅 ÷2
    * 步幅 ≈ 0.5 倍     → 步频被重复计数，步频 ÷2、步幅 ×2
    * 其余离群          → 步幅夹回 [0.7, 1.3] × 中位数，步频按 speed 守恒反推

    返回修正的采样点数。
    """
    vals = [p["stride"] for p in rows if p["stride"]]
    if len(vals) < 20:
        return 0
    med = statistics.median(vals)
    lo, hi = med * (1 - tol), med * (1 + tol)
    fixed = 0
    for p in rows:
        st, cad = p["stride"], p["cad"]
        if not st or not cad or lo <= st <= hi:
            continue
        if st > hi:
            if cad < 120:                  # 步频是单侧值 → 翻倍，步幅减半
                p["cad"] = min(CAD_HI, cad * 2)
                p["stride"] = st / 2
            else:                          # 其他原因（GPS 漂移等）→ 步幅夹回上界
                p["stride"] = hi
        else:
            if cad > 180:                  # 步频被重复计数 → 减半，步幅翻倍
                p["cad"] = max(CAD_LO, cad / 2)
                p["stride"] = st * 2
            else:
                p["stride"] = lo
        p["fixed"] = True
        fixed += 1
    return fixed


def aggregate(points: list[dict], sport: str = "") -> dict:
    """基于清洗后的时序算统计量，只统计「确实在跑」的样本。"""
    from .sports import family
    bike = family(sport) == "bike"
    run = points if bike else [p for p in points if (p["spd"] or 0) >= SPEED_RUN and p["cad"]]
    cad = [p["cad"] for p in run if p.get("cad") is not None]
    stride = [p["stride"] for p in run if p["stride"]]
    hr = [p["hr"] for p in run if p["hr"]]
    pwr = [p["pwr"] for p in run if p.get("pwr") is not None]

    def _avg(xs):
        return round(statistics.fmean(xs), 1) if xs else None

    def _p(xs, q):
        if not xs:
            return None
        xs = sorted(xs)
        return round(xs[min(int(len(xs) * q), len(xs) - 1)], 1)

    bands = {"<170": 0, "170-180": 0, "180-190": 0, "≥190": 0}
    for v in cad:
        if v < 170:
            bands["<170"] += 1
        elif v < 180:
            bands["170-180"] += 1
        elif v < 190:
            bands["180-190"] += 1
        else:
            bands["≥190"] += 1
    total = sum(bands.values()) or 1

    # 心率漂移：跑动样本前半 vs 后半（配速同步给出，避免误判）
    drift = None
    if len(run) >= 20:
        h1, h2 = run[: len(run) // 2], run[len(run) // 2:]
        hr1 = [p["hr"] for p in h1 if p["hr"]]
        hr2 = [p["hr"] for p in h2 if p["hr"]]
        sp1 = [p["spd"] for p in h1 if p["spd"]]
        sp2 = [p["spd"] for p in h2 if p["spd"]]
        if hr1 and hr2 and sp1 and sp2:
            drift = {
                "hr_first": round(statistics.fmean(hr1)), "hr_second": round(statistics.fmean(hr2)),
                "pace_first": round(1000 / statistics.fmean(sp1)),
                "pace_second": round(1000 / statistics.fmean(sp2)),
            }

    return {
        "cad_avg": _avg(cad), "cad_p95": _p(cad, 0.95), "cad_max": (max(cad) if cad else None),
        "stride_avg": _avg(stride), "hr_run_avg": _avg(hr), "pwr_run_avg": _avg(pwr),
        "run_samples": len(run), "all_samples": len(points),
        "cad_bands": {k: round(v / total * 100) for k, v in bands.items()},
        "drift": drift,
    }


# ---------------------------------------------------------------- 分圈
def build_laps(splits: dict, points: list[dict], sport: str = "") -> list[dict]:
    """分圈距离/用时取服务端，步频与步幅按时间窗从时序重算。"""
    laps: list[dict] = []
    from .sports import family
    bike = family(sport) == "bike"
    for l in (splits.get("lapDTOs") or []):
        t0 = _parse_gmt(l.get("startTimeGMT"))
        dur = num(l.get("duration")) or 0
        # `lapDTOs.duration` 是**经过时间**：这一段里等红灯/拍照都算进去，配速就
        # 偏慢。佳明 App 的分段表显示的是计时时间（自动暂停不算），所以有停顿的
        # 那一段会和 App 对不上 —— 用户这次 7-8 段差 77 秒就是一次停顿。
        # `movingDuration` 是佳明自己的移动时间口径，优先用它。
        mv = num(l.get("movingDuration") or l.get("movingDurationInSecs")) or 0
        if 0 < mv < dur:
            dur = mv
        cad, stride, hr = [], [], []
        if t0:
            t_end = t0 + dur
            for p in points:
                t = p["t"]
                if not t or not (t0 <= t <= t_end):
                    continue
                if bike or ((p["spd"] or 0) >= SPEED_RUN and p["cad"]):
                    if p.get("cad") is not None:
                        cad.append(p["cad"])
                    if p["stride"]:
                        stride.append(p["stride"])
                    if p["hr"]:
                        hr.append(p["hr"])
        d = num(l.get("distance")) or 0
        laps.append({
            "idx": l.get("lapIndex"),
            "dist_m": round(d, 1),
            "dur_s": round(dur, 1),
            "pace_s": round(dur / (d / 1000)) if d > 50 else None,
            "hr_avg": round(statistics.fmean(hr)) if hr else num(l.get("averageHR")),
            "hr_max": l.get("maxHR"),
            "cad": round(statistics.fmean(cad), 1) if cad else num(l.get("averageBikeCadence")) if bike else None,
            "stride": round(statistics.fmean(stride), 1) if stride else None,
            "ele_gain": num(l.get("elevationGain")),
            # 佳明自己标的强度类型（WARMUP/ACTIVE/RECOVERY/COOLDOWN）。
            # 结构化训练课的「间歇」结构就靠这个字段，比按配速猜准得多，
            # 也正是之前漏读的那个 —— 所以爬楼/间歇课会在图上退化成
            # 「每公里 6 圈」（2026-12-03 用户报的「分圈标记丢了」）。
            "intensity": (l.get("intensityType") or None),
            # 课表步骤：结构化课里手表常按 1 km 自动圈记，但每圈都知道自己
            # 属于哪个训练步骤（wktIndex/wktStepIndex）。`build_laps` 末尾按
            # 它归组成「步骤圈」，分圈表与配速图才对得上佳明 App 的间歇页。
            "wkt": l.get("wktIndex"),
            "step": l.get("wktStepIndex"),
            "cad_server": num(l.get("averageBikeCadence" if bike else "averageRunCadence")),
            "pwr_avg": num(l.get("averagePower")),
            "stride_server": num(l.get("strideLength")),
            "is_partial": d < 100,
        })
    # 1 km 自动圈 + 课表步骤 → 合并成「一圈 = 一个步骤」；不适用时原样返回
    from kernel import interval as _IV

    return _IV.merge_steps(laps)


def _parse_gmt(s: str | None) -> float | None:
    """'2026-11-01T03:12:53.0' -> epoch 秒。"""
    if not s:
        return None
    try:
        s = s.replace("Z", "").split(".")[0]
        return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%S").replace(
            tzinfo=dt.timezone.utc).timestamp()
    except ValueError:
        return None


# ---------------------------------------------------------------- 轨迹
def _dp_keep(xs: list[float], ys: list[float], tol: float) -> list[int]:
    """Douglas-Peucker：返回要保留的下标。

    和「每 N 个取 1」的区别：等分抽稀不管几何形状，一段 3 km 的直路和
    15 个连续的发夹弯会被同样对待——弯被切掉，形状就假了。DP 按「离弦
    多远」决定去留，拐点全留着、直路只留两端。

    用显式栈而不是递归：一条 3000 点的轨迹递归深度可能到几百，Python 默认
    递归上限 1000 看着够，但真撞上就抛异常，没必要冒这个险。
    """
    n = len(xs)
    if n < 3:
        return list(range(n))
    keep = [False] * n
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        i, j = stack.pop()
        if j <= i + 1:
            continue
        x0, y0, x1, y1 = xs[i], ys[i], xs[j], ys[j]
        dx, dy = x1 - x0, y1 - y0
        seg = math.hypot(dx, dy)
        best, idx = 0.0, -1
        for k in range(i + 1, j):
            if seg <= 1e-9:
                d = math.hypot(xs[k] - x0, ys[k] - y0)
            else:
                d = abs(dy * (xs[k] - x0) - dx * (ys[k] - y0)) / seg
            if d > best:
                best, idx = d, k
        if best > tol and idx > 0:
            keep[idx] = True
            stack.append((i, idx))
            stack.append((idx, j))
    return [i for i, k in enumerate(keep) if k]


def dp_keep(xs: list[float], ys: list[float], tol: float) -> list[int]:
    """Douglas-Peucker 保留下来的下标（对外版）。

    周报 / 月报要在**投影后的像素空间**里抽稀——那时容差可以直接按「差几个
    像素」给，不同大小的格子自动拿到合适的点数。Activity 内部用的是同一套
    实现，只是它作用在米的坐标系里。
    """
    return _dp_keep(xs, ys, tol)


def _xy_meters(pts: list) -> tuple[list[float], list[float]]:
    """轨迹点 → 以平均纬度为基准的米制平面坐标（等距圆柱近似）。"""
    lat0 = sum(p[0] for p in pts) / len(pts)
    kx = 111320.0 * abs(math.cos(math.radians(lat0)))
    xs = [p[1] * kx for p in pts]
    ys = [p[0] * 110540.0 for p in pts]
    return xs, ys


def track_budget(total_m: float) -> int:
    """按里程算轨迹点数预算：每 10 m 一个点，短距离沿用 900，封顶 4000。

    10 km → 1000 点，42 km → 4000 点，203 km → 4000 点（约 50 m/点）。
    短活动（<9 km）仍拿 900 点，和旧口径一致；长活动不该被固定上限砍细。
    """
    if not total_m or total_m <= 0:
        return TRACK_POINTS
    return int(max(TRACK_POINTS, min(TRACK_POINTS_MAX, round(total_m / TRACK_STEP_M))))


def _arc_resample(pts: list, keep: int) -> list:
    """按**累计长度**等距抽 keep 个点（含首尾）。

    以前按 DP 结果的下标等分：直路只留两端、弯道留了几十个点，再按索引
    抽就会弯道密、直路稀——密度跟着拐点数量走，不是跟着路走。绕圈活动
    每圈拐点数不同，点的疏密还会一圈一个样。
    """
    n = len(pts)
    if keep <= 0 or n <= keep:
        return list(pts)
    xs, ys = _xy_meters(pts)
    acc = [0.0] * n
    for i in range(1, n):
        acc[i] = acc[i - 1] + math.hypot(xs[i] - xs[i - 1], ys[i] - ys[i - 1])
    total = acc[-1]
    if total <= 0:
        return list(pts[:keep])
    out = []
    j = 0
    for i in range(keep):
        target = total * i / (keep - 1)
        while j < n - 1 and acc[j] < target:
            j += 1
        out.append(pts[j])
    return out


def build_track(details: dict | None, *, keep: int | None = None,
                pts: list | None = None) -> list[list[float]]:
    """抽稀轨迹。`pts` 可直接给 [[lat, lon], ...]（从 `detail["route"]` 重建时用）。

    `keep=None` 按轨迹总长取预算（`track_budget`）；给定 `keep` 则照旧固定点数。
    """
    if pts is None:
        poly = ((details or {}).get("geoPolylineDTO") or {}).get("polyline") or []
        pts = [[p["lat"], p["lon"]] for p in poly
               if p.get("valid", True) and p.get("lat") is not None
               and p.get("lon") is not None]
    if len(pts) < 3:
        return [list(p) for p in pts]
    xs, ys = _xy_meters(pts)
    if keep is None:
        total = sum(math.hypot(xs[i] - xs[i - 1], ys[i] - ys[i - 1])
                    for i in range(1, len(pts)))
        keep = track_budget(total)
    if len(pts) <= keep:
        return [list(p) for p in pts]
    # 先按几何形状抽稀（保拐点），压不下来再按弧长等距抽——
    # 两条都保形，和原来的「按索引等分」不是一回事。
    span = max(max(xs) - min(xs), max(ys) - min(ys))
    idx = _dp_keep(xs, ys, max(1.0, span * TRACK_TOL))
    thin = [pts[i] for i in idx]
    if len(thin) <= keep:
        return thin
    return _arc_resample(thin, keep)


def detail_track(detail: dict, *, keep: int | None = None) -> list:
    """活动图/回放用的轨迹：优先用 `route` 里未抽稀的原始折线重抽。

    `detail["track"]` 落库时被抽稀过，老缓存固定 900 点封顶——203 km 的
    接力摊下来 225 m 才一个点，折线跨过弯道、多圈叠加就成了糊团。
    `detail["route"]` 存的是完整 lat/lon 折线（佳明、高驰都落），所以老
    活动不用重抓明细：route 比 track 密时按 `build_track` 的里程预算重建。
    route 缺失或没更密（室内、旧高驰缓存）就用原来的 track。
    """
    track = detail.get("track") or []
    rt = detail.get("route") or {}
    lats, lons = rt.get("lat") or [], rt.get("lon") or []
    n = min(len(lats), len(lons))
    if n < 2 or n <= len(track):
        return track
    pts = [[float(lats[i]), float(lons[i])] for i in range(n)]
    return build_track(None, pts=pts, keep=keep)


def projector(track: list[list[float]], w: float, h: float, pad: float = 6.0):
    """等距圆柱投影：返回 (轨迹点, 任意点映射函数)。

    标注点（住宿、起终点）必须跟轨迹用**同一套**缩放和偏移，否则会标到
    错位置；把变换拎出来共用，比在两处各写一遍安全。
    """
    if not track:
        return [], (lambda lat, lon: (0.0, 0.0))
    lats = [p[0] for p in track]
    lons = [p[1] for p in track]
    lat0 = sum(lats) / len(lats)
    kx = 111320.0 * abs(math.cos(math.radians(lat0)))
    ky = 110540.0
    xs = [(lo) * kx for lo in lons]
    ys = [(la) * ky for la in lats]
    minx, maxx = min(xs), max(xs)
    miny, maxy = min(ys), max(ys)
    spanx = (maxx - minx) or 1.0
    spany = (maxy - miny) or 1.0
    scale = min((w - 2 * pad) / spanx, (h - 2 * pad) / spany)
    ox = (w - spanx * scale) / 2
    oy = (h - spany * scale) / 2

    def at(lat: float, lon: float) -> tuple[float, float]:
        return (ox + (lon * kx - minx) * scale, oy + (maxy - lat * ky) * scale)

    return [at(la, lo) for la, lo in zip(lats, lons)], at


def project(track: list[list[float]], w: float, h: float, pad: float = 6.0) -> list[tuple[float, float]]:
    """等距圆柱投影 + 等比缩放，把经纬度压到 w×h 画布内（无底图）。"""
    return projector(track, w, h, pad)[0]


# ---------------------------------------------------------------- 天气
def build_weather(w: dict | None) -> dict | None:
    if not w:
        return None
    f2c = lambda f: round((f - 32) * 5 / 9, 1) if isinstance(f, (int, float)) else None
    return {
        "temp_c": f2c(w.get("temp")),
        "feels_c": f2c(w.get("apparentTemp")),
        "humidity": w.get("relativeHumidity"),
        "wind_dir": w.get("windDirectionCompassPoint"),
        "wind_speed": w.get("windSpeed"),
        "text": (w.get("weatherTypeDTO") or {}).get("desc"),
        "station": (w.get("weatherStationDTO") or {}).get("name"),
    }


# ---------------------------------------------------------------- 对外入口
def build_training(meta: dict | None) -> dict:
    """从活动元数据里取「训练模式」。

    `hasIntensityIntervals` 是佳明对「本次训练是否包含强度间歇」的官方标记
    （设备按训练课执行或手动计圈时写入），等价于「训练里设置了间歇」。
    间歇版式只认这个标记，不再靠速度模式猜——真机 63 条跑步明细里，
    速度判定多认了 10 条佳明未标记的活动。
    """
    m = meta if isinstance(meta, dict) else {}
    atype = ((m.get("activityType") or {}) if isinstance(m.get("activityType"), dict)
             else {}).get("typeKey") or ""
    out = {"workout_id": m.get("workoutId") or None, "type": str(atype or "")}
    # **字段缺失 ≠ 没设置间歇**。单活动接口 `/activity-service/activity/{id}`
    # 根本不返回 hasIntensityIntervals（真机实测），若在这里写死 False，
    # 缓存就会被一个「不知道」冒充成「没有」，间歇版式永远出不来。
    # 只有真的看到这个键才表态；更新鲜的列表 raw 由 resolve_training 覆盖。
    if "hasIntensityIntervals" in m:
        out["interval"] = bool(m.get("hasIntensityIntervals"))
    return out


def training_from_raw(raw) -> dict | None:
    """活动列表 raw 元数据 → 训练模式。离线用，不联网。

    佳明的 `hasIntensityIntervals` 只出现在**活动列表**接口的 raw 里，
    单活动接口没有。raw 里没有这个键就返回 None（不表态），不能返回
    interval=False 去盖掉别处的真值。
    """
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            return None
    if not isinstance(raw, dict) or "hasIntensityIntervals" not in raw:
        return None
    return build_training(raw)


def resolve_training(detail: dict | None, raw) -> dict:
    """训练模式的唯一口径：**活动列表 raw 优先**，明细里的 training 只是缓存。

    真机教训：单活动接口不给这个字段，fetch 存进去的 training 是「未知」，
    甚至可能是历史版本写死的 False。所以只要 raw 里有标记就用 raw，
    raw 没有才退回明细里的缓存值。
    """
    t = training_from_raw(raw)
    if t is not None:
        return t
    cached = ((detail or {}).get("training") or {})
    return cached if isinstance(cached, dict) else {}


def fetch(client, activity_id: int | str, *, with_track: bool = True, sport: str = "") -> dict:
    """抓取并清洗一次活动的完整明细（不落库）。"""
    aid = str(activity_id)
    details = client.get(
        f"/activity-service/activity/{aid}/details?maxChartSize=4000&maxPolylineSize=4000")
    if not isinstance(details, dict) or not details:
        raise ValueError("佳明未返回有效活动明细，请检查活动来源、登录状态或网络后重试")
    splits = client.get(f"/activity-service/activity/{aid}/splits")
    if not isinstance(splits, dict):
        raise ValueError("佳明未返回有效分圈数据，请稍后重试")
    try:
        weather = build_weather(client.get(f"/activity-service/activity/{aid}/weather"))
    except Exception:
        weather = None
    # 训练模式（是否设置间歇）来自活动元数据，与明细/分圈是两个接口。
    # 元数据取不到时**不要**把 interval=False 写死进缓存——那是永久投毒：
    # 之后每次打开都以为「佳明没标记」，间歇版式再也回不来。留空键，
    # 让调用方从活动行 raw 离线回填（见 training_from_raw）。
    training: dict | None
    try:
        training = build_training(client.activity(aid))
    except Exception:
        training = None

    sport = sport or (training or {}).get("type") or ""
    series_full = build_series(details, sport=sport)
    points = series_full["points"]
    summary = aggregate(points, sport=sport)
    summary["repaired"] = series_full.get("repaired", 0)
    summary["rescaled"] = series_full.get("rescaled", 0)
    # 爬升：aggregate 只看时序点，而室内（跑步机 / 楼梯机）没有 GPS 也没有
    # 气压计，`ele` 全是 None，算出来永远是 0。佳明在 summaryDTO 给了
    # elevationGain（跑步机按坡度累计，2026-12-06 实测 18.23 km / 1400 m），
    # 补进来。只在「没有一个点带海拔」时才多请求一次元数据，室外不受影响。
    if not any(isinstance(p.get("ele"), (int, float)) for p in points):
        try:
            meta = client.activity(aid) or {}
            eg = (meta.get("summaryDTO") or {}).get("elevationGain")
            if eg is not None:
                summary["ascent"] = round(float(eg))
        except Exception:
            pass
    # route 是「几何 + 时序」合体，播放器专用；旧 payload 没有这个键，
    # 需要 route 的调用方自己带 force 重抓一次（见 motion.ensure_route）
    from . import route as route_mod
    from .sports import family, profile
    from .cycling import analyze

    return {
        "activity_id": aid,
        "fetched_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "summary": summary,
        "laps": build_laps(splits, points, sport=sport),
        "laps_source": "splits",
        "sport": sport,
        "adapter_version": 4,
        **({"cycling": analyze(points, profile("bike").get("ftp_w"))} if family(sport) == "bike" else {}),
        "series": {"points": _thin(points, SERIES_POINTS)},
        # 心率另存一份 5 秒网格：series 抽稀到 600 点后，4.5 小时的活动
        # 就是 27 秒一格，视频 HUD 的走势图只能画出台阶。这份只有十几 KB。
        "hrgrid": route_mod.hr_grid(points),
        # 距离也存一份网格：回放的配速曲线要在 5 秒粒度上算，而轨迹点被
        # 抽稀成 2 分钟一个，直接用它会画出台阶。
        "dgrid": route_mod.dist_grid(points),
        "track": build_track(details) if with_track else [],
        "route": route_mod.build(details) if with_track else {},
        "weather": weather,
        # 间歇版式的唯一依据；元数据失败时不写这个键，调用方从 raw 回填
        **({"training": training} if training is not None else {}),
    }


def _thin(points: list[dict], keep: int) -> list[dict]:
    if len(points) <= keep:
        return points
    step = len(points) / keep
    return [points[min(int(i * step), len(points) - 1)] for i in range(keep)]


def _laps_by_km(points: list[dict], sport: str = "") -> list[dict]:
    """官方 API 不给分圈，就按 1 km 自行切段。

    个人 API 只有「活动列表 + 单活动 + 每秒流」三个端点，splits/laps 一律 404
    （2026-11 实测）。但绝大多数跑步的自动计圈就是 1 km，按累计距离切出来和
    佳明 App 里看到的一致；手动计圈的间歇课会对不上——那种课本来也该用 App
    里的登录态通道看，这里只是保证「只配了 key」的人有卡可看。
    """
    from .metrics import num
    from .sports import family

    bike = family(sport) == "bike"
    buckets: dict[int, list[dict]] = {}
    for p in points:
        d = num(p.get("dist"))
        if d is None:
            continue
        buckets.setdefault(int(d // 1000), []).append(p)
    laps = []
    for i, (k, seg) in enumerate(sorted(buckets.items())):
        if not seg:
            continue
        t0, t1 = num(seg[0].get("t")) or 0, num(seg[-1].get("t")) or 0
        dur = max(0.0, t1 - t0)
        d0 = num(seg[0].get("dist")) or 0
        d1 = num(seg[-1].get("dist")) or d0
        dist = max(0.0, d1 - d0)
        hrs = [x["hr"] for x in seg if x.get("hr")]
        cads = [x["cad"] for x in seg if x.get("cad") and (bike or (x.get("spd") or 0) >= SPEED_RUN)]
        strides = [x["stride"] for x in seg if x.get("stride") and (x.get("spd") or 0) >= SPEED_RUN]
        gain, prev = 0.0, None
        for x in seg:
            e = num(x.get("ele"))
            if e is not None and prev is not None and e > prev:
                gain += e - prev
            if e is not None:
                prev = e
        laps.append({
            "idx": i + 1, "dist_m": round(dist, 1), "dur_s": round(dur, 1),
            "pace_s": round(dur / (dist / 1000)) if dist > 50 else None,
            "hr_avg": round(statistics.fmean(hrs)) if hrs else None,
            "hr_max": max(hrs) if hrs else None,
            "cad": round(statistics.fmean(cads), 1) if cads else None,
            "stride": round(statistics.fmean(strides), 1) if strides else None,
            "ele_gain": round(gain),
            "cad_server": None, "pwr_avg": None, "stride_server": None,
            "is_partial": dist < 100,
        })
    return laps


def fetch_api(activity_id: int | str, *, sport: str = "",
              with_track: bool = True) -> dict:
    """只用**官方 API key** 抓一次明细（不需要登录态）。

    数据面只有两个端点：
      /activity-service/activity/{id}            → 摘要 + geoPolylineDTO
      /activity-service/activity/{id}/details    → activityDetailMetrics（每秒流）
    分圈、天气、exerciseSets 在个人档位上是 404，所以分圈按 1 km 切。
    """
    from . import garmin_api as GA

    aid = str(activity_id)
    meta = GA.get(f"/activity-service/activity/{aid}")
    fit = None
    try:
        details = GA.get(f"/activity-service/activity/{aid}/details"
                         "?maxChartSize=4000&maxPolylineSize=4000")
    except Exception:          # noqa: BLE001 - cn 个人 API 该端点 404（见下）
        details = None
    if not isinstance(details, dict) or not details.get("metricDescriptors"):
        # 实测（2026-12-19，cn 个人 API key）：`/details` 404、`/splits` 404，
        # 但 `/download-service/files/activity/{id}` 的原始 FIT 200，里面有 1Hz
        # record（心率/速度/距离/海拔/步频/功率/经纬度）。改成从 FIT 合成同款
        # 序列，后面 build_series/aggregate/laps/track 全部照旧。
        from . import fitlaps as _FL2

        fit = _FL2.fetch_fit(aid)
        if not fit:
            raise ValueError("官方 API 没返回活动明细（details 与 FIT 都拿不到）")
        details = _FL2.parse_fit_records(fit)
        if not details.get("activityDetailMetrics"):
            raise ValueError("FIT 里没有 record 时序")
    # 轨迹在摘要里（details 里也有，摘要那份更全）
    if not details.get("geoPolylineDTO"):
        gp = meta.get("geoPolylineDTO")
        if gp:
            details = {**details, "geoPolylineDTO": gp}
    training = build_training(meta)
    sport = sport or str(training.get("type") or "") or \
        str(((meta.get("activityTypeDTO") or {}).get("typeKey")) or "")
    series_full = build_series(details, sport=sport)
    points = series_full["points"]
    summary = aggregate(points, sport=sport)
    summary["repaired"] = series_full.get("repaired", 0)
    summary["rescaled"] = series_full.get("rescaled", 0)
    # 爬升：aggregate 只看时序点，而室内（跑步机 / 楼梯机）没有 GPS 也没有
    # 气压计，`ele` 全是 None，算出来永远是 0。佳明在 summaryDTO 给了
    # elevationGain（跑步机按坡度累计，2026-12-06 实测 18.23 km / 1400 m），
    # 补进来。只在「没有一个点带海拔」时才多请求一次元数据，室外不受影响。
    if not any(isinstance(p.get("ele"), (int, float)) for p in points):
        try:
            # 上面的 meta 就是 GA.get(单活动) 的摘要；旧代码误用未定义的 client
            # 被 except 吞掉 → 室内跑步机/楼梯机爬升永远 0。
            _m = meta if isinstance(meta, dict) else {}
            eg = (_m.get("summaryDTO") or {}).get("elevationGain")
            if eg is not None:
                summary["ascent"] = round(float(eg))
        except Exception:
            pass
    from . import route as route_mod
    from .cycling import analyze
    from .sports import family, profile

    # 分圈：官方 API 数据面没有 /splits（404），但 `/download-service/files/
    # activity/{id}` 能下原始 FIT（只要长期 API key，不用登录态）。FIT 的 lap
    # 消息自带每圈强度与 workout_step，间歇/节奏课合并成「步骤圈」；拿不到
    # FIT 才退回按 1 km 从时序切（无强度/步骤，间歇结构不存在）。
    laps, laps_source = None, "series"
    try:
        from . import fitlaps as _FL

        if fit is not None:            # 兜底路径已经下过 FIT，别重复下载
            _rl = _FL.parse_fit_laps(fit, sport=sport)
            if _rl:
                from kernel import interval as _IV

                laps = _IV.merge_steps(_rl)
        if not laps:
            laps = _FL.build_laps(aid, sport=sport)
        if laps:
            laps_source = "fit"
    except Exception:      # noqa: BLE001 - 解析失败不挡出卡
        laps = None
    if not laps:
        laps = _laps_by_km(points, sport=sport)

    return {
        "activity_id": aid,
        "fetched_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "summary": summary,
        "laps": laps,
        "laps_source": laps_source,
        "sport": sport,
        "adapter_version": 4,
        **({"cycling": analyze(points, profile("bike").get("ftp_w"))}
           if family(sport) == "bike" else {}),
        "series": {"points": _thin(points, SERIES_POINTS)},
        # 心率另存一份 5 秒网格：series 抽稀到 600 点后，4.5 小时的活动
        # 就是 27 秒一格，视频 HUD 的走势图只能画出台阶。这份只有十几 KB。
        "hrgrid": route_mod.hr_grid(points),
        # 距离也存一份网格：回放的配速曲线要在 5 秒粒度上算，而轨迹点被
        # 抽稀成 2 分钟一个，直接用它会画出台阶。
        "dgrid": route_mod.dist_grid(points),
        "track": build_track(details) if with_track else [],
        "route": route_mod.build(details) if with_track else {},
        "weather": None,
        **({"training": training} if training else {}),
    }


def ensure_api(store, activity_id: int | str, *, sport: str = "",
               force: bool = False) -> dict | None:
    """API 通道取明细：库里有旧的就先信旧的，没有才联网抓。

    抓不到返回 None，调用方再退回登录态通道（有账密/会话的人不受影响）。
    """
    from . import garmin_api as GA

    aid = str(activity_id)
    if not GA.usable():
        return None
    if not force:
        got = store.get_detail(aid)
        if got and got.get("adapter_version", 0) >= 2 and (got.get("series") or {}).get("points"):
            return got
    try:
        payload = fetch_api(aid, sport=sport)
    except Exception:          # noqa: BLE001 - 没网/额度/接口变了都算没拿到
        return None
    # fetch_api 只认官方 API key：那个档位的天气端点是 404，拿不到就**永远**
    # 没有天气（活动图少一行、HUD 右上角空着）。这里趁还在线、SSO 也在，补一次
    # 再落库；补不到就算了（渲染时还会再试）。
    try:
        from . import weather as WX
        WX.ensure(aid, payload)
    except Exception:          # noqa: BLE001
        pass
    try:
        store.save_detail(aid, payload)
    except Exception:          # noqa: BLE001 - 落库失败也不影响这次出图
        pass
    return payload


def ensure(store, client, activity_id: int | str, *, force: bool = False) -> dict:
    """取明细：库里有就用库里的，没有就抓一次存进去。"""
    aid = str(activity_id)
    row = store.get_activity(activity_id=aid) or {}
    if not force:
        got = store.get_detail(aid)
        if got:
            from .sports import family
            if family(row.get("type")) != "bike" or got.get("adapter_version", 0) >= 2:
                return got
            try:
                payload = fetch(client, aid, sport=row.get("type") or "")
                store.save_detail(aid, payload)
                return payload
            except Exception:
                # Offline old detail remains usable; never invent missing sensor data.
                return got
    payload = fetch(client, aid, sport=row.get("type") or "")
    store.save_detail(aid, payload)
    return payload

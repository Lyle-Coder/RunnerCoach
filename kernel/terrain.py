# -*- coding: utf-8 -*-
"""地形与掉速：累计下降、每公里爬升、坡度修正配速（GAP）、分块衰减。

为什么单开一个模块
------------------
活动卡要画「每公里爬升 / 累计下降 / 每 5 km 衰减」，这几个数都从同一份
`series` + `laps` 派生。塞进 actcard（2300 行）会让它再长一截，更麻烦的
是没法单独自检——GAP 系数写错 0.3 个点，42 km 的课能差 20 秒，图上根本
看不出来。

口径（写给以后改的人）
----------------------
- 累计下降只从 `series[].ele` 相邻差分算。series 抽稀到 600 点，会**低估**
  起伏，所以这个数只用来回答「有没有下降、大概多少」，不和官方 ascent 相加。
- GAP 只补偿爬升、不扣下降的收益（保守）。系数 3.3%/1% 是 Strava 的经验值，
  越野够用；平路几乎不生效（爬升 10 m/km = 1%，只慢 3.3%）。
- 分块按距离切，允许切开一个 lap（1 km 圈跨块时按距离分摊时间），
  否则 5 km 块永远对齐不到 lap 边界，误差会累积到末块。
"""
from __future__ import annotations

import statistics

GRADE_COST = 3.3          # 每 1% 爬升的配速代价（%）
_BLOCK_MIN_M = 300.0      # 尾块小于这个就当噪声丢掉


def descent_m(points: list | None) -> float:
    """累计下降（米）。相邻采样点高差里所有负值的绝对值之和。"""
    eles = [p.get("ele") for p in (points or []) if isinstance(p, dict)
            and p.get("ele") is not None]
    return sum(max(0.0, a - b) for a, b in zip(eles, eles[1:]))


def gain_per_km(ascent: float | None, dist_m: float | None) -> float:
    """每公里爬升（m/km）。爬楼、越野的强度用它比配速直观。"""
    km = (dist_m or 0) / 1000.0
    return (ascent or 0) / km if km > 0 else 0.0


def gap_pace(pace_s: float | None, gain_m: float | None,
             dist_m: float | None) -> float | None:
    """坡度修正配速：把爬升折算成「平路上的等效配速」。"""
    if not pace_s or not dist_m:
        return pace_s
    grade = (gain_m or 0) / dist_m * 100.0          # 百分比
    return pace_s * (1 + GRADE_COST / 100.0 * grade)


def blocks(laps: list | None, size_km: float = 5.0) -> list[dict]:
    """按每 `size_km` 公里聚块，返回 `[{km, dist_m, dur_s, gain_m, pace, gap}]`。

    最后一块不足 `_BLOCK_MIN_M` 就丢掉——那通常是收操的几百米，配速还慢，
    放进去会把「末块衰减」算虚高。
    """
    target = max(1.0, float(size_km)) * 1000.0
    out: list[dict] = []
    cur_d = cur_t = cur_g = 0.0

    def _flush(extra_d: float = 0.0, extra_t: float = 0.0, extra_g: float = 0.0):
        nonlocal cur_d, cur_t, cur_g
        d, t, g = cur_d - extra_d, cur_t - extra_t, cur_g - extra_g
        cur_d, cur_t, cur_g = extra_d, extra_t, extra_g
        if d < _BLOCK_MIN_M:
            return
        pace = t / d * 1000.0 if d else 0.0
        out.append({
            "km": round(d / 1000.0, 1),
            "dist_m": d, "dur_s": t, "gain_m": g,
            "pace": pace, "gap": gap_pace(pace, g, d),
        })

    for lap in laps or []:
        d = float(lap.get("dist_m") or 0)
        if d <= 0:
            continue
        t = float(lap.get("dur_s") or 0)
        g = float(lap.get("ele_gain") or 0)
        cur_d += d
        cur_t += t
        cur_g += g
        while cur_d >= target:
            over = cur_d - target
            frac = over / d
            _flush(extra_d=over, extra_t=t * frac, extra_g=g * frac)
    if cur_d > 0:
        _flush()
    return out


def mark_outliers(blocks_list: list[dict]) -> list[dict]:
    """给每块打 `outlier` 标记：比中位数慢 1.8 倍（或快一半）的块。

    这类块几乎都是**停顿**（补给、等红灯、迷路找路），不是「掉速」。
    真实的长距离衰减能到 1.5 倍，所以 1.8 倍的门槛不会误伤正常衰减。
    """
    paces = [b["pace"] for b in blocks_list if b.get("pace")]
    if not paces:
        return blocks_list
    med = statistics.median(paces)
    for b in blocks_list:
        p = b.get("pace") or 0
        b["outlier"] = bool(p and (p > med * 1.8 or p < med * 0.55))
    return blocks_list


def decay(blocks_list: list[dict]) -> dict | None:
    """首末块的 GAP 变化。`pct` 正数 = 变慢；`per_block` 是平均每块的变化。

    只算**非停顿**的块：11-21 那条 20 km 课前面停了很久，不去掉的话会算出
    「-68%」（越跑越快），完全反了。
    """
    keep = [b for b in mark_outliers(list(blocks_list)) if not b.get("outlier")]
    if len(keep) < 2:
        return None
    first = keep[0]["gap"] or 0.0
    last = keep[-1]["gap"] or 0.0
    if first <= 0:
        return None
    pct = (last - first) / first * 100.0
    return {"pct": pct, "first": first, "last": last,
            "per_block": pct / max(1, len(keep) - 1),
            "n": len(keep), "dropped": len(blocks_list) - len(keep)}


def summary(row: dict, detail: dict) -> dict | None:
    """活动卡要用的地形指标总成。不满足条件时返回 None（调用方不画）。"""
    pts = ((detail or {}).get("series") or {}).get("points") or []
    laps = (detail or {}).get("laps") or []
    dist = float(row.get("distance_m") or 0)
    ascent = float(row.get("ascent") or 0)
    km = dist / 1000.0
    if km <= 0:
        return None
    gain_km = gain_per_km(ascent, dist)
    eles = [p.get("ele") for p in pts if isinstance(p, dict) and p.get("ele") is not None]
    out = {
        "gain_km": gain_km,
        "descent": descent_m(pts),
        "high": max(eles) if eles else None,
        "blocks": blocks(laps),
    }
    out["decay"] = decay(out["blocks"])
    return out


def trail_like(row: dict) -> bool:
    """够得上「越野特征」的课：越野跑，或者爬升密度大到不像平路。"""
    t = str(row.get("type") or "")
    if "trail" in t:
        return True
    dist = float(row.get("distance_m") or 0)
    return dist > 0 and gain_per_km(float(row.get("ascent") or 0), dist) >= 25.0


def check() -> None:
    """最小自检：这几条算错了图上完全看不出来（GAP 差 0.3 个点，42 km 就差 20 秒）。"""
    flat = [{"dist_m": 1000, "dur_s": 300, "ele_gain": 0} for _ in range(10)]
    b = blocks(flat, 5)
    assert len(b) == 2 and abs(decay(b)["pct"]) < 1e-9, "匀速课不该有衰减"
    assert abs(gap_pace(300, 50, 1000) - 349.5) < 0.6, "5% 坡应慢 16.5%"
    tail = blocks(flat + [{"dist_m": 200, "dur_s": 90, "ele_gain": 0}])
    assert len(tail) == 2 and tail[-1]["dist_m"] == 5000, "不足 300 m 的尾块要丢掉"
    # 停顿块（配速是中位数 6 倍）必须被标出来，否则会算出「越跑越快」
    slow = flat[:4] + [{"dist_m": 1000, "dur_s": 2000, "ele_gain": 0}] + flat[:3]
    d = decay(blocks([{**x} for x in slow], 1))
    assert d and d["dropped"] >= 1, "停顿块没被剔除"
    assert descent_m([{"ele": 10}, {"ele": 4}, {"ele": 9}]) == 6

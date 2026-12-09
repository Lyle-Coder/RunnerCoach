# -*- coding: utf-8 -*-
"""训练重点：把一次课的心率分区时长折成「有氧 / 阈值 / 无氧」三档。

为什么另开一层，而不是直接用 Z1–Z5
----------------------------------
佳明把 Z1–Z5 叫「热身 / 轻松 / 有氧 / 阈值 / 极限」，五个名字对复盘没有
信息量——一场 LSD 的 Z1+Z2 都是「有氧」，一场节奏跑的 Z3+Z4 都是「阈值」。
用户要的是「哪天练了什么」：月历一格放不下字，就靠一条 3 px 色带表达。

分组口径（按佳明 Connect 默认区间名）
------------------------------------
* 有氧   = Z1 热身 + Z2 轻松 + Z3 有氧
* 阈值   = Z4 阈值
* 无氧   = Z5 极限

分组直接跟佳明的区间名走，不另立训练学口径。试过把 Z3 并进阈值，结果
一场心率漂到 Z3 的 E 跑（8 km@E：Z2 1017 s、Z3 1532 s）被判成「阈值」，
用户一眼就会说不像；而按名字分，它就是有氧课。

数据来源
--------
`activities.raw.hrTimeInZone_1..5`，活动列表里就有，不用拉明细——月报一个月
三十条也不会为此多打一次网络。没有分区时长（未戴表、未设区间、高驰）时
返回 None，调用方不画色带。
"""
from __future__ import annotations

LABELS = {"aerobic": "有氧", "threshold": "阈值", "anaerobic": "无氧"}
ZONES = {"aerobic": ("Z1", "Z3"), "threshold": ("Z4", "Z4"),
         "anaerobic": ("Z5", "Z5")}
ORDER = ("aerobic", "threshold", "anaerobic")
# 「这课算不算上了强度」按占比判，不按谁最大：Z1–Z3 合起来基数大，取最大
# 会让整月一片有氧（实测 11 月 28 天里 26 天都是），色带就失去意义了。
THRESHOLD_MIN = 0.25     # 阈值以上占四分之一，才算阈值课
ANAEROBIC_MIN = 0.20     # 无氧占到两成，才算无氧课


def _num(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def times(raw) -> list[float]:
    """佳明的五段分区时长（秒）。缺字段按 0。"""
    if not isinstance(raw, dict):
        return [0.0] * 5
    return [_num(raw.get(f"hrTimeInZone_{i}")) for i in range(1, 6)]


def of(raw) -> dict | None:
    """这次课的重点档。没有分区时长 → None。"""
    return of_times(times(raw))


def of_times(t: list[float] | None) -> dict | None:
    """同 `of()`，但直接吃五段时长（活动卡里已经把它算好了）。

    返回 `{"key","label","pct","sec","range"}`：`pct` 是该档占**有分区时长**
    的比例（不是占整场，热身与暂停不算在内，否则长距离会被稀释成 40%）。
    """
    t = list(t or [])
    if len(t) < 5:
        t = (t + [0.0] * 5)[:5]
    total = sum(t)
    if total <= 0:
        return None
    pools = {"aerobic": t[0] + t[1] + t[2], "threshold": t[3],
             "anaerobic": t[4]}
    # 先看无氧，再看阈值，都不够就是有氧课。顺序不能反：一场 5×1000 的
    # 间歇课 Z5 占 30%、Z4 占 40%，说它是「阈值课」会盖掉最关键的强度。
    if pools["anaerobic"] / total >= ANAEROBIC_MIN:
        key = "anaerobic"
    elif pools["threshold"] / total >= THRESHOLD_MIN:
        key = "threshold"
    else:
        key = "aerobic"
    a, b = ZONES[key]
    return {"key": key, "label": LABELS[key],
            "pct": round(pools[key] / total, 3),
            "sec": round(pools[key]),
            "range": a if a == b else f"{a}–{b}"}


def text(info: dict | None) -> str:
    """活动卡上的一句话：`阈值 · Z3–Z4 61%`。没有就空串。"""
    if not info:
        return ""
    return f'{info["label"]} · {info["range"]} {info["pct"] * 100:.0f}%'


def colors() -> dict[str, str]:
    """月历色带的颜色。和心率分区条同一套色相，读者不用再学一遍。

    有氧绿、阈值琥珀、无氧红——不用 Z3 的青色，是因为色带只有 3 px 宽，
    青与绿在深底上分不开（实测 100% 缩放下几乎同色）。
    """
    return {"aerobic": "#4ADE80", "threshold": "#E8C547",
            "anaerobic": "#F87171"}


def check() -> None:
    """自检：三档判据与边界。"""
    def z(*v):
        return {f"hrTimeInZone_{i + 1}": x for i, x in enumerate(v)}

    a = of(z(300, 600, 60, 60, 0))
    assert a and a["key"] == "aerobic", "Z4 只占 6% 时不该判阈值"
    assert a["range"] == "Z1–Z3"
    b = of(z(0, 60, 200, 900, 10))
    assert b and b["key"] == "threshold" and b["range"] == "Z4"
    c = of(z(0, 30, 60, 60, 400))
    assert c and c["key"] == "anaerobic" and c["range"] == "Z5"
    # 无氧优先：Z5 30% + Z4 40% 的间歇课要先说无氧
    d = of(z(0, 10, 20, 400, 300))
    assert d and d["key"] == "anaerobic", d
    assert of({}) is None and of(z(0, 0, 0, 0, 0)) is None
    assert of_times([0, 100, 400, 500, 0])["label"] == "阈值"
    assert text(b).startswith("阈值 · Z4"), text(b)
    assert len(colors()) == 3

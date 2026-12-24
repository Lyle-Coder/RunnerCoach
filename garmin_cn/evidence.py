# -*- coding: utf-8 -*-
"""数据证据（Evidence）：页面上的每个数都要能说清「从哪来、截至何时、是不是估的」。

为什么不是一个裸数字
--------------------
同一个「HRV 62」在四种情况下含义完全不同：手表夜测实测、按公式推的、缺数据
后估的、根本没拉到。以前它们到了页面都是 62 或者一个 `—`（靠散落各处的
兜底各自决定怎么补），用户和排查的人都分不出是哪一种。把值和「怎么来的」
绑成一个结构，后面三件事才有立足点：

* 结论只引用 Evidence，不直接读库（决策可回放，见 decision_log）；
* 估算必须标「估」（设计语言 §4.15 的 `—` 只是其中一种）；
* 数据缺失时页面能说清原因，不假装有一个数，也不把 None 当 0。

这是纯数据结构与纯函数，不做 I/O —— 谁把数据变成 Evidence 是 fetch.py 的事。
"""
from __future__ import annotations

import math

METHODS = ("measured", "derived", "estimated", "missing")

# 字段顺序固定：snapshot / 落库 / 日志都按这一份来，别处不要再写一遍。
FIELDS = ("id", "key", "value", "unit", "as_of", "source", "method", "confidence", "note")

# 可信度默认值：实测最高，推算次之，估算最低，缺失没有。
_DEFAULT_CONF = {
    "measured": "high",
    "derived": "medium",
    "estimated": "low",
    "missing": "none",
}

# 界面上要补的标记：估算标「估」，缺失写「—」（不显示 0、不留空白）。
_MARK = {"measured": "", "derived": "", "estimated": "估", "missing": "—"}

# 排序 / 摘要时的强弱序：一页里要挑「最可信的那条依据」时用它。
_STRENGTH = {"measured": 3, "derived": 2, "estimated": 1, "missing": 0}


def make(key: str, value, *, unit: str = "", as_of: str = "", source: str = "",
         method: str = "measured", confidence: str | None = None,
         note: str = "", ev_id: str = "") -> dict:
    """造一条 Evidence。

    `value is None` 一律降级成 `missing`：缺就是缺，不许当成 0。
    `id` 默认按「日期 + 键」生成（`ev:2026-12-24:hrv_night`），同一天同一个键
    只有一条，结论引用它时不会认错。
    """
    if method not in METHODS:
        raise ValueError(f"unknown evidence method: {method}")
    if value is None and method != "missing":
        method, note = "missing", (note or "值为空")
    return {
        "id": ev_id or f"ev:{as_of or 'na'}:{key}",
        "key": key,
        "value": value,
        "unit": unit,
        "as_of": as_of,
        "source": source,
        "method": method,
        "confidence": confidence or _DEFAULT_CONF[method],
        "note": note,
    }


def measured(key: str, value, **kw) -> dict:
    """设备 / 官方接口原值。"""
    return make(key, value, method="measured", **kw)


def derived(key: str, value, **kw) -> dict:
    """本地按公式推出来的（恢复度、负荷、趋势）。"""
    return make(key, value, method="derived", **kw)


def estimated(key: str, value, **kw) -> dict:
    """缺数据后补的（睡眠估算、心率档案兜底）。界面必须带「估」。"""
    return make(key, value, method="estimated", **kw)


def missing(key: str, *, source: str = "", as_of: str = "", unit: str = "",
            note: str = "") -> dict:
    """没拉到。`note` 写原因（auth / net / empty … 或一句人话）。"""
    return make(key, None, unit=unit, as_of=as_of, source=source,
                method="missing", note=note)


def _finite_number(v) -> bool:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    return math.isfinite(float(v))


def usable(ev) -> bool:
    """能不能当数用：不是缺失，且值是有效数字或非空文本。"""
    if not isinstance(ev, dict):
        return False
    if ev.get("method") == "missing":
        return False
    v = ev.get("value")
    if v is None:
        return False
    if isinstance(v, bool):
        return True
    if isinstance(v, (int, float)):
        return _finite_number(v)
    if isinstance(v, str):
        return bool(v.strip())
    return True


def is_missing(ev) -> bool:
    return not usable(ev)


def number(ev):
    """当数字用；缺失 / 非数字返回 None，调用方不用再自己 try float。"""
    if not usable(ev):
        return None
    v = ev.get("value")
    return float(v) if _finite_number(v) else None


def strength(ev) -> int:
    """可信度强弱（measured 3 > derived 2 > estimated 1 > missing 0）。"""
    return _STRENGTH.get((ev or {}).get("method") if isinstance(ev, dict) else None, 0)


def mark(ev) -> str:
    """界面要补的标记：`估` / `—` / 空串。"""
    if not isinstance(ev, dict):
        return "—"
    return _MARK.get(ev.get("method") or "missing", "—")


def display_value(v) -> str:
    """数值转文本：整数不带 .0，小数最多两位且不补零，非数写 `—`。"""
    if v is None or isinstance(v, bool):
        return "—" if v is None else ("是" if v else "否")
    if isinstance(v, (int, float)):
        if not _finite_number(v) or v != v:
            return "—"
        f = float(v)
        if f.is_integer() and abs(f) < 1e15:
            return str(int(f))
        return f"{f:.2f}".rstrip("0").rstrip(".")
    s = str(v).strip()
    return s or "—"


def label(ev, *, with_unit: bool = True) -> str:
    """给健康条 / 日志 / 折叠用的一句话值：`62 ms`、`78 分（估）`、`—`。

    页面上的数仍按各自的口径渲染；这里只保证两件事不会在随手打印时漏掉：
    缺失不显示 0（写 `—`）、估算带「估」。
    """
    if not usable(ev):
        return "—"
    txt = display_value(ev.get("value"))
    unit = str(ev.get("unit") or "").strip() if with_unit else ""
    if unit:
        txt = f"{txt} {unit}"
    if mark(ev) == "估":
        txt += "（估）"
    return txt


def snapshot(items) -> list[dict]:
    """只留值不留引用：decision_log 里存的就是这份快照，之后改 Evidence 不影响历史。"""
    out = []
    for ev in items or []:
        if isinstance(ev, dict):
            out.append({k: ev.get(k) for k in FIELDS})
    return out


def by_id(items) -> dict:
    """`id → Evidence`，结论要回查「这条依据引用的原件」时用。"""
    return {str(ev.get("id")): ev for ev in (items or [])
            if isinstance(ev, dict) and ev.get("id")}


def ids(items) -> list[str]:
    """所有能用的 Evidence 的 id，按原顺序。"""
    return [str(ev.get("id")) for ev in (items or []) if usable(ev) and ev.get("id")]

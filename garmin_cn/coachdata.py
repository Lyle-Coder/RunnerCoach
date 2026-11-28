# -*- coding: utf-8 -*-
"""教练的数据查询：给模型一个**只读白名单**，让它能主动查库。

为什么要它
----------
`aicoach.chat()` 只往系统提示里塞一份「今日简报」——聚合过的几个数字，加最近
4 条活动的**类型和距离**。用户问「今天爬楼和上周比进步多少」时，模型只能答
「数据里没有」；可库里明明有，那条活动的名字就叫「W4 周四 12层×2」，只是简报
里没有名字这一列。

为什么不把整库塞进提示词：一年几百条活动，塞进去 token 爆炸、噪音也大，模型
反而更容易抓错数字。查询做成白名单（固定几个函数 + 参数），模型只负责「说清楚
要查什么」，取数和权限都在这里：

* **只读**：没有写路径，查询失败也只回一句话；
* **不接 SQL**：模型给的是查询名和日期，不是语句；
* **有上限**：区间最多 120 天、每次最多 60 条，超了就截断并说出来。
"""
from __future__ import annotations

import datetime as dt
import json
import re

from .store import Store
from . import appapi as A

#: 每次最多回多少条。太多既费 token，模型也读不完（它会开始编）。
MAX_ROWS = 60
#: 区间上限。用户问「今年」的时候不要真去扫 365 天。
MAX_DAYS = 120

#: 给模型看的能力清单。写法要具体到「参数名 + 例子」，否则模型会自创字段。
CATALOG = (
    "需要更多数据时，**只输出一行 JSON**（不要解释、不要加围栏、不要写别的字）：\n"
    '{"query":"activities","from":"2026-11-20","to":"2026-11-27","q":"爬楼","type":"running"}\n'
    '{"query":"daily","from":"2026-11-20","to":"2026-11-27"}\n'
    '{"query":"weeks","n":6}\n'
    '{"query":"activity","date":"2026-11-26","q":"12层"}\n'
    "\n- `activities`：区间内的活动（日期、类型、名字、距离、时长、配速、心率、爬升）。"
    "`q` 按名字/类型做包含匹配，可留空；`type` 只认 running / cycling / "
    "strength_training 这类原始值，不确定就别填。\n"
    "- `daily`：区间内每天的睡眠、睡眠分、HRV、静息心率、身体电量、步数。\n"
    "- `weeks`：最近 N 周（默认 6）按周汇总的运动量，含上周对比。\n"
    "- `activity`：某天某条活动的明细（含热量、训练负荷、无氧/有氧效果）。\n"
    "\n拿到查询结果后按数据回答；查不到就如实说没有，不要用常识补齐。"
)


# ---------------------------------------------------------------- 解析
_FENCE = re.compile(r"```(?:json)?\s*(.+?)\s*```", re.S)
_OBJ = re.compile(r"\{[^{}]*\"query\"[^{}]*\}", re.S)


def parse(text: str) -> dict | None:
    """从模型输出里捞出查询请求；捞不到就回 None（＝它选择直接回答）。

    容错三种常见写法：裸 JSON、```json 围栏、JSON 前后夹了一句解释。
    只认带 `query` 的对象——否则模型说的「{今天完成 5km}」也会被当成查询。
    """
    s = (text or "").strip()
    if not s:
        return None
    for m in _FENCE.finditer(s):
        got = _load(m.group(1))
        if got:
            return got
    got = _load(s)
    if got:
        return got
    for m in _OBJ.finditer(s):
        got = _load(m.group(0))
        if got:
            return got
    return None


def _load(raw: str) -> dict | None:
    try:
        obj = json.loads(raw)
    except ValueError:
        return None
    if isinstance(obj, dict) and str(obj.get("query") or "").strip():
        return obj
    return None


# ---------------------------------------------------------------- 执行
def run(req: dict) -> dict:
    """执行一条查询。永远回 dict（`{ok, text, rows}`），不抛。"""
    name = str((req or {}).get("query") or "").strip().lower()
    fn = _QUERIES.get(name)
    if fn is None:
        return {"ok": False, "rows": [],
                "text": f"没有这个查询：{name}（可用：{'、'.join(_QUERIES)}）"}
    try:
        return fn(req)
    except Exception as e:          # noqa: BLE001 - 查询失败不该打断对话
        return {"ok": False, "rows": [], "text": f"查询失败：{type(e).__name__}"}


def _date(v) -> str:
    s = str(v or "").strip()[:10]
    try:
        return dt.date.fromisoformat(s).isoformat()
    except ValueError:
        return ""


def _range(req: dict, default_days: int = 14) -> tuple[str, str]:
    """(from, to)。缺省是「最近 N 天」，顺序反了就换过来，跨度超限就截断。"""
    to = _date(req.get("to")) or dt.date.today().isoformat()
    frm = _date(req.get("from")) or (
        dt.date.fromisoformat(to) - dt.timedelta(days=default_days - 1)).isoformat()
    if frm > to:
        frm, to = to, frm
    if (dt.date.fromisoformat(to) - dt.date.fromisoformat(frm)).days > MAX_DAYS:
        frm = (dt.date.fromisoformat(to) - dt.timedelta(days=MAX_DAYS)).isoformat()
    return frm, to


def _store() -> Store:
    return Store(A.DB)


def _km(m) -> float:
    try:
        return float(m or 0) / 1000.0
    except (TypeError, ValueError):
        return 0.0


def _num(v, nd: int = 0):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return round(f, nd) if nd else int(round(f))


def _pace(sec) -> str:
    """秒/公里 → 5'30"。和界面同一套写法，免得模型自己换算错。"""
    try:
        v = int(round(float(sec or 0)))
    except (TypeError, ValueError):
        return ""
    if v <= 0 or v > 3600:
        return ""
    return f"{v // 60}'{v % 60:02d}\""


def _act_line(a: dict) -> str:
    bits = [str(a.get("date") or ""), str(a.get("type") or "")]
    name = str(a.get("name") or "").strip()
    if name:
        bits.append(f"「{name}」")
    bits.append(f"{_km(a.get('distance_m')):.1f} km")
    dur = _num(a.get("duration_s"))
    if dur:
        bits.append(f"{dur // 60} 分")
    p = _pace(a.get("pace_s_km"))
    if p:
        bits.append(f"配速 {p}")
    hr = _num(a.get("avg_hr"))
    if hr:
        bits.append(f"心率 {hr}")
    asc = _num(a.get("ascent"))
    if asc:
        bits.append(f"爬升 {asc} m")
    return " · ".join(b for b in bits if b)


def _activities(req: dict) -> dict:
    frm, to = _range(req, 14)
    q = str(req.get("q") or "").strip().lower()
    typ = str(req.get("type") or "").strip().lower()
    store = _store()
    try:
        rows = store.activities(frm, to)
    finally:
        try:
            store.conn.close()
        except Exception:           # noqa: BLE001
            pass
    if typ:
        rows = [a for a in rows if typ in str(a.get("type") or "").lower()]
    if q:
        rows = [a for a in rows
                if q in (str(a.get("name") or "") + " " + str(a.get("type") or "")).lower()]
    total = len(rows)
    rows = rows[:MAX_ROWS]
    if not total:
        return {"ok": True, "rows": [],
                "text": f"{frm} ~ {to} 没有符合条件的活动"
                        + (f"（关键词「{q}」）" if q else "")}
    lines = [f"{frm} ~ {to} 共 {total} 条" + (f"，只列前 {MAX_ROWS} 条" if total > MAX_ROWS else "")]
    lines += ["- " + _act_line(a) for a in rows]
    return {"ok": True, "rows": rows, "text": "\n".join(lines)}


def _daily(req: dict) -> dict:
    frm, to = _range(req, 14)
    store = _store()
    try:
        rows = store.days(frm, to)
    finally:
        try:
            store.conn.close()
        except Exception:           # noqa: BLE001
            pass
    if not rows:
        return {"ok": True, "rows": [], "text": f"{frm} ~ {to} 没有日汇总数据"}
    lines = [f"{frm} ~ {to} 的每日数据（缺的字段说明那天没同步到）"]
    for d in rows:
        bits = [str(d.get("date") or "")]
        sl = _num(d.get("sleep_total_min"))
        if sl:
            # 有的库（早期的同步、以及测试夹具）把「秒」写进了分钟列：
            # 一天不可能睡 1440 分钟以上，超了就当秒换算，别把 7.8 小时
            # 报成 466 小时——模型会照着这个数编排作息建议。
            if sl > 1440:
                sl = sl / 60.0
            bits.append(f"睡眠 {sl / 60:.1f}h/{_num(d.get('sleep_score')) or '—'}分")
        hrv = _num(d.get("hrv_night"))
        if hrv:
            bits.append(f"HRV {hrv}")
        rhr = _num(d.get("resting_hr"))
        if rhr:
            bits.append(f"静息心率 {rhr}")
        if d.get("recovery") is not None:
            bits.append(f"恢复 {_num(d.get('recovery'))}")
        elif d.get("bb_high") is not None:
            bits.append(f"身体电量 {_num(d.get('bb_high'))}")
        steps = _num(d.get("steps"))
        if steps:
            bits.append(f"{steps} 步")
        lines.append("- " + " · ".join(bits))
    return {"ok": True, "rows": rows, "text": "\n".join(lines)}


def _weeks(req: dict) -> dict:
    """最近 N 周的运动量，按自然周（周一起）聚合，顺带给上一周的数当对照。"""
    try:
        n = max(2, min(12, int(req.get("n") or 6)))
    except (TypeError, ValueError):
        n = 6
    today = dt.date.today()
    this_mon = today - dt.timedelta(days=today.weekday())
    out = []
    store = _store()
    try:
        for i in range(n):
            mon = this_mon - dt.timedelta(days=7 * i)
            sun = mon + dt.timedelta(days=6)
            acts = store.activities(mon.isoformat(), sun.isoformat())
            km = sum(_km(a.get("distance_m")) for a in acts)
            mins = sum(_num(a.get("duration_s")) or 0 for a in acts) / 60.0
            asc = sum(_num(a.get("ascent")) or 0 for a in acts)
            out.append({"week": mon.isoformat(), "from": mon.isoformat(),
                        "to": sun.isoformat(), "count": len(acts),
                        "km": round(km, 1), "min": int(round(mins)),
                        "ascent": int(asc),
                        "types": sorted({str(a.get("type") or "") for a in acts if a.get("type")})})
    finally:
        try:
            store.conn.close()
        except Exception:           # noqa: BLE001
            pass
    if not out:
        return {"ok": True, "rows": [], "text": "没有可汇总的活动"}
    lines = [f"最近 {n} 周（周一起算，最新的一周可能还没过完）"]
    for w in out:
        lines.append(f"- {w['week'][5:]} 起：{w['count']} 次 · {w['km']:.1f} km · "
                     f"{w['min']} 分 · 爬升 {w['ascent']} m"
                     + (f"（{'、'.join(w['types'])}）" if w["types"] else ""))
    # 相邻两周的差值直接写出来：模型自己减容易错，而且这是用户最常问的那句
    if len(out) >= 2:
        d_km = out[0]["km"] - out[1]["km"]
        lines.append(f"本周比上周：{'多' if d_km >= 0 else '少'} {abs(d_km):.1f} km、"
                     f"{out[0]['count'] - out[1]['count']:+d} 次、"
                     f"{out[0]['min'] - out[1]['min']:+d} 分钟")
    return {"ok": True, "rows": out, "text": "\n".join(lines)}


def _activity(req: dict) -> dict:
    """单条明细：某天（可加关键词）最像的那一条。"""
    day = _date(req.get("date"))
    q = str(req.get("q") or "").strip().lower()
    if not day:
        return {"ok": False, "rows": [], "text": "activity 查询需要 date（YYYY-MM-DD）"}
    store = _store()
    try:
        rows = store.activities(day, day)
    finally:
        try:
            store.conn.close()
        except Exception:           # noqa: BLE001
            pass
    if q:
        hit = [a for a in rows if q in (str(a.get("name") or "") + " "
                                        + str(a.get("type") or "")).lower()]
        rows = hit or rows
    if not rows:
        return {"ok": True, "rows": [], "text": f"{day} 没有活动记录"}
    a = rows[0]
    bits = [_act_line(a)]
    for key, label, nd in (("calories", "热量", 0), ("load", "训练负荷", 0),
                           ("aerobic_te", "有氧效果", 1),
                           ("anaerobic_te", "无氧效果", 1),
                           ("max_hr", "最高心率", 0)):
        v = _num(a.get(key), nd)
        if v:
            bits.append(f"{label} {v}")
    if len(rows) > 1:
        bits.append(f"（当天还有 {len(rows) - 1} 条别的活动）")
    return {"ok": True, "rows": rows, "text": " · ".join(bits)}


_QUERIES = {
    "activities": _activities,
    "daily": _daily,
    "weeks": _weeks,
    "activity": _activity,
}


# ---------------------------------------------------------------- 图表
#: 回复里画图的标记。前端按这个切成「文字 / 图」两段，图表用内联 SVG 画
#: （零依赖，也不许模型直接给 SVG——那等于让它往页面里写标签）。
CHART_RE = re.compile(r"\[\[chart:(\{.*?\})\]\]", re.S)

#: 图表规格说明，拼进系统提示。
CHART_HELP = (
    "**只要出现两个以上可比的数**——本周 vs 上周、连续几天的指标、几次同类训练"
    "的对比——就用一个图表把它们摆出来，不要只用文字罗列：柱子高低的差别一眼"
    "就看得出来，而「4.7 公里、40 分钟、心率 142」这种句子要读两遍。\n"
    "在回答里放图表标记（一次最多两个，别每句都来一张）：\n"
    '[[chart:{"kind":"bar","title":"每周跑量","unit":"km","rows":[["本周",32.1],["上周",28.4]]}]]\n'
    '[[chart:{"kind":"line","title":"静息心率","unit":"bpm","rows":[["11-20",52],["11-21",54]]}]]\n'
    "`kind` 只能是 bar 或 line；`rows` 是 [标签, 数值]，一行一个点，最多 12 行。"
    "数值必须是查询结果里真实出现的数，不要自己估。"
    "文字里不要再用 Markdown 表格（界面不渲染），要点写成短句。"
)


def clean_charts(text: str) -> str:
    """校验/规整回复里的图表标记，不合规的直接删掉（宁可没图，不要坏图）。

    模型偶尔会把标签写成几万字的句子、或者给 40 个点——这里统一收紧。
    """
    def _fix(m) -> str:
        try:
            spec = json.loads(m.group(1))
        except ValueError:
            return ""
        if not isinstance(spec, dict) or spec.get("kind") not in ("bar", "line"):
            return ""
        rows = []
        for r in (spec.get("rows") or [])[:12]:
            if not isinstance(r, (list, tuple)) or len(r) < 2:
                continue
            try:
                v = float(r[1])
            except (TypeError, ValueError):
                continue
            rows.append([str(r[0])[:12], v])
        if not rows:
            return ""
        out = {"kind": spec["kind"], "rows": rows}
        for k, n in (("title", 20), ("unit", 6)):
            v = str(spec.get(k) or "").strip()
            if v:
                out[k] = v[:n]
        return "[[chart:" + json.dumps(out, ensure_ascii=False) + "]]"

    return CHART_RE.sub(_fix, text or "")

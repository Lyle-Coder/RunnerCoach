# -*- coding: utf-8 -*-
"""同步层：本地优先的那一半。

为什么要有它
------------
前面几版是「页面从服务端拿 HTML」，断网就什么都看不到。M3 之后，客户端
自己存一份（`web/src/store`），页面先读本地、再在后台同步；写操作先落本地
进 outbox，联网再重放。跑步的人经常没信号，**断网不该是异常状态**。

这里只有两件事，都在服务端做：

1. **pull**：给我游标，我把「你还没见过的用户改动」+「这段时间的设备数据」
   一起给你。设备数据每次都给整个窗口（35 天、十几 KB），不做增量——
   少一类「差了几行」的 bug，代价可以忽略。
2. **push**：把客户端攒的 ops 落盘。每条带 `base_rev`，服务端 rev 对不上
   就是冲突，**不静默覆盖**，把服务端的版本一起回给客户端去展示。

合并语义只有两种，够用且好解释：

| 类型 | 语义 | 冲突判定 |
|---|---|---|
| `note`（每日笔记） | 按日期一条，后写覆盖先写 | `base_rev` 与当前 rev 不等 |
| `plan`（某天的课） | 按日期一条，整条替换或撤销 | 同上 |

不用时间戳定胜负：客户端时钟不可信（有人手机时间差几小时），拿它排序会
出现「改完又被旧值盖回去」。**rev 由服务端单调发号**，谁的 base_rev 对
谁就写，对不上就让人看一眼。

数据放在哪
----------
- 设备数据（daily / activities）在 `garmin.db`，这里只读。
- 用户改动（笔记 / 计划覆盖）的真身在 `coach_notes` 与 `plan_overrides.json`，
  这个模块不另存一份，只维护「谁在第几号 rev 改的」：

  `sync.db`（`users/<uid>/data/sync.db`）
  - `revs(kind, key, rev, at)`：每条记录当前 rev
  - `changes(id, kind, key, at)`：全局变更流水，id 就是 rev，也是游标
  - `tombstones(kind, key, rev)`：删除也占一个 rev，否则客户端永远删不掉

  这样「真相」还是原来那几处，同步层只加索引——不会出现两份笔记谁对谁错。

为什么放在 `garmin_cn/` 而不是 `server/api/`
------------------------------------------
App 内嵌的 SPA（`/next`）走的是同一套接口，只是那台「服务器」就在手机里
（`garmin_cn/serve.py`）。协议放在 `garmin_cn` 下，云端和 App 共用一个文件；
`server/api/sync.py` 只剩一行转发。代码包也覆盖这个模块，所以改协议不用重打 APK。
"""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
import time
from pathlib import Path

WINDOW_DEFAULT = 35
WINDOW_MIN, WINDOW_MAX = 7, 120
MAX_OPS = 50
MAX_TEXT = 2000

_SCHEMA = """
CREATE TABLE IF NOT EXISTS revs(
  kind TEXT NOT NULL, key TEXT NOT NULL, rev INTEGER NOT NULL, at INTEGER NOT NULL,
  PRIMARY KEY(kind, key)
);
CREATE TABLE IF NOT EXISTS changes(
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, key TEXT NOT NULL,
  at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS tombstones(
  kind TEXT NOT NULL, key TEXT NOT NULL, rev INTEGER NOT NULL,
  PRIMARY KEY(kind, key)
);
-- 幂等表：弱网下「请求发出去了、响应没回来」很常见，客户端必然重试。
-- 同一个 op id 再来一次就直接回 ok，不再写一遍——否则重试会被判成冲突，
-- 用户看到「有冲突」但其实什么都没错。
CREATE TABLE IF NOT EXISTS applied(
  id TEXT PRIMARY KEY, at INTEGER NOT NULL
);
"""


def _db(home: Path) -> sqlite3.Connection:
    p = Path(home) / "data" / "sync.db"
    p.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(p), timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.executescript(_SCHEMA)
    return c


def _rev(c: sqlite3.Connection, kind: str, key: str) -> int:
    r = c.execute("SELECT rev FROM revs WHERE kind=? AND key=?",
                  (kind, key)).fetchone()
    return int(r["rev"]) if r else 0


def _bump(c: sqlite3.Connection, kind: str, key: str, at: int) -> int:
    """记一次变更，返回新 rev（= changes.id，也是全局游标）。"""
    cur = c.execute("INSERT INTO changes(kind,key,at) VALUES(?,?,?)",
                    (kind, key, at))
    rev = int(cur.lastrowid)
    c.execute("INSERT INTO revs(kind,key,rev,at) VALUES(?,?,?,?) "
              "ON CONFLICT(kind,key) DO UPDATE SET rev=excluded.rev, at=excluded.at",
              (kind, key, rev, at))
    c.execute("DELETE FROM tombstones WHERE kind=? AND key=?", (kind, key))
    return rev


def _tomb(c: sqlite3.Connection, kind: str, key: str, at: int) -> int:
    cur = c.execute("INSERT INTO changes(kind,key,at) VALUES(?,?,?)",
                    (kind, key, at))
    rev = int(cur.lastrowid)
    c.execute("INSERT INTO revs(kind,key,rev,at) VALUES(?,?,?,?) "
              "ON CONFLICT(kind,key) DO UPDATE SET rev=excluded.rev, at=excluded.at",
              (kind, key, rev, at))
    c.execute("INSERT OR REPLACE INTO tombstones(kind,key,rev) VALUES(?,?,?)",
              (kind, key, rev))
    return rev


def _cursor(c: sqlite3.Connection) -> int:
    r = c.execute("SELECT MAX(id) AS m FROM changes").fetchone()
    return int(r["m"] or 0) if r else 0


def _today() -> str:
    return dt.date.today().isoformat()


# --------------------------------------------------------------------------
# 设备数据：只读，整窗口给
# --------------------------------------------------------------------------
_DAY_KEEP = ("date", "sleep_total_min", "sleep_score", "deep_min", "rem_min",
             "light_min", "awake_min", "hrv_night", "hrv_status", "resting_hr",
             "min_hr", "max_hr", "steps", "step_goal", "distance_m",
             "calories_active", "avg_stress", "bb_high", "bb_low", "bb_now",
             "spo2_avg", "resp_avg", "weight_kg", "body_fat_pct", "vo2max",
             "intensity_mod", "intensity_vig", "synced_at")

_ACT_KEEP = ("activity_id", "date", "start_ts", "type", "name", "duration_s",
             "distance_m", "avg_hr", "max_hr", "calories", "load", "pace_s_km",
             "ascent", "source")


def _pick(row: dict, keys) -> dict:
    out = {}
    for k in keys:
        v = row.get(k)
        if isinstance(v, float):
            v = round(v, 2)
        out[k] = v
    return out


def _window_days(store, start: str, end: str) -> list[dict]:
    return [_pick(d, _DAY_KEEP) for d in store.days(start, end)]


def _window_acts(store, start: str, end: str) -> list[dict]:
    return [_pick(a, _ACT_KEEP) for a in store.activities(start, end)]


# --------------------------------------------------------------------------
# 计划：整周给（很小），每天带 rev 供客户端做 OCC
# --------------------------------------------------------------------------
def _overrides_payload(c: sqlite3.Connection) -> list[dict]:
    """所有「我改过的天」，含 rev。

    为什么单独给：客户端可能改**下周**的课，而 `plan.week` 只装本周——
    只从 week 里取 rev 的话，那种日期永远算 base_rev=0，一改就被判冲突。
    """
    from . import planedit as PE

    items = (PE.list_overrides() or {}).get("items") or []
    out = []
    for it in items:
        d = str(it.get("date") or "")[:10]
        if not d:
            continue
        out.append({
            "date": d,
            "rev": _rev(c, "plan", d),
            "rest": bool(it.get("rest")),
            "note": str(it.get("note") or "")[:200],
            "km": it.get("km"),
            "items": [{
                "name": str(x.get("name") or "")[:60],
                "km": x.get("km"),
                "minutes": x.get("minutes"),
                "label": str(x.get("label") or "")[:8],
            } for x in (it.get("items") or [])],
        })
    return out


def _plan_payload(plan: dict | None, c: sqlite3.Connection) -> dict:
    plan = plan or {}
    week = []
    for w in (plan.get("week") or []):
        d = str(w.get("date") or "")[:10]
        if not d:
            continue
        items = []
        for it in (w.get("items") or []):
            if it.get("rest"):
                continue
            items.append({
                "name": str(it.get("name") or "")[:60],
                "km": it.get("km"),
                "minutes": it.get("minutes"),
                "sport": str(it.get("sport") or "")[:8],
            })
        week.append({
            "date": d,
            "dow": str(w.get("dow") or "")[:4],
            "rest": bool(w.get("rest")),
            "done": bool(w.get("done")),
            "missed": bool(w.get("missed")),
            "trained": bool(w.get("trained")),
            "edited": bool(w.get("edited")),
            "note": str(w.get("note") or "")[:200],
            "items": items,
            "rev": _rev(c, "plan", d),
        })
    return {"available": bool(plan.get("available", plan)),
            "source": str(plan.get("source") or "")[:12],
            "week": week,
            "overrides": _overrides_payload(c),
            "rev": max([x["rev"] for x in week] or [0])}


# --------------------------------------------------------------------------
# pull
# --------------------------------------------------------------------------
def pull(store, home: Path, cursor: int = 0, window: int = WINDOW_DEFAULT,
         plan: dict | None = None, today: str | None = None) -> dict:
    today = today or _today()
    try:
        window = int(window)
    except (TypeError, ValueError):
        window = WINDOW_DEFAULT
    window = max(WINDOW_MIN, min(WINDOW_MAX, window))
    start = (dt.date.fromisoformat(today)
             - dt.timedelta(days=window - 1)).isoformat()

    c = _db(home)
    try:
        notes = []
        deleted = []
        rows = c.execute(
            "SELECT DISTINCT key FROM changes WHERE kind='note' AND id>? "
            "ORDER BY key", (int(cursor),)).fetchall()
        for r in rows:
            d = str(r["key"])
            rev = _rev(c, "note", d)
            tomb = c.execute("SELECT rev FROM tombstones WHERE kind='note' "
                             "AND key=?", (d,)).fetchone()
            if tomb:
                deleted.append({"date": d, "rev": int(tomb["rev"])})
                continue
            row = store.note_for(d)
            if not row:
                continue
            notes.append({"date": d, "text": str(row.get("text") or "")[:MAX_TEXT],
                          "at": str(row.get("created_at") or ""), "rev": rev})
        return {
            "ok": True,
            "cursor": _cursor(c),
            "server_time": int(time.time()),
            "window": {"from": start, "to": today, "days": window},
            "days": _window_days(store, start, today),
            "acts": _window_acts(store, start, today),
            "plan": _plan_payload(plan, c),
            "notes": notes,
            "deleted_notes": deleted,
        }
    finally:
        c.close()


# --------------------------------------------------------------------------
# push
# --------------------------------------------------------------------------
def _apply_one(c: sqlite3.Connection, store, op: dict, at: int) -> dict:
    """返回 {applied: rev} 或 {conflict: {...}}。异常由调用方兜。"""
    kind = str(op.get("kind") or "")
    key = str(op.get("key") or "")[:10]
    payload = op.get("payload") or {}
    if kind not in ("note", "plan"):
        return {"error": f"未知类型：{kind}"}
    try:
        dt.date.fromisoformat(key)
    except ValueError:
        return {"error": f"日期不合法：{key}"}

    server_rev = _rev(c, kind, key)
    try:
        base = int(op.get("base_rev") or 0)
    except (TypeError, ValueError):
        base = 0
    if base != server_rev:
        return {"conflict": _server_state(c, store, kind, key)}

    if kind == "note":
        if payload.get("deleted"):
            _tomb(c, kind, key, at)
            return {"rev": _rev(c, kind, key)}
        text = str(payload.get("text") or "").strip()[:MAX_TEXT]
        if not text:
            return {"error": "笔记是空的"}
        store.add_note(text, date=key, source="user")
        _bump(c, kind, key, at)
        return {"rev": _rev(c, kind, key)}

    # plan：整条替换 / 撤销回数据源
    from . import planedit as PE

    if payload.get("deleted"):
        PE.clear_day(key)
        _tomb(c, kind, key, at)
        return {"rev": _rev(c, kind, key)}
    items = payload.get("items") or []
    if not isinstance(items, list):
        return {"error": "items 必须是数组"}
    try:
        PE.save_day(key, items, rest=bool(payload.get("rest")),
                    note=str(payload.get("note") or "")[:200])
    except ValueError as e:
        return {"error": str(e)}
    _bump(c, kind, key, at)
    return {"rev": _rev(c, kind, key)}


def _server_state(c: sqlite3.Connection, store, kind: str, key: str) -> dict:
    rev = _rev(c, kind, key)
    tomb = c.execute("SELECT rev FROM tombstones WHERE kind=? AND key=?",
                     (kind, key)).fetchone()
    if kind == "note":
        row = store.note_for(key)
        return {"kind": kind, "key": key, "rev": rev,
                "deleted": bool(tomb),
                "text": "" if tomb else str((row or {}).get("text") or ""),
                "at": str((row or {}).get("created_at") or "")}
    from . import planedit as PE

    items = (PE.list_overrides() or {}).get("items") or []
    ov = next((x for x in items if x.get("date") == key), {}) or {}
    return {"kind": kind, "key": key, "rev": rev, "deleted": bool(tomb),
            "rest": bool(ov.get("rest")), "note": str(ov.get("note") or ""),
            "items": ov.get("items") or []}


def push(store, home: Path, ops: list, cursor: int = 0) -> dict:
    if not isinstance(ops, list):
        return {"ok": False, "error": "ops 必须是数组"}
    if len(ops) > MAX_OPS:
        return {"ok": False, "error": f"一次最多 {MAX_OPS} 条"}
    at = int(time.time())
    applied, conflicts, errors = [], [], []
    c = _db(home)
    try:
        # 顺手清掉一周前的幂等记录，别让它无限长
        c.execute("DELETE FROM applied WHERE at < ?", (at - 7 * 86400,))
        for op in ops:
            oid = str(op.get("id") or "")
            if not oid:
                errors.append({"id": "", "error": "缺 id"})
                continue
            dup = c.execute("SELECT 1 FROM applied WHERE id=?", (oid,)).fetchone()
            if dup:
                applied.append({"id": oid, "dup": True,
                                "rev": _rev(c, str(op.get("kind") or ""),
                                            str(op.get("key") or "")[:10])})
                continue
            try:
                res = _apply_one(c, store, op, at)
            except Exception as e:      # noqa: BLE001 - 单条坏不该毁整批
                c.rollback()
                errors.append({"id": oid, "error": f"{type(e).__name__}: {e}"})
                continue
            if "error" in res:
                errors.append({"id": oid, "error": res["error"]})
            elif "conflict" in res:
                conflicts.append({"id": oid, **res["conflict"]})
            else:
                c.execute("INSERT OR REPLACE INTO applied(id,at) VALUES(?,?)",
                          (oid, at))
                c.commit()
                applied.append({"id": oid, "rev": res["rev"]})
        cur = _cursor(c)
        return {"ok": True, "cursor": cur, "applied": applied,
                "conflicts": conflicts, "errors": errors}
    finally:
        c.close()

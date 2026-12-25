# -*- coding: utf-8 -*-
"""记忆层：`user_profile` / `decision_log` / `decision_feedback` 三张表。

P1「会记住」的地基
------------------
首页能按情境换排布（homefocus）只算「看情况」，还不算「懂人」。要让系统
从「每天用同一套公式算一遍」变成「记得你上周选了降量、记得你膝盖疼过、
记得哪条建议你采纳过」，得先把三件事落到本机库里：

* **user_profile**：目标赛事、每周想跑几次、伤病、需要睡多久、作息偏好。
  这些是规则和模型都用得上的一等事实，不再是散落在备注里的一句话。
* **decision_log**：每条结论一行 = 判断 + 动作 + 规则版本 + **Evidence 快照**。
  存快照而不是引用，之后改公式/改口径都不影响历史；改公式前可以拿历史
  双跑对比（见 docs/体验诊断与智能升级方案.md P1）。
* **decision_feedback**：用户对当天结论的「采纳 / 没用」。一条决策一行
  （再点会覆盖），和 decision_log 组成闭环：采纳率是「是否变聪明」的第一个
  可量化信号。

边界
----
* 纯本机：和 pain / explore 同一档，不上报云端。
* 所有写操作失败都吞掉并返回 `ok=False` / 0，不让首页或教练页因为记不了账
  而打不开。读不到就是空 dict / 空表。
* 表结构只在这里写一份（`MEMORY_DDL`），store.py 建库时拼进去；单独调用
  本模块时也会按它建表（懒建，按调用方给的 db 路径）。
"""
from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import json
import re
import sqlite3
import time
from pathlib import Path

from . import evidence as EV
from . import fetch as F

# 三张表 + 一条索引。只用 IF NOT EXISTS：老库、新库、测试临时库都走同一份。
MEMORY_DDL = """
CREATE TABLE IF NOT EXISTS user_profile (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS decision_log (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    day          TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    kind         TEXT NOT NULL DEFAULT 'today',
    headline     TEXT NOT NULL DEFAULT '',
    action       TEXT NOT NULL DEFAULT '',
    rule_version TEXT NOT NULL DEFAULT '',
    evidence     TEXT NOT NULL DEFAULT '[]',
    payload      TEXT NOT NULL DEFAULT '{}',
    dedupe       TEXT NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS idx_decision_day ON decision_log(day);
CREATE TABLE IF NOT EXISTS decision_feedback (
    decision_id INTEGER PRIMARY KEY,
    verdict     TEXT NOT NULL,
    note        TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL DEFAULT ''
);
"""

# 画像可编辑项：(key, 标签, 输入提示)。顺序就是页面上从上到下的顺序。
# 改这里要同步看 `ui.profile_page` 的渲染（它只读这份清单，不另写一遍名字）。
PROFILE_FIELDS = (
    ("goal", "目标赛事 / 目标", "例如 12/27 福州全马，目标 3:45"),
    ("weekly_runs", "每周想跑几次", "例如 5"),
    ("injury", "旧伤 / 当前不适", "例如 左膝外侧，月跑量一上来就疼"),
    ("sleep_need_h", "每天需要睡几小时", "例如 8"),
    ("prefer_time", "通常什么时候练", "例如 早上 / 午休 / 晚上"),
    ("notes", "还想让教练知道的", "例如 周日下午固定长距离"),
)
PROFILE_KEYS = tuple(k for k, _l, _h in PROFILE_FIELDS)
PROFILE_LABEL = {k: l for k, l, _h in PROFILE_FIELDS}
PROFILE_HINT = {k: h for k, _l, h in PROFILE_FIELDS}

# 反馈只有两种：采纳（按这条去练了）/ 没用（看了但没照做）。
FEEDBACK_VERDICTS = ("adopted", "useless")
FEEDBACK_LABEL = {"adopted": "采纳了", "useless": "没用"}

_MAX_VALUE = 240


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def today() -> str:
    return dt.date.today().isoformat()


def _connect(db=None) -> sqlite3.Connection:
    """每次现开现关：一张表一天写不了几次，换来没有跨线程/锁文件的麻烦。

    `db` 缺省走 `fetch.default_db()`（同一个 GARMIN_HOME 规则，自检也会
    把它重定向到临时库），所以不会写进用户真实库。
    """
    path = F.default_db() if db is None else Path(db)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 20000")
    conn.executescript(MEMORY_DDL)
    return conn


@contextlib.contextmanager
def _open(db=None):
    conn = _connect(db)
    try:
        yield conn
    finally:
        try:
            conn.close()
        except sqlite3.Error:
            pass


# ---------------------------------------------------------------- 画像
def profile(db=None) -> dict:
    """读画像：只返回填过值的项（``{}`` = 还没填过）。"""
    try:
        with _open(db) as c:
            rows = c.execute("SELECT key, value FROM user_profile").fetchall()
    except Exception:                 # noqa: BLE001 - 画像读不到当没填
        return {}
    out = {}
    for r in rows:
        k = str(r["key"] or "")
        v = str(r["value"] or "").strip()
        if k in PROFILE_LABEL and v:
            out[k] = v
    return out


def set_profile_field(key: str, value, db=None) -> dict:
    """写一项画像；空串 = 删掉（用户清空输入框）。认不出的键不写。"""
    key = str(key or "").strip()
    if key not in PROFILE_LABEL:
        return {"ok": False, "error": "不认识的画像项"}
    v = str(value or "").strip()[:_MAX_VALUE]
    try:
        with _open(db) as c:
            if v:
                c.execute(
                    "INSERT INTO user_profile (key, value, updated_at) VALUES (?, ?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
                    "updated_at = excluded.updated_at",
                    (key, v, _now()))
            else:
                c.execute("DELETE FROM user_profile WHERE key = ?", (key,))
            c.commit()
    except Exception as e:            # noqa: BLE001 - 写不进也不能把页面拖垮
        return {"ok": False, "error": f"没存上：{type(e).__name__}"}
    return {"ok": True, "key": key, "value": v}


def profile_items(db=None) -> list[dict]:
    """页面表单用的完整清单（没填的项 value 为空串，仍要画出来）。"""
    p = profile(db)
    return [{"key": k, "label": l, "hint": h, "value": p.get(k, "")}
            for k, l, h in PROFILE_FIELDS]


def parse_weekly_target(raw) -> int | None:
    """「每周想跑几次」的解析（唯一口径）：取第一个整数，限 1–14，否则 None。

    `weekreview` / 主动洞察 / 以后任何读这个字段的地方都调这里，
    不要各自再写一遍正则（以前 `weekreview._weekly_target` 是私有副本）。
    """
    m = re.search(r"\d+", str(raw or ""))
    if not m:
        return None
    try:
        n = int(m.group(0))
    except ValueError:
        return None
    return n if 1 <= n <= 14 else None


def parse_sleep_need(raw) -> float | None:
    """「每天需要睡几小时」的解析（唯一口径）：5–12 小时，否则 None。

    用户可能填 `8`、`7.5`、`8 小时`、甚至 `480`（分钟）——统一在这里归一。
    """
    m = re.search(r"\d+(?:\.\d+)?", str(raw or ""))
    if not m:
        return None
    try:
        v = float(m.group(0))
    except ValueError:
        return None
    if v > 24:                    # 填的是分钟
        v = v / 60.0
    return round(v, 2) if 5.0 <= v <= 12.0 else None


def weekly_target(profile=None, db=None) -> int | None:
    """画像里的每周目标次数（传 profile 用这份，否则现读库）。"""
    p = profile if isinstance(profile, dict) else profile(db=db)
    return parse_weekly_target((p or {}).get("weekly_runs"))


def sleep_need_h(profile=None, db=None) -> float | None:
    """画像里的「每天需要睡几小时」（传 profile 用这份，否则现读库）。"""
    p = profile if isinstance(profile, dict) else profile(db=db)
    return parse_sleep_need((p or {}).get("sleep_need_h"))


def profile_brief(db=None) -> str:
    """一行画像摘要（给教练 prompt / 复盘用）：`目标：… · 每周 5 次 · …`。"""
    p = profile(db)
    bits = []
    if p.get("goal"):
        bits.append(f"目标：{p['goal']}")
    if p.get("weekly_runs"):
        bits.append(f"每周 {p['weekly_runs']} 次")
    if p.get("injury"):
        bits.append(f"伤病：{p['injury']}")
    if p.get("sleep_need_h"):
        bits.append(f"需睡 {p['sleep_need_h']} 小时")
    if p.get("prefer_time"):
        bits.append(f"偏好 {p['prefer_time']}")
    if p.get("notes"):
        bits.append(p["notes"])
    return " · ".join(bits)


# ---------------------------------------------------------------- 决策日志
def _dedupe(kind: str, day: str, rule_version: str, headline: str, action: str) -> str:
    raw = "|".join([kind, day, rule_version, headline, action])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:24]


def _dumps(obj, limit: int = 20000) -> str:
    try:
        s = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        return "[]" if isinstance(obj, list) else "{}"
    return s[:limit]


def log_decision(day: str, headline: str, *, action: str = "",
                 rule_version: str = "", evidence_items=None, payload=None,
                 kind: str = "today", created_at: str = "", db=None) -> int:
    """记一条结论，返回 decision_log.id；写不进返回 0。

    **幂等**：同一天同一规则版本同一句话同一动作只留一行（`dedupe` 唯一键），
    首页被反复渲染、App 与网页端都打开一次也不会翻倍。证据存的是
    `evidence.snapshot()`（只留值不留引用）。
    """
    day = str(day or today())[:10]
    headline = str(headline or "").strip()[:200]
    if not headline:
        return 0
    action = str(action or "").strip()[:200]
    rule_version = str(rule_version or "").strip()[:40]
    kind = str(kind or "today").strip()[:20] or "today"
    key = _dedupe(kind, day, rule_version, headline, action)
    # 先查后写：同一天同一版本已经记过就直接返回，不开写事务。
    # 首页每次渲染都会走到这里；哪怕 `INSERT OR IGNORE` 没插进新行，commit
    # 也会改 garmin.db 的 mtime —— 首页缓存（serve._home_stamp）与能力评估
    # 指纹（assess._build_fp）都靠文件 mtime 失效，会被自己这行写操作反复
    # 击穿，返回首页就得重算整份能力评估（2026-12-25 实测数秒卡顿）。
    try:
        with _open(db) as c:
            row = c.execute("SELECT id FROM decision_log WHERE dedupe = ?",
                            (key,)).fetchone()
        if row:
            return int(row["id"])
    except Exception:                 # noqa: BLE001 - 查不了按没记过继续走写入
        pass
    try:
        snaps = EV.snapshot(evidence_items or [])
        with _open(db) as c:
            c.execute(
                "INSERT OR IGNORE INTO decision_log "
                "(day, created_at, kind, headline, action, rule_version, "
                " evidence, payload, dedupe) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (day, created_at or _now(), kind, headline, action, rule_version,
                 _dumps(snaps), _dumps(payload if isinstance(payload, dict) else {}),
                 key))
            c.commit()
            row = c.execute("SELECT id FROM decision_log WHERE dedupe = ?",
                            (key,)).fetchone()
            return int(row["id"]) if row else 0
    except Exception:                 # noqa: BLE001 - 记不了账不影响页面
        return 0


def _row_to_decision(r) -> dict:
    def _load(raw, default):
        try:
            v = json.loads(raw or "")
            return v if isinstance(v, type(default)) else default
        except (TypeError, ValueError):
            return default

    return {
        "id": int(r["id"]),
        "day": str(r["day"] or ""),
        "created_at": str(r["created_at"] or ""),
        "kind": str(r["kind"] or ""),
        "headline": str(r["headline"] or ""),
        "action": str(r["action"] or ""),
        "rule_version": str(r["rule_version"] or ""),
        "evidence": _load(r["evidence"], []),
        "payload": _load(r["payload"], {}),
    }


def decision(decision_id, db=None) -> dict | None:
    """按 id 取一条决策（附当时的证据快照与用户反馈）。"""
    try:
        ident = int(decision_id)
    except (TypeError, ValueError):
        return None
    if ident <= 0:
        return None
    try:
        with _open(db) as c:
            r = c.execute("SELECT * FROM decision_log WHERE id = ?", (ident,)).fetchone()
            if not r:
                return None
            d = _row_to_decision(r)
            fb = c.execute(
                "SELECT verdict, note, created_at FROM decision_feedback "
                "WHERE decision_id = ?", (ident,)).fetchone()
    except Exception:                 # noqa: BLE001
        return None
    d["feedback"] = ({"verdict": str(fb["verdict"] or ""),
                      "note": str(fb["note"] or ""),
                      "created_at": str(fb["created_at"] or "")} if fb else None)
    return d


def decision_of_day(day: str, kind: str = "today", db=None) -> dict | None:
    """某一天最近的一条结论（同一天多版本取 id 最大的那条）。"""
    d = str(day or today())[:10]
    try:
        with _open(db) as c:
            r = c.execute(
                "SELECT * FROM decision_log WHERE day = ? AND kind = ? "
                "ORDER BY id DESC LIMIT 1", (d, str(kind or "today"))).fetchone()
            if not r:
                return None
            out = _row_to_decision(r)
            fb = c.execute(
                "SELECT verdict, note, created_at FROM decision_feedback "
                "WHERE decision_id = ?", (out["id"],)).fetchone()
    except Exception:                 # noqa: BLE001
        return None
    out["feedback"] = ({"verdict": str(fb["verdict"] or ""),
                        "note": str(fb["note"] or ""),
                        "created_at": str(fb["created_at"] or "")} if fb else None)
    return out


def recent_decisions(days: int = 14, limit: int = 20, db=None) -> list[dict]:
    """最近 N 天的决策（新→旧），带反馈状态；只读不写。"""
    try:
        n = max(1, min(int(days), 365))
    except (TypeError, ValueError):
        n = 14
    try:
        lim = max(1, min(int(limit), 200))
    except (TypeError, ValueError):
        lim = 20
    since = (dt.date.today() - dt.timedelta(days=n)).isoformat()
    try:
        with _open(db) as c:
            rows = c.execute(
                "SELECT d.*, f.verdict AS fb_verdict, f.note AS fb_note, "
                "f.created_at AS fb_at FROM decision_log d "
                "LEFT JOIN decision_feedback f ON f.decision_id = d.id "
                "WHERE d.day >= ? ORDER BY d.day DESC, d.id DESC LIMIT ?",
                (since, lim)).fetchall()
    except Exception:                 # noqa: BLE001
        return []
    out = []
    for r in rows:
        d = _row_to_decision(r)
        d["feedback"] = ({"verdict": str(r["fb_verdict"] or ""),
                          "note": str(r["fb_note"] or ""),
                          "created_at": str(r["fb_at"] or "")}
                         if r["fb_verdict"] else None)
        out.append(d)
    return out


def decisions_between(start: str, end: str, limit: int = 50, db=None) -> list[dict]:
    """区间内（含两端）的决策，新→旧，带反馈状态。周复盘按周取用。"""
    s10, e10 = str(start or "")[:10], str(end or "")[:10]
    if not s10 or not e10:
        return []
    try:
        lim = max(1, min(int(limit), 200))
    except (TypeError, ValueError):
        lim = 50
    try:
        with _open(db) as c:
            rows = c.execute(
                "SELECT d.*, f.verdict AS fb_verdict, f.note AS fb_note, "
                "f.created_at AS fb_at FROM decision_log d "
                "LEFT JOIN decision_feedback f ON f.decision_id = d.id "
                "WHERE d.day >= ? AND d.day <= ? "
                "ORDER BY d.day DESC, d.id DESC LIMIT ?",
                (s10, e10, lim)).fetchall()
    except Exception:                 # noqa: BLE001
        return []
    out = []
    for r in rows:
        d = _row_to_decision(r)
        d["feedback"] = ({"verdict": str(r["fb_verdict"] or ""),
                          "note": str(r["fb_note"] or ""),
                          "created_at": str(r["fb_at"] or "")}
                         if r["fb_verdict"] else None)
        out.append(d)
    return out


def give_feedback(decision_id, verdict: str, note: str = "", db=None) -> dict:
    """对一条结论表态：`adopted` 或 `useless`。一条决策只留最新一次表态。"""
    try:
        ident = int(decision_id)
    except (TypeError, ValueError):
        return {"ok": False, "error": "结论编号不对"}
    v = str(verdict or "").strip()
    if v not in FEEDBACK_VERDICTS:
        return {"ok": False, "error": "表态只能是采纳或没用"}
    note = str(note or "").strip()[:_MAX_VALUE]
    try:
        with _open(db) as c:
            if not c.execute("SELECT 1 FROM decision_log WHERE id = ?",
                             (ident,)).fetchone():
                return {"ok": False, "error": "没有这条结论"}
            c.execute(
                "INSERT INTO decision_feedback (decision_id, verdict, note, created_at) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(decision_id) DO UPDATE SET "
                "verdict = excluded.verdict, note = excluded.note, "
                "created_at = excluded.created_at",
                (ident, v, note, _now()))
            c.commit()
    except Exception as e:            # noqa: BLE001
        return {"ok": False, "error": f"没记上：{type(e).__name__}"}
    return {"ok": True, "decision_id": ident, "verdict": v}


def feedback_of(decision_id, db=None) -> dict | None:
    """某条决策当前的反馈（没有就 None）。"""
    try:
        ident = int(decision_id)
    except (TypeError, ValueError):
        return None
    if ident <= 0:
        return None
    try:
        with _open(db) as c:
            r = c.execute("SELECT verdict, note, created_at FROM decision_feedback "
                          "WHERE decision_id = ?", (ident,)).fetchone()
    except Exception:                 # noqa: BLE001
        return None
    if not r:
        return None
    return {"verdict": str(r["verdict"] or ""), "note": str(r["note"] or ""),
            "created_at": str(r["created_at"] or "")}


def feedback_summary(days: int = 14, db=None) -> dict:
    """近 N 天闭环情况：记了几条结论、几条有表态、采纳/没用各几条、采纳率。

    `adoption_rate` 是「有表态的里面采纳占多少」（0–100，没表态就是 None）——
    没表态的不算进分母，否则用得少的人永远显得「没用」。
    """
    try:
        n = max(1, min(int(days), 365))
    except (TypeError, ValueError):
        n = 14
    since = (dt.date.today() - dt.timedelta(days=n)).isoformat()
    out = {"days": n, "decisions": 0, "rated": 0, "adopted": 0, "useless": 0,
           "adoption_rate": None}
    try:
        with _open(db) as c:
            row = c.execute(
                "SELECT COUNT(*) AS n, "
                "SUM(CASE WHEN f.verdict IS NOT NULL THEN 1 ELSE 0 END) AS rated, "
                "SUM(CASE WHEN f.verdict = 'adopted' THEN 1 ELSE 0 END) AS adopted, "
                "SUM(CASE WHEN f.verdict = 'useless' THEN 1 ELSE 0 END) AS useless "
                "FROM decision_log d LEFT JOIN decision_feedback f "
                "ON f.decision_id = d.id WHERE d.day >= ?", (since,)).fetchone()
    except Exception:                 # noqa: BLE001
        return out
    if row:
        out["decisions"] = int(row["n"] or 0)
        out["rated"] = int(row["rated"] or 0)
        out["adopted"] = int(row["adopted"] or 0)
        out["useless"] = int(row["useless"] or 0)
    if out["rated"] > 0:
        out["adoption_rate"] = round(100.0 * out["adopted"] / out["rated"], 1)
    return out


def period_summary(start: str, end: str, db=None) -> dict:
    """区间内（含两端）的结论与反馈汇总：周报/年报复用同一份口径。

    返回 `decisions`（结论条数）/ `rated` / `adopted` / `useless` /
    `adoption_rate`（0–100，没表态为 None）/ `top_headline`（最常出现的一句）。
    和 `feedback_summary` 的差别只有一个是按「今天往前 N 天」、这个是按
    显式区间（周报的周一~周日、年报的 1/1~12/31），口径完全一致。
    """
    s10, e10 = str(start or "")[:10], str(end or "")[:10]
    out = {"decisions": 0, "rated": 0, "adopted": 0, "useless": 0,
           "adoption_rate": None, "top_headline": ""}
    if not s10 or not e10:
        return out
    try:
        with _open(db) as c:
            row = c.execute(
                "SELECT COUNT(*) AS n, "
                "SUM(CASE WHEN f.verdict IS NOT NULL THEN 1 ELSE 0 END) AS rated, "
                "SUM(CASE WHEN f.verdict = 'adopted' THEN 1 ELSE 0 END) AS adopted, "
                "SUM(CASE WHEN f.verdict = 'useless' THEN 1 ELSE 0 END) AS useless "
                "FROM decision_log d LEFT JOIN decision_feedback f "
                "ON f.decision_id = d.id WHERE d.day >= ? AND d.day <= ?",
                (s10, e10)).fetchone()
            top = c.execute(
                "SELECT headline, COUNT(*) AS n FROM decision_log "
                "WHERE day >= ? AND day <= ? AND headline <> '' "
                "GROUP BY headline ORDER BY n DESC, MAX(id) DESC LIMIT 1",
                (s10, e10)).fetchone()
    except Exception:                 # noqa: BLE001
        return out
    if row:
        out["decisions"] = int(row["n"] or 0)
        out["rated"] = int(row["rated"] or 0)
        out["adopted"] = int(row["adopted"] or 0)
        out["useless"] = int(row["useless"] or 0)
    if out["rated"] > 0:
        out["adoption_rate"] = round(100.0 * out["adopted"] / out["rated"], 1)
    if top:
        out["top_headline"] = str(top["headline"] or "")
    return out


if __name__ == "__main__":
    # 手动看一眼：python -m garmin_cn.memory
    print("profile:", profile() or "（还没填）")
    print("brief  :", profile_brief() or "（空）")
    print("summary:", feedback_summary())
    for d in recent_decisions(limit=5):
        print(f"  #{d['id']} {d['day']} {d['headline']} / {d['action']}"
              f" · 反馈={((d['feedback'] or {}).get('verdict') or '—')}")

# -*- coding: utf-8 -*-
"""统一取数：选源 → 续签重试 → 失败分类 → 数据健康，一处管完。

为什么要有这一层
----------------
以前每加一个取数入口，作者都要自己记得四件事：401 先免密续签再重试一次
（`_renew_client` 在 garmin_cn 里被 38 处引用，还漏过两次）、失败要归类成
人话、要不要写诊断日志、这个源今天到底还活着吗。漏一件的表现都很像
「数据错了」：续签没人接 → 一直显示「需要登录」；401 被 `except Exception`
吞掉 → 页面变成空白或 0；高驰缺字段 → 和佳明的数混着算。提交记录里的
fix 大头就是这一类。

这一层把四件事收成一个调用：

    res = fetch.call("garmin", "weather", attempt, renew=appapi._renew_client)
    res = fetch.first("today", [("garmin", a), ("coros", b)])

约定
----
* **不替调用方选源**：`first` 只按给的顺序试，「哪个源更准」是业务知识；
* **只在 401 类失败后续签重试一次**，正常路径一次请求都不多付；续签只免密
  换票，不碰密码，续不上就如实说「要人登一次」；
* **失败原因只有七种**：auth / quota / rate / net / not_found / empty / error，
  文案在 `REASON_TEXT`，页面与健康条都读这一份，不各写一句；
* **每次调用落一行 `source_health`（按天、按源）+ 一行 JSON 诊断事件**，
  「这个源今天还活着吗、缺到哪天」从这里查，不再去库里猜。

纯标准库；表结构与 `store.py` 共用同一份 DDL（`SOURCE_HEALTH_DDL`）。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import threading
import time
import urllib.error
from pathlib import Path

from . import diag

# 健康条与提示里的源名字；顺序就是展示顺序。
SOURCE_LABEL = {
    "garmin": "佳明",
    "garmin_api": "佳明 API",
    "coros": "高驰",
    "huawei": "华为",
    "keep": "Keep",
    "mi": "小米体重",
    "hwhealth": "华为体重",
    "local": "本机",
}

# 失败原因 → 一句人话。只有这一份，别处不要再写「会话过期」「未登录」之类的变体。
REASON_TEXT = {
    "auth": "需要重新登录",
    "quota": "额度不足",
    "rate": "请求太频繁",
    "net": "网络没连上",
    "not_found": "没有这项数据",
    "empty": "没有拉到数据",
    "error": "这次没取到",
}

# 失败原因 → 下一步动作（健康条点开、卡片兜底提示用）。
REASON_HINT = {
    "auth": "去「我的」重新登录一次",
    "quota": "检查额度后再试",
    "rate": "稍后会自动重试",
    "net": "检查网络后再试",
    "not_found": "换一个入口看看",
    "empty": "过一会儿再同步",
    "error": "稍后再试",
}

# 数据健康账本：每个源每天一行。更新时保留上一次成功的 last_ok_at，
# 失败不会把「上次哪天拉到过」抹掉 —— 健康条要说的正是「上次成功是什么时候」。
SOURCE_HEALTH_DDL = """
CREATE TABLE IF NOT EXISTS source_health (
    day TEXT, source TEXT, status TEXT,
    last_ok_at TEXT, reason TEXT, covered_until TEXT,
    PRIMARY KEY (day, source)
);
"""


def label(source: str) -> str:
    s = str(source or "")
    return SOURCE_LABEL.get(s, s)


def today() -> str:
    return dt.date.today().isoformat()


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M")


def default_db() -> Path:
    """与 appapi / diag 同一套 HOME 规则：GARMIN_HOME 优先，否则仓库根。"""
    env = os.environ.get("GARMIN_HOME")
    home = Path(env).expanduser() if env else Path(__file__).resolve().parent.parent
    return home / "data" / "garmin.db"


_LOCAL = threading.local()


def _conn(db=None) -> sqlite3.Connection:
    """每个线程、每个库一条连接。Server 是 ThreadingHTTPServer，不能跨线程共用。"""
    path = default_db() if db is None else Path(db)
    key = str(path)
    conns = getattr(_LOCAL, "conns", None)
    if conns is None:
        conns = {}
        _LOCAL.conns = conns
    conn = conns.get(key)
    if conn is not None:
        return conn
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(key, timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 20000")
    conn.executescript(SOURCE_HEALTH_DDL)
    conn.commit()
    conns[key] = conn
    return conn


def close_all(db=None) -> None:
    """关掉当前线程的连接。测试收尾、换库前用；线上进程不需要调。"""
    conns = getattr(_LOCAL, "conns", None) or {}
    keys = [str(Path(db))] if db is not None else list(conns)
    for k in keys:
        conn = conns.pop(k, None)
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass


# ---------------------------------------------------------------- 失败归类
def classify(exc: BaseException | None) -> str:
    """把异常归到七种原因之一。先认异常类型和 HTTP 码，最后才看措辞。"""
    if exc is None:
        return "error"
    name = type(exc).__name__
    if name in ("SessionExpired", "AuthError", "MfaRequired") or \
            name.endswith(("AuthError", "SessionExpired", "MfaRequired")):
        return "auth"
    if isinstance(exc, urllib.error.HTTPError):
        code = int(getattr(exc, "code", 0) or 0)
        if code in (401, 403):
            return "auth"
        if code == 402:
            return "quota"
        if code == 429:
            return "rate"
        if code == 404:
            return "not_found"
        return "net" if code >= 500 else "error"
    if isinstance(exc, urllib.error.URLError):
        return "net"
    if isinstance(exc, TimeoutError):
        return "net"
    if isinstance(exc, OSError):
        # 连接被拒、DNS 失败、TLS 握手失败都在这里
        return "net"
    msg = str(exc).lower()
    if any(k in msg for k in ("quota", "额度", "余额", "insufficient")):
        return "quota"
    if any(k in msg for k in ("429", "too many", "rate limit", "限流")):
        return "rate"
    if any(k in msg for k in ("401", "403", "unauthorized", "未登录", "需要登录",
                              "登录已过期", "会话已过期", "session expired")):
        return "auth"
    if any(k in msg for k in ("timed out", "timeout", "超时", "getaddrinfo",
                              "network", "connection", "unreachable", "网络")):
        return "net"
    if any(k in msg for k in ("404", "not found", "不存在")):
        return "not_found"
    return "error"


def _empty(value) -> bool:
    if value is None:
        return True
    if isinstance(value, (str, bytes, list, tuple, dict, set)):
        return len(value) == 0
    return False


def describe(source: str, reason: str) -> str:
    """一句失败说明：`佳明需要重新登录`。健康条与卡片兜底都用这一句。"""
    r = reason if reason in REASON_TEXT else "error"
    return f"{label(source)}{REASON_TEXT[r]}"


def hint(reason: str) -> str:
    return REASON_HINT.get(reason if reason in REASON_HINT else "error",
                           REASON_HINT["error"])


# ---------------------------------------------------------------- 续签钩子
_RENEW: dict = {}


def register_renew(source: str, fn) -> None:
    """登记某个源的续签函数（返回新凭据，续不上返回 None）。appapi 导入时登记佳明。"""
    if callable(fn):
        _RENEW[source] = fn


def _renewer(source: str):
    fn = _RENEW.get(source)
    if fn is not None:
        return fn
    if source == "garmin":
        # 没登记时懒加载兜底；正常路径是 appapi 导入时 register_renew 过
        try:
            from . import appapi
        except Exception:          # noqa: BLE001
            return None
        return getattr(appapi, "_renew_client", None)
    return None


# ---------------------------------------------------------------- 数据健康
def record(source: str, ok: bool, *, day: str | None = None, reason: str = "",
           covered_until: str = "", db=None, last_ok_at: str = "") -> bool:
    """写一行数据健康。成功刷新 last_ok_at / covered_until，失败只改状态与原因。

    写不进（库被锁 / 目录只读）只记一行诊断、返回 False，绝不把取数拖垮。
    """
    d = day or today()
    try:
        conn = _conn(db)
        conn.execute(
            "INSERT INTO source_health (day, source, status, last_ok_at, reason, covered_until) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(day, source) DO UPDATE SET "
            "status = excluded.status, reason = excluded.reason, "
            "last_ok_at = CASE WHEN excluded.last_ok_at <> '' THEN excluded.last_ok_at "
            "ELSE source_health.last_ok_at END, "
            "covered_until = CASE WHEN excluded.covered_until <> '' THEN excluded.covered_until "
            "ELSE source_health.covered_until END",
            (d, source, "ok" if ok else "fail",
             (last_ok_at or _now()) if ok else "",
             "" if ok else (reason or "error"),
             (covered_until or d) if ok else covered_until),
        )
        conn.commit()
        return True
    except Exception as e:         # noqa: BLE001 - 健康账本写不进不拖垮取数
        try:
            diag.log("fetch", f"source_health 写不进：{type(e).__name__}")
        except Exception:          # noqa: BLE001
            pass
        return False


def health(day: str | None = None, *, db=None) -> list[dict]:
    """某一天每个源的健康行，按固定展示顺序排。读不到就是空表，不抛。"""
    d = day or today()
    try:
        conn = _conn(db)
        rows = [dict(r) for r in conn.execute(
            "SELECT day, source, status, last_ok_at, reason, covered_until "
            "FROM source_health WHERE day = ?", (d,))]
    except Exception:              # noqa: BLE001 - 健康条读不到不能把页面拖垮
        return []
    order = {k: i for i, k in enumerate(SOURCE_LABEL)}
    rows.sort(key=lambda r: (order.get(r.get("source"), 99), str(r.get("source") or "")))
    return rows


def _when(last_ok_at: str, day: str) -> str:
    s = str(last_ok_at or "")
    if not s:
        return ""
    hm = s[-5:]
    return hm if s[:10] == day else f"{s[5:10]} {hm}".strip()


def health_summary(day: str | None = None, *, db=None) -> dict:
    """给「数据可信条」用的结构化摘要 + 一行话：`佳明 ✓ 09:12 · 高驰 需要重新登录`。"""
    d = day or today()
    items = []
    for r in health(d, db=db):
        src = r.get("source") or ""
        ok = r.get("status") == "ok"
        if ok:
            when = _when(r.get("last_ok_at") or "", d)
            text = f"{label(src)} ✓" + (f" {when}" if when else "")
            reason = ""
        else:
            reason = r.get("reason") or "error"
            text = describe(src, reason)
        items.append({
            "source": src,
            "label": label(src),
            "status": r.get("status") or "",
            "reason": reason,
            "reason_text": REASON_TEXT.get(reason, "") if reason else "",
            "hint": hint(reason) if reason else "",
            "last_ok_at": r.get("last_ok_at") or "",
            "covered_until": r.get("covered_until") or "",
            "text": text,
        })
    return {
        "day": d,
        "items": items,
        "text": " · ".join(it["text"] for it in items),
        "needs": [it["source"] for it in items if it["status"] != "ok"],
    }


def health_line(day: str | None = None, *, db=None) -> str:
    """一行健康条文本；还没有任何记录时是空串（页面按「无此块」处理）。"""
    return health_summary(day, db=db)["text"]


# ---------------------------------------------------------------- 取数
def _event(source: str, what: str, ok: bool, reason: str, tries: int,
           ms: int, err: str) -> None:
    """一行 JSON 诊断事件：动作、结果、耗时、原因（架构评审 P6）。"""
    try:
        line = {"t": "fetch", "src": source, "what": what, "ok": bool(ok),
                "reason": reason or "", "tries": tries, "ms": ms}
        if err and not ok:
            line["err"] = " ".join(str(err).split())[:160]
        diag.log("fetch", json.dumps(line, ensure_ascii=False))
    except Exception:              # noqa: BLE001 - 日志写不进不拖垮取数
        pass


def call(source: str, what: str, attempt, *, renew=None, valid=None,
         empty_ok: bool = False, track: bool = True, db=None,
         day: str | None = None, auto_renew: bool = True) -> dict:
    """取一次数：跑 `attempt(ticket)`，401 类失败免密续签重试一次，结果记账。

    * `attempt(ticket)` 收「续签换来的新凭据」，第一次是 None（老调用方忽略它
      就行：`lambda _t: do_something()`）；
    * `renew()` 返回新凭据（truthy 才算续上）或 None；不传时按源自动找
      （佳明 → appapi._renew_client）；
    * `valid(value)` 判断结果算不算取到；默认 None / 空串 / 空容器都算没取到，
      `empty_ok=True` 时放行空结果；
    * 返回 `{"ok", "value", "reason", "reason_text", "source", "what",
      "attempts", "ms", "error"}`，失败时不抛，由调用方决定兜底还是提示。
    """
    t0 = time.monotonic()
    ticket = None
    tries = 0
    value = None
    reason = ""
    err = ""
    while True:
        tries += 1
        try:
            value = attempt(ticket)
        except Exception as e:      # noqa: BLE001 - 归类后如实返回，不再静默
            reason = classify(e)
            err = f"{type(e).__name__}: {e}"
            value = None
        else:
            got = (bool(valid(value)) if valid is not None
                   else (empty_ok or not _empty(value)))
            if got:
                reason = ""
                err = ""
                break
            reason = "empty"
            err = ""
        if reason == "auth" and tries == 1 and auto_renew:
            fn = renew if renew is not None else _renewer(source)
            if fn is not None:
                try:
                    ticket = fn()
                except Exception:   # noqa: BLE001 - 续不上就是「要人登一次」
                    ticket = None
                if ticket:
                    continue
        break
    ok = reason == ""
    ms = int((time.monotonic() - t0) * 1000)
    if track:
        try:
            record(source, ok, day=day, reason=reason, db=db)
        except Exception:           # noqa: BLE001 - 健康账本写不进不拖垮取数
            pass
        _event(source, what, ok, reason, tries, ms, err)
    return {
        "ok": ok,
        "value": value if ok else None,
        "reason": reason,
        "reason_text": REASON_TEXT.get(reason, "") if reason else "",
        "source": source,
        "what": what,
        "attempts": tries,
        "ms": ms,
        "error": " ".join(err.split())[:200],
    }


def first(what: str, candidates, *, db=None, day: str | None = None,
          valid=None, empty_ok: bool = False, track: bool = True) -> dict:
    """按顺序试多个源，第一个取到的赢；全失败时把每个源试过什么、为什么失败都带回来。

    candidates: `[(source, attempt), ...]` 或 `[(source, attempt, renew), ...]`。
    选源顺序由调用方给：`first` 不猜哪个源更准，也不在源之间搬数据。
    """
    tried = []
    last = None
    for item in candidates or []:
        if not item or len(item) < 2:
            continue
        src, attempt = item[0], item[1]
        renew = item[2] if len(item) > 2 else None
        r = call(src, what, attempt, renew=renew, valid=valid, empty_ok=empty_ok,
                 track=track, db=db, day=day)
        tried.append({"source": src, "ok": r["ok"], "reason": r["reason"],
                      "attempts": r["attempts"], "ms": r["ms"]})
        if r["ok"]:
            out = dict(r)
            out["tried"] = tried
            return out
        last = r
    if last is None:
        last = {"ok": False, "value": None, "reason": "empty",
                "reason_text": REASON_TEXT["empty"], "source": "", "what": what,
                "attempts": 0, "ms": 0, "error": "没有可试的源"}
    out = dict(last)
    out["tried"] = tried
    return out


if __name__ == "__main__":
    _s = health_summary()
    print(_s["text"] or "今天还没有取数记录")
    for _it in _s["items"]:
        print(f"  {_it['source']:<8} {_it['status']:<4} "
              f"{_it['reason'] or '-':<10} covered_until={_it['covered_until'] or '-'} "
              f"{_it['hint']}")

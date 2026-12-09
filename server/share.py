# -*- coding: utf-8 -*-
"""分享链接：把一张活动图变成一个别人能打开的地址。

为什么是「客户端出图 + 服务端存」
--------------------------------
活动图是 1080×2000 的复杂版式，服务端没有浏览器，也没有 PIL——真要在服务器上
把 HTML 变成 PNG，得装无头 Chromium 或 cairo，那是一个几 GB 的依赖，而这个
项目的服务端至今零第三方依赖。

反过来，出图这件事在客户端本来就已经做好了（WebView 里的 html2canvas，App 和
网页共用同一段代码）。所以这里只做最薄的另一半：**收下 PNG、发一个短链、把
页面渲染给别人看**。图片本身是逐字节原样存的，不会再压一次。

三个约束
--------
1. **短链必须不可猜**：`secrets.token_urlsafe(12)`，16 个字符，猜不出来。
2. **公开页面不能被搜索引擎收录**：分享是给朋友看的，不是发到公网。
   页面带 `X-Robots-Tag: noindex` 和 `<meta name=robots>`。
3. **会过期**：默认 90 天，`prune()` 在清理任务里跑。健康数据不该无限期留着。

存哪
----
`data/shares.db`（token → 元信息）+ `data/shares/<token>.png`（图片本体）。
分开放是因为图片是几 MB 的二进制，塞进 SQLite 会让备份和查询都变慢。
"""
from __future__ import annotations

import json
import os
import re
import secrets
import sqlite3
import time
from pathlib import Path

DAYS = 90
MAX_BYTES = 2 * 1024 * 1024
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{8,32}$")
# 一个人一小时最多建 20 条：正常分享用不到更多，多了要么是脚本，要么是手滑
RATE_PER_HOUR = 20


def base_dir() -> Path:
    """分享数据的根目录。测试用 `RC_SHARE_DIR` 指到临时目录。"""
    env = os.environ.get("RC_SHARE_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parent / "data"


def _db() -> sqlite3.Connection:
    d = base_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / "shares").mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(d / "shares.db"), timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.executescript("""
        CREATE TABLE IF NOT EXISTS shares(
          token TEXT PRIMARY KEY,
          uid INTEGER NOT NULL,
          aid TEXT NOT NULL,
          title TEXT NOT NULL DEFAULT '',
          km REAL,
          pace_s INTEGER,
          at INTEGER NOT NULL,
          views INTEGER NOT NULL DEFAULT 0,
          bytes INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS shares_uid ON shares(uid, at);
    """)
    _migrate(c)
    return c


def _migrate(c: sqlite3.Connection) -> None:
    """给老库补 `extra` 列：分享页要显示的「时间 / 心率 / 爬升」放 JSON。

    为什么是一列 JSON 而不是四列：分享页展示哪几个数字是会变的（以前只有
    公里和配速），每加一个就 ALTER 一次，以后翻历史迁移记录很难看。这几个
    值只在**渲染分享页**时读，从不参与查询，塞一列足够。
    """
    cols = {r["name"] for r in c.execute("PRAGMA table_info(shares)")}
    if "extra" not in cols:
        c.execute("ALTER TABLE shares ADD COLUMN extra TEXT NOT NULL DEFAULT ''")
        c.commit()


def png_path(token: str) -> Path:
    return base_dir() / "shares" / f"{token}.png"


def create(uid: int, aid: str, png: bytes, title: str = "",
            km: float | None = None, pace_s: int | None = None,
            extra: dict | None = None) -> dict:
    """存一张图，返回 {ok, token, url}。校验不过抛 ValueError。"""
    if not png or len(png) < 64:
        raise ValueError("图片是空的")
    if len(png) > MAX_BYTES:
        raise ValueError(f"图片太大（上限 {MAX_BYTES // 1024 // 1024} MB）")
    if not png.startswith(PNG_MAGIC):
        raise ValueError("只收 PNG")
    aid = str(aid or "").strip()[:32]
    if not aid:
        raise ValueError("缺活动号")

    now = int(time.time())
    c = _db()
    try:
        n = c.execute("SELECT COUNT(*) n FROM shares WHERE uid=? AND at>?",
                      (int(uid), now - 3600)).fetchone()["n"]
        if int(n) >= RATE_PER_HOUR:
            raise ValueError("短时间建得太多了，过一会儿再试")
        token = secrets.token_urlsafe(12)
        while c.execute("SELECT 1 FROM shares WHERE token=?", (token,)).fetchone():
            token = secrets.token_urlsafe(12)
        p = png_path(token)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(png)
        ex = ""
        if extra:
            try:
                ex = json.dumps({k: v for k, v in extra.items() if v is not None},
                                ensure_ascii=False)
            except (TypeError, ValueError):
                ex = ""
        c.execute("INSERT INTO shares(token,uid,aid,title,km,pace_s,at,views,bytes,extra)"
                  " VALUES(?,?,?,?,?,?,?,0,?,?)",
                  (token, int(uid), aid, str(title or "")[:80],
                   float(km) if km is not None else None,
                   int(pace_s) if pace_s else None, now, len(png), ex))
        c.commit()
        return {"ok": True, "token": token, "url": f"/s/{token}"}
    finally:
        c.close()


def get(token: str, touch: bool = True) -> dict | None:
    if not _TOKEN_RE.match(str(token or "")):
        return None
    c = _db()
    try:
        row = c.execute("SELECT * FROM shares WHERE token=?", (str(token),)).fetchone()
        if not row:
            return None
        d = dict(row)
        try:
            d["extra"] = json.loads(d.get("extra") or "{}")
        except ValueError:
            d["extra"] = {}
        if touch:
            c.execute("UPDATE shares SET views=views+1 WHERE token=?", (token,))
            c.commit()
        return d
    finally:
        c.close()


def prune(days: int = DAYS) -> int:
    """删掉过期分享（图 + 行）。返回删了几条。"""
    cutoff = int(time.time()) - days * 86400
    c = _db()
    try:
        rows = c.execute("SELECT token FROM shares WHERE at<?", (cutoff,)).fetchall()
        for r in rows:
            try:
                png_path(r["token"]).unlink(missing_ok=True)
            except OSError:
                pass
        c.execute("DELETE FROM shares WHERE at<?", (cutoff,))
        c.commit()
        return len(rows)
    finally:
        c.close()


def stats() -> dict:
    c = _db()
    try:
        r = c.execute("SELECT COUNT(*) n, COALESCE(SUM(bytes),0) b,"
                      " COALESCE(SUM(views),0) v FROM shares").fetchone()
        return {"shares": int(r["n"]), "bytes": int(r["b"]), "views": int(r["v"])}
    finally:
        c.close()

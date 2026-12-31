# -*- coding: utf-8 -*-
"""网页版（iPhone / 浏览器）的账号、数据源与页面路由。

边界
----
- **Android 仍走 APK**，本地同步；这里只服务浏览器用户。
- 每个用户一个 `GARMIN_HOME=/opt/runnercoach/users/<uid>`，渲染/同步用短命
  子进程，避免 `garmin_cn.appapi` 的模块级 HOME 在多用户间串数据。
- 账密 AES-GCM 加密，主密钥 `/opt/runnercoach/data/web.key`（0600）。
  不写日志、不回显；用户可在「我的」里删除。
- 页面 HTML 复用 `garmin_cn` 的渲染函数，外面套一层移动端 PWA 壳。

不作为
------
不做视频/长图渲染、不做实时并发、不把 `/manage` 暴露给普通用户。
"""
from __future__ import annotations

import base64
import datetime as dt
import html as H
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
import zlib
from pathlib import Path

import mediaclean as MC

APP_DIR = Path(__file__).resolve().parent
WEB_DIR = APP_DIR / "web"
USERS_DIR = Path(os.environ.get("RC_WEB_USERS", str(APP_DIR / "users")))
KEY_PATH = Path(os.environ.get("RC_WEB_KEY", str(APP_DIR / "data" / "web.key")))
COOKIE = "rc_tok"
COOKIE_MAX = 30 * 86400
WORKER_STARTED = False
_WORKER_LOCK = threading.Lock()
_LOCAL = threading.local()


# ---------------------------------------------------------------- 基础设施
def _A():
    import app as A

    return A


def _M():
    import manage as M

    return M


def init() -> None:
    """建表、建目录、把上次进程崩掉时卡在 running 的任务放回 pending。"""
    USERS_DIR.mkdir(parents=True, exist_ok=True)
    KEY_PATH.parent.mkdir(parents=True, exist_ok=True)
    # 服务器上没有 DPAPI，凭据会明文落盘。这里把加密后端指到 AES-GCM 密钥文件
    # （`data/secret.key`，0600，第一次用时自动生成）。子进程都是复制
    # `os.environ` 起的，所以在这里设一次，web_sync / web_render / web_key 全都有。
    try:
        from garmin_cn import secretstore as _SS

        os.environ.setdefault(_SS.KEY_ENV, str(KEY_PATH.parent / "secret.key"))
    except Exception:      # noqa: BLE001 - 加密后端装不上也不能让服务起不来
        pass
    with _A().db() as c:
        c.execute("""
            CREATE TABLE IF NOT EXISTS web_creds(
                user_id INTEGER NOT NULL,
                source TEXT NOT NULL,
                email TEXT NOT NULL,
                nonce TEXT NOT NULL,
                ct TEXT NOT NULL,
                updated INTEGER NOT NULL,
                PRIMARY KEY(user_id, source)
            )""")
        # 主键从 user_id 改成 (user_id, source)：原来一个用户只能存一个源，
        # 连接页却给佳明和高驰两个表单，后填的会**覆盖**先填的——用户以为
        # 两个都连上了，「我的」页却只剩一个。老库在这里原地迁移。
        _cinfo = list(c.execute("PRAGMA table_info(web_creds)"))
        if _cinfo and [r["name"] for r in _cinfo if r["pk"]] == ["user_id"]:
            c.execute("ALTER TABLE web_creds RENAME TO web_creds_v1")
            c.execute("""CREATE TABLE web_creds(
                user_id INTEGER NOT NULL,
                source TEXT NOT NULL,
                email TEXT NOT NULL,
                nonce TEXT NOT NULL,
                ct TEXT NOT NULL,
                updated INTEGER NOT NULL,
                PRIMARY KEY(user_id, source)
            )""")
            c.execute("INSERT OR REPLACE INTO web_creds"
                      "(user_id,source,email,nonce,ct,updated)"
                      " SELECT user_id,source,email,nonce,ct,updated"
                      " FROM web_creds_v1")
            c.execute("DROP TABLE web_creds_v1")
        c.execute("""
            CREATE TABLE IF NOT EXISTS web_jobs(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                status TEXT NOT NULL,
                message TEXT NOT NULL DEFAULT '',
                created INTEGER NOT NULL,
                started INTEGER NOT NULL DEFAULT 0,
                finished INTEGER NOT NULL DEFAULT 0
            )""")
        c.execute("CREATE INDEX IF NOT EXISTS web_jobs_uid ON web_jobs(user_id,status)")
        # 任务类型：sync（日常同步）/ backfill（历史补全）。老库没有这列，
        # 补一次就行；历史行按 'sync' 处理。
        cols = {r[1] for r in c.execute("PRAGMA table_info(web_jobs)")}
        if "kind" not in cols:
            c.execute("ALTER TABLE web_jobs ADD COLUMN kind TEXT NOT NULL "
                      "DEFAULT 'sync'")
        c.execute("UPDATE web_jobs SET status='pending', started=0 WHERE status='running'")
        # 中转任务：服务器登录不了佳明，得由一台可信设备（组长的手机）领任务、
        # 在手机流量上登录、再把 Cookie 交回来。见 app.py 的 RC_RELAY_USER。
        c.execute("""
            CREATE TABLE IF NOT EXISTS relay_jobs(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                status TEXT NOT NULL,
                message TEXT NOT NULL DEFAULT '',
                created INTEGER NOT NULL,
                started INTEGER NOT NULL DEFAULT 0,
                finished INTEGER NOT NULL DEFAULT 0
            )""")
        c.execute("CREATE INDEX IF NOT EXISTS relay_jobs_st ON relay_jobs(status)")
        # 网页推送（PWA + Web Push）：一个用户可能有多台设备（手机 + 桌面），
        # 所以按 endpoint 一条，不按 user_id 唯一。endpoint 就是设备身份：
        # 推送服务回 404/410 表示这条订阅已经废了，直接删。
        c.execute("""
            CREATE TABLE IF NOT EXISTS push_subs(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                endpoint TEXT NOT NULL UNIQUE,
                p256dh TEXT NOT NULL,
                auth TEXT NOT NULL,
                ua TEXT NOT NULL DEFAULT '',
                at INTEGER NOT NULL,
                ok_at INTEGER NOT NULL DEFAULT 0,
                fail INTEGER NOT NULL DEFAULT 0
            )""")
        c.execute("CREATE INDEX IF NOT EXISTS push_subs_uid ON push_subs(user_id)")
        # 谁领走的。交结果时校验「同一个 task 只能由领它的人推回来」——
        # 否则任何一台中转机只要猜个 job_id 就能把别人的任务标成完成/失败。
        rcols = {r["name"] for r in c.execute("PRAGMA table_info(relay_jobs)")}
        if "worker" not in rcols:
            c.execute("ALTER TABLE relay_jobs ADD COLUMN worker INTEGER"
                      " NOT NULL DEFAULT 0")
        # 最近打开网页的时间：预热只服务「最近 24 小时真的在用」的人，
        # 不活跃的账号不去刷新会话，省登录次数也省风控风险。
        c.execute("""CREATE TABLE IF NOT EXISTS web_seen(
            user_id INTEGER PRIMARY KEY, at INTEGER NOT NULL)""")
        # 设备（手机 App）最近一次推会话的时间：App 还活着就让它自己续，
        # 预热让路，避免两边互相顶掉会话。
        c.execute("""CREATE TABLE IF NOT EXISTS web_push(
            user_id INTEGER PRIMARY KEY, at INTEGER NOT NULL)""")
        # 进程崩在登录中途时，任务会永远卡在 running，放回 pending 重试
        c.execute("UPDATE relay_jobs SET status='pending', started=0 "
                  "WHERE status='running' AND started < ?",
                  (int(time.time()) - 600,))


def _key() -> bytes:
    """主密钥：首次启动生成 32 字节，0600。不打印、不进仓库。"""
    try:
        data = KEY_PATH.read_bytes()
        if len(data) == 32:
            return data
    except OSError:
        pass
    KEY_PATH.parent.mkdir(parents=True, exist_ok=True)
    data = os.urandom(32)
    fd = os.open(str(KEY_PATH), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)
    try:
        os.chmod(KEY_PATH, 0o600)
    except OSError:
        pass
    return data


def _enc(text: str) -> tuple[str, str]:
    """AES-GCM（服务器）。Windows 本机没有 cryptography 时退回 DPAPI，只为开发联调。"""
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ModuleNotFoundError:
        from garmin_cn import secretstore

        if not secretstore.available():
            raise RuntimeError("没有可用的加密后端（cryptography/DPAPI）")
        return "dpapi", secretstore.protect(text)
    nonce = os.urandom(12)
    ct = AESGCM(_key()).encrypt(nonce, text.encode("utf-8"), b"")
    return (base64.b64encode(nonce).decode("ascii"),
            base64.b64encode(ct).decode("ascii"))


def _dec(nonce_b64: str, ct_b64: str) -> str:
    if nonce_b64 == "dpapi":
        from garmin_cn import secretstore

        return secretstore.unprotect(ct_b64)
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    nonce = base64.b64decode(nonce_b64)
    ct = base64.b64decode(ct_b64)
    return AESGCM(_key()).decrypt(nonce, ct, b"").decode("utf-8")


def _home(uid: int) -> Path:
    p = USERS_DIR / str(int(uid))
    (p / "data").mkdir(parents=True, exist_ok=True)
    return p


# 一个用户可以同时存多个数据源（佳明 + 高驰），所以这里是「一组」不是「一条」。
# 表主键是 (user_id, source)，2026-11-23 之前只有 user_id，后填的会覆盖先填的。
_SOURCES = ("garmin", "coros")


def _creds_all(uid: int) -> dict[str, sqlite3.Row]:
    """这个用户已连接的数据源，按 source 索引。"""
    with _A().db() as c:
        rows = c.execute("SELECT * FROM web_creds WHERE user_id=?",
                         (int(uid),)).fetchall()
    return {str(r["source"]): r for r in rows}


def _creds(uid: int, source: str | None = None) -> sqlite3.Row | None:
    """取某个源的凭据。不传 source 时按佳明优先返回第一条。

    保留「不带 source」的用法是为了让同步链路只关心「有没有能用的账号」；
    页面要展示全部时用 `_creds_all`。
    """
    with _A().db() as c:
        if source:
            return c.execute("SELECT * FROM web_creds WHERE user_id=? AND source=?",
                             (int(uid), source)).fetchone()
        return c.execute(
            "SELECT * FROM web_creds WHERE user_id=? ORDER BY"
            " CASE source WHEN 'garmin' THEN 0 ELSE 1 END LIMIT 1",
            (int(uid),)).fetchone()


def _save_creds(uid: int, source: str, email: str, password: str) -> None:
    nonce, ct = _enc(password)
    with _A().db() as c:
        c.execute("""
            INSERT INTO web_creds(user_id,source,email,nonce,ct,updated)
            VALUES(?,?,?,?,?,?)
            ON CONFLICT(user_id,source) DO UPDATE SET
                email=excluded.email, nonce=excluded.nonce,
                ct=excluded.ct, updated=excluded.updated
        """, (int(uid), source, email, nonce, ct, int(time.time())))


def _del_creds(uid: int, source: str | None = None) -> None:
    """删除一个源（不传就全删）。全删时连登录态和排队任务一起清掉。"""
    with _A().db() as c:
        if source:
            c.execute("DELETE FROM web_creds WHERE user_id=? AND source=?",
                      (int(uid), source))
        else:
            c.execute("DELETE FROM web_creds WHERE user_id=?", (int(uid),))
            c.execute("DELETE FROM web_jobs WHERE user_id=?"
                      " AND status IN ('pending','running')", (int(uid),))
    if source:
        return
    try:
        (_home(uid) / "data" / "session.json").unlink()
    except OSError:
        pass


def _coros_email(uid: int) -> str:
    """高驰 token 里记着的账号（`data/coros_auth.json`）。

    高驰连上之后只留 token，`web_creds` 里不再有它的条目；页面要显示
    「已连接 xxx@xx」就得从这份 token 读——和 `CorosCloud.load()` 同一个来源，
    不另存一份。
    """
    p = _home(uid) / "data" / "coros_auth.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return str(d.get("email") or "") if isinstance(d, dict) else ""


def _has_key(uid: int) -> bool:
    """这个用户有没有配佳明官方 API 密钥（只读、长期、不用密码的那条通道）。

    网页版对 iPhone 用户来说没有 App，也就没有「浏览器登录回传登录态」那条路，
    密钥是唯一能自己搞定的接入口，所以这一判据在今日页、同步任务、我的页
    都要用同一份。
    """
    p = _home(uid) / "data" / "garmin_api.json"
    if not p.is_file():
        return False
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(d, dict) and bool(d.get("enc") or d.get("key"))


def _touch_seen(uid: int) -> None:
    """记一次「这个人刚打开过网页」。5 分钟内不重复写，避免每屏一次 UPDATE。"""
    try:
        now = int(time.time())
        with _A().db() as c:
            r = c.execute("SELECT at FROM web_seen WHERE user_id=?",
                          (int(uid),)).fetchone()
            if r and now - int(r["at"]) < 300:
                return
            c.execute("INSERT INTO web_seen(user_id,at) VALUES(?,?) "
                      "ON CONFLICT(user_id) DO UPDATE SET at=excluded.at",
                      (int(uid), now))
    except sqlite3.Error:
        pass


def note_device_push(uid: int) -> None:
    """记一笔「手机 App 刚推过会话」。预热看到这个就让路。"""
    try:
        with _A().db() as c:
            c.execute("INSERT INTO web_push(user_id,at) VALUES(?,?) "
                      "ON CONFLICT(user_id) DO UPDATE SET at=excluded.at",
                      (int(uid), int(time.time())))
    except sqlite3.Error:
        pass


def _me(handler):
    try:
        me = _M().me_of(handler.headers.get("Cookie"))
    except Exception:      # noqa: BLE001
        return None
    if me:
        _touch_seen(int(me["user_id"]))
        try:
            _LOCAL.lang = _lang_value(int(me["user_id"]))
        except Exception:      # noqa: BLE001 - 语言读不到就按中文
            _LOCAL.lang = "zh"
    else:
        try:
            _LOCAL.lang = _req_lang(handler)
        except Exception:      # noqa: BLE001
            _LOCAL.lang = "zh"
    return me


def _set_cookie(token: str) -> str:
    bits = [f"{COOKIE}={urllib.parse.quote(token)}", "Path=/",
            "HttpOnly", "SameSite=Lax", f"Max-Age={COOKIE_MAX}"]
    if _A().TLS_CERT:
        bits.append("Secure")
    return "; ".join(bits)


_GZIP_MIN = 1024          # 小于 1KB 压了反而更大（gzip 头 18 字节 + 表）
_GZIP_LEVEL = 6           # 1~9 之间：6 的压缩率已经到 9 的 95%，速度快一倍多
_GZIP_CACHE: dict[str, tuple[int, int, bytes]] = {}


def _accepts_gzip(handler) -> bool:
    return "gzip" in (handler.headers.get("Accept-Encoding") or "").lower()


def _gzip(raw: bytes) -> bytes:
    """gzip 压缩（zlib + wbits=31 就是带 gzip 头的 deflate）。"""
    co = zlib.compressobj(_GZIP_LEVEL, zlib.DEFLATED, 31)
    return co.compress(raw) + co.flush()


def _send_text(handler, raw: bytes, ctype: str, code: int = 200,
               cache: str = "no-store",
               headers: list[tuple[str, str]] | None = None) -> None:
    """文本响应的统一出口：能压就压，`Content-Length` 给压缩后的长度。

    为什么必须压：`/app` 126KB、回放页 79KB、`html2canvas.min.js` 200KB，
    以前全是**裸传**（网关这条路径没有压缩，gzip 只在 App 本机的
    `serve.py` 里）。手机上这相当于每开一个页面多跑 100KB 流量，首屏慢得
    很直观。实测这些页面都能压到原来的 1/4 左右。

    只在客户端明说支持时才压：解压是浏览器的活，但 `curl` / 测试客户端
    不发 `Accept-Encoding`，拿到压缩体会当成乱码——不主动降级就是 bug。
    """
    body = raw
    if len(raw) >= _GZIP_MIN and _accepts_gzip(handler):
        body = _gzip(raw)
        if len(body) >= len(raw):         # 压不动（已压过的二进制）就发原件
            body = raw
    handler.send_response(code)
    handler.send_header("Content-Type", ctype)
    handler.send_header("Content-Length", str(len(body)))
    if body is not raw:
        handler.send_header("Content-Encoding", "gzip")
        # 有 `Vary` 才能让中间的代理/缓存按编码分开存，否则可能把压缩体
        # 喂给不支持 gzip 的客户端。
        handler.send_header("Vary", "Accept-Encoding")
    handler.send_header("Cache-Control", cache)
    handler.send_header("Connection", "close")
    for k, v in (headers or []):
        handler.send_header(k, v)
    handler.end_headers()
    try:
        handler.wfile.write(body)
    except (BrokenPipeError, ConnectionResetError):
        pass
    handler.close_connection = True


def _send_html(handler, body: str | bytes, code: int = 200,
               headers: list[tuple[str, str]] | None = None) -> None:
    raw = body.encode("utf-8") if isinstance(body, str) else body
    _send_text(handler, raw, "text/html; charset=utf-8", code,
               headers=headers)


def _redirect(handler, location: str, code: int = 303,
              headers: list[tuple[str, str]] | None = None) -> None:
    handler.send_response(code)
    handler.send_header("Location", location)
    handler.send_header("Content-Length", "0")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Connection", "close")
    for k, v in (headers or []):
        handler.send_header(k, v)
    handler.end_headers()
    handler.close_connection = True


def _ip(handler) -> str:
    return (handler.headers.get("X-Forwarded-For", "").split(",")[0].strip()
            or handler.client_address[0])


# ---------------------------------------------------------------- 页面壳
_NAV = (
    ("/app", "今日"), ("/app/ai", "教练"),
    ("/w", "小组"), ("/app/history", "历史"), ("/app/me", "我的"),
)

_SHELL_CSS = """
.webnav{position:fixed;left:0;right:0;bottom:0;z-index:60;display:flex;
  background:rgba(8,13,21,.96);border-top:1px solid var(--line,rgba(255,255,255,.08));
  padding:6px 4px calc(6px + env(safe-area-inset-bottom));
  backdrop-filter:blur(12px)}
.webnav a{flex:1;min-height:44px;display:flex;align-items:center;justify-content:center;
  text-decoration:none;color:var(--ink-3,#7A8DA4);font-size:12px;font-weight:600;
  border-radius:12px}
.webnav a.on{color:var(--brand-ink,#9CC6FF);background:var(--brand-soft,rgba(59,130,246,.12))}
body{padding-bottom:calc(64px + env(safe-area-inset-bottom))!important}
.webbanner{margin:0 0 12px;padding:10px 12px;border-radius:12px;font-size:12px;
  background:var(--brand-soft,rgba(59,130,246,.12));color:var(--brand-ink,#9CC6FF);
  border:1px solid var(--line-brand,rgba(96,165,250,.22))}
.webbanner.warn{background:var(--warn-soft,rgba(245,165,36,.10));
  color:var(--warn,#F5A524);border-color:rgba(245,165,36,.28)}
.webbanner a{color:inherit;text-decoration:underline}
.webform{display:block}
.webform input[type=text],.webform input[type=password],.webform input[type=email],
.webform input[type=number],.webform select{width:100%;min-height:44px;margin:6px 0 12px;
  padding:0 12px;border-radius:12px;border:1px solid var(--line,rgba(255,255,255,.12));
  background:var(--surface-2,#111B29);color:var(--ink,#E9F0F8);font-size:14px}
.webform label{font-size:12px;color:var(--ink-3,#7A8DA4)}
.webform textarea{width:100%;min-height:96px;margin:6px 0 12px;padding:10px 12px;
  border-radius:12px;border:1px solid var(--line,rgba(255,255,255,.12));
  background:var(--surface-2,#111B29);color:var(--ink,#E9F0F8);font-size:12px;
  line-height:1.6;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;
  resize:vertical}
.webform .webrow{display:flex;gap:10px;flex-wrap:wrap;margin-top:12px}
.webform .webrow .btn{flex:1}
.webk{font-size:11px;color:var(--ink-3,#7A8DA4);line-height:1.7;margin-top:10px}
/* 登录第二步：只读展示「验证码发到哪个邮箱」+ 换个账号 */
.websent{display:flex;align-items:center;gap:8px;margin:0 0 12px;padding:10px 12px;
  border-radius:12px;background:var(--surface-2,#111B29);
  border:1px solid var(--line,rgba(255,255,255,.12));font-size:12px;
  color:var(--ink-2,#B9C7D8)}
.websent b{flex:1 1 auto;min-width:0;font-weight:600;color:var(--ink,#E9F0F8);
  overflow-wrap:anywhere}
.websent button{flex:0 0 auto;background:none;border:0;font:inherit;font-size:12px;
  color:var(--brand-ink,#9CC6FF);padding:6px 2px;cursor:pointer}
/* 行内文字动作：主按钮下面那些「重新发送 / 换个账号」之类 */
.weblink{font-size:12px;color:var(--ink-3,#7A8DA4);margin-top:12px}
.weblink a{color:var(--brand-ink,#9CC6FF);text-decoration:none}
.weblink button{background:none;border:0;font:inherit;font-size:12px;
  color:var(--brand-ink,#9CC6FF);padding:6px 2px 6px 2px;cursor:pointer}
/* 数据源行：标签 / 账号 / 删除。账号要能吃掉中间的空间，长邮箱不挤掉按钮。 */
.kvline .kvgrow{flex:1 1 auto;min-width:0;overflow-wrap:anywhere;text-align:right}
.kvdel{background:none;border:0;color:var(--warn,#F5A524);font-size:12px;
  padding:4px 0 4px 10px;cursor:pointer;white-space:nowrap}
.webfresh{font-size:12px;color:var(--ink-3,#7A8DA4);padding:0 2px 8px;
  display:flex;align-items:center;gap:6px}
/* 下拉同步：和手机端同一个手势、同一套文案（「↓ 下拉同步」/「松开同步」）。
   状态条固定在视口顶部、默认藏在上面 52px 之外。 */
.webpull{position:fixed;left:0;right:0;top:0;height:52px;z-index:70;
  display:flex;align-items:center;justify-content:center;
  background:#0B1220;color:#8CC2FF;font-size:13px;
  transform:translateY(-52px);transition:transform .18s ease;
  pointer-events:none}
.webpull.on{transition:none}
.webtoast{position:fixed;left:50%;z-index:80;pointer-events:none;
  bottom:calc(96px + env(safe-area-inset-bottom));
  transform:translate(-50%,10px);max-width:calc(100% - 32px);
  padding:10px 14px;border-radius:12px;background:rgba(16,26,40,.97);
  border:1px solid rgba(255,255,255,.12);color:#E9F0F8;
  font-size:12px;line-height:1.6;opacity:0;
  transition:opacity .18s ease,transform .18s ease}
.webtoast.on{opacity:1;transform:translate(-50%,0)}
.webfresh b{color:var(--ink,#E9F0F8);font-weight:600}
.webadv{margin-top:14px;border-top:1px solid var(--line,rgba(255,255,255,.08));
  padding-top:12px}
.webadv summary{font-size:13px;color:var(--ink-3,#7A8DA4);cursor:pointer;
  min-height:36px;display:flex;align-items:center;list-style:none}
.webadv summary::-webkit-details-marker{display:none}
.webadv summary::after{content:'›';margin-left:auto;font-size:16px;
  color:var(--ink-4,#5A6C80);transform:rotate(90deg);transition:transform .15s}
.webadv[open] summary::after{transform:rotate(-90deg)}
.webadv[open] summary{color:var(--ink,#E9F0F8);margin-bottom:6px}
  background:var(--surface-2,#111B29);border:1px solid var(--line,rgba(255,255,255,.08));
  overflow-wrap:anywhere}
  border-color:var(--line-brand,rgba(96,165,250,.22))}
.webadv .webform{margin-top:8px}
"""


# 底图内联上限，和 `webgroup._INLINE_MAX` 同一个数：base64 还要胀 1/3，
# 再大就得不偿失（一张 219 KB 的图内联成 292 KB，正好是压缩前的一倍）。
_INLINE_MAX = 220_000
_BM_CACHE: dict = {}


def _basemap_src(uid: int | None, name: str) -> str:
    """底图 → `data:` URI；找不到或太大就返回空串（调用方退回 URL）。

    **为什么必须内联**：2026-11-28 第五次栽在同一个坑上。夸克 / QQ / UC 这类
    浏览器的「省流 · 云加速」把页面里的子资源交给自己的代理：`/app/basemap/*.png`
    要么请求压根不到源站，要么 200 了也画成破图——服务端日志干干净净，页面上
    底图整块空白。组页 11-27 已经改成内联（`webgroup._png_src`），活动图和
    回放页还留着 URL，于是「活动图底图没了、回放卡在第一帧」（回放更惨：
    底图是 boot 的硬条件，拿不到就不开播）。
    页面里不再有第二个请求，是唯一在所有内核上都成立的做法。
    """
    cands = []
    if uid is not None:
        # 不用 `_home()`：它有 mkdir 的副作用，只看图不该顺手建目录。
        cands.append(USERS_DIR / str(int(uid)) / "data" / "basemaps" / name)
    cands.append(APP_DIR / "data" / "basemaps" / name)
    for p in cands:
        try:
            st = p.stat()
        except OSError:
            continue
        if not p.is_file():
            continue
        if st.st_size > _INLINE_MAX:
            return ""
        key = (str(p), int(st.st_mtime), int(st.st_size))
        hit = _BM_CACHE.get(key)
        if hit:
            return hit
        try:
            val = ("data:image/png;base64,"
                   + base64.b64encode(p.read_bytes()).decode("ascii"))
        except OSError:
            return ""
        if len(_BM_CACHE) > 24:
            _BM_CACHE.clear()
        _BM_CACHE[key] = val
        return val
    return ""


# `/basemap/x.png?v=1795819327`：版本号（query）也要一起吃掉，否则内联之后
# 那串 `?v=` 会留在 data URI 后面，变成一张解不出来的图。
_BM_ATTR_RE = re.compile(
    r"""(src|href)=(["'])/basemap/([A-Za-z0-9._-]+\.png)(?:\?[^"']*)?\2""")
_BM_CSS_RE = re.compile(
    r"""url\((["']?)/basemap/([A-Za-z0-9._-]+\.png)(?:\?[^)'"]*)?\1\)""")


def _inline_basemaps(html: str, uid: int | None) -> str:
    """把页面里的 `/basemap/*.png` 全部换成 data URI（换不了的原样留着）。

    `uid` 可以是 None：`_webify` 那条公共路径不知道是谁的页面，但服务端自己
    生成的底图（`APP_DIR/data/basemaps`）还是能认出来，能内联的就内联。
    页面里没有 `/basemap/` 时直接返回——这是每个页面都会走一遍的热路径。
    """
    if "/basemap/" not in html:
        return html

    def attr(m):
        src = _basemap_src(uid, m.group(3))
        return m.group(0) if not src else "%s=%s%s%s" % (
            m.group(1), m.group(2), src, m.group(2))

    def css(m):
        src = _basemap_src(uid, m.group(2))
        if not src:
            return m.group(0)
        q = m.group(1) or ""
        return "url(%s%s%s)" % (q, src, q)

    html = _BM_ATTR_RE.sub(attr, html)
    return _BM_CSS_RE.sub(css, html)


def _asset_urls(html: str, uid: int | None = None) -> str:
    """把 App 本机服务的静态资源路径改到网页版的位置。

    `/basemap/` → `/app/basemap/`、`/content/` → `/v1/content/`；
    底图**优先内联成 data URI**（找不到文件才退回 URL，原因见 `_basemap_src`）。

    **必须同时改 `src` 和 `href`**：actcard 的底图是
    `<image href="/basemap/xxx.png">`（SVG 里没有 `src`），只改 `src` 的话
    那张图 404，页面上表现成「轨迹卡一片黑、只剩一条发光折线」——看起来
    像轨迹画错了，实际上是底图根本没加载。2026-11-27 就是这么踩的。
    """
    html = _inline_basemaps(html, uid)
    html = re.sub(r'(src|href)="/(basemap|content)/',
                  lambda m: '%s="/%s/%s/' % (
                      m.group(1), "app" if m.group(2) == "basemap" else "v1",
                      m.group(2)), html)
    html = re.sub(r"(src|href)='/(basemap|content)/",
                  lambda m: "%s='/%s/%s/" % (
                      m.group(1), "app" if m.group(2) == "basemap" else "v1",
                      m.group(2)), html)
    # 第三处：`style="background-image:url(/basemap/x.png)"`。
    # 2026-11-27 起组页的底图不再是 SVG `<image>`（有些内核根本不加载它），
    # 改成 CSS 背景图，路径写在 style 里——不认这个形状就整页没底图。
    html = re.sub(r"""url\((['"]?)/(basemap|content)/""",
                  lambda m: "url(%s/%s/%s/" % (
                      m.group(1), "app" if m.group(2) == "basemap" else "v1",
                      m.group(2)), html)
    return html


def _webify(html: str) -> str:
    """把 App 里的「本机」文案换成网页版的真实口径。

    直接复用 `garmin_cn` 的页面会带出「下拉同步」「数据只保存在本机」这类
    只对 Android 成立的话；网页版是服务器同步，照抄会自相矛盾。
    """
    repl = (
        # 网页版是自动同步，不需要用户点。原来替换成「去「我的」同步」，
        # 等于在页头教一个多余动作；直接抹掉，只留「数据截至 11/22」。
        (" · 下拉同步", ""),
        (" · 去「我的」同步", ""),
        ("下拉同步", "同步"),
        ("数据在本机计算，离线也能查看，轨迹不会上传。",
         "数据由服务器代为同步，只对你本人可见。"),
        ("数据只保存在本机，不上传任何第三方。",
         "数据保存在你使用的服务器上，只对你本人可见。"),
        ("把设备里的记录整理成每天看得懂的一张图。",
         "把设备里的记录整理成每天看得懂的一张图。"),
    )
    for a, b in repl:
        html = html.replace(a, b)
    # 静态资源路径先改：`/basemap/` 与 `/content/` 在网页版换了前缀，
    # 而 SVG 里的底图是 href 不是 src，漏了就是一块黑。
    html = _asset_urls(html)
    # App 的链接指向 /history、/view、/plan、/event；网页版要收进 /app 下。
    links = (
        # 链接**和表单**都要改：历史页的筛选表单是 method=get action="/history"，
        # 只改 href 的话，网页版一按「筛选」就落到落地页（看着像跳回了首页）。
        ('action="/history"', 'action="/app/history"'),
        ('href="/history?', 'href="/app/history?'),
        ('href="/history"', 'href="/app/history"'),
        ('action="/compare"', 'action="/app/compare"'),
        ('action="/__compare/', 'action="/app/compare/'),
        ('href="/compare?', 'href="/app/compare?'),
        ('href="/compare"', 'href="/app/compare"'),
        ('href="/view?', 'href="/app/view?'),
        ('action="/view"', 'action="/app/view"'),
        ('href="/plan?', 'href="/app/plan?'),
        ('href="/plan"', 'href="/app/plan"'),
        # 赛事写动作：网页版能做的这几个改成 /app/event/<kind>；
        # 附件上传 / GPX / 规程截图 OCR 走不了表单，页面在网页模式下不渲染。
        ('action="/__event/new"', 'action="/app/event/new"'),
        ('action="/__event/import"', 'action="/app/event/import"'),
        ('action="/__event/prev"', 'action="/app/event/prev"'),
        ('action="/__event/target"', 'action="/app/event/target"'),
        ('action="/__event/fuel"', 'action="/app/event/fuel"'),
        ('action="/__event/course"', 'action="/app/event/course"'),
        ('action="/__event/race"', 'action="/app/event/race"'),
        ('action="/__event/trip"', 'action="/app/event/trip"'),
        ('action="/__event/gear"', 'action="/app/event/gear"'),
        ('action="/__event/remind"', 'action="/app/event/remind"'),
        ('action="/__event/delete"', 'action="/app/event/delete"'),
        ('action="/__event/doc"', 'action="/app/event/doc"'),
        # 附件的改名/删除：`eventact` 里的 `file_op`，和 App 同一个函数
        ('action="/__event/file_op"', 'action="/app/event/file_op"'),
        ('href="/event?', 'href="/app/event?'),
        ('href="/event"', 'href="/app/event"'),
        ('href="/me"', 'href="/app/me"'),
        ('href="/year"', 'href="/app/year"'),
        ('href="/year?', 'href="/app/year?'),
        ('href="/year/poster.png?', 'href="/app/year/poster?'),
        ('href="/privacy"', 'href="/app/privacy"'),
        ('action="/__sports"', 'action="/app/sports"'),
        # 补录小睡：App 走 `/__nap/add`（本机回环），网页版收进 `/app/nap/add`
        ('action="/__nap/add"', 'action="/app/nap/add"'),
        ('href="/nap"', 'href="/app/nap"'),
        # 计划页的全部写操作：App 走 `/__plan/*`（本机 + 页面令牌），网页版收进
        # `/app/plan/*`（会话鉴权），由 `_plan_op_post` → `web_plan.py` 子进程执行。
        # 表单的 action 必须逐条改：漏一条就是「点了没反应 / 掉到落地页」。
        # 先长后短、先具体后笼统，避免 `/plan/edit` 被 `/plan` 吃掉。
        ('action="/__plan/mark"', 'action="/app/plan/mark"'),
        ('action="/__plan/push"', 'action="/app/plan/push"'),
        ('action="/__plan/save"', 'action="/app/plan/save"'),
        ('action="/__plan/generate"', 'action="/app/plan/generate"'),
        ('action="/__plan/confirm"', 'action="/app/plan/confirm"'),
        ('formaction="/__plan/discard"', 'formaction="/app/plan/discard"'),
        ('action="/__plan/clear"', 'action="/app/plan/clear"'),
        ('action="/__plan/rules"', 'action="/app/plan/rules"'),
        ('href="/plan/edit"', 'href="/app/plan/edit"'),
        ('href="/plan/draft"', 'href="/app/plan/draft"'),
        # 导训练到高驰：`/app/training` 现在是真的页面了（P0-3）。
        # 之前这里收回 /app/plan，是因为网页端没这一页。
        ('href="/training"', 'href="/app/training"'),
        ('href="/sports"', 'href="/app/me"'),
        ('href="/files"', 'href="/app/me"'),
        # 教练页链接：以前把 `/ai` 写成 `/app/me`，且只匹配完整 `href="/ai"`，
        # 带锚点的 `href="/ai#ability"` / `/ai#today` 漏改 → 网页版点「查看评估」直接
        # 跳到 `/ai`，API 层回 JSON「没有这个接口」（2026-12-19 用户截屏）。
        ('href="/ai#', 'href="/app/ai#'),
        ('href="/ai"', 'href="/app/ai"'),
        ("location.href='/ai", "location.href='/app/ai"),
        ("location.href = '/ai", "location.href = '/app/ai"),
        # 今日页「HRV 今天还没同步到 · 去「佳明」体检」指的是 App 的 /garmin-api，
        # 网页版这一页在 /app 下。不改写就会落到落地页。
        ('href="/garmin-api"', 'href="/app/garmin-api"'),
        # 按需下发的素材（结局插画、衬线字体）。App 里走 `/content/<name>`，
        # 云端只在 `/v1/content/<name>` 上发（见 server/app.py 的 _send_content）。
        # 不改写就是「手机有图、网页一片空白」——不是 404，是页面干脆不画。
        ('src="/content/', 'src="/v1/content/'),
        ('url("/content/', 'url("/v1/content/'),
        ('url(/content/', 'url(/v1/content/'),
        ('url("/fonts/', 'url("/v1/content/'),
        # 教练页（`aiui`）的「备赛」「力量」是两个独立文档，Tab 里直接
        # location.href 跳过去。网页版的地址在 /app 下，不改写就是 404。
        ("location.href = '/event'", "location.href = '/app/event'"),
        ("location.href = '/posture'", "location.href = '/app/posture'"),
        # 教练页段控收成 3 段后，力量入口挪进计划页（href 链接，不是 location.href）
        ('href="/posture"', 'href="/app/posture"'),
        ("fetch('/__posture/assess", "fetch('/app/posture/assess"),
        ("fetch('/__posture/clear'", "fetch('/app/posture/clear'"),
        # 教练页「拍照 / 描述」：网页版没有原生桥，改上传到 /app/meal/est
        ("fetch('/__meal/est", "fetch('/app/meal/est"),
        ("location.href = '/posture#mv-'", "location.href = '/app/posture#mv-'"),
        # 远征页复用 App 那一份（`runsui.run_page`），它的写动作全是
        # `/__run/*`（App 的本机令牌通道）。网页这边换成 /app/run/*，
        # 由 Cookie 鉴权后直接调 `expedition.api_*`——不改写就会 404，
        # 表现成「按钮点下去毫无反应」。
        ('action="/__run/', 'action="/app/run/'),
        ("post('/__run/", "post('/app/run/"),
        # 新手引导：首启遮罩的「去连接数据源」写的是 App 的 `/connect`，
        # 页内提示的「怎么算的 ›」写的是 App 的 `/help`。这两条在网页版都在
        # `/app` 下——不改写就是点了掉回首页（看着像坏了）。
        ('href="/connect"', 'href="/app/connect"'),
        ('href="/help"', 'href="/app/help"'),
        # 皮肤页：皮肤选择页上的那张表单打的是 App 的 `/__theme`（只认回环），
        # 网页版换成 `/app/theme`，页面本身同一份 `ui.theme_page`。
        ('action="/__theme"', 'action="/app/theme"'),
        # 我的跑者：App 打 /__runner（本机），网页版换 /app/runner
        ('action="/__runner"', 'action="/app/runner"'),
        ('href="/runner"', 'href="/app/runner"'),
        # 焦点首页的换一个/固定/恢复自动 + 首屏动作计时（2026-12-24 起默认首页）：
        # App 打 /__focus/*，网页版换 /app/focus/*，落盘由 native 子进程写用户目录。
        ('action="/__focus/', 'action="/app/focus/'),
        ('"/__focus/event"', '"/app/focus/event"'),
        # 画像与记忆页：App 打 /profile 与 /__profile/save，网页版在 /app 下
        ('action="/__profile/save"', 'action="/app/profile/save"'),
        ('href="/profile"', 'href="/app/profile"'),
        # 周复盘：页面与反馈后的回跳地址都在 /app 下
        ('href="/weekreview"', 'href="/app/weekreview"'),
        ('value="/weekreview"', 'value="/app/weekreview"'),
        ('href="/theme"', 'href="/app/theme"'),
        ('href="/"', 'href="/app"'),
    )
    for a, b in links:
        html = html.replace(a, b)
    return _group_links(html)


# 网页版有哪种组内页面，白名单之外的一律回组页。`/groups/12/settings` 是
# 组长工具，只在 App 里有；直接改写路径会点出一个 404，不如回组页。
_WEB_GROUP_SUB = ("", "/board", "/shirts", "/bingo", "/map", "/feed")


def _group_links(html: str) -> str:
    """`/groups/{id}` → `/w/g/{id}`。

    不能只做 `href="/groups` → `href="/w` 的字符串替换：那样
    `/groups/12/map` 会变成 `/w/12/map`，和真实路由差一个 `g`，
    点进去是 404。这里按三段分别映射。
    """
    def sub(m) -> str:
        gid, tail = m.group(1), m.group(2) or ""
        if tail in _WEB_GROUP_SUB or tail.startswith("/challenge/"):
            return f'href="/w/g/{gid}{tail}'
        return f'href="/w/g/{gid}'

    html = re.sub(r'href="/groups/(\d+)((?:/[a-z0-9]+)*)', sub, html)
    # 远征在 App 里是 /run?gid=N，网页上并进组页的探索格
    html = re.sub(r'href="/run\?gid=(\d+)"', r'href="/w/g/\1/exp"', html)
    return html.replace('href="/groups"', 'href="/w"').replace(
        'href="/groups?', 'href="/w?')


_PULL_JS = """<script>(function(){
  if (window.__rcPull) return; window.__rcPull = 1;
  var H = 52, TRIG = 36, MAX = 66;
  var bar = document.createElement('div');
  bar.className = 'webpull'; bar.textContent = '↓ 下拉同步';
  document.body.appendChild(bar);
  var tip = document.createElement('div');
  tip.className = 'webtoast'; document.body.appendChild(tip);
  var tipT = 0;
  function say(t, ms){
    tip.textContent = t; tip.classList.add('on');
    clearTimeout(tipT);
    tipT = setTimeout(function(){ tip.classList.remove('on'); }, ms || 3200);
  }
  function atTop(){
    return (window.pageYOffset || document.documentElement.scrollTop || 0) <= 0;
  }
  function place(y){ bar.style.transform = 'translateY(' + (y - H) + 'px)'; }
  function hide(){ bar.classList.remove('on'); place(0); }
  var startY = 0, pulling = false, busy = false, off = 0;
  function begin(y){ if (busy) return; startY = y; off = 0; pulling = true;
    bar.classList.add('on'); }
  function move(y, ev){
    if (!pulling) return;
    var dy = y - startY;
    if (dy <= 0){ off = 0; place(0); return; }
    if (!atTop()){ pulling = false; hide(); return; }
    if (ev && ev.cancelable) ev.preventDefault();
    off = Math.min(dy * 0.5, MAX);
    place(off);
    bar.textContent = off >= TRIG ? '松开同步' : '↓ 下拉同步';
  }
  function end(){
    if (!pulling) return;
    pulling = false;
    if (off >= TRIG) sync(); else hide();
  }
  document.addEventListener('touchstart', function(e){
    if (busy || e.touches.length !== 1 || !atTop()) return;
    begin(e.touches[0].clientY);
  }, {passive: true});
  document.addEventListener('touchmove', function(e){
    if (pulling) move(e.touches[0].clientY, e);
  }, {passive: false});
  document.addEventListener('touchend', end, {passive: true});
  document.addEventListener('touchcancel', function(){ pulling = false; hide(); },
    {passive: true});
  // 电脑上也能拉：只在页面顶部、且没在选文字时接管（否则没法复制正文）
  var mouse = false;
  document.addEventListener('mousedown', function(e){
    if (busy || e.button !== 0 || !atTop()) return;
    if (String(window.getSelection ? window.getSelection() : '')) return;
    mouse = true; begin(e.clientY);
  });
  document.addEventListener('mousemove', function(e){ if (mouse) move(e.clientY, null); });
  document.addEventListener('mouseup', function(){ if (mouse){ mouse = false; end(); } });

  function jfetch(u, o){
    return fetch(u, o).then(function(r){
      var ct = (r.headers && r.headers.get('content-type')) || '';
      if (ct.indexOf('json') < 0){
        var e = new Error('login'); e.login = true; throw e;
      }
      return r.json();
    });
  }
  function expired(){
    say('登录已过期，正在去登录页…', 3000);
    setBusy('');
    setTimeout(function(){ location.href = '/app/login'; }, 1200);
  }
  function setBusy(t){
    busy = !!t;
    bar.classList.remove('on');
    if (t){ bar.textContent = t; place(H); } else { place(0); }
  }
  function sync(){
    setBusy('同步中…');
    jfetch('/app/sync', {method: 'POST', cache: 'no-store',
                         headers: {'X-Requested-With': 'fetch'}})
      .then(function(){ poll(0); })
      .catch(function(e){ if (e && e.login) return expired();
                          fail('网络不通，稍后再试'); });
  }
  function poll(n){
    jfetch('/app/sync/status', {cache: 'no-store'})
      .then(function(j){
        if (!j.ok) return expired();
        var st = j.status;
        if (st === 'error') return fail(j.error || '同步没成功');
        if (st === 'done') return ok(j.msg || '已更新');
        if (st === 'idle') return fail('还没开始同步，再拉一次');
        if (st === 'wait') bar.textContent = '等中转机…';
        if (n > 80){ setBusy(''); say('同步还在跑，过会儿再看'); return; }
        setTimeout(function(){ poll(n + 1); }, 1500);
      })
      .catch(function(e){
        if (e && e.login) return expired();
        if (n > 20){ fail('网络不通，稍后再试'); return; }
        setTimeout(function(){ poll(n + 1); }, 2000);
      });
  }
  function ok(msg){
    try {
      sessionStorage.setItem('rcSyncDone', msg);
      sessionStorage.setItem('rcScroll', String(window.pageYOffset || 0));
    } catch (e) {}
    busy = false;
    bar.classList.remove('on');
    bar.textContent = '已更新';
    place(H);
    location.reload();
  }
  function fail(msg){ setBusy(''); say(msg, 4200); }

  // 打开页面时若正在同步（进页面会自动排一次），跟着它走，好了自动刷新。
  // 以前是每 25 秒整页刷新、最多四次：慢、丢滚动位置，还刷掉刚展开的折叠。
  jfetch('/app/sync/status', {cache: 'no-store'})
    .then(function(j){
      var st = j && j.ok ? j.status : '';
      if (st === 'pending' || st === 'running' || st === 'wait'){
        setBusy('同步中…');
        if (st === 'wait') bar.textContent = '等中转机…';
        poll(0);
      }
    })
    .catch(function(){});

  // 同步完成后 reload 回来的那一趟：说一句结果，并回到原来的位置
  try {
    var done = sessionStorage.getItem('rcSyncDone');
    if (done){
      sessionStorage.removeItem('rcSyncDone');
      say('同步完成 · ' + done, 4200);
      var y = parseInt(sessionStorage.getItem('rcScroll') || '0', 10);
      sessionStorage.removeItem('rcScroll');
      if (y > 0) setTimeout(function(){ window.scrollTo(0, y); }, 30);
    }
  } catch (e) {}
})();</script>"""


def _shell(html: str, active: str, banner: str = "", fresh: str = "",
           nav: bool = True) -> str:
    html = _webify(html)
    if fresh:
        # 一行灰字挂在正文最上面：「旧」这件事要明确可见，别让人以为页面坏了
        line = f'<div class="webfresh">{fresh}</div>'
        banner = line + banner
    if banner and "<main>" in html:
        html = html.replace("<main>", "<main>" + banner, 1)
    elif banner:
        html = html.replace("</body>", banner + "</body>", 1)
    head = ('<meta name="apple-mobile-web-app-capable" content="yes">'
            '<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">'
            '<link rel="manifest" href="/app/manifest.webmanifest">'
            f"<style>{_SHELL_CSS}</style>")
    if "</head>" in html:
        html = html.replace("</head>", head + "</head>", 1)
    else:
        html = head + html
    # `nav=False` 给登录页用：未登录时点底部任何一个 tab 都会被弹回登录页，
    # 那排按钮只会让人以为坏了。
    nav = "" if not nav else '<nav class="webnav">' + "".join(
        '<a href="%s"%s>%s</a>' % (href, ' class="on"' if href == active else "", label)
        for href, label in _NAV) + "</nav>"
    sw = ("<script>if('serviceWorker' in navigator){"
          "navigator.serviceWorker.register('/app/sw.js').catch(function(){});}"
          "document.addEventListener('click',function(e){var n=e.target;"
          "while(n&&n!==document){if(n.getAttribute){"
          "var aid=n.getAttribute('data-aid');"
          "if(aid){location.href='/app/act?aid='+encodeURIComponent(aid)"
          "+'&from='+(location.pathname.indexOf('/app/history')===0?'history':'today');"
          "return;}"
          # 计划页的「刷新计划 / 生成」是 App 里的原生按钮（data-act），网页版
          # 没有桥，点了完全没反应。这里换成一个隐藏表单 POST 上去，服务端
          # 走完 303 回来，横幅自己会说「训练计划已更新」。
          "if(n.getAttribute('data-act')==='planRefresh'){"
          "if(n.getAttribute('data-busy'))return;n.setAttribute('data-busy','1');"
          "n.textContent='更新中…';var fm=document.createElement('form');"
          "fm.method='post';fm.action='/app/plan/refresh';"
          "document.body.appendChild(fm);fm.submit();return;}}"
          "n=n.parentNode;}},false);</script>")
    # 下拉同步：登录后才装（登录页没有可同步的东西，手势也没意义）
    html = html.replace("</body>", nav + (_PULL_JS if nav else "") + sw + "</body>", 1)
    # 网页自己的外框（底部 tab、横幅、登录页）也走同一份词条。页面正文
    # 通常已经在渲染子进程里翻过一遍，这里再翻一次不会改英文。
    try:
        from garmin_cn import i18n as I18N

        with I18N.use_lang(getattr(_LOCAL, "lang", "zh")):
            if "__rcI18n" not in html:
                html = html.replace("</body>", I18N.client_js() + "</body>", 1)
            return I18N.localize_html(html)
    except Exception:      # noqa: BLE001 - 翻译层坏了也不能让页面打不开
        return html


def _U():
    try:
        from garmin_cn import ui as U
    except ModuleNotFoundError:
        # 直接从 server/ 起进程（测试、单文件调试）时仓库根不在 sys.path 上。
        # 正式部署由 systemd 的 PYTHONPATH 兜着，这里是给人手动跑用的。
        import sys

        sys.path.insert(0, str(APP_DIR.parent))
        from garmin_cn import ui as U

    return U


def _json(handler, obj, code: int = 200) -> None:
    """小 JSON 出口：只给页面里的 fetch 用（AI 对话不整页刷新）。"""
    raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    handler.send_response(int(code))
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(raw)))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Connection", "close")
    handler.end_headers()
    try:
        handler.wfile.write(raw)
    except (BrokenPipeError, ConnectionResetError):
        pass


def _error_page(msg: str, code: int = 200) -> str:
    U = _U()
    body = ('<div class="card"><div class="empty">' + H.escape(msg) + "</div>"
            '<div class="pager"><a class="btn" href="/app">返回今日</a></div></div>')
    return _shell(U.page("APP · 出错", "页面打不开", "", body, ""), "")


# ---------------------------------------------------------------- 登录
# 一套登录页，/app、/w、/manage 共用。以前三处各写一份，文案互相打脸
# （/w 那份还说「今日训练、历史分析这些存在手机本地，网页上没有」），
# 而且两处把 "web" 当成 IP 传给发码接口——所有网页用户共用一个
# 30 次/天的 IP 配额，第 31 个人起全站都登不上。
PEND = "rc_pend"          # 等验证码期间记着账号：刷新还在第二步，邮箱也不进 URL
PEND_MAX = 900


def _pend_account(handler) -> str:
    for part in (handler.headers.get("Cookie") or "").split(";"):
        k, _, v = part.strip().partition("=")
        if k == PEND:
            return urllib.parse.unquote(v).strip()
    return ""


def _pend_cookie(account: str) -> str:
    bits = [f"{PEND}={urllib.parse.quote(account)}", "Path=/", "HttpOnly",
            "SameSite=Lax", f"Max-Age={PEND_MAX}"]
    if _A().TLS_CERT:
        bits.append("Secure")
    return "; ".join(bits)


def _clear_pend() -> str:
    return f"{PEND}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"


def _req_lang(handler) -> str:
    """未登录时的语言：语言开关 Cookie > Accept-Language > 中文。

    登录后以账号里的 config.json 为准，这个 Cookie 只负责让英文用户
    先看懂登录页。
    """
    for part in (handler.headers.get("Cookie") or "").split(";"):
        k, _, v = part.strip().partition("=")
        if k == "rc_lang":
            v = urllib.parse.unquote(v).strip().lower()
            if v in ("zh", "en"):
                return v
    al = (handler.headers.get("Accept-Language") or "").lower()
    return "en" if al.startswith("en") else "zh"


def _lang_preview(handler, qs: dict) -> None:
    one = lambda k: (qs.get(k) or [""])[0]      # noqa: E731
    lang = "en" if one("lang").lower() == "en" else "zh"
    nxt = _safe_next(one("next")) or "/app/login"
    bits = [f"rc_lang={lang}", "Path=/", "SameSite=Lax", f"Max-Age={30 * 86400}"]
    _redirect(handler, nxt, headers=[("Set-Cookie", "; ".join(bits))])


def _safe_next(raw: str) -> str:
    """登录后回到哪。只接受站内相对路径，别变成开放跳转。

    有它是因为「会话过期 → 去登录 → 登录完回首页」以前是死路：在计划页
    被踢出去，登回来还得自己再点一遍。
    """
    n = str(raw or "").strip()
    if not n.startswith("/") or n.startswith("//") or "\\" in n or "\n" in n:
        return ""
    if n.startswith("/app/login") or n.startswith("/manage/login"):
        return ""
    return n


def _login_url(msg: str = "", nxt: str = "", **extra) -> str:
    q = {k: v for k, v in extra.items() if v}
    if msg:
        q["msg"] = msg
    if nxt:
        q["next"] = nxt
    return "/app/login" + ("?" + urllib.parse.urlencode(q) if q else "")


def _login_page(handler, qs: dict) -> None:
    """两步：先填邮箱拿码，再填码（+ 昵称）。和 App 的账号页同一套顺序。

    以前是一步式、两个按钮并排，「发送验证码」和「登录」看起来一样重，
    点错就得到一句「填验证码」，很像页面坏了。
    """
    U = _U()
    one = lambda k: (qs.get(k) or [""])[0]        # noqa: E731
    msg = one("msg")
    nxt = _safe_next(one("next"))
    dev = one("dev")
    # 账号来源：等码的 Cookie → 上一轮表单带回来的 → 空
    account = _pend_account(handler) or one("account").strip()

    note = f'<div class="webbanner">{H.escape(msg)}</div>' if msg else ""
    if dev:
        note += f'<div class="webbanner warn">开发模式验证码：{H.escape(dev)}</div>'

    if account:
        # 第二步：账号只读展示 + 「换个账号」，验证码自动聚焦，
        # 这样粘贴/自动填充的六位码可以直接进
        body = (
            note
            + '<div class="card"><form class="webform" method="post" action="/app/login">'
            f'<input type="hidden" name="account" value="{H.escape(account)}">'
            f'<input type="hidden" name="next" value="{H.escape(nxt)}">'
            '<div class="websent"><b>' + H.escape(account) + '</b>'
            '<button type="submit" name="action" value="change" formnovalidate>'
            '换个账号</button></div>'
            '<label>验证码</label>'
            '<input type="text" name="code" inputmode="numeric" maxlength="6" '
            'autocomplete="one-time-code" placeholder="6 位数字" required autofocus>'
            '<label>昵称（首次登录用）</label>'
            '<input type="text" name="nickname" maxlength="16" '
            'placeholder="榜上显示的名字，可留空" autocomplete="nickname">'
            '<div class="webrow">'
            '<button class="btn primary" type="submit" name="action" value="login">登录</button>'
            '</div>'
            # 「重新发送」做成行内文字链：两个一样宽的大按钮并排，用户分不清
            # 哪个是主操作，而重发是低频动作。
            '<div class="weblink">没收到？'
            '<button type="submit" name="action" value="resend" formnovalidate>'
            '重新发送验证码</button></div>'
            '</form>'
            '<div class="webk">验证码 5 分钟内有效，一分钟只能发一次。'
            '首次登录会自动注册；昵称只在新账号时写入，榜上显示它。</div></div>'
        )
    else:
        body = (
            note
            + '<div class="card"><form class="webform" method="post" action="/app/login">'
            f'<input type="hidden" name="next" value="{H.escape(nxt)}">'
            '<label>邮箱</label>'
            '<input type="email" name="account" value="" autocomplete="username" '
            'placeholder="you@example.com" required autofocus>'
            '<div class="webrow">'
            '<button class="btn primary" type="submit" name="action" value="send">'
            '发送验证码</button>'
            '</div></form>'
            '<div class="webk">和 App 里登录的是同一个账号，不用另外注册。'
            '登录后可以在「我的」里连接数据源，服务器替你在后台同步。</div>'
            # 备案要求隐私政策可从站点直达，登录页是最自然的入口
            '<div class="weblink"><a href="/app/privacy">隐私说明</a></div></div>'
        )

    _cur = getattr(_LOCAL, "lang", "zh")
    _other = "zh" if _cur == "en" else "en"
    _label = "中文" if _other == "zh" else "English"
    body += ('<div class="weblink"><a href="/app/lang/preview?lang=' + _other +
             '&next=' + urllib.parse.quote(nxt or "/app/login") + '">' +
             _label + '</a></div>')
    html = U.page("ACCOUNT", "登录", "用邮箱收一条验证码，和 App 是同一个账号。",
                  body, U.chip("网页版") + U.chip("数据在服务器"), foot="")
    # 登录页不要底部 tab：未登录点「小组」只会被弹回来，看着像按钮坏了
    _send_html(handler, _shell(html, "", nav=False))


def _login_post(handler, form: dict) -> None:
    A = _A()

    def f(k: str, d: str = "") -> str:
        v = form.get(k)
        return str(v[0]).strip() if isinstance(v, list) and v else d

    action = f("action", "login")
    account = f("account") or _pend_account(handler)
    code = f("code")
    nick = f("nickname")[:16]
    nxt = _safe_next(f("next"))

    if action == "change":
        # 换账号：清掉等码状态，回第一步（也顺手把 hidden 里的账号抹掉）
        return _redirect(handler, _login_url(nxt=nxt),
                         headers=[("Set-Cookie", _clear_pend())])

    if action in ("send", "resend"):
        if not account:
            return _redirect(handler, _login_url("先填邮箱", nxt))
        try:
            # 真实客户端 IP：以前两处传字面量 "web"，全站共用一个 30 次/天的
            # IP 配额，到点后所有人都收到「该网络今天验证码次数用完了」。
            r = A.api_sms_send({"account": account}, _ip(handler))
        except A.Gate as e:
            return _redirect(handler, _login_url(e.message, nxt))
        except Exception as e:      # noqa: BLE001
            return _redirect(handler, _login_url(f"发送失败：{type(e).__name__}", nxt))
        # 码发出去了才记账号：邮箱写错时不该把人困在第二步
        q = _login_url("验证码已发送，5 分钟内有效", nxt,
                       **({"dev": r.get("dev_code")} if r.get("dev_code") else {}))
        return _redirect(handler, q, headers=[("Set-Cookie", _pend_cookie(account))])

    # 登录
    if not account:
        return _redirect(handler, _login_url("先填邮箱", nxt))
    if not code:
        return _redirect(handler, _login_url("填一下验证码", nxt))
    body = {"account": account, "code": code, "device_name": "网页版"}
    if nick:
        body["nickname"] = nick
    try:
        r = A.api_auth(body, _ip(handler))
    except A.Gate as e:
        # 失败留在第二步：重新发一条比回到第一步重填邮箱快
        return _redirect(handler, _login_url(e.message, nxt),
                         headers=[("Set-Cookie", _pend_cookie(account))])
    except Exception as e:      # noqa: BLE001
        return _redirect(handler, _login_url(f"登录失败：{type(e).__name__}", nxt),
                         headers=[("Set-Cookie", _pend_cookie(account))])
    tok = str(r.get("token") or "")
    if not tok:
        return _redirect(handler, _login_url("登录没成功，再试一次", nxt),
                         headers=[("Set-Cookie", _pend_cookie(account))])
    uid = _uid_of(A, tok, r)
    if uid:
        _home(uid)
    # 登录成功要把「等码」状态清掉，否则下次打开登录页直接进第二步
    _redirect(handler, nxt or "/app",
              headers=[("Set-Cookie", _set_cookie(tok)),
                       ("Set-Cookie", _clear_pend())])


def _uid_of(A, tok: str, r: dict) -> int:
    """把令牌换成 user_id：api_auth 不回 user_id 时补一次查询。"""
    try:
        uid = int(r.get("user_id") or 0)
    except (TypeError, ValueError):
        uid = 0
    if uid:
        return uid
    try:
        return int(A._auth({"Authorization": "Bearer " + tok})["user_id"])
    except Exception:      # noqa: BLE001
        return 0


# ---------------------------------------------------------------- 我的
def _stats(uid: int) -> dict:
    p = _home(uid) / "data" / "garmin.db"
    out = {"days": 0, "acts": 0, "last": "", "exists": p.is_file()}
    if not p.is_file():
        return out
    try:
        c = sqlite3.connect(str(p), timeout=5)
        c.row_factory = sqlite3.Row
        try:
            out["days"] = int(c.execute("SELECT COUNT(*) FROM daily").fetchone()[0])
            out["acts"] = int(c.execute("SELECT COUNT(*) FROM activities").fetchone()[0])
            r = c.execute("SELECT value FROM meta WHERE key='last_sync'").fetchone()
            raw = str(r[0] if r else "")
            # 「2026-11-22 10:00:00」在页头和 kv 行里都太长，手机宽度下会把
            # 右边挤成两行。只留「11-22 10:00」，年份对「上次同步」没有信息量。
            out["last"] = raw[5:16] if len(raw) >= 16 else raw
        finally:
            c.close()
    except sqlite3.Error:
        pass
    return out


def _job_latest(uid: int) -> dict:
    try:
        with _A().db() as c:
            r = c.execute("SELECT * FROM web_jobs WHERE user_id=? ORDER BY id DESC LIMIT 1",
                          (int(uid),)).fetchone()
            return dict(r) if r else {}
    except sqlite3.Error:
        return {}


def _banner(uid: int, msg: str = "") -> str:
    """页面顶部横幅。**默认什么都不显示。**

    同步排队、同步中、同步完成、后台重试——这些都不该占用用户的注意力：
    顶部那行「数据更新于 12:30」已经把新鲜度说清楚了。只有 `error`（＝需要
    本人动手）才出横幅；`wait` 是后台正在救，用户看了也做不了什么。
    """
    if msg:
        return f'<div class="webbanner">{H.escape(msg)}</div>'
    j = _job_latest(uid)
    if j.get("status") == "error":
        _m = str(j.get("message") or "数据没更新成功")
        # 密钥过期和「没连上」是两回事：前者去换一张 key 就行，把人引到
        # 连接页（要密码 / 要登录态）是错的引导。
        if "密钥" in _m:
            _to = '　<a href="/app/garmin-api">去换一张密钥</a>'
        else:
            _to = '　<a href="/app/connect">去重新连接</a>'
        return '<div class="webbanner warn">' + H.escape(_m) + _to + '</div>'
    return ""


def _group_entry(uid: int) -> str:
    """「我的」页里的「训练小组」一行（网页版专有）。

    为什么要有这一行：底部 tab 只有一个「小组」，而**一个人可以同时在几个组**，
    单组时点那一格还会被 `/w` 直接送进组页（`?list=1` 才看列表）。于是
    「想加一个新组」在网页上根本没有入口——2026-11-28 用户报的
    「我的小组进不去、没有对应路径」就是这个。这一行指向列表页，
    加入/创建小组的表单在那一页。

    读不到组库时返回空串：小组挂了不能把「我的」整页拖下水。
    """
    try:
        import groups as G

        lst = (G.api_list({"user_id": int(uid)}) or {}).get("groups") or []
    except Exception:      # noqa: BLE001
        return ""
    from garmin_cn import ui as U

    if not lst:
        return U.row("⌂", "训练小组", "还没有加入 · 用邀请码加入或自己建一个",
                     href="/w?list=1", tone="a")
    g0 = lst[0]
    w = g0.get("week") or {}
    rank = int(w.get("rank") or 0)
    one = (f"本周第 {rank} 名" if rank else "本周还没有记录")
    if len(lst) == 1:
        desc = f"{str(g0.get('name') or '小组')} · {one}"
    else:
        desc = (f"{len(lst)} 个组 · {str(g0.get('name') or '小组')} {one}"
                " · 点开切换")
    return U.row("⌂", "训练小组", desc, href="/w?list=1", tone="a")


def _lang_value(uid: int) -> str:
    """网页用户的语言偏好：和 App 一样存在这个用户的 config.json 里。

    这样网页的渲染子进程（GARMIN_HOME 指到用户目录）和 App 读的是同一份，
    不需要再在 users 表里维护第二套。
    """
    try:
        raw = json.loads((_home(int(uid)) / "config.json").read_text("utf-8"))
        v = str(raw.get("lang") or "").strip().lower()
        return v if v in ("zh", "en") else "zh"
    except (OSError, ValueError):
        return "zh"


def _lang_page(handler, me, qs: dict) -> None:
    U = _U()
    uid = int(me["user_id"])
    cur = _lang_value(uid)
    note = (qs.get("msg") or [""])[0]
    banner = f'<div class="webbanner">{H.escape(note)}</div>' if note else ""
    body = (
        '<div class="card"><div class="note" style="line-height:1.8;margin-bottom:12px">'
        '界面语言 / Interface language</div>'
        '<form method="post" action="/app/lang" style="display:inline">'
        '<button class="btn' + (" primary" if cur == "zh" else "") +
        '" type="submit" name="lang" value="zh">中文</button></form> '
        '<form method="post" action="/app/lang" style="display:inline">'
        '<button class="btn' + (" primary" if cur == "en" else "") +
        '" type="submit" name="lang" value="en">English</button></form>'
        '<p class="note" style="margin-top:14px">切换后当前页会刷新。'
        ' / The page refreshes after switching.</p></div>')
    html = U.page("LANG · 语言", "Language / 语言",
                  "界面语言 / Interface language", banner + body,
                  back=("返回我的", "/app/me"))
    _send_html(handler, _shell(html, "/app/me"))


def _lang_post(handler, me, form: dict) -> None:
    uid = int(me["user_id"])
    want = (form.get("lang") or [""])[0].strip().lower()
    if want not in ("zh", "en"):
        return _redirect(handler, "/app/lang?msg=" + urllib.parse.quote("不支持的语言"))
    out = _api_call(uid, "native", {"fn": "set_lang", "args": [want]})
    if not out.get("ok"):
        return _redirect(handler, "/app/lang?msg=" + urllib.parse.quote(
            str(out.get("error") or "保存失败")))
    return _redirect(handler, "/app/lang")


def _me_page(handler, me, qs: dict) -> None:
    """「我的」：和 App 同一份页面（`ui.me_page(web=True)`）。

    以前这里是手写的一页，条目和 App 各自漂：App 加了「跑完提醒」，网页还
    停在老四项。现在只剩一处要注入——`#webpush-slot` 换成真的推送卡片
    （那段脚本是网页独有的，不属于 `ui`）。
    """
    uid = int(me["user_id"])
    msg = (qs.get("msg") or [""])[0]
    # 数据源现状由页面自己读盘算（`A.status()` / `coros_status()` … 读的都是
    # `HOME/data/`，渲染子进程的 GARMIN_HOME 就是这个人）。父进程不再算一份传进去
    # ——同一件事两套判断，少传一项就显示错。
    qs = dict(qs)
    qs["grow"] = [_group_entry(uid)]
    html = _render(uid, "me-web", qs)
    html = html.replace('<div id="webpush-slot"></div>',
                        _push_card(uid), 1)
    return _send_html(handler, _shell(html, "/app/me",
                                      _banner(uid) if not msg else ""))


def _body_page(handler, me, qs: dict) -> None:
    """体重数据源（网页版）：小米登录 / 同步、当前来源、华为的去处。

    为什么网页要单独一页：App 那一行点开是原生面板（小米验证码、华为授权
    都在原生里走）。网页端只有一条能落地的路——**小米账号密码直连**
    （`mi_login` 一次调完就落盘，不需要跨请求保持状态）；华为是 OAuth，
    只能在手机上完成，这里如实说明并指向手机。
    """
    U = _U()
    uid = int(me["user_id"])
    msg = (qs.get("msg") or [""])[0]
    st = _api_call(uid, "native", {"fn": "mi_status"})
    hw = _api_call(uid, "native", {"fn": "hw_status"})
    src = _api_call(uid, "native", {"fn": "body_sources"})
    wline = _weight_line(uid)

    mi_ok = bool(st.get("logged_in"))
    hw_ok = bool(hw.get("logged_in"))
    pref = str(src.get("preferred") or "auto")
    labels = src.get("labels") or _BODY_LABELS
    pref_label = labels.get(pref) or _BODY_LABELS.get(pref, pref)

    note = f'<div class="webbanner">{H.escape(msg)}</div>' if msg else ""

    mi_desc = (f'已保存登录 · {H.escape(str(st.get("user") or ""))}'
               if mi_ok else "未连接")
    hw_desc = "已保存登录信息" if hw_ok else "未连接"

    # 小米：账号密码直连。需要安全验证时会告诉他去手机（那一步要收码，
    # 网页这边跨请求保持不住登录中间态，硬做只会更糟）。
    pend = _api_call(uid, "native", {"fn": "mi_pending_info"})
    _wait_sms = bool(pend.get("pending")) and pend.get("kind") == "verify"
    mi_form = ""
    if not mi_ok and not _wait_sms:
        # **一张表单填完**：账号 + 密码 + 图形码。图形码一进页面就备好（小米
        # 登录页就是这样），所以不会出现「先填密码 → 报验证码错 → 再填密码」
        # 那种来回——用户已经抱怨过一次了。
        cap = _api_call(uid, "native", {"fn": "mi_prepare_login",
                                        "kwargs": {"force": "cap" in (qs or {})}})
        cap_img = (f'<img alt="图形验证码" style="height:56px;width:auto;flex:0 0 auto;border-radius:8px;'
                   f'vertical-align:middle" src="data:image/jpeg;base64,'
                   f'{str(cap.get("jpeg_b64"))}">' if cap.get("jpeg_b64")
                   else f'<span class="webk">{H.escape(str(cap.get("error") or ""))}</span>')
        pre = H.escape(str(cap.get("user") or ""))
        mi_form = (
            '<form class="webform" method="post" action="/app/body/mi-login">'
            '<label>小米账号（手机号 / 邮箱 / 小米 ID）</label>'
            f'<input type="text" name="user" autocomplete="username" '
            f'value="{pre}" required>'
            '<label>密码</label>'
            '<input type="password" name="password" '
            'autocomplete="current-password" required>'
            '<label>图形验证码</label>'
            '<div class="webrow"><input type="text" name="icode" maxlength="8" '
            'required style="width:130px">' + cap_img + '</div>'
            '<div class="webrow"><button class="btn primary" type="submit">'
            '登录并同步</button></div></form>'
            '<p class="webk">图看不清 <a href="/app/body?cap=1">换一张</a>。'
            '密码只用于这次登录，服务器只存能续期的令牌。</p>'
            '<form method="post" action="/app/body/mi-reset" style="margin-top:8px">'
            '<button class="btn ghost" type="submit">重来一次</button></form>')

    # 短信验证码这一步：和 App 一样分两步（先发码、再填码）。
    # 网页版每个请求是新进程，中间态靠 `data/mi_pending.json`（10 分钟）接着走。
    mi_verify = ""
    if _wait_sms:
        # 分两态：还没发 → 图 + 「发送验证码」；已经发了 → 只留「确认」+
        # 「没收到？重新发送」。两个大蓝按钮并排是最容易点错的样子。
        _sent = bool(pend.get("sent"))
        _mk = str(pend.get("masked") or "")
        if not _mk or _mk == "绑定的手机号":
            # 小米这一步不给手机号，但账号本身常常就是手机号——拿它打码，
            # 用户才能确认「发给的是我这个号」。
            _u = "".join(ch for ch in str(pend.get("user") or "") if ch.isdigit())
            if len(_u) == 11:
                _mk = f"{_u[:3]}****{_u[-4:]}"
        _to = (f"短信（{H.escape(_mk)}）" if _mk and _mk != "绑定的手机号"
               else "你绑定的手机号")
        _head = ('<p class="note" style="margin:0 0 8px">密码已通过。小米要确认是'
                 f'你本人，会把验证码发到{_to}。</p>')
        if _sent:
            mi_verify = (
                _head
                + '<p class="note" style="margin:0 0 8px">验证码已发出，5 分钟内有效。'
                  '收不到就点下面的「重新发送」。</p>'
                + '<form class="webform" method="post" action="/app/body/mi-verify">'
                  '<label>收到的验证码</label>'
                  '<input type="text" name="code" inputmode="numeric" maxlength="8" '
                  'autofocus required>'
                  '<div class="webrow"><button class="btn primary" type="submit">'
                  '确认</button></div></form>'
                  '<form method="post" action="/app/body/mi-resend" style="margin-top:8px">'
                  '<button class="btn" type="submit">没收到？重新发送</button></form>')
        else:
            cap = _api_call(uid, "native", {"fn": "mi_captcha"})
            cap_img = ('<img alt="图形验证码" style="height:44px;width:auto;'
                       'flex:0 0 auto;border-radius:8px;vertical-align:middle" '
                       'src="data:image/jpeg;base64,' + str(cap["jpeg_b64"]) + '">'
                       ) if cap.get("jpeg_b64") else ""
            mi_verify = (
                _head
                + '<form class="webform" method="post" action="/app/body/mi-code">'
                  '<label>图形验证码</label><div class="webrow">'
                  '<input type="text" name="icode" maxlength="8" style="width:120px">'
                + (cap_img or '<span class="webk">图没取到，点「重新发送」再来一次</span>')
                + '</div>'
                  '<div class="webrow"><button class="btn primary" type="submit">'
                  '发送验证码</button></div></form>')

    mi_acts = (('<form method="post" action="/app/body/mi-sync" style="display:inline">'
                '<button class="btn primary" type="submit">同步小米体重</button></form> '
                '<form method="post" action="/app/body/mi-logout" style="display:inline">'
                '<button class="btn" type="submit">断开小米</button></form>')
               if mi_ok else "")

    # 来源选择：同一份"当前来源"，换成表单（App 是原生选择器）
    opts = "".join(
        f'<option value="{H.escape(k)}"{" selected" if k == pref else ""}>'
        f'{H.escape(str(v))}</option>'
        for k, v in labels.items())
    src_form = ('<form class="webform" method="post" action="/app/body/source">'
                f'<label>当前来源</label><select name="source">{opts}</select>'
                '<div class="webrow"><button class="btn" type="submit">保存</button>'
                '</div></form>')

    body = (note
            + U.sec("体重数据", f'<div class="card">'
                    f'<div class="kvline"><span>最新</span><b>{H.escape(wline)}</b></div>'
                    f'<div class="kvline"><span>小米</span><b>{H.escape(mi_desc)}'
                    f'</b></div>'
                    f'<div class="kvline"><span>华为</span><b>{H.escape(hw_desc)}'
                    f'</b></div>'
                    f'<div class="kvline"><span>当前来源</span>'
                    f'<b>{H.escape(pref_label)}</b></div></div>'
                    + (f'<div class="card">{mi_acts}</div>' if mi_acts else ""))
            + U.sec("小米账号", '<div class="card">' + (mi_verify or mi_form)
                    + ('' if (mi_form or mi_verify) else
                       '<p class="note" style="margin:0">已连接。换账号请先断开。</p>')
                    + '</div>')
            + U.sec("华为体重", '<div class="card"><p class="note" style="margin:0">'
                    '华为体重的授权要走手机上的华为运动健康（OAuth），'
                    '网页端做不了：请在那台手机上「我的 → 体重数据 → 华为」登录一次，'
                    '之后同步过来的数值会出现在这里。</p></div>')
            + U.sec("来源优先级", '<div class="card">' + src_form + '</div>')
            + '<p class="webk">同一天多个来源时只取一个：秤 &gt; 佳明档案。'
              '佳明的体重来自账号档案，通常是静态值。</p>')
    html = U.page("APP · 体重数据", "体重数据", "小米 / 华为 / 佳明，谁说了算",
                  body, U.chip("可随时断开"),
                  back=("返回我的", "/app/me"),
                  foot="账号密码只用于这一次登录；令牌存服务器，断开即删。")
    _send_html(handler, _shell(html, "/app/me"))


def _account_page(handler, me, qs: dict) -> None:
    """账号页：和 App 同一份 `groupui.account_page(web=True)`。

    网页版的账号在服务器库（`users` 表），`AC.state()` 读的是 App 本机的
    `data/account.json`——直接用会永远显示「未登录」。所以把现状算好传进去。
    """
    import app as A                     # noqa: PLC0415 - 只为复用脱敏

    # `_auth()` 返回的是 sqlite3.Row：支持下标，**没有 .get()**。
    # 先转 dict 再用，省得每个字段都写 try。
    row = dict(me)
    uid = int(row["user_id"])
    qs = dict(qs or {})
    # 注意：这里传的是**账号信息**（服务器库里的），和「数据源状态」不是一回事
    # ——后者由页面自己读 `HOME/data/` 算，父进程不再插手。
    qs["acct_state"] = {
        "logged_in": True,
        "label": str(A._mask(str(row.get("phone") or "")) or ""),
        "nickname": str(row.get("nickname") or ""),
    }
    html = _render(uid, "account", qs)
    _send_html(handler, _shell(html, "/app/me"))


def _account_post(handler, me, act: str, form: dict) -> None:
    """账号页的写动作：改昵称 / 退出 / 注销。

    逻辑直接复用服务端的 `app.api_set_nickname` / `api_delete_account`
    ——网页也是这台服务器，没必要再走一遍 HTTP（那会多一份令牌处理和限流）。
    """
    import app as A                     # noqa: PLC0415

    def f(k: str, d: str = "") -> str:
        v = form.get(k)
        if isinstance(v, list):
            v = v[0] if v else ""
        return str(v or d).strip()

    if act == "nickname":
        try:
            r = A.api_set_nickname(me, {"nickname": f("nickname")})
            msg = "昵称已改成 " + str(r.get("nickname") or "")
        except A.Gate as e:
            msg = str(e.message)
        return _redirect(handler, "/app/account?msg=" + urllib.parse.quote(msg))

    if act == "logout":
        # 和 /app/logout 同一条：清令牌 + 清「等验证码」的 Cookie
        return _redirect(handler, "/app/login",
                         headers=[("Set-Cookie", f"{COOKIE}=; Path=/; HttpOnly; "
                                   "SameSite=Lax; Max-Age=0"),
                                  ("Set-Cookie", _clear_pend())])

    if act == "delete":
        if f("confirm") != "1":
            return _redirect(handler, "/app/account?msg="
                             + urllib.parse.quote("注销前要先勾选「我知道不能恢复」"))
        try:
            A.api_delete_account(me, {"confirm": "1"})
        except A.Gate as e:
            # 组长且组里还有人 → 409，这句话就是要给用户看的
            return _redirect(handler, "/app/account?msg="
                             + urllib.parse.quote(str(e.message)))
        return _redirect(handler, "/app/login?msg=" + urllib.parse.quote("账号已注销"),
                         headers=[("Set-Cookie", f"{COOKIE}=; Path=/; HttpOnly; "
                                   "SameSite=Lax; Max-Age=0"),
                                  ("Set-Cookie", _clear_pend())])

    return _json(handler, {"ok": False, "error": f"不认识的动作：{act}"}, 404)


def _training_json(handler, me, act: str) -> None:
    """训练页里 fetch 发的四个动作：状态 / 导入 / 核对预览 / 复查记录。

    页面脚本两边共用（`trainingui`），所以回包格式必须和 App 的
    `/__training/*` 一致——这里只负责「读 JSON → 子进程 → 回 JSON」。
    """
    uid = int(me["user_id"])
    # `_read_body()` 已经解析成 dict 了（body 不合法会抛 Gate），不要再 json.loads
    try:
        data = handler._read_body() or {}
    except Exception:        # noqa: BLE001 - 体坏了就当没参数，前端会收到 error
        data = {}
    if not isinstance(data, dict):
        data = {}
    payload = {"act": act}
    for k in ("preview_id", "import_key", "token"):
        if data.get(k):
            payload[k] = str(data[k])
    out = _api_call(uid, "training", payload, timeout=90)
    return _json(handler, out, 200 if out.get("ok") else 400)


def _training_form_post(handler, me, act: str, form: dict) -> None:
    """训练页的两个**表单**动作：生成授权链接 / 用回调地址换 token。

    网页版没法起本机浏览器：高驰把回调钉在 `http://127.0.0.1:53682/callback`，
    在服务器上点开授权页，同意后浏览器会去连用户自己那台机器的 53682。
    所以这里只生成链接（连同 PKCE 一起落盘），用户在自己设备上打开，
    再把地址栏那条 127.0.0.1 的回调粘回来。
    """
    uid = int(me["user_id"])

    def f(k: str, d: str = "") -> str:
        v = form.get(k)
        if isinstance(v, list):
            v = v[0] if v else ""
        return str(v or d).strip()

    if act == "auth":
        out = _api_call(uid, "training", {"act": "auth"}, timeout=60)
        msg = ("授权链接已生成，在你自己设备的浏览器里打开它" if out.get("ok")
               else str(out.get("error") or "生成授权链接失败"))
    elif act == "finish":
        cb = f("callback")
        if not cb:
            return _redirect(handler, "/app/training?msg="
                             + urllib.parse.quote("先把回调地址粘进来"))
        out = _api_call(uid, "training", {"act": "finish", "callback": cb}, timeout=60)
        msg = ("高驰已连接，可以导入了" if out.get("ok")
               else str(out.get("error") or "授权没完成"))
    else:
        return _json(handler, {"ok": False, "error": f"不认识的动作：{act}"}, 404)
    return _redirect(handler, "/app/training?msg=" + urllib.parse.quote(msg))


def _event_act_post(handler, me, act: str, form: dict) -> None:
    """`POST /app/event/<act>`：赛事页的写动作（新建 / 目标 / 行程 / 装备…）。

    和 App 的 `__event/*` 走同一个 `garmin_cn/eventact.py::act`——校验文案、
    成功提示、落在哪一块，全都只有一份。这里只做「表单 → 子进程 → 303」。
    """
    uid = int(me["user_id"])
    from garmin_cn import eventact          # 只为拿 KINDS（判断认不认识这个动作）

    if act not in eventact.KINDS:
        return _json(handler, {"ok": False,
                               "error": f"网页版还不支持这个动作：{act}"}, 404)
    # 表单值统一成单值字符串：eventact 只认 {key: str}
    flat = {}
    for k, v in (form or {}).items():
        flat[k] = str(v[0]) if isinstance(v, list) and v else str(v or "")
    out = _api_call(uid, "event", {"act": act, "form": flat}, timeout=60)
    if out.get("path") == "/":
        return _redirect(handler, "/app")
    q = []
    if out.get("slug"):
        q.append("slug=" + urllib.parse.quote(str(out["slug"])))
    if out.get("err"):
        q.append("err=" + urllib.parse.quote(str(out["err"])))
    elif out.get("msg"):
        q.append("ok=" + urllib.parse.quote(str(out["msg"])))
    if out.get("anchor"):
        q.append("at=" + urllib.parse.quote(str(out["anchor"])))
    loc = "/app/event" + (("?" + "&".join(q)) if q else "")
    if out.get("anchor"):
        loc += "#" + str(out["anchor"])
    return _redirect(handler, loc)


def _body_post(handler, me, act: str, form: dict) -> None:
    """体重数据的写动作：小米登录 / 同步 / 断开 / 换来源。"""
    uid = int(me["user_id"])

    def f(k: str, d: str = "") -> str:
        """表单值是**列表**（`parse_qs`），直接 str() 会得到 "['1529…']"。

        这个坑让账号变成一堆引号中括号提交给小米，表现就是永远「验证码输入
        错误」——用户看到的账号框里那几个方括号其实就是证据。
        """
        v = form.get(k)
        if isinstance(v, list):
            v = v[0] if v else ""
        return str(v or d).strip()

    if act == "mi-login":
        out = _api_call(uid, "native", {"fn": "mi_login",
                                        "kwargs": {"user": f("user"),
                                                   "password": f("password"),
                                                   "icode": f("icode")}},
                        timeout=60)
        if not out.get("ok"):
            msg = str(out.get("error") or "登录失败")
            if out.get("need_captcha"):
                # 图已经摆在表单里了，只需说清「码不对/过期」，让他照新图重填
                msg = "图形验证码不对或已过期，照新图再填一次"
        elif out.get("need_verify"):
            # 密码过了，等验证码。中间态已落盘，下一步在同一页接着走。
            msg = "密码已验证，请输入小米发来的验证码"
        else:
            _api_call(uid, "native", {"fn": "mi_sync", "kwargs": {"days": 30}},
                      timeout=90)
            msg = "小米已连接，体重已同步"
    elif act == "mi-code":
        out = _api_call(uid, "native", {"fn": "mi_send_code",
                                        "kwargs": {"icode": f("icode")}},
                        timeout=60)
        if out.get("need_captcha"):
            msg = str(out.get("error") or out.get("desc") or "先填图形验证码")
            return _redirect(handler, "/app/body?cap=1&msg=" + urllib.parse.quote(msg))
        msg = ("验证码已发出" if out.get("ok")
               else str(out.get("error") or out.get("desc") or "发送失败"))
    elif act == "mi-verify":
        out = _api_call(uid, "native", {"fn": "mi_verify_code",
                                        "kwargs": {"code": f("code")}},
                        timeout=60)
        if out.get("ok"):
            _api_call(uid, "native", {"fn": "mi_sync", "kwargs": {"days": 30}},
                      timeout=90)
            msg = "小米已连接，体重已同步"
        elif out.get("retry"):
            msg = str(out.get("error") or "验证码不对，再试一次")
        else:
            msg = str(out.get("error") or "验证失败")
    elif act == "mi-sync":
        out = _api_call(uid, "native", {"fn": "mi_sync", "kwargs": {"days": 30}},
                        timeout=90)
        msg = ("小米体重已同步" if out.get("ok")
               else str(out.get("error") or "同步失败"))
    elif act == "mi-logout":
        _api_call(uid, "native", {"fn": "mi_logout"})
        msg = "小米已断开，已存的体重保留"
    elif act == "source":
        out = _api_call(uid, "native", {"fn": "body_set_source",
                                        "kwargs": {"source": f("source")}})
        msg = ("来源已切换" if out.get("ok")
               else str(out.get("error") or "切换失败"))
    else:
        msg = "不认识的动作"
    return _redirect(handler, "/app/body?msg=" + urllib.parse.quote(msg))


_BODY_LABELS = {"auto": "自动（秤优先）", "mi": "小米", "huawei": "华为",
                "ble": "蓝牙秤", "csv": "文件导入", "garmin": "佳明"}


def _weight_line(uid: int) -> str:
    """「体重数据」那一行的副标题：最近一次体重 + 哪天 + 来源。

    数据只在服务器库里（`daily.weight_kg`）：佳明体重由 API 同步补，App 传上来
    的小米/华为体重也会落在这里。**取不到就说取不到**——写「未接入」比写一个
    猜的数诚实。
    """
    db = _home(uid) / "data" / "garmin.db"
    if not db.is_file():
        return "还没有体重记录"
    try:
        c = sqlite3.connect("file:%s?mode=ro" % db.as_posix(), uri=True, timeout=5)
        try:
            r = c.execute("SELECT date, weight_kg, body_fat_pct FROM daily"
                          " WHERE coalesce(weight_kg,0)>0"
                          " ORDER BY date DESC LIMIT 1").fetchone()
        finally:
            c.close()
    except sqlite3.Error:
        return "还没有体重记录"
    if not r:
        return "还没有体重记录 · 点开看怎么接入"
    kg = float(r[1])
    line = f"{kg:.1f} kg"
    if r[2]:
        line += f" · 体脂 {float(r[2]):.0f}%"
    line += f" · {str(r[0])[5:].replace('-', '/')}"
    return line


def _push_card(uid: int) -> str:
    """网页版「跑完提醒」卡片（PWA + Web Push）。

    iPhone 的硬限制直接写在卡片里：不装到主屏幕，这个按钮点不动。
    写不清楚的话，用户点了没反应，会以为是我们坏了。
    """
    n_subs = len(_push_subs(uid))
    try:
        vapid_pub = _push_keys()["pub"]
    except Exception:            # noqa: BLE001 - 磁盘/权限问题，页面还得能开
        vapid_pub = ""
    return (
        '<div id="pushbox" data-pub="' + H.escape(vapid_pub) + '"'
        ' data-n="' + str(n_subs) + '">'
        '<p class="note" id="pushnote">跑完数据同步到之后，手机响一下。</p>'
        '<div class="pager" id="pushbtns"></div></div>'
        '<script>' + _PUSH_JS + '</script>')


# ---------------------------------------------------------------- 子进程并发闸门
# 网页版每个页面/接口请求都是新起一个 Python 子进程（web_render.py / web_ai.py），
# 一个子进程加载 garmin_cn 要占 80–150MB；1.6G 内存的 ECS 上并发一多就会顶到
# 内存压力、整机卡到 SSH 都进不去（2026-12-19 09:41 事故：连片的
# /app/sync/status 轮询 + 多页渲染把 1.6G/无 swap 的内存压死）。
# 用信号量限住同时运行的子进程数，超出的排队等待，等不到就回「稍后再试」。
_SUBPROC_SEM = threading.Semaphore(3)
_SUBPROC_WAIT = 20.0


def _run_guarded(cmd: list, *, env: dict, cwd, timeout: float):
    """带上限执行子进程；等待槽位超时返回 None（由调用方回「忙」）。"""
    if not _SUBPROC_SEM.acquire(timeout=_SUBPROC_WAIT):
        return None
    try:
        return subprocess.run(cmd, env=env, cwd=str(cwd), capture_output=True,
                              text=True, timeout=timeout)
    finally:
        _SUBPROC_SEM.release()


# ---------------------------------------------------------------- 教练（AI）
AI_TIMEOUT = 75


def _ai(uid: int, action: str, payload: dict | None = None,
        timeout: int = AI_TIMEOUT) -> dict:
    """在一个临时进程里跑 `aiapi.dispatch`。

    配置和历史都由 `GARMIN_HOME` 决定，父进程是多用户的，直接 import 会串号
    （和 `_render` 同一个原因）。一次调用一次进程，一百多毫秒的启动成本换来
    「谁的 key、谁的历史」绝对不混。
    """
    env = os.environ.copy()
    env["GARMIN_HOME"] = str(_home(uid))
    env["PYTHONPATH"] = str(APP_DIR) + os.pathsep + str(APP_DIR.parent)
    env["PYTHONUNBUFFERED"] = "1"
    try:
        p = _run_guarded(
            [sys.executable, str(APP_DIR / "web_ai.py"), action,
             json.dumps(payload or {}, ensure_ascii=False)],
            env=env, cwd=APP_DIR, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "模型想了太久没回话，稍后再试一次"}
    if p is None:
        return {"ok": False, "error": "服务有点忙，稍后再试一次"}
    out = (p.stdout or "").strip()
    if not out:
        err = (p.stderr or "").strip().splitlines()
        return {"ok": False, "error": "模型服务没回应" + (
            "（" + err[-1] + "）" if err else "")}
    try:
        return json.loads(out.splitlines()[-1])
    except ValueError:
        return {"ok": False, "error": "模型服务返回了看不懂的内容"}


def _ai_state_text(cfg: dict) -> str:
    """开关那一栏的人话。没配 Key 时说「已开启」会让人以为能用。"""
    if not cfg.get("configured"):
        return "未启用（还没配模型）"
    return "已开启" if cfg.get("ai_enabled") else "已关闭"


def _ai_settings_page(handler, me, qs: dict) -> None:
    U = _U()
    uid = int(me["user_id"])
    msg = (qs.get("msg") or [""])[0]
    cfg = _ai(uid, "config.get")
    if not cfg.get("ok"):
        return _send_html(handler, _error_page(
            str(cfg.get("error") or "读不到模型配置")))
    provs = cfg.get("providers") or []
    cur = str(cfg.get("provider") or "")
    opts = "".join(
        f'<option value="{H.escape(str(p.get("id")))}"'
        + (" selected" if str(p.get("id")) == cur else "")
        + f'>{H.escape(str(p.get("label")))}</option>' for p in provs)
    p0 = next((p for p in provs if str(p.get("id")) == cur), {})
    note = f'<div class="webbanner">{H.escape(msg)}</div>' if msg else ""

    body = (note
            + U.sec("模型服务", '<div class="card"><form class="webform" '
                    'method="post" action="/app/ai/settings">'
                    f'<label>供应商</label><select name="provider">{opts}</select>'
                    '<label>接口地址（留空用供应商默认）</label>'
                    f'<input type="text" name="base_url" value="{H.escape(str(cfg.get("base_url") or ""))}" '
                    f'placeholder="{H.escape(str(p0.get("base_url") or ""))}" '
                    'autocapitalize=off autocomplete=off spellcheck=false>'
                    '<label>模型（留空用默认）</label>'
                    f'<input type="text" name="model" value="{H.escape(str(cfg.get("model") or ""))}" '
                    f'placeholder="{H.escape(str(p0.get("model") or ""))}" '
                    'autocapitalize=off autocomplete=off spellcheck=false>'
                    '<label>Gemini 推理强度（思考模型）</label>'
                    '<select name="reasoning_effort">'
                    + ''.join(
                        f'<option value="{v}"{" selected" if (cfg.get("reasoning_effort") or "") == v else ""}>{lbl}</option>'
                        for v, lbl in (("", "自动（默认 high）"), ("low", "low · 快"),
                                       ("medium", "medium"), ("high", "high")))
                    + '</select>'
                    '<label>API Key'
                    + (f'（现在：{H.escape(str(cfg.get("api_key_hint") or ""))}，'
                       '不填就不改）' if cfg.get("has_key") else "（还没填）")
                    + '</label>'
                    '<input type="password" name="api_key" value="" '
                    'autocomplete=new-password placeholder="sk-...">'
                    '<label>代理地址（可选，仅自配 API 模型请求）</label>'
                    f'<input type="text" name="proxy" value="{H.escape(str(cfg.get("proxy") or ""))}" '
                    'placeholder="http://127.0.0.1:7890" '
                    'autocapitalize=off autocomplete=off spellcheck=false>'
                    '<div class="note">Clash / FlClash 的混合 HTTP 端口；本地 Ollama、平台额度不走。</div>'
                    '<div class="webrow">'
                    '<button class="btn primary" type="submit" name="act" value="save">'
                    '保存</button>'
                    '<button class="btn" type="submit" name="act" value="test">'
                    '保存并测试</button></div>'
                    '<div class="webk">Key 加密保存在你这台服务器的账号目录里'
                    '（0600），不回显、不进日志。删掉 Key 就在下面的'
                    '「断开模型服务」。</div>'
                    '</form></div>')
            + U.sec("开关", '<div class="card"><form class="webform" '
                    'method="post" action="/app/ai/settings">'
                    '<input type="hidden" name="act" value="toggle">'
                    '<div class="kvline"><span>AI 教练</span>'
                    f'<b class="kvgrow">{_ai_state_text(cfg)}</b>'
                    '<button class="kvdel" type="submit">'
                    + ("关掉" if cfg.get("ai_enabled") else "开启")
                    + '</button></div></form>'
                    '<p class="note">关掉之后不会再调用模型（也就不会花钱），'
                    '历史对话仍然保留。</p></div>')
            + U.sec("断开", '<div class="card"><form method="post" '
                    'action="/app/ai/settings">'
                    '<input type="hidden" name="act" value="clear">'
                    '<button class="btn" type="submit">断开模型服务</button>'
                    '</form><p class="note">只删这一份配置，训练数据不动。</p></div>'))
    html = U.page("APP · 模型服务", "模型服务", "教练用的模型与 Key", body,
                  U.chip(str(cfg.get("provider_label") or "")),
                  foot="Key 只存在服务器上，网页和 App 各自保存自己的一份。")
    _send_html(handler, _shell(html, "/app/me"))


def _ai_settings_post(handler, form: dict, me) -> None:
    def s(k: str) -> str:
        v = form.get(k)
        return str(v[0]).strip() if isinstance(v, list) and v else ""

    uid = int(me["user_id"])
    act = s("act") or "save"
    if act == "clear":
        cfg = _ai(uid, "config.set", {"api_key": "", "ai_enabled": False})
        return _redirect(handler, "/app/ai/settings?msg=" + urllib.parse.quote(
            "已断开模型服务" if cfg.get("ok") else str(cfg.get("error") or "没删掉")))
    if act == "toggle":
        cur = _ai(uid, "config.get")
        on = not bool(cur.get("ai_enabled"))
        r = _ai(uid, "config.set", {"ai_enabled": on})
        return _redirect(handler, "/app/ai/settings?msg=" + urllib.parse.quote(
            ("已开启" if on else "已关掉") if r.get("ok") else str(r.get("error") or "没改成")))

    patch = {"provider": s("provider") or "custom",
             "base_url": s("base_url"), "model": s("model"),
             "proxy": s("proxy"), "reasoning_effort": s("reasoning_effort")}
    key = s("api_key")
    if key:
        patch["api_key"] = key
    r = _ai(uid, "config.set", patch)
    if not r.get("ok"):
        return _redirect(handler, "/app/ai/settings?msg=" + urllib.parse.quote(
            str(r.get("error") or "没保存上")))
    if act == "test":
        t = _ai(uid, "test", {}, timeout=40)
        msg = ("已保存，" + str(t.get("message") or "连接正常")) if t.get("ok") else (
            "已保存，但测试没通过：" + str(t.get("error") or "未知原因"))
        return _redirect(handler, "/app/ai/settings?msg=" + urllib.parse.quote(msg))
    return _redirect(handler, "/app/ai/settings?msg=" + urllib.parse.quote("已保存"))


# ---------------------------------------------------------------- 高德底图
def _amap_conf(uid: int) -> Path:
    """和 App 同一个文件名：`<home>/data/amap.json`。"""
    return _home(uid) / "data" / "amap.json"


def _amap_key(uid: int) -> str:
    try:
        d = json.loads(_amap_conf(uid).read_text("utf-8"))
        return str(d.get("key") or "").strip()
    except (OSError, ValueError):
        return ""


def _save_amap_key(uid: int, key: str) -> None:
    p = _amap_conf(uid)
    if not key:
        try:
            p.unlink()
        except OSError:
            pass
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"key": key}, ensure_ascii=False), encoding="utf-8")
    try:
        p.chmod(0o600)
    except OSError:
        pass


def _amap_probe(key: str) -> tuple[bool, str]:
    """拿高德真打一次静态地图，确认这个 Key 能用。

    失败原因（Key 错 / 没开 Web 服务 / 配额用完）高德会写在返回里，
    原样转给用户，比我们自己猜有用。
    """
    try:
        if str(APP_DIR.parent) not in sys.path:
            sys.path.insert(0, str(APP_DIR.parent))
        from garmin_cn import basemap as BM

        return BM.probe(key)
    except Exception as e:      # noqa: BLE001
        return False, f"{type(e).__name__}: {e}"


def _amap_page(handler, me, qs: dict) -> None:
    U = _U()
    uid = int(me["user_id"])
    msg = (qs.get("msg") or [""])[0]
    key = _amap_key(uid)
    hint = (f'已配置：{H.escape(key[:4])}…（{len(key)} 位）' if key else "还没配置")
    note = f'<div class="webbanner">{H.escape(msg)}</div>' if msg else ""
    if not key:
        note += ('<div class="webbanner warn">没有 Key 时活动图和足迹只画矢量轨迹，'
                 '不铺地图底图。</div>')
    body = (note
            + U.sec("高德 Web 服务 Key", '<div class="card"><form class="webform" '
                    'method="post" action="/app/amap">'
                    '<label>Key</label>'
                    '<input type="text" name="key" value="" autocomplete=off '
                    'autocapitalize=off spellcheck=false placeholder="粘贴 Key">'
                    '<div class="webrow"><button class="btn primary" type="submit" '
                    'name="act" value="save">保存并测试</button></div>'
                    '<div class="webk">当前：' + hint + '。Key 存在账号目录，'
                    '0600，不进日志、不回显全文。</div></form></div>')
            + U.sec("在哪申请", '<div class="card"><p class="note" style="margin:0">'
                    '高德开放平台 → 控制台 → 应用管理 → 新建应用，添加 Key 时'
                    '「服务平台」要选 <b>Web 服务</b>（不是 Web 端 JS API）。'
                    '个人认证每天 5000 次静态地图，出活动图用不完。</p></div>')
            + (U.sec("清除", '<div class="card"><form method="post" action="/app/amap">'
                    '<input type="hidden" name="act" value="clear">'
                    '<button class="btn" type="submit">删掉这个 Key</button></form>'
                    '<p class="note">删掉后活动图恢复矢量轨迹，已出的图不影响。</p>'
                    '</div>') if key else ""))
    html = U.page("APP · 地图底图", "地图底图", "高德 Web 服务 Key", body,
                  U.chip("已配置" if key else "未配置"),
                  foot="底图走持证服务商的在线接口，国界与行政区划不由本项目绘制。")
    _send_html(handler, _shell(html, "/app/me"))


def _amap_post(handler, form: dict, me) -> None:
    def s(k: str) -> str:
        v = form.get(k)
        return str(v[0]).strip() if isinstance(v, list) and v else ""

    uid = int(me["user_id"])
    act = s("act") or "save"
    if act == "clear":
        _save_amap_key(uid, "")
        return _redirect(handler, "/app/amap?msg=" + urllib.parse.quote("已删除"))
    key = s("key")
    if not key:
        return _redirect(handler, "/app/amap?msg=" + urllib.parse.quote("Key 不能为空"))
    ok, msg = _amap_probe(key)
    if not ok:
        # 没通过就不写：一个错 Key 存进去，用户下次只会看到「图没出来」
        return _redirect(handler, "/app/amap?msg=" + urllib.parse.quote(
            "没通过测试：" + str(msg or "未知原因")))
    _save_amap_key(uid, key)
    return _redirect(handler, "/app/amap?msg=" + urllib.parse.quote(
        "已保存，" + str(msg or "测试通过")))


def _garmin_api_page(handler, me, qs: dict) -> None:
    """佳明官方 API 密钥页。iPhone 用户没有 App，这里是唯一能自己接通的路。

    页面本身复用 App 那份 `garminapiui.render(web=True)`：同一份文案、同一套
    组件，只换表单地址和「密钥存在服务器」这条口径。不另写一套 HTML——
    两套界面并存是上一轮返工的根因。
    """
    uid = int(me["user_id"])
    html = _render(uid, "garmin-api", qs)
    _send_html(handler, _shell(html, "/app/me"))


def _garmin_api_post(handler, form: dict, me) -> None:
    """保存 / 测试 / 清除佳明 API 密钥。

    写盘交给 `web_key.py` 子进程（`GARMIN_HOME` 决定落到哪个用户目录），
    父进程只把结果翻成一次 303 加一句人话。密钥不进日志、不回显、不进 URL。
    """
    def s(k: str) -> str:
        v = form.get(k)
        return str(v[0]).strip() if isinstance(v, list) and v else ""

    uid = int(me["user_id"])
    action = s("action") or "save"
    if action == "sync":
        if not _has_key(uid):
            return _redirect(handler, "/app/garmin-api?r=fail&msg="
                             + urllib.parse.quote("还没保存密钥"))
        enqueue(uid)
        return _redirect(handler, "/app/me?msg="
                         + urllib.parse.quote("已开始同步，一分钟内完成"))
    if action not in ("save", "test", "clear"):
        action = "save"
    key = s("key")
    if action in ("health", "repair"):
        # 体检 / 补数：都走 `web_key.py` 子进程（要 GARMIN_HOME 才能读这个用户的 key）
        try:
            out = _run_key_tool(uid, {"action": action, "key": "", "days": 0})
        except (subprocess.TimeoutExpired, OSError):
            out = {"ok": False, "msg": "佳明那边没响应，稍后再试"}
        url = "/app/garmin-api?r=" + ("ok" if out.get("ok") else "fail")
        msg = str(out.get("msg") or out.get("error") or "")
        if msg:
            url += "&msg=" + urllib.parse.quote(msg)
        return _redirect(handler, url)
    if action == "clear":
        # 清除回「我的」：那一行的删除按钮也走这里，用户删完应该看见它消失
        try:
            out = _run_key_tool(uid, {"action": "clear", "key": "", "days": 0})
        except (subprocess.TimeoutExpired, OSError):
            out = {"ok": False, "error": "删除超时，再点一次"}
        if not out.get("ok"):
            return _redirect(handler, "/app/garmin-api?r=fail&msg="
                             + urllib.parse.quote(
                                 str(out.get("error") or "没删掉，再试一次")))
        return _redirect(handler, "/app/me?msg="
                         + urllib.parse.quote("已删除佳明 API 密钥"))
    if not key:
        return _redirect(handler, "/app/garmin-api?r=fail&msg="
                         + urllib.parse.quote("先把 Key 粘进来"))
    try:
        days = int(s("days") or "90")
    except ValueError:
        days = 90
    try:
        out = _run_key_tool(uid, {"action": action, "key": key, "days": days})
    except subprocess.TimeoutExpired:
        return _redirect(handler, "/app/garmin-api?r=fail&msg="
                         + urllib.parse.quote("佳明那边没响应，先只保存再试一次"))
    if not out.get("ok"):
        return _redirect(handler, "/app/garmin-api?r=fail&msg="
                         + urllib.parse.quote(str(out.get("error") or "没保存成功")))
    # 存好就排一次同步：以前这一步要用户自己再点「立即同步」，
    # 而他刚填完只会回「我的」看一眼，看到「上次同步 —」又以为没生效。
    enqueue(uid)
    kind = "ok" if action == "test" else "saved"
    msg = str(out.get("msg") or ("连上了" if kind == "ok" else ""))
    url = "/app/garmin-api?r=" + kind
    if msg:
        url += "&msg=" + urllib.parse.quote(msg)
    _redirect(handler, url)


def _run_key_tool(uid: int, payload: dict) -> dict:
    """把一次密钥操作交给子进程跑（它按 GARMIN_HOME 落盘），回最后一行 JSON。"""
    env = os.environ.copy()
    env["GARMIN_HOME"] = str(_home(uid))
    env["PYTHONPATH"] = str(APP_DIR) + os.pathsep + str(APP_DIR.parent)
    env["PYTHONUNBUFFERED"] = "1"
    p = subprocess.run([sys.executable, str(APP_DIR / "web_key.py")],
                       input=json.dumps(payload, ensure_ascii=False),
                       env=env, cwd=str(APP_DIR),
                       capture_output=True, text=True, timeout=60)
    for line in reversed((p.stdout or "").strip().splitlines()):
        try:
            return json.loads(line)
        except ValueError:
            continue
    err = (p.stderr or "").strip().splitlines()
    return {"ok": False, "error": err[-1] if err else "密钥操作失败"}


def _run_hwhealth_tool(uid: int, payload: dict) -> dict:
    """华为 Health Kit 的 start/finish/sync/logout，交给用户目录子进程跑。"""
    env = os.environ.copy()
    env["GARMIN_HOME"] = str(_home(uid))
    env["PYTHONPATH"] = str(APP_DIR) + os.pathsep + str(APP_DIR.parent)
    env["PYTHONUNBUFFERED"] = "1"
    p = subprocess.run([sys.executable, str(APP_DIR / "web_hwhealth.py")],
                       input=json.dumps(payload, ensure_ascii=False),
                       env=env, cwd=str(APP_DIR),
                       capture_output=True, text=True, timeout=60)
    for line in reversed((p.stdout or "").strip().splitlines()):
        try:
            return json.loads(line)
        except ValueError:
            continue
    err = (p.stderr or "").strip().splitlines()
    return {"ok": False, "error": err[-1] if err else "华为健康操作失败"}


def _act_page(handler, me, qs: dict) -> None:
    """单次活动图。actcard 出的是独立整页（1080 宽），不能再套网页外壳。

    App 里靠原生桥 `GC.activity(aid)` 打开这张图；网页版没有桥，所以由
    `_shell` 注入的点击脚本把带 `data-aid` 的行转到 `/app/act?aid=`。

    手机上不能直接把 1080 宽的整页塞进 390 的视口（会横向溢出、右侧被切）。
    `raw=1` 出原始卡片，外层用 iframe 按 `1080 → 视口宽` 等比缩放，并把
    iframe 的滚动高度回传，保证长卡片能滚到底。
    """
    uid = int(me["user_id"])
    aid = (qs.get("aid") or [""])[0].strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{3,40}", aid or ""):
        return _send_html(handler, _error_page("活动编号不对", 400), 400)
    raw = (qs.get("raw") or [""])[0] == "1"
    html = _render(uid, "act", {"aid": [aid],
                                "privacy": qs.get("privacy") or ["none"]})
    if "页面渲染失败" in html or "页面渲染超时" in html:
        # 子进程失败时 _render 已经给了一整页说明，别再包一层 iframe：
        # 包了之后 390 宽的视口里塞一张 1080 的错误页，字会小到看不见。
        if "库里没有这条活动" in html or "没拿到活动明细" in html:
            return _send_html(handler, _error_page(
                "这条活动的明细还没取到：确认登录态有效（用 App 同步一次），再点「立即同步」。"))
        return _send_html(handler, html)
    if "<html" not in html[:200].lower():
        return _send_html(handler, html)      # 已经是错误页
    # 底图在 App 里由本机服务 `/basemap/<png>` 提供；网页版换成 /app/basemap/。
    # 走 `_asset_urls`：`<image href>` 也在这条路径上（只改 src 会漏掉轨迹底图）。
    # 传 uid 是为了把底图**内联成 data URI**——手机浏览器的省流代理拿不到
    # 这个子资源（2026-11-28 用户报「活动图底图又没了」，见 `_basemap_src`）。
    html = _asset_urls(html, uid)

    if raw:
        # 卡片自身用 meta viewport width=1080 排版，父页用 transform 缩放。
        # 这里只负责把真实高度报给父页（卡片高度随数据条数变化）。
        # 高度量 body，不量 documentElement：后者会被 iframe 的 2250 垫底，
        # 报上去的是视口高度而不是卡片高度，父页就会给卡片留一大片空白。
        report = ("<script>(function(){function P(){try{var b=document.body;"
                  "var w=Math.max(document.documentElement.scrollWidth,"
                  "b.scrollWidth,1080);"
                  "var h=Math.max(b.getBoundingClientRect().height,b.scrollHeight);"
                  "parent.postMessage({h:Math.ceil(h),w:w},'*');}"
                  "catch(e){}}window.addEventListener('load',P);setTimeout(P,200);"
                  "setTimeout(P,800);})();</script>")
        report += _ACT_DIAG
        if "</body>" in html:
            html = html.replace("</body>", report + "</body>", 1)
        else:
            html += report
        return _send_html(handler, html)

    # 返回要回「你从哪进来的」：从历史列表点进来回历史，从今日点进来回今日。
    # 手机上那个返回是原生的，天然如此；网页版以前写死回历史，从今日点进来
    # 会莫名其妙跳到历史页。
    back = "/app/history" if (qs.get("from") or [""])[0] == "history" else "/app"
    # 先换 __BACK__ 再换 __AID__：aid 允许下划线，反过来会让一个叫 __BACK__
    # 的活动编号把 iframe 的地址也改掉。
    page = (_ACT_WRAPPER.replace("__BACK__", back)
            .replace("__AID__", urllib.parse.quote(aid)))
    _send_html(handler, page)



# 活动图的自检脚本：注入 iframe 里的 `raw=1` 页。
# 关键是末尾那次 `probe`——用普通的 `new Image()` 去加载**同一个底图地址**。
# 它和 SVG 里的 `<image>` 走的是两条完全不同的加载路径：
#   probe=ok   → 网络、Cookie、鉴权都好，问题在「这个内核不加载 SVG <image>」
#   probe=error→ 地址/权限不对（303 登录页、404、Content-Type 不是图）
#   probe=timeout → 请求发出了但响应被挂住，和回放黑屏是同一个病
# 三种结论对应三种修法，先分清再改，不要又猜一轮。
_ACT_DIAG = """<script>(function(){
window.__errs=window.__errs||[];
window.addEventListener('error',function(e){window.__errs.push((e.message||'e')+'@'+(e.lineno||0));});
function post(o){try{fetch('/app/diag',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(o)});}catch(e){}}
function probe(u,done){
  if(!u){done('no-url');return;}
  var im=new Image(), st='pending';
  var t=setTimeout(function(){if(st==='pending'){st='timeout';done(st);}},6000);
  im.onload=function(){if(st==='pending'){st='ok';clearTimeout(t);done(st);}};
  im.onerror=function(){if(st==='pending'){st='error';clearTimeout(t);done(st);}};
  im.src=u;
}
window.addEventListener('load',function(){
  setTimeout(function(){
    var el=document.querySelector('svg image');
    var h=el?(el.getAttribute('href')||el.getAttribute('xlink:href')||''):'';
    var r=el?el.getBoundingClientRect():null;
    var o={kind:'act',ua:(navigator.userAgent||'').slice(0,190),
      vw:innerWidth,vh:innerHeight,dpr:window.devicePixelRatio||1,
      imgs:document.querySelectorAll('svg image').length,
      href:(h||'').slice(0,120),
      box:r?[Math.round(r.width),Math.round(r.height)]:[0,0],
      errs:(window.__errs||[]).slice(0,3)};
    try{o.bbox=[Math.round(el.getBBox().width),Math.round(el.getBBox().height)];}catch(e){o.bbox=null;}
    probe(h,function(st){o.probe=st;post(o);});
  },1200);
});
})();</script>"""

_ACT_WRAPPER = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#0F1319">
<title>活动图 · RunnerCoach</title>
<style>
html,body{margin:0;background:#0F1319}
#box{position:relative;overflow:hidden;width:100%}
#box iframe{position:absolute;left:0;top:0;width:1080px;height:2250px;border:0;
  transform-origin:top left}
#back,#save,#share,#replay,#panel{position:fixed;bottom:14px;z-index:9;
  display:inline-flex;align-items:center;gap:6px;padding:9px 14px;
  border-radius:999px;background:rgba(10,16,26,.86);
  border:1px solid rgba(255,255,255,.18);
  color:#E9F0F8;font:13px/1 -apple-system,system-ui,sans-serif;
  text-decoration:none;-webkit-backdrop-filter:blur(6px);backdrop-filter:blur(6px)}
#back{left:12px}
#replay{left:12px;bottom:62px}
#panel{left:12px;bottom:110px;background:rgba(52,211,153,.16);
  border-color:rgba(52,211,153,.45);color:#8EE7C4}
#save{right:12px;background:rgba(78,161,255,.9);border-color:rgba(78,161,255,.9);
  color:#06121f;font-weight:600;cursor:pointer}
#share{right:12px;bottom:62px;background:rgba(10,16,26,.86);cursor:pointer}
#save[disabled],#share[disabled]{opacity:.6}
#link{position:fixed;left:12px;right:12px;bottom:162px;z-index:9;display:none;
  padding:10px 12px;border-radius:12px;background:rgba(10,16,26,.94);
  border:1px solid rgba(96,165,250,.34);color:#E9F0F8;
  font:12px/1.5 -apple-system,system-ui,sans-serif;word-break:break-all}
#link b{color:#9CC6FF}
#link button{margin-top:6px;padding:5px 10px;border-radius:999px;
  border:1px solid rgba(96,165,250,.4);background:rgba(59,130,246,.16);
  color:#9CC6FF;font:12px/1 -apple-system,system-ui,sans-serif}
</style></head><body>
<div id="box"></div>
<a id="back" href="__BACK__">‹ 返回</a>
<a id="replay" href="/app/replay?aid=__AID__">回放视频</a>
<a id="panel" href="/app/overlay?aid=__AID__">数据面板</a>
<div id="link"></div>
<button id="share" type="button">分享链接</button>
<button id="save" type="button">存成图片</button>
<script>
(function(){
  var W = 1080, box = document.getElementById('box');
  var f = document.createElement('iframe');
  f.setAttribute('scrolling', 'no');
  f.setAttribute('referrerpolicy', 'same-origin');
  f.src = '/app/act?aid=__AID__&raw=1';
  box.appendChild(f);
  function fit(){
    // 卡片版心可能比 1080 略宽（.page 的左右留白不在 box-sizing 里），
    // 用子页上报的真实宽度定画布，否则右侧会被裁掉一条。
    var cw = parseFloat(f.getAttribute('data-w') || '0') || W;
    f.style.width = cw + 'px';
    var s = Math.min(1, (document.documentElement.clientWidth || W) / cw);
    f.style.transform = 'scale(' + s + ')';
    var h = parseFloat(f.getAttribute('data-h') || '0') || 2250;
    box.style.height = Math.ceil(h * s) + 'px';
  }
  window.addEventListener('resize', fit);
  window.addEventListener('message', function(e){
    var d = (e && e.data) || {};
    var h = parseFloat(d.h), w = parseFloat(d.w);
    if (h > 100) { f.setAttribute('data-h', String(h)); }
    if (w > 100) { f.setAttribute('data-w', String(w)); }
    if (h > 100 || w > 100) { fit(); }
  });
  fit();

  // 每块内容外面那圈 1px 描边，只在这张网页上收起来。
  //
  // 手机上看到的是缩到 390 宽的缩略图，1px 在那儿就是一丝发丝线；网页版是
  // 把 1080 宽的整页直接铺在屏幕上，同一圈线被画实了，就成了「每块一个框」。
  // 直接改 actcard.py 会把 App 出图也一起改掉，所以这里只注入一条**显示用**
  // 样式；出图前摘掉（见 shoot），存图/分享出来的 PNG 和手机版一模一样。
  var plainEl = null;
  function applyPlain(){
    var doc = f.contentDocument;
    if (!doc || !doc.head || plainEl) return;
    plainEl = doc.createElement('style');
    plainEl.id = 'web-plain';
    plainEl.textContent = '.hero,.card{border-color:transparent!important}';
    doc.head.appendChild(plainEl);
  }
  f.addEventListener('load', applyPlain);
  setTimeout(applyPlain, 60);

  // 存成图片：卡片是 HTML，网页版没有原生截屏，所以在浏览器里把这一页
  // 光栅化。html2canvas 本地托管（/app/static/），不走 CDN——出门在外
  // 网络不好时那一步最不该失败。
  var btn = document.getElementById('save');
  var btnShare = document.getElementById('share');
  var linkBox = document.getElementById('link');
  var fixEl = null;
  function unfix(){
    try { if (fixEl && fixEl.parentNode) fixEl.parentNode.removeChild(fixEl); }
    catch (e) {}
    fixEl = null;
    // 出图时摘掉的「去掉描边」样式，出完再挂回去（页面回到无框的显示态）
    try {
      var doc = f.contentDocument;
      if (plainEl && doc && doc.head && !plainEl.parentNode) {
        doc.head.appendChild(plainEl);
      }
    } catch (e) {}
  }
  function fail(msg){
    unfix();
    // 两个按钮都要解锁：以前只放开了「存成图片」，分享那一路出图失败后
    // 「分享链接」会一直停在「正在上传…」，只能整页刷新。
    btn.disabled = false;
    btn.textContent = '没出成图，重试';
    if (btnShare) { btnShare.disabled = false; btnShare.textContent = '分享链接'; }
    console.log('save png failed: ' + msg);
  }
  function esc(s){
    return String(s == null ? '' : s).replace(/[&<>"]/g, function(c){
      return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];
    });
  }
  // 服务端 share.MAX_BYTES = 2 MB，这里留 5% 余量：base64 之后还要再涨 1/3，
  // 而 app.py 的 _read_body 上限是 4 MB，两头都不能顶到线。
  var SHARE_MAX = 1900 * 1024;
  function grab(scale, cb){
    var doc = f.contentDocument, win = f.contentWindow;
    // 尺寸必须在**点下去这一刻**量 body，不能用 data-h：
    //   1. 卡片页报的是 documentElement.scrollHeight，它被 iframe 高度
    //      （2250）垫底，长得比内容大 → 图底部拖一大片黑；
    //   2. 同一张卡在不同字体下高度不一样，缓存一个数字必然对不上。
    var rect = doc.body.getBoundingClientRect();
    var cw = Math.max(1080, Math.round(rect.width));
    var ch = Math.max(600, Math.ceil(rect.height) + 2);
    var base = {
      backgroundColor: '#0F1319', scale: Math.max(0.3, scale),
      width: cw, height: ch,
      // 克隆视口比画布大一圈：小了会出现滚动条，那 15px 是从正文里挤出来的，
      // 标题会被挤到换行——图看着和页面上不一样就是这么来的。
      windowWidth: cw + 24, windowHeight: ch + 24,
      scrollX: 0, scrollY: 0, useCORS: true, logging: false
    };
    // html2canvas 1.4.1 在「border-radius + 1px 描边」上有个坑：它按**圆角
    // 半径**当描边厚度画，18px 圆角就变成 18px 粗环——每块卡片都像套了个框，
    // 和手机上（WebView 直接 draw，只有一根发丝线）完全不是一张图。
    // foreignObject 模式把渲染交还给浏览器，像素级一致；但 iOS 上它偶尔不出图
    // （不报错、promise 也不落），所以带超时 + 空图检测，失败退回普通模式，
    // 并且**先把描边隐掉**——宁可少一根发丝线，也不要那一圈粗框。
    function fallback(){
      var hide = doc.createElement('style');
      hide.id = 'h2c-nobd';
      hide.textContent = '.hero,.card{border-color:transparent!important}';
      doc.head.appendChild(hide);
      win.html2canvas(doc.body, base).then(function(canvas){
        try { doc.head.removeChild(hide); } catch (e) {}
        canvas.toBlob(function(blob){ cb(blob); }, 'image/png');
      }).catch(function(e){ fail(e && e.message); });
    }
    var settled = false;
    var timer = setTimeout(function(){
      if (settled) return;
      settled = true;
      fallback();
    }, 12000);
    var opt = Object.assign({}, base, {foreignObjectRendering: true});
    win.html2canvas(doc.body, opt).then(function(canvas){
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      canvas.toBlob(function(blob){
        // 空图（foreignObject 在 iOS 上失败时就是这样）就别传了，走兜底
        if (!blob || blob.size < 40000) return fallback();
        cb(blob);
      }, 'image/png');
    }).catch(function(){
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      fallback();
    });
  }
  function shoot(mode){
    var doc = f.contentDocument;
    if (!doc || !doc.body) return fail('no body');
    // html2canvas 不支持 `background-clip:text`，大数字（距离/配速）那两格
    // 会被画成一块渐变糊，字看不清。出图前临时换成实色，出完就摘掉。
    var fix = doc.createElement('style');
    fix.id = 'h2c-fix';
    fix.textContent = '.hval{background:none!important;' +
      '-webkit-text-fill-color:currentColor!important;color:#F2F7FF!important}' +
      'html,body{overflow:hidden!important;' +
      // iOS 的字体自动放大（font boosting）会作用在 html2canvas 的克隆
      // 文档上（它没有 viewport meta），文字被放大后标题就换行。
      '-webkit-text-size-adjust:100%!important;text-size-adjust:100%!important}';
    doc.head.appendChild(fix);
    fixEl = fix;
    // 出图要的是「手机版那张图」：把显示用的无框样式摘下来，原始描边回来。
    try {
      if (plainEl && plainEl.parentNode) plainEl.parentNode.removeChild(plainEl);
    } catch (e) {}

    function save(blob){
      var name = 'runnercoach-__AID__.png';
      var file = null;
      try { file = new File([blob], name, {type: 'image/png'}); } catch (e) {}
      // iOS 上 `a[download]` 只会在新标签里打开图片，用户要再长按一次才能
      // 存进相册；能走系统分享就直接走，「存储图像」一步到位。
      if (file && navigator.canShare && navigator.canShare({files: [file]})) {
        navigator.share({files: [file]}).then(function(){
          btn.disabled = false; btn.textContent = '存成图片';
        }).catch(function(){ dl(blob, name); });
        return;
      }
      dl(blob, name);
    }

    if (mode === 'share') {
      // 分享走 **1 倍**：1080 宽的 PNG 已经够清楚，2 倍图 base64 后能到 5 MB，
      // 服务端 2 MB 直接拒。卡片里带底图时 1 倍也可能超，那就按 0.8 / 0.65 /
      // 0.5 逐档缩——「图小一点」远好过「上传失败」。
      var tries = [1, 0.8, 0.65, 0.5], i = 0;
      (function next(){
        grab(tries[i], function(blob){
          if (!blob) return fail('blob');
          if (blob.size > SHARE_MAX && i + 1 < tries.length) { i++; return next(); }
          if (blob.size > SHARE_MAX) return fail('图太大');
          upload(blob);
        });
      })();
      return;
    }
    // 存图按比例降采样：1080×2600 两倍图是 2160×5200，iPhone 上会占掉
    // 一百多 MB 内存，出图反而更容易失败。
    var rect = doc.body.getBoundingClientRect();
    var cw = Math.max(1080, Math.round(rect.width));
    var ch = Math.max(600, Math.ceil(rect.height) + 2);
    grab(Math.min(2, 2400 / cw, 5200 / ch), function(blob){
      if (!blob) return fail('blob');
      save(blob);
    });
  }
  function upload(blob){
    var rd = new FileReader();
    rd.onerror = function(){
      fail('read');
      showLink('<b>这张图没读出来</b>，再点一次');
    };
    rd.onload = function(){
      fetch('/api/v1/share', {
        method: 'POST', credentials: 'same-origin',
        headers: {'Content-Type': 'application/json',
                  'Accept': 'application/json'},
        body: JSON.stringify({aid: '__AID__', png: rd.result})
      }).then(function(r){
        // 不直接 r.json()：网关把这条路径兜成落地页时会返回 200 + HTML，
        // 解析失败被 catch 成「网络问题」，真正的原因就再也看不见了。
        return r.text().then(function(t){
          var j = null;
          try { j = JSON.parse(t); } catch (e) {}
          if (j) return j;
          throw new Error('HTTP ' + r.status);
        });
      }).then(function(j){
        unfix();
        btnShare.disabled = false; btnShare.textContent = '分享链接';
        if (!j || !j.ok) {
          var why = j && j.error ? String(j.error) : '';
          if (j && j.login) why = '登录已过期，刷新页面重进';
          showLink('<b>没建成</b> ' + esc(why));
          return;
        }
        var url = location.origin + j.url;
        showLink('<b>链接好了</b>，谁点都能看这张图：<br>' + esc(url) +
                 '<br><button type="button" id="copylink">复制链接</button>');
        var cp = document.getElementById('copylink');
        if (cp) cp.onclick = function(){
          try { navigator.clipboard.writeText(url); cp.textContent = '已复制'; }
          catch (e) { cp.textContent = '长按上面的链接复制'; }
        };
      }).catch(function(e){
        unfix(); btnShare.disabled = false; btnShare.textContent = '分享链接';
        showLink('<b>上传失败</b>（' + esc(e && e.message || '网络中断') +
                 '），检查网络再试');
      });
    };
    rd.readAsDataURL(blob);
  }
  function showLink(html){
    linkBox.innerHTML = html;
    linkBox.style.display = 'block';
  }
  function dl(blob, name){
    unfix();
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href = url; a.download = name;
    document.body.appendChild(a); a.click();
    setTimeout(function(){ URL.revokeObjectURL(url); a.remove(); }, 4000);
    btn.disabled = false; btn.textContent = '存成图片';
  }
  function start(mode){
    var doc = f.contentDocument, win = f.contentWindow;
    if (!win) return fail('no frame');
    if (win.html2canvas) return shoot(mode);
    var s = doc.createElement('script');
    s.src = '/app/static/html2canvas.min.js';
    s.onload = function(){ shoot(mode); };
    s.onerror = function(){ fail('script'); };
    doc.head.appendChild(s);
  }
  btn.addEventListener('click', function(){
    if (btn.disabled) return;
    btn.disabled = true; btn.textContent = '正在出图…';
    start('save');
  });
  btnShare.addEventListener('click', function(){
    if (btnShare.disabled) return;
    btnShare.disabled = true; btnShare.textContent = '正在上传…';
    start('share');
  });
})();
</script></body></html>"""


def _overlay_page(handler, me, qs: dict) -> None:
    """视频数据面板（网页版）。和 `/app/replay` 一样是独立产物页。

    编码同样在浏览器里做（WebCodecs），服务器只算一份 JSON 内联进去。
    """
    uid = int(me["user_id"])
    aid = (qs.get("aid") or [""])[0].strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{3,40}", aid or ""):
        return _send_html(handler, _error_page("活动编号不对", 400), 400)
    clip = (qs.get("clip") or [""])[0].strip()
    html = _render(uid, "overlay", {
        "aid": [aid],
        "clip": [clip],
        "back": ["/app/act?aid=" + urllib.parse.quote(aid)],
    })
    _send_html(handler, html)


def _replay_page(handler, me, qs: dict) -> None:
    """轨迹回放（网页版）。整页自己管布局，不套 `_shell`。

    和 `/app/act` 一样是独立产物页：canvas 固定 1080×1920，套外壳会挤出横向
    滚动条；「返回 / 存视频」两个按钮由 `motion.web_player` 注入。

    **视频不在服务器生成**。页面里跑 WebCodecs 逐帧编码，成片直接从浏览器
    下载，所以这条路由的耗时只有「取一次底图 + 拼一页 HTML」，和看一张图
    差不多。`docs/服务端架构方案.md` 里那条「视频单并发串行队列、约 30 个/天」
    不再需要——那是把编码放在服务器上的代价，挪回设备就消失了。
    """
    uid = int(me["user_id"])
    aid = (qs.get("aid") or [""])[0].strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{3,40}", aid or ""):
        return _send_html(handler, _error_page("活动编号不对", 400), 400)
    html = _render(uid, "replay", {
        "aid": [aid],
        "fps": qs.get("fps") or ["30"],
        "dur": qs.get("dur") or ["30"],
        "back": ["/app/act?aid=" + urllib.parse.quote(aid)],
        # 「＋ 素材」→ 素材库；加完点返回回到**这一页**（带上 fps/dur，
        # 不然用户调好的时长会丢），页面是服务端渲染的，回来就有新素材。
        "clips": ["/app/clips?next=" + urllib.parse.quote(
            "/app/replay?aid=" + aid, safe="")],
    })
    if "页面渲染失败" in html or "页面渲染超时" in html:
        # 把子进程的原始报错换成用户能照着做的下一步。子进程只有一句
        # `SystemExit`，原样抛出来就是「页面渲染失败：replay: 轨迹点太少」。
        for bad, msg in (
                ("室内跑", "这次活动没有 GPS 轨迹（室内跑），做不了回放"),
                ("轨迹点太少", "这次活动的轨迹点太少，做不了回放"),
                ("明细还没缓存", "这条活动的明细还没取到：先去「我的 → 立即同步」再回来"),
                ("库里没有这条活动", "服务器上没有这条活动，先去「我的 → 立即同步」"),
        ):
            if bad in html:
                return _send_html(handler, _error_page(msg))
        return _send_html(handler, html)
    # 素材地址的 `/data/` → `/app/data/` 由 `motion.web_player` 在拼外壳时换，
    # 这里不再二次替换（两处改同一个字符串，迟早有一处漏掉）。
    _send_html(handler, html)


_CLIPS_CSS = """
.clhint{margin:0 0 12px;font-size:12px;line-height:1.7;color:var(--ink-3)}
.cladd{display:flex;align-items:center;justify-content:center;gap:6px;min-height:48px;
  border-radius:14px;background:var(--brand);color:var(--ink-inv);font-size:14px;
  font-weight:600;cursor:pointer;user-select:none}
.cladd:active{opacity:.86}
.clprog{margin-top:12px;font-size:12px;color:var(--ink-3)}
.clprog .bar{height:6px;margin-top:6px;border-radius:999px;background:var(--surface-2);
  overflow:hidden}
.clprog .bar i{display:block;height:100%;width:0;background:var(--brand);
  transition:width .15s ease}
.clthumb{flex:0 0 auto;width:44px;height:44px;border-radius:10px;overflow:hidden;
  background:var(--surface-2);display:flex;align-items:center;justify-content:center;
  font-size:15px;color:var(--ink-3)}
.clthumb img,.clthumb video{width:100%;height:100%;object-fit:cover;display:block}
.row .t{flex:1 1 auto;min-width:0}
.row .t b{display:block;font-size:13px;font-weight:600;color:var(--ink);
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.row .t small{display:block;margin-top:2px;font-size:11px;color:var(--ink-3)}
.row .t small.clwarn{color:var(--warn)}
.cldel{flex:0 0 auto;background:none;border:0;color:var(--warn);font-size:12px;
  padding:8px 0 8px 8px;cursor:pointer}
.cldel[disabled]{opacity:.5}
.clnone{padding:16px 4px;text-align:center;font-size:12px;line-height:1.9;
  color:var(--ink-3)}
"""

_CLIPS_JS = r"""
(function () {
  // 拍摄时间在本机时区渲染：服务器可能是 UTC，写死在服务端会整体差 8 小时。
  function pad(n) { return (n < 10 ? '0' : '') + n; }
  [].forEach.call(document.querySelectorAll('.clwhen[data-t]'), function (el) {
    var t = +el.getAttribute('data-t');
    if (!t) return;
    var d = new Date(t);
    el.textContent = (d.getMonth() + 1) + '-' + pad(d.getDate()) + ' ' +
      pad(d.getHours()) + ':' + pad(d.getMinutes()) + ' 拍';
  });

  var inp = document.getElementById('clf');
  var box = document.getElementById('clprog');
  var txt = box ? box.querySelector('span') : null;
  var bar = box ? box.querySelector('i') : null;
  var busy = false;

  function put(file, onp) {
    return new Promise(function (res, rej) {
      var x = new XMLHttpRequest();
      // raw body + query：服务端不用解析 multipart（标准库里没有解析器）。
      // `taken` 是 File.lastModified，EXIF 被剥掉时这是最后一个大致正确的锚点。
      x.open('POST', '/app/upload/clip?name=' + encodeURIComponent(file.name) +
        '&taken=' + (file.lastModified || 0));
      x.setRequestHeader('Content-Type', file.type || 'application/octet-stream');
      x.upload.onprogress = function (e) {
        if (e.lengthComputable && onp) onp(e.loaded / e.total);
      };
      x.onload = function () {
        var j = null;
        try { j = JSON.parse(x.responseText); } catch (e) {}
        if (j) res(j); else rej(new Error('服务器回了 ' + x.status));
      };
      x.onerror = function () { rej(new Error('网络断了，换个网络再试')); };
      x.send(file);
    });
  }

  // ── 上传前压缩 ─────────────────────────────────────────────────
  // 回放里视频最多画到 840×780（`motion.preSize` 的 k），4K 源等于把 9 倍的
  // 像素搬上服务器：传得慢、占磁盘、解码还卡。这里在浏览器里先降到长边
  // 1280 / 30fps，一段 4K 1 分钟约 300MB → 20MB 上下。
  // 顺带把 iPhone 的 HEVC 转成 H.264，同一条片子换到 Chrome 也能放了。
  var V_LONG = 1280, V_FPS = 30, V_BPS = 2800000;
  var V_SKIP = 3 * 1024 * 1024;      // 本来就小于这个体积，压了也差不离

  function even(n) { return Math.max(2, Math.round(n / 2) * 2); }

  // ftyp/moov 里的编码标记：iPhone 的 moov 常写在文件末尾，所以头尾都扫。
  async function probeCodec(file) {
    var CH = 1 << 20;
    var head = new Uint8Array(await file.slice(0, CH).arrayBuffer());
    var tail = file.size > CH
      ? new Uint8Array(await file.slice(file.size - CH).arrayBuffer())
      : new Uint8Array(0);
    function has(u8, s) {
      for (var i = 0; i + s.length <= u8.length; i++) {
        var k = 0;
        while (k < s.length && u8[i + k] === s.charCodeAt(k)) k++;
        if (k === s.length) return true;
      }
      return false;
    }
    var h = has(head, 'hvc1') || has(head, 'hev1');
    if (!h) h = has(tail, 'hvc1') || has(tail, 'hev1');
    return { hevc: h };
  }

  function loadMeta(file) {
    var url = URL.createObjectURL(file);
    var v = document.createElement('video');
    v.src = url; v.muted = true; v.playsInline = true; v.preload = 'auto';
    return new Promise(function (res, rej) {
      var done = false;
      var tm = setTimeout(function () { no('读元数据超时'); }, 10000);
      function ok() { if (done) return; done = true; clearTimeout(tm); res({ v: v, url: url }); }
      function no(m) {
        if (done) return;
        done = true; clearTimeout(tm); URL.revokeObjectURL(url);
        rej(new Error(m || '这个浏览器解不了这段视频'));
      }
      v.onloadedmetadata = function () {
        // iOS 上元数据到了尺寸也可能是 0，等到 loadeddata 更稳
        if (v.videoWidth) ok(); else v.onloadeddata = ok;
      };
      v.onerror = function () { no('这个浏览器解不了这段视频'); };
    });
  }

  async function shrink(file, onp, note) {
    var info = await loadMeta(file);
    var v = info.v;
    var W0 = v.videoWidth, H0 = v.videoHeight;
    if (!W0 || !H0) { URL.revokeObjectURL(info.url); throw new Error('读不到画面尺寸'); }
    var k = Math.min(1, V_LONG / Math.max(W0, H0));
    var w = even(W0 * k), h = even(H0 * k);

    var mod;
    try { mod = await import('/app/static/mp4-muxer.mjs'); }
    catch (e) { URL.revokeObjectURL(info.url); throw new Error('压缩组件没加载成功'); }

    var codec = null, cands = ['avc1.4D0028', 'avc1.640028', 'avc1.42E01E'];
    for (var i = 0; i < cands.length && !codec; i++) {
      try {
        var r = await VideoEncoder.isConfigSupported(
          { codec: cands[i], width: w, height: h, bitrate: V_BPS, framerate: V_FPS });
        if (r && r.supported) codec = cands[i];
      } catch (e) { /* 这个档不支持，试下一个 */ }
    }
    if (!codec) { URL.revokeObjectURL(info.url); throw new Error('这台设备没有 H.264 编码器'); }

    var cv = document.createElement('canvas');
    cv.width = w; cv.height = h;
    var cx = cv.getContext('2d', { alpha: false });
    var target = new mod.ArrayBufferTarget();
    var muxer = new mod.Muxer({
      target: target, fastStart: 'in-memory',
      video: { codec: 'avc', width: w, height: h, frameRate: V_FPS }
    });
    var bad = null;
    var enc = new VideoEncoder({
      output: function (c, m) {
        try { muxer.addVideoChunk(c, m); } catch (e) { bad = bad || e; }
      },
      error: function (e) { bad = bad || e; }
    });
    enc.configure({ codec: codec, width: w, height: h, bitrate: V_BPS, framerate: V_FPS });

    var dur = (isFinite(v.duration) && v.duration > 0) ? v.duration : 0;
    var lastUs = -1, baseUs = -1, n = 0, stopped = false, src = 'rVFC';

    function onFrame(now, meta) {
      if (stopped || bad) return;
      try { v.requestVideoFrameCallback(onFrame); } catch (e) { stopped = true; }
      var mt = (meta && typeof meta.mediaTime === 'number') ? meta.mediaTime : v.currentTime;
      var tUs = Math.round(mt * 1e6);
      if (baseUs < 0) baseUs = tUs;
      // 按目标帧率抽：60fps 的源不必每帧都编码，30fps 已经比卡片大得多
      if (lastUs >= 0 && tUs - lastUs < (1e6 / V_FPS) * 0.8) return;
      // 编码器积压就丢掉这一帧：宁可少一帧，也别把内存顶爆
      if (enc.encodeQueueSize > 8) return;
      try { cx.drawImage(v, 0, 0, w, h); } catch (e) { return; }
      var fr = new VideoFrame(cv, {
        timestamp: Math.max(0, tUs - baseUs),
        duration: Math.round(1e6 / V_FPS)
      });
      enc.encode(fr, { keyFrame: n % (V_FPS * 2) === 0 });
      fr.close();                        // 不 close 就是漏 GPU 内存
      lastUs = tUs; n++;
      if (onp && dur) onp(Math.min(0.99, mt / dur), dur);
      if (note && document.hidden) note('压缩时请留在本页');
    }

    // 播一遍抽帧，不做逐帧 seek：4K 随机 seek 每次都要从关键帧重解，
    // 手机上一帧几十毫秒，一分钟的片子要等十几分钟。播一遍只花视频时长。
    v.requestVideoFrameCallback(onFrame);
    await new Promise(function (res) {
      var guard = setTimeout(res, Math.max(30000, (dur || 120) * 1000 + 20000));
      v.onended = function () { clearTimeout(guard); res(); };
      var p = v.play();
      if (p && p.catch) p.catch(function () {
        clearTimeout(guard);
        bad = bad || new Error('浏览器不允许自动播放');
        res();
      });
    });
    stopped = true;
    try { v.pause(); } catch (e) {}

    try { await enc.flush(); } catch (e) { bad = bad || e; }
    try { enc.close(); } catch (e) {}
    URL.revokeObjectURL(info.url);
    if (bad) throw bad;
    if (!n) throw new Error('没抽到画面');
    muxer.finalize();
    return new File([target.buffer],
      (file.name || 'clip').replace(/\.[^.]+$/, '') + '.mp4',
      { type: 'video/mp4', lastModified: file.lastModified || Date.now() });
  }

  // 返回 { f, msg }：f 是要上传的文件（可能已压缩），msg 是给用户的一句话。
  async function prepare(f, onp, note) {
    if (!/^video\//.test(f.type || '')) return { f: f, msg: '' };
    if (f.size <= V_SKIP) return { f: f, msg: '' };
    if (typeof VideoEncoder === 'undefined' ||
        typeof HTMLVideoElement.prototype.requestVideoFrameCallback !== 'function') {
      return { f: f, msg: '' };          // 微信/老浏览器：原样传
    }
    var c = null;
    try { c = await probeCodec(f); } catch (e) { c = null; }
    if (c && c.hevc) {
      var pv = document.createElement('video');
      var can = pv.canPlayType('video/mp4; codecs="hvc1"') ||
                pv.canPlayType('video/mp4; codecs="hev1"');
      // Chrome 根本解不了 HEVC，等它跑完只会白等：直接原样传，让服务器提示
      if (!can) return { f: f, msg: '这段是 HEVC 编码，这个浏览器解不了，用 Safari 打开就能压缩' };
    }
    try {
      var out = await shrink(f, onp, note);
      if (out && out.size && out.size < f.size) return { f: out, msg: '' };
      return { f: f, msg: '' };
    } catch (e) {
      return { f: f, msg: '没能压缩（' + (e.message || e) + '），传的是原文件' };
    }
  }

  if (inp) {
    inp.addEventListener('change', async function () {
      if (busy) return;
      var files = Array.prototype.slice.call(inp.files || []);
      inp.value = '';            // 让「再选同一个文件」也能触发 change
      if (!files.length) return;
      busy = true;
      if (box) box.hidden = false;
      var bad = [];
      for (var i = 0; i < files.length; i++) {
        var f = files[i];
        var head = '正在处理 ' + (i + 1) + '/' + files.length + '：';
        if (txt) txt.textContent = head + f.name;
        if (bar) bar.style.width = '0%';
        try {
          var p = await prepare(f, function (frac, dur) {
            if (bar) bar.style.width = Math.round(frac * 100) + '%';
            if (txt) txt.textContent = head + f.name + ' · 压缩中 ' +
              Math.round(frac * 100) + '%（约 ' + Math.round((dur || 0) * frac) + '/' +
              Math.round(dur || 0) + ' 秒）';
          }, function (m) { if (txt) txt.textContent = m; });
          if (p.f !== f) {
            // 压缩结果落在内存里，不写临时文件；上传走同一个 XHR
            if (txt) txt.textContent = head + f.name + ' · 已压到 ' +
              (p.f.size / 1048576).toFixed(1) + ' MB，上传中';
          }
          f = p.f;
          if (p.msg) bad.push(files[i].name + '：' + p.msg);
          if (txt) txt.textContent = head + f.name;
          if (bar) bar.style.width = '0%';
          var r = await put(f, function (v) {
            if (bar) bar.style.width = Math.round(v * 100) + '%';
          });
          if (!r.ok) bad.push(files[i].name + '：' + (r.error || '没成功'));
          else if (r.warn) bad.push(files[i].name + '：' + r.warn);
        } catch (e) {
          bad.push(files[i].name + '：' + (e.message || '上传失败'));
        }
      }
      busy = false;
      if (bad.length) {
        if (txt) txt.textContent = bad.length + ' 个没加上';
        alert(bad.join('\n'));
      }
      location.reload();
    });
  }

  [].forEach.call(document.querySelectorAll('.cldel'), function (b) {
    b.addEventListener('click', async function () {
      var id = b.getAttribute('data-id');
      var name = b.getAttribute('data-name') || '这项素材';
      if (!confirm('删掉「' + name + '」？回放里就不会再出现它。')) return;
      b.disabled = true;
      try {
        var r = await fetch('/app/clips/del', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ ids: [id] })
        });
        var j = null;
        try { j = await r.json(); } catch (e) {}
        if (j && j.ok) { location.reload(); return; }
        alert((j && j.error) || '删除失败');
      } catch (e) {
        alert('删除失败：' + (e.message || '网络断了'));
      }
      b.disabled = false;
    });
  });
})();
"""


def _clips_page(handler, me, qs: dict) -> None:
    """回放素材库（网页版）：加照片/视频 → 自动挂到轨迹上 → 回放里插播。

    和 App 的「回放素材」是同一份数据（`data/clips.json` + `data/media/`）、
    同一套登记逻辑（`appapi.clips_upload` → `clips_add`），差别只有素材怎么
    进来：App 走相册选择器 + 原生拷贝，网页走 `<input type=file>` + 上传。
    **网页版不做视频裁剪**（要裁几秒在 App 里做），整段插入——所以文案里
    不抄 App 的「能裁几秒」，那是这台设备上做不到的事。
    """
    uid = int(me["user_id"])
    nxt = str((qs.get("next") or [""])[0] or "").strip()
    if not (nxt == "/app" or nxt.startswith("/app/")):
        nxt = "/app"
    out = _api_call(uid, "clips", {"act": "list"}, timeout=60)
    items = out.get("items") or []

    rows = []
    for it in items:
        cid = str(it.get("id") or "")
        fp = str(it.get("path") or "").replace("\\", "/")
        fn = fp.rsplit("/", 1)[-1]
        kind = str(it.get("kind") or "video")
        name = str(it.get("name") or fn)
        exists = bool(it.get("exists"))
        t = int(it.get("t_utc") or 0)
        dur = float(it.get("dur") or 0)
        if not exists:
            thumb = '<span>?</span>'
        elif kind == "image":
            thumb = f'<img src="/app/data/media/{H.escape(fn)}" alt="" loading="lazy">'
        else:
            # `#t=0.1` 让移动端（尤其 iOS）先解出第一帧当缩略图，
            # 不然列表里是一整排黑框——用户会以为文件坏了。
            thumb = (f'<video src="/app/data/media/{H.escape(fn)}#t=0.1" '
                     f'preload="metadata" muted playsinline></video>')
        if kind == "image":
            meta = "照片"
        else:
            meta = f"视频 · {dur:.0f} 秒" if dur else "视频"
        if t:
            when = f'<small class="clwhen" data-t="{t}"></small>'
        elif not exists:
            when = '<small class="clwarn">文件已丢失，删掉重新添加</small>'
        else:
            when = '<small class="clwarn">没有拍摄时间，按数量均匀铺在活动里</small>'
        if it.get("web", False) and exists:
            # 网页上传的副本只留 8 小时（`mediaclean.HOURS`）。不说清楚的话，
            # 第二天回来发现素材没了会以为是丢数据——这比省磁盘重要。
            left = MC.HOURS - (time.time() - float(it.get("web_ts") or 0)) / 3600
            left = max(0.0, min(MC.HOURS, left))
            tip = (f"网页上传 · 约 {left:.0f} 小时后自动删除"
                   if left >= 1 else "网页上传 · 即将自动删除")
            when += f'<small class="clwarn">{tip}</small>'
        rows.append(
            f'<div class="row"><div class="clthumb">{thumb}</div>'
            f'<div class="t"><b>{H.escape(name)}</b><small>{meta}</small>{when}</div>'
            f'<button class="cldel" type="button" data-id="{H.escape(cid)}"'
            f' data-name="{H.escape(name)}">删</button></div>')

    body = f"""<main><div class="card"><h3>添加素材</h3>
<p class="clhint">照片直接插到回放里对应的位置；视频整段插入（要裁几秒得在 App 里做）。
大视频会先在本机压到 1280 宽再传，压缩大概要花一段视频的时长——这比传原片快得多。
插入位置取文件里的拍摄时间；没有时间信息就按数量均匀铺在整段活动里。</p>
<p class="clhint">网页上传的是<b>临时副本</b>：{MC.HOURS:g} 小时后自动删除，
手机相册里的原件不受影响。要长期保留的素材，在 App 里从相册导入。</p>
<label class="cladd">＋ 加照片 / 视频
<input id="clf" type="file" accept="image/*,video/*" multiple hidden></label>
<div id="clprog" class="clprog" hidden><span></span><div class="bar"><i></i></div></div>
</div>
<div class="card"><h3>已添加 {len(items)} 项</h3>
{''.join(rows) if rows else '<div class="clnone">还没有素材。点上面那一行加照片或视频。</div>'}
</div></main><script>{_CLIPS_JS}</script>"""
    page = _U().page(
        "回放", "回放素材", "照片和视频按拍摄时间插到轨迹的对应位置",
        body, back=("返回", nxt), css=_CLIPS_CSS,
        foot=f"网页上传的素材 {MC.HOURS:g} 小时后自动删除；"
             "App 从相册导入的素材不会删，只有你自己能删。")
    _send_html(handler, _shell(page, "/app/history"))


def _diag_post(handler, me) -> None:
    """收页面的体检报告，落进 journal（`print` 到 stderr）。

    只写日志、不落盘、不进库：这是一次性的排查线索，不是业务数据。
    体积夹在 2 KB——页面自己只报十几个字段，报大了就是被人乱打。
    """
    try:
        body = handler._read_body() or {}
    except Exception:                     # noqa: BLE001
        body = {}
    if not isinstance(body, dict):
        body = {"raw": str(body)[:200]}
    try:
        line = json.dumps(body, ensure_ascii=False)[:2000]
    except (TypeError, ValueError):
        line = str(body)[:2000]
    # `DIAG` 前缀便于 grep：journalctl -u runnercoach | grep DIAG
    # `me` 是 `sqlite3.Row`，**没有 `.get()`**——之前写成 `me.get("user_id")`
    # 直接 AttributeError → 500，页面照发、日志一条没有，等于通道是哑的
    # （2026-11-28 排查「回放黑屏」时踩到，白丢了三轮真机数据）。
    print("DIAG uid=%s %s" % (me["user_id"], line),
          file=sys.stderr, flush=True)
    _json(handler, {"ok": True})


def _clips_del_post(handler, me) -> None:
    """删素材。列表里的「删」只删一条，接口按批量收——和 App 同一套。"""
    try:
        body = handler._read_body() or {}
    except Exception:                     # noqa: BLE001 - 体坏了按空处理
        body = {}
    ids = body.get("ids") or []
    out = _api_call(int(me["user_id"]), "clips",
                    {"act": "remove", "ids": ids}, timeout=60)
    _json(handler, out, 200 if out.get("ok") else 400)



_STATIC_TYPES = {".js": "application/javascript; charset=utf-8",
                 # 回放页的 mp4 封装器是 ESM（`import(...)` 按需加载）。
                 # 少了这条浏览器会以「MIME 不对」拒绝执行模块，
                 # 表现成「点了存视频没反应」。
                 ".mjs": "application/javascript; charset=utf-8",
                 ".css": "text/css; charset=utf-8",
                 ".png": "image/png", ".svg": "image/svg+xml"}

_MEDIA_TYPES = {".mp4": "video/mp4", ".m4v": "video/x-m4v",
                ".mov": "video/quicktime", ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg", ".png": "image/png",
                ".webp": "image/webp"}


def _static(handler, name: str) -> None:
    """网页版自己的静态资源（目前只有出图用的 html2canvas）。

    不走 CDN：用户在弱网或墙外 CDN 被拦时，出图这一步最不该失败。
    文件名白名单，不允许带路径分隔符。
    """
    name = urllib.parse.unquote(name or "")
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", name):
        return _send_html(handler, _error_page("没有这个文件", 404), 404)
    path = WEB_DIR / "static" / name
    ctype = _STATIC_TYPES.get(path.suffix.lower())
    if not path.is_file() or not ctype:
        return _send_html(handler, _error_page("没有这个文件", 404), 404)
    st = path.stat()
    raw = path.read_bytes()
    # 这几个文件一天才变一次，压缩结果按 (mtime, size) 缓存：
    # `html2canvas.min.js` 200KB 每次现场压约 3ms，没必要反复付。
    key = str(path)
    hit = _GZIP_CACHE.get(key)
    if hit and hit[0] == int(st.st_mtime) and hit[1] == st.st_size:
        gz = hit[2]
    else:
        gz = _gzip(raw)
        _GZIP_CACHE[key] = (int(st.st_mtime), st.st_size, gz)
    body = gz if (len(gz) < len(raw) and _accepts_gzip(handler)) else raw
    handler.send_response(200)
    handler.send_header("Content-Type", ctype)
    handler.send_header("Content-Length", str(len(body)))
    if body is gz:
        handler.send_header("Content-Encoding", "gzip")
        handler.send_header("Vary", "Accept-Encoding")
    # 文件名带版本号才改，这里给一天：出图脚本不是热更新的东西。
    handler.send_header("Cache-Control", "public, max-age=86400")
    handler.send_header("Connection", "close")
    handler.end_headers()
    try:
        handler.wfile.write(body)
    except (BrokenPipeError, ConnectionResetError):
        pass


def _basemap(handler, me, name: str) -> None:
    """活动图用的底图切片：只从该用户自己的缓存目录取，文件名白名单校验。"""
    uid = int(me["user_id"])
    name = urllib.parse.unquote(name or "")
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,80}\.png", name):
        return _send_html(handler, _error_page("没有这张图", 404), 404)
    path = _home(uid) / "data" / "basemaps" / name
    if not path.is_file():
        # 足迹页的底图是服务端进程直接向高德要的（用该用户配的 Key），
        # 缓存落在服务自己的 data/basemaps 里，不在用户目录。
        path = APP_DIR / "data" / "basemaps" / name
    if not path.is_file():
        return _send_html(handler, _error_page("没有这张图", 404), 404)
    # `no-cache` + ETag：底图会重生成而文件名不变（见 `_send_file` 注释）。
    # 以前写死 `max-age=86400`，等于「一天内改了也不生效」。
    _send_file(handler, path, "image/png", cache="no-cache")


def _send_file(handler, path, ctype: str,
               cache: str = "private, max-age=3600",
               filename: str = "") -> None:
    """发送静态文件，支持 `Range` 与 `ETag`。

    回放里的素材视频必须能分段取：浏览器要拖进度条时只发 `bytes=0-`，
    不支持 Range 就只能整段下完才给播，点一下等十几秒。

    `cache` 交给调用方定：**底图必须回源校验**（`no-cache`）。底图文件名是
    「活动 + bounds」的 hash，bounds 不变名字就不变，而图会随高德瓦片更新、
    也会在第一次生成失败后重生成——给 `max-age` 的后果是浏览器一整天用着
    旧图/坏图，服务端日志里却什么异常都没有（2026-11-28 活动图底图「拿不
    回来」就是这么来的）。配上 ETag，命中时是 304，不比读本地贵。
    """
    try:
        st = path.stat()
    except OSError:
        return _send_html(handler, _error_page("没有这个文件", 404), 404)
    size = st.st_size
    etag = 'W/"%d-%d"' % (size, int(st.st_mtime))
    # `Range` 请求不参与 304：视频拖动时浏览器会带着上次的 ETag 再要片段，
    # 回 304 等于「这段不用发了」，播放器会直接卡住。
    if (handler.headers.get("If-None-Match") or "").strip() == etag \
            and not (handler.headers.get("Range") or "").strip():
        handler.send_response(304)
        handler.send_header("ETag", etag)
        handler.send_header("Cache-Control", cache)
        handler.send_header("Connection", "close")
        handler.end_headers()
        handler.close_connection = True
        return
    start, end, code = 0, size - 1, 200
    rng = (handler.headers.get("Range") or "").strip()
    if rng.startswith("bytes="):
        m = re.match(r"(\d*)-(\d*)$", rng[6:])
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                if m.group(2):
                    end = min(int(m.group(2)), size - 1)
            else:                      # `bytes=-500`：最后 500 字节
                start = max(0, size - int(m.group(2)))
            if start > end or start >= size:
                handler.send_response(416)
                handler.send_header("Content-Range", "bytes */%d" % size)
                handler.send_header("Content-Length", "0")
                handler.send_header("Connection", "close")
                handler.end_headers()
                handler.close_connection = True
                return
            code = 206
    n = end - start + 1
    handler.send_response(code)
    handler.send_header("Content-Type", ctype)
    handler.send_header("Content-Length", str(n))
    handler.send_header("Accept-Ranges", "bytes")
    handler.send_header("ETag", etag)
    handler.send_header("Cache-Control", cache)
    if filename:
        handler.send_header(
            "Content-Disposition",
            "attachment; filename=\"%s\"" % filename)
    if code == 206:
        handler.send_header("Content-Range",
                            "bytes %d-%d/%d" % (start, end, size))
    handler.send_header("Connection", "close")
    handler.end_headers()
    try:
        with path.open("rb") as f:
            f.seek(start)
            left = n
            while left > 0:
                chunk = f.read(min(65536, left))
                if not chunk:
                    break
                handler.wfile.write(chunk)
                left -= len(chunk)
    except (BrokenPipeError, ConnectionResetError):
        pass
    handler.close_connection = True


def _app_data(handler, me, rest: str) -> None:
    """回放页要的本机素材：`/data/media/x.mp4`、`/data/thumbs/x.jpg`。

    只放行三个子目录，整段路径必须匹配白名单——`..` 拼不进来。素材是用户
    自己设备上的照片/实况，网页版只读不写（上传通道在 App 里）。
    """
    uid = int(me["user_id"])
    rest = urllib.parse.unquote(rest or "")
    if not re.fullmatch(r"(basemaps|media|motion_cache|thumbs)/[A-Za-z0-9._-]{1,80}"
                        r"\.(mp4|m4v|mov|jpe?g|png|webp)", rest):
        return _send_html(handler, _error_page("没有这个文件", 404), 404)
    path = _home(uid) / "data" / rest
    ctype = _MEDIA_TYPES.get(path.suffix.lower())
    if not ctype or not path.is_file():
        return _send_html(handler, _error_page("没有这个文件", 404), 404)
    # 底图必须回源校验（会重生成、名字不变）；素材是用户自己的文件，缓存一小时
    # 省流量是合理的。
    _send_file(handler, path, ctype,
               cache="no-cache" if rest.startswith("basemaps/")
               else "private, max-age=3600")


def _connect_page(handler, me, qs: dict) -> None:
    U = _U()
    uid = int(me["user_id"])
    # 高驰连上之后只留 token（`data/coros_auth.json`），`web_creds` 里不再有它；
    # 展示用账号从那份 token 里读（和 `CorosCloud.load()` 同一个来源）。
    c_email = _coros_email(uid)
    msg = (qs.get("msg") or [""])[0]
    note = f'<div class="webbanner">{H.escape(msg)}</div>' if msg else ""
    if not _has_key(uid):
        # iPhone 用户既存不了密码也导不了登录态，先把这条路摆在最上面，
        # 别让他先填一遍密码再被中转/验证码拦住。
        note += ('<div class="webbanner">不想在这里存密码：用佳明官方 API 密钥，'
                 '只读、长期有效、不用登录。'
                 '<a href="/app/garmin-api">去配置</a></div>')
    # 佳明的状态改成看**登录态**：`web_creds` 里那行密码不再有入口去写，
    # 老用户留下的那行也不该再显示成「已连接」——它同步不了。
    _jwt = _jwt_exp(_home(uid) / "data" / "session.json")
    existing = ""
    if _jwt:
        try:
            _exp_txt = time.strftime("%m-%d %H:%M", time.localtime(_jwt))
        except (OverflowError, OSError, ValueError):
            _exp_txt = ""
        existing += ('<div class="webbanner">佳明登录态有效'
                     + (f'至 {_exp_txt}' if _exp_txt else "")
                     + '。<form method="post" action="/app/forget" '
                       'style="display:inline;margin-left:8px">'
                       '<input type="hidden" name="source" value="garmin">'
                       '<button class="btn" type="submit">断开</button></form></div>')
    if c_email:
        existing += ('<div class="webbanner">已连接 高驰 ' + H.escape(c_email)
                     + '。<form method="post" action="/app/forget" '
                       'style="display:inline;margin-left:8px">'
                       '<input type="hidden" name="source" value="coros">'
                       '<button class="btn" type="submit">删除</button></form></div>')
    # 以前这里还有一句「加入小组后队里开了『帮队友』的手机可以自动刷新登录」。
    # 那个流程要服务器把**账号密码**发给队友的设备代登录，而佳明的密码登录
    # 已经被强制人机验证挡死——承诺兑现不了，删掉。现在只有一条路：
    # 在浏览器登录一次，把登录态粘进来。
    body = (
        note + existing
        # 佳明**只留「浏览器登录」一条路**。以前这里还有邮箱 + 密码表单，
        # 但佳明的登录页强制人机验证，服务器和程序化请求都过不去——
        # 用户填完一遍、勾了同意、点了保存，得到的只是「已保存但同步失败」。
        + '<div class="card"><h3 style="margin:0 0 6px">佳明：在浏览器登录</h3>'
        '<p style="margin:0 0 8px;color:var(--muted);font-size:13px;line-height:1.7">'
        '佳明登录页有人机验证，程序里登不进去，所以登录这一步交给浏览器：'
        '在浏览器里登一次，把登录态复制过来。'
        '登录态几小时过期，过期后再导一次；不想反复导就用'
        '<a href="/app/garmin-api">官方 API 密钥</a>（只读、长期有效）。</p>'
        '<details class="webadv" open><summary>怎么拿到登录态</summary>'
        '<ol style="margin:6px 0 10px;padding-left:18px;color:var(--muted);'
        'font-size:13px;line-height:1.8">'
        '<li>电脑浏览器打开 <b>connect.garmin.cn</b> 并登录；</li>'
        '<li>按 F12 打开开发者工具 → Application / 存储 → Cookies → '
        '<b>https://connect.garmin.cn</b>；</li>'
        '<li>找到名字是 <b>JWT_WEB</b> 的那一行，复制它的「值」；</li>'
        '<li>粘到下面（只粘这一条就够，也可以粘整条 Cookie）。</li>'
        '</ol>'
        '<form class="webform" method="post" action="/app/import">'
        '<label>登录态</label>'
        '<textarea name="session" rows="4" '
        'placeholder="粘贴 JWT_WEB 的值（形如 xxx.yyy.zzz）"></textarea>'
        '<div class="webrow"><button class="btn primary" type="submit">登录并同步</button>'
        '<a class="btn" href="/app">取消</a></div></form></details></div>'
        + '<div class="card"><h3 style="margin:0 0 6px">高驰：账号密码</h3>'
        '<form class="webform" method="post" action="/app/connect">'
        '<input type="hidden" name="source" value="coros">'
        '<label>账号（邮箱）</label>'
        '<input type="email" name="email" autocomplete="username" '
        f'value="{H.escape(c_email)}" required>'
        '<label>密码</label>'
        '<input type="password" name="password" autocomplete="current-password" '
        'placeholder="只在这次登录时用" required>'
        '<div class="webrow"><button class="btn primary" type="submit">登录并同步</button>'
        '<a class="btn" href="/app">取消</a></div></form>'
        # 高驰是普通账密直连，登录成功后就只留 token —— 密码不落盘。
        # 以前这里存的是「加密后的密码」，每次同步都塞给子进程，没有必要。
        '<div class="webk">密码只用于这一次登录：服务器只保存高驰发的令牌'
        '（可续期，24 小时一换），不保存密码。想断开就去「删除」。</div></div>'
    )
    # 二级页必须有返回：这页从「我的」进来，只靠底栏的话用户找不到路。
    html = U.page("APP · 连接数据源", "连接数据源", "服务器代你同步", body,
                  U.chip("AES-GCM") + U.chip("可删除"),
                  back=("返回我的", "/app/me"),
                  foot="账密只用于同步，不用于其他用途；删除后立即失效。")
    _send_html(handler, _shell(html, "/app/me"))


_EVENT_CTYPE = {
    ".pdf": "application/pdf", ".png": "image/png",
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".txt": "text/plain; charset=utf-8", ".md": "text/plain; charset=utf-8",
    ".csv": "text/csv; charset=utf-8", ".gpx": "application/gpx+xml",
    ".ics": "text/calendar",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


def _event_file_get(handler, me, rel: str) -> None:
    """赛事附件的下载/预览。路径校验用 `eventact.attachment_path`（和 App 一份）。

    没有这条路由时，网页上的附件列表只能显示文件名——**看得见、打不开**，
    比不显示更让人烦。扩展名白名单在共用校验里，这里只负责挑 Content-Type。
    """
    from garmin_cn import eventact

    rel = urllib.parse.unquote(rel or "")
    if "/" not in rel:
        return _send_html(handler, _error_page("没有这个文件", 404), 404)
    slug, fn = rel.split("/", 1)
    p = eventact.attachment_path(_home(int(me["user_id"])), slug, fn)
    if p is None:
        return _send_html(handler, _error_page("没有这个文件", 404), 404)
    raw = p.read_bytes()
    handler.send_response(200)
    handler.send_header("Content-Type",
                        _EVENT_CTYPE.get(p.suffix.lower(),
                                         "application/octet-stream"))
    handler.send_header("Content-Length", str(len(raw)))
    # 中文文件名要按 RFC 5987 编码：直接塞进头里会被浏览器按 latin-1 解成乱码
    handler.send_header("Content-Disposition",
                        "inline; filename*=UTF-8''" + urllib.parse.quote(fn))
    handler.send_header("Cache-Control", "private, no-store")
    handler.send_header("Connection", "close")
    handler.end_headers()
    try:
        handler.wfile.write(raw)
    except (BrokenPipeError, ConnectionResetError):
        pass


# 回放素材（照片 / 视频）的上传上限。手机 4K 视频一段就几十 MB，
# 20 MB 那条是给赛事附件（PDF/海报）定的，套在这里会「选完就说文件太大」。
_CLIP_MAX_BYTES = 160 * 1024 * 1024


# 面板帧上传上限：25fps × 4 分钟 × 30KB ≈ 180MB，给 220MB 余量。
# 这是「透明 HUD 帧」，1080×1920 一帧 15–30KB，比整段视频还轻。
_PANEL_MAX_BYTES = 220 * 1024 * 1024
# 2 核机器，同时只合成一个——两个 ffmpeg 抢 CPU 会让两边都超时。
_COMPOSE_SEM = threading.Semaphore(1)


def _clip_file(uid: int, clip_id: str) -> Path | None:
    """按 id 找素材文件。只认 clips.json 里登记过、且盘上真的有的路径。"""
    try:
        raw = json.loads((_home(uid) / "data" / "clips.json").read_text("utf-8"))
    except (OSError, ValueError):
        return None
    items = raw.get("items") if isinstance(raw, dict) else raw
    for it in items or []:
        if str(it.get("id") or "") == clip_id:
            p = Path(str(it.get("path") or ""))
            return p if p.is_file() else None
    return None


def _overlay_compose(handler, me, query: str) -> None:
    """`POST /app/overlay/compose?clip=&w=&h=`：面板两条轨 → 成片。

    为什么在服务端合成：浏览器里「取第 t 秒的视频帧」只能 seek + drawImage，
    而 `seeked` 之后新帧不一定已经贴进 canvas —— 结果是 HUD 流畅、画面卡顿
    （2026-11-30 用户连报三次，见 `garmin_cn/vcompose.py` 开头）。
    把视频轨交给 ffmpeg，页面只画 HUD，成片帧率就一定是原片的帧率。

    请求体是两段 mp4（颜色 + 遮罩）拼起来的，响应直接是成片 mp4。
    """
    from garmin_cn import vcompose as VC      # 延迟 import：纯函数，很轻

    uid = int(me["user_id"])
    q = urllib.parse.parse_qs(query or "")

    def one(k: str, default: str = "") -> str:
        v = q.get(k)
        return str((v[0] if v else "") or default).strip()

    clip_id = one("clip")
    w = int(float(one("w", "1080") or 1080))
    h = int(float(one("h", "1920") or 1920))
    if not clip_id:
        return _json(handler, {"ok": False, "error": "缺少素材 id"}, 400)
    if not (150 <= w <= 4000) or not (150 <= h <= 4000):
        return _json(handler, {"ok": False, "error": "参数不合理"}, 400)
    video = _clip_file(uid, clip_id)
    if not video:
        return _json(handler, {"ok": False,
                               "error": "这段素材已经不在了（可能已被清理）"}, 404)
    if not VC.available():
        return _json(handler, {"ok": False, "error": "服务器没有 ffmpeg"}, 500)
    try:
        n = int(handler.headers.get("Content-Length") or 0)
    except ValueError:
        n = 0
    if not 0 < n <= _PANEL_MAX_BYTES:
        return _json(handler, {"ok": False,
                               "error": "面板数据为空或过大"}, 400)

    tmpdir = _home(uid) / "tmp"
    tmpdir.mkdir(parents=True, exist_ok=True)
    tag = uuid.uuid4().hex
    blob = tmpdir / ("panel-%s.bin" % tag)
    color = tmpdir / ("panel-%s-color.mp4" % tag)
    mask = tmpdir / ("panel-%s-mask.mp4" % tag)
    out = tmpdir / ("panel-%s.mp4" % tag)
    try:
        with blob.open("wb") as fh:
            left = n
            while left > 0:
                chunk = handler.rfile.read(min(1 << 20, left))
                if not chunk:
                    break
                fh.write(chunk)
                left -= len(chunk)
        with _COMPOSE_SEM:
            try:
                c_bytes, m_bytes = VC.split_tracks(blob, color, mask)
            except ValueError as e:
                return _json(handler, {"ok": False, "error": str(e)}, 400)
            vw, vh = VC.probe_size(video)
            # 画布方向由页面按素材定（横拍 1920x1080），所以同向素材直接铺满；
            # 只有素材比例和画布差得多才留边（4:3、2.35:1 这类）。
            va = (vw / vh) if (vw and vh) else (w / h)
            letterbox = abs(va - w / h) / (w / h) > 0.12
            r = VC.compose(video, color, mask, out, w=w, h=h, letterbox=letterbox)
        if not r.get("ok"):
            return _json(handler, {"ok": False,
                                   "error": r.get("error") or "合成失败"}, 500)
        print("· 合成 %s：面板 %.1f+%.1f MB → 成片 %.1f MB"
              % (video.name, c_bytes / 1048576, m_bytes / 1048576,
                 r["bytes"] / 1048576), flush=True)
        _send_file(handler, out, "video/mp4", cache="no-store")
    finally:
        for p in (blob, color, mask, out):
            try:
                p.unlink()
            except OSError:
                pass


def _upload_post(handler, me, kind: str, query: str) -> None:
    """统一的上传入口：`POST /app/upload/<kind>?参数` 收原始字节。

    为什么不用 multipart：标准库里没有解析器，手写一份等于多一处会出错的
    二进制处理；raw body + query 参数已经够用（页面用 fetch/XHR 发 File 对象）。

    两种 kind：
    - `event-file`：赛事附件（PDF / 海报），20 MB，整体读进内存；
    - `clip`：回放素材（照片 / 视频，见 `appapi.clips_upload`），160 MB，
      **分块写盘**——一段 4K 视频几十 MB，一次 read 进内存会在并发时把
      2 核的服务撑到 OOM。
    """
    uid = int(me["user_id"])
    q = urllib.parse.parse_qs(query or "")

    def one(k: str) -> str:
        v = q.get(k)
        return str((v[0] if v else "") or "").strip()

    if kind == "route-gpx":
        # GPX 补路网：8 MB 上限，整份读进内存（一份轨迹通常几十 KB）。
        # 合并落在规划进程里——只有它常驻持有 network.json。
        try:
            n = int(handler.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if not 0 < n <= 8 * 1024 * 1024:
            return _json(handler, {"ok": False,
                                   "error": "文件为空或超过 8 MB"}, 400)
        blob = b""
        left = n
        while left > 0:
            chunk = handler.rfile.read(min(1 << 20, left))
            if not chunk:
                break
            blob += chunk
            left -= len(chunk)
        import base64

        import route_svc

        out = route_svc.raw("import",
                            {"gpx": base64.b64encode(blob).decode("ascii"),
                             "user": str(uid)}, timeout=90)
        return _json(handler, out, 200 if out.get("ok") else 400)
    if kind not in ("event-file", "clip"):
        return _json(handler, {"ok": False, "error": f"不认识的上传类型：{kind}"}, 404)
    try:
        n = int(handler.headers.get("Content-Length") or 0)
    except ValueError:
        n = 0
    cap = _CLIP_MAX_BYTES if kind == "clip" else 20 * 1024 * 1024
    if not 0 < n <= cap:
        return _json(handler, {"ok": False,
                               "error": f"文件为空或超过 {cap // 1024 // 1024} MB"}, 400)
    tmpdir = _home(uid) / "tmp"
    tmpdir.mkdir(parents=True, exist_ok=True)
    fp = tmpdir / ("upload-%s.bin" % uuid.uuid4().hex)
    try:
        with fp.open("wb") as fh:
            left = n
            while left > 0:
                chunk = handler.rfile.read(min(1 << 20, left))
                if not chunk:
                    break
                fh.write(chunk)
                left -= len(chunk)
        if kind == "clip":
            # 子进程负责搬进 `data/media/` 并登记（`clips_upload`），
            # 顺带把拍摄时间和编码探出来——和 App 加素材是同一条路。
            out = _api_call(uid, "clips",
                            {"act": "upload", "path": str(fp),
                             "name": one("name"),
                             "taken_ms": one("taken")}, timeout=180)
        else:
            out = _api_call(uid, "event",
                            {"act": "attach",
                             "form": {"slug": one("slug"), "name": one("name")},
                             "path": str(fp)}, timeout=60)
    finally:
        try:
            fp.unlink()          # 成功时已被 move 走，这里只会删掉失败残留
        except OSError:
            pass
    return _json(handler, out, 200 if out.get("ok") else 400)


def _posture_post(handler, me, act: str, query: str) -> None:
    """力量页的两个写动作：判读一张照片 / 清空记录。

    照片只在内存里过一遍：这儿落到临时文件（子进程要读），子进程读完立刻删。
    不写进用户目录——姿态照片比附件敏感，没有留在服务器上的理由。
    """
    uid = int(me["user_id"])
    if act == "clear":
        try:
            handler._read_body()          # 读掉 body，保持连接干净
        except Exception:                 # noqa: BLE001
            pass
        out = _api_call(uid, "posture_clear", {}, timeout=30)
        return _json(handler, out, 200 if out.get("ok") else 400)
    if act != "assess":
        return _json(handler, {"ok": False, "error": "not_found"}, 404)
    try:
        n = int(handler.headers.get("Content-Length") or 0)
    except ValueError:
        n = 0
    if not 0 < n <= 12 * 1024 * 1024:
        return _json(handler, {"ok": False, "error": "没收到照片，或超过 12 MB"}, 400)
    raw = handler.rfile.read(n)
    q = urllib.parse.parse_qs(query or "")
    move = str((q.get("move") or [""])[0])
    mime = (handler.headers.get("Content-Type") or "image/jpeg").split(";")[0].strip()
    if not mime.startswith("image/"):
        mime = "image/jpeg"
    tmpdir = _home(uid) / "tmp"
    tmpdir.mkdir(parents=True, exist_ok=True)
    fp = tmpdir / ("posture-%s.img" % uuid.uuid4().hex)
    try:
        fp.write_bytes(raw)
        out = _api_call(uid, "posture_assess",
                        {"path": str(fp), "move": move, "mime": mime}, timeout=90)
    finally:
        try:
            fp.unlink()
        except OSError:
            pass
    return _json(handler, out, 200 if out.get("ok") else 502)


def _meal_est_post(handler, me, query: str) -> None:
    """教练页「拍照 / 描述」记一餐：收原始图片字节（可为空）+ 查询参数 `note`。

    和力量页同一条路：照片只在临时文件里过一遍（子进程读完立刻删），
    真正的识别交给 `appapi.meal_estimate`，和 App 是同一份代码——
    网页版以前只留一句「拍照记饮食要在 App 里用」，等于把这个功能钉死在手机里。
    """
    uid = int(me["user_id"])
    q = urllib.parse.parse_qs(query or "")
    note = str((q.get("note") or [""])[0]).strip()[:400]
    try:
        n = int(handler.headers.get("Content-Length") or 0)
    except ValueError:
        n = 0
    if n > 12 * 1024 * 1024:
        return _json(handler, {"ok": False, "error": "照片超过 12 MB"}, 413)
    raw = handler.rfile.read(n) if n > 0 else b""
    mime = (handler.headers.get("Content-Type") or "image/jpeg").split(";")[0].strip()
    if raw and not mime.startswith("image/"):
        mime = "image/jpeg"
    if not raw and not note:
        return _json(handler, {"ok": False, "error": "没有图片，也没有描述"}, 400)
    fp = None
    try:
        if raw:
            tmpdir = _home(uid) / "tmp"
            tmpdir.mkdir(parents=True, exist_ok=True)
            fp = tmpdir / ("meal-%s.img" % uuid.uuid4().hex)
            fp.write_bytes(raw)
        out = _api_call(uid, "meal_estimate",
                        {"path": str(fp) if fp else "", "mime": mime, "note": note},
                        timeout=120)
    finally:
        if fp is not None:
            try:
                fp.unlink()
            except OSError:
                pass
    return _json(handler, out, 200 if out.get("ok") else 400)


def _api_call(uid: int, kind: str, payload: dict, timeout: int = 60) -> dict:
    """跑一次 api_worker 子进程，回 dict（失败也回 dict，不抛）。"""
    from api import call as _call          # noqa: PLC0415 - 避免循环导入

    try:
        return _call(uid, kind, payload, timeout=timeout)
    except Exception as e:                  # noqa: BLE001 - 超时/子进程崩
        return {"ok": False, "error": str(e)[:120]}


def _ai_action_post(handler, me, act: str) -> None:
    """`POST /ai/<act>`：教练页的动作（status / chat / weight / test / config…）。

    走的是 App 同一条 `native.ai_action`，所以页面 JS 一行都不用改。
    """
    try:
        body = handler._read_body()
    except Exception as e:            # noqa: BLE001 - Gate(400/413) 也走这里
        return _json(handler, {"ok": False, "error": str(e)}, 400)
    if not isinstance(body, dict):
        body = {}
    uid = int(me["user_id"])
    # 真正的分派在 `aiapi.dispatch`（`web_ai.py` 子进程），和 App 的 /ai/<act>
    # 完全同一条；不要走 native.ai_action——那是「今日建议/训练解读」的窄接口。
    out = _ai(uid, act, body, timeout=90)
    return _json(handler, out, 200 if out.get("ok") else 400)


def _push_sub_post(handler, me, form: dict, act: str) -> None:
    """订阅 / 退订 / 发测试通知。前端用 fetch，所以回 JSON。"""
    uid = int(me["user_id"])
    f = _flat(form)
    if act == "subscribe":
        endpoint = str(f.get("endpoint") or "")
        p256dh = str(f.get("p256dh") or "")
        auth = str(f.get("auth") or "")
        if not (endpoint.startswith("https://") and p256dh and auth):
            return _json(handler, {"ok": False, "error": "订阅数据不完整"}, 400)
        _push_store(uid, endpoint, p256dh, auth,
                    handler.headers.get("User-Agent") or "")
        _push_log("新订阅 uid=%s %s…" % (uid, endpoint[:48]))
        return _json(handler, {"ok": True, "count": len(_push_subs(uid))})
    if act == "unsubscribe":
        endpoint = str(f.get("endpoint") or "")
        if endpoint:
            _push_drop(endpoint)
        return _json(handler, {"ok": True, "count": len(_push_subs(uid))})
    # test：把「跑完」那条文案原样发一次，用户在设置页点一下就知道通没通
    payload = {
        "web_push": 8030,
        "notification": {
            "title": "提醒已开启",
            "body": "以后跑完，数据同步到就会响这一下。",
            "navigate": f"{_public_base()}/app",
            "lang": "zh-CN",
        },
    }
    r = push_to(uid, payload)
    if not r.get("ok"):
        _push_log("测试推送失败 uid=%s %s" % (uid, r.get("reason") or
                                            "全部订阅都失败"))
    return _json(handler, r)


def _run_op_post(handler, me, act: str, form: dict) -> None:
    """远征的写操作（网页版）。

    和 App 的区别只在鉴权：App 走「本机 + 页面令牌」，这里是 Cookie 会话。
    业务逻辑完全复用服务端那一份（`expedition.api_*`）——远征的数据本来就在
    服务器的小组库里，不需要经过云端接口，也不该在网页这边重写一遍规则。
    """

    def _one(k: str) -> str:
        v = form.get(k)
        if isinstance(v, list):
            return str(v[0]) if v else ""
        return str(v or "")

    try:
        gid = int(_one("gid") or 0)
    except ValueError:
        gid = 0
    back = f"/w/g/{gid}/exp" if gid else "/w"

    def _fail(msg: str) -> None:
        _redirect(handler, back + "?msg=" + urllib.parse.quote(msg))

    try:
        import expedition as X

        import groups as G

        if not gid:
            return _fail("参数里没有组号")
        if act.startswith("camp"):
            G.api_camp_upgrade(me, gid)
        elif act == "target":
            X.api_target(me, gid, {"week_target_km": _one("km"),
                                   "today": _one("today") or None})
        elif act == "fork":
            X.api_fork(me, gid, {"option": _one("option")})
        elif act == "event":
            X.api_event(me, gid, {"slot": _one("slot"), "option": _one("option")})
        elif act == "trial":
            X.api_trial(me, gid, {"trial_id": _one("trial_id"),
                                  "done": _one("done") in ("1", "true", "True")})
        elif act == "rescue":
            X.api_rescue(me, gid, {"user_id": _one("user_id")})
        else:
            return _fail("不支持的操作")
    except Exception as e:      # noqa: BLE001 - GroupError 之外也要能回页面
        return _fail(str(getattr(e, "message", "") or e) or "操作失败")
    _redirect(handler, back)


def _compare_op_post(handler, me, act: str, form: dict) -> None:
    """用户对比组写操作（网页版）：子进程按该用户 GARMIN_HOME 读写 compare_groups.json。

    父进程是多用户的，对比组模块按 GARMIN_HOME 定位文件，必须进子进程
    （与 theme / 计划写同一套路），不能直接 import 调。
    """
    env = os.environ.copy()
    env["GARMIN_HOME"] = str(_home(int(me["user_id"])))
    env["PYTHONPATH"] = str(APP_DIR) + os.pathsep + str(APP_DIR.parent)
    env["PYTHONUNBUFFERED"] = "1"
    payload = json.dumps({"act": act, "values": form}, ensure_ascii=False)
    try:
        p = subprocess.run([sys.executable, str(APP_DIR / "web_compare.py")],
                           input=payload, env=env, cwd=str(APP_DIR),
                           capture_output=True, text=True, timeout=60)
        out = {}
        for line in reversed((p.stdout or "").strip().splitlines()):
            try:
                out = json.loads(line)
                break
            except ValueError:
                continue
        if not out:
            err = (p.stderr or "").strip().splitlines()
            out = {"ok": False, "back": "/history?mode=compare",
                   "msg": err[-1] if err else "对比组操作失败"}
    except subprocess.TimeoutExpired:
        out = {"ok": False, "back": "/history?mode=compare", "msg": "操作超时，稍后重试"}
    back = str(out.get("back") or "/history?mode=compare")
    if not back.startswith("/") or back.startswith("//"):
        back = "/history?mode=compare"
    # App 口径的站内路径 → 网页版 /app 前缀
    if back.startswith("/compare"):
        back = "/app" + back
    elif back.startswith("/history"):
        back = "/app" + back
    msg = str(out.get("msg") or "")
    sep = "&" if "?" in back else "?"
    _redirect(handler, back + ((sep + urllib.parse.quote(msg)) if msg else ""))


def _plan_op_post(handler, me, act: str, form: dict) -> None:
    """计划页的写操作：save / generate / confirm / discard / clear / refresh / push。

    跑在**用户的 GARMIN_HOME 子进程**里（`web_plan.py`）。以前这里的 push 是
    主进程直接 `import appapi` 调 `plan_push()`——appapi 的 HOME/DB 是模块级
    常量，主进程那份指向服务器自己的目录，等于拿错人的库去推、还拿错人的
    会话去登录。这类错不会报错，只会「没有需要推送的课」。
    """
    env = os.environ.copy()
    env["GARMIN_HOME"] = str(_home(int(me["user_id"])))
    env["PYTHONPATH"] = str(APP_DIR) + os.pathsep + str(APP_DIR.parent)
    env["PYTHONUNBUFFERED"] = "1"
    payload = json.dumps({"act": act, "values": _flat(form)}, ensure_ascii=False)
    try:
        p = subprocess.run([sys.executable, str(APP_DIR / "web_plan.py")],
                           input=payload, env=env, cwd=str(APP_DIR),
                           capture_output=True, text=True, timeout=120)
        out = {}
        for line in reversed((p.stdout or "").strip().splitlines()):
            try:
                out = json.loads(line)
                break
            except ValueError:
                continue
        if not out:
            err = (p.stderr or "").strip().splitlines()
            out = {"ok": False, "error": err[-1] if err else "计划操作失败"}
    except subprocess.TimeoutExpired:
        out = {"ok": False, "error": "操作超时，稍后重试"}
    if not out.get("ok"):
        msg = str(out.get("error") or "操作失败")[:120]
        back = "/app/plan/edit" if act in ("save", "clear") else "/app/plan"
        return _redirect(handler, back + "?msg=" + urllib.parse.quote(msg))
    back = str(out.get("back") or "/app/plan")
    msg = str(out.get("msg") or "")
    _redirect(handler, back + ("?msg=" + urllib.parse.quote(msg) if msg else ""))


def _plan_push_post(handler, me) -> None:
    """把本周训练推到佳明日历。

    App 走本机的 `/__plan/push`（还带 token 校验），网页版已经有会话鉴权；
    真正的推送和别的计划写操作一样交给 `web_plan.py` 子进程，别在主进程里
    直接 import appapi（那会把 HOME 定成服务器自己的目录）。
    """
    return _plan_op_post(handler, me, "push", {})


def _nap_post(handler, form: dict, me) -> None:
    """补录 / 撤销一条小睡（网页版）。

    写盘交给 `web_nap.py` 子进程：`manual` 的 HOME 是模块级常量，父进程
    直接调会写到服务器自己的目录，而且不报错（补了等于没补）。
    """
    v = {k: (x[0] if isinstance(x, list) and x else x) for k, x in (form or {}).items()}
    env = os.environ.copy()
    env["GARMIN_HOME"] = str(_home(int(me["user_id"])))
    env["PYTHONPATH"] = str(APP_DIR) + os.pathsep + str(APP_DIR.parent)
    env["PYTHONUNBUFFERED"] = "1"
    payload = json.dumps({"date": v.get("date") or "",
                          "minutes": v.get("minutes") or 0,
                          "del": v.get("del") or ""}, ensure_ascii=False)
    try:
        p = subprocess.run([sys.executable, str(APP_DIR / "web_nap.py")],
                           input=payload, env=env, cwd=str(APP_DIR),
                           capture_output=True, text=True, timeout=30)
        out = {}
        for line in reversed((p.stdout or "").strip().splitlines()):
            try:
                out = json.loads(line)
                break
            except ValueError:
                continue
    except subprocess.TimeoutExpired:
        out = {"ok": False, "error": "操作超时"}
    if not out.get("ok"):
        msg = str(out.get("error") or "补录失败")[:80]
        return _redirect(handler, "/app/nap?msg=" + urllib.parse.quote(msg))
    _redirect(handler, "/app/nap")


def _sports_post(handler, form: dict, me) -> None:
    """保存运动设置（心率区间 / FTP）。

    表单由 `ui.sports_page` 生成，字段名和 App 完全一样，所以这里只做
    「dict[list] → dict[str]」的转换，校验仍然交给 `sports.save_settings`，
    不在这里复制一套规则。
    """
    from garmin_cn import sports as S

    values = {k: (v[0] if isinstance(v, list) and v else v)
              for k, v in (form or {}).items()}
    try:
        S.save_settings(values)
    except ValueError as e:
        return _redirect(handler, "/app/sports?msg="
                         + urllib.parse.quote(str(e)))
    except Exception as e:      # noqa: BLE001
        return _redirect(handler, "/app/sports?msg="
                         + urllib.parse.quote(f"保存失败：{type(e).__name__}"))
    _redirect(handler, "/app/sports?msg=" + urllib.parse.quote("已保存"))


def _parse_cookies(raw: str) -> list | None:
    """把用户粘进来的东西认成 Cookie 数组。

    三种写法都收，因为「从浏览器复制」这件事用户做法各异：

    1. `[{"name":"JWT_WEB","value":"..."}]` —— 老版本文案教的 session.json；
    2. `name=value; name2=value2` —— DevTools 里整条 Cookie 头复制出来；
    3. 只有一个 `JWT_WEB` 的值 —— 最省事的做法，也是现在文案推荐的。

    认不出就回 None，让调用方报「看不懂这段内容」；不要瞎猜。
    """
    s = (raw or "").strip()
    if not s:
        return None
    if s.startswith("["):
        try:
            arr = json.loads(s)
        except json.JSONDecodeError:
            return None
        return arr if isinstance(arr, list) and arr else None
    if s.startswith("{"):
        try:
            one = json.loads(s)
        except json.JSONDecodeError:
            return None
        return [one] if isinstance(one, dict) and one.get("name") else None
    if "=" in s:
        out = []
        for part in re.split(r"[;\n]", s):
            if "=" not in part:
                continue
            k, v = part.split("=", 1)
            k, v = k.strip(), v.strip()
            # 左边像 Cookie 名（无点、不太长）才算，否则可能是 base64 里的 `=`
            if k and v and "." not in k and len(k) <= 40:
                out.append({"name": k, "value": v})
        if out:
            return out
    # 只剩 JWT 本身：形如 xxx.yyy.zzz
    if s.count(".") >= 2:
        return [{"name": "JWT_WEB", "value": s}]
    return None


def _import_post(handler, form: dict, me) -> None:
    """导入佳明登录态。

    佳明登录页对机房 IP 有 Cloudflare 挑战、还强制人机验证，服务器自己登不进去；
    所以登录这一步交给**浏览器**做，这里只收登录态。

    校验交给 `appapi.garmin_adopt`（和 App 的应用内浏览器登录同一个函数）：
    它会补 CSRF、落盘，再用数据接口真验一遍——验证不过就当场告诉用户，
    而不是写进文件、等下一次同步静默失败。
    """
    uid = int(me["user_id"])
    raw = (form.get("session") or [""])[0].strip()
    if not raw:
        return _redirect(handler, "/app/connect?msg="
                         + urllib.parse.quote("先粘贴登录态"))
    cookies = _parse_cookies(raw)
    if not cookies:
        return _redirect(handler, "/app/connect?msg=" + urllib.parse.quote(
            "看不懂这段内容：粘 JWT_WEB 的值，或浏览器里复制的整条 Cookie"))
    names = {str(c.get("name") or "") for c in cookies if isinstance(c, dict)}
    if "JWT_WEB" not in names:
        return _redirect(handler, "/app/connect?msg="
                         + urllib.parse.quote("里面没有 JWT_WEB，不是佳明登录态"))
    out = _api_call(uid, "native",
                    {"fn": "garmin_adopt",
                     "kwargs": {"cookies_json": json.dumps(cookies, ensure_ascii=False)}},
                    timeout=90)
    if not out.get("ok"):
        return _redirect(handler, "/app/connect?msg=" + urllib.parse.quote(
            "佳明不认这个登录态：" + str(out.get("error") or "")[:120]))
    # 老版本存过佳明密码，现在这条路已经废了：留着只会让「有凭据」的判断出错
    _del_creds(uid, "garmin")
    enqueue(uid)
    return _redirect(handler, "/app?msg="
                     + urllib.parse.quote("登录态已导入，正在同步"))



def _connect_post(handler, form: dict, me) -> None:
    """连接数据源。**现在只剩高驰**——佳明改成浏览器登录（`/app/import`）。

    佳明登录页强制人机验证，程序化登录（哪怕只在服务器上「保存账号密码」
    等中转机代登）都过不去；留着那个表单，用户填完只会得到「已保存但同步失败」。
    """
    uid = int(me["user_id"])
    source = (form.get("source") or [""])[0]
    if source != "coros":
        return _redirect(handler, "/app/connect?msg=" + urllib.parse.quote(
            "佳明改成浏览器登录了：把 JWT_WEB 粘在上面那一栏"))
    email = (form.get("email") or [""])[0].strip()
    password = (form.get("password") or [""])[0]
    if not email or "@" not in email or not password:
        return _redirect(handler, "/app/connect?msg=" + urllib.parse.quote("账号和密码都要填"))
    # 高驰是**普通账密直连**：连接时就登录一次，token 落到
    # `data/coros_auth.json`（和 App 同一份），之后就只读 token 同步。
    # 以前是把密码存进 `web_creds`，每次同步都把它塞给子进程——
    # 密码在盘上躺着、还每次过一遍管道，没有必要。
    out = _api_call(uid, "native",
                    {"fn": "coros_login",
                     "kwargs": {"email": email, "password": password}},
                    timeout=90)
    if not out.get("ok"):
        return _redirect(handler, "/app/connect?msg=" + urllib.parse.quote(
            "高驰登录失败：" + str(out.get("error") or "账号或密码不对")[:120]))
    _del_creds(uid, "coros")       # 老版本存过密码的，顺手清掉
    enqueue(uid)
    _region = out.get("region_cn") or out.get("region") or ""
    return _redirect(handler, "/app/me?msg=" + urllib.parse.quote(
        f"高驰已连接{f'（{_region}）' if _region else ''}，正在同步"))


# ---------------------------------------------------------------- 渲染
def _render(uid: int, kind: str, qs: dict) -> str:
    env = os.environ.copy()
    env["GARMIN_HOME"] = str(_home(uid))
    env["PYTHONPATH"] = str(APP_DIR) + os.pathsep + str(APP_DIR.parent)
    env["PYTHONUNBUFFERED"] = "1"
    try:
        p = _run_guarded(
            [sys.executable, str(APP_DIR / "web_render.py"), kind,
             json.dumps(qs, ensure_ascii=False)],
            env=env, cwd=APP_DIR, timeout=40)
    except subprocess.TimeoutExpired:
        return _error_page("页面渲染超时，稍后再试")
    if p is None:
        return _error_page("服务有点忙，稍后再试一次")
    if p.returncode != 0 or not p.stdout.strip():
        err = (p.stderr or "").strip().splitlines()
        return _error_page("页面渲染失败：" + (err[-1] if err else "未知错误"))
    return p.stdout


def _last_update(uid: int) -> str:
    """最近一次成功同步的时间（HH:MM），没有就返回空串。"""
    try:
        with _A().db() as c:
            r = c.execute("SELECT finished FROM web_jobs WHERE user_id=? AND "
                          "status='done' ORDER BY id DESC LIMIT 1",
                          (int(uid),)).fetchone()
        if r and r["finished"]:
            return time.strftime("%H:%M", time.localtime(int(r["finished"])))
    except sqlite3.Error:
        pass
    return ""


def _sync_state(uid: int) -> dict:
    """同步状态：给页面里的 JS 轮询用。

    以前是「每 25 秒整页刷新、最多四次」——刷屏、丢滚动位置，还要等半分钟
    才知道结果。现在下拉后轮询这个接口，好了再刷一次。
    """
    j = _job_latest(uid)
    st = str(j.get("status") or "") or "idle"
    msg = str(j.get("message") or "")
    err = ""
    if st == "error":
        err, msg = msg or "同步没成功", ""
    return {"ok": True, "status": st, "msg": msg, "error": err,
            "last": _last_update(uid),
            "started": int(j.get("started") or j.get("created") or 0),
            "now": int(time.time())}


def _fresh_line(uid: int) -> str:
    """顶部那行灰字：数据到底有多新。这是本页唯一的「同步状态」出口。

    不写「同步完成」「同步失败」这类过程话，只写结果；`wait`（后台在救）也
    只显示时间，不显示原因——用户不需要知道中转机在不在线。
    """
    # 只写结果，不写过程：「正在同步…」由顶部那条下拉指示器负责（页面里的
    # JS 会盯着状态接口）。两处都写的话，进页面时同时出现两句「同步中」。
    at = _last_update(uid)
    if not at:
        return ""
    return f'数据更新于 <b>{at}</b>'


def _auto_sync(uid: int) -> None:
    """打开页面就顺手排一次同步（15 分钟内不重复）。

    网页版没有后台定时器，用户不点「立即同步」就一直是旧数据。打开就排队，
    配合「任务完成自动刷新」，观感上就是「一进来就是新的」。
    代价只有一次 job 记录，不值得为它加更多状态。
    """
    j = _job_latest(uid)
    if j.get("status") in ("pending", "running"):
        return
    if time.time() - int(j.get("finished") or 0) < 900:
        return
    enqueue(uid)


def _today_page(handler, me, qs: dict) -> None:
    uid = int(me["user_id"])
    msg = (qs.get("msg") or [""])[0]
    # 只看「有没有能同步的东西」：官方 API 密钥 / 佳明登录态 / 高驰 token。
    # 高驰 token（coros_auth.json）以前漏了——只连高驰的网页用户被当成「什么
    # 源都没连」直接踢到 /app/connect（2026-12-19 反馈）。
    if (not _has_key(uid)
            and not (_home(uid) / "data" / "session.json").is_file()
            and not (_home(uid) / "data" / "coros_auth.json").is_file()):
        return _redirect(handler, "/app/connect")
    _auto_sync(uid)
    html = _render(uid, "today", {})
    html = _shell(html, "/app", _banner(uid, msg), _fresh_line(uid))
    _send_html(handler, html)


def _history_page(handler, me, qs: dict) -> None:
    uid = int(me["user_id"])
    _auto_sync(uid)
    html = _render(uid, "history", qs)
    html = _shell(html, "/app/history", _banner(uid), _fresh_line(uid))
    _send_html(handler, html)


def _monthly_page(handler, me, qs: dict) -> None:
    """月度回顾画报（网页版）。App 里按钮走原生 WebView 截图存相册；
    网页没有原生桥，就把同一份 HTML 直接打开，用户自己截图。"""
    uid = int(me["user_id"])
    html = _render(uid, "monthly", qs)
    if "<html" in html.lower():
        # 月报是 1080 定宽的完整文档，没法套 _shell（那套是给 5 tab 页面用的），
        # 只能注一段顶栏进去当返回入口。
        css = ("<style>.mbar{position:fixed;left:0;right:0;top:0;z-index:9;"
               "display:flex;align-items:center;gap:12px;padding:9px 14px;"
               "background:rgba(12,16,22,.88);font:13px/1.4 -apple-system,"
               "'PingFang SC','Microsoft YaHei',sans-serif;color:#9FB2C6}"
               ".mbar a{color:#5CE1D0;text-decoration:none;font-weight:600}"
               ".mbar span{margin-left:auto;font-size:12px;color:#6C7C90}</style>")
        bar = ('<div class="mbar"><a href="/app/history?mode=month">← 历史</a>'
               '<span>截图即可保存</span></div>')
        html = html.replace("</head>", css + "</head>", 1)
        html = html.replace("<body>", "<body>" + bar, 1)
    _send_html(handler, html)


def _ability_share_page(handler, me, qs: dict) -> None:
    """能力画像一屏分享图（网页版）：整页打开，截图即可保存（App 走原生截图）。"""
    uid = int(me["user_id"])
    html = _render(uid, "ability_share", qs)
    if "<html" in html.lower():
        css = ("<style>.mbar{position:fixed;left:0;right:0;top:0;z-index:9;"
               "display:flex;align-items:center;gap:12px;padding:9px 14px;"
               "background:rgba(12,16,22,.88);font:13px/1.4 -apple-system,"
               "'PingFang SC','Microsoft YaHei',sans-serif;color:#9FB2C6}"
               ".mbar a{color:#5CE1D0;text-decoration:none;font-weight:600}"
               ".mbar span{margin-left:auto;font-size:12px;color:#6C7C90}</style>")
        bar = ('<div class="mbar"><a href="/app/ai#ability">← 评估</a>'
               '<span>截图即可保存</span></div>')
        html = html.replace("</head>", css + "</head>", 1)
        html = html.replace("<body>", "<body>" + bar, 1)
    _send_html(handler, html)


def _weekly_page(handler, me, qs: dict) -> None:
    """周度回顾（网页版）：和 _monthly_page 一样，整页打开自己截图。"""
    uid = int(me["user_id"])
    html = _render(uid, "weekly", qs)
    if "<html" in html.lower():
        css = ("<style>.mbar{position:fixed;left:0;right:0;top:0;z-index:9;"
               "display:flex;align-items:center;gap:12px;padding:9px 14px;"
               "background:rgba(12,16,22,.88);font:13px/1.4 -apple-system,"
               "'PingFang SC','Microsoft YaHei',sans-serif;color:#9FB2C6}"
               ".mbar a{color:#5CE1D0;text-decoration:none;font-weight:600}"
               ".mbar span{margin-left:auto;font-size:12px;color:#6C7C90}</style>")
        bar = ('<div class="mbar"><a href="/app/history?mode=week">← 历史</a>'
               '<span>截图即可保存</span></div>')
        html = html.replace("</head>", css + "</head>", 1)
        html = html.replace("<body>", "<body>" + bar, 1)
    _send_html(handler, html)


def _year_page(handler, me, qs: dict) -> None:
    """年报（网页版）：2026 12 屏故事。整页是自带 <html> 的独立文档，套不进
    5 tab 壳；和月报一样注一段顶栏当返回入口。网页无原生「保存这一屏」，
    把每屏的保存链接改到 `/app/year/card/<n>`（静态 HTML 卡片，长按/截图保存）。"""
    uid = int(me["user_id"])
    html = _render(uid, "year", qs)
    if "<html" in html.lower():
        css = ("<style>.mbar{position:fixed;left:0;right:0;top:0;z-index:99;"
               "display:flex;align-items:center;gap:12px;padding:9px 14px;"
               "background:rgba(12,16,22,.88);font:13px/1.4 -apple-system,"
               "'PingFang SC','Microsoft YaHei',sans-serif;color:#9FB2C6}"
               ".mbar a{color:#5CE1D0;text-decoration:none;font-weight:600}"
               ".mbar span{margin-left:auto;font-size:12px;color:#6C7C90}</style>")
        bar = ('<div class="mbar"><a href="/app/me">← 我的</a>'
               '<span>左右滑动 · 点屏翻页</span></div>')
        html = html.replace("</head>", css + "</head>", 1)
        html = html.replace("<body>", "<body>" + bar, 1)
        # 保存入口（每屏「保存这一屏」/ 尾屏「保存一图流」/ 底部「生成一图流」）：
        # 网页版没有 GC（App 原生出图桥），也没有无头浏览器，统一改成打开静态
        # HTML 页、长按或截图保存；去掉 download 属性改新标签页打开。
        html = html.replace('href="/year/card/', 'href="/app/year/card/')
        html = html.replace('href="/year/poster.png?', 'href="/app/year/poster?')
        html = html.replace(' download onclick=', ' target="_blank" onclick=')
    _send_html(handler, html)


def _year_card_page(handler, me, qs: dict) -> None:
    """年报单屏卡片（网页版）：1080×1350 静态 HTML，用户自己截图 / 长按保存。"""
    uid = int(me["user_id"])
    html = _render(uid, "year_share", qs)
    if "<html" in html.lower():
        head = ('<meta name="viewport" content="width=1080">')
        css = ("<style>.mbar{position:fixed;left:0;right:0;top:0;z-index:99;"
               "display:flex;align-items:center;gap:12px;padding:9px 14px;"
               "background:rgba(12,16,22,.88);font:13px/1.4 -apple-system,"
               "'PingFang SC','Microsoft YaHei',sans-serif;color:#9FB2C6}"
               ".mbar a{color:#5CE1D0;text-decoration:none;font-weight:600}"
               ".mbar span{margin-left:auto;font-size:12px;color:#6C7C90}</style>")
        bar = ('<div class="mbar"><a href="/app/year">← 年报</a>'
               '<span>截图或长按保存</span></div>')
        html = html.replace("<head>", "<head>" + head, 1)
        html = html.replace("</head>", css + "</head>", 1)
        html = html.replace("<body>", "<body>" + bar, 1)
    _send_html(handler, html)


def _year_poster_page(handler, me, qs: dict) -> None:
    """年度总成绩单一图流（网页版）：1080×1920 静态海报，截图 / 长按保存。"""
    uid = int(me["user_id"])
    html = _render(uid, "year_poster", qs)
    if "<html" in html.lower():
        head = '<meta name="viewport" content="width=1080">'
        css = ("<style>.mbar{position:fixed;left:0;right:0;top:0;z-index:99;"
               "display:flex;align-items:center;gap:12px;padding:9px 14px;"
               "background:rgba(12,16,22,.88);font:13px/1.4 -apple-system,"
               "'PingFang SC','Microsoft YaHei',sans-serif;color:#9FB2C6}"
               ".mbar a{color:#5CE1D0;text-decoration:none;font-weight:600}"
               ".mbar span{margin-left:auto;font-size:12px;color:#6C7C90}</style>")
        bar = ('<div class="mbar"><a href="/app/year">← 年报</a>'
               '<span>截图或长按保存</span></div>')
        html = html.replace("<head>", "<head>" + head, 1)
        html = html.replace("</head>", css + "</head>", 1)
        html = html.replace("<body>", "<body>" + bar, 1)
    _send_html(handler, html)


def _event_race_poster_page(handler, me, qs: dict) -> None:
    """赛事分析一图流（网页版）：1080×1920 静态海报，截图 / 长按保存。"""
    uid = int(me["user_id"])
    slug = (qs.get("slug") or [""])[0]
    html = _render(uid, "race_poster", qs)
    if "<html" in html.lower():
        head = '<meta name="viewport" content="width=1080">'
        css = ("<style>.mbar{position:fixed;left:0;right:0;top:0;z-index:99;"
               "display:flex;align-items:center;gap:12px;padding:9px 14px;"
               "background:rgba(12,16,22,.88);font:13px/1.4 -apple-system,"
               "'PingFang SC','Microsoft YaHei',sans-serif;color:#9FB2C6}"
               ".mbar a{color:#5CE1D0;text-decoration:none;font-weight:600}"
               ".mbar span{margin-left:auto;font-size:12px;color:#6C7C90}</style>")
        back = "/app/event" + (("?slug=" + urllib.parse.quote(slug)) if slug else "")
        bar = (f'<div class="mbar"><a href="{back}">← 赛事</a>'
               '<span>截图或长按保存</span></div>')
        html = html.replace("<head>", "<head>" + head, 1)
        html = html.replace("</head>", css + "</head>", 1)
        html = html.replace("<body>", "<body>" + bar, 1)
    _send_html(handler, html)


def _view_page(handler, me, qs: dict) -> None:
    uid = int(me["user_id"])
    html = _render(uid, "view", qs)
    _send_html(handler, _shell(html, "/app/history", _banner(uid)))


def _privacy_page(handler, me) -> None:
    """隐私说明：和 App 同一份页面（`ui.privacy_page(web=True)`）。

    以前这里是**手写的第二份**：文案和 App 那页说的完全不是一回事（网页这段
    承认有账号和服务器，App 那段说「不收集、不托管」）。现在渲染一份，
    正文按部署形态挑（`privacytext` 里两组都在，改的人一定看得到对方）。
    """
    # 隐私说明**不依赖用户数据**，未登录也必须能看（登录页上就有链接）。
    # 用 uid=0 走渲染子进程：不会建目录，`privacy_page` 也不读任何文件。
    uid = int(me["user_id"]) if me else 0
    html = _render(uid, "privacy", {})
    _send_html(handler, _shell(html, "/app/me"))


def _help_page(handler, me) -> None:
    """帮助页：和 App 同一份（`guide.help_page`）。

    页内引导里「怎么办？›」指向这里。以前网页版没有这条路径，链接点进去
    落回首页（看着像坏了），于是那个入口被整个摘掉 —— 现在补回来，
    引导的终点不该只存在于手机上。

    帮助页本身不读用户数据，但 `ui.page` 里的中英文偏好来自这个用户的
    `config.json`，所以仍旧走渲染子进程（父进程是多用户的）。
    """
    if not me:
        return _redirect(handler, "/app/login?next=%2Fapp%2Fhelp")
    html = _render(int(me["user_id"]), "help", {})
    _send_html(handler, _shell(html, "/app/me"))


def _skin_page(handler, me, qs: dict) -> None:
    """皮肤选择：和 App 同一份页面（`ui.theme_page`）。

    以前网页版完全没有这一页（`me_page(web=True)` 连右上角的调色板按钮都不画），
    于是 2.1.61–2.1.63 新增的四套配色只有手机能用到。皮肤的存法是
    `HOME/data/theme.json` 一个文件，两边读同一份 —— 手机上换了，网页打开
    就是同一套。
    """
    if not me:
        return _redirect(handler, "/app/login?next=%2Fapp%2Ftheme")
    html = _render(int(me["user_id"]), "theme", qs)
    _send_html(handler, _shell(html, "/app/me"))


def _runner_page(handler, me, qs: dict) -> None:
    """我的跑者（网页版）：和 App 同一份 runnerui.page，渲染走子进程。

    形象存 `HOME/data/runner.json`（每个用户一份），手机上改了、网页打开
    也是同一个形象；反过来也一样。
    """
    if not me:
        return _redirect(handler, "/app/login?next=%2Fapp%2Frunner")
    html = _render(int(me["user_id"]), "runner", qs)
    _send_html(handler, _shell(html, "/app/me"))


def _runner_post(handler, me, form: dict) -> None:
    """保存跑者形象：落盘走 native 子进程的 `appapi.runner_save`（父进程多用户）。"""
    if not me:
        return _redirect(handler, "/app/login?next=%2Fapp%2Frunner")
    key = (form.get("key") or [""])[0].strip()
    val = (form.get("val") or [""])[0].strip()
    out = _api_call(int(me["user_id"]), "native",
                    {"fn": "runner_save", "args": [key, val]})
    if handler.headers.get("X-Requested-With") == "fetch":
        if out.get("ok"):
            return _json(handler, out)
        return _json(handler, {"ok": False, "error": out.get("error") or "没保存成功"}, 400)
    if not out.get("ok"):
        return _redirect(handler, "/app/runner?msg=" + urllib.parse.quote(
            "没保存：" + str(out.get("error") or "未知原因")))
    msg = "已恢复默认形象" if key == "reset" else "已保存"
    return _redirect(handler, "/app/runner?msg=" + urllib.parse.quote(msg))


def _weekreview_page(handler, me, qs: dict) -> None:
    """周复盘（网页版）：和 App 同一份 weekreview.render，渲染走子进程。"""
    uid = int(me["user_id"])
    html = _render(uid, "weekreview", qs)
    return _send_html(handler, _shell(html, "", _banner(uid)))


def _profile_page(handler, me, qs: dict) -> None:
    """画像与记忆（网页版）：和 App 同一份 ui.profile_page，渲染走子进程。

    渲染子进程按 GARMIN_HOME 读这个用户自己的库，表单里的数据就是他的。
    """
    uid = int(me["user_id"])
    html = _render(uid, "profile", qs)
    return _send_html(handler, _shell(html, "/app/me", _banner(uid)))


def _profile_post(handler, me, form: dict) -> None:
    """保存画像（网页版）：走 native 子进程的 appapi.memory_action。"""
    uid = int(me["user_id"])
    payload = {k: (v[0] if v else "") for k, v in form.items()}
    out = _api_call(uid, "native", {
        "fn": "memory_action",
        "args": ["profile", json.dumps(payload, ensure_ascii=False)],
    })
    if not out.get("ok"):
        return _redirect(handler, "/app/profile?msg=" + urllib.parse.quote(
            "没存上：" + str(out.get("error") or "未知原因")))
    return _redirect(handler, "/app/profile")


def _focus_post(handler, me, form: dict, act: str) -> None:
    """焦点首页写动作（网页版）。状态在用户自己的 data/home_focus.json，
    父进程是多用户的，所以走 native 子进程
    （`appapi.focus_action`，和 `/__focus/*` 同一套状态与埋点）。"""
    uid = int(me["user_id"])
    vals = {k: (form.get(k) or [""])[0]
            for k in ("ctx", "to", "topic", "k", "ms", "id", "verdict", "key", "mode")}
    if act == "feedback":
        # 结论反馈（采纳 / 没用）：和 App 一样写 memory.decision_feedback
        out = _api_call(uid, "native", {
            "fn": "memory_action",
            "args": ["feedback", json.dumps({"id": vals["id"],
                                             "verdict": vals["verdict"]},
                                            ensure_ascii=False)]})
        if not out.get("ok"):
            return _redirect(handler, "/app?msg=" + urllib.parse.quote(
                "没记上：" + str(out.get("error") or "未知原因")))
        _nxt = str(vals.get("next") or "").strip()
        return _redirect(handler, "/app/weekreview"
                         if _nxt in ("/weekreview", "/app/weekreview") else "/app")
    if act == "mute":
        # 主动洞察「以后别提醒这类」：key 经 topic 位传给 appapi.focus_action
        out = _api_call(uid, "native", {
            "fn": "focus_action",
            "args": ["mute", "", "", vals["key"], "", ""],
        })
        if not out.get("ok"):
            return _redirect(handler, "/app?msg=" + urllib.parse.quote(
                "没记上：" + str(out.get("error") or "未知原因")))
        return _redirect(handler, "/app")
    # 首页样式开关（/app/focus/mode）把 mode 放在 topic 位传给 appapi.focus_action
    out = _api_call(uid, "native", {
        "fn": "focus_action",
        "args": [act, vals["ctx"], vals["to"],
                 vals["mode"] if act == "mode" else vals["topic"], vals["k"], vals["ms"]],
    })
    if act == "event":
        return _json(handler, {"ok": bool(out.get("ok"))})
    if not out.get("ok"):
        return _redirect(handler, "/app?msg=" + urllib.parse.quote(
            "没改成：" + str(out.get("error") or "未知原因")))
    return _redirect(handler, "/app")


def _skin_post(handler, me, form: dict) -> None:
    """换皮肤：写操作换成 `/app/theme`（App 打的是 `/__theme`，只认本机）。

    落盘走 `native` 子进程里的 `appapi.set_theme` —— 父进程是多用户的，
    直接调 `theme.save()` 会写到服务器自己的 `data/theme.json` 上。
    """
    name = (form.get("theme") or [""])[0].strip()
    out = _api_call(int(me["user_id"]), "native",
                    {"fn": "set_theme", "args": [name]})
    if not out.get("ok"):
        return _redirect(handler, "/app/theme?msg=" + urllib.parse.quote(
            "没切换：" + str(out.get("error") or "未知原因")))
    # 网页版的页面是每次重新渲染的（`_render` 起子进程），没有 App 那层
    # `_RENDER_CACHE` 要清；`_send_html` 本身就是 no-store。
    return _redirect(handler, "/app/theme?msg=" + urllib.parse.quote("已切换皮肤"))


# ---------------------------------------------------------------- 清单/静态
def _manifest(handler) -> None:
    obj = {
        "name": "RunnerCoach", "short_name": "RunnerCoach",
        "start_url": "/app", "scope": "/",
        "display": "standalone", "background_color": "#070B12",
        "theme_color": "#070B12", "lang": "zh-CN",
        "icons": [
            {"src": "/app/icon-192.png", "sizes": "192x192", "type": "image/png"},
            {"src": "/app/icon-512.png", "sizes": "512x512", "type": "image/png"},
        ],
    }
    raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    handler.send_response(200)
    handler.send_header("Content-Type", "application/manifest+json; charset=utf-8")
    handler.send_header("Content-Length", str(len(raw)))
    handler.send_header("Cache-Control", "public, max-age=3600")
    handler.end_headers()
    handler.wfile.write(raw)
    handler.close_connection = True


def _sw(handler) -> None:
    js = """const C='rc-web-v1';
self.addEventListener('install',e=>{self.skipWaiting()});
self.addEventListener('activate',e=>{e.waitUntil(clients.claim())});
// 推送：服务器发过来的是同一份 JSON —— 新的 Safari（18.4+）自己就能按
// web_push:8030 那段渲染，根本不会跑到这里；老一点的内核走这一条，我们在
// 这里把它画成同样的通知。两条路必须显示同样的内容，否则「同一个提醒」在
// 新旧手机上长得不一样。
self.addEventListener('push',e=>{
  let d={};
  try{ d=e.data?e.data.json():{}; }catch(_){}
  const n=d.notification||{};
  const title=n.title||'RunnerCoach';
  const opts={body:n.body||'',lang:n.lang||'zh-CN',icon:'/app/icon-192.png',
              badge:'/app/icon-192.png',data:{url:n.navigate||'/app'}};
  e.waitUntil(self.registration.showNotification(title,opts));
});
self.addEventListener('notificationclick',e=>{
  e.notification.close();
  const url=(e.notification.data&&e.notification.data.url)||'/app';
  e.waitUntil(clients.matchAll({type:'window',includeUncontrolled:true})
    .then(list=>{
      for(const c of list){ if(c.url===url){ return c.focus(); } }
      return clients.openWindow(url);
    }));
});
self.addEventListener('fetch',e=>{
  const u=new URL(e.request.url);
  if(e.request.method!=='GET')return;
  if(u.pathname.startsWith('/app/icon-')||u.pathname==='/app/manifest.webmanifest'){
    e.respondWith(caches.open(C).then(c=>c.match(e.request).then(r=>r||fetch(e.request).then(x=>{c.put(e.request,x.clone());return x}))));
  }
});"""
    raw = js.encode("utf-8")
    handler.send_response(200)
    handler.send_header("Content-Type", "application/javascript; charset=utf-8")
    handler.send_header("Content-Length", str(len(raw)))
    handler.send_header("Cache-Control", "no-cache")
    handler.end_headers()
    handler.wfile.write(raw)
    handler.close_connection = True


def _icon(handler, name: str) -> None:
    f = WEB_DIR / "icons" / name
    if not f.is_file():
        return _send_html(handler, "not found", 404)
    raw = f.read_bytes()
    handler.send_response(200)
    handler.send_header("Content-Type", "image/png")
    handler.send_header("Content-Length", str(len(raw)))
    handler.send_header("Cache-Control", "public, max-age=86400")
    handler.end_headers()
    handler.wfile.write(raw)
    handler.close_connection = True


# ---------------------------------------------------------------- 登录中转
# 服务器（机房 IP）登不进佳明，只能请一台可信设备代登录。任务进 relay_jobs，
# 设备（组长的手机）来 /v1/relay/pull 领，登录完 /v1/relay/push 交回 Cookie。
RELAY_COOLDOWN = 600       # 同一用户 10 分钟内不重复排任务


def relay_enabled() -> bool:
    """有没有任何设备能当中转机。没有就根本不排任务，免得永远卡在 pending。

    两种来源：`RC_RELAY_USER` 白名单（组长指定的常开设备），或者组里有人
    自己开了「帮队友刷新」（`group_members.relay_share`）。
    """
    if str(getattr(_A(), "RC_RELAY_USER", "") or "").strip():
        return True
    return _groups().any_relay_worker()


def _groups():
    """组模块（groups.db）。取不到就返回一个什么都不认的替身。

    网页版和组服务是两个库，这里必须容错：组服务挂了不能让网页版同步一起挂。
    """
    try:
        import groups as G
        return G
    except Exception:      # noqa: BLE001
        class _Nil:
            def any_relay_worker(self):
                return False

            def is_relay_worker(self, uid):
                return False

            def share_relay(self, worker, target):
                return False
        return _Nil()


def _can_relay(worker: int, target: int) -> bool:
    """这台设备能不能替这个人登录。白名单之外只认同组 + 对方开了开关。"""
    try:
        return bool(_groups().share_relay(int(worker), int(target)))
    except Exception:      # noqa: BLE001
        return False


def relay_available(uid: int) -> bool:
    """**这个人**有没有可用的中转机。

    和 `relay_enabled()` 的区别很关键：那个问的是「全网有没有设备能干」，
    这个问的是「有没有人能替我干」。新用户刚注册、还没进组时，前者可能是
    True（别人的组里有志愿机），后者是 False——这种任务排进去永远不会有人
    领，只能把用户晾在那儿。

    白名单（`RC_RELAY_USER`）算全局兜底：那台设备能领任何人的任务，所以
    没进组的新用户靠它。
    """
    if str(getattr(_A(), "RC_RELAY_USER", "") or "").strip():
        return True
    try:
        return bool(_groups().relay_workers_for(int(uid)))
    except Exception:      # noqa: BLE001
        return False


def has_group(uid: int) -> bool:
    try:
        return bool(_groups().has_group(int(uid)))
    except Exception:      # noqa: BLE001
        return False


def request_relay(uid: int) -> bool:
    """给某个用户排一个「代登录」任务。没有账密、没人能替他登，都不排。"""
    if not relay_enabled():
        return False
    # 「全网有志愿机」不等于「有人能帮我」：没进组的新用户没人能领，
    # 排进去只会永远 pending，用户看到的是「等了半天没反应」。
    if not relay_available(uid):
        return False
    # 中转只处理佳明：服务器登录不了佳明才需要人代登，高驰是普通账密直连。
    if not _creds(uid, "garmin"):
        return False
    now = int(time.time())
    with _A().db() as c:
        row = c.execute(
            "SELECT id FROM relay_jobs WHERE user_id=? AND status IN "
            "('pending','running') LIMIT 1", (int(uid),)).fetchone()
        if row:
            return False
        last = c.execute(
            "SELECT status,message,finished FROM relay_jobs WHERE user_id=? "
            "ORDER BY id DESC LIMIT 1", (int(uid),)).fetchone()
        if last:
            cool = RELAY_COOLDOWN
            if str(last["status"]) == "error":
                # 需要人动手的失败：验证码要等人，其余（多半是密码错）也别刷
                cool = 6 * 3600 if "验证码" in str(last["message"] or "") else 1800
            elif str(last["status"]) == "wait":
                # 网络类失败：半小时后再试，别把中转机当靶子
                cool = 1800
            if now - int(last["finished"] or 0) < cool:
                return False
        c.execute("INSERT INTO relay_jobs(user_id,status,created) VALUES(?,?,?)",
                  (int(uid), "pending", now))
    return True


def relay_claim(worker: int = 0, super_ok: bool = False) -> dict | None:
    """中转机领一个任务。返回含明文密码的 dict，**不写日志、不回显**。

    两道门：

    1. **能不能领**：`super_ok`（白名单里的设备）随便领；否则只能领「和我在
       同一个组、且我自己开了帮队友」的那些人的任务。这一层是安全边界——
       没开开关的设备永远看不到别人的密码。
    2. **抢不抢得到**：`UPDATE ... AND status='pending'` 的 rowcount 做乐观锁，
       多台机同时领只有一个成功，不会各自登录同一个账号。

    候选任务最多看 8 条：前面几条可能都不归我，够多了就回去等下一轮，别把
    一次请求拖成几十次判断。
    """
    now = int(time.time())
    with _A().db() as c:
        rows = c.execute("SELECT id,user_id FROM relay_jobs"
                         " WHERE status='pending' ORDER BY id LIMIT 8").fetchall()
    for head in rows:
        target = int(head["user_id"])
        if not super_ok and not _can_relay(worker, target):
            continue
        with _A().db() as c:
            cur = c.execute("UPDATE relay_jobs SET status='running', started=?, "
                            "worker=? WHERE id=? AND status='pending'",
                            (now, int(worker), int(head["id"])))
            if cur.rowcount != 1:      # 被另一台抢走了，看下一个
                continue
            job = dict(c.execute("SELECT * FROM relay_jobs WHERE id=?",
                                 (int(head["id"]),)).fetchone())
        cr = _creds(int(job["user_id"]), "garmin")
        if not cr:
            relay_finish(int(job["id"]), error="这个账号没有保存佳明账号密码")
            return None
        try:
            password = _dec(str(cr["nonce"]), str(cr["ct"]))
        except Exception as e:      # noqa: BLE001
            relay_finish(int(job["id"]), error=f"解密失败：{type(e).__name__}")
            return None
        return {"job_id": int(job["id"]), "user_id": int(job["user_id"]),
                "email": str(cr["email"]), "password": password}
    return None


# 中转失败里，只有这几类需要本人动手（改密码 / 过验证码 / 解异常）；
# 其余都是网络、DNS、佳明 5xx 这种自己会好的，静默重试就行。
_RELAY_FATAL = ("密码", "验证码", "mfa", "锁", "locked", "disabled",
                "不存在", "invalid", "用户名")


def _relay_fatal(error: str) -> bool:
    e = (error or "").lower()
    return any(k.lower() in e for k in _RELAY_FATAL)


def _flag_action(uid: int, msg: str) -> None:
    """把「需要本人动手」的话挂到最近一次同步任务上，让横幅能显示出来。

    只改状态和文案、不动 finished：这一条本来就是那次失败的任务，改它不是
    伪造时间。用户在页面上看到的仍然是「数据更新于 11:30」，不会被骗。
    """
    try:
        with _A().db() as c:
            row = c.execute("SELECT id FROM web_jobs WHERE user_id=? "
                            "ORDER BY id DESC LIMIT 1", (int(uid),)).fetchone()
            if row:
                c.execute("UPDATE web_jobs SET status='error', message=? WHERE id=?",
                          (msg[:300], int(row["id"])))
            else:
                # 没有历史任务（例如上线后第一件事就是中转失败）：补一条，
                # 否则这句话没地方挂，用户永远看不到。
                c.execute("INSERT INTO web_jobs(user_id,status,message,created,"
                          "started,finished) VALUES(?,?,?,?,?,?)",
                          (int(uid), "error", msg[:300], int(time.time()),
                           0, int(time.time())))
    except sqlite3.Error:
        pass


def relay_finish(job_id: int, cookies=None, error: str = "",
                 worker: int | None = None) -> None:
    """中转机交回结果。成功就写会话并排队同步。

    `worker` 传了就要核对：这条任务是不是它领的。中转机之间互不设防的话，
    任何一台只要猜个 job_id 就能把别人的任务标记成成功或失败。
    """
    now = int(time.time())
    with _A().db() as c:
        row = c.execute("SELECT user_id,worker FROM relay_jobs WHERE id=?",
                        (int(job_id),)).fetchone()
    if not row:
        return
    if worker is not None and int(row["worker"] or 0) != int(worker):
        return
    uid = int(row["user_id"])
    if error or not cookies:
        reason = str(error or "没拿到登录态")[:200]
        fatal = _relay_fatal(reason)
        with _A().db() as c:
            c.execute("UPDATE relay_jobs SET status=?, message=?, finished=? "
                      "WHERE id=?", ("error" if fatal else "wait", reason, now,
                                     int(job_id)))
        if fatal:
            _flag_action(uid, "佳明登录没有成功：" + reason)
        return
    if isinstance(cookies, str):
        try:
            cookies = json.loads(cookies)
        except json.JSONDecodeError:
            return relay_finish(job_id, error="登录态不是合法 JSON")
    if not isinstance(cookies, list) or not cookies:
        return relay_finish(job_id, error="登录态是空的")
    names = {str(x.get("name") or "") for x in cookies if isinstance(x, dict)}
    if "JWT_WEB" not in names:
        return relay_finish(job_id, error="登录态里没有 JWT_WEB")
    home = _home(uid)
    (home / "data").mkdir(parents=True, exist_ok=True)
    path = home / "data" / "session.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cookies, ensure_ascii=False), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)
    with _A().db() as c:
        c.execute("UPDATE relay_jobs SET status='done', message=?, finished=? "
                  "WHERE id=?", ("已刷新登录态", now, int(job_id)))
    enqueue(uid)


PREHEAT_AHEAD = 40 * 60        # 剩余有效期不足 40 分钟就提前续
PREHEAT_HOURS = (7, 23)        # 只在白天预热，夜里没人看，不刷
PREHEAT_SEEN = 24 * 3600       # 只服务最近 24 小时打开过网页的人
PREHEAT_APP_ALIVE = 6 * 3600   # 手机 App 6 小时内推过会话，预热让路
_PREHEAT_AT = 0.0


def _jwt_exp(path) -> int:
    """读会话里 JWT_WEB 的 exp。拿不到就当「已过期」，让调用方去刷新。"""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    for c in data:
        if not isinstance(c, dict) or c.get("name") != "JWT_WEB":
            continue
        parts = str(c.get("value") or "").split(".")
        if len(parts) < 2:
            continue
        raw = parts[1] + "=" * (-len(parts[1]) % 4)
        try:
            payload = json.loads(base64.urlsafe_b64decode(raw))
            return int(payload.get("exp") or 0)
        except Exception:      # noqa: BLE001
            return 0
    return 0


def preheat_tick(force: bool = False) -> int:
    """会话快过期时，请中转机提前续一次，让网页「一打开就能同步」。

    三条约束，都是为了别把佳明账号刷出风控：
      1. 只服务最近 24 小时打开过网页的人；
      2. 只在 07:00–23:00；
      3. 手机 App 6 小时内推过会话就让路（它自己会续，两边别互踢）。
    """
    global _PREHEAT_AT
    if not relay_enabled():
        return 0
    now = time.time()
    if not force and now - _PREHEAT_AT < 300:
        return 0
    _PREHEAT_AT = now
    if not force and not (PREHEAT_HOURS[0] <= time.localtime(now).tm_hour
                          < PREHEAT_HOURS[1]):
        return 0
    try:
        with _A().db() as c:
            rows = c.execute("SELECT user_id FROM web_creds WHERE source='garmin'"
                             ).fetchall()
            seen = {int(r["user_id"]): int(r["at"])
                    for r in c.execute("SELECT user_id,at FROM web_seen")}
            push = {int(r["user_id"]): int(r["at"])
                    for r in c.execute("SELECT user_id,at FROM web_push")}
    except sqlite3.Error:
        return 0
    queued = 0
    for row in rows:
        uid = int(row["user_id"])
        if now - seen.get(uid, 0) > PREHEAT_SEEN:
            continue
        if now - push.get(uid, 0) < PREHEAT_APP_ALIVE:
            continue
        exp = _jwt_exp(_home(uid) / "data" / "session.json")
        if exp and exp - now > PREHEAT_AHEAD:
            continue
        if request_relay(uid):
            queued += 1
    return queued


# ---------------------------------------------------------------- 推送
# iPhone 网页版没有后台执行（iOS 不支持 Background Sync），所以「跑完提醒」
# 只能由**服务器**推过去：PWA + Web Push。三条限制写在界面上，不糊弄用户：
#   1. 必须是「添加到主屏幕」的网页，Safari 标签页收不到；
#   2. 通知权限要用户点一下（Safari 的硬要求，不是我们没做）；
#   3. 每次推送必须显示一条通知，不能静默。
# 加密/签名在 `server/webpush.py`（纯 Python，RFC 8291 + 8292）。
# ---------------------------------------------------------------- 推送
_PUSH_JS = r"""(function(){
  var box=document.getElementById('pushbox'); if(!box) return;
  var btn=document.getElementById('pushbtns'), note=document.getElementById('pushnote');
  var pub=box.getAttribute('data-pub');
  // iOS 只允许「主屏幕上的网页」收推送；Safari 标签页里连权限框都弹不出来。
  var standalone=(window.matchMedia&&window.matchMedia('(display-mode: standalone)').matches)
                 || window.navigator.standalone===true;
  var isIOS=/iP(hone|ad|od)/.test(navigator.userAgent);
  function key(s){
    var p=s.replace(/-/g,'+').replace(/_/g,'/');
    p=p+'='.repeat((4-p.length%4)%4);
    var raw=atob(p), a=new Uint8Array(raw.length);
    for(var i=0;i<raw.length;i++) a[i]=raw.charCodeAt(i);
    return a;
  }
  function post(url, body){
    return fetch(url,{method:'POST',credentials:'same-origin',
      headers:{'Content-Type':'application/x-www-form-urlencoded'},
      body:body||''}).then(function(r){return r.json();});
  }
  function paint(sub){
    btn.innerHTML='';
    if(sub){
      note.textContent='已开启：跑完、数据同步到，就响这一下（同步间隔 5 分钟）。';
      var t=document.createElement('button');
      t.type='button'; t.className='btn'; t.textContent='发一条测试通知';
      t.onclick=function(){
        t.disabled=true; t.textContent='正在发…';
        post('/app/push/test').then(function(j){
          note.textContent=j.ok?'已发送，几秒内应该会响':'没发出去：'
            +(j.reason||'所有订阅都失败了');
          t.disabled=false; t.textContent='发一条测试通知';
        }).catch(function(){ note.textContent='没发出去：网络断了'; t.disabled=false; });
      };
      var off=document.createElement('button');
      off.type='button'; off.className='btn'; off.textContent='关闭提醒';
      off.onclick=function(){
        sub.unsubscribe().then(function(){
          return post('/app/push/unsubscribe','endpoint='+encodeURIComponent(sub.endpoint));
        }).then(function(){ paint(null); });
      };
      btn.appendChild(t); btn.appendChild(off);
      return;
    }
    note.textContent='跑完数据同步到之后，手机响一下。';
    var on=document.createElement('button');
    on.type='button'; on.className='btn primary'; on.textContent='开启跑完提醒';
    on.onclick=function(){
      // 权限必须在点击的同一个手势里问，晚一步 Safari 就不弹了
      Notification.requestPermission().then(function(perm){
        if(perm!=='granted'){
          note.textContent='通知被拒绝了。到「设置 → 通知 → RunnerCoach」里打开，再回来点一次。';
          return;
        }
        return navigator.serviceWorker.ready.then(function(reg){
          return reg.pushManager.subscribe({userVisibleOnly:true,
                                            applicationServerKey:key(pub)});
        }).then(function(sub){
          var k=sub.toJSON().keys||{};
          return post('/app/push/subscribe',
            'endpoint='+encodeURIComponent(sub.endpoint)
            +'&p256dh='+encodeURIComponent(k.p256dh||'')
            +'&auth='+encodeURIComponent(k.auth||''));
        }).then(function(){ paint(true); });
      }).catch(function(e){
        note.textContent='开不了通知：'+(e&&e.message||e);
      });
    };
    btn.appendChild(on);
  }
  if(!('serviceWorker' in navigator)||!('PushManager' in window)||!pub){
    note.textContent='这个浏览器不支持通知（iPhone 要 iOS 16.4 以上）。';
    return;
  }
  if(isIOS&&!standalone){
    note.innerHTML='先把它<b>添加到主屏幕</b>：Safari 里点「分享」→「添加到主屏幕」，'
      +'再从桌面图标打开这一页，就能开提醒。';
    return;
  }
  navigator.serviceWorker.ready.then(function(reg){
    reg.pushManager.getSubscription().then(paint).catch(function(){paint(null);});
  });
})();"""

PUSH_EVERY = 5 * 60        # 订阅了提醒的人，轮询压到 5 分钟（跑完 5~8 分钟可见）


def _push_keys() -> dict:
    """VAPID 密钥，第一次用时自动生成（`data/vapid.json`，0600）。"""
    import webpush

    return webpush.load_keys(APP_DIR / "data" / "vapid.json")


def _push_subs(uid: int) -> list[dict]:
    """这台用户的所有订阅。**表不存在也要能返回空**：这个函数在「我的」页
    渲染路径上，一个没跑过迁移的库不该让整页 500（本地预览就踩到了）。"""
    try:
        with _A().db() as c:
            return [dict(r) for r in c.execute(
                "SELECT * FROM push_subs WHERE user_id=? ORDER BY id", (int(uid),))]
    except sqlite3.Error:
        return []


def _push_store(uid: int, endpoint: str, p256dh: str, auth: str, ua: str) -> None:
    with _A().db() as c:
        c.execute("INSERT OR REPLACE INTO push_subs"
                  "(user_id,endpoint,p256dh,auth,ua,at,ok_at,fail)"
                  " VALUES(?,?,?,?,?,?,COALESCE((SELECT ok_at FROM push_subs"
                  " WHERE endpoint=?),0),0)",
                  (int(uid), endpoint, p256dh, auth, ua[:200], int(time.time()),
                   endpoint))


def _push_drop(endpoint: str) -> None:
    with _A().db() as c:
        c.execute("DELETE FROM push_subs WHERE endpoint=?", (endpoint,))


def _push_log(msg: str) -> None:
    """推送相关的失败记一行（`data/push.log`，超过 64 KB 就截半）。

    为什么不写进任务 message：推送失败不影响同步，写进横幅只会让人以为
    「同步坏了」。但要能事后查「为什么手机没收到」——那就得有日志。
    """
    try:
        p = APP_DIR / "data" / "push.log"
        p.parent.mkdir(parents=True, exist_ok=True)
        try:
            if p.stat().st_size > 64 * 1024:
                p.write_text("", encoding="utf-8")
        except OSError:
            pass
        with p.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%m-%d %H:%M:%S')} {msg[:300]}\n")
    except OSError:
        pass


def push_to(uid: int, payload: dict) -> dict:
    """给这个用户的所有设备推一条。返回 {ok, sent, gone}。

    失败**不影响同步**：推送服务抖一下、订阅过期，都只是少一条通知。
    """
    import webpush

    subs = _push_subs(uid)
    if not subs:
        return {"ok": False, "sent": 0, "gone": 0, "reason": "没有订阅"}
    try:
        keys = _push_keys()
    except Exception as e:        # noqa: BLE001 - 磁盘满 / 权限不对
        _push_log(f"密钥不可用：{e}")
        return {"ok": False, "sent": 0, "gone": 0, "reason": str(e)}
    sent = gone = 0
    for sub in subs:
        r = webpush.send(sub, keys, payload)
        if r.get("ok"):
            sent += 1
            with _A().db() as c:
                c.execute("UPDATE push_subs SET ok_at=?, fail=0 WHERE endpoint=?",
                          (int(time.time()), sub["endpoint"]))
        elif r.get("status") in (404, 410):
            # 设备卸载了 / 订阅被系统回收：这条以后都不会成功，删掉
            _push_drop(sub["endpoint"])
            gone += 1
        else:
            with _A().db() as c:
                c.execute("UPDATE push_subs SET fail=fail+1 WHERE endpoint=?",
                          (sub["endpoint"],))
            _push_log("%s → %s %s" % (sub["endpoint"][:48], r.get("status"),
                                      r.get("error")))
    return {"ok": sent > 0, "sent": sent, "gone": gone, "reason": ""}


def _public_base() -> str:
    """推送里要绝对地址（点通知直接进活动图）。"""
    env = (os.environ.get("RC_PUBLIC_BASE") or "").strip().rstrip("/")
    return env or "https://runnercoach.cn"


def _newest_activity(uid: int) -> dict | None:
    """从用户库里读最新一条活动（只读、不 import garmin_cn）。"""
    db = _home(uid) / "data" / "garmin.db"
    if not db.is_file():
        return None
    try:
        c = sqlite3.connect("file:%s?mode=ro" % db.as_posix(), uri=True, timeout=5)
        c.row_factory = sqlite3.Row
        try:
            r = c.execute("SELECT activity_id,date,type,name,duration_s,"
                          "distance_m,pace_s_km,avg_hr FROM activities"
                          " ORDER BY date DESC, start_ts DESC LIMIT 1").fetchone()
        finally:
            c.close()
    except sqlite3.Error:
        return None
    return dict(r) if r else None


def notify_new_activity(uid: int, new_count: int = 0) -> dict:
    """同步落库后推一条「刚跑完」。只推**今天**的活动，补历史不打扰。"""
    a = _newest_activity(uid)
    if not a:
        return {"ok": False, "sent": 0, "gone": 0, "reason": "没有活动"}
    if str(a.get("date") or "") != time.strftime("%Y-%m-%d"):
        return {"ok": False, "sent": 0, "gone": 0, "reason": "最新的不是今天的"}
    km = float(a.get("distance_m") or 0) / 1000.0
    pace = int(a.get("pace_s_km") or 0)
    kind = "跑" if str(a.get("type") or "").startswith(("running", "treadmill",
                                                       "trail", "track")) else "练"
    if km >= 0.1:
        head = f"刚{kind}完：{km:.2f} km"
        if pace:
            head += f" · {pace // 60}'{pace % 60:02d}\"/km"
    else:
        mins = int(round(float(a.get("duration_s") or 0) / 60))
        head = f"刚{kind}完：{mins} 分钟"
    bits = [str(a.get("name") or "").strip()]
    if a.get("avg_hr"):
        bits.append(f"均心率 {int(a['avg_hr'])}")
    body = " · ".join(x for x in bits if x) or "点开看这次的解读"
    payload = {
        # Declarative Web Push（Safari 18.4+）：浏览器自己按这段 JSON 渲染，
        # 不用启动 service worker。老一点的内核走下面 SW 的 push 事件，
        # 两边读的是同一份内容，不用维护两套。
        "web_push": 8030,
        "notification": {
            "title": head,
            "body": body,
            "navigate": f"{_public_base()}/app/act?aid={a.get('activity_id')}",
            "lang": "zh-CN",
        },
    }
    return push_to(uid, payload)


# ---------------------------------------------------------------- 跨年年报提醒
# 记号文件：`data/year_push_<年>`，一年一条，跟 tick 的 10 分钟节奏配合防重。
YEAR_PUSH_MARK = "year_push"


def year_push(now: dt.datetime | None = None) -> dict:
    """12 月 31 日 22 点后，给开了网页推送的人发「年报已就绪」。

    由 `tick.py` 每 10 分钟调；只在窗口内（22:00–23:59 北京时间）、一年一次。
    没订阅（`push_subs` 为空）就静默跳过——网页推送本身是可选能力。
    """
    now = now or (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=8))
    if (now.month, now.day) != (12, 31) or now.hour < 22:
        return {"ok": True, "skip": "not_now"}
    year = now.year
    mark = APP_DIR / "data" / f"{YEAR_PUSH_MARK}_{year}"
    if mark.exists():
        return {"ok": True, "skip": "sent"}
    try:
        with _A().db() as c:
            uids = [int(r["user_id"]) for r in c.execute(
                "SELECT DISTINCT user_id FROM push_subs")]
    except sqlite3.Error:
        uids = []
    payload = {
        "web_push": 8030,
        "notification": {
            "title": f"{year} 年报已就绪",
            "body": "12 屏，回顾这一年的跑步。点开翻开看看。",
            "navigate": f"{_public_base()}/app/year",
            "lang": "zh-CN",
        },
    }
    sent = gone = 0
    for uid in uids:
        try:
            r = push_to(uid, payload)
            sent += int(r.get("sent") or 0)
            gone += int(r.get("gone") or 0)
        except Exception as e:      # noqa: BLE001 - 一台设备失败不能拦住其它人
            _push_log(f"year_push uid={uid} {type(e).__name__}: {e}")
    try:
        mark.parent.mkdir(parents=True, exist_ok=True)
        mark.write_text(str(int(time.time())), encoding="utf-8")
    except OSError:
        pass
    return {"ok": True, "users": len(uids), "sent": sent, "gone": gone}


# ---------------------------------------------------------------- 自动轮询
# 网页版没有后台定时器：没人打开页面，数据就一直是旧的。原来只在「打开页面」
# 时排一次（`_auto_sync`，15 分钟节流），所以「一进来就是新的」只在用户连着
# 访问时成立；隔半天再进来，看到的仍是半天前那份。
#
# 现在让 worker 空闲时顺带当调度器：给「最近打开过、又有一阵没同步」的人排
# 一次。四条约束，避免变成给所有人做全量轮询：
#   1. 只看最近 3 天打开过网页的人（不活跃的账号不值得占队列）；
#   2. 距上次**日常同步**至少 15 分钟才再排——和 App 的 JobScheduler 周期
#      （15 分钟，系统允许的最小值）对齐，页面上「数据更新于」的粒度就在这；
#   3. 最新一条是 error（要用户动手，比如 key 过期）时 24 小时内不再重试，
#      否则每半小时把同一个错误写一遍，横幅永远在闪；
#   4. 每轮最多排 AUTO_PER_TICK 个，队列不会被一次扫描灌满。
AUTO_EVERY = 60               # 每 60 秒最多扫一次
AUTO_POLL_AFTER = 15 * 60     # 15 分钟没同步就排一次（同 App 的周期）
AUTO_SEEN = 3 * 86400         # 只看最近 3 天打开过的人
AUTO_ERROR_HOLD = 24 * 3600   # 等用户动手的错误，24 小时内不再试
AUTO_PER_TICK = 5
# 历史补全：与 App 同一套游标（meta.backfill_cursor），后台一段一段往前补。
# 一段 60 天（App 是 180），因为服务器上一个任务限 300 秒、还可能有人排队。
BACKFILL_EVERY = 15 * 60
BACKFILL_SPAN = 60
_AUTO_AT = 0.0


def _meta_of_user(uid: int, key: str) -> str:
    """直接读用户库里一个 meta 键（只读、不 import garmin_cn）。"""
    db = _home(uid) / "data" / "garmin.db"
    if not db.is_file():
        return ""
    try:
        c = sqlite3.connect("file:%s?mode=ro" % db.as_posix(), uri=True, timeout=5)
        try:
            r = c.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
            return str(r[0] or "") if r else ""
        finally:
            c.close()
    except sqlite3.Error:
        return ""


def _user_daily_gap(uid: int, start: str, end: str, min_gap: int = 15) -> bool:
    """用户库里 `daily` 有没有一段连续 ≥15 天完全没记录。

    只读、只查日期，不 import garmin_cn。用途只有一个：让「补过但补漏了」的
    账号能重新排一次补历史——2026-11-27 之前，API 通道一段 60 天只补最后
    10 天，游标却跳 60 天，中间的空洞再也不会被碰到（`backfill_done_at`
    已经写了，`_backfill_due` 永远返回 False）。
    """
    db = _home(uid) / "data" / "garmin.db"
    if not db.is_file():
        return False
    try:
        c = sqlite3.connect("file:%s?mode=ro" % db.as_posix(), uri=True, timeout=5)
        try:
            rows = c.execute("SELECT date FROM daily WHERE date BETWEEN ? AND ?",
                             (str(start)[:10], str(end)[:10])).fetchall()
        finally:
            c.close()
    except sqlite3.Error:
        return False
    have = {str(r[0])[:10] for r in rows}
    try:
        d = dt.date.fromisoformat(str(start)[:10])
        stop = dt.date.fromisoformat(str(end)[:10])
    except ValueError:
        return False
    run = 0
    while d <= stop:
        if d.isoformat() in have:
            run = 0
        else:
            run += 1
            if run >= min_gap:
                return True
        d += dt.timedelta(days=1)
    return False


def _backfill_due(uid: int, now: float) -> bool:
    """这个用户现在该不该排一段历史补全。

    三道闸，都只读本地、不联网：
    - 既没有佳明登录态、也没有官方 API 密钥就没得补（有 key 时
      `_backfill_garmin` 走 `sync_range` 的 API 通道，网页版无 App 的用户也能补历史）；
    - 已经补到最早了（`appapi` 落过 `backfill_done_at`）；
    - 上一段补完不到 15 分钟——一段 60 天有上百次请求，不能连着打。
    """
    if (not (_home(uid) / "data" / "session.json").is_file()
            and not _has_key(uid)
            and not (_home(uid) / "data" / "coros_auth.json").is_file()):
        return False
    if _meta_of_user(uid, "backfill_done_at"):
        # 「补完了」也可能是假象：2026-11-27 之前 API 通道一段只补最后 10 天，
        # 游标照样往前跳，中间的空洞再也碰不到。这里再看一眼本地：补完标记
        # 在、但 daily 里有一大段连续的空白，就放行一次（`appapi` 那边会重置
        # 游标，并把 `backfill_healed_at` 落盘，只做一次）。
        if _meta_of_user(uid, "backfill_healed_at"):
            return False
        _e = _meta_of_user(uid, "earliest_activity")
        if _e and _user_daily_gap(uid, _e, dt.date.today().isoformat()):
            return True
        return False
    try:
        with _A().db() as c:
            r = c.execute("SELECT finished FROM web_jobs WHERE user_id=? AND "
                          "kind='backfill' AND status IN ('done','wait') "
                          "ORDER BY id DESC LIMIT 1", (int(uid),)).fetchone()
    except sqlite3.Error:
        return False
    if r and int(r["finished"] or 0) and now - int(r["finished"]) < BACKFILL_EVERY:
        return False
    return True


def auto_tick(force: bool = False) -> int:
    """给「有一阵没同步」的网页用户补一次，返回排了几个。

    不碰中转、不碰预热：那两条有自己的节奏（见 `preheat_tick` / `request_relay`）。
    这里只做一件事——把「页面打开时那次同步」搬到后台定时做，让用户打开就
    直接看到新数据，而不是自己等两三秒。
    """
    global _AUTO_AT
    now = time.time()
    if not force and now - _AUTO_AT < AUTO_EVERY:
        return 0
    _AUTO_AT = now
    try:
        with _A().db() as c:
            rows = c.execute("""
                SELECT s.user_id AS uid,
                       -- 只认**日常同步**的 finished。历史补全也算 done 的话，
                       -- 每 15 分钟一段的补全会一直把「该同步了」这个钟拨回去，
                       -- 日常同步永远排不上——线上就这么坏过一次：跑完 15 分钟，
                       -- 库里连今天那条活动都没有，队列里全是 backfill。
                       (SELECT MAX(finished) FROM web_jobs
                          WHERE user_id=s.user_id AND status='done'
                            AND kind='sync') AS last_done,
                       (SELECT status FROM web_jobs WHERE user_id=s.user_id
                          ORDER BY id DESC LIMIT 1) AS last_state,
                       (SELECT finished FROM web_jobs WHERE user_id=s.user_id
                          ORDER BY id DESC LIMIT 1) AS last_fin,
                       (SELECT COUNT(*) FROM web_jobs WHERE user_id=s.user_id
                          AND status IN ('pending','running')) AS live,
                       -- 开了「跑完提醒」的人轮询要更勤（5 分钟）：他要的是
                       -- 跑完不久手机响一下，15 分钟的粒度对这件事太粗。
                       EXISTS(SELECT 1 FROM push_subs
                                WHERE user_id=s.user_id) AS push_on
                  FROM web_seen s WHERE s.at > ?""",
                             (int(now - AUTO_SEEN),)).fetchall()
    except sqlite3.Error:
        return 0

    queued = 0
    for r in rows:
        if queued >= AUTO_PER_TICK:
            break
        uid = int(r["uid"])
        if int(r["live"] or 0):
            continue
        # 有新任务在跑/在等的时候不重复排（enqueue 也会再挡一次，这里先省查询）
        last_done = int(r["last_done"] or 0)
        last_fin = int(r["last_fin"] or 0)
        last_state = str(r["last_state"] or "")
        if last_state == "error" and last_fin and now - last_fin < AUTO_ERROR_HOLD:
            continue
        if not (_has_key(uid) or _creds(uid)
                or (_home(uid) / "data" / "session.json").is_file()
                or (_home(uid) / "data" / "coros_auth.json").is_file()):
            continue          # 什么源都没连，排了也是空转
        # 日常同步：默认 15 分钟一轮；开了跑完提醒的人压到 5 分钟。
        # 没到点的空档用来补历史（一段 60 天），和 App 同一个游标。
        every = PUSH_EVERY if int(r["push_on"] or 0) else AUTO_POLL_AFTER
        if last_done and now - last_done < every:
            if _backfill_due(uid, now) and enqueue(uid, "backfill"):
                queued += 1
            continue
        if enqueue(uid):
            queued += 1
    return queued


def enqueue(uid: int, kind: str = "sync") -> bool:
    """排一个任务。同一用户同时只允许一个（同步和补全也互斥）。

    返回是否真的排上了：补历史要靠它判断「这一轮是不是已经排过」。
    """
    with _A().db() as c:
        row = c.execute("SELECT id, kind, status FROM web_jobs WHERE user_id=? AND "
                        "status IN ('pending','running') LIMIT 1",
                        (int(uid),)).fetchone()
        if row:
            # 用户按了「下拉同步」时队列里可能正躺着一截**还没开跑**的补全。
            # 直接拒绝的话，这一下拉就没有任何效果（用户看到的是「同步中…」
            # 然后数据还是旧的）。补全可以等，日常同步不能等——把它换成同步。
            if (str(kind or "sync") == "sync"
                    and str(row["status"]) == "pending"
                    and str(row["kind"]) == "backfill"):
                c.execute("UPDATE web_jobs SET kind='sync' WHERE id=?",
                          (int(row["id"]),))
                return True
            return False
        c.execute("INSERT INTO web_jobs(user_id,status,created,kind) "
                  "VALUES(?,?,?,?)",
                  (int(uid), "pending", int(time.time()), str(kind or "sync")))
    return True


def _claim():
    A = _A()
    with A.db() as c:
        try:
            c.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError:
            return None
        row = c.execute("SELECT * FROM web_jobs WHERE status='pending' "
                        "ORDER BY id LIMIT 1").fetchone()
        if not row:
            return None
        c.execute("UPDATE web_jobs SET status='running', started=? WHERE id=?",
                  (int(time.time()), int(row["id"])))
        return dict(row)


def _finish(job_id: int, ok: bool, message: str, status: str = "") -> None:
    """收尾。status 明确写出来时优先用它。

    `wait` = 后台正在自己抢救（中转会来登、等它上线），**用户不需要做任何事**，
    所以界面上一声不响。`error` 只留给「必须本人动手」的情况——页面上凡是
    显示出来的字，都应当对应一个用户能执行的动作，否则就是噪音。
    """
    st = status or ("done" if ok else "error")
    with _A().db() as c:
        c.execute("UPDATE web_jobs SET status=?, message=?, finished=? WHERE id=?",
                  (st, message[:300], int(time.time()), int(job_id)))


def _run_job(job: dict) -> None:
    uid = int(job["user_id"])
    try:
        kind = str(job["kind"] or "sync")
    except (IndexError, KeyError):     # 老库补列之前排进来的行
        kind = "sync"
    # 佳明只认「登录态」和「官方 API 密钥」：服务器上不再保存密码，密码登录
    # 会被佳明的人机验证挡住（见 `_connect_post`）。所以这里不再读 `web_creds`——
    # 老库里的那行密码只会让人误以为「有凭据」，实际同步必然 401。
    has_session = (_home(uid) / "data" / "session.json").exists()
    # 官方 API 密钥是最省事的一条：只读、长期、不用密码。
    # 它自己的调用在子进程里按 GARMIN_HOME 读盘，父进程只要知道「有没有」。
    has_key = _has_key(uid)
    # 高驰连上之后**只留 token**（`data/coros_auth.json`），`web_creds` 里
    # 没有它的条目了。这里必须认这条路，否则「连接成功却同步不动」——
    # 会被判成「还没有连接数据源」。
    has_coros = (_home(uid) / "data" / "coros_auth.json").is_file()
    if not has_session and not has_key and not has_coros:
        return _finish(int(job["id"]), False, "还没有连接数据源，需要先连接一次")
    password, email = "", ""
    # 按「盘上有谁的 token」选通道：佳明优先（一用户一主源），
    # 佳明一条通道都没有时才走高驰。
    source = "garmin" if (has_session or has_key) else "coros"
    st = _stats(uid)
    days = 30 if st["days"] == 0 else 3
    env = os.environ.copy()
    env["GARMIN_HOME"] = str(_home(uid))
    env["PYTHONPATH"] = str(APP_DIR) + os.pathsep + str(APP_DIR.parent)
    env["PYTHONUNBUFFERED"] = "1"
    if kind == "backfill":
        # 补历史不看 days：按游标一次补一段，App 那边是同一个游标
        payload = json.dumps({"action": "backfill", "source": source,
                              "email": email, "password": password,
                              "span": BACKFILL_SPAN}, ensure_ascii=False)
    else:
        payload = json.dumps({"source": source, "email": email,
                              "password": password, "days": days},
                             ensure_ascii=False)
    try:
        p = subprocess.run([sys.executable, str(APP_DIR / "web_sync.py")],
                           input=payload, env=env, cwd=str(APP_DIR),
                           capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        # 佳明慢/网络卡：下一轮再来，不用惊动用户
        return _finish(int(job["id"]), False,
                       "补历史超时，稍后重试" if kind == "backfill" else "同步超时，稍后重试",
                       status="wait")
    out = {}
    for line in reversed((p.stdout or "").strip().splitlines()):
        try:
            out = json.loads(line)
            break
        except ValueError:
            continue
    if out.get("ok"):
        if kind == "backfill":
            if not out.get("ran"):
                return _finish(int(job["id"]), True,
                               "历史已补齐" if out.get("done")
                               else "这次没补（没有登录态）")
            seg = f"{out.get('start') or ''} ~ {out.get('end') or ''}"
            tail = ("，已到最早记录" if out.get("done")
                    else f"，下一段从 {out.get('cursor')} 往前")
            return _finish(int(job["id"]), True, f"历史补全 {seg}{tail}")
        # 网页版也要进小组榜。`group_daily` **只有 App 的 report_group() 会写**，
        # 网页用户（iPhone / 微信里打开）没人推 —— 于是「先用 App、后来只在网页
        # 看」的人，榜单停在他最后一次用 App 的那天（2026-11-28 CocoTang 停在
        # 11-21，可他的活动天天都在同步进来）。这里幂等重写最近 30 天；
        # 失败只记日志，不影响这次同步的结果。
        try:
            import groups as _G

            _G.report_from_home(uid, _home(uid))
        except Exception as e:        # noqa: BLE001
            _push_log("小组上报失败：%s: %s" % (type(e).__name__, e))
        new_n = int(out.get("new") or 0)
        if new_n:
            # 有新活动就顺手推一条「刚跑完」。推送失败不改任务结果——手机上
            # 少一条通知，不该让整次同步显示成失败。
            try:
                notify_new_activity(uid, new_n)
            except Exception as e:        # noqa: BLE001
                _push_log("notify 失败：%s: %s" % (type(e).__name__, e))
        return _finish(int(job["id"]), True,
                       f"新增 {new_n} 条，{out.get('seconds', '?')} 秒")
    msg = str(out.get("error") or "").strip()
    if not msg:
        lines = (p.stderr or "").strip().splitlines()
        msg = lines[-1] if lines else "同步失败"
    if out.get("need_key"):
        # 密钥失效且会话也不行：让用户去换一张，别把人引到「重新登录」——
        # 他手里有一张坏 key，换 key 比再登一次快，也不会以为密码丢了。
        return _finish(int(job["id"]), False,
                       "佳明 API 密钥失效了，去换一张")
    if out.get("need_mfa"):
        # 验证码只能本人完成。这里**故意不排中转**：让中转机去撞一次验证码
        # 只是多刷一次登录，反而更容易把账号挡在风控里。
        return _finish(int(job["id"]), False,
                       "佳明这次要验证码，用手机登录一次就好")
    if out.get("need_login"):
        if source == "coros":
            # 高驰 token 失效只能重新连接高驰；别去排佳明中转（2026-12-19）
            return _finish(int(job["id"]), False,
                           "高驰登录已过期，去账号页重新连接高驰就好")
        # 有账密：排给中转机，后台自己救，用户什么都不用做
        if request_relay(uid):
            return _finish(int(job["id"]), False,
                           "登录态过期，等中转机刷新", status="wait")
        # 没人能替他登：把「为什么没人」说清楚，用户才知道下一步点哪
        if not has_group(uid):
            return _finish(int(job["id"]), False,
                           "登录过期了：加入小组后，队里开了「帮队友」的手机"
                           "可以自动帮你刷新；也可以重新连接一次佳明")
        return _finish(int(job["id"]), False,
                       "登录过期了：队里暂时没人开「帮队友」，重新连接一次佳明就好")
    # 网络抖动、佳明 5xx、DNS 抽风这类：静默，下一轮自己会好
    return _finish(int(job["id"]), False, msg, status="wait")


STUCK_AFTER = 600        # 一条任务跑超过 10 分钟就算卡住


def _reset_stuck() -> None:
    """把卡住的 running 任务放回 pending。

    subprocess 有 300 秒超时，正常不会到 10 分钟；真到了就是进程异常退出
    （重启、被 OOM 杀掉）留下的僵尸记录。不清理的话，`_claim` 永远拿不到它，
    但页面上 `_fresh_line` 看到最新的 running 就会一直显示「正在同步」。
    """
    try:
        with _A().db() as c:
            c.execute("UPDATE web_jobs SET status='pending', started=0"
                      " WHERE status='running' AND started < ?",
                      (int(time.time()) - STUCK_AFTER,))
    except sqlite3.Error:
        pass


def _worker_loop() -> None:
    while True:
        # 预热：会话快过期就请中转机提前续（未配中转机 / 不在时段时直接返回）
        try:
            preheat_tick()
        except Exception:      # noqa: BLE001 - 预热坏了不能拖死同步队列
            pass
        # 轮询：给「最近打开过、又有一阵没同步」的人排一次，让网页版也是
        # 打开即是新的（自己 60 秒节流，队列忙的时候排进来也要等）
        try:
            auto_tick()
        except Exception:      # noqa: BLE001 - 轮询坏了不能拖死同步队列
            pass
        job = _claim()
        if not job:
            _reset_stuck()
            time.sleep(5)
            continue
        try:
            _run_job(job)
        except Exception as e:      # noqa: BLE001 - worker 不能死
            try:
                _finish(int(job["id"]), False, f"{type(e).__name__}: {e}")
            except Exception:      # noqa: BLE001
                pass


def _tc_sweep() -> None:
    """启动后把「没转完」的视频补上。

    重启服务会把正在跑的 ffmpeg 一起杀掉（systemd 默认杀整个 cgroup），
    素材就永远停在 `tc: doing`，页面一片黑（2026-11-29 用户报「看不到任何
    内容」）。这里只负责**排队**：真正的转码是 detach 出去的独立进程，
    父进程退不退都不影响；`fail` 不重排（真转不了，重试只是烧 CPU）。
    """
    time.sleep(8)                     # 让首页预热和首屏请求先走
    try:
        from garmin_cn import transcode as TC

        n = TC.sweep_all(USERS_DIR)
        if n:
            print(f"√ 补排转码 {n} 个视频", flush=True)
    except Exception:                 # noqa: BLE001 - 补漏失败不影响服务
        pass


def start_worker() -> None:
    global WORKER_STARTED
    with _WORKER_LOCK:
        if WORKER_STARTED:
            return
        WORKER_STARTED = True
        threading.Thread(target=_worker_loop, daemon=True, name="web-sync").start()
        threading.Thread(target=_tc_sweep, daemon=True, name="web-tc").start()


# ---------------------------------------------------------------- 路由入口
def handle_get(handler) -> None:
    u = urllib.parse.urlsplit(handler.path)
    path = u.path.rstrip("/") or "/app"
    qs = urllib.parse.parse_qs(u.query)
    me = _me(handler)

    if path == "/app/manifest.webmanifest":
        return _manifest(handler)
    if path == "/app/sw.js":
        return _sw(handler)
    if path.startswith("/app/icon-") and path.endswith(".png"):
        return _icon(handler, path.rsplit("/", 1)[-1])
    if path.startswith("/app/static/"):
        return _static(handler, path[len("/app/static/"):])
    if path == "/app/sync/status":
        # 页面里的下拉刷新轮询它。未登录给 401 JSON：返回 303 的话 fetch 会
        # 拿到一整页登录 HTML，JS 解析失败只能报「网络不通」。
        if not me:
            return _json(handler, {"ok": False, "error": "登录已过期，刷新页面重登"})
        return _json(handler, _sync_state(int(me["user_id"])))
    if path == "/app/lang/preview":
        return _lang_preview(handler, qs)
    if path == "/app/login":
        if me:
            # 已登录还点进来：去本来要去的地方，别白走一趟
            return _redirect(handler, _safe_next((qs.get("next") or [""])[0]) or "/app")
        return _login_page(handler, qs)
    if path == "/app/privacy":
        return _privacy_page(handler, me)
    if path == "/app/help":
        # 帮助页和隐私页一样「不依赖用户自己的数据」，但仍走渲染子进程：
        # `ui.page` 里的中英文偏好来自这个用户的 config.json，父进程是多用户的。
        return _help_page(handler, me)
    if path == "/app/theme":
        return _skin_page(handler, me, qs)
    if path == "/app/runner":
        return _runner_page(handler, me, qs)
    if path == "/app/logout":
        # 退出同时清「等验证码」的那个 Cookie，否则下次打开直接进第二步
        return _redirect(handler, "/app/login",
                         headers=[("Set-Cookie", f"{COOKIE}=; Path=/; HttpOnly; "
                                   "SameSite=Lax; Max-Age=0"),
                                  ("Set-Cookie", _clear_pend())])
    if not me:
        # 记住本来要去哪：以前被踢出去登录完只会回首页，还得自己再点一遍
        back = path + (("?" + u.query) if u.query else "")
        return _redirect(handler, _login_url(nxt=_safe_next(back)))

    if path == "/app":
        return _today_page(handler, me, qs)
    if path == "/app/profile":
        return _profile_page(handler, me, qs)
    if path == "/app/weekreview":
        return _weekreview_page(handler, me, qs)
    if path == "/app/history":
        return _history_page(handler, me, qs)
    if path == "/app/compare":
        # 同类训练对比（二级页）：整页走 web_render 的 compare，返回入口是历史。
        uid = int(me["user_id"])
        html = _render(uid, "compare", qs)
        return _send_html(handler, _shell(html, "/app/history", _banner(uid)))
    if path == "/app/ability-share":
        return _ability_share_page(handler, me, qs)
    if path == "/app/monthly":
        return _monthly_page(handler, me, qs)
    if path == "/app/weekly":
        return _weekly_page(handler, me, qs)
    if path == "/app/year":
        return _year_page(handler, me, qs)
    if path == "/app/year/poster":
        return _year_poster_page(handler, me, qs)
    if path == "/app/event/race-poster":
        return _event_race_poster_page(handler, me, qs)
    if path.startswith("/app/year/card/"):
        m = re.fullmatch(r"/app/year/card/(\d{1,2})", path)
        if not m:
            return _send_html(handler, "没有这一屏", 404)
        qs = dict(qs)
        qs["idx"] = [m.group(1)]
        return _year_card_page(handler, me, qs)
    if path == "/app/view":
        return _view_page(handler, me, qs)
    if path == "/app/me":
        return _me_page(handler, me, qs)
    if path == "/app/huawei":
        return _send_html(handler, _shell(_render(int(me["user_id"]), "hwhealth", qs),
                                          "/app/me"))
    if path == "/app/huawei/callback":
        cb = "/app/huawei/callback?" + u.query
        r = _run_hwhealth_tool(int(me["user_id"]),
                               {"action": "finish", "callback": cb})
        if r.get("ok"):
            return _redirect(handler, "/app/huawei?msg=" + urllib.parse.quote(
                "华为健康已连接，正在同步"))
        return _redirect(handler, "/app/huawei?msg=" + urllib.parse.quote(
            str(r.get("error") or "授权失败，请重试")))
    if path == "/app/lang":
        return _lang_page(handler, me, qs)
    if path == "/app/route":
        return _route_page(handler, me, qs)
    if path == "/app/route/import":
        msg = str((qs.get("msg") or [""])[0] or "")
        html = _render(int(me["user_id"]), "route_import", {"msg": [msg]})
        return _send_html(handler, _shell(html, "/app/me"))
    if path == "/app/plan":
        return _send_html(handler, _shell(_render(int(me["user_id"]), "plan", qs),
                                          "/app", _banner(int(me["user_id"]))))
    if path in ("/app/plan/edit", "/app/plan/draft"):
        # 编辑 / 草稿：App 里是「仅回环 + 页面令牌」的写操作页，网页版换成
        # 会话鉴权（表单 POST 到 /app/plan/<act>，见 _plan_op_post）。写动作
        # 仍然走同一个子进程，业务口径不在两处。
        kind = "plan-draft" if path.endswith("/draft") else "plan-edit"
        return _send_html(handler, _shell(_render(int(me["user_id"]), kind, qs),
                                          "/app", _banner(int(me["user_id"]))))
    if path == "/app/body":
        return _body_page(handler, me, qs)
    if path.startswith("/app/event-file/"):
        return _event_file_get(handler, me, path[len("/app/event-file/"):])
    if path == "/app/account":
        return _account_page(handler, me, qs)
    if path == "/app/training":
        # 导入训练到高驰：和 App 同一份（trainingui.render(web=True)）。
        # 预览完全离线，所以没授权也能先用；导入那一步才要求授权。
        return _send_html(handler, _shell(_render(int(me["user_id"]), "training", qs),
                                          "/app/plan"))
    if path == "/app/posture":
        # 力量（体态评估）：和 App 同一份页面（postureui.render）。
        return _send_html(handler, _shell(_render(int(me["user_id"]), "posture", qs),
                                          "/app/ai"))
    if path == "/app/event":
        return _send_html(handler, _shell(_render(int(me["user_id"]), "event", qs),
                                          "/app", _banner(int(me["user_id"]))))
    if path == "/app/event-doc":
        # 附件预览（图片/文本/PDF）。和 App 同一份 `eventui.render_doc_page`，
        # web=True 只把附件地址与「用系统应用打开」换成浏览器能走的形式。
        return _send_html(handler,
                          _shell(_render(int(me["user_id"]), "event-doc", qs),
                                 "/app/event"))
    if path == "/app/sports":
        return _send_html(handler, _shell(_render(int(me["user_id"]), "sports", qs),
                                          "/app/me", _banner(int(me["user_id"]))))
    if path == "/app/nap":
        return _send_html(handler, _shell(_render(int(me["user_id"]), "nap", qs),
                                          "/app", _banner(int(me["user_id"]))))
    if path == "/app/act":
        return _act_page(handler, me, qs)
    if path == "/app/replay":
        return _replay_page(handler, me, qs)
    if path == "/app/overlay":
        return _overlay_page(handler, me, qs)
    if path == "/app/clips":
        # 回放素材库：网页版唯一能加照片/视频的地方（App 走原生相册选择器）。
        return _clips_page(handler, me, qs)
    if path == "/app/ai":
        # 和 App 同一页（`aiui`）：今日建议 / 体重 / 对话 / 备赛 / 力量 五个 tab。
        # 页面里的 fetch 打 `/api/v1/ai*` 与 `/ai/<action>`，网页版都由
        # `server/api` 与下面 `handle_post` 转发到同一个 `native`。
        return _send_html(handler, _shell(_render(int(me["user_id"]), "ai-page", qs),
                                          "/app/ai"))
    if path == "/app/ai/settings":
        return _ai_settings_page(handler, me, qs)
    if path == "/app/amap":
        return _amap_page(handler, me, qs)
    if path == "/app/garmin-api":
        return _garmin_api_page(handler, me, qs)
    if path.startswith("/app/basemap/"):
        return _basemap(handler, me, path[len("/app/basemap/"):])
    if path.startswith("/app/data/"):
        return _app_data(handler, me, path[len("/app/data/"):])
    if path == "/app/connect":
        return _connect_page(handler, me, qs)
    _send_html(handler, _error_page("这个页面不存在", 404), 404)


def _route_page(handler, me, qs) -> None:
    """路线规划页（服务端渲染）。

    规划本身在常驻进程里做，这一页只负责把参数递过去、把结果画出来。
    页面里的 `?gpx=<token>` 是同一入口的下载分支——不用再开一条路由，
    相对链接在 App 和网页里都能落到自己这一侧。
    """
    # 「设为家」：把这次吸附出来的起点写成这个用户的家。写文件放在父进程
    # 做——渲染子进程只读页面，写偏好不该塞进渲染里（何况它还要重定向）。
    pin = str((qs.get("sethome") or [""])[0] or "").strip()
    if pin:
        try:
            lat, lon = (float(x) for x in pin.split(",", 1))
        except ValueError:
            lat = lon = 0.0
        if (-90 <= lat <= 90 and -180 <= lon <= 180) and not (lat == 0 and lon == 0):
            d = _home(int(me["user_id"])) / "data"
            try:
                d.mkdir(parents=True, exist_ok=True)
                (d / "route_home.json").write_text(
                    json.dumps({"lat": round(lat, 6), "lon": round(lon, 6)},
                               ensure_ascii=False), encoding="utf-8")
            except OSError:
                pass
        back = "/app/route?start=" + urllib.parse.quote("家")
        km = str((qs.get("km") or [""])[0] or "").strip()
        if km:
            back += "&km=" + urllib.parse.quote(km)
        return _redirect(handler, back)
    tok = str((qs.get("gpx") or [""])[0] or "").strip()
    if tok:
        import route_svc

        path = route_svc.gpx_file(tok)
        if path is None:
            return _send_html(
                handler, _error_page("这条 GPX 已经过期，回上一页重新生成", 404), 404)
        return _send_file(handler, path, "application/gpx+xml",
                          cache="private, max-age=600",
                          filename=f"route-{tok}.gpx")
    html = _render(int(me["user_id"]), "route", qs)
    return _send_html(handler, _shell(html, "/app/me"))


def _flat(form: dict) -> dict:
    """`parse_qs` 的结果是 `{k: [v]}`；子进程要的是扁平 `{k: v}`。"""
    out = {}
    for k, v in (form or {}).items():
        out[k] = v[0] if isinstance(v, (list, tuple)) and v else v
    return out


def _read_form(handler) -> dict:
    try:
        n = int(handler.headers.get("Content-Length") or 0)
    except ValueError:
        n = 0
    if n > 65536:
        return {}
    raw = handler.rfile.read(n) if n else b""
    return urllib.parse.parse_qs(raw.decode("utf-8", "replace"), keep_blank_values=True)


def _read_json(handler) -> dict:
    """小体量 JSON（引导状态这类几十字节的）。读不到就当空字典。"""
    try:
        n = int(handler.headers.get("Content-Length") or 0)
    except ValueError:
        n = 0
    if not (0 < n <= 8192):
        return {}
    try:
        d = json.loads(handler.rfile.read(n).decode("utf-8", "replace"))
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def _guide_post(handler, me, path: str) -> None:
    """页内引导的「知道了 / 先随便看看」：网页版自己落盘。

    为什么需要这一条：引导 HTML 和 App 是同一份（`ui.page` 注入），里面的
    按钮打的是 `/__guide/ack`、`/__guide/done` —— 这两个只在 App 内置服务里
    注册（`serve.py`，且限回环）。网页版没有对应路由，于是 404。

    两种入口都收：
    - **表单**（现在的主力）：提交后 303 回原页，完全不依赖脚本。引导脚本
      曾经被塞进 `<style>` 里执行不到，`onclick` 全哑，用户点了毫无反应。
    - JSON：老页面/脚本还在用，保留。
    """
    if not me:
        return _json(handler, {"ok": False, "error": "请先登录"}, 401)
    uid = int(me["user_id"])
    home = _home(uid)
    ctype = str(handler.headers.get("Content-Type") or "")
    is_form = "x-www-form-urlencoded" in ctype
    if is_form:
        payload = {k: v[0] for k, v in _read_form(handler).items()}
    else:
        payload = _read_json(handler)
    act = "skip"
    try:
        from garmin_cn import guide as G

        if path == "/__guide/ack":
            key = str(payload.get("key") or "").strip()[:40]
            if key:
                G.mark(key, home=home)
                G.record("tip_ack", home=home)
        else:
            # 首启一屏：不管点了主按钮还是跳过，都算「做过了」，
            # `onboard_connect` / `onboard_skip` 只用来事后看比例。
            G.mark("onboard", home=home)
            act = str(payload.get("action") or "").strip().lower()[:12]
            if act in ("connect", "skip"):
                G.record("onboard_" + act, home=home)
            else:
                act = "skip"
    except Exception:      # noqa: BLE001 - 引导写盘失败不能回 500 把前端卡住
        if is_form:
            return _redirect(handler, "/app")
        return _json(handler, {"ok": True, "note": "状态没写进去"})
    if is_form:
        return _redirect(handler, _guide_back(handler, payload.get("next"), act))
    return _json(handler, {"ok": True})


# 引导里可能出现的那几个 App 路径 → 网页版路径。表单的 `next` 传过来是
# App 口径（`/connect`、`/me`），直接 303 过去在网页版是 Caddy 的 404。
_GUIDE_WEB_PATH = {
    "/connect": "/app/connect", "/me": "/app/me", "/help": "/app/help",
    "/theme": "/app/theme", "/history": "/app/history", "/privacy": "/app/privacy",
    "/plan": "/app/plan", "/training": "/app/training", "/groups": "/w",
}


def _guide_back(handler, nxt, action: str = "skip") -> str:
    """表单提交后回哪一页：`next` 只认站内路径，缺省用 Referer。

    遮罩只出现在首页、提示条出现在任意 tab，模板里不写死页面 —— 所以让浏览器
    带 Referer 最省事。拿参数直接跳是开放重定向，这里一律走白名单。
    """
    cand = _safe_next(str(nxt or "").strip())
    cand = _GUIDE_WEB_PATH.get(cand, cand)
    if cand.startswith("/app") or cand.startswith("/w"):
        return cand
    try:
        ref = _safe_next(urllib.parse.urlsplit(
            str(handler.headers.get("Referer") or "")).path or "")
    except ValueError:
        ref = ""
    return ref if (ref.startswith("/app") or ref.startswith("/w")) else "/app"


def handle_post(handler) -> None:
    u = urllib.parse.urlsplit(handler.path)
    path = u.path.rstrip("/") or "/app"
    if path in ("/__guide/ack", "/__guide/done"):
        # 引导状态是 **JSON**，且必须赶在 `_read_form()` 之前分流：表单解析
        # 会把请求体读空，`_read_json()` 之后就只剩空 payload（同一类坑，
        # 见 `/ai/*` 与 `/app/training/*`）。
        return _guide_post(handler, _me(handler), path)
    # `/app/posture/*` 收的是**原始图片字节**（Content-Type: image/*），
    # 也必须赶在 `_read_form()` 之前分流——表单解析会把二进制体读坏。
    # 上传通道：**原始文件字节**（Content-Type 由客户端给），必须赶在
    # `_read_form()` 之前分流——表单解析会把二进制体读坏。
    # 模式与 posture 一致：落临时文件、子进程读完即删，不留在用户目录里。
    if path.startswith("/app/upload/"):
        me = _me(handler)
        if not me:
            return _json(handler, {"ok": False, "error": "请先登录"}, 401)
        return _upload_post(handler, me, path.rsplit("/", 1)[-1], u.query)
    if path == "/app/overlay/compose":
        # 透明面板帧 + 原视频 → 成片。**原始字节**，必须赶在表单解析之前分流。
        me = _me(handler)
        if not me:
            return _json(handler, {"ok": False, "error": "请先登录"}, 401)
        return _overlay_compose(handler, me, u.query)
    if path == "/app/clips/del":
        me = _me(handler)
        if not me:
            return _json(handler, {"ok": False, "error": "请先登录"}, 401)
        return _clips_del_post(handler, me)
    if path == "/app/diag":
        # 页面自己的体检报告（回放/活动图）。用户报「黑屏」时，服务端日志
        # 往往一片空白——浏览器没发请求，或者请求挂在中间层。这条通道让
        # 页面把「画布多大、图到没到、JS 报了什么错」直接写进 journal。
        me = _me(handler)
        if not me:
            return _json(handler, {"ok": False}, 401)
        return _diag_post(handler, me)
    if path.startswith("/app/posture/"):
        me = _me(handler)
        if not me:
            return _json(handler, {"ok": False, "error": "请先登录"}, 401)
        return _posture_post(handler, me, path.rsplit("/", 1)[-1], u.query)
    if path == "/app/meal/est":
        # 教练页「拍照 / 描述」记一餐。和 posture 一样收原始字节（可以是空体，
        # 那就是纯文字描述）。必须赶在 `_read_form()` 之前分流。
        me = _me(handler)
        if not me:
            return _json(handler, {"ok": False, "error": "请先登录"}, 401)
        return _meal_est_post(handler, me, u.query)
    # `/ai/<action>` 收的是 **JSON**，而且必须赶在 `_read_form()` 之前分流：
    # 表单解析会把请求体读空，之后 `_read_body()` 就永远等不到那两字节，
    # 整个请求挂在那里（网页版「今日建议」报的就是这个：连接卡死 /
    # 页面显示「服务返回的不是 JSON（HTTP 405）」）。
    if path.startswith("/ai/"):
        me = _me(handler)
        if not me:
            return _json(handler, {"ok": False, "error": "请先登录"}, 401)
        return _ai_action_post(handler, me, path.rsplit("/", 1)[-1])
    # 训练页里 **fetch 发 JSON** 的那几个（status/submit/check/recheck）也得赶在
    # `_read_form()` 之前——同一个坑：表单解析会把请求体读空，之后 `_read_body()`
    # 永远等不到，连接就挂住了。auth/finish 是普通表单，放在下面。
    if path.startswith("/app/training/"):
        _tact = path.rsplit("/", 1)[-1]
        if _tact in ("status", "submit", "check", "recheck"):
            me = _me(handler)
            if not me:
                return _json(handler, {"ok": False, "error": "请先登录"}, 401)
            return _training_json(handler, me, _tact)
    form = _read_form(handler)
    if path == "/app/login":
        return _login_post(handler, form)
    me = _me(handler)
    if not me:
        return _redirect(handler, "/app/login")
    if path.startswith("/app/huawei/"):
        # 三个普通表单动作：start（跳华为授权页）、sync、logout
        act = path.rsplit("/", 1)[-1]
        if act not in ("start", "sync", "logout"):
            return _json(handler, {"ok": False, "error": "未知操作"}, 404)
        payload = {"action": act}
        if act == "sync":
            payload["days"] = 30
        r = _run_hwhealth_tool(int(me["user_id"]), payload)
        if act == "start" and r.get("ok") and r.get("url"):
            return _redirect(handler, str(r["url"]))
        msg = (str(r.get("error") or "") if not r.get("ok")
               else ("已开始同步" if act == "sync" else "已断开华为健康"))
        return _redirect(handler, "/app/huawei?msg=" + urllib.parse.quote(msg))
    if path.startswith("/app/account/"):
        # 账号页的三个动作都是**普通表单**（改昵称/退出/注销）→ 放在
        # `_read_form()` 之后。放前面会拿到未定义的 me/form（踩过一次）。
        return _account_post(handler, me, path.rsplit("/", 1)[-1], form)
    if path.startswith("/app/training/"):
        return _training_form_post(handler, me, path.rsplit("/", 1)[-1], form)
    if path.startswith("/app/event/"):
        # 赛事写动作：和 App 的 `__event/*` 同一个 `eventact.act`，
        # 结果按 PRG 回跳（和 App 一样带 ok/err/at 三个参数）。
        return _event_act_post(handler, me, path.rsplit("/", 1)[-1], form)
    if path.startswith("/app/body/"):
        # 体重数据源的动作是**普通表单**（小米账号密码/验证码/来源），
        # 所以要放在 `_read_form()` 之后；放前面会连 me/form 都没定义。
        act = path.rsplit("/", 1)[-1]
        if act == "mi-resend":
            _api_call(int(me["user_id"]), "native", {"fn": "mi_pend_unsend"})
            return _redirect(handler, "/app/body?msg="
                             + urllib.parse.quote("换一张图，重新发送"))
        if act == "mi-reset":
            _api_call(int(me["user_id"]), "native", {"fn": "mi_pending_clear"})
            return _redirect(handler, "/app/body?msg="
                             + urllib.parse.quote("已清掉这次的验证会话，重新登录"))
        return _body_post(handler, me, act, form)
    if path == "/app/connect":
        return _connect_post(handler, form, me)
    if path.startswith("/app/run/"):
        return _run_op_post(handler, me, path[len("/app/run/"):], form)
    if path == "/app/plan/push":
        return _plan_push_post(handler, me)
    if path in ("/app/push/subscribe", "/app/push/unsubscribe", "/app/push/test"):
        return _push_sub_post(handler, me, form, path.rsplit("/", 1)[-1])
    if path.startswith("/app/plan/"):
        # save / generate / confirm / discard / clear / rules / refresh
        return _plan_op_post(handler, me, path.rsplit("/", 1)[-1], form)
    if path.startswith("/app/compare/"):
        # 用户对比组：采纳建议 / 从活动列表建组或加入 / 改名 / 移出 / 删除
        return _compare_op_post(handler, me, path.rsplit("/", 1)[-1], form)
    if path.startswith("/app/focus/"):
        # 焦点首页写动作：换一个 / 固定 / 恢复自动 / 计时埋点 / 结论反馈（与 App 同源）
        return _focus_post(handler, me, form, path.rsplit("/", 1)[-1])
    if path == "/app/profile/save":
        return _profile_post(handler, me, form)
    if path == "/app/ai/settings":
        return _ai_settings_post(handler, form, me)
    if path == "/app/amap":
        return _amap_post(handler, form, me)
    if path == "/app/garmin-api":
        return _garmin_api_post(handler, form, me)
    if path == "/app/sports":
        return _sports_post(handler, form, me)
    if path == "/app/lang":
        return _lang_post(handler, me, form)
    if path == "/app/nap/add":
        return _nap_post(handler, form, me)
    if path == "/app/theme":
        return _skin_post(handler, me, form)
    if path == "/app/runner":
        return _runner_post(handler, me, form)
    if path == "/app/import":
        return _import_post(handler, form, me)
    if path == "/app/sync":
        # 不写 msg：让顶部横幅去说真实状态。以前这里发一条固定的
        # 「已加入同步队列」，任务 1 秒后失败也还是这句话，用户看到的永远是
        # 「没反应」；现在排队/进行中/失败/完成都由 _banner 按 job 状态显示。
        uid = int(me["user_id"])
        fresh = enqueue(uid)
        if handler.headers.get("X-Requested-With") == "fetch":
            # 下拉刷新：页面自己轮询状态，别整页跳转（会把滚动位置和
            # 刚展开的折叠都弄丢）
            out = _sync_state(uid)
            out["queued"] = bool(fresh)
            return _json(handler, out)
        return _redirect(handler, "/app")
    if path == "/app/forget":
        # 带 source 就只删那一个源（用户可以同时连佳明和高驰），
        # 不带才是全部删除（兼容旧页面）。
        _src = (form.get("source") or [""])[0].strip()
        if _src and _src not in _SOURCES:
            return _redirect(handler, "/app/me?msg=" + urllib.parse.quote("数据源不对"))
        _del_creds(int(me["user_id"]), _src or None)
        if not _src:
            try:      # 全删时连登录态一起删：只删账密、留着会话等于没删
                (_home(int(me["user_id"])) / "data" / "session.json").unlink()
            except OSError:
                pass
        _label = {"garmin": "佳明", "coros": "高驰"}.get(_src, "数据源")
        return _redirect(handler, "/app/me?msg=" + urllib.parse.quote(
            f"已删除{_label}"))
    if path == "/app/logout":
        return _redirect(handler, "/app/login",
                         headers=[("Set-Cookie", f"{COOKIE}=; Path=/; HttpOnly; "
                                   "SameSite=Lax; Max-Age=0")])
    _send_html(handler, _error_page("不支持的操作", 404), 404)

# -*- coding: utf-8 -*-
"""界面覆盖包：只下发 **CSS**，用来改配色、间距、字号、藏一块。

为什么不是「像代码包那样下发 JS」
--------------------------------
代码包下发 Python 是**可执行**的，代价是「服务端被拿下 → 手机执行任意代码」。
那笔账我们已经在付（内测阶段、自己的服务器、基版本校验），但没必要为「改一句
文案的颜色」再开一条同样的口子。

所以这一层刻意只认一个文件 `ui/override.css`，并且**强校验**里不许出现：

- `url(...)`：能把界面上的信息带出去（背景图请求会带上 Referer 之外的参数）
- `@import`：能把上面这条绕过（引入外部样式表）
- `expression(` / `javascript:`：老 IE 与伪协议的写法，留着只会被误用

代价是它改不了**文案**——文案要改就发代码包或 APK。不假装能改。
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import threading
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

_HOME_ENV = os.environ.get("GARMIN_HOME", "").strip()
HOME = (Path(_HOME_ENV).expanduser() if _HOME_ENV
        else Path(__file__).resolve().parent.parent)

DIR = HOME / "ui"                  # ui/<version>/override.css
POINTER = DIR / "current"
META = DIR / "latest.json"

ENABLED = True
_busy = False
_lock = threading.Lock()
_last: dict = {"note": "", "version": "", "checked": 0.0}

# 这些出现就整份拒收。宁可这次不生效，也不让样式表具备「发请求」和「引外部」的能力。
_FORBIDDEN = (
    (re.compile(r"url\s*\(", re.I), "url()"),
    (re.compile(r"@import", re.I), "@import"),
    (re.compile(r"expression\s*\(", re.I), "expression()"),
    (re.compile(r"javascript\s*:", re.I), "javascript:"),
    (re.compile(r"<\s*script", re.I), "<script"),
)
MAX_BYTES = 256 * 1024


def _check(css: str) -> str:
    """校验并规范化。不合规抛 ValueError（调用方决定是拒收还是忽略）。"""
    if len(css.encode("utf-8")) > MAX_BYTES:
        raise ValueError(f"样式表超过 {MAX_BYTES // 1024} KB")
    for rx, name in _FORBIDDEN:
        if rx.search(css):
            raise ValueError(f"样式表里不允许出现 {name}")
    return css.strip()


def current_version() -> str:
    try:
        return POINTER.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def current_css() -> str:
    """当前生效的覆盖样式。没有、坏了、不合规都返回空串（界面照常）。"""
    v = current_version()
    if not v:
        return ""
    p = DIR / v / "override.css"
    try:
        return _check(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""


def status() -> dict:
    return {"version": current_version(),
            "has_css": bool(current_css()),
            "note": _last.get("note") or "",
            "checked_at": int(_last.get("checked") or 0)}


def install(zip_bytes: bytes, meta: dict) -> str:
    """解压、校验、原子切换。返回版本号。只认 `ui/override.css` 一个文件。"""
    ver = str(meta.get("version") or "").strip()
    if not ver or "/" in ver or "\\" in ver or ver.startswith("."):
        raise ValueError("版本号不合法")
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
        names = [n for n in z.namelist() if n == "ui/override.css"]
        if not names:
            raise ValueError("包里没有 ui/override.css")
        css = _check(z.read(names[0]).decode("utf-8"))
    DIR.mkdir(parents=True, exist_ok=True)
    tmp = DIR / f"{ver}.tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    (tmp / "override.css").write_text(css, encoding="utf-8")
    target = DIR / ver
    shutil.rmtree(target, ignore_errors=True)
    tmp.replace(target)
    POINTER.write_text(ver + "\n", encoding="utf-8")
    return ver


def _base() -> str:
    try:
        from . import codepack

        return str(codepack._base() or "").rstrip("/")
    except Exception:      # noqa: BLE001
        return ""


def _app_version() -> str:
    from . import __version__

    return str(__version__)


def refresh(force: bool = False) -> dict:
    """问服务器要一份，下载、校验、装好。下次**页面加载**时生效。"""
    if not ENABLED:
        return {"ok": True, "changed": False, "note": "已禁用"}
    base = _base()
    if not base.startswith("https://"):
        return {"ok": True, "changed": False, "note": "没有平台地址"}
    now = time.time()
    if not force and _last.get("checked") and now - _last["checked"] < 600:
        return {"ok": True, "changed": False, "note": "刚查过"}
    _last["checked"] = now
    try:
        from . import tlstrust

        tlstrust.install()
        url = (f"{base}/v1/ui/latest"
               f"?base={urllib.parse.quote(_app_version(), safe='')}")
        req = urllib.request.Request(url, headers={"User-Agent": "RunnerCoach/ui"})
        with urllib.request.urlopen(req, timeout=8) as r:
            man = json.loads(r.read().decode("utf-8", "replace"))
    except Exception as e:      # noqa: BLE001
        _last["note"] = f"清单取不到：{type(e).__name__}"
        return {"ok": False, "changed": False, "note": _last["note"]}
    if not man.get("ok"):
        _last["note"] = str(man.get("error") or "服务器上没有界面包")
        return {"ok": True, "changed": False, "note": _last["note"]}
    ver = str(man.get("version") or "")
    if not ver or ver == current_version():
        _last["note"] = "已是最新"
        return {"ok": True, "changed": False, "version": ver}
    try:
        req = urllib.request.Request(f"{base}{man.get('url') or ''}",
                                     headers={"User-Agent": "RunnerCoach/ui"})
        with urllib.request.urlopen(req, timeout=30) as r:
            data = r.read(MAX_BYTES + 4096)
        if man.get("size") and len(data) != int(man["size"]):
            raise ValueError("大小不对")
        if man.get("sha256") and hashlib.sha256(data).hexdigest() != man["sha256"]:
            raise ValueError("校验不过")
        install(data, man)
        _last["note"] = f"已装 {ver}，下次加载页面生效"
        return {"ok": True, "changed": True, "version": ver}
    except Exception as e:      # noqa: BLE001
        _last["note"] = f"装不上：{type(e).__name__}: {e}"
        return {"ok": False, "changed": False, "note": _last["note"]}


def refresh_async() -> None:
    global _busy
    if not ENABLED:
        return
    with _lock:
        if _busy:
            return
        _busy = True

    def _run():
        global _busy
        try:
            refresh()
        finally:
            _busy = False

    threading.Thread(target=_run, name="uipack-refresh", daemon=True).start()

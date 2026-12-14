# -*- coding: utf-8 -*-
"""找谁规划：本机常驻进程 → 本机引擎 → 云端接口。

三个部署形态，同一份页面代码要都能用：

| 场景 | 有什么 | 走哪条 |
|---|---|---|
| 服务器网页版 | 常驻 `route_worker`（已加载共享路网） | Unix socket |
| 本地开发 / 脚本 | `data/routes/network.json` | 直接调 `service.plan` |
| Android App | 两者都没有（手机上没有 7.4 MB 路网） | 云端 `/v1/route/plan` |

顺序不能反：服务器上既有 socket 又有本机图，先走 socket 才不会每个页面请求
都重读一遍 7.4 MB（1.5 s）；手机上两条都没有，自然落到云端。

云端那条用的是 `X-Platform-Token`（`llm.load_config()` 里的平台令牌）。
网关会优先采信这个头，因为公网分享层会改写 `Authorization`（历史 bug）。
"""
from __future__ import annotations

import json
import os
import socket
from pathlib import Path

TIMEOUT = 40


def _sock_path() -> Path | None:
    env = (os.environ.get("RC_ROUTE_SOCK") or "").strip()
    if env:
        return Path(env)
    from .paths import routes_dir

    d = routes_dir()
    p = d / "route.sock"
    if p.exists():
        return p
    alt = Path("/tmp/runnercoach-route.sock")
    return alt if alt.exists() else None


def _encode(req: dict) -> bytes:
    """小请求一行 JSON，大请求分帧（`BYTES <n>` + 正文）。

    GPX 导入 base64 后动辄上 MB，一行会被对端 `readline` 的上限截断，剩下的
    字节还堵在缓冲里，对方关连接时 `sendall` 就报 `Broken pipe`。
    """
    body = json.dumps(req, ensure_ascii=False).encode("utf-8")
    if len(body) > 256 * 1024:
        return b"BYTES %d\n" % len(body) + body
    return body + b"\n"


def _via_socket(payload: dict, act: str) -> dict | None:
    path = _sock_path()
    if path is None:
        return None
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(TIMEOUT)
            s.connect(str(path))
            s.sendall(_encode({"act": act, "payload": payload}))
            buf = b""
            while True:
                chunk = s.recv(65536)
                if not chunk:
                    break
                buf += chunk
                if b"\n" in buf:
                    break
        if not buf.strip():
            return None
        return json.loads(buf.decode("utf-8", "replace").splitlines()[0])
    except (OSError, ValueError):
        return None          # 进程没起来 / 说不上话：往下一条路走


def _via_local(payload: dict, act: str) -> dict | None:
    from .paths import routes_dir

    if not (routes_dir() / "network.json").exists():
        return None
    try:
        from . import service
    except Exception:        # noqa: BLE001 - 缺依赖（比如没装 PIL）就当没有
        return None
    return service.status() if act == "status" else service.plan(payload)


def _cloud_plan(payload: dict) -> dict:
    """走云端接口。**复用 `account.request`**，别再手写 urllib：

    - 令牌在 `account.token()`（和群组/账号同一套），不是 llm 的 platform_token；
    - 自签证书要先经 `tlstrust.install()` 才连得上（App 直连 IP 时）；
    - 未登录时它给的是「还没登录」而不是一串 URLError。

    以前这里自己拼 Authorization + llm 的令牌，App 上必然 401。
    """
    from .. import account

    body = dict(payload)
    body.setdefault("user", "me")
    ok, data = account.request("POST", "/v1/route/plan", body, timeout=TIMEOUT)
    if not ok:
        return {"ok": False,
                "error": str(data.get("error") or "路线服务没有响应"),
                "need_login": bool(data.get("need_login"))}
    return data if isinstance(data, dict) else {"ok": False, "error": "路线服务返回格式不对"}


def status() -> dict:
    for fn in (_via_socket, _via_local):
        got = fn({}, "status")
        if got:
            return got
    return {"ok": True, "mode": "cloud", "total_km": None,
            "note": "路线在服务器端计算"}


def plan(payload: dict) -> dict:
    for fn in (_via_socket, _via_local):
        got = fn(payload, "plan")
        if got:
            return got
    return _cloud_plan(payload)


def import_gpx(data: bytes) -> dict:
    """把一份 GPX 并进共享路网。

    三种形态都覆盖：服务器网页版走本机常驻进程（图在那边），开发机直接
    调引擎，手机没有路网文件只能走云端。先本机、后云端，和 `plan` 同序。
     """
    import base64

    got = _via_socket({"gpx": base64.b64encode(data).decode("ascii"),
                       "user": "me"}, "import")
    if got:
        return got
    from .. import account

    # 8 MB 的 GPX base64 后 ~11 MB，手机上行慢，60 秒不够（会报超时）
    ok, got = account.request("POST", "/v1/route/import",
                              {"gpx": base64.b64encode(data).decode("ascii")},
                              timeout=180)
    if not ok:
        return {"ok": False,
                "error": str(got.get("error") or "路线服务没有响应")}
    return got if isinstance(got, dict) else {"ok": False, "error": "返回格式不对"}


def gpx(token: str) -> bytes | None:
    """取一条已生成路线的 GPX。本机有就读盘，没有就去云端（App 走这条）。"""
    import re
    import urllib.request

    if not re.fullmatch(r"[0-9A-Za-z._-]{1,64}", token or ""):
        return None
    from .paths import routes_dir

    local = routes_dir() / "export" / f"{token}.gpx"
    if local.is_file():
        try:
            return local.read_bytes()
        except OSError:
            pass
    # 手机上：走 account 那套（自带令牌与自签证书信任）
    try:
        from .. import account, tlstrust

        tlstrust.install()
        base = account._base()
        tok = account.token()
        if not base:
            return None
        req = urllib.request.Request(f"{base}/v1/route/gpx/{token}")
        if tok:
            req.add_header("Authorization", f"Bearer {tok}")
            req.add_header("X-Platform-Token", tok)
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.read()
    except Exception:        # noqa: BLE001 - 断网/404 都当没有
        return None

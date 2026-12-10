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


def _via_socket(payload: dict, act: str) -> dict | None:
    path = _sock_path()
    if path is None:
        return None
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(TIMEOUT)
            s.connect(str(path))
            s.sendall((json.dumps({"act": act, "payload": payload},
                                  ensure_ascii=False) + "\n").encode("utf-8"))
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


def _platform() -> tuple[str, str]:
    try:
        from .. import llm

        cfg = llm.load_config()
    except Exception:        # noqa: BLE001
        return "", ""
    return (str(cfg.get("platform_base") or "").rstrip("/"),
            str(cfg.get("platform_token") or ""))


def _via_cloud(payload: dict, act: str) -> dict:
    import urllib.error
    import urllib.request

    base, token = _platform()
    if not base:
        return {"ok": False, "error": "没有可用的路线服务：既没有本机路网，也没配平台地址"}
    if act == "status":
        return {"ok": True, "mode": "cloud", "total_km": None,
                "note": "路线在服务器端计算"}
    body = dict(payload)
    body.setdefault("user", "me")
    req = urllib.request.Request(
        f"{base}/v1/route/plan",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "User-Agent": "RunnerCoach/route",
                 **({"Authorization": f"Bearer {token}",
                     "X-Platform-Token": token} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        try:
            data = json.loads(e.read().decode("utf-8", "replace"))
            if isinstance(data, dict) and data.get("error"):
                return {"ok": False, "error": str(data["error"])}
        except Exception:    # noqa: BLE001
            pass
        return {"ok": False, "error": f"路线服务返回 HTTP {e.code}"}
    except Exception as e:   # noqa: BLE001 - 断网/超时都要给人话
        return {"ok": False, "error": f"连不上路线服务：{type(e).__name__}"}


def status() -> dict:
    for fn in (_via_socket, _via_local):
        got = fn({}, "status")
        if got:
            return got
    return _via_cloud({}, "status")


def plan(payload: dict) -> dict:
    for fn in (_via_socket, _via_local):
        got = fn(payload, "plan")
        if got:
            return got
    return _via_cloud(payload, "plan")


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
    base, _token = _platform()
    if not base:
        return None
    try:
        with urllib.request.urlopen(
                f"{base}/v1/route/gpx/{token}",
                timeout=20) as r:
            return r.read()
    except Exception:        # noqa: BLE001 - 断网/404 都当没有
        return None

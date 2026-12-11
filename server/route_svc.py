# -*- coding: utf-8 -*-
"""网关这边怎么叫路线规划：Unix socket + 短缓存 + 并发闸门。

为什么要有这一层
----------------
`route_worker.py` 只认 JSON，鉴权和缓存不该塞进去（那边不知道用户是谁，
也不该知道）。这里补三件事：

1. **鉴权在外**：调用方（`app.py` / `webapp.py`）自己验会话，这里只把
   `user` 带过去——共享路网上靠它区分「我跑过」和「别人跑过」。
2. **短缓存**：同一个起点同一个距离，两次点「生成」不该算两遍（一次 2 s）。
   45 秒足够挡住连点，又不会让改了路线的人等太久。
3. **并发闸门**：规划是纯 CPU，8 个请求同时进来只会互相抢 GIL，实测总耗时
   比串行还长。限两个并发，多的排队。
"""
from __future__ import annotations

import json
import socket
import threading
import time
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent


def routes_root() -> Path:
    """共享路网目录。**两个候选都试**，因为部署布局有兩種：

    - 仓库里：`server/route_svc.py` → 上一级 `data/routes`；
    - 线上：文件被装到 `/opt/runnercoach/route_svc.py`（和 app.py 同级）
      → 同目录下 `data/routes`。

    写死一种就会在另一种布局上报「没有 route.addr」，而进程明明起来了
    （2026-12-10 部署时就是这么踩的）。
    """
    for p in (APP_DIR / "data" / "routes", APP_DIR.parent / "data" / "routes"):
        if p.is_dir():
            return p
    return APP_DIR / "data" / "routes"
SOCK_TIMEOUT = 45
CACHE_TTL = 45.0
MAX_PARALLEL = 2

_lock = threading.Lock()
_cache: dict[tuple, tuple[float, dict]] = {}
_gate = threading.Semaphore(MAX_PARALLEL)


def addr_file() -> Path:
    import os

    env = (os.environ.get("RC_ROUTE_ADDR") or "").strip()
    if env:
        return Path(env)
    return routes_root() / "route.addr"


def _connect(timeout: float):
    """按 `route.addr` 连上去。两种写法：`unix:<路径>` / `tcp:<主机>:<端口>`。

    地址由规划进程自己写（端口是内核分配的），这边不猜——猜错的后果是
    「明明起来了却报未启动」，排查成本很高。
    """
    raw_addr = ""
    try:
        raw_addr = addr_file().read_text(encoding="utf-8").strip()
    except OSError:
        pass
    if raw_addr.startswith("unix:"):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect(raw_addr[5:])
        return s
    if raw_addr.startswith("tcp:"):
        host, _, port = raw_addr[4:].rpartition(":")
        s = socket.create_connection((host or "127.0.0.1", int(port)),
                                     timeout=timeout)
        return s
    raise FileNotFoundError("没有 route.addr")


def _encode(req: dict) -> bytes:
    """把请求编成字节。大请求分帧，小请求保持一行 JSON。

    分帧的由来：导入 GPX 时 base64 后动辄上 MB，老协议靠 `readline` 收一行，
    超过 1 MB 就只收到前半截，规划进程把截断的 JSON 当坏请求处理完就关连接，
    这边的 `sendall` 立刻 `Broken pipe`（用户上报的「导入失败：路线服务连接失败：
    [Errno 32] Broken pipe」）。`BYTES <n>` 先把长度告诉对方，就不会截断了。
    """
    body = json.dumps(req, ensure_ascii=False).encode("utf-8")
    if len(body) > 256 * 1024:
        return b"BYTES %d\n" % len(body) + body
    return body + b"\n"


def raw(act: str, payload: dict | None = None,
        timeout: float = SOCK_TIMEOUT) -> dict:
    try:
        s = _connect(timeout)
        with s:
            s.sendall(_encode({"act": act, "payload": payload or {}}))
            buf = b""
            while True:
                chunk = s.recv(65536)
                if not chunk:
                    break
                buf += chunk
                if b"\n" in buf:
                    break
        if not buf.strip():
            return {"ok": False, "error": "路线服务没有回话"}
        return json.loads(buf.decode("utf-8", "replace").splitlines()[0])
    except FileNotFoundError:
        return {"ok": False, "error": "路线服务未启动（没有 route.addr）"}
    except socket.timeout:
        return {"ok": False, "error": "路线计算超时，换短一点的距离试试"}
    except OSError as e:
        return {"ok": False, "error": f"路线服务连接失败：{e}"}


def status() -> dict:
    return raw("status", {}, timeout=10)


def plan(payload: dict) -> dict:
    # `mode` 必须进 key：不然先按「自动」算过一条打车方案，紧接着切到
    # 「只跑闭环」会直接命中缓存，等于开关没生效（2026-12-11 实测撞到）。
    key = (str(payload.get("user") or ""), str(payload.get("start") or ""),
           str(payload.get("km") or ""), str(payload.get("asc") or ""),
           str(payload.get("mode") or ""))
    now = time.time()
    with _lock:
        got = _cache.get(key)
        if got and now - got[0] < CACHE_TTL:
            out = dict(got[1])
            out["cached"] = True
            return out
    if not _gate.acquire(timeout=30):
        return {"ok": False, "error": "路线服务忙，稍等几秒再试"}
    try:
        out = raw("plan", payload)
    finally:
        _gate.release()
    if out.get("ok"):
        with _lock:
            # 顺手清过期项，避免常驻内存无限长
            for k, (at, _v) in list(_cache.items()):
                if now - at > CACHE_TTL * 4:
                    _cache.pop(k, None)
            _cache[key] = (now, out)
    return out


def gpx_file(token: str) -> Path | None:
    import re

    if not re.fullmatch(r"[0-9A-Za-z._-]{1,64}", token or ""):
        return None
    p = routes_root() / "export" / f"{token}.gpx"
    return p if p.is_file() else None


_proc: dict = {"p": None, "started": 0.0}


def start_worker() -> dict:
    """由 `app.py` 启动时调用：拉起一个**独立进程**跑规划。

    为什么是子进程而不是同进程的一个线程
    ------------------------------------
    `server/api` / `web_render` 都刻意不在网关进程里 import `garmin_cn`
    （那边 `HOME`/`DB` 是模块级常量）。这里沿用同一条边界：网关只转发 JSON，
    规划进程独占那张 7.4 MB 的路网，崩了也只死它自己。
    """
    import os
    import subprocess
    import sys

    # 旧地址文件先删：进程还没起来就有人点「生成」时，宁可报「未启动」，
    # 也不要连到上一次那个已经没人监听的端口上（那会等到超时）。
    try:
        addr_file().unlink()
    except OSError:
        pass
    env = os.environ.copy()
    env["PYTHONPATH"] = str(APP_DIR) + os.pathsep + str(APP_DIR.parent)
    env["PYTHONUNBUFFERED"] = "1"
    try:
        p = subprocess.Popen(
            [sys.executable, str(APP_DIR / "route_worker.py")],
            env=env, cwd=str(APP_DIR))
    except OSError as e:
        return {"ok": False, "error": f"{e}"}
    _proc.update(p=p, started=time.time())
    # 等地址文件出现（加载路网约 1.5 s）。等不到也照样返回：可能只是慢，
    # 之后的状态接口会如实报「未启动」。
    addr = ""
    for _ in range(80):
        try:
            addr = addr_file().read_text(encoding="utf-8").strip()
        except OSError:
            addr = ""
        if addr:
            break
        if p.poll() is not None:
            return {"ok": False, "error": "规划进程启动即退出，看日志"}
        time.sleep(0.1)
    threading.Thread(target=_watch, daemon=True).start()
    return {"ok": True, "addr": addr, "pid": p.pid}


def _watch() -> None:
    """看门狗：进程死了就拉起来。每 30 秒看一次。"""
    while True:
        time.sleep(30)
        p = _proc.get("p")
        if p is not None and p.poll() is None:
            continue
        if time.time() - float(_proc.get("started") or 0) < 30:
            continue
        try:
            start_worker()
        except Exception:        # noqa: BLE001 - 看门狗自己不能把网关带崩
            pass

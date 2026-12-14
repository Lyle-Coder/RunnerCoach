# -*- coding: utf-8 -*-
"""路线规划常驻进程：把共享路网留在内存里，来一个请求算一条路线。

为什么不是「每个请求起一个子进程」
----------------------------------
子进程每次都要读 7.4 MB 的 `network.json`（约 1.5 s）再建邻接表，规划本身
只要 1–2 s，相当于一半时间在重复加载。改成一个常驻进程，加载一次、之后
每个请求都是纯计算。

为什么不是「在 HTTP 进程里直接 import」
---------------------------------------
`server/api` 与 `web_render` 都刻意不在主进程 import `garmin_cn`：那边把
`HOME`/`DB` 做成模块级常量，多用户会串数据。路网虽然是共享的，但沿用同一个
边界更省心：主进程只做鉴权与转发，规划进程只做计算，两边都用 JSON 说话。

通信
----
一行 JSON 进、一行 JSON 出。地址写在 `<routes>/route.addr`，两种写法：

    unix:/opt/runnercoach/data/routes/route.sock
    tcp:127.0.0.1:41235

优先 Unix socket（Linux 服务器）；没有 `AF_UNIX` 的平台（Windows 联调）退回
**回环 TCP + 内核分配的空闲端口**，端口写进同一个文件。调用方只看这个文件，
不猜路径也不猜端口。

用法（正常由 `app.py` 拉起；前台跑便于调试）
--------------------------------------------
    python3 server/route_worker.py
"""
from __future__ import annotations

import json
import os
import socket
import socketserver
import sys
import threading
import time
import traceback
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(APP_DIR.parent))

_lock = threading.Lock()          # 规划串行：一次 2 s，串着来比抢占 GIL 稳
_started = {"at": 0.0, "pid": 0, "addr": ""}

HAS_UNIX = hasattr(socket, "AF_UNIX") and hasattr(socketserver, "UnixStreamServer")


def _routes_dir() -> Path:
    try:
        from garmin_cn.routing import routes_dir

        return routes_dir()
    except Exception:             # noqa: BLE001 - 没有 garmin_cn 也得能起来
        return Path("/tmp")


def addr_file() -> Path:
    return _routes_dir() / "route.addr"


def sock_path() -> Path:
    env = (os.environ.get("RC_ROUTE_SOCK") or "").strip()
    if env:
        return Path(env)
    d = _routes_dir()
    return (d if d.is_dir() else Path("/tmp")) / "route.sock"


def _handle(req: dict) -> dict:
    act = str(req.get("act") or "plan")
    from garmin_cn import routing

    if act == "status":
        return routing.status()
    if act == "plan":
        with _lock:
            return routing.plan(req.get("payload") or {})
    if act == "import":
        # 导入要落在**这个进程**的图上：它才是常驻持有 network.json 的那份。
        # 网关把 GPX 原文（base64）递进来，这里合并 + 落盘，然后自己重载。
        import base64
        payload = req.get("payload") or {}
        try:
            blob = base64.b64decode(payload.get("gpx") or "")
        except Exception:            # noqa: BLE001
            return {"ok": False, "error": "GPX 内容传坏了"}
        with _lock:
            return routing.import_gpx(blob, str(payload.get("user") or "ext"))
    if act == "ping":
        return {"ok": True, "pid": os.getpid(), "at": _started["at"]}
    return {"ok": False, "error": f"不支持的动作：{act}"}


MAX_REQUEST = 24 * 1024 * 1024     # 导入 GPX 时 base64 会到 10 MB 量级


class _Handler(socketserver.StreamRequestHandler):
    def _body(self) -> bytes:
        """读一条请求。两种写法：

        - 老写法：一行 JSON（小请求，比如一次规划）；
        - 分帧：`BYTES <n>\\n` + n 字节 JSON。

        为什么要分帧：`readline` 有上限，超过就只读到前半截，剩下的字节还堵在
        内核缓冲里；这边已经把截断的 JSON 当坏请求处理完并关连接，对端
        `sendall` 就会拿到 **Broken pipe**（2026-12-11 用户导 GPX 报的就是这个，
        文件约 1 MB 时必现）。分帧后长度先到、字节随后，多大都能收全。
        """
        head = self.rfile.readline(1 << 20)
        if not head:
            return b""
        if head.startswith(b"BYTES "):
            try:
                n = int(head[6:].strip())
            except ValueError:
                return b""
            if not 0 <= n <= MAX_REQUEST:
                return b""
            chunks = []
            left = n
            while left > 0:
                got = self.rfile.read(min(1 << 20, left))
                if not got:
                    break
                chunks.append(got)
                left -= len(got)
            return b"".join(chunks)
        # 老写法：.readline 已经把这一行读全了（上限 1 MB，够所有规划请求）
        return head

    def handle(self):
        try:
            raw = self._body()
        except OSError:
            return
        if not raw:
            return
        t0 = time.time()
        try:
            req = json.loads(raw.decode("utf-8", "replace") or "{}")
        except ValueError:
            req = {}
        try:
            out = _handle(req if isinstance(req, dict) else {})
        except Exception as e:        # noqa: BLE001 - 任何异常都要回话
            out = {"ok": False, "error": f"{type(e).__name__}: {e}",
                   "trace": traceback.format_exc()[-800:]}
        out["ms"] = int((time.time() - t0) * 1000)
        try:
            self.wfile.write((json.dumps(out, ensure_ascii=False) + "\n")
                             .encode("utf-8"))
        except (BrokenPipeError, ConnectionResetError):
            pass


class _Mix:
    daemon_threads = True
    request_queue_size = 64


if HAS_UNIX:
    class _UnixServer(_Mix, socketserver.UnixStreamServer):
        def get_request(self):
            conn, _addr = super().get_request()
            return conn, ("unix",)
else:                             # pragma: no cover - 只在无 AF_UNIX 的平台走
    _UnixServer = None


class _TcpServer(_Mix, socketserver.TCPServer):
    allow_reuse_address = True


def _make_server():
    """返回 (server, addr)。addr 立即写盘，调用方照着连。"""
    if HAS_UNIX:
        path = sock_path()
        try:
            path.unlink()
        except OSError:
            pass
        path.parent.mkdir(parents=True, exist_ok=True)
        srv = _UnixServer(str(path), _Handler)
        try:
            os.chmod(path, 0o660)
        except OSError:
            pass
        addr = f"unix:{path}"
    else:
        # 端口 0：让内核挑一个空闲端口，避免和别的服务撞车
        srv = _TcpServer(("127.0.0.1", 0), _Handler)
        addr = "tcp:%s:%d" % (srv.server_address[0], srv.server_address[1])
    f = addr_file()
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(addr + "\n", encoding="utf-8")
    except OSError:
        pass
    return srv, addr


def _warm() -> None:
    try:
        from garmin_cn import routing

        st = routing.status()
        if st.get("ok"):
            print(f"  路网 {st.get('total_km')} km / {st.get('edges')} 边"
                  f" · 更新 {st.get('updated')}")
        else:
            print(f"  ！{st.get('error')}")
    except Exception as e:        # noqa: BLE001 - 预热失败不影响服务
        print(f"  ！预热失败：{type(e).__name__}: {e}")


def serve() -> None:
    srv, addr = _make_server()
    _started.update(at=time.time(), pid=os.getpid(), addr=addr)
    print(f"√ 路线规划进程 {addr}")
    threading.Thread(target=_warm, daemon=True).start()
    srv.serve_forever()


def start() -> dict:
    """由 `app.py` 调用：同进程起一个守护线程把服务跑起来。"""
    try:
        srv, addr = _make_server()
    except OSError as e:
        return {"ok": False, "error": f"{e}"}
    _started.update(at=time.time(), pid=os.getpid(), addr=addr)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    threading.Thread(target=_warm, daemon=True).start()
    return {"ok": True, "addr": addr}


if __name__ == "__main__":
    serve()

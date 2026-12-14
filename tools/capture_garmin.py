# -*- coding: utf-8 -*-
"""抓一次佳明 App 的「课程搜索」请求，把完整的 query 参数记下来。

为什么需要它
------------
`/gc-api/course-service/course/search` 这个端点存在（404 说明服务不存在，400
说明服务在、参数不对），但它要的参数签名没破：报错只会说
`'searchCourses.arg13' must be a valid value of CourseSortSetting`，再往下就是
一句 `Null parameters`，不告诉缺哪个。盲猜三十多个组合没猜出来。

**抓一次真实请求，比猜一百次快。** 这个脚本只做一件事：把 URL 里带
`course-service` 的请求（以及它的响应）原样落盘，别的流量一概不碰、不落盘。

怎么用（Windows）
-----------------
1. 装一次依赖（只这一条）：

       pip install mitmproxy

2. 电脑上跑起来（保持这个窗口开着）：

       mitmdump -s tools/capture_garmin.py --listen-port 8080

   它会打印本机 IP，例如 `本机代理：192.168.1.7:8080`。

3. 手机连同一个 Wi-Fi，把 **HTTP 代理** 设成上面那个 `IP:8080`。

4. 手机浏览器打开 `http://mitm.it`，按提示装证书：
   * iOS：装完还要去「设置 → 通用 → 关于本机 → 证书信任设置」把它打开
   * Android：装成「VPN 和应用用户证书」
     ⚠️ Android 7 以后，**用户证书默认不被 App 信任**。如果佳明 App 里搜索
     报网络错误，说明被拦了 —— 两条出路：手机有 root 就把证书装成系统证书，
     或者换一台 iPhone 抓（iOS 没这个限制）。

5. 打开佳明 App → 课程/路线 → 搜一个词（比如「马拉松」）→ 等结果出来。

6. 回电脑按 Ctrl-C。结果在 `data/capture_garmin.jsonl`，每行一条 JSON：
   完整的 URL、请求头、响应前 2KB。把它发给我就够了。

如果 App 有证书绑定（pinning）
-------------------------------
表现是：装了证书、别的 App 能抓，只有佳明 App 一直转圈或报「网络异常」。
那就走另一条路 —— 网页版 `connect.garmin.cn/app/course/search`（已确认这个
路由存在），浏览器 F12 → Network → 搜一次 → 右键那条 `course-service` 请求
→ Copy as cURL，粘给我。**效果一样，还不用装证书。**
"""
from __future__ import annotations

import datetime as dt
import json
import socket
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "data" / "capture_garmin.jsonl"
HIT = "course-service"
_KEEP_HEADERS = ("accept", "content-type", "nk", "connect-csrf-token",
                 "di-backend", "user-agent", "referer", "origin")


def _lan_ip() -> str:
    """本机在局域网里的地址（手机要连的就是这个）。"""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:                           # noqa: BLE001 没网也能跑
        return "127.0.0.1"


def _append(rec: dict) -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def load(lib=None):                             # noqa: ANN001
    """mitmproxy addon 入口。没装 mitmproxy 时 import 也不报错。"""
    from mitmproxy import http

    class Capture:
        def __init__(self) -> None:
            print(f"\n本机代理：{_lan_ip()}:8080")
            print(f"落盘文件：{OUT}")
            print("手机上把 HTTP 代理指到这里，然后在 App 里搜一次路线。\n")

        def request(self, flow: "http.HTTPFlow") -> None:
            if HIT not in flow.request.pretty_url:
                return
            print(f"→ {flow.request.method} {flow.request.pretty_url[:150]}")
            _append({
                "at": dt.datetime.now().isoformat(timespec="seconds"),
                "kind": "request",
                "method": flow.request.method,
                "url": flow.request.pretty_url,
                "headers": {k: v for k, v in flow.request.headers.items()
                            if k.lower() in _KEEP_HEADERS},
                "body": (flow.request.get_text() or "")[:2000],
            })

        def response(self, flow: "http.HTTPFlow") -> None:
            if HIT not in flow.request.pretty_url:
                return
            print(f"← {flow.response.status_code} {flow.request.path[:110]}")
            _append({
                "at": dt.datetime.now().isoformat(timespec="seconds"),
                "kind": "response",
                "status": flow.response.status_code,
                "url": flow.request.pretty_url,
                "body": (flow.response.get_text() or "")[:2000],
            })

    return Capture()


if __name__ == "__main__":
    print(__doc__)
    print(f"本机代理：{_lan_ip()}:8080")

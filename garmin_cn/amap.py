# -*- coding: utf-8 -*-
"""高德导航链接：一处算，网页与 App 两个入口都用它。

为什么要单独一个模块
--------------------
同一件事以前写在 `eventui.py`（旧页渲染层）里，SPA 要用就得再抄一遍。
两份实现的后果很具体：一个把 WGS-84 直接塞给高德（偏 400~500 m，导到隔壁
街），另一个转了 GCJ-02；或者一处改了名称截断、另一处没改，Kotlin 侧
`split(",", 3)` 就把地名切成了两半。

两个入口的分工
--------------
- `marker_url` / `nav_url`：网页 URI（`uri.amap.com`）。桌面浏览器直接用，
  App 里是高德没装时的兜底。
- `act`：给 Kotlin 的原生动作（`amapNav:经度,纬度,名称`）。WebView 里点一下
  直接发 Intent，不用先打开高德网页再由网页唤起 App（多一跳，国产 ROM 常拦）。

坐标系
------
轨迹和 `trip.json` 存的都是 WGS-84；高德要 GCJ-02。转换只走 `basemap.to_gcj`
这一处，别再各写一遍火星坐标公式。
"""
from __future__ import annotations

import urllib.parse as _up


def gcj(lat, lon, name: str = "") -> tuple[float, float, str] | None:
    """返回 (GCJ 纬, GCJ 经, 清洗过的名称)；转不了返回 None。

    名称里的逗号换成空格：原生动作串用逗号分隔，Kotlin 侧 `split(",", 3)`
    才不会把地名切成两段。
    """
    try:
        from . import basemap as BM

        glat, glon = BM.to_gcj(float(lat), float(lon))
    except Exception:      # noqa: BLE001 - 坐标坏了就当没有，调用方给空串
        return None
    return glat, glon, str(name or "位置").replace(",", " ")[:30]


def nav_url(lat, lon, name: str) -> str:
    """导航到某点。**不传 from**：高德在移动端会自动把当前位置当起点。"""
    g = gcj(lat, lon, name)
    if not g:
        return ""
    glat, glon, label = g
    q = _up.urlencode({"to": f"{glon:.6f},{glat:.6f},{label}",
                       "mode": "car", "coordinate": "gaode",
                       "callnative": "1", "src": "RunnerCoach"}, safe=",")
    return "https://uri.amap.com/navigation?" + q


def marker_url(lat, lon, name: str) -> str:
    """单点标注：只定位，不规划路线。"""
    g = gcj(lat, lon, name)
    if not g:
        return ""
    glat, glon, label = g
    q = _up.urlencode({"position": f"{glon:.6f},{glat:.6f}",
                       "name": label, "coordinate": "gaode",
                       "callnative": "1", "src": "RunnerCoach"}, safe=",")
    return "https://uri.amap.com/marker?" + q


def act(lat, lon, name: str, nav: bool = True) -> str:
    """原生动作载荷：`amapNav:经度,纬度,URL编码的名称`（`amapView` 只标记）。"""
    g = gcj(lat, lon, name)
    if not g:
        return ""
    glat, glon, label = g
    kind = "amapNav" if nav else "amapView"
    return f"{kind}:{glon:.6f},{glat:.6f},{_up.quote(label, safe='')}"


def pin(lat, lon, name: str) -> dict:
    """一个可导航的点：网页 URL 与原生动作一起给，页面按环境挑一个。"""
    return {"lat": float(lat), "lon": float(lon),
            "nav_url": nav_url(lat, lon, name),
            "view_url": marker_url(lat, lon, name),
            "nav_act": act(lat, lon, name),
            "view_act": act(lat, lon, name, nav=False)}

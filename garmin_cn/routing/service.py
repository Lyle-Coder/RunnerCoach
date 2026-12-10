# -*- coding: utf-8 -*-
"""路线规划的服务层：一次请求 = 取图 → 定起点 → 选形态 → 出 GPX。

为什么单独一个模块
------------------
`server/route_worker.py` 是个常驻进程，只做一件事：把这张 7.4 MB 的共享路网
留在内存里，来一个请求算一条路线。加载一次约 1.5 s、占内存约 90 MB，放在
HTTP 主进程里等于每个请求重来一遍，放在子进程里又会把「打开页面」拖到 3 s。

口径（和 App 的「今日」一致）
----------------------------
- 起点**默认是家**，也可以给任意经纬度（吸附到最近节点，回报吸附距离）。
- 里程是**实际路线长度**，不是目标值：凑不到就如实报差多少。
- 爬升由 DEM 采样后逐段累加，页面 / GPX / 手表三处同源。
- 主干道单独统计并列出路名——「有没有把我带上国道」是用户最先问的问题。
"""
from __future__ import annotations

import json
import secrets
import threading
import time
from pathlib import Path

from .export import apply_dem, make_cps, write_gpx
from .graph import Graph, haversine, load_graph
from .paths import routes_dir
from .planner import _mine, dijkstra
from .shape import build_route, pick_plan

CACHE_TTL = 30 * 60           # 路网文件变了就重载；顺手 30 分钟一次兜底
MAX_KM = 200.0

_lock = threading.Lock()
_net = {"graph": None, "mtime": 0.0, "at": 0.0, "path": None}


def _net_path() -> Path:
    return routes_dir() / "network.json"


def network() -> Graph | None:
    """取共享路网（进程内缓存）。没有就返回 None，由调用方如实报错。"""
    path = _net_path()
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    with _lock:
        if (_net["graph"] is not None and _net["path"] == path
                and _net["mtime"] == mtime):
            return _net["graph"]
        g = load_graph(path)
        _net.update(graph=g, mtime=mtime, at=time.time(), path=path)
        return g


def status() -> dict:
    """路网现状：给页面顶部那行小字用。"""
    g = network()
    if g is None:
        return {"ok": False, "error": "还没有共享路网，先在服务器上生成 network.json"}
    path = _net_path()
    meta = {}
    mp = routes_dir() / "meta.json"
    if mp.exists():
        try:
            meta = json.loads(mp.read_text(encoding="utf-8"))
        except ValueError:
            meta = {}
    own = sum(1 for e in g.edges.values() if e.owners)
    return {"ok": True,
            "nodes": len(g.nodes), "edges": len(g.edges),
            "total_km": round(sum(e.length_m for e in g.edges.values()) / 1000, 1),
            "experience_km": round(sum(e.length_m for e in g.edges.values()
                                       if e.owners) / 1000, 1),
            "owned_edges": own,
            "main_km": round(sum(e.length_m for e in g.edges.values()
                                 if getattr(e, "road_class", "") == "main") / 1000, 1),
            "updated": meta.get("updated") or time.strftime(
                "%Y-%m-%d %H:%M", time.localtime(path.stat().st_mtime)),
            "home": list(g.home)}


TREE_TTL = 600.0          # 最短路树缓存 10 分钟


def _trees(g: Graph, node, me):
    """每个起点缓存一次 (几何距离, 带权最短路树)。

    为什么要缓存：一次 Dijkstra 在服务器上 0.7 秒（3.8 万条边、纯 Python），
    而「从家出发」这类请求会反复打同一个起点。缓存命中时整条规划从 4 秒降到
    1 秒出头——「点了没反应」有一半是这里白等出来的。

    键里必须带 `me`：带权树的权重取决于「谁在查」（熟路 ×0.62），换个身份
    就得重算，否则第二个人会拿到第一个人的路线。
    """
    store = getattr(g, "_trees", None)
    if store is None:
        store = {}
        g._trees = store
    key = (node, tuple(me) if isinstance(me, (list, tuple)) else me)
    hit = store.get(key)
    if hit and time.time() - hit[0] < TREE_TTL:
        return hit[1], hit[2]
    dist_geo, _ = dijkstra(g, node, safe=False)
    _, prev = dijkstra(g, node)
    if len(store) > 6:                    # 别让缓存无限长
        store.clear()
    store[key] = (time.time(), dist_geo, prev)
    return dist_geo, prev


def familiar(g: Graph) -> Graph:
    """只含「有人跑过」的边的子图，给单环搜索用（缓存在图对象上）。

    节点表**共享**（不是拷贝）：3.4 万个节点的字典拷一份要几十毫秒，
    而边对象本来就共享，索引到同一批对象就行。
    """
    sub = getattr(g, "_fam", None)
    if sub is None:
        sub = Graph(home=g.home, me=g.me)
        sub.nodes = g.nodes
        sub.edges = {k: e for k, e in g.edges.items() if e.owners}
        g._fam = sub
    return sub


def near_node(g: Graph, lat: float, lon: float):
    node = min(g.nodes, key=lambda n: haversine(lat, lon, g.nodes[n][0],
                                                g.nodes[n][1]))
    return node, haversine(lat, lon, g.nodes[node][0], g.nodes[node][1])


def _road_names() -> dict:
    f = routes_dir() / "mainroads_edges.json"
    if not f.exists():
        return {}
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except ValueError:
        return {}


def _usage(g: Graph, used, me: str, names: dict) -> dict:
    """四类互斥的里程：熟路 / 他人 / 外部 / 主干道。

    互斥是硬要求：以前把主干道也算进「熟路」，百分比一加就超过 100%，
    用户一眼看出是错的。
    """
    own = other = ext = main = 0.0
    roads: dict[str, float] = {}
    for k in used:
        e = g.edges[k]
        d = e.length_m / 1000.0
        if getattr(e, "road_class", "") == "main":
            main += d
            nm = names.get(f"{k[0][0]},{k[0][1]}|{k[1][0]},{k[1][1]}", "未命名")
            roads[nm] = roads.get(nm, 0.0) + d
        elif not e.owners:
            ext += d
        elif _mine(e.owners, me):
            own += d
        else:
            other += d
    top = sorted(roads.items(), key=lambda x: -x[1])[:3]
    return {"own_km": round(own, 1), "other_km": round(other, 1),
            "ext_km": round(ext, 1), "main_km": round(main, 1),
            "roads": [{"name": n, "km": round(v, 1)} for n, v in top]}


def plan(payload: dict) -> dict:
    """一次规划。payload: {start, km, asc?, user?, name?}。"""
    g = network()
    if g is None:
        return {"ok": False, "error": "服务器上还没有共享路网"}

    raw_start = str(payload.get("start") or "home").strip()
    try:
        km = float(payload.get("km") or 0)
    except (TypeError, ValueError):
        return {"ok": False, "error": "距离不是数字"}
    if not (0.5 <= km <= MAX_KM):
        return {"ok": False, "error": f"距离要在 0.5–{MAX_KM:g} km 之间"}

    # 身份用一组：真实 user_id + 引导路网时用的别名 `me`。
    # 只传一个的话，线上所有边都会被当「别人跑过的」（实测 10 km 那条
    # own_km=0），熟路折扣等于没开。
    me = [str(payload.get("user") or "me"), "me"]
    g.me = me

    if raw_start in ("", "home", "家"):
        node, off = near_node(g, g.home[0], g.home[1])
    elif "," in raw_start:
        try:
            lat, lon = (float(x) for x in raw_start.split(",", 1))
        except ValueError:
            return {"ok": False, "error": "起点写成「纬度,经度」"}
        node, off = near_node(g, lat, lon)
    else:
        return {"ok": False, "error": "起点用「家」或「纬度,经度」"}

    t0 = time.time()
    # **两棵树，缺一不可**：
    # - `dist_geo` 只用来挑折返点（离起点半程在哪），必须是纯几何距离；
    # - `prev` 用来真正走路，带安全/熟路权重（国道 ×25、熟路 ×0.62）。
    # 之前只用一棵带权树：主干道被 ×25 后，「离起点 15 km」的候选点会整体
    # 偏近，42/50/70 km 直接搜不出解（2026-12-10 演示脚本撞出来的）。
    dist_geo, prev = _trees(g, node, me)
    laps, kind, total, rho = pick_plan(g, node, dist_geo, prev, km * 1000.0,
                                       loop_graph=familiar(g))
    if not laps:
        return {"ok": False,
                "error": ("这个起点附近凑不出 %.0f km 的路线，"
                          "换近一点的距离或另一个起点试试" % km)}
    used = set(k for p in laps for k in p.edges)
    route = build_route(g, node, km, laps, total, rho, kind)
    route["gpx_pct"] = 100.0
    route["unique_km"] = round(route["distance_km"] / max(1.0, rho), 2)
    route["start"] = {"lat": round(g.nodes[node][0], 6),
                      "lon": round(g.nodes[node][1], 6),
                      "snap_m": round(off)}
    route["usage"] = _usage(g, used, me, _road_names())
    route["engine"] = {"edges": len(used), "elapsed_s": round(time.time() - t0, 2)}

    # DEM 采样：规划页和 GPX 必须同一套数，所以放在这里、只有一处。
    try:
        apply_dem(route)
    except Exception as e:          # noqa: BLE001 - 没网/没 PIL 也不该整条失败
        route["dem_error"] = f"{type(e).__name__}: {e}"

    route["cps"] = make_cps(route)
    # 随机串而不是「时间戳+余数」：GPX 下载口不登录也能拿（token 就是凭证），
    # 可枚举的名字等于把每个人的路线都摊开。
    token = secrets.token_urlsafe(9)
    try:
        path = write_gpx(route, f"RunnerCoach {km:g}km", route["cps"],
                         routes_dir() / "export", token)
        route["gpx"] = path.name
    except OSError as e:
        route["gpx_error"] = str(e)
    return {"ok": True, "route": route, "token": token}

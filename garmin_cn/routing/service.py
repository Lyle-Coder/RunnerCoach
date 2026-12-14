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
import os
import secrets
import threading
import time
from pathlib import Path

from .export import apply_dem, make_cps, write_gpx
from .graph import Graph, haversine, load_graph, save_graph
from .paths import routes_dir
from .planner import _mine, dijkstra
from .shape import (RELAX_WINDOW, build_route, loop_candidates, pick_plan,
                    taxi_leg)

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


def import_gpx(data: bytes, user: str = "ext") -> dict:
    """把一份 GPX 并进共享路网并落盘。

    只补缺口、不覆盖已有边（实跑轨迹更可信）。落盘用「写临时文件再 replace」：
    规划进程和网关是两个进程，正在读文件的读者不能看到半截 JSON。
    """
    from . import importgpx

    g = network()
    if g is None:
        return {"ok": False, "error": "服务器上还没有共享路网"}
    if not importgpx.looks_like_gpx(data):
        return {"ok": False, "error": "这不像 GPX 文件（要 .gpx，不是 .kml/.fit）"}
    try:
        stats = importgpx.merge_bytes(g, data)
    except Exception as e:            # noqa: BLE001 - 坏文件不该把接口打挂
        return {"ok": False, "error": f"解析失败：{type(e).__name__}: {e}"}
    if not stats.get("new_edges"):
        return {"ok": True, "stats": stats,
                "note": "这条轨迹的路网已经全有了（%d 条重复），没有新增"
                        % stats.get("dup_edges", 0)}

    path = _net_path()
    tmp = path.with_suffix(".importing.json")
    save_graph(g, tmp)
    os.replace(tmp, path)
    with _lock:
        _net.update(graph=None, mtime=0.0, path=None)   # 本进程下次重载

    # meta：记账，让「谁贡献了多少」查得到
    mp = routes_dir() / "meta.json"
    try:
        meta = json.loads(mp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = {}
    hist = list(meta.get("history") or [])
    hist.append({"v": int(meta.get("version") or 0) + 1,
                 "at": time.strftime("%Y-%m-%d %H:%M"),
                 "note": f"import gpx by {user}", "edges": len(g.edges),
                 "new_edges": stats["new_edges"]})
    meta.update(version=int(meta.get("version") or 0) + 1,
                updated=time.strftime("%Y-%m-%d %H:%M"),
                home=list(g.home), history=hist[-40:])
    contrib = dict(meta.get("contributors") or {})
    row = dict(contrib.get(user) or {})
    row["edges"] = int(row.get("edges") or 0) + stats["new_edges"]
    row.setdefault("joined", time.strftime("%Y-%m-%d"))
    contrib[user] = row
    meta["contributors"] = contrib
    try:
        mp.write_text(json.dumps(meta, ensure_ascii=False, indent=1) + "\n",
                      encoding="utf-8")
    except OSError:
        pass
    return {"ok": True, "stats": stats,
            "total_km": round(sum(e.length_m for e in g.edges.values()) / 1000, 1)}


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


def _asc_note(want: float, got: float, best: float, km: float) -> str:
    """把「爬升没达标」说成人话：差多少、这一带最多能凑多少、怎么才能更多。

    不写这句的话，用户填 3200 看到 +31 只会以为程序坏了——而真实情况是
    30 km 爬 3200 m 等于全程 10.7% 的坡，城市路网里根本没有这样的路。
    `got` / `best` 都是 DEM 采样值（和页面顶部那个数字同源）。
    """
    if want <= 0:
        return ""
    if abs(got - want) <= max(30.0, want * 0.15):
        return ""
    grade = want / max(1.0, km * 1000.0) * 100
    if got < want:
        txt = (f"目标 {want:.0f} m 没凑到：这条路按 DEM 只有 {got:.0f} m"
               f"（{got / max(1.0, km):.0f} m/km）。")
        if best > got * 1.15:
            txt += f"这一带同长度的路线最陡能到 {best:.0f} m。"
        if grade > 4:
            txt += (f"目标相当于平均 {grade:.1f}% 的坡，城市路网里没有这种连续爬坡——"
                    "要么把距离拉长，要么换个靠山的起点。")
        return txt
    return (f"这条路线绕不开的坡就有 {got:.0f} m，比你填的 {want:.0f} m 多 "
            f"{got - want:.0f} m（爬升只会多不会少；想更平就缩短距离或换个起点）。")


_DEM = {"obj": None}


def _dem():
    """一个进程一份 DEM：瓦片解码一次就够，别每个请求重读一遍 PNG。"""
    if _DEM["obj"] is None:
        from .dem import DEM
        d = DEM()
        _DEM["obj"] = d if d.available else False
    return _DEM["obj"] or None


def _dem_probe(g: Graph):
    """给选路阶段用的「这条路真实爬升多少」——按 DEM 采样，和出图同一套数。

    为什么不直接用边上的 ascent 累加：那是逐边算的，平路区每条边都会被 30 m
    网格噪声顶出几米，一累加就成「31 km 爬 300 m」，拿去挑爬坡只会挑到假山
    （实测同一条环：边累加 302 m，DEM 采样 30 m）。DEM 不可用（没装 PIL）时
    返回 None，调用方自然退回边累加。
    """
    try:
        from .dem import ascent_of
    except Exception:        # noqa: BLE001
        return None
    dem = _dem()
    if dem is None:
        return None

    def probe(laps) -> float | None:
        up = 0.0
        for p in laps:
            pts = [g.nodes[n] for n in p.nodes]
            prof = dem.profile(pts, step_m=100.0)   # 100 m 足够排序，50 m 白花一倍时间
            if len(prof) < 2:
                return None
            u, _ = ascent_of(prof, smooth=2, min_gain=0.8)
            up += u
        return up
    return probe


def _hill(g: Graph) -> dict:
    """每个节点周围的「爬升势」：相邻非主干道边的 ascent 之和。

    只用来挑「打车去哪儿跑」的候选山脚——真要算爬升还得看 DEM（选路阶段
    会再采一遍）。这里要的是「山味儿」，粗一点没关系，但必须便宜。
    """
    h = getattr(g, "_hill", None)
    if h is None:
        h = {}
        for k, e in g.edges.items():
            d = getattr(e, "ascent_m", 0.0) or 0.0
            if d <= 0 or getattr(e, "road_class", "") == "main":
                continue
            a, b = k
            h[a] = h.get(a, 0.0) + d
            h[b] = h.get(b, 0.0) + d
        g._hill = h
    return h


def _trailheads(g: Graph, dist, limit: int = 2) -> list:
    """打车能到的「山脚」：路网距离 6–35 km、爬升势最高的几个点，彼此隔 4 km。"""
    hill = _hill(g)
    cands = []
    for n in g.nodes:
        d = dist.get(n)
        if d is None or not (6000.0 <= d <= 35000.0):
            continue
        v = hill.get(n, 0.0)
        if v > 0:
            cands.append((v, d, n))
    cands.sort(key=lambda x: -x[0])
    out = []
    for _, _, n in cands:
        la, lo = g.nodes[n]
        if any(haversine(la, lo, g.nodes[m][0], g.nodes[m][1]) < 4000 for m in out):
            continue
        out.append(n)
        if len(out) >= limit:
            break
    return out


def _taxi_both(g: Graph, a, b) -> dict:
    """往返两段车：家 → 山脚、山脚 → 家。"""
    out = taxi_leg(g, a, b)
    back = taxi_leg(g, b, a)
    return {"dist_m": out["dist_m"] + back["dist_m"],
            "time_s": out["time_s"] + back["time_s"],
            "fee": out["fee"] + back["fee"],
            "legs": {"out": out, "back": back},
            "source": "approx", "mode": "to_trailhead"}


def _best_trailhead(g: Graph, home_node, km: float, asc: float, me,
                    include_home: bool = True, limit: int = 2):
    """打车出去：在山脚各规划一条，挑「爬升/里程最贴 + 车费可接受」的那个。

    候选里**一定有家自己**：5 km 想跑个轻松课，没人愿意打车 16 km 去爬山；
    车费只是并列时的取舍（0.03），不能盖过「爬升是否达标」。
    """
    dist0, _ = _trees(g, home_node, me)
    best = None
    cands = ([home_node] if include_home else []) + _trailheads(g, dist0, limit)
    for n in cands:
        d2, p2 = _trees(g, n, me)
        p = pick_plan(g, n, d2, p2, km * 1000.0, loop_graph=familiar(g),
                      asc_t=asc, mode="loop",
                      asc_probe=_dem_probe(g) if asc > 0 else None)
        if not p.laps:
            continue
        # 选到家自己就没有「打车」这回事了，别在页面上报「打车 0 km / ¥0」
        taxi = _taxi_both(g, home_node, n) if n != home_node else None
        sc = abs(p.total_m - km * 1000.0) / max(1.0, km * 1000.0)
        if asc > 0:
            sc += 1.2 * abs(p.asc_m - asc) / max(200.0, asc)
        if taxi:
            sc += 0.03 * (taxi["time_s"] / 600.0 + taxi["fee"] / 50.0)
        if best is None or sc < best[0]:
            best = (sc, n, p, taxi)
        # 家自己就够爬升了：不用再挨个试山脚（每个要多一次最短路 + DEM）
        if n == home_node and (asc <= 0 or p.asc_m >= asc * 0.75):
            return best
    return best


def plan(payload: dict) -> dict:
    """一次规划。payload: {start, km, asc?, mode?, user?, name?}。

    `mode` 四种走法：
    - `auto`（默认）：长距离（≥40 km）优先「跑出去打车回」；
    - `loop`：只跑闭环/折返，不坐车；
    - `point`：强制「跑出去 · 打车回」；
    - `taxi`：**打车去山脚**，在那边跑完再打车回——家修在平原、要练爬升只能这样。
    `asc` 是**目标**爬升，不是硬约束——附近没那样的坡时如实报「最多只有多少」，
    并且给一条「打车去山脚」的可点方案（`trail_hint`）。
    """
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
    try:
        asc = max(0.0, float(payload.get("asc") or 0))
    except (TypeError, ValueError):
        asc = 0.0
    if asc > 20000:
        return {"ok": False, "error": "目标爬升太大了（上限 20000 m）"}
    # `asc_max`：爬升**上限**。和 `asc`（目标值）是两种语义：
    # 目标是「尽量接近」，上限是「超过就不要」。用户想跑平路环线时只会给
    # 上限，老代码把没给目标当成 0，于是按「最接近 0」算成了最陡的那条。
    try:
        asc_max = max(0.0, float(payload.get("asc_max") or 0))
    except (TypeError, ValueError):
        asc_max = 0.0
    if asc_max > 20000:
        return {"ok": False, "error": "爬升上限太大了（上限 20000 m）"}
    if asc and asc_max and asc_max < asc:
        # 两个都填但互相矛盾：以上限为准，别给一条注定超标的
        asc = 0.0
    mode = str(payload.get("mode") or "auto").strip().lower()
    if mode not in ("auto", "loop", "taxi", "point"):
        mode = "auto"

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
    home_node = node
    probe = _dem_probe(g) if (asc > 0 or asc_max > 0) else None
    taxi = None
    trail_best = None
    auto_taxi = None
    if mode == "taxi":
        # 打车出去：家在这头、山在那头，先在城里凑不出爬升，就换个起点跑。
        best = _best_trailhead(g, node, km, asc, me)
        if best is None:
            return {"ok": False,
                    "error": ("35 km 内没找到适合打车过去跑的山脚。"
                              "换个距离，或者直接把起点填成想去的那个地方。")}
        score, tnode, plan, taxi = best
        node, off = tnode, 0.0
        dist_geo, prev = _trees(g, node, me)
    else:
        # 先按 8% 硬窗口找；找不到再退让到 25%，交出一条「差多少」说得清的路线，
        # 而不是一句「凑不出」把人堵死（100 km 在某些起点就是这么被拒的）。
        plan = pick_plan(g, node, dist_geo, prev, km * 1000.0,
                         loop_graph=familiar(g), asc_t=asc, mode=mode,
                         asc_probe=probe, asc_max=asc_max)
        if not plan.laps:
            plan = pick_plan(g, node, dist_geo, prev, km * 1000.0,
                             loop_graph=familiar(g), asc_t=asc, mode=mode,
                             window=RELAX_WINDOW, asc_probe=probe,
                             asc_max=asc_max)
        if not plan.laps:
            reach = max(dist_geo.values()) if dist_geo else 0.0
            return {"ok": False,
                    "error": ("这个起点附近凑不出 %.0f km 的路线（路网从这儿最远只通到 "
                              "%.1f km，折返最多 %.0f km）。换个起点，或者把距离改小。"
                              % (km, reach / 1000, reach * 2 / 1000))}
        # `auto` 的「自动」要真的自动：城里爬升差目标太远时，直接换成
        # 「打车去山脚」。只给一条链接等于把决定推回给用户（2026-12-11 报过
        # 「既没打车，也没遵守约束算爬升」——20 km 想要 2000 m，城里只有 31 m）。
        if mode == "auto" and asc > 0 and plan.asc_m < asc * 0.7:
            home_asc = plan.asc_m
            trail_best = _best_trailhead(g, node, km, asc, me)
            if trail_best:
                _sc, tnode, tplan, ttaxi = trail_best
                if (ttaxi and tplan.asc_m > plan.asc_m * 1.3
                        and abs(tplan.asc_m - asc) < abs(plan.asc_m - asc)):
                    node, off = tnode, 0.0
                    plan, taxi = tplan, ttaxi
                    dist_geo, prev = _trees(g, node, me)
                    auto_taxi = {"home_asc": round(home_asc),
                                 "asc": round(tplan.asc_m)}
    laps, kind, total, rho = plan
    used = set(k for p in laps for k in p.edges)
    route = build_route(g, node, km, laps, total, rho, kind)
    route["gpx_pct"] = 100.0
    route["unique_km"] = round(route["distance_km"] / max(1.0, rho), 2)
    route["start"] = {"lat": round(g.nodes[node][0], 6),
                      "lon": round(g.nodes[node][1], 6),
                      "snap_m": round(off)}
    route["usage"] = _usage(g, used, me, _road_names())
    # 导入 OSM 之后「全部为跑过的路段」就不成立了：按实际用量改写这句
    _ext_km = route["usage"].get("ext_km") or 0
    if _ext_km > 1.0 and route.get("note"):
        route["note"] = route["note"].replace(
            "全部为跑过的路段", f"含 {_ext_km:.0f} km 外部路网（没跑过的路）")
    route["engine"] = {"edges": len(used), "elapsed_s": round(time.time() - t0, 2)}
    route["mode"] = mode
    route["asc_target"] = round(asc) if asc else 0
    route["asc_max"] = round(asc_max) if asc_max else 0
    route["taxi"] = taxi or plan.taxi
    route["relaxed"] = plan.relaxed
    route["from_home"] = {"lat": round(g.nodes[home_node][0], 6),
                          "lon": round(g.nodes[home_node][1], 6)}

    # DEM 采样：规划页和 GPX 必须同一套数，所以放在这里、只有一处。
    try:
        apply_dem(route)
    except Exception as e:          # noqa: BLE001 - 没网/没 PIL 也不该整条失败
        route["dem_error"] = f"{type(e).__name__}: {e}"

    route["asc_note"] = _asc_note(asc, route.get("ascent_m") or 0,
                                  plan.max_asc_m, route["distance_km"])
    # 上限做不到时说清「最平是多少」——用户要的是「少爬」，不是「没路」。
    # 这条和 asc_note 不重叠：asc_note 只在给了目标值时出现。
    if asc_max > 0:
        got = route.get("ascent_m") or 0
        if got > asc_max * 1.02:
            kind_txt = ("能闭合的环里最平的一条" if route.get("kind") == "familiar_loop"
                        else "最平的一条")
            route["asc_cap_note"] = (
                f"这一带 {km:g} km 没有爬升 ≤{asc_max:.0f} m 的路线：{kind_txt}也有 "
                f"{got:.0f} m（多 {got - asc_max:+.0f}）。要么把距离改短、把起点挪到"
                "平一点的地方，要么接受这个爬升。")
        elif got > 0:
            route["asc_cap_note"] = ""
    if auto_taxi:
        route["auto_note"] = (f"起点这儿的 {km:g} km 只有 {auto_taxi['home_asc']} m 爬升，"
                              f"按目标自动改成「打车去山脚」：那边这条是 "
                              f"{route['ascent_m']} m。不想要就选「只跑闭环」。")
    # 没能给环（长距离必然如此）：把「这块路网最长的环是多少」算出来给用户看，
    # 再给一个一键切过去的入口。光说「没有」用户不信——他觉得地图上到处都是路。
    if kind != "familiar_loop" and km >= 33:
        try:
            got = loop_candidates(familiar(g), node, 30_500.0, want=1)
        except Exception:            # noqa: BLE001
            got = None
        if got:
            best_loop = min(got, key=lambda p: abs(p.length_m - 30_500.0))
            route["loop_alt"] = {
                "km": round(best_loop.length_m / 1000.0, 1),
                "asc": round(best_loop.ascent_m),
            }
            route["loop_note"] = (
                f"这块路网从这儿出发，能闭合的最长环是 {route['loop_alt']['km']:g} km"
                f"（再多就没有可绕回来的岔路了）。"
                f"{km:g} km 只能单程打车或折返——想跑环就点下面那条。")
    # 段数太多 = 同一小片路来回刷。能交但要说清，不然用户拿到「9 段折返」
    # 只会觉得算法在瞎凑（4 段以上就要提醒）。
    if len(laps) >= 4:
        route["seg_note"] = (f"这条是靠 {len(laps)} 段折返硬拼出来的，"
                             f"唯一路段只有 {route['unique_km']:.0f} km——"
                             "起点周围的路网不够大。换到家附近或导入更多轨迹会好很多。")
    # 环比目标长一截（闭环的代价）：说清楚，别让人以为算法算错了
    if (kind == "familiar_loop" and km > 0
            and abs(route["distance_km"] - km) / km > 0.10):
        route["loop_long_note"] = (
            f"为了给你一条真闭环，实际是 {route['distance_km']:.1f} km"
            f"（目标 {km:g} km，多 {route['distance_km'] - km:+.1f}）。"
            "这块路网到这个里程只有这几种闭合方式，不想多跑就选「只跑折返」。")

    # 给了单程（ρ=1）但爬升不贴：把折返版的数据也报出来，让用户自己取舍
    if (plan.kind == "point_to_point" and asc > 0 and plan.alt_asc_m
            and abs(plan.alt_asc_m - asc) < abs((route.get("ascent_m") or 0) - asc) * 0.8):
        route["alt_note"] = (
            f"这条是单程不回头（{route['distance_km']:.1f} km、ρ=1），"
            f"代价是爬升 {route.get('ascent_m')} m。折返版能爬到 "
            f"{plan.alt_asc_m:.0f} m（更贴目标），但要把 {route['unique_km']:.0f} km "
            "原路跑两遍——想换就把「怎么去」改成「只跑闭环」。")

    # 想打车却没给单程：说清是「单程的爬升差太远」，别让人以为开关没生效
    if (mode == "auto" and km >= 40 and asc > 0 and plan.p2p_asc_m > 0
            and plan.kind != "point_to_point"):
        route["p2p_note"] = (f"单程（打车回）方案在 {km:g} km 上只有 "
                             f"{plan.p2p_asc_m:.0f} m 爬升，和你填的 {asc:.0f} m 差太多，"
                             "所以这次给了折返。想要单程就把目标爬升调低一点。")

    # 城里爬升够不到目标时，主动算一个「打车到山脚」的方案给链接。
    # 家修在平原上的人（西安、北京…）要练爬升只能这样，不给提示等于没解。
    # 打车模式却选回了家（附近没有中等坡度的山脚）时也给——那是最需要指路的时刻。
    if ((mode != "taxi" or taxi is None) and asc > 0
            and (route.get("ascent_m") or 0) < asc * 0.7):
        best = trail_best
        if not best or not best[3]:
            try:
                best = _best_trailhead(g, home_node, km, asc, me,
                                       include_home=False, limit=1)
            except Exception:        # noqa: BLE001 - 建议算不出来不该影响主结果
                best = None
        if best:
            _, tn, tp, ttaxi = best
            if tp.asc_m > (route.get("ascent_m") or 0) * 1.3 and ttaxi:
                route["trail_hint"] = {
                    "lat": round(g.nodes[tn][0], 5),
                    "lon": round(g.nodes[tn][1], 5),
                    "km": round(tp.total_m / 1000.0, 1),
                    "asc": round(tp.asc_m),
                    "dist_km": round(ttaxi["dist_m"] / 2000.0),  # 单程
                    "fee": round(ttaxi["fee"] / 2),
                    "minutes": round(ttaxi["time_s"] / 120.0),
                }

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

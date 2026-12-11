# -*- coding: utf-8 -*-
"""把 OSM 的城市街道/步道并进共享路网（补上「跑过的路」没覆盖的地方）。

为什么用 OSM 而不是两步路
------------------------
两步路的「轨迹路网」是 App 里的**离线图层**（官方说明：只能在地图 ≥12 级时
下载成叠加数据），没有公开导出；能拿的只有一条条轨迹的 GPX，靠人工攒。
OSM 是开放数据（ODbL），可以按需批量取几何，且城市街道 + 山径都在里面，
用来把「树状的跑迹网」补成有环的路网正合适。

取数
----
Overpass API，按 0.05° 瓦片取（单次查询太大容易超时）。只取能跑的路面：

    highway in (path|footway|track|cycleway|steps|pedestrian|
                living_street|residential|unclassified|service|
                tertiary|tertiary_link|secondary|secondary_link|primary)

不含 motorway/trunk（高速不能跑，`road_class=main` 也没必要带进来）。

合并规则和 GPX 导入一致：50 m 网格落边、>180 m 断点不连、**已有边不覆盖**；
新边 `src="osm"`、`owners=[]`（检索原价）。爬升由 `recalc_dem.py` 或运行时的
DEM 采样补，这里先置 0。

用法:
    python tools/fetch_osm.py --center 34.124,108.830 --radius 25
    python tools/fetch_osm.py --center 34.124,108.830 --radius 25 --write
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from garmin_cn.routing.graph import (Edge, Graph, grid_key, haversine,  # noqa: E402
                                     load_graph, save_graph)

OVERPASS = ("https://overpass-api.de/api/interpreter",
            "https://overpass.kumi.systems/api/interpreter",
            "https://overpass.private.coffee/api/interpreter")
HIGHWAY = ("path|footway|track|cycleway|steps|pedestrian|living_street|"
           "residential|unclassified|service|tertiary|tertiary_link|"
           "secondary|secondary_link|primary")
UA = {"User-Agent": "RunnerCoach/1.0 (+https://runnercoach.cn)"}
TILE = 0.10          # 瓦片边长（度）≈ 11 km。再大 Overpass 会 502，
                     # 再小则每次都要排 50 s 队，总时长反而更长。
MAX_JUMP = 180.0


def _query(bbox, tries=2):
    south, west, north, east = bbox
    q = (f'[out:json][timeout:60];'
         f'way["highway"~"^({HIGHWAY})$"]({south:.5f},{west:.5f},'
         f'{north:.5f},{east:.5f});out tags geom;')
    data = urllib.parse.urlencode({"data": q}).encode()
    last = None
    for i in range(tries):
        for host in OVERPASS:
            try:
                req = urllib.request.Request(host, data=data, headers=UA)
                with urllib.request.urlopen(req, timeout=120) as r:
                    return json.loads(r.read())
            except Exception as e:        # noqa: BLE001 换个镜像再试
                last = e
                # Overpass 忙的时候会连续 502/超时，退避着来比猛冲更快
                time.sleep(8 + 10 * i)
    raise last if last else RuntimeError("overpass 全挂了")


def _add_way(g: Graph, geom, stats, highway="") -> None:
    if not geom or len(geom) < 2:
        return
    chain = [grid_key(geom[0]["lat"], geom[0]["lon"], 50)]
    g.nodes.setdefault(chain[0], (round(geom[0]["lat"], 6),
                                  round(geom[0]["lon"], 6)))
    for p in geom[1:]:
        k = grid_key(p["lat"], p["lon"], 50)
        if k == chain[-1]:
            continue
        g.nodes.setdefault(k, (round(p["lat"], 6), round(p["lon"], 6)))
        a, b = chain[-1], k
        pa, pb = g.nodes[a], g.nodes[b]
        length = haversine(pa[0], pa[1], pb[0], pb[1])
        if length > MAX_JUMP:          # 折线跳过河/桥的直连，别造一条假边
            chain.append(k)
            continue
        key = tuple(sorted((a, b)))
        if key not in g.edges:
            g.edges[key] = Edge(a=key[0], b=key[1], length_m=length,
                                ascent_m=0.0, descent_m=0.0, count=1,
                                src="osm", owners=[],
                                # primary 是城市主干道，和 G 国道一样重罚
                                road_class="main" if highway == "primary" else "")
            stats["new_edges"] += 1
            stats["new_km"] += length / 1000.0
        else:
            stats["dup_edges"] += 1
        chain.append(k)


def fetch(center, radius_km, graph_path, write=False, tile=TILE):
    g = load_graph(graph_path)
    nodes0, edges0 = len(g.nodes), len(g.edges)
    la, lo = center
    dlat = radius_km / 111.0
    dlon = radius_km / (111.0 * max(0.2, math.cos(math.radians(la))))
    south, north = la - dlat, la + dlat
    west, east = lo - dlon, lo + dlon
    rows = max(1, int(math.ceil((north - south) / tile)))
    cols = max(1, int(math.ceil((east - west) / tile)))
    stats = {"new_edges": 0, "dup_edges": 0, "new_km": 0.0,
             "ways": 0, "tiles": 0, "failed": 0}
    failed = []
    t0 = time.time()
    for i in range(rows):
        for j in range(cols):
            s = south + i * tile
            w = west + j * tile
            bbox = (s, w, min(s + tile, north), min(w + tile, east))
            try:
                d = _query(bbox)
            except Exception as e:      # noqa: BLE001
                stats["failed"] += 1
                failed.append(((i, j), bbox))
                print(f"  瓦片 {i},{j} 失败：{type(e).__name__}", flush=True)
                continue
            ways = d.get("elements") or []
            stats["ways"] += len(ways)
            for wd in ways:
                _add_way(g, wd.get("geometry"), stats,
                         (wd.get("tags") or {}).get("highway", ""))
            stats["tiles"] += 1
            time.sleep(2)                 # 别把公共实例打急
            print(f"  瓦片 {i + 1}/{rows}-{j + 1}/{cols}: {len(ways)} ways，"
                  f"累计新增 {stats['new_edges']} 边 / "
                  f"{stats['new_km']:.0f} km（{time.time() - t0:.0f}s）", flush=True)
    # 失败的瓦片切成 2×2 再补一次：整块超时/502 时小块往往能过，
    # 留下一个空洞会把城市路网切断，环路就闭不上了。
    for (i, j), bb in list(failed):
        s0, w0, s1, w1 = bb
        ms, mw = (s0 + s1) / 2, (w0 + w1) / 2
        for sub in ((s0, w0, ms, mw), (s0, mw, ms, w1),
                    (ms, w0, s1, mw), (ms, mw, s1, w1)):
            try:
                d = _query(sub, tries=1)
            except Exception:       # noqa: BLE001
                continue
            ways = d.get("elements") or []
            stats["ways"] += len(ways)
            for wd in ways:
                _add_way(g, wd.get("geometry"), stats,
                         (wd.get("tags") or {}).get("highway", ""))
            stats["tiles"] += 1
            stats["failed"] -= 1
        print(f"  补瓦片 {i},{j} 完成，累计新增 {stats['new_edges']} 边", flush=True)
    stats.update(nodes0=nodes0, edges0=edges0,
                 new_nodes=len(g.nodes) - nodes0,
                 total_edges=len(g.edges),
                 total_km=round(sum(e.length_m for e in g.edges.values()) / 1000, 1))
    if write and stats["new_edges"]:
        save_graph(g, graph_path)
        stats["written"] = True
    return stats


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--center", default="34.12435,108.83028")
    ap.add_argument("--radius", type=float, default=25.0, help="半径 km")
    ap.add_argument("--graph", default=str(ROOT / "data/routes/network.json"))
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    la, lo = (float(x) for x in a.center.split(","))
    st = fetch((la, lo), a.radius, Path(a.graph), write=a.write)
    print(json.dumps(st, ensure_ascii=False))


if __name__ == "__main__":
    main()

"""OSM 骨架注入（简化版）：轮辐+同心环，每段一条带真实车行长度有权边。

背景：缺口补边（augment.py）只在近处生成短环，家到 2km+ 仍是单通道树，
      DFS 450 万状态找不到 5km 环。根因是拓扑缺大环，不是权重问题。
做法：8 方位 × 2 半径锚点，OSRM 取每段真实车行长度；把每段作为一条边：
      家↔内圈（轮辐）、内圈环、内↔外径向、外圈环。
      一段一条边而非几何点链——闭环规划只需拓扑+长度，无需细粒度几何。
      爬升记 0（西安平原；生产用 DEM 精修）。

用法:
    python preview/routeplanner/skeleton.py
"""
from __future__ import annotations

import json
import math
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from graph import Graph, Edge, load_graph, save_graph, haversine

HERE = Path(__file__).resolve().parent
OSRM = "https://router.project-osrm.org"


def _get(url, tries=3, timeout=45):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "routeplanner-prototype/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except Exception as e:
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"OSRM 失败 {last}")


def route_len(a, b):
    """OSRM 车行距离(m)。"""
    cs = f"{b[1]},{b[0]};{a[1]},{a[0]}"
    u = f"{OSRM}/route/v1/driving/{cs}?overview=false"
    d = _get(u)
    if d.get("code") != "Ok" or not d.get("routes"):
        return None
    return d["routes"][0]["distance"]


def _off(lat, lon, dx_m, dy_m):
    return (lat + dy_m / 111000.0,
            lon + dx_m / (111000.0 * math.cos(math.radians(lat))))


def build_links(home, radii=(1200.0, 2400.0), n_dir=8):
    anchors = []
    for r in radii:
        for i in range(n_dir):
            ang = 2 * math.pi * i / n_dir
            anchors.append(_off(home[0], home[1], r * math.cos(ang), r * math.sin(ang)))
    links = []
    for ri in range(len(radii)):          # 同心环
        for i in range(n_dir):
            links.append((ri * n_dir + i, ri * n_dir + (i + 1) % n_dir))
    for i in range(n_dir):                # 径向
        links.append((i, n_dir + i))
    for i in range(n_dir):                # 家→内圈轮辐
        links.append(("home", i))
    return anchors, links


def inject(g: Graph, anchors, links, lengths, home_id, offset=3_000_000):
    """每段 link 作为一条有权边插入。返回统计。"""
    added_e = 0

    def node_id(ref):
        if ref == "home":
            return home_id
        lat, lon = anchors[ref]
        if haversine(lat, lon, g.home[0], g.home[1]) < 150.0:
            return home_id
        # 锚点：用固定网格 id（不为 home 时）
        k = (round(lat * 111000 / 50.0) + offset,
             round(lon * 111000 * math.cos(math.radians(lat)) / 50.0) + offset)
        if k not in g.nodes:
            g.nodes[k] = (lat, lon)
        return k

    for idx, L in lengths.items():
        a_ref, b_ref = links[idx]
        a, b = node_id(a_ref), node_id(b_ref)
        if a == b or L is None or L < 1:
            continue
        key = tuple(sorted((a, b)))
        if key in g.edges:
            continue
        g.edges[key] = Edge(a=key[0], b=key[1], length_m=L,
                            ascent_m=0.0, descent_m=0.0, count=1,
                            sample_pts=[g.nodes[a], g.nodes[b]])
        added_e += 1
    return {"added_edges": added_e, "links": len(lengths)}


def main():
    base = HERE / "route_graph_aug.json" if (HERE / "route_graph_aug.json").exists() \
        else HERE / "route_graph.json"
    g = load_graph(base)
    print("注入前:", g.stats())
    anchors, links = build_links(g.home)
    lengths = {}
    for k, (a, b) in enumerate(links):
        pa = g.home if a == "home" else anchors[a]
        pb = g.home if b == "home" else anchors[b]
        try:
            L = route_len(pa, pb)
            if L:
                lengths[k] = L
        except Exception as e:
            print("  长度失败", k, type(e).__name__)
        time.sleep(0.35)
    print(f"取到长度 {len(lengths)}/{len(links)}")
    home_id = min(g.nodes, key=lambda n: haversine(g.home[0], g.home[1],
                                                    g.nodes[n][0], g.nodes[n][1]))
    stat = inject(g, anchors, links, lengths, home_id)
    print("注入统计:", stat)
    print("注入后:", g.stats())
    out = HERE / "route_graph_skel.json"
    save_graph(g, out)
    print("→", out)


if __name__ == "__main__":
    main()

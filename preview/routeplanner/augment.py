"""用 OSRM 真实车行几何补 G_r 的环（解决 drive 闭环无解）。

思路：
- 原 G_r 是单次跑步轨迹，家周边呈树状链，删一条路径边即断 → 无环可用。
- 找「直线距离近但 G_r 路网绕远」的缺口对（r = d_graph/d_straight > 阈值）。
- 对缺口对调 OSRM route 取真实车行几何（geojson），按 50m 网格抽稀成新节点/边。
- 新边带 source='osm'、爬升 0（西安平原；生产应用 DEM 精修）。
- 补边后圈秩上升，drive 简单环可构造。

用法:
    python preview/routeplanner/augment.py           # 补环并落盘 route_graph_aug.json
"""
from __future__ import annotations

import heapq
import json
import math
import random
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from graph import Graph, Edge, load_graph, save_graph, haversine

HERE = Path(__file__).resolve().parent
OSRM = "https://router.project-osrm.org"
MIN_STRAIGHT = 80.0      # 缺口对直线下限（太近无意义）
MAX_STRAIGHT = 600.0     # 上限（超出补边成本过高）
MIN_RATIO = 2.3          # 绕行比阈值
GRID_M = 50.0            # 补边抽稀网格（与原图一致）
MAX_PAIRS = 260          # 补边对上限（控制公共请求量）
PAUSE = 0.5              # 礼貌间隔
RATIO_SAMPLE = 1200      # 缺口筛选时对多少候选对算最短路


def _get(url, tries=3, timeout=40):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "routeplanner-prototype/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except Exception as e:
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"OSRM 失败: {last}")


def _adj_index(g):
    """邻接索引：Graph.adj 是全表扫描，Dijkstra 反复调用会退化。"""
    idx = {n: [] for n in g.nodes}
    for key, e in g.edges.items():
        a, b = key
        idx[a].append((b, e))
        idx[b].append((a, e))
    return idx


def _sp(g, s, t, adj_idx):
    """G_r 最短路长度（Dijkstra）。"""
    dist = {s: 0.0}
    pq = [(0.0, s)]
    while pq:
        d, u = heapq.heappop(pq)
        if d > dist.get(u, float("inf")):
            continue
        if u == t:
            return d
        for v, e in adj_idx.get(u, []):
            nd = d + e.length_m
            if nd < dist.get(v, float("inf")):
                dist[v] = nd
                heapq.heappush(pq, (nd, v))
    return None


def find_gaps(g, seed=42):
    """找高绕行缺口对：直线近但 G_r 绕远。"""
    nodes = g.nodes
    ids = list(nodes)
    hp = nodes[g.home_node()] if hasattr(g, "home_node") else nodes[
        min(ids, key=lambda n: haversine(g.home[0], g.home[1], nodes[n][0], nodes[n][1]))]
    local = [n for n in ids
             if haversine(hp[0], hp[1], nodes[n][0], nodes[n][1]) <= 12000]

    # 网格桶找直线候选对
    cell = 600.0
    bucket = {}
    for n in local:
        lat, lon = nodes[n]
        key = (int(lat * 1000 // cell), int(lon * 1000 // cell))
        bucket.setdefault(key, []).append(n)

    pairs = []
    for key, ns in bucket.items():
        a, b = key
        near = []
        for da in (-1, 0, 1):
            for db in (-1, 0, 1):
                near += bucket.get((a + da, b + db), [])
        for n in ns:
            lat, lon = nodes[n]
            for m in near:
                if m <= n:
                    continue
                la, lo = nodes[m]
                d = haversine(lat, lon, la, lo)
                if MIN_STRAIGHT <= d <= MAX_STRAIGHT:
                    pairs.append((n, m, d))
    rng = random.Random(seed)
    rng.shuffle(pairs)

    adj_idx = _adj_index(g)
    gaps = []
    for n, m, ds in pairs[:RATIO_SAMPLE]:
        dg = _sp(g, n, m, adj_idx)
        if dg is None:
            continue
        if dg / ds >= MIN_RATIO:
            gaps.append((n, m, ds, dg))
        if len(gaps) >= MAX_PAIRS:
            break
    gaps.sort(key=lambda x: -x[3] / x[2])     # 绕行比高的优先
    return gaps


def _grid_key(lat, lon, meters=GRID_M):
    # 50m 网格：纬度 ~0.00045°，经度按纬度缩放
    return (round(lat * 111000 / meters), round(lon * 111000 * math.cos(math.radians(lat)) / meters))


def route_geometry(a, b):
    """OSRM route 的 geojson 坐标点 [(lat,lon),...]。"""
    cs = f"{a[1]},{a[0]};{b[1]},{b[0]}"
    u = f"{OSRM}/route/v1/driving/{cs}?overview=full&geometries=geojson&steps=false"
    r = _get(u)
    if r.get("code") != "Ok" or not r.get("routes"):
        return None
    coords = r["routes"][0]["geometry"]["coordinates"]
    # geojson 是 [lon, lat] → 转 [lat, lon]
    return [(lat, lon) for lon, lat in coords]


def augment(g, gaps, progress=True):
    """把缺口对的 OSRM 车行几何抽稀成新边，叠加进 g（原地）。返回统计。"""
    added_nodes = 0
    added_edges = 0
    skipped = 0
    for idx, (n, m, ds, dg) in enumerate(gaps):
        pts = route_geometry(g.nodes[n], g.nodes[m])
        if not pts or len(pts) < 2:
            skipped += 1
            continue
        # 按网格抽稀：同一网格只留首次出现的点
        seen = set()
        chain = []
        for lat, lon in pts:
            key = _grid_key(lat, lon)
            if key in seen:
                continue
            seen.add(key)
            # 网格 key 转成整数元组 id，加偏移避免与原 50m 网格 id 冲突；
            # 必须同为整数元组，否则 tuple(sorted(...)) 混合 str/tuple 会崩。
            nid = (key[0] + 1_000_000, key[1] + 1_000_000)
            if nid not in g.nodes:
                g.nodes[nid] = (lat, lon)
                added_nodes += 1
            chain.append(nid)

        # 强制把 chain 首尾锚到缺口原节点 n/m：车行吸附点可能与原节点偏离，
        # 只在 <80m 才复用会导致整条补边链悬空、制造孤立分量。
        # 这里无条件连一条 n↔chain[0] / chain[-1]↔m 的短边（限制 400m）。
        def anchor_edge(u, v):
            if u == v:
                return
            L = haversine(*g.nodes[u], *g.nodes[v])
            if L < 1 or L > 400:
                return
            key = tuple(sorted((u, v)))
            if key in g.edges:
                return
            g.edges[key] = Edge(a=key[0], b=key[1], length_m=L,
                                ascent_m=0.0, descent_m=0.0, count=1,
                                sample_pts=[g.nodes[u], g.nodes[v]])

        for a, b in zip(chain, chain[1:]):
            pa, pb = g.nodes[a], g.nodes[b]
            L = haversine(*pa, *pb)
            if L < 1 or L > 250:
                continue
            key = tuple(sorted((a, b)))
            if key in g.edges:
                continue
            g.edges[key] = Edge(a=key[0], b=key[1], length_m=L,
                                ascent_m=0.0, descent_m=0.0, count=1,
                                sample_pts=[pa, pb])
            added_edges += 1
        # 锚点连接：OSRM 几何首尾 → 原缺口节点 n / m
        before = len(g.edges)
        anchor_edge(chain[0], n)
        anchor_edge(chain[-1], m)
        added_edges += len(g.edges) - before
        if progress and (idx + 1) % 50 == 0:
            print(f"  {idx+1}/{len(gaps)} 边+{added_edges}", flush=True)
        time.sleep(PAUSE)
    return {"gap_pairs": len(gaps), "skipped": skipped,
            "added_nodes": added_nodes, "added_edges": added_edges}


def main():
    g = load_graph(HERE / "route_graph.json")
    print("补环前:", g.stats())
    gaps = find_gaps(g)
    print(f"缺口对: {len(gaps)}（绕行比 {gaps[-1][3]/gaps[-1][2]:.1f}–{gaps[0][3]/gaps[0][2]:.1f}）")
    stat = augment(g, gaps)
    print("补边统计:", stat)
    print("补环后:", g.stats())
    out = HERE / "route_graph_aug.json"
    save_graph(g, out)
    print("→", out)


if __name__ == "__main__":
    main()

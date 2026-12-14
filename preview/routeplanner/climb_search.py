"""爬升感知的闭环搜索原型（不追求最优，先验证完整历史能否出 20km/900m）。

普通 Dijkstra 只按长度选路，家附近 20km 环全是平路；把上坡边的代价调低
（length - λ·ascent），Dijkstra 会主动绕到有爬升的路段。λ 太大会让下坡也
被当成便宜边，所以这里只对“当前行进方向是上坡”的边打折，且保证代价为正。
"""
from __future__ import annotations

import heapq
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from graph import Graph, haversine, load_graph
from planner import Path as RPath, _path_from_prev, dijkstra


def dijkstra_climb(g: Graph, s, banned=frozenset(), lam=0.25, target=None):
    dist = {s: 0.0}
    prev = {}
    pq = [(0.0, s)]
    while pq:
        d, u = heapq.heappop(pq)
        if d > dist.get(u, float("inf")):
            continue
        if target is not None and u == target:
            break
        for v, e in g.adj(u):
            key = tuple(sorted((u, v)))
            if key in banned:
                continue
            asc = e.ascent_m if u == e.a else e.descent_m
            w = max(1.0, e.length_m - lam * asc)
            nd = d + w
            if nd < dist.get(v, float("inf")):
                dist[v] = nd
                prev[v] = (u, e, key)
                heapq.heappush(pq, (nd, v))
    return dist, prev


def shortest_climb(g, s, t, banned=frozenset(), lam=0.25):
    _, prev = dijkstra_climb(g, s, banned, lam, target=t)
    return _path_from_prev(g, s, t, prev)


def build_climb_loop(g, s, target_m, lam=0.25, tol=0.15, max_b=120):
    dm, _ = dijkstra(g, s)
    half = target_m / 2.0
    cands = sorted((abs(d - half), n) for n, d in dm.items()
                   if n != s and 0.25 * half <= d <= 2.8 * half)
    out = []
    for _, b in cands[:max_b]:
        p1 = shortest_climb(g, s, b, lam=lam)
        if not p1 or len(p1.edges) < 3:
            continue
        p2 = shortest_climb(g, s, b, banned=set(p1.edges), lam=lam)
        if not p2:
            continue
        loop = p1.concat(p2.reverse())
        loop.ascent_m = p1.ascent_m + p2.descent_m
        if abs(loop.length_m - target_m) <= target_m * tol:
            out.append(loop)
    out.sort(key=lambda p: p.length_m)
    return out


def main():
    g = load_graph(Path("route_graph_full.json"))
    h = min(g.nodes, key=lambda n: haversine(
        g.home[0], g.home[1], g.nodes[n][0], g.nodes[n][1]))
    print(g.stats(), "home", g.nodes[h])
    for lam in (0.0, 0.1, 0.2, 0.3, 0.4):
        loops = build_climb_loop(g, h, 20000.0, lam=lam, tol=0.18, max_b=160)
        best = sorted(loops, key=lambda p: -p.ascent_m)[:5]
        print("lam", lam, "n", len(loops),
              "best", [(round(p.ascent_m), round(p.length_m / 1000, 2))
                       for p in best])


if __name__ == "__main__":
    main()

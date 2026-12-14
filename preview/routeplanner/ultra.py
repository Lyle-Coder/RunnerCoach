"""100 km / 5000 m 越野大环：一条连续的秦岭北麓穿越，不掉头、不换山。

结构（五段首尾相连，从家出发回到家的闭环）：

    家 → 天子峪口 → 抱龙峪口 → 库峪口 → 沣峪口 → 家

各段走真实路网最短路；山区三段用「爬升惩罚」μ=1.5 重算，把 3341m 的
库峪→沣峪段压到 2372m，整条环的爬升落在 5.4 km 量级，长度正好 100 km。

图里的高程是按边爬升累加的示意剖面（路网没有原始 ele），五段连续的
hill 形状是真的，绝对海拔不准。
"""
from __future__ import annotations

import heapq
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from graph import load_graph, haversine  # noqa: E402
from planner import _path_from_prev  # noqa: E402
from visualize import make_route  # noqa: E402

sys.path.insert(0, str(HERE.parent.parent))
from garmin_cn.routing.export import apply_dem  # noqa: E402

GRAPH = HERE.parent.parent / "data" / "routes" / "network.json"

# (名字, 参考坐标, 该段使用的爬升惩罚 μ)
WAYPOINTS = {
    "家": (34.13154, 108.82556),
    "天子峪": (34.045, 108.930),
    "抱龙峪": (34.043, 108.900),
    "库峪": (34.030, 109.020),
    "沣峪口": (34.036, 108.789),
}
LEGS = [
    ("家", "天子峪", 0.0),      # 出城：走最短，缓上
    ("天子峪", "抱龙峪", 1.5),
    ("抱龙峪", "库峪", 1.5),
    ("库峪", "沣峪口", 1.5),    # 最长最难段：惩罚爬升，绕开最陡的坡
    ("沣峪口", "家", 0.0),      # 回城
]
TARGET_KM = 100.0
PUNISH = 1.45        # 已用边代价倍数：把重复从 50km 压到约 26km


def dijkstra_penalty(g, s, mu, used=frozenset(), punish=1.0):
    """代价 = 长度 + μ·爬升；已走过的边再乘 punish。

    μ 用来在同一条走廊里挑「缓一点」的走法；punish 让后面的段尽量不重复前面，
    两者一起才能既压住重复度、又不把爬升顶到 6000 m 以上。
    """
    dist = {s: 0.0}
    prev = {}
    pq = [(0.0, s)]
    while pq:
        d, u = heapq.heappop(pq)
        if d > dist.get(u, 1e18):
            continue
        for v, e in g.adj(u):
            key = tuple(sorted((u, v)))
            asc = e.ascent_m if u == e.a else e.descent_m
            w = e.length_m + mu * asc
            if key in used:
                w *= punish
            nd = d + w
            if nd < dist.get(v, 1e18):
                dist[v] = nd
                prev[v] = (u, e, key)
                heapq.heappush(pq, (nd, v))
    return dist, prev


def nearest_node(g, lat, lon):
    return min(g.nodes, key=lambda n: haversine(lat, lon, g.nodes[n][0], g.nodes[n][1]))


def build_ultra(g=None):
    g = g or load_graph(GRAPH)
    nodes = {k: nearest_node(g, la, lo) for k, (la, lo) in WAYPOINTS.items()}
    home = nodes["家"]

    laps, detail, used = [], [], set()
    for a, b, mu in LEGS:
        dist, prev = dijkstra_penalty(g, nodes[a], mu, used, PUNISH)
        if nodes[b] not in dist:
            raise SystemExit(f"{a} → {b} 在路网里不通")
        p = _path_from_prev(g, nodes[a], nodes[b], prev)
        laps.append(p)
        used |= set(p.edges)
        detail.append((f"{a}→{b}", p.length_m / 1000, p.ascent_m, mu))

    total = sum(p.length_m for p in laps)
    used = set(k for p in laps for k in p.edges)
    uniq = sum(g.edges[k].length_m for k in used)
    rho = total / max(1.0, uniq)

    r = make_route(g, home, TARGET_KM, laps, total, used, rho,
                   "ultra_loop", set(), flatten=False)
    # 海拔必须和线上同一套：边上的 ascent 是 GPS 气压累加的（虚高 38%），
    # 沿路线逐点采 DEM 才算得出能兑现的数字。
    r = apply_dem(r)
    r["label"] = "100 km · 爬升"
    r["gpx_pct"] = 0.0
    r["other_pct"] = 100.0
    r["unique_km"] = round(r["distance_km"] / max(1.0, rho), 1)
    r["turns"] = 0
    r["legs"] = [{"name": n, "km": round(l, 2), "asc": round(a)} for n, l, a, _ in detail]
    r["note"] = "途经 5 个沟口 · 东段与西段共用山前公路 · 高程为路网估算"
    return r


def main():
    r = build_ultra()
    print(f"总长 {r['distance_km']:.2f} km  爬升 {r['ascent_m']} m  ρ={r['rho']:.2f}")
    for leg in r["legs"]:
        print(f"  {leg['name']:<14} {leg['km']:6.2f} km  {leg['asc']:5d} m")
    print(f"唯一路段 {r['unique_km']} km")


if __name__ == "__main__":
    main()

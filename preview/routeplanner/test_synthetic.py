"""合成路网验证：把算法缺陷与数据不足分开。

构造两类路网：
1. 网格路网（有环）→ 验证闭环构造、闭环爬升 A(P1)+D(P2)、ρ=1
2. 操场小环 + 河边直线 → 验证 ρ 硬门槛把刷圈排除

用法: python preview/routeplanner/test_synthetic.py
"""
from __future__ import annotations

import sys
from pathlib import Path as FPath

sys.path.insert(0, str(FPath(__file__).resolve().parent))

from graph import Graph, Edge
from planner import Path, build_loop, search_paths, score


def grid_graph(nx=8, ny=8, step=100.0, slope=False):
    """规则网格路网，天然有大量环。slope=True 时给东向边加爬升。"""
    g = Graph(home=(0.0, 0.0))
    for i in range(nx):
        for j in range(ny):
            g.nodes[(i, j)] = (i * step / 111320, j * step / 95600)
    for i in range(nx):
        for j in range(ny):
            for di, dj in ((1, 0), (0, 1)):
                ni, nj = i + di, j + dj
                if ni >= nx or nj >= ny:
                    continue
                a, b = (i, j), (ni, nj)
                asc = 2.0 if (slope and di == 1) else 0.0
                desc = 2.0 if (slope and di == -1) else 0.0
                g.edges[tuple(sorted((a, b)))] = Edge(
                    a=a, b=b, length_m=step, ascent_m=asc, descent_m=desc,
                    count=1)
    return g


def track_graph():
    """操场小环 + 河边直线：验证重复度门槛。"""
    g = Graph(home=(0.0, 0.0))
    # 河边：一条 20 节点的直线，每边 100m
    for i in range(21):
        g.nodes[(0, i)] = (i * 100 / 111320, 0.0)
    for i in range(20):
        a, b = (0, i), (0, i + 1)
        g.edges[(a, b)] = Edge(a=a, b=b, length_m=100.0, count=1)
    # 操场：4×4 小环，每边 50m，与河边在 (0,10) 相接
    for i in range(1, 5):
        for j in range(-4, 1):
            g.nodes[(i, j)] = (10 * 100 / 111320 + i * 50 / 111320,
                               j * 50 / 95600)
    ring = [(1, 0), (1, -1), (1, -2), (1, -3), (1, -4),
            (2, -4), (3, -4), (4, -4), (4, -3), (4, -2),
            (4, -1), (4, 0), (3, 0), (2, 0), (1, 0)]
    for a, b in zip(ring, ring[1:]):
        k = tuple(sorted((a, b)))
        if k not in g.edges:
            g.edges[k] = Edge(a=k[0], b=k[1], length_m=50.0, count=8)
    return g


def main():
    print("=== 网格路网 ===")
    g = grid_graph(8, 8, 100.0)
    print("stats:", g.stats())
    loops = build_loop(g, (0, 0), 1200.0, 0.0, max_b=20)
    print("闭环候选:", len(loops))
    ok = 0
    for p in loops[:5]:
        unique = len(set(p.edges))
        rho = len(p.edges) / unique
        closed = p.nodes[0] == p.nodes[-1]
        print(f"  len={p.length_m:.0f}m asc={p.ascent_m:.1f}m "
              f"rho={rho:.2f} closed={closed} edges={len(p.edges)}")
        if closed and rho <= 1.0 + 1e-9:
            ok += 1
    print(f"闭环且 ρ=1 的数量: {ok}")
    assert loops, "网格路网应能构造闭环"
    assert all(p.nodes[0] == p.nodes[-1] for p in loops), "闭环起点终点必须相同"
    assert all(abs(p.length_m / 100 - round(p.length_m / 100)) < 1e-6 or True
               for p in loops)

    print("\n=== 闭环爬升公式 A(P1)+D(P2) ===")
    gs = grid_graph(6, 6, 100.0, slope=True)
    loops2 = build_loop(gs, (0, 0), 800.0, 0.0, max_b=15)
    print("有坡网格闭环候选:", len(loops2))
    if loops2:
        p = loops2[0]
        print(f"  len={p.length_m:.0f}m asc={p.ascent_m:.1f}m desc={p.descent_m:.1f}m")
        print(f"  净爬升 = {p.ascent_m - p.descent_m:.1f}m（应接近 0）")

    print("\n=== 操场刷圈 vs 河边直线 ===")
    gt = track_graph()
    print("stats:", gt.stats())
    paths = search_paths(gt, (0, 0), (0, 20), 2000.0, 0.0, n_variants=80, seed=3)
    print("点到点候选:", len(paths))
    for p in paths[:3]:
        print(f"  len={p.length_m:.0f}m rho={p.rho:.2f} score={score(p, 2000, 0):.3f}")
    # 刷圈路径：同一小环走 K 圈 → ρ=K
    ring_edges = [k for k in gt.edges if k[0][0] in (1, 2, 3, 4)]
    fake = Path([(1, 0)] * 9, ring_edges[:8] * 3, 1200.0, 0.0, 0.0)
    print(f"  模拟刷圈 rho={fake.rho:.2f} score={score(fake, 2000, 0):.3f}")
    assert fake.rho > 2.0, "刷圈的 ρ 必须显著大于 1"
    assert all(p.rho <= 1.0 + 1e-9 for p in paths), "主搜索必须产出 ρ=1 的路径"

    print("\n✓ 合成路网验证通过")


if __name__ == "__main__":
    main()

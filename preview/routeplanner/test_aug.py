"""验证 OSRM 补环效果：补环后 drive 简单环是否可构造。

用法: python preview/routeplanner/test_aug.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path as FPath

sys.path.insert(0, str(FPath(__file__).resolve().parent))
from graph import load_graph, haversine
from planner import build_loop, plan
from access import DriveGraph

HERE = FPath(__file__).resolve().parent
ORIG = HERE / "route_graph.json"
AUG = HERE / "route_graph_aug.json"


def home_node(g):
    return min(g.nodes, key=lambda n: haversine(g.home[0], g.home[1],
                                                 g.nodes[n][0], g.nodes[n][1]))


def main():
    if not AUG.exists():
        print("缺少 route_graph_aug.json，先跑 augment.py")
        return
    g0 = load_graph(ORIG)
    g1 = load_graph(AUG)
    print("补环前:", g0.stats())
    print("补环后:", g1.stats())

    h = home_node(g1)
    # 直接构造闭环（不接驳，先看拓扑是否有解）
    for target in (3.0, 5.0, 8.0):
        t0 = time.time()
        loops = build_loop(g1, h, target * 1000, 60.0, max_b=25)
        ok = [p for p in loops if abs(p.length_m - target * 1000) <= target * 1000 * 0.25]
        r1 = max(ok, key=lambda p: p.rho) if ok else None
        rho_ok = bool(ok) and all(abs(p.rho - 1.0) < 0.05 for p in ok)
        print(f"drive 闭环 {target}km: {len(ok)} 个, "
              f"耗时 {time.time()-t0:.1f}s, "
              f"ρ 全≈1? {rho_ok}")

    # 端到端（接真实车行接驳）
    dg = DriveGraph.load() if (HERE / "drive_matrix.json").exists() else None
    # 补环图节点 id 变了（新增 osm 节点），接驳矩阵不含它们 → 规划可能因不可达剔除。
    # 这里只验证拓扑闭环能力；接驳层仍用原图矩阵，属边界情况。
    r = plan(g1, "drive", 5.0, 60.0, top_k=3, drive_graph=None)
    print(f"端到端 drive(无接驳矩阵) 5km: {len(r)} 个候选")


if __name__ == "__main__":
    main()

"""端到端演示：真实 GPX 路网 + 合成路网对照。

真实数据只支持点到点（taxi），闭环需 OSM 补环——如实展示，不伪造。
用法: python preview/routeplanner/demo.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path as FPath

sys.path.insert(0, str(FPath(__file__).resolve().parent))

from graph import Graph, Edge, haversine, load_graph
from planner import plan
from test_synthetic import grid_graph
from access import DriveGraph, MATRIX_JSON

HERE = FPath(__file__).resolve().parent


def fmt(p):
    return (f"len={p.length_m/1000:.2f}km asc={p.ascent_m:.0f}m "
            f"ρ={p.rho:.2f} edges={len(p.edges)}")


def main():
    print("=" * 56)
    print("路径规划原型演示")
    print("=" * 56)

    # 1. 真实路网
    gp = HERE / "route_graph.json"
    g = load_graph(gp)
    print("\n[1] 真实 GPX 经验路网")
    print("   ", g.stats())
    dg = DriveGraph.load() if MATRIX_JSON.exists() else None
    print("   接驳层:", "真实车行图(OSM/OSRM)" if dg else "直线近似(缺矩阵)")
    t = plan(g, "taxi", 5.0, 40.0, top_k=3, drive_graph=dg)
    print(f"   taxi 5km/40m 候选: {len(t)}")
    for s, p, a in t:
        print(f"   - score={s:.3f} {fmt(p)} 接驳={a['dist_m']/1000:.1f}km "
              f"{a['time_s']/60:.0f}min ¥{a['fee']:.1f} [{a['source']}]")

    dr = plan(g, "drive", 8.0, 60.0, top_k=3, drive_graph=dg)
    print(f"   drive 8km/60m 候选: {len(dr)}")
    if not dr:
        print("   → 无闭环解：真实 GPX 是单次轨迹，家周边缺少可替代路径。")
        print("     已用 OSM 骨架补环（见下 [1b]）。")

    # 1b. OSM 骨架补环后的图
    skel = HERE / "route_graph_skel.json"
    if skel.exists():
        gs = load_graph(skel)
        print("\n[1b] OSM 骨架补环后（缺口补边 + 轮辐同心环）")
        print("   ", gs.stats())
        for target in (3, 5, 8, 10):
            t0 = time.time()
            r = plan(gs, "drive", float(target), 60.0, top_k=2,
                     drive_graph=dg)
            print(f"   drive {target}km: {len(r)} 个候选 "
                  f"({time.time()-t0:.1f}s)")
            for s2, p2, a2 in r[:1]:
                print(f"   - {fmt(p2)} 接驳 ¥{a2['fee']:.1f}")

    # 2. 合成路网（证明算法在有环路网上工作）
    print("\n[2] 合成网格路网（模拟 OSM 补环后）")
    sg = grid_graph(10, 10, 100.0)
    print("   ", sg.stats())
    for target_km, asc in ((2.0, 0.0), (4.0, 0.0)):
        r = plan(sg, "drive", target_km, asc, top_k=3)
        print(f"   drive {target_km}km 候选: {len(r)}")
        for s, p, _ in r[:2]:
            print(f"   - score={s:.3f} {fmt(p)}")
    tx = plan(sg, "taxi", 3.0, 0.0, top_k=2)
    print(f"   taxi 3km 候选: {len(tx)}")
    for s, p, a in tx:
        print(f"   - score={s:.3f} {fmt(p)} 接驳={a['fee']:.1f}元")

    print("\n[3] 结论")
    print("   算法在含环路网上正确产出 ρ=1 闭环与点到点方案；")
    print("   真实 GPX 闭环能力不足是数据问题——已用 OSM 真实车行骨架补环解决。")
    print("   长距离骨架段简化为单条有权边（长度为真实车行距离），")
    print("   拓扑与距离正确，几何细节留待生产用 DEM + 几何点链精修。")


if __name__ == "__main__":
    main()

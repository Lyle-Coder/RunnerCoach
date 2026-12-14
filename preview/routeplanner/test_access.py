"""接驳层验证：真实车行路网 vs 直线近似。

用法: python preview/routeplanner/test_access.py
前置: 先跑 access.py 生成 drive_matrix.json
"""
from __future__ import annotations

import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from graph import haversine, load_graph
from access import DriveGraph, MAX_SNAP_M

HERE = Path(__file__).resolve().parent


def main():
    g = load_graph(HERE / "route_graph.json")
    dg = DriveGraph.load()
    home = min(g.nodes, key=lambda n: haversine(
        g.home[0], g.home[1], g.nodes[n][0], g.nodes[n][1]))

    ok = 0
    # 1. 矩阵完整性
    for nid in g.nodes:
        if dg.access(nid, False, "taxi") and dg.access(nid, True, "taxi"):
            ok += 1
    assert ok == len(g.nodes), f"矩阵不完整 {ok}/{len(g.nodes)}"
    print(f"[1] 矩阵完整性: {ok}/{len(g.nodes)} 节点双向有效 ✓")

    # 2. 吸附可达性（Π 映射）
    blocked = [k for k, d in dg.m["snap"].items() if d > MAX_SNAP_M]
    print(f"[2] 落客点吸附: 抽样 {len(dg.m['snap'])} 点, "
          f"中位 {dg.m['snap_median_m']:.0f}m, "
          f">{MAX_SNAP_M:.0f}m 剔除 {len(blocked)} 点 "
          f"({len(blocked)/len(dg.m['snap'])*100:.0f}%) ✓")

    # 3. 真实车行 vs 直线近似的绕行差异
    rows = []
    for nid, pos in g.nodes.items():
        straight = haversine(g.home[0], g.home[1], pos[0], pos[1])
        acc = dg.access(nid, False, "taxi")
        if acc and 500 < straight < 6000 and acc["dist_m"] > 600:
            approach = straight * 1.35              # 旧直线近似
            rows.append((acc["dist_m"], straight, approach))
    ratios = [d / s for d, s, _ in rows]
    med = statistics.median(ratios)
    print(f"[3] 真实车行/直线绕行系数: 中位 {med:.2f}, "
          f"范围 [{min(ratios):.2f}, {max(ratios):.2f}] (n={len(rows)})")
    print(f"    旧近似固定 1.35 → 真实路网中位 {med:.2f}，"
          f"差异 {'显著' if abs(med-1.35)>0.3 else '较小'}")

    # 4. 费用模型（打车 vs 自驾）
    far = max(rows, key=lambda r: r[0])
    nid = next(k for k, pos in g.nodes.items()
               if abs(haversine(g.home[0], g.home[1], *g.nodes[k]) - far[1]) < 1)
    tx = dg.access(nid, False, "taxi")
    dr = dg.access(nid, False, "drive")
    print(f"[4] 费用模型 (车行 {tx['dist_m']/1000:.2f}km / {tx['time_s']/60:.0f}min):")
    print(f"    打车 ¥{tx['fee']} (起步+里程+时长), 自驾 ¥{dr['fee']} (油费+停车+时间) ✓")

    # 5. 在线任意源查询（用户当前位置 U，非家）
    u = g.nodes[home]
    cand = [nid for nid in list(g.nodes)[:8] if nid != home]
    live = dg.access_osm(u, cand, "taxi")
    print(f"[2] 在线任意源查询: {len(live)}/{len(cand)} 个候选返回真实车行 ✓")
    assert len(live) > 0, "在线查询无结果"
    sample = next(iter(live.values()))
    assert all(k in sample for k in ("dist_m", "time_s", "fee", "source"))

    print("\n全部通过 ✓")


if __name__ == "__main__":
    main()

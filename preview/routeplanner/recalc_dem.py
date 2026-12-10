"""用 DEM 重算全图每条边的爬升/下降。

跑之前先看这个数字对不对：现在全图 1749 km 累出 16.4 万米爬升
（106 m/km），而 DEM 对两条实跑山路给出的分别是 68 和 63 m/km。
也就是说边上的爬升虚高了三到五成，规划出来的「5000 m」根本兑现不了。

用法：
    python recalc_dem.py            # 重算并写回池子（自动备份）
    python recalc_dem.py --dry      # 只统计，不落盘
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from dem import DEM, ascent_of  # noqa: E402
from pool import Pool  # noqa: E402

POOL_DIR = HERE.parent.parent / "data" / "routes"


def node_heights(g, dem: DEM) -> dict:
    out, miss = {}, 0
    for n, (lat, lon) in g.nodes.items():
        h = dem.height(lat, lon)
        if h is None:
            miss += 1
            continue
        out[n] = h
    print(f"  节点高程 {len(out)}/{len(g.nodes)}（缺 {miss}）")
    return out


def edge_profile(g, e, dem: DEM, ele: dict, step_m: float = 60.0):
    """沿边等距取样，端点直接用节点高程（已经算过，避免重复落格）。

    `step_m` 取 60 而不是 30：50 m 的边只落两个点，采样步长再细也只是在
    同一两个 DEM 像素之间插值，反而把像素噪声放大成分段的假爬升。
    """
    pa, pb = g.nodes[e.a], g.nodes[e.b]
    n = max(2, int(e.length_m / step_m) + 1)
    prof = []
    for i in range(n):
        if i == 0:
            h = ele.get(e.a)
        elif i == n - 1:
            h = ele.get(e.b)
        else:
            t = i / (n - 1)
            h = dem.height(pa[0] + (pb[0] - pa[0]) * t,
                           pa[1] + (pb[1] - pa[1]) * t)
        prof.append(h)
    return prof if all(v is not None for v in prof) else None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true", help="只统计不落盘")
    ap.add_argument("--smooth", type=int, default=1, help="平滑窗口半径，1=不平滑")
    ap.add_argument("--min-gain", type=float, default=1.0)
    args = ap.parse_args(argv)

    t0 = time.time()
    p = Pool(POOL_DIR)
    g = p.load()
    print(f"池子 {len(g.nodes)} 节点 / {len(g.edges)} 边")

    dem = DEM()
    ele = node_heights(g, dem)

    old_total = sum(e.ascent_m for e in g.edges.values())
    old_km = sum(e.length_m for e in g.edges.values()) / 1000
    new_total = 0.0
    done = failed = 0
    for key, e in g.edges.items():
        prof = edge_profile(g, e, dem, ele)
        if not prof:
            failed += 1
            continue
        up, down = ascent_of(prof, smooth=args.smooth, min_gain=args.min_gain)
        e.ascent_m, e.descent_m = up, down
        new_total += up
        done += 1

    new_km = sum(e.length_m for e in g.edges.values()) / 1000
    print(f"  完成 {done}/{len(g.edges)}，失败 {failed}")
    print(f"  旧：{old_total/1000:.1f} km 爬升  {old_total/old_km:.0f} m/km")
    print(f"  新：{new_total/1000:.1f} km 爬升  {new_total/new_km:.0f} m/km")
    print(f"  耗时 {time.time()-t0:.0f}s，下载瓦片 {dem.downloaded} 张")

    if args.dry:
        print("（--dry，不落盘）")
        return 0
    bak = p.net.with_suffix(".json.bak-dem")
    shutil.copy2(p.net, bak)
    p.save(note=f"DEM 重算爬升（{old_total/old_km:.0f} → {new_total/new_km:.0f} m/km）")
    print(f"→ 已写回 {p.net}（备份 {bak.name}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

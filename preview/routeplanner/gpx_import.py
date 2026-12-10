"""把外部 GPX 路网并进经验图（两步路/佳明/GPSBabel 导出都吃）。

只做「原始折线 → 50m 网格边」的几何合并，不判断版权；文件由用户自己提供。
合并后保存为 route_graph_plus.json，原 route_graph_full.json 不动。

用法:
    python preview/routeplanner/gpx_import.py <a.gpx> [b.gpx ...]
"""
from __future__ import annotations

import math
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from graph import Edge, Graph, grid_key, haversine, load_graph, save_graph  # noqa: E402

BASE = HERE / "route_graph_full.json"
OUT = HERE / "route_graph_plus.json"
MAX_JUMP_M = 180.0       # 超过这个距离视为 GPS 断点/换片，不连边
MIN_GRADE = 0.012


def _loc(tag: str) -> str:
    return tag.split("}")[-1]


def _features(path: Path):
    """逐条产出 (name, [(lat,lon,ele)])，不把整份 GPX 读进内存。"""
    name, pts = "", []
    for ev, el in ET.iterparse(path, events=("start", "end")):
        tag = _loc(el.tag)
        if ev == "start" and tag in ("trk", "rte"):
            name, pts = "", []
        elif ev == "end" and tag == "name" and not name:
            name = (el.text or "").strip()
        elif ev == "end" and tag in ("trkpt", "rtept"):
            ele = el.findtext("{*}ele")
            try:
                pts.append((float(el.get("lat")), float(el.get("lon")),
                            float(ele) if ele is not None else None))
            except (TypeError, ValueError):
                pass
        elif ev == "end" and tag in ("trk", "rte"):
            if len(pts) >= 2:
                yield name, pts
            pts = []
            el.clear()


def _chains(pts):
    """按大跳点切链。"""
    cur = []
    for p in pts:
        if cur and haversine(cur[-1][0], cur[-1][1], p[0], p[1]) > MAX_JUMP_M:
            if len(cur) >= 2:
                yield cur
            cur = []
        cur.append(p)
    if len(cur) >= 2:
        yield cur


def _add_chain(g: Graph, pts, stats):
    """把一条折线按 50m 网格落成边。"""
    if len(pts) < 2:
        return
    chain = [grid_key(pts[0][0], pts[0][1], 50)]
    g.nodes.setdefault(chain[0], (round(pts[0][0], 6), round(pts[0][1], 6)))
    seg_start = 0
    for i in range(1, len(pts)):
        k = grid_key(pts[i][0], pts[i][1], 50)
        if k == chain[-1]:
            continue
        g.nodes.setdefault(k, (round(pts[i][0], 6), round(pts[i][1], 6)))
        a, b = chain[-1], k
        key = tuple(sorted((a, b)))
        pa, pb = g.nodes[a], g.nodes[b]
        length = haversine(pa[0], pa[1], pb[0], pb[1])
        if length > MAX_JUMP_M:
            chain.append(k)
            seg_start = i
            continue
        asc = desc = 0.0
        for j in range(seg_start + 1, i + 1):
            h0, h1 = pts[j - 1][2], pts[j][2]
            if h0 is None or h1 is None:
                continue
            dl = haversine(pts[j - 1][0], pts[j - 1][1], pts[j][0], pts[j][1])
            if dl < 0.5:
                continue
            dh = h1 - h0
            if abs(dh) / dl >= MIN_GRADE:
                if dh > 0:
                    asc += dh
                else:
                    desc += -dh
        e = g.edges.get(key)
        if e is None:
            g.edges[key] = Edge(a=key[0], b=key[1], length_m=length,
                                ascent_m=asc, descent_m=desc, count=1)
            stats["new_edges"] += 1
        else:
            # 已有经验边优先，外部只补缺口；不改写原边的爬升
            stats["dup_edges"] += 1
        chain.append(k)
        seg_start = i


def main(paths):
    base = load_graph(BASE)
    print("基础图:", base.stats())
    nodes0, edges0 = len(base.nodes), len(base.edges)
    g = Graph(home=base.home)
    g.nodes = dict(base.nodes)
    g.edges = dict(base.edges)
    stats = defaultdict(int)
    for raw in paths:
        p = Path(raw)
        nf = npt = 0
        for name, pts in _features(p):
            nf += 1
            npt += len(pts)
            for ch in _chains(pts):
                _add_chain(g, ch, stats)
        print(f"{p.name}: features={nf} points={npt} "
              f"new_edges={stats['new_edges']} dup={stats['dup_edges']}")
    print("合并后:", g.stats(),
          "new nodes", len(g.nodes) - nodes0,
          "new edges", len(g.edges) - edges0)
    save_graph(g, OUT)
    print("→", OUT)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        raise SystemExit(2)
    main(sys.argv[1:])

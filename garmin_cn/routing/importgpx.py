# -*- coding: utf-8 -*-
"""把外部 GPX 并进共享路网（两步路 / 佳明 / 悦跑圈导出的都吃）。

为什么要「补路网」而不是换路网
------------------------------
规划只能在**有边**的地方走。用户家附近没跑过的地方就是空白，于是
「100 km 想往山里跑」只能原路折返。导一条别人跑过的轨迹进来，那块就通了。

合并规则（和 `preview/routeplanner/gpx_import.py` 同一套几何）
- 轨迹点按 50 m 网格吸附，相邻格点之间落一条边（和实跑轨迹同粒度）；
- 相邻点直线距离 > 180 m 视为 GPS 断点（换片/暂停），不连边；
- **已有边一律不覆盖**：实跑轨迹（`src=gpx`、带 owners）比外部导入可信，
  外部只补缺口；导入边的 `src="ext"`、`owners=[]`，检索时原价（不打折）；
- 爬升按 0.012 的斜率门槛累加，和实跑轨迹同口径。

版权：文件由用户自己提供，这里只做几何合并，不做来源判断。
"""
from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from collections import defaultdict

from .graph import Edge, Graph, grid_key, haversine

MAX_JUMP_M = 180.0
MIN_GRADE = 0.012


def _loc(tag: str) -> str:
    return tag.split("}")[-1]


def _features(data: bytes):
    """逐条产出 (name, [(lat, lon, ele)])，流式解析，不把整份 GPX 读进内存。"""
    import io

    name, pts = "", []
    for ev, el in ET.iterparse(io.BytesIO(data), events=("start", "end")):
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
    cur = []
    for p in pts:
        if cur and haversine(cur[-1][0], cur[-1][1], p[0], p[1]) > MAX_JUMP_M:
            if len(cur) >= 2:
                yield cur
            cur = []
        cur.append(p)
    if len(cur) >= 2:
        yield cur


def _add_chain(g: Graph, pts, stats) -> None:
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
        if key not in g.edges:
            g.edges[key] = Edge(a=key[0], b=key[1], length_m=length,
                                ascent_m=asc, descent_m=desc, count=1,
                                src="ext", owners=[])
            stats["new_edges"] += 1
            stats["new_km"] += length / 1000.0
        else:
            # 老路一律不动：实跑轨迹的 mileage / 爬升比导入的可信
            stats["dup_edges"] += 1
        chain.append(k)
        seg_start = i


def merge_bytes(g: Graph, data: bytes) -> dict:
    """把一份 GPX 并进 `g`（原地改），返回统计。**不落盘**，落盘由调用方做。"""
    stats = defaultdict(float)
    stats.update({"tracks": 0, "points": 0, "new_edges": 0,
                  "dup_edges": 0, "new_km": 0.0, "nodes0": len(g.nodes),
                  "edges0": len(g.edges)})
    for _, pts in _features(data):
        stats["tracks"] += 1
        stats["points"] += len(pts)
        for ch in _chains(pts):
            _add_chain(g, ch, stats)
    stats["new_nodes"] = len(g.nodes) - int(stats["nodes0"])
    stats["new_edges"] = int(stats["new_edges"])
    stats["dup_edges"] = int(stats["dup_edges"])
    stats["new_km"] = round(float(stats["new_km"]), 1)
    stats["nodes0"] = int(stats["nodes0"])
    stats["edges0"] = int(stats["edges0"])
    if stats["new_edges"]:
        # 拓扑变了：邻接表 / 圈秩缓存必须失效，否则规划还在用旧图
        g._adj = None
        g._mu = None
        for attr in ("_trees", "_fam", "_hill"):
            if hasattr(g, attr):
                setattr(g, attr, None)
    return dict(stats)


def looks_like_gpx(data: bytes) -> bool:
    head = data[:4096].lstrip()
    return head.startswith(b"<?xml") and (b"<gpx" in data[:8192]
                                          or b"<gpx" in head)

"""Phase 0 数据体检：从 garmin.db 提取轨迹，输出结构化摘要。

只输出数字和统计，不把大字段/整条轨迹打进上下文。
用法: python preview/routeplanner/survey.py
"""
from __future__ import annotations

import json
import math
import sqlite3
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DB = ROOT / "data" / "garmin.db"
OUT = Path(__file__).resolve().parent / "survey.json"

R_EARTH = 6371000.0


def haversine(a_lat, a_lon, b_lat, b_lon):
    p1, p2 = math.radians(a_lat), math.radians(b_lat)
    dp, dl = math.radians(b_lat - a_lat), math.radians(b_lon - a_lon)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R_EARTH * math.asin(math.sqrt(h))


def load_tracks():
    """返回 [(activity_id, date, type, points=[(lat,lon,dist_m)], ele=[(dist,ele)])]。"""
    c = sqlite3.connect(str(DB))
    rows = c.execute(
        "select a.activity_id, a.date, a.type, d.payload "
        "from activities a join activity_detail d on a.activity_id=d.activity_id "
        "where d.payload like '%\"route\":%'"
    ).fetchall()
    c.close()
    out = []
    for aid, date, typ, payload in rows:
        try:
            d = json.loads(payload)
            r = d.get("route") or {}
            lat, lon, dist = r.get("lat") or [], r.get("lon") or [], r.get("d") or []
            if len(lat) < 20 or len(lat) != len(lon):
                continue
            if len(dist) != len(lat):
                dist = [0.0] * len(lat)
            pts = list(zip(lat, lon, dist))
            ele = []
            for p in (d.get("series") or {}).get("points") or []:
                if p.get("ele") is not None and p.get("dist") is not None:
                    ele.append((float(p["dist"]), float(p["ele"])))
            out.append((str(aid), date, typ, pts, ele))
        except Exception:
            continue
    return out


def grid_key(lat, lon, meters=300):
    """300m 网格，用于找家/常用起点。"""
    return (round(lat * 111320 / meters), round(lon * 95600 / meters))


def main():
    tracks = load_tracks()
    rep = {"track_count": len(tracks)}

    # 地理范围与总里程
    all_lat, all_lon, total_m = [], [], 0.0
    starts, ends = Counter(), Counter()
    for aid, date, typ, pts, ele in tracks:
        all_lat += [p[0] for p in pts]
        all_lon += [p[1] for p in pts]
        total_m += pts[-1][2] if pts else 0
        starts[grid_key(*pts[0][:2])] += 1
        ends[grid_key(*pts[-1][:2])] += 1
    rep["bbox"] = [round(min(all_lat), 5), round(min(all_lon), 5),
                   round(max(all_lat), 5), round(max(all_lon), 5)]
    rep["total_km"] = round(total_m / 1000, 1)

    # 起终点聚类：反复出现的网格 = 家/常用起点
    rep["top_start_grids"] = [{"grid": k, "n": v} for k, v in starts.most_common(8)]
    rep["top_end_grids"] = [{"grid": k, "n": v} for k, v in ends.most_common(8)]
    # 起终点同网格 = 闭环活动
    closed = sum(1 for g in starts if ends.get(g, 0))
    rep["closed_start_end_grids"] = closed

    # 距离分布
    dists = sorted(p[-1][2] for _, _, _, p, _ in tracks if p)
    if dists:
        rep["dist_km"] = {
            "min": round(dists[0] / 1000, 2),
            "median": round(dists[len(dists) // 2] / 1000, 2),
            "max": round(dists[-1] / 1000, 2),
        }

    # 爬升噪声：用 series.points 的 ele，统计静止段(|Δele|>阈值算抖动)
    noise_ratios, gains = [], []
    for _, _, _, _, ele in tracks:
        if len(ele) < 10:
            continue
        raw = 0.0
        net = 0.0
        for (_, h0), (_, h1) in zip(ele, ele[1:]):
            dh = h1 - h0
            raw += abs(dh)
            net += dh
        if raw > 0:
            noise_ratios.append(abs(net) / raw)
        gains.append(raw / 2)  # 粗略累计爬升上界
    if noise_ratios:
        rep["ele_net_over_abs"] = round(sum(noise_ratios) / len(noise_ratios), 3)
        rep["ele_gain_m_median"] = round(sorted(gains)[len(gains) // 2], 1)
        rep["ele_tracks"] = len(gains)

    # 经验路网圈秩：把所有轨迹按 300m 网格节点化，相邻点连边
    edges = set()
    nodes = set()
    for _, _, _, pts, _ in tracks:
        chain = []
        for lat, lon, _ in pts:
            g = grid_key(lat, lon)
            if not chain or chain[-1] != g:
                chain.append(g)
        nodes.update(chain)
        for a, b in zip(chain, chain[1:]):
            edges.add(tuple(sorted((a, b))))
    # 连通分量
    adj = {n: set() for n in nodes}
    for a, b in edges:
        adj[a].add(b)
        adj[b].add(a)
    seen, comps = set(), 0
    for n in nodes:
        if n in seen:
            continue
        comps += 1
        stack = [n]
        seen.add(n)
        while stack:
            u = stack.pop()
            for v in adj[u]:
                if v not in seen:
                    seen.add(v)
                    stack.append(v)
    rep["graph_300m"] = {
        "nodes": len(nodes),
        "edges": len(edges),
        "components": comps,
        "cycle_rank_mu": len(edges) - len(nodes) + comps,
    }

    # 定位家：最高频起点网格，反算经纬度
    if starts:
        (gy, gx), n = starts.most_common(1)[0]
        home_lat = gy * 300 / 111320
        home_lon = gx * 300 / 95600
        rep["home"] = {"lat": round(home_lat, 5), "lon": round(home_lon, 5),
                       "start_count": n}

        # 只看家周边 12km 的轨迹，用细网格重算圈秩
        local = []
        for _, _, _, pts, _ in tracks:
            near = [p for p in pts
                    if haversine(p[0], p[1], home_lat, home_lon) < 12000]
            if len(near) >= 20:
                local.append(near)
        rep["local_tracks_12km"] = len(local)

        for meters in (100, 50):
            edges, nodes = set(), set()
            for pts in local:
                chain = []
                for lat, lon, _ in pts:
                    g = grid_key(lat, lon, meters)
                    if not chain or chain[-1] != g:
                        chain.append(g)
                nodes.update(chain)
                for a, b in zip(chain, chain[1:]):
                    edges.add(tuple(sorted((a, b))))
            adj = {n: set() for n in nodes}
            for a, b in edges:
                adj[a].add(b)
                adj[b].add(a)
            seen, comps = set(), 0
            for n in nodes:
                if n in seen:
                    continue
                comps += 1
                stack = [n]
                seen.add(n)
                while stack:
                    u = stack.pop()
                    for v in adj[u]:
                        if v not in seen:
                            seen.add(v)
                            stack.append(v)
            rep[f"graph_{meters}m_local"] = {
                "nodes": len(nodes), "edges": len(edges),
                "components": comps,
                "cycle_rank_mu": len(edges) - len(nodes) + comps,
            }

    OUT.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    print(f"\n→ {OUT}")


if __name__ == "__main__":
    main()

"""经验路网构建：从 garmin.db 的活动轨迹构建带权图 G_r。

节点 = 轨迹点聚类（默认 ~50m 网格），边 = 相邻节点间的实际轨迹段。
边权: (length_m, ascent_m, descent_m, count, surface)
爬升用 series.points 的 ele 按距离插值到 route 上，再做斜率阈值降噪。

用法:
    from graph import build_graph, save_graph, load_graph
    g = build_graph(home_only=True)
    save_graph(g, "route_graph.json")
"""
from __future__ import annotations

import bisect
import json
import math
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DB = ROOT / "data" / "garmin.db"
HERE = Path(__file__).resolve().parent

R_EARTH = 6371000.0
# 爬升降噪：相邻采样点高差 < 该阈值视为噪声（米）。GPS 高程误差约 ±5m，
# 但按距离归一化后，平坦路段 300m 内 5m 起伏应视为真实小坡，故用斜率阈值。
MIN_GRADE = 0.012          # 1.2% 以下不计爬升
SLOPE_SMOOTH_M = 60.0      # 插值后按 60m 窗口平滑高程


def haversine(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R_EARTH * math.asin(math.sqrt(h))


@dataclass
class Edge:
    a: tuple
    b: tuple
    length_m: float = 0.0
    ascent_m: float = 0.0
    descent_m: float = 0.0
    count: int = 0
    surface: str = "road"
    sample_pts: list = field(default_factory=list)   # [(lat,lon)] 用于绘图/地图匹配
    # 谁跑过这条边。共享路网靠它区分「我跑过的」和「别人贡献的」：
    # 检索时自己的边打折，别人的次之，外部导入的不打折。
    owners: list = field(default_factory=list)
    src: str = "gpx"          # gpx=实跑轨迹 / ext=外部导入（两步路、赛事 GPX）
    # "main" = 高速/快速路/G 国道。检索时重罚，见 planner.MAIN_FACTOR。
    road_class: str = ""


@dataclass
class Graph:
    nodes: dict = field(default_factory=dict)        # grid -> (lat, lon)
    edges: dict = field(default_factory=dict)        # (a,b) -> Edge, a<b
    home: tuple = (34.12325, 108.83159)
    # 当前检索的人。共享路网靠它给边打折：自己跑过的最便宜。
    me: str | None = field(default=None, repr=False, compare=False)
    _adj: dict | None = field(default=None, repr=False, compare=False)

    def adj(self, n):
        """邻接表缓存。

        以前每次 adj() 都扫一遍 8000+ 条边，Dijkstra 在完整历史上会退化到
        O(V·E)，20km 规划直接跑死。缓存只建一次，边集不变时一直复用。
        """
        if self._adj is None:
            idx = defaultdict(list)
            for (a, b), e in self.edges.items():
                idx[a].append((b, e))
                idx[b].append((a, e))
            self._adj = idx
        return iter(self._adj.get(n, ()))

    def cycle_rank(self):
        adj = {n: set() for n in self.nodes}
        for a, b in self.edges:
            adj[a].add(b)
            adj[b].add(a)
        seen, comps = set(), 0
        for n in self.nodes:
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
        return len(self.edges) - len(self.nodes) + comps

    def stats(self):
        return {
            "nodes": len(self.nodes),
            "edges": len(self.edges),
            "cycle_rank_mu": self.cycle_rank(),
            "total_len_km": round(sum(e.length_m for e in self.edges.values()) / 1000, 1),
            "max_edge_m": round(max((e.length_m for e in self.edges.values()), default=0), 1),
        }


def grid_key(lat, lon, meters=50):
    return (round(lat * 111320 / meters), round(lon * 95600 / meters))


def _load_tracks(home_lat, home_lon, radius_m):
    c = sqlite3.connect(str(DB))
    rows = c.execute(
        "select a.activity_id, a.type, d.payload "
        "from activities a join activity_detail d on a.activity_id=d.activity_id "
        "where d.payload like '%\"route\":%'"
    ).fetchall()
    c.close()
    out = []
    for aid, typ, payload in rows:
        try:
            d = json.loads(payload)
            r = d["route"]
            lat, lon, dist = r["lat"], r["lon"], r["d"]
            if len(lat) < 20:
                continue
            if radius_m and haversine(lat[0], lon[0], home_lat, home_lon) > radius_m:
                continue
            # 按距离插值海拔
            ele_ds, ele_h = [], []
            for p in (d.get("series") or {}).get("points") or []:
                if p.get("ele") is not None and p.get("dist") is not None:
                    ele_ds.append(float(p["dist"]))
                    ele_h.append(float(p["ele"]))
            out.append((str(aid), typ, lat, lon, dist, ele_ds, ele_h))
        except Exception:
            continue
    return out


def _interp_ele(ds, ele_ds, ele_h):
    """把 series 的海拔插值到 route 的距离序列上，再做窗口平滑。"""
    if len(ele_ds) < 2:
        return None
    raw = []
    for d in ds:
        i = bisect.bisect_left(ele_ds, d)
        if i == 0:
            raw.append(ele_h[0])
        elif i >= len(ele_ds):
            raw.append(ele_h[-1])
        else:
            d0, d1 = ele_ds[i - 1], ele_ds[i]
            t = (d - d0) / (d1 - d0) if d1 > d0 else 0
            raw.append(ele_h[i - 1] + t * (ele_h[i] - ele_h[i - 1]))
    # 按距离窗口平滑（简单移动平均）
    smoothed = []
    win = max(1, int(SLOPE_SMOOTH_M / max(1.0, (ds[-1] - ds[0]) / max(1, len(ds) - 1))))
    for i in range(len(raw)):
        lo, hi = max(0, i - win // 2), min(len(raw), i + win // 2 + 1)
        smoothed.append(sum(raw[lo:hi]) / (hi - lo))
    return smoothed


def build_graph(home_only=True, radius_m=12000, meters=50, min_dist_m=2000) -> Graph:
    """构建经验路网。

    home_only: 只保留家附近轨迹
    radius_m: 家周边半径
    meters: 节点网格边长
    min_dist_m: 过滤过短活动（如 0.09km 的误记录）
    """
    survey = json.loads((HERE / "survey.json").read_text(encoding="utf-8"))
    home = (survey["home"]["lat"], survey["home"]["lon"])
    g = Graph(home=home)
    tracks = _load_tracks(*home, radius_m if home_only else 0)
    used = 0

    for aid, typ, lat, lon, dist, ele_ds, ele_h in tracks:
        if not dist or dist[-1] < min_dist_m:
            continue
        ele = _interp_ele(dist, ele_ds, ele_h)
        used += 1

        chain = [grid_key(lat[0], lon[0], meters)]
        g.nodes.setdefault(chain[0], (round(lat[0], 6), round(lon[0], 6)))
        seg_start = 0
        for i in range(1, len(lat)):
            k = grid_key(lat[i], lon[i], meters)
            if k == chain[-1]:
                continue
            g.nodes.setdefault(k, (round(lat[i], 6), round(lon[i], 6)))
            a, b = chain[-1], k
            key = tuple(sorted((a, b)))
            # 边长度由两端节点坐标一次性确定，不能累加段内点数——
            # 同一对节点被多条轨迹经过时，累加会让边虚高到数公里。
            pa, pb = g.nodes[a], g.nodes[b]
            length = haversine(pa[0], pa[1], pb[0], pb[1])
            # 相邻 50m 网格的边超过 250m = GPS 跳点（隧道/丢星），丢弃
            if length > 250.0:
                chain.append(k)
                seg_start = i
                continue
            # 爬升/下降：按斜率阈值过滤噪声。同一边被多次观测时取均值，
            # 不能累加（否则刷一圈爬升翻倍）。
            asc = desc = 0.0
            if ele:
                for j in range(seg_start + 1, i + 1):
                    dh = ele[j] - ele[j - 1]
                    dl = haversine(lat[j - 1], lon[j - 1], lat[j], lon[j])
                    if dl < 0.5:
                        continue
                    if abs(dh) / dl >= MIN_GRADE:
                        if dh > 0:
                            asc += dh
                        else:
                            desc += -dh
            e = g.edges.get(key)
            if e is None:
                e = Edge(a=key[0], b=key[1], length_m=length,
                         sample_pts=[(round(lat[seg_start], 6), round(lon[seg_start], 6))])
                g.edges[key] = e
                e.ascent_m, e.descent_m = asc, desc
            else:
                # 多次观测取均值：新均值 = 旧 + (新值 - 旧)/count
                n = e.count
                e.ascent_m += (asc - e.ascent_m) / (n + 1)
                e.descent_m += (desc - e.descent_m) / (n + 1)
            e.count += 1
            e.sample_pts.append((round(lat[i], 6), round(lon[i], 6)))
            chain.append(k)
            seg_start = i
    g.stats_used = used
    return g


def save_graph(g: Graph, path: Path):
    data = {
        "home": list(g.home),
        "nodes": {f"{a},{b}": list(pos) for (a, b), pos in g.nodes.items()},
        "edges": [
            {"a": list(e.a), "b": list(e.b),
             "length_m": round(e.length_m, 2),
             "ascent_m": round(e.ascent_m, 2),
             "descent_m": round(e.descent_m, 2),
             "count": e.count, "surface": e.surface,
             "owners": e.owners, "src": e.src,
             "road_class": getattr(e, "road_class", "")}
            for e in g.edges.values()
        ],
        "used_tracks": getattr(g, "stats_used", 0),
    }
    Path(path).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def load_graph(path: Path) -> Graph:
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    g = Graph(home=tuple(d["home"]))
    g.nodes = {tuple(map(int, k.split(","))): tuple(v) for k, v in d["nodes"].items()}
    for e in d["edges"]:
        key = tuple(sorted((tuple(e["a"]), tuple(e["b"]))))
        g.edges[key] = Edge(a=key[0], b=key[1], length_m=e["length_m"],
                            ascent_m=e["ascent_m"], descent_m=e["descent_m"],
                            count=e["count"], surface=e.get("surface", "road"),
                            owners=list(e.get("owners") or []),
                            src=e.get("src") or "gpx",
                            road_class=e.get("road_class") or "")
    return g


if __name__ == "__main__":
    g = build_graph()
    print(json.dumps(g.stats(), ensure_ascii=False, indent=2))
    print("used tracks:", g.stats_used)
    print("total ascent sum:", round(sum(e.ascent_m for e in g.edges.values()), 1))
    print("edges with ascent:", sum(1 for e in g.edges.values() if e.ascent_m > 0.5))

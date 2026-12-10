"""共享路网的数据结构：节点、边、序列化。

节点 = 轨迹点吸附到 50 m 网格，边 = 相邻节点间的实际轨迹段。
边权 `(length_m, ascent_m, descent_m)` 由 `recalc_dem.py` 用 DEM 重算过。

构建（从活动库读轨迹）**不在这里**：那是离线脚本的事，线上只读 `network.json`。
这样服务端不需要 sqlite、也不需要知道活动表结构。
"""
from __future__ import annotations

import json
import math
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path


R_EARTH = 6371000.0
# 爬升降噪：相邻采样点高差 < 该阈值视为噪声（米）。GPS 高程误差约 ±5m，
# 但按距离归一化后，平坦路段 300m 内 5m 起伏应视为真实小坡，故用斜率阈值。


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
    _mu: int | None = field(default=None, repr=False, compare=False)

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
        """圈秩 μ = |E| - |V| + c。

        每次重算要遍历 3.8 万条边（约 0.4 s），而 `build_loop` 一次搜索会调
        6 次。图是只读的，算一次记住即可——否则一次规划白花 2 秒。
        """
        if self._mu is not None:
            return self._mu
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
        self._mu = len(self.edges) - len(self.nodes) + comps
        return self._mu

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



"""共享路网池：所有用户共用一张图，谁的轨迹进来都并进去。

为什么不是「一人一张图」
------------------------
路网的价值随覆盖面积增长，而单人一年也就铺几百公里。十个人各存一份，
每份都稀疏；合成一份，同一条街被三个人跑过就有三次证据，检索时能优先挑
「确实有人跑过」的路。所以这里只有一张 `network.json`，每条边记
`owners`（谁贡献过）和 `src`（实跑 / 外部导入）。

个人偏好不靠拆图解决，靠检索时对边打折：自己跑过的 ×0.62、别人跑过的
×0.86、外部导入的原价。图是共享的，排序仍是「我的习惯优先」。

隐私边界
--------
池里**只存边**，不存原始轨迹：节点已吸附到 50 m 网格，也没有时间戳。
对外只报「这条边有 N 人跑过」，不报是谁。真要做产品时，贡献者起点/终点
周边 500 m 的边要单独打 `private` 标记（TODO，见 `PRIVATE_R_M`）。
"""
from __future__ import annotations

import json
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from graph import Edge, Graph, grid_key, haversine, load_graph  # noqa: E402

GRID_M = 50.0              # 节点吸附网格
MAX_JUMP_M = 400.0         # 一次跳这么远说明是 GPS 漂移，断开
MIN_GRADE = 0.012          # 1.2% 以下的高程变化当噪声，不计爬升
EXPERIENCE_ID = 1_000_000  # 节点 id < 这个值 = 历史活动边，不是外部导入
PRIVATE_R_M = 500.0        # TODO: 贡献者住址周边这么多米的边不对外


@dataclass
class MergeStats:
    new_nodes: int = 0
    new_edges: int = 0
    dup_edges: int = 0
    new_owner: int = 0          # 已有边但这个人第一次跑
    skipped: int = 0

    def as_dict(self):
        return {"new_nodes": self.new_nodes, "new_edges": self.new_edges,
                "dup_edges": self.dup_edges, "new_owner": self.new_owner,
                "skipped": self.skipped}


class Pool:
    """一张共享路网 + 一张贡献者表。"""

    def __init__(self, root: Path | str):
        self.root = Path(root)
        self.net = self.root / "network.json"
        self.meta_path = self.root / "meta.json"
        self.g: Graph | None = None
        self.meta: dict = {}

    # ---------------- 生命周期 ----------------
    def exists(self) -> bool:
        return self.net.exists()

    def bootstrap(self, src: Path | str, experience: Path | str | None = None,
                  user: str = "me", home: tuple | None = None) -> dict:
        """把一张现成的图收进池子。

        经验边和外部边**不能靠节点 id 区分**：两张图都用 50 m 网格键，量级一样。
        所以必须给一份纯经验图当白名单——在它里面的算实跑，其余算外部导入。
        """
        g = load_graph(Path(src))
        exp = set(load_graph(Path(experience)).edges) if experience else set()
        owned = ext = 0
        for key, e in g.edges.items():
            if not exp or key in exp:
                e.owners = [user]
                e.src = "gpx"
                owned += 1
            else:
                e.owners = []
                e.src = "ext"
                ext += 1
        self.g = g
        if home:
            g.home = tuple(home)
        self.root.mkdir(parents=True, exist_ok=True)
        self.meta = {
            "version": 1,
            "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
            "home": list(g.home),
            "contributors": {user: {"joined": time.strftime("%Y-%m-%d"),
                                    "edges": owned}},
            "history": [{"v": 1, "at": time.strftime("%Y-%m-%d %H:%M"),
                         "note": f"bootstrap from {Path(src).name}",
                         "edges": len(g.edges)}],
        }
        self.save()
        return {"owned": owned, "ext": ext, "nodes": len(g.nodes),
                "edges": len(g.edges)}

    def load(self) -> Graph:
        d = json.loads(self.net.read_text(encoding="utf-8"))
        g = Graph(home=tuple(d["home"]))
        g.nodes = {tuple(map(int, k.split(","))): tuple(v)
                   for k, v in d["nodes"].items()}
        for e in d["edges"]:
            key = tuple(sorted((tuple(e["a"]), tuple(e["b"]))))
            g.edges[key] = Edge(
                a=key[0], b=key[1],
                length_m=e["length_m"], ascent_m=e["ascent_m"],
                descent_m=e["descent_m"], count=e.get("count", 1),
                surface=e.get("surface", "road"),
                owners=list(e.get("owners") or []),
                src=e.get("src") or "gpx",
                road_class=e.get("road_class") or "")
        self.g = g
        self.meta = (json.loads(self.meta_path.read_text(encoding="utf-8"))
                     if self.meta_path.exists() else {})
        return g

    def save(self, note: str = "") -> None:
        g = self.g
        assert g is not None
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
        }
        self.root.mkdir(parents=True, exist_ok=True)
        self.net.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        if note:
            self.meta.setdefault("history", []).append({
                "v": self.meta.get("version", 1),
                "at": time.strftime("%Y-%m-%d %H:%M"),
                "note": note, "edges": len(g.edges)})
        self.meta["version"] = self.meta.get("version", 1) + 1
        self.meta["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        self.meta["home"] = list(g.home)
        self.meta_path.write_text(
            json.dumps(self.meta, ensure_ascii=False, indent=1), encoding="utf-8")

    # ---------------- 合并 ----------------
    def merge(self, user: str, points, src: str = "gpx",
              claim: bool = True) -> MergeStats:
        """把一条轨迹（[(lat, lon, ele|None)]）并进池子。

        同一条边被同一个人重复跑，`count` 累加但不重复记 owner；换个人跑就
        追加 owner —— 这就是「覆盖证据」。

        `claim=False` 用于外部导入（两步路、赛事 GPX）：它们是「这条路存在」，
        不是「有人跑过」，所以不记 owner，也不该享受「别人跑过」的折扣。
        """
        g = self.g
        assert g is not None, "先 load()"
        st = MergeStats()
        if len(points) < 2:
            st.skipped += 1
            return st

        # 必须和 graph.py 用同一个网格函数，否则同一条街会落成两套节点
        chain = [grid_key(points[0][0], points[0][1], GRID_M)]
        if chain[0] not in g.nodes:
            g.nodes[chain[0]] = (round(points[0][0], 6), round(points[0][1], 6))
            st.new_nodes += 1
        seg_start = 0
        for i in range(1, len(points)):
            lat, lon = points[i][0], points[i][1]
            k = grid_key(lat, lon, GRID_M)
            if k == chain[-1]:
                continue
            if k not in g.nodes:
                g.nodes[k] = (round(lat, 6), round(lon, 6))
                st.new_nodes += 1
            a, b = chain[-1], k
            ekey = tuple(sorted((a, b)))
            pa, pb = g.nodes[a], g.nodes[b]
            length = haversine(pa[0], pa[1], pb[0], pb[1])
            if length > MAX_JUMP_M:
                chain.append(k)
                seg_start = i
                continue

            asc = desc = 0.0
            for j in range(seg_start + 1, i + 1):
                h0, h1 = points[j - 1][2], points[j][2]
                if h0 is None or h1 is None:
                    continue
                dl = haversine(points[j - 1][0], points[j - 1][1], lat, lon)
                if dl < 0.5:
                    continue
                dh = h1 - h0
                if abs(dh) / dl >= MIN_GRADE:
                    if dh > 0:
                        asc += dh
                    else:
                        desc += -dh

            e = g.edges.get(ekey)
            if e is None:
                g.edges[ekey] = Edge(a=ekey[0], b=ekey[1], length_m=length,
                                     ascent_m=asc, descent_m=desc, count=1,
                                     owners=([user] if claim else []), src=src)
                st.new_edges += 1
            else:
                st.dup_edges += 1
                e.count += 1
                if claim and user not in e.owners:
                    e.owners.append(user)
                    st.new_owner += 1
                # 已有经验边不覆盖爬升：外部数据高程噪声更大
                if e.src == "ext" and src == "gpx" and e.owners == [user]:
                    e.ascent_m, e.descent_m, e.src = asc, desc, "gpx"
            chain.append(k)
            seg_start = i

        self.meta.setdefault("contributors", {}).setdefault(
            user, {"joined": time.strftime("%Y-%m-%d"), "edges": 0})
        return st

    # ---------------- 查询 ----------------
    def stats(self) -> dict:
        g = self.g
        mine = theirs = ext = 0
        mine_km = theirs_km = ext_km = 0.0
        for e in g.edges.values():
            if not e.owners:
                ext += 1; ext_km += e.length_m
            elif len(e.owners) == 1:
                theirs += 1; theirs_km += e.length_m
            else:
                mine += 1; mine_km += e.length_m
        people: dict = defaultdict(int)
        for e in g.edges.values():
            for o in e.owners:
                people[o] += 1
        return {
            "nodes": len(g.nodes), "edges": len(g.edges),
            "total_km": round(sum(e.length_m for e in g.edges.values()) / 1000, 1),
            "multi_owner_km": round(mine_km / 1000, 1),
            "single_owner_km": round(theirs_km / 1000, 1),
            "external_km": round(ext_km / 1000, 1),
            "contributors": dict(people),
        }


if __name__ == "__main__":
    root = HERE.parent.parent / "data" / "routes"
    src = HERE / "route_graph_plus.json"
    p = Pool(root)
    if not p.exists():
        print(p.bootstrap(src, HERE / "route_graph_full.json"))
    p.load()
    print(json.dumps(p.stats(), ensure_ascii=False, indent=1))

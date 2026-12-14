"""接驳层：真实车行路网数据预计算与查询。

数据源：OSRM（基于 OpenStreetMap 真实车行路网）公共路由服务。
- 预计算：home ↔ 每个跑步图节点的车行距离/时长矩阵，落盘 drive_matrix.json
- 在线：默认读预计算矩阵 O(1) 查表；用户当前位置 U 用 OSRM table 任意源查询

为什么预计算：接驳成本与单次跑步规划查询无关（家固定），可离线算好，空间换时间。
为什么双向：打车去程 H→S、回程 T→H；单行道使路网非对称，两个方向分别存。
落客点可达性 Π：OSRM table 已把每个坐标吸附到最近可行车道；吸附距离用
route waypoints 抽样验证（市区 <100m），超出 W_MAX 的点标记不可达。

用法:
    python preview/routeplanner/access.py            # 抓取并落盘
    from access import DriveGraph
    dg = DriveGraph.load()                           # 读预计算矩阵
    dg.access(node_id)                               # home→node 车行接驳
    dg.access(node_id, reverse=True)                 # node→home
    dg.access_osm((lat,lon), [(lat,lon),...])        # 任意源在线查询（当前位置 U）
"""
from __future__ import annotations

import json
import math
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
GRAPH_JSON = HERE / "route_graph.json"
MATRIX_JSON = HERE / "drive_matrix.json"
OSRM = "https://router.project-osrm.org"
BATCH = 220          # 单次 table 坐标数上限（实测 300 OK、500 报 414，留余量）
PAUSE = 0.4          # 公共服务礼貌间隔（秒）
MAX_SNAP_M = 300.0   # 落客点吸附距离上限（步行容忍），超过视为车行不可达


def haversine(lat1, lon1, lat2, lon2):
    R = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    x = (math.sin((p2 - p1) / 2) ** 2 +
         math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 2 * R * math.asin(math.sqrt(x))


def _get(url, tries=3, timeout=90):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "routeplanner-prototype/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except Exception as e:
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"OSRM 请求失败: {last}")


def _cs(coords):
    return ";".join(f"{lon},{lat}" for lat, lon in coords)


def _table(coords, sources=None, destinations=None):
    """OSRM table。注意公共 demo 版不接受逗号分隔的多值 sources/destinations，
    只接受单个值或省略（省略=全部）。因此调用方约定：
      - 去程：sources=[单个索引]，destinations=None（=全部）
      - 回程：sources=None（=全部），destinations=[单个索引]
    """
    parts = ["annotations=duration,distance"]
    if sources is not None:
        parts.append(f"sources={sources[0]}")
    if destinations is not None:
        parts.append(f"destinations={destinations[0]}")
    return _get(f"{OSRM}/table/v1/driving/{_cs(coords)}?" + "&".join(parts))


def snap_distances(points, chunk=80):
    """抽样验证落客点吸附距离：用 route waypoints 的 distance 字段。

    points: [(lat,lon),...] → 每个点的吸附距离(m)。
    """
    out = []
    for i in range(0, len(points), chunk):
        sub = points[i:i + chunk]
        r = _get(f"{OSRM}/route/v1/driving/{_cs(sub)}?overview=false")
        wps = r.get("waypoints", [])
        out.extend([round(w.get("distance", 9999), 1) for w in wps])
        time.sleep(PAUSE)
    return out


def build_matrix(progress=True):
    g = json.loads(GRAPH_JSON.read_text(encoding="utf-8"))
    home = tuple(g["home"])
    nodes = g["nodes"]
    ids = list(nodes.keys())
    n = len(ids)

    out_dist, out_time = [None] * n, [None] * n   # home → node
    in_dist, in_time = [None] * n, [None] * n    # node → home

    # 去程：每批坐标=[home]+该批节点，source=0 → 该批全部节点
    for start in range(0, n, BATCH):
        j_idx = list(range(start, min(start + BATCH, n)))
        batch_coords = [home] + [tuple(nodes[ids[j]]) for j in j_idx]
        r = _table(batch_coords, sources=[0])     # destinations 省略 → 全部
        if r.get("code") != "Ok":
            raise RuntimeError(f"table 去程失败: {r.get('message')}")
        ds, ts = r["distances"][0], r["durations"][0]
        for m, j in enumerate(j_idx):
            out_dist[j], out_time[j] = ds[m], ts[m]
        if progress:
            print(f"  去程 {start + len(j_idx)}/{n}", flush=True)
        time.sleep(PAUSE)

    # 回程：每批坐标=[home]+该批节点，该批全部节点 → destination=0
    for start in range(0, n, BATCH):
        j_idx = list(range(start, min(start + BATCH, n)))
        batch_coords = [home] + [tuple(nodes[ids[j]]) for j in j_idx]
        r = _table(batch_coords, destinations=[0])  # sources 省略 → 全部
        if r.get("code") != "Ok":
            raise RuntimeError(f"table 回程失败: {r.get('message')}")
        ds = [row[0] for row in r["distances"]]
        ts = [row[0] for row in r["durations"]]
        for m, j in enumerate(j_idx):
            in_dist[j], in_time[j] = ds[m], ts[m]
        if progress:
            print(f"  回程 {start + len(j_idx)}/{n}", flush=True)
        time.sleep(PAUSE)

    # 吸附距离抽样（每 4 个节点取 1，控制公共请求量）
    sample_ids = ids[::4]
    sample_pts = [tuple(nodes[k]) for k in sample_ids]
    snaps = snap_distances(sample_pts)
    snap = {k: d for k, d in zip(sample_ids, snaps)}
    snap_med = sorted(snaps)[len(snaps) // 2] if snaps else -1
    snap_over = sum(1 for d in snaps if d > MAX_SNAP_M)

    matrix = {
        "source": f"{OSRM} table/v1/driving (OSM 车行路网)",
        "home": list(home),
        "ids": ids,
        "out_dist": out_dist, "out_time": out_time,
        "in_dist": in_dist, "in_time": in_time,
        "snap": snap,
        "snap_median_m": snap_med,
        "snap_over_limit": snap_over,
        "snap_limit_m": MAX_SNAP_M,
    }
    MATRIX_JSON.write_text(json.dumps(matrix, separators=(",", ":")), encoding="utf-8")

    valid_out = [d for d in out_dist if d is not None]
    valid_in = [d for d in in_dist if d is not None]
    rep = {
        "节点数": n,
        "home→node 有效": len(valid_out),
        "node→home 有效": len(valid_in),
        "home→node 距离范围(m)": [round(min(valid_out)), round(max(valid_out))] if valid_out else None,
        "吸附抽样数": len(snaps),
        "吸附中位数(m)": snap_med,
        f"吸附>{MAX_SNAP_M:.0f}m 数": snap_over,
        "矩阵文件(KB)": round(MATRIX_JSON.stat().st_size / 1024, 1),
    }
    if progress:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    return matrix


class DriveGraph:
    """真实车行接驳图（预计算矩阵 + 在线任意源查询）。

    费用模型（西安出租车口径，可参数化）：
      打车 = 起步价 + 里程费×公里 + 时长费×分钟（低速段简化为全程计时）
      自驾 = 油费(公里×油耗成本) + 停车费 + 时间成本
    """

    @staticmethod
    def _norm_id(k):
        """图节点 id 是整数元组，JSON 序列化后是 'a, b' 字符串；统一成元组。"""
        if isinstance(k, str):
            return tuple(int(x.strip()) for x in k.split(","))
        return tuple(k)

    def __init__(self, matrix, home, node_ids,
                 start_fee=8.0, per_km=2.0, per_min=0.3,
                 fuel_per_km=0.6, parking=5.0, time_cost_per_min=0.3):
        self.m = matrix
        self.home = tuple(home)
        self.idx = {self._norm_id(k): i for i, k in enumerate(node_ids)}
        self.start_fee, self.per_km, self.per_min = start_fee, per_km, per_min
        self.fuel_per_km, self.parking, self.time_cost = fuel_per_km, parking, time_cost_per_min

    @classmethod
    def load(cls, path=None):
        p = Path(path) if path else MATRIX_JSON
        m = json.loads(p.read_text(encoding="utf-8"))
        return cls(m, m["home"], m["ids"])

    def _raw(self, node_id, reverse):
        i = self.idx.get(self._norm_id(node_id))
        if i is None:
            return None
        ds = self.m["in_dist" if reverse else "out_dist"]
        ts = self.m["in_time" if reverse else "out_time"]
        d, t = ds[i], ts[i]
        if d is None or t is None:
            return None
        return d, t

    def access(self, node_id, reverse=False, mode="taxi"):
        """home↔node 的真实车行接驳成本。reverse=True 为 node→home（回程）。"""
        raw = self._raw(node_id, reverse)
        if raw is None:
            return None
        d, t = raw
        km, minute = d / 1000.0, t / 60.0
        snap_key = self._norm_id(node_id)
        snap = self.m["snap"].get(str(node_id)) or self.m["snap"].get(
            f"{snap_key[0]}, {snap_key[1]}")
        if snap is not None and snap > MAX_SNAP_M:
            return None                          # Π 映射：车行不可达
        if mode == "drive":
            fee = km * self.fuel_per_km + self.parking + minute * self.time_cost
        else:
            fee = self.start_fee + km * self.per_km + minute * self.per_min
        return {"dist_m": d, "time_s": t, "fee": round(fee, 2),
                "snap_m": snap, "mode": mode, "source": "osm-table"}

    def access_osm(self, origin_pos, dests, mode="taxi"):
        """任意源在线查询：origin_pos=(lat,lon)，dests=[node_id,...]。

        用于用户当前位置 U → 候选起点；批量 table 一次拿回。
        """
        # origin 在索引 0，其余为目标；省略 destinations（=全部）
        g = json.loads(GRAPH_JSON.read_text(encoding="utf-8"))
        nodes = {self._norm_id(k): v for k, v in g["nodes"].items()}
        coords = [tuple(origin_pos)] + [tuple(nodes[self._norm_id(k)]) for k in dests]
        r = _table(coords, sources=[0])
        ds, ts = r["distances"][0], r["durations"][0]
        out = {}
        for k, d, t in zip(dests, ds, ts):
            if d is None or t is None:
                continue
            km, minute = d / 1000.0, t / 60.0
            fee = (km * self.fuel_per_km + minute * self.time_cost if mode == "drive"
                   else self.start_fee + km * self.per_km + minute * self.per_min)
            out[k] = {"dist_m": d, "time_s": t, "fee": round(fee, 2),
                      "mode": mode, "source": "osm-live"}
        return out


if __name__ == "__main__":
    build_matrix()

"""爬升约束样例：两步路本地路网里的单山连续环线。

2026-12-10 并入两份两步路/长安区浅山 GPX 后，路网从 511.8km 扩到 1749.6km，
子午峪/抱龙峪一带终于有 20km 级的连续山路。这里从 34.0040,108.8753 的
登山口起，用 `build_loop` 选一条约 20km 的闭环；打车只出现在家↔登山口。

当前完整路网里没有严格 20km/900m；最接近的连续闭环约 19.95km/1185m。
"""
from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from graph import haversine, load_graph  # noqa: E402
from planner import build_loop  # noqa: E402
from visualize import _oriented, make_route  # noqa: E402

sys.path.insert(0, str(HERE.parent.parent))
from garmin_cn.routing.export import apply_dem  # noqa: E402

PLUS = HERE.parent.parent / "data" / "routes" / "network.json"
HOME = (34.12325, 108.83159)
START = (34.004045, 108.875313)
TARGET_KM, TARGET_ASC = 20.0, 900.0
CAR = "https://routing.openstreetmap.de/routed-car/route/v1/driving"


def _get(url, tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "routeplanner/1.0"})
            with urllib.request.urlopen(req, timeout=90) as resp:
                return json.loads(resp.read())
        except Exception as exc:
            last = exc
    raise RuntimeError(f"OSRM 失败 {last}")


def _car(a, b):
    d = _get(f"{CAR}/{a[1]},{a[0]};{b[1]},{b[0]}"
             "?overview=full&geometries=geojson")
    r = d["routes"][0]
    return {
        "coords": [(round(c[1], 6), round(c[0], 6))
                   for c in r["geometry"]["coordinates"]],
        "distance_km": round(r["distance"] / 1000.0, 1),
        "time_min": round(r["duration"] / 60.0),
        "fee": round(8.0 + 2.0 * r["distance"] / 1000.0
                     + 0.3 * r["duration"] / 60.0, 1),
    }


def build_climb():
    g = load_graph(PLUS)
    start = min(g.nodes, key=lambda n: haversine(
        START[0], START[1], g.nodes[n][0], g.nodes[n][1]))
    loops = build_loop(g, start, TARGET_KM * 1000.0, 0.0,
                       tol_dist=0.15, max_b=80, seed=1)
    if not loops:
        raise RuntimeError("两步路路网里没有 20km 闭环")
    pool = [p for p in loops if 18_500 <= p.length_m <= 21_500] or loops
    p = min(pool, key=lambda x: (_oriented(x, g)[0],
                                 abs(x.length_m - TARGET_KM * 1000.0)))
    ascent = round(_oriented(p, g)[0])

    r = make_route(g, start, TARGET_KM, [p], p.length_m,
                   set(p.edges), 1.0, "climb_loop", set())
    r = apply_dem(r)                       # 和线上同源：DEM 采样重算
    ascent = round(r["ascent_m"])
    r["label"] = "20 km · 爬升课"
    r["kind"] = "climb_taxi"
    r["gpx_pct"] = 0.0
    r["other_pct"] = 100.0
    r["note"] = (f"两步路本地路网 · 单山连续环线 {r['distance_km']:.2f}km / "
                 f"{ascent}m；打车只到登山口，中途不换山；"
                 f"比 900m 目标高 {max(0, ascent - 900)}m")

    legs = [
        {"name": "家 → 登山口", **_car(HOME, r["coords"][0])},
        {"name": "登山口 → 家", **_car(r["coords"][-1], HOME)},
    ]
    r["taxi"] = {
        "legs": legs,
        "distance_km": round(sum(x["distance_km"] for x in legs), 1),
        "time_min": sum(x["time_min"] for x in legs),
        "fee": round(sum(x["fee"] for x in legs), 1),
    }
    return r


if __name__ == "__main__":
    r = build_climb()
    print(r["distance_km"], r["ascent_m"], r["taxi"]["distance_km"])
    print(r["note"])

"""百公里单程 + 打车回程。

长距离不再围绕家反复折返：从家一路跑出去，终点打车回。当前用 OSRM 步行
路网生成单程，打车段用真实车行路网；只把「与历史 GPX 重合的比例」如实标出，
不假装全程都是跑过的路。

用法:
    from oneway import build_oneway
    route = build_oneway(g, 100.0)
"""
from __future__ import annotations

import json
import math
import sys
import time
import urllib.request
from pathlib import Path

from graph import haversine

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from garmin_cn.routing.export import apply_dem  # noqa: E402

HOME = (34.12325, 108.83159)
DEST_100 = (34.24, 107.88)          # 家西侧约 100km，走小路，避开国道/高速
FOOT = "https://routing.openstreetmap.de/routed-foot/route/v1/foot"
CAR = "https://routing.openstreetmap.de/routed-car/route/v1/driving"
BASE_ELE = 400.0


def _get(url, tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "routeplanner/1.0"})
            with urllib.request.urlopen(req, timeout=90) as resp:
                return json.loads(resp.read())
        except Exception as exc:
            last = exc
            time.sleep(1.2 * (i + 1))
    raise RuntimeError(f"OSRM 失败 {last}")


def _downsample(coords, max_n=900):
    if len(coords) <= max_n:
        return coords
    step = math.ceil(len(coords) / max_n)
    out = coords[::step]
    if out[-1] != coords[-1]:
        out.append(coords[-1])
    return out


def _known_share(coords, g):
    """单程与历史 GPX 节点 40m 内的里程占比。"""
    nodes = [p for k, p in g.nodes.items() if max(k[0], k[1]) < 1_000_000]
    known = total = 0.0
    for a, b in zip(coords, coords[1:]):
        d = haversine(a[0], a[1], b[0], b[1])
        total += d
        mid = ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
        if min(haversine(mid[0], mid[1], p[0], p[1]) for p in nodes) < 40.0:
            known += d
    return (round(known / 1000.0, 1), round(known / max(1.0, total) * 100.0, 1))


def build_oneway(g, target_km=100.0, dest=DEST_100):
    home = HOME
    foot = _get(f"{FOOT}/{home[1]},{home[0]};{dest[1]},{dest[0]}"
                "?overview=full&geometries=geojson")
    run = foot["routes"][0]
    coords = [(round(c[1], 6), round(c[0], 6))
              for c in run["geometry"]["coordinates"]]
    coords = _downsample(coords, 900)

    car = _get(f"{CAR}/{dest[1]},{dest[0]};{home[1]},{home[0]}"
               "?overview=full&geometries=geojson")
    taxi = car["routes"][0]
    tcoords = [(round(c[1], 6), round(c[0], 6))
               for c in taxi["geometry"]["coordinates"]]
    tcoords = _downsample(tcoords, 450)

    known_km, known_pct = _known_share(coords, g)
    dist_km = run["distance"] / 1000.0
    taxi_km = taxi["distance"] / 1000.0
    taxi_min = taxi["duration"] / 60.0
    fee = round(8.0 + 2.0 * taxi_km + 0.3 * taxi_min, 1)

    r = {
        "target_km": target_km,
        "label": f"{target_km:g} km",
        "distance_km": round(dist_km, 2),
        "ascent_m": 0,
        "rho": 1.0,
        "laps": [{
            "lap": 1, "start": 0, "end": len(coords) - 1,
            "s0": 0, "s1": len(coords) - 1,
            "distance_km": round(dist_km, 2), "ascent_m": 0,
        }],
        "coords": coords,
        "segs": [""] * (len(coords) - 1),
        "elev": [],
        "kind": "oneway_taxi",
        "gpx_pct": known_pct,
        "other_pct": round(100.0 - known_pct, 1),
        "unique_km": round(dist_km, 2),
        "note": (f"百公里单程 · 跑出去打车回 · 已知路段仅 {known_pct}%"
                 f"（{known_km} km），其余为新路，需人工核验"),
        "taxi": {
            "coords": tcoords,
            "distance_km": round(taxi_km, 1),
            "time_min": round(taxi_min),
            "fee": fee,
        },
    }
    # 单程也要有爬升：以前这里写死 0，卡片上「99.68 km / 0 m」看着像 bug。
    return apply_dem(r)

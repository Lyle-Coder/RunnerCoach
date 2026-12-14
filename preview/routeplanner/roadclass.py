"""把「不适合跑步的主干道」标到路网边上。

为什么需要
----------
外部导入的两步路路网里混着国道和省道。用户明确说过不想在国道上跑——
双向大车、没有非机动车道、弯道盲区。这些路段距离短、通行性好，
如果不打标记，规划器一定会优先选它们（短路代价低）。

判定规则（不是简单按等级一刀切）
--------------------------------
- `motorway` / `trunk`：高速、城市快速路 —— 一律排除
- `primary` 且 `ref` 含 G（G108 / G210…）：国道 —— 排除
- `primary` 其他（如 **S107 环山路**）：保留。环山路是秦岭北麓唯一的
  横向通道，也是本地跑者最常跑的路线，按等级一刀切会把整条路线切碎。

数据源与授权
------------
OpenStreetMap，**ODbL 1.0**：可用于商用产品，要求署名并保持数据开放。
这里只把结果（哪些边不宜跑）写进自己的库，不对外分发 OSM 原始数据。
"""
from __future__ import annotations

import json
import sys
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from graph import grid_key, haversine  # noqa: E402
from pool import Pool  # noqa: E402

POOL_DIR = HERE.parent.parent / "data" / "routes"
CACHE = POOL_DIR / "osm_mainroads.json"
BBOX = (33.78, 108.40, 34.24, 109.19)      # 南,西,北,东（覆盖整张路网）
FAR_M = 35.0                                # 判定阈值：边中点到主干道中心线的距离
ENDPOINTS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)


def fetch() -> list[dict]:
    if CACHE.exists():
        d = json.loads(CACHE.read_text(encoding="utf-8"))
        print(f"  用缓存 {CACHE.name}：{len(d)} 条")
        return d
    q = ('[out:json][timeout:90];'
         'way["highway"~"^(motorway|trunk|primary)$"]'
         f'({BBOX[0]},{BBOX[1]},{BBOX[2]},{BBOX[3]});out tags geom;')
    data = urllib.parse.urlencode({"data": q}).encode()
    last = None
    for base in ENDPOINTS:
        try:
            req = urllib.request.Request(base, data=data,
                                         headers={"User-Agent": "RunnerCoach/1.0"})
            raw = urllib.request.urlopen(req, timeout=120).read()
            els = (json.loads(raw).get("elements") or [])
            ways = []
            for e in els:
                tags = e.get("tags") or {}
                geom = e.get("geometry") or []
                if len(geom) < 2:
                    continue
                ways.append({"hw": tags.get("highway"), "ref": tags.get("ref") or "",
                             "name": tags.get("name") or "",
                             "pts": [[round(p["lat"], 6), round(p["lon"], 6)]
                                     for p in geom]})
            CACHE.parent.mkdir(parents=True, exist_ok=True)
            CACHE.write_text(json.dumps(ways, ensure_ascii=False), encoding="utf-8")
            print(f"  下载 {len(ways)} 条主干道 → {CACHE.name}")
            return ways
        except Exception as e:      # noqa: BLE001
            last = f"{type(e).__name__}: {e}"
            print("  Overpass 失败", base.split('/')[2], last[:80])
    raise SystemExit(f"拿不到 OSM 数据：{last}")


def is_danger(w: dict) -> bool:
    hw = (w.get("hw") or "").lower()
    if hw in ("motorway", "trunk"):
        return True
    if hw == "primary":
        refs = [r.strip().upper() for r in (w.get("ref") or "").split(";") if r.strip()]
        return any(r.startswith("G") for r in refs)
    return False


def build_index(ways: list[dict]) -> tuple[dict, dict]:
    """按 50 m 网格给危险线段的采样点建索引。"""
    cells: dict[tuple, list] = defaultdict(list)
    keep = defaultdict(int)
    for w in ways:
        keep[(w.get("hw"), "danger" if is_danger(w) else "ok")] += 1
        if not is_danger(w):
            continue
        pts = w["pts"]
        for a, b in zip(pts, pts[1:]):
            d = haversine(a[0], a[1], b[0], b[1])
            n = max(1, int(d / 8.0))        # 每 8 m 落一个点，保证不漏格
            for i in range(n + 1):
                t = i / n
                lat = a[0] + (b[0] - a[0]) * t
                lon = a[1] + (b[1] - a[1]) * t
                cells[grid_key(lat, lon, 50.0)].append((lat, lon, w.get("name") or w.get("ref") or ""))
    return cells, keep


def mark(g, cells: dict) -> dict:
    """给每条边打 road_class。只看中点，够用且快。"""
    stat = {"main": 0, "main_km": 0.0, "checked": 0}
    names: dict[str, str] = {}
    for key, e in g.edges.items():
        pa, pb = g.nodes[e.a], g.nodes[e.b]
        mid = ((pa[0] + pb[0]) / 2, (pa[1] + pb[1]) / 2)
        base = grid_key(mid[0], mid[1], 50.0)
        hit, hit_name = False, ""
        for dx in (-1, 0, 1):
            if hit:
                break
            for dy in (-1, 0, 1):
                for item in cells.get((base[0] + dx, base[1] + dy), ()):
                    p = (item[0], item[1])
                    if haversine(mid[0], mid[1], p[0], p[1]) <= FAR_M:
                        hit = True
                        hit_name = item[2] if len(item) > 2 else ""
                        break
                if hit:
                    break
        e.road_class = "main" if hit else ""
        stat["checked"] += 1
        if hit:
            stat["main"] += 1
            stat["main_km"] += e.length_m
            if hit_name:
                names[f"{key[0][0]},{key[0][1]}|{key[1][0]},{key[1][1]}"] = hit_name
    stat["main_km"] = round(stat["main_km"] / 1000, 1)
    if names:
        (POOL_DIR / "mainroads_edges.json").write_text(
            json.dumps(names, ensure_ascii=False), encoding="utf-8")
    stat["named"] = len(names)
    return stat


def main():
    t0 = time.time()
    p = Pool(POOL_DIR)
    g = p.load()
    ways = fetch()
    cells, keep = build_index(ways)
    print(f"  等级分布 {dict(keep)}，危险采样点 {sum(len(v) for v in cells.values())}")
    st = mark(g, cells)
    print(f"  标了路名的 {st.get('named', 0)} 条")
    print(f"  标记 {st['main']} 条边 / {st['main_km']} km 为「主干道」"
          f"（占路网 {st['main_km']/(sum(e.length_m for e in g.edges.values())/1000)*100:.1f}%）")
    p.save(note=f"标记主干道 {st['main_km']} km")
    print(f"→ 已写回，耗时 {time.time()-t0:.0f}s")


if __name__ == "__main__":
    main()

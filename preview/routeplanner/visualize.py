"""生成路径规划样例可视化（3–100 km）。

产物：
- routes.js / routes.json  样例路线（坐标、海拔、分圈、指标）
- network.js               底图上的经验路网（灰色 GPX 边 + 橙色骨架边）
- index.html               独立查看器（本地 Leaflet + 本地高德瓦片）

长距离说明：当前经验路网最大简单环约 16 km，30 km 以上用「多环串联」构造，
如实标注重复度 ρ（长度口径），不伪装成边不重复的环。

用法:
    python preview/routeplanner/visualize.py
"""
from __future__ import annotations

import json
import math
import random
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from graph import Graph, haversine, load_graph  # noqa: E402
from planner import Path as RoutePath, build_loop  # noqa: E402

SKEL = HERE / "route_graph_skel.json"
POOL_CACHE = HERE / "pool.json"
TARGETS = [3, 5, 8, 10, 15, 21.1, 30, 42.2, 50, 70, 100]
POOL_LENGTHS = (3, 4, 6, 8, 10, 12, 14, 16, 18, 20)
POOL_SEEDS = (1, 2, 3)
BASE_ELE = 400.0


# ---------- 通用工具 ----------

def _wgs84_to_gcj02(lon: float, lat: float):
    """WGS84 → GCJ02；高德瓦片是 GCJ02，路线叠加前必须转换。"""
    pi = 3.1415926535897932384626
    a = 6378245.0
    ee = 0.00669342162296594323

    def dlat(x, y):
        ret = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y
        ret += 0.2 * math.sqrt(abs(x))
        ret += (20.0 * math.sin(6.0 * x * pi) + 20.0 * math.sin(2.0 * x * pi)) * 2.0 / 3.0
        ret += (20.0 * math.sin(y * pi) + 40.0 * math.sin(y / 3.0 * pi)) * 2.0 / 3.0
        ret += (160.0 * math.sin(y / 12.0 * pi) + 320 * math.sin(y * pi / 30.0)) * 2.0 / 3.0
        return ret

    def dlon(x, y):
        ret = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y
        ret += 0.1 * math.sqrt(abs(x))
        ret += (20.0 * math.sin(6.0 * x * pi) + 20.0 * math.sin(2.0 * x * pi)) * 2.0 / 3.0
        ret += (20.0 * math.sin(x * pi) + 40.0 * math.sin(x / 3.0 * pi)) * 2.0 / 3.0
        ret += (150.0 * math.sin(x / 12.0 * pi) + 300.0 * math.sin(x / 30.0 * pi)) * 2.0 / 3.0
        return ret

    dl = dlat(lon - 105.0, lat - 35.0)
    dn = dlon(lon - 105.0, lat - 35.0)
    rad = lat / 180.0 * pi
    magic = math.sin(rad)
    magic = 1 - ee * magic * magic
    sq = math.sqrt(magic)
    dl = (dl * 180.0) / ((a * (1 - ee)) / (magic * sq) * pi)
    dn = (dn * 180.0) / (a / sq * math.cos(rad) * pi)
    return lon + dn, lat + dl


def _tile_xy(lon: float, lat: float, z: int):
    n = 2 ** z
    x = int((lon + 180.0) / 360.0 * n)
    r = math.radians(lat)
    y = int((1.0 - math.asinh(math.tan(r)) / math.pi) / 2.0 * n)
    return x, y


def _sig(path):
    return tuple(path.edges)


def _is_long(g, key):
    a, b = key
    return (a[0] >= 3_000_000 or b[0] >= 3_000_000
            or g.edges[key].length_m > 600)


def _edge_key(key):
    a, b = key
    return f"{a[0]},{a[1]}|{b[0]},{b[1]}"


def _oriented(path, g):
    """按行进方向重算爬升/下降，避免 concat 反向段的口径错误。"""
    up = down = 0.0
    for i, key in enumerate(path.edges):
        e = g.edges[key]
        u, v = path.nodes[i], path.nodes[i + 1]
        if (u, v) == (e.a, e.b):
            up += e.ascent_m
            down += e.descent_m
        else:
            up += e.descent_m
            down += e.ascent_m
    return up, down


def _metrics(path, g):
    up, down = _oriented(path, g)
    uniq = set(path.edges)
    uniq_km = sum(g.edges[k].length_m for k in uniq) / 1000.0
    rho = path.length_m / max(1.0, uniq_km * 1000.0)
    return {
        "distance_km": round(path.length_m / 1000.0, 2),
        "unique_km": round(uniq_km, 2),
        "ascent_m": round(up),
        "descent_m": round(down),
        "rho": round(rho, 3),
        "repeat_pct": round((1 - 1 / rho) * 100, 1) if rho else 0.0,
        "edges": len(path.edges),
    }


# ---------- 路线生成 ----------

def collect_pool(g: Graph, home_node):
    """多种子、多目标长度搜环；结果缓存，避免反复跑 2 分钟。"""
    if POOL_CACHE.exists():
        raw = json.loads(POOL_CACHE.read_text(encoding="utf-8"))
        pool = [RoutePath(
            nodes=[tuple(x) for x in p["nodes"]],
            edges=[(tuple(x[0]), tuple(x[1])) for x in p["edges"]],
            length_m=p["length_m"])
            for p in raw]
        print(f"素材池（缓存）{len(pool)} 条")
        return pool

    pool, seen = [], set()
    t0 = time.time()
    for km in POOL_LENGTHS:
        for seed in POOL_SEEDS:
            try:
                found = build_loop(g, home_node, km * 1000.0, 0.0,
                                   tol_dist=0.16, max_b=30, seed=seed)
            except Exception as exc:                 # 单种子失败不影响整体
                print(f"  build_loop {km}km seed={seed}: {type(exc).__name__}")
                continue
            for p in found:
                k = _sig(p)
                if k in seen:
                    continue
                seen.add(k)
                pool.append(p)
            print(f"  {km:>2}km seed={seed}: +{len(found)} / 累计 {len(pool)}")
    pool.sort(key=lambda p: p.length_m)
    POOL_CACHE.write_text(json.dumps([{
        "nodes": [list(n) for n in p.nodes],
        "edges": [[list(k[0]), list(k[1])] for k in p.edges],
        "length_m": p.length_m,
    } for p in pool], separators=(",", ":")), encoding="utf-8")
    print(f"素材池 {len(pool)} 条，耗时 {time.time()-t0:.1f}s")
    return pool


def choose_single(pool, g, target_m, used_global):
    """短距离：长度优先，其次少重叠、几何更细。"""
    best = None
    for p in pool:
        overlap = sum(g.edges[k].length_m for k in p.edges
                      if k in used_global) / max(1.0, p.length_m)
        detail = len(p.edges) / max(1e-6, p.length_m / 1000.0)
        fine = max(0.0, 8.0 - detail) / 8.0 * 0.10
        key = (abs(p.length_m - target_m) / target_m + 0.12 * overlap + fine,
               p.length_m)
        if best is None or key < best[0]:
            best = (key, p)
    return best[1] if best else None


def _compose_once(pool, g, target_m, rng):
    used, laps, remain = set(), [], float(target_m)
    last_sig = None
    for _ in range(40):
        if remain <= 0:
            break
        want = max(2500.0, min(remain, rng.uniform(9000.0, 14000.0)))
        cands = []
        for p in pool:
            L = p.length_m
            if L > remain * 1.08 + 300:
                continue
            if L < min(2500.0, remain * 0.30):
                continue
            new_len = sum(g.edges[k].length_m for k in p.edges if k not in used)
            novelty = new_len / max(1.0, L)
            fit = abs(L - want) / want
            same = 1.0 if _sig(p) == last_sig else 0.0
            val = 2.4 * novelty - 1.3 * fit - 0.7 * same
            cands.append((val, p, novelty))
        if not cands:                       # 允许小幅超出，凑整最后一段
            for p in pool:
                L = p.length_m
                if remain * 0.5 <= L <= remain * 1.25:
                    new_len = sum(g.edges[k].length_m for k in p.edges if k not in used)
                    cands.append((new_len / max(1.0, L), p, new_len / max(1.0, L)))
        if not cands:
            break
        cands.sort(key=lambda x: -x[0])
        _, p, _ = cands[0]
        laps.append(p)
        used |= set(p.edges)
        last_sig = _sig(p)
        remain -= p.length_m
    total = sum(p.length_m for p in laps)
    return laps, total, used


def compose_laps(pool, g, target_m, tries=36):
    """长距离：多环串联，在长度误差与重复度之间取平衡。"""
    best = None
    for seed in range(tries):
        laps, total, used = _compose_once(pool, g, target_m, random.Random(seed))
        if not laps:
            continue
        err = abs(total - target_m) / target_m
        uniq_km = sum(g.edges[k].length_m for k in used) / 1000.0
        rho = total / max(1.0, uniq_km * 1000.0)
        # 先达标（±4%），再尽量少重复、圈数少
        key = (round(err, 3), round(rho, 3), len(laps))
        if best is None or key < best[0]:
            best = (key, laps, total, used, rho)
        if err <= 0.02 and rho <= 1.35:
            break
    return best[1:] if best else ([], 0.0, set(), 1.0)


def make_route(g, home_node, target_km, laps, total_m, used, rho, kind, used_global,
               flatten=True):
    nodes, elev, edges, segs = [], [], [], []
    lap_meta = []
    base = BASE_ELE
    for i, lap in enumerate(laps):
        start_idx, seg0 = len(nodes), len(edges)
        cur, prof = base, [base]
        for j, key in enumerate(lap.edges):
            e = g.edges[key]
            u, v = lap.nodes[j], lap.nodes[j + 1]
            if _is_long(g, key):
                segs.append(_edge_key(key) + ("f" if u == key[0] else "r"))
            else:
                segs.append("")
            up, down = (e.ascent_m, e.descent_m) if (u, v) == (e.a, e.b) \
                else (e.descent_m, e.ascent_m)
            cur += up - down
            prof.append(cur)
        # 闭环应回到 base；把高程漂移线性摊掉，避免串联时长距离失真。
        # flatten=False 用于「多段首尾相连的整条大环」：段与段之间海拔要连续，
        # 摊平会让每段都回到同一海拔，剖面变成五个独立山头。
        drift = cur - base
        if flatten and abs(drift) > 0.1:
            prof = [v - drift * k / (len(prof) - 1) for k, v in enumerate(prof)]
        seg_nodes = lap.nodes if not nodes else lap.nodes[1:]
        seg_elev = prof if not nodes else prof[1:]
        nodes.extend(seg_nodes)
        elev.extend(seg_elev)
        edges.extend(lap.edges)
        up, down = _oriented(lap, g)
        lap_meta.append({
            "lap": i + 1,
            "start": start_idx,
            "end": len(nodes) - 1,
            "s0": seg0,
            "s1": len(edges),
            "distance_km": round(lap.length_m / 1000.0, 2),
            "ascent_m": round(up),
        })
        base = prof[-1]

    # 多段首尾相连的整条环：各段累加后回到起点，但边上的 ascent/descent
    # 来自 GPS 噪声、并不严格互补，累积下来会漂 -600m。整条路线只摊一次，
    # 段与段之间的海拔仍然连续，剖面不会变成五个独立山头。
    if not flatten and len(elev) > 2:
        drift = elev[-1] - elev[0]
        if abs(drift) > 0.1:
            n = len(elev) - 1
            elev = [v - drift * k / n for k, v in enumerate(elev)]

    used_global.update(used)
    total_up = sum(x["ascent_m"] for x in lap_meta)
    note = ("边不重复闭环 · ρ=1.00" if kind == "single" else
            f"多环串联（非操场刷圈）· ρ={rho:.2f}，重复 {max(0, (1-1/rho)*100):.0f}%")
    return {
        "target_km": target_km,
        "label": f"{target_km:g} km",
        "distance_km": round(total_m / 1000.0, 2),
        "ascent_m": round(total_up),
        "rho": round(rho, 3),
        "laps": lap_meta,
        "coords": [[round(g.nodes[n][0], 6), round(g.nodes[n][1], 6)] for n in nodes],
        "segs": segs,
        "elev": [round(v, 1) for v in elev],
        "kind": kind,
        "note": note,
    }


def generate_routes(g: Graph, home_node, pool):
    routes, used_global = [], set()
    for target in TARGETS:
        t0 = time.time()
        if target <= 21.1:
            p = choose_single(pool, g, target * 1000.0, used_global)
            if not p:
                print(f"{target}km: 无解")
                continue
            laps, total, used = [p], p.length_m, set(p.edges)
            m = _metrics(p, g)
            rho, kind = m["rho"], "single"
        else:
            laps, total, used, rho = compose_laps(pool, g, target * 1000.0)
            if not laps:
                print(f"{target}km: 无解")
                continue
            kind = "multi"
        r = make_route(g, home_node, target, laps, total, used, rho, kind, used_global)
        routes.append(r)
        print(f"{target:>5} km → {r['distance_km']:>6.2f} km, "
              f"爬升 {r['ascent_m']:>3}m, {len(laps)} 圈, ρ={r['rho']:.2f} "
              f"({time.time()-t0:.1f}s)")
    return routes


# ---------- 写出 ----------

def write_data(routes, g):
    # routes.js：一条路线一行，避免压成超长单行
    lines = ["var ROUTES = ["]
    for i, r in enumerate(routes):
        lines.append("  " + json.dumps(r, ensure_ascii=False, separators=(",", ":")) +
                     ("," if i < len(routes) - 1 else ""))
    lines.append("];")
    (HERE / "routes.js").write_text("\n".join(lines) + "\n", encoding="utf-8")

    payload = ",\n".join(json.dumps(r, ensure_ascii=False) for r in routes)
    (HERE / "routes.json").write_text("[\n" + payload + "\n]\n", encoding="utf-8")

    # 网络底图：一条边一行
    edge_lines = []
    for key, e in g.edges.items():
        a, b = g.nodes[e.a], g.nodes[e.b]
        skel = 1 if (e.a[0] >= 3_000_000 or e.b[0] >= 3_000_000
                     or e.length_m > 600) else 0
        edge_lines.append("  " + json.dumps(
            [round(a[0], 6), round(a[1], 6), round(b[0], 6), round(b[1], 6), skel],
            separators=(",", ":")))
    (HERE / "network.js").write_text(
        "var NETWORK = [\n" + ",\n".join(edge_lines) + "\n];\n", encoding="utf-8")
    print("→ routes.js / routes.json / network.js")


# ---------- 长边几何（OSRM 真实车行轨迹） ----------

def fetch_geometry(g: Graph):
    """把骨架长边从「两点直线」补成真实车行折线，仅用于可视化。"""
    geo, failures = {}, 0
    keys = [k for k in g.edges if _is_long(g, k)]
    print(f"补全 {len(keys)} 条长边几何…")
    for i, key in enumerate(keys):
        a, b = g.nodes[key[0]], g.nodes[key[1]]
        url = ("https://router.project-osrm.org/route/v1/driving/"
               f"{a[1]},{a[0]};{b[1]},{b[0]}"
               "?overview=full&geometries=geojson")
        pts = None
        for attempt in range(2):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "routeplanner-prototype/1.0"})
                with urllib.request.urlopen(req, timeout=30) as resp:
                    data = json.loads(resp.read())
                if data.get("code") == "Ok" and data.get("routes"):
                    cs = data["routes"][0]["geometry"]["coordinates"]
                    pts = [[round(c[1], 6), round(c[0], 6)] for c in cs]
                break
            except Exception:
                time.sleep(1.0 + attempt)
        if not pts or len(pts) < 2:
            failures += 1
            pts = [[round(a[0], 6), round(a[1], 6)],
                   [round(b[0], 6), round(b[1], 6)]]
        geo[_edge_key(key)] = pts
        if (i + 1) % 10 == 0:
            print(f"  {i+1}/{len(keys)}")
        time.sleep(0.12)

    (HERE / "geometry.json").write_text(
        json.dumps(geo, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    lines = ["var GEOM = {"]
    items = list(geo.items())
    for i, (k, v) in enumerate(items):
        lines.append("  " + json.dumps(k) + ":" +
                     json.dumps(v, separators=(",", ":")) +
                     ("," if i < len(items) - 1 else ""))
    lines.append("};")
    (HERE / "geometry.js").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"→ geometry.js / geometry.json（失败回退直线 {failures} 条）")


# ---------- 本地地图资源 ----------

def _download(url: str, dest: Path, tries=3):
    if dest.exists() and dest.stat().st_size > 0:
        return True
    dest.parent.mkdir(parents=True, exist_ok=True)
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = resp.read()
            if len(data) < 100:
                raise RuntimeError(f"too small: {len(data)}")
            dest.write_bytes(data)
            return True
        except Exception as exc:
            last = exc
            time.sleep(0.8 * (i + 1))
    print("  下载失败", dest, type(last).__name__)
    return False


def download_assets(routes):
    leaflet = HERE / "leaflet"
    base = "https://unpkg.com/leaflet@1.9.4/dist/"
    for fn in ("leaflet.js", "leaflet.css"):
        _download(base + fn, leaflet / fn)
    for fn in ("layers.png", "layers-2x.png", "marker-icon.png",
               "marker-icon-2x.png", "marker-shadow.png"):
        _download(base + "images/" + fn, leaflet / "images" / fn)

    # 瓦片范围：所有路线点 + 0.02° 余量，转 GCJ02 后按 xyz 取图
    lats = [p[0] for r in routes for p in r["coords"]]
    lons = [p[1] for r in routes for p in r["coords"]]
    lat_lo, lat_hi = min(lats) - 0.02, max(lats) + 0.02
    lon_lo, lon_hi = min(lons) - 0.02, max(lons) + 0.02
    gc = [_wgs84_to_gcj02(lon_lo, lat_lo), _wgs84_to_gcj02(lon_hi, lat_hi)]
    gx = [p[0] for p in gc]
    gy = [p[1] for p in gc]
    total, ok = 0, 0
    for z in (10, 11, 12, 13, 14, 15):
        x0, y0 = _tile_xy(min(gx), min(gy), z)
        x1, y1 = _tile_xy(max(gx), max(gy), z)
        xa, xb = sorted((x0, x1))
        ya, yb = sorted((y0, y1))
        for x in range(max(0, xa - 1), xb + 2):
            for y in range(max(0, ya - 1), yb + 2):
                total += 1
                s = 1 + ((x + y) % 4)
                url = (f"https://webrd0{s}.is.autonavi.com/appmaptile"
                       f"?lang=zh_cn&size=1&scale=1&style=7&x={x}&y={y}&z={z}")
                if _download(url, HERE / "tiles" / str(z) / str(x) / f"{y}.png", tries=2):
                    ok += 1
    print(f"本地瓦片 {ok}/{total}")
    (HERE / "tiles").mkdir(parents=True, exist_ok=True)
    (HERE / "tiles" / "meta.json").write_text(json.dumps({
        "source": "高德地图 / Amap", "levels": [10, 11, 12, 13, 14, 15],
        "bbox_wgs84": [lon_lo, lat_lo, lon_hi, lat_hi],
    }, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    print("加载", SKEL)
    g = load_graph(SKEL)
    print(g.stats())
    home = min(g.nodes, key=lambda n: haversine(
        g.home[0], g.home[1], g.nodes[n][0], g.nodes[n][1]))
    print("home node:", home, g.nodes[home])

    pool = collect_pool(g, home)
    routes = generate_routes(g, home, pool)
    write_data(routes, g)
    fetch_geometry(g)
    download_assets(routes)
    print("完成。打开 index.html 查看。")


if __name__ == "__main__":
    main()

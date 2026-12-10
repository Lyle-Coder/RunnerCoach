"""路线规划命令行：共享路网池 + 任意起点 + GPX 导出。

    python routekit.py stats
    python routekit.py plan --start 34.13,108.83 --km 30 --asc 200 --out out.gpx
    python routekit.py plan --start 34.02,108.86 --km 20          # 任意起点
    python routekit.py import --user u2 --days 30                 # 从本地库补进池子
    python routekit.py import-gpx --user u2 a.gpx b.gpx

为什么要有这一层：算法脚本（planner/familiar）是拿「一条路线」做实验的，
这里负责把它们拼成「一次可用的请求」——取图 → 定起点 → 选形态 → 出 GPX。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from graph import haversine  # noqa: E402
from planner import dijkstra  # noqa: E402
from pool import Pool  # noqa: E402

ROOT = HERE.parent.parent
POOL_DIR = ROOT / "data" / "routes"


# ---------------------------------------------------------------- 起点

def parse_start(g, spec: str):
    """`home` / `34.13,108.83` / `子午峪口` 都接受，返回最近节点。"""
    if spec in ("home", "", None):
        lat, lon = g.home
    elif "," in spec:
        lat, lon = (float(x) for x in spec.split(",", 1))
    else:
        raise SystemExit(f"起点写法不对：{spec}（用 home 或 纬度,经度）")
    node = min(g.nodes, key=lambda n: haversine(lat, lon, g.nodes[n][0], g.nodes[n][1]))
    off = haversine(lat, lon, g.nodes[node][0], g.nodes[node][1])
    return node, off


# ---------------------------------------------------------------- 规划

def plan_route(g, start_node, target_km: float, target_asc: float | None = None):
    from familiar import pick_plan

    dist, prev = dijkstra(g, start_node)
    laps, kind, total, rho = pick_plan(
        g, start_node, dist, prev, target_km * 1000.0, want_loop=True)
    return laps, kind, total, rho


# ---------------------------------------------------------------- GPX

def to_gpx(route: dict, name: str, cps: list[dict]) -> str:
    """路线 + CP 航点。坐标本来就是 WGS84，不用反偏。"""
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<gpx version="1.1" creator="RunnerCoach 路线规划"',
           '     xmlns="http://www.topografix.com/GPX/1/1">',
           f'  <metadata><name>{name}</name>'
           f'<time>{time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}</time>'
           f'</metadata>']
    for c in cps:
        out.append(f'  <wpt lat="{c["lat"]:.6f}" lon="{c["lon"]:.6f}">')
        out.append(f'    <name>{c["name"]}</name>')
        out.append(f'    <desc>{c["km"]:.1f} km · 累计爬升 {c["asc"]} m</desc>')
        out.append('  </wpt>')
    # 高程已经是 DEM 实测值（见 `apply_dem`），不再需要平移。留一个兜底：
    # 旧调用方传进来的示意剖面可能落到负海拔，手表会照抄这个数。
    elev = route.get("elev") or []
    low = min(elev) if elev else 0.0
    lift = (350.0 - low) if low < 350.0 else 0.0
    out.append(f'  <trk><name>{name}</name><type>running</type>')
    for lap in route["laps"]:
        s, e = lap["start"], lap["end"]
        out.append('    <trkseg>')
        for i in range(s, e + 1):
            lat, lon = route["coords"][i]
            ele = (elev[i] if i < len(elev) else 0.0) + lift
            out.append(f'      <trkpt lat="{lat:.6f}" lon="{lon:.6f}">'
                       f'<ele>{ele:.1f}</ele></trkpt>')
        out.append('    </trkseg>')
    out.append('  </trk>')
    out.append('</gpx>')
    return "\n".join(out)


def apply_dem(route: dict) -> dict:
    """用 DEM 逐点采样替换示意高程，并据此重算累计爬升。

    为什么必须替换：`make_route` 的 elev 是「边爬升累加」的示意值，一条
    30 km 的平路环能累出 292 m，但把它导成 GPX 再解析只剩 34 m —— 因为
    示意剖面没有真实地形，解析器按坡度一过滤就抹平了。规划页和手表必须
    用同一套数，否则用户第一眼就会发现两个数字打架。
    """
    from dem import DEM, ascent_of

    coords = route.get("coords") or []
    if not coords:
        return route
    dem = DEM()
    ele, miss = [], 0
    for lat, lon in coords:
        h = dem.height(lat, lon)
        if h is None:
            miss += 1
            h = ele[-1] if ele else 400.0
        ele.append(round(h, 1))
    route["elev"] = ele
    # 逐段算，总和取各段之和：否则「总计」和下面每段的数字对不上，
    # 用户一眼就看出矛盾。smooth=2 是 250 m 窗口，再大就把真实的塬坡抹平
    # （实测 smooth=3 时 30 km 的平路环只剩 11 m）。
    total_up = total_down = 0.0
    for lap in route.get("laps") or []:
        seg = ele[lap["start"]:lap["end"] + 1]
        up, down = ascent_of(seg, smooth=2, min_gain=0.8)
        lap["ascent_m"] = round(up)
        total_up += up
        total_down += down
    route["ascent_m"] = round(total_up)
    route["descent_m"] = round(total_down)
    route["dem_miss"] = miss
    return route


def make_cps(route: dict, every_km: float = 10.0) -> list[dict]:
    """每 10 km 落一个 CP，另加分段的转弯点。

    只按分段落 CP 的话，30 km 单环就只有起终点两个航点，手表上等于没有
    补给提醒；按里程插值更接近越野的实际用法。
    """
    total = route["distance_km"]
    marks = set()
    km = every_km
    while km < total - 1.0:
        marks.add(round(km, 1))
        km += every_km
    marks.add(round(total, 1))

    coords, n = route["coords"], len(route["coords"])
    # 里程 -> 下标：按里程占全程比例取（coords 是等距采样的，够用）
    cps = [{"name": "起点 0.0km", "km": 0.0, "asc": 0,
            "lat": coords[0][0], "lon": coords[0][1]}]
    for idx, m in enumerate(sorted(marks)):
        i = min(n - 1, int(m / max(1e-6, total) * (n - 1)))
        lat, lon = coords[i]
        label = "终点" if abs(m - total) < 0.2 else f"CP{idx + 1}"
        cps.append({"name": f"{label} {m:.1f}km", "km": m,
                    "asc": round(route["ascent_m"] * m / max(1e-6, total)),
                    "lat": lat, "lon": lon})
    return cps


# ---------------------------------------------------------------- 命令

def cmd_stats(args):
    p = Pool(POOL_DIR)
    p.load()
    print(json.dumps(p.stats(), ensure_ascii=False, indent=1))
    print("\n版本", p.meta.get("version"), "· 更新", p.meta.get("updated"))
    return 0


def cmd_plan(args):
    from visualize import make_route

    p = Pool(POOL_DIR)
    g = p.load()
    g.me = args.user
    node, off = parse_start(g, args.start)
    lat, lon = g.nodes[node]
    print(f"起点 {lat:.5f},{lon:.5f}（吸附偏差 {off:.0f} m）")

    t0 = time.time()
    laps, kind, total, rho = plan_route(g, node, args.km, args.asc)
    if not laps:
        print("这个起点附近找不到合适的路线"); return 2
    used = set(k for x in laps for k in x.edges)
    r = make_route(g, node, args.km, laps, total, used, rho, kind, set())
    r = apply_dem(r)
    print(f"→ {r['distance_km']:.2f} km · 爬升 {r['ascent_m']} m · "
          f"{'闭环' if kind == 'familiar_loop' else f'{len(laps)} 段折返'} · "
          f"ρ={rho:.2f}  ({time.time()-t0:.1f}s)")
    for k, lap in enumerate(r["laps"], 1):
        print(f"   段{k}  {lap['distance_km']:6.2f} km  +{lap['ascent_m']:4d} m")
    # 安全口径要在输出里直说：用户最关心的就是「有没有把我带上国道」
    # 四类必须互斥，否则「熟路」会把主干道也算进去，出现负数
    main_km = own_km = other_km = ext_km = 0.0
    for k in used:
        e = g.edges[k]
        d = e.length_m / 1000.0
        if getattr(e, "road_class", "") == "main":
            main_km += d
        elif not e.owners:
            ext_km += d
        elif args.user in e.owners:
            own_km += d
        else:
            other_km += d
    print(f"   熟路 {own_km:.1f} · 他人 {other_km:.1f} · 外部 {ext_km:.1f}"
          f" · 主干道 {main_km:.1f} km")
    if main_km > 0.05:
        names = {}
        f = POOL_DIR / "mainroads_edges.json"
        if f.exists():
            names = json.loads(f.read_text(encoding="utf-8"))
        road_km: dict[str, float] = {}
        for k in used:
            e = g.edges[k]
            if getattr(e, "road_class", "") != "main":
                continue
            nm = names.get(f"{k[0][0]},{k[0][1]}|{k[1][0]},{k[1][1]}", "未命名")
            road_km[nm] = road_km.get(nm, 0.0) + e.length_m / 1000.0
        top = sorted(road_km.items(), key=lambda x: -x[1])[:3]
        print("   其中 " + " · ".join(f"{n} {v:.1f}km" for n, v in top))

    cps = make_cps(r)
    tag = f"{args.start.replace(',', '-')}-{args.km:g}km"
    gpx_path = Path(args.out) if args.out else (ROOT / "data" / "routes" / f"route-{tag}.gpx")
    gpx_path.parent.mkdir(parents=True, exist_ok=True)
    gpx_path.write_text(to_gpx(r, f"RunnerCoach {args.km:g}km", cps), encoding="utf-8")
    print("→", gpx_path)
    if args.json:
        Path(args.json).write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8")
    return 0


def cmd_import(args):
    """从本地 garmin.db 把最近的活动并进池子（增量）。"""
    import sqlite3

    p = Pool(POOL_DIR)
    g = p.load()
    db = ROOT / "data" / "garmin.db"
    if not db.exists():
        print("没有本地活动库"); return 2
    c = sqlite3.connect(str(db))
    rows = c.execute(
        "select a.activity_id, a.date, d.payload from activities a "
        "join activity_detail d on a.activity_id = d.activity_id "
        "order by a.date desc limit ?", (args.days * 3,)).fetchall()
    n = 0
    for aid, date, payload in rows:
        try:
            d = json.loads(payload)
        except Exception:
            continue
        route = d.get("route") or {}
        lat, lon, ele = route.get("lat"), route.get("lon"), route.get("ele")
        if not lat or not lon or len(lat) < 50:
            continue
        pts = [(la, lo, (ele[i] if ele and i < len(ele) else None))
               for i, (la, lo) in enumerate(zip(lat, lon))]
        st = p.merge(args.user, pts, src="gpx")
        n += 1
        if n <= 5 or n % 20 == 0:
            print(f"  {date} {aid}  +{st.new_edges} 边 / 重复 {st.dup_edges}")
        if n >= args.days:
            break
    p.save(note=f"import {n} activities by {args.user}")
    print(f"并入 {n} 条，池子现在 {len(g.edges)} 边")
    return 0


def cmd_import_gpx(args):
    from gpx_import import _features, _chains

    p = Pool(POOL_DIR)
    g = p.load()
    total = 0
    for raw in args.files:
        path = Path(raw)
        nf = 0
        for name, pts in _features(path):
            nf += 1
            for ch in _chains(pts):
                st = p.merge(args.user, ch, src="ext", claim=False)
                total += st.new_edges
        print(f"  {path.name}: {nf} 条线")
    p.save(note=f"import-gpx {len(args.files)} files by {args.user}")
    print(f"新增 {total} 边，池子现在 {len(g.edges)} 边")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="RunnerCoach 路线规划")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("stats", help="看共享路网的规模与贡献")
    s.set_defaults(func=cmd_stats)

    s = sub.add_parser("plan", help="规划一条路线并导出 GPX")
    s.add_argument("--user", default="me", help="以谁的身份检索（影响熟路优先级）")
    s.add_argument("--start", default="home", help="home 或 纬度,经度")
    s.add_argument("--km", type=float, default=30.0)
    s.add_argument("--asc", type=float, default=None, help="目标爬升（暂作提示）")
    s.add_argument("--out", default="")
    s.add_argument("--json", default="", help="另存一份路线 JSON")
    s.set_defaults(func=cmd_plan)

    s = sub.add_parser("import", help="从本地活动库增量并入")
    s.add_argument("--user", default="me")
    s.add_argument("--days", type=int, default=30)
    s.set_defaults(func=cmd_import)

    s = sub.add_parser("import-gpx", help="导入外部 GPX 文件")
    s.add_argument("--user", default="me")
    s.add_argument("files", nargs="+")
    s.set_defaults(func=cmd_import_gpx)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

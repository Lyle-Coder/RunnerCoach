# -*- coding: utf-8 -*-
"""路线出口：DEM 校正、CP 航点、GPX。

为什么出口要单独一层
--------------------
「规划页上的爬升」和「手表读到的爬升」必须是同一个数。以前规划页用的是
边爬升累加的示意剖面，导成 GPX 再解析只剩三分之一——用户第一眼就会发现
两个数字打架。所以出图前统一走一次 `apply_dem`：沿路线逐点采 DEM，
再据此重算每段和总爬升，页面和 GPX 都用这一份。

GPX 里坐标系是 WGS-84（轨迹本来就是），不需要反偏。
"""
from __future__ import annotations

import time
from pathlib import Path

from .dem import DEM, ascent_of


def apply_dem(route: dict, dem: DEM | None = None) -> dict:
    """用 DEM 逐点采样替换示意高程，并据此重算累计爬升（逐段算再求和）。"""
    coords = route.get("coords") or []
    if not coords:
        return route
    dem = dem or DEM()
    if not dem.available:
        # 没有 PIL 就没法解 Terrarium 瓦片。此时**保留按边的累加值**——
        # 那些边的 ascent 已经是 DEM 校正过的（recalc_dem.py），只是剖面
        # 拿不到逐点海拔。总比把爬升清零好。
        route["dem_error"] = "没有 PIL，剖面用路段累加值"
        return route
    ele, miss = [], 0
    for lat, lon in coords:
        h = dem.height(lat, lon)
        if h is None:
            miss += 1
            h = ele[-1] if ele else 400.0
        ele.append(round(h, 1))
    route["elev"] = ele
    # 逐段算、总和取各段之和：否则「总计」和下面每段的数字对不上。
    # smooth=2 是 250 m 窗口，再大就把真实的塬坡抹平（实测 smooth=3 时
    # 30 km 的平路环只剩 11 m）。
    total_up = total_down = 0.0
    for lap in route.get("laps") or []:
        seg = ele[lap["start"]:lap["end"] + 1]
        up, down = ascent_of(seg, smooth=2, min_gain=0.8)
        lap["ascent_m"] = round(up)
        total_up += up
        total_down += down
    if not route.get("laps"):                    # 没有分段信息时退回整条算
        total_up, total_down = ascent_of(ele, smooth=2, min_gain=0.8)
    route["ascent_m"] = round(total_up)
    route["descent_m"] = round(total_down)
    route["dem_miss"] = miss
    return route


def make_cps(route: dict, every_km: float = 10.0) -> list[dict]:
    """每 10 km 落一个 CP。

    只按分段落 CP 的话，30 km 单环只有起终点两个航点，手表上等于没有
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


def to_gpx(route: dict, name: str, cps: list[dict]) -> str:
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
    # DEM 采样理论上是真海拔；留一个兜底，免得旧调用方传进示意剖面时
    # 手表显示负海拔（子午峪那条曾压到 -109 m）。
    elev = route.get("elev") or []
    low = min(elev) if elev else 0.0
    lift = (350.0 - low) if low < 350.0 else 0.0
    out.append(f'  <trk><name>{name}</name><type>running</type>')
    for lap in route["laps"]:
        out.append('    <trkseg>')
        for i in range(lap["start"], lap["end"] + 1):
            lat, lon = route["coords"][i]
            ele = (elev[i] if i < len(elev) else 0.0) + lift
            out.append(f'      <trkpt lat="{lat:.6f}" lon="{lon:.6f}">'
                       f'<ele>{ele:.1f}</ele></trkpt>')
        out.append('    </trkseg>')
    out.append('  </trk>')
    out.append('</gpx>')
    return "\n".join(out)


def write_gpx(route: dict, name: str, cps: list[dict], out_dir: Path,
              token: str) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{token}.gpx"
    path.write_text(to_gpx(route, name, cps), encoding="utf-8")
    return path

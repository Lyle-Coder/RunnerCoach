# -*- coding: utf-8 -*-
"""由 DataV GeoAtlas 全国省级边界生成 garmin_cn/chinamap.py。

年报一图流要画「全国版图 + 点亮今年跑过的省份」：边界不能太细（会撑大海报
HTML），也不能太粗（省形会糊成块）。这里用 Douglas-Peucker 抽稀到 0.12°
（约 13 km，海报上不到 0.3 逻辑像素），再把坐标量化到 0.01° 做 delta + varint
+ base64，把 34 个省级行政区压缩成几 KB 内嵌进代码包（不依赖网络、不引用在线
瓦片，海报 HTML 里只有 path）。

数据源：阿里云 DataV GeoAtlas 全国省级边界（高德底图口径，
https://geo.datav.aliyun.com/areas_v3/bound/100000_full.json），含台湾省、
香港、澳门与南海诸岛九段线（adcode 100000_JD），要素完整。

用法：
    python tools/build_chinamap.py [--src tmp/china_full.json] [--tol 0.12]
"""
from __future__ import annotations

import argparse
import base64
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "garmin_cn" / "chinamap.py"
URL = "https://geo.datav.aliyun.com/areas_v3/bound/100000_full.json"

# 短名（一图流里写「跑过 陕西 · 甘肃 · 北京」）与全名的对应后缀
_SUF = ("维吾尔自治区", "壮族自治区", "回族自治区", "自治区", "特别行政区", "省", "市")
# 小岛面积阈值（平方度）：小于 0.06 的岛不进主图（约 740 km²）
AREA_MIN = 0.06
# 南海诸岛主图裁切线：纬度低于它的一律归入右下角插图
SOUTH_LAT = 17.5


def short_name(name: str) -> str:
    for s in _SUF:
        if name.endswith(s):
            return name[: -len(s)]
    return name


def rings_of(feat: dict) -> list[list[tuple[float, float]]]:
    g = feat["geometry"]
    polys = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
    out = []
    for p in polys:
        for ring in p:
            rr = [(float(x), float(y)) for x, y in ring]
            # 数据里有环首尾重复两次的，去掉所有重复的闭合点
            while len(rr) > 3 and abs(rr[0][0] - rr[-1][0]) < 1e-9 \
                    and abs(rr[0][1] - rr[-1][1]) < 1e-9:
                rr = rr[:-1]
            if len(rr) >= 3:
                out.append(rr)
    return out


def area(r: list[tuple[float, float]]) -> float:
    s = 0.0
    for (x1, y1), (x2, y2) in zip(r, r[1:] + r[:1]):
        s += x1 * y2 - x2 * y1
    return abs(s) / 2.0


def dp(pts: list[tuple[float, float]], tol: float) -> list[tuple[float, float]]:
    """Douglas-Peucker（x 按环的平均纬度乘 cos，保住东西向比例）。"""
    if len(pts) <= 2 or tol <= 0:
        return pts
    k = math.cos(math.radians(sum(p[1] for p in pts) / len(pts)))
    P = [(p[0] * k, p[1]) for p in pts]
    keep = [False] * len(P)
    keep[0] = keep[-1] = True
    stack = [(0, len(P) - 1)]
    while stack:
        a, b = stack.pop()
        if b <= a + 1:
            continue
        ax, ay = P[a]
        bx, by = P[b]
        dx, dy = bx - ax, by - ay
        L = math.hypot(dx, dy) or 1e-12
        imax, dmax = -1, 0.0
        for i in range(a + 1, b):
            px, py = P[i]
            dist = abs((px - ax) * dy - (py - ay) * dx) / L
            if dist > dmax:
                dmax, imax = dist, i
        if dmax > tol:
            keep[imax] = True
            stack.append((a, imax))
            stack.append((imax, b))
    return [pts[i] for i in range(len(pts)) if keep[i]]


def _uv(n: int) -> bytearray:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return out


def _sv(n: int) -> bytearray:
    """zigzag 有符号整数。"""
    return _uv((n << 1) ^ (n >> 31))


def enc_rings(rings: list[list[tuple[float, float]]]) -> str:
    buf = bytearray()
    buf += _uv(len(rings))
    for r in rings:
        buf += _uv(len(r))
        px = py = 0
        first = True
        for x, y in r:
            ix, iy = int(round(x * 100)), int(round(y * 100))
            if first:
                buf += _sv(ix) + _sv(iy)
                first = False
            else:
                buf += _sv(ix - px) + _sv(iy - py)
            px, py = ix, iy
    return base64.b64encode(bytes(buf)).decode("ascii")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=str(ROOT / "tmp" / "china_full.json"))
    ap.add_argument("--tol", type=float, default=0.12)
    args = ap.parse_args()
    data = json.loads(Path(args.src).read_text(encoding="utf-8"))
    feats = data["features"]

    provs: list[tuple[str, str, str]] = []      # (short, full, enc)
    south: list[tuple[float, float]] = []       # 南海诸岛小岛质心（插图点阵）
    dash: list[list[tuple[float, float]]] = []
    for f in feats:
        props = f["properties"]
        nm = str(props.get("name") or "")
        if props.get("adcode") == "100000_JD":
            # 九段线在源数据里是十条极细的多边形环；插图上不到 0.2 px 宽，
            # 填充会缩成一个点。每段取相距最远的两点，当线段描出来。
            for r in rings_of(f):
                best = (0.0, None, None)
                for i in range(len(r)):
                    for j in range(i + 1, len(r)):
                        dx = r[i][0] - r[j][0]
                        dy = r[i][1] - r[j][1]
                        dd = dx * dx + dy * dy
                        if dd > best[0]:
                            best = (dd, r[i], r[j])
                if best[1] is not None:
                    dash.append([best[1], best[2]])
            continue
        if not nm:
            continue
        rings = []
        cand = []
        for r in rings_of(f):
            a = area(r)
            ys = [p[1] for p in r]
            if max(ys) < SOUTH_LAT:
                # 南海诸岛：插图里点一下就行
                cx = sum(p[0] for p in r) / len(r)
                cy = sum(ys) / len(r)
                south.append((round(cx, 2), round(cy, 2)))
                continue
            cand.append((a, r))
        # 每省至少留最大的那一块（澳门/香港这种小面积也要有，否则版图缺一块）；
        # 其余小岛小于阈值才丢
        cand.sort(key=lambda t: -t[0])
        for k, (a, r) in enumerate(cand):
            if k > 0 and a < AREA_MIN:
                continue
            q = dp(r, args.tol)
            if len(q) < 3:
                q = r          # 澳门这种极小区域会被抽没，保留原环
            if len(q) >= 3:
                rings.append(q)
        if rings:
            provs.append((short_name(nm), nm, enc_rings(rings)))

    lines = []
    lines.append("# -*- coding: utf-8 -*-")
    lines.append('"""中国省级版图（简化边界）：年报一图流画「跑过哪些省份」用。')
    lines.append("")
    lines.append("由 tools/build_chinamap.py 从阿里云 DataV GeoAtlas 全国省级边界生成，")
    lines.append("不要手改。数据来源：DataV GeoAtlas 100000_full（高德底图口径，含台湾省、")
    lines.append("香港、澳门与南海诸岛九段线）；Douglas-Peucker %.2f°，量化 0.01°，" % args.tol)
    lines.append("delta + varint + base64 存储。只做版图轮廓与点亮，不做导航/量距。")
    lines.append('"""')
    lines.append("from __future__ import annotations")
    lines.append("")
    lines.append("import base64")
    lines.append("")
    lines.append('SOURCE = "DataV GeoAtlas 100000_full"')
    lines.append("TOLERANCE_DEG = %.2f" % args.tol)
    lines.append("")
    lines.append("# 短名，按行政区划码顺序（34 个省级行政区）")
    lines.append("ORDER = [")
    row = []
    for s, _, _ in provs:
        row.append('"%s"' % s)
        if len(row) == 8:
            lines.append("    " + ", ".join(row) + ",")
            row = []
    if row:
        lines.append("    " + ", ".join(row) + ",")
    lines.append("]")
    lines.append("")
    lines.append("# 每个省级行政区的多边形环（含离岛多个环）")
    lines.append("ENC = {")
    for s, full, enc in provs:
        lines.append('    "%s": "%s",' % (s, enc))
    lines.append("}")
    lines.append("")
    lines.append("# 南海诸岛九段线（开放折线）")
    lines.append('DASH = "%s"' % enc_rings(dash))
    lines.append("")
    lines.append("# 南海诸岛小岛位置（插图里的点）：(lon, lat)")
    lines.append("SOUTH_DOTS = [")
    row = []
    for x, y in sorted(set(south)):
        row.append("(%.2f, %.2f)" % (x, y))
        if len(row) == 6:
            lines.append("    " + ", ".join(row) + ",")
            row = []
    if row:
        lines.append("    " + ", ".join(row) + ",")
    lines.append("]")
    lines.append("")
    lines.append(_REST)
    OUT.write_text("\n".join(lines), encoding="utf-8")
    npts = sum(1 for _ in provs)
    print("chinamap.py: %d provinces, dash %d segs, south dots %d, %d bytes"
          % (npts, len(dash), len(set(south)), OUT.stat().st_size))


_REST = r'''
def _uv(buf: bytes, i: int) -> tuple[int, int]:
    """读一个无符号 varint，返回 (值, 新下标)。"""
    n = 0
    shift = 0
    while True:
        b = buf[i]
        i += 1
        n |= (b & 0x7F) << shift
        if not b & 0x80:
            return n, i
        shift += 7


def _sv(buf: bytes, i: int) -> tuple[int, int]:
    n, i = _uv(buf, i)
    return (n >> 1) ^ -(n & 1), i


def _decode(s: str) -> list[list[tuple[float, float]]]:
    """解 base64 折线组：环数 → 每环点数 + 首点绝对、后续 delta（0.01°）。"""
    buf = base64.b64decode(s)
    i = 0
    nr, i = _uv(buf, i)
    out = []
    for _ in range(nr):
        np_, i = _uv(buf, i)
        ring = []
        x = y = 0
        for _j in range(np_):
            dx, i = _sv(buf, i)
            dy, i = _sv(buf, i)
            x += dx
            y += dy
            ring.append((x / 100.0, y / 100.0))
        out.append(ring)
    return out


_CACHE: dict[str, list[list[tuple[float, float]]]] | None = None
_BBOX: dict[str, list[tuple[float, float, float, float]]] | None = None


def polygons() -> dict[str, list[list[tuple[float, float]]]]:
    """{短名: [[(lon, lat), ...], ...]}，首次调用解码后缓存。"""
    global _CACHE
    if _CACHE is None:
        _CACHE = {k: _decode(v) for k, v in ENC.items()}
    return _CACHE


def nine_dash() -> list[list[tuple[float, float]]]:
    return _decode(DASH)


def _pip(x: float, y: float, ring: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / (yj - yi) + xi):
            inside = not inside
        j = i
    return inside


def province_of(lat: float, lon: float) -> str:
    """坐标落在哪个省级行政区（短名）；不在陆地上返回空串。

    只按简化后的省界判定（0.12°），城市里跑步离省界通常几十公里，边界误差不影响。
    """
    global _BBOX
    polys = polygons()
    if _BBOX is None:
        _BBOX = {}
        for k, rings in polys.items():
            _BBOX[k] = [(min(p[0] for p in r), min(p[1] for p in r),
                         max(p[0] for p in r), max(p[1] for p in r)) for r in rings]
    for k in ORDER:
        for (x0, y0, x1, y1), ring in zip(_BBOX.get(k, []), polys.get(k, [])):
            if x0 <= lon <= x1 and y0 <= lat <= y1 and _pip(lon, lat, ring):
                return k
    return ""
'''.strip()

if __name__ == "__main__":
    main()

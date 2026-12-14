# -*- coding: utf-8 -*-
"""路线规划页：给起点和距离，出一条「能真的去跑」的路线。

为什么不是地图拖点
------------------
拖点要一个前端框架 + 瓦片服务，而这一页在 App 的 WebView 里也要能开
（那里的省流代理会掐掉图片子资源）。所以地图是**服务端画好的 SVG**：
底图用高德的静态图接口（`basemap`，和活动图同一套取景），上面叠分段折线；
没配 Key 或取图失败就退化成纯线稿——形状仍然在，只是没有路网。

三种部署共用这一份
------------------
服务器网页版、本地脚本、Android App 都调 `routing.client.plan()`，
由它决定走常驻进程、本机引擎还是云端。页面不知道也不关心谁在算。
"""
from __future__ import annotations

import base64
import json

from . import basemap as BM
from .routing import prefs
from .ui import esc, page

# 代码包是覆盖式的：老包里可能只有这一页、没有 `routing/` 子包（2026-12-11
# 真机上就是这么炸的——页面能打开、一算路线就 ModuleNotFoundError）。
# 这里兜住：缺引擎时页面照样能开，只说「这一版还没有路线引擎」。
try:
    from .routing import client
except Exception:                 # noqa: BLE001
    client = None

MAP_W, MAP_H = 720, 400
PROF_H = 132
PALETTE = ("#4C9AFF", "#F97362", "#54D6A0", "#C2A8FF", "#F5B44C", "#58C7D6")
PRESETS = (5, 10, 15, 21.1, 30, 42.2, 50, 70)

CSS = """
.rt-status{display:flex;flex-wrap:wrap;gap:8px;align-items:center;
  font-size:12px;color:var(--muted);margin:0 0 12px}
.rt-form{display:grid;grid-template-columns:1fr 1fr 1fr;gap:10px;align-items:end}
.rt-form label{display:block;font-size:11px;letter-spacing:.6px;color:var(--faint);
  margin:0 0 4px}
.rt-form input{width:100%;box-sizing:border-box;min-height:42px;padding:0 10px;
  border-radius:10px;border:1px solid var(--line-strong);background:var(--surface-2);
  color:var(--ink);font-size:14px;font-variant-numeric:tabular-nums}
.rt-form .rt-go{grid-column:1/-1}
/* 爬升两个参数（目标/上限）单独占一整行：并排两个输入在窄屏才放得下，
   挤在 1/3 格里每个都只剩 50 px，没法填。 */
.rt-form .rt-asc{grid-column:1/-1}
.rt-asc input{flex:1 1 0;min-width:0}
.rt-chips{display:flex;flex-wrap:wrap;gap:8px;margin:10px 0 0}
.rt-chips a{padding:7px 12px;border-radius:999px;border:1px solid var(--line-strong);
  color:var(--ink-3);text-decoration:none;font-size:13px;
  font-variant-numeric:tabular-nums}
.rt-chips a.on{border-color:var(--line-brand);color:var(--brand-ink);
  background:var(--brand-soft);font-weight:600}
.rt-hero{display:grid;grid-template-columns:auto repeat(4,minmax(64px,1fr));
  gap:10px 14px;align-items:end;padding:14px 16px;border-radius:14px;
  background:var(--surface-2);border:1px solid var(--line);margin:0 0 12px}
.rt-hero .big{font-size:30px;font-weight:700;letter-spacing:-.5px;
  font-variant-numeric:tabular-nums}
.rt-hero .unit{font-size:12px;color:var(--faint);margin-left:2px}
.rt-hero .side{display:flex;flex-direction:column;gap:2px}
.rt-hero .side b{font-size:15px;font-variant-numeric:tabular-nums}
.rt-hero .side span{font-size:11px;color:var(--faint)}
.rt-map{width:100%;height:auto;aspect-ratio:720/400;border-radius:14px;display:block;
  background-color:#0E1621;border:1px solid var(--line)}
.rt-prof{width:100%;height:auto;display:block;margin-top:10px}
.rt-usage{display:flex;height:8px;border-radius:6px;overflow:hidden;
  margin:10px 0 6px;background:var(--surface-3,#1b2430)}
.rt-usage i{display:block;height:100%}
.rt-legend{display:flex;flex-wrap:wrap;gap:12px;font-size:11.5px;color:var(--muted)}
.rt-legend i{display:inline-block;width:8px;height:8px;border-radius:2px;
  margin-right:4px;vertical-align:middle}
.rt-table{width:100%;border-collapse:collapse;font-size:12.5px;
  table-layout:fixed;font-variant-numeric:tabular-nums}
.rt-table th:first-child,.rt-table td:first-child{width:52%}
.rt-table th:not(:first-child),.rt-table td:not(:first-child){width:24%}
.rt-table th,.rt-table td{overflow:hidden;text-overflow:ellipsis;
  white-space:nowrap}
.rt-table th{text-align:left;font-weight:600;color:var(--faint);font-size:11px;
  padding:0 0 6px;border-bottom:1px solid var(--line)}
.rt-table td{padding:7px 0;border-bottom:1px solid var(--line);color:var(--ink-3)}
.rt-table td b{color:var(--ink)}
.rt-table .r{text-align:right}
.rt-sw{display:inline-block;width:8px;height:8px;border-radius:2px;margin-right:7px;
  vertical-align:middle}
.rt-warn{display:flex;gap:8px;align-items:flex-start;font-size:12.5px;
  line-height:1.6;color:var(--warn);background:var(--warn-soft,#2a2113);
  border:1px solid var(--warn-line,#4a3a1a);border-radius:12px;padding:10px 12px;
  margin:10px 0 0}
.rt-empty{color:var(--muted);font-size:13px;line-height:1.7;padding:14px 0}
.rt-go-out{display:block;text-decoration:none;margin:10px 0 0;padding:12px 14px;
  border-radius:12px;background:var(--brand-soft,#16273f);
  border:1px solid var(--line-brand,#2f4a6d);color:var(--ink-3);font-size:13px;
  line-height:1.6}
.rt-go-out b{color:var(--brand-ink,#7fb2ff)}
.rt-hint{font-size:12px;color:var(--muted);margin:8px 0 0;min-height:16px}
.rt-inline{display:flex;gap:6px}
.rt-inline input{flex:1;min-width:0}
.rt-mini{flex:0 0 auto;min-height:42px;padding:0 12px;font-size:13px}
.rt-check{display:flex;align-items:center;gap:8px;font-size:12.5px;
  color:var(--muted);margin:0 0 10px;line-height:1.4}
.rt-check input{width:16px;height:16px;min-height:0;margin:0;flex:0 0 auto;
  accent-color:var(--brand-ink)}
.rt-check label{margin:0;font-size:12.5px;letter-spacing:0;color:var(--muted)}
.rt-sel{width:100%;min-height:42px;padding:0 10px;border-radius:10px;
  border:1px solid var(--line-strong);background:var(--surface-2);
  color:var(--ink);font-size:14px;appearance:none;
  background-image:linear-gradient(45deg,transparent 50%,var(--muted) 50%),
    linear-gradient(135deg,var(--muted) 50%,transparent 50%);
  background-position:calc(100% - 18px) 19px,calc(100% - 13px) 19px;
  background-size:5px 5px,5px 5px;background-repeat:no-repeat}
.rt-home{display:flex;flex-wrap:wrap;gap:6px 10px;align-items:baseline;
  font-size:12px;color:var(--muted);margin:6px 0 0}
.rt-home a{color:var(--brand-ink);text-decoration:none}
.rt-home b{color:var(--ink-3);font-weight:600;font-variant-numeric:tabular-nums}
#rt-start{cursor:grab}
#rt-start:active{cursor:grabbing}
@media (max-width:520px){
  .rt-form{grid-template-columns:1fr 1fr}
  .rt-form>div:nth-of-type(3){grid-column:1/-1}
  .rt-form .rt-go{grid-column:1/-1}
  .rt-hero{grid-template-columns:auto 1fr}
  .rt-hero .big{font-size:26px}
}
"""


def _one(qs, key, default=""):
    v = qs.get(key)
    if isinstance(v, (list, tuple)):
        return (v[0] if v else default) or default
    return (v if v is not None else default) or default


def _num(qs, key, default=None, cap=400.0):
    raw = str(_one(qs, key, "")).strip()
    if not raw:
        return default
    try:
        v = float(raw)
    except ValueError:
        return default
    return v if 0 < v <= cap else default


# ---------------------------------------------------------------- 地图

def _inline_map(path) -> str:
    """底图 → data URI。优先转 JPEG：静态地图是照片底色，PNG 二百多 KB，
    转 JPEG(q=72) 只要几十 KB，页面体积差三倍。转不了就原样内联 PNG。
    """
    raw = path.read_bytes()
    try:
        import io

        from PIL import Image

        buf = io.BytesIO()
        im = Image.open(io.BytesIO(raw)).convert("RGB")
        # 高德的静态图按 2048 px 返回（给 2 倍屏用的），直接内联是 360 KB。
        # 画到 720 宽的画幅上再存 1080 宽就够清楚，体积只剩三分之一。
        if im.width > 1080:
            im = im.resize((1080, max(1, round(im.height * 1080 / im.width))),
                           Image.LANCZOS)
        im.save(buf, format="JPEG", quality=76, optimize=True)
        if buf.tell() < len(raw):
            return ("data:image/jpeg;base64,"
                    + base64.b64encode(buf.getvalue()).decode("ascii"))
    except Exception:            # noqa: BLE001 - 没装 PIL 或图坏了，走 PNG
        pass
    if len(raw) > 400_000:
        return f"/basemap/{path.name}"
    return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")


def _map_svg(route: dict, token: str) -> str:
    coords = route.get("coords") or []
    if len(coords) < 2:
        return ""
    W, H = MAP_W, MAP_H
    # 打车那一段也要画出来：不画就成了「起点凭空出现在山里」，
    # 用户会以为路线算错了（2026-12-11 直接问「没有绘制打车路线」）。
    legs = []
    taxi = route.get("taxi") or {}
    for key in ("out", "back"):
        lg = (taxi.get("legs") or {}).get(key)
        if lg and lg.get("from") and lg.get("to"):
            legs.append(lg)
    extra = [p for lg in legs for p in (lg["from"], lg["to"])]
    bm = None
    if BM.available():
        try:
            bm = BM.ensure(coords, W, H, ident=f"route{token}",
                           timeout=8, extra=extra or None)
        except Exception:        # noqa: BLE001 - 取图失败就退化，不该整页挂
            bm = None

    if bm:
        at, geo = BM.frame(coords, bm["meta"], W, H)
        iw, ih, s = geo["w"], geo["h"], geo["s"]
        tx, ty = geo["tx"], geo["ty"]

        def _pos(off, box, img):
            d = box - img
            if d >= -0.01:
                return 0.0
            return max(0.0, min(1.0, off / d)) * 100.0

        # **内联**，不发第二个请求：夸克/QQ/UC 的省流代理会把 `/basemap/*.png`
        # 交给自己的代理，要么请求不到源站、要么 200 也画成破图（服务端日志
        # 干干净净，页面上整块空白）。组页 11-27 已经为此改成内联。
        try:
            src = _inline_map(bm["png"])
        except OSError:
            src = f"/basemap/{bm['png'].name}"
        bg = ("background-image:linear-gradient(#0A142455,#0A142455),"
              f"url('{src}');"
              f"background-size:100% 100%,{iw * s / W * 100:.3f}% "
              f"{ih * s / H * 100:.3f}%;"
              f"background-position:0 0,{_pos(tx, W, iw * s):.3f}% "
              f"{_pos(ty, H, ih * s):.3f}%;"
              "background-repeat:no-repeat;")
    else:
        # 没有底图时，画幅要连着打车段一起框：否则虚线端点跑到画布外
        allp = coords + [[p[0], p[1]] for p in extra]
        lats = [p[0] for p in allp]
        lons = [p[1] for p in allp]
        la0, la1 = min(lats), max(lats)
        lo0, lo1 = min(lons), max(lons)
        dlat, dlon = (la1 - la0) or 1e-4, (lo1 - lo0) or 1e-4

        def at(lat, lon):
            return ((lon - lo0) / dlon * (W - 40) + 20,
                    (1 - (lat - la0) / dlat) * (H - 40) + 20)

        bg = "background-color:#0E1621;"

    # `preserveAspectRatio="none"`：底图是 CSS 背景（永远铺满元素盒），
    # 折线是 SVG 内容（默认按 viewBox 等比缩放 + 留白）。盒子比例一旦不是
    # 720:400（某些 WebView 对 `height:auto` 的算高不一样），两者就会错开——
    # 表现成「底图缩放有问题、轨迹像漂移」。强制两边同一套拉伸，永不分离。
    parts = [f'<svg class="rt-map" viewBox="0 0 {W} {H}" style="{bg}" '
             'preserveAspectRatio="none" '
             'xmlns="http://www.w3.org/2000/svg" role="img" '
             'aria-label="规划路线">']
    # 打车段（虚线）先画，压在跑步线下面：它是接驳，不是跑的路。
    # 「跑出去打车回」只有一段（终点→家），「打车去山脚」来回是同一段，画一次。
    seen_legs = set()
    for lg in legs:
        a, b = tuple(lg["from"]), tuple(lg["to"])
        if (a, b) in seen_legs or (b, a) in seen_legs:
            continue
        seen_legs.add((a, b))
        x1, y1 = at(a[0], a[1])
        x2, y2 = at(b[0], b[1])
        parts.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
                     'stroke="#0B1220" stroke-width="6" stroke-opacity=".75" '
                     'stroke-dasharray="9 7" stroke-linecap="round"/>')
        parts.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
                     'stroke="#9BACC2" stroke-width="2.6" stroke-opacity=".95" '
                     'stroke-dasharray="9 7" stroke-linecap="round"/>')
        if ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5 > 70:
            mx, my = (x1 + x2) / 2, (y1 + y2) / 2
            parts.append(f'<text x="{mx:.1f}" y="{my - 7:.1f}" text-anchor="middle" '
                         'font-size="11" fill="#C9D6E4" stroke="#0B1220" '
                         'stroke-width="3" paint-order="stroke">打车</text>')
    # 先描白边再画本色：几条线并排时本色会被对方的描边吃掉
    for i, lap in enumerate(route.get("laps") or []):
        seg = coords[lap["start"]:lap["end"] + 1]
        if len(seg) < 2:
            continue
        pts = " ".join("%.1f,%.1f" % at(p[0], p[1]) for p in seg)
        parts.append(f'<polyline points="{pts}" fill="none" stroke="#0B1220" '
                     f'stroke-width="7.5" stroke-opacity=".85" '
                     'stroke-linejoin="round" stroke-linecap="round"/>')
        parts.append(f'<polyline points="{pts}" fill="none" '
                     f'stroke="{PALETTE[i % len(PALETTE)]}" stroke-width="4.2" '
                     'stroke-linejoin="round" stroke-linecap="round"/>')
    # 起点：实心圆 + 白圈；终点与起点重合（闭环）时只画一个。
    # `id` 给前端拖拽用：拖动它就是在改起点。
    sx, sy = at(coords[0][0], coords[0][1])
    parts.append(f'<circle id="rt-start" cx="{sx:.1f}" cy="{sy:.1f}" r="8" '
                 'fill="#F0883E" stroke="#0B1220" stroke-width="2"/>')
    if route.get("kind") != "familiar_loop":
        ex, ey = at(coords[-1][0], coords[-1][1])
        parts.append(f'<circle cx="{ex:.1f}" cy="{ey:.1f}" r="5" fill="#E6EDF3" '
                     'stroke="#0B1220" stroke-width="2"/>')
    lat0, lon0 = coords[0]
    xl, _ = at(lat0, lon0 + 0.01)
    _, yh = at(lat0 + 0.01, lon0)
    anchor = [round(lat0, 6), round(lon0, 6), round(sx, 1), round(sy, 1),
              round(0.01 / max(1e-6, xl - sx), 9), round(0.01 / max(1e-6, sy - yh), 9)]
    # 必须拼进**开标签内部**：以前用 parts.insert(1, ...) 插在 `<svg …>` 结束符
    # 之后，那个属性就变成了 SVG 里的一段文本节点，`getAttribute('data-anchor')`
    # 永远是 null → 拖点那段 JS 直接 return，橙色圆点拖不动（2026-12-11 实测）。
    parts[0] = (parts[0][:-1] + ' data-anchor="%s">' % json.dumps(anchor))
    parts.append(f'<text x="{W - 10}" y="{H - 9}" text-anchor="end" '
                 'font-size="10" fill="#8FA3B8" opacity=".75">高德地图</text>')
    parts.append("</svg>")
    return "".join(parts)


# ---------------------------------------------------------------- 海拔

def _profile_svg(route: dict) -> str:
    elev = route.get("elev") or []
    if len(elev) < 3:
        return ""
    W, H = MAP_W, PROF_H
    padl, padr, padt, padb = 34, 10, 8, 16
    # 显示用的平滑：DEM 在 50 m 采样下平路会有 ±1 m 的量化锯齿，原样画出来
    # 像一条噪声带；窗口 3 点足够压掉锯齿而不动真实的坡形。
    elev = [sum(elev[max(0, i - 1):i + 2]) / len(elev[max(0, i - 1):i + 2])
            for i in range(len(elev))]
    lo, hi = min(elev), max(elev)
    span = max(30.0, hi - lo)
    n = len(elev)

    def xy(i, v):
        x = padl + i / (n - 1) * (W - padl - padr)
        y = padt + (1 - (v - lo) / span) * (H - padt - padb)
        return x, y

    line = " ".join("%.1f,%.1f" % xy(i, v) for i, v in enumerate(elev))
    area = (f"{padl:.1f},{H - padb:.1f} " + line +
            f" {W - padr:.1f},{H - padb:.1f}")
    total = route.get("distance_km") or 0
    out = [f'<svg class="rt-prof" viewBox="0 0 {W} {H}" '
           'xmlns="http://www.w3.org/2000/svg" role="img" '
           'aria-label="海拔剖面">',
           '<defs><linearGradient id="rtfill" x1="0" y1="0" x2="0" y2="1">'
           '<stop offset="0%" stop-color="#4C9AFF" stop-opacity=".38"/>'
           '<stop offset="100%" stop-color="#4C9AFF" stop-opacity=".04"/>'
           '</linearGradient></defs>',
           f'<polygon points="{area}" fill="url(#rtfill)"/>',
           f'<polyline points="{line}" fill="none" stroke="#4C9AFF" '
           'stroke-width="1.8" stroke-linejoin="round"/>']
    # 分段竖线 + 段号：多段折返时一眼看出「在哪掉头」
    base_y = H - padb
    laps = route.get("laps") or []
    for i, lap in enumerate(laps):
        if i == 0:
            continue
        x, _ = xy(lap["start"], elev[lap["start"]])
        out.append(f'<line x1="{x:.1f}" y1="{padt}" x2="{x:.1f}" y2="{base_y}" '
                   'stroke="#8FA3B8" stroke-width="1" stroke-dasharray="3 4" '
                   'opacity=".55"/>')
    out.append(f'<text x="{padl - 6}" y="{padt + 9}" text-anchor="end" '
               'font-size="10" fill="#8FA3B8">%d</text>' % round(hi))
    out.append(f'<text x="{padl - 6}" y="{base_y}" text-anchor="end" '
               'font-size="10" fill="#8FA3B8">%d</text>' % round(lo))
    out.append(f'<text x="{padl}" y="{H - 4}" font-size="10" fill="#8FA3B8">'
               '0</text>')
    out.append(f'<text x="{W - padr}" y="{H - 4}" text-anchor="end" '
               f'font-size="10" fill="#8FA3B8">{total:.1f} km</text>')
    out.append("</svg>")
    return "".join(out)


# ---------------------------------------------------------------- 结果

def _result_html(route: dict, token: str) -> str:
    total = route.get("distance_km") or 0
    asc = route.get("ascent_m") or 0
    laps = route.get("laps") or []
    kind = route.get("kind") or ""
    if kind == "familiar_loop":
        shape = "一条闭环"
    elif kind == "point_to_point":
        shape = "单程 · 打车回"
    else:
        shape = f"{len(laps)} 段折返"
    rho = route.get("rho") or 1.0
    target = route.get("target_km") or 0
    dev = (total - target) / target * 100 if target else 0
    asc_t = route.get("asc_target") or 0
    asc_cap = route.get("asc_max") or 0
    # 爬升那格：填了目标就报「差多少」，填了上限就报「上限多少」——
    # 两者语义不同，不能让只看数字的人猜。
    if asc_t:
        asc_sub = f'目标 {asc_t} m · {asc - asc_t:+d}'
    elif asc_cap:
        ok = asc <= asc_cap * 1.02
        asc_sub = (f'上限 {asc_cap} m · ' + ('达标' if ok else f'超 {asc - asc_cap:+d}'))
    else:
        asc_sub = "累计爬升"

    hero = (f'<div class="rt-hero"><div><span class="big">{total:.1f}</span>'
            f'<span class="unit">km</span></div>'
            f'<div class="side"><b>+{asc} m</b><span>{asc_sub}</span></div>'
            f'<div class="side"><b>{shape}</b><span>形态 · 目标 {target:g} km'
            f'（{dev:+.1f}%）</span></div>'
            f'<div class="side"><b>{rho:.2f}</b><span>重复度 ρ</span></div>'
            + (f'<div class="side"><b>{route.get("unique_km") or total:.1f} km</b>'
               '<span>唯一路段</span></div>' if rho > 1.01 else "")
            + '</div>')

    # 打车：单程方案是「到终点打车回」，打车去山脚是「家↔山脚两段」
    taxi = route.get("taxi") or None
    taxi_html = ""
    if taxi:
        mins = int(round((taxi.get("time_s") or 0) / 60.0))
        d_km = (taxi.get("dist_m") or 0) / 1000.0
        fee = taxi.get("fee") or 0
        if taxi.get("mode") == "to_trailhead":
            taxi_html = (f'<div class="rt-home" style="margin-top:8px"><span>'
                         f'打车到起点（家 → 山脚）单程约 <b>{d_km / 2:.0f} km</b>'
                         f' · <b>{mins // 2} 分钟</b> · <b>¥{fee / 2:.0f}</b>；'
                         f'跑完再打车回，来回 <b>{d_km:.0f} km</b> · '
                         f'<b>{mins} 分钟</b> · <b>¥{fee:.0f}</b>'
                         '（按直线 ×1.35、30 km/h 估算，不是实时打车价）</span></div>')
        else:
            taxi_html = (f'<div class="rt-home" style="margin-top:8px"><span>'
                         f'到终点后打车回起点：约 <b>{d_km:.0f} km</b>'
                         f' · <b>{mins} 分钟</b> · <b>¥{fee:.0f}</b>'
                         '（按直线 ×1.35、30 km/h 估算，不是实时打车价）</span></div>')

    usage = route.get("usage") or {}
    own = usage.get("own_km") or 0
    other = usage.get("other_km") or 0
    ext = usage.get("ext_km") or 0
    main = usage.get("main_km") or 0
    span_km = max(0.1, own + other + ext + main)
    bars = "".join(
        f'<i style="width:{v / span_km * 100:.2f}%;background:{c}"></i>'
        for v, c in ((own, "#4C9AFF"), (other, "#54D6A0"),
                     (ext, "#C2A8FF"), (main, "#F0883E")) if v > 0)
    legend = ('<div class="rt-legend">'
              f'<span><i style="background:#4C9AFF"></i>跑过的路 {own:.1f} km</span>')
    if other > 0.05:
        legend += f'<span><i style="background:#54D6A0"></i>别人跑过的 {other:.1f} km</span>'
    if ext > 0.05:
        legend += f'<span><i style="background:#C2A8FF"></i>外部路网 {ext:.1f} km</span>'
    if main > 0.05:
        names = "、".join(f'{r["name"]} {r["km"]:.1f} km'
                         for r in usage.get("roads") or []) or "主干道"
        legend += f'<span><i style="background:#F0883E"></i>{esc(names)}</span>'
    legend += "</div>"
    _tx = route.get("taxi") or {}
    if any(_tx.get("legs", {}).values()):
        legend = legend.replace("</div>",
            '<span><i style="background:none;border-top:2px dashed #9BACC2;'
            'height:0;border-radius:0"></i>打车（估算）</span></div>')

    warn = ""
    if main > 0.05:
        warn = ('<div class="rt-warn"><span>⚠</span><span>'
                f'有 {main:.1f} km 在城市主干道/国道上（{esc(names)}）。'
                '高速与 G 国道已经排除了，剩下的通常是出门必经段，'
                '跑的时候靠左侧、别戴耳机。</span></div>')
    dem_note = ""
    if route.get("dem_error"):
        dem_note = ('<div class="rt-warn"><span>⚠</span><span>'
                    '地形数据没取到，上面这个爬升是估算值。</span></div>')
    elif route.get("dem_miss"):
        dem_note = ('<div class="rt-warn"><span>⚠</span><span>'
                    f'有 {route["dem_miss"]} 个点没拿到地形高程，爬升可能偏低。</span></div>')
    # 爬升目标没达到 / 超了：这句必须有，否则「填 3200 出来 +31」就是个哑谜
    asc_note = ""
    if route.get("asc_note"):
        asc_note = ('<div class="rt-warn"><span>⚠</span><span>'
                    f'{esc(route["asc_note"])}</span></div>')
    # 距离差太多（退让窗口才会走到这里）：说清目标与实际，别让人以为填错了
    len_note = ""
    if route.get("relaxed") and target and abs(total - target) / target > 0.08:
        len_note = ('<div class="rt-warn"><span>⚠</span><span>'
                    f'这个起点凑不出正好 {target:g} km，最接近的是 {total:.1f} km'
                    f'（{dev:+.1f}%）。想更贴就换个距离，或者把起点挪到路网更密的地方。</span></div>')
    if route.get("seg_note"):
        len_note += ('<div class="rt-warn"><span>⚠</span><span>'
                     f'{esc(route["seg_note"])}</span></div>')
    if route.get("asc_cap_note"):
        len_note += ('<div class="rt-warn"><span>⚠</span><span>'
                     f'{esc(route["asc_cap_note"])}</span></div>')
    if route.get("p2p_note"):
        len_note += ('<div class="rt-warn"><span>⚠</span><span>'
                     f'{esc(route["p2p_note"])}</span></div>')
    if route.get("alt_note"):
        len_note += ('<div class="rt-warn"><span>⚠</span><span>'
                     f'{esc(route["alt_note"])}</span></div>')
    if route.get("loop_long_note"):
        len_note += ('<div class="rt-warn"><span>⚠</span><span>'
                     f'{esc(route["loop_long_note"])}</span></div>')
    if route.get("auto_note"):
        len_note += ('<div class="rt-warn"><span>⚠</span><span>'
                     f'{esc(route["auto_note"])}</span></div>')
    # 长距离没能给环 → 说明「最长环有多长」，并给一键切过去的链接
    if route.get("loop_note"):
        len_note += ('<div class="rt-warn"><span>⚠</span><span>'
                     f'{esc(route["loop_note"])}</span></div>')
    _la = route.get("loop_alt")
    if _la:
        _st = route.get("start") or {}
        _q = (f"?start={_st.get('lat', 0):.5f},{_st.get('lon', 0):.5f}"
              f"&km={_la['km']:g}&mode=loop")
        # 带上爬升上限：点这个链接是想「少爬、不回头」，换了距离把约束丢掉
        # 就等于没点。
        if route.get("asc_max"):
            _q += f"&ascmax={route['asc_max']:g}"
        if route.get("asc_target"):
            _q += f"&asc={route['asc_target']:g}"
        len_note += (f'<a class="rt-go-out" href="{_q}">'
                     f'<b>改跑 {_la["km"]:g} km 的环 →</b> 这条能闭合、不回头'
                     f'（爬升约 {_la["asc"]} m）</a>')

    # 城里爬升不够 → 直接给一条「打车到山脚」的可点方案
    hint = route.get("trail_hint")
    if hint:
        q = (f"?start={hint['lat']:.5f},{hint['lon']:.5f}"
             f"&km={route.get('target_km') or 0:g}&mode=taxi")
        if route.get("asc_target"):
            q += f"&asc={route['asc_target']}"
        len_note += (
            f'<a class="rt-go-out" href="{q}">'
            f'<b>打车去山脚跑 →</b> 那边 {hint["km"]:g} km 能爬 {hint["asc"]} m'
            f'（打车约 {hint["dist_km"]} km / {hint["minutes"]} 分钟 / ¥{hint["fee"]:.0f}）'
            '</a>')

    # 分段表
    rows = []
    for i, lap in enumerate(laps):
        col = PALETTE[i % len(PALETTE)]
        rows.append(f'<tr><td><i class="rt-sw" style="background:{col}"></i>'
                    f'<b>第 {i + 1} 段</b></td>'
                    f'<td class="r"><b>{lap["distance_km"]:.2f}</b> km</td>'
                    f'<td class="r">+{lap["ascent_m"]} m</td></tr>')
    laps_tbl = ('<table class="rt-table"><thead><tr><th>分段</th>'
                '<th class="r">距离</th><th class="r">爬升</th></tr></thead>'
                f'<tbody>{"".join(rows)}</tbody></table>')

    cps = route.get("cps") or []
    crows = "".join(
        f'<tr><td>{esc(c["name"])}</td><td class="r">{c["km"]:.1f} km</td>'
        f'<td class="r">+{c["asc"]} m</td></tr>' for c in cps)
    cp_tbl = ('<table class="rt-table"><thead><tr><th>CP</th>'
              '<th class="r">里程</th><th class="r">累计爬升</th></tr></thead>'
              f'<tbody>{crows}</tbody></table>')

    gpx = ""
    if route.get("gpx"):
        gpx = (f'<a class="btn primary full" style="margin-top:12px" '
               f'href="?gpx={esc(token)}">下载 GPX · 导到手表</a>')
    elif route.get("gpx_error"):
        gpx = f'<div class="note">GPX 没写出来：{esc(route["gpx_error"][:80])}</div>'

    start = route.get("start") or {}
    note = route.get("note") or ""
    took = (route.get("engine") or {}).get("elapsed_s")
    # 起点是用户给的那个点吸附到路网上的结果。把它原样报出来，并给一个
    # 「设为家」——这是「家」第一次有确定位置的时刻，顺手就能记住。
    # 「打车去山脚」模式下起点是程序挑的山脚，不是家，别给「设为家」。
    trailhead = bool(taxi and taxi.get("mode") == "to_trailhead")
    pin = ""
    if start.get("lat") is not None:
        pin = ('<span> · 起点 <b>%.5f, %.5f</b>（吸附 %s m）</span>'
               % (start["lat"], start["lon"], start.get("snap_m", 0)))
        if not trailhead:
            pin += ('<a href="?sethome=%.6f,%.6f&km=%g">设为家</a>'
                    % (start["lat"], start["lon"], total))
    tip = (f'<div class="rt-home" style="margin-top:8px">'
           f'<span>{esc(note)}</span>' + pin +
           (f'<span>· 用时 {took:g}s</span>' if took else "") + '</div>')

    return (hero +
            f'<div class="card" style="margin-top:12px">'
            f'{_map_svg(route, token)}'
            f'{_profile_svg(route)}'
            f'<div class="rt-usage">{bars}</div>{legend}{warn}{asc_note}{len_note}'
            f'{dem_note}{taxi_html}{tip}'
            '</div>'
            f'<div class="sec"><div class="sec-head"><h2>分段</h2></div>'
            f'<div class="card">{laps_tbl}</div></div>'
            f'<div class="sec"><div class="sec-head"><h2>补给点 CP</h2></div>'
            f'<div class="card">{cp_tbl}'
            '<div class="note">CP 按每 10 km 落在路线上，是「该补水了」的提醒，'
            '不是真实补给站。</div></div></div>' + gpx)


def _form_html(start: str, km, asc, status: dict, home=None,
               mode: str = "auto", web: bool = False, asc_max=None) -> str:
    st = ""
    if status.get("ok"):
        if status.get("mode") == "cloud":
            st = ('<div class="rt-status"><span class="chip">云端规划</span>'
                  '<span>路线在服务器端计算</span></div>')
        else:
            st = ('<div class="rt-status"><span class="chip ok">共享路网</span>'
                  f'<span>{status.get("total_km")} km · '
                  f'{status.get("edges")} 条边 · 更新 '
                  f'{esc(str(status.get("updated") or ""))}</span></div>')
    elif status.get("error"):
        st = (f'<div class="rt-warn"><span>⚠</span><span>'
              f'{esc(str(status["error"]))}</span></div>')

    # 「家」到底在哪：存过就报出来，没存过就说明白（别让它是个魔法字符串）。
    # 服务器端路网也有一个 home，但那是**建图那个人**的家，只作兜底。
    if home:
        home_line = ('<div class="rt-home"><span>家 = <b>%.5f, %.5f</b></span>'
                     '<span>（点结果里的「设为家」可以改）</span></div>'
                     % (home[0], home[1]))
    else:
        home_line = ('<div class="rt-home"><span>家 = <b>未设置</b></span>'
                     '<span>先用服务器上的落点，生成后在结果里点「设为家」</span></div>')

    chips = ""
    cur = f"{km:g}" if isinstance(km, float) else ""
    tail = ("&asc=" + f"{asc:g}") if asc else ""
    tail += ("&ascmax=" + f"{asc_max:g}") if asc_max else ""
    tail += "&mode=" + mode
    for p in PRESETS:
        on = " on" if cur and abs(float(cur) - p) < 0.05 else ""
        chips += (f'<a class="{on.strip()}" href="?start='
                  f'{esc(start)}&km={p:g}{tail}">{p:g} km</a>')

    # 打车方式：以前只有一个「跑出去打车回」开关，家在城市里的人想练爬升
    # （要打车去山脚）根本没有入口，于是直接勾了也没用。
    modes = (("auto", "自动（该打车就打车）"),
             ("loop", "只跑闭环 / 折返，不坐车"),
             ("point", "跑出去 · 打车回"),
             ("taxi", "打车去山脚 · 跑完打车回"))
    opts = "".join(f'<option value="{v}"{" selected" if v == mode else ""}>'
                   f'{label}</option>' for v, label in modes)

    # App 里也必须留在站内（`/route/import` 由本机小服务提供）：写成
    # `https://runnercoach.cn/...` 会被 WebView 交给外部浏览器，用户看到的是
    # 浏览器地址栏，且没有登录态（2026-12-11 反馈）。
    imp = "/app/route/import" if web else "/route/import"
    return (st +
            '<form class="rt-form" method="get" id="rt-form" '
            'onsubmit="return rtGo(this)">'
            '<div><label>起点</label>'
            '<div class="rt-inline">'
            f'<input name="start" value="{esc(start)}" placeholder="家 或 34.04,108.88">'
            '<button class="btn rt-mini" type="button" id="rt-loc">定位</button>'
            '</div></div>'
            '<div><label>距离 km</label>'
            f'<input name="km" inputmode="decimal" value="{esc(cur)}" '
            'placeholder="如 30" required></div>'
            # 两个爬升参数语义不同，必须分开填：
            # 「目标」是尽量接近（想练爬坡），「上限」是超过就不要（想要平路）。
            # 以前只有一个「目标」，用户填个小数字想表达上限，算法反而给了
            # 爬升最多的那条（2026-12-11 反馈）。
            '<div class="rt-asc"><label>爬升 m（可选，二者选一）</label>'
            '<div class="rt-inline">'
            f'<input name="asc" inputmode="numeric" '
            f'value="{esc(str(asc) if asc else "")}" placeholder="目标，如 900">'
            f'<input name="ascmax" inputmode="numeric" '
            f'value="{esc(f"{asc_max:g}" if asc_max else "")}" placeholder="上限，如 300">'
            '</div></div>'
            '<div class="rt-go"><label for="rt-mode">怎么去</label>'
            f'<select class="rt-sel" name="mode" id="rt-mode" '
            f'onchange="rtGo()">{opts}</select>'
            '<button class="btn primary full" type="submit" '
            'style="margin-top:10px">生成路线</button></div></form>'
            f'<div class="rt-chips">{chips}</div>'
            f'{home_line}'
            f'<div class="rt-home"><a href="{imp}">导入 GPX 补路网</a>'
            '<span>别人的轨迹也能让规划多一条路（只补缺口）</span></div>'
            '<div class="rt-hint" id="rt-hint">'
            '「家」按你保存的位置算；没设过就先用服务器上的那个点。'
            '也可以直接填「纬度,经度」，或生成后拖动地图上的橙色圆点微调。'
            '</div>')


JS = """<script>
(function(){
  var hint = document.getElementById('rt-hint');
  function say(t){ if (hint) hint.textContent = t; }
  var form = document.getElementById('rt-form');
  if (!form) return;
  var input = form.querySelector('[name=start]');
  var kmIn = form.querySelector('[name=km]');
  var btn = form.querySelector('button[type=submit]');
  function busy(on){
    if (!btn) return;
    btn.disabled = on;
    btn.textContent = on ? '规划中…' : '生成路线';
  }
  function kmOf(){
    var v = String((kmIn && kmIn.value) || '').replace(/[^0-9.]/g, '');
    var n = parseFloat(v);
    return n > 0 ? n : 0;
  }
  /* 没距离就不提交：服务端拿到空 km 只会把同一页原样再画一遍，
     按钮闪一下、页面不动，看起来就是「点了没反应」。先把话说清楚。 */
  function noKm(){
    busy(false);
    say('还差一个距离：填个 30（公里）再点「生成路线」');
    if (kmIn) { try { kmIn.focus(); } catch(e){} }
    return false;
  }
  function go(){
    if (!kmOf()) return noKm();
    busy(true);
    say('正在算路线，约 3–5 秒…');
    /* 导航要是被拦（WebView 冷启动偶发、离线），按钮别一直转着 */
    setTimeout(function(){ busy(false); }, 25000);
    try { form.submit(); } catch (e) {
      var q = '?start=' + encodeURIComponent(input ? input.value : '家') +
              '&km=' + encodeURIComponent(kmIn ? kmIn.value : '');
      location.href = q;
    }
    return false;
  }
  window.rtGo = function(){ return go(); };
  var loc = document.getElementById('rt-loc');
  if (loc && input) {
    loc.addEventListener('click', function(){
      if (!navigator.geolocation) {
        say('这个环境拿不到定位：直接填「纬度,经度」，或先生成一条再拖圆点');
        return;
      }
      loc.disabled = true; loc.textContent = '定位中…';
      navigator.geolocation.getCurrentPosition(function(p){
        input.value = p.coords.latitude.toFixed(5) + ',' +
                      p.coords.longitude.toFixed(5);
        loc.disabled = false; loc.textContent = '定位';
        if (!kmOf()) {           /* 起点有了，距离还没填：别假装在算 */
          say('已拿到定位，再填一个距离（比如 30）就能生成');
          if (kmIn) { try { kmIn.focus(); } catch(e2){} }
          return;
        }
        go();
      }, function(err){
        loc.disabled = false; loc.textContent = '定位';
        say('拿不到定位（' + ((err && err.message) || '被拒绝') +
            '）：可以直接填坐标，或先生成一条再拖地图上的圆点');
      }, {enableHighAccuracy: true, timeout: 8000, maximumAge: 60000});
    });
  }
  var svg = document.querySelector('.rt-map');
  var dot = svg && svg.querySelector('#rt-start');
  if (!svg || !dot || !input) return;
  var a = null;
  try { a = JSON.parse(svg.getAttribute('data-anchor')); } catch (e) { return; }
  if (!a || a.length < 6) return;
  var W = 720, H = 400, drag = false, pt = null;
  function toSvg(e){
    var r = svg.getBoundingClientRect();
    return [(e.clientX - r.left) / r.width * W,
            (e.clientY - r.top) / r.height * H];
  }
  function place(e){
    var p = toSvg(e);
    var x = Math.max(4, Math.min(W - 4, p[0]));
    var y = Math.max(4, Math.min(H - 4, p[1]));
    dot.setAttribute('cx', x); dot.setAttribute('cy', y);
    /* a = [lat0, lon0, x0, y0, 度/px(x), 度/px(y)]：局部线性换算 */
    pt = [a[0] + (a[3] - y) * a[5], a[1] + (x - a[2]) * a[4]];
  }
  dot.addEventListener('pointerdown', function(e){
    drag = true;
    try { dot.setPointerCapture(e.pointerId); } catch (e2) {}
    e.preventDefault();
    say('拖到想出发的位置，松手就会按新起点重算');
  });
  svg.addEventListener('pointermove', function(e){ if (drag) place(e); });
  svg.addEventListener('pointerup', function(e){
    if (!drag) return;
    drag = false; place(e);
    if (!pt) return;
    input.value = pt[0].toFixed(5) + ',' + pt[1].toFixed(5);
    go();
  });
  svg.addEventListener('pointercancel', function(){ drag = false; });
})();
</script>"""


IMPORT_JS = """<script>
(function(){
  var f = document.getElementById('rt-gpx');
  var hint = document.getElementById('rt-imp');
  if (!f || !hint) return;
  var url = f.getAttribute('data-post') || '/app/upload/route-gpx';
  function say(t){ hint.textContent = t; }
  f.addEventListener('change', function(){
    var file = f.files && f.files[0];
    if (!file) return;
    if (file.size > 8 * 1024 * 1024) {
      say('这个文件 ' + Math.round(file.size / 1048576) + ' MB，超过 8 MB 上限：'
          + '先用两步路/佳明把轨迹裁一段再导。');
      f.value = '';
      return;
    }
    say('正在读取 ' + file.name + '（' + Math.round(file.size / 1024) + ' KB）…');
    var r = new FileReader();
    r.onload = function(){
      say('正在合并进共享路网，可能要几秒…');
      fetch(url + '?name=' + encodeURIComponent(file.name), {
        method: 'POST', credentials: 'same-origin',
        headers: {'Content-Type': 'application/gpx+xml'},
        body: r.result
      }).then(function(x){
        // 不直接 x.json()：会话过期时服务端回的是登录页 HTML，
        // json() 只会抛「Unexpected token <」，看不出真正原因。
        return x.text().then(function(t){
          try { return JSON.parse(t); }
          catch (e) {
            throw new Error('服务返回的不是 JSON（HTTP ' + x.status + '）'
                            + (x.status === 401 || x.status === 403
                               ? '，可能需要重新登录' : ''));
          }
        });
      }).then(function(o){
        if (!o.ok) { say('导入失败：' + (o.error || '未知原因')); return; }
        var s = o.stats || {};
        say('导入成功：新增 ' + (s.new_edges || 0) + ' 段 / ' +
            (s.new_km || 0) + ' km，重复 ' + (s.dup_edges || 0) + ' 段。' +
            '路网现在 ' + (o.total_km || 0) + ' km。' + (o.note || ''));
        f.value = '';
      }).catch(function(e){
        say('导入失败：' + (e && e.message ? e.message : e));
      });
    };
    r.onerror = function(){ say('读文件失败，换个文件试试'); };
    r.readAsArrayBuffer(file);
  });
})();
</script>"""


def import_page(msg: str = "", post_url: str = "/app/upload/route-gpx",
                back=None) -> str:
    """导入 GPX 补路网。合并落在规划进程里（`act=import`），这页只管传文件。

    `post_url` 两种部署不一样：网页版传 `/app/upload/route-gpx`（服务端直接
    合并），App 传 `/route/import`（本机小服务收下、转给云端）。以前 App 里
    这个入口写死成 `https://runnercoach.cn/...`，一点就跳外部浏览器。
    """
    note = ""
    if msg:
        note = (f'<div class="rt-warn"><span>⚠</span><span>{esc(msg)}</span></div>')
    body = (
        '<div class="card">'
        '<div class="rt-home"><span>把一份 GPX 并进<b>共享路网</b>：'
        '只补缺口，已有的路一概不动；导入的路段算「外部路网」，'
        '检索时不当作你跑过的（不打熟路折扣）。</span></div>'
        '<div class="rt-home"><span>两步路、佳明、悦跑圈导出的 .gpx 都行，'
        '单文件 8 MB 以内；一个文件里有多条轨迹也可以。</span></div>'
        f'{note}'
        f'<input type="file" id="rt-gpx" accept=".gpx,application/gpx+xml" '
        f'data-post="{esc(post_url)}" '
        'style="position:absolute;left:-9999px;width:1px;height:1px">'
        '<label class="btn primary full" for="rt-gpx" '
        'style="margin-top:12px">选择 GPX 文件</label>'
        '<div class="rt-hint" id="rt-imp">选好文件就会自动开始导入。</div>'
        '</div>'
        '<div class="sec"><div class="sec-head"><h2>导入之后</h2></div>'
        '<div class="card"><div class="rt-empty">'
        '· 路网变大的那一刻起，新的规划就能走这些路（不用重启，下一次规划自动重载）；<br>'
        '· 想让它算「你跑过的」，还是得自己跑一遍或者用活动同步——'
        '导入只补覆盖，不改归属；<br>'
        '· 版权：文件由你自己提供，这里只做几何合并，不判断来源。'
        '</div></div></div>'
        + IMPORT_JS
    )
    return page("ROUTE · 导入 GPX", "导入 GPX 补路网",
                "别人的轨迹也能让规划多一条路，只补缺口不覆盖。",
                body, css=CSS, back=back or ("路线规划", "/app/route"))


def render(qs: dict, web: bool = False) -> str:
    start = str(_one(qs, "start", "")).strip()
    km = _num(qs, "km", None, cap=200.0)
    asc = _num(qs, "asc", None, cap=6000.0)
    asc_max = _num(qs, "ascmax", None, cap=6000.0)
    if asc and asc_max and asc_max < asc:
        asc = None            # 两个都填但互相矛盾：让上限说了算
    # 怎么去：auto（默认）/ loop（不坐车）/ point（跑出去打车回）/ taxi（打车去山脚）
    mode = str(_one(qs, "mode", "")).strip().lower()
    if mode not in ("auto", "loop", "point", "taxi"):
        # 老链接还在用 `taxi=1/0`（上一版的复选框），兼容一下
        _t = qs.get("taxi") or []
        if isinstance(_t, str):
            _t = [_t]
        mode = "loop" if ("0" in _t and "1" not in _t) else "auto"
    home = prefs.home_point()
    # 输入框里显示「家」这个词，但真正送出去的是坐标：后端（云端）不知道
    # 这台机器的家在哪，只有坐标是确定的。
    send = start or "家"
    if send in ("家", "home") and home:
        send = "%.6f,%.6f" % home

    if client is None:
        st = {"ok": False,
              "error": "这一版还没有路线引擎（缺 routing 模块），更新到最新版本后再试"}
    else:
        st = client.status()
    body = _form_html(start or "家", km, asc, st, home, mode=mode,
                      web=web, asc_max=asc_max)

    if km is None:
        # 起点已经填了（十有八九是刚点的「定位」）却没给距离：页面会跟刚才
        # 一模一样，看着像「点了没反应」。所以这里要明说差什么。
        if start and start not in ("家", "home"):
            body += ('<div class="rt-warn" style="margin-top:14px"><span>⚠</span>'
                     '<span>起点已就位（%s），但还差一个距离——'
                     '填 30（公里）再点「生成路线」。</span></div>' % esc(start))
        body += ('<div class="rt-empty">给一个距离，就能得到一条从起点出发、'
                 '尽量少重复的路线。<br>路线只会走「有人跑过」的路段；'
                 '城市快速路和 G 国道会被避开，绕不开的会单独标出来。</div>')
    elif client is None:
        body += ('<div class="rt-warn" style="margin-top:14px"><span>⚠</span>'
                 '<span>这一版还没有路线引擎，更新到最新版本后再试。</span></div>')
    else:
        payload = {"start": send, "km": km, "mode": mode}
        if asc:
            payload["asc"] = asc
        if asc_max:
            payload["asc_max"] = asc_max
        got = client.plan(payload)
        if not got.get("ok"):
            body += (f'<div class="rt-warn" style="margin-top:14px"><span>⚠</span>'
                     f'<span>{esc(str(got.get("error") or "没规划出路线"))}</span></div>')
        else:
            route = got.get("route") or {}
            body += ('<div class="sec">' +
                     _result_html(route, str(got.get("token") or "x")) +
                     '</div>')

    return page("ROUTE · 路线规划", "路线规划",
                "从家或任意起点出发，按距离挑一条尽量不重复的路。",
                body + JS, css=CSS, back=None)

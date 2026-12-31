# -*- coding: utf-8 -*-
"""首页「最近一次活动」富摘要：地图底图 + 完整轨迹 + 心率/配速/步频/爬升曲线。

给聚焦首页 Focus 槽（topic == "activity"）用。数据全部来自本机库同一条活动：

- 摘要数字与日期/天气：`actfacts.facts(row, detail)`（与活动图同一份口径）；
- 轨迹：`detail.track`（没有 GPS 时 `actfacts` 已退回 `route.lat/lon`）；
- 底图：`basemap.ensure(track, 422, 225, ident=aid)`，与活动图共用同一张
  缓存（`data/basemaps/<aid>-422x225.png`）；取不到（没 Key / 断网 / 轨迹
  太短）时回落无底图的矢量轨迹，不报错、不挡首页；
- 曲线：`detail.series.points` 的 hr / cad / spd / ele（步频只在时序里，
  `actfacts` 不单独给，这里自己重采样）。

口径约定：
- 配速曲线用「速度」作纵轴（越高越快），避免把 4'10" 与 6'00" 倒着画；
- 无明细/无轨迹时对应块整块跳过，不留空框；只掉到文本摘要仍能正常展示。
"""
from __future__ import annotations

import html as _html
import math
import time
from pathlib import Path

from . import actfacts as AF
from .metrics import num

# 与活动图（actcard.TRK_CW/TRK_CH）同尺寸：底图缓存直接复用，不在首页多存一份
W, H = 422, 225
N_PTS = 48          # 曲线重采样点数
_MAP_FAILED: dict[str, float] = {}
_MAP_RETRY_S = 600.0


def esc(v) -> str:
    return _html.escape(str(v if v is not None else ""), quote=True)


def _resample(vals, n: int = N_PTS) -> list[float]:
    """按位置等分压到 n 个点（每桶取均值），和 actfacts 同一套做法。"""
    xs = [float(v) for v in vals if v is not None]
    m = len(xs)
    if m < 4:
        return []
    if m <= n:
        return xs
    out = []
    for i in range(n):
        a = int(i * m / n)
        b = max(a + 1, int((i + 1) * m / n))
        seg = xs[a:b]
        out.append(sum(seg) / len(seg) if seg else xs[a])
    return out


def _f(v) -> float:
    """num() 缺值会返回 None；曲线/统计里统一转成 float，缺就 0。"""
    try:
        x = num(v)
        return float(x) if x is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


def _load_txt(v) -> str:
    """训练负荷统一取整：库里是 float（9.1832275390625），不能原样甩到界面上。"""
    if v in (None, ""):
        return ""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return ""
    if x != x or x <= 0:
        return ""
    return f"{x:.0f}"


def _short_weather(detail: dict | None) -> str:
    w = (detail or {}).get("weather") or {}
    bits = []
    t = w.get("temp_c")
    if t is not None:
        try:
            bits.append(f"{float(t):.0f}℃")
        except (TypeError, ValueError):
            pass
    txt = str(w.get("text") or "").strip()
    if txt and txt.lower() not in ("unknown", "none", "nan"):
        bits.append(AF.WEATHER_CN.get(txt, txt))
    return " ".join(bits)


def _latest_row(store) -> dict | None:
    try:
        row = store.conn.execute(
            "SELECT * FROM activities ORDER BY COALESCE(start_ts, date) DESC,"
            " activity_id DESC LIMIT 1").fetchone()
    except Exception:            # noqa: BLE001
        return None
    if not row:
        return None
    try:
        return store._activity_effective(row)   # noqa: SLF001 - 同库内口径
    except Exception:            # noqa: BLE001
        return dict(row)


def _basemap(aid: str, track: list, *, with_map: bool = True,
             timeout: float = 4.0) -> dict | None:
    """取底图（优先缓存）。失败记 10 分钟，避免每次渲染都卡一次网络。"""
    if not with_map or len(track) < 2 or not aid:
        return None
    now = time.time()
    if now - _MAP_FAILED.get(aid, 0.0) < _MAP_RETRY_S:
        return None
    try:
        from . import basemap as B

        got = B.ensure(track, W, H, ident=aid, timeout=timeout)
        if not got:
            _MAP_FAILED[aid] = now
            return None
        png = Path(got["png"])
        try:
            ver = int(png.stat().st_mtime)
        except OSError:
            ver = 0
        _MAP_FAILED.pop(aid, None)
        return {"url": f"/basemap/{png.name}?v={ver}", "meta": got["meta"]}
    except Exception:            # noqa: BLE001 - 底图只是增强，失败就画矢量
        _MAP_FAILED[aid] = now
        return None


def summary(store, activity_id: str | None = None, *,
            with_map: bool = True, map_timeout: float = 4.0) -> dict | None:
    """最近一次活动（或指定 aid）的富摘要；库里没有活动时返回 None。"""
    row = store.get_activity(activity_id=activity_id) if activity_id else _latest_row(store)
    if not row:
        return None
    aid = str(row.get("activity_id") or "")
    detail = store.get_detail(aid) if aid else None
    f = AF.facts(row, detail, privacy="none")
    v = f["values"]
    ch = f["charts"]
    pts = ((detail or {}).get("series") or {}).get("points") or []
    track = ch.get("track") or []

    tiles = []
    if v["distance"]["ok"]:
        tiles.append(("距离", v["distance"]["value"], v["distance"]["unit"]))
    if v["duration"]["ok"]:
        tiles.append(("用时", v["duration"]["value"].replace("h", ":"), ""))
    if v["load"]["ok"]:
        tiles.append(("训练负荷", v["load"]["value"], ""))
    elif v["calories"]["ok"]:
        tiles.append(("消耗", v["calories"]["value"], "kcal"))

    charts = []

    # 配速：actfacts 的 pace 是「秒/公里」逐步重采样；画图换成速度（越高越快）
    pace_vals = [float(x) for x in (ch.get("pace") or [])
                 if x and 60 < float(x) < 1800]
    if v["pace"]["ok"] and len(pace_vals) >= 4:
        unit = str(v["pace"]["unit"] or "")
        if unit == "km/h":
            plot = [3600.0 / x for x in pace_vals]
            fast, slow = max(plot), min(plot)
            fl, fr = f"最快 {fast:.1f}", f"最慢 {slow:.1f}"
        else:
            plot = [1000.0 / x for x in pace_vals]
            fast, slow = min(pace_vals), max(pace_vals)
            fl, fr = f"最快 {AF.pace_txt(fast)}", f"最慢 {AF.pace_txt(slow)}"
        avg_plot = sum(plot) / len(plot)
        charts.append({
            "label": str(v["pace"]["label"] or "配速").replace("平均", "") or "配速",
            "head": f"均 {v['pace']['value']}{unit}",
            "color": "var(--blue,#5EA0FF)", "vals": plot, "avg": avg_plot,
            "foot_l": fl, "foot_r": fr,
        })

    # 心率曲线
    hr_raw = [_f(p.get("hr")) for p in pts
              if isinstance(p, dict) and _f(p.get("hr")) > 0]
    hr_vals = _resample(hr_raw)
    if len(hr_vals) >= 4:
        avg_v = v["hr"]["value"] if v["hr"]["ok"] else f"{sum(hr_raw) / len(hr_raw):.0f}"
        hi = max(hr_raw)
        hi = max(hi, _f(row.get("max_hr")))
        lo = min(hr_raw)
        charts.append({
            "label": "心率", "head": f"均 {avg_v} bpm",
            "color": "var(--bad,#F2555A)", "vals": hr_vals,
            "avg": (float(avg_v) if str(avg_v).replace(".", "", 1).isdigit() else None),
            "foot_l": f"最低 {lo:.0f}", "foot_r": f"最高 {hi:.0f}",
        })

    # 步频曲线
    cad_raw = [_f(p.get("cad")) for p in pts
               if isinstance(p, dict) and _f(p.get("cad")) > 0]
    cad_vals = _resample(cad_raw)
    if len(cad_vals) >= 4:
        avg_c = (v["cadence"]["value"] if v["cadence"]["ok"]
                 else f"{sum(cad_raw) / len(cad_raw):.0f}")
        charts.append({
            "label": "步频",
            "head": f"均 {avg_c} spm",
            "color": "var(--cyan,#22D3EE)", "vals": cad_vals,
            "avg": (float(avg_c) if str(avg_c).replace(".", "", 1).isdigit() else None),
            "foot_l": f"最低 {min(cad_raw):.0f}", "foot_r": f"最高 {max(cad_raw):.0f}",
        })

    # 海拔剖面（平路也画：一条平线 + 累计爬升本身就是信息）
    ele_raw = [_f(p.get("ele")) for p in pts
               if isinstance(p, dict) and p.get("ele") is not None]
    ele_vals = _resample(ele_raw)
    ele_span = (max(ele_raw) - min(ele_raw)) if ele_raw else 0.0
    if len(ele_vals) >= 4 and (v["elevation"]["ok"] or ele_span >= 12):
        gain = _f(v["elevation"]["value"]) if v["elevation"]["ok"] else 0.0
        head = f"+{gain:.0f} m" if gain > 0 else f"起伏 {ele_span:.0f} m"
        charts.append({
            "label": "爬升",
            "head": head,
            "color": "var(--ok,#3FD39A)", "vals": ele_vals, "avg": None,
            "foot_l": f"最低 {min(ele_raw):.0f} m",
            "foot_r": f"最高 {max(ele_raw):.0f} m",
        })

    datetime_txt = str(f["text"].get("datetime") or "").replace(" · ", " ")
    return {
        "aid": aid,
        "name": str(f["text"].get("title") or row.get("name") or "最近一次活动"),
        "datetime": datetime_txt,
        "weather": _short_weather(detail),
        "type": str(row.get("type") or ""),
        "tiles": tiles,
        "track": track,
        "map": _basemap(aid, track, with_map=with_map, timeout=map_timeout),
        "charts": charts,
        "has_detail": bool(detail),
    }


def from_jf(jf: dict | None, smp: dict | None = None) -> dict:
    """没有明细时的降级摘要：只用 just_finished / 本周第一条活动的字段。"""
    jf = jf or {}
    smp = smp or {}
    name = str(jf.get("name") or smp.get("name") or "最近一次活动")
    tiles = []
    km = _f(jf.get("km"))
    dur = _f(jf.get("dur_s"))
    if km > 0:
        tiles.append(("距离", f"{km:.1f}", "km"))
    if dur > 0:
        tiles.append(("用时", AF.dur_txt(dur), ""))
    ld = jf.get("load")
    if ld not in (None, ""):
        txt = _load_txt(ld)
        if txt:
            tiles.append(("训练负荷", txt, ""))
    elif smp.get("load"):
        txt = _load_txt(str(smp.get("load")).replace("负荷 ", ""))
        if txt:
            tiles.append(("训练负荷", txt, ""))
    return {
        "aid": str(jf.get("aid") or smp.get("aid") or ""),
        "name": name, "datetime": "", "weather": "",
        "type": "", "tiles": tiles, "track": [], "map": None,
        "charts": [], "has_detail": False,
    }


# ------------------------------------------------------------------ 图表
def _spark_svg(vals, color: str, avg: float | None = None) -> str:
    """一张小曲线（面积 + 折线 + 均值虚线），无坐标轴，形状优先。"""
    xs = [float(v) for v in (vals or []) if isinstance(v, (int, float))]
    if len(xs) < 4:
        return ""
    lo, hi = min(xs), max(xs)
    if hi - lo < 1e-9:
        hi = lo + 1.0
    w, h, pad = 160.0, 42.0, 3.0
    n = len(xs)
    pts = []
    for i, v in enumerate(xs):
        x = pad + (w - 2 * pad) * i / (n - 1)
        y = h - pad - (h - 2 * pad) * (v - lo) / (hi - lo)
        pts.append((x, y))
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    area = f"{pts[0][0]:.1f},{h - 1:.1f} {line} {pts[-1][0]:.1f},{h - 1:.1f}"
    avg_line = ""
    if avg is not None:
        try:
            a = min(max(float(avg), lo), hi)
            ay = h - pad - (h - 2 * pad) * (a - lo) / (hi - lo)
            avg_line = (f'<line x1="0" y1="{ay:.1f}" x2="{w}" y2="{ay:.1f}" '
                        f'stroke="{color}" stroke-opacity=".42" stroke-width="1" '
                        'stroke-dasharray="3 3" vector-effect="non-scaling-stroke"/>')
        except (TypeError, ValueError):
            pass
    return (f'<svg class="fa-spark" viewBox="0 0 {w:.0f} {h:.0f}" '
            'preserveAspectRatio="none" aria-hidden="true">'
            + avg_line +
            f'<polygon points="{area}" fill="{color}" fill-opacity=".14"/>'
            f'<polyline points="{line}" fill="none" stroke="{color}" '
            'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" '
            'vector-effect="non-scaling-stroke"/></svg>')


def _thin_pts(pts: list, keep: int = 600) -> list:
    n = len(pts)
    if n <= keep:
        return list(pts)
    step = max(1, math.ceil(n / keep))
    out = pts[::step]
    if out[-1] != pts[-1]:
        out.append(pts[-1])
    return out


def _project(track: list, w: int = W, h: int = H, pad: int = 18) -> list:
    """无底图时的矢量投影：保持经纬纵横比，居中放进画幅。"""
    lat0 = sum(float(p[0]) for p in track) / max(1, len(track))
    kx = math.cos(math.radians(lat0)) or 1.0
    xs = [float(p[1]) * kx for p in track]
    ys = [float(p[0]) for p in track]
    minx, maxx, miny, maxy = min(xs), max(xs), min(ys), max(ys)
    spanx = (maxx - minx) or 1e-9
    spany = (maxy - miny) or 1e-9
    sc = min((w - 2 * pad) / spanx, (h - 2 * pad) / spany)
    cx, cy = (minx + maxx) / 2, (miny + maxy) / 2
    return [(w / 2 + (x - cx) * sc, h / 2 - (y - cy) * sc) for x, y in zip(xs, ys)]


def _map_html(s: dict) -> str:
    track = s.get("track") or []
    if len(track) < 2:
        return ""
    bm = s.get("map") or {}
    meta = bm.get("meta")
    bg = ""
    src = ""
    if meta:
        try:
            from . import basemap as B

            _at, g = B.frame(track, meta, W, H)
            s0, tx, ty, iw, ih = g["s"], g["tx"], g["ty"], g["w"], g["h"]
            bw, bh = iw * s0, ih * s0
            bs = f"{bw / W * 100:.3f}% {bh / H * 100:.3f}%"
            bp = ("%.3f%% %.3f%%" % (
                (tx / (W - bw) * 100) if (W - bw) else 0,
                (ty / (H - bh) * 100) if (H - bh) else 0))
            bg = (f'<div class="fa-mapbg" style="background-image:url(\'{esc(bm["url"])}\');'
                  f'background-size:{bs};background-position:{bp}"></div>'
                  '<div class="fa-mapveil"></div>')
            px = g["pts"]
            src = '<span class="fa-src">高德地图</span>'
        except Exception:        # noqa: BLE001 - 底图坏了退回矢量
            meta = None
    if not meta:
        px = _project(track)
    px = _thin_pts(px)
    d = "M " + " L ".join(f"{x:.1f},{y:.1f}" for x, y in px)
    sx, sy = px[0]
    ex, ey = px[-1]
    pins = (
        f'<circle cx="{sx:.1f}" cy="{sy:.1f}" r="5.4" fill="#0B111B" opacity=".85"/>'
        f'<circle cx="{sx:.1f}" cy="{sy:.1f}" r="3.4" fill="var(--ok,#3FD39A)"/>'
        f'<rect x="{ex - 4.4:.1f}" y="{ey - 4.4:.1f}" width="8.8" height="8.8" rx="2" '
        'fill="var(--bad,#F2555A)" stroke="#0B111B" stroke-width="1.4"/>')
    svg = (
        f'<svg viewBox="0 0 {W} {H}" aria-hidden="true">'
        f'<path d="{d}" fill="none" stroke="var(--brand-ink,#9CC6FF)" '
        'stroke-opacity=".28" stroke-width="8" stroke-linecap="round" '
        'stroke-linejoin="round" vector-effect="non-scaling-stroke"/>'
        f'<path d="{d}" fill="none" stroke="var(--brand-ink,#9CC6FF)" '
        'stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" '
        'vector-effect="non-scaling-stroke"/>'
        + pins + '</svg>')
    cls = "fa-map" + ("" if meta else " fa-map--vec")
    return f'<div class="{cls}">{bg}{svg}{src}</div>'


def card_html(s: dict | None, *, ago_min: int = 0, km7: float = 0.0) -> str:
    """Focus 槽「最近一次活动」整卡 HTML（富摘要 + 降级都走这里）。"""
    s = s or {}
    eye = "最近一次活动" + (f" · {int(ago_min)} 分钟前" if ago_min else "")
    name = str(s.get("name") or "最近一次活动")
    sub_bits = [str(s.get("datetime") or ""), str(s.get("weather") or "")]
    if km7:
        sub_bits.append(f"近 7 天 {km7:.1f} km")
    sub = " · ".join(x for x in sub_bits if x)
    tiles = s.get("tiles") or []
    tiles_html = ""
    if tiles:
        cells = "".join(
            f'<div><div class="k">{esc(k)}</div><div class="v">{esc(v)}'
            + (f'<small>{esc(u)}</small>' if u else "") + '</div></div>'
            for k, v, u in tiles)
        tiles_html = (
            '<div class="fh-stat fa-stats" '
            f'style="grid-template-columns:repeat({len(tiles)},minmax(0,1fr))">'
            + cells + '</div>')
    map_html = _map_html(s)
    charts = s.get("charts") or []
    charts_html = ""
    if charts:
        cells = []
        for c in charts:
            svg = _spark_svg(c.get("vals"), c.get("color", "var(--brand,#2563EB)"),
                             c.get("avg"))
            if not svg:
                continue
            foot = ""
            if c.get("foot_l") or c.get("foot_r"):
                foot = ('<div class="fa-chf">'
                        f'<span>{esc(c.get("foot_l") or "")}</span>'
                        f'<span>{esc(c.get("foot_r") or "")}</span></div>')
            cells.append(
                '<div class="fa-ch">'
                f'<div class="fa-chh"><span>{esc(c.get("label") or "")}</span>'
                f'<em>{esc(c.get("head") or "")}</em></div>{svg}{foot}</div>')
        if cells:
            charts_html = '<div class="fa-chs">' + "".join(cells) + '</div>'
    note = ""
    if not s.get("has_detail") and not charts and not map_html:
        note = ('<p class="fa-note">这次活动还没有时序明细，点开详情可补拉'
                '轨迹与曲线</p>')
    return (
        '<section class="rc-panel fa-panel">'
        f'<div class="rc-eyebrow">{esc(eye)}</div>'
        f'<div class="rc-focus-big">{esc(name)}</div>'
        + (f'<p class="rc-focus-sub fa-sub">{esc(sub)}</p>' if sub else "")
        + map_html + tiles_html + charts_html + note +
        '<div class="fh-actions"><a class="fh-cta" href="/history">'
        '看这次详情</a><span class="fh-cta-note">轨迹 · 分段 · 同类对比</span>'
        '</div></section>')

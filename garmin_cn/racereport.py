# -*- coding: utf-8 -*-
"""已完成赛事的「赛事分析一图流」（1080×1920 单张 HTML/PNG）。

给赛事页的赛后复盘区用：把一场已完赛的比赛按数据讲清楚——
成绩 / 目标 / PB、速览指标、配速分段（负分段）、赛道轨迹、心率曲线、
检查点累计用时、以及由数据生成的教练点评。

数据全部取本地库（不编数字）：
  - 赛事档案 `data/events/<slug>/event.json`（日期 / 距离 / 目标 / 地点）；
  - 对应日期的活动（`review.find_activity` 同口径：同日前±1 天、距离 ≥60%）
    与 `activity_detail`（laps 每公里圈、route 轨迹、series 海拔、weather 天气）；
  - 历史 PB / 年度第二好从 `activities` 里同距离（≥40km）活动查。

降级：没有活动明细时不画配速图/轨迹/心率图，只出成绩与基础指标 + 提示；
没有轨迹但有点时也能出配速复盘；各块按可用数据自动增删，绝不拼造。

口径：
  - 完赛成绩 = `activities.duration_s`（计时时长）；
  - 分段优先用 `laps` 1km 圈合并 5km，缺 laps 时用 route 折线插值；
  - 半程分割用 laps / route 插值到标准半程（全马 21.0975km，其余取官方距离/2）；
  - 累计爬升用 series 海拔做 ±3 点平滑后累加正增量（与赛事页轨迹口径一致）。
"""
from __future__ import annotations

import bisect
import datetime as dt
import html as _html
import json
import math
from pathlib import Path

from .exportspec import probe as _export_probe
from . import runnersig as _RSIG

W, H = 1080, 1920
_EXPORT_PROBE = _export_probe()

BG = "#060A10"
ACC = "#54D6A0"
GOLD = "#F6C453"
BLUE = "#5FA8E0"
WARM = "#FF9A5A"


# ---------------------------------------------------------------- 小工具
def hms(sec) -> str:
    if sec is None:
        return "—"
    s = int(round(float(sec)))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def mmss(sec) -> str:
    s = int(round(abs(float(sec))))
    return f"{s // 60}:{s % 60:02d}"


def pace_txt(sec_km) -> str:
    if not sec_km:
        return "—"
    s = int(round(float(sec_km)))
    return f"{s // 60}'{s % 60:02d}\""


def signed(sec: float, fmt="mmss") -> str:
    s = abs(float(sec))
    body = mmss(s) if fmt == "mmss" else hms(s)
    return ("-" if sec < 0 else "+") + body


def esc(s) -> str:
    return _html.escape(str(s if s is not None else ""), quote=True)


def _num(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def _empty_report(reason: str = "") -> dict:
    return {"ok": False, "reason": reason}


# ---------------------------------------------------------------- 找活动
def find_activity(store, ev: dict) -> dict | None:
    """和 review.find_activity 同口径：赛事日 ±1 天、距离 ≥ 赛事距离 60%。"""
    try:
        race = dt.date.fromisoformat(str(ev.get("date")))
    except (TypeError, ValueError):
        return None
    acts = store.activities((race - dt.timedelta(days=1)).isoformat(),
                            (race + dt.timedelta(days=1)).isoformat())
    want = _num(ev.get("distance_km")) * 1000.0
    cands = []
    for a in acts:
        try:
            d = dt.date.fromisoformat(str(a.get("date"))[:10])
        except (TypeError, ValueError):
            continue
        gap = (d - race).days
        if gap not in (0, 1, -1):
            continue
        km = _num(a.get("distance_m"))
        if want and km < want * 0.6:
            continue
        cands.append((abs(gap), -km, a))
    if not cands:
        return None
    cands.sort(key=lambda x: (x[0], x[1]))
    return cands[0][2]


# ---------------------------------------------------------------- 分析
def _laps_km(laps: list[dict], route: dict | None) -> list[dict]:
    """把 laps 变成逐公里列表（含累计序号 idx）。没有 laps 时用 route 1km 插值。"""
    km = []
    if laps and len(laps) >= 2:
        acc = 0.0
        for l in laps:
            seg = _num(l.get("dist_m")) / 1000.0
            if seg <= 0:
                continue
            acc += seg
            km.append({
                "idx": int(round(acc)), "km": seg, "t": _num(l.get("dur_s")),
                "hr": l.get("hr_avg"), "cad": l.get("cad"), "stride": l.get("stride"),
            })
        return km
    # route → 1km 插值
    if not route:
        return []
    D = route.get("d") or []
    T = route.get("t") or []
    if len(D) < 10 or len(D) != len(T):
        return []
    total = D[-1]
    n = int(total // 1000)
    prev_t = 0.0
    for k in range(1, n + 1):
        target = k * 1000.0
        i = bisect.bisect_left(D, target)
        if i >= len(D):
            break
        d0, d1 = D[i - 1], D[i]
        t0, t1 = T[i - 1], T[i]
        tt = t0 + (t1 - t0) * (target - d0) / (d1 - d0) if d1 > d0 else t1
        km.append({"idx": k, "km": 1.0, "t": tt - prev_t, "hr": None, "cad": None,
                   "stride": None})
        prev_t = tt
    return km


def _ele_stats(detail: dict) -> dict:
    pts = (detail.get("series") or {}).get("points") or []
    ele = [_num(p.get("ele"), None) for p in pts if p.get("ele") is not None]
    ele = [x for x in ele if x is not None]
    if not ele:
        return {}
    k = 3
    sm = [sum(ele[max(0, i - k):i + k + 1]) / len(ele[max(0, i - k):i + k + 1])
          for i in range(len(ele))]
    gain = sum(max(0.0, sm[i] - sm[i - 1]) for i in range(1, len(sm)))
    return {"ele": ele, "ele_min": min(ele), "ele_max": max(ele), "gain": gain}


def analyze(act: dict, detail: dict | None, ev: dict) -> dict:
    total_t = _num(act.get("duration_s"))
    total_d = _num(act.get("distance_m"))
    detail = detail or {}
    route = detail.get("route") or {}
    laps = detail.get("laps") or []
    km = _laps_km(laps, route if route else None)

    ev_km = _num(ev.get("distance_km"))
    if 41.0 <= total_d / 1000.0 <= 44.5:
        official = 42.195
    elif 20.0 <= total_d / 1000.0 <= 23.5:
        official = 21.0975
    else:
        official = ev_km
    is_full = total_d >= 40000
    half_km = 21.0975 if is_full else (official / 2.0 if official else total_d / 2000.0)

    # 半程分割（从 km 逐圈插值）
    half_t = total_t / 2.0
    if km:
        acc_d = acc_t = 0.0
        for seg in km:
            seg_m = seg["km"] * 1000.0
            if acc_d + seg_m >= half_km * 1000.0:
                half_t = acc_t + seg["t"] * (half_km * 1000.0 - acc_d) / seg_m
                break
            acc_d += seg_m
            acc_t += seg["t"]
    second_t = max(0.0, total_t - half_t)

    # 5km 分段（最后一段收尾）
    blocks = []
    if km:
        cum_t = 0.0
        km_done = 0.0
        i = 0
        while i < len(km):
            start_km = km_done
            seg = []
            while i < len(km) and (km_done - start_km) < 5.0 - 1e-6:
                seg.append(km[i]); km_done += km[i]["km"]; i += 1
            if not seg:
                break
            d = sum(x["km"] for x in seg)
            t = sum(x["t"] for x in seg)
            cum_t += t
            hrs = [(x["hr"], x["t"]) for x in seg if x.get("hr")]
            blocks.append({
                "label": f"{int(round(start_km))}–{int(round(km_done))}K",
                "d": d, "t": t, "pace": t / d if d else 0,
                "hr": sum(h * tt for h, tt in hrs) / sum(tt for _, tt in hrs) if hrs else 0,
                "cum": cum_t,
            })
        if len(blocks) >= 2:            # 不足 5km 的尾巴并进最后一段，更直观
            tail = blocks[-1]
            if tail["d"] < 2.5 and len(blocks) >= 2:
                prev = blocks[-2]
                prev["d"] += tail["d"]; prev["t"] += tail["t"]
                prev["pace"] = prev["t"] / prev["d"]; prev["cum"] = tail["cum"]
                blocks.pop()
        if blocks:
            blocks[-1]["label"] = f"{max(0, int(round(km_done - blocks[-1]['d'])))}–终点"

    # 检查点累计用时
    cps = []
    if km:
        def t_at(k):
            acc_d = acc_t = 0.0
            for seg in km:
                m = seg["km"] * 1000.0
                if acc_d + m >= k * 1000.0:
                    return acc_t + seg["t"] * (k * 1000.0 - acc_d) / m
                acc_d += m; acc_t += seg["t"]
            return None
        total_km = total_d / 1000.0
        marks = [5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55]
        marks = [m for m in marks if m < total_km - 0.3]
        if is_full and 20 < half_km < total_km:
            marks = [m for m in marks if m != 20]       # 全马用「半程」替换 20K
            marks.append(half_km)
        elif not is_full:
            marks.append(half_km)
        marks = sorted(set(round(m, 4) for m in marks))
        for m in marks:
            tt = half_t if abs(m - half_km) < 1e-3 else t_at(m)
            if tt is None:
                continue
            lab = "半程" if abs(m - half_km) < 1e-3 else f"{int(round(m))}K"
            cps.append((lab, hms(tt), pace_txt(tt / m)))

    # 心率前后半程（route 时间轴）
    T = route.get("t") or []
    HR = route.get("hr") or []
    pairs = [(t, h) for t, h in zip(T, HR) if h is not None]
    hr_first = hr_second = None
    hr_max = _num(act.get("max_hr"))
    if len(pairs) >= 20:
        h1 = [h for t, h in pairs if t <= half_t]
        h2 = [h for t, h in pairs if t > half_t]
        if h1:
            hr_first = sum(h1) / len(h1)
        if h2:
            hr_second = sum(h2) / len(h2)
        hr_max = max(h for _, h in pairs)

    # 最快 / 最慢公里
    full = [x for x in km if x["km"] > 0.99]
    fast = min(full, key=lambda x: x["t"]) if len(full) >= 3 else None
    slow = max(full, key=lambda x: x["t"]) if len(full) >= 3 else None

    # 步频 / 步幅
    cad_avg = stride_avg = 0.0
    if km and any(x.get("cad") for x in km):
        tot = sum(x["t"] for x in km) or 1.0
        cad_avg = sum((x.get("cad") or 0) * x["t"] for x in km) / tot
        stride_avg = sum((x.get("stride") or 0) * x["t"] for x in km) / tot / 100.0

    ele = _ele_stats(detail)
    return {
        "total_t": total_t, "total_d": total_d, "official": official, "is_full": is_full,
        "half_km": half_km, "half_t": half_t, "second_t": second_t,
        "km": km, "blocks": blocks, "cps": cps,
        "pairs": pairs, "hr_first": hr_first, "hr_second": hr_second, "hr_max": hr_max,
        "fast": fast, "slow": slow, "cad_avg": cad_avg, "stride_avg": stride_avg,
        "route": route, "weather": detail.get("weather") or {},
        **ele,
    }


def pb_context(store, act: dict, total_t: float) -> dict:
    """同距离历史最好 & 本年第二好（只对全马 ≥40km 有意义）。"""
    out = {"prev": None, "prev_t": 0.0, "second": None, "second_t": 0.0, "gain": 0.0,
           "second_gain": 0.0}
    if _num(act.get("distance_m")) < 40000:
        return out
    date = str(act.get("date") or "")[:10]
    try:
        rows = store.conn.execute(
            "SELECT date,name,duration_s,distance_m FROM activities "
            "WHERE type='running' AND distance_m>40000 AND date<? ORDER BY duration_s",
            (date,)).fetchall()
    except Exception:      # noqa: BLE001
        return out
    if not rows:
        return out
    prev = rows[0]
    out["prev"] = dict(prev)
    out["prev_t"] = _num(prev["duration_s"])
    out["gain"] = out["prev_t"] - total_t
    for r in rows:
        if str(r["date"])[:4] == date[:4]:
            out["second"] = dict(r)
            out["second_t"] = _num(r["duration_s"])
            out["second_gain"] = out["second_t"] - total_t
            break
    return out


# ---------------------------------------------------------------- SVG：配速柱
def pace_svg(a: dict, w: int = 952) -> str:
    blocks = a["blocks"]
    if not blocks:
        return ""
    n = len(blocks)
    step = w / n
    base = 168
    minh, maxh = 44, 132
    p_min = min(b["pace"] for b in blocks)
    p_max = max(b["pace"] for b in blocks)

    def mix(c1, c2, k):
        c1 = tuple(int(c1[i:i + 2], 16) for i in (1, 3, 5))
        c2 = tuple(int(c2[i:i + 2], 16) for i in (1, 3, 5))
        return "#%02X%02X%02X" % tuple(int(round(x + (y - x) * k)) for x, y in zip(c1, c2))

    best_i = min(range(n), key=lambda i: blocks[i]["pace"])
    out = []
    bw = min(64, step - 30)
    for i, b in enumerate(blocks):
        k = (p_max - b["pace"]) / max(0.001, p_max - p_min) if n > 1 else 0.5
        bh = minh + k * (maxh - minh)
        cx = step * i + step / 2
        x0 = cx - bw / 2
        y0 = base - bh
        col = GOLD if i == best_i else mix("#43698C", ACC, min(1.0, k * 1.15))
        out.append(
            f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{bw}" height="{bh:.1f}" rx="7" '
            f'fill="{col}" opacity="{0.95 if i == best_i else 0.9}"/>'
            f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{bw}" height="3" rx="1.5" fill="rgba(255,255,255,.35)"/>'
            f'<text x="{cx:.1f}" y="{y0 - 9:.1f}" text-anchor="middle" font-size="14" '
            f'font-weight="700" fill="#EAF2FA">{pace_txt(b["pace"])}</text>'
            f'<text x="{cx:.1f}" y="{base + 22:.1f}" text-anchor="middle" font-size="15" '
            f'font-weight="800" fill="#E8F0F8">{mmss(b["t"])}</text>'
            f'<text x="{cx:.1f}" y="{base + 40:.1f}" text-anchor="middle" font-size="11.5" '
            f'fill="#7E8FA2">{esc(b["label"])}</text>')
        if i == best_i:
            out.append(f'<rect x="{x0 - 3:.1f}" y="{y0 - 3:.1f}" width="{bw + 6}" height="{bh + 6:.1f}" '
                       f'rx="9" fill="none" stroke="{GOLD}" stroke-width="1.4" stroke-dasharray="3 3"/>')
    out.append(f'<line x1="0" y1="{base}" x2="{w}" y2="{base}" stroke="rgba(255,255,255,.14)" stroke-width="1"/>')
    return (f'<svg width="{w}" height="222" viewBox="0 0 {w} 222" '
            f'xmlns="http://www.w3.org/2000/svg">{"".join(out)}</svg>')


# ---------------------------------------------------------------- SVG：轨迹
def route_svg(a: dict, ev: dict, w: int = 430, h: int = 236) -> str:
    rt = a["route"]
    lat, lon = rt.get("lat") or [], rt.get("lon") or []
    if len(lat) < 10:
        return ""
    lat0 = sum(lat) / len(lat)
    kx = math.cos(math.radians(lat0))
    lmin, lmax = min(lon), max(lon)
    amin, amax = min(lat), max(lat)
    xs = [(lo - lmin) * kx for lo in lon]
    ys = [amax - la for la in lat]
    span_x, span_y = max(xs) or 1e-9, max(ys) or 1e-9
    pad_x, pad_y = 34, 26
    sc = min((w - pad_x * 2) / span_x, (h - pad_y * 2) / span_y)
    ox = (w - span_x * sc) / 2
    oy = (h - span_y * sc) / 2
    px = [ox + x * sc for x in xs]
    py = [oy + y * sc for y in ys]
    step = max(1, len(px) // 360)
    pts = " ".join(f"{px[i]:.1f},{py[i]:.1f}" for i in range(0, len(px), step))
    d = rt.get("d") or []
    dots = []
    tot_km = int(a["total_d"] // 1000)
    for k in (10, 20, 30, 40, 50):
        if k >= tot_km - 1 or len(d) < 2 or not d:
            continue
        j = min(range(len(d)), key=lambda i: abs(d[i] - k * 1000))
        dots.append(f'<circle cx="{px[j]:.1f}" cy="{py[j]:.1f}" r="3" fill="#0A1018" '
                    f'stroke="#DCE8F4" stroke-width="1.4"/>'
                    f'<text x="{px[j] + 6:.1f}" y="{py[j] - 5:.1f}" font-size="10" '
                    f'fill="#A9B9CB" font-weight="600">{k}</text>')
    sx, sy, fx, fy = px[0], py[0], px[-1], py[-1]
    s_lab = ("起点 · " + str(ev.get("start_venue"))) if ev.get("start_venue") else "起点"
    f_lab = ("终点 · " + str(ev.get("finish_venue"))) if ev.get("finish_venue") else "终点"
    s_anchor = "start" if sx < w * 0.6 else "end"
    s_dx = 12 if s_anchor == "start" else -12
    f_anchor = "end" if fx > w * 0.45 else "start"
    f_dx = -12 if f_anchor == "end" else 12
    return f'''<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <linearGradient id="rtg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="{BLUE}"/><stop offset="1" stop-color="{ACC}"/>
    </linearGradient>
    <filter id="rglow" x="-20%" y="-20%" width="140%" height="140%">
      <feGaussianBlur stdDeviation="4"/></filter>
  </defs>
  <polyline points="{pts}" fill="none" stroke="{ACC}" stroke-opacity=".22"
    stroke-width="9" stroke-linejoin="round" stroke-linecap="round" filter="url(#rglow)"/>
  <polyline points="{pts}" fill="none" stroke="url(#rtg)" stroke-width="2.6"
    stroke-linejoin="round" stroke-linecap="round"/>
  {"".join(dots)}
  <circle cx="{sx:.1f}" cy="{sy:.1f}" r="7" fill="#0A1018" stroke="{ACC}" stroke-width="3"/>
  <circle cx="{sx:.1f}" cy="{sy:.1f}" r="2.4" fill="{ACC}"/>
  <text x="{sx + s_dx:.1f}" y="{sy - 12:.1f}" font-size="12" font-weight="700"
    fill="{ACC}" text-anchor="{s_anchor}">{esc(s_lab)}</text>
  <circle cx="{fx:.1f}" cy="{fy:.1f}" r="7.5" fill="#0A1018" stroke="{GOLD}" stroke-width="3"/>
  <circle cx="{fx:.1f}" cy="{fy:.1f}" r="2.6" fill="{GOLD}"/>
  <text x="{fx + f_dx:.1f}" y="{fy - 14:.1f}" font-size="12" font-weight="700"
    fill="{GOLD}" text-anchor="{f_anchor}">{esc(f_lab)}</text>
</svg>'''


# ---------------------------------------------------------------- SVG：心率
def hr_svg(a: dict, avg_hr: float, w: int = 430, h: int = 236) -> str:
    pairs = a["pairs"]
    if len(pairs) < 20:
        return ""
    T = [t for t, _ in pairs]
    H_ = [h for _, h in pairs]
    tmax = T[-1] or 1.0
    lo, hi = 120.0, max(200.0, max(H_) + 3)
    padl, padr, padt, padb = 14, 40, 26, 30

    def X(t):
        return padl + (t / tmax) * (w - padl - padr)

    def Y(v):
        return padt + (hi - v) / (hi - lo) * (h - padt - padb)

    step = max(1, len(T) // 150)
    idx = list(range(0, len(T), step))
    if idx[-1] != len(T) - 1:
        idx.append(len(T) - 1)
    pts = " ".join(f"{X(T[i]):.1f},{Y(H_[i]):.1f}" for i in idx)
    area = f"{X(T[0]):.1f},{Y(lo):.1f} " + pts + f" {X(T[-1]):.1f},{Y(lo):.1f}"
    avg = avg_hr or (sum(H_) / len(H_))
    half_x = X(a["half_t"])
    lines = [
        f'<line x1="{padl}" y1="{Y(avg):.1f}" x2="{w - padr + 4}" y2="{Y(avg):.1f}" '
        f'stroke="rgba(255,255,255,.28)" stroke-width="1" stroke-dasharray="4 4"/>',
        f'<text x="{w - padr + 8}" y="{Y(avg) + 4:.1f}" font-size="11" fill="#8B9AAC" '
        f'font-weight="600">均 {avg:.0f}</text>',
        f'<line x1="{half_x:.1f}" y1="{padt - 4}" x2="{half_x:.1f}" y2="{h - padb}" '
        f'stroke="rgba(255,255,255,.20)" stroke-width="1" stroke-dasharray="3 4"/>',
        f'<text x="{half_x - 6:.1f}" y="{padt - 8}" font-size="11" fill="#8B9AAC" '
        f'text-anchor="end">半程 {hms(a["half_t"])}</text>',
    ]
    return f'''<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <linearGradient id="hra" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="{BLUE}" stop-opacity=".45"/>
      <stop offset="1" stop-color="{BLUE}" stop-opacity="0"/>
    </linearGradient>
  </defs>
  <polygon points="{area}" fill="url(#hra)"/>
  <polyline points="{pts}" fill="none" stroke="{BLUE}" stroke-width="2.4"
    stroke-linejoin="round" stroke-linecap="round"/>
  {"".join(lines)}
  <circle cx="{X(T[-1]):.1f}" cy="{Y(H_[-1]):.1f}" r="4.2" fill="{GOLD}" stroke="#0A1018" stroke-width="1.6"/>
  <text x="{X(T[-1]) - 8:.1f}" y="{Y(H_[-1]) - 12:.1f}" font-size="12" font-weight="700"
    fill="{GOLD}" text-anchor="end">{max(H_):.0f} 峰值</text>
  <text x="{padl}" y="{h - 8}" font-size="11" fill="#738396">0</text>
  <text x="{w - padr}" y="{h - 8}" font-size="11" fill="#738396" text-anchor="end">终点</text>
</svg>'''


# ---------------------------------------------------------------- 教练点评
def coach_rows(a: dict, ev: dict, ctx: dict) -> list[tuple[str, str, str]]:
    rows: list[tuple[str, str, str]] = []
    tgt = _num(ev.get("goal_s"))
    finish = a["total_t"]
    far = a["blocks"]
    # ① 节奏
    if far and a["km"]:
        diff = a["half_t"] - a["second_t"]
        ratio = diff / a["half_t"] if a["half_t"] else 0.0
        if ratio > 0.02:
            head = "教科书式负分段"
        elif ratio > 0.008:
            head = "小幅负分段"
        elif ratio < -0.012:
            head = "前快后慢"
        else:
            head = "全程匀速"
        best_i = min(range(len(far)), key=lambda i: far[i]["pace"])
        best = far[best_i]
        bits = []
        if a["slow"] is not None:
            bits.append(f"首 km {pace_txt(a['slow']['t'])} 起步")
        bits.append(f"{esc(best['label'])} 跑到最快 {pace_txt(best['pace'])}/km")
        if a["cad_avg"]:
            bits.append(f"步频全程 {a['cad_avg']:.0f} spm")
        else:
            bits.append(f"后半 {hms(a['second_t'])} 比前半 {hms(a['half_t'])} "
                        + (f"快 {mmss(diff)}" if diff > 0 else f"慢 {mmss(-diff)}"))
        rows.append(("节奏", "t1",
                     f"<b>{head}</b>：" + "，".join(bits)
                     + (f"；后半 {hms(a['second_t'])} 比前半 {hms(a['half_t'])} "
                        + (f"快 {mmss(diff)}" if diff > 0 else f"慢 {mmss(-diff)}") + "。"
                        if a["cad_avg"] else "。")))
    # ② 心率
    if a["hr_first"] and a["hr_second"]:
        d = a["hr_second"] - a["hr_first"]
        if d >= 8:
            tail = "配速与心率同步抬升，后程顶住了强度"
        elif d <= -2:
            tail = "后程心率回落，节奏收着跑"
        else:
            tail = "前后心率平稳，体感控制得很好"
        rows.append(("心率", "t2",
                     f"前半均 <b>{a['hr_first']:.0f}</b> → 后半均 <b>{a['hr_second']:.0f}</b> bpm，"
                     f"峰值 <b>{a['hr_max']:.0f}</b> bpm；{tail}。"))
    # ③ 环境
    wx = a["weather"]
    if wx and wx.get("temp_c") is not None:
        tc = _num(wx.get("temp_c"))
        feels = wx.get("feels_c")
        bits = [f"{tc:.1f}°C" + (f" / 体感 {_num(feels):.1f}°C" if feels is not None else "")]
        if wx.get("text"):
            txt = str(wx.get("text"))
            sky = {"Cloudy": "多云", "Clear": "晴", "Sunny": "晴", "Rain": "雨",
                   "Partly Cloudy": "多云", "Overcast": "阴"}.get(txt, esc(txt))
            bits.append(sky)
        if wx.get("wind_speed"):
            wind = {"nw": "西北风", "n": "北风", "ne": "东北风", "e": "东风",
                    "se": "东南风", "s": "南风", "sw": "西南风", "w": "西风"}.get(
                        str(wx.get("wind_dir") or "").lower(), "风")
            bits.append(f"{wind} {_num(wx.get('wind_speed')):.0f} km/h")
        if wx.get("humidity"):
            bits.append(f"湿度 {_num(wx.get('humidity')):.0f}%")
        if tc <= 10:
            note = "低温低湿利于后程散热，前段偏慢也含热身因素"
        elif tc <= 20:
            note = "气温适宜，利于稳定输出"
        else:
            note = "气温偏高，后程注意补给与降温"
        rows.append(("环境", "t3", "、".join(bits) + f"：{note}。"))
    # ④ 坐标（目标 / PB）
    parts = []
    if ctx.get("prev") and ctx.get("gain", 0) > 0:
        pdate = str(ctx['prev'].get('date') or '')[:10]
        s = f"较此前最好 {hms(ctx['prev_t'])}（{pdate}）快 <b>{mmss(ctx['gain'])}</b>"
        if a["is_full"] and finish < 3 * 3600:
            s += "，<b>首次破三</b>"
        parts.append(s)
    if ctx.get("second") and ctx.get("second_gain", 0) > 0:
        sdate = str(ctx['second'].get('date') or '')[:10]
        parts.append(f"今年第二好（{sdate}）快 {mmss(ctx['second_gain'])}")
    if tgt:
        d = tgt - finish
        parts.append(f"{'较赛前目标' if parts else '比赛前目标'} {hms(tgt)} "
                     + (f"快 <b>{mmss(d)}</b>" if d >= 0 else f"慢 {mmss(-d)}"))
    if parts:
        rows.append(("坐标", "t4", "；".join(parts) + "。"))
    # ⑤ 里程 / 海拔
    if a.get("official") and a["total_d"]:
        extra = a["total_d"] / 1000.0 - a["official"]
        s = (f"手表 {a['total_d'] / 1000:.2f} km vs 标准 {a['official']:.3f}".rstrip("0").rstrip(".")
             + f" km（{'+' if extra >= 0 else ''}{extra:.2f} km / {extra / a['official'] * 100:+.1f}%），"
             f"完赛用时按计时 <b>{hms(finish)}</b> 计")
        if a.get("ele_min") is not None:
            s += f"；全程海拔 {a['ele_min']:.0f}–{a['ele_max']:.0f} m、累计爬升 +{a.get('gain', 0):.0f} m"
            if a.get("gain", 0) < 80 and a["total_d"] > 40000:
                s += "，基本无坡"
        rows.append(("里程", "t5", s + "。"))
    # ⑥ 技术
    if a["cad_avg"] and a["stride_avg"]:
        ft = a["fast"]["stride"] if a["fast"] else 0
        st = a["km"][0].get("stride") if a["km"] else 0
        s = (f"步频 {a['cad_avg']:.1f} spm、平均步幅 <b>{a['stride_avg']:.2f} m</b>")
        if st and ft:
            s += f"；从首 km 的 {st / 100:.2f} m 拉开到最快段的 {ft / 100:.2f} m，提速靠步幅而不是乱频"
        rows.append(("技术", "f1", s + "。"))
    return rows


# ---------------------------------------------------------------- 页面
def html(store, slug: str | None = None) -> str:
    """生成赛事分析一图流 HTML（1080×1920）。slug 不存在 / 活动未找到时抛 ValueError。"""
    from . import event as E

    ev = E.load_event(slug)
    if not ev:
        raise ValueError("找不到这场赛事")
    act = find_activity(store, ev)
    if not act:
        raise ValueError("比赛日前后没有活动记录，先同步一次再来生成")
    aid = str(act.get("activity_id") or "")
    detail = store.get_detail(aid) if aid else None
    a = analyze(act, detail or {}, ev)
    ctx = pb_context(store, act, a["total_t"])
    wx = a["weather"] or {}
    finish = a["total_t"]
    tgt = _num(ev.get("goal_s"))
    vs_target = tgt - finish if tgt else 0
    title = str(ev.get("name") or ev.get("short") or "赛事").split(" · ")[0]
    venue = str(ev.get("venue") or "")
    date_s = str(ev.get("date") or "")
    year = date_s[:4]
    avg_pace = finish / (a["total_d"] / 1000.0) if a["total_d"] else 0
    avg_hr = _num(act.get("avg_hr"))
    has_detail = bool(detail)
    has_splits = len(a["km"]) >= 3 and bool(a["blocks"])
    has_route = len(a["route"].get("lat") or []) >= 10
    has_hr = len(a["pairs"]) >= 20
    neg = a["half_t"] - a["second_t"]

    # 标题副信息
    meta_bits = []
    if a.get("official"):
        nm = "全程马拉松" if a["is_full"] else (f"{a['official']:g} KM")
        meta_bits.append(f"{nm} {a['official']:g} KM" if a["is_full"] else f"{nm}")
    if ev.get("start_time"):
        meta_bits.append(f"{ev['start_time']} 起跑")
    if venue:
        meta_bits.append(esc(venue))
    if wx.get("temp_c") is not None:
        sky = {"Cloudy": "多云", "Clear": "晴", "Sunny": "晴"}.get(str(wx.get("text") or ""), "")
        meta_bits.append((sky + " " if sky else "") + f"{_num(wx.get('temp_c')):.1f}°C")
    meta_line = " · ".join(meta_bits)

    # chips
    chips = []
    if a["is_full"] and finish < 3 * 3600:
        chips.append('<span class="chip gold">SUB-3 破三</span>')
    if ctx.get("gain", 0) > 0:
        chips.append(f'<span class="chip teal">全马 PB {signed(-ctx["gain"])}</span>')
    elif a["is_full"] and finish < 3 * 3600:
        chips.append('<span class="chip teal">全马 SUB-3</span>')
    if tgt:
        chips.append(f'<span class="chip ghost">目标 {hms(tgt)} · '
                     + (f'快 {mmss(vs_target)}' if vs_target >= 0 else f'慢 {mmss(-vs_target)}')
                     + '</span>')
    if not chips:
        chips.append(f'<span class="chip teal">完赛 {hms(finish)}</span>')

    # 速览 tiles
    tiles = [(f"{a['total_d'] / 1000:.2f}", "km", "实测距离",
              f"标准 {a['official']:.3f}".rstrip("0").rstrip(".") + " km" if a.get("official") else "")]
    tiles.append((pace_txt(avg_pace), "/km", "平均配速", f"{round(avg_pace)} s/km"))
    if avg_hr:
        tiles.append((f"{avg_hr:.0f}", "bpm", "平均心率",
                      f"峰值 {a['hr_max']:.0f}" if a["hr_max"] else ""))
    if a["cad_avg"]:
        tiles.append((f"{a['cad_avg']:.0f}", "spm", "平均步频", ""))
    if a.get("gain") is not None and a.get("ele_min") is not None:
        tiles.append((f"+{a['gain']:.0f}", "m", "累计爬升",
                      f"海拔 {a['ele_min']:.0f}–{a['ele_max']:.0f} m"))
    if wx.get("temp_c") is not None:
        sub = f"体感 {_num(wx.get('feels_c')):.1f}°C" if wx.get("feels_c") is not None else ""
        tiles.append((f"{_num(wx.get('temp_c')):.1f}", "°C", "气温", sub))
    if len(tiles) < 4:
        tiles.append((f"{_num(act.get('calories')):.0f}", "kcal", "消耗", ""))

    tiles_html = "".join(
        f'<div class="tile"><small>{esc(label)}</small><b>{esc(val)}<em>{esc(unit)}</em></b>'
        f'<u>{esc(sub)}</u></div>' for val, unit, label, sub in tiles)

    # 配速卡
    pace_card = ""
    if has_splits:
        rows_split = (
            f'<div class="srow"><div class="lab">前半程</div>'
            f'<div class="track"><div class="fill" style="width:{a["half_t"] / a["total_t"] * 100:.1f}%;'
            f'background:linear-gradient(90deg,#3B6E9C,{BLUE})"></div></div>'
            f'<div class="tm">{hms(a["half_t"])}</div>'
            f'<div class="pc">{pace_txt(a["half_t"] / a["half_km"])}/km</div></div>'
            f'<div class="srow"><div class="lab">后半程</div>'
            f'<div class="track"><div class="fill" style="width:{a["second_t"] / a["total_t"] * 100:.1f}%;'
            f'background:linear-gradient(90deg,{ACC},#9BF0C8)"></div></div>'
            f'<div class="tm">{hms(a["second_t"])}</div>'
            f'<div class="pc">{pace_txt(a["second_t"] / a["half_km"])}/km</div></div>')
        best_i = min(range(len(a["blocks"])), key=lambda i: a["blocks"][i]["pace"])
        best = a["blocks"][best_i]
        note_bits = []
        if neg > 0:
            note_bits.append(f'后半程比前半程快 <b>{mmss(neg)}</b>（{neg / a["half_t"] * 100:.1f}%）')
        elif neg < 0:
            note_bits.append(f'前半程比后半程快 <b>{mmss(-neg)}</b>')
        else:
            note_bits.append("前后半程用时持平")
        if a["slow"] is not None and a["fast"] is not None:
            note_bits.append(f'首 km {pace_txt(a["slow"]["t"])}、{a["fast"]["idx"]}K 最快 '
                             f'{pace_txt(a["fast"]["t"])}；{esc(best["label"])} 分段最快 '
                             f'<b>{pace_txt(best["pace"])}/km</b>')
        tag_txt = "负分段 NEGATIVE SPLIT" if neg > 0 else ("正分段 POSITIVE SPLIT" if neg < 0 else "匀速 EVEN PACE")
        pace_card = f'''
    <div class="card pace">
      <div class="hd">
        <div class="hl"><i>01</i><b>配速复盘</b><span>5 KM 分段 · 每段用时与配速</span></div>
        <div class="tag">{tag_txt}</div>
      </div>
      <div class="split">{rows_split}
        <div class="snote">{'，'.join(note_bits)}。</div>
      </div>
      <div class="chart">{pace_svg(a)}</div>
    </div>'''

    # 双卡片：轨迹 + 心率
    dual_card = ""
    if has_route:
        map_note = (f"<b>{esc(ev.get('start_venue') or '起点')}</b> 起跑 → "
                    f"<b>{esc(ev.get('finish_venue') or '终点')}</b> 冲线")
        if a.get("ele_min") is not None:
            map_note += (f" · 海拔 {a['ele_min']:.0f}–{a['ele_max']:.0f} m，"
                         f"累计爬升 +{a.get('gain', 0):.0f} m")
        hr_card = ""
        if has_hr:
            hr_card = f'''
      <div class="card">
        <div class="hd">
          <div class="hl"><i>03</i><b>心率曲线</b><span>全程 {a['hr_max']:.0f} 峰值</span></div>
          <div class="tag" style="color:{BLUE};background:rgba(95,168,224,.09);border-color:rgba(95,168,224,.34)">前低后高</div>
        </div>
        <div class="chart2">{hr_svg(a, avg_hr)}</div>
        <div class="foot2">前半均 <b>{a['hr_first']:.0f}</b> → 后半均 <b>{a['hr_second']:.0f}</b> bpm，峰值 <b>{a['hr_max']:.0f}</b>。</div>
      </div>'''
        dual_card = f'''
    <div class="dual">
      <div class="card">
        <div class="hd">
          <div class="hl"><i>02</i><b>赛道轨迹</b><span>GPS {a['total_d'] / 1000:.2f} km</span></div>
          <div class="tag" style="color:{ACC}">{esc(venue or '赛道')}</div>
        </div>
        <div class="chart2">{route_svg(a, ev)}</div>
        <div class="foot2">{map_note}</div>
      </div>{hr_card}
    </div>'''

    cps_card = ""
    if a["cps"]:
        cps_card = ('<div class="card cps">' + "".join(
            f'<div class="cp"><div class="cp-k">{esc(k)}</div><div class="cp-t">{esc(t)}</div>'
            f'<div class="cp-p">{esc(p)}</div></div>' for k, t, p in a["cps"]) + '</div>')

    rows_c = coach_rows(a, ev, ctx)
    if rows_c:
        cls = {"t1": "t1", "t2": "t2", "t3": "t3", "t4": "t4", "t5": "t5", "f1": "t1"}
        coach_html = "".join(
            f'<div class="row"><span class="tag2 {cls.get(c, "t5")}">{esc(tag)}</span>'
            f'<div>{body}</div></div>' for tag, c, body in rows_c)
        coach_card = f'''
    <div class="card coach">
      <div class="hd">
        <div class="hl"><i>04</i><b>教练点评</b><span>数据讲述的这场比赛</span></div>
        <div class="tag">RACE NARRATIVE</div>
      </div>
      <div class="cbody">{coach_html}</div>
    </div>'''
    else:
        why = ("这场比赛还没有分段明细：在「历史」里打开一次这次活动补明细，再回来生成。"
               if not has_detail else "明细里的数据太少，暂时只能生成基础成绩。")
        coach_card = ('<div class="card coach" style="height:auto"><div class="hd">'
                      '<div class="hl"><i>04</i><b>教练点评</b></div></div>'
                      f'<div class="cbody"><div class="row"><div>{esc(why)}</div></div></div></div>')

    # PB 印章：全马有 PB / 破三才出，否则放赛事等级印章
    if (ctx.get("gain", 0) > 0) or (a["is_full"] and finish < 3 * 3600):
        seal_big, seal_sub = "PB", ("个人最好 · SUB-3" if a["is_full"] and finish < 3 * 3600 else "个人最好")
    else:
        seal_big, seal_sub = "FINISH", "完赛纪念"
    seal = f'''<div class="seal">
        <svg viewBox="0 0 168 168" xmlns="http://www.w3.org/2000/svg">
          <circle cx="84" cy="84" r="80" fill="rgba(246,196,83,.06)" stroke="{GOLD}" stroke-width="1.6" stroke-dasharray="6 5"/>
          <circle cx="84" cy="84" r="70" fill="none" stroke="rgba(246,196,83,.35)" stroke-width="1"/>
        </svg>
        <b><i>{seal_big}</i><u>{esc(seal_sub)}</u></b>
      </div>'''

    # 时间大字
    fh, fr = divmod(int(round(finish)), 3600)
    fm, fs = divmod(fr, 60)
    big = f"{fh}:{fm:02d}<span>:</span>{fs:02d}"

    strip_cols = f"repeat({len(tiles)},1fr)"
    css = f"""
*{{box-sizing:border-box;margin:0;padding:0}}
html,body{{background:#04070C}}
.poster{{width:{W}px;height:{H}px;position:relative;overflow:hidden;
  background:
    radial-gradient(820px 460px at 12% 6%,rgba(84,214,160,.13),transparent 62%),
    radial-gradient(760px 520px at 96% 38%,rgba(95,168,224,.10),transparent 65%),
    linear-gradient(180deg,#080E16 0%,#060A10 58%,#05080D 100%);
  color:#EDF4FA;font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;
  font-variant-numeric:tabular-nums}}
.grid{{position:absolute;inset:0;
  background-image:linear-gradient(rgba(255,255,255,.045) 1px,transparent 1px),
                   linear-gradient(90deg,rgba(255,255,255,.045) 1px,transparent 1px);
  background-size:54px 54px;
  -webkit-mask-image:linear-gradient(180deg,#000 0%,transparent 42%);
          mask-image:linear-gradient(180deg,#000 0%,transparent 42%)}}
.inner{{position:relative;z-index:2;height:100%;padding:40px 44px 0;display:flex;flex-direction:column}}
.topbar{{display:flex;justify-content:space-between;align-items:center;height:22px}}
.kick{{font-size:13px;font-weight:700;letter-spacing:4px;color:{ACC}}}
.kick i{{font-style:normal;color:#7D8EA2;letter-spacing:2px;margin-left:12px;font-weight:600}}
.toprt{{font-size:12.5px;color:#7E8FA2;letter-spacing:1.2px}}
.hero{{margin-top:16px;display:flex;justify-content:space-between;align-items:flex-start;height:302px}}
h1{{font-size:44px;line-height:1.12;font-weight:800;letter-spacing:1px;color:#F4F9FE}}
.meta{{margin-top:8px;font-size:14px;color:#8A9BAE;letter-spacing:.6px}}
.big{{margin-top:10px;font-size:152px;line-height:1.0;font-weight:800;letter-spacing:-3px;
  color:#F6FBFF;text-shadow:0 0 46px rgba(84,214,160,.22)}}
.big span{{color:{ACC};font-weight:700}}
.chips{{margin-top:10px;display:flex;gap:10px;align-items:center}}
.chip{{font-size:13px;font-weight:700;padding:6px 13px;border-radius:999px;letter-spacing:.6px}}
.chip.gold{{color:#4A2E05;background:linear-gradient(180deg,#FFE69A,#F3BE4A);
  box-shadow:0 0 0 1px #A16B12 inset}}
.chip.teal{{color:{ACC};background:rgba(84,214,160,.10);box-shadow:0 0 0 1px rgba(84,214,160,.45) inset}}
.chip.ghost{{color:#B7C6D6;background:rgba(255,255,255,.04);box-shadow:0 0 0 1px rgba(255,255,255,.14) inset}}
.hright{{display:flex;flex-direction:column;align-items:flex-end;flex:none;margin-top:20px;gap:16px}}
.seal{{width:168px;height:168px;position:relative;margin-top:0;flex:none}}
.seal svg{{position:absolute;inset:0}}
.seal b{{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;
  justify-content:center;line-height:1}}
.seal b i{{font-style:normal;font-size:44px;font-weight:800;color:{GOLD};letter-spacing:2px}}
.seal b u{{text-decoration:none;font-size:11.5px;color:#C7D3E0;margin-top:8px;letter-spacing:1.5px;font-weight:600}}
.strip{{margin-top:14px;display:grid;grid-template-columns:{strip_cols};gap:10px;height:96px}}
.tile{{background:rgba(14,21,31,.86);border:1px solid rgba(255,255,255,.07);border-radius:12px;
  padding:11px 12px 0;display:flex;flex-direction:column;justify-content:flex-start;position:relative;overflow:hidden}}
.tile:before{{content:"";position:absolute;left:0;top:0;width:26px;height:2px;background:{ACC};opacity:.8}}
.tile small{{font-size:11px;color:#7E8FA2;letter-spacing:1px}}
.tile b{{font-size:26px;font-weight:800;color:#F2F8FD;margin-top:3px;letter-spacing:-.2px}}
.tile b em{{font-style:normal;font-size:12px;color:#8FA1B4;font-weight:600;margin-left:3px}}
.tile u{{text-decoration:none;font-size:11px;color:#6E7F93;margin-top:2px}}
.card{{background:linear-gradient(180deg,rgba(15,22,32,.92),rgba(10,16,24,.92));
  border:1px solid rgba(255,255,255,.075);border-radius:16px;position:relative}}
.card:before{{content:"";position:absolute;left:18px;top:-1px;width:44px;height:2px;
  background:linear-gradient(90deg,{ACC},transparent)}}
.hd{{display:flex;align-items:center;justify-content:space-between;padding:18px 22px 0}}
.hl{{display:flex;align-items:baseline;gap:10px}}
.hl i{{font-style:normal;font-size:13px;font-weight:800;color:{ACC};letter-spacing:1px}}
.hl b{{font-size:23px;font-weight:800;letter-spacing:.5px}}
.hl span{{font-size:12.5px;color:#7E8FA2;letter-spacing:.8px;margin-left:2px}}
.tag{{font-size:11.5px;font-weight:700;letter-spacing:1.2px;color:{ACC};
  background:rgba(84,214,160,.09);border:1px solid rgba(84,214,160,.34);border-radius:999px;padding:4px 11px}}
.pace{{margin-top:14px;height:428px;padding-bottom:0}}
.split{{padding:12px 22px 0}}
.srow{{display:flex;align-items:center;gap:12px;height:26px}}
.srow .lab{{width:56px;font-size:13px;color:#93A4B7;font-weight:600}}
.srow .track{{flex:1;height:10px;border-radius:999px;background:rgba(255,255,255,.055);overflow:hidden}}
.srow .fill{{height:100%;border-radius:999px}}
.srow .tm{{width:84px;text-align:right;font-size:19px;font-weight:800;color:#EEF5FB}}
.srow .pc{{width:84px;text-align:right;font-size:12.5px;color:#8698AB;font-weight:600}}
.snote{{margin-top:8px;font-size:13.5px;color:#9FB0C2;letter-spacing:.3px}}
.snote b{{color:{GOLD};font-weight:700}}
.chart{{padding:6px 0 0 0;display:flex;justify-content:center}}
.dual{{margin-top:14px;display:flex;gap:16px;height:352px}}
.dual .card{{flex:1;padding-bottom:8px}}
.dual .chart2{{padding:6px 22px 0}}
.dual .foot2{{padding:6px 22px 0;font-size:12.5px;color:#8597AA;line-height:1.5}}
.dual .foot2 b{{color:#C4D3E2;font-weight:700}}
.cps{{margin-top:14px;height:122px;display:flex;align-items:stretch;padding:0 8px}}
.cp{{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:3px;position:relative}}
.cp+.cp:before{{content:"";position:absolute;left:0;top:22px;bottom:22px;width:1px;background:rgba(255,255,255,.07)}}
.cp-k{{font-size:12px;color:#7E8FA2;letter-spacing:1px;font-weight:600}}
.cp-t{{font-size:20px;font-weight:800;color:#EEF5FB;letter-spacing:.2px}}
.cp-p{{font-size:12px;color:{ACC};font-weight:700}}
.coach{{margin-top:14px;height:366px;padding-bottom:12px}}
.cbody{{padding:12px 22px 0;display:flex;flex-direction:column;gap:10px}}
.row{{display:flex;gap:10px;font-size:14.5px;line-height:1.5;color:#C9D6E4}}
.row .tag2{{flex:none;height:22px;min-width:46px;padding:0 8px;border-radius:6px;font-size:12px;
  font-weight:800;display:flex;align-items:center;justify-content:center;letter-spacing:1px;margin-top:1px}}
.t1{{background:rgba(84,214,160,.14);color:{ACC}}}
.t2{{background:rgba(95,168,224,.16);color:{BLUE}}}
.t3{{background:rgba(246,196,83,.15);color:{GOLD}}}
.t4{{background:rgba(255,154,90,.15);color:{WARM}}}
.t5{{background:rgba(255,255,255,.08);color:#B9C8D8}}
.row b{{color:#F0F6FC;font-weight:700}}
.foot{{margin-top:auto;height:34px;display:flex;justify-content:space-between;align-items:center;
  padding-bottom:10px;font-size:11.5px;color:#5F7084;letter-spacing:1.4px}}
.foot b{{color:#9FB0C2;font-weight:700;letter-spacing:2px}}
"""

    right_top = f"{date_s} · {ev.get('start_time') or ''} 起跑" + (f" · {venue}" if venue else "")
    today = dt.date.today().isoformat()
    body = f"""
<div class="poster" data-gc-canvas>
  <div class="grid"></div>
  <div class="inner">
    <div class="topbar">
      <div class="kick">RACE REPORT<i>{esc(title)}</i></div>
      <div class="toprt">{esc(right_top.strip(' ·'))}</div>
    </div>

    <div class="hero">
      <div>
        <h1>{esc(title)}</h1>
        <div class="meta">{meta_line}</div>
        <div class="big">{big}</div>
        <div class="chips">{"".join(chips)}</div>
      </div>
      <div class="hright">{_RSIG.html(2, name_color="#D6E2EF", name_size=20, max_name_px=170, gap=10)}{seal}</div>
    </div>

    <div class="strip">{tiles_html}</div>
    {pace_card}
    {dual_card}
    {cps_card}
    {coach_card}

    <div class="foot">
      <b>RUNNERCOACH · 赛事分析一图流</b>
      <span>数据源：Garmin 活动记录 {esc(aid)} · 赛事档案 {esc(ev.get('slug') or '')} · {today} 生成</span>
    </div>
  </div>
</div>"""
    return (f'<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
            f'<title>{esc(title)} · 赛事分析一图流</title><style>{css}</style></head>'
            f'<body>{body}{_EXPORT_PROBE}</body></html>')


def render(store, slug: str | None, out_path: Path) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html(store, slug), encoding="utf-8")
    return out_path

# -*- coding: utf-8 -*-
"""年报一图流：把 12 屏故事压成一张 1080×1920 的高密度海报。

为什么是单张固定画布（2026-12-28 用户确认方案 A）
------------------------------------------------
`docs/年报功能调研.md` §8.3 明确「不做长图，传播以单屏为单位」——反对的是
把 12 屏拼成一条滚动长图（数字被摊平、打开率低），不是反对一张固定尺寸的
海报。所以这里做 1080×1920（与「今日一图流」`card.py` 同画幅）：内容层仍按
360×640 逻辑像素设计，外层 `transform:scale(3)`，与年报分享卡 `share_html`
同一条渲染管线。

信息分层（与版面自上而下一致）
------------------------------
1. 身份锚：年份、第 N 个跑步年、关键词主标签、总里程主数字、像素跑者
2. 总量四宫格：次数 / 时长 / 爬升 / 活跃天数
3. 时间图形带：12 月里程面积图 + 52 周 CTL 线
4. 成绩带（PB）：5K / 10K / 半马 / 全马 各自的当年最佳成绩（逐项列出，
   不再缩成「4 项」一个数；有几项列几项）
5. 强度带：轻松 / 阈值 / 间歇 三段堆叠条 + 三段百分比
6. 城市·赛事带：跑过的城市（个数 + 城市名）、今年参加的比赛（城市 + 赛事名 +
   距离）、大日子的海拔剖面；格子点阵用 `i:j` 网格坐标不依赖底图
7. 注脚：出勤率、周数、≥25 km 次数、常出发时刻、建议采纳率
8. 页脚：品牌 + 生成时间

口径与颜色
----------
- 数据只从 `yearreport.build()` 的 Facts 取，不新增口径、不编造数字；缺数据
  整块跳过（成绩/强度/城市/时间各自独立），不留空框。
- 颜色只用 `design.TOKENS` 的 token；整张图只有一个强调色（总成绩单章节色
  `--y-gold` = `yearui.THEMES[11]["acc"]`），强度三段用同一色相的透明度
  分层，避免「一屏多强调色」。
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

from . import design, yearart, yearreport
from .yearui import THEMES, _dur, _km, _md, _rgba, esc

W, H = 1080, 1920
LOGIC_W, LOGIC_H = 360, 640
TH = THEMES[11]                 # 总成绩单章节色：整张图只用这一个强调色

# 图形带 / 小图的统一尺寸（viewBox 宽高，逻辑 px）
BAND_W = 296
MONTH_H = 34
CTL_H = 20
GRID_W, GRID_H = 40, 28
PROF_H = 16

# 四个标准距离 → 显示名
PB_NAMES = {5.0: "5K", 10.0: "10K", 21.0975: "半马", 42.195: "全马"}


def _root_css() -> str:
    return (":root{"
            f"--acc:{TH['acc']};--acc2:{TH['acc2']};"
            f"--soft:{_rgba(TH['acc'], .16)};--soft2:{_rgba(TH['acc2'], .10)};"
            f"--bg1:{TH['bg1']};--bg2:{TH['bg2']};"
            "}")


CSS = """
*{box-sizing:border-box}
html,body{margin:0;padding:0;background:var(--bg);width:1080px;height:1920px;overflow:hidden}
body{color:var(--ink);
  font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;
  -webkit-font-smoothing:antialiased}
.yc{position:relative;width:360px;height:640px;padding:14px 20px 10px;
  transform:scale(3);transform-origin:top left;
  background:
    radial-gradient(120% 68% at 86% -8%, var(--soft) 0%, transparent 58%),
    radial-gradient(90% 58% at -10% 106%, var(--soft2) 0%, transparent 62%),
    linear-gradient(180deg, var(--bg1) 0%, var(--bg) 100%);
  display:flex;flex-direction:column;gap:4px;overflow:hidden}
.yc>*{flex:0 0 auto;position:relative;z-index:1}
.yc::before{content:attr(data-year);position:absolute;right:-8px;bottom:34px;
  font-size:118px;font-weight:800;letter-spacing:-7px;line-height:1;
  color:var(--acc);opacity:.045;pointer-events:none;z-index:0}
.yc-head{display:flex;align-items:flex-start;justify-content:space-between;gap:6px}
.yc-main{min-width:0}
.yc-side{flex:0 0 auto}
.yc-kick{font-size:11px;letter-spacing:1.2px;color:var(--acc);opacity:.86}
.yc-big{font-size:40px;font-weight:700;letter-spacing:-1.6px;line-height:1;
  font-variant-numeric:tabular-nums;margin-top:7px}
.yc-big .u{font-size:14px;color:var(--ink-3);font-weight:400;margin-left:4px;letter-spacing:0}
.yc-lead{font-size:12px;line-height:1.55;color:var(--ink-2);margin-top:4px}
.yc-tags{display:flex;align-items:center;gap:5px;margin-top:5px;flex-wrap:wrap}
.yc-tag{font-size:11px;color:var(--acc);background:var(--soft);border:1px solid var(--soft);
  padding:2px 8px;border-radius:999px;line-height:1.6}
.yc-chip{font-size:11px;color:var(--ink-2);border:1px solid var(--line-strong);
  padding:2px 8px;border-radius:999px;line-height:1.6}
.yc-run{image-rendering:pixelated;display:block}
.yc-kpi{display:grid;grid-template-columns:repeat(4,1fr);gap:1px;background:var(--line);
  border:1px solid var(--line);border-radius:14px;overflow:hidden}
.yc-kpi>div{background:var(--surface);padding:6px 8px 5px}
.yc-kpi b{display:block;font-size:17px;font-weight:700;letter-spacing:-.4px;
  font-variant-numeric:tabular-nums;line-height:1.2}
.yc-kpi b i{font-style:normal;font-size:11px;font-weight:400;color:var(--ink-3);margin-left:2px}
.yc-kpi small{display:block;font-size:11px;color:var(--ink-3);margin-top:1px}
.yc-kpi>div:first-child b{color:var(--acc)}
.yc-band{background:var(--surface);border:1px solid var(--line);border-radius:14px;padding:6px 12px}
.yc-h{display:flex;justify-content:space-between;align-items:baseline;gap:8px;
  font-size:11px;color:var(--ink-3);letter-spacing:.2px;margin-bottom:3px}
.yc-h em{font-style:normal;color:var(--ink-2);white-space:nowrap}
.yc-h2{margin-top:3px}
.yc-svg{display:block;width:100%;height:auto}
.yc-pb{display:grid;gap:1px;background:var(--line);border-radius:10px;overflow:hidden}
.yc-pb>div{background:var(--surface-2);padding:4px 6px}
.yc-pb b{display:block;font-size:11px;font-weight:400;color:var(--ink-3);line-height:1.3}
.yc-pb span{display:block;font-size:14px;font-weight:700;letter-spacing:-.3px;
  font-variant-numeric:tabular-nums;line-height:1.25;margin-top:1px}
.yc-pb>div:last-child span{color:var(--acc)}
.yc-zbar{display:flex;height:8px;gap:2px;margin-top:2px}
.yc-zbar i{display:block;height:100%;background:var(--acc);border-radius:2px}
.yc-pl{display:flex;gap:10px;align-items:center;margin-top:1px}
.yc-gmap{flex:0 0 40px;width:40px;height:28px}
.yc-cts{display:flex;flex-wrap:wrap;gap:2px 7px;min-width:0}
.yc-cts span{font-size:11px;color:var(--ink-2);line-height:1.5;white-space:nowrap}
.yc-cts span.more{color:var(--ink-3)}
.yc-race{display:flex;align-items:baseline;gap:6px;font-size:11px;line-height:1.5;
  margin-top:1px}
.yc-race b{flex:0 0 30px;font-weight:400;color:var(--ink-3)}
.yc-race em{flex:1;min-width:0;font-style:normal;color:var(--ink);
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.yc-race span{flex:0 0 auto;color:var(--ink-2);font-variant-numeric:tabular-nums}
.yc-fine{font-size:11px;line-height:1.5;color:var(--ink-3)}
.yc-fine b{color:var(--ink-2);font-weight:600}
.yc-foot{display:flex;justify-content:space-between;align-items:center;gap:8px;
  font-size:11px;color:var(--ink-3);border-top:1px solid var(--line);
  padding-top:7px;margin-top:auto}
"""


# ---------------------------------------------------------------------------
# 数字与文案格式
# ---------------------------------------------------------------------------

def _num(v) -> str:
    """四宫格用的紧凑数字：过万折成 25.8k，免得 4 列装不下。"""
    try:
        v = float(v or 0)
    except (TypeError, ValueError):
        return "0"
    if v >= 10000:
        return f"{v / 1000:.1f}k"
    if v >= 1000:
        return f"{v:,.0f}"
    return f"{v:.0f}"


def _short(s, n: int = 16) -> str:
    s = str(s or "").strip()
    return s if len(s) <= n else s[:n - 1] + "…"


def _ev_name(name: str) -> str:
    """活动名去掉「城市 - 」前缀，只留赛事/活动本身。"""
    n = str(name or "").strip()
    return n.split(" - ", 1)[1].strip() if " - " in n else n


# ---------------------------------------------------------------------------
# 图形（全部内联 SVG，无外链、无底图，省流代理不掐）
# ---------------------------------------------------------------------------

def _month_svg(f) -> str:
    """12 月里程：面积 + 折线 + 月均虚线 + 峰值锚点（与年报节奏屏同一画法）。"""
    ms = [m for m in (f.monthly or []) if m.get("km") is not None]
    vals = [float(m.get("km") or 0.0) for m in ms]
    if len(vals) < 2 or max(vals) <= 0:
        return ""
    W, H = BAND_W, MONTH_H
    mx = max(vals)
    n = len(vals)
    step = (W - 4) / (n - 1)
    pts = [(2 + i * step, H - 1 - vals[i] / mx * (H - 7)) for i in range(n)]
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    area = f"M2,{H} L" + " L".join(f"{x:.1f},{y:.1f}" for x, y in pts) + f" L{W - 2},{H} Z"
    avg = sum(vals) / n
    ay = H - 1 - avg / mx * (H - 7)
    pi = vals.index(mx)
    px, py = pts[pi]
    return (
        f'<svg class="yc-svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" aria-hidden="true">'
        '<defs><linearGradient id="ycArea" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0" stop-color="var(--acc)" stop-opacity=".36"/>'
        '<stop offset="1" stop-color="var(--acc)" stop-opacity="0"/></linearGradient></defs>'
        f'<line x1="2" y1="{ay:.1f}" x2="{W - 2}" y2="{ay:.1f}" '
        'stroke="var(--acc)" stroke-opacity=".38" stroke-width="1" stroke-dasharray="3 4"/>'
        f'<path d="{area}" fill="url(#ycArea)"/>'
        f'<polyline points="{line}" fill="none" stroke="var(--acc)" stroke-width="2" '
        'stroke-linecap="round" stroke-linejoin="round"/>'
        f'<circle cx="{px:.1f}" cy="{py:.1f}" r="6" fill="var(--acc)" fill-opacity=".16"/>'
        f'<circle cx="{px:.1f}" cy="{py:.1f}" r="2.6" fill="var(--acc)"/>'
        '</svg>')


def _ctl_svg(f) -> str:
    """52 周长期负荷（CTL）：一条线 + 末点，不和月度图抢主次。"""
    ws = [w for w in (f.load_weekly or []) if w.get("ctl") is not None]
    vals = [float(w.get("ctl") or 0.0) for w in ws]
    if len(vals) < 2 or max(vals) <= 0:
        return ""
    W, H = BAND_W, CTL_H
    mx = max(vals)
    step = (W - 4) / (len(vals) - 1)
    pts = [(2 + i * step, H - 3 - vals[i] / mx * (H - 7)) for i in range(len(vals))]
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    ex, ey = pts[-1]
    return (
        f'<svg class="yc-svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" aria-hidden="true">'
        f'<line x1="2" y1="{H - 2}" x2="{W - 2}" y2="{H - 2}" '
        'stroke="var(--line-strong)" stroke-width="1"/>'
        f'<polyline points="{line}" fill="none" stroke="var(--acc2)" stroke-width="1.5" '
        'stroke-opacity=".85" stroke-linecap="round" stroke-linejoin="round"/>'
        f'<circle cx="{ex:.1f}" cy="{ey:.1f}" r="2.2" fill="var(--acc2)"/>'
        '</svg>')


def _grid_svg(f) -> str:
    """探索格子点阵：直接用格子 id 的 i:j 网格坐标，不依赖底图。"""
    pts = []
    for c in (f.map_cells or []):
        try:
            i, j = str(c).split(":")
            pts.append((int(i), int(j)))
        except (TypeError, ValueError):
            continue
    if not pts:
        return ""
    allp = sorted(set(pts))
    i0 = min(p[0] for p in allp)
    i1 = max(p[0] for p in allp)
    j0 = min(p[1] for p in allp)
    j1 = max(p[1] for p in allp)
    cap = 900
    if len(allp) > cap:
        # 按格子坐标的确定性哈希抽样：每次渲染一致，分布也不偏
        allp = sorted(allp, key=lambda p: ((p[0] * 73856093) ^ (p[1] * 19349663)) & 0x7FFFFFFF)[:cap]
    gw = max(1, j1 - j0 + 1)
    gh = max(1, i1 - i0 + 1)
    s = min((GRID_W - 3) / gw, (GRID_H - 3) / gh)
    cell = max(1.2, s * 0.84)
    ox = (GRID_W - gw * s) / 2
    oy = (GRID_H - gh * s) / 2
    rects = []
    for i, j in allp:
        x = ox + (j - j0) * s
        y = oy + (i1 - i) * s
        rects.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{cell:.1f}" height="{cell:.1f}" rx=".5"/>')
    return (f'<svg viewBox="0 0 {GRID_W} {GRID_H}" width="{GRID_W}" height="{GRID_H}" aria-hidden="true">'
            f'<g fill="var(--acc)" fill-opacity=".72">{"".join(rects)}</g></svg>')


def _profile_svg(prof) -> str:
    pts = []
    for pair in (prof or []):
        try:
            pts.append((float(pair[0]), float(pair[1])))
        except (TypeError, ValueError, IndexError):
            continue
    if len(pts) < 2:
        return ""
    W, H = BAND_W, PROF_H
    x1 = max(p[0] for p in pts) or 1.0
    y0 = min(p[1] for p in pts)
    y1 = max(p[1] for p in pts)
    rng = max(1.0, y1 - y0)
    line = " ".join(
        f"{2 + p[0] / x1 * (W - 4):.1f},{H - 2 - (p[1] - y0) / rng * (H - 6):.1f}"
        for p in pts)
    return (f'<svg class="yc-svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" aria-hidden="true">'
            f'<line x1="2" y1="{H - 1.5}" x2="{W - 2}" y2="{H - 1.5}" '
            'stroke="var(--line-strong)" stroke-width="1"/>'
            f'<polyline points="{line}" fill="none" stroke="var(--acc)" stroke-width="1.5" '
            'stroke-linejoin="round" stroke-linecap="round"/>'
            '</svg>')


# ---------------------------------------------------------------------------
# 版面区块
# ---------------------------------------------------------------------------

def _head(f, kw) -> str:
    first_year = int(getattr(f, "first_year", 0) or f.year)
    nth = max(1, f.year - first_year + 1)
    avg = f.run_km / max(1, f.runs)
    p = (kw or {}).get("primary") or {}
    kid = str(p.get("id") or "start")
    tags = [f'<span class="yc-tag">{esc(p.get("label") or "年度跑者")}</span>']
    for s in ((kw or {}).get("secondary") or [])[:2]:
        tags.append(f'<span class="yc-chip">{esc(s.get("label") or "")}</span>')
    lead = f"{f.runs} 次 · 平均 {avg:.1f} km"
    if (f.longest or {}).get("km"):
        lead += f" · 最长 {float(f.longest['km']):.1f} km"
    return (
        '<div class="yc-head">'
        '<div class="yc-main">'
        f'<div class="yc-kick">{int(f.year)} · 第 {nth} 个跑步年</div>'
        f'<div class="yc-big">{_km(f.run_km)}<span class="u">km</span></div>'
        f'<div class="yc-lead">{esc(lead)}</div>'
        f'<div class="yc-tags">{yearart.badge(kid, 26)}' + "".join(tags) + '</div>'
        '</div>'
        f'<div class="yc-side">{yearart.runner(2, "yc-run")}</div>'
        '</div>')


def _kpi(f) -> str:
    cells = [
        (f"{int(f.runs)}", "次", "跑步次数"),
        (f"{f.hours:.0f}", "h", "总时长"),
        (_num(f.ascent), "m", "累计爬升"),
        (f"{int(f.active_days)}", "天", "活跃天数"),
    ]
    return ('<div class="yc-kpi">'
            + "".join(f'<div><b>{a}<i>{b}</i></b><small>{c}</small></div>'
                      for a, b, c in cells)
            + '</div>')


def _band(f) -> str:
    """时间图形带：月度里程 + 52 周 CTL，缺哪段少哪段。"""
    ms = [m for m in (f.monthly or []) if float(m.get("km") or 0) > 0]
    ws = [w for w in (f.load_weekly or []) if w.get("ctl") is not None]
    blocks = []
    if len(ms) >= 2:
        peak = max(ms, key=lambda m: float(m.get("km") or 0))
        blocks.append(
            '<div class="yc-h"><span>节奏 · 月度里程</span>'
            f'<em>{int(peak["month"])} 月最忙 {float(peak["km"]):.0f} km</em></div>'
            + _month_svg(f))
    if len(ws) >= 2:
        pkm = max((float(w.get("km") or 0) for w in ws), default=0.0)
        pctl = max(float(w.get("ctl") or 0) for w in ws)
        cls = "yc-h yc-h2" if blocks else "yc-h"
        blocks.append(
            f'<div class="{cls}"><span>负荷 · 52 周 CTL</span>'
            f'<em>峰值 {pctl:.0f} · 最拼一周 {pkm:.0f} km</em></div>'
            + _ctl_svg(f))
    if not blocks:
        return ""
    return '<div class="yc-band">' + "".join(blocks) + '</div>'


def _pb_band(f) -> str:
    """全年最快：5K/10K/半马/全马 逐项列出成绩，有几项列几项。"""
    pb = sorted((f.pb or []), key=lambda p: float(p.get("distance") or 0))[:4]
    if not pb:
        return ""
    cells = []
    for p in pb:
        d = round(float(p.get("distance") or 0), 4)
        nm = PB_NAMES.get(d) or f"{d:.0f}K"
        cells.append(f'<div><b>{nm}</b><span>{_dur(p.get("sec") or 0)}</span></div>')
    if int(f.pb_improved or 0) > 0:
        right = f'<em>{int(f.pb_improved)} 项比去年快</em>'
    else:
        right = '<em>各距离最快</em>'
    return ('<div class="yc-band">'
            f'<div class="yc-h"><span>全年最快 · {len(pb)} 项</span>{right}</div>'
            f'<div class="yc-pb" style="grid-template-columns:repeat({len(pb)},1fr)">'
            + "".join(cells) + '</div></div>')


def _zone_band(f) -> str:
    """强度结构：三段堆叠条 + 三段百分比（轻松/阈值/间歇）。"""
    z = f.zones or {}
    easy, thr, it = (max(0.0, float(z.get(k) or 0)) for k in ("easy", "thr", "it"))
    tot = easy + thr + it
    if tot <= 0:
        return ""
    return ('<div class="yc-band">'
            '<div class="yc-h"><span>强度结构</span>'
            f'<em>轻松 {easy / tot * 100:.0f}% · 阈值 {thr / tot * 100:.0f}% · '
            f'间歇 {it / tot * 100:.0f}%</em></div>'
            '<div class="yc-zbar">'
            f'<i style="flex:{easy:.3f};opacity:.95"></i>'
            f'<i style="flex:{thr:.3f};opacity:.62"></i>'
            f'<i style="flex:{it:.3f};opacity:.34"></i>'
            '</div></div>')


def _places_band(f) -> str:
    """跑过的城市 + 今年比赛（城市·赛事名·距离）+ 大日子海拔剖面。"""
    cities = f.cities or []
    races = list(f.races or [])
    lo = f.longest or {}
    bd = f.big_day or {}
    if not cities and not races and not (lo.get("km")):
        return ""

    # 头行：左「N 座城市 · M 场赛事」，右「格子 · 面积」
    left = []
    if cities:
        left.append(f"{len(cities)} 座城市")
    if races:
        left.append(f"{len(races)} 场赛事")
    right = []
    if f.cells:
        right.append(f"{int(f.cells):,} 格")
    if f.map_km2:
        right.append(f"{f.map_km2:.0f} km²")
    head = ('<div class="yc-h"><span>' + esc(" · ".join(left) or "大日子") + '</span>'
            + (f'<em>{esc(" · ".join(right))}</em>' if right else '') + '</div>')

    body = ""
    if cities and f.map_cells:
        names = [c.get("name") for c in cities[:6] if c.get("name")]
        extra = len(cities) - len(names)
        chips = "".join(f'<span>{esc(n)}</span>' for n in names)
        if extra > 0:
            chips += f'<span class="more">＋{extra}</span>'
        body += (f'<div class="yc-pl"><div class="yc-gmap">{_grid_svg(f)}</div>'
                 f'<div class="yc-cts">{chips}</div></div>')

    # 比赛列表：大日子那场排第一（带剖面），其余按日期倒序，最多 4 行
    big_ev = _ev_name(lo.get("name") or "") if lo else ""
    rs = sorted(races, key=lambda r: str(r.get("date") or ""), reverse=True)
    big_r = next((r for r in rs if str(r.get("name") or "") == big_ev), None)
    if big_r:
        rs = [big_r] + [r for r in rs if r is not big_r]
    elif lo and float(lo.get("km") or 0):
        rs = [{"date": lo.get("date") or "",
               "city": yearreport.city_of(lo.get("name") or ""),
               "name": big_ev, "km": float(lo.get("km") or 0)}] + rs
    for r in rs[:4]:
        d = str(r.get("date") or "")
        mon = f"{int(d[5:7])} 月" if len(d) >= 7 and d[5:7].isdigit() else ""
        city = str(r.get("city") or "")
        nm = str(r.get("name") or "")
        km = float(r.get("km") or 0)
        pre = f"{city} · " if city else ""
        body += (f'<div class="yc-race"><b>{mon}</b>'
                 f'<em>{esc(pre + nm)}</em>'
                 + (f'<span>{km:.1f} km</span>' if km > 0 else '') + '</div>')
        if r is big_r:
            body += _profile_svg(bd.get("profile") or [])

    if not body:
        return ""
    return '<div class="yc-band">' + head + body + '</div>'


def _fine(f, kw) -> str:
    """注脚两行：出勤/周数/长距离/常出发时刻 + 建议采纳或关键词证据。"""
    bits = []
    if f.days:
        bits.append(f'出勤 <b>{f.active_days / f.days * 100:.0f}%</b>')
    if f.weeks:
        bits.append(f'<b>{int(f.weeks)}</b> 周有跑')
    if f.long25:
        bits.append(f'<b>{int(f.long25)}</b> 次 ≥25 km')
    sh = list(f.start_hours or [])
    if sh and sum(sh) > 0:
        h = max(range(len(sh)), key=lambda i: sh[i])
        bits.append(f'常 <b>{h:02d}</b> 时出发')
    line1 = " · ".join(bits)

    line2 = ""
    m = f.memory or {}
    # 建议条目太少（<10）不做「采纳率/最常听到」——几个样本撑不起一个结论
    if int(m.get("decisions") or 0) >= 10:
        line2 = f'收到 <b>{int(m["decisions"])}</b> 条建议'
        rate = m.get("adoption_rate")
        if rate is not None:
            line2 += f'，采纳率 <b>{float(rate):.0f}%</b>'
        top = _short(m.get("top_headline"), 14)
        if top:
            line2 += " · 最常听到：" + esc(top)
    if not line2 and (kw or {}).get("secondary"):
        ev = str((kw["secondary"][0] or {}).get("evidence") or "").strip()
        if ev:
            line2 = esc(_short(ev, 26))

    rows = [r for r in (line1, line2) if r]
    if not rows:
        return ""
    return '<div class="yc-fine">' + "<br>".join(rows) + '</div>'


def _foot(f, generated: dt.datetime) -> str:
    return ('<div class="yc-foot">'
            f'<span>RunnerCoach · {int(f.year)} 年报</span>'
            f'<span>本机 Garmin · {generated.strftime("%m-%d %H:%M")}</span>'
            '</div>')


# ---------------------------------------------------------------------------
# 对外
# ---------------------------------------------------------------------------

def build(f, kw, generated: dt.datetime | None = None) -> str:
    """由 Facts + keywords 生成整张图的 HTML（1080×1920，内部 360×640 逻辑）。"""
    generated = generated or dt.datetime.now()
    body = "".join([
        _head(f, kw), _kpi(f), _band(f), _pb_band(f), _zone_band(f),
        _places_band(f), _fine(f, kw), _foot(f, generated),
    ])
    return ('<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
            f'<title>{int(f.year)} 年度总成绩单</title>'
            f'<style>{design.TOKENS}{_root_css()}{CSS}</style></head>'
            f'<body><div class="yc" data-year="{int(f.year)}">{body}</div></body></html>')


def html(store, year: int, today: dt.date | None = None,
         generated: dt.datetime | None = None) -> str:
    rep = yearreport.build(store, year, today)
    if not rep.get("ok"):
        raise ValueError(str(rep.get("error") or "没有数据"))
    f = yearreport.Facts(**rep["facts"])
    return build(f, rep["keywords"], generated=generated)


def render(store, year: int, out_png, today: dt.date | None = None) -> Path:
    """按分享卡同一条管线截 PNG（1080×1920）。"""
    from .card import shoot

    out_png = Path(out_png).resolve()
    html_path = out_png.with_suffix(".html")
    html_path.parent.mkdir(parents=True, exist_ok=True)
    html_path.write_text(html(store, year, today), encoding="utf-8")
    return shoot(html_path, out_png, w=W, h=H)

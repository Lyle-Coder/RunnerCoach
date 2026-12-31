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
3. 时间图形带：12 月里程柱状图 + 心率五区（Z1–Z5）占比条（手表口径）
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
  整块跳过（成绩/强度/城市/时间各自独立），不留空框。心率五区取 `f.hr_zones`，
  是全年跑步活动 `raw.hrTimeInZone_1..5`（手表按用户设置算出的 Z1–Z5）累加占比。
- 颜色只用 `design.TOKENS` 的 token；整张图只有一个强调色（总成绩单章节色
  `--y-gold` = `yearui.THEMES[11]["acc"]`），强度三段用同一色相的透明度
  分层，避免「一屏多强调色」。
"""
from __future__ import annotations

import datetime as dt
import math
import re
from pathlib import Path

from . import design, yearart, yearreport
from .exportspec import probe as _export_probe
from .yearui import THEMES, _dur, _km, _md, _rgba, esc

W, H = 1080, 1920
# 手机端导出探针（App 离屏 WebView 出图时靠它量画布；桌面无头截图不调用）
_EXPORT_PROBE = _export_probe()
LOGIC_W, LOGIC_H = 360, 640
# 版式/内容修订号：改了一图流长什么样就 +1。serve.py 的本地 PNG 缓存文件名带它，
# 否则用户点过「保存一图流」后，新代码包仍会读到旧的 2026-poster.png。
REV = 7
TH = THEMES[11]                 # 总成绩单章节色：整张图只用这一个强调色

# 图形带 / 小图的统一尺寸（viewBox 宽高，逻辑 px）
BAND_W = 296
MONTH_H = 22
# 中国版图（「跑过哪些省份」）高度，逻辑 px；宽度按经纬跨度算出来
MAP_H = 84

# 四个标准距离 → 显示名
PB_NAMES = {5.0: "5K", 10.0: "10K", 21.0975: "半马", 42.195: "全马"}


def _root_css() -> str:
    return (":root{"
            f"--acc:{TH['acc']};--acc2:{TH['acc2']};"
            f"--soft:{_rgba(TH['acc'], .16)};--soft2:{_rgba(TH['acc2'], .10)};"
            f"--bg1:{TH['bg1']};--bg2:{TH['bg2']};"
            # 心率五区分色（冷→热：蓝/青/绿/琥珀/红），全取 design.TOKENS 里的色
            "--z1:var(--blue);--z2:var(--cyan);--z3:var(--ok);"
            "--z4:var(--warn);--z5:var(--bad);"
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
  display:flex;flex-direction:column;gap:3px;overflow:hidden}
.yc>*{flex:0 0 auto;position:relative;z-index:1}
.yc::before{content:attr(data-year);position:absolute;right:-8px;bottom:34px;
  font-size:118px;font-weight:800;letter-spacing:-7px;line-height:1;
  color:var(--acc);opacity:.045;pointer-events:none;z-index:0}
.yc-head{display:flex;align-items:flex-start;justify-content:space-between;gap:6px}
.yc-main{min-width:0}
.yc-side{flex:0 0 auto}
.yc-kick{font-size:11px;letter-spacing:1.2px;color:var(--acc);opacity:.86}
.yc-big{font-size:36px;font-weight:700;letter-spacing:-1.4px;line-height:1;
  font-variant-numeric:tabular-nums;margin-top:3px}
.yc-big .u{font-size:14px;color:var(--ink-3);font-weight:400;margin-left:4px;letter-spacing:0}
.yc-lead{font-size:12px;line-height:1.5;color:var(--ink-2);margin-top:2px}
.yc-tags{display:flex;align-items:center;gap:5px;margin-top:2px;flex-wrap:wrap}
.yc-tag{font-size:11px;color:var(--acc);background:var(--soft);border:1px solid var(--soft);
  padding:1px 8px;border-radius:999px;line-height:1.5}
.yc-chip{font-size:11px;color:var(--ink-2);border:1px solid var(--line-strong);
  padding:1px 8px;border-radius:999px;line-height:1.5}
.yc-run{image-rendering:pixelated;display:block}
.yc-kpi{display:grid;grid-template-columns:repeat(4,1fr);gap:1px;background:var(--line);
  border:1px solid var(--line);border-radius:14px;overflow:hidden}
.yc-kpi>div{background:var(--surface);padding:4px 8px 4px}
.yc-kpi b{display:block;font-size:17px;font-weight:700;letter-spacing:-.4px;
  font-variant-numeric:tabular-nums;line-height:1.15}
.yc-kpi b i{font-style:normal;font-size:11px;font-weight:400;color:var(--ink-3);margin-left:2px}
.yc-kpi small{display:block;font-size:11px;color:var(--ink-3);line-height:1.3}
.yc-kpi>div:first-child b{color:var(--acc)}
.yc-band{background:var(--surface);border:1px solid var(--line);border-radius:14px;padding:3px 12px}
.yc-h{display:flex;justify-content:space-between;align-items:baseline;gap:8px;
  font-size:11px;color:var(--ink-3);letter-spacing:.2px;margin-bottom:2px}
.yc-h em{font-style:normal;color:var(--ink-2);white-space:nowrap}
.yc-h2{margin-top:1px}
.yc-svg{display:block;width:100%;height:auto}
.yc-pb{display:grid;gap:1px;background:var(--line);border-radius:10px;overflow:hidden}
.yc-pb>div{background:var(--surface-2);padding:1px 6px}
.yc-pb b{display:block;font-size:11px;font-weight:400;color:var(--ink-3);line-height:1.2}
.yc-pb b i.up{font-style:normal;font-weight:400;color:var(--acc);margin-left:2px}
.yc-pb span{display:block;font-size:14px;font-weight:700;letter-spacing:-.3px;
  font-variant-numeric:tabular-nums;line-height:1.2}
.yc-pb>div:last-child span{color:var(--acc)}
.yc-zbar{display:flex;height:6px;gap:2px}
.yc-zbar i{display:block;height:100%;background:var(--acc);border-radius:2px}
.yc-z5{margin-top:1px}
.yc-z5bar{display:flex;height:6px;gap:1.5px}
.yc-z5bar i{display:block;height:100%;border-radius:2px;min-width:2px}
.yc-z5lg{display:flex;justify-content:space-between;gap:2px;margin-top:2px;
  font-size:11px;line-height:1.15;color:var(--ink-3);white-space:nowrap}
.yc-z5lg u{display:inline-block;width:6px;height:6px;border-radius:2px;
  margin-right:2px;vertical-align:1px}
.yc-z5lg em{font-style:normal;color:var(--ink);margin-left:2px;
  font-variant-numeric:tabular-nums}
.yc-pl{display:flex;gap:10px;align-items:center;margin-top:1px}
.yc-geo{display:flex;gap:10px;align-items:center;margin-top:1px}
.yc-map{flex:0 0 auto;height:84px}
.yc-side2{flex:1 1 auto;min-width:0}
.yc-pv{display:flex;flex-wrap:wrap;gap:2px 4px}
.yc-pv span{font-size:11px;line-height:1.42;color:var(--acc);background:var(--soft);
  border:1px solid var(--soft);border-radius:6px;padding:0 4px;white-space:nowrap}
.yc-pv span.more,.yc-cts span.more{color:var(--ink-3);background:none;border-color:transparent}
.yc-cts{display:flex;flex-wrap:wrap;gap:2px 7px;min-width:0}
.yc-cts span{font-size:11px;color:var(--ink-2);line-height:1.5;white-space:nowrap}
.yc-cts span.more{color:var(--ink-3)}
.yc-side2 .yc-cts{margin-top:3px;flex-wrap:nowrap;overflow:hidden;height:16px}
.yc-rcs{display:grid;grid-template-columns:1fr 1fr;gap:3px 4px;margin-top:2px}
.yc-rc{display:flex;align-items:center;gap:4px;background:var(--surface-2);
  border:1px solid var(--line);border-radius:7px;padding:0 6px;min-width:0;height:19px}
.yc-rc b{flex:0 0 auto;font-size:11px;font-weight:400;color:var(--ink-3);line-height:1.4;
  font-variant-numeric:tabular-nums}
.yc-rc em{flex:1 1 auto;min-width:0;font-style:normal;font-size:11px;line-height:1.4;
  color:var(--ink);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.yc-rc u{flex:0 0 auto;font-style:normal;font-weight:700;font-size:11px;line-height:1;
  color:var(--acc);background:var(--soft);border:1px solid var(--acc);
  border-radius:6px;padding:2px 4px;white-space:nowrap}
.yc-rc u.up{background:var(--acc);color:var(--bg)}
.yc-fine{font-size:11px;line-height:1.36;color:var(--ink-3)}
.yc-fine b{color:var(--ink-2);font-weight:600}
.yc-foot{display:flex;justify-content:space-between;align-items:center;gap:8px;
  font-size:11px;color:var(--ink-3);border-top:1px solid var(--line);
  padding-top:4px;margin-top:auto}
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


def _short_ev(name: str, city: str = "", maxlen: int = 9) -> str:
    """单行卡片用的赛事名：去年份/赞助前缀/尾部里程缀语，过长再截。

    例：`2026中国银行扬州半程马拉松`（city=扬州）→ `扬州半马`；
    `蜀道青泥岭2026山地挑战赛` → `蜀道青泥岭挑战赛`；
    `2026 秦岭山地马拉松 · 43K`（city=秦岭）→ `秦岭山地马拉松`。
    单行卡片去掉月份后只剩约 58px（带 PB 角标）/ 93px（无角标）放名字，
    带角标的卡 maxlen=5、不带 9，不能留 14 个字靠 CSS 截成「中国银行扬州半程…」。
    """
    n = str(name or "").strip()
    if not n:
        return ""
    n = re.sub(r"(?:19|20)\d{2}", "", n).strip() or n
    if city and city in n and n.index(city) > 0:
        n = n[n.index(city):]
    n = re.sub(r"\s*[·•]\s*\d+(?:\.\d+)?\s*[Kk]?\s*$", "", n).strip()
    n = re.sub(r"^[\s·•\-]+", "", n)
    n = re.sub(r"半程马拉松$", "半马", n)
    n = re.sub(r"山地挑战赛$", "挑战赛", n)
    return n if len(n) <= maxlen else n[: maxlen - 1] + "…"


def _ev_name(name: str) -> str:
    """活动名去掉「城市 - 」前缀，只留赛事/活动本身。"""
    n = str(name or "").strip()
    return n.split(" - ", 1)[1].strip() if " - " in n else n


# ---------------------------------------------------------------------------
# 图形（全部内联 SVG，无外链、无底图，省流代理不掐）
# ---------------------------------------------------------------------------

def _month_svg(f) -> str:
    """12 月里程：**柱状图** + 月均虚线 + 峰值柱标亮。

    2026-12-28 用户反馈：折线/面积图把高低差抹平了，看不出起伏；换成柱子后
    12 根并排，最忙/最闲月一眼可见（峰值的月份/数值在标题右侧文字里）。
    """
    ms = [m for m in (f.monthly or []) if m.get("km") is not None]
    vals = [float(m.get("km") or 0.0) for m in ms]
    if len(vals) < 2 or max(vals) <= 0:
        return ""
    W, H = BAND_W, MONTH_H
    mx = max(vals)
    n = len(vals)
    slot = (W - 4) / n
    bw = max(2.2, slot * 0.62)
    base = H - 1
    top = 4
    bars = []
    pi = vals.index(mx)
    for i, v in enumerate(vals):
        if v <= 0:
            continue
        h = max(0.6, v / mx * (base - top))
        x = 2 + i * slot + (slot - bw) / 2
        y = base - h
        op = "1" if i == pi else ".42"
        bars.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw:.1f}" height="{h:.1f}" '
                    f'rx="{min(1.6, bw / 3):.1f}" fill="var(--acc)" fill-opacity="{op}"/>')
    avg = sum(vals) / n
    ay = base - avg / mx * (base - top)
    return (
        f'<svg class="yc-svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" aria-hidden="true">'
        f'<line x1="2" y1="{base}" x2="{W - 2}" y2="{base}" '
        'stroke="var(--line-strong)" stroke-width="1"/>'
        f'<line x1="2" y1="{ay:.1f}" x2="{W - 2}" y2="{ay:.1f}" '
        'stroke="var(--acc)" stroke-opacity=".42" stroke-width="1" stroke-dasharray="3 4"/>'
        + "".join(bars) +
        '</svg>')


def _zone5_bar(f) -> str:
    """心率五区占比（Z1–Z5，手表口径）：五段堆叠条 + 名称/百分比图例。

    数据来自 `f.hr_zones`（`yearreport` 把全年跑步活动的 `raw.hrTimeInZone_1..5`
    秒数累加后的占比），是手表按用户自己的心率区间设置算出来的结果，
    和活动图里的五区同口径；名字取 `f.hr_zone_names`（佳明官方/用户自定义）。
    """
    z = [max(0.0, float(x or 0)) for x in (f.hr_zones or [])]
    if len(z) != 5 or sum(z) <= 0:
        return ""
    tot = sum(z)
    sh = [v / tot for v in z]
    names = [str(x) for x in (f.hr_zone_names or [])][:5]
    names += ["热身", "轻松", "有氧", "阈值", "极限"][len(names):]
    bar = "".join(
        f'<i style="flex:{sh[i]:.3f};background:var(--z{i + 1})"></i>'
        for i in range(5) if sh[i] > 0)
    leg = "".join(
        f'<span><u style="background:var(--z{i + 1})"></u>{esc(names[i])}'
        f'<em>{sh[i] * 100:.0f}%</em></span>' for i in range(5))
    return (f'<div class="yc-z5"><div class="yc-z5bar">{bar}</div>'
            f'<div class="yc-z5lg">{leg}</div></div>')


_MAP_CACHE: dict = {}


def _rings_path(rings, proj) -> str:
    """多边形环 → 一条紧凑 path：坐标单位 0.1 逻辑 px，相对坐标用整数。"""
    parts = []
    for r in rings:
        pts = []
        for lon, lat in r:
            q = proj(lon, lat)
            if not pts or pts[-1] != q:
                pts.append(q)
        if len(pts) >= 2 and pts[0] == pts[-1]:
            pts.pop()
        if len(pts) < 3:
            continue
        px, py = pts[0]
        dv = []
        for x, y in pts[1:]:
            dv.append(f"{x - px} {y - py}")
            px, py = x, y
        parts.append(f"M{pts[0][0]} {pts[0][1]}l" + " ".join(dv) + "Z")
    return "".join(parts)


def _map_geom() -> dict:
    """全国省级版图几何（静态缓存）：省界 path + 右下角南海诸岛插图。

    坐标全部量化到 0.1 逻辑 px（viewBox 用整数，path 才能压到几 KB）。
    版图数据来自 `chinamap`（DataV 官方省级边界简化版，含台湾、港澳、
    南海诸岛九段线）；等距圆柱投影、中纬按 cos 修正，够看轮廓与点亮。
    """
    if _MAP_CACHE:
        return _MAP_CACHE
    from . import chinamap

    polys = chinamap.polygons()
    xs: list[float] = []
    ys: list[float] = []
    for rings in polys.values():
        for r in rings:
            for x, y in r:
                xs.append(x)
                ys.append(y)
    lon0, lon1 = min(xs), max(xs)
    lat0, lat1 = min(ys), max(ys)
    k = math.cos(math.radians((lat0 + lat1) / 2))
    h10 = MAP_H * 10
    pad = 6
    scale = (h10 - pad * 2) / (lat1 - lat0)
    w10 = int(round((lon1 - lon0) * k * scale + pad * 2))

    def proj(lon: float, lat: float) -> tuple[int, int]:
        return (int(round(pad + (lon - lon0) * k * scale)),
                int(round(pad + (lat1 - lat) * scale)))

    paths: dict[str, str] = {}
    for name, rings in polys.items():
        d = _rings_path(rings, proj)
        if d:
            paths[name] = d

    # 右下角插图：南海诸岛（九段线 + 岛礁点）
    ilon0, ilon1 = 106.5, 123.5
    ilat0, ilat1 = 2.5, 25.0
    ih = 205
    ik = math.cos(math.radians((ilat0 + ilat1) / 2))
    isc = (ih - 14) / (ilat1 - ilat0)
    iw = int(round((ilon1 - ilon0) * ik * isc + 14))

    def iproj(lon: float, lat: float) -> tuple[int, int]:
        return (int(round(7 + (lon - ilon0) * ik * isc)),
                int(round(7 + (ilat1 - lat) * isc)))

    dashes = []
    for seg in chinamap.nine_dash():
        if len(seg) < 2:
            continue
        a = iproj(*seg[0])
        b = iproj(*seg[-1])
        dashes.append(f"M{a[0]} {a[1]}L{b[0]} {b[1]}")
    dashes = "".join(dashes)
    seen: set[tuple[int, int]] = set()
    dots: list[tuple[int, int]] = []
    for dl, da in chinamap.SOUTH_DOTS:
        key = (int(round(dl / 2.0)), int(round(da / 2.0)))
        if key in seen:
            continue
        seen.add(key)
        dots.append(iproj(dl, da))

    _MAP_CACHE.update({
        "paths": paths, "w": w10, "h": h10,
        "inset": {"w": iw, "h": ih, "d": dashes, "dots": dots},
    })
    return _MAP_CACHE


def _china_svg(f) -> str:
    """全国省级版图：点亮今年跑过的省份，右下角带南海诸岛插图。"""
    g = _map_geom()
    w, h = g["w"], g["h"]
    lit = [p for p in (f.provinces or []) if p in g["paths"]]
    lit_set = set(lit)
    dark = "".join(f'<path d="{d}"/>' for k, d in g["paths"].items() if k not in lit_set)
    gold = "".join(f'<path d="{g["paths"][k]}"/>' for k in lit)
    ins = g["inset"]
    ix, iy = w - ins["w"] - 4, h - ins["h"] - 4
    dots = "".join(f'<circle cx="{x}" cy="{y}" r="4.5"/>' for x, y in ins["dots"])
    return (
        f'<svg viewBox="0 0 {w} {h}" width="{w / 10:.0f}" height="{h / 10:.0f}" '
        'style="display:block;width:auto;height:100%" aria-hidden="true">'
        '<g fill="rgba(255,255,255,.085)" stroke="rgba(255,255,255,.21)" stroke-width="3" '
        f'stroke-linejoin="round">{dark}</g>'
        '<g fill="var(--acc)" fill-opacity=".95" stroke="rgba(9,14,24,.92)" stroke-width="3" '
        f'stroke-linejoin="round">{gold}</g>'
        f'<svg x="{ix}" y="{iy}" width="{ins["w"]}" height="{ins["h"]}" '
        f'viewBox="0 0 {ins["w"]} {ins["h"]}">'
        f'<rect x="1.5" y="1.5" width="{ins["w"] - 3}" height="{ins["h"] - 3}" rx="9" '
        'fill="rgba(10,16,26,.55)" stroke="rgba(255,255,255,.2)" stroke-width="3"/>'
        f'<path d="{ins["d"]}" fill="none" stroke="rgba(255,255,255,.66)" '
        'stroke-width="7" stroke-linecap="round"/>'
        f'<g fill="rgba(255,255,255,.5)">{dots}</g>'
        '</svg></svg>')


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
    """时间图形带：月度里程 + 心率五区占比，缺哪段少哪段。"""
    ms = [m for m in (f.monthly or []) if float(m.get("km") or 0) > 0]
    zones = [max(0.0, float(x or 0)) for x in (f.hr_zones or [])]
    blocks = []
    if len(ms) >= 2:
        peak = max(ms, key=lambda m: float(m.get("km") or 0))
        blocks.append(
            '<div class="yc-h"><span>节奏 · 月度里程</span>'
            f'<em>{int(peak["month"])} 月最忙 {float(peak["km"]):.0f} km</em></div>'
            + _month_svg(f))
    if len(zones) == 5 and sum(zones) > 0:
        tot = sum(zones)
        dom = max(range(5), key=lambda i: zones[i])
        names = [str(x) for x in (f.hr_zone_names or [])][:5]
        names += ["热身", "轻松", "有氧", "阈值", "极限"][len(names):]
        cls = "yc-h yc-h2" if blocks else "yc-h"
        blocks.append(
            f'<div class="{cls}"><span>心率区间 · Z1–Z5 占比</span>'
            f'<em>Z{dom + 1} {esc(names[dom])}最多 {zones[dom] / tot * 100:.0f}%</em></div>'
            + _zone5_bar(f))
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
        up = '<i class="up">↑</i>' if p.get("improved") else ""
        cells.append(f'<div><b>{nm}{up}</b><span>{_dur(p.get("sec") or 0)}</span></div>')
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
    """地理带：全国版图点亮跑过的省份 + 省名/城市名 + 今年的比赛卡片。"""
    cities = f.cities or []
    races = list(f.races or [])
    provinces = [p for p in (f.provinces or []) if p]
    lo = f.longest or {}
    if not cities and not races and not provinces and not (lo.get("km")):
        return ""

    left = []
    if provinces:
        left.append(f"{len(provinces)} 省级行政区")
    if cities:
        left.append(f"{len(cities)} 城市")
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
    all_names = [c.get("name") for c in cities if c.get("name")]
    names: list[str] = []
    used_w = 0
    for n in all_names[:6]:
        wpx = len(str(n)) * 11 + 7
        if names and used_w + wpx > 118:      # 右列宽约 150px，再放放不下
            break
        names.append(str(n))
        used_w += wpx
    extra = len(all_names) - len(names)
    cts = ""
    if names:
        cts = ('<div class="yc-cts">'
               + "".join(f'<span>{esc(n)}</span>' for n in names)
               + (f'<span class="more">＋{extra}</span>' if extra > 0 else '') + '</div>')
    if provinces:
        # 2026-12-28 用户反馈：格子点阵看不出是什么 —— 改全国版图，点亮跑过的省份
        # 右列只有约 145px 宽、要跟地图（84px 高）齐平：省名最多占 3 行，
        # 按估算宽度截（宁少勿溢，多出来的写 ＋N；地图上照样全点亮）
        shown: list[str] = []
        acc_w = 0
        for pv in provinces:
            w_chip = len(pv) * 11 + 10 + 4
            if shown and acc_w + w_chip > 424:
                break
            shown.append(pv)
            acc_w += w_chip
        rest_p = len(provinces) - len(shown)
        chips = "".join(f'<span>{esc(p)}</span>' for p in shown)
        if rest_p > 0:
            chips += f'<span class="more">＋{rest_p}</span>'
        body += ('<div class="yc-geo"><div class="yc-map">' + _china_svg(f) + '</div>'
                 '<div class="yc-side2"><div class="yc-pv">' + chips + '</div>'
                 + cts + '</div></div>')
    elif names:
        body += f'<div class="yc-pl"><div class="yc-cts">{cts}</div></div>'

    # 比赛卡片：2 列单行小卡（最多 10 场，按日期升序＝赛季时间线）。
    # 2026-12-28 用户反馈「赛事收录不全」：4 张卡片放不下 10 场比赛，改成
    # 单行紧凑卡（月 + 赛事名 + PB 角标），10 场也只占 5 行 ≈ 112px。
    rs = sorted(races, key=lambda r: (str(r.get("date") or ""), str(r.get("name") or "")))
    big_ev = _ev_name(lo.get("name") or "") if lo else ""
    if big_ev and not any(str(r.get("name") or "") == big_ev for r in rs) \
            and float(lo.get("km") or 0):
        rs.append({"date": lo.get("date") or "",
                   "city": yearreport.city_of(lo.get("name") or ""),
                   "name": big_ev, "km": float(lo.get("km") or 0)})
        rs.sort(key=lambda r: str(r.get("date") or ""))
    if len(rs) > 10:
        # 超过 10 场：留 PB 场 + 大日子 + 最近几场，仍按日期排
        keep = set()
        for i, r in enumerate(rs):
            if r.get("pb") or str(r.get("name") or "") == big_ev:
                keep.add(i)
        for i in range(len(rs) - 1, -1, -1):
            if len(keep) >= 10:
                break
            keep.add(i)
        rs = [r for i, r in enumerate(rs) if i in keep][:10]
    cards = []
    for r in rs[:10]:
        d = str(r.get("date") or "")
        mon = f"{int(d[5:7])} 月" if len(d) >= 7 and d[5:7].isdigit() else ""
        badge = ""
        if r.get("pb"):
            # 实心 PB↑ = 比去年快（破纪录）；描边 PB = 今年最佳但没超去年
            badge = '<u class="up">PB↑</u>' if r.get("pb_improved") else '<u>PB</u>'
        nm = _short_ev(r.get("name") or "", str(r.get("city") or ""),
                       5 if badge else 9)
        cards.append(f'<div class="yc-rc"><b>{mon}</b><em>{esc(nm)}</em>{badge}</div>')
    if cards:
        body += '<div class="yc-rcs">' + "".join(cards) + '</div>'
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
            f'<body data-gc-canvas><div class="yc" data-year="{int(f.year)}">{body}</div>'
            f'{_EXPORT_PROBE}</body></html>')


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

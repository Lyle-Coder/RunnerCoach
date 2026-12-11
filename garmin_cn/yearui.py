# -*- coding: utf-8 -*-
"""年报页面：12 屏竖屏故事 + 单屏分享卡（本地功能，未上线）。

设计约束见 `docs/年报美术与动效规约.md`：一屏一个主数字、一个强调色、
只动 transform/opacity。这里只做服务端渲染，数据全部来自 `yearreport`，
页面不做二次计算（除了把数字排成字）。

分享：每屏都有「保存这一屏」，服务端用无头浏览器截 1080×1350 的 PNG。
"""
from __future__ import annotations

import datetime as dt
import html
import math
from pathlib import Path

from . import yearart, yearreport

W, H = 360, 640          # 故事屏逻辑尺寸（×3 = 1080×1920）
SW, SH = 360, 450        # 分享卡逻辑尺寸（×3 = 1080×1350）


def esc(v) -> str:
    return html.escape(str(v if v is not None else ""), quote=True)


def _km(v: float) -> str:
    return f"{v:,.0f}" if v >= 1000 else f"{v:.0f}"


def _pace(sec: float) -> str:
    sec = float(sec or 0)
    if sec <= 0:
        return "-"
    m, s = divmod(int(round(sec)), 60)
    return f"{m}'{s:02d}\""


def _dur(sec: float) -> str:
    sec = int(round(float(sec or 0)))
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def _md(date: str) -> str:
    try:
        d = dt.date.fromisoformat(date)
        return f"{d.month} 月 {d.day} 日"
    except ValueError:
        return date or ""


def status(year: int, today: dt.date | None = None) -> str:
    """full / preview / locked。预览 12/20 起，1/1 解锁完整版。"""
    today = today or dt.date.today()
    if today >= dt.date(year + 1, 1, 1):
        return "full"
    if today >= dt.date(year, 12, 20):
        return "preview"
    return "locked"


CSS = """
:root{
  --bg:#070B12; --surface:#0D141F; --surface-2:#111B29;
  --line:rgba(255,255,255,.065); --line-strong:rgba(255,255,255,.12);
  --ink:#E9F0F8; --ink-2:#A6B8CD; --ink-3:#7A8DA4;
  --brand:#2563EB; --brand-ink:#9CC6FF; --cyan:#22D3EE;
  --ok:#3FD39A; --warn:#F5A524; --bad:#F2555A; --blue:#5EA0FF;
}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{margin:0;background:var(--bg);color:var(--ink);
  font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;
  -webkit-font-smoothing:antialiased}
body{overflow-x:hidden}
.deck{display:flex;gap:18px;overflow-x:auto;scroll-snap-type:x mandatory;
  padding:18px calc(50vw - 180px);align-items:center;min-height:100vh}
.slot{flex:0 0 auto;position:relative;scroll-snap-align:center}
.frame{position:absolute;left:0;top:0;width:360px;height:640px;
  transform-origin:top left}
.scr{position:relative;width:360px;height:640px;padding:30px 24px 64px;
  background:radial-gradient(120% 90% at 80% 0%, #0F1A2B 0%, var(--surface) 52%, var(--bg) 100%);
  border:1px solid var(--line);border-radius:22px;overflow:hidden;
  display:flex;flex-direction:column}
.scr.share{height:450px;padding:26px 24px 22px}
.idx{position:absolute;right:18px;top:16px;font-size:10px;color:var(--ink-3);
  letter-spacing:.8px}
.kick{font-size:10.5px;letter-spacing:1.6px;color:var(--ink-3);
  text-transform:uppercase}
.big{font-size:56px;font-weight:700;letter-spacing:-1.5px;line-height:1;
  font-variant-numeric:tabular-nums;margin-top:10px}
.big .u{font-size:16px;color:var(--ink-3);font-weight:400;margin-left:6px;
  letter-spacing:0}
.lead{font-size:13px;line-height:1.7;color:var(--ink-2);margin:12px 0 0}
.lead b{color:var(--ink);font-weight:600}
.tag{align-self:flex-start;font-size:11px;color:var(--brand-ink);
  background:rgba(37,99,235,.14);border:1px solid rgba(96,165,250,.24);
  padding:4px 9px;border-radius:999px}
.year{font-size:86px;font-weight:750;letter-spacing:-4px;line-height:.92;
  margin-top:16px;background:linear-gradient(180deg,#EAF2FF,#7FA7D8);
  -webkit-background-clip:text;-webkit-text-fill-color:transparent}
.grow{flex:1;min-height:8px}
.foot{font-size:10.5px;color:var(--ink-3);line-height:1.6}
.four{display:grid;grid-template-columns:1fr 1fr;gap:1px;background:var(--line);
  border:1px solid var(--line);border-radius:14px;overflow:hidden;margin-top:16px}
.four div{background:var(--surface);padding:13px 12px}
.four b{display:block;font-size:23px;letter-spacing:-.5px;
  font-variant-numeric:tabular-nums}
.four small{color:var(--ink-3);font-size:10.5px}
.chips{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px}
.chips span{font-size:11px;color:var(--ink-2);border:1px solid var(--line-strong);
  padding:4px 9px;border-radius:999px}
.note{border-left:2px solid var(--brand);padding-left:10px;font-size:11.5px;
  color:var(--ink-2);line-height:1.7;margin-top:12px}
.mini{font-size:11px;color:var(--ink-3);margin-top:10px;line-height:1.6}
.save{display:inline-flex;align-items:center;gap:6px;align-self:flex-start;
  margin-top:12px;font-size:11.5px;color:var(--ink-2);text-decoration:none;
  border:1px solid var(--line-strong);border-radius:999px;padding:6px 12px}
.save:active{background:var(--surface-2)}
.share .save,.share .foot,.share .idx{display:none}
.wm{position:absolute;right:18px;top:16px;font-size:9.5px;color:var(--ink-3);
  letter-spacing:.4px}
.row{display:flex;align-items:baseline;justify-content:space-between;gap:10px;
  padding:9px 0;border-bottom:1px solid var(--line);font-size:12px}
.row:last-child{border-bottom:0}
.row b{font-size:17px;font-variant-numeric:tabular-nums;letter-spacing:-.3px}
.row span{color:var(--ink-3);font-size:10.5px}
.hero-track{width:100%;height:150px;display:block;margin-top:10px}
.bars{display:flex;align-items:flex-end;gap:3px;height:88px;margin-top:14px}
.bars i{flex:1;background:rgba(156,198,255,.28);border-radius:2px 2px 0 0;
  min-height:2px}
.bars i.hot{background:var(--cyan)}
.bars i.cur{background:var(--brand-ink)}
.map{display:grid;grid-template-columns:repeat(60,1fr);gap:1px;margin-top:14px}
.map i{aspect-ratio:1;background:rgba(255,255,255,.05);border-radius:.5px}
.map i.on{background:rgba(34,211,238,.55)}
.map i.hot{background:var(--cyan)}
.zbar{display:flex;height:14px;border-radius:7px;overflow:hidden;margin-top:16px}
.zbar i{display:block;height:100%}
.legt{display:flex;gap:12px;flex-wrap:wrap;margin-top:10px;font-size:10.5px;
  color:var(--ink-3)}
.legt b{color:var(--ink-2);font-weight:600}
.sw{display:inline-block;width:7px;height:7px;border-radius:2px;margin-right:5px}
.kwbig{font-size:40px;font-weight:700;letter-spacing:-1px;line-height:1.1;
  margin-top:6px}
.kwev{font-size:12px;color:var(--ink-3);margin-top:8px;line-height:1.7}
.hours{display:flex;align-items:flex-end;gap:2px;height:44px;margin-top:12px}
.hours i{flex:1;background:rgba(156,198,255,.3);border-radius:1px;min-height:1px}
.center{display:flex;align-items:center;gap:16px}
.stat3{display:grid;grid-template-columns:1fr 1fr 1fr;gap:1px;background:var(--line);
  border:1px solid var(--line);border-radius:12px;overflow:hidden;margin-top:14px}
.stat3 div{background:var(--surface);padding:10px 9px}
.stat3 b{display:block;font-size:16px;letter-spacing:-.3px;
  font-variant-numeric:tabular-nums}
.stat3 small{font-size:9.5px;color:var(--ink-3)}
.wrapdeck{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));
  gap:16px;padding:20px}
.wrapdeck .slot{width:250px;height:444px}
.wrapdeck .frame{transform:scale(.694)}
@media (max-width:420px){
  .deck{padding:10px 12px}
}
"""

JS = """
(function(){
  function fit(){
    var pad = 24, top = 16;
    var s = Math.min((innerWidth - pad) / 360, (innerHeight - top - 24) / 640, 1.12);
    document.querySelectorAll('.deck .slot').forEach(function(slot){
      slot.style.width = (360 * s) + 'px';
      slot.style.height = (640 * s) + 'px';
      var f = slot.querySelector('.frame');
      if (f) f.style.transform = 'scale(' + s + ')';
    });
  }
  fit(); addEventListener('resize', fit);
  document.querySelectorAll('.deck .slot').forEach(function(slot){
    slot.addEventListener('click', function(e){
      if (e.target.closest('a')) return;
      var n = slot.nextElementSibling;
      if (n) n.scrollIntoView({behavior:'smooth', inline:'center', block:'nearest'});
    });
  });
})();
"""


def _shell(body: str, title: str, cls: str = "deck") -> str:
    return (
        '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1,'
        'viewport-fit=cover"><title>' + esc(title) + '</title>'
        '<style>' + CSS + '</style></head><body>'
        f'<div class="{cls}">{body}</div>'
        f'<script>{JS}</script></body></html>')


def _slot(inner: str, mode: str) -> str:
    """把一屏放进可缩放的槽里。"""
    return ('<div class="slot"><div class="frame">'
            + inner + '</div></div>')


def _scr(idx: int, kick: str, inner: str, mode: str, save: bool) -> str:
    cls = "scr share" if mode == "share" else "scr"
    if mode == "share":
        tag = '<span class="wm">2026 · RunnerCoach</span>'
    else:
        tag = f'<span class="idx">{idx + 1:02d} / 12</span>'
    btn = (f'<a class="save" href="/year/card/{idx}.png" download>'
           '保存这一屏</a>') if (save and mode != "share") else ""
    return (f'<div class="{cls}">{tag}'
            f'<div class="kick">{esc(kick)}</div>{inner}{btn}</div>')


# ---------------------------------------------------------------------------
# 单屏内容
# ---------------------------------------------------------------------------

def _cover(f, mode) -> str:
    first_year = getattr(f, "first_year", f.year)
    nth = max(1, f.year - int(first_year) + 1)
    pv = ('<span class="tag" style="color:var(--ink-3);'
          'background:rgba(255,255,255,.05);border-color:var(--line-strong);'
          'margin-left:6px">预览版</span>') if getattr(f, "preview", False) else ""
    if mode == "share":
        lead = (f'{_km(f.run_km)} km，{f.runs} 次出门，'
                f'{f.active_days} 天在动。')
    else:
        lead = ('从第一公里，到今年的最后一次收操。<br>'
                '这一年的数字，都在后面。')
    return (f'<span class="tag">你的第 {nth} 个跑步年</span>{pv}'
            f'<div class="year">{f.year}</div>'
            f'<p class="lead">{lead}</p>'
            '<div class="grow"></div>'
            '<svg viewBox="0 0 320 80" width="100%" height="80" aria-hidden="true">'
            '<path d="M2 68 C 80 68, 84 18, 160 18 S 260 66, 318 26" fill="none" '
            'stroke="rgba(156,198,255,.35)" stroke-width="1.5" stroke-dasharray="3 5"/>'
            '<circle cx="2" cy="68" r="3" fill="var(--ok)"/>'
            '<circle cx="318" cy="26" r="3" fill="var(--brand-ink)"/></svg>'
            '<div class="foot" style="margin-top:12px">点击继续 · 共 12 屏</div>')


def _totals(f, mode) -> str:
    avg = f.run_km / max(1, f.runs)
    return (f'<div class="big">{_km(f.run_km)}<span class="u">km</span></div>'
            f'<p class="lead">{f.runs} 次出门，平均每次 {avg:.1f} km。<br>'
            f'其中 {f.long25} 次超过 25 km。</p>'
            '<div class="four">'
            f'<div><b>{f.runs}</b><small>跑步次数</small></div>'
            f'<div><b>{f.hours:.0f}</b><small>小时</small></div>'
            f'<div><b>{f.ascent:,.0f}</b><small>累计爬升 m</small></div>'
            f'<div><b>{f.active_days}</b><small>活跃天数</small></div>'
            '</div><div class="grow"></div>'
            '<div class="mini">含越野 / 跑步机 / 场地跑</div>')


def _rhythm(f, mode) -> str:
    ms = [m for m in f.monthly if m.get("count")]
    if not ms:
        return '<p class="lead">今年还没有按月数据。</p>'
    peak = max(ms, key=lambda m: m["km"])
    full = [m for m in ms if not m.get("partial")] or ms
    calm = min(full, key=lambda m: m["km"])
    mx = max(1.0, max(m["km"] for m in ms))
    bars = "".join(
        f'<i class="{"hot" if m is peak else ""}" '
        f'style="height:{max(2, m["km"] / mx * 88):.0f}px" '
        f'title="{m["month"]} 月 {m["km"]:.0f} km"></i>' for m in f.monthly)
    return (f'<div class="big">{peak["km"]:.0f}<span class="u">km · {peak["month"]} 月</span></div>'
            f'<p class="lead">最拼的一个月。'
            + ('（到今天）' if peak.get("partial") else '')
            + f'<br>{calm["month"]} 月最少，只有 {calm["km"]:.0f} km。</p>'
            f'<div class="bars">{bars}</div>'
            f'<div class="mini">1 月 → 12 月 · 每月跑步里程</div>'
            '<div class="grow"></div>'
            f'<div class="note">活跃 {f.active_days} 天，连续 {f.weeks} 周有记录。</div>')


def _map(f, mode) -> str:
    if not f.map_cells or len(f.map_bbox) < 4:
        return '<p class="lead">今年没有带 GPS 的跑步轨迹。</p>'
    from . import explore

    lat0, lon0, lat1, lon1 = f.map_bbox
    mid = (lat0 + lat1) / 2
    dx = max(0.01, (lon1 - lon0) * 111.32 * math.cos(math.radians(mid)))
    dy = max(0.01, (lat1 - lat0) * 111.32)
    # px / km，等比；留 10 px 边
    k = min((320 - 20) / dx, (206 - 16) / dy)
    ox = (320 - dx * k) / 2
    oy = (206 - dy * k) / 2
    cell = max(3.0, 1.0 * k)          # 画成 1 km 的块，500 m 太碎会看不见
    bg = "".join(
        f'<circle cx="{x}" cy="{y}" r="0.8"/>'
        for x in range(10, 315, 16) for y in range(10, 205, 16))
    rects = []
    for c in f.map_cells:
        try:
            la, lo = explore.cell_center(c)
        except Exception:        # noqa: BLE001
            continue
        x = ox + (lo - lon0) * 111.32 * math.cos(math.radians(mid)) * k
        y = oy + (lat1 - la) * 111.32 * k
        rects.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{cell:.1f}" '
                     f'height="{cell:.1f}" rx="0.8"/>')
    return (f'<div class="big">{f.cells}<span class="u">格</span></div>'
            f'<p class="lead">约 {f.map_km2:.0f} km²，被你跑过了。'
            + (f'<br>另外 {f.map_far} 格在别的城市。'
               if getattr(f, "map_far", 0) else '')
            + '</p>'
            '<svg viewBox="0 0 320 210" width="100%" height="196" '
            'aria-hidden="true">'
            f'<g fill="rgba(255,255,255,.05)">{bg}</g>'
            f'<g fill="rgba(34,211,238,.55)">{"".join(rects)}</g>'
            '<rect x="8" y="6" width="304" height="198" rx="4" fill="none" '
            'stroke="rgba(255,255,255,.06)"/></svg>'
            '<div class="grow"></div>'
            '<div class="mini">1 km 视觉聚合 · 500 m 统计 · 只算跑步轨迹</div>')


def _bigday(f, mode) -> str:
    bd = f.big_day or {}
    if not bd.get("km"):
        return '<p class="lead">今年没有特别长的一天。</p>'
    tr = bd.get("track") or []
    prof = bd.get("profile") or []
    track_svg = ""
    if len(tr) >= 3:
        lats = [p[0] for p in tr]
        lons = [p[1] for p in tr]
        la0, la1 = min(lats), max(lats)
        lo0, lo1 = min(lons), max(lons)
        dla, dlo = max(1e-6, la1 - la0), max(1e-6, lo1 - lo0)
        pts = " ".join(f"{(p[1]-lo0)/dlo*300+10:.1f},{(la1-p[0])/dla*130+10:.1f}"
                       for p in tr)
        track_svg = ('<svg class="hero-track" viewBox="0 0 320 150" '
                     'aria-hidden="true"><polyline points="' + pts + '" '
                     'fill="none" stroke="var(--brand-ink)" stroke-width="1.6" '
                     'stroke-linejoin="round" opacity=".9"/></svg>')
    prof_svg = ""
    if len(prof) >= 3:
        xs = [p[0] for p in prof]
        ys = [p[1] for p in prof]
        x1 = max(1e-6, max(xs))
        y0, y1 = min(ys), max(ys)
        dy = max(1.0, y1 - y0)
        pp = " ".join(f"{x/x1*300+10:.1f},{(y1-y)/dy*50+72:.1f}"
                      for x, y in prof)
        prof_svg = ('<svg viewBox="0 0 320 130" width="100%" height="96" '
                    'aria-hidden="true">'
                    '<line x1="10" y1="122" x2="310" y2="122" '
                    'stroke="rgba(255,255,255,.08)"/>'
                    f'<polyline points="{pp}" fill="none" stroke="var(--cyan)" '
                    'stroke-width="1.6"/></svg>')
    return (f'<div class="big">{bd["km"]:.1f}<span class="u">km</span></div>'
            f'<p class="lead">{_md(bd["date"])} · {_dur((bd.get("hours") or 0)*3600)}'
            f' · +{bd.get("ascent") or 0:,.0f} m<br>'
            + ('最长和最陡是同一天。' if bd.get("same_day") else '今年最长的一次。')
            + '</p>'
            f'{track_svg}{prof_svg}'
            '<div class="grow"></div>'
            f'<div class="mini">{esc((bd.get("name") or "")[:22])}</div>')


def _speed(f, mode) -> str:
    if not f.pb:
        return '<p class="lead">今年还没跑出可比的整段成绩。</p>'
    names = {5.0: "5 km", 10.0: "10 km", 21.0975: "半马", 42.195: "全马"}
    rows = ""
    for p in f.pb:
        src = "官方" if p.get("source") == "official" else "自测"
        rows += (f'<div class="row"><b>{_dur(p["sec"])}</b>'
                 f'<span>{names.get(p["distance"], p["distance"])} · '
                 f'{_pace(p["pace"])}/km · {src}</span></div>')
    return (f'<div class="big">{len(f.pb)}<span class="u">个距离</span></div>'
            '<p class="lead">四张成绩单。<br>官方成绩优先，自测标明来源。</p>'
            f'<div style="margin-top:12px">{rows}</div>'
            '<div class="grow"></div>'
            '<div class="mini">距离误差 ≤2%、配速 2:30–10:00 才算数</div>')


def _intensity(f, mode) -> str:
    z = f.zones or {}
    if not z:
        return '<p class="lead">今年没有足够的心率数据。</p>'
    easy = z.get("easy", 0)
    thr = z.get("thr", 0)
    it = z.get("it", 0)
    return (f'<div class="big">{easy*100:.0f}<span class="u">% 轻松跑</span></div>'
            f'<p class="lead">大部分时间你都在慢慢跑。<br>'
            f'阈值和间歇加起来只有 {(thr+it)*100:.0f}%。</p>'
            '<div class="zbar">'
            f'<i style="width:{easy*100:.1f}%;background:var(--ok)"></i>'
            f'<i style="width:{thr*100:.1f}%;background:var(--warn)"></i>'
            f'<i style="width:{it*100:.1f}%;background:var(--bad)"></i></div>'
            '<div class="legt">'
            f'<span><i class="sw" style="background:var(--ok)"></i>'
            f'<b>{easy*100:.0f}%</b> 轻松</span>'
            f'<span><i class="sw" style="background:var(--warn)"></i>'
            f'<b>{thr*100:.0f}%</b> 阈值</span>'
            f'<span><i class="sw" style="background:var(--bad)"></i>'
            f'<b>{it*100:.0f}%</b> 间歇</span></div>'
            '<div class="grow"></div>'
            '<div class="mini">按逐点心率与 LTHR 划分，全年所有跑步采样</div>')


def _load(f, mode) -> str:
    ws = f.load_weekly or []
    if len(ws) < 4:
        return '<p class="lead">训练负荷数据不足。</p>'
    peak = max(ws, key=lambda w: w["load"])
    top = sorted(ws, key=lambda w: w["load"], reverse=True)[:1]
    ctl = [w["ctl"] for w in ws]
    mx = max(1.0, max(ctl))
    pts = " ".join(f"{i/(len(ctl)-1)*300+10:.1f},{(1-v/mx)*100+10:.1f}"
                   for i, v in enumerate(ctl))
    kmx = max(1.0, max(w["km"] for w in ws))
    bars = "".join(
        f'<i class="{"hot" if w is peak else ""}" '
        f'style="height:{max(1,w["km"]/kmx*86):.0f}px"></i>' for w in ws)
    return (f'<div class="big">{peak["ctl"]:.0f}<span class="u">CTL · {peak["start"][5:]} 周</span></div>'
            f'<p class="lead">全年最高负荷出现在这一周，'
            f'{peak["km"]:.0f} km、{peak["load"]} 负荷。</p>'
            '<svg viewBox="0 0 320 120" width="100%" height="86" aria-hidden="true">'
            f'<polyline points="{pts}" fill="none" stroke="var(--brand-ink)" '
            'stroke-width="1.8"/></svg>'
            f'<div class="bars" style="height:86px">{bars}</div>'
            '<div class="grow"></div>'
            f'<div class="mini">线是 CTL（42 天），柱是周里程 · 共 {len(ws)} 周</div>')


def _body(f, mode) -> str:
    b = f.body or {}
    if not b.get("ok"):
        return ('<p class="lead">今年的身体数据样本不够，<br>这一屏先跳过。</p>'
                '<div class="grow"></div>'
                f'<div class="mini">睡眠 {b.get("sleep_days", 0)} 天 · '
                f'HRV {b.get("hrv_days", 0)} 天（需要 ≥120 天）</div>')
    rhr = (f'{b.get("rhr_start")} → <b>{b.get("rhr_end")}</b> 次/分'
           if b.get("rhr_end") else "-")
    delta = b.get("rhr_delta")
    dl = f'{delta:+.0f}' if isinstance(delta, (int, float)) else "-"
    weight = ""
    if b.get("weight_ok"):
        weight = (f'<div class="row"><b>{b.get("weight_delta"):+.1f} kg</b>'
                  '<span>体重变化（仅自己可见）</span></div>')
    else:
        weight = ""
    return (f'<div class="big">{b.get("sleep_avg"):.1f}<span class="u">睡眠得分</span></div>'
            f'<p class="lead">静息心率 {rhr}，全年 {dl}。<br>'
            f'HRV 平均 {b.get("hrv_avg"):.0f}。</p>'
            '<div style="margin-top:10px">'
            f'<div class="row"><b>{b.get("rhr_days")} 天</b><span>静息心率记录</span></div>'
            f'<div class="row"><b>{b.get("sleep_days")} 天</b><span>睡眠记录</span></div>'
            f'{weight}</div>'
            '<div class="grow"></div>'
            '<div class="mini">只画变化，不评判；绝对值默认不分享</div>')


def _habit(f, mode) -> str:
    hours = f.start_hours or [0] * 24
    mx = max(1, max(hours))
    bars = "".join(
        f'<i style="height:{max(1, h/mx*44):.0f}px" title="{i} 点 {h} 次"></i>'
        for i, h in enumerate(hours))
    w = f.weather or {}
    hot = w.get("hot") or {}
    cold = w.get("cold") or {}
    peak_h = max(range(24), key=lambda i: hours[i]) if any(hours) else 0
    return (f'<div class="big">{peak_h}<span class="u">点 · 最常出发</span></div>'
            f'<p class="lead">最早 {esc(f.earliest or "-")}，最晚 {esc(f.latest or "-")}。'
            f'<br>周末跑了 {f.weekend_km*100:.0f}% 的里程。'
            + (f' 周{"一二三四五六日"[f.weekday.index(max(f.weekday))]}出门最多。'
               if any(f.weekday) else '') + '</p>'
            f'<div class="hours">{bars}</div>'
            '<div class="mini">0 点 → 23 点 · 出发次数</div>'
            '<div class="grow"></div>'
            f'<div class="note">跑步时最热 {hot.get("temp", "-")}°C'
            f'（{_md(hot.get("date", ""))}），最冷 {cold.get("temp", "-")}°C'
            f'（{_md(cold.get("date", ""))}）。</div>')


def _keyword(f, kw, mode) -> str:
    p = kw["primary"]
    secs = kw.get("secondary") or []
    chips = "".join(f'<span>{esc(s["label"])} · {esc(s["evidence"])}</span>'
                    for s in secs)
    wk = f.run_km / max(1, f.weeks)
    active = f.active_days / max(1, f.days) * 100
    return ('<div class="grow"></div>'
            f'<div class="center" style="margin-top:4px">'
            f'{yearart.badge(p["id"], 76)}'
            f'<div><div class="kwbig">{esc(p["label"])}</div></div></div>'
            f'<div class="kwev">{esc(p["evidence"])}</div>'
            f'<div class="chips">{chips}</div>'
            f'<div class="stat3">'
            f'<div><b>{(f.longest or {}).get("km", 0)}</b><small>最长一次 km</small></div>'
            f'<div><b>{wk:.0f}</b><small>周均 km</small></div>'
            f'<div><b>{active:.0f}%</b><small>出勤率</small></div></div>'
            '<div class="grow"></div>'
            '<div class="note">标签由规则给出，每一项都能回指数据；'
            '不做玄学测试。</div>')


def _summary(f, kw, mode) -> str:
    p = kw["primary"]
    return (f'<div class="big">{_km(f.run_km)}<span class="u">km</span></div>'
            f'<p class="lead">{f.runs} 次 · {f.hours:.0f} 小时 · '
            f'+{f.ascent:,.0f} m<br>你的 {f.year} 年，是这样跑完的。</p>'
            f'<div class="chips"><span>{esc(p["label"])}</span>'
            f'<span>{f.long25} 次 ≥25 km</span>'
            f'<span>{f.active_days} 天在动</span></div>'
            '<div style="margin-top:10px">'
            f'<div class="row"><b>{f.run_km/max(1,f.runs):.1f} km</b>'
            '<span>平均每次</span></div>'
            f'<div class="row"><b>{(f.longest or {}).get("km", 0)} km</b>'
            '<span>单次最长</span></div></div>'
            '<div class="grow"></div>'
            '<div class="note">2027，继续跑。</div>')


def _screens(f, kw, mode="story"):
    """返回 12 屏 (idx, kicker, inner) 列表。一屏一个主角。"""
    return [
        (0, "ROUTE · 2026", _cover(f, mode)),
        (1, "总量", _totals(f, mode)),
        (2, "节奏", _rhythm(f, mode)),
        (3, "地图", _map(f, mode)),
        (4, "大日子", _bigday(f, mode)),
        (5, "速度", _speed(f, mode)),
        (6, "强度", _intensity(f, mode)),
        (7, "负荷", _load(f, mode)),
        (8, "身体", _body(f, mode)),
        (9, "习惯", _habit(f, mode)),
        (10, "关键词", _keyword(f, kw, mode)),
        (11, "总成绩单", _summary(f, kw, mode)),
    ]


# ---------------------------------------------------------------------------
# 对外
# ---------------------------------------------------------------------------

def render(store, year: int, today: dt.date | None = None,
           force: bool = False, all_screens: bool = False) -> str:
    """整份故事（12 屏）。`force` 只给本地测试：无视 12/20 的解锁时间。"""
    st = status(year, today)
    if st == "locked" and not force:
        return _shell(
            '<div style="padding:40px 24px;max-width:420px;margin:0 auto">'
            f'<div class="kick">ROUTE · {year}</div>'
            '<div style="font-size:28px;font-weight:700;margin:10px 0">年报还没到时间</div>'
            '<p class="lead">12 月 20 日开放预览版，1 月 1 日解锁完整版。</p></div>',
            f"{year} 年报", cls="")
    rep = yearreport.build(store, year, today)
    if not rep.get("ok"):
        return _shell(
            '<div style="padding:40px 24px;max-width:420px;margin:0 auto">'
            f'<p class="lead">{esc(rep.get("error"))}</p></div>',
            f"{year} 年报", cls="")
    f, kw = rep["facts"], rep["keywords"]
    obj = yearreport.Facts(**f)
    obj.preview = (st == "preview") or (force and st == "locked")
    body = "".join(_slot(_scr(i, k, inner, "story", True), "story")
                   for i, k, inner in _screens(obj, kw, "story"))
    cls = "wrapdeck" if all_screens else "deck"
    return _shell(body, f"{year} 年报", cls=cls)


def share_html(store, year: int, idx: int, today: dt.date | None = None,
               force: bool = True) -> str:
    """单屏分享卡：360×450 逻辑，外层按 3× 渲染成 1080×1350。"""
    rep = yearreport.build(store, year, today)
    if not rep.get("ok"):
        raise ValueError(rep.get("error") or "没有数据")
    f, kw = rep["facts"], rep["keywords"]
    obj = yearreport.Facts(**f)
    obj.preview = (status(year, today) == "preview")
    for i, k, inner in _screens(obj, kw, "share"):
        if i == idx:
            screen = _scr(i, k, inner, "share", False)
            return (
                '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
                f'<title>{year} 年报 · {idx}</title><style>{CSS}'
                'html,body{margin:0;background:#070B12;width:1080px;height:1350px;'
                'overflow:hidden}.card{width:1080px;height:1350px;overflow:hidden}'
                '.card .frame{position:absolute;left:0;top:0;transform:scale(3);'
                'transform-origin:top left}'
                '</style></head><body><div class="card"><div class="frame">'
                + screen + '</div></div></body></html>')
    raise ValueError("没有这一屏")


def render_card(store, year: int, idx: int, out_png: Path,
                today: dt.date | None = None) -> Path:
    """生成 1080×1350 的分享 PNG。调用本机浏览器截图，和活动卡同一套管线。"""
    from .card import shoot

    out_png = Path(out_png).resolve()
    html_path = out_png.with_suffix(".html")
    html_path.parent.mkdir(parents=True, exist_ok=True)
    html_path.write_text(share_html(store, year, idx, today), encoding="utf-8")
    return shoot(html_path, out_png, w=1080, h=1350)

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""跑者画像 · 一屏分享图（1080×1920，以图表为核心）。

数据：`build.build()`（只读 data/garmin.db，无网络，口径同 docs/跑者能力评估体系.md）。
产出：share.html（静态）+ share.png（Chrome headless 1080×1920 截图）。

版式（1080×1920 一屏，无滚动）：
  头部（品牌 + 数据窗口）
  主卡：综合分 63 / L3 良好 + headline + 4 个关键 KPI | 六维雷达（虚线 = 60 分良好线）
  图表行：后程维持（4 场比赛后/前段速度，短板 41）| 近 8 周跑量柱状图 | 强度分布三区
  成长方向：P0 后程维持 41 → ≥55（8 周）+ 四条动作
"""
from __future__ import annotations

import argparse
import datetime as dt
import html as _html
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build as AB  # noqa: E402

W, H = 1080, 1920
RADAR_ORDER = ["aerobic", "speed", "climb", "endurance", "late", "recovery"]
RADAR_SHORT = {"aerobic": "有氧", "speed": "速度", "climb": "爬升",
               "endurance": "耐力", "late": "后程", "recovery": "恢复"}
# 等级语义色：强 / 良好 / 发展中 / 待补强
C_STRONG = "#4FD6A6"
C_GOOD = "#4EC4D6"
C_FAIR = "#D6A75A"
C_WEAK = "#E8695C"


def _esc(x) -> str:
    return _html.escape(str(x), quote=True)


def _level_color(score) -> str:
    if score is None:
        return "#7E9AA8"
    if score >= 75:
        return C_STRONG
    if score >= 60:
        return C_GOOD
    if score >= 45:
        return C_FAIR
    return C_WEAK


def _clamp(v, lo=0.0, hi=100.0):
    return max(lo, min(hi, v))


# ---------------------------------------------------------------------------
# 六维雷达（SVG，inline）
# ---------------------------------------------------------------------------
def svg_radar(data: dict) -> str:
    axes = data["axes"]
    VW, VH = 520, 456
    cx, cy, R = 260.0, 232.0, 140.0

    def pt(i: int, r: float):
        a = -math.pi / 2 + i * math.pi / 3
        return cx + r * math.cos(a), cy + r * math.sin(a)

    def hexa(r: float) -> str:
        return " ".join(f"{x:.1f},{y:.1f}" for x, y in (pt(i, r) for i in range(6)))

    out = [f'<svg viewBox="0 0 {VW} {VH}" xmlns="http://www.w3.org/2000/svg" '
           f'role="img" aria-label="六维能力雷达">']
    out.append(
        '<defs>'
        '<radialGradient id="rfill" cx="50%" cy="50%" r="62%">'
        '<stop offset="0%" stop-color="#4EC4D6" stop-opacity=".34"/>'
        '<stop offset="100%" stop-color="#4EC4D6" stop-opacity=".07"/>'
        '</radialGradient>'
        '<filter id="rglow" x="-60%" y="-60%" width="220%" height="220%">'
        '<feGaussianBlur stdDeviation="4" result="b"/>'
        '<feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge>'
        '</filter>'
        '</defs>'
    )
    # 网格环 + 轴线
    for f in (0.2, 0.4, 0.6, 0.8, 1.0):
        dash = ' stroke-dasharray="5 5"' if abs(f - 0.6) < 1e-9 else ''
        if abs(f - 0.6) < 1e-9:
            out.append(f'<polygon points="{hexa(R * f)}" fill="none" stroke="{C_FAIR}" '
                       f'stroke-opacity=".55" stroke-width="1.4"{dash}/>')
        else:
            out.append(f'<polygon points="{hexa(R * f)}" fill="none" '
                       f'stroke="rgba(126,205,224,.13)" stroke-width="1"/>')
    for i in range(6):
        x, y = pt(i, R)
        out.append(f'<line x1="{cx:.0f}" y1="{cy:.0f}" x2="{x:.1f}" y2="{y:.1f}" '
                   f'stroke="rgba(126,205,224,.12)" stroke-width="1"/>')

    # 数据多边形
    pts = []
    for i, k in enumerate(RADAR_ORDER):
        s = _clamp(float(axes[k].get("score") or 0))
        pts.append(pt(i, R * s / 100.0))
    d_pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    out.append(f'<polygon points="{d_pts}" fill="url(#rfill)" stroke="#4EC4D6" '
               f'stroke-width="3" stroke-linejoin="round"/>')

    # 顶点
    for i, k in enumerate(RADAR_ORDER):
        s = float(axes[k].get("score") or 0)
        x, y = pts[i]
        c = _level_color(s)
        weak = s < 45
        if weak:
            out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="15" fill="{c}" fill-opacity=".2"/>')
        r = 7 if weak else 5.5
        flt = ' filter="url(#rglow)"' if weak else ''
        out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="{c}" '
                   f'stroke="#0B1419" stroke-width="2.5"{flt}/>')

    # 轴标签（短名 + 分数，一行）
    anchors = ["middle", "start", "start", "middle", "end", "end"]
    lab_pos = [(cx, cy - R - 22), (cx + (R + 17) * 0.866, cy - (R + 17) * 0.5 + 8),
               (cx + (R + 17) * 0.866, cy + (R + 17) * 0.5 + 9), (cx, cy + R + 37),
               (cx - (R + 17) * 0.866, cy + (R + 17) * 0.5 + 9),
               (cx - (R + 17) * 0.866, cy - (R + 17) * 0.5 + 8)]
    for i, k in enumerate(RADAR_ORDER):
        s = int(round(float(axes[k].get("score") or 0)))
        c = _level_color(s)
        x, y = lab_pos[i]
        fw_name = "600"
        out.append(
            f'<text x="{x:.1f}" y="{y:.1f}" text-anchor="{anchors[i]}" '
            f'font-size="19" font-weight="{fw_name}" fill="#9DB4C2">'
            f'{_esc(RADAR_SHORT[k])}'
            f'<tspan dx="5" font-size="27" font-weight="700" fill="{c}">{s}</tspan>'
            f'</text>'
        )
    out.append("</svg>")
    return "".join(out)


# ---------------------------------------------------------------------------
# 后程维持：比赛后段 / 前段速度（以 1.00 理想线为基准，向左掉速、向右保持）
# ---------------------------------------------------------------------------
def _race_short(r: dict) -> str:
    n = (r.get("name") or "").replace(" - ", " ").strip()
    city = n.split(" ")[0] if n else ""
    for suf in ("白族自治州", "自治州", "市"):
        if city.endswith(suf):
            city = city[: -len(suf)]
    cat = r.get("category") or ""
    return f"{city}{cat}" if city else (cat or "比赛")


def late_rows_html(races: list[dict]) -> str:
    dom_lo, dom_hi = 0.62, 1.10

    def px(v):
        return (v - dom_lo) / (dom_hi - dom_lo) * 100.0

    zero = px(1.0)  # 理想线位置（79.17%）
    rows = []
    for r in reversed(races):  # 最新在前
        f = float(r.get("fade") or 0)
        if f >= 0.95:
            tone = "good"
        elif f >= 0.85:
            tone = "warn"
        else:
            tone = "bad"
        dot = ""
        if f < 1.0:
            left = px(f)
            width = zero - left
        else:
            left = zero
            width = max(1.2, px(f) - zero)
            if f < 1.01:      # 正好持平（1.00×）：条宽太细，用一个绿点标在理想线上
                dot = '<i class="lr-dot good" style="left:79.17%"></i>'
        val = f"{f:.2f}×"
        sub = f'{str(r.get("date") or "")[5:]} · {r.get("dur") or ""} · HR {r.get("hr") or "—"}'
        rows.append(
            f'<div class="late-row">'
            f'<div class="lr-lab"><b>{_esc(_race_short(r))}</b><span>{_esc(sub)}</span></div>'
            f'<div class="lr-track"><i class="lr-zero"></i>'
            f'<i class="lr-bar {tone}" style="left:{left:.2f}%;width:{width:.2f}%"></i>{dot}</div>'
            f'<div class="lr-val {tone} num">{_esc(val)}</div>'
            f'</div>'
        )
    ticks = [(0.70, "16.67%", "-50%", ""), (0.80, "37.50%", "-50%", ""),
             (0.90, "58.33%", "-50%", ""), (1.00, "79.17%", "-50%", " z1"),
             (1.10, "100%", "-100%", "")]
    axis = "".join(
        f'<span class="{cls.strip()}" style="left:{left};transform:translateX({tx})">'
        f'{v:.2f}</span>' for v, left, tx, cls in ticks)
    return (f'<div class="late-plot"><div class="late-rows">{"".join(rows)}</div>'
            f'<div class="late-axis num">{axis}</div></div>')


# ---------------------------------------------------------------------------
# 近 8 周跑量（柱状图，HTML 柱）
# ---------------------------------------------------------------------------
def weeks_html(weeks: list[dict]) -> str:
    mx = max([float(w.get("km") or 0) for w in weeks] + [1.0])
    hi_i = max(range(len(weeks)), key=lambda i: float(weeks[i].get("km") or 0))
    last_i = len(weeks) - 1
    bars, labels = [], []
    for i, w in enumerate(weeks):
        km = float(w.get("km") or 0)
        ratio = km / mx
        cls = "wk-col"
        if i == hi_i:
            cls += " hi"
        if i == last_i and i != hi_i:
            cls += " cur"
        bars.append(
            f'<div class="{cls}"><span class="wk-v num">{km:.0f}</span>'
            f'<i class="wk-b" style="height:calc((100% - 24px) * {ratio:.3f})"></i></div>'
        )
        labels.append(f'<span>{_esc(w.get("label") or "")}</span>')
    return (f'<div class="wk-chart"><div class="wk-bars">{"".join(bars)}</div></div>'
            f'<div class="wk-x num">{"".join(labels)}</div>')


# ---------------------------------------------------------------------------
# 强度分布（近 28 天 · HRmax 80/88% 三区）
# ---------------------------------------------------------------------------
def intensity_html(zones: list[float]) -> str:
    z = [float(x or 0) for x in (zones + [0, 0, 0])[:3]]
    low, mod, high = z
    cols = [
        ("低强度", low, "#7FB6C4"),
        ("中强度", mod, C_FAIR),
        ("高强度", high, C_WEAK),
    ]
    cells = "".join(
        f'<div class="iz-c"><span>{name}</span>'
        f'<b class="num" style="color:{col}">{v:.1f}<small>%</small></b></div>'
        for name, v, col in cols
    )
    segs = (f'<i style="width:{low:.2f}%;background:#2A7C8E"></i>'
            f'<i style="width:{mod:.2f}%;background:{C_FAIR}"></i>'
            f'<i style="width:{high:.2f}%;background:{C_WEAK};min-width:5px"></i>')
    return f'<div class="iz-cols">{cells}</div><div class="iz-bar">{segs}</div>'


# ---------------------------------------------------------------------------
# 页面
# ---------------------------------------------------------------------------
def _mmdd(d: str) -> str:
    return (d or "")[5:]


def render(data: dict) -> str:
    meta = data["meta"]
    prof = data["profile"]
    axes = data["axes"]
    sc = data["scores"]
    b5 = (data.get("b5") or {}).get("current") or {}
    km1 = (data.get("b5") or {}).get("km1") or {}
    late_m = {m[0]: m for m in (axes["late"].get("metrics") or [])}
    end_m = {m[0]: m for m in (axes["endurance"].get("metrics") or [])}
    clm_m = {m[0]: m for m in (axes["climb"].get("metrics") or [])}

    # 强项 / 短板（动态）
    ranked = sorted([k for k in RADAR_ORDER if sc.get(k) is not None], key=lambda k: -sc[k])
    top2 = ranked[:2]
    weak_k = ranked[-1]
    note_top = " · ".join(f"{RADAR_SHORT[k]} {int(round(sc[k]))}" for k in top2)
    note_weak = f"{RADAR_SHORT[weak_k]} {int(round(sc[weak_k]))}"
    weak_score = int(round(sc[weak_k]))

    # KPI
    k5_t = AB.fmt_time(b5.get("t") or 0) if b5 else "—"
    k5_sub = f'实测 VDOT {float(b5.get("vdot") or 0):.1f}' if b5 else "—"
    k1_t = AB.fmt_pace(km1.get("t") or 0) if km1 else "—"
    k1_sub = f'{float(km1.get("speed") or 0) * 3.6:.1f} km/h' if km1 else "—"
    vam = clm_m.get("爬楼 VAM") or ["", "—", ""]
    longm = end_m.get("最长移动时长") or ["", "—", ""]

    # 后程 KPI
    half_v = (late_m.get("半马后/前段") or ["", "—", ""])[1]
    b_v = float((late_m.get("Riegel 疲劳指数") or ["", "0", ""])[1] or 0)
    t_v = (late_m.get("T 课末段衰减") or ["", "—", ""])[1].replace("-", "−")
    full_fades = [float(r.get("fade") or 0) for r in (meta.get("race_list") or [])
                  if r.get("category") == "全马"]
    full_lo = min(full_fades) if full_fades else None
    if full_fades:
        _lo, _hi = min(full_fades), max(full_fades)
        full_txt = f"{_lo:.2f}×" if abs(_hi - _lo) < 0.005 else f"{_lo:.2f}–{_hi:.2f}×"
    else:
        full_txt = "—"

    css = CSS
    body = f"""
<header class="hd">
  <div class="brand">
    <span class="logo">RC</span>
    <span class="bt"><b>RUNNERCOACH</b><i>跑者能力画像 · RUNNER PROFILE</i></span>
  </div>
  <div class="hd-r num">截至 <b>{_esc(meta["date"])}</b> · 近 90 天 <b>{int(meta["n_runs_90"])}</b> 次 · <b>{float(meta["total_km_90"]):.0f}</b> km · <b>{float(meta["total_h_90"]):.0f}</b> h</div>
</header>

<section class="card hero">
  <div class="hero-grid">
    <div class="hero-l">
      <div class="kicker">
        <span>OVERALL · 综合能力</span>
        <span class="goals"><em class="on">路跑 {int(prof["overall_road"])}</em><em>越野 {int(prof["overall_trail"])}</em></span>
      </div>
      <div class="score-row">
        <span class="score num">{int(prof["overall_road"])}</span>
        <span class="score-of num">/100</span>
        <div class="score-side">
          <span class="lvl {_esc(prof["cls"])}">{_esc(prof["level"])}</span>
          <div class="score-note">强项 <b>{_esc(note_top)}</b><br>短板 <b class="weak">{_esc(note_weak)}</b></div>
        </div>
      </div>
      <p class="headline">{_esc(prof["headline"])}</p>
      <div class="kpi4">
        <div class="kpi"><span>5 km 最佳</span><b class="num">{_esc(k5_t)}</b><small>{_esc(k5_sub)}</small></div>
        <div class="kpi"><span>1 km 最佳</span><b class="num">{_esc(k1_t)}</b><small>{_esc(k1_sub)}</small></div>
        <div class="kpi"><span>爬楼 VAM</span><b class="num">{_esc(vam[1])}</b><small>{_esc(vam[2])} · 12 层</small></div>
        <div class="kpi"><span>最长移动</span><b class="num">{_esc(longm[1])}</b><small>{_esc(longm[2])}</small></div>
      </div>
    </div>
    <div class="hero-r">
      <div class="radar-h"><span>六维能力 · 0–100</span><em>虚线 = 60 分良好线</em></div>
      {svg_radar(data)}
    </div>
  </div>
</section>

<div class="charts">
  <section class="card late">
    <div class="card-h">
      <h3><u class="idx">02</u> 后程维持 <em>比赛后段 / 前段速度</em></h3>
      <span class="pill l1">L1 待补强 {weak_score}</span>
    </div>
    {late_rows_html(meta.get("race_list") or [])}
    <div class="late-foot">
      <div class="lf"><span>Riegel 疲劳指数</span><b class="num bad">{b_v:.2f}</b><small>理想 1.06</small></div>
      <div class="lf"><span>半马后 / 前段</span><b class="num good">{_esc(half_v)}</b><small>2 场稳</small></div>
      <div class="lf"><span>T 课末段衰减</span><b class="num cy">{_esc(t_v)}</b><small>间歇不掉</small></div>
    </div>
    <p class="late-note">全马后段只剩前段 <b>{_esc(full_txt)}</b> 速度<br>短板是<b>长距离抗疲劳与配速控制</b>，不是有氧上限</p>
  </section>

  <div class="rt">
    <section class="card wk">
      <div class="card-h">
        <h3><u class="idx">04</u> 近 8 周跑量 <em>km / 周</em></h3>
        <span class="wk-sum">均 <b class="num">{sum(float(w.get("km") or 0) for w in meta["weeks"]) / max(1, len(meta["weeks"])):.0f}</b> km</span>
      </div>
      {weeks_html(meta["weeks"])}
    </section>
    <section class="card iz">
      <div class="card-h">
        <h3><u class="idx">05</u> 强度分布 <em>近 28 天</em></h3>
        <span class="pill soft">HRmax 三区</span>
      </div>
      <div class="iz-body">{intensity_html(meta.get("zones28") or [])}
      <p class="iz-tip">低强度占 <b>{float((meta.get("zones28") or [0])[0]):.0f}%</b>：有氧底子已够厚，缺的是<b>恢复后的质量课</b></p></div>
      <p class="iz-foot">力量 <b>{int(meta.get("strength_28") or 0)}</b> 次 / <b>{int(meta.get("strength_28_min") or 0)}</b> min · 长跑 ≥90 min <b>{int(meta.get("long_90") or 0)}</b> 次</p>
    </section>
  </div>
</div>

<section class="card growth">
  <div class="card-h">
    <h3><u class="idx">03</u> 8 周成长方向 <em>只主攻最弱一维</em></h3>
    <span class="pill p0">P0 主攻</span>
  </div>
  <div class="grow-main">
    <div class="gm-item"><span>当前 · 后程维持</span><b class="num bad">{weak_score}</b></div>
    <span class="gm-arrow">→</span>
    <div class="gm-item"><span>8 周目标</span><b class="num good">≥55</b></div>
    <div class="gm-sub">全马后段 <b>{_esc(full_txt)}</b> → <b class="good">≥0.90×</b><br>Riegel 疲劳指数 <b>{b_v:.2f}</b> → <b class="good">≤1.10</b></div>
    <div class="gm-keep">保持：有氧 {int(round(sc["aerobic"]))} · 速度 {int(round(sc["speed"]))}<br>护栏：ACWR 0.8–1.3 · 周量增幅 ≤10%</div>
  </div>
  <div class="gchips">
    <span>① 疲劳下配速 3×8 min @MP</span>
    <span>② 长跑 150–180 min</span>
    <span>③ 力量 2 次 / 周</span>
    <span>④ 前 10 km 慢 3–5 s/km</span>
  </div>
</section>

<footer class="ft">
  <span><b>RunnerCoach</b> · 跑者能力画像 · 六维口径见 docs/跑者能力评估体系.md</span>
  <span>数据截至 {_esc(meta["date"])} · 仅作训练参考，不构成医疗建议</span>
</footer>
"""

    return (
        "<!DOCTYPE html>\n<html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=1080\">"
        "<title>跑者能力画像 · 分享图</title>"
        f"<style>{css}</style></head>"
        f"<body><div class=\"frame\">{body}</div></body></html>"
    )


# ---------------------------------------------------------------------------
# 截图（Chrome headless，1080×1920，DPR 1）
# ---------------------------------------------------------------------------
def find_chrome() -> str | None:
    cands = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
    ]
    for c in cands:
        if os.path.exists(c):
            return c
    for name in ("google-chrome", "chrome", "chromium", "chromium-browser"):
        p = shutil.which(name)
        if p:
            return p
    return None


def shoot(html_path: Path, png_path: Path) -> None:
    chrome = find_chrome()
    if not chrome:
        raise SystemExit("找不到 Chrome / Chromium，先看 share.html 或安装 Chrome 后重试")
    cmd = [chrome, "--headless=new", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
           "--force-device-scale-factor=1", f"--window-size={W},{H}",
           f"--screenshot={png_path}", html_path.resolve().as_uri()]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   timeout=90)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="跑者画像一屏分享图")
    ap.add_argument("--no-shot", action="store_true", help="只生成 share.html，不截图")
    args = ap.parse_args(argv)
    data = AB.build()
    html = render(data)
    out_html = HERE / "share.html"
    out_html.write_text(html, encoding="utf-8")
    print(f"wrote {out_html} ({len(html)} bytes, {data['meta']['date']})")
    if not args.no_shot:
        out_png = HERE / "share.png"
        shoot(out_html, out_png)
        print(f"wrote {out_png} ({out_png.stat().st_size} bytes)")
    return 0


CSS = r"""*{margin:0;padding:0;box-sizing:border-box}
html,body{width:1080px;height:1920px;overflow:hidden;background:#070C11}
body{color:#EDF4F8;font-family:'Bahnschrift','DIN Alternate','PingFang SC','Microsoft YaHei','Noto Sans SC',sans-serif;-webkit-font-smoothing:antialiased}
.num{font-variant-numeric:tabular-nums;letter-spacing:-.01em}
.frame{width:1080px;height:1920px;padding:42px 46px 32px;display:flex;flex-direction:column;gap:20px;
  background:
    radial-gradient(760px 440px at 84% -8%,rgba(27,131,153,.28),transparent 70%),
    radial-gradient(560px 320px at -6% 102%,rgba(27,131,153,.10),transparent 70%),
    #070C11}

/* ---------- header ---------- */
.hd{flex:none;height:50px;display:flex;align-items:center;justify-content:space-between}
.brand{display:flex;align-items:center;gap:12px}
.logo{width:40px;height:40px;border-radius:11px;background:linear-gradient(135deg,#4EC4D6,#1B8399);color:#04141A;font-size:16px;font-weight:800;letter-spacing:.5px;display:flex;align-items:center;justify-content:center}
.bt{display:flex;align-items:baseline;gap:10px}
.bt b{font-size:15px;font-weight:700;letter-spacing:2.6px;color:#DCEAF2}
.bt i{font-style:normal;font-size:13.5px;letter-spacing:1px;color:#7E9AA8}
.hd-r{font-size:13px;color:#7E9AA8;letter-spacing:.3px;white-space:nowrap}
.hd-r b{color:#C9DCE6;font-weight:600}

/* ---------- cards ---------- */
.card{background:linear-gradient(180deg,#0D161D 0%,#0A1218 100%);border:1px solid rgba(126,205,224,.16);border-radius:24px;padding:24px 26px;position:relative;overflow:hidden;min-width:0;min-height:0}
.card-h{flex:none;display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:10px}
.card-h h3{font-size:16px;font-weight:700;letter-spacing:.6px;color:#E7F2F7;display:flex;align-items:baseline;gap:8px;white-space:nowrap}
.card-h h3 .idx{font-style:normal;text-decoration:none;font-size:12px;font-weight:700;color:#4EC4D6;letter-spacing:1px}
.card-h h3 em{font-style:normal;font-size:12px;font-weight:400;color:#6F8A99;letter-spacing:.3px}
.pill{flex:none;display:inline-flex;align-items:center;font-size:12.5px;font-weight:700;padding:5px 12px;border-radius:999px;white-space:nowrap;letter-spacing:.3px}
.pill.l1{background:rgba(232,105,92,.16);border:1px solid rgba(232,105,92,.5);color:#F49389}
.pill.p0{background:rgba(232,105,92,.16);border:1px solid rgba(232,105,92,.5);color:#F49389}
.pill.soft{background:rgba(126,205,224,.08);border:1px solid rgba(126,205,224,.2);color:#9DB4C2;font-weight:600}

/* ---------- hero ---------- */
.hero{flex:.92;display:flex;align-items:stretch;padding:24px 28px}
.hero-grid{display:grid;grid-template-columns:minmax(0,1fr) 486px;column-gap:14px;align-items:stretch;width:100%;height:100%}
.hero-l{display:flex;flex-direction:column;justify-content:flex-start;min-width:0;height:100%;padding:4px 0 2px}
.hero-l .score-row{margin-top:auto}
.hero-l .kpi4{margin-top:auto}
.kicker{display:flex;align-items:center;gap:12px;font-size:12px;font-weight:600;letter-spacing:1.5px;color:#7E9AA8}
.kicker .goals{display:inline-flex;gap:6px;letter-spacing:0}
.goals em{font-style:normal;font-size:12px;padding:3px 10px;border-radius:999px;border:1px solid rgba(126,205,224,.18);color:#7E9AA8}
.goals em.on{background:rgba(78,196,214,.16);border-color:rgba(78,196,214,.45);color:#BFEFF6;font-weight:600}
.score-row{display:flex;align-items:flex-end;margin-top:2px}
.score{font-size:196px;line-height:.86;font-weight:700;letter-spacing:-6px;
  background:linear-gradient(180deg,#F6FCFF 12%,#8FDDE8 96%);-webkit-background-clip:text;background-clip:text;color:transparent}
.score-of{font-size:23px;color:#7E9AA8;margin:0 0 26px 2px;letter-spacing:.4px}
.score-side{margin:0 0 20px 16px;display:flex;flex-direction:column;gap:8px}
.lvl{display:inline-flex;align-self:flex-start;font-size:15px;font-weight:700;padding:5px 13px;border-radius:999px;letter-spacing:.4px}
.lvl.l1{background:rgba(232,105,92,.16);border:1px solid rgba(232,105,92,.5);color:#F49389}
.lvl.l2{background:rgba(214,167,90,.15);border:1px solid rgba(214,167,90,.45);color:#E3BA72}
.lvl.l3{background:rgba(78,196,214,.14);border:1px solid rgba(78,196,214,.45);color:#8FE4EF}
.lvl.l4,.lvl.l5{background:rgba(79,214,166,.14);border:1px solid rgba(79,214,166,.45);color:#74E0B8}
.score-note{font-size:13px;line-height:1.55;color:#93AEBD}
.score-note b{color:#E3F0F6;font-weight:600}
.score-note b.weak{color:#F49389}
.headline{margin:10px 0 14px;font-size:20.5px;line-height:1.5;font-weight:500;color:#C9DCE6;max-width:430px}
.kpi4{display:grid;grid-template-columns:1fr 1fr;gap:10px 12px;max-width:446px}
.kpi{background:#0E1A21;border:1px solid rgba(126,205,224,.10);border-radius:14px;padding:12px 14px 11px;display:flex;flex-direction:column;gap:1px;min-width:0}
.kpi span{font-size:12px;color:#7E9AA8;letter-spacing:.4px}
.kpi b{font-size:30px;font-weight:700;color:#F1F8FC;line-height:1.16;white-space:nowrap}
.kpi small{font-size:11.5px;color:#7E9AA8;margin-top:1px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.hero-r{display:flex;flex-direction:column;justify-content:flex-start;min-width:0;height:100%;padding-top:3px}
.hero-r .radar-h{flex:none}
.hero-r svg{margin-top:auto;margin-bottom:auto;flex:none}
.radar-h{display:flex;align-items:baseline;justify-content:space-between;padding:0 8px 0 8px;margin-bottom:-6px}
.radar-h span{font-size:12.5px;font-weight:600;letter-spacing:1.2px;color:#9DB4C2}
.radar-h em{font-style:normal;font-size:11.5px;color:#6F8A99}
.hero-r svg{display:block;width:100%;height:auto}

/* ---------- charts row ---------- */
.charts{flex:1.08;display:grid;grid-template-columns:1.12fr 1fr;gap:16px;min-height:0}
.charts>.card{display:flex;flex-direction:column}
.rt{display:flex;flex-direction:column;gap:16px;min-height:0;min-width:0}
.rt .card{display:flex;flex-direction:column}
.rt .wk{flex:1.42}
.rt .iz{flex:1}

/* 后程维持 */
.late-plot{flex:1;display:flex;flex-direction:column;min-height:0}
.late-rows{flex:1;display:flex;flex-direction:column;justify-content:space-around;gap:0;min-height:0}
.late-row{display:grid;grid-template-columns:126px minmax(0,1fr) 68px;align-items:center;column-gap:12px;padding:14px 0;border-bottom:1px dashed rgba(126,205,224,.09)}
.late-row:last-child{border-bottom:none}
.lr-lab{min-width:0;line-height:1.3}
.lr-lab b{display:block;font-size:15.5px;font-weight:600;color:#E3F0F6;white-space:nowrap}
.lr-lab span{display:block;font-size:11.5px;color:#6F8A99;margin-top:2px;white-space:nowrap}
.lr-track{position:relative;height:28px;border-radius:7px;background:rgba(126,205,224,.06)}
.lr-zero{position:absolute;left:79.17%;top:-4px;bottom:-4px;width:1.5px;background:rgba(237,244,248,.5);z-index:2}
.lr-bar{position:absolute;top:6px;height:16px;border-radius:4px;z-index:1}
.lr-bar.bad{background:linear-gradient(90deg,#8A332D,#E8695C)}
.lr-bar.warn{background:linear-gradient(90deg,#8A6A32,#D6A75A)}
.lr-bar.good{background:linear-gradient(90deg,#2C8A6E,#4FD6A6)}
.lr-dot{position:absolute;top:50%;width:11px;height:11px;border-radius:50%;transform:translate(-50%,-50%);z-index:3;border:2px solid #0B1419}
.lr-dot.good{background:#4FD6A6;box-shadow:0 0 0 3px rgba(79,214,166,.24)}
.lr-val{font-size:21px;font-weight:700;text-align:right;white-space:nowrap}
.lr-val.bad{color:#F49389}
.lr-val.warn{color:#E3BA72}
.lr-val.good{color:#6FDCB4}
.late-axis{flex:none;position:relative;height:20px;margin:2px 80px 0 138px;font-size:11px;color:#6F8A99}
.late-axis span{position:absolute;top:0;white-space:nowrap}
.late-axis .z1{color:#EDF4F8;font-weight:600}
.late-foot{flex:none;display:grid;grid-template-columns:1fr 1fr 1fr;gap:10px;margin-top:auto;padding-top:12px;border-top:1px solid rgba(126,205,224,.10)}
.lf{display:flex;flex-direction:column;gap:1px;min-width:0}
.lf span{font-size:11.5px;color:#7E9AA8;white-space:nowrap}
.lf b{font-size:25px;font-weight:700;line-height:1.2}
.lf b.bad{color:#F49389}.lf b.good{color:#6FDCB4}.lf b.cy{color:#8FE4EF}
.lf small{font-size:11px;color:#6F8A99}
.late-note{flex:none;margin-top:10px;font-size:13px;line-height:1.5;color:#9DB4C2;text-wrap:balance}
.late-note b{color:#E3F0F6;font-weight:600}

/* 近 8 周跑量 */
.wk-sum{font-size:12.5px;color:#7E9AA8;white-space:nowrap}
.wk-sum b{font-size:17px;color:#8FE4EF;font-weight:700;margin:0 2px}
.wk-chart{position:relative;flex:1;min-height:110px;margin-top:2px}
.wk-bars{position:absolute;inset:0;display:flex;gap:9px}
.wk-col{flex:1;height:100%;display:flex;flex-direction:column;justify-content:flex-end;align-items:center;gap:4px;min-width:0}
.wk-v{font-size:12.5px;font-weight:600;color:#9DB4C2;line-height:1}
.wk-b{width:100%;border-radius:6px 6px 2px 2px;background:linear-gradient(180deg,#2E8496,#17414D)}
.wk-col.hi .wk-b{background:linear-gradient(180deg,#6ADCEA,#2B8FA3)}
.wk-col.hi .wk-v{color:#BFF3F9}
.wk-col.cur .wk-b{background:linear-gradient(180deg,#3FA3B6,#1D5563)}
.wk-x{flex:none;display:flex;gap:9px;margin-top:7px;font-size:10.5px;color:#6F8A99}
.wk-x span{flex:1;text-align:center;white-space:nowrap}

/* 强度分布 */
.iz-body{flex:1;display:flex;flex-direction:column;justify-content:center;min-height:0}
.iz-cols{flex:none;display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px;margin-top:2px}
.iz-c{display:flex;flex-direction:column;gap:1px;min-width:0}
.iz-c span{font-size:12px;color:#7E9AA8}
.iz-c b{font-size:33px;font-weight:700;line-height:1.15;white-space:nowrap}
.iz-c b small{font-size:14px;font-weight:500;opacity:.75;margin-left:1px}
.iz-bar{flex:none;display:flex;height:12px;border-radius:6px;overflow:hidden;margin-top:11px;background:rgba(126,205,224,.08)}
.iz-bar i{display:block;height:100%}
.iz-tip{font-size:12.5px;line-height:1.55;color:#93AEBD;margin-top:11px;text-wrap:balance}
.iz-tip b{color:#DCEAF2;font-weight:600}
.iz-foot{flex:none;margin-top:auto;padding-top:10px;font-size:12px;color:#7E9AA8;white-space:nowrap}
.iz-foot b{color:#C9DCE6;font-weight:600}

/* ---------- growth ---------- */
.growth{flex:none;padding:22px 26px 20px}
.grow-main{display:flex;align-items:center;gap:14px;flex-wrap:nowrap}
.gm-item{display:flex;flex-direction:column;gap:1px;flex:none}
.gm-item span{font-size:11.5px;color:#7E9AA8;letter-spacing:.3px;white-space:nowrap}
.gm-item b{font-size:46px;font-weight:700;line-height:1.05}
.gm-item b.bad{color:#F49389}
.gm-item b.good{color:#6FDCB4}
.gm-arrow{font-size:30px;color:#5E7C8B;margin:14px 2px 0;flex:none}
.gm-sub{margin-left:8px;font-size:14px;line-height:1.65;color:#A9C0CD;white-space:nowrap}
.gm-sub b{color:#E7F2F7;font-weight:600}
.gm-sub b.good{color:#6FDCB4}
.gm-keep{margin-left:auto;text-align:right;font-size:12px;line-height:1.7;color:#6F8A99;white-space:nowrap}
.gchips{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px}
.gchips span{font-size:12.5px;color:#A9D9E2;background:rgba(78,196,214,.08);border:1px solid rgba(78,196,214,.18);border-radius:999px;padding:6px 13px;white-space:nowrap}

/* ---------- footer ---------- */
.ft{flex:none;display:flex;align-items:center;justify-content:space-between;height:24px;font-size:11px;color:#5F7A89;letter-spacing:.2px}
.ft b{color:#8FAEBD;font-weight:600;letter-spacing:1.2px}
"""


if __name__ == "__main__":
    raise SystemExit(main())

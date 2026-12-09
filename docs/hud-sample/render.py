"""用真实活动数据渲染「视频 HUD 叠加」示例帧，交给 Chrome 截图。

两种版式共用一份数据 / 一份 HTML 结构，只换 CSS 变量表：
  portrait  1080x1920   竖屏（抖音/小红书/朋友圈）
  landscape 1920x1080   横屏（B 站/YouTube、运动相机原生）

进度条表达三件事，缺一件就读不懂：
  1. 整场轨迹（暗灰）—— 这次活动跑了哪些路
  2. 本段视频覆盖的区间（粗绿带）—— 这 4 分钟拍的是哪一截
  3. 当前播放头（白点 + 光晕）—— 现在播到哪
只按「视频自身 0→100%」画是错的：用户会以为 47% 是视频进度，
而实际那是整场 45 km 的 47%。
"""
from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
D = json.loads((HERE / "data.json").read_text(encoding="utf-8"))
SEG = D["seg"]

PACE = lambda s: f"{int(s) // 60}'{int(s) % 60:02d}\""


def hm(total: float) -> str:
    t = int(total) % 86400
    return f"{t // 3600:02d}:{t % 3600 // 60:02d}:{t % 60:02d}"


def add_sec(hhmmss: str, sec: int) -> str:
    h, m, ss = (int(x) for x in hhmmss.split(":"))
    return hm(h * 3600 + m * 60 + ss + sec)


def mmss(sec: float) -> str:
    t = int(sec)
    return f"{t // 60}:{t % 60:02d}"


def poly(pts) -> str:
    return " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)


# 一套 CSS，字号/间距全部走变量，两种版式只改这张表
VARS = {
    "portrait": dict(w=1080, h=1920, pad=62, clock=58, sub=25, wx=56, wxsub=24,
                     dist=132, unit=36, kv=54, kk=23, tw=560, th=110, pct=66,
                     km=24, foot=19, bottom=86, cells_mt=30, bar_mt=34),
    "landscape": dict(w=1920, h=1080, pad=72, clock=46, sub=21, wx=44, wxsub=20,
                      dist=104, unit=28, kv=44, kk=19, tw=392, th=96, pct=50,
                      km=21, foot=18, bottom=92, cells_mt=20, bar_mt=0),
}


def css(kind: str) -> str:
    v = VARS[kind]
    root = ";".join(f"--{k}:{n}px" for k, n in v.items() if k not in ("w", "h"))
    return f"""
:root{{{root};--w:{v['w']}px;--h:{v['h']}px}}
*{{margin:0;padding:0;box-sizing:border-box}}
html,body{{background:#05090F;overflow:hidden}}
.frame{{position:relative;width:var(--w);height:var(--h);overflow:hidden;
  font-family:"Microsoft YaHei UI","PingFang SC","Segoe UI",sans-serif;
  color:#F2F6FA;font-variant-numeric:tabular-nums;-webkit-font-smoothing:antialiased}}
.bg{{position:absolute;inset:0;background-size:cover;background-position:center 30%;
  transform:scale(1.02)}}
.veil{{position:absolute;inset:0;background:
  linear-gradient(180deg,rgba(4,10,18,.66) 0%,rgba(4,10,18,.16) 17%,rgba(4,10,18,0) 33%,
    rgba(4,10,18,.16) 55%,rgba(4,10,18,.72) 78%,rgba(4,10,18,.90) 100%)}}
.topshade{{position:absolute;left:0;right:0;top:0;height:300px;background:
  linear-gradient(180deg,rgba(4,10,18,.66) 0%,rgba(4,10,18,.30) 46%,rgba(4,10,18,0) 100%)}}
.vig{{position:absolute;inset:0;
  background:radial-gradient(120% 78% at 50% 42%,rgba(0,0,0,0) 40%,rgba(0,0,0,.44) 100%)}}

.top{{position:absolute;left:var(--pad);right:var(--pad);top:calc(var(--pad) + 22px);
  display:flex;justify-content:space-between;align-items:flex-start}}
.clock{{font-size:var(--clock);font-weight:700;letter-spacing:.5px;line-height:1;
  text-shadow:0 2px 26px rgba(0,0,0,.62)}}
.clsub{{margin-top:11px;font-size:var(--sub);color:#A9B8C8;
  text-shadow:0 2px 16px rgba(0,0,0,.66)}}
.wx{{text-align:right}}
.wxt{{font-size:var(--wx);font-weight:700;line-height:1;
  text-shadow:0 2px 26px rgba(0,0,0,.62)}}
.wxt em{{font-size:calc(var(--wx) * .48);font-style:normal;font-weight:600;
  color:#D6E2EE;margin-left:9px}}
.wxsub{{margin-top:11px;font-size:var(--wxsub);color:#A9B8C8;
  text-shadow:0 2px 16px rgba(0,0,0,.66)}}

.bot{{position:absolute;left:var(--pad);right:var(--pad);bottom:var(--bottom)}}
.o-portrait .bot{{display:block}}
.o-landscape .bot{{display:flex;align-items:flex-end;justify-content:space-between;
  gap:44px}}
.o-landscape .lcol{{flex:1 1 auto;min-width:0}}
.o-landscape .dist s{{display:none}}

.dist{{display:flex;align-items:baseline;gap:11px}}
.dist b{{font-size:var(--dist);font-weight:700;letter-spacing:-3px;line-height:.92;
  text-shadow:0 6px 34px rgba(0,0,0,.56)}}
.dist i{{font-size:var(--unit);font-style:normal;font-weight:600;color:#A9B8C8}}
.dist s{{text-decoration:none;margin-left:auto;font-size:calc(var(--km) + 1px);
  color:#95A5B5;font-weight:500;align-self:flex-end;padding-bottom:10px}}

.cells{{display:flex;margin-top:var(--cells_mt);align-items:flex-end}}
.cell{{flex:1;position:relative;padding-left:26px;max-width:250px}}
.cell:first-child{{padding-left:0}}
.cell:before{{content:"";position:absolute;left:0;top:5px;bottom:4px;width:1px;
  background:rgba(255,255,255,.17)}}
.cell:first-child:before{{display:none}}
.cell .k{{font-size:var(--kk);color:#8E9EAF;letter-spacing:2px;font-weight:500}}
.cell .row{{margin-top:7px;display:flex;align-items:baseline;gap:9px}}
.cell .v{{font-size:var(--kv);font-weight:700;line-height:1;
  text-shadow:0 4px 22px rgba(0,0,0,.5)}}
.cell .u{{font-size:var(--kk);color:#93A1B0;font-weight:500}}

.bar{{margin-top:var(--bar_mt);display:flex;align-items:center;gap:26px;
  background:rgba(8,16,28,.52);border:1px solid rgba(255,255,255,.11);
  border-radius:24px;padding:15px 24px;backdrop-filter:blur(16px);flex:0 0 auto}}
.track{{flex:0 0 auto}}
.track svg{{display:block;line-height:0}}
/* 轨迹说明「覆盖哪条路」，这条尺说明「在整场哪个位置」：
   10 分钟的视频只占 45 km 的 4%，光靠轨迹上看就是一个小点。 */
.ruler{{position:relative;height:6px;border-radius:3px;margin-top:10px;
  background:rgba(255,255,255,.18)}}
.ruler .fill{{position:absolute;top:0;bottom:0;border-radius:3px;background:#34D399;
  box-shadow:0 0 10px rgba(52,211,153,.65)}}
.ruler .head{{position:absolute;top:-3px;width:3px;height:11px;margin-left:-1.5px;
  background:#fff;border-radius:2px;box-shadow:0 0 8px rgba(52,211,153,.9)}}
.right{{margin-left:auto;text-align:right;min-width:190px}}
.pct{{font-size:var(--pct);font-weight:700;color:#34D399;line-height:1;
  letter-spacing:-1px}}
.pct span{{font-size:calc(var(--pct) * .42);font-weight:600;margin-left:3px;
  color:#8EE7C4}}
.km{{margin-top:9px;font-size:var(--km);color:#A5B4C4}}
.km b{{color:#EAF1F8;font-weight:700}}

.foot{{position:absolute;left:var(--pad);right:var(--pad);bottom:calc(var(--bottom) - 44px);
  display:flex;justify-content:space-between;font-size:var(--foot);
  color:#64727F;letter-spacing:.2px}}
.foot b{{color:#94A3B2;font-weight:600}}
"""


def frame(f: dict, kind: str) -> str:
    o = "o-" + kind
    wx = D["weather"]
    total = D["dist_m"]
    seg_a, seg_b = SEG["dist_a"] / 1000, SEG["dist_b"] / 1000
    clock = add_sec(D["start"].split()[1], f["t"])
    pct = round(f["frac"] * 100)
    pace = PACE(f["pace"]) if f["pace"] else "—"
    head = f["path"][-1]
    return f"""
<div class="frame {o}">
  <div class="bg" style="background-image:url('{D['bg']}')"></div>
  <div class="veil"></div><div class="topshade"></div><div class="vig"></div>

  <div class="top">
    <div>
      <div class="clock">{clock}</div>
      <div class="clsub">11月28日 周六 · 西安 蓝田 · 低温长距离</div>
    </div>
    <div class="wx">
      <div class="wxt">{wx['temp']:.0f}℃<em>{'晴' if wx['text'] == 'Clear' else (wx['text'] or '')}</em></div>
      <div class="wxsub">风 {wx['wind']} m/s · 湿度 {wx['hum']}%</div>
    </div>
  </div>

  <div class="bot">
    <div class="lcol">
      <div class="dist">
        <b>{f['dist_m'] / 1000:.2f}</b><i>km</i>
        <s>用时 {hm(f['t'])} · 全程 {hm(D['dur_s'])}</s>
      </div>
      <div class="cells">
        <div class="cell"><div class="k">配速</div>
          <div class="row"><span class="v">{pace}</span><span class="u">/km</span></div></div>
        <div class="cell"><div class="k">心率</div>
          <div class="row"><span class="v" style="color:#FF7A6B">{f['hr'] or '—'}</span><span class="u">bpm</span></div></div>
        <div class="cell"><div class="k">步频</div>
          <div class="row"><span class="v">{f['cad'] or '—'}</span><span class="u">spm</span></div></div>
      </div>
    </div>

    <div class="bar">
      <div class="track" style="width:{VARS[kind]['tw']}px">
        <svg width="{VARS[kind]['tw']}" height="{VARS[kind]['th']}"
             viewBox="0 0 470 104" fill="none" preserveAspectRatio="none">
          <polyline points="{poly(D['full'])}" stroke="rgba(255,255,255,.34)"
                    stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/>
          <polyline points="{poly(SEG['path'])}" stroke="#1E8C63"
                    stroke-width="13" stroke-linecap="round" stroke-linejoin="round"/>
          <polyline points="{poly(f['path'])}" stroke="#34D399" stroke-width="4.4"
                    stroke-linecap="round" stroke-linejoin="round"
                    style="filter:drop-shadow(0 0 8px rgba(52,211,153,.9))"/>
          <circle cx="{SEG['path'][0][0]:.1f}" cy="{SEG['path'][0][1]:.1f}" r="3.6"
                  fill="#0A1424" stroke="rgba(52,211,153,.9)" stroke-width="2.2"/>
          <circle cx="{SEG['path'][-1][0]:.1f}" cy="{SEG['path'][-1][1]:.1f}" r="3.6"
                  fill="#0A1424" stroke="rgba(52,211,153,.9)" stroke-width="2.2"/>
          <circle cx="{head[0]:.1f}" cy="{head[1]:.1f}" r="17"
                  fill="rgba(52,211,153,.24)"/>
          <circle cx="{head[0]:.1f}" cy="{head[1]:.1f}" r="8"
                  fill="#fff" stroke="#34D399" stroke-width="2.4"/>
        </svg>
        <div class="ruler">
          <div class="fill" style="left:{SEG['a'] * 100:.2f}%;width:{(SEG['b'] - SEG['a']) * 100:.2f}%"></div>
          <div class="head" style="left:{f['frac'] * 100:.2f}%"></div>
        </div>
      </div>
      <div class="right">
        <div class="pct">{pct}<span>%</span></div>
        <div class="km"><b>{f['dist_m'] / 1000:.2f}</b> / {total / 1000:.2f} km</div>
      </div>
    </div>
  </div>

  <div class="foot">
    <span>本段视频 <b>{seg_a:.2f}–{seg_b:.2f} km</b> · {mmss(SEG['t_b'] - SEG['t_a'])}（全程 {SEG['a'] * 100:.0f}%–{SEG['b'] * 100:.0f}%）</span>
    <span>地图数据 © 高德地图</span>
  </div>
</div>"""


def single(kind: str, idx: int) -> str:
    v = VARS[kind]
    return (f'<!doctype html><meta charset="utf-8"><style>{css(kind)}\n'
            f'body{{width:{v["w"]}px;height:{v["h"]}px}}</style>'
            f'{frame(D["frames"][idx], kind)}</html>')


def triple() -> str:
    """竖屏三帧：绿带位置不动、只有播放头在走 —— 视频只是整场的一段。"""
    cells = []
    for f in D["frames"]:
        cells.append(
            f'<div class="cw"><div class="sc">{frame(f, "portrait")}</div>'
            f'<div class="cap">整场 {round(f["frac"] * 100)}% · '
            f'{f["dist_m"] / 1000:.2f} km · 本段第 {round(f["frac_seg"] * 100)}%</div></div>')
    seg_txt = mmss(SEG["t_b"] - SEG["t_a"])
    return f"""<!doctype html><meta charset="utf-8"><style>{css("portrait")}
body{{width:1756px;height:1216px;background:
  radial-gradient(100% 60% at 50% 0%,#111A26 0%,#070B12 60%,#05080D 100%);padding:34px 40px}}
.hd{{color:#E8EFF7;font-size:29px;font-weight:700;letter-spacing:.5px}}
.hd small{{display:block;margin-top:8px;font-size:19px;font-weight:400;color:#7C8C9D}}
.row{{display:flex;gap:28px;margin-top:24px}}
.cw{{width:540px}}
.sc{{width:540px;height:960px;overflow:hidden;border-radius:18px;
  border:1px solid rgba(255,255,255,.12);position:relative}}
.sc>div{{transform:scale(.5);transform-origin:top left}}
.cap{{margin-top:15px;font-size:20px;color:#9FB0C2}}
</style>
<div class="hd">视频只是整场活动的一小段 —— 绿带不动，播放头在走
  <small>示例：2026-11-28 西安蓝田 45.58 km / 5:48:36 · 这段视频覆盖 {SEG['dist_a'] / 1000:.2f}–{SEG['dist_b'] / 1000:.2f} km（全程 {SEG['a'] * 100:.0f}%–{SEG['b'] * 100:.0f}%）· 时长 {seg_txt}</small>
</div>
<div class="row">{''.join(cells)}</div>
</html>"""


if __name__ == "__main__":
    (HERE / "single.html").write_text(single("portrait", 1), encoding="utf-8")
    (HERE / "land.html").write_text(single("landscape", 1), encoding="utf-8")
    (HERE / "triple.html").write_text(triple(), encoding="utf-8")
    print("ok")

"""用真实活动数据渲染「视频 HUD 叠加」示例帧（1080x1920），交给 Chrome 截图。

为什么要单独写一遍而不是复用 motion.py 的 canvas：这份是**给人看的示例图**，
排版要精细（字距、阴影、玻璃卡片），canvas 那套是为逐帧 60fps 渲染优化的，
改它会伤到回放页。示例先定版式，落地时再把参数搬进 motion.py。
"""
from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
D = json.loads((HERE / "data.json").read_text(encoding="utf-8"))

PACE = lambda s: f"{int(s) // 60}'{int(s) % 60:02d}\""
CLOCK = lambda s: f"{int(s) // 3600:02d}:{int(s) % 3600 // 60:02d}:{int(s) % 60:02d}"

W, H = D["weather"], None


def hm(total: float) -> str:
    """秒数 → HH:MM:SS。别拿字符串再拼回去，会变成 38603:00:00（踩过）。"""
    t = int(total) % 86400
    return f"{t // 3600:02d}:{t % 3600 // 60:02d}:{t % 60:02d}"


def add_sec(hhmmss: str, sec: int) -> str:
    h, m, ss = (int(x) for x in hhmmss.split(":"))
    return hm(h * 3600 + m * 60 + ss + sec)


def polyline(pts, close=False) -> str:
    return " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)


CSS = """
*{margin:0;padding:0;box-sizing:border-box}
html,body{background:#05090F;overflow:hidden}
.frame{position:relative;width:1080px;height:1920px;overflow:hidden;
  font-family:"Microsoft YaHei UI","PingFang SC","Segoe UI",sans-serif;
  color:#F2F6FA;font-variant-numeric:tabular-nums;
  -webkit-font-smoothing:antialiased}
.bg{position:absolute;inset:0;background-size:cover;background-position:center 26%;
  transform:scale(1.02)}
.veil{position:absolute;inset:0;background:
  linear-gradient(180deg,rgba(4,10,18,.66) 0%,rgba(4,10,18,.18) 18%,rgba(4,10,18,0) 34%,
    rgba(4,10,18,.10) 50%,rgba(4,10,18,.62) 68%,rgba(4,10,18,.86) 84%,rgba(4,10,18,.93) 100%)}
.vig{position:absolute;inset:0;
  background:radial-gradient(120% 78% at 50% 42%,rgba(0,0,0,0) 42%,rgba(0,0,0,.42) 100%)}

/* ---------- 顶部 ---------- */
.top{position:absolute;left:62px;right:62px;top:86px;display:flex;
  justify-content:space-between;align-items:flex-start}
.clock{font-size:58px;font-weight:700;letter-spacing:.5px;line-height:1;
  text-shadow:0 2px 26px rgba(0,0,0,.6)}
.clsub{margin-top:12px;font-size:25px;color:#A9B8C8;font-weight:400;
  text-shadow:0 2px 16px rgba(0,0,0,.65)}
.wx{text-align:right}
.wxt{font-size:56px;font-weight:700;line-height:1;
  text-shadow:0 2px 26px rgba(0,0,0,.6)}
.wxt em{font-size:27px;font-style:normal;font-weight:600;color:#D6E2EE;margin-left:10px}
.wxsub{margin-top:12px;font-size:24px;color:#A9B8C8;
  text-shadow:0 2px 16px rgba(0,0,0,.65)}

/* ---------- 底部 ---------- */
.bot{position:absolute;left:62px;right:62px;bottom:88px}
.dist{display:flex;align-items:baseline;gap:11px}
.dist b{font-size:132px;font-weight:700;letter-spacing:-3px;line-height:.92;
  text-shadow:0 6px 34px rgba(0,0,0,.55)}
.dist i{font-size:36px;font-style:normal;font-weight:600;color:#A9B8C8;
  letter-spacing:.5px}
.dist s{text-decoration:none;margin-left:auto;font-size:26px;color:#8B9AAA;
  font-weight:500;align-self:flex-end;padding-bottom:12px}

.cells{display:flex;margin-top:30px;align-items:flex-end}
.cell{flex:1;position:relative;padding-left:26px}
.cell:first-child{padding-left:0}
.cell:before{content:"";position:absolute;left:0;top:6px;bottom:4px;width:1px;
  background:rgba(255,255,255,.16)}
.cell:first-child:before{display:none}
.cell .k{font-size:23px;color:#8E9EAF;letter-spacing:2px;font-weight:500}
.cell .row{margin-top:8px;display:flex;align-items:baseline;gap:10px}
.cell .v{font-size:54px;font-weight:700;line-height:1;
  text-shadow:0 4px 22px rgba(0,0,0,.5)}
.cell .u{font-size:23px;color:#93A1B0;font-weight:500}

/* ---------- 路线进度条 ---------- */
.bar{margin-top:38px;display:flex;align-items:center;gap:26px;
  background:rgba(8,16,28,.52);border:1px solid rgba(255,255,255,.11);
  border-radius:26px;padding:16px 26px;backdrop-filter:blur(16px)}
.bar .track{flex:0 0 auto;line-height:0}
.bar .right{margin-left:auto;text-align:right;min-width:250px}
.bar .pct{font-size:66px;font-weight:700;color:#34D399;line-height:1;
  letter-spacing:-1px}
.bar .pct span{font-size:28px;font-weight:600;margin-left:4px;color:#8EE7C4}
.bar .km{margin-top:10px;font-size:24px;color:#A5B4C4}
.bar .km b{color:#EAF1F8;font-weight:700}

.foot{margin-top:22px;display:flex;justify-content:space-between;
  font-size:19px;color:#5F6D7C;letter-spacing:.3px}
"""


def frame_html(f: dict, *, total_m: int, start: str, dur: int, bg: str,
               title_sub: str) -> str:
    full = polyline([tuple(p) for p in D["full"]])
    done = polyline([tuple(p) for p in f["path"]])
    cur = f["path"][-1]
    s0 = D["full"][0]
    f0 = D["full"][-1]
    clock = add_sec(start.split()[1], f["t"])
    wx = W
    pct = round(f["frac"] * 100)
    pace = PACE(f["pace"]) if f["pace"] else "—"
    return f"""
<div class="frame">
  <div class="bg" style="background-image:url('{bg}')"></div>
  <div class="veil"></div>
  <div class="vig"></div>

  <div class="top">
    <div>
      <div class="clock">{clock}</div>
      <div class="clsub">11月28日 周六 · 西安 蓝田 · {title_sub}</div>
    </div>
    <div class="wx">
      <div class="wxt">{wx['temp']:.0f}℃<em>{'晴' if wx['text'] == 'Clear' else (wx['text'] or '')}</em></div>
      <div class="wxsub">风 {wx['wind']} m/s · 湿度 {wx['hum']}%</div>
    </div>
  </div>

  <div class="bot">
    <div class="dist">
      <b>{f['dist_m'] / 1000:.2f}</b><i>km</i>
      <s>用时 {hm(f['t'])} · 全程 {hm(dur)}</s>
    </div>

    <div class="cells">
      <div class="cell">
        <div class="k">配速</div>
        <div class="row"><span class="v">{pace}</span><span class="u">/km</span></div>
      </div>
      <div class="cell">
        <div class="k">心率</div>
        <div class="row"><span class="v" style="color:#FF7A6B">{f['hr'] or '—'}</span><span class="u">bpm</span></div>
      </div>
      <div class="cell">
        <div class="k">步频</div>
        <div class="row"><span class="v">{f['cad'] or '—'}</span><span class="u">spm</span></div>
      </div>
    </div>

    <div class="bar">
      <div class="track">
        <svg width="470" height="104" viewBox="0 0 470 104" fill="none">
          <polyline points="{full}" stroke="rgba(255,255,255,.22)" stroke-width="3"
                    stroke-linecap="round" stroke-linejoin="round"/>
          <polyline points="{done}" stroke="#34D399" stroke-width="5.5"
                    stroke-linecap="round" stroke-linejoin="round"
                    style="filter:drop-shadow(0 0 9px rgba(52,211,153,.85))"/>
          <circle cx="{s0[0]:.1f}" cy="{s0[1]:.1f}" r="4.5" fill="#0A1424"
                  stroke="rgba(255,255,255,.85)" stroke-width="2.5"/>
          <circle cx="{f0[0]:.1f}" cy="{f0[1]:.1f}" r="5" fill="#0A1424"
                  stroke="rgba(255,255,255,.62)" stroke-width="2.5"/>
          <circle cx="{cur[0]:.1f}" cy="{cur[1]:.1f}" r="20" fill="rgba(52,211,153,.24)"/>
          <circle cx="{cur[0]:.1f}" cy="{cur[1]:.1f}" r="9" fill="#fff"/>
          <circle cx="{cur[0]:.1f}" cy="{cur[1]:.1f}" r="9" stroke="#34D399"
                  stroke-width="2.5"/>
        </svg>
      </div>
      <div class="right">
        <div class="pct">{pct}<span>%</span></div>
        <div class="km"><b>{f['dist_m'] / 1000:.2f}</b> / {total_m / 1000:.2f} km</div>
      </div>
    </div>

    <div class="foot">
      <span>11-28 周六 07:59 出发 · 西安蓝田</span>
      <span>地图数据 © 高德地图</span>
    </div>
  </div>
</div>"""


def build_single(frac_idx: int) -> str:
    f = D["frames"][frac_idx]
    body = frame_html(f, total_m=D["dist_m"], start=D["start"], dur=D["dur_s"],
                      bg=D["bg"], title_sub="低温长距离")
    return (f'<!doctype html><meta charset="utf-8"><style>{CSS}\n'
            f'body{{width:1080px;height:1920px}}</style>{body}</html>')


def build_triple() -> str:
    cells = []
    for i, f in enumerate(D["frames"]):
        inner = frame_html(f, total_m=D["dist_m"], start=D["start"],
                           dur=D["dur_s"], bg=D["bg"], title_sub="")
        cells.append(
            f'<div class="cellwrap"><div class="scale">{inner}</div>'
            f'<div class="cap">第 {["12","47","86"][i]}% 处 · '
            f'{f["dist_m"] / 1000:.2f} km · {PACE(f["pace"]) if f["pace"] else "—"}'
            f'</div></div>')
    return f"""<!doctype html><meta charset="utf-8"><style>{CSS}
body{{width:1756px;height:1200px;background:
  radial-gradient(100% 60% at 50% 0%,#111A26 0%,#070B12 60%,#05080D 100%);
  padding:34px 40px}}
.hd{{color:#E8EFF7;font-size:30px;font-weight:700;letter-spacing:.5px}}
.hd small{{display:block;margin-top:8px;font-size:19px;font-weight:400;color:#7C8C9D;
  letter-spacing:.3px}}
.row{{display:flex;gap:28px;margin-top:26px}}
.cellwrap{{width:540px}}
.scale{{width:540px;height:960px;overflow:hidden;border-radius:18px;
  border:1px solid rgba(255,255,255,.12);position:relative}}
.scale>div{{transform:scale(.5);transform-origin:top left}}
.cap{{margin-top:16px;font-size:21px;color:#9FB0C2;letter-spacing:.3px}}
</style>
<div class="hd">同一段视频的三个时刻 —— 面板跟着画面走
  <small>示例数据：2026-11-28 西安蓝田 45.58 km / 5:48:36 · -1℃ 晴 · 平均心率 142 · 平均步频 191</small>
</div>
<div class="row">{''.join(cells)}</div>
</html>"""


if __name__ == "__main__":
    (HERE / "single.html").write_text(build_single(1), encoding="utf-8")
    (HERE / "triple.html").write_text(build_triple(), encoding="utf-8")
    print("ok", (HERE / "single.html").stat().st_size // 1024, "KB")

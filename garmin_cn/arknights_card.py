# -*- coding: utf-8 -*-
"""活动一图流：**直接**用 v4 设计稿的模板接数据。

以前这里另写了一套 CSS 去"模仿"设计稿，字号、间距、顺序总差一点，每次看都
像"和设计稿不一样"。现在改成：模板本体就是生成样稿的那份（`preview/arknights/
share-activity-v4` 的源头），只把数据来源换成 row/detail。

版式（自上而下）：
  标题 + 一行小字 + 右上徽章
  五格：距离 / 配速 + 右侧 3×2 小指标
  [轨迹 | 心率分区] 两列
  配速与心率：三条线 + 面积 + 左 y 标签 + 底 x 轴
  [跑步技术 | 负荷] 两列
  后半程：扁柱
  分圈：逐圈一行
  TACTICAL LOG 页脚
"""
from __future__ import annotations

import math

from . import runnersig as _RSIG

TRK_W, TRK_H = 478, 330


def can_handle(row) -> bool:
    """只有跑步走这份模板；骑行/游泳/力量保留旧模板的专属区块。"""
    from .sports import family
    return family(str((row or {}).get("type") or "")) == "run"


def _mmss(sec) -> str:
    sec = int(round(float(sec or 0)))
    return f"{sec // 60}'{sec % 60:02d}\""


def _hms(sec) -> str:
    sec = int(round(float(sec or 0)))
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def _smooth(seq, win=7):
    out, n = [], len(seq)
    for i in range(n):
        lo, hi = max(0, i - win // 2), min(n, i + win // 2 + 1)
        w = [x for x in seq[lo:hi] if x is not None]
        out.append(sum(w) / len(w) if w else None)
    return out


def _dist_pace(pts, win: int = 8):
    """按**距离窗口**算配速（秒/公里）：窗口内的耗时 ÷ 窗口内的位移。

    和旧模板同一个口径。不能用瞬时速度 1000/spd：GPS 每秒里程有 ±3 m 抖动，
    单点速度直接除会把抖动放大成 ±25 秒/公里的假尖峰；摊到 240 m 上才稳。
    """
    out = []
    if not pts:
        return out
    meters = float(win) * 30.0
    k = 0
    for i, p in enumerate(pts):
        d_i = p.get("dist") or 0.0
        while k < i and (d_i - (pts[k].get("dist") or 0.0)) > meters:
            k += 1
        dd = d_i - (pts[k].get("dist") or 0.0)
        dt = (p.get("t") or 0) - (pts[k].get("t") or 0)
        # 位移太小（原地待着、起跑头几十米）不给值：宁可断线也不画假数
        out.append(dt / (dd / 1000.0) if dt >= 10 and dd >= 40 else None)
    return out


def _median_filter(vals, window: int = 3):
    """中值滤波：干掉单点跳变，保留真实起伏。None 保持为 None。"""
    if window <= 1 or len(vals) < window:
        return vals
    half = window // 2
    out = []
    for i in range(len(vals)):
        if vals[i] is None:
            out.append(None)
            continue
        seg = [v for v in vals[max(0, i - half): i + half + 1] if v is not None]
        out.append(sorted(seg)[len(seg) // 2] if seg else None)
    return out


def _segs(seq, lo, hi, y0, y1, x0=44, x1=1000, flip: bool = False):
    """把数值序列映射成折线段。`flip=True` 时 lo 落在顶部（配速用：小=快=高）。"""
    out, cur = [], []
    n = max(1, len(seq) - 1)
    for i, v in enumerate(seq):
        if v is None:
            if len(cur) > 1:
                out.append(cur)
            cur = []
            continue
        x = x0 + i / n * (x1 - x0)
        t = (min(max(v, lo), hi) - lo) / max(1e-6, hi - lo)
        y = y0 + t * (y1 - y0) if flip else y1 - t * (y1 - y0)
        cur.append((x, y))
    if len(cur) > 1:
        out.append(cur)
    return out


def _line(segs) -> str:
    return " ".join("M " + " L ".join(f"{x:.1f},{y:.1f}" for x, y in g) for g in segs)


def _area(segs, bottom) -> str:
    return " ".join(
        "M " + " L ".join(f"{x:.1f},{y:.1f}" for x, y in g)
        + f" L {g[-1][0]:.1f},{bottom} L {g[0][0]:.1f},{bottom} Z" for g in segs)


def _spark(vals, w=430, h=42) -> str:
    s = [v for v in vals if v]
    if len(s) < 2:
        return ''
    lo, hi = min(s), max(s)
    rng = max(1e-6, hi - lo)
    xy = [(i / (len(s) - 1) * w, h - (v - lo) / rng * (h - 8) - 4)
          for i, v in enumerate(s)]
    d = "M " + " L ".join(f"{x:.1f},{y:.1f}" for x, y in xy)
    return (f'<svg viewBox="0 0 {w} {h}" preserveAspectRatio="none" '
            f'xmlns="http://www.w3.org/2000/svg"><path d="{d}" fill="none" '
            f'stroke="#6FE0EF" stroke-width="1.8" stroke-linejoin="round" '
            f'filter="url(#g2)"/></svg>')



def _hidden_track(info) -> str:
    """隐私档位为 hide（或裁剪后点太少）时的占位：说明为什么没有轨迹。"""
    why = (info or {}).get("reason") or ""
    # hide 档的 reason 本身就是「轨迹已隐藏」，直接当副标题会和标题重复一行。
    if (info or {}).get("mode") == "hide" or why == "轨迹已隐藏":
        why = "出发时间与起终点一并隐藏"
    why = why or "保护常跑路线与起终点"
    return (
        '<div style="position:absolute;inset:0;display:flex;flex-direction:column;'
        'align-items:center;justify-content:center;gap:9px;text-align:center;padding:0 26px">'
        '<b style="font-size:17px;letter-spacing:3px;color:#DCE8ED">轨迹已隐藏</b>'
        f'<span style="font-size:13px;color:#8FA9B6">{why}</span>'
        '<small style="font-size:12px;color:#6E8C9A">分享图不含 GPS 路线、底图与起终点标记</small>'
        '</div>')


# 室内（跑步机/力量）没有 GPS：卡片不能整块空白，给一行说明。
_NOTRK = ('<div style="position:absolute;inset:0;display:flex;align-items:center;'
          'justify-content:center;gap:10px;font-size:15px;letter-spacing:2px;'
          'color:#93ADBA"><span style="width:26px;height:1px;background:#1B8399;'
          'display:inline-block"></span>本次无轨迹数据（室内）</div>')


def _latlon(points) -> list[list[float]]:
    """把各种轨迹表示统一成 [[lat, lon], ...]。

    明细里有两套：`detail["track"]` 已是 [[lat, lon], ...]，
    而 `series.points` 是字典（lat/lon/d/t/...）。底图取景 `B.frame` 只认
    下标 0/1，直接塞字典会 KeyError: 0（真机上出的就是这个错）。
    """
    out: list[list[float]] = []
    for p in points or []:
        if isinstance(p, dict):
            lat, lon = p.get("lat"), p.get("lon")
            if lat is None or lon is None:
                continue
            out.append([float(lat), float(lon)])
        elif isinstance(p, (list, tuple)) and len(p) >= 2:
            out.append([float(p[0]), float(p[1])])
    return out


def _path_from_ll(ll, W: int = TRK_W, H: int = TRK_H):
    """按 [lat, lon] 点集画折线（等距圆柱投影 + 画幅内居中）。"""
    if not ll or len(ll) < 2:
        return ''
    la0, lo0 = ll[0][0], ll[0][1]
    ys = [(p[0] - la0) * 111320 for p in ll]
    xs = [(p[1] - lo0) * 111320 * math.cos(math.radians(la0)) for p in ll]
    w, h = max(xs) - min(xs), max(ys) - min(ys)
    if w <= 0 and h <= 0:
        return ''
    pad_x, pad_y = W * 0.062, H * 0.085
    aw, ah = W - pad_x * 2, H - pad_y * 2
    sc = min(aw / max(w, 1e-6), ah / max(h, 1e-6))
    # 投影后在画幅内居中，短轨迹也不会挤在左上角
    ox = pad_x + (aw - w * sc) / 2
    oy = pad_y + (ah - h * sc) / 2
    return 'M ' + ' L '.join(
        f'{ox + (x - min(xs)) * sc:.1f},{oy + (max(ys) - y) * sc:.1f}' for x, y in zip(xs, ys))


def _track_path(detail, W: int = TRK_W, H: int = TRK_H, pts=None):
    if pts is None:
        r = detail.get('route') or {}
        lats, lons = r.get('lat') or [], r.get('lon') or []
        if len(lats) >= 2:
            pts = [[la, lo] for la, lo in zip(lats, lons)]
        else:
            pts = detail.get('track') or []
    return _path_from_ll(pts, W, H)
    la0, lo0 = lats[0], lons[0]
    ys = [(la - la0) * 111320 for la in lats]
    xs = [(lo - lo0) * 111320 * math.cos(math.radians(la0)) for lo in lons]
    w, h = max(xs) - min(xs), max(ys) - min(ys)
    if w <= 0 and h <= 0:
        return ''
    pad_x, pad_y = W * 0.062, H * 0.085
    aw, ah = W - pad_x * 2, H - pad_y * 2
    s = min(aw / max(w, 1e-6), ah / max(h, 1e-6))
    # 投影后在画幅内居中，短轨迹也不会挤在左上角
    ox = pad_x + (aw - w * s) / 2
    oy = pad_y + (ah - h * s) / 2
    return 'M ' + ' L '.join(
        f'{ox + (x - min(xs)) * s:.1f},{oy + (max(ys) - y) * s:.1f}' for x, y in zip(xs, ys))


_CSS = """
* { margin:0; padding:0; box-sizing:border-box; }
html, body { width:1080px; height:auto; overflow:visible; }
/* body 必须**透明**：出图时 WebView 底色就是 export_bg，内容区之外一律是它，
   截图裁边（contentBounds）才能把「页脚下面的空白」认成背景裁掉。
   以前这里画渐变 + 固定定位的扫描线（position:fixed 铺满整个视口），
   下面就会留一大块带纹理的空白，怎么裁都裁不掉（用户报「底部一大片空的」）。 */
/* 底色必须**等于导出底色**（exporttheme 里 arknights 的 bg_act=#0C1115）：
   截图裁边是拿「和底色不同」找内容边界的，body 透明的话画布大部分是 alpha=0，
   裁边识别不到背景，页脚下面那一大片就永远裁不掉（用户报「底部一大片空的」）。
   注意：改了 bg_act 这里也要跟着改。 */
body { color:#DCE8EE; position:relative; background:#0C1115;
  font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;
  font-variant-numeric:tabular-nums; -webkit-font-smoothing:antialiased; }
.pg { position:relative; z-index:1; padding:24px 26px 0; counter-reset:sec;
  background:
    radial-gradient(140% 46% at 50% 0%, rgba(40,74,88,.5), rgba(9,14,18,0) 60%),
    #0A1015; }
/* 扫描线跟着内容走（absolute 而非 fixed）：fixed 会铺满视口，超出内容的部分
   在截图里是「有纹理的空白」。 */
.pg::before { content:""; position:absolute; inset:0; pointer-events:none; z-index:0;
  background:repeating-linear-gradient(0deg, rgba(126,205,224,.04) 0 1px, transparent 1px 3px); }

/* ---------- 方舟卡片：双层切角 + 分级投影 + 编号 ----------
   单层 clip-path 会裁掉 border，外层填边框色、内层 inset 1px 填卡面。
   clip-path 也裁掉 box-shadow，投影只能用串联 drop-shadow。 */
.card { position:relative; counter-increment:sec;
  background:rgba(126,205,224,.30);
  clip-path:polygon(0 0,100% 0,100% calc(100% - 18px),calc(100% - 18px) 100%,0 100%);
  filter:drop-shadow(0 1px 2px rgba(6,20,28,.55)) drop-shadow(0 8px 18px rgba(6,20,28,.38));
  padding:14px 16px 16px; display:flex; flex-direction:column; }
.card::before { content:""; position:absolute; inset:1px; z-index:0; pointer-events:none;
  background:linear-gradient(180deg, rgba(19,31,39,.97), rgba(11,18,23,.98));
  box-shadow:inset 0 1px 0 rgba(126,205,224,.24), inset 0 -1px 0 rgba(0,0,0,.6),
             inset 0 0 64px rgba(27,131,153,.08);
  clip-path:polygon(0 0,100% 0,100% calc(100% - 17px),calc(100% - 17px) 100%,0 100%); }
.card::after { content:""; position:absolute; right:0; top:0; z-index:3;
  width:22px; height:22px; pointer-events:none;
  border-top:1px solid rgba(126,205,224,.42); border-right:1px solid rgba(126,205,224,.42); }
.card > * { position:relative; z-index:1; }
.card.five { filter:drop-shadow(0 2px 5px rgba(6,20,28,.5))
                   drop-shadow(0 14px 28px rgba(6,20,28,.4))
                   drop-shadow(0 30px 54px rgba(6,20,28,.3)); }
.card.five::before { box-shadow:inset 0 2px 0 #1B8399, inset 0 1px 0 rgba(126,205,224,.24),
                                inset 0 -1px 0 rgba(0,0,0,.6); }

/* ---------- 统一统计图底板：辉光毛玻璃数位板 ----------
   所有统计图共用这一块玻璃（径向渐变 + 三层 inset + 网格 + 扫描线 + 四角括号），
   只有配色不同。网格/扫描线盖在图上，透明度极低，不压辉光。 */
.plate { position:relative; overflow:hidden;
  background:radial-gradient(120% 130% at 50% -20%, rgba(43,78,92,.55), rgba(10,16,21,.95) 70%), #0B1217;
  box-shadow:inset 0 1px 0 rgba(126,205,224,.22), inset 0 0 72px rgba(27,131,153,.15),
             inset 0 -1px 0 rgba(0,0,0,.6), inset 0 0 0 1px rgba(126,205,224,.11);
  clip-path:polygon(0 0,100% 0,100% calc(100% - 10px),calc(100% - 10px) 100%,0 100%); }
.plate::before { content:""; position:absolute; inset:0; z-index:2; pointer-events:none;
  background-image:
    linear-gradient(to right, rgba(126,205,224,.032) 1px, transparent 1px),
    linear-gradient(to bottom, rgba(126,205,224,.032) 1px, transparent 1px),
    repeating-linear-gradient(0deg, rgba(126,205,224,.045) 0 1px, transparent 1px 3px);
  background-size:46px 46px, 46px 46px, auto; }
.plate::after { content:""; position:absolute; inset:3px; z-index:3; pointer-events:none; opacity:.42;
  background:
    linear-gradient(#6FE0EF,#6FE0EF) left top/9px 1px no-repeat,
    linear-gradient(#6FE0EF,#6FE0EF) left top/1px 9px no-repeat,
    linear-gradient(#6FE0EF,#6FE0EF) right top/9px 1px no-repeat,
    linear-gradient(#6FE0EF,#6FE0EF) right top/1px 9px no-repeat,
    linear-gradient(#6FE0EF,#6FE0EF) left bottom/9px 1px no-repeat,
    linear-gradient(#6FE0EF,#6FE0EF) left bottom/1px 9px no-repeat,
    linear-gradient(#6FE0EF,#6FE0EF) right 8px bottom 8px/9px 1px no-repeat,
    linear-gradient(#6FE0EF,#6FE0EF) right 8px bottom 8px/1px 9px no-repeat; }

.head { position:relative; display:flex; align-items:flex-start; gap:16px;
  margin-bottom:16px; padding-bottom:12px;
  border-bottom:1px solid rgba(126,205,224,.20); }
.head::after { content:""; position:absolute; right:0; bottom:-1px;
  width:84px; height:3px; background:#4EC4D6; }
.head .nm { flex:1; font-size:38px; font-weight:600; letter-spacing:1px; color:#F2F8FB; }
.head .hr { display:flex; align-items:center; gap:12px; flex:none; margin:-8px 0; }
.head .badge { flex:none; font-size:15px; letter-spacing:3px; color:#EAF6F8;
  background:#1B8399; padding:6px 14px 8px;
  clip-path:polygon(0 0,100% 0,100% 100%,8px 100%,0 calc(100% - 8px)); }
.sub { margin-top:10px; font-size:14px; letter-spacing:1.5px; color:#6E8C9A; }

.row { display:grid; gap:12px; margin-bottom:12px; }
.r2 { grid-template-columns:1fr 1fr; }
.card > .hd2 { display:flex; justify-content:space-between; align-items:baseline;
  margin-bottom:9px; padding-bottom:8px;
  border-bottom:1px solid rgba(126,205,224,.12); }
.hd2 .t { font-size:17px; letter-spacing:3px; color:#C9DFE7; }
.hd2 .t::before { content:counter(sec, decimal-leading-zero); display:inline-block;
  vertical-align:2px; margin-right:10px; padding:2px 6px 3px;
  font-size:11px; letter-spacing:1px; color:#08151B; background:#4EC4D6;
  clip-path:polygon(0 0,100% 0,100% 100%,6px 100%,0 calc(100% - 6px)); }
.hd2 .n { font-size:11px; letter-spacing:2px; color:#6E8C9A; }

/* 五格 */
.five { display:flex; flex-direction:row; align-items:flex-start; gap:20px; }
.five .lft { display:flex; gap:34px; }
.five .k { font-size:12px; letter-spacing:2px; color:#5E7A88; }
.five .big { font-size:66px; font-weight:600; line-height:.94; color:#F4FAFD; letter-spacing:-3px; margin-top:6px; }
.five .big2 { font-size:58px; font-weight:600; line-height:.94; color:#F4FAFD; letter-spacing:-2px; margin-top:6px; }
.five .u { font-size:13px; letter-spacing:2px; color:#6E8C9A; margin-top:8px; }
.five .rgt { margin-left:auto; display:grid; grid-template-columns:repeat(3,auto); gap:14px 30px; }
.five .x { text-align:right; }
.five .x b { display:block; font-size:26px; font-weight:600; color:#EAF4F8; letter-spacing:-.5px; }
.five .x s { display:block; text-decoration:none; font-size:12px; color:#5E7A88; margin-top:4px; letter-spacing:1px; }

/* 心率分区 */
.stack { display:flex; height:10px; margin-bottom:14px; }
.stack i { display:block; height:100%; }
.stack .s1 { background:#5C90C4; } .stack .s2 { background:#2F9E8E; }
.stack .s3 { background:#8E8A3E; } .stack .s4 { background:#C98A2E; }
.stack .s5 { background:#C0503A; }
.zsum { display:flex; justify-content:space-between; font-size:12px; letter-spacing:2px; color:#7E9AA8; margin-bottom:4px; }
.zsum b { color:#9EE7F2; }
.zline { font-size:12px; letter-spacing:1.5px; color:#5E7A88; margin-bottom:12px; }

.zr { display:flex; align-items:center; gap:9px; height:30px; }
.zr i.c { width:9px; height:9px; display:block; flex:none; }
.zr .n { width:26px; font-size:13px; font-weight:600; color:#CFE0E8; }
.zr .nm2 { width:34px; font-size:12px; color:#7E9AA8; }
.zr .b { width:118px; height:5px; background:rgba(126,205,224,.10); flex:none; }
.zr .b i { display:block; height:100%; }
.zr .t { width:78px; text-align:right; font-size:13px; color:#C6D6DE; }
.zr .p { width:44px; text-align:right; font-size:14px; font-weight:600; }
.c1 { background:#5C90C4; } .c2 { background:#2F9E8E; } .c3 { background:#8E8A3E; }
.c4 { background:#C98A2E; } .c5 { background:#C0503A; }
.b1 { background:#5C90C4; } .b2 { background:#2F9E8E; } .b3 { background:#8E8A3E; }
.b4 { background:#C98A2E; } .b5 { background:#C0503A; }

/* 轨迹（玻璃板 + 地图底图 + 辉光轨迹） */
.track { position:relative; flex:1 1 auto; height:0; margin:-2px -4px -8px; }
.track .bm { position:absolute; inset:0; opacity:.78; background:url(act-base.webp) center/100% 100% no-repeat; }
.track svg { position:absolute; inset:0; width:100%; height:100%; }
.hrz { padding:12px 16px 10px; }

/* 曲线 */
.chart { position:relative; padding:12px 12px 8px 70px; }
.yl { position:absolute; left:16px; font-size:11px; letter-spacing:1px; color:#5E7A88; }
.yx { position:absolute; font-size:11px; letter-spacing:1px; color:#5E7A88; }
.axis { position:relative; height:18px; margin-top:4px; }
.axis span { position:absolute; top:0; font-size:11px; letter-spacing:1px; color:#5E7A88; transform:translateX(-50%); }
.leg { display:flex; gap:18px; justify-content:flex-end; margin-bottom:6px; }
.leg span { font-size:12px; letter-spacing:2px; color:#7E9AA8; display:flex; align-items:center; gap:6px; }
.leg i { width:14px; height:2px; display:block; }

/* 技术 / 负荷 */
.kv4 { display:grid; grid-template-columns:repeat(4,1fr); gap:12px 10px; }
.kv4.two { grid-template-columns:repeat(2,1fr); gap:12px 16px; }
.kv4 .x b { display:block; font-size:24px; font-weight:600; color:#F2F8FB; }
.kv4 .x b s { text-decoration:none; font-size:12px; color:#6E8C9A; margin-left:3px; }
.kv4 .x s { display:block; text-decoration:none; font-size:11px; color:#5E7A88; margin-top:4px; letter-spacing:1px; }
.sp { margin-top:8px; padding:6px 16px 7px; }
.sp .l { display:flex; justify-content:space-between; font-size:11px; letter-spacing:1px; color:#5E7A88; margin-bottom:3px; }
.sp svg { width:100%; height:38px; display:block; }
.mixwrap { margin-top:12px; padding:10px 16px 12px; }
.mixb { margin-top:10px; }
.mixb:first-child { margin-top:0; }
.mixb .lb { display:flex; justify-content:space-between; font-size:11px; color:#5E7A88; letter-spacing:1px; margin-bottom:5px; }
.mixb .bb { display:flex; height:7px; }
.mixb .bb i { display:block; height:100%; }
.mixb .bb i:first-child { border-right:2px solid #DCE8EE; }
.note2 { margin-top:auto; padding-top:10px; font-size:11px; line-height:1.8; letter-spacing:1px; color:#5E7A88; }

/* 后半程：与原版一图流一致的扁柱卡 */
.bars { display:flex; align-items:flex-end; gap:6px; height:66px; padding:4px 20px 6px; }
.bars i { display:block; background:#2E97AB; border-top:2px solid #6FE0EF;
  box-shadow:0 0 14px rgba(78,196,214,.30); }
.btxt { margin-top:8px; font-size:12px; letter-spacing:1.5px; color:#7E9AA8; }

/* 分圈：同一块玻璃数位板 */
.lapwrap { padding:10px 16px 8px; }
.lh { display:flex; gap:10px; padding:0 0 8px; border-bottom:1px solid rgba(126,205,224,.14); }
.lh span { font-size:11px; letter-spacing:2px; color:#5E7A88; }
.lh .i { width:34px; } .lh .d { width:88px; } .lh .b { flex:1; }
.lh .p { width:76px; text-align:right; } .lh .h { width:50px; text-align:right; }
.lh .c { width:50px; text-align:right; }
.lap { display:flex; align-items:center; gap:10px; height:37px;
  border-bottom:1px solid rgba(126,205,224,.06); padding:0 4px; }
.lap .i { width:34px; font-size:13px; color:#5E7A88; }
.lap .d { width:88px; font-size:13px; color:#7E9AA8; }
.lap .b { flex:1; height:8px; background:rgba(126,205,224,.08); }
.lap .b i { display:block; height:100%; background:#3FB2C6; border-right:2px solid #DCE8EE; }
.lap .p { width:76px; text-align:right; font-size:15px; font-weight:600; color:#E4EEF4; }
.lap .h { width:50px; text-align:right; font-size:13px; color:#C98A2E; }
.lap .c { width:50px; text-align:right; font-size:13px; color:#7E9AA8; }
.lap.fastest { background:rgba(78,196,214,.10); box-shadow:inset 2px 0 0 #4EC4D6; }
.lap.fastest .p { color:#9EE7F2; }

.foot { display:flex; justify-content:space-between; align-items:center;
  padding:16px 2px 22px; }
.foot .a { font-size:13px; letter-spacing:4px; color:#8FB4C2; }
.foot .a::before { content:""; display:inline-block; width:9px; height:9px;
  background:#1B8399; margin-right:12px; }
.foot .b { font-size:11px; letter-spacing:2px; color:#5E7A88; }
"""



def build(row: dict, detail: dict | None, photo=None, basemap=None,
          privacy: str = "none", lap_km: float = 0.0) -> str:
    """按 v4 设计稿的版式生成整页 HTML。"""
    row = row or {}
    d = detail or {}
    laps = [l for l in (d.get("laps") or [])]
    # 分享弹窗选的「每 N km 分圈」：只重画分圈表。后面的「后半程每 5 km 一块」
    # 与步频/步幅曲线仍用手表原始圈（它们的口径本来就是 1 km 圈 / 5 km 块）。
    _lap_custom = 0.0
    _dlaps = laps
    try:
        from .actcard import _norm_lap_km, custom_laps

        _lk_in = _norm_lap_km(lap_km)
        if _lk_in:
            _cl, _ck = custom_laps(laps, _lk_in,
                                   (d.get("series") or {}).get("points") or [])
            if _cl:
                _dlaps, _lap_custom = _cl, _ck
    except Exception:      # noqa: BLE001 - 切不出来就保持原始圈，不挡出图
        _lap_custom, _dlaps = 0.0, laps
    # 合并过课表步骤的圈：一行 = 一个训练步骤（热身/工作/恢复/缓和），
    # 说「圈」会和佳明的「每公里」对不上，改用「段」
    try:
        from kernel import interval as _IV

        _lap_unit = "段" if (_IV.step_laps(laps) or _lap_custom) else "圈"
    except Exception:      # noqa: BLE001 - 内核缺失时退回「圈」，不影响出图
        _lap_unit = "段" if _lap_custom else "圈"
    # 间歇课却只拿到整公里的圈：说明这份分圈是「按 1 km 切的」或设备没下发，
    # 标题上直说，别让用户对着 23 个「1.00 km」以为分组丢了。
    _lap_note = ""
    if _lap_unit == "圈" and len(laps) >= 3 and not any(l.get("intensity") for l in laps):
        if all(abs((l.get("dist_m") or 0) - 1000) <= 60 for l in laps[:-1]):
            import re as _re

            if _re.search(r"间歇|组|层[x×*]|楼梯|爬楼|\d+\s*[x×]\s*\d+",
                          str(row.get("name") or "")):
                _lap_note = " · 佳明未下发分圈"
    ser = d.get("series") or {}
    pts = ser.get("points") or []
    summ = d.get("summary") or {}
    wx = d.get("weather") or {}

    dist_km = float(row.get("distance_m") or 0) / 1000.0
    dur = float(row.get("duration_s") or 0)
    pace = (dur / dist_km) if dist_km else 0
    ascent = float(row.get("ascent") or 0)
    load = float(row.get("load") or 0)
    kcal = float(row.get("calories") or 0)
    hr_avg = float(summ.get("hr_run_avg") or row.get("avg_hr") or 0)
    cad = float(summ.get("cad_avg") or 0)
    stride = float(summ.get("stride_avg") or 0)
    drift = summ.get("drift") or {}
    day = str(row.get("date") or "")
    year = day[:4] or "2026"

    # ---------- 心率五区（储备心率法） ----------
    HR_MAX = 190
    try:
        from . import sports as _SP
        HR_MAX = int((_SP.profile("run") or {}).get("hr_max") or 190)
    except Exception:                      # noqa: BLE001
        pass
    REST = float(summ.get("resting_hr") or d.get("resting_hr") or 51)

    grid = d.get("hrgrid") or {}
    gvals = [v for v in (grid.get("v") or []) if v]
    gstep = float(grid.get("step") or 1)
    if not gvals:
        gvals = [p.get("hr") for p in pts if isinstance(p, dict) and p.get("hr")]
        gstep = max(1.0, dur / max(1, len(gvals))) if gvals else 1.0
    HRR = max(1.0, HR_MAX - REST)
    edges = [REST + HRR * p for p in (0.50, 0.60, 0.70, 0.80, 0.90)] + [999]
    zones = [0] * 5
    for v in gvals:
        k = 0
        while k < 4 and v >= edges[k + 1]:
            k += 1
        zones[k] += 1
    tot = sum(zones) or 1
    zname = ["热身", "轻松", "有氧", "阈值", "极限"]
    zone_rows = [(i + 1, zname[i], _hms(n * gstep), n / tot * 100)
                 for i, n in enumerate(zones)]
    stack = "".join(
        f'<i class="s{n}" style="width:{p:.2f}%"></i>' for n, _, _, p in zone_rows)
    low3 = sum(z[3] for z in zone_rows[:3])
    zrows = "".join(
        f'<div class="zr"><i class="c c{n}"></i><span class="n">Z{n}</span>'
        f'<span class="nm2">{nm}</span><span class="b"><i class="b{n}" '
        f'style="width:{p:.1f}%"></i></span><span class="t">{t}</span>'
        f'<span class="p">{p:.0f}%</span></div>'
        for n, nm, t, p in zone_rows)

    # ---------- 曲线：配速 / 心率 / 海拔 ----------
    CW, CH = 1016, 300
    Y1, Y2, Y3 = (10, 138), (152, 214), (228, 288)
    has_curve = bool(pts) and isinstance(pts[0], dict)
    paced = hr_s = ele_s = []
    p_lo = p_hi = hr_lo = hr_hi = e_lo = e_hi = 0
    GRID = pace_line = hr_line = ele_line = p_area = h_area = e_area = ""
    axis_html = ""
    if has_curve:
        N = 240
        npts = len(pts)
        idx = [round(i * (npts - 1) / (N - 1)) for i in range(N)] if npts > 1 else [0]
        # 配速 = 距离窗口的「耗时 ÷ 位移」（旧模板同口径）。原来用瞬时速度
        # 1000/spd 再夹在 280~800 s/km：4'40"/km 以内的课（间歇、节奏）全被
        # 压平成 280 的直线，慢段却顶到 800 变成尖峰——图上就是「平底 + 几根
        # 尖刺」，跟实际分段对不上；而且 y 轴把小值画在底部（标签却是上快下慢）。
        # 现在不夹、不反：快在上，超量程（停顿）断开。
        _rawp = [1000.0 / p["spd"] if (p.get("spd") or 0) > 0.5 else None for p in pts]
        _paces = _median_filter(_rawp, 3) if str(pts[0].get("source") or "") == "coros" \
            else _median_filter(_dist_pace(pts, win=8), 3)
        hrs = [pts[i].get("hr") for i in idx]
        eles = [pts[i].get("ele") for i in idx]
        dists = [pts[i].get("dist") for i in idx]
        paced = [_paces[i] for i in idx]
        vp = sorted([p for p in paced if p])
        if vp:
            p_lo = vp[int(len(vp) * 0.02)]
            p_hi = vp[min(len(vp) - 1, int(len(vp) * 0.97))]
            # 量程上限不超过中位数的 2.4 倍：长时间停顿/走路会把轴拉到几十分钟，
            # 正常跑段就被压成一条线（同旧模板的 2.2 倍护栏）。
            _med = vp[len(vp) // 2]
            if _med > 0 and p_hi > _med * 2.4:
                p_hi = _med * 2.4
            if p_hi - p_lo < 20:
                _mid = (p_hi + p_lo) / 2
                p_lo, p_hi = _mid - 10, _mid + 10
            _pad = (p_hi - p_lo) * 0.08
            p_lo, p_hi = max(0.0, p_lo - _pad), p_hi + _pad
        else:
            p_lo, p_hi = 280.0, 600.0
        paced = [p if (p and p_lo <= p <= p_hi) else None for p in paced]
        hr_s = _smooth([h if h else None for h in hrs], 5)
        ele_s = _smooth([e for e in eles], 9)
        vh = [h for h in hrs if h] or [100, 150]
        hr_lo, hr_hi = max(60, min(vh) - 5), min(200, max(vh) + 5)
        ve = [e for e in ele_s if e] or [0, 100]
        e_lo, e_hi = min(ve) - 3, max(ve) + 3
        p_seg = _segs(paced, p_lo, p_hi, *Y1, flip=True)
        h_seg = _segs(hr_s, hr_lo, hr_hi, *Y2)
        e_seg = _segs(ele_s, e_lo, e_hi, *Y3)
        pace_line, hr_line, ele_line = _line(p_seg), _line(h_seg), _line(e_seg)
        p_area, h_area, e_area = _area(p_seg, Y1[1]), _area(h_seg, Y2[1]), _area(e_seg, Y3[1])
        GRID = "".join(
            f'<line x1="44" y1="{y}" x2="1000" y2="{y}" stroke="rgba(126,205,224,.075)"/>'
            for y in (Y1[0], Y1[1], Y2[0], Y2[1], Y3[0], Y3[1]))
        ticks = []
        _step = 1 if dist_km < 4 else (5 if dist_km < 25 else (10 if dist_km < 60 else 20))
        km = 0
        while km <= dist_km:
            i = min(range(N), key=lambda k: abs((dists[k] or 0) - km * 1000))
            ticks.append((44 + i / max(1, N - 1) * 956, km))
            km += _step
        axis_html = "".join(
            f'<span style="left:{x / CW * 100:.1f}%">{km} km</span>' for x, km in ticks)

    # ---------- 轨迹 ----------
    # 隐私档位：模板必须自己裁，否则「隐藏整条轨迹」等于没选（隐私泄露）。
    # 文案统一走 privacy.badge/note，和旧模板、其它皮肤保持同一套措辞。
    from . import privacy as PV
    mode = PV.normalize(privacy)
    # 轨迹点：走 detail_track（route 原始折线按里程预算重抽），老缓存 900 点
    # 上限在超长活动里会把轨迹画糊；route 缺失时它自己退回 d["track"]。
    from .activity import detail_track as _detail_track

    ll_all = _latlon(pts) or _detail_track(d)
    if mode == PV.MODE_NONE:
        mask_ll, p_info = ll_all, {}
    else:
        mask_ll, p_info = PV.mask_track(ll_all, mode)

    trk_html = ""
    if mode == PV.MODE_HIDE or (mode != PV.MODE_NONE and len(mask_ll) < 2):
        trk_html = _hidden_track(p_info)
    elif len(mask_ll) >= 2:
        if basemap:
            from .actcard import _track_on_map, theme_for
            # 底图必须按本模板的 TRK_W×TRK_H 取景（见 actcard.track_box），
            # meta 里的 s 就是为这个画幅算的回缩比例，不能丢：丢了 frame()
            # 会按 min(w/iw, h/ih) 重算，图会被拉宽、底部盖不满。
            trk_html = _track_on_map(mask_ll, TRK_W, TRK_H, basemap,
                                     theme=theme_for(str(row.get("type") or "")))
        else:
            path = _path_from_ll(mask_ll)
            trk_html = (f'<svg viewBox="0 0 {TRK_W} {TRK_H}" preserveAspectRatio="none" '
                        f'xmlns="http://www.w3.org/2000/svg" style="position:absolute;inset:0;'
                        f'width:100%;height:100%"><path d="{path}" fill="none" '
                        f'stroke="#1B8399" stroke-width="18" opacity=".18"/>'
                        f'<path d="{path}" fill="none" stroke="#6FE0EF" stroke-width="4.6" '
                        f'stroke-linejoin="round" filter="url(#g1)"/></svg>')
    # 有底图就别再写「无底图」：这句是旧模板的默认角标，看图的人会以为地图没加载
    trk_note = (PV.badge(mode, p_info)
                or ("高德底图" if basemap else "无底图 · 自 GPS"))

    # ---------- 分圈 ----------
    full = [l for l in _dlaps if (l.get("dist_m") or 0) >= 900 and l.get("pace_s")]
    ps = [l["pace_s"] for l in full] or [l["pace_s"] for l in _dlaps if l.get("pace_s")] or [600]
    pmin, pmax = min(ps), max(ps)
    best = -1
    if _dlaps:
        best = min(range(len(_dlaps)),
                   key=lambda i: (_dlaps[i].get("pace_s") or 9999)
                   if (_dlaps[i].get("dist_m") or 0) >= 900 else 9999)
    lap_rows = []
    for i, l in enumerate(_dlaps):
        p = l.get("pace_s") or 0
        # pmax 只统计 ≥900 m 的整圈，慢的短圈会算出负宽度（截图里就是缺口），钳住
        w = min(100.0, max(8.0, 16 + (pmax - p) / max(1, pmax - pmin) * 84))
        cls = " fastest" if i == best else ""
        lap_rows.append(
            f'<div class="lap{cls}"><span class="i">{l.get("idx") or i + 1}</span>'
            f'<span class="d">{(l.get("dist_m") or 0) / 1000:.2f} km</span>'
            f'<span class="b"><i style="width:{w:.0f}%"></i></span>'
            f'<span class="p">{_mmss(p)}</span>'
            f'<span class="h">{int(l.get("hr_avg") or 0)}</span>'
            f'<span class="c">{int(l.get("cad") or 0)}</span></div>')
    # 分圈表头：自定义按距离分圈时写明段长，列名由「圈」改「段」
    _lap_head = (f"每 {_lap_custom:g} km · {len(_dlaps)} 段" if _lap_custom
                 else f"{len(_dlaps)} {_lap_unit}{_lap_note}")
    _lap_col = "段" if _lap_custom else "圈"

    # ---------- 后半程：每 5 km 一块 ----------
    blocks, cur_d, cur_s = [], 0.0, 0.0
    for l in laps:
        cur_d += l.get("dist_m") or 0
        cur_s += l.get("dur_s") or 0
        if cur_d >= 4900:
            blocks.append((cur_d, cur_s / max(1e-6, cur_d) * 1000))
            cur_d, cur_s = 0.0, 0.0
    if cur_d > 200:
        blocks.append((cur_d, cur_s / max(1e-6, cur_d) * 1000))
    blocks = blocks[:7]
    bars = ""
    block_txt = ""
    bpct = ""
    if blocks:
        bp = [b[1] for b in blocks]
        bmin, bmax = min(bp), max(bp)
        bars = "".join(
            f'<i style="height:{14 + (bmax - p) / max(1, bmax - bmin) * 38:.0f}px;'
            f'width:{100 / len(blocks) - 1.2:.1f}%"></i>' for _, p in blocks)
        block_txt = (f'第 1 块 {_mmss(bp[0])} → 第 {len(blocks)} 块 {_mmss(bp[-1])}')
        bpct = f'{(bp[-1] - bp[0]) / max(1e-6, bp[0]) * 100:+.1f}%'

    cad_sp = _spark([l.get("cad") for l in laps])
    str_sp = _spark([l.get("stride_server") or l.get("stride") for l in laps])
    winddir = str(wx.get("wind_dir") or "")
    wxdir = {"ene": "东北偏东"}.get(winddir.lower(), winddir)
    wxline = ""
    if wx:
        wxline = (f' · {wx.get("temp_c")}°C · 湿度 {wx.get("humidity")}%'
                  f' · {wx.get("text", "")} · {wxdir} {wx.get("wind_speed")} km/h')
    start = str(row.get("start_ts") or "")
    daytxt = f"{day}" + (f" · {start[11:16]} 起跑" if len(start) >= 16 else "")
    benefit = str(summ.get("benefit") or "有氧基础")
    pwr = float(summ.get("pwr_run_avg") or 0)
    hr_drift = int((drift.get("hr_second") or 0) - (drift.get("hr_first") or 0))
    aerobic = zone_rows[0][3] + zone_rows[1][3]
    hrr_pct = (hr_avg - REST) / HRR * 100 if hr_avg else 0

    ytxt_p = f'{_mmss(p_lo)} / {_mmss(p_hi)}' if has_curve else ""
    ytxt_h = f'{hr_hi:.0f} / {hr_lo:.0f}' if has_curve else ""
    ytxt_e = f'{e_hi:.0f}m / {e_lo:.0f}m' if has_curve else ""
    curve_note = (f"整段 · {len(pts)} 采样点抽稀至 240" if has_curve else "整段")

    return (
        '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
        f'<title>{row.get("name") or "活动"}</title>'
        f'<style>{_CSS}</style></head><body><div class="pg">'
        # 文档级辉光：所有统计图共用 g1/g2，避免先出现的图拿不到滤镜
        '<svg width="0" height="0" style="position:absolute" '
        'xmlns="http://www.w3.org/2000/svg"><defs>'
        '<linearGradient id="ga" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0" stop-color="#6FE0EF" stop-opacity=".34"/>'
        '<stop offset="1" stop-color="#6FE0EF" stop-opacity="0"/></linearGradient>'
        '<linearGradient id="gh" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0" stop-color="#C98A2E" stop-opacity=".30"/>'
        '<stop offset="1" stop-color="#C98A2E" stop-opacity="0"/></linearGradient>'
        '<linearGradient id="ge" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0" stop-color="#8FA6B4" stop-opacity=".22"/>'
        '<stop offset="1" stop-color="#8FA6B4" stop-opacity="0"/></linearGradient>'
        '<filter id="g1" x="-15%" y="-30%" width="130%" height="160%">'
        '<feGaussianBlur stdDeviation="4" result="b"/>'
        '<feMerge><feMergeNode in="b"/><feMergeNode in="b"/>'
        '<feMergeNode in="SourceGraphic"/></feMerge></filter>'
        '<filter id="g2" x="-10%" y="-25%" width="120%" height="150%">'
        '<feGaussianBlur stdDeviation="2.2" result="b"/>'
        '<feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge>'
        '</filter></defs></svg>'
        # 头部
        '<div class="head"><div>'
        f'<div class="nm">{row.get("name") or "跑步"}</div>'
        f'<div class="sub">{daytxt}{wxline}</div></div>'
        f'<div class="hr">{_RSIG.html(2, name_color="#EAF6F8", name_size=20, max_name_px=150, gap=10)}'
        '<div class="badge">跑步</div></div></div>'
        # 五格
        '<div class="card five"><div class="lft">'
        f'<div><div class="k">距离</div><div class="big">{dist_km:.2f}</div>'
        '<div class="u">公里</div></div>'
        f'<div><div class="k">平均配速</div><div class="big2">{_mmss(pace)}</div>'
        '<div class="u">每公里</div></div></div>'
        '<div class="rgt">'
        f'<div class="x"><b>{_hms(dur)}</b><s>用时</s></div>'
        f'<div class="x"><b>{hr_avg:.0f}</b><s>平均心率 bpm</s></div>'
        f'<div class="x"><b>{ascent:.0f}</b><s>爬升 m</s></div>'
        f'<div class="x"><b>{cad:.0f}</b><s>步频 spm</s></div>'
        f'<div class="x"><b>{stride / 100:.2f}</b><s>步幅 cm</s></div>'
        f'<div class="x"><b>{benefit}</b><s>主要益处</s></div>'
        '</div></div>'
        # 轨迹 | 心率分区
        '<div class="row r2">'
        '<div class="card"><div class="hd2"><span class="t">轨迹</span>'
        f'<span class="n">{trk_note}</span></div>'
        f'<div class="track plate">{trk_html or _NOTRK}</div></div>'
        '<div class="card"><div class="hd2"><span class="t">心率分区</span>'
        '<span class="n">占比 / 时长</span></div>'
        f'<div class="plate hrz"><div class="stack">{stack}</div>'
        '<div class="zsum"><span>本课重点 · 有氧</span>'
        f'<b>Z1–Z3 · {low3:.0f}%</b></div>'
        f'<div class="zline">集中在 Z3（{zone_rows[2][3]:.0f}%）· 阈值以上 '
        f'{zone_rows[3][3] + zone_rows[4][3]:.0f}%</div>'
        f'{zrows}</div></div></div>'
        # 曲线
        '<div class="card" style="margin-bottom:12px">'
        '<div class="hd2"><span class="t">配速与心率</span>'
        f'<span class="n">{curve_note}</span></div>'
        '<div class="leg"><span><i style="background:#6FE0EF"></i>配速</span>'
        '<span><i style="background:#C98A2E"></i>心率</span>'
        '<span><i style="background:#8FA6B4"></i>海拔</span></div>'
        f'<div class="chart plate"><div class="yl" style="top:6px">{ytxt_p}</div>'
        f'<div class="yl" style="top:152px">{ytxt_h}</div>'
        f'<div class="yl" style="top:226px">{ytxt_e}</div>'
        f'<svg viewBox="0 0 {CW} {CH}" preserveAspectRatio="none" '
        'xmlns="http://www.w3.org/2000/svg" '
        'style="width:100%;height:300px;display:block">'
        f'{GRID}'
        f'<path d="{h_area}" fill="url(#gh)"/>'
        f'<path d="{e_area}" fill="url(#ge)"/>'
        f'<path d="{p_area}" fill="url(#ga)"/>'
        f'<path d="{hr_line}" fill="none" stroke="#C98A2E" stroke-width="2" '
        'stroke-linejoin="round" filter="url(#g2)"/>'
        f'<path d="{ele_line}" fill="none" stroke="#8FA6B4" stroke-width="1.8" '
        'stroke-linejoin="round" filter="url(#g2)"/>'
        f'<path d="{pace_line}" fill="none" stroke="#6FE0EF" stroke-width="2.2" '
        'stroke-linejoin="round" filter="url(#g1)"/></svg>'
        f'<div class="axis">{axis_html}</div></div></div>'
        # 技术 | 负荷
        '<div class="row r2">'
        '<div class="card"><div class="hd2"><span class="t">跑步技术</span>'
        '<span class="n">按圈 · Garmin 口径</span></div>'
        '<div class="kv4">'
        f'<div class="x"><b>{cad:.0f}<s>spm</s></b><s>步频</s></div>'
        f'<div class="x"><b>{stride / 100:.2f}<s>m</s></b><s>步幅</s></div>'
        f'<div class="x"><b>{pwr:.0f}<s>W</s></b><s>平均功率</s></div>'
        f'<div class="x"><b>{hr_drift:+d}<s>bpm</s></b><s>心率漂移</s></div>'
        '</div>'
        f'<div class="sp plate"><div class="l"><span>步频</span>'
        f'<span>按圈</span></div>{cad_sp}</div>'
        f'<div class="sp plate"><div class="l"><span>步幅</span>'
        f'<span>按圈</span></div>{str_sp}</div></div>'
        '<div class="card"><div class="hd2"><span class="t">负荷</span>'
        f'<span class="n">负荷 {load:.0f}</span></div>'
        f'<div class="kv4 two"><div class="x"><b>{load:.0f}</b><s>训练负荷</s></div>'
        f'<div class="x"><b>{kcal:.0f}<s>kcal</s></b><s>卡路里</s></div></div>'
        '<div class="plate mixwrap">'
        '<div class="mixb"><div class="lb"><span>有氧 / 无氧</span>'
        f'<span>{aerobic:.0f}% / {100 - aerobic:.0f}%</span></div>'
        f'<div class="bb"><i style="width:{aerobic:.1f}%;background:#2F9E8E"></i>'
        '<i style="flex:1;background:#C98A2E"></i></div></div>'
        '<div class="mixb"><div class="lb"><span>心率储备</span>'
        f'<span>{hrr_pct:.0f}%</span></div>'
        f'<div class="bb"><i style="width:{hrr_pct:.0f}%;background:#3FB2C6"></i>'
        '<i style="flex:1;background:rgba(126,205,224,.10)"></i></div></div>'
        '<div class="mixb"><div class="lb"><span>前 / 后程配速</span>'
        f'<span>{_mmss(drift.get("pace_first", 0))} → '
        f'{_mmss(drift.get("pace_second", 0))}</span></div>'
        '<div class="lb" style="margin-top:8px"><span>前 / 后程心率</span>'
        f'<span>{drift.get("hr_first", 0)} → {drift.get("hr_second", 0)} bpm</span>'
        '</div></div></div></div></div>'
        # 后半程
        '<div class="card" style="margin-bottom:12px">'
        '<div class="hd2"><span class="t">后半程</span>'
        f'<span class="n">每 5 km {bpct}</span></div>'
        f'<div class="bars plate">{bars}</div>'
        f'<div class="btxt">{block_txt}</div></div>'
        # 分圈：按课表步骤合并过的圈要说「段」，否则用户拿 2.5 km 一行去
        # 对佳明的「每公里」，会以为我们算错了
        '<div class="card" style="margin-bottom:12px">'
        f'<div class="hd2"><span class="t">分圈</span>'
        f'<span class="n">{_lap_head}</span></div>'
        '<div class="plate lapwrap">'
        f'<div class="lh"><span class="i">{_lap_col}</span><span class="d">距离</span>'
        '<span class="b"></span><span class="p">配速</span>'
        '<span class="h">心率</span><span class="c">步频</span></div>'
        f'{"".join(lap_rows)}</div></div>'
        # 页脚
        '<div class="foot">'
        f'<div class="a">TACTICAL LOG · {year}</div>'
        '<div class="b">runnercoach.cn</div></div>'
        '</div>'
        # 导出探针：告诉 App「内容真实高度」，画布按它收紧/延展。
        # 不注入的话 App 只能按初始画幅（2250）截，页脚下面会留一大片空白。
        '<script>(function(){window.__gcExportInfo=function(){'
        'var r=document.body.getBoundingClientRect();'
        'var vv=window.visualViewport;'
        'return [Math.round(r.width),Math.round(r.height),window.innerWidth,'
        'document.documentElement.scrollHeight,'
        'vv?Math.round(vv.width):0,window.devicePixelRatio||1].join("|");};})();</script>'
        '</body></html>'
    )

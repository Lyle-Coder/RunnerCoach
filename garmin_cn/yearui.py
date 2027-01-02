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

from . import artbase as _ARB
from . import yearart, yearreport
from .exportspec import probe as _export_probe

W, H = 360, 640          # 故事屏逻辑尺寸（×3 = 1080×1920）
_EXPORT_PROBE = _export_probe()   # 手机端导出探针（分享卡 HTML 尾部注入）
SW, SH = 360, 450        # 分享卡逻辑尺寸（×3 = 1080×1350）

# 12 屏各自的「章节色」。底色不再是同一条深蓝，每屏有一个主色 + 一个辅色，
# 只染背景光晕和图表，正文仍是 --ink；这是「丰富」和「花」之间的界线。
THEMES = {
    0:  {"acc": "#9CC6FF", "acc2": "#22D3EE", "bg1": "#0B1730", "bg2": "#070B12"},
    1:  {"acc": "#22D3EE", "acc2": "#9CC6FF", "bg1": "#081A23", "bg2": "#070B12"},
    2:  {"acc": "#F5A524", "acc2": "#FF7A59", "bg1": "#1B1206", "bg2": "#0A0805"},
    3:  {"acc": "#3FD39A", "acc2": "#22D3EE", "bg1": "#061812", "bg2": "#070B12"},
    4:  {"acc": "#FF8A5B", "acc2": "#F5A524", "bg1": "#1C0F08", "bg2": "#0A0806"},
    5:  {"acc": "#F2555A", "acc2": "#FF8A5B", "bg1": "#1B0A0E", "bg2": "#0A0709"},
    6:  {"acc": "#3FD39A", "acc2": "#F5A524", "bg1": "#07160F", "bg2": "#070B12"},
    7:  {"acc": "#5EA0FF", "acc2": "#8B7CF6", "bg1": "#0A1124", "bg2": "#070B12"},
    8:  {"acc": "#8B7CF6", "acc2": "#9CC6FF", "bg1": "#100D22", "bg2": "#070B12"},
    9:  {"acc": "#E9C46A", "acc2": "#FF7A59", "bg1": "#1A1408", "bg2": "#0A0805"},
    10: {"acc": "#8B7CF6", "acc2": "#22D3EE", "bg1": "#130F24", "bg2": "#070B12"},
    11: {"acc": "#E9C46A", "acc2": "#9CC6FF", "bg1": "#171307", "bg2": "#070B12"},
}


def _rgba(hex_color: str, a: float) -> str:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"rgba({r},{g},{b},{a})"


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


# 底图 data URI 的进程内缓存：一页要渲染两屏、`?all=1` 还要再截一遍，
# 每次都读 PNG + 缩放 + 编码纯属浪费（一张 768×546 压一次约 120 ms）。
_BM_URI: dict[str, tuple[str, dict]] = {}
_BM_MAX_W = 900          # 分享卡 288 CSS × 3 ≈ 864 物理像素，900 才不糊


def _bm_layer(track, w: int, h: int, ident: str) -> tuple[str, object, float]:
    """一张「地图底图」层 + 经纬度→画幅坐标的映射 + 1 km 折合的像素数。

    返回 `(div 的 HTML, at(lat, lon) 函数, km_px)`；拿不到时返回
    `("", None, 0.0)`，调用方回落到纯矢量画法（没配高德 Key、断网、离线
    装机都会走到这条）。

    为什么用 div 背景而不是 `<image>`：省流代理会掐图片子资源，SVG 里的
    `<image>` 在那种网络下就是一块空白；CSS 背景 + data URI 才稳。几何上
    底图只有一个「缩放 + 平移」，跟 `basemap.frame()` 给的一致，所以 div
    的位置用百分比表达，跟着画面等比缩放，格子/轨迹不会跟路网错开。
    """
    try:
        from . import basemap

        # 6 秒：这是页面渲染路径，底图取不到就回落矢量，不能把整页拖住
        got = basemap.ensure(track, w, h, ident, timeout=6)
        if not got:
            return "", None, 0.0
        png, meta = got["png"], got["meta"]
        at, geom = basemap.frame(track, meta, w, h)
    except Exception:          # noqa: BLE001 - 底图是氛围，失败不影响主图
        return "", None, 0.0

    try:
        st = png.stat()
        ck = f"{png.name}:{int(st.st_mtime)}:{st.st_size}"
    except OSError:
        return "", None, 0.0
    hit = _BM_URI.get(ck)
    if hit:
        uri, g = hit
    else:
        try:
            from PIL import Image
            import base64
            import io

            im = Image.open(png).convert("RGB")
            tw = min(_BM_MAX_W, im.width)
            if tw < im.width:
                im = im.resize((tw, max(1, round(im.height * tw / im.width))),
                               Image.LANCZOS)
            # WebP 优先：同画质比 JPEG 小 40%，两张底图能把整页压在 230 KB；
            # 老浏览器/精简版 PIL 不支持就退 JPEG，最后还能退原始 PNG。
            uri = ""
            for fmt, q in (("WEBP", 80), ("JPEG", 86)):
                try:
                    buf = io.BytesIO()
                    if fmt == "WEBP":
                        im.save(buf, fmt, quality=q, method=6)
                    else:
                        im.save(buf, fmt, quality=q, optimize=True)
                    uri = (f"data:image/{fmt.lower()};base64,"
                           + base64.b64encode(buf.getvalue()).decode("ascii"))
                    break
                except Exception:      # noqa: BLE001 - 换下一种编码
                    continue
            if not uri:
                raise ValueError("no encoder")
        except Exception:      # noqa: BLE001 - App 里可能没有 PIL，原样内联
            try:
                import base64

                uri = ("data:image/png;base64,"
                       + base64.b64encode(png.read_bytes()).decode("ascii"))
            except OSError:
                return "", None, 0.0
        g = {"s": geom["s"], "tx": geom["tx"], "ty": geom["ty"],
             "w": geom["w"], "h": geom["h"]}
        if len(_BM_URI) > 24:
            _BM_URI.clear()
        _BM_URI[ck] = (uri, g)

    s, tx, ty = g["s"], g["tx"], g["ty"]
    iw, ih = g["w"], g["h"]
    # 百分比定位：容器等比缩放时，底图跟前景 SVG 用同一个「缩放 + 平移」
    style = (f"width:{iw * s / w * 100:.2f}%;height:{ih * s / h * 100:.2f}%;"
             f"left:{tx / w * 100:.2f}%;top:{ty / h * 100:.2f}%;"
             f"background-image:url('{uri}')")
    try:
        mid_lat = sum(float(p[0]) for p in track) / len(track)
        km_px = 1000.0 * 2 ** int(meta["zoom"]) * float(meta["s"]) \
            / (156543.03392 * math.cos(math.radians(mid_lat)))
    except Exception:          # noqa: BLE001
        km_px = 0.0
    return f'<div class="bm" style="{style}"></div>', at, km_px


# 年报开放窗口：12/20 开预览，1/1 解锁完整版，次年 1/20 是最后一天，1/21 起收官关闭
YEAR_CLOSE_MD = (1, 21)


def status(year: int, today: dt.date | None = None) -> str:
    """full / preview / locked / closed。

    预览 12/20 起，1/1 解锁完整版，次年 1/20 收官（1/21 起 closed）。
    """
    today = today or dt.date.today()
    if today >= dt.date(year + 1, *YEAR_CLOSE_MD):
        return "closed"
    if today >= dt.date(year + 1, 1, 1):
        return "full"
    if today >= dt.date(year, 12, 20):
        return "preview"
    return "locked"


def open_year(today: dt.date | None = None) -> int:
    """没有显式 ?year 时该打开哪一年的年报。

    跨年那半个月（1/1–1/20）：新一年还是 locked，去年还是 full —— 「我的」页
    的入口卡片已经回落到去年并把年份写成 2026，但 `/year` 路由原来直接取
    ``today().year`` = 2027 → 只显示「年报还没到时间」（2027-01-02 实测，
    用户报「我的 → 年报按钮还是不行」）。所有默认年份统一走这里，和卡片文案
    对得上。
    """
    today = today or dt.date.today()
    y = today.year
    if status(y, today) == "locked" and status(y - 1, today) == "full":
        return y - 1
    return y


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
  background:
    radial-gradient(120% 86% at 82% -8%, var(--soft) 0%, transparent 58%),
    radial-gradient(90% 60% at -10% 108%, var(--soft2) 0%, transparent 62%),
    linear-gradient(180deg, var(--bg1) 0%, var(--bg2) 100%);
  border:1px solid var(--line);border-radius:22px;overflow:hidden;
  display:flex;flex-direction:column}
.scr.share{height:450px;padding:26px 24px 22px}
.idx{position:absolute;right:18px;top:16px;font-size:11px;color:var(--ink-3);
  letter-spacing:.8px}
.kick{font-size:11px;letter-spacing:1.6px;color:var(--acc);opacity:.82;
  text-transform:uppercase}
.big{font-size:56px;font-weight:700;letter-spacing:-1.5px;line-height:1;
  font-variant-numeric:tabular-nums;margin-top:10px}
.big .u{font-size:16px;color:var(--ink-3);font-weight:400;margin-left:6px;
  letter-spacing:0}
.lead{font-size:13px;line-height:1.7;color:var(--ink-2);margin:12px 0 0}
.lead b{color:var(--ink);font-weight:600}
.tag{align-self:flex-start;font-size:11px;color:var(--acc);
  background:var(--soft);border:1px solid var(--soft);
  padding:4px 9px;border-radius:999px}
.year{font-size:86px;font-weight:750;letter-spacing:-4px;line-height:.92;
  margin-top:16px;background:linear-gradient(180deg,#EAF2FF,#7FA7D8);
  -webkit-background-clip:text;-webkit-text-fill-color:transparent}
.grow{flex:1;min-height:8px}
.mid{margin:auto 0;width:100%}
.bodylines{flex:1;display:flex;flex-direction:column;justify-content:space-evenly;margin:0}
.foot{font-size:11px;color:var(--ink-3);line-height:1.6}
.four{display:grid;grid-template-columns:1fr 1fr;gap:1px;background:var(--line);
  border:1px solid var(--line);border-radius:14px;overflow:hidden;margin-top:16px}
.four div{background:var(--surface);padding:13px 12px}
.four b{display:block;font-size:23px;letter-spacing:-.5px;
  font-variant-numeric:tabular-nums}
.four div:first-child b{color:var(--acc)}
.split{display:flex;height:6px;border-radius:3px;overflow:hidden;
  background:var(--soft);margin-top:12px}
.split i{display:block;height:100%}
.split i:first-child{background:var(--acc)}
.four small{color:var(--ink-3);font-size:11px}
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
.saves{display:flex;gap:6px;align-self:flex-start;flex-wrap:wrap;margin-top:12px}
.saves .save{margin-top:0;align-self:stretch}
.share .save,.share .foot,.share .idx{display:none}
/* 分享卡只有 450 高（1080×1350 ÷3），比故事屏矮 190：图表和留白要收紧，
   否则第 6/7/8/10/12 屏会溢出被裁。 */
.share{padding:20px 20px 14px}
.share .big{font-size:46px;margin-top:6px}
.share .lead{font-size:12px;margin-top:8px;line-height:1.6}
.share .mini{display:none}
.share .stat3{margin-top:9px}
.share .stat3 div{padding:7px 8px}
.share .stat3 b{font-size:14px}
.share .pbrow{padding:7px 0}
.share .pbrow .t b{font-size:15px}
.share .ringrow svg{flex:0 0 142px;width:142px;height:142px}
.share .ringleg b{font-size:18px}
.share .clockwrap svg{width:176px;height:176px}
.share .area{height:80px}
.share .bars{height:60px}
.share .spark{margin-top:8px}
.share .spark svg{height:64px}
.share .note{font-size:11px;margin-top:8px;padding-left:8px}
.share .chips{margin-top:8px}
.share .kwev{margin-top:6px}
.share .kwbig{font-size:34px}
.share .halo{width:170px;height:170px;top:40%}
.wm{position:absolute;right:18px;top:16px;font-size:11px;color:var(--ink-3);
  letter-spacing:.4px}
.row{display:flex;align-items:baseline;justify-content:space-between;gap:10px;
  padding:9px 0;border-bottom:1px solid var(--line);font-size:12px}
.row:last-child{border-bottom:0}
.row b{font-size:17px;font-variant-numeric:tabular-nums;letter-spacing:-.3px}
.row span{color:var(--ink-3);font-size:11px}
.yr-mem{margin-top:8px;font-size:11px;line-height:1.65;color:var(--ink-2);
  border-left:2px solid var(--line-strong);padding-left:8px}
.yr-mem b{color:var(--ink);font-weight:600;font-variant-numeric:tabular-nums}
.share .yr-mem{font-size:11px;margin-top:6px;padding-left:7px;line-height:1.55}
.hero-track{width:100%;height:178px;display:block;margin-top:10px}
/* 地图底图：只当氛围。上下用 mask 渐隐，避免和图上的数字抢注意力，
   也顺手解决「图片上下边缘被卡片圆角切一刀」的硬边。 */
.mapbox{position:relative;width:100%;margin-top:12px;overflow:hidden;
  border-radius:8px;background:rgba(255,255,255,.015)}
.mapbox svg{position:absolute;inset:0;width:100%;height:100%}
.bm{position:absolute;background-size:100% 100%;background-repeat:no-repeat;
  opacity:.5;filter:grayscale(.55) brightness(.55) contrast(1.04) saturate(.45);
  -webkit-mask-image:linear-gradient(to bottom,transparent 0,rgba(0,0,0,.85) 10%,
    #000 55%,rgba(0,0,0,.55) 84%,transparent 100%);
  mask-image:linear-gradient(to bottom,transparent 0,rgba(0,0,0,.85) 10%,
    #000 55%,rgba(0,0,0,.55) 84%,transparent 100%)}
.mapbox.tall{aspect-ratio:332/270}
.mapbox.hero{aspect-ratio:320/162}
.share .mapbox.tall{width:80%;margin-left:auto;margin-right:auto}
.share .mapbox.hero{width:88%;margin-left:auto;margin-right:auto}
.bars{display:flex;align-items:flex-end;gap:3px;height:88px;margin-top:14px;
  border-bottom:1px solid var(--line)}
.bars i{flex:1;background:var(--soft2);border-radius:2px 2px 0 0;
  min-height:2px}
.bars i.hot{background:var(--acc)}
.bars i.cur{background:var(--acc)}
.map{display:grid;grid-template-columns:repeat(60,1fr);gap:1px;margin-top:14px}
.map i{aspect-ratio:1;background:rgba(255,255,255,.05);border-radius:.5px}
.map i.on{background:rgba(34,211,238,.55)}
.map i.hot{background:var(--cyan)}
.zbar{display:flex;height:14px;border-radius:7px;overflow:hidden;margin-top:16px}
.zbar i{display:block;height:100%}
.legt{display:flex;gap:12px;flex-wrap:wrap;margin-top:10px;font-size:11px;
  color:var(--ink-3)}
.legt b{color:var(--ink-2);font-weight:600}
.sw{display:inline-block;width:7px;height:7px;border-radius:2px;margin-right:5px}
.scr.mapscr{padding:22px 14px 54px}
.scr.dayscr{padding:24px 18px 54px}
.scr.summaryscr{padding:30px 26px 64px}
.wm-year{position:absolute;right:-8px;bottom:-16px;font-size:118px;font-weight:800;
  letter-spacing:-6px;color:var(--acc);opacity:.055;line-height:1;pointer-events:none}
.halo{position:absolute;width:220px;height:220px;border-radius:50%;
  background:radial-gradient(circle,var(--soft) 0%,transparent 68%);
  left:50%;top:44%;transform:translate(-50%,-50%);pointer-events:none}
.spark{display:grid;grid-template-columns:44px 1fr 34px;align-items:center;gap:8px;
  font-size:11px;color:var(--ink-3);margin-top:12px}
.spark svg{width:100%;height:96px;display:block}
.spark b{font-size:12px;color:var(--ink-2);text-align:right;
  font-variant-numeric:tabular-nums}
.area{width:100%;height:118px;display:block;margin-top:10px}
/* 仪表线稿的底层：1px 细虚线网格 / 基线 / 锚点环，静态，不参与任何动效（规约 §4）。
   non-scaling-stroke 保证拉伸过的 SVG 里辅助线仍是 1px；它们不进 draw()，
   所以不会碰上次「用户单位 vs 屏幕虚线」那个断口坑。 */
.ygrid line,.ygrid circle{stroke:var(--line);stroke-width:1;
  stroke-dasharray:2 5;fill:none;vector-effect:non-scaling-stroke}
/* 纯背景上的网格（环/钟盘/剖面）没有面积填充垫底，用 --line-strong 才看得见 */
.ygrid.strong line,.ygrid.strong circle{stroke:var(--line-strong)}
.ybase{stroke:var(--line-strong);stroke-width:1;fill:none;
  vector-effect:non-scaling-stroke}
.ymark{fill:none;stroke-width:1;vector-effect:non-scaling-stroke}
.axis{display:flex;justify-content:space-between;font-size:11px;color:var(--ink-3);
  margin-top:2px;letter-spacing:.2px}
.sparkaxis{display:flex;justify-content:space-between;
  padding:0 40px 0 52px;margin-top:6px;font-size:11px;
  color:var(--ink-3);letter-spacing:.2px}
.ringrow{display:flex;align-items:center;gap:14px;margin-top:8px}
.ringrow svg{flex:0 0 176px;width:176px;height:176px;margin-left:-6px}
.ringleg{display:grid;gap:10px}
.ringleg div{font-size:11px;color:var(--ink-3)}
.ringleg b{display:block;font-size:22px;color:var(--ink);letter-spacing:-.3px;
  font-variant-numeric:tabular-nums}
.clockwrap{display:flex;justify-content:center;margin-top:4px}
.clockwrap svg{width:236px;height:236px}
.pbrow{position:relative;display:flex;justify-content:space-between;
  align-items:flex-end;padding:13px 0;border-bottom:1px solid var(--line)}
.pbrow .fill{position:absolute;left:0;bottom:0;height:100%;
  background:linear-gradient(90deg,var(--soft),transparent);border-radius:2px}
.pbrow .d{position:relative;font-size:11px;color:var(--ink-2)}
.pbrow .d small{display:block;font-size:11px;color:var(--ink-3);margin-top:2px}
.pbrow .t{position:relative;text-align:right}
.pbrow .t b{font-size:17px;letter-spacing:-.3px;font-variant-numeric:tabular-nums}
.pbrow .t small{display:block;font-size:11px;color:var(--ink-3)}
.cover-ring{position:absolute;right:-70px;top:38px;width:230px;height:230px;
  border-radius:50%;border:1px solid var(--soft);
  box-shadow:inset 0 0 0 28px transparent;pointer-events:none}
.cover-ring:after{content:"";position:absolute;inset:34px;border-radius:50%;
  border:1px dashed rgba(255,255,255,.06)}
.summaryscr .big,.summaryscr .lead,.summaryscr .chips,.summaryscr .row,
.summaryscr .note,.summaryscr .idx,.summaryscr .yr-mem{position:relative;z-index:1}
.kwbig{font-size:40px;font-weight:700;letter-spacing:-1px;line-height:1.1;
  margin-top:6px}
.kwev{font-size:12px;color:var(--ink-3);margin-top:8px;line-height:1.7}
.hours{display:flex;align-items:flex-end;gap:2px;height:44px;margin-top:12px}
.hours i{flex:1;background:var(--soft2);border-radius:1px;min-height:1px}
.center{display:flex;align-items:center;gap:16px}
.stat3{display:grid;grid-template-columns:1fr 1fr 1fr;gap:1px;background:var(--line);
  border:1px solid var(--line);border-radius:12px;overflow:hidden;margin-top:14px}
.stat3 div{background:var(--surface);padding:10px 9px}
.stat3 b{display:block;font-size:16px;letter-spacing:-.3px;
  font-variant-numeric:tabular-nums}
.stat3 small{font-size:11px;color:var(--ink-3)}
.wrapdeck{display:grid;grid-template-columns:repeat(3,360px);gap:18px;
  padding:18px;justify-content:center}
.wrapdeck .slot{width:360px;height:640px}
.wrapdeck .frame{transform:none}
@media (max-width:420px){
  .deck{padding:10px 12px}
}
/* ---- 12 屏进度轨：只在故事 deck 的 body 层，分享卡不渲染（规约 §10.9） ---- */
.yr-dock{position:fixed;left:50%;bottom:9px;transform:translateX(-50%);
  display:flex;align-items:center;gap:8px;z-index:6}
.yr-prog{display:flex;gap:3px;pointer-events:none}
.yr-prog i{width:10px;height:2px;border-radius:2px;
  background:rgba(255,255,255,.14);
  transition:background 220ms ease-out,opacity 220ms ease-out,
    transform 220ms cubic-bezier(.2,.7,.2,1)}
.yr-prog i.past{background:var(--prog-acc,var(--brand-ink));opacity:.42}
.yr-prog i.on{background:var(--prog-acc,var(--brand-ink));opacity:1;
  transform:scaleY(2)}
/* 底部独立出口：12 屏任意一屏都能直接生成一图流，不必翻到第 12 屏 */
.yr-shot{font-size:11px;line-height:1.4;color:var(--ink-2);text-decoration:none;
  border:1px solid var(--line-strong);border-radius:999px;padding:4px 10px;
  background:rgba(10,16,26,.62);white-space:nowrap}
.yr-shot:active{background:var(--surface-2)}
/* ---- 像素跑者（规约 §5）：封面右下、结尾左侧，中段数据屏不出现 ---- */
.yr-slot{position:absolute;z-index:0;pointer-events:none}
.yr-slot.cover{right:20px;bottom:62px}
.yr-slot.end{left:22px;bottom:54px}
.summaryscr .note,.summaryscr .save,.yr-note{margin-left:84px}
.share .yr-slot{opacity:.72}
.share .yr-slot.cover{bottom:30px}
.share .yr-slot.end{bottom:26px}
/* 生成图的像素块放大时不许被插值糊掉；无动画/分享卡直接显示这一帧 */
.yr-run{display:block;image-rendering:pixelated}
.yr-go{display:inline-block;margin-left:6px;color:var(--acc)}
/* 关键词母题的 scale .92→1 要以自身中心为原点，不能从 SVG 左上角收缩 */
.deck.anim .slot.on .yw-badge g[stroke] > *{
  transform-box:fill-box;transform-origin:50% 50%}
/* ---- 动效层：只作用于故事 deck（JS 加上 .anim 后）；分享卡没有 .anim，
   永远是静态最终帧。规矩见 docs/年报美术与动效规约.md §7。 ---- */
.deck.anim .slot{opacity:.5;transition:opacity 160ms ease-in}
.deck.anim .slot.on{opacity:1}
@keyframes y-map-in{from{opacity:0}to{opacity:1}}
.deck.anim .slot.on .mapbox svg g[fill="var(--acc)"] rect{
  animation:y-map-in 220ms linear both;
  animation-delay:calc(var(--i) * var(--step, 2.5ms))}
@keyframes y-run-in{from{opacity:0;transform:translateX(-10px) scale(.96)}
  to{opacity:1;transform:translateX(0) scale(1)}}
.deck.anim .slot.on .yr-run{
  animation:y-run-in 420ms cubic-bezier(.2,.7,.2,1) both}
/* 尾屏跑者最后入场：等里程滚完（1s）再出现，别和数字一起抢 */
.deck.anim .slot.on .yr-slot.end .yr-run{animation-delay:.78s}
@keyframes y-go-in{from{opacity:0;transform:translateX(-6px)}
  to{opacity:1;transform:translateX(0)}}
.deck.anim .slot.on .yr-go{animation:y-go-in 240ms cubic-bezier(.2,.7,.2,1) both}
@media (prefers-reduced-motion:reduce){
  .deck.anim .slot{opacity:1;transition:none}
  .deck.anim .slot.on .mapbox svg g[fill="var(--acc)"] rect{animation:none}
  .deck.anim .slot.on .yr-run,
  .deck.anim .slot.on .yr-go{animation:none}
  .yr-prog i{transition:none}
}
"""
CSS = _ARB.wrap(CSS)

JS = r"""
(function(){
  var reduce = false;
  try { reduce = matchMedia('(prefers-reduced-motion: reduce)').matches; } catch (e) {}
  function fit(){
    var pad = 24, top = 16;
    var s = Math.min((innerWidth - pad) / 360, (innerHeight - top - 42) / 640, 1.12);
    document.querySelectorAll('.deck .slot').forEach(function(slot){
      slot.style.width = (360 * s) + 'px';
      slot.style.height = (640 * s) + 'px';
      var f = slot.querySelector('.frame');
      if (f) f.style.transform = 'scale(' + s + ')';
    });
  }
  fit(); addEventListener('resize', fit);
  var deck = document.querySelector('.deck');
  if (!deck) return;
  var slots = [].slice.call(deck.querySelectorAll('.slot'));
  slots.forEach(function(slot){
    slot.addEventListener('click', function(e){
      if (e.target.closest('a')) return;
      var n = slot.nextElementSibling;
      if (n) n.scrollIntoView({behavior:'smooth', inline:'center', block:'nearest'});
    });
  });
  function anim(el, frames, opts){
    if (!el || !el.animate) return null;
    try { return el.animate(frames, opts); } catch (e) { return null; }
  }
  function draw(el, dur, delay){
    if (!el) return;
    var len = 0;
    try { len = el.getTotalLength(); } catch (e) {}
    if (!len) return;
    el.style.strokeDasharray = len + ' ' + len;
    el.style.strokeDashoffset = len;
    anim(el, [{strokeDashoffset: len}, {strokeDashoffset: 0}],
         {duration: dur, delay: delay || 0, easing: 'ease-out', fill: 'both'});
  }
  function fadeIn(el, dur, delay, dy){
    return anim(el, [
      {opacity: 0, transform: 'translateY(' + (dy || 0) + 'px)'},
      {opacity: 1, transform: 'translateY(0)'}
    ], {duration: dur, delay: delay || 0, easing: 'cubic-bezier(.2,.7,.2,1)',
        fill: 'backwards'});
  }
  function countUp(el, dur){
    if (!el) return;
    if (el._yraw === undefined) {
      var n0 = el.firstChild;
      if (!n0 || n0.nodeType !== 3) return;
      if (!/^[0-9][0-9,]*(\.[0-9]+)?$/.test(n0.nodeValue)) return;
      el._yraw = n0.nodeValue;
    }
    var raw = el._yraw, node = el.firstChild;
    var val = parseFloat(raw.replace(/,/g, ''));
    if (!isFinite(val)) return;
    var dec = (raw.split('.')[1] || '').length;
    var comma = raw.indexOf(',') >= 0;
    function fmt(v){
      if (dec) return v.toFixed(dec);
      var s = Math.round(v).toString();
      if (comma) s = s.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
      return s;
    }
    var t0 = 0;
    dur = dur || 600;
    function step(ts){
      if (!t0) t0 = ts;
      var k = Math.min(1, (ts - t0) / dur);
      var e = 1 - Math.pow(1 - k, 3);
      node.nodeValue = fmt(val * e);
      if (k < 1) requestAnimationFrame(step); else node.nodeValue = raw;
    }
    node.nodeValue = fmt(0);
    requestAnimationFrame(step);
  }
  // 关键词屏：规约 §9 每个关键词只允许一个母题 + 一条动效
  function kwPlay(scr, keep){
    var bg = scr.querySelector('.yw-badge');
    if (!bg) return;
    var kid = bg.getAttribute('data-kw') || 'start';
    var paths = [].slice.call(bg.querySelectorAll('g[stroke="currentColor"] path'));
    var rects = [].slice.call(bg.querySelectorAll('g[stroke] rect'));
    var dots = [].slice.call(bg.querySelectorAll('circle[fill="currentColor"]'));
    var cells = [].slice.call(bg.querySelectorAll('g[stroke="none"] rect'));
    // 光晕比徽章慢半拍地铺开（原来跟正文一起 240ms 淡入，像被硬切出来）
    var halo = scr.querySelector('.halo');
    if (halo) {
      keep(anim(halo, [
        {opacity:0, transform:'translate(-50%,-50%) scale(.72)'},
        {opacity:1, transform:'translate(-50%,-50%) scale(1)'}
      ], {duration:900, easing:'cubic-bezier(.16,.84,.32,1)', fill:'backwards'}));
    }
    // 徽章容器单独走 520ms，等它落稳（D 之后）母题才开始演
    var cen = scr.querySelector('.center');
    if (cen) keep(fadeIn(cen, 520, 40, 16));
    var D = 280;
    function pop(el, dur, delay, dy, dx){
      if (!el) return;
      keep(anim(el, [
        {opacity:0, transform:'translate(' + (dx||0) + 'px,' + (dy||0) + 'px) scale(.86)'},
        {opacity:1, transform:'translate(0,0) scale(1)'}
      ], {duration:dur||480, delay:(delay||0)+D,
          easing:'cubic-bezier(.16,.84,.32,1)', fill:'backwards'}));
    }
    function light(el, k){
      keep(anim(el, [{opacity:0},{opacity:1}],
        {duration:320, delay:D + 6*k, easing:'cubic-bezier(.2,.7,.2,1)',
         fill:'backwards'}));
    }
    if (kid === 'first_marathon') {
      pop(paths[0] || bg, 480);                       // 绶带展开
    } else if (kid === 'long') {
      pop(dots[0], 480, 0, 0, -18);                   // 远点从左移到右
    } else if (kid === 'speed') {
      paths.slice(0,3).forEach(function(el,k){ draw(el, 620, D + 120*k); }); // 线依次划入
    } else if (kid === 'frequent') {
      cells.forEach(function(el,k){ light(el, k); });  // 点阵依次亮（6 ms/格）
    } else if (kid === 'weekend') {
      rects.slice(0,2).forEach(function(el,k){ pop(el, 480, 140*k); }); // 两块错峰
    } else if (kid === 'night' || kid === 'morning') {
      pop(paths[kid === 'morning' ? 1 : 0], 480, 0, 10); // 月牙 / 半日升起
    } else if (kid === 'start') {
      pop(dots[0], 480, 0, -10);                      // 点落到线上
    } else {
      paths.forEach(function(el){ draw(el, 1000, D); }); // 箭头 / 山脊 / 脉冲线描绘
    }
  }
  function play(slot){
    if (reduce) return;              // 减少动效：CSS 已置静态最终帧
    if (slot._ya) slot._ya.forEach(function(a){ try { a.cancel(); } catch (e) {} });
    slot._ya = [];
    function keep(a){ if (a) slot._ya.push(a); }
    var scr = slot.querySelector('.scr');
    if (!scr) return;
    var i = slots.indexOf(slot);

    // 1) 通用进场：240ms + 12px 上移；最多 4 组 stagger（60ms）。
    //    后三屏的主动效各自排了节奏，先从这里摘掉，避免两套动画互相打架。
    var sel = ['.kick', '.big', '.tag', '.lead', '.cover-ring', '.center',
               '.kwev', '.chips', '.four', '.stat3', '.pbrow', '.spark',
               '.mapbox', '.area', '.bars', '.clockwrap', '.bodylines',
               '.axis', '.note', '.mini', '.row', '.wm-year', '.save', '.halo',
               '.yr-slot', '.foot'];
    var skip = [];
    if (i === 9) skip = ['.clockwrap', '.stat3'];
    else if (i === 10) skip = ['.center', '.halo'];
    else if (i === 11) skip = ['.chips', '.row', '.note', '.wm-year'];
    var seen = [];
    sel.forEach(function(ss){
      if (skip.indexOf(ss) >= 0) return;
      [].forEach.call(scr.querySelectorAll(ss), function(el){
        if (seen.indexOf(el) < 0) seen.push(el);
      });
    });
    seen.forEach(function(el, k){
      if (k > 11) return;
      // 关键词屏：正文等徽章落稳（280ms）后再依次进场，不再跟徽章抢第一眼
      var d0 = i === 10 ? 280 : 0;
      var step = i === 10 ? 70 : 60;
      keep(fadeIn(el, 240, d0 + Math.min(k, 3) * step, 12));
    });
    [].forEach.call(scr.querySelectorAll('.big'), function(el){
      countUp(el, i === 11 ? 1000 : 600);
    });

    // 2) 每屏只有一个主动效（数字滚动之外）。
    //    封面/结尾的主动效是像素跑者的一次性跨步（CSS），这里不再叠第二个。
    if (i === 2) {
      draw(scr.querySelector('.area polyline'), 900, 80);
      var ap = scr.querySelector('.area path');
      if (ap) keep(anim(ap, [{opacity: 0}, {opacity: 1}],
                        {duration: 700, delay: 80, easing: 'ease-out', fill: 'backwards'}));
    } else if (i === 3) {
      var mb = scr.querySelector('.mapbox .bm');
      if (mb) keep(anim(mb, [{opacity: 0}, {opacity: 1}],
                        {duration: 500, easing: 'ease-out', fill: 'backwards'}));
    } else if (i === 4) {
      var trk = scr.querySelector('.mapbox.hero polyline');
      if (trk) draw(trk, 900, 80);
      [].forEach.call(scr.querySelectorAll('svg polyline'), function(pl){
        if (pl !== trk) draw(pl, 700, 160);
      });
    } else if (i === 5) {
      [].forEach.call(scr.querySelectorAll('.pbrow .fill'), function(el, k){
        el.style.transformOrigin = 'left center';
        keep(anim(el, [{transform: 'scaleX(0)'}, {transform: 'scaleX(1)'}],
                  {duration: 600, delay: 60 * k,
                   easing: 'cubic-bezier(.2,.7,.2,1)', fill: 'backwards'}));
      });
    } else if (i === 6) {
      var rg = scr.querySelector('.ringrow svg');
      if (rg) { rg.style.transformOrigin = '50% 50%';
        keep(anim(rg, [{transform: 'rotate(-24deg) scale(.93)', opacity: 0},
                       {transform: 'rotate(0) scale(1)', opacity: 1}],
                  {duration: 600, easing: 'cubic-bezier(.2,.7,.2,1)', fill: 'backwards'}));
      }
    } else if (i === 7) {
      draw(scr.querySelector('.area polyline'), 900, 60);
      [].forEach.call(scr.querySelectorAll('.bars i'), function(el, k){
        el.style.transformOrigin = '50% 100%';
        keep(anim(el, [{transform: 'scaleY(0)'}, {transform: 'scaleY(1)'}],
                  {duration: 500, delay: 40 * k,
                   easing: 'cubic-bezier(.2,.7,.2,1)', fill: 'backwards'}));
      });
    } else if (i === 8) {
      // 身体屏的折线不能走 draw()：svg 是 preserveAspectRatio="none" 横向拉伸 +
      // vector-effect="non-scaling-stroke"，getTotalLength() 按用户单位算（≈120），
      // 虚线却按屏幕像素铺（≈250px），动画结束会留下永久断口（半条线 + 空 + 尾段）。
      // 改用 clip-path 从左到右揭示，动画收尾不往元素上留任何样式。
      [].forEach.call(scr.querySelectorAll('.spark svg'), function(el, k){
        keep(anim(el, [{clipPath: 'inset(0 100% 0 0)'}, {clipPath: 'inset(0 0 0 0)'}],
                  {duration: 900, delay: 120 * k,
                   easing: 'cubic-bezier(.2,.7,.2,1)', fill: 'backwards'}));
      });
    } else if (i === 9) {
      // 24 小时钟：从 0 点顺时针扫一圈，指针由内圈向外长出。
      // 原来是 24 根一起淡入，像整盘闪一下；现在是雷达式扫描，扫完正好停在峰值时刻。
      [].forEach.call(scr.querySelectorAll('.clockwrap svg line.spoke'), function(el, k){
        var op = 1;
        try { op = parseFloat(getComputedStyle(el).opacity) || 1; } catch (e) {}
        el.style.transformBox = 'view-box';
        el.style.transformOrigin = el.getAttribute('x1') + 'px '
                                 + el.getAttribute('y1') + 'px';
        keep(anim(el, [{opacity: 0, transform: 'scale(.3)'},
                       {opacity: op, transform: 'scale(1)'}],
                  {duration: 460, delay: 40 + 18 * k,
                   easing: 'cubic-bezier(.2,.7,.2,1)', fill: 'backwards'}));
      });
      var st3 = scr.querySelector('.stat3');
      if (st3) keep(fadeIn(st3, 420, 620, 10));
    } else if (i === 10) {
      kwPlay(scr, keep);
    } else if (i === 11) {
      // 总成绩单：里程滚完再落徽章、两行数字和结尾那句，跑者最后入场
      var wm = scr.querySelector('.wm-year');
      if (wm) keep(anim(wm, [{opacity: 0}, {opacity: .055}],
                        {duration: 900, delay: 140, easing: 'ease-out',
                         fill: 'backwards'}));
      [].forEach.call(scr.querySelectorAll('.chips span'), function(el, k){
        keep(anim(el, [{opacity: 0, transform: 'translateY(8px) scale(.94)'},
                       {opacity: 1, transform: 'translateY(0) scale(1)'}],
                  {duration: 420, delay: 360 + k * 70,
                   easing: 'cubic-bezier(.2,.7,.2,1)', fill: 'backwards'}));
      });
      [].forEach.call(scr.querySelectorAll('.row'), function(el, k){
        keep(fadeIn(el, 460, 540 + k * 90, 10));
      });
      var nt = scr.querySelector('.note');
      if (nt) keep(fadeIn(nt, 520, 780, 10));
    }
  }
  var cur = -1, raf = 0;
  var prog = document.querySelector('.yr-prog');
  function pick(){
    raf = 0;
    var r = deck.getBoundingClientRect();
    var mid = r.left + r.width / 2, best = -1, bd = 1e9;
    slots.forEach(function(s, k){
      var b = s.getBoundingClientRect();
      var dd = Math.abs(b.left + b.width / 2 - mid);
      if (dd < bd) { bd = dd; best = k; }
    });
    if (best < 0 || best === cur) return;
    cur = best;
    slots.forEach(function(s, k){ s.classList.toggle('on', k === best); });
    if (prog) {
      var scr = slots[best].querySelector('.scr');
      var acc = scr ? scr.style.getPropertyValue('--acc') : '';
      if (acc) prog.style.setProperty('--prog-acc', acc);
      [].forEach.call(prog.children, function(el, k){
        el.classList.toggle('on', k === best);
        el.classList.toggle('past', k < best);
      });
    }
    play(slots[best]);
  }
  addEventListener('keydown', function(e){
    if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
    var n = cur + (e.key === 'ArrowRight' ? 1 : -1);
    if (n < 0 || n >= slots.length) return;
    e.preventDefault();
    slots[n].scrollIntoView({behavior: reduce ? 'auto' : 'smooth',
                             inline:'center', block:'nearest'});
  });
  deck.classList.add('anim');
  deck.addEventListener('scroll', function(){
    if (!raf) raf = requestAnimationFrame(pick);
  }, {passive: true});
  addEventListener('resize', function(){ if (!raf) raf = requestAnimationFrame(pick); });
  pick();
})();
"""



# arknights 年报皮肤层：只换变量、切角与强调色，不改 12 屏版式。
ARK_YEAR_CSS = """
:root{--bg:#080D11;--surface:#0B1217;--surface-2:#131F27;
  --line:rgba(126,205,224,.20);--line-strong:rgba(126,205,224,.34);
  --ink:#EAF2F6;--ink-2:#9DB4C0;--ink-3:#6E8C9A;
  --brand:#1B8399;--brand-ink:#6FE0EF;--cyan:#4EC4D6;--acc:#4EC4D6;
  --soft:rgba(27,131,153,.16)}
.kick{color:#6FE0EF}
.kick::before{content:"";display:inline-block;width:8px;height:8px;
  background:#4EC4D6;margin-right:6px;vertical-align:0}
.tag{border-radius:0!important;
  clip-path:polygon(0 0,100% 0,100% 100%,6px 100%,0 calc(100% - 6px))}
.stat3,.mini,.mapbox,.chips{border-radius:0!important;
  border:1px solid rgba(126,205,224,.18);
  clip-path:polygon(0 0,100% 0,100% calc(100% - 10px),calc(100% - 10px) 100%,0 100%)}
.deck *,.deck *::before,.deck *::after,
.frame *,.frame *::before,.frame *::after,
.card *,.card *::before,.card *::after{border-radius:0!important}
.card,.deck,.frame{border-radius:0!important}
.year{background:linear-gradient(180deg,#EAF2FF,#6FE0EF)!important;
  -webkit-background-clip:text;background-clip:text}
"""


def _ark_on() -> bool:
    try:
        from . import theme as _T
        return _T.current() == "arknights"
    except Exception:
        return False


def _ark_year() -> str:
    return ARK_YEAR_CSS

def _shell(body: str, title: str, cls: str = "deck",
           year: int | None = None) -> str:
    # 进度轨 +「生成一图流」：只在横向故事 deck 上有意义，分享卡/锁定页/平铺页都不渲染
    prog = ""
    if cls == "deck":
        yr = int(year or 0)
        shot = (f'<a class="yr-shot" href="/year/poster.png?year={yr}" download '
                f"onclick=\"if(window.GC&amp;&amp;GC.action)"
                f"{{GC.action('yearPoster:{yr}');return false;}}\">生成一图流</a>")
        prog = ('<div class="yr-dock"><div class="yr-prog" aria-hidden="true">'
                + "<i></i>" * 12 + "</div>" + shot + "</div>")
    return (
        '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1,'
        'viewport-fit=cover"><title>' + esc(title) + '</title>'
        '<style>' + CSS + (_ark_year() if _ark_on() else '') + '</style></head><body>'
        f'<div class="{cls}">{body}</div>' + prog
        + '<script>\n' + JS + '\n</script></body></html>')


def _slot(inner: str, mode: str) -> str:
    """把一屏放进可缩放的槽里。"""
    return ('<div class="slot"><div class="frame">'
            + inner + '</div></div>')


def _scr(idx: int, kick: str, inner: str, mode: str, save: bool, year: int = 2026) -> str:
    th = THEMES.get(idx, THEMES[0])
    style = (f'--acc:{th["acc"]};--acc2:{th["acc2"]};'
             f'--soft:{_rgba(th["acc"], .16)};'
             f'--soft2:{_rgba(th["acc2"], .10)};'
             f'--bg1:{th["bg1"]};--bg2:{th["bg2"]}')
    cls = "scr share" if mode == "share" else "scr"
    if mode != "share":
        cls += {3: " mapscr", 4: " dayscr", 11: " summaryscr"}.get(idx, "")
    if mode == "share":
        tag = f'<span class="wm">{year} · RunnerCoach</span>'
    else:
        tag = f'<span class="idx">{idx + 1:02d} / 12</span>'
    btn = ""
    if save and mode != "share":
        # App 的 WebView 不认 `<a download>`（点了没反应），且本机路由要无头
        # Chrome 才能截 PNG（手机上根本没有）；所以 App 里改走原生桥
        # GC.action('yearCard:<idx>:<年>')：Python 出 HTML、离屏 WebView 截图
        # 存相册。浏览器里没有 GC，仍按 href 走原来的路由。
        act = (f"if(window.GC&amp;&amp;GC.action)"
               f"{{GC.action('yearCard:{idx}:{year}');return false;}}")
        btn = (f'<a class="save" href="/year/card/{idx}.png?year={year}" download '
               f'onclick="{act}">保存这一屏</a>')
        if idx == 11:
            # 尾屏多给一张「年度总成绩单」一图流（1080×1920）：12 屏是慢慢
            # 看的，一图流是拿一次发出去的；口径同 yearreport，不另算
            act2 = ("if(window.GC&amp;&amp;GC.action)"
                    f"{{GC.action('yearPoster:{year}');return false;}}")
            btn = ('<div class="saves">' + btn +
                   f'<a class="save" href="/year/poster.png?year={year}" download '
                   f'onclick="{act2}">保存一图流</a></div>')
    return (f'<div class="{cls}" style="{style}">{tag}'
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
    foot = ('<div class="foot" style="margin-top:12px">点击继续 · 共 12 屏'
            '<span class="yr-go">→</span></div>') if mode != "share" else ""
    return ('<div class="cover-ring"></div>'
            f'<span class="tag">你的第 {nth} 个跑步年</span>{pv}'
            f'<div class="year">{f.year}</div>'
            f'<p class="lead">{lead}</p>'
            '<div class="grow"></div>'
            '<svg viewBox="0 0 320 80" width="100%" height="80" aria-hidden="true">'
            '<path d="M2 68 C 80 68, 84 18, 160 18 S 260 66, 318 26" fill="none" '
            'stroke="rgba(156,198,255,.35)" stroke-width="1.5" stroke-dasharray="3 5"/>'
            '<circle cx="2" cy="68" r="3" fill="var(--ok)"/>'
            '<circle cx="318" cy="26" r="3" fill="var(--brand-ink)"/></svg>'
            f'<div class="yr-slot cover">{yearart.runner(2)}</div>{foot}')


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
            '</div>'
            f'<div class="split"><i style="width:{f.run_km/max(1,f.all_km)*100:.1f}%">'
            '</i><i style="width:100%"></i></div>'
            f'<div class="mini">跑步 {_km(f.run_km)} km · 其他 '
            f'{_km(max(0, f.all_km - f.run_km))} km</div>'
            '<div class="grow"></div>'
            '<div class="mini">含越野 / 跑步机 / 场地跑</div>')


def _rhythm(f, mode) -> str:
    ms = [m for m in f.monthly if m.get("count")]
    if not ms:
        return '<p class="lead">今年还没有按月数据。</p>'
    peak = max(ms, key=lambda m: m["km"])
    full = [m for m in ms if not m.get("partial")] or ms
    calm = min(full, key=lambda m: m["km"])
    vals = [m["km"] for m in ms]
    mx = max(1.0, max(vals))
    W, H = 312.0, 92.0
    step = W / max(1, len(vals) - 1)
    pts = [(i * step, H - v / mx * H * 0.94) for i, v in enumerate(vals)]
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    area = f"M0,{H} L" + " L".join(f"{x:.1f},{y:.1f}" for x, y in pts) + f" L{W},{H} Z"
    pi = vals.index(peak["km"])
    px, py = pts[pi]
    # 三层：细虚线网格 + 月均参考线（章节色） → 面积 → 折线与峰值锚点
    avg = sum(vals) / len(vals)
    ay = H - avg / mx * H * 0.94
    grid = ('<g class="ygrid">'
            + "".join(f'<line x1="0" y1="{y}" x2="{W:.0f}" y2="{y}"/>'
                      for y in (25, 50, 75))
            + f'<line x1="0" y1="{ay:.1f}" x2="{W:.0f}" y2="{ay:.1f}" '
              'style="stroke:var(--acc);opacity:.5"/></g>'
            f'<line class="ybase" x1="0" y1="99.5" '
            f'x2="{W:.0f}" y2="99.5"/>')
    return (f'<div class="big">{peak["km"]:.0f}<span class="u">km · {peak["month"]} 月</span></div>'
            f'<p class="lead">最拼的一个月。'
            + ('（到今天）' if peak.get("partial") else '')
            + f'<br>{calm["month"]} 月最少，只有 {calm["km"]:.0f} km。</p>'
            '<div class="mid">'
            '<svg class="area" viewBox="0 0 312 100" preserveAspectRatio="none" '
            'aria-hidden="true">'
            '<defs><linearGradient id="areaFill" x1="0" y1="0" x2="0" y2="1">'
            '<stop offset="0" stop-color="var(--acc)" stop-opacity=".42"/>'
            '<stop offset="1" stop-color="var(--acc)" stop-opacity="0"/>'
            '</linearGradient></defs>'
            f'{grid}'
            f'<path d="{area}" fill="url(#areaFill)"/>'
            f'<polyline points="{line}" fill="none" stroke="var(--acc)" '
            'stroke-width="6" stroke-linejoin="round" stroke-linecap="round" '
            'opacity=".16"/>'
            f'<polyline points="{line}" fill="none" stroke="var(--acc)" '
            'stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>'
            f'<circle cx="{px:.1f}" cy="{py:.1f}" r="10.5" class="ymark" '
            'stroke="var(--acc)" opacity=".42"/>'
            f'<circle cx="{px:.1f}" cy="{py:.1f}" r="3.2" fill="var(--acc)"/>'
            f'<circle cx="{px:.1f}" cy="{py:.1f}" r="7" fill="var(--acc)" '
            'opacity=".18"/></svg>'
            '<div class="axis"><span>1 月</span><span>4 月</span><span>7 月</span>'
            '<span>10 月</span><span>12 月</span></div></div>'
            f'<div class="stat3">'
            f'<div><b>{peak["km"]:.0f}</b><small>{peak["month"]} 月最忙</small></div>'
            f'<div><b>{calm["km"]:.0f}</b><small>{calm["month"]} 月最闲</small></div>'
            f'<div><b>{f.run_km/max(1,f.weeks):.0f}</b><small>周均 km</small></div></div>'
            f'<div class="mini">活跃 {f.active_days} 天 · 连续 {f.weeks} 周有记录'
            ' · 虚线＝月均</div>'
            '<div class="grow"></div>'
            f'<div class="note">全年周均 {f.run_km/max(1,f.weeks):.0f} km，'
            f'最长一周跑了 {max((w["km"] for w in f.load_weekly), default=0):.0f} km。</div>')


def _map(f, mode) -> str:
    if not f.map_cells or len(f.map_bbox) < 4:
        return '<p class="lead">今年没有带 GPS 的跑步轨迹。</p>'
    from . import explore

    W, H = 332, 270
    lat0, lon0, lat1, lon1 = f.map_bbox
    mid = (lat0 + lat1) / 2
    centers = []
    for c in f.map_cells:
        try:
            centers.append([list(explore.cell_center(c))])
        except Exception:        # noqa: BLE001
            continue
    track = [p[0] for p in centers]
    bm, at, km_px = (_bm_layer(track, W, H, f"yrmap{f.year}")
                     if track else ("", None, 0.0))

    if at is not None:
        # 有底图：格子的位置直接走底图投影，和路网严丝合缝
        # 画成 1 km 的块：500 m 的统计格在这个缩放下只有 2 px，散着看像
        # 点阵碎片；合并成 1 km 才连成「跑过的片区」（统计仍按 500 m）。
        cell = max(3.0, km_px) if km_px else 4.0
        w0 = cell + 0.25
        pts = []
        for _ci, (la, lo) in enumerate(track):
            x, y = at(la, lo)
            pts.append(f'<rect x="{x - w0 / 2:.1f}" y="{y - w0 / 2:.1f}" '
                       f'width="{w0:.1f}" height="{w0:.1f}" rx="0.6" '
                       f'style="--i:{_ci}"/>')
        bg = ""
    else:
        # 没底图：退回等比自绘
        dx = max(0.01, (lon1 - lon0) * 111.32 * math.cos(math.radians(mid)))
        dy = max(0.01, (lat1 - lat0) * 111.32)
        k = min((W - 22) / dx, (H - 18) / dy)
        ox = (W - dx * k) / 2
        oy = (H - dy * k) / 2
        cell = max(3.0, 1.0 * k)
        bg = "".join(
            f'<circle cx="{x}" cy="{y}" r="0.8"/>'
            for x in range(10, W - 17, 16) for y in range(10, H - 31, 16))
        pts = []
        for _ci, (la, lo) in enumerate(track):
            x = ox + (lo - lon0) * 111.32 * math.cos(math.radians(mid)) * k
            y = oy + (lat1 - la) * 111.32 * k
            pts.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{cell:.1f}" '
                       f'height="{cell:.1f}" rx="0.8" style="--i:{_ci}"/>')

    # 点阵铺开：每格延迟 = 总时长 1.2 s ÷ 格数（单格最多 8 ms），由 CSS
    # animation-delay: calc(var(--i) * var(--step)) 驱动；分享卡没有 .anim 类，
    # 永远直接是最终帧。
    _step = min(8.0, 1200.0 / max(1, len(track)))
    # 经纬仪表网格：静态底纹，不参与点阵的 y-map-in 揭示
    grid = ('<g class="ygrid">'
            + "".join(f'<line x1="{x:.0f}" y1="6" x2="{x:.0f}" '
                      f'y2="{H-32:.0f}"/>' for x in (W/4, W/2, W*3/4))
            + "".join(f'<line x1="8" y1="{y:.0f}" x2="{W-20:.0f}" '
                      f'y2="{y:.0f}"/>' for y in (H/4, H/2, H*3/4))
            + '</g>')
    return (f'<div class="big">{f.cells}<span class="u">格</span></div>'
            f'<p class="lead">约 {f.map_km2:.0f} km²，被你跑过了。'
            + (f'<br>另外 {f.map_far} 格在别的城市。'
               if getattr(f, "map_far", 0) else '')
            + '</p>'
            f'<div class="mapbox tall" style="--step:{_step:.2f}ms">{bm}'
            f'<svg viewBox="0 0 {W} {H}" aria-hidden="true">'
            f'{grid}'
            f'<g fill="rgba(255,255,255,.05)">{bg}</g>'
            f'<g fill="var(--acc)" fill-opacity=".42">{"".join(pts)}</g>'
            f'<rect x="8" y="6" width="{W - 28}" height="{H - 38}" rx="4" '
            'fill="none" stroke="rgba(255,255,255,.06)"/></svg></div>'
            '<div class="grow"></div>'
            '<div class="mini">1 km 视觉聚合 · 500 m 统计 · 只算跑步轨迹</div>')


def _bigday(f, mode) -> str:
    bd = f.big_day or {}
    if not bd.get("km"):
        return '<p class="lead">今年没有特别长的一天。</p>'
    tr = bd.get("track") or []
    prof = bd.get("profile") or []
    TW, TH = 320, 162
    bm, at, _ = _bm_layer(tr, TW, TH, f"yrbig{f.year}") if len(tr) >= 3 \
        else ("", None, 0.0)
    track_svg = ""
    if len(tr) >= 3:
        if at is not None:
            # 有底图就走真实投影：轨迹要跟路网对得上，不能再按 bbox 拉满
            xy = [(x, y) for x, y in (at(p[0], p[1]) for p in tr)]
        else:
            lats = [p[0] for p in tr]
            lons = [p[1] for p in tr]
            la0, la1 = min(lats), max(lats)
            lo0, lo1 = min(lons), max(lons)
            dla, dlo = max(1e-6, la1 - la0), max(1e-6, lo1 - lo0)
            xy = [((p[1]-lo0)/dlo*(TW-20)+10, (la1-p[0])/dla*(TH-20)+10)
                  for p in tr]
        pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in xy)
        tgrid = ('<g class="ygrid">'
                 + "".join(f'<line x1="{x:.0f}" y1="8" x2="{x:.0f}" '
                           f'y2="{TH-8:.0f}"/>' for x in (TW/4, TW/2, TW*3/4))
                 + "".join(f'<line x1="8" y1="{y:.0f}" x2="{TW-8:.0f}" '
                           f'y2="{y:.0f}"/>' for y in (TH/3, TH*2/3))
                 + '</g>')
        anchors = (f'<circle cx="{xy[0][0]:.1f}" cy="{xy[0][1]:.1f}" r="4" '
                   'class="ymark" stroke="var(--acc2)" opacity=".7"/>'
                   f'<circle cx="{xy[-1][0]:.1f}" cy="{xy[-1][1]:.1f}" r="4" '
                   'class="ymark" stroke="var(--acc)" opacity=".8"/>')
        track_svg = (f'<div class="mapbox hero">{bm}'
                     f'<svg viewBox="0 0 {TW} {TH}" aria-hidden="true">'
                     f'{tgrid}'
                     f'<polyline points="{pts}" fill="none" stroke="var(--acc)" '
                     'stroke-width="5" stroke-linejoin="round" '
                     'stroke-linecap="round" opacity=".16" '
                     'vector-effect="non-scaling-stroke"/>'
                     f'<polyline points="{pts}" fill="none" stroke="var(--acc)" '
                     'stroke-width="1.9" stroke-linejoin="round" '
                     'stroke-linecap="round" opacity=".95" '
                     f'vector-effect="non-scaling-stroke"/>{anchors}</svg></div>')
    prof_svg = ""
    if len(prof) >= 3:
        xs = [p[0] for p in prof]
        ys = [p[1] for p in prof]
        x1 = max(1e-6, max(xs))
        y0, y1 = min(ys), max(ys)
        dy = max(1.0, y1 - y0)
        pp = " ".join(f"{x/x1*300+10:.1f},{(y1-y)/dy*44+48:.1f}"
                      for x, y in prof)
        hi_i = ys.index(max(ys))
        hx = xs[hi_i] / x1 * 300 + 10
        pgrid = ('<g class="ygrid strong">'
                 '<line x1="10" y1="48" x2="310" y2="48"/>'
                 '<line x1="10" y1="70" x2="310" y2="70"/></g>')
        prof_svg = ('<svg viewBox="0 0 320 96" width="100%" height="86" '
                    'aria-hidden="true">'
                    f'{pgrid}'
                    '<line class="ybase" x1="10" y1="90" x2="310" y2="90"/>'
                    f'<polyline points="{pp}" fill="none" stroke="var(--acc2)" '
                    'stroke-width="5" stroke-linejoin="round" '
                    'stroke-linecap="round" opacity=".15"/>'
                    f'<polyline points="{pp}" fill="none" stroke="var(--acc2)" '
                    'stroke-width="1.6" stroke-linejoin="round" '
                    'stroke-linecap="round"/>'
                    f'<circle cx="{hx:.1f}" cy="48" r="4.5" class="ymark" '
                    'stroke="var(--acc2)" opacity=".55"/></svg>')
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
        w = max(0.0, min(1.0, (360 - p["pace"]) / 160.0)) * 100
        rows += (f'<div class="pbrow"><span class="fill" style="width:{w:.0f}%">'
                 '</span>'
                 f'<div class="d">{names.get(p["distance"], p["distance"])}'
                 f'<small>{src}</small></div>'
                 f'<div class="t"><b>{_dur(p["sec"])}</b>'
                 f'<small>{_pace(p["pace"])}/km</small></div></div>')
    return (f'<div class="big">{len(f.pb)}<span class="u">个距离</span></div>'
            f'<p class="lead">{len(f.pb)} 份成绩单。<br>官方成绩优先，自测标明来源。</p>'
            f'<div class="mid"><div>{rows}</div>'
            f'<div class="stat3">'
            f'<div><b>{f.pb_improved}</b><small>比去年快的距离</small></div>'
            f'<div><b>{_pace(min(p["pace"] for p in f.pb))}</b><small>最快配速</small></div>'
            f'<div><b>{f.quality}</b><small>次高强度</small></div></div></div>'
            '<div class="grow"></div>'
            '<div class="mini">条形长度＝配速相对 3:20–6:00 的位置</div>')


def _intensity(f, mode) -> str:
    z = f.zones or {}
    if not z:
        # 空态要说清楚是哪一种情况：缺运动设置（本机 config.json，不随同步走）、
        # 明细没拉、心率字段缺、还是全年时长不够——都写「没有心率数据」等于没说。
        rsn = getattr(f, "zones_reason", "")
        if rsn == "no_profile":
            msg = ('还没设心率档案。去「我的 → 运动设置」填上跑步的<br>'
                   '最大心率或阈值心率，这一屏就能生成。')
        elif rsn == "no_detail":
            msg = ('今年的活动还没拉到逐点心率明细。<br>'
                   '同步后打开一次活动详情，这一屏就会生成。')
        elif rsn == "too_little":
            msg = '全年戴表记录心率的时间不到 10 分钟，这一屏先空着。'
        else:
            msg = '今年没有足够的心率数据。'
        return f'<p class="lead">{msg}</p>'
    easy = z.get("easy", 0)
    thr = z.get("thr", 0)
    it = z.get("it", 0)
    C = 2 * math.pi * 52
    segs = (("轻松", easy, "var(--ok)"), ("阈值", thr, "var(--warn)"),
            ("间歇", it, "var(--bad)"))
    arcs, off = "", 0.0
    for _, v, color in segs:
        # 底层：更宽的低透明同心环，让三段环有「余辉」层次
        arcs += (f'<circle cx="66" cy="66" r="52" fill="none" stroke="{color}" '
                 f'stroke-width="19" stroke-dasharray="{v*C:.1f} {C:.1f}" '
                 f'stroke-dashoffset="{-off*C:.1f}" opacity=".16" '
                 'transform="rotate(-90 66 66)"/>')
        arcs += (f'<circle cx="66" cy="66" r="52" fill="none" stroke="{color}" '
                 f'stroke-width="13" stroke-dasharray="{v*C:.1f} {C:.1f}" '
                 f'stroke-dashoffset="{-off*C:.1f}" '
                 'transform="rotate(-90 66 66)"/>')
        off += v
    leg = "".join(
        f'<div><b>{v*100:.0f}%</b>{name}</div>' for name, v, _ in segs)
    _hp = getattr(f, "hr_profile", None) or {}
    if _hp.get("estimated"):
        _hn = (f'<div class="mini">未设心率档案：按今年最高心率 '
               f'{_hp.get("max_hr", 0):.0f} 估算划分（去「运动设置」可校准）</div>')
    else:
        _hn = '<div class="mini">按逐点心率与 LTHR 划分，全年所有跑步采样</div>'
    return (f'<div class="big">{easy*100:.0f}<span class="u">% 轻松跑</span></div>'
            f'<p class="lead">大部分时间你都在慢慢跑。<br>'
            f'阈值和间歇加起来只有 {(thr+it)*100:.0f}%。</p>'
            '<div class="mid"><div class="ringrow">'
            '<svg viewBox="0 0 132 132" aria-hidden="true">'
            '<g class="ygrid strong">'
            '<circle cx="66" cy="66" r="62"/>'
            '<circle cx="66" cy="66" r="43"/>'
            '<line x1="66" y1="4" x2="66" y2="10" '
            'style="stroke-dasharray:none;opacity:.9"/>'
            '<line x1="122" y1="66" x2="128" y2="66" '
            'style="stroke-dasharray:none;opacity:.9"/>'
            '<line x1="66" y1="122" x2="66" y2="128" '
            'style="stroke-dasharray:none;opacity:.9"/>'
            '<line x1="4" y1="66" x2="10" y2="66" '
            'style="stroke-dasharray:none;opacity:.9"/>'
            '</g>'
            '<circle cx="66" cy="66" r="52" fill="none" stroke="var(--soft)" '
            'stroke-width="13"/>'
            f'{arcs}</svg>'
            f'<div class="ringleg">{leg}</div></div>'
            f'<div class="stat3">'
            f'<div><b>{f.run_hours*easy:.0f}h</b><small>轻松</small></div>'
            f'<div><b>{f.run_hours*thr:.0f}h</b><small>阈值</small></div>'
            f'<div><b>{f.run_hours*it:.0f}h</b><small>间歇</small></div></div></div>'
            '<div class="grow"></div>' + _hn)


def _load(f, mode) -> str:
    ws = f.load_weekly or []
    if len(ws) < 4:
        return '<p class="lead">训练负荷数据不足。</p>'
    peak = max(ws, key=lambda w: w["load"])
    ctl = [w["ctl"] for w in ws]
    mx = max(1.0, max(ctl))
    pos = [(10 + i / max(1, len(ctl) - 1) * 300, 10 + (1 - v / mx) * 96)
           for i, v in enumerate(ctl)]
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in pos)
    area = (f"M{pos[0][0]:.1f},106 L"
            + " L".join(f"{x:.1f},{y:.1f}" for x, y in pos)
            + f" L{pos[-1][0]:.1f},106 Z")
    # 三层：网格 + 年均 CTL 参考线 + 峰值周竖标 → 面积 → 折线与峰值锚点
    ci = max(range(len(ctl)), key=lambda k: ctl[k])
    my = 10 + (1 - (sum(ctl) / len(ctl)) / mx) * 96
    lgrid = ('<g class="ygrid">'
             + "".join(f'<line x1="10" y1="{y}" x2="310" y2="{y}"/>'
                       for y in (34, 58, 82))
             + f'<line x1="10" y1="{my:.1f}" x2="310" y2="{my:.1f}" '
               'style="stroke:var(--acc);opacity:.5"/>'
             + f'<line x1="{pos[ci][0]:.1f}" y1="{pos[ci][1]:.1f}" '
               f'x2="{pos[ci][0]:.1f}" y2="106" '
               'style="stroke:var(--acc);opacity:.55"/></g>'
             '<line class="ybase" x1="10" y1="106" x2="310" y2="106"/>')
    cap = (f'<circle cx="{pos[ci][0]:.1f}" cy="{pos[ci][1]:.1f}" r="6" '
           'class="ymark" stroke="var(--acc)" opacity=".5"/>'
           f'<circle cx="{pos[ci][0]:.1f}" cy="{pos[ci][1]:.1f}" r="2.6" '
           'fill="var(--acc)"/>')
    ms = [m for m in f.monthly if m.get("count")]
    kmx = max(1.0, max((m["km"] for m in ms), default=1))
    pkm = max(ms, key=lambda m: m["km"]) if ms else None
    bars = "".join(
        f'<i class="{"hot" if (pkm and m is pkm) else ""}" '
        f'style="height:{max(2, m["km"]/kmx*86):.0f}px" '
        f'title="{m["month"]} 月 {m["km"]:.0f} km"></i>' for m in ms)
    wk_avg = f.run_km / max(1, f.weeks)
    return (f'<div class="big">{peak["ctl"]:.0f}<span class="u">CTL · {peak["start"][5:]} 周</span></div>'
            f'<p class="lead">全年最高负荷出现在这一周，'
            f'{peak["km"]:.0f} km、{peak["load"]} 负荷。</p>'
            '<div class="mid">'
            '<svg viewBox="0 0 320 116" width="100%" height="96" aria-hidden="true">'
            '<defs><linearGradient id="loadFill" x1="0" y1="0" x2="0" y2="1">'
            '<stop offset="0" stop-color="var(--acc)" stop-opacity=".34"/>'
            '<stop offset="1" stop-color="var(--acc)" stop-opacity="0"/>'
            '</linearGradient></defs>'
            f'{lgrid}'
            f'<path d="{area}" fill="url(#loadFill)"/>'
            f'<polyline points="{line}" fill="none" stroke="var(--acc)" '
            'stroke-width="6" stroke-linejoin="round" stroke-linecap="round" '
            'opacity=".15"/>'
            f'<polyline points="{line}" fill="none" stroke="var(--acc)" '
            'stroke-width="1.8" stroke-linejoin="round" '
            f'stroke-linecap="round"/>{cap}</svg>'
            f'<div class="bars" style="height:86px">{bars}</div>'
            '<div class="axis"><span>1 月</span><span>6 月</span>'
            '<span>12 月</span></div>'
            f'<div class="stat3">'
            f'<div><b>{peak["km"]:.0f}</b><small>峰值周 km</small></div>'
            f'<div><b>{wk_avg:.0f}</b><small>周均 km</small></div>'
            f'<div><b>{len(ws)}</b><small>训练周数</small></div></div></div>'
            '<div class="grow"></div>'
            '<div class="mini">线是 CTL（42 天），柱是月里程'
            ' · 虚线＝年均 CTL</div>')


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
    # 月均差 1 次在内就是测量噪声，写「全年 -1」反而像在硬凑变化
    if not isinstance(delta, (int, float)):
        dl = "-"
    elif abs(delta) <= 1:
        dl = "基本持平"
    else:
        dl = f"全年 {delta:+.0f}"

    def spark(key: str, color: str) -> str:
        pts = [(m["m"], m[key]) for m in (b.get("monthly") or [])
               if m.get(key) is not None]
        if len(pts) < 2:
            return ""
        vs = [v for _, v in pts]
        lo, hi = min(vs), max(vs)
        rng = max(0.001, hi - lo)
        # 40 高的画布：上下各留 6 格，曲线拉满中段。12 个月都在时这条线
        # 才是「全年」——以前只有后半年，左半边整片空白。
        xy = [(i / (len(pts) - 1) * 120,
               34 - (v - lo) / rng * 28) for i, (_, v) in enumerate(pts)]
        line = " ".join(f"{x:.1f},{y:.1f}" for x, y in xy)
        mean = sum(vs) / len(vs)
        my = 34 - (mean - lo) / rng * 28
        grid = ('<g class="ygrid">'
                '<line x1="0" y1="6" x2="120" y2="6"/>'
                '<line x1="0" y1="20" x2="120" y2="20"/>'
                '<line x1="0" y1="34" x2="120" y2="34"/>'
                f'<line x1="0" y1="{my:.1f}" x2="120" y2="{my:.1f}" '
                f'style="stroke:{color};opacity:.4"/></g>')
        # 末端用竖杠而不是圆点：`preserveAspectRatio="none"` 会把圆拉成椭圆，
        # `non-scaling-stroke` 下竖杠始终是竖的，看起来像「最新值」的刻度。
        # 折线本体用左→右渐变（旧值淡、新值实），强调「现在」；竖杠上叠端点头。
        return (f'<svg viewBox="0 0 120 40" preserveAspectRatio="none">'
                f'<defs><linearGradient id="sg-{key}" x1="0" y1="0" x2="1" y2="0">'
                f'<stop offset="0" stop-color="{color}" stop-opacity=".35"/>'
                f'<stop offset="1" stop-color="{color}" stop-opacity="1"/>'
                '</linearGradient></defs>'
                f'{grid}'
                f'<polyline points="{line}" fill="none" '
                f'stroke="url(#sg-{key})" '
                'stroke-width="1.6" stroke-linecap="round" '
                'vector-effect="non-scaling-stroke"/>'
                f'<line x1="{xy[-1][0]:.1f}" y1="{xy[-1][1] - 3:.1f}" '
                f'x2="{xy[-1][0]:.1f}" y2="{xy[-1][1] + 3:.1f}" '
                f'stroke="{color}" stroke-width="2" '
                'vector-effect="non-scaling-stroke"/>'
                f'<circle cx="{xy[-1][0]:.1f}" cy="{xy[-1][1]:.1f}" r="2.2" '
                f'fill="{color}"/></svg>')

    rows = (
        f'<div class="spark"><span>睡眠</span>{spark("sleep", "var(--acc)")}'
        f'<b>{b.get("sleep_avg"):.0f}</b></div>'
        f'<div class="spark"><span>静息心率</span>'
        f'{spark("rhr", "var(--acc2)")}<b>{b.get("rhr_end") or "-"}</b></div>'
        f'<div class="spark"><span>HRV</span>{spark("hrv", "var(--ok)")}'
        f'<b>{b.get("hrv_avg"):.0f}</b></div>')
    weight = ""
    if b.get("weight_ok"):
        weight = (f'<div class="row"><b>{b.get("weight_delta"):+.1f} kg</b>'
                  '<span>体重变化（仅自己可见）</span></div>')
    return (f'<div class="big">{b.get("sleep_avg"):.1f}<span class="u">睡眠得分</span></div>'
            f'<p class="lead">静息心率 {rhr}，{dl}。<br>'
            f'HRV 平均 {b.get("hrv_avg"):.0f}。</p>'
            f'<div class="mid bodylines">{rows}</div>'
            f'<div class="sparkaxis"><span>1 月</span><span>6 月</span>'
            '<span>12 月</span></div>'
            f'<div class="mini">月度均值 · 睡眠 {b.get("sleep_days")} 天 · '
            f'HRV {b.get("hrv_days")} 天</div>'
            f'{weight}'
            '<div class="grow"></div>'
            f'<div class="note">全年 {b.get("sleep_days") or 0} 天有记录；'
            '只画变化，不评判。</div>')


def _habit(f, mode) -> str:
    hours = f.start_hours or [0] * 24
    mx = max(1, max(hours))
    peak_h = max(range(24), key=lambda i: hours[i]) if any(hours) else 0
    spokes = ""
    for i, h in enumerate(hours):
        a = math.radians(i * 15 - 90)
        r1 = 34.0
        r2 = 34.0 + (h / mx) * 54.0
        x1, y1 = 100 + math.cos(a) * r1, 100 + math.sin(a) * r1
        x2, y2 = 100 + math.cos(a) * r2, 100 + math.sin(a) * r2
        op = .28 + .62 * (h / mx)
        spokes += (f'<line class="spoke" x1="{x1:.1f}" y1="{y1:.1f}" '
                   f'x2="{x2:.1f}" y2="{y2:.1f}" stroke="url(#spokeFill)" '
                   f'stroke-width="3" stroke-linecap="round" opacity="{op:.2f}"/>')
    ticks = ""
    for i in range(12):
        a = math.radians(i * 30 - 90)
        ticks += (f'<line x1="{100+math.cos(a)*83:.1f}" '
                  f'y1="{100+math.sin(a)*83:.1f}" '
                  f'x2="{100+math.cos(a)*88:.1f}" '
                  f'y2="{100+math.sin(a)*88:.1f}" '
                  'style="stroke-dasharray:none;opacity:.9"/>')
    w = f.weather or {}
    hot = w.get("hot") or {}
    cold = w.get("cold") or {}
    wd = ""
    if any(f.weekday):
        wd = f' 周{"一二三四五六日"[f.weekday.index(max(f.weekday))]}出门最多。'
    return (f'<div class="big">{peak_h}<span class="u">点 · 最常出发</span></div>'
            f'<p class="lead">最早 {esc(f.earliest or "-")}，最晚 {esc(f.latest or "-")}。'
            f'<br>周末跑了 {f.weekend_km*100:.0f}% 的里程。{wd}</p>'
            '<div class="mid"><div class="clockwrap"><svg viewBox="0 0 200 200" aria-hidden="true">'
            '<circle cx="100" cy="100" r="88" fill="none" '
            'stroke="var(--soft)" stroke-dasharray="2 6"/>'
            f'<g class="ygrid strong"><circle cx="100" cy="100" r="60"/>'
            f'{ticks}</g>'
            '<circle cx="100" cy="100" r="34" fill="var(--surface-2)" '
            'stroke="var(--soft)"/>'
            '<defs><radialGradient id="spokeFill" cx="100" cy="100" r="88" '
            'gradientUnits="userSpaceOnUse">'
            '<stop offset="0.34" stop-color="var(--acc)" stop-opacity=".12"/>'
            '<stop offset="0.62" stop-color="var(--acc)" stop-opacity=".5"/>'
            '<stop offset="1" stop-color="var(--acc)" stop-opacity="1"/>'
            '</radialGradient></defs>'
            f'{spokes}'
            f'<text x="100" y="104" text-anchor="middle" font-size="26" '
            f'font-weight="700" fill="var(--ink)">{peak_h}</text>'
            '<text x="100" y="120" text-anchor="middle" font-size="9" '
            'fill="var(--ink-3)">点</text></svg></div>'
            f'<div class="stat3">'
            f'<div><b>{esc(f.earliest or "-")}</b><small>最早出发</small></div>'
            f'<div><b>{esc(f.latest or "-")}</b><small>最晚出发</small></div>'
            f'<div><b>{f.weekend_km*100:.0f}%</b><small>周末里程</small></div></div></div>'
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
    return ('<div class="halo"></div>'
            '<div class="grow"></div>'
            f'<div class="center" style="margin-top:4px">'
            f'{yearart.badge(p["id"], 96)}'
            f'<div><div class="kwbig">{esc(p["label"])}</div></div></div>'
            f'<div class="kwev">{esc(p["evidence"])}</div>'
            f'<div class="chips">{chips}</div>'
            f'<div class="stat3">'
            f'<div><b>{(f.longest or {}).get("km", 0)}</b><small>最长一次 km</small></div>'
            f'<div><b>{wk:.0f}</b><small>周均 km</small></div>'
            f'<div><b>{active:.0f}%</b><small>出勤率</small></div></div>'
            '<div class="grow"></div>'
            '<div class="note">关键词均来自全年真实训练数据。</div>')


def _mem_line(f) -> str:
    """总成绩单上的「这一年的建议」：全年建议条数、采纳/没用、最常听到的一句。

    无记录（decisions=0）整块不出现——年报不硬塞空块；数据来自
    `memory.period_summary`，和周复盘 / 周报卡同一条链。
    """
    m = getattr(f, "memory", None) or {}
    n = int(m.get("decisions") or 0)
    if n <= 0:
        return ""
    bits = [f"今年你收到 <b>{n}</b> 条建议"]
    rated = int(m.get("adopted") or 0) + int(m.get("useless") or 0)
    if rated:
        bits.append(f"采纳 <b>{int(m.get('adopted') or 0)}</b> · 没用 "
                    f"{int(m.get('useless') or 0)}")
        if m.get("adoption_rate") is not None:
            bits.append(f"采纳率 <b>{float(m['adoption_rate']):.0f}%</b>")
    out = '<div class="yr-mem">' + " · ".join(bits)
    top = str(m.get("top_headline") or "").strip()
    if top:
        out += f'<br>最常听到的一句：{esc(top)}'
    return out + '</div>'


def _summary(f, kw, mode) -> str:
    p = kw["primary"]
    return (f'<div class="wm-year">{f.year}</div>'
            f'<div class="big">{_km(f.run_km)}<span class="u">km</span></div>'
            f'<p class="lead">{f.runs} 次 · {f.hours:.0f} 小时 · '
            f'+{f.ascent:,.0f} m<br>你的 {f.year} 年，是这样跑完的。</p>'
            f'<div class="chips"><span>{esc(p["label"])}</span>'
            f'<span>{f.long25} 次 ≥25 km</span>'
            f'<span>{f.active_days} 天在动</span></div>'
            + _mem_line(f)
            + '<div style="margin-top:10px">'
            f'<div class="row"><b>{f.run_km/max(1,f.runs):.1f} km</b>'
            '<span>平均每次</span></div>'
            f'<div class="row"><b>{(f.longest or {}).get("km", 0)} km</b>'
            '<span>单次最长</span></div></div>'
            '<div class="grow"></div>'
            f'<div class="note yr-note">{f.year + 1}，继续跑。</div>'
            f'<div class="yr-slot end">{yearart.runner(2)}</div>')


def _screens(f, kw, mode="story"):
    """返回 12 屏 (idx, kicker, inner) 列表。一屏一个主角。"""
    return [
        (0, f"ROUTE · {f.year}", _cover(f, mode)),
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
    """整份故事（12 屏）。`force` 只给本地测试：无视解锁/关闭时间。"""
    st = status(year, today)
    if st == "closed" and not force:
        return _shell(
            '<div style="padding:40px 24px;max-width:420px;margin:0 auto">'
            f'<div class="kick">ROUTE · {year}</div>'
            '<div style="font-size:28px;font-weight:700;margin:10px 0">年报已收官</div>'
            f'<p class="lead">{year} 年度报告开放至 1 月 20 日，已经结束了。'
            '明年的回顾，12 月 20 日再见。</p></div>',
            f"{year} 年报", cls="")
    if st == "locked" and not force:
        return _shell(
            '<div style="padding:40px 24px;max-width:420px;margin:0 auto">'
            f'<div class="kick">ROUTE · {year}</div>'
            '<div style="font-size:28px;font-weight:700;margin:10px 0">年报还没到时间</div>'
            '<p class="lead">12 月 20 日开放预览版，1 月 1 日解锁完整版，1 月 20 日收官。</p></div>',
            f"{year} 年报", cls="")
    rep = yearreport.build(store, year, today)
    if not rep.get("ok"):
        return _shell(
            '<div style="padding:40px 24px;max-width:420px;margin:0 auto">'
            f'<p class="lead">{esc(rep.get("error"))}</p></div>',
            f"{year} 年报", cls="")
    f, kw = rep["facts"], rep["keywords"]
    obj = yearreport.Facts(**f)
    obj.preview = (st == "preview") or (force and st in ("locked", "closed"))
    body = "".join(_slot(_scr(i, k, inner, "story", True, obj.year), "story")
                   for i, k, inner in _screens(obj, kw, "story"))
    cls = "wrapdeck" if all_screens else "deck"
    return _shell(body, f"{year} 年报", cls=cls, year=obj.year)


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
            screen = _scr(i, k, inner, "share", False, obj.year)
            return (
                '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
                f'<title>{year} 年报 · {idx}</title><style>{CSS}'
                + (_ark_year() if _ark_on() else '')
                + 'html,body{margin:0;background:#070B12;width:1080px;height:1350px;'
                'overflow:hidden}.card{width:1080px;height:1350px;overflow:hidden}'
                '.card .frame{position:absolute;left:0;top:0;transform:scale(3);'
                'transform-origin:top left}'
                '</style></head><body><div class="card" data-gc-canvas>'
                '<div class="frame">'
                + screen + '</div></div>' + _EXPORT_PROBE + '</body></html>')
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

# -*- coding: utf-8 -*-
"""圣诞主题 POC：不改产线代码，只把装饰层叠在真实页面上看效果。

跑法：
    PYTHONPATH=. python preview/xmas/poc.py

产物在 preview/xmas/out/ 下。等方案确认后，这些注入点会搬进
ui.page() 与 theme.py，那时 POC 就可以删掉。
"""
from __future__ import annotations

import pathlib
import subprocess

from garmin_cn import ui
from garmin_cn.card import _find_browser

OUT = pathlib.Path(__file__).resolve().parent / "out"

# ---------------------------------------------------------------- 调色板
XMAS_CSS = """
:root{
  --bg:#0E0A0C; --surface:#1A1013; --surface-2:#241417; --surface-3:#2E1A1C;
  --line:rgba(255,236,226,.09); --line-strong:rgba(255,236,226,.16);
  --line-brand:rgba(200,40,60,.34);
  --ink:#FFF1E8; --ink-2:#D9BFB4; --ink-3:#A0867C; --ink-inv:#1A1013;
  --brand:#C8283C; --brand-soft:rgba(200,40,60,.16); --brand-ink:#F2839A;
  --cyan:#E8B44A; --cyan-soft:rgba(232,180,74,.14);
  --ok:#4FB07A; --ok-soft:rgba(79,176,122,.12);
  --warn:#E8B44A; --warn-soft:rgba(232,180,74,.12);
  --bad:#E8544F; --bad-soft:rgba(232,84,79,.12);
  --blue:#7FA6D9; --blue-soft:rgba(127,166,217,.12);
  --e1:0 1px 0 rgba(255,236,226,.04), 0 8px 22px -14px rgba(0,0,0,.95);
  --e2:0 0 0 1px rgba(200,40,60,.28), 0 22px 48px -30px rgba(200,40,60,.55);
}

/* ---- 背景：三层雪花 + 顶部松枝剪影 + 底部雪坡 ---- */
.xm-bg{position:fixed;inset:0;z-index:0;pointer-events:none;overflow:hidden}
.xm-bg .snow{position:absolute;inset:-10% 0 0;opacity:.55}
.xm-bg .snow i{position:absolute;top:-8px;width:4px;height:4px;border-radius:50%;
  background:#FFF6EE;box-shadow:0 0 8px rgba(255,246,238,.9);
  animation:xm-fall linear infinite}
.xm-bg .snow.b i{width:3px;height:3px;opacity:.75;animation-duration:26s}
.xm-bg .snow.c i{width:5px;height:5px;opacity:.35;filter:blur(1px);
  animation-duration:34s}
@keyframes xm-fall{
  from{transform:translate3d(0,-10vh,0)}
  to{transform:translate3d(14px,110vh,0)}
}
@media (prefers-reduced-motion: reduce){.xm-bg .snow i{animation:none;opacity:.18}}

.xm-bg .glow{position:absolute;left:-20%;right:-20%;top:-30%;height:60%;
  background:radial-gradient(60% 50% at 50% 40%,rgba(200,40,60,.22),transparent 70%)}
.xm-bg .pine{position:absolute;left:-6%;top:-2%;width:220px;opacity:.5}
.xm-bg .pine.r{left:auto;right:-6%;transform:scaleX(-1)}
.xm-bg .drift{position:absolute;left:-8%;right:-8%;bottom:-30px;height:150px;
  background:radial-gradient(60% 100% at 20% 100%,#F6EDE6 0 60%,transparent 62%),
             radial-gradient(70% 100% at 78% 100%,#EFE4DC 0 58%,transparent 60%);
  opacity:.10}

/* ---- 装饰贴图：绝对定位，不进布局 ---- */
.xm-orn{position:fixed;inset:0;z-index:5;pointer-events:none}
.xm-orn svg{position:absolute;filter:drop-shadow(0 6px 10px rgba(0,0,0,.45))}
.xm-orn .cane{right:2px;top:96px;width:88px;transform:rotate(14deg)}
.xm-orn .bell{left:-4px;top:58px;width:64px;transform:rotate(-16deg)}
.xm-orn .gift{right:10px;bottom:92px;width:78px;transform:rotate(-7deg)}
.xm-orn .star{left:30px;bottom:150px;width:44px;opacity:.85}
.xm-orn .sprig{right:-6px;top:6px;width:96px;opacity:.85;transform:scaleX(-1)}

.app{position:relative;z-index:2}
/* 硬编码的图形色（SVG 里的渐变/折线）在主题体系外，这里补上——
   这正是新架构要解决的：图形也必须走 token。 */
#rc-ring stop:first-child{stop-color:#F2839A}
#rc-ring stop:last-child{stop-color:#C8283C}
svg polyline[stroke="#5EA0FF"]{stroke:#E8B44A}
.rc-ring circle[stroke="rgba(96,165,250,.14)"]{stroke:rgba(200,40,60,.18)}
body{background:var(--bg)}
"""


def _snow(n: int, cls: str = "") -> str:
    """雪花：位置用确定性序列，每次出图一样（也省得随机挡字）。"""
    parts = []
    for i in range(n):
        left = (i * 37 + 11) % 100
        delay = (i * 1.7) % 20
        dur = 18 + (i * 3) % 14
        size = 1 + (i % 3)
        parts.append(
            f'<i style="left:{left}%;animation-delay:-{delay:.1f}s;'
            f'animation-duration:{dur}s;width:{size}px;height:{size}px"></i>')
    return f'<div class="snow {cls}">' + "".join(parts) + "</div>"


# ---------------------------------------------------------------- 贴图
def _pine() -> str:
    """松枝剪影：三层针叶 + 主干，不规则边缘。"""
    return ('<svg class="pine" viewBox="0 0 220 160" fill="none">'
            '<path d="M18 8C46 26 62 48 70 74c-14-6-27-9-41-8 10-8 18-18 22-30'
            '-12 10-27 15-44 15 9 7 15 17 18 29-8-3-17-4-26-3" '
            'fill="#1C3A28" opacity=".85"/>'
            '<path d="M70 74c14 10 22 26 24 44-9-8-19-13-31-15 6 8 10 18 11 29'
            '-7-9-16-16-26-20" fill="#16301F" opacity=".8"/>'
            '</svg>')


def _cane() -> str:
    """拐杖糖：弯钩 + 斜条纹（pattern 与轨迹同一套定义）。"""
    return ('<svg class="cane" viewBox="0 0 96 150" fill="none">'
            '<defs><pattern id="canep" width="12" height="12" '
            'patternUnits="userSpaceOnUse" patternTransform="rotate(28)">'
            '<rect width="12" height="12" fill="#C8283C"/>'
            '<rect width="6" height="12" fill="#FFF6EE"/></pattern></defs>'
            '<path d="M66 138V52a26 26 0 0 1 52 0v6" stroke="url(#canep)" '
            'stroke-width="17" stroke-linecap="round" '
            'transform="translate(-38,-7)"/>'
            '<path d="M66 138V52a26 26 0 0 1 52 0v6" stroke="#FFE9DA" '
            'stroke-width="1.2" stroke-linecap="round" opacity=".45" '
            'transform="translate(-38,-7)"/>'
            '</svg>')


def _bell() -> str:
    return ('<svg class="bell" viewBox="0 0 78 82" fill="none">'
            '<path d="M39 8c3 0 5 2 5 5v3c11 3 18 13 18 25v14l7 9H9l7-9V41'
            'c0-12 7-22 18-25v-3c0-3 2-5 5-5z" fill="#E8B44A" opacity=".92"/>'
            '<path d="M39 8c3 0 5 2 5 5v3c11 3 18 13 18 25v14l7 9H9l7-9V41'
            'c0-12 7-22 18-25v-3c0-3 2-5 5-5z" stroke="#8C5A1E" '
            'stroke-width="1.6" opacity=".7"/>'
            '<circle cx="39" cy="70" r="5" fill="#C8283C"/>'
            '<path d="M30 26c-4 5-6 11-6 17" stroke="#FFF1C9" stroke-width="2.2" '
            'stroke-linecap="round" opacity=".75"/>'
            '</svg>')


def _gift() -> str:
    return ('<svg class="gift" viewBox="0 0 92 88" fill="none">'
            '<rect x="10" y="34" width="72" height="48" rx="5" fill="#C8283C"/>'
            '<rect x="6" y="24" width="80" height="16" rx="4" fill="#A81F31"/>'
            '<rect x="38" y="24" width="16" height="58" fill="#E8B44A"/>'
            '<path d="M46 24c-10 0-18-5-18-11s8-9 12-5c4 4 6 10 6 16z" '
            'fill="#E8B44A"/>'
            '<path d="M46 24c10 0 18-5 18-11s-8-9-12-5c-4 4-6 10-6 16z" '
            'fill="#F0C460"/>'
            '<path d="M38 24h16v58" stroke="#B8862F" stroke-width="1.2" '
            'opacity=".5"/>'
            '</svg>')


def _star() -> str:
    return ('<svg class="star" viewBox="0 0 52 52" fill="none">'
            '<path d="M26 4l6.2 13.4 14.8 1.6-11 9.8 3 14.6L26 36.6 13 43.4'
            'l3-14.6-11-9.8 14.8-1.6z" fill="#E8B44A"/>'
            '<path d="M26 11l4 8.6 9.5 1-7 6.3 1.9 9.4L26 32l-8.4 4.3 1.9-9.4'
            '-7-6.3 9.5-1z" fill="#FFF1C9" opacity=".55"/>'
            '</svg>')


def _sprig() -> str:
    """左上角松针 + 红果。"""
    return ('<svg class="sprig" viewBox="0 0 110 96" fill="none">'
            '<path d="M2 6C24 20 40 38 50 60" stroke="#2C5B3D" stroke-width="3"/>'
            '<path d="M14 18c8-4 14-10 16-18M24 30c9-3 16-9 19-18M34 44c10-2 18-8 22-17'
            'M44 58c9 0 17-4 22-12" stroke="#2C5B3D" stroke-width="2.4" '
            'stroke-linecap="round"/>'
            '<circle cx="20" cy="46" r="5.5" fill="#C8283C"/>'
            '<circle cx="40" cy="66" r="4.5" fill="#C8283C"/>'
            '<circle cx="17" cy="43" r="1.8" fill="#FFE0D0" opacity=".7"/>'
            '</svg>')


def inject(html: str) -> str:
    """把装饰层塞进页面：样式进 </style> 前的最后一个 style，节点进 <body> 后。"""
    orn = ('<div class="xm-bg"><div class="glow"></div>'
           + _pine() + _pine().replace('class="pine"', 'class="pine r"')
           + _snow(60) + _snow(36, "b") + _snow(22, "c")
           + '<div class="drift"></div></div>'
           '<div class="xm-orn">' + _sprig() + _cane() + _bell() + _gift() + _star()
           + '</div>')
    html = html.replace("</head>", f"<style>{XMAS_CSS}</style></head>", 1)
    html = html.replace("<body>", "<body>" + orn, 1)
    return html


def shoot(html_path: pathlib.Path, png: pathlib.Path, w: int, h: int) -> None:
    subprocess.run([_find_browser(), "--headless=new", "--disable-gpu",
                    "--hide-scrollbars", "--force-device-scale-factor=2",
                    f"--window-size={w},{h}", f"--screenshot={png}",
                    html_path.resolve().as_uri()],
                   capture_output=True, timeout=180)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    pages = {"home": ui.home_page()}
    for name, html in pages.items():
        p = OUT / f"{name}.html"
        p.write_text(inject(html), encoding="utf-8")
        png = OUT / f"{name}.png"
        shoot(p, png, 500, 1000)
        print(name, png.stat().st_size)


if __name__ == "__main__":
    main()

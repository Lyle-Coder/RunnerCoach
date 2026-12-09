# -*- coding: utf-8 -*-
"""圣诞主题导出图 POC：活动图（拐杖糖轨迹）与月报。

只做两件事：把轨迹换成拐杖糖、把配色压到圣诞调、角落挂贴图。
产物 preview/xmas/out/{act,monthly}.png
"""
from __future__ import annotations

import pathlib
import re
import subprocess

from garmin_cn import appapi as A
from garmin_cn.card import _find_browser

OUT = pathlib.Path(__file__).resolve().parent / "out"

CSS = """
html,body{background:#0E0A0C!important;color:#FFF1E8}
.page{background-color:#0E0A0C!important;background-image:none!important}
.card{background:#1A1013!important;border-color:rgba(255,236,226,.09)!important}
.hn,.hn small{color:#FFF1E8}
.eb{color:#A0867C}
.pct{color:#F2839A!important}
.foot{color:#A0867C}
/* 月报：跑量柱红、爬升柱金、状态线金/红 */
.grp i.km{background:#5C1A22}
.grp i.as{background:#5A4520}
.grp.on i.km{background:#C8283C;box-shadow:0 0 16px -4px rgba(200,40,60,.7)}
.grp.on i.as{background:#E8B44A}
.spark polyline{stroke:#E8B44A}
/* 月历格子的轨迹：单色红（格子小，拐杖糖的条纹会糊成粉） */
.cd svg path{stroke:#C8283C}
.cd .p-long path{stroke:#E8B44A}
"""


def _orn() -> str:
    """角落贴图：导出图用绝对定位，压在卡片外的留白里。"""
    return ('<div style="position:absolute;inset:0;pointer-events:none;z-index:9">'
            '<svg style="position:absolute;right:-26px;top:2px;width:112px;'
            'transform:rotate(12deg);opacity:.95" viewBox="0 0 96 150" fill="none">'
            '<defs><pattern id="cp" width="12" height="12" '
            'patternUnits="userSpaceOnUse" patternTransform="rotate(28)">'
            '<rect width="12" height="12" fill="#C8283C"/>'
            '<rect width="6" height="12" fill="#FFF6EE"/></pattern></defs>'
            '<path d="M28 131V45a26 26 0 0 1 52 0v6" stroke="url(#cp)" '
            'stroke-width="17" stroke-linecap="round"/></svg>'
            '<svg style="position:absolute;left:-30px;bottom:-10px;width:88px;'
            'transform:rotate(-8deg)" viewBox="0 0 92 88" fill="none">'
            '<rect x="10" y="34" width="72" height="48" rx="5" fill="#C8283C"/>'
            '<rect x="6" y="24" width="80" height="16" rx="4" fill="#A81F31"/>'
            '<rect x="38" y="24" width="16" height="58" fill="#E8B44A"/>'
            '<path d="M46 24c-10 0-18-5-18-11s8-9 12-5c4 4 6 10 6 16z" '
            'fill="#E8B44A"/><path d="M46 24c10 0 18-5 18-11s-8-9-12-5c-4 4-6 10'
            '-6 16z" fill="#F0C460"/></svg>'
            '<svg style="position:absolute;right:20px;bottom:6px;width:40px;opacity:.85" '
            'viewBox="0 0 52 52" fill="none"><path d="M26 4l6.2 13.4 14.8 1.6'
            '-11 9.8 3 14.6L26 36.6 13 43.4l3-14.6-11-9.8 14.8-1.6z" '
            'fill="#E8B44A"/></svg>'
            '</div>')


def _inject(html: str) -> str:
    html = html.replace("</head>", f"<style>{CSS}</style></head>", 1)
    # .page 是相对定位容器，贴图挂它上面
    html = html.replace('<div class="page">', '<div class="page">' + _orn(), 1)
    return html


def candy(html: str) -> str:
    """拐杖糖轨迹：红线打底 + 白虚线沿路径覆盖。

    属性顺序不固定（底图版带 clip-path、纯轨迹版没有），所以先整段抓
    `<path …>` 标签，再从标签里取 d，不能假设 stroke 在 d 后面。
    """
    tags = re.findall(r'<path\b[^>]*stroke="url\(#mtrk\)"[^>]*>', html)
    if not tags:
        return html
    out = html
    for tag in tags:
        d = re.search(r'd="([^"]+)"', tag)
        if not d:
            continue
        red = tag.replace('stroke="url(#mtrk)"', 'stroke="#C8283C"')
        white = (f'<path d="{d.group(1)}" fill="none" stroke="#FFF6EE" '
                 f'stroke-width="4.6" stroke-linecap="round" '
                 f'stroke-linejoin="round" stroke-dasharray="9 9"/>')
        out = out.replace(tag, red + white, 1)
    return out


def shoot(html_path: pathlib.Path, png: pathlib.Path, w: int, h: int) -> None:
    subprocess.run([_find_browser(), "--headless=new", "--disable-gpu",
                    "--hide-scrollbars", "--force-device-scale-factor=1",
                    f"--window-size={w},{h}", f"--screenshot={png}",
                    html_path.resolve().as_uri()],
                   capture_output=True, timeout=180)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    act = pathlib.Path(A.act_card_html("669182478")["html"]).read_text(encoding="utf-8")
    act = _inject(candy(act))
    p = OUT / "act.html"
    p.write_text(act, encoding="utf-8")
    shoot(p, OUT / "act.png", 1080, 1920)
    print("act", (OUT / "act.png").stat().st_size)

    mon = pathlib.Path(A.monthly_html("2026-11")["html"]).read_text(encoding="utf-8")
    mon = _inject(mon)
    p2 = OUT / "monthly.html"
    p2.write_text(mon, encoding="utf-8")
    shoot(p2, OUT / "monthly.png", 1080, 1350)
    print("monthly", (OUT / "monthly.png").stat().st_size)


if __name__ == "__main__":
    main()

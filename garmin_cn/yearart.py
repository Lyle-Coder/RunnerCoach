# -*- coding: utf-8 -*-
"""年报关键词徽章（唯一出处）。

为什么不是每个关键词手写一份 SVG
--------------------------------
11 个徽章必须「放一起像一套」：外环半径、母题区域、线宽、右下锚点必须完全
一致。所以只在这里定义一次骨架，母题只提供 56×56 区域内的路径。改线宽或
锚点位置只改这一处，`selftest` 会检查每个关键词都有母题。

颜色用 CSS 变量（`var(--warn)` 等），不写死十六进制——分享卡由浏览器渲染，
token 在页面里已经定义好；换成 PNG 时也走同一份 CSS。
"""
from __future__ import annotations

from . import yearreport

# 关键词 → 颜色 token。与 `docs/年报美术与动效规约.md` §9 一致。
ACCENT = {
    "first_marathon": "var(--warn)",
    "return": "var(--ok)",
    "mountain": "var(--warn)",
    "long": "var(--cyan)",
    "speed": "var(--bad)",
    "frequent": "var(--ok)",
    "weekend": "var(--brand-ink)",
    "night": "var(--blue)",
    "morning": "var(--warn)",
    "steady": "var(--brand-ink)",
    "start": "var(--ink-3)",
}

# 母题：全部画在 96×96 画布、中心 56×56 区域内（20–76），线宽 1.8，圆头。
MOTIF = {
    "first_marathon": (
        '<circle cx="48" cy="44" r="13"/>'
        '<path d="M40 55l-5 15 13-7 13 7-5-15"/>'),
    "return": (
        '<path d="M64 34a20 20 0 11-7-4"/><path d="M64 26v9h-9"/>'),
    "mountain": (
        '<path d="M20 68l16-26 12 14 12-20 16 32"/>'
        '<path d="M34 68h28" opacity=".5"/>'),
    "long": (
        '<path d="M20 62h56"/>'
        '<path d="M24 62c8-13 18-20 32-24" opacity=".55"/>'
        '<circle cx="60" cy="37" r="3" fill="currentColor" stroke="none"/>'),
    "speed": (
        '<path d="M26 34h18"/><path d="M24 48h28"/><path d="M28 62h16"/>'
        '<circle cx="66" cy="48" r="3" fill="currentColor" stroke="none"/>'),
    "frequent": (
        '<g stroke="none">'
        '<rect x="24" y="30" width="10" height="10" fill="currentColor"/>'
        '<rect x="38" y="30" width="10" height="10" fill="currentColor" opacity=".55"/>'
        '<rect x="52" y="30" width="10" height="10" fill="none" stroke="currentColor"/>'
        '<rect x="24" y="44" width="10" height="10" fill="currentColor" opacity=".8"/>'
        '<rect x="38" y="44" width="10" height="10" fill="currentColor"/>'
        '<rect x="52" y="44" width="10" height="10" fill="currentColor" opacity=".35"/>'
        '<rect x="24" y="58" width="10" height="10" fill="none" stroke="currentColor"/>'
        '<rect x="38" y="58" width="10" height="10" fill="currentColor" opacity=".7"/>'
        '<rect x="52" y="58" width="10" height="10" fill="currentColor"/>'
        '</g>'),
    "weekend": (
        '<rect x="22" y="38" width="22" height="22" rx="3"/>'
        '<rect x="50" y="30" width="22" height="22" rx="3" opacity=".55"/>'),
    "night": (
        '<path d="M56 34a15 15 0 100 28 12 12 0 010-28z"/>'
        '<path d="M32 38h6M28 50h5"/>'),
    "morning": (
        '<path d="M26 60h44"/><path d="M36 60a12 12 0 0124 0"/>'
        '<path d="M48 38v-6M30 44l-4-4M66 44l4-4"/>'),
    "steady": (
        '<path d="M20 52h12l5-10 6 20 6-14 5 4h22"/>'),
    "start": (
        '<path d="M26 62h44" opacity=".5"/>'
        '<circle cx="40" cy="50" r="4" fill="currentColor" stroke="none"/>'),
}


def badge(kid: str, size: int = 96, cls: str = "") -> str:
    """返回一枚徽章的 inline SVG。未知 id 退回 `start`，不抛异常。"""
    kid = kid if kid in MOTIF else "start"
    color = ACCENT.get(kid, "var(--ink-3)")
    label = yearreport.KW.get(kid, {}).get("label", "起步年")
    return (
        f'<svg class="yw-badge {cls}" data-kw="{kid}" viewBox="0 0 96 96" '
        f'width="{size}" height="{size}" role="img" aria-label="{label}" '
        f'style="color:{color}">'
        '<circle cx="48" cy="48" r="44" fill="none" '
        'stroke="rgba(255,255,255,.12)" stroke-width="1"/>'
        '<g fill="none" stroke="currentColor" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round">'
        f'{MOTIF[kid]}</g>'
        f'<circle cx="72" cy="72" r="2.5" fill="{color}"/>'
        '</svg>')


# ---------------------------------------------------------------------------
# 像素跑者（规约 §5）：唯一一套 36×38 网格形象，只出现在封面右下与结尾左侧。
# 两帧是「一次性跨步」的首尾姿势，不是循环动画；坐标永远是 36×38 绝对值，
# 放大只改 width/height（2× / 5×），不按倍数重算装备偏移。
# ---------------------------------------------------------------------------
RUNNER_W, RUNNER_H = 36, 38
RUNNER_COLOR = {"B": "var(--brand-ink)",     # 躯干 / 装备
               "S": "var(--warn)",           # 皮肤（低饱和：靠 fill-opacity 压）
               "K": "var(--ok)"}             # 鞋
RUNNER_A = (
    "....................................",
    "....................................",
    "....................................",
    ".....................BBBBBB.........",
    "....................BBBBBBB.........",
    "....................BBSSSSS.........",
    "....................BBSSSSS.........",
    "....................BBSSSSS.........",
    "......................SSSSS.........",
    "......................SSSSS.........",
    "............SS.........SSS..........",
    "............SSSSS......SS...........",
    "..............SSS....BBBBBB.........",
    ".................BBB.BBBBBBB........",
    ".................BBBBBBBBBBB........",
    "....................BBBBBB.SSS......",
    "...................BBBBBB..SSSS.....",
    "...................BBBBBB....SS.....",
    "..................BBBBBB............",
    "..................BBBBB.............",
    ".................BBBBB..............",
    ".................BBBBB..............",
    "................BBBBB...............",
    "...............BBBBBB...............",
    "..............BBB..BBB..............",
    ".............BBB....BBB.............",
    "............BBB......BBB............",
    "...........BBB........BBB...........",
    "........KKKKKK.........BBB..........",
    "........KKKKKK..........BBB.........",
    ".........................KKKKKK.....",
    ".........................KKKKKK.....",
    "....................................",
    "....................................",
    "....................................",
    "....................................",
    "....................................",
    "....................................",
)
RUNNER_B = (
    "....................................",
    "....................................",
    "....................................",
    ".....................BBBBBB.........",
    "....................BBBBBBB.........",
    "....................BBSSSSS.........",
    "....................BBSSSSS.........",
    "....................BBSSSSS.........",
    "......................SSSSS.........",
    "......................SSSSS.........",
    ".......................SSS...SS.....",
    ".......................SS..SSSS.....",
    ".....................BBBBBBSSS......",
    ".....................BBBBBBB........",
    ".................BBBBBBBBB..........",
    ".................BBBBBBBBB..........",
    "..............SSS..BBBBBB...........",
    "............SSSSS..BBBBBB...........",
    "............SS....BBBBBB............",
    "..................BBBBB.............",
    ".................BBBBB..............",
    ".................BBBBB..............",
    "................BBBBB...............",
    "...............BBBBBB...............",
    "................BBBB................",
    "................BBBB................",
    "...............BBBBBB...............",
    "..............BBB..BBB..............",
    ".............BBB....BBB.............",
    "........KKKKKKB......KKKKKK.........",
    "........KKKKKK.......KKKKKK.........",
    "....................................",
    "....................................",
    "....................................",
    "....................................",
    "....................................",
    "....................................",
    "....................................",
)


def _runner_rects(frame) -> str:
    """把字符网格按行合并成同色水平段，控制单屏 DOM 节点数。"""
    out = []
    for y, row in enumerate(frame):
        row = row.ljust(RUNNER_W, ".")[:RUNNER_W]
        x = 0
        while x < RUNNER_W:
            c = row[x]
            if c == "." or c not in RUNNER_COLOR:
                x += 1
                continue
            x2 = x + 1
            while x2 < RUNNER_W and row[x2] == c:
                x2 += 1
            op = ' fill-opacity=".78"' if c == "S" else ""
            out.append(f'<rect x="{x}" y="{y}" width="{x2 - x}" height="1" '
                       f'fill="{RUNNER_COLOR[c]}"{op}/>')
            x = x2
    # 一条 rect 一行：别把生成数据压成超长单行（上下文闸门 / 写盘守卫）
    return "\n".join(out)


def runner(scale: int = 2, cls: str = "") -> str:
    """inline SVG 像素跑者；`.yr-f1`/`.yr-f2` 供一次性跨步动效切换。"""
    s = max(1, int(scale))
    return (f'<svg class="yr-run {cls}" viewBox="0 0 36 38" '
            f'width="{RUNNER_W * s}" height="{RUNNER_H * s}" '
            'shape-rendering="crispEdges" aria-hidden="true">'
            f'<g class="yr-f1">{_runner_rects(RUNNER_A)}</g>'
            f'<g class="yr-f2">{_runner_rects(RUNNER_B)}</g></svg>')

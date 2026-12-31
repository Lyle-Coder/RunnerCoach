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
# 像素跑者（规约 §5）：唯一一套形象。2026-12-28 按用户定妆照换装：紫蓝无袖背心
# + 白色号码布 + 黑短裤 + 白鞋红纹 + 蓝墨镜 + 黑色棒球帽反戴（沿用旧图 36×43 骨架与
# 奔跑姿势，只重上色+叠细节；生成脚本 tmp/yearcard/make_runner.py，可按账号再换）。
# 72×86 调色板小图（19 色，约 0.7 KB），data URI 内联，不发子资源请求（省流代理
# 会掐图片请求，见 MEMORY.md）。只出现在封面右下、结尾左侧与一图流右上角。
# 动效是单帧一次性入场（420ms 位移淡入），不循环、不切帧。
# ---------------------------------------------------------------------------
RUNNER_PNG = (
    "iVBORw0KGgoAAAANSUhEUgAAAEgAAABWCAMAAABb7yCeAAADAFBMVEUAAAAhK0NKXIbQjWrytIwu0PTW+v8R"
    "kMhqVej4x6RGNL+NfPb3+f0bIjPEzeD29/sjLUg6SnK4Ni/9/f7yUEoAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABP5GMqAAAAAXRS"
    "TlMAQObYZgAAAapJREFUeNrt1+12wiAMBuBWmFbASrfd/7XOkKV8iBNLCv7Ye44eq+1jwdDUYSjK+JuhNkzQ"
    "OB4OwOBzX4gOxvSGQgIjRG8opYSQsicUFqOUHy7HY2VVs0BAyVtOJ6CkfAdoGIQLcJXLlgGaXKQU4nzuC8Gh"
    "Sk1rYHuaNpwJCyTXKKXX4DvhXq0gGURH6QMhAOUHEwwUTXkIFZQnKySEXxpKGTNNxmhtDByudbhk2kPKBYbl"
    "gxDs1Q/C6QYECpRKw++1P+S3CKJhYUmki2VPKD3lFMIyfDosZiiebLMGf3osxcIrEQMU7wY/ujGXCz6wFF/q"
    "XwwQUHErgkEh1QtKm6Of7IqOvwGa5+s1f4tlXZbF2pYQMDmIEEwBxQjlKLtmWdMGIgbbYg4Ksf0hYlLI3qU1"
    "NM/+9gE4KsUYsvbhRZ8N+nQJXyN1D0H+uJnZBcItEQQO9lNPzShLsUH5y79P7o9NWyimcp9uOqcqiLBHn/xD"
    "z7/ihaJsAhX9oWkMEfVO0NctMDhsqdg6+kK0sKFlYOsovHtqAiHTH/pOsrkAdoIqSpINomY6cCSGfgA/60E1"
    "kHoXdwAAAABJRU5ErkJggg=="
)


def runner(scale: int = 2, cls: str = "") -> str:
    """inline data URI 像素跑者；36×43 逻辑网格，放大只改 width/height。

    2026-12-31 起形象改为**按用户定制的「我的跑者」渲染**（`runnerart`）：
    没改过设置的用户，渲染出来的像素与上面的旧定妆照 `RUNNER_PNG` 完全一致；
    在「我的 → 跑者形象」改过配色/帽子的，年报封面、结尾屏与一图流会一起换装。
    """
    from . import runnerart as _RA

    return _RA.runner(scale, cls)

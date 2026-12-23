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
# 像素跑者（规约 §5）：唯一一套形象，AI 生成的像素风 PNG，抠白底后压成
# 调色板小图（72×86，约 1.5 KB），以 data URI 内联，不发子资源请求
# （省流代理会掐图片请求，见 MEMORY.md）。只出现在封面右下与结尾左侧。
# 动效是单帧一次性入场（420ms 位移淡入），不循环、不切帧。
# ---------------------------------------------------------------------------
RUNNER_PNG = (
    "iVBORw0KGgoAAAANSUhEUgAAAEgAAABWCAMAAABb7yCeAAAAwFBMVEX///////79///3+Pa8xM6v"
    "tMqZsdiLseGksM2Mr9+Lr9998LJ38a5+67B07KxqxqBrwZ9+t8VmvJfzrIb0qYPzqIP0p4Lxp4L0"
    "poHxpYHup4WWrdOJrd2Hrd2Hq9uEqdntoX7cknXajG7Xi23UjG3ViWuCmsZ1lsZzk8NyksRxkMJu"
    "kMNvj8JujcBrjL7If2W+dlu+c1i9cle9b1OJf5FmhbS0a1Jff65YdaBQapREWoI/Unw7UXw6TXcs"
    "OFoAAADVTUlPAAAAQHRSTlP/////////////////////////////////////////////////////"
    "//////////////////////////////8AwnuxRAAABINJREFUeNrN11tzqkgQAOA8bMUDqMFw56By"
    "FVExXFaUoOb//6vtZlDRgBInD9uV0kKoLz3XHl6+OsVxv98X+/2h/YmXzlBRFNTQodjM/f1+Ppsd"
    "D4cDBQRGuICPuQ9pFVTQbLEoipk/o4IOhz0GGp/HIwUEg3VyCiroeDwQybIsQaAYNYQOCNm/AMFf"
    "UXguPSToelGoihBFvwKpChWEFECKpGiSILQ1rjukKxpCkkS1aLMosixFU1SZcvVncWJZGkAqLZRm"
    "tq1p2vNQjwT0cRTDzH5+PzpBuhBB49wnIE34d7PxZ/+8QlRJTWezZyAdIf+1Dk39n0GmqZt6CTFM"
    "j8FA6M8f+Pg7uTymC48gGSaxoiPEGixaLMv2TlF7THoEqYqiaARiMR8WPPaE1R6T70MaphPHSTKb"
    "Tg0DEtrtjDKAYs5QHKeqJMt3IVhTegLxdzqdAMQANBmPxyVVgxJNuQ8peppk56tdni+XEwikypQI"
    "lSZJHNd7qQFSIJs6FC6nkBtQhnFpHIHuZ6SkSXq+yvN8vS6dyZhIDIFQ0tT7fVRvWrCE2G5JSuPe"
    "dldBpmler7zGjLILtFyGYQlNy27anSBVewhpSv1qsQrDsIKAms8tS5RFUZQ069ES0bQrKAzXZ2gM"
    "kG2JkixJsmreh0zT826h9aVpHx+wMynK9TONkKw4ditkACTCxO8IuW1NMwCKBLEbhP8vqpVB7OuQ"
    "DD/MounXVxRFjVXy5dvgI5TURo3Mo3JiGwDFHaG4vj5gFi0RmoxhyAz27uZ+CyW3EMakbBfzIyjL"
    "atP6axEsFsHcL3cj5mfQdZRQnhsTamhBILKrUUCfnxsS6/X6QSXtCG3Wm04Qzw8Gg4a7cz8IgqoO"
    "bTYdoDee44bNfRQsoR5BReo9aFwFvXH9ZggyYsri1jWjfn84vGncdrVaoYS7IlZJaN64EzS4yWlD"
    "nAoi0n3o/R3zGQqCa9W3h024zHN4tfL93W7KYP0AiXkADQnkXkMhQgFCE5YU7PacThAMP0Lu9Z72"
    "mft+mRGUbqzevdfXVuid5ANfeBgXbPu8zFYYUCCRykvr3tBdQ6Jgn3KaLxYh9HYF7QBiH0LD4WhE"
    "qp4IFNT0OC5XR7iqFq3vQ1fB19yHqiZ2gkSAoKgnJbRahQQK5hDQ8f5DqL7V2hhpattJFGNK5crY"
    "wvbme44HrRflxlP7Nyh2MNLUcWCTx4zCC+S60HYIuQOEguO4WeY4cZRA48j+sVuHQWABhEwz9O0X"
    "x/U8xDzHtj8+rioMViJRlmW1E+SRAOobhJKstvRRw29wGHNKx264CS9JqtrwGtkO2fQQdhRE8500"
    "hbe27pDXCiXJzyDPsdsyMjWtO9QeaQaQKtJDWWaa8PJADwGVJKr48DDaDZJgpfwClKay/BsQhGXJ"
    "8v8LihMRukmoDh5QgTjuaQh3ZY4rrziM5yCc+q5lcRyPB6I+NxiNnoVsF6A+987zmA411KeHeP6d"
    "60MgM8Jq9jSER5gz9EoNQdN6I4p5VIdGlBD/hq0CpjrpPAuVFs/TLpHq4FmH/gPSqSL3kBrAwwAA"
    "AABJRU5ErkJggg=="
)


def runner(scale: int = 2, cls: str = "") -> str:
    """inline data URI 像素跑者；36×43 逻辑网格，放大只改 width/height。"""
    s = max(1, int(scale))
    return (f'<img class="yr-run {cls}" alt="" aria-hidden="true" '
            f'width="{36 * s}" height="{43 * s}" '
            f'src="data:image/png;base64,{RUNNER_PNG}">')

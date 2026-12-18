# -*- coding: utf-8 -*-
"""导出图的配色：让月报/周报跟着 App 皮肤走。

为什么单独一层，而不是直接用 theme.py
------------------------------------
`theme.py` 是**界面**的 token（CSS 变量），导出图是画在 1080 宽画布上的
独立文档，两边结构不同：界面有 `--surface-2` 这类语义层，导出图里对应的是
「格子底 / 休息格 / 卡片 / 分隔线」这些具体表面。硬套会缺键，也会把界面
的圆角/字号带进来。

这里的做法：把导出图用到的每个颜色起一个键（`bg/cell/line/t1..t16`），
两套皮肤各给一份完整值。`fill_css()` 把 CSS 里的 `%(key)s` 换成对应颜色，
**不碰任何布局**——换肤只换颜色，版式一行不动。

深色是默认，白橙对应 theme.py 里 WHITE_ORANGE 的同一套色相。
"""
from __future__ import annotations

import re

DARK = {
    "bg": "#12161B",
    "cell": "#151C26",
    "cellrun": "#17222E",
    "cellrest": "#121924",
    "pad": "#0E131A",
    "surf": "#19222F",
    "hero": "#1D2836",
    "line": "#1E2836",
    "line2": "#25384C",
    "line3": "#171F2A",
    "line4": "#1A2331",
    "ink": "#EDF1F5",
    "mut": "#8FA4BF",
    "faint": "#7689A2",
    "t1": "#6C7C90",
    "t2": "#5C6B80",
    "t3": "#7A8A9E",
    "t4": "#55647A",
    "t5": "#AFC0D2",
    "t6": "#DCE7F2",
    "t7": "#7E90A6",
    "t8": "#7B8A9E",
    "t9": "#9FB6CC",
    "t10": "#8FA0B4",
    "t11": "#4E5E72",
    "t12": "#5E7188",
    "t13": "#7E8DA1",
    "t14": "#4E5D70",
    "t15": "#CFE0F2",
    "t16": "#A8BCCF",
    "cyan2": "#79CFC4",
    "amber2": "#C39A55",
    "barkm": "#2C5A60",
    "baras": "#5A4A32",
    "blue2": "#9CC6EE",
    "bad2": "#E9979C",
    "bg_act": "#0F1319",
    "s1": "#10161C",
    "s2": "#101A26",
    "s3": "#121E2C",
    "s4": "#142234",
    "s5": "#1C2A38",
    "l1": "#23364A",
    "l2": "#2A4056",
    "l3": "#2A3543",
    "l4": "#2C3B4A",
    "l5": "#3C4956",
    "g1": "#5A6675",
    "g2": "#64707E",
    "g3": "#76838F",
    "g4": "#7C8A99",
    "g5": "#8593A3",
    "g6": "#8FA3B8",
    "g7": "#939FAD",
    "t24": "#DCE6F0",
    "blue3": "#9FD8FF",
    "onink": "#FFFFFF",
    "blue_act": "#3FA9F5",
    "orange": "#E8843A",
    "str": "#C2A8FF",
    "t17": "#C8D6E5",
    "t18": "#D3DBE4",
    "t19": "#A9B8C9",
    "t20": "#9FB0C4",
    "t21": "#7C8FA8",
    "t22": "#76838F",
    "t23": "#3D5470",
    "moon": "#3E4C5E",
    "tm": "#5B8C99",
    "bar2": "#35707A",
    "amber3": "#C9A063",
    # 能力六维固定色相（周报/月报的雷达顶点与六维趋势折线；不随等级变色）
    "ab1": "#4EC4D6", "ab2": "#5B9DFF", "ab3": "#E2A84E",
    "ab4": "#A78BFA", "ab5": "#E86B5F", "ab6": "#6FD08C",
}

# 白橙：底白、字棕、主色橙。灰阶不是简单反相——深色里 16 档灰阶在白底上
# 需要压缩到 5 档才不糊（#4E5D70 这种在白底上几乎看不见）。
WHITE = {
    "bg": "#FFF8F0",
    "cell": "#FFFFFF",
    "cellrun": "#FFF3E6",
    "cellrest": "#FFF8F0",
    "pad": "#F3E7D9",
    "surf": "#FFFFFF",
    "hero": "#FFF1E0",
    "line": "#EADBC8",
    "line2": "#E0C3A4",
    "line3": "#F0E4D5",
    "line4": "#E8D6C1",
    "ink": "#2A2118",
    "mut": "#6B5745",
    "faint": "#9C8772",
    "t1": "#7A6A58",
    "t2": "#8A7764",
    "t3": "#6B5745",
    "t4": "#9C8772",
    "t5": "#4A3B2C",
    "t6": "#2A2118",
    "t7": "#7A6A58",
    "t8": "#8A7764",
    "t9": "#5C4A38",
    "t10": "#7A6A58",
    "t11": "#A08B76",
    "t12": "#8A7764",
    "t13": "#7A6A58",
    "t14": "#A08B76",
    "t15": "#3A2C1E",
    "t16": "#4A3B2C",
    "cyan2": "#C2410C",
    "amber2": "#B45309",
    "barkm": "#FDBA74",
    "baras": "#FCD34D",
    "blue2": "#1D4ED8",
    "bad2": "#B91C1C",
    "bg_act": "#FFF8F0",
    "s1": "#FFFFFF",
    "s2": "#FFFCF7",
    "s3": "#FFF8F0",
    "s4": "#FFF3E6",
    "s5": "#FFEFDF",
    "l1": "#E8D5BF",
    "l2": "#DFC7AC",
    "l3": "#EADBC8",
    "l4": "#E4CFB4",
    "l5": "#D8BC9C",
    "g1": "#8A7764",
    "g2": "#7A6A58",
    "g3": "#9C8772",
    "g4": "#8A7764",
    "g5": "#7A6A58",
    "g6": "#6B5745",
    "g7": "#7A6A58",
    "t24": "#2A2118",
    "blue3": "#1D4ED8",
    "onink": "#2A2118",
    "blue_act": "#1D4ED8",
    "orange": "#C2410C",
    "str": "#7C3AED",
    "t17": "#2A2118",
    "t18": "#2A2118",
    "t19": "#4A3B2C",
    "t20": "#4A3B2C",
    "t21": "#6B5745",
    "t22": "#8A7764",
    "t23": "#9C8772",
    "moon": "#B9A48C",
    "tm": "#9C8772",
    "bar2": "#F97316",
    "amber3": "#B45309",
    "ab1": "#0E7490", "ab2": "#2563EB", "ab3": "#B45309",
    "ab4": "#6D4AE0", "ab5": "#C0392B", "ab6": "#15803D",
}

# 强调色：两套皮肤的主色不同，但语义不变（跑量青 / 爬升琥珀 / 速度蓝 / 心率红）
ACCENT = {
    "dark": {"tr": "#5CE1D0", "ok": "#4FD6A6", "am": "#D6A75A",
             "blue": "#5FA8E0", "bad": "#E06A5F"},
    "white": {"tr": "#C2410C", "ok": "#12805C", "am": "#B45309",
              "blue": "#1D4ED8", "bad": "#B91C1C"},
}


def _rgb(h: str) -> tuple[int, int, int]:
    h = str(h or "").lstrip("#")
    if len(h) != 6:
        return (0, 0, 0)
    try:
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except ValueError:
        return (0, 0, 0)


def _hex(r: int, g: int, b: int) -> str:
    return f"#{max(0, min(255, r)):02X}{max(0, min(255, g)):02X}{max(0, min(255, b)):02X}"


def _lum(h: str) -> float:
    r, g, b = _rgb(h)
    return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0


def mix(a: str, b: str, t: float) -> str:
    """线性混色，t=0 是 a、t=1 是 b。"""
    ra, ga, ba = _rgb(a)
    rb, gb, bb = _rgb(b)
    t = max(0.0, min(1.0, float(t)))
    return _hex(round(ra + (rb - ra) * t), round(ga + (gb - ga) * t),
                round(ba + (bb - ba) * t))


def _remap(val: str, tpl_bg: str, tpl_ink: str, bg: str, ink: str,
           lo: float = 0.05, hi: float = 0.96) -> str:
    """把一个模板色按「离底色的亮度比例」搬到新皮肤上。

    模板里 t1..t23 是十几档灰，各自有用途；七套皮肤没法逐个手写，
    但它们的**相对明暗关系**是一样的。算出它在「模板底色→模板字色」之间
    的位置，再在新皮肤的「底色→字色」之间按同一比例取色，任何皮肤都不会
    出现「字和底同一个亮度」的死角。
    """
    span = _lum(tpl_ink) - _lum(tpl_bg)
    if abs(span) < 1e-6:
        return val
    t = (_lum(val) - _lum(tpl_bg)) / span
    t = max(lo, min(hi, t))
    # 两段：前 18% 是「底 → 卡面」，之后才是「卡面 → 字」。一段到底的话
    # 所有暗色都会落在底色上，卡片和页面同色，整张图糊成一锅（实测）。
    surf = mix(bg, ink, 0.06)
    if t <= 0.18:
        return mix(bg, surf, t / 0.18)
    return mix(surf, ink, (t - 0.18) / 0.82)


# 这些是强调色的「淡版/暗版」，跟着它们的主色走，不参与灰阶映射。
ACCENT_DERIVED = {
    "cyan2": ("tr", "bg", 0.30),
    "amber2": ("am", "bg", 0.30),
    "barkm": ("tr", "bg", 0.55),
    "baras": ("am", "bg", 0.55),
    "blue2": ("blue", "bg", 0.25),
    "bad2": ("bad", "bg", 0.25),
    "str": ("blue", "bg", 0.20),
    "blue3": ("blue", "bg", 0.20),
    "blue_act": ("blue", "bg", 0.05),
    "orange": ("am", "bg", 0.05),
    "amber3": ("am", "bg", 0.20),
    "bar2": ("tr", "bg", 0.35),
    "tm": ("tr", "bg", 0.45),
    "moon": ("tr", "bg", 0.70),
    "onink": ("tr", "ink", 0.0),
}


# arknights 的界面是浅色（C 版纸青灰），但**导出图**按设计稿固定深墨。
# 这里必须显式钉死：否则 palette() 会按 skin["kind"]=="light" 取 WHITE 模板，
# recolor 把深色卡片整体反成浅色，导出图就「崩」成半透明白卡（踩过）。
_EXPORT_FIXED = {
    "arknights": {
        "bg": "#080D11", "surf": "#0B1217", "surface2": "#131F27",
        "ink": "#EAF2F6",
        # 导出图单一钢青：界面里的状态绿（#2F9E6E）在深墨上偏暗，和钢青边框
        # 并排就是两种主色（用户 2026-12-16 反馈「不太协调一致」）。导出图
        # 的「良好/正常」统一走亮钢青 #4EC4D6，琥珀/红仍留给警示。
        "ok": "#4EC4D6", "am": "#D6A75A", "bad": "#E06A5F",
    },
}


def palette(theme: str = "dark") -> dict[str, str]:
    """按当前皮肤生成整套导出配色。

    七套皮肤各写一份 60 个键不现实，而且改一处漏一处。这里以深/浅两套
    **模板**为骨架（它们的明暗关系是调过的），把每个颜色按亮度比例搬到
    皮肤的「底色 → 字色」区间上；强调色单独取皮肤 token，不参与亮度映射
    （否则青/橙会被抹成灰）。
    """
    from . import theme as TH

    skin = TH._PALETTES.get(str(theme or "")) or TH._PALETTES[TH.DARK]
    fx = _EXPORT_FIXED.get(str(theme or ""), {})
    light = str(skin.get("kind") or "dark") == "light" and not fx
    tpl = dict(WHITE if light else DARK)

    bg = str(fx.get("bg") or skin.get("bg") or tpl["bg"])
    ink = str(fx.get("ink") or skin.get("ink") or tpl["ink"])
    surf = str(fx.get("surf") or skin.get("surface") or tpl["surf"])
    surf2 = str(fx.get("surface2") or skin.get("surface2") or surf)

    # 强调色：先定，后面同色系的「淡版」都由它派生
    # 浅色取 brand；深色取 cyan。圣诞例外：它把 cyan 定成了金色，而跑量柱
    # 要的是红——从 brand 取，金留给「爬升」。
    _tr_tok = "brand" if (light or str(theme or "") == "xmas") else "cyan"
    tr = str(skin.get(_tr_tok)) or tpl["tr"]
    ok = str(fx.get("ok") or skin.get("ok") or tpl["ok"])
    am = str(fx.get("am") or skin.get("warn") or tpl["am"])
    # 配速蓝 / 心率红是**功能色**，不跟皮肤的主色走：白橙的主色是橙，
    # 若 blue 也取皮肤的橙，状态卡两条线（配速橙 + 心率红）会糊成一片。
    # 这两条线必须一眼分得开，所以固定成对比色。
    # 圣诞下配速线用淡金：红金主题里一条蓝线太跳，金又能和心率红分开
    blue = "#F0C460" if str(theme or "") == "xmas" else ("#1D4ED8" if light else "#5FA8E0")
    bad = str(fx.get("bad") or ("#C0392B" if light else "#E06A5F"))
    accents = {"tr": tr, "ok": ok, "am": am, "blue": blue, "bad": bad}

    out: dict[str, str] = {}
    for key, val in tpl.items():
        if key in accents:
            out[key] = accents[key]
        elif key in ACCENT_DERIVED:
            base_key, toward, ratio = ACCENT_DERIVED[key]
            src = accents.get(base_key) or tpl.get(base_key) or val
            out[key] = mix(src, bg if toward == "bg" else ink, ratio)
        elif key in ("bg", "surf", "cell", "cellrun", "cellrest", "pad", "hero"):
            out[key] = {"bg": bg, "surf": surf, "cell": surf,
                        "cellrun": surf2, "cellrest": bg,
                        "pad": surf2, "hero": surf2}[key]
        elif key in ("line", "line2", "line3", "line4"):
            out[key] = _remap(val, tpl["bg"], tpl["ink"], bg, ink, 0.06, 0.30)
        else:
            out[key] = _remap(val, tpl["bg"], tpl["ink"], bg, ink)
    # tr/ok/am/blue/bad 只在 ACCENT 里，模板字典没有这几个键
    out.update(accents)
    # 能力六维固定色相：直接取深/浅模板那一组，不按亮度重映射（否则会被抹成灰）
    for k in ("ab1", "ab2", "ab3", "ab4", "ab5", "ab6"):
        out[k] = (WHITE if light else DARK)[k]
    return out


def fill_css(css: str, theme: str = "dark") -> str:
    """把 CSS 里的 `%(key)s` 换成当前主题的颜色。

    不用 `%` 运算符：CSS 里到处是 `width:100%`，`%` 格式化会直接抛
    「unsupported format character」。逐个 replace 既安全，也不会误伤。
    """
    pal = palette(theme)
    for key, val in pal.items():
        css = css.replace(f"%({key})s", val)
    return css


def recolor(html: str, theme: str = "dark") -> str:
    """把内联写死的强调色换成当前主题的版本。

    CSS 里的颜色已经走 `%(key)s` 占位符了，但 `_summary` 的环比胶囊、
    柱状图、折线这些是**内联 style / SVG 属性**，CSS 覆盖不到。这些颜色
    只有一个来源（`monthly._TR` 等模块常量），所以整篇按色值替换最省事：
    深色皮肤原样返回，浅色皮肤只把这 5 个强调色换成同色相的深版。
    """
    pal = palette(theme)
    for old, key in (("#5CE1D0", "tr"), ("#4FD6A6", "ok"), ("#D6A75A", "am"),
                     ("#5FA8E0", "blue"), ("#E06A5F", "bad")):
        html = html.replace(old, pal[key])
    return html


def recolor_all(html: str, theme: str = "dark") -> str:
    """活动图 / 看板用的整篇换色。

    这两个文件的颜色散在 `<style>` 和一大票 SVG 生成函数里（活动图 187 处、
    看板 136 处），逐个改占位符不现实。这里按「深色原值 → 调色板键」直接
    替换成品 HTML：结构性颜色（底、卡面、线、灰阶文字）跟着皮肤走，
    语义色（心率分区、运动类型、肌肉图）不在映射表里，保持原样。
    """
    pal = palette(theme)
    for old, key in RECOLOR_MAP.items():
        if old in html:
            html = html.replace(old, pal[key])
    return html


# 深色原值 → 调色板键。只收结构性颜色，别把语义色（轨迹/分区/肌肉）卷进来。
RECOLOR_MAP = {
    "#0F1319": "bg_act", "#10161C": "s1", "#101A26": "s2", "#121E2C": "s3",
    "#142234": "s4", "#1C2A38": "s5", "#23364A": "l1", "#2A4056": "l2",
    "#2A3543": "l3", "#2C3B4A": "l4", "#3C4956": "l5", "#5A6675": "g1",
    "#64707E": "g2", "#76838F": "g3", "#7C8A99": "g4", "#8593A3": "g5",
    "#8FA3B8": "g6", "#939FAD": "g7", "#DCE6F0": "t24", "#9FD8FF": "blue3",
    "#FFFFFF": "onink", "#EDF1F5": "ink", "#D3DBE4": "t18", "#A9B8C9": "t19",
    "#8FA4BF": "mut", "#5CE1D0": "tr", "#4FD6A6": "ok", "#D6A75A": "am",
    "#5FA8E0": "blue", "#E06A5F": "bad", "#3FA9F5": "blue_act",
    "#E8843A": "orange",
}


# 活动图 / 看板的底色**不跟随**皮肤：它们是竖版分享图，深底上那套
# 半透明描边、地图底纹、心率分区条都是为深色调的，一键换浅底会大面积
# 变成「深卡片浮在白纸上」（2026-12-06 实测）。这里只把主色换成皮肤的
# 强调色，底色保持各页自己的深色——皮肤换了，图的调性还在。
ACCENT_MAP = {
    "#5CE1D0": "tr", "#4FD6A6": "ok", "#D6A75A": "am", "#5FA8E0": "blue",
    "#E06A5F": "bad", "#3FA9F5": "blue_act", "#E8843A": "orange",
}


def recolor_accent(html: str, theme: str = "dark") -> str:
    pal = palette(theme)
    for old, key in ACCENT_MAP.items():
        if old in html:
            html = html.replace(old, pal[key])
    return html


def _rgba_hex(h: str, alpha: float) -> str:
    r, g, b = _rgb(h)
    return f"rgba({r},{g},{b},{alpha:.2f})"


# 彩色半透明：基色是深色主题里的强调色，浅色下换成同色相的深版
_RGBA_ACCENT = {
    "92,225,208": "tr", "79,214,166": "ok", "232,132,58": "am",
    "214,167,90": "am", "96,165,250": "blue", "59,130,246": "blue",
    "140,190,255": "blue", "150,200,255": "blue", "224,106,95": "bad",
}


def recolor_structural(html: str, theme: str = "dark") -> str:
    """把活动图/看板里的**中性色**整体搬到当前皮肤。

    不能靠白名单：actcard 有 77 个唯一色值，白名单永远补不全（第一版只换
    了 32 个，结果顶部变浅、中间五张卡片仍是深色）。这里按饱和度判断：
    饱和度低的是「底/面/线/字」这类结构色，按亮度比例重映射；饱和度高的
    是语义色（心率分区、轨迹、肌肉图），原样保留——它们在任何底色上都
    有含义，不该被换掉。
    """
    light = is_light(theme)
    # 基准永远是 DARK：actcard / 看板的 HTML 是**深色**生成出来的，拿 WHITE
    # 当基准算「这个色离底色多远」会得到 1.2 这种值，全部压成字色
    # （2026-12-06 实测：整页变成深褐，卡片和背景一个色）。
    tpl = DARK
    pal = palette(theme)
    bg, ink = pal["bg"], pal["ink"]

    def repl(m):
        h = m.group(0)
        r, g, b = _rgb(h)
        sat = max(r, g, b) - min(r, g, b)
        if sat >= 48:
            # 语义色（分区/轨迹/肌肉）保留色相；但「浅而艳」的（如大数字
            # 用的 #9FD8FF）在浅底上等于白字，压深一档。
            if light and _lum(h) > 0.62:
                return mix(h, ink, 0.55)
            return h
        return _remap(h, tpl["bg"], tpl["ink"], bg, ink)

    return re.sub(r"#[0-9A-Fa-f]{6}", repl, html)


# 徽章内各结构色的角色：芯 / 星形阴影 / 描边 / 文字。浅色主题下整体反色，
# 只保留彩虹渐变——深色描边配浅色界面太突兀（用户 2026-12-06 反馈）。
_BADGE_ROLE = {
    "#0B1220": "surf",      # 奖章芯
    "#050A12": "shadow",    # 星形投影
    "#0A1220": "line",      # 星形与文字的描边
    "#FFFFFF": "ink",       # 白字 / 高光
    "#EAF4FF": "ink",
    "#F4F8FF": "ink",
}


def _badge_light(svg: str, pal: dict[str, str]) -> str:
    """浅色主题下的徽章：白芯 + 深字 + 浅描边，彩虹星保留。"""
    ink = pal["ink"]

    def repl(m):
        h = m.group(0).upper()
        role = _BADGE_ROLE.get(h)
        if not role:
            return m.group(0)
        if role == "surf":
            return pal["surf"]
        if role == "shadow":
            return f"rgba({','.join(str(x) for x in _rgb(ink))},0.10)"
        if role == "line":
            return mix(pal["line"], ink, 0.55)
        return ink

    return re.sub(r"#[0-9A-Fa-f]{6}", repl, svg)


def recolor_export(html: str, theme: str = "dark") -> str:
    """活动图 / 看板的**浅色版**：整篇换色，连半透明一起处理。

    这两类图 95% 的颜色是 hex（结构性），先用 recolor_all 换掉；剩下 25 个
    rgba 里只有 3 个是中性（白描边、黑阴影），其余都是强调色的半透明版。
    白描边在浅底上等于消失，所以要换成字的颜色、透明度提一档；黑阴影则
    压到很淡——浅色界面里重阴影会脏。
    """
    pal = palette(theme)
    light = is_light(theme)
    # 彩蛋徽章整枚先摘出来：它是「深色奖章芯 + 白字 + 彩虹星」的固定结构，
    # 逐色重映射会把芯换成浅色，白字直接消失（2026-12-06 截图）。
    # 保持原样就是浅底上的一枚深色奖章，对比反而最好。
    badges: list[str] = []

    def _keep(m):
        badges.append(m.group(0))
        return f"\x00BADGE{len(badges) - 1}\x00"

    if str(theme or "") == "xmas":
        # 彩蛋的彩虹星 / 白紫渐变统一成红金，否则一枚紫星带乱整张图。
        # 必须在摘徽章**之前**换色，否则徽章已变占位符，轮不到它。
        for a, b in XMAS_ACCENTS.items():
            html = html.replace(a, b)
    html = re.sub(r'<div class="egg-badge".*?</div>', _keep, html, flags=re.S)
    html = recolor_structural(html, theme)
    html = recolor_accent(html, theme)
    for i, b in enumerate(badges):
        html = html.replace(f"\x00BADGE{i}\x00",
                            _badge_light(b, pal) if light else b)
    ink = pal["ink"]

    def _one(m):
        if not light:
            # 深色皮肤：半透明是为深底调的，换底色后仍然成立，不动
            return m.group(0)
        r, g, b, a = m.group(1), m.group(2), m.group(3), float(m.group(4))
        key = f"{int(r)},{int(g)},{int(b)}"
        if key in _RGBA_ACCENT:
            return _rgba_hex(pal[_RGBA_ACCENT[key]], min(1.0, a * 1.15))
        if int(r) >= 235 and int(g) >= 235 and int(b) >= 235:      # 白色描边/高光
            return _rgba_hex(ink, min(1.0, a * 2.2))
        if int(r) <= 30 and int(g) <= 30 and int(b) <= 30:         # 黑色阴影/遮罩
            return _rgba_hex(ink, a * 0.16)
        # 剩下的彩色半透明：浅底上亮色（Z1/Z5 那些浅蓝数值）等于没有，
        # 压深但保留色相与透明度。
        src = _hex(int(r), int(g), int(b))
        if _lum(src) > 0.62:
            return _rgba_hex(mix(src, ink, 0.6), a)
        return m.group(0)

    return re.sub(r"rgba\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*([\d.]+)\s*\)",
                  _one, html)


# 活动图的语义色板：主色对 / 心率分区 / 分圈柱。
# 不走 palette 的原因：这三组是「图上表达强弱」的功能色，不是界面 token——
# 圣诞皮肤要让分区也进红金色系，否则一条彩虹色的分区条会把整张图带乱。
ACTIVITY = {
    "xmas": {
        "acc": "#D63A4A", "acc2": "#F5A3B0",
        "trail": "candy",
        "zone": ["#7A1A26", "#C8283C", "#E8734A", "#E8B44A", "#F6D98A"],
        "lap": ("#C8283C", "#E8B44A"),
    },
}


# 彩蛋（彩虹星 / 白色渐变）在圣诞皮肤下统一成红金，否则一枚紫星、一条
# 彩虹条会把整张红金图带乱。只换色相，形状与判定逻辑不动。
XMAS_ACCENTS = {
    "#FF5D73": "#C8283C", "#FF9F45": "#E8734A", "#FFD84A": "#E8B44A",
    "#63E6A0": "#F6D98A", "#4FD8E8": "#F0A0AE", "#5C9CFF": "#E8545F",
    "#B981FF": "#B03A48", "#B98CFF": "#F6D98A", "#8B4DFF": "#E8B44A",
    "#6520C9": "#C8283C",
    "#FF7A8A": "#E8545F", "#FFD84A": "#E8B44A", "#63E6A0": "#F6D98A",
}


def activity_accent(theme: str = "dark") -> dict:
    """当前皮肤对活动图的覆盖；没定义就返回空字典（保持原样）。"""
    return dict(ACTIVITY.get(str(theme or "")) or {})


def is_light(theme: str = "dark") -> bool:
    from . import theme as TH

    if str(theme or "") in _EXPORT_FIXED:
        return False   # 固定深色的皮肤（arknights 导出图）
    skin = TH._PALETTES.get(str(theme or "")) or TH._PALETTES[TH.DARK]
    return str(skin.get("kind") or "dark") == "light"


def check() -> None:
    """两套皮肤必须键集完全一致，否则换肤会留一半旧颜色。"""
    assert set(DARK) == set(WHITE), "两套皮肤的键不一致"
    assert set(ACCENT["dark"]) == set(ACCENT["white"])
    css = ".a{color:%(ink)s;width:100%}"
    assert "%(" not in fill_css(css, "dark")
    _w = palette("white_orange")
    assert _w["ink"] in fill_css(css, "white_orange")
    assert "100%" in fill_css(css, "white_orange")

# -*- coding: utf-8 -*-
"""界面皮肤：默认深空蓝，其他配色在皮肤页选择。

颜色仍然只从 `design.py` 的 token 派生；这里只做**整组 token 覆盖**，
不复制组件样式。这样换肤不会出现「只改了卡片、按钮还是旧颜色」的半套。

存 `data/theme.json`：

    {"theme": "white_orange"}

不存进 config.json：config 是数据源/账号配置，皮肤是界面偏好；分开后导数据包
时也能单独决定带不带。生成物（一帖流 / 活动图 / 回放）是独立的配色体系，
不跟这里联动——那些是分享出去的内容，不应该因为手机界面换肤而变色。

边框统一走 `--line` / `--line-brand`：卡片的边框色跟当前主题同色系，
不再出现「紫底配蓝边」「白底配亮绿边」这种局部写死的颜色。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from string import Template

from .appapi import HOME

PATH = HOME / "data" / "theme.json"

DARK = "dark"
WHITE_ORANGE = "white_orange"
FOREST = "forest"
TWILIGHT = "twilight"
FOG_BLUE = "fog_blue"
WHITE_PURPLE = "white_purple"
WHITE_GREEN = "white_green"
STARRY = "starry"
RAINBOW = "rainbow"
XMAS = "xmas"
ARKNIGHTS = "arknights"
CYBERPUNK = "cyberpunk"


def _p(**kw) -> dict:
    return kw


# 每套皮肤只给语义 token；组件样式共用 design.py。
# 新主题统一压低饱和度：颜色做强调，不做大面积高亮。
_PALETTES = {
    DARK: _p(
        id=DARK, kind="dark", name="深空蓝",
        desc="经典深海蓝底，夜间阅读舒适",
        dots=("#070B12", "#0E1624", "#2563EB"),
        bg="#070B12", surface="#0E1624", surface2="#141F32", surface3="#1B2A43",
        line="rgba(255,255,255,.075)", line_brand="rgba(96,165,250,.28)",
        line_strong="rgba(255,255,255,.15)",
        ink="#EDF3FA", ink2="#AFC0D6", ink3="#8296AE", ink_inv="#F4F8FF",
        brand="#2563EB", brand_soft="rgba(37,99,235,.15)",
        brand_ink="#9CC6FF", brand_light="#8CC2FF",
        cyan="#22D3EE", cyan_soft="rgba(34,211,238,.13)",
        ok="#3FD39A", warn="#F5A524", bad="#F2555A", blue="#5EA0FF",
        map="#F4F7FC",
        e1="0 1px 0 rgba(255,255,255,.05) inset,0 8px 24px -14px rgba(0,0,0,.85)",
        e2="0 1px 0 rgba(147,197,253,.14) inset,0 0 0 1px rgba(96,165,250,.26),0 20px 44px -26px rgba(37,99,235,.48)",
        accent_soft="rgba(37,99,235,.13)", accent_soft2="rgba(37,99,235,.10)",
        accent_dark="#A9C9FF", bg_rgb="7,11,18",
        skel1="#16202F", skel2="#22304A",
        bar_rest="rgba(27,51,82,.95)", brand_a20="rgba(37,99,235,.22)",
        brand_a75="rgba(37,99,235,.75)", brand_a18="rgba(37,99,235,.18)",
    ),
    XMAS: _p(
        id=XMAS, kind="dark", name="圣诞夜",
        desc="酒红夜色底，配浆果红与暖金点缀",
        dots=("#1B0A0F", "#261014", "#C8283C"),
        bg="#1B0A0F", surface="#261014", surface2="#301419", surface3="#3A1A20",
        line="rgba(255,236,226,.09)", line_brand="rgba(200,40,60,.30)",
        line_strong="rgba(255,236,226,.15)",
        ink="#FFF1E8", ink2="#D9BFB4", ink3="#A0867C", ink_inv="#FFF8F5",
        brand="#C8283C", brand_soft="rgba(200,40,60,.16)",
        brand_ink="#F2839A", brand_light="#F5A0B2",
        cyan="#E8B44A", cyan_soft="rgba(232,180,74,.14)",
        ok="#4FB07A", warn="#E8B44A", bad="#E8544F", blue="#7FA6D9",
        map="#FBF4EE",
        e1="0 1px 0 rgba(255,236,226,.05) inset,0 8px 22px -14px rgba(0,0,0,.92)",
        e2="0 1px 0 rgba(242,131,154,.14) inset,0 0 0 1px rgba(200,40,60,.30),0 22px 48px -30px rgba(200,40,60,.55)",
        accent_soft="rgba(200,40,60,.14)", accent_soft2="rgba(200,40,60,.10)",
        accent_dark="#F2A0AE", bg_rgb="23,10,14",
        skel1="#2A1518", skel2="#3A1D22",
        bar_rest="rgba(58,29,34,.95)", brand_a20="rgba(200,40,60,.20)",
        brand_a75="rgba(200,40,60,.75)", brand_a18="rgba(200,40,60,.18)",
    ),
    FOREST: _p(
        id=FOREST, kind="dark", name="松林绿",
        desc="清晰翡翠绿 + 深林底，明亮、不发灰",
        dots=("#061410", "#0B1F18", "#34D399"),
        bg="#061410", surface="#0B1F18",
        surface2="#11291F", surface3="#18382B",
        line="rgba(167,243,208,.10)", line_brand="rgba(52,211,153,.30)",
        line_strong="rgba(167,243,208,.18)", ink="#EAFBF3",
        ink2="#B5D9C8", ink3="#7FA996",
        ink_inv="#052E1F", brand="#34D399",
        brand_soft="rgba(52,211,153,.14)", brand_ink="#A7F3D0",
        brand_light="#6EE7B7", cyan="#2DD4BF",
        cyan_soft="rgba(45,212,191,.13)", ok="#34D399",
        warn="#FBBF24", bad="#FB7185",
        blue="#2DD4BF", map="#F4F7FC",
        e1="0 1px 0 rgba(255,255,255,.03),0 6px 18px -12px rgba(0,0,0,.9)", e2="0 0 0 1px rgba(52,211,153,.22),0 20px 44px -28px rgba(16,185,129,.40)",
        accent_soft="rgba(52,211,153,.12)", accent_soft2="rgba(45,212,191,.08)",
        accent_dark="#A7F3D0", bg_rgb="6,20,16",
        skel1="#11291F", skel2="#18382B",
        bar_rest="rgba(24,56,43,.95)", brand_a20="rgba(52,211,153,.22)",
        brand_a75="rgba(52,211,153,.75)", brand_a18="rgba(52,211,153,.18)",
    ),
    TWILIGHT: _p(
        id=TWILIGHT, kind="dark", name="暮光紫",
        desc="深紫夜幕 + 亮薰衣草，偏夜间和内容感",
        dots=("#0B0716", "#15102A", "#A78BFA"),
        bg="#0B0716", surface="#15102A",
        surface2="#1E1738", surface3="#2A2150",
        line="rgba(221,214,254,.10)", line_brand="rgba(167,139,250,.30)",
        line_strong="rgba(221,214,254,.18)", ink="#F3F0FF",
        ink2="#CFC6EA", ink3="#9A8FC0",
        ink_inv="#1A0F3A", brand="#A78BFA",
        brand_soft="rgba(167,139,250,.14)", brand_ink="#DDD6FE",
        brand_light="#C4B5FD", cyan="#F0ABFC",
        cyan_soft="rgba(240,171,252,.12)", ok="#6EE7B7",
        warn="#FBBF24", bad="#FB7185",
        blue="#A78BFA", map="#F4F7FC",
        e1="0 1px 0 rgba(255,255,255,.03),0 6px 18px -12px rgba(0,0,0,.9)", e2="0 0 0 1px rgba(167,139,250,.24),0 20px 44px -28px rgba(139,92,246,.42)",
        accent_soft="rgba(167,139,250,.13)", accent_soft2="rgba(240,171,252,.08)",
        accent_dark="#DDD6FE", bg_rgb="11,7,22",
        skel1="#1E1738", skel2="#2A2150",
        bar_rest="rgba(42,33,80,.95)", brand_a20="rgba(167,139,250,.22)",
        brand_a75="rgba(167,139,250,.75)", brand_a18="rgba(167,139,250,.18)",
    ),
    WHITE_ORANGE: _p(
        id=WHITE_ORANGE, kind="light", name="白橙",
        desc="暖白底 + 清晰橙色，白天更醒目",
        dots=("#FFF9F3", "#FFFFFF", "#EA580C"),
        bg="#FFF9F3", surface="#FFFFFF",
        surface2="#FFF3E7", surface3="#FFE6CF",
        line="rgba(124,45,18,.10)", line_brand="rgba(234,88,12,.32)",
        line_strong="rgba(124,45,18,.18)", ink="#2B1A10",
        ink2="#5C4031", ink3="#7C6253",
        ink_inv="#FFFFFF", brand="#EA580C",
        brand_soft="rgba(234,88,12,.10)", brand_ink="#C2410C",
        brand_light="#FDBA74", cyan="#0EA5A4",
        cyan_soft="rgba(14,165,164,.11)", ok="#15803D",
        warn="#B45309", bad="#DC2626",
        blue="#EA580C", map="#7C2D12",
        e1="0 1px 0 rgba(255,255,255,.85),0 6px 18px -12px rgba(124,45,18,.20)", e2="0 0 0 1px rgba(234,88,12,.22),0 20px 44px -28px rgba(234,88,12,.30)",
        accent_soft="rgba(234,88,12,.09)", accent_soft2="rgba(253,186,116,.12)",
        accent_dark="#9A3412", bg_rgb="255,249,243",
        skel1="#FFE6CF", skel2="#FFF3E7",
        bar_rest="rgba(124,45,18,.10)", brand_a20="rgba(234,88,12,.22)",
        brand_a75="rgba(234,88,12,.75)", brand_a18="rgba(234,88,12,.18)",
    ),
    FOG_BLUE: _p(
        id=FOG_BLUE, kind="light", name="雾蓝",
        desc="冷白底 + 清爽天空蓝，干净、偏工具感",
        dots=("#F5FAFF", "#FFFFFF", "#0284C7"),
        bg="#F5FAFF", surface="#FFFFFF",
        surface2="#EAF4FC", surface3="#D9EBF8",
        line="rgba(7,89,133,.10)", line_brand="rgba(2,132,199,.30)",
        line_strong="rgba(7,89,133,.18)", ink="#0F2233",
        ink2="#3D5A70", ink3="#5B7185",
        ink_inv="#FFFFFF", brand="#0284C7",
        brand_soft="rgba(2,132,199,.10)", brand_ink="#075985",
        brand_light="#7DD3FC", cyan="#0891B2",
        cyan_soft="rgba(8,145,178,.11)", ok="#15803D",
        warn="#B45309", bad="#DC2626",
        blue="#0284C7", map="#0C4A6E",
        e1="0 1px 0 rgba(255,255,255,.85),0 6px 18px -12px rgba(7,89,133,.18)", e2="0 0 0 1px rgba(2,132,199,.22),0 20px 44px -28px rgba(2,132,199,.28)",
        accent_soft="rgba(2,132,199,.09)", accent_soft2="rgba(8,145,178,.07)",
        accent_dark="#075985", bg_rgb="245,250,255",
        skel1="#D9EBF8", skel2="#EAF4FC",
        bar_rest="rgba(7,89,133,.10)", brand_a20="rgba(2,132,199,.22)",
        brand_a75="rgba(2,132,199,.75)", brand_a18="rgba(2,132,199,.18)",
    ),
    WHITE_PURPLE: _p(
        id=WHITE_PURPLE, kind="light", name="白紫",
        desc="纯白底配亮紫点缀，清爽通透",
        dots=("#FFFFFF", "#7C3AED", "#D946EF"),
        bg="#FFFFFF", surface="#FFFFFF", surface2="#F8F7FF", surface3="#F1EDFF",
        line="rgba(91,33,182,.10)", line_brand="rgba(124,58,237,.34)",
        line_strong="rgba(91,33,182,.20)",
        ink="#1E1B2E", ink2="#4B4563", ink3="#6B6585", ink_inv="#FFFFFF",
        brand="#7C3AED", brand_soft="rgba(124,58,237,.10)",
        brand_ink="#5B21B6", brand_light="#C4B5FD",
        cyan="#D946EF", cyan_soft="rgba(217,70,239,.10)",
        ok="#059669", warn="#D97706", bad="#E11D48", blue="#8B5CF6",
        map="#5B21B6",
        e1="0 1px 0 rgba(255,255,255,.9),0 4px 14px -8px rgba(91,33,182,.16)",
        e2="0 0 0 1px rgba(124,58,237,.22),0 18px 40px -26px rgba(124,58,237,.34)",
        accent_soft="rgba(124,58,237,.09)", accent_soft2="rgba(217,70,239,.07)",
        accent_dark="#5B21B6", bg_rgb="255,255,255",
        skel1="#EDE9FE", skel2="#F8F7FF",
        bar_rest="rgba(124,58,237,.13)", brand_a20="rgba(124,58,237,.22)",
        brand_a75="rgba(124,58,237,.78)", brand_a18="rgba(124,58,237,.18)",
    ),
    WHITE_GREEN: _p(
        id=WHITE_GREEN, kind="light", name="白底荧光绿",
        desc="纯白底配荧光绿，轻快醒目",
        dots=("#FFFFFF", "#34E879", "#0B7A3B"),
        bg="#FFFFFF", surface="#FFFFFF", surface2="#F3FFF7", surface3="#E4FBEC",
        line="rgba(11,122,59,.12)", line_brand="rgba(52,232,121,.46)",
        line_strong="rgba(11,122,59,.22)",
        ink="#0E1F16", ink2="#3F5A49", ink3="#4E6B5A", ink_inv="#0B1F12",
        brand="#34E879", brand_soft="rgba(52,232,121,.16)",
        brand_ink="#0B7A3B", brand_light="#8BF5AE",
        cyan="#14B8A6", cyan_soft="rgba(20,184,166,.12)",
        ok="#0B7A3B", warn="#B45309", bad="#E11D48", blue="#0B7A3B",
        map="#0B7A3B",
        e1="0 1px 0 rgba(255,255,255,.9),0 4px 14px -8px rgba(11,122,59,.16)",
        e2="0 0 0 1px rgba(52,232,121,.30),0 18px 40px -26px rgba(52,232,121,.55)",
        accent_soft="rgba(52,232,121,.12)", accent_soft2="rgba(20,184,166,.07)",
        accent_dark="#0B7A3B", bg_rgb="255,255,255",
        skel1="#E4FBEC", skel2="#F3FFF7",
        bar_rest="rgba(52,232,121,.22)", brand_a20="rgba(52,232,121,.22)",
        brand_a75="rgba(52,232,121,.75)", brand_a18="rgba(52,232,121,.18)",
    ),
    STARRY: _p(
        id=STARRY, kind="dark", name="深空彩虹",
        desc="深紫夜空底，配五色星轨点缀",
        dots=("#10071C", "#E8474F", "#F2C53D", "#34D08C", "#6ED8E0"),
        bg="#10071C", surface="#1B1131", surface2="#251A40", surface3="#30245A",
        line="rgba(220,200,255,.10)", line_brand="rgba(242,197,61,.30)",
        line_strong="rgba(220,200,255,.16)",
        ink="#FFF6E8", ink2="#D8CCE8", ink3="#9C8FB5", ink_inv="#FFFFFF",
        brand="#E8474F", brand_soft="rgba(232,71,79,.15)",
        brand_ink="#F2C53D", brand_light="#6ED8E0",
        cyan="#6ED8E0", cyan_soft="rgba(110,216,224,.13)",
        ok="#34D08C", warn="#F2C53D", bad="#E8474F", blue="#2F8FD0",
        map="#F4F7FC",
        e1="0 1px 0 rgba(255,255,255,.04) inset,0 6px 18px -12px rgba(0,0,0,.9)",
        e2="0 0 0 1px rgba(242,197,61,.24),0 20px 44px -28px rgba(232,71,79,.38)",
        accent_soft="rgba(232,71,79,.12)", accent_soft2="rgba(52,208,140,.08)",
        accent_dark="#F2C53D", bg_rgb="16,7,28",
        skel1="#241A3D", skel2="#2E2350",
        bar_rest="rgba(46,35,80,.95)", brand_a20="rgba(232,71,79,.20)",
        brand_a75="rgba(232,71,79,.75)", brand_a18="rgba(232,71,79,.18)",
    ),
    RAINBOW: _p(
        id=RAINBOW, kind="light", name="白底彩虹",
        desc="纯白底配六色彩虹点缀，明亮清爽",
        dots=("#EF5B5B", "#F79A3E", "#F2C230", "#3DBE8B", "#2BB3C9", "#4A7BE0"),
        bg="#FFFFFF", surface="#FFFFFF", surface2="#F6F8FC", surface3="#EDF1F9",
        line="rgba(30,45,75,.10)", line_brand="rgba(74,123,224,.30)",
        line_strong="rgba(30,45,75,.18)",
        ink="#1B2233", ink2="#4D5870", ink3="#5E6A80", ink_inv="#FFFFFF",
        brand="#3B6BD8", brand_soft="rgba(59,107,216,.11)",
        brand_ink="#2A4FA8", brand_light="#9DB8F0",
        cyan="#2BB3C9", cyan_soft="rgba(43,179,201,.12)",
        ok="#2E9E74", warn="#C27A12", bad="#D9485C", blue="#4A7BE0",
        map="#2A4FA8",
        e1="0 1px 0 rgba(255,255,255,.9),0 4px 14px -8px rgba(30,45,75,.16)",
        e2="0 0 0 1px rgba(59,107,216,.20),0 18px 40px -26px rgba(59,107,216,.26)",
        accent_soft="rgba(59,107,216,.09)", accent_soft2="rgba(43,179,201,.08)",
        accent_dark="#2A4FA8", bg_rgb="255,255,255",
        skel1="#E7EDF8", skel2="#F6F8FC",
        bar_rest="rgba(30,45,75,.08)", brand_a20="rgba(59,107,216,.20)",
        brand_a75="rgba(59,107,216,.70)", brand_a18="rgba(59,107,216,.18)",
    ),
}

# arknights：与活动一图流 v4 / preview/arknights/ark2.css 同一套——
# 深墨底、单一钢青强调。形状（切角、编号、毛玻璃板）在 _ARKNIGHTS_UI 里补，
# 这里只给语义 token，组件样式仍走 design.py 的公共实现。
_PALETTES[ARKNIGHTS] = _p(**{
    **_PALETTES[DARK],
    "id": ARKNIGHTS, "kind": "light", "name": "arknights",
    "desc": "纸青灰底 + 白卡 + 深墨压阵 + 钢青，右下切角",
    "dots": ("#E7EDF1", "#FFFFFF", "#1B8399"),
    "bg": "#E7EDF1", "surface": "#FFFFFF", "surface2": "#FBFDFE", "surface3": "#F4F8FB",
    "line": "rgba(22,42,60,.13)", "line_brand": "rgba(27,131,153,.35)",
    "line_strong": "rgba(22,42,60,.20)",
    "ink": "#101820", "ink2": "#5C6B77", "ink3": "#7A93AE", "ink_inv": "#F2F7FF",
    "brand": "#1B8399", "brand_soft": "rgba(27,131,153,.12)",
    "brand_ink": "#0E4E5C", "brand_light": "#4EC4D6",
    "cyan": "#4EC4D6", "cyan_soft": "rgba(78,196,214,.14)",
    "ok": "#2F9E6E", "warn": "#C98A2E", "bad": "#C0453A",
    # --blue 被 report/history 等模块引用；设计只许一个强调色，压成钢青
    "blue": "#1B8399",
    "map": "#F4F7FC",
    "e1": "0 1px 2px rgba(16,34,52,.07)",
    "e2": "0 0 0 1px rgba(22,42,60,.13),0 18px 40px -26px rgba(16,34,52,.35)",
    "accent_soft": "rgba(27,131,153,.12)", "accent_soft2": "rgba(27,131,153,.08)",
    "accent_dark": "#0E4E5C", "bg_rgb": "231,237,241",
    "skel1": "#DFE7EE", "skel2": "#EDF2F6",
    "bar_rest": "rgba(22,42,60,.10)",
    # 设计稿的顶带与底栏是深墨压阵，不跟白卡走
    "native_top": "#121A20", "native_bottom": "#121A20",
    "native_status": "#121A20", "native_nav": "#121A20",
    # 底栏是深墨，选中项必须用亮青；brand_ink(#0E4E5C) 在这里不可读
    "native_accent": "#4EC4D6",
    "brand_a20": "rgba(27,131,153,.20)", "brand_a75": "rgba(27,131,153,.75)",
    "brand_a18": "rgba(27,131,153,.18)",
})

# cyberpunk：夜之城 HUD 风格——深曜黑紫底 + 赛博电黄 + 霓虹青 + 赛博洋红，
# 搭配 45° 切角面板与微网格扫描光晕，保持高对比度与夜间长时间可读性。
_PALETTES[CYBERPUNK] = _p(
    id=CYBERPUNK, kind="dark", name="赛博朋克",
    desc="夜城暗黑底，配赛博电黄、霓虹青与洋红切角",
    dots=("#08090F", "#FCEE0A", "#00F0FF", "#FF2A6D"),
    bg="#08090F", surface="#10121E", surface2="#171A2B", surface3="#20243B",
    line="rgba(0,240,255,.15)", line_brand="rgba(252,238,10,.42)",
    line_strong="rgba(0,240,255,.28)",
    ink="#F2F6FF", ink2="#B8C5E0", ink3="#8393B3", ink_inv="#090A0F",
    brand="#FCEE0A", brand_soft="rgba(252,238,10,.14)",
    brand_ink="#FCEE0A", brand_light="#FFF66B",
    cyan="#00F0FF", cyan_soft="rgba(0,240,255,.13)",
    ok="#05FFA1", warn="#FF9F1C", bad="#FF2A6D", blue="#00F0FF",
    map="#F2F6FF",
    e1="0 1px 0 rgba(0,240,255,.10) inset,0 10px 26px -14px rgba(0,0,0,.94)",
    e2="0 1px 0 rgba(252,238,10,.22) inset,0 0 0 1px rgba(252,238,10,.34),0 20px 44px -26px rgba(255,42,109,.44)",
    accent_soft="rgba(255,42,109,.14)", accent_soft2="rgba(0,240,255,.11)",
    accent_dark="#FCEE0A", bg_rgb="8,9,15",
    skel1="#16192A", skel2="#232842",
    bar_rest="rgba(0,240,255,.20)", brand_a20="rgba(252,238,10,.22)",
    brand_a75="rgba(252,238,10,.78)", brand_a18="rgba(0,240,255,.14)",
    native_top="#08090F", native_bottom="#10121E",
    native_status="#08090F", native_nav="#10121E",
    native_accent="#FCEE0A",
)

# 皮肤选择页要在右侧画一条「预览」：底色 + 轨迹色 + 强调点。所以除了
# id/name/desc/dots，还得把 bg/surface/brand/cyan 带出去 —— 只给 dots 的话
# 预览只能靠猜色，十套皮肤会画成一模一样的蓝（踩过）。
THEMES = tuple(
    {k: _PALETTES[t][k] for k in ("id", "name", "desc", "dots")}
    | {k: _PALETTES[t].get(k, "") for k in ("bg", "surface", "brand", "cyan")}
    for t in (DARK, CYBERPUNK, FOREST, TWILIGHT, WHITE_ORANGE, FOG_BLUE,
              WHITE_PURPLE, WHITE_GREEN, STARRY, RAINBOW, XMAS, ARKNIGHTS))


def _ids() -> set[str]:
    return set(_PALETTES)


def current() -> str:
    """当前皮肤 id；文件损坏/未知值都回深空蓝。"""
    try:
        data = json.loads(PATH.read_text(encoding="utf-8"))
        name = str((data or {}).get("theme") or "")
        return name if name in _ids() else DARK
    except (OSError, ValueError, AttributeError):
        return DARK


def save(name: str) -> dict:
    if name not in _ids():
        raise ValueError("没有这个皮肤")
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_name(f".theme-{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps({"theme": name}, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        tmp.replace(PATH)
    finally:
        tmp.unlink(missing_ok=True)
    return {"ok": True, "theme": name}


def meta_color() -> str:
    """浏览器/WebView 地址栏与状态栏提示色。"""
    return str(_PALETTES[current()]["bg"])


def native_json() -> str:
    """给 Android 原生壳读的颜色。全部用十六进制，Kotlin 直接 parseColor。"""
    p = _tokens(_PALETTES[current()])
    out = {"kind": p["kind"]}
    for k in ("bg", "surface", "surface2", "ink", "ink2", "ink3",
              "brand", "brand_ink", "native_top", "native_bottom",
              "native_status", "native_nav", "native_accent"):
        out[k] = p[k]
    return json.dumps(out, ensure_ascii=False)


_LIGHT_TMPL = Template("""
:root{
  color-scheme:light;
  --bg:$bg; --surface:$surface; --surface-2:$surface2; --surface-3:$surface3;
  --line:$line; --line-brand:$line_brand; --line-strong:$line_strong;
  --ink:$ink; --ink-2:$ink2; --ink-3:$ink3; --ink-inv:$ink_inv;
  --brand:$brand; --brand-soft:$brand_soft; --brand-ink:$brand_ink;
  --cyan:$cyan; --cyan-soft:$cyan_soft;
  --ok:$ok; --ok-soft:rgba(18,128,92,.12);
  --warn:$warn; --warn-soft:rgba(180,83,9,.12);
  --bad:$bad; --bad-soft:rgba(194,65,59,.12);
  --ok-line:$ok_line; --warn-line:$warn_line;
  --bad-line:$bad_line; --cyan-line:$cyan_line;
  --blue:$blue; --blue-soft:$brand_soft;
  --map-shared:$map;
  --e1:$e1; --e2:$e2;
  --native-top:$native_top; --native-bottom:$native_bottom;
  --native-status:$native_status; --native-nav:$native_nav;
  --native-accent:$native_accent;
}
body{background:radial-gradient(760px 420px at 82% -6%,
  $accent_soft, transparent 62%), var(--bg)}
body::before{background:radial-gradient(900px 520px at 78% -8%,
  $accent_soft2, transparent 62%)}
.btn{background:var(--surface-2)}
.chip{background:var(--surface-2)}
.mm .i{background:rgba(255,255,255,.66)}
.card.brand{background:
  radial-gradient(340px 190px at 84% -10%, $accent_soft, transparent 70%),
  linear-gradient(180deg,#FFFFFF,$surface2);
  border-color:var(--line-brand);box-shadow:var(--e2)}
.rc-panel,.card{border-color:var(--line)}
.rc-ring text{fill:var(--ink)}
.rc-ring text:last-of-type{fill:var(--ink-3)}
.spark polyline{stroke:var(--brand)}
#rc-ring stop:first-child{stop-color:$brand_light}
#rc-ring stop:last-child{stop-color:$brand}
.rc-day .bar{background:$brand_a20}
.rc-day.on .bar{box-shadow:0 0 16px -5px $brand_a75}
.rc-day.zero .bar{background:$brand_a18}
.rc-nap b{color:var(--brand-ink)}
.rc-ai-warn{color:$accent_dark;background:$accent_soft}
.rc-load-chart polyline:first-of-type{stroke:$brand}
.rc-load-chart polyline:last-of-type{stroke:$brand_light}
@media(min-width:900px){
  .rc-load{background:linear-gradient(168deg,#FFFFFF,$surface2);
    border-color:var(--line)}
}
.rc-js .rc-fold.rc-collapsed .rc-fold-clip::after{
  background:linear-gradient(180deg,rgba($bg_rgb,0),
    rgba($bg_rgb,.97) 72%)}
.skel,.sk{background:linear-gradient(90deg,$skel1 25%,$skel2 37%,$skel1 63%)}
.composer{background:linear-gradient(180deg,rgba($bg_rgb,0) 0%,
  var(--bg) 30%)}
.btn.primary{color:var(--ink-inv)}
.msg.u{color:var(--ink-inv)}
""")

_DARK_TMPL = Template("""
:root{
  --bg:$bg; --surface:$surface; --surface-2:$surface2; --surface-3:$surface3;
  --line:$line; --line-brand:$line_brand; --line-strong:$line_strong;
  --ink:$ink; --ink-2:$ink2; --ink-3:$ink3; --ink-inv:$ink_inv;
  --brand:$brand; --brand-soft:$brand_soft; --brand-ink:$brand_ink;
  --cyan:$cyan; --cyan-soft:$cyan_soft;
  --ok:$ok; --warn:$warn; --bad:$bad;
  --ok-line:$ok_line; --warn-line:$warn_line;
  --bad-line:$bad_line; --cyan-line:$cyan_line;
  --blue:$blue; --blue-soft:$brand_soft;
  --map-shared:$map; --e1:$e1; --e2:$e2;
  --native-top:$native_top; --native-bottom:$native_bottom;
  --native-status:$native_status; --native-nav:$native_nav;
  --native-accent:$native_accent;
}
body{background:radial-gradient(760px 420px at 82% -6%,
  $accent_soft, transparent 62%), var(--bg)}
body::before{background:radial-gradient(900px 520px at 78% -8%,
  $accent_soft, transparent 62%)}
.btn{background:var(--surface-2)}
.chip{background:var(--surface-2)}
.mm .i{background:var(--surface-2)}
.card.brand{background:
  radial-gradient(340px 190px at 84% -10%, $accent_soft, transparent 70%),
  linear-gradient(180deg,$surface2,$surface);
  border-color:var(--line-brand);box-shadow:var(--e2)}
.rc-panel,.card{border-color:var(--line)}
.rc-ring text{fill:var(--ink)}
.rc-ring text:last-of-type{fill:var(--ink-3)}
.spark polyline{stroke:var(--brand)}
#rc-ring stop:first-child{stop-color:$brand_light}
#rc-ring stop:last-child{stop-color:$brand}
.rc-day .bar{background:$bar_rest}
.rc-day.on .bar{box-shadow:0 0 16px -5px $brand_a75}
.rc-day.zero .bar{background:$brand_a18}
.rc-nap b{color:var(--brand-ink)}
.rc-ai-warn{color:$accent_dark;background:$accent_soft}
.rc-load-chart polyline:first-of-type{stroke:$brand}
.rc-load-chart polyline:last-of-type{stroke:$brand_light}
.skel,.sk{background:linear-gradient(90deg,$skel1 25%,$skel2 37%,$skel1 63%)}
@media(min-width:900px){
  .rc-load{background:linear-gradient(168deg,$surface2,$surface);
    border-color:var(--line)}
}
""")

_ARKNIGHTS_UI = """
/* arknights 形状层（C 版：纸青灰底 + 白卡 + 切角 + 深墨压阵）。
   切角描边：边框色铺 border-box、卡面铺 padding-box，clip-path 切角时斜边自然露线。 */
body{background:
  radial-gradient(120% 46% at 50% 0%, rgba(255,255,255,.85), rgba(231,237,241,0) 62%),
  #E7EDF1;}
body::before{background-image:
  linear-gradient(to right, rgba(16,44,56,.022) 1px, transparent 1px),
  linear-gradient(to bottom, rgba(16,44,56,.022) 1px, transparent 1px);
  background-size:54px 54px;}

.card,.rc-panel{border:1px solid transparent!important;border-radius:0!important;
  background:linear-gradient(180deg,#FFFFFF,#FBFDFE) padding-box,
             rgba(22,42,60,.34) border-box!important;
  box-shadow:0 1px 2px rgba(16,34,52,.07)!important;
  clip-path:polygon(0 0,100% 0,100% calc(100% - 22px),calc(100% - 22px) 100%,0 100%);}
.rc-cell,.rc-fold,.rc-fold-clip,.rc-panel-hd,.rc-win,.rc-day{border-radius:0!important}
/* 方舟语言禁圆角：整页清零，圆形图标这类例外由具体组件再补 */
.app *,.app *::before,.app *::after{border-radius:0!important}


/* 区块标题：深墨竖线 + 全大写微标签 */
.sec h2::before{content:"";display:inline-block;width:4px;height:14px;
  background:#1B8399;margin-right:9px;vertical-align:-2px}
/* 佳明 API 页自己写了一套 .ga-h 区块标题（var(--muted) 的蓝灰、字距 .4px），
   和其他页的深墨 + 青竖线不一致，这里拉到同一套。 */
.ga-h{color:#101820!important;letter-spacing:2px;font-weight:600}
.ga-h::before{content:"";display:inline-block;width:4px;height:13px;
  background:#1B8399;margin-right:9px;vertical-align:-1px}
/* 这一页的小标签原用 --muted 的蓝灰，浅底上发蓝，统一到中性次级灰 */
.ga-def b,.ga-form label{color:#5C6B77!important}
/* 页脚：品牌字原为硬编码 #8CC2FF，徽标是内联蓝 SVG（CSS 改不到内部色）。
   18px 下图形也看不清，直接只留字，颜色拉回钢青。 */
.foot .rc-foot{color:#1B8399!important;font-weight:600}
.foot .rc-badge{display:none!important}
.sec-head h2{letter-spacing:3px;color:#101820;}

/* 列表行：白底 + 切角 + 发丝线 */
.row{border:1px solid transparent!important;border-radius:0!important;
  background:linear-gradient(180deg,#FFFFFF,#FBFDFE) padding-box,
             rgba(22,42,60,.30) border-box!important;
  box-shadow:0 1px 2px rgba(16,34,52,.05)!important;
  clip-path:polygon(0 0,100% 0,100% calc(100% - 14px),calc(100% - 14px) 100%,0 100%);}
.row .t{color:#101820;}
.row .d{color:#5C6B77;letter-spacing:1px;}
.row .ic{background:transparent;}
.row .go{color:#1B8399;}
.row .sw.on::before{background:#1B8399!important;}

/* 按钮只有一套色：primary 是青底块面，其余是白底 + 钢青描边 + 深青字。
   原来次按钮沿用 --ink2 的灰，跟主按钮不在一个色系，一屏里看着像两种风格。 */
.btn{border-radius:0!important;box-shadow:none!important;
  background:#FFFFFF!important;color:#0E4E5C!important;
  border-color:rgba(27,131,153,.36)!important;
  clip-path:polygon(0 0,100% 0,100% 100%,14px 100%,0 calc(100% - 14px));}
.btn.primary{background:#1B8399!important;color:#FFFFFF!important;
  border-color:#1B8399!important;}
.btn.primary:active{background:#146B7D!important;}
.btn.danger{background:#FFFFFF!important;color:#A83A33!important;
  border-color:rgba(168,58,51,.38)!important;}
.chip{border-radius:0!important;background:#FFFFFF;border:1px solid rgba(22,42,60,.13);}
.chip.ok{border-color:rgba(47,158,110,.35);}

.page-head .kicker{letter-spacing:6px;color:#7A93AE;}
.page-head .kicker::before{content:"";display:inline-block;width:9px;height:9px;
  background:#1B8399;margin-right:9px;vertical-align:1px;}
.page-head h1{letter-spacing:2px;color:#101820;}
.page-head{border-bottom:1px solid rgba(22,42,60,.13);}

.fold{border-radius:0;background:#FBFDFE;border:1px solid rgba(22,42,60,.13);}
.fold summary{color:#101820;}
.hact{border-radius:0!important;border:1px solid rgba(22,42,60,.18);}
.minirow b{color:#101820;}
.minirow .lab,.tinyline{letter-spacing:2px;color:#5C6B77;}

/* 皮肤选择行 */
.skinopt{border:1px solid transparent!important;border-radius:0!important;
  background:linear-gradient(180deg,#FFFFFF,#FBFDFE) padding-box,
             rgba(22,42,60,.30) border-box!important;
  box-shadow:0 1px 2px rgba(16,34,52,.05)!important;min-height:74px;padding:12px 14px;
  clip-path:polygon(0 0,100% 0,100% calc(100% - 18px),calc(100% - 18px) 100%,0 100%);}
.skinopt.on{background:linear-gradient(180deg,#FFFFFF,#F2F8FA) padding-box,
             rgba(27,131,153,.55) border-box!important;}
.skinnow{border-radius:0!important;color:#0E4E5C;
  clip-path:polygon(0 0,100% 0,100% 100%,6px 100%,0 calc(100% - 6px));}
.skingap{flex-basis:44%!important}
.skinpeek{width:44%!important}

/* 表单控件 */
.app button,.app input,.app select,.app textarea{border-radius:0!important;}
.app input,.app select,.app textarea{background:#FFFFFF;border:1px solid rgba(22,42,60,.18);
  color:#101820;}
.app button{box-shadow:none;}
/* ---------- 切角斜边描边 ----------
   clip-path 的斜边处根本没有 border 像素：border 只有矩形四条直边，斜边落在
   padding box 内部，双层背景在那一块露出的是卡面色，所以永远看不到线。
   只能在斜边上单独画：右下角一个 --cut 见方的伪元素，用 135° 渐变画那条 1px 斜线。 */
.card,.rc-panel,.row,.skinopt,.btn{position:relative}
.card,.rc-panel{--cut:22px}
/* 首页训练负荷卡是 .rc-load，不含 rc-panel，一直没被切角规则命中 */
.rc-load{--cut:22px;border:1px solid transparent!important;
  background:linear-gradient(180deg,#FFFFFF,#FBFDFE) padding-box,
             rgba(22,42,60,.34) border-box!important;
  box-shadow:0 1px 2px rgba(16,34,52,.07)!important;
  clip-path:polygon(0 0,100% 0,100% calc(100% - 22px),calc(100% - 22px) 100%,0 100%)}
.row{--cut:14px}
.skinopt{--cut:18px}
.btn{--cut:14px}
.card::after,.rc-panel::after,.rc-load::after,.row::after,.skinopt::after{
  content:"";position:absolute;right:0;bottom:0;
  width:var(--cut,22px);height:var(--cut,22px);z-index:6;pointer-events:none;
  background:linear-gradient(to bottom right,
    transparent calc(50% - .5px),rgba(18,36,50,.34) calc(50% - .5px),
    rgba(18,36,50,.34) calc(50% + .5px),transparent calc(50% + .5px))}
.btn::after{
  content:"";position:absolute;left:0;bottom:0;
  width:var(--cut,14px);height:var(--cut,14px);z-index:6;pointer-events:none;
  background:linear-gradient(to bottom left,
    transparent calc(50% - .5px),rgba(27,131,153,.40) calc(50% - .5px),
    rgba(27,131,153,.40) calc(50% + .5px),transparent calc(50% + .5px))}
.btn.primary::after{background:linear-gradient(to bottom left,
    transparent calc(50% - .8px),rgba(255,255,255,.55) calc(50% - .8px),
    rgba(255,255,255,.55) calc(50% + .8px),transparent calc(50% + .8px))}

.rt-chips a{border-radius:0!important;background:#FFFFFF;border:1px solid rgba(22,42,60,.16);
  clip-path:polygon(0 0,100% 0,100% 100%,8px 100%,0 calc(100% - 8px));}
"""

_LIGHT_REPORT = Template("""
:root{
  color-scheme:light;
  --bg:$bg; --card:$surface;
  --line:$line; --line-2:$line; --line-brand:$line_brand;
  --ink:$ink; --ink-2:$ink2; --muted:$ink3; --faint:$ink3;
  --green:$ok; --green-soft:rgba(18,128,92,.12);
  --amber:$warn; --amber-soft:rgba(180,83,9,.12);
  --red:$bad; --red-soft:rgba(194,65,59,.12);
  --blue:$brand; --blue-soft:$brand_soft; --brand-ink:$brand_ink;
  --cyan:$brand_light;
}
body::before{background:
  radial-gradient(900px 520px at 88% -8%,$accent_soft,transparent 60%),
  radial-gradient(760px 480px at 0% 0%,$accent_soft2,transparent 62%)}
.card{background:linear-gradient(180deg,$surface,$surface2);
  border-color:var(--line-brand);
  box-shadow:inset 0 1px 0 rgba(255,255,255,.8),
    0 16px 40px -28px $accent_soft}
.top-act{background:var(--blue-soft);border-color:$line_brand}
h2.sec:before{background:linear-gradient(180deg,var(--blue),var(--cyan));
  box-shadow:0 0 9px $accent_soft}
.bcell, .kv div{background:rgba(255,255,255,.72);border-color:var(--line)}
.bar{background:$bar_rest}
.placeholder{background:rgba(255,255,255,.65);border-color:var(--line-brand)}
.chip{color:var(--green)}
.tag{color:var(--brand-ink)}
""")

# 每日看板（report.py）与界面同源但独立渲染：_LIGHT_REPORT 只换了变量和部分底色，
# 圆角、切角、按钮这些结构还是旧的。这里补上形状层。
_ARKNIGHTS_REPORT = """
/* 方舟语言禁圆角 */
*{border-radius:0!important}
/* 卡片切角 + 斜边描线（斜边没有 border 像素，只能画） */
.card{position:relative;border:1px solid transparent!important;
  background:linear-gradient(180deg,#FFFFFF,#FBFDFE) padding-box,
             rgba(22,42,60,.34) border-box!important;
  clip-path:polygon(0 0,100% 0,100% calc(100% - 20px),calc(100% - 20px) 100%,0 100%)}
.card::after{content:"";position:absolute;right:0;bottom:0;width:20px;height:20px;
  z-index:5;pointer-events:none;
  background:linear-gradient(to bottom right,transparent calc(50% - .5px),
    rgba(18,36,50,.34) calc(50% - .5px),rgba(18,36,50,.34) calc(50% + .5px),
    transparent calc(50% + .5px))}
.bcell,.kv div,.bcard,.placeholder{background:#FFFFFF!important;
  border-color:rgba(22,42,60,.16)!important}
/* .chip 在 report.py 里是绿底绿字，一屏能出现五六个（ACWR/TSB 这种中性指标也是绿），
   绿色就变成第二强调色了。压成中性钢青，绿色只留给真正的状态（环、增减）。 */
.chip{background:rgba(27,131,153,.10)!important;color:#0E4E5C!important}
.tag{background:rgba(27,131,153,.10)!important;color:#0E4E5C!important}
h2.sec:before{background:#1B8399!important;box-shadow:none!important}
.top-act{background:#FFFFFF!important;border-color:rgba(27,131,153,.36)!important;
  color:#0E4E5C!important}
/* 标题前的品牌徽标是内联 SVG（深蓝跑道），CSS 改不到内部色；
   换成和界面 kicker 一样的青方块，标题仍站在同一位置。 */
.ark-mark{display:inline-block;width:15px;height:15px;background:#1B8399;flex:none}
.brandline svg{display:none!important}
.top-act:active{background:rgba(27,131,153,.10)!important}
"""

_DARK_REPORT = Template("""
:root{
  --line-brand:$line_brand;
  --blue:$brand; --blue-soft:$brand_soft; --cyan:$brand_light;
}
body::before{background:
  radial-gradient(900px 520px at 88% -8%,$accent_soft,transparent 60%),
  radial-gradient(760px 480px at 0% 0%,$accent_soft2,transparent 62%)}
.card{background:linear-gradient(180deg,$surface2,$surface);
  border-color:var(--line-brand)}
.top-act{background:var(--blue-soft);border-color:var(--line-brand)}
h2.sec:before{background:linear-gradient(180deg,var(--blue),var(--cyan));
  box-shadow:0 0 9px $accent_soft}
.placeholder{border-color:var(--line-brand)}
""")

# 深空彩虹：直接使用参考图的颜色：深紫黑底 + 红/黄/绿/青/蓝实色块。
_STARRY_UI = """
:root{
  --rainbow-red:#E8474F; --rainbow-yellow:#F2C53D;
  --rainbow-green:#34D08C; --rainbow-cyan:#6ED8E0;
  --rainbow-blue:#2F8FD0;
}
body{background:var(--bg)}
body::before{
  background:
    radial-gradient(circle at 12% 12%,rgba(255,255,255,.62) 0 1px,transparent 1.6px),
    radial-gradient(circle at 27% 7%,rgba(255,255,255,.48) 0 1px,transparent 1.5px),
    radial-gradient(circle at 44% 16%,rgba(255,255,255,.58) 0 1px,transparent 1.6px),
    radial-gradient(circle at 63% 8%,rgba(255,255,255,.42) 0 1px,transparent 1.4px),
    radial-gradient(circle at 78% 21%,rgba(255,255,255,.55) 0 1px,transparent 1.5px),
    radial-gradient(circle at 91% 13%,rgba(255,255,255,.46) 0 1px,transparent 1.5px),
    radial-gradient(circle at 36% 34%,rgba(255,255,255,.32) 0 1px,transparent 1.4px),
    radial-gradient(circle at 86% 38%,rgba(255,255,255,.34) 0 1px,transparent 1.4px)}
/* 页头右侧的斜向色块；硬边切换，不做颜色过渡。 */
.page-head{isolation:isolate}
.page-head::after{content:"";position:absolute;right:-16px;top:-10px;
  width:148px;height:calc(100% + 20px);z-index:-1;pointer-events:none;
  opacity:.42;background:repeating-linear-gradient(135deg,
    #E8474F 0 14px,#F2C53D 14px 28px,#34D08C 28px 42px,
    #6ED8E0 42px 56px,#2F8FD0 56px 70px);
  clip-path:polygon(22% 0,100% 0,100% 100%,0 100%);
  -webkit-mask-image:linear-gradient(90deg,transparent,#000 38%);
  mask-image:linear-gradient(90deg,transparent,#000 38%)}
.page-head h1,.top h1{color:#F2C53D}
.kicker{color:#6ED8E0}
.rc-eyebrow::before{background:#E8474F!important}
.rc-panel,.card,.rc-load{border-color:var(--line-brand)}
.rc-panel::before,.card::before,.rc-load::before{content:"";position:absolute;left:0;right:0;
  top:0;height:4px;pointer-events:none;z-index:2;
  opacity:1;background:repeating-linear-gradient(90deg,
    #E8474F 0 20%,#F2C53D 20% 40%,#34D08C 40% 60%,
    #6ED8E0 60% 80%,#2F8FD0 80% 100%)}
.card.brand,.rc-hero-panel{background:var(--surface)}
@media(min-width:900px){.rc-load{background:var(--surface2)}}
.btn.primary{background:#F2C53D;color:#1A0B24;font-weight:700}
.rc-cell:nth-child(1) .spark polyline{stroke:#E8474F}
.rc-cell:nth-child(2) .spark polyline{stroke:#F2C53D}
.rc-cell:nth-child(3) .spark polyline{stroke:#34D08C}
.rc-cell:nth-child(4) .spark polyline{stroke:#6ED8E0}
.rc-day:nth-child(1) .bar{background:#E8474F}
.rc-day:nth-child(2) .bar{background:#F2C53D}
.rc-day:nth-child(3) .bar{background:#34D08C}
.rc-day:nth-child(4) .bar{background:#6ED8E0}
.rc-day:nth-child(5) .bar{background:#2F8FD0}
.rc-day:nth-child(6) .bar{background:#E8474F}
.rc-day:nth-child(7) .bar{background:#F2C53D}
.rc-day.on .bar{background:#F2C53D}
#rc-ring stop:first-child{stop-color:#F2C53D}
#rc-ring stop:last-child{stop-color:#F2C53D}
.rc-nap b{color:#F2C53D}
.rc-ai-warn{color:#F2C53D;background:rgba(232,71,79,.12)}
"""

_STARRY_REPORT = """
h1{color:#F2C53D}
h2.sec:before{background:#E8474F!important;box-shadow:none!important}
.top-act{background:rgba(232,71,79,.14);border-color:var(--line-brand);
  color:#F2C53D}
.card{border-color:var(--line-brand)}
"""

# 白底彩虹：六色按彩虹顺序排（红→橙→黄→绿→青→蓝）。色只用在色条、
# 柱子、趋势线和装饰上，文字一律用深色 ink，所以浅色底的黄色也不会糊。
_RAINBOW_UI = """
:root{
  --rb-red:#EF5B5B; --rb-orange:#F79A3E; --rb-yellow:#F2C230;
  --rb-green:#3DBE8B; --rb-cyan:#2BB3C9; --rb-blue:#4A7BE0;
}
body{background:var(--bg)}
body::before{background:none}
.page-head h1,.top h1{color:var(--ink)}
.kicker{color:var(--brand-ink)}
.rc-eyebrow::before{background:var(--brand)!important}
.rc-panel,.card,.rc-load{border-color:var(--line)}
.rc-panel::before,.card::before,.rc-load::before{content:"";position:absolute;left:0;right:0;
  top:0;height:4px;pointer-events:none;z-index:2;
  opacity:1;background:repeating-linear-gradient(90deg,
    #EF5B5B 0 16.66%,#F79A3E 16.66% 33.32%,#F2C230 33.32% 49.98%,
    #3DBE8B 49.98% 66.64%,#2BB3C9 66.64% 83.3%,#4A7BE0 83.3% 100%)}
.card.brand,.rc-hero-panel{background:var(--surface)}
@media(min-width:900px){.rc-load{background:var(--surface2)}}
.btn.primary{background:var(--brand);color:#FFFFFF;font-weight:600}
.rc-cell{background:var(--surface2)}
.rc-cell:nth-child(1) .spark polyline{stroke:var(--rb-red)}
.rc-cell:nth-child(2) .spark polyline{stroke:var(--rb-orange)}
.rc-cell:nth-child(3) .spark polyline{stroke:var(--rb-green)}
.rc-cell:nth-child(4) .spark polyline{stroke:var(--rb-blue)}
.rc-day:nth-child(1) .bar{background:var(--rb-red);opacity:.55}
.rc-day:nth-child(2) .bar{background:var(--rb-orange);opacity:.55}
.rc-day:nth-child(3) .bar{background:var(--rb-yellow);opacity:.55}
.rc-day:nth-child(4) .bar{background:var(--rb-green);opacity:.55}
.rc-day:nth-child(5) .bar{background:var(--rb-cyan);opacity:.55}
.rc-day:nth-child(6) .bar{background:var(--rb-blue);opacity:.55}
.rc-day:nth-child(7) .bar{background:#8B6FE0;opacity:.55}
.rc-day.on .bar{background:var(--brand);opacity:1}
.rc-ring circle:first-of-type{stroke:var(--line)}
#rc-ring stop:first-child{stop-color:#4A7BE0}
#rc-ring stop:last-child{stop-color:#3B6BD8}
.rc-ring text:last-of-type{fill:var(--ink-3)}
.rc-nap b{color:var(--brand-ink)}
.rc-ai-warn{color:#7A4A08;background:rgba(242,194,48,.18)}
.rc-js .rc-fold.rc-collapsed .rc-fold-clip::after{display:none}
"""

_RAINBOW_REPORT = """
h1{color:var(--ink)}
h2.sec:before{background:var(--brand)!important;box-shadow:none!important}
.top-act{background:var(--brand-soft);border-color:var(--line-brand);
  color:var(--brand-ink)}
.card{border-color:var(--line)}
"""

# 白底荧光绿：荧光色只做填充、柱子、高亮和光晕；文字全部用深绿或深色，
# 所以白底上不会出现荧光字发虚的问题。主按钮用荧光底 + 近黑字（10:1）。
_WHITE_GREEN_UI = """
body{background:var(--bg)}
body::before{background:none}
.card.brand,.rc-hero-panel{background:var(--surface);
  box-shadow:0 0 0 1px var(--line-brand),var(--e2)}
.rc-panel,.card{border-color:var(--line)}
.kicker{color:var(--brand-ink)}
.rc-eyebrow{color:var(--brand-ink)}
.rc-eyebrow::before{background:var(--brand)!important;box-shadow:0 0 8px -1px rgba(52,232,121,.8)}
.rc-load{background:var(--surface);border-color:var(--line)}
@media(min-width:900px){.rc-load{background:var(--surface)}}
.rc-cell,.rc-body .vital{background:var(--surface2)}
.rc-cell .k{color:var(--ink-3)}
.rc-cell .spark polyline{stroke:var(--brand-ink)}
#rc-ring stop:first-child{stop-color:#8BF5AE}
#rc-ring stop:last-child{stop-color:#34E879}
.rc-day .bar{background:rgba(52,232,121,.34)}
.rc-day.on .bar{background:var(--brand);box-shadow:0 0 16px -3px rgba(52,232,121,.75)}
.rc-plan-panel .rc-plan .when b{color:var(--brand-ink)}
.btn.primary{background:var(--brand);color:#0B1F12;font-weight:600}
.btn.primary:active{background:#22C55E}
.msg.u{color:#0B1F12}
"""

_WHITE_GREEN_REPORT = """
body::before{background:none}
.card{background:var(--surface);border-color:var(--line)}
h2.sec:before{background:var(--brand)!important;box-shadow:0 0 8px -1px rgba(52,232,121,.8)!important}
.top-act{background:var(--brand-soft);border-color:var(--line-brand);color:var(--brand-ink)}
"""


# 白紫：页面和卡片保持纯白，只让紫色做强调，不铺淡紫灰底。
_WHITE_PURPLE_UI = """
body{background:var(--bg)}
body::before{background:none}
.card.brand,.rc-hero-panel{background:var(--surface);
  box-shadow:0 0 0 1px var(--line-brand),var(--e2)}
.rc-panel,.card{border-color:var(--line)}
.rc-panel-hd .rc-win{color:var(--ink-3)}
.rc-eyebrow{color:var(--brand-ink)}
.rc-eyebrow::before{background:var(--brand)!important}
.kicker{color:var(--brand)}
.rc-load{background:var(--surface);border-color:var(--line)}
@media(min-width:900px){.rc-load{background:var(--surface)}}
.rc-cell,.rc-body .vital{background:var(--surface2)}
.rc-cell .k{color:var(--ink-3)}
.rc-cell .spark polyline{stroke:var(--brand)}
#rc-ring stop:first-child{stop-color:#C4B5FD}
#rc-ring stop:last-child{stop-color:#7C3AED}
.rc-day .bar{background:rgba(124,58,237,.13)}
.rc-day.on .bar{background:var(--brand);box-shadow:0 0 14px -4px rgba(124,58,237,.55)}
.rc-plan-panel .rc-plan .when b{color:var(--brand)}
.btn.primary{background:var(--brand);color:#FFFFFF}
.btn.primary:active{background:var(--brand-ink)}
"""

_WHITE_PURPLE_REPORT = """
body::before{background:none}
.card{background:var(--surface);border-color:var(--line)}
h2.sec:before{background:var(--brand)!important;box-shadow:none!important}
"""

# 赛博朋克：夜城暗黑底 + 微青网格 + 赛博电黄主焦点 + 霓虹青/洋红双色描边 + 45° 切角 HUD。
_CYBERPUNK_UI = """
body{background:
  radial-gradient(620px 360px at 92% -4%,rgba(255,42,109,.15),transparent 62%),
  radial-gradient(540px 380px at 4% 96%,rgba(0,240,255,.10),transparent 65%),
  var(--bg)}
body::before{background:
  linear-gradient(to right,rgba(0,240,255,.032) 1px,transparent 1px),
  linear-gradient(to bottom,rgba(0,240,255,.032) 1px,transparent 1px);
  background-size:42px 42px}
.page-head{isolation:isolate;border-bottom:1px solid rgba(0,240,255,.16);padding-bottom:10px}
.page-head::after{content:"";position:absolute;right:-12px;top:-6px;
  width:132px;height:calc(100% + 12px);z-index:-1;pointer-events:none;opacity:.34;
  background:repeating-linear-gradient(135deg,
    #FCEE0A 0 6px,transparent 6px 14px,
    #00F0FF 14px 17px,transparent 17px 26px,
    #FF2A6D 26px 30px,transparent 30px 42px);
  clip-path:polygon(26% 0,100% 0,100% 100%,0 100%);
  -webkit-mask-image:linear-gradient(90deg,transparent,#000 44%);
  mask-image:linear-gradient(90deg,transparent,#000 44%)}
.page-head h1,.top h1{color:#FCEE0A;letter-spacing:.6px;
  text-shadow:1.5px 0 0 rgba(0,240,255,.45),-1.5px 0 0 rgba(255,42,109,.38)}
.kicker{color:#00F0FF;letter-spacing:2.4px}
.kicker::before{content:"";display:inline-block;width:7px;height:7px;
  background:#FF2A6D;margin-right:7px;vertical-align:1px;
  box-shadow:0 0 8px rgba(255,42,109,.8)}
.rc-eyebrow{color:#00F0FF;letter-spacing:1.4px}
.rc-eyebrow::before,.sec-head h2::before{background:#FCEE0A!important;
  box-shadow:0 0 8px rgba(252,238,10,.7)}

/* 45° 切角 HUD 面板与顶沿霓虹扫描线 */
.card,.rc-panel,.rc-load,.row,.skinopt{position:relative;border-radius:2px!important}
.card,.rc-panel,.rc-load{--cut:14px;
  background:linear-gradient(180deg,#121524,#0D0F1A);
  border-color:rgba(0,240,255,.20);
  clip-path:polygon(0 0,100% 0,100% calc(100% - 14px),calc(100% - 14px) 100%,0 100%)}
.card.brand,.rc-hero-panel{
  background:
    radial-gradient(340px 190px at 88% -12%,rgba(255,42,109,.17),transparent 66%),
    radial-gradient(280px 170px at 8% 104%,rgba(0,240,255,.11),transparent 68%),
    linear-gradient(180deg,#15182B,#0E101C);
  border-color:rgba(252,238,10,.42)}
.card::before,.rc-panel::before,.rc-load::before{content:"";position:absolute;
  left:0;right:0;top:0;height:2px;z-index:2;pointer-events:none;
  background:linear-gradient(90deg,#00F0FF 0%,#FCEE0A 52%,#FF2A6D 100%);opacity:.85}
.card.flat::before,.card.flat::after{display:none!important}
.row,.skinopt{--cut:10px;border-color:rgba(0,240,255,.16);
  clip-path:polygon(0 0,100% 0,100% calc(100% - 10px),calc(100% - 10px) 100%,0 100%)}
.row.on,.skinopt.on{border-color:rgba(252,238,10,.52);
  box-shadow:inset 2px 0 0 #FCEE0A}
.card::after,.rc-panel::after,.rc-load::after,.row::after,.skinopt::after{
  content:"";position:absolute;right:0;bottom:0;
  width:var(--cut,14px);height:var(--cut,14px);z-index:6;pointer-events:none;
  background:linear-gradient(to bottom right,
    transparent calc(50% - .6px),rgba(0,240,255,.42) calc(50% - .6px),
    rgba(0,240,255,.42) calc(50% + .6px),transparent calc(50% + .6px))}
.card.brand::after,.rc-hero-panel::after,.skinopt.on::after{
  background:linear-gradient(to bottom right,
    transparent calc(50% - .6px),rgba(252,238,10,.65) calc(50% - .6px),
    rgba(252,238,10,.65) calc(50% + .6px),transparent calc(50% + .6px))}

/* 按钮、标签、分段控件与输入框 */
.btn{border-radius:2px!important;background:#171A2B;color:#00F0FF;
  border-color:rgba(0,240,255,.34);
  clip-path:polygon(0 0,100% 0,100% 100%,10px 100%,0 calc(100% - 10px))}
.btn.primary{background:#FCEE0A;color:#090A0F;border-color:#FCEE0A;font-weight:700;
  box-shadow:0 0 18px -4px rgba(252,238,10,.48)}
.btn.primary:active{background:#00F0FF;border-color:#00F0FF;color:#08090F}
.btn.ghost{background:transparent;border-color:rgba(0,240,255,.28);color:#B8C5E0}
.btn.danger{background:rgba(255,42,109,.12);border-color:rgba(255,42,109,.48);color:#FF2A6D}
.chip,.pill,.gaprow,.gd-tip,.gd-card,.gd-go,.gear,.skinbtn,.plan-hero,.wrow,.panel{border-radius:2px!important}
.plan-hero{position:relative;border-color:rgba(0,240,255,.22)!important;
  background:linear-gradient(180deg,#131626,#0E101C)!important;
  clip-path:polygon(0 0,100% 0,100% calc(100% - 14px),calc(100% - 14px) 100%,0 100%)}
.plan-hero::before{content:"";position:absolute;left:0;right:0;top:0;height:2px;pointer-events:none;
  background:linear-gradient(90deg,#00F0FF 0%,#FCEE0A 52%,#FF2A6D 100%);opacity:.85}
.wrow{border-color:rgba(0,240,255,.15)!important;background:linear-gradient(180deg,#121524,#0D0F1A)!important}
.wrow.today{border-color:rgba(252,238,10,.52)!important;box-shadow:inset 2px 0 0 #FCEE0A}
.pill.brand{background:#FCEE0A!important;color:#090A0F!important;font-weight:700}
.gd-card{border-color:rgba(252,238,10,.42)!important;background:linear-gradient(180deg,#141728,#0C0E18)!important;
  clip-path:polygon(0 0,100% 0,100% calc(100% - 16px),calc(100% - 16px) 100%,0 100%)}
.gd-go{background:#FCEE0A!important;color:#090A0F!important;font-weight:700!important}
.gear,.skinbtn{background:#171A2B!important;border-color:rgba(0,240,255,.28)!important;color:#00F0FF!important}
.chip{background:#171A2B;border-color:rgba(0,240,255,.22);color:#B8C5E0}
.chip.ok{border-color:rgba(5,255,161,.38);color:#05FFA1}
.seg{border-radius:2px;background:#10121E;border-color:rgba(0,240,255,.18)}
.seg a{border-radius:2px}
.seg a.ok{background:#FCEE0A;color:#090A0F;font-weight:600}
.tabs button{border-radius:2px;background:#10121E;border-color:rgba(0,240,255,.18)}
.tabs button.on{background:#FCEE0A;color:#090A0F;border-color:#FCEE0A;font-weight:700}
.msg.u{background:#FCEE0A;color:#090A0F;border-radius:2px}
.composer .send{background:#FCEE0A;color:#090A0F;border-radius:2px;font-weight:700}
.act{border-radius:2px;background:linear-gradient(180deg,#121524,#0D0F1A);
  border-color:rgba(0,240,255,.16)}
.act .ai,.row .ic{border-radius:2px;color:#00F0FF;border-color:rgba(0,240,255,.24)}
.row .go{color:#00F0FF}
.row .sw.on::before{background:#05FFA1!important;box-shadow:0 0 10px -2px rgba(5,255,161,.65)}
.skinnow{border-radius:2px!important;background:#FCEE0A!important;color:#090A0F!important;
  border-color:#FCEE0A!important;font-weight:700!important}
.rc-cell,.rc-body .vital,.fold,.ovrow{border-radius:2px;border-color:rgba(0,240,255,.14)}
.bar{border-radius:2px;background:rgba(0,240,255,.14)}
.bar i{border-radius:2px;background:linear-gradient(90deg,#00F0FF,#FCEE0A)}
input,select,textarea{border-radius:2px;background:#0C0E18;border-color:rgba(0,240,255,.24);color:#F2F6FF}
input:focus,select:focus,textarea:focus{border-color:#FCEE0A;box-shadow:0 0 0 2px rgba(252,238,10,.18)}

/* 恢复度环、趋势线与周跑量柱 */
#rc-ring stop:first-child{stop-color:#00F0FF}
#rc-ring stop:last-child{stop-color:#FCEE0A}
.rc-cell:nth-child(1) .spark polyline{stroke:#00F0FF}
.rc-cell:nth-child(2) .spark polyline{stroke:#FCEE0A}
.rc-cell:nth-child(3) .spark polyline{stroke:#FF2A6D}
.rc-cell:nth-child(4) .spark polyline{stroke:#05FFA1}
.rc-day .bar{background:rgba(0,240,255,.22);border-radius:2px}
.rc-day.on .bar{background:#FCEE0A;box-shadow:0 0 16px -3px rgba(252,238,10,.78)}
.rc-day.zero .bar{background:rgba(0,240,255,.10)}
.rc-load-chart polyline:first-of-type{stroke:#00F0FF}
.rc-load-chart polyline:last-of-type{stroke:#FF2A6D}
.rc-plan-panel .rc-plan .when b,.rc-nap b{color:#FCEE0A}
.rc-ai-warn{color:#FCEE0A;background:rgba(255,42,109,.14);border:1px solid rgba(255,42,109,.30)}
.foot .rc-foot{color:#00F0FF}
@media(min-width:900px){
  .rc-load{background:linear-gradient(168deg,#15182B,#0D0F1A);border-color:rgba(0,240,255,.20)}
}
"""

_CYBERPUNK_REPORT = """
body{background:
  radial-gradient(640px 360px at 90% -4%,rgba(255,42,109,.15),transparent 62%),
  radial-gradient(540px 360px at 4% 96%,rgba(0,240,255,.10),transparent 65%),
  #08090F}
body::before{background:
  linear-gradient(to right,rgba(0,240,255,.03) 1px,transparent 1px),
  linear-gradient(to bottom,rgba(0,240,255,.03) 1px,transparent 1px);
  background-size:42px 42px}
h1{color:#FCEE0A;text-shadow:1.5px 0 0 rgba(0,240,255,.45),-1.5px 0 0 rgba(255,42,109,.38)}
h2.sec:before{background:#FCEE0A!important;box-shadow:0 0 8px rgba(252,238,10,.7)!important}
.card{border-radius:2px!important;border-color:rgba(0,240,255,.22);
  background:linear-gradient(180deg,#141728,#0E101C);
  clip-path:polygon(0 0,100% 0,100% calc(100% - 14px),calc(100% - 14px) 100%,0 100%)}
.top-act{border-radius:2px;background:rgba(252,238,10,.14);border-color:rgba(252,238,10,.42);color:#FCEE0A}
.chip{border-radius:2px;color:#05FFA1}
.tag{border-radius:2px;color:#00F0FF}
"""


def _rgba(color: str, alpha: float) -> str:
    """把 #RRGGBB 转成带透明度的 rgba()，用于跟着皮肤走的描边。"""
    h = str(color).strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    except (ValueError, IndexError):
        return str(color)
    return f"rgba({r},{g},{b},{alpha:g})"


def _tokens(p: dict) -> dict:
    """在调色板上补派生 token，避免组件里再写死某一套皮肤的描边色。"""
    sub = dict(p)
    sub["ok_line"] = _rgba(p["ok"], .28)
    sub["warn_line"] = _rgba(p["warn"], .28)
    sub["bad_line"] = _rgba(p["bad"], .28)
    sub["cyan_line"] = _rgba(p["cyan"], .30)
    sub.setdefault("native_top", p["bg"])
    sub.setdefault("native_bottom", p["surface"])
    sub.setdefault("native_status", sub["native_top"])
    sub.setdefault("native_nav", sub["native_bottom"])
    # 原生底栏/状态栏上的强调色（tab 选中项）。**不能直接用 brand_ink**：
    # 浅色皮肤里 brand_ink 是「压在白底上的深青」，画到深墨底栏上等于看不见
    # （arknights 实机就是这个：选中项 #0E4E5C 贴在 #121A20 上）。
    sub.setdefault("native_accent", sub["brand_ink"])
    return sub


def css() -> str:
    """当前皮肤的覆盖 CSS；默认深空蓝返回空串。"""
    name = current()
    p = _PALETTES[name]
    if name == DARK:
        return ""
    sub = _tokens(p)
    style = (_LIGHT_TMPL if p["kind"] == "light" else _DARK_TMPL).substitute(sub)
    if name == ARKNIGHTS:
        from . import arkskin as _AK

        return style + _ARKNIGHTS_UI + _AK.CSS
    if name == STARRY:
        return style + _STARRY_UI
    if name == RAINBOW:
        return style + _RAINBOW_UI
    if name == WHITE_PURPLE:
        return style + _WHITE_PURPLE_UI
    if name == WHITE_GREEN:
        return style + _WHITE_GREEN_UI
    if name == CYBERPUNK:
        return style + _CYBERPUNK_UI
    return style


def report_css() -> str:
    """按日期看板（report.py）的皮肤覆盖。"""
    name = current()
    p = _PALETTES[name]
    if name == DARK:
        return ""
    sub = _tokens(p)
    style = (_LIGHT_REPORT if p["kind"] == "light" else _DARK_REPORT).substitute(sub)
    if name == STARRY:
        return style + _STARRY_REPORT
    if name == RAINBOW:
        return style + _RAINBOW_REPORT
    if name == WHITE_PURPLE:
        return style + _WHITE_PURPLE_REPORT
    if name == WHITE_GREEN:
        return style + _WHITE_GREEN_REPORT
    if name == ARKNIGHTS:
        return style + _ARKNIGHTS_REPORT
    if name == CYBERPUNK:
        return style + _CYBERPUNK_REPORT
    return style

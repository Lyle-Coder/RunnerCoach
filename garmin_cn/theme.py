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
XMAS = "xmas"
ARKNIGHTS = "arknights"
OBSIDIAN_BLUE = "obsidian_blue"
CLOUD_BLUE = "cloud_blue"
AURORA_DUSK = "aurora_dusk"
WARM_QUARTZ = "warm_quartz"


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
    OBSIDIAN_BLUE: _p(
        id=OBSIDIAN_BLUE, kind="dark", name="星曜灰蓝",
        desc="曜石炭灰底，配柔亮天蓝与淡紫微光",
        dots=("#131314", "#1E1F20", "#8AB4F8", "#C58AF9"),
        bg="#131314", surface="#1E1F20", surface2="#282A2C", surface3="#333537",
        line="rgba(255,255,255,.08)", line_brand="rgba(138,180,248,.34)",
        line_strong="rgba(255,255,255,.16)",
        ink="#E3E3E3", ink2="#C4C7C5", ink3="#9AA0A6", ink_inv="#062E6F",
        brand="#8AB4F8", brand_soft="rgba(138,180,248,.16)",
        brand_ink="#A8C7FA", brand_light="#D2E3FC",
        cyan="#C58AF9", cyan_soft="rgba(197,138,249,.14)",
        ok="#81C995", warn="#FDD663", bad="#F28B82", blue="#8AB4F8",
        map="#E3E3E3",
        e1="0 1px 0 rgba(255,255,255,.04) inset,0 6px 20px -12px rgba(0,0,0,.88)",
        e2="0 1px 0 rgba(168,199,250,.14) inset,0 0 0 1px rgba(138,180,248,.28),0 20px 44px -26px rgba(66,133,244,.34)",
        accent_soft="rgba(66,133,244,.12)", accent_soft2="rgba(197,138,249,.09)",
        accent_dark="#A8C7FA", bg_rgb="19,19,20",
        skel1="#252729", skel2="#303235",
        bar_rest="rgba(138,180,248,.18)", brand_a20="rgba(138,180,248,.22)",
        brand_a75="rgba(138,180,248,.75)", brand_a18="rgba(138,180,248,.16)",
        native_top="#131314", native_bottom="#1E1F20",
        native_status="#131314", native_nav="#1E1F20",
        native_accent="#A8C7FA",
    ),
    AURORA_DUSK: _p(
        id=AURORA_DUSK, kind="dark", name="极光暮蓝",
        desc="深邃暮蓝炭底，配电蓝、薰衣紫与微霞渐变",
        dots=("#0E1018", "#7C9EFF", "#B692F6", "#E57385"),
        bg="#0E1018", surface="#161925", surface2="#1F2334", surface3="#2A2F45",
        line="rgba(196,204,255,.09)", line_brand="rgba(143,168,255,.34)",
        line_strong="rgba(196,204,255,.17)",
        ink="#EEF1FA", ink2="#BDC4DC", ink3="#8D95B5", ink_inv="#FFFFFF",
        brand="#7C9EFF", brand_soft="rgba(124,158,255,.15)",
        brand_ink="#A9C2FF", brand_light="#C4A7FF",
        cyan="#B692F6", cyan_soft="rgba(182,146,246,.14)",
        ok="#5CD6A4", warn="#F6B756", bad="#E57385", blue="#7C9EFF",
        map="#EEF1FA",
        e1="0 1px 0 rgba(255,255,255,.04) inset,0 8px 24px -14px rgba(0,0,0,.90)",
        e2="0 1px 0 rgba(196,167,255,.16) inset,0 0 0 1px rgba(143,168,255,.30),0 20px 44px -26px rgba(155,114,203,.42)",
        accent_soft="rgba(66,133,244,.13)", accent_soft2="rgba(217,101,112,.09)",
        accent_dark="#C4A7FF", bg_rgb="14,16,24",
        skel1="#1E2232", skel2="#2A2F46",
        bar_rest="rgba(124,158,255,.20)", brand_a20="rgba(124,158,255,.22)",
        brand_a75="rgba(182,146,246,.78)", brand_a18="rgba(124,158,255,.16)",
        native_top="#0E1018", native_bottom="#161925",
        native_status="#0E1018", native_nav="#161925",
        native_accent="#A9C2FF",
    ),
    CLOUD_BLUE: _p(
        id=CLOUD_BLUE, kind="light", name="云瓷蓝",
        desc="柔和瓷蓝雾底 + 纯白浮卡，清透耐看",
        dots=("#F0F4F9", "#FFFFFF", "#0B57D0", "#7CACF8"),
        bg="#F0F4F9", surface="#FFFFFF", surface2="#E9EEF6", surface3="#D3E3FD",
        line="rgba(31,31,31,.08)", line_brand="rgba(11,87,208,.28)",
        line_strong="rgba(31,31,31,.16)",
        ink="#1F1F1F", ink2="#444746", ink3="#5F6368", ink_inv="#FFFFFF",
        brand="#0B57D0", brand_soft="rgba(11,87,208,.10)",
        brand_ink="#0B57D0", brand_light="#7CACF8",
        cyan="#6F5CE6", cyan_soft="rgba(111,92,230,.11)",
        ok="#146C2E", warn="#B06000", bad="#B3261E", blue="#0B57D0",
        map="#0B57D0",
        e1="0 1px 2px rgba(31,31,31,.05),0 6px 18px -12px rgba(11,87,208,.12)",
        e2="0 0 0 1px rgba(11,87,208,.20),0 18px 40px -26px rgba(11,87,208,.24)",
        accent_soft="rgba(11,87,208,.08)", accent_soft2="rgba(111,92,230,.06)",
        accent_dark="#0842A0", bg_rgb="240,244,249",
        skel1="#DCE5F2", skel2="#E9EEF6",
        bar_rest="rgba(11,87,208,.12)", brand_a20="rgba(11,87,208,.20)",
        brand_a75="rgba(11,87,208,.72)", brand_a18="rgba(11,87,208,.15)",
        native_top="#F0F4F9", native_bottom="#FFFFFF",
        native_status="#F0F4F9", native_nav="#FFFFFF",
        native_accent="#0B57D0",
    ),
    WARM_QUARTZ: _p(
        id=WARM_QUARTZ, kind="light", name="暖玉雾白",
        desc="温润石白底 + 暖砂格面，配沉静靛紫点缀",
        dots=("#F8F5F0", "#FFFFFF", "#4958C8", "#8B5CF6"),
        bg="#F8F5F0", surface="#FFFFFF", surface2="#EFEAE3", surface3="#E5DFD7",
        line="rgba(48,42,36,.09)", line_brand="rgba(73,88,200,.28)",
        line_strong="rgba(48,42,36,.17)",
        ink="#211E1B", ink2="#524C46", ink3="#6D655E", ink_inv="#FFFFFF",
        brand="#4958C8", brand_soft="rgba(73,88,200,.10)",
        brand_ink="#3946A8", brand_light="#9AA5F5",
        cyan="#8B5CF6", cyan_soft="rgba(139,92,246,.11)",
        ok="#1E7E4E", warn="#B46209", bad="#C93636", blue="#4958C8",
        map="#3946A8",
        e1="0 1px 2px rgba(48,42,36,.05),0 6px 18px -12px rgba(73,88,200,.12)",
        e2="0 0 0 1px rgba(73,88,200,.20),0 18px 40px -26px rgba(73,88,200,.24)",
        accent_soft="rgba(73,88,200,.08)", accent_soft2="rgba(139,92,246,.07)",
        accent_dark="#3946A8", bg_rgb="248,245,240",
        skel1="#E5DFD7", skel2="#EFEAE3",
        bar_rest="rgba(73,88,200,.12)", brand_a20="rgba(73,88,200,.20)",
        brand_a75="rgba(73,88,200,.72)", brand_a18="rgba(73,88,200,.15)",
        native_top="#F8F5F0", native_bottom="#FFFFFF",
        native_status="#F8F5F0", native_nav="#FFFFFF",
        native_accent="#4958C8",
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

# 皮肤选择页要在右侧画一条「预览」：底色 + 轨迹色 + 强调点。所以除了
# id/name/desc/dots，还得把 bg/surface/brand/cyan 带出去 —— 只给 dots 的话
# 预览只能靠猜色，十套皮肤会画成一模一样的蓝（踩过）。
THEMES = tuple(
    {k: _PALETTES[t][k] for k in ("id", "name", "desc", "dots")}
    | {k: _PALETTES[t].get(k, "") for k in ("bg", "surface", "brand", "cyan")}
    for t in (DARK, OBSIDIAN_BLUE, AURORA_DUSK, FOREST, TWILIGHT,
              CLOUD_BLUE, WARM_QUARTZ, WHITE_ORANGE, FOG_BLUE,
              WHITE_PURPLE, WHITE_GREEN, XMAS, ARKNIGHTS))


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
.rb .rb-mu .sil{fill:rgba(15,23,42,.12)}
.rb .rb-mu .ms{fill:rgba(15,23,42,.22)}
.rb .rb-mu .m2{fill:var(--brand);opacity:.40}
.rb .rb-mu .m1{fill:var(--brand);opacity:.82}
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
:root{--native-chamfer:1}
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
  --bg:$bg; --card:$surface; --surface:$surface; --surface-2:$surface2;
  --line:$line; --line-2:$line; --line-brand:$line_brand;
  --ink:$ink; --ink-2:$ink2; --muted:$ink3; --faint:$ink3; --ink-3:$ink3;
  --green:$ok; --green-soft:rgba(18,128,92,.12);
  --amber:$warn; --amber-soft:rgba(180,83,9,.12);
  --red:$bad; --red-soft:rgba(194,65,59,.12);
  --blue:$brand; --blue-soft:$brand_soft; --brand:$brand; --brand-soft:$brand_soft;
  --brand-ink:$brand_ink; --cyan:$brand_light;
  --native-top:$native_top; --native-bottom:$native_bottom;
  --native-status:$native_status; --native-nav:$native_nav;
  --native-accent:$native_accent;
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
  --bg:$bg; --card:$surface; --surface:$surface; --surface-2:$surface2;
  --line:$line; --line-2:$line; --line-brand:$line_brand;
  --ink:$ink; --ink-2:$ink2; --muted:$ink3; --faint:$ink3; --ink-3:$ink3;
  --green:$ok; --amber:$warn; --red:$bad;
  --blue:$brand; --blue-soft:$brand_soft; --brand:$brand; --brand-soft:$brand_soft;
  --brand-ink:$brand_ink; --cyan:$brand_light;
  --native-top:$native_top; --native-bottom:$native_bottom;
  --native-status:$native_status; --native-nav:$native_nav;
  --native-accent:$native_accent;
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

# 星曜灰蓝：柔顺中性曜石灰底 + 淡蓝紫星光微晕 + 高对比浅蓝主按钮（Material 3 暗色质感）
_OBSIDIAN_BLUE_UI = """
body{background:
  radial-gradient(680px 380px at 84% -8%,rgba(66,133,244,.12),transparent 62%),
  radial-gradient(560px 340px at 12% 2%,rgba(197,138,249,.08),transparent 64%),
  var(--bg)}
body::before{background:none}
.card.brand,.rc-hero-panel{
  background:
    radial-gradient(360px 200px at 88% -12%,rgba(138,180,248,.14),transparent 68%),
    radial-gradient(280px 160px at 10% 100%,rgba(197,138,249,.09),transparent 68%),
    linear-gradient(180deg,#232528,#1E1F20);
  border-color:rgba(138,180,248,.28)}
.rc-eyebrow::before,.sec-head h2::before{
  background:linear-gradient(180deg,#8AB4F8,#C58AF9)!important}
.kicker{color:#A8C7FA}
.btn.primary,.composer .send{background:#A8C7FA;color:#062E6F;font-weight:600}
.btn.primary:active,.composer .send:active{background:#8AB4F8}
.seg a.ok,.tabs button.on,.pill.brand{background:#004A77;color:#C2E7FF;border-color:rgba(138,180,248,.34)}
.msg.u{background:#004A77;color:#C2E7FF}
.bar i{background:linear-gradient(90deg,#8AB4F8,#C58AF9)}
#rc-ring stop:first-child{stop-color:#8AB4F8}
#rc-ring stop:last-child{stop-color:#C58AF9}
.rc-day.on .bar{background:#8AB4F8;box-shadow:0 0 16px -4px rgba(138,180,248,.70)}
.rc-load-chart polyline:first-of-type{stroke:#8AB4F8}
.rc-load-chart polyline:last-of-type{stroke:#C58AF9}
.rc-cell:nth-child(1) .spark polyline{stroke:#8AB4F8}
.rc-cell:nth-child(2) .spark polyline{stroke:#C58AF9}
.rc-cell:nth-child(3) .spark polyline{stroke:#81C995}
.rc-cell:nth-child(4) .spark polyline{stroke:#7FCFFF}
"""

_OBSIDIAN_BLUE_REPORT = """
body{background:
  radial-gradient(720px 400px at 86% -8%,rgba(66,133,244,.12),transparent 62%),
  #131314}
.card{background:linear-gradient(180deg,#222427,#1E1F20);border-color:rgba(138,180,248,.22)}
h2.sec:before{background:linear-gradient(180deg,#8AB4F8,#C58AF9)!important;box-shadow:none!important}
"""

# 极光暮蓝：深邃暮蓝底 + 蓝/紫/微霞三色柔光星芒渐变
_AURORA_DUSK_UI = """
body{background:
  radial-gradient(640px 360px at 86% -6%,rgba(66,133,244,.15),transparent 62%),
  radial-gradient(540px 320px at 14% -4%,rgba(155,114,203,.13),transparent 64%),
  radial-gradient(480px 300px at 90% 96%,rgba(217,101,112,.09),transparent 66%),
  var(--bg)}
body::before{background:none}
.card.brand,.rc-hero-panel{
  background:
    radial-gradient(360px 210px at 88% -14%,rgba(124,158,255,.18),transparent 68%),
    radial-gradient(280px 180px at 8% 106%,rgba(229,115,133,.12),transparent 68%),
    linear-gradient(180deg,#1B1F30,#161925);
  border-color:rgba(143,168,255,.32)}
.rc-hero-panel::before,.card.brand::before{content:"";position:absolute;left:0;right:0;top:0;
  height:2px;pointer-events:none;z-index:2;opacity:.88;
  background:linear-gradient(90deg,#5B8DEF 0%,#B692F6 54%,#E57385 100%)}
.rc-eyebrow::before,.sec-head h2::before{
  background:linear-gradient(180deg,#7C9EFF,#B692F6)!important}
.kicker{color:#B692F6}
.btn.primary,.composer .send{
  background:linear-gradient(135deg,#4C7EFF,#8B5CF6);color:#FFFFFF;font-weight:600;border-color:transparent}
.seg a.ok,.tabs button.on,.pill.brand{
  background:linear-gradient(135deg,#4C7EFF,#8B5CF6);color:#FFFFFF;border-color:transparent}
.msg.u{background:linear-gradient(135deg,#3B66DC,#754CE0);color:#FFFFFF}
.bar i{background:linear-gradient(90deg,#5B8DEF,#B692F6,#E57385)}
#rc-ring stop:first-child{stop-color:#7C9EFF}
#rc-ring stop:last-child{stop-color:#E57385}
.rc-day.on .bar{background:linear-gradient(180deg,#B692F6,#7C9EFF);
  box-shadow:0 0 16px -4px rgba(182,146,246,.75)}
.rc-load-chart polyline:first-of-type{stroke:#7C9EFF}
.rc-load-chart polyline:last-of-type{stroke:#E57385}
.rc-cell:nth-child(1) .spark polyline{stroke:#7C9EFF}
.rc-cell:nth-child(2) .spark polyline{stroke:#B692F6}
.rc-cell:nth-child(3) .spark polyline{stroke:#E57385}
.rc-cell:nth-child(4) .spark polyline{stroke:#5CD6A4}
"""

_AURORA_DUSK_REPORT = """
body{background:
  radial-gradient(680px 380px at 86% -6%,rgba(66,133,244,.14),transparent 62%),
  radial-gradient(540px 320px at 14% -4%,rgba(155,114,203,.12),transparent 64%),
  #0E1018}
.card{background:linear-gradient(180deg,#1B1F30,#161925);border-color:rgba(143,168,255,.26)}
h2.sec:before{background:linear-gradient(180deg,#7C9EFF,#B692F6)!important;box-shadow:none!important}
"""

# 云瓷蓝：柔瓷雾蓝底 + 纯白浮卡 + 冰蓝选中态（Material 3 浅色质感）
_CLOUD_BLUE_UI = """
body{background:
  radial-gradient(720px 380px at 86% -8%,rgba(11,87,208,.07),transparent 62%),
  radial-gradient(520px 300px at 8% 0%,rgba(111,92,230,.05),transparent 64%),
  var(--bg)}
body::before{background:none}
.card.brand,.rc-hero-panel{
  background:
    radial-gradient(360px 200px at 88% -12%,rgba(124,172,248,.16),transparent 68%),
    linear-gradient(180deg,#FFFFFF,#F8FAFD);
  border-color:rgba(11,87,208,.20)}
.rc-eyebrow::before,.sec-head h2::before{
  background:linear-gradient(180deg,#1A73E8,#6F5CE6)!important}
.kicker{color:#0B57D0}
.seg{background:#E9EEF6;border-color:rgba(31,31,31,.07)}
.seg a.ok,.tabs button.on,.pill.brand{background:#D3E3FD;color:#041E49;border-color:rgba(11,87,208,.22);font-weight:600}
.msg.u{background:#D3E3FD;color:#041E49}
.bar i{background:linear-gradient(90deg,#1A73E8,#6F5CE6)}
#rc-ring stop:first-child{stop-color:#7CACF8}
#rc-ring stop:last-child{stop-color:#0B57D0}
.rc-day.on .bar{background:#0B57D0;box-shadow:0 0 14px -4px rgba(11,87,208,.55)}
.rc-load-chart polyline:first-of-type{stroke:#0B57D0}
.rc-load-chart polyline:last-of-type{stroke:#6F5CE6}
"""

_CLOUD_BLUE_REPORT = """
body::before{background:none}
.card{background:#FFFFFF;border-color:rgba(31,31,31,.09)}
h2.sec:before{background:linear-gradient(180deg,#1A73E8,#6F5CE6)!important;box-shadow:none!important}
"""

# 暖玉雾白：温润石白底 + 暖砂次级底 + 沉静靛紫强调
_WARM_QUARTZ_UI = """
body{background:
  radial-gradient(720px 380px at 86% -8%,rgba(73,88,200,.07),transparent 62%),
  radial-gradient(520px 300px at 10% 0%,rgba(139,92,246,.05),transparent 64%),
  var(--bg)}
body::before{background:none}
.card.brand,.rc-hero-panel{
  background:
    radial-gradient(360px 200px at 88% -12%,rgba(139,92,246,.11),transparent 68%),
    linear-gradient(180deg,#FFFFFF,#FAF8F5);
  border-color:rgba(73,88,200,.22)}
.rc-eyebrow::before,.sec-head h2::before{
  background:linear-gradient(180deg,#4958C8,#8B5CF6)!important}
.kicker{color:#3946A8}
.seg{background:#EFEAE3;border-color:rgba(48,42,36,.08)}
.seg a.ok,.tabs button.on,.pill.brand{background:#E3E6FC;color:#1D2466;border-color:rgba(73,88,200,.24);font-weight:600}
.msg.u{background:#E3E6FC;color:#1D2466}
.bar i{background:linear-gradient(90deg,#4958C8,#8B5CF6)}
#rc-ring stop:first-child{stop-color:#9AA5F5}
#rc-ring stop:last-child{stop-color:#4958C8}
.rc-day.on .bar{background:#4958C8;box-shadow:0 0 14px -4px rgba(73,88,200,.52)}
.rc-load-chart polyline:first-of-type{stroke:#4958C8}
.rc-load-chart polyline:last-of-type{stroke:#8B5CF6}
"""

_WARM_QUARTZ_REPORT = """
body::before{background:none}
.card{background:#FFFFFF;border-color:rgba(48,42,36,.09)}
h2.sec:before{background:linear-gradient(180deg,#4958C8,#8B5CF6)!important;box-shadow:none!important}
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
    if name == WHITE_PURPLE:
        return style + _WHITE_PURPLE_UI
    if name == WHITE_GREEN:
        return style + _WHITE_GREEN_UI
    if name == OBSIDIAN_BLUE:
        return style + _OBSIDIAN_BLUE_UI
    if name == AURORA_DUSK:
        return style + _AURORA_DUSK_UI
    if name == CLOUD_BLUE:
        return style + _CLOUD_BLUE_UI
    if name == WARM_QUARTZ:
        return style + _WARM_QUARTZ_UI
    return style


def report_css() -> str:
    """按日期看板（report.py）的皮肤覆盖。"""
    name = current()
    p = _PALETTES[name]
    if name == DARK:
        return ""
    sub = _tokens(p)
    style = (_LIGHT_REPORT if p["kind"] == "light" else _DARK_REPORT).substitute(sub)
    if name == WHITE_PURPLE:
        return style + _WHITE_PURPLE_REPORT
    if name == WHITE_GREEN:
        return style + _WHITE_GREEN_REPORT
    if name == ARKNIGHTS:
        return style + _ARKNIGHTS_REPORT
    if name == OBSIDIAN_BLUE:
        return style + _OBSIDIAN_BLUE_REPORT
    if name == AURORA_DUSK:
        return style + _AURORA_DUSK_REPORT
    if name == CLOUD_BLUE:
        return style + _CLOUD_BLUE_REPORT
    if name == WARM_QUARTZ:
        return style + _WARM_QUARTZ_REPORT
    return style

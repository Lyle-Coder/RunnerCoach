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

# 皮肤选择页要在右侧画一条「预览」：底色 + 轨迹色 + 强调点。所以除了
# id/name/desc/dots，还得把 bg/surface/brand/cyan 带出去 —— 只给 dots 的话
# 预览只能靠猜色，十套皮肤会画成一模一样的蓝（踩过）。
THEMES = tuple(
    {k: _PALETTES[t][k] for k in ("id", "name", "desc", "dots")}
    | {k: _PALETTES[t].get(k, "") for k in ("bg", "surface", "brand", "cyan")}
    for t in (DARK, FOREST, TWILIGHT, WHITE_ORANGE, FOG_BLUE,
              WHITE_PURPLE, WHITE_GREEN, STARRY, RAINBOW, XMAS))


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
              "native_status", "native_nav"):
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
    return sub


def css() -> str:
    """当前皮肤的覆盖 CSS；默认深空蓝返回空串。"""
    name = current()
    p = _PALETTES[name]
    if name == DARK:
        return ""
    sub = _tokens(p)
    style = (_LIGHT_TMPL if p["kind"] == "light" else _DARK_TMPL).substitute(sub)
    if name == STARRY:
        return style + _STARRY_UI
    if name == RAINBOW:
        return style + _RAINBOW_UI
    if name == WHITE_PURPLE:
        return style + _WHITE_PURPLE_UI
    if name == WHITE_GREEN:
        return style + _WHITE_GREEN_UI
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
    return style

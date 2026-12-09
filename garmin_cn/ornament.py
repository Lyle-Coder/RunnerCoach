# -*- coding: utf-8 -*-
"""主题装饰层：贴图与背景雪。

为什么单独一个模块
------------------
`theme.py` 只管 token（颜色/字阶）。装饰是**图形资源 + 摆位规则**，塞进
theme 会把那个文件撑成杂物间；而且贴图要能被导出图复用（同一份 SVG）。

四条约束（都是踩过的坑）：

1. **只露一半，不压字**。手机内容区两侧只有 16px 留白，贴图必须主要待在
   屏外（`bleed`），只露 30～40px。否则一律盖住卡片。
2. **z-index 在内容之上**（3）。放下面会被卡片的不透明底完全遮住。
3. **雪要真的在下落**：每颗给负的 top + 负 delay，循环里各自处在不同高度，
   首帧就有分布；只靠 `animation` 从视口外起步会「看着像没雪」。
4. **动效可关**。`prefers-reduced-motion` 一行停掉，静态点保留。

新增主题只要在 `ART` 里加一条，页面与导出图同时生效。
"""
from __future__ import annotations

# 每个主题的装饰配置；没配置 = 不加任何装饰（默认皮肤零开销）
ART: dict[str, dict] = {
    "xmas": {
        "snow": 46,
        "glow": True,
        # (资源, 位置, 尺寸, 旋转, 出血比例)
        "slots": (
            ("wreath", "left", 88, -6, 0.64),
            ("cane", "right", 96, 14, 0.74),
            ("bauble", "right-t", 52, 0, 0.16),
            ("bell", "left-b", 64, -16, 0.70),
            ("gift", "right-b", 84, -7, 0.68),
        ),
        # 按页面调度槽位：add 加、drop 撤。
        # 教练页 drop 礼物盒——它为右下角而设，正好被 Lottie 圣诞老人压住，
        # 两个红块叠在一起看不清谁是谁（2026-12-08）。
        "pages": {"COACH": {"drop": ("gift",)}},
    },
}


def _snow(n: int) -> str:
    """雪花：负 top + 负 delay，循环里天然分布在不同高度。"""
    parts = []
    for i in range(n):
        left = (i * 37 + 11) % 100
        top = -((i * 7) % 90)          # 负值：从屏幕上方不同高度出发
        delay = (i * 1.9) % 24
        dur = 16 + (i * 3) % 16
        size = 3 if i % 4 else 4
        parts.append(
            f'<i style="left:{left}%;top:{top}%;animation-delay:-{delay:.1f}s;'
            f'animation-duration:{dur}s;width:{size}px;height:{size}px"></i>')
    return '<div class="rc-orn-snow">' + "".join(parts) + "</div>"


def _icon(name: str, cls: str = "x") -> str:
    """贴图。全部手绘 SVG：不规则形状、单文件无请求、可随主题换色。"""
    if name == "cane":
        return ('<svg class="rc-orn-i" viewBox="0 0 96 150" fill="none">'
                '<defs><pattern id="rcCaneP" width="12" height="12" '
                'patternUnits="userSpaceOnUse" patternTransform="rotate(28)">'
                '<rect width="12" height="12" fill="#C8283C"/>'
                '<rect width="6" height="12" fill="#FFF6EE"/></pattern></defs>'
                '<path d="M28 131V45a26 26 0 0 1 52 0v6" stroke="url(#rcCaneP)" '
                'stroke-width="17" stroke-linecap="round"/></svg>')
    if name == "wreath":
        # 圣诞花环：粗环 + 外圈针叶 + 红果 + 顶部蝴蝶结
        return ('<svg class="rc-orn-i" viewBox="0 0 100 100" fill="none">'
                '<circle cx="50" cy="54" r="29" stroke="#2C5B3D" stroke-width="13"/>'
                '<circle cx="50" cy="54" r="29" stroke="#3C7A52" stroke-width="6" '
                'stroke-dasharray="7 5" opacity=".85"/>'
                '<circle cx="23" cy="44" r="4.4" fill="#C8283C"/>'
                '<circle cx="77" cy="48" r="4" fill="#C8283C"/>'
                '<circle cx="57" cy="81" r="4.4" fill="#C8283C"/>'
                '<circle cx="37" cy="80" r="3.4" fill="#E8B44A"/>'
                '<path d="M50 16c-7 0-12-3-12-7s6-6 9-3 3 6 3 10z" fill="#E8B44A"/>'
                '<path d="M50 16c7 0 12-3 12-7s-6-6-9-3-3 6-3 10z" fill="#F0C460"/>'
                '</svg>')
    if name == "bauble":
        # 树挂件：玻璃球 + 金盖 + 挂环 + 高光
        return ('<svg class="rc-orn-i" viewBox="0 0 54 82" fill="none">'
                '<path d="M27 2v10" stroke="#E8B44A" stroke-width="2"/>'
                '<rect x="20" y="10" width="14" height="9" rx="3" fill="#E8B44A"/>'
                '<defs><radialGradient id="rcBallShade" cx=".35" cy=".3" r=".85">'
                '<stop offset="0" stop-color="#FFFFFF" stop-opacity=".30"/>'
                '<stop offset="1" stop-color="#5A0E16" stop-opacity=".5"/>'
                '</radialGradient></defs>'
                '<circle cx="27" cy="52" r="26" fill="#C8283C"/>'
                '<circle cx="27" cy="52" r="26" fill="url(#rcBallShade)"/>'
                '<path d="M15 34c-4 6-5 13-4 19" stroke="#FFF1C9" '
                'stroke-width="3.4" stroke-linecap="round" opacity=".55"/></svg>')
    if name == "bell":
        return ('<svg class="rc-orn-i" viewBox="0 0 78 82" fill="none">'
                '<path d="M39 8c3 0 5 2 5 5v3c11 3 18 13 18 25v14l7 9H9l7-9V41'
                'c0-12 7-22 18-25v-3c0-3 2-5 5-5z" fill="#E8B44A"/>'
                '<path d="M39 8c3 0 5 2 5 5v3c11 3 18 13 18 25v14l7 9H9l7-9V41'
                'c0-12 7-22 18-25v-3c0-3 2-5 5-5z" stroke="#8C5A1E" '
                'stroke-width="1.4" opacity=".65"/>'
                '<circle cx="39" cy="70" r="5" fill="#C8283C"/>'
                '<path d="M30 26c-4 5-6 11-6 17" stroke="#FFF1C9" '
                'stroke-width="2" stroke-linecap="round" opacity=".7"/></svg>')
    if name == "gift":
        return ('<svg class="rc-orn-i" viewBox="0 0 92 88" fill="none">'
                '<rect x="10" y="34" width="72" height="48" rx="5" fill="#C8283C"/>'
                '<rect x="6" y="24" width="80" height="16" rx="4" fill="#A81F31"/>'
                '<rect x="38" y="24" width="16" height="58" fill="#E8B44A"/>'
                '<path d="M46 24c-10 0-18-5-18-11s8-9 12-5c4 4 6 10 6 16z" '
                'fill="#E8B44A"/>'
                '<path d="M46 24c10 0 18-5 18-11s-8-9-12-5c-4 4-6 10-6 16z" '
                'fill="#F0C460"/></svg>')
    return ""


def _slots(items) -> str:
    out = []
    for name, where, size, rot, bleed in items or ():
        off = size * bleed
        pos = {
            "left": f"left:-{off:.0f}px;top:150px",
            "left-b": f"left:-{off:.0f}px;bottom:126px",
            "right": f"right:-{off:.0f}px;top:132px",
            "right-t": f"right:-{off:.0f}px;top:18px",
            "right-b": f"right:-{off:.0f}px;bottom:104px",
            # 从右下角「探出身子」：整个人往下推，只留上半身在屏内
            "corner-r": f"right:-{off:.0f}px;bottom:-54px",
        }.get(where, "")
        out.append(f'<span class="rc-orn-slot" style="{pos};width:{size}px;'
                   f'transform:rotate({rot}deg)">{_icon(name)}</span>')
    return "".join(out)


def layer(theme: str = "", kicker: str = "") -> str:
    """背景层 + 边缘贴图。没有配置的主题返回空串（零开销）。

    `kicker` 用来判断当前是哪一页（页头的「PLAN · 训练计划」这种），
    某些贴图只在特定页面出现——比如圣诞老人只坐在教练页。
    """
    cfg = ART.get(str(theme or ""))
    if not cfg:
        return ""
    # 光晕在底层（贴着页面背景），雪单独一层放到最上面——雪要是留在底层，
    # 卡片一挡就全看不见了（用户 2026-12-07 反馈「有的雪跑到页面后边」）。
    bits = ['<div class="rc-orn-bg" aria-hidden="true">']
    if cfg.get("glow"):
        bits.append('<div class="rc-orn-glow"></div>')
    bits.append("</div>")
    bits.append(_snow(int(cfg.get("snow") or 0)))
    items = list(cfg.get("slots") or ())
    for key, extra in (cfg.get("pages") or {}).items():
        if not str(kicker or "").upper().startswith(str(key).upper()):
            continue
        if isinstance(extra, dict):
            drop = set(extra.get("drop") or ())
            items = [x for x in items if x[0] not in drop] + list(extra.get("add") or ())
        else:
            items += list(extra)
        break
    return ("".join(bits) + '<div class="rc-orn" aria-hidden="true">'
            + _slots(items) + "</div>")


CSS = """
.rc-orn-bg{position:fixed;inset:0;z-index:0;pointer-events:none;overflow:hidden}
/* 雪在最上层：小圆点 + 半透明，压在字上也不碍读，但要能看见 */
.rc-orn-snow{position:fixed;inset:0;z-index:4;pointer-events:none;overflow:hidden}
.rc-orn-glow{position:absolute;left:-20%;right:-20%;top:-32%;height:56%;
  background:radial-gradient(60% 50% at 50% 40%,rgba(200,40,60,.22),transparent 72%)}

.rc-orn-snow i{position:absolute;border-radius:50%;background:#FFF6EE;
  box-shadow:0 0 8px rgba(255,246,238,.9);opacity:.72;
  animation:rc-snow linear infinite}
.rc-orn-snow i:nth-child(3n){opacity:.34;filter:blur(1px)}
.rc-orn-snow i:nth-child(5n){opacity:.92}
@keyframes rc-snow{
  from{transform:translate3d(0,0,0)}
  to{transform:translate3d(18px,102vh,0)}
}

/* 贴图浮在内容之上：放下面会被卡片的不透明底遮住，等于没画 */
.rc-orn{position:fixed;inset:0;z-index:3;pointer-events:none}
.rc-orn-slot{position:absolute;display:block;
  filter:drop-shadow(0 8px 14px rgba(0,0,0,.5))}
.rc-orn-i{display:block;width:100%;height:auto}

/* 圣诞老人：轻微上下浮动 + 左右摆，像坐在雪橇上 */
.rc-orn-bob{animation:rc-bob 3.8s ease-in-out infinite;transform-origin:50% 90%}
@keyframes rc-bob{
  0%,100%{transform:translateY(0) rotate(-2.5deg)}
  50%{transform:translateY(-9px) rotate(2.5deg)}
}

@media (prefers-reduced-motion: reduce){
  .rc-orn-snow i{animation:none!important;opacity:.16}
}
"""


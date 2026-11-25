# -*- coding: utf-8 -*-
"""体态动作示意图（服务端渲染版）。

原先是 React 组件（`web/src/components/PostureArt.tsx`）。2.1.12 起这一页
不再走 SPA，图跟着搬到这里——**图元与坐标一字未改**，只是从 JSX 换成字符串。

为什么是简笔 SVG 而不是照片：
- 照片要请模特、要修图、要跟着包走，几十张下来体积和版权都难办；
- 判读只看几何关系（关节位置、对齐线、该平行的地方），示意图正好只画几何。

**一个动作一张图**（不是一组一张）。13 个动作里 7 个同属「下肢」，早先按
group 取图，结果过头深蹲、单腿蹲、弓步、跨栏步长得一模一样——用户一眼就看
出来「示例都是同一张」。现在按 move id 取，左右腿那几条用镜像，不重复画。
"""
from __future__ import annotations

TONE = "var(--brand-ink)"
GUIDE = "var(--ink-3)"


def _head(cx, cy, r=6) -> str:
    return f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{TONE}" stroke="none"/>'


def _line(x1, y1, x2, y2, stroke=GUIDE, width=1.2, dash="") -> str:
    d = f' stroke-dasharray="{dash}"' if dash else ""
    return (f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" '
            f'stroke="{stroke}" stroke-width="{width}"{d}/>')


def _guide(x1, y1, x2, y2) -> str:
    """判读参考线：虚线。每张图都有，因为判读就是对着这些线看的。"""
    return _line(x1, y1, x2, y2, dash="4 4")


def _floor(y=84, x1=40, x2=92) -> str:
    """地面线：站姿的脚必须踩在上面。"""
    return _line(x1, y, x2, y)


def _p(d: str, **kw) -> str:
    extra = "".join(f' {k.replace("_", "-")}="{v}"' for k, v in kw.items())
    return f'<path d="{d}"{extra}/>'


def _frame(inner: str, mirror: bool = False) -> str:
    tr = ' transform="translate(132,0) scale(-1,1)"' if mirror else ""
    return ('<svg viewBox="0 0 132 96" class="part" role="img" aria-hidden="true">'
            f'<g fill="none" stroke="{TONE}" stroke-width="2.2" '
            f'stroke-linecap="round"{tr}>{inner}</g></svg>')


# ---------------------------------------------------------------- 9 张图

def _ohs_front() -> str:
    """过头深蹲 · 正面：膝盖对准脚尖，看有没有内扣。"""
    return "".join([
        _guide(48, 12, 48, 84),
        _guide(84, 12, 84, 84),
        _head(66, 17),
        # 双手举过头顶：从肩出发，别从脖子交叉出去
        _p("M62 28 L46 8 M70 28 L86 8"),
        _p("M66 25 L66 48"),
        # 大腿接近水平、膝盖落在脚尖虚线上
        _p("M66 48 L50 56 L48 82 M66 48 L82 56 L84 82"),
        _p("M42 82 L54 82 M78 82 L90 82"),
        _floor(84, 36, 96),
    ])


def _ohs_side() -> str:
    """过头深蹲 · 侧面：躯干别趴下去，蹲到髋褶低于膝。"""
    return "".join([
        # 躯干与小腿的平行关系就是这张图的判据
        _guide(58, 26, 70, 52),
        _guide(86, 46, 86, 84),
        _head(54, 20, 5.6),
        _p("M58 27 L66 50"),
        # 手臂前上举，别垂在体侧
        _p("M60 30 L78 14"),
        _p("M66 50 L82 60 L86 82"),
        _p("M80 82 L94 82"),
        _p("M66 50 L54 62 L50 82", stroke_opacity=".55"),
        _floor(84, 42, 100),
    ])


def _sls() -> str:
    """单腿蹲（左腿支撑）：抬起的腿**伸直**朝前，骨盆不许掉。"""
    return "".join([
        # 骨盆水平线 + 支撑腿的垂直线：判读就看这两条
        _guide(40, 48, 86, 48),
        _guide(54, 48, 54, 84),
        _head(60, 16, 5.6),
        # 双手前平举
        _p("M56 30 L38 30 M64 30 L82 30"),
        _p("M60 23 L60 48"),
        # 支撑腿：屈膝下蹲，膝盖对着脚尖虚线
        _p("M58 48 L52 63 L54 82"),
        _p("M48 82 L60 82"),
        # 抬起的腿：一条直线伸向前方，脚离地
        _p("M64 48 L76 53 L88 57"),
        _p("M88 57 L90 51"),
        _floor(84, 44, 96),
    ])


def _lunge() -> str:
    """直线弓步：前后脚一条线，前腿小腿竖直，后膝接近地面。"""
    return "".join([
        _guide(62, 24, 62, 52),
        _guide(84, 52, 84, 84),
        _head(62, 16, 5.6),
        _p("M62 23 L62 50"),
        # 手叉腰
        _p("M62 29 L55 42 M62 29 L69 42"),
        # 前腿：膝盖在脚踝正上方
        _p("M62 50 L80 58 L82 82"),
        _p("M76 82 L90 82"),
        # 后腿：膝盖下沉到接近地面，小腿贴地
        _p("M62 50 L46 66 L36 76"),
        _p("M30 82 L42 82"),
        _floor(84, 28, 98),
    ])


def _hurdle() -> str:
    """跨栏步（左腿支撑）：抬起的膝盖到髋高，骨盆保持水平。"""
    return "".join([
        _guide(40, 48, 84, 48),
        _guide(58, 48, 58, 84),
        _head(60, 14, 5.6),
        _p("M60 21 L60 48"),
        _p("M60 29 L48 36 M60 29 L72 36"),
        # 支撑腿站直
        _p("M60 48 L57 66 L58 82"),
        _p("M52 82 L64 82"),
        # 抬起的腿：大腿抬到水平，小腿自然下垂
        _p("M62 48 L80 46 L80 62"),
        _p("M76 62 L86 62"),
        _floor(84, 44, 94),
    ])


def _calf() -> str:
    """单腿提踵（左腿）：后视，跟腱垂直，脚跟抬到最高、前掌着地。"""
    return "".join([
        # 跟腱—小腿的垂直线，判读看它歪不歪
        _guide(58, 14, 58, 84),
        _head(58, 17, 5.4),
        _p("M58 24 L58 50"),
        # 后视：两臂稍微外展
        _p("M58 30 L46 44 M58 30 L70 44"),
        # 支撑腿：到脚踝，脚跟抬离地面
        _p("M58 50 L56 70"),
        _p("M56 70 L66 82"),
        _p("M56 70 L50 75"),
        _p("M50 75 L50 82", stroke_dasharray="2 3", stroke_opacity=".6"),
        # 另一条腿屈膝抬起（单腿所以另一只脚不着地）
        _p("M58 50 L68 60 L66 72", stroke_opacity=".5"),
        _p("M62 74 L72 76", stroke_opacity=".5"),
        _floor(84, 40, 90),
    ])


def _plank() -> str:
    """平板支撑：肩—髋—踝一条线，肘在肩下。"""
    return "".join([
        _guide(36, 50, 100, 44),
        _head(104, 40, 5.4),
        _p("M98 46 L86 49"),
        _p("M86 49 L62 52 L40 58"),
        # 前臂撑地
        _p("M86 49 L80 66 L66 70"),
        _p("M92 52 L86 62", stroke_opacity=".4"),
        _floor(71, 28, 108),
    ])


def _wall_angel() -> str:
    """靠墙滑臂：背贴墙，手臂贴墙上滑，腰不许离开墙。"""
    return "".join([
        _line(32, 6, 32, 88),
        _guide(32, 54, 66, 54),
        _head(50, 20, 5.4),
        # 后脑、上背、臀贴墙：一条贴着墙的竖线
        _p("M48 26 L38 30 L38 60"),
        # 双腿：前脚掌朝前，膝盖微屈
        _p("M38 60 L46 72 L46 84"),
        _p("M38 60 L54 70 L54 84", stroke_opacity=".6"),
        # 手臂贴墙上滑：实线是最高位，虚线是起始位
        _p("M38 33 L33 26 L41 10"),
        _p("M38 33 L33 46", stroke_dasharray="5 4", stroke_opacity=".55"),
        _floor(84, 28, 70),
    ])


def _aslr() -> str:
    """直腿上抬（左腿）：仰卧，直膝抬到最高，对侧腿不离地。"""
    return "".join([
        _floor(80, 20, 112),
        _head(28, 72, 5.4),
        _p("M34 76 L66 76"),
        # 抬起的腿：直膝，脚背朝上
        _p("M66 76 L62 38"),
        _p("M62 38 L56 33"),
        _guide(62, 38, 94, 70),
        # 对侧腿贴地
        _p("M66 76 L100 76"),
    ])


# move id → (画法, 是否镜像)。左右腿共用一张，只翻个面。
_ART = {
    "ohs_front": (_ohs_front, False),
    "ohs_side": (_ohs_side, False),
    "sls_left": (_sls, False),
    "sls_right": (_sls, True),
    "inline_lunge": (_lunge, False),
    "hurdle_left": (_hurdle, False),
    "hurdle_right": (_hurdle, True),
    "calf_left": (_calf, False),
    "calf_right": (_calf, True),
    "plank": (_plank, False),
    "wall_angel": (_wall_angel, False),
    "aslr_left": (_aslr, False),
    "aslr_right": (_aslr, True),
}

# 兜底：只有拿不到 move id 的老数据才按分组取。
_BY_GROUP = {
    "lower": "ohs_front",
    "ankle": "calf_left",
    "core": "plank",
    "upper": "wall_angel",
    "posterior": "aslr_left",
}


def art(move: str | None = None, group: str | None = None) -> str:
    """一张示意图（含右侧那句说明）。未知动作退到过头深蹲，不留空白。"""
    key = move if move in _ART else _BY_GROUP.get(group or "", "ohs_front")
    draw, mirror = _ART.get(key) or _ART["ohs_front"]
    return ('<div class="pt-partwrap">' + _frame(draw(), mirror) +
            '<span>示意：摆到这个位置，虚线是判读时的参考线</span></div>')

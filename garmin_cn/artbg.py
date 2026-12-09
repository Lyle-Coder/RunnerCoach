"""活动条目上的装饰底纹：轨迹剪影 / 肌肉分布。

一图流（`card.py`）先做的，后来今日页「最近活动」和历史页「活动列表」也
要同一套效果。三处各画一份迟早会分叉（颜色、比例、抽稀点数、最少点数的
门槛），所以渲染只留这一份，页面只负责给尺寸和 class。

两条约束贯穿始终：

* **只做背景**，不占布局。列表行本来就窄，切一块给图，文字立刻被截；
* **靠右**。文字左对齐，底纹贴右侧，两者不互相压。
"""

# 轨迹剪影的配色：与活动图同一套语义色。这里不能 import actcard——那边
# 反向依赖 card 的 `_find_browser`，会成环。改色时两处一起改。
TRACK_COLOR = {
    "run": "#5CE1D0", "bike": "#FFC46B", "swim": "#7CD3FF",
    "walking": "#9BE7C4", "hiking": "#9FE08A",
}
TRACK_MUTED = "#9FB3C8"
# 轨迹横向最多占画布宽的比例：再宽就会横穿到左边压住文字（一图流实测
# 东西向长条有 101/200，收到 118 才不越界）。
TRACK_MAX_RATIO = 0.59


def track_svg(track, fam, *, w: float = 200.0, h: float = 90.0, keep: int = 90,
              pad: float = 8.0, right_pad: float = 14.0,
              max_ratio: float = TRACK_MAX_RATIO, cls: str = "aact-tr") -> str:
    """把轨迹压成一枚背景剪影（viewBox 由 w×h 决定，实际大小交给 CSS）。

    `w/h` 要给**容器的实际比例**：用正方形视图再靠 CSS 铺满时，轨迹会被缩成
    正方形居中，两侧各空一大截，看着像贴在中间的小图而不是铺开的底纹。

    `keep` 是抽稀后的点数——900 个点画在几十像素高的行里看不出差别，只让
    SVG 变长。
    """
    from .activity import project

    pts = [p for p in (track or [])
           if isinstance(p, (list, tuple)) and len(p) >= 2]
    # 少于 8 个点画不出形状，只有起终点的那两条线不如不画
    if len(pts) < 8:
        return ""
    if len(pts) > keep:
        step = len(pts) / keep
        pts = [pts[min(int(i * step), len(pts) - 1)] for i in range(keep)]
    try:
        xy = project(pts, float(w), float(h), pad=pad)
    except Exception:      # noqa: BLE001 - 坐标异常就少一枚装饰，不该影响出图
        return ""
    if len(xy) < 2:
        return ""

    xs = [p[0] for p in xy]
    span = (max(xs) - min(xs)) or 1.0
    # 太宽的路线（东西向长条）等比收一档，否则会横穿到左边压住文字；
    # 竖长的不动，它本来就不占地方。
    limit = float(w) * max_ratio
    if span > limit:
        k = limit / span
        cx = (max(xs) + min(xs)) / 2.0
        cy = sum(p[1] for p in xy) / len(xy)
        xy = [(cx + (x - cx) * k, cy + (y - cy) * k) for x, y in xy]
        xs = [p[0] for p in xy]

    # 右对齐：project 是居中，这里把整条推到右边距上，文字区留在左侧。
    shift = (float(w) - right_pad) - max(xs)
    d = "M" + "L".join(f"{x + shift:.1f} {y:.1f}" for x, y in xy)
    col = TRACK_COLOR.get(str(fam or ""), TRACK_MUTED)
    return (f'<svg class="{cls}" viewBox="0 0 {int(w)} {int(h)}"'
            f' preserveAspectRatio="xMidYMid meet" aria-hidden="true">'
            f'<path d="{d}" style="stroke:{col}"/></svg>')


# 人体示意图：正面 + 背面并排（正面中心 x≈30，背面 x≈90），坐标是 120×100
# 视图里的绝对位置。肌肉块一律用椭圆——在这个尺寸下精确的解剖形状看不出来，
# 能看出「哪块亮」就够了，佳明自己也是色块。
MUSCLE_SHAPES = (
    # 正面：胸 / 腹 / 三角 / 二头 / 股四头（贴合剪影，别溢到轮廓外）
    ("chest", 26.4, 23.2, 4.0, 3.2), ("chest", 33.6, 23.2, 4.0, 3.2),
    ("abs", 30.0, 34.6, 4.0, 5.6),
    ("shoulders", 20.4, 18.0, 3.0, 2.8), ("shoulders", 39.6, 18.0, 3.0, 2.8),
    ("biceps", 18.4, 27.5, 2.1, 4.6), ("biceps", 41.6, 27.5, 2.1, 4.6),
    ("quads", 25.9, 56.0, 2.7, 7.6), ("quads", 34.1, 56.0, 2.7, 7.6),
    # 背面：背阔 / 下背 / 三头 / 臀 / 腘绳 / 小腿
    ("lats", 86.4, 25.0, 4.3, 6.2), ("lats", 93.6, 25.0, 4.3, 6.2),
    ("lower_back", 90.0, 36.6, 4.0, 3.6),
    ("triceps", 78.4, 27.5, 2.1, 4.6), ("triceps", 101.6, 27.5, 2.1, 4.6),
    ("glutes", 86.4, 48.6, 3.5, 3.7), ("glutes", 93.6, 48.6, 3.5, 3.7),
    ("hams", 86.4, 59.0, 2.6, 7.2), ("hams", 93.6, 59.0, 2.6, 7.2),
    ("calves", 85.4, 75.5, 2.2, 5.6), ("calves", 94.6, 75.5, 2.2, 5.6),
)
# 人形用**实心剪影**而不是线条：细胳膊细腿的描边看着像火柴人（2026-12-03
# 反馈「火柴人太奇怪」）。圆 + 圆角矩形的填充拼出来的剪影，只要颜色统一、
# 彼此**留一点重叠**，接缝就看不出来。
BODY_SHAPES = (
    # 正面：头 / 躯干（肩→收腰→髋）/ 双臂 / 双腿
    '<circle cx="30" cy="9" r="5.2"/>'
    '<path d="M21.5 15.5 Q30 13.6 38.5 15.5 L37.7 33.5 '
    'Q37.3 40.5 37.5 45.5 L22.5 45.5 Q22.7 40.5 22.3 33.5 Z"/>'
    '<rect x="16.2" y="16.2" width="5.6" height="27" rx="2.8"/>'
    '<rect x="38.2" y="16.2" width="5.6" height="27" rx="2.8"/>'
    '<rect x="22.4" y="44.5" width="7" height="37.5" rx="3.5"/>'
    '<rect x="30.6" y="44.5" width="7" height="37.5" rx="3.5"/>'
    # 背面（中心 x=90）
    '<circle cx="90" cy="9" r="5.2"/>'
    '<path d="M81.5 15.5 Q90 13.6 98.5 15.5 L97.7 33.5 '
    'Q97.3 40.5 97.5 45.5 L82.5 45.5 Q82.7 40.5 82.3 33.5 Z"/>'
    '<rect x="76.2" y="16.2" width="5.6" height="27" rx="2.8"/>'
    '<rect x="98.2" y="16.2" width="5.6" height="27" rx="2.8"/>'
    '<rect x="82.4" y="44.5" width="7" height="37.5" rx="3.5"/>'
    '<rect x="90.6" y="44.5" width="7" height="37.5" rx="3.5"/>'
)


def body_svg(active: dict | None, *, cls: str = "aact-mu") -> str:
    """力量课的肌肉分布底纹：练到的分区点亮，其余保持暗淡。

    两档亮度：组数最多的那批是主练（.m1），其余是次练（.m2）。只标主练会让
    「深蹲 + 提踵」看起来像只练了腿前侧，全标一样亮又等于没标——按组数分档
    才看得出这节课的重心。
    """
    if not active:
        return ""
    top = max(active.values())
    cells = []
    for name, cx, cy, rx, ry in MUSCLE_SHAPES:
        n = active.get(name, 0)
        if not n:
            k = "ms"
        elif n >= top * 0.6:
            k = "m1"
        else:
            k = "m2"
        cells.append(f'<ellipse class="{k}" cx="{cx:g}" cy="{cy:g}"'
                     f' rx="{rx:g}" ry="{ry:g}"/>')
    return (f'<svg class="{cls}" viewBox="0 0 120 100" aria-hidden="true">'
            + '<g class="sil">' + BODY_SHAPES + "</g>"
            + "".join(cells) + "</svg>")


def for_item(a: dict, *, w: float = 200.0, h: float = 90.0, keep: int = 90,
             pad: float = 8.0, right_pad: float = 14.0,
             tr_cls: str = "aact-tr", mu_cls: str = "aact-mu") -> tuple[str, str]:
    """按条目内容选一种底纹，返回 `(svg, "tr"|"mu"|"")`。

    有轨迹的贴路线（跑/骑/走/游），力量课贴肌肉图，两者都没有就返回空——
    页面据此决定要不要给文字让位。
    """
    from . import exercise as EX
    from .sports import family

    fam = family(a.get("type"))
    tr = a.get("track")
    # family 认不出的项目（篮球、室内操）也可能有 GPS 点，所以不按 family 拦，
    # 有轨迹就画；颜色查不到时退中性灰。
    if tr:
        svg = track_svg(tr, fam, w=w, h=h, keep=keep, pad=pad,
                        right_pad=right_pad, cls=tr_cls)
        if svg:
            return svg, "tr"
    ex = a.get("exercise") or {}
    mu = EX.muscles(ex.get("cats")) if isinstance(ex, dict) else {}
    if mu:
        svg = body_svg(mu, cls=mu_cls)
        if svg:
            return svg, "mu"
    return "", ""


def check() -> None:
    """最小自检：形状表、配色、空输入都要站得住。"""
    assert set(TRACK_COLOR) >= {"run", "bike", "swim"}, TRACK_COLOR
    assert 0 < TRACK_MAX_RATIO <= 1
    assert len(MUSCLE_SHAPES) >= 18, "肌肉块数量不对，人体图会缺部位"
    # BODY_SHAPES 是拼好的一整串（不是元组），数标签而不是字符
    assert BODY_SHAPES.count("<") == 12, "人形剪影部件数量不对（正背各 6）"
    assert track_svg([], "run") == ""
    assert track_svg([[1.0, 2.0]] * 3, "run") == "", "点太少不该画"
    assert body_svg({}) == "" and body_svg(None) == ""
    # 完整一圈也能画出来，且宽度不越界
    ring = [[39.9 + 0.001 * i, 116.4 + 0.001 * (i % 20)] for i in range(60)]
    s = track_svg(ring, "run")
    assert "viewBox=\"0 0 200 90\"" in s and s.count("<path") == 1, s[:80]

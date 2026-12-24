"""月度回顾：一个月的数据压成一张 1080×1350 的画报。

版式（2026-12-03 第五稿，对齐参考稿）：

    标题        MONTHLY kicker + 月份 + 周区间（年份在 kicker 里，别再写一遍）
    主结论      跑量（唯一主数字 + 唯一一处环比）+ 结论句 + 三格副行；右列爬升/消耗
    纪录卡      一行六项：单次最长 / 单次爬升最多 / 最快配速 + 全马 / 半马 / 10K
                （距离段是「截出最快一程」，不是整次时长）
    轨迹月历    一天一格，三类关键日描框，休息日放月亮，列尾周累计
    左卡·负荷   跑量青主柱 + 爬升琥珀副柱，只标跑量数值
    右卡·状态   速度蓝线 + 心率红线，缺数据断开不补点
    落款        App 标识 + 域名

配色纪律（评审定的，别再破）：

    青  跑量、轨迹、当月柱        绿  唯一一处环比
    琥珀 爬升                     蓝  速度、最快配速
    红  心率                      灰蓝 历史参照

这一稿还解决了轨迹看不清：采样点 30 → 60，线宽 1.15 → 1.6。一天多练时
同格叠画所有轨迹（最长那条 .95、其余 .6），公里数是当天合计，右上补一个
「×2」——不然两条线叠在一起，用户会以为是 GPS 漂了。

渲染只产出 HTML（和 card.py 一样），PNG 交给 App 的 WebView 截：服务端
没有 Chrome，也不该为一张分享图去装一个。
"""
from __future__ import annotations

import datetime as dt
import html as _html
import math

from kernel import focus as FOC

from . import brand
from .activity import dp_keep, project

W, H = 1080, 1350

_INK = "#EDF1F5"
_MUT = "#8FA4BF"
_FAINT = "#7689A2"
_LINE = "#24344A"
_SURF = "#19222F"
_BG = "#12161B"
_TR = "#5CE1D0"          # 青：跑量、轨迹、当月柱
_OK = "#4FD6A6"          # 绿：唯一一处环比 / 「单次最长」
_BAD = "#E06A5F"         # 红：负环比 / 心率
_AMBER = "#D6A75A"       # 琥珀：爬升
_BLUE = "#5FA8E0"        # 蓝：速度 / 最快配速
_DIM = "#2A3646"         # 灰蓝：历史柱

# 月亮本体（不含外面的环）：格子里的图标和图例色标共用同一个路径
MOON = ('<path d="M14.9 3.3a9.3 9.3 0 1 0 5.9 14.4 9.9 9.9 0 0 1-5.9-14.4z"'
        ' stroke-width=".8"/>'
        '<path d="M17.4 6.4h3.2l-3.2 3.5h3.2" stroke-width=".9"/>')

_ICONS = {
    "route": '<circle cx="6" cy="18.5" r="2.2"/><circle cx="18" cy="5.5" r="2.2"/>'
             '<path d="M8.2 18.5h4.3a3.5 3.5 0 0 0 0-7h-1a3.5 3.5 0 0 1 0-7h4.3"/>',
    "mountain": '<path d="M2.5 19h19L14 5l-3.4 6.2L8.6 8z"/>',
    "flame": '<path d="M12 3c3.4 4.2 5.4 6 5.4 9.2a5.4 5.4 0 0 1-10.8 0'
             'c0-1.7.7-3 1.8-4.3.3 1.3 1 2 1.8 2.2C10 8.6 10.5 5.8 12 3z"/>',
    "clock": '<circle cx="12" cy="12" r="8.4"/><path d="M12 7.4V12l3.1 2"/>',
    "stopwatch": '<circle cx="12" cy="13.4" r="6.9"/><path d="M12 13.4V9.8"/>'
                 '<path d="M9.8 2.4h4.4"/><path d="M12 2.4v3.1"/>',
    "shoe": '<path d="M3 17.5h18v2.2H3z"/><path d="M3 17.5v-4l4 .8 2.6-2.4 3.2 3.1'
            ' 5.2 1.1c1.4.3 2.4 1 2.4 1.4H3z"/>',
    # 徽章：力量 / 骑行。24 视图、显示 11px，线宽按缩放放大到 1.7，
    # 落在屏幕上才和日期行的字重相当。
    "dumbbell": '<path d="M4.2 9.2v5.6"/><path d="M7.2 6.8v10.4"/>'
                '<path d="M16.8 6.8v10.4"/><path d="M19.8 9.2v5.6"/>'
                '<path d="M7.2 12h9.6"/>',
    "bike": '<circle cx="6" cy="17" r="3.1"/><circle cx="18" cy="17" r="3.1"/>'
            '<path d="M6 17l4.2-7.2h4.4L18 17"/><path d="M9.6 9.8h4.8"/>'
            '<path d="M13.2 6.6h3"/>',
    # 休息日：月牙 + Z。试过火柴人、实心剪影、床、"休"字——54px 下
    # 火柴人像一口钟，剪影像象棋兵；月牙 + Z 是唯一一眼就懂的。
    # 线宽要跟轨迹对齐：图标在 24 视图里画、显示 50px（缩放 2.08 倍），
    # 轨迹是 118 视图显示约 120px（缩放 1.02）。所以这里写 .8，
    # 落到屏幕上是 1.6px，和轨迹的 1.6 一样粗；写 1.7 会粗出两倍多。
    "rest": '<circle cx="12" cy="12" r="10.8" stroke-width=".8" stroke-opacity=".13"/>'
            + MOON,
}

# 月历三类关键日描框的颜色（图例里也用它）
_MARK_COLORS = (_OK, _BLUE, _AMBER)


def esc(s) -> str:
    return _html.escape(str(s if s is not None else ""), quote=True)


def _icon(name: str, size: float = 15) -> str:
    body = _ICONS.get(name)
    if not body:
        return ""
    return (f'<svg class="ic" viewBox="0 0 24 24" width="{size:g}" height="{size:g}" '
            f'fill="none" stroke="currentColor" stroke-width="1.7" '
            f'stroke-linecap="round" stroke-linejoin="round">{body}</svg>')


def _by_arc(xy: list, keep: int) -> list:
    """按累计弧长等距取点。兜底用：比「按索引等分」少切角，因为拐点处
    点密、直路上点稀，索引等分会让密集段被大量丢弃。"""
    n = len(xy)
    if n <= keep or keep < 3:
        return xy
    cum = [0.0]
    for i in range(1, n):
        cum.append(cum[-1] + math.hypot(xy[i][0] - xy[i - 1][0], xy[i][1] - xy[i - 1][1]))
    total = cum[-1] or 1.0
    out, j = [xy[0]], 1
    for k in range(1, keep - 1):
        target = total * k / (keep - 1)
        while j < n - 1 and cum[j] < target:
            j += 1
        out.append(xy[j])
    out.append(xy[-1])
    return out


def _path(track, w: float, h: float, *, pad: float = 2.0, keep: int = 240,
          tol: float = 0.45) -> str:
    """投影成一条 path。抽稀在**投影之后**做，按像素容差决定去留。

    2026-12-06：原来先按点数等分再投影（周报 keep=44），一条 12 km 的
    路线只剩 44 个点，格子里量出来最大偏离 7–10 个单位——显示宽度不到
    100 px，等于整条轨迹被削掉一成，看着是「棱角分明的多边形」而不是
    他跑的那条路。现在换成像素空间 DP：容差 0.45 个单位（不到 0.5 px）
    只丢肉眼看不见的点，拐点全留；`keep` 退化成 HTML 体积的保险丝。
    """
    pts = [p for p in (track or []) if isinstance(p, (list, tuple)) and len(p) >= 2]
    if len(pts) < 8:
        return ""
    try:
        xy = project(pts, float(w), float(h), pad=pad)
    except Exception:      # noqa: BLE001 - 一条轨迹画不出来不该影响整张图
        return ""
    if len(xy) < 2:
        return ""
    if len(xy) > 8 and tol > 0:
        idx = dp_keep([p[0] for p in xy], [p[1] for p in xy], tol)
        if len(idx) >= 2:
            xy = [xy[i] for i in idx]
    if len(xy) > keep:
        xy = _by_arc(xy, keep)
    return "M" + "L".join(f"{x:.1f} {y:.1f}" for x, y in xy)


def _pct(now: float, prev: float) -> tuple[str, str]:
    """`(文字, 颜色)`。上月为 0 时不给百分比——除以 0 的「+∞%」是噪音。"""
    if not prev:
        return ("—", _MUT)
    p = (now - prev) / prev * 100
    return (f"{'▲' if p >= 0 else '▼'}{abs(p):.0f}%", _OK if p >= 0 else _BAD)


def _avg_km(d: dict) -> float:
    """近 5 个月的月均跑量：写结论句、画柱图虚线都用它，两处必须是同一个数。"""
    kms = [float(x.get("km") or 0) for x in (d.get("months") or [])]
    return sum(kms) / len(kms) if kms else 0.0


def _verdict(km: float, avg: float) -> str:
    """把「跟月均比」翻成一句话。±5% 以内说「接近」，不写「高了 2%」这种废话。"""
    if not avg:
        return ""
    diff = km - avg
    if abs(diff) <= avg * 0.05:
        return "接近月均"
    p = abs(diff) / avg * 100
    return f"高于月均 {p:.0f}%" if diff > 0 else f"低于月均 {p:.0f}%"


def _weeks_label(month: str, ndays: int) -> str:
    """本月覆盖的 ISO 周。跨年时周号会倒回去（12 月第 1 周 < 11 月第 48 周），
    那种情况只写起点，不写一个「第 52–1 周」这种读不通的区间。"""
    try:
        y, m = (int(x) for x in str(month).split("-"))
        a = dt.date(y, m, 1).isocalendar()[1]
        b = dt.date(y, m, max(1, ndays)).isocalendar()[1]
    except (TypeError, ValueError):
        return ""
    if b < a:
        return f"第 {a} 周起"
    return f"第 {a}–{b} 周" if b > a else f"第 {a} 周"


# ---------------------------------------------------------------- 主结论
def _summary(d: dict) -> str:
    """主结论卡：跑量 + 唯一的环比 + 结论句 + 三格副行；右列爬升 / 消耗 / 配速。

    与参考稿对齐的读法：kicker → 数字（含环比）→ 一句结论 → 底行三个事实。
    结论句左右两段分色（位置灰、状态青），一句话读完，不占第二行。
    """
    prev = d.get("prev") or {}
    km = float(d.get("km") or 0)
    txt, col = _pct(km, float(prev.get("km") or 0))
    tint = ("rgba(79,214,166,.12)" if txt.startswith("▲")
            else "rgba(224,106,95,.14)" if txt.startswith("▼")
            else "rgba(143,164,191,.12)")

    days, total = int(d.get("days_run") or 0), int(d.get("days_total") or 0)
    count, dur = int(d.get("count") or 0), float(d.get("dur_h") or 0)
    rate = f"{days / total * 100:.0f}%" if total else "—"
    fact = [
        (f"{count} 次 · {dur:.1f} h" if dur else f"{count} 次", "次数 · 时长"),
        (f"{km / (total / 7):.0f} km" if total else "—", "周均"),
        (f"{days}/{total} 天", f"出勤 {rate}"),
    ]

    avg = _avg_km(d)
    streak = int(d.get("streak") or 0)
    verdict = _verdict(km, avg)
    streak_txt = f"连续跑了 {streak} 天" if streak >= 3 else ""
    # 结论句一行两段：前半句讲位置（灰），后半句讲状态（青）。分色比整句同色
    # 更像「结论 + 证据」，也省掉把句子拆两行去填空当的做法。
    note = (esc(verdict) + ("，" if verdict and streak_txt else "")
            + (f"<b>{esc(streak_txt)}</b>" if streak_txt else ""))

    pace = int(d.get("pace_med") or 0)
    sides = []
    for ic, val, unit, label in (
        ("mountain", f'{float(d.get("ascent") or 0):,.0f}', "m", "累计爬升"),
        ("flame", f'{float(d.get("kcal") or 0):,.0f}', "kcal", "消耗"),
        ("stopwatch", f"{pace // 60}′{pace % 60:02d}″" if pace else "—", "/km", "平均配速"),
    ):
        cls = "hs pace" if label == "平均配速" else "hs"
        sides.append(
            f'<div class="{cls}"><span class="hi">{_icon(ic, 17)}</span>'
            f'<b>{val}<small>{unit}</small></b>'
            f'<span class="hk">{label}</span></div>')

    return (
        '<div class="card hero">'
        '<div class="hmain">'
        f'<div class="hl">本月跑量<em>对比 {esc(prev.get("label") or "上月")}</em></div>'
        f'<div class="hn">{km:.1f}<small>km</small>'
        f'<b class="pct" style="color:{col};background:{tint}">{esc(txt)}</b></div>'
        + (f'<div class="hnote">{note}</div>' if note else "")
        + '<div class="hfact">' + "".join(
            f'<div class="fb"><b>{esc(v)}</b><span>{esc(k)}</span></div>'
            for v, k in fact) + '</div>'
        + '</div>'
        f'<div class="hside">{"".join(sides)}</div>'
        '</div>')


# ---------------------------------------------------------------- 月历
def _calendar(d: dict) -> str:
    """轨迹月历：一天一格，三类关键日描框，休息日放月亮，列尾周累计。"""
    daily = d.get("daily") or {}
    day_meta = d.get("days") or {}
    mark = d.get("mark") or {}
    long_d, climb_d, fast_d = (str(mark.get(k) or "") for k in ("long", "climb", "fast"))
    y, m = (int(x) for x in str(d["month"]).split("-"))
    first = dt.date(y, m, 1)
    lead = first.weekday()          # 周一为一周之始
    ndays = (dt.date(y + (m == 12), (m % 12) + 1, 1) - dt.timedelta(days=1)).day

    cells: list[str] = []
    week_km: list[float] = []
    # 上月补位是**空块**：只留淡底把网格补成矩形，不写日期——写了 26、27
    # 会被当成这个月的数据（参考稿也是空块）。
    for _ in range(lead):
        cells.append('<div class="cd pad"></div>')
        week_km.append(0.0)
    for day in range(1, ndays + 1):
        key = f"{day:02d}"
        runs = sorted([t for t in (daily.get(key) or []) if isinstance(t, dict)],
                      key=lambda t: float(t.get("km") or 0), reverse=True)
        km = sum(float(t.get("km") or 0) for t in runs)
        week_km.append(km)
        more = ""
        if len(runs) > 1:
            # 一主多辅：左边大图放最长那次，右边竖排叠辅图。
            # 叠画在 100px 的格子里两条线会糊成一团，分开画才看得清是两次课。
            main = _path(runs[0].get("track"), 74, 54, pad=2, keep=200)
            aux = []
            for t in runs[1:3]:
                pp = _path(t.get("track"), 32, 24, pad=1.5, keep=80)
                if pp:
                    aux.append(f'<svg viewBox="0 0 32 24"><path d="{pp}"/></svg>')
            if main:
                body = (f'<div class="multi"><svg class="m1" viewBox="0 0 74 54">'
                        f'<path d="{main}"/></svg>'
                        + (f'<div class="m2">{"".join(aux)}</div>' if aux else "")
                        + "</div>")
            elif aux:
                body = f'<div class="multi solo"><div class="m2">{"".join(aux)}</div></div>'
            else:
                body = f'<div class="nogo run">{_icon("shoe", 26)}</div>'
            more = f'<i class="mc">×{len(runs)}</i>'
        else:
            p0 = _path(runs[0].get("track"), 118, 58, pad=2, keep=240) if runs else ""
            body = (f'<svg viewBox="0 0 118 58"><path d="{p0}"/></svg>' if p0
                    else f'<div class="nogo run">{_icon("shoe", 26)}</div>')
        if km:
            cls = "cd run"
            if key == long_d:
                cls += " p-long"
            elif key == climb_d:
                cls += " p-climb"
            elif key == fast_d:
                cls += " p-fast"
        else:
            body = (f'<div class="nogo">{_icon("rest", 52)}</div>'
                    if any(week_km) else "")
            cls, more = "cd off", ""
        val = f"<b>{km:.1f}</b>" if km else ""
        meta = day_meta.get(key) or {}
        # 徽章行固定占位（没徽章也留空），否则有徽章那天轨迹被压短，
        # 一列看下来全是高低不齐的格子。
        badges = ""
        if meta.get("strength"):
            badges += (f'<i class="bstr" title="力量">{_icon("dumbbell", 12)}'
                       + (f"×{meta['strength']}" if meta["strength"] > 1 else "") + "</i>")
        if meta.get("bike"):
            badges += (f'<i class="bbike" title="骑行">{_icon("bike", 12)}'
                       + (f"×{meta['bike']}" if meta["bike"] > 1 else "") + "</i>")
        # 门槛和日徽章口径同周报：≥50 m 就画。100 m 会让 79 m 这种日子
        # 在月历上完全空白，而它的爬升明明进了月度合计。
        if float(meta.get("ascent") or 0) >= 50:
            badges += f'<i class="basc">+{float(meta["ascent"]):.0f}</i>'
        # 疼痛角标：跑完录的 1–5 分，只显示最高分。红色小标签比图标更省地方，
        # 也一眼能看出「这天不舒服」。
        if int(meta.get("pain") or 0) > 0:
            badges += f'<i class="bpain">{int(meta["pain"])}</i>'
        bd = f'<div class="bd">{badges}</div>'
        # 训练重点：3px 色带贴在格子底沿。月历一格放不下「阈值」两个字，
        # 但一条色带能在不增加行高的情况下把整月的强度分布摊开。
        foc = meta.get("focus") or {}
        band = (f'<i class="fbd" style="background:{FOC.colors()[foc["key"]]}"></i>'
                if foc.get("key") in FOC.colors() else "")
        cells.append(f'<div class="{cls}">'
                     f'<div class="ch"><span>{day}</span>{val}{more}</div>'
                     f'{bd}{body}{band}</div>')

    while len(cells) % 7:
        cells.append('<div class="cd pad"></div>')
        week_km.append(0.0)
    rows = []
    for i in range(0, len(cells), 7):
        tot = sum(week_km[i:i + 7])
        rows.append("".join(cells[i:i + 7]) +
                    (f'<div class="cw">{tot:.1f}</div>' if tot else '<div class="cw"></div>'))
    note = ('<div class="cempty">这个月没有跑步记录</div>'
            if not any(week_km) else "")
    legend = "".join(
        f'<span><i style="background:{c}"></i>{k}</span>'
        for c, k in ((_OK, "最长"), (_BLUE, "最快"), (_AMBER, "爬升最多")))
    # 休息不是"框的颜色"而是"格里的图标"，单独一段、用月亮本体当色标
    legend += '<b class="lgsep"></b>' + "".join(
        f'<span><i class="lgb" style="background:{c}"></i>{FOC.LABELS[k]}</span>'
        for k, c in FOC.colors().items())
    legend += ('<b class="lgsep"></b><span class="lgrest">'
               '<svg class="mic" viewBox="0 0 24 24" width="13" height="13" fill="none" '
               'stroke="currentColor" stroke-width="1.5" stroke-linecap="round" '
               f'stroke-linejoin="round">{MOON}</svg>休息</span>')
    return ('<div class="cal">'
            f'<div class="calh"><span>轨迹月历</span><div class="lg">{legend}</div></div>'
            '<div class="wk">'
            + "".join(f"<span>{w}</span>" for w in "一二三四五六日")
            + '<span class="wx">周累计</span></div>'
            + f'<div class="cg">{"".join(rows)}</div>{note}</div>')


# ---------------------------------------------------------------- 纪录卡
def _records(d: dict) -> str:
    """第二块卡：一行六项——三个「本月之最」+ 三个距离段的最快。

    分两行读起来像两块卡；挤成一行才是同一条「这个月的尖子」。
    距离和自己那一格方框跟左边的图标同一个规格（32 高、圆角 10、同色淡底），
    只是框里装的是数字：整数大、小数缩小做脚标（10K 没有小数，整块一样大）。
    """
    most = "".join(
        f'<div class="mo"><span class="mi" style="color:{_MARK_COLORS[i % 3]}">'
        f'{_icon(("route", "mountain", "stopwatch")[i % 3], 18)}</span>'
        f'<div class="mt"><span class="mk">{esc(m["k"])}'
        f'<em>{esc(m.get("d") or "")}</em></span>'
        f'<span class="mv">{esc(m["v"])}<small>{esc(m.get("u") or "")}</small></span></div></div>'
        for i, m in enumerate(d.get("most") or []))

    # 距离本身就是图标：给一块同色淡底，权重才和上面的之最相当
    cols = ((_AMBER, "rgba(214,167,90,.13)"), (_BLUE, "rgba(95,168,224,.13)"),
            (_TR, "rgba(92,225,208,.13)"))
    prs = []
    for i, p in enumerate(d.get("prs") or []):
        txt = str(p.get("txt") or "")
        whole, _, frac = txt.partition(".")
        big = f'{whole}<em>.{frac}</em>' if frac else whole
        if p.get("v"):
            head = f'最快<em>{esc(p["d"])}</em>'
            body = f'<span class="mv">{esc(p["v"])}</span>'
        else:
            head = "本月"
            body = '<span class="mv none">未跑</span>'
        c1, c2 = cols[i % 3]
        prs.append(
            f'<div class="mo"><span class="md" style="color:{c1};background:{c2}">{big}</span>'
            f'<div class="mt"><span class="mk">{head}</span>{body}</div></div>')

    if not most and not prs:
        return ""
    # 六项一行：三个「之最」+ 三个「距离段」。分两行读起来像两块卡，
    # 挤成一行才是同一条「这个月的尖子」。
    # 整月没跑时只剩三个距离块，用 few 居中——按六等分铺开右边会空一大块。
    cls = "mrow" if most else "mrow few"
    return ('<div class="card most">'
            + f'<div class="{cls}">{most}{"".join(prs)}</div>'
            + "</div>")


# ---------------------------------------------------------------- 负荷（左卡）
def _load(d: dict) -> str:
    """跑量青主柱 + 爬升琥珀副柱。两条轴各自归一，只标跑量数值。"""
    series = d.get("months") or []
    if not series:
        return ""
    kms = [float(x.get("km") or 0) for x in series]
    asc = [float(x.get("ascent") or 0) for x in series]
    top_km, top_asc = max(kms or [0]) or 1.0, max(asc or [0]) or 1.0
    groups = []
    for i, x in enumerate(series):
        on = bool(x.get("on"))
        kh = max(3, kms[i] / top_km * 88)
        ah = max(3, asc[i] / top_asc * 88)
        groups.append(
            f'<div class="grp{" on" if on else ""}">'
            f'<div class="bb" style="--kh:{kh:.1f}%;--ah:{ah:.1f}%">'
            f'<i class="km"><b>{kms[i]:.0f}</b></i>'
            f'<i class="as"><b>{asc[i]:.0f}</b></i>'
            '</div>'
            f'<span>{esc(x.get("label"))}</span></div>')
    return (
        '<div class="card load">'
        '<div class="ch2"><span>负荷 · 跑量与爬升</span>'
        f'<div class="lg"><span><i style="background:{_TR}"></i>跑量 km</span>'
        f'<span><i style="background:{_AMBER}"></i>爬升 m</span></div></div>'
        f'<div class="bars">{"".join(groups)}</div>'
        '</div>')


# ---------------------------------------------------------------- 状态（右卡）
def _pace_txt(sec: float) -> str:
    v = int(round(sec))
    return f"{v // 60}′{v % 60:02d}″"


def _spark(series: list[dict], key: str, w: float, h: float, *,
           y_top: float = 20.0, y_bot: float = 52.0,
           fmt="{:.0f}", dy: float = -8, invert: bool = False) -> str:
    """一条折线：缺数据的月份**断开**，不跨空点连、不补 0。

    补 0 会把「没有心率记录」画成「心率掉到 0」，断开才诚实。
    `invert=True` 用于配速这种「越小越好」的量：把快的画在上面，
    线往上走才是进步，跟读者直觉一致（轴上没有刻度，不存在误读）。
    """
    vals = [float(x.get(key) or 0) if x.get(key) else None for x in series]
    known = [v for v in vals if v]
    if len(known) < 2:
        return ""
    lo, hi = min(known), max(known)
    rng = (hi - lo) or 1.0
    n = len(vals)

    left, right = 14.0, w - 14.0

    def px(i: int) -> float:
        return left + i * (right - left) / max(1, n - 1)

    def py(v: float) -> float:
        r = (v - lo) / rng
        if invert:
            r = 1 - r
        return y_bot - r * (y_bot - y_top)

    segs: list[list[tuple[float, float]]] = []
    seg_i: list[int] = []          # 每段起点在原序列里的下标，用来回查数值
    cur: list[tuple[float, float]] = []
    start = 0
    for i, v in enumerate(vals):
        if v:
            if not cur:
                start = i
            cur.append((px(i), py(v)))
        elif cur:
            segs.append(cur)
            seg_i.append(start)
            cur = []
    if cur:
        segs.append(cur)
        seg_i.append(start)
    out = []
    for si, seg in enumerate(segs):
        pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in seg)
        out.append(f'<polyline points="{pts}"/>')
        for j, (x, y) in enumerate(seg):
            last = si == len(segs) - 1 and j == len(seg) - 1
            txt = fmt(vals[seg_i[si] + j]) if callable(fmt) else fmt.format(vals[seg_i[si] + j])
            # 每个点都标数值：读图的人不用拿尺子量高度，也省掉了刻度轴
            anchor = "start" if x <= left + 1 else ("end" if x >= right - 1 else "middle")
            out.append(f'<text class="dl{" cur" if last else ""}" x="{x:.1f}" '
                       f'y="{y + dy:.1f}" text-anchor="{anchor}">{txt}</text>')
            if last:
                out.append(f'<circle class="halo" cx="{x:.1f}" cy="{y:.1f}" r="7.5"/>')
                out.append(f'<circle class="pt cur" cx="{x:.1f}" cy="{y:.1f}" r="3.8"/>')
            else:
                out.append(f'<circle class="pt" cx="{x:.1f}" cy="{y:.1f}" r="2.4"/>')
    return "".join(out)


def _status(d: dict) -> str:
    """配速蓝线 + 心率红线。两条线各自归一，只在图例里给当月值。"""
    series = d.get("months") or []
    if not series:
        return ""
    w, h = 424.0, 118.0
    # 配速在上泳道、心率在下泳道：两者单位不同，叠在一起会让人以为能直接比高低。
    # 配速是「越小越快」，invert 之后线往上走 = 跑得更快
    # 两条泳道各自给标签留白：配速的字在点上方，心率的字在点下方
    pace = _spark(series, "pace", w, h, y_top=26, y_bot=56, fmt=_pace_txt,
                  dy=-8, invert=True)
    hr = _spark(series, "hr", w, h, y_top=74, y_bot=104, fmt="{:.0f}", dy=13)
    cur = series[-1]
    sp = _pace_txt(cur.get("pace")) if cur.get("pace") else "—"
    hv = f'{int(cur.get("hr") or 0)}' if cur.get("hr") else "—"
    labs = "".join(f'<span>{esc(x.get("label"))}</span>' for x in series)
    return (
        '<div class="card status">'
        '<div class="ch2"><span>状态 · 配速与心率</span>'
        f'<div class="lg"><span><i style="background:{_BLUE}"></i>配速 {sp} /km</span>'
        f'<span><i style="background:{_BAD}"></i>心率 {hv} bpm</span></div></div>'
        f'<svg class="spark" viewBox="0 0 {w:.0f} {h:.0f}">'
        f'<g class="ln-speed">{pace}</g><g class="ln-hr">{hr}</g></svg>'
        f'<div class="labs">{labs}</div>'
        '</div>')


def _others(d: dict) -> str:
    """月报汇总只算跑步，但力量/骑行这些练了就该看见——放落款上方一行。"""
    items = d.get("others") or []
    if not items:
        return ""
    txt = " · ".join(f'{o["label"]} {o["n"]} 次' for o in items)
    return f'<div class="others">另有 {esc(txt)}</div>'


# ---------------------------------------------------------------- 能力画像（雷达 + 六维趋势）
_AB_SHORT = {"aerobic": "有氧", "speed": "速度", "climb": "爬升",
             "endurance": "耐力", "late": "后程", "recovery": "恢复"}
_AB_ORDER = ["aerobic", "speed", "climb", "endurance", "late", "recovery"]
_AB_W = 578.0
_AB_H = 134.0


_AB_C = {"aerobic": "c1", "speed": "c2", "climb": "c3",
         "endurance": "c4", "late": "c5", "recovery": "c6"}


def _ab_radar(axes: dict) -> str:
    """六维雷达（海报版：viewBox 260×176，标签字号按 1080 画布定制）。"""
    import math

    cx, cy, R = 130.0, 90.0, 60.0

    def pt(i: int, r: float):
        a = -math.pi / 2 + i * math.pi / 3
        return cx + r * math.cos(a), cy + r * math.sin(a)

    def ring(r: float) -> str:
        return " ".join(f"{x:.1f},{y:.1f}" for x, y in (pt(i, r) for i in range(6)))

    vals = []
    for k in _AB_ORDER:
        try:
            v = axes.get(k)
            vals.append(None if v is None else max(0.0, min(100.0, float(v))))
        except (TypeError, ValueError):
            vals.append(None)
    if all(v is None for v in vals):
        return ""
    pts = [pt(i, R * (vals[i] or 0.0) / 100.0) for i in range(6)]
    out = ['<svg class="abrd" viewBox="0 0 260 176" role="img" aria-label="六维能力雷达">']
    for f in (0.2, 0.4, 0.6, 0.8, 1.0):
        cl = "abrd-fair" if abs(f - 0.6) < 1e-9 else "abrd-ring"
        out.append(f'<polygon class="{cl}" points="{ring(R * f)}"/>')
    for i in range(6):
        x, y = pt(i, R)
        out.append(f'<line class="abrd-spoke" x1="{cx:.0f}" y1="{cy:.0f}" '
                   f'x2="{x:.1f}" y2="{y:.1f}"/>')
    out.append('<polygon class="abrd-shape" points="'
               + " ".join(f"{x:.1f},{y:.1f}" for x, y in pts) + '"/>')
    for i in range(6):
        if vals[i] is None:
            continue
        x, y = pts[i]
        out.append(f'<circle class="abrd-dot {_AB_C[_AB_ORDER[i]]}" cx="{x:.1f}" '
                   f'cy="{y:.1f}" r="4"/>')
    anchors = ["middle", "start", "start", "middle", "end", "end"]
    lx = [cx, cx + R * 0.866 + 8, cx + R * 0.866 + 8, cx,
          cx - R * 0.866 - 8, cx - R * 0.866 - 8]
    ly = [cy - R - 9, cy - R * 0.5 + 4, cy + R * 0.5 + 4, cy + R + 19,
          cy + R * 0.5 + 4, cy - R * 0.5 + 4]
    for i, k in enumerate(_AB_ORDER):
        v = vals[i]
        vt = "—" if v is None else f"{int(round(v))}"
        out.append(
            f'<text x="{lx[i]:.1f}" y="{ly[i]:.1f}" text-anchor="{anchors[i]}">'
            f'<tspan class="abrd-n">{_AB_SHORT[k]}</tspan>'
            f'<tspan class="abrd-v {"na" if v is None else _AB_C[k]}" dx="4">{vt}</tspan></text>')
    out.append("</svg>")
    return "".join(out)


def _ab_x(i: int, n: int, w: float = _AB_W) -> float:
    """共享横轴：左侧刻度留 24px、右端留 12px；单期居中。"""
    pad_l, pad_r = 24.0, 12.0
    if n <= 1:
        return pad_l + (w - pad_l - pad_r) / 2.0
    return pad_l + i * (w - pad_l - pad_r) / (n - 1)


def _ab_multi(pts: list[dict], w: float = _AB_W, h: float = _AB_H) -> str:
    """六维趋势：**6 条彩色折线叠在同一张图上，共享同一条 0–100 纵轴**。

    纵轴固定 0–100（虚线 60 为良好线、左边只标 100/60/0 三个刻度），横轴为各期。
    每维固定色相（c1–c6），与左侧雷达顶点/标签、图例同色；缺数据的期断开不补 0，
    全缺的维不画。六条叠在同一坐标系里才能横向比强弱、看谁升谁降与相对位置。
    """
    n = len(pts)
    if not n:
        return ""
    top, bot = 7.0, 6.0

    def Y(v: float) -> float:
        return top + (1.0 - max(0.0, min(100.0, v)) / 100.0) * (h - top - bot)

    out = [f'<svg class="ab-svg" viewBox="0 0 {w:.0f} {h:.0f}" role="img" '
           f'aria-label="六维能力趋势（共享 0–100 纵轴）">']
    # 横向网格：0/100 淡边线、60 良好虚线、其余淡参考线
    for v in (100, 80, 60, 40, 20, 0):
        y = Y(v)
        if v == 60:
            out.append(f'<line class="ab-base" x1="0" y1="{y:.1f}" '
                       f'x2="{w:.1f}" y2="{y:.1f}"/>')
        else:
            out.append(f'<line class="ab-grid" x1="22" y1="{y:.1f}" '
                       f'x2="{w:.1f}" y2="{y:.1f}"/>')
    for v in (100, 60, 0):
        out.append(f'<text class="ab-tick" x="18" y="{Y(v) + 3.5:.1f}" '
                   f'text-anchor="end">{v}</text>')

    for k in _AB_ORDER:
        vals: list[float | None] = []
        for p in pts:
            raw = (p.get("axes") or {}).get(k)
            try:
                vals.append(None if raw is None
                            else max(0.0, min(100.0, float(raw))))
            except (TypeError, ValueError):
                vals.append(None)
        if all(v is None for v in vals):
            continue
        cl = _AB_C.get(k, "na")
        last_idx = max((i for i, v in enumerate(vals) if v is not None),
                       default=-1)
        segs: list[list[tuple[int, float, float]]] = []
        cur: list[tuple[int, float, float]] = []
        for i, v in enumerate(vals):
            if v is None:
                if cur:
                    segs.append(cur)
                    cur = []
            else:
                cur.append((i, _ab_x(i, n), Y(v)))
        if cur:
            segs.append(cur)
        for seg in segs:
            if len(seg) >= 2:
                ps = " ".join(f"{x:.1f},{y:.1f}" for _, x, y in seg)
                out.append(f'<polyline class="ab-ln {cl}" points="{ps}"/>')
            for i, x, y in seg:
                last = i == last_idx
                out.append(f'<circle class="ab-dot {cl}{" cur" if last else ""}" '
                           f'cx="{x:.1f}" cy="{y:.1f}" '
                           f'r="{3.3 if last else 1.9}"/>')
    out.append("</svg>")
    return "".join(out)


def _ab_xlabels(pts: list[dict]) -> str:
    """期标签：放在图区内，百分比按共享横轴的 X(i) 定位（与折线点对齐）。"""
    n = len(pts)
    if not n:
        return ""
    spans = []
    for i, p in enumerate(pts):
        pct = _ab_x(i, n) / _AB_W * 100.0
        spans.append(
            f'<span style="left:{pct:.2f}%;transform:translateX(-50%)">'
            f'{esc(p.get("label") or "")}</span>')
    return f'<div class="ab-xs">{"".join(spans)}</div>'


def _ability(d: dict) -> str:
    """能力雷达 + 六维趋势卡：雷达=本期形状，趋势=六条线叠在同一 0–100 轴上。"""
    ab = d.get("ability") or {}
    pts = [p for p in (ab.get("points") or []) if isinstance(p, dict)]
    if not pts:
        return ""
    cur, prev = pts[-1], (pts[-2] if len(pts) >= 2 else None)
    axes = cur.get("axes") or {}
    radar = _ab_radar(axes)
    if not radar:
        return ""

    legend = []
    for k in _AB_ORDER:
        vals = [((p.get("axes") or {}).get(k)) for p in pts]
        v = vals[-1]
        pv = vals[-2] if len(vals) >= 2 else None
        vtxt = "—" if v is None else f"{int(round(v))}"
        if v is not None and pv is not None:
            dlt = int(round(v)) - int(round(pv))
            if dlt > 0:
                dtxt = f'<em class="up">▲{dlt}</em>'
            elif dlt < 0:
                dtxt = f'<em class="down">▼{abs(dlt)}</em>'
            else:
                dtxt = '<em>—</em>'
        else:
            dtxt = '<em>—</em>'
        cl = _AB_C[k]
        legend.append(
            f'<div class="abl"><i class="{cl}"></i>'
            f'<span>{_AB_SHORT[k]}</span>'
            f'<b class="{"na" if v is None else cl}">{vtxt}</b>{dtxt}</div>')

    ov = cur.get("overall")
    ov_s = "—" if ov is None else f"{int(round(float(ov)))}"
    dtxt = ""
    try:
        if ov is not None and prev and prev.get("overall") is not None:
            dlt = int(round(float(ov))) - int(round(float(prev.get("overall"))))
            if dlt > 0:
                dtxt = f' · 较上期 <i class="up">▲{dlt}</i>'
            elif dlt < 0:
                dtxt = f' · 较上期 <i class="down">▼{abs(dlt)}</i>'
            else:
                dtxt = ' · 较上期 <i>持平</i>'
    except (TypeError, ValueError):
        dtxt = ""
    unit = str(ab.get("unit") or "")
    when = str(cur.get("date") or "")[5:]
    chart = _ab_multi(pts)
    return (
        '<div class="card abil">'
        '<div class="ab-r">'
        f'<div class="ab-h"><span>能力画像 · 六维雷达</span>'
        f'<em>截至 {esc(when)} · 虚线 60</em></div>'
        f'{radar}'
        '</div>'
        '<div class="ab-t">'
        f'<div class="ab-h"><span>六维趋势 · 近 {len(pts)} {esc(unit)} · 同轴 0–100</span>'
        f'<em>综合 <b>{ov_s}</b>{dtxt}</em></div>'
        '<div class="ab-body">'
        f'<div class="ab-leg">{"".join(legend)}</div>'
        f'<div class="ab-fig">{chart}{_ab_xlabels(pts)}</div>'
        '</div>'
        '</div>'
        '</div>'
    )


# ---------------------------------------------------------------- 落款
def _foot(d: dict) -> str:
    label = str(d.get("label") or "")
    year = str(d.get("year") or "")
    return (
        '<div class="foot">'
        f'<span class="fmark">{brand.mark_svg(28, tile=True)}</span>'
        '<span class="fname">RunnerCoach</span>'
        '<span class="fsep"></span>'
        f'<span class="fdesc">{esc(year)} 年 {esc(label)} · 月度回顾</span>'
        '<span class="trail"></span>'
        '<span class="flink">runnercoach.cn</span>'
        '</div>')


CSS = """
*{box-sizing:border-box}
html,body{margin:0;background:%(bg)s;color:%(ink)s;
  font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;
  -webkit-font-smoothing:antialiased}
.page{width:%(w)dpx;height:%(h)dpx;padding:28px 36px 22px;overflow:hidden;
  display:flex;flex-direction:column;gap:14px;position:relative;
  background-color:%(bg)s;
  background-image:
    radial-gradient(rgba(255,255,255,.028) 1px,transparent 1.3px),
    radial-gradient(118% 62% at 50% -10%,rgba(96,165,250,.10),transparent 64%),
    radial-gradient(92% 46% at 50% 108%,rgba(0,0,0,.34),transparent 62%);
  background-size:26px 26px,auto,auto}
b,i,em,small,.hn,.hn small,.mv,.hs b,.grp b{font-variant-numeric:tabular-nums}
.card{background:%(surf)s;border:1px solid %(line)s;border-radius:16px}
.ic{display:block;flex:0 0 auto}

/* 标题：月份 + 起止日期 */
.hd{flex:0 0 auto;display:flex;align-items:flex-end;justify-content:space-between;
  padding:0 2px;position:relative;margin-bottom:-6px}
.hd .eb{font-size:12px;letter-spacing:2.4px;color:%(faint)s}
.hd .ttl{display:flex;align-items:flex-end;gap:9px;margin-top:1px}
.hd .big{font-size:60px;font-weight:600;line-height:1;letter-spacing:-3px}
.hd .sub{font-size:12.5px;color:%(mut)s;letter-spacing:.3px;padding-bottom:9px;
  white-space:nowrap}
.hd .rt{font-size:13px;color:%(t3)s;letter-spacing:.4px;padding-bottom:5px;
  text-align:right;line-height:1.5}
.hd .rt span{display:block;font-size:11px;color:%(t4)s;margin-top:2px}

/* 主结论 */
.hero{flex:0 0 auto;display:flex;align-items:stretch;gap:22px;padding:16px 22px 14px;
  background:%(hero)s;border-color:rgba(96,165,250,.22)}
.hmain{flex:1 1 auto;min-width:0}
.hl{display:flex;align-items:baseline;gap:10px;font-size:12.5px;color:%(mut)s}
.hl em{font-style:normal;font-size:11.5px;color:%(faint)s}
.hn{font-size:72px;font-weight:600;line-height:1.02;letter-spacing:-3px;
  display:flex;align-items:baseline;gap:13px;margin-top:2px}
.hn small{font-size:20px;font-weight:400;color:%(mut)s;letter-spacing:0;margin-left:-4px}
.hn .pct{font-size:17px;font-weight:600;letter-spacing:0;align-self:center;
  padding:4px 11px;border-radius:999px}
/* 结论句：一行说完，位置在前、状态在后（后半句上青） */
.hnote{font-size:15px;color:%(t5)s;margin-top:7px;letter-spacing:.2px;
  white-space:nowrap}
.hnote b{color:%(ok)s;font-weight:600;margin-left:1px}
/* 副行：值 + 说明同行，三格等分、不画分隔线 */
.hfact{display:flex;margin-top:13px;padding-top:11px;
  border-top:1px solid rgba(255,255,255,.06)}
.fb{flex:1 1 0;display:flex;align-items:baseline;gap:7px;white-space:nowrap;
  min-width:0}
.fb b{font-size:16.5px;font-weight:600;color:%(t6)s;letter-spacing:-.2px}
.fb span{font-size:11px;color:%(faint)s}

.hside{flex:0 0 292px;display:flex;flex-direction:column;justify-content:center;
  padding-left:22px;border-left:1px solid rgba(255,255,255,.07)}
.hs{display:flex;align-items:center;gap:10px;padding:9px 0}
/* 图标底座跟纪录卡同一个规格（32 高、圆角 10、白 5%），两块卡才是一套 */
.hs .hi{flex:0 0 auto;width:32px;height:32px;border-radius:10px;display:flex;
  align-items:center;justify-content:center;background:rgba(255,255,255,.05);
  color:%(t7)s}
.hs .hk{margin-left:auto;font-size:11.5px;color:%(faint)s;white-space:nowrap}
.hs b{font-size:26px;font-weight:600;letter-spacing:-.8px;line-height:1.1}
.hs.pace b{font-size:22px}
.hs b small{font-size:12.5px;font-weight:400;color:%(mut)s;margin-left:3px}

/* 月历 */
.cal{flex:1 1 auto;min-height:0;display:flex;flex-direction:column;position:relative}
.calh{display:flex;align-items:center;justify-content:space-between;margin-bottom:7px}
.calh>span{font-size:12px;color:%(mut)s;letter-spacing:.3px}
.lg{display:flex;align-items:center;gap:12px;font-size:11px;color:%(t1)s}
.lg span{display:flex;align-items:center;gap:4px}
.lg i{width:7px;height:7px;border-radius:2px;display:block}
.lg .lgsep{width:1px;height:10px;background:rgba(255,255,255,.12);margin:0 2px}
.lg .lgrest{color:%(t1)s}
.lg .lgrest .mic{display:block;opacity:.9}
.wk{display:grid;grid-template-columns:repeat(7,minmax(0,1fr)) 54px;gap:5px;
  font-size:11px;color:%(t8)s;text-align:center;margin-bottom:5px}
.wk .wx{color:%(t2)s;font-size:11px}
.cg{display:grid;grid-template-columns:repeat(7,minmax(0,1fr)) 54px;gap:5px;
  flex:1 1 auto;min-height:0;grid-auto-rows:minmax(0,1fr)}
.cd{border-radius:10px;background:%(cell)s;border:1px solid %(line)s;
  padding:5px 7px 0;overflow:hidden;display:flex;flex-direction:column;min-height:0;
  position:relative}
/* 徽章行：力量/骑行图标 + 当日爬升。固定 11px 占位，没徽章也留空，
   否则同列的轨迹高度会一天高一天低。 */
.cd .bd{display:flex;align-items:center;gap:4px;height:11px;line-height:1;
  font-size:11px;color:%(t10)s;overflow:hidden;flex:none}
.cd .bd i{font-style:normal;display:inline-flex;align-items:center;gap:1px}
.cd .bd .bstr{color:%(str)s}
.cd .bd .bbike{color:#5FA8E0}
.cd .bd .basc{color:#D6A75A;font-weight:600}
.cd .bd .bpain{background:#E06A5F;color:#fff;font-size:11px;font-weight:700;
  line-height:10px;padding:0 3.5px;border-radius:6px;letter-spacing:0}
/* 训练重点色带：贴底沿 3px。只有跑步日有，力量/骑行日不画。
   类名不能叫 .fb——hero 的「次数·时长」那块也叫 .fb，两个作用域虽然不同，
   但 grep 统计和后人改样式时都会打架。 */
.cd .fbd{position:absolute;left:0;right:0;bottom:0;height:3px}
.cd.pad{background:%(pad)s;border-color:%(line3)s;
  background-image:repeating-linear-gradient(45deg,rgba(255,255,255,.022) 0 1px,
  transparent 1px 7px)}
.cd.off{background:%(cellrest)s;border-color:%(line4)s}
.cd.run{background:%(cellrun)s;border-color:%(line2)s}
.cd.p-long{border-color:rgba(79,214,166,.85);border-width:1.5px}
.cd.p-climb{border-color:rgba(214,167,90,.85);border-width:1.5px}
.cd.p-fast{border-color:rgba(95,168,224,.85);border-width:1.5px}
.cd .ch{display:flex;align-items:baseline;justify-content:space-between;
  font-size:11px;color:%(t3)s}
.cd .ch b{color:%(t9)s;font-weight:600}
.cd .ch .mc{font-style:normal;font-size:11px;color:%(t2)s;margin-left:3px}
.lg .lgb{width:14px;height:3px;border-radius:2px;display:inline-block;
  margin-right:4px;vertical-align:middle}
.cd>svg{width:100%;flex:1 1 auto;min-height:0;display:block;margin-top:1px}
.cd .multi{flex:1 1 auto;min-height:0;display:flex;gap:5px;margin-top:2px;
  align-items:stretch}
.cd .multi .m1{flex:1 1 auto;min-width:0;height:100%;display:block}
.cd .multi .m2{flex:0 0 35%;display:flex;flex-direction:column;gap:3px;min-width:0}
.cd .multi .m2 svg{width:100%;flex:1 1 0;min-height:0;display:block}
.cd .multi.solo{justify-content:flex-end}
.cd .multi.solo .m2{flex:0 0 40%}
.cd>svg path,.cd .multi svg path{fill:none;stroke:%(tr)s;stroke-width:1.6;
  stroke-linejoin:round;stroke-linecap:round;opacity:.72}
.cd.p-long>svg path,.cd.p-climb>svg path,.cd.p-fast>svg path{opacity:1}
.cd .nogo{flex:1 1 auto;display:flex;align-items:center;justify-content:center;
  color:%(t11)s}
.cd .nogo.run{color:%(tr)s;opacity:.5}
.cw{display:flex;align-items:center;justify-content:center;font-size:13px;
  font-weight:600;color:%(t12)s;border-left:1px solid rgba(255,255,255,.05)}
.cempty{position:absolute;left:0;right:0;top:46%;text-align:center;font-size:13px;
  color:%(t2)s;letter-spacing:.5px}

/* 纪录卡：之最三项 + 距离段三项，一行读完 */
.most{flex:0 0 auto;padding:11px 20px}
.mrow{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:12px;
  align-items:center}
.mrow.few{display:flex;justify-content:center;gap:72px}
.mo{display:flex;align-items:center;gap:9px;min-width:0}
/* 距离和自己那一格：跟左边的图标同一个方框，只是里面装的是数字 */
.mo .md,.mo .mi{flex:0 0 auto;height:32px;border-radius:10px;
  display:flex;align-items:center;justify-content:center}
.mo .mi{width:32px;background:rgba(255,255,255,.05)}
.mo .md{width:40px;font-size:13px;font-weight:600;
  letter-spacing:-.3px;line-height:1;font-variant-numeric:tabular-nums}
.mo .md em{font-style:normal;font-size:11px;font-weight:600;letter-spacing:0;
  margin-left:.5px;opacity:.85}
.mo .mt{display:flex;flex-direction:column;gap:1px;min-width:0}
.mk{font-size:11px;color:%(faint)s;white-space:nowrap;overflow:hidden;
  text-overflow:ellipsis}
.mk em{font-style:normal;font-size:11px;color:%(t2)s;margin-left:4px}
.mv{font-size:19px;font-weight:600;letter-spacing:-.4px;line-height:1.15;
  white-space:nowrap}
.mv small{font-size:11px;font-weight:400;color:%(mut)s;margin-left:2px}
.mv.none{font-size:14px;color:%(t2)s;font-weight:400}

/* 底排两卡 */
.dual{flex:0 0 auto;display:grid;grid-template-columns:1fr 1fr;gap:14px;height:188px}
.ch2{display:flex;align-items:center;justify-content:space-between;margin-bottom:6px}
.ch2>span{font-size:11.5px;color:%(mut)s}
.load,.status{padding:11px 18px 8px;display:flex;flex-direction:column;min-width:0}

/* 负荷：分组柱 */
.bars{flex:1 1 auto;display:grid;grid-template-columns:repeat(5,minmax(0,1fr));
  gap:4px;min-height:0}
.grp{display:flex;flex-direction:column;align-items:center;min-width:0}
.grp .bb{flex:1 1 auto;width:100%;display:flex;align-items:flex-end;
  justify-content:center;gap:7px;min-height:0;padding-top:14px}
/* 每根柱子自己带数值：只标跑量会让人以为琥珀柱没有数 */
.grp .bb i{position:relative;display:block;border-radius:4px 4px 2px 2px;width:23px}
.grp .bb i b{position:absolute;left:50%;transform:translateX(-50%);
  bottom:calc(100% + 4px);font-size:11px;font-weight:600;line-height:1;
  white-space:nowrap;letter-spacing:-.2px;color:%(t1)s}
.grp i.km b{color:%(cyan2)s}
.grp i.as b{color:%(amber2)s}
.grp i.km{height:var(--kh)}
.grp i.as{height:var(--ah)}
.grp i.km{background:%(barkm)s}
.grp i.as{background:%(baras)s}
.grp.on i.km{background:%(tr)s;box-shadow:0 0 16px -4px rgba(92,225,208,.75)}
.grp.on i.as{background:%(am)s}
.grp.on i.km b{color:%(tr)s}
.grp.on i.as b{color:%(am)s}
.grp span{font-size:11px;color:%(t1)s;margin-top:5px}
.grp.on span{color:%(t16)s}

/* 状态：双折线 */
.spark{flex:1 1 auto;width:100%;min-height:0;display:block}
.spark polyline{fill:none;stroke-width:2;stroke-linejoin:round;stroke-linecap:round}
.spark .pt{stroke-width:1.8;fill:%(bg)s}
.ln-speed polyline{stroke:%(blue)s}
.ln-speed .pt{stroke:%(blue)s}
.ln-speed .pt.cur{fill:%(blue)s;stroke:none}
.ln-speed .halo{fill:%(blue)s;opacity:.16;stroke:none}
.ln-speed .dl{fill:%(blue2)s}
.ln-hr polyline{stroke:%(bad)s}
.ln-hr .pt{stroke:%(bad)s}
.ln-hr .pt.cur{fill:%(bad)s;stroke:none}
.ln-hr .halo{fill:%(bad)s;opacity:.16;stroke:none}
.ln-hr .dl{fill:%(bad2)s}
.spark .dl{font-size:11px;font-weight:600;stroke:none;
  font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
.labs{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));font-size:11px;
  color:%(t1)s;text-align:center;margin-top:4px}

/* 能力画像：左六维雷达 + 右六维趋势（周报/月报共用，期数与底部趋势卡对齐） */
.abil{flex:0 0 auto;height:192px;display:flex;gap:18px;padding:10px 16px 8px;min-width:0}
.ab-r{flex:0 0 226px;min-width:0;display:flex;flex-direction:column}
.ab-t{flex:1 1 auto;min-width:0;display:flex;flex-direction:column}
.ab-h{display:flex;align-items:baseline;justify-content:space-between;gap:8px;
  flex:none;height:17px;white-space:nowrap}
.ab-h span{font-size:13.5px;font-weight:600;color:%(t18)s;letter-spacing:.2px}
.ab-h em{font-style:normal;font-size:11px;color:%(faint)s}
.ab-h em b{font-size:13px;font-weight:600;color:%(t6)s;margin:0 1px}
.ab-h i{font-style:normal;font-weight:600}
.ab-h i.up{color:%(ok)s}
.ab-h i.down{color:%(bad)s}
.abrd{display:block;width:100%;max-width:226px;height:auto;margin:2px auto 0}
.abrd-ring{fill:none;stroke:%(line2)s;stroke-width:1}
.abrd-fair{fill:none;stroke:%(tr)s;stroke-opacity:.5;stroke-width:1.3;stroke-dasharray:4 4}
.abrd-spoke{stroke:%(line2)s;stroke-width:1}
.abrd-shape{fill:%(tr)s;fill-opacity:.14;stroke:%(tr)s;stroke-width:2.2;stroke-linejoin:round}
.abrd-dot{stroke:%(surf)s;stroke-width:1.6}
.abrd-n{font-size:14px;fill:%(mut)s}
.abrd-v{font-size:19px;font-weight:700;font-variant-numeric:tabular-nums}
/* 六维固定色相：雷达顶点/标签与下方折线同色，一眼对上是哪一维 */
.abrd-dot.c1,.abrd-v.c1{fill:%(ab1)s}
.abrd-dot.c2,.abrd-v.c2{fill:%(ab2)s}
.abrd-dot.c3,.abrd-v.c3{fill:%(ab3)s}
.abrd-dot.c4,.abrd-v.c4{fill:%(ab4)s}
.abrd-dot.c5,.abrd-v.c5{fill:%(ab5)s}
.abrd-dot.c6,.abrd-v.c6{fill:%(ab6)s}
.abrd-dot.na,.abrd-v.na{fill:%(faint)s}
.ab-body{display:flex;gap:12px;flex:1 1 auto;min-height:0;margin-top:3px}
.ab-leg{flex:0 0 136px;min-width:0;display:flex;flex-direction:column;
  justify-content:space-between;padding:9px 0 13px}
.abl{display:grid;grid-template-columns:9px 28px minmax(0,1fr) 36px;
  align-items:center;column-gap:5px;height:18px}
.abl i{display:block;width:8px;height:8px;border-radius:50%}
.abl i.c1{background:%(ab1)s}
.abl i.c2{background:%(ab2)s}
.abl i.c3{background:%(ab3)s}
.abl i.c4{background:%(ab4)s}
.abl i.c5{background:%(ab5)s}
.abl i.c6{background:%(ab6)s}
.abl span{font-size:12px;color:%(mut)s;white-space:nowrap}
.abl b{font-size:14.5px;font-weight:600;line-height:1;
  font-variant-numeric:tabular-nums}
.abl b.c1{color:%(ab1)s}
.abl b.c2{color:%(ab2)s}
.abl b.c3{color:%(ab3)s}
.abl b.c4{color:%(ab4)s}
.abl b.c5{color:%(ab5)s}
.abl b.c6{color:%(ab6)s}
.abl b.na{color:%(faint)s}
.abl em{font-style:normal;font-size:11px;font-weight:600;color:%(faint)s;
  text-align:right;white-space:nowrap}
.abl em.up{color:%(ok)s}
.abl em.down{color:%(bad)s}
.ab-fig{flex:1 1 auto;min-width:0;display:flex;flex-direction:column}
.ab-svg{display:block;width:100%;height:auto;overflow:visible}
.ab-grid{stroke:%(line2)s;stroke-width:1;opacity:.4}
.ab-tick{font-size:11px;fill:%(faint)s;font-variant-numeric:tabular-nums}
.ab-base{stroke:%(line2)s;stroke-width:1;stroke-dasharray:3 4;opacity:.9}
.ab-ln{fill:none;stroke-width:2;stroke-linejoin:round;stroke-linecap:round}
.ab-ln.c1{stroke:%(ab1)s}
.ab-ln.c2{stroke:%(ab2)s}
.ab-ln.c3{stroke:%(ab3)s}
.ab-ln.c4{stroke:%(ab4)s}
.ab-ln.c5{stroke:%(ab5)s}
.ab-ln.c6{stroke:%(ab6)s}
.ab-ln.na{stroke:%(faint)s}
.ab-dot{stroke:none}
.ab-dot.c1{fill:%(ab1)s}
.ab-dot.c2{fill:%(ab2)s}
.ab-dot.c3{fill:%(ab3)s}
.ab-dot.c4{fill:%(ab4)s}
.ab-dot.c5{fill:%(ab5)s}
.ab-dot.c6{fill:%(ab6)s}
.ab-dot.na{fill:%(faint)s}
.ab-dot.cur{stroke:%(surf)s;stroke-width:1.5}
.ab-xs{position:relative;height:13px;flex:none;margin-top:1px;
  font-size:11px;color:%(faint)s}
.ab-xs span{position:absolute;top:0;white-space:nowrap}

.others{flex:0 0 auto;font-size:11.5px;color:%(t13)s;letter-spacing:.2px;
  padding:0 4px;margin-top:-2px}

/* 落款 */
.foot{flex:0 0 auto;display:flex;align-items:center;gap:9px;
  border-top:1px solid rgba(255,255,255,.06);padding-top:9px}
.fmark{display:flex;align-items:center}
.fmark svg{display:block}
.fname{font-size:12.5px;font-weight:600;color:%(t15)s;letter-spacing:.2px}
.fsep{width:1px;height:12px;background:rgba(255,255,255,.12);margin:0 3px}
.fdesc{font-size:11px;color:%(faint)s}
.flink{font-size:11px;color:%(t14)s;letter-spacing:.3px}
.trail{flex:1 1 auto;height:3px;margin:0 14px;
  background:radial-gradient(circle,rgba(143,164,191,.5) 1.1px,transparent 1.3px)
  0 0/11px 3px repeat-x;opacity:.55}
"""

def _css(theme: str = "dark", extra: str = "") -> str:
    """按主题把 CSS 里的占位符换成颜色。

    这里**不能**在模块加载时就把 `%(bg)s` 全换掉——以前那段循环直接
    把 CSS 煮成深色常量，`build_html(theme="white_orange")` 再填就没东西
    可填，白橙永远出不来深色图。颜色必须留到渲染那一刻再决定。
    """
    from . import exporttheme as ET

    css = ET.fill_css(CSS + extra, theme)
    # 画布宽高不是颜色，不进调色板；用 replace 而不是 % 格式化：CSS 里
    # 到处是 100%，少一个 %% 就是 TypeError。
    from . import artbase as _ARB

    return _ARB.wrap(css.replace("%(w)d", str(W)).replace("%(h)d", str(H)))


def build_html(d: dict, theme: str = "dark") -> str:
    """月度回顾的完整 HTML（1080×1350）。调用方负责截图。

    `theme` 只决定配色（深浅两套），版式与字号一行不变。
    """
    from . import exporttheme as ET
    label = str(d.get("label") or "")
    year = str(d.get("year") or "")
    month = str(d.get("month") or "")
    ndays = int(d.get("days_total") or 0)
    span = f"{month[5:7]}/01 - {month[5:7]}/{ndays:02d}" if month and ndays else ""
    weeks = _weeks_label(month, ndays)
    zero = not any(float(x.get("km") or 0) for x in (d.get("months") or []))
    dual = "" if zero else _load(d) + _status(d)
    body = (
        '<div class="page">'
        f'<div class="hd"><div><div class="eb">MONTHLY · {esc(year)} · 跑步</div>'
        # 周区间挂在标题右下角（脚标位置），不再单占一行：单占一行会把
        # 标题和 Hero 分开，而它本来就是「11 月」的注释。
        '<div class="ttl">'
        f'<span class="big">{esc(label)}</span>'
        + (f'<span class="sub">{esc(weeks)}</span>' if weeks else "")
        + '</div></div>'

        f'<div class="rt">{esc(span)}<span>共 {ndays} 天</span></div></div>'
        + _summary(d)
        + _records(d)
        + _calendar(d)
        + _ability(d)
        + (f'<div class="dual">{dual}</div>' if dual else "")
        + _others(d)
        + _foot(d)
        + "</div>")
    html = ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=1080">'
            f'<style>{_css(theme)}</style></head><body>{body}</body></html>')
    out = ET.recolor(html, theme)
    if str(theme) == "arknights":
        from .actcard import _ARKNIGHTS_CARD
        out = out.replace("</style>", _ARKNIGHTS_CARD + "</style>", 1)
    return out


def check() -> None:
    """最小自检：空数据也要能出一张不崩的图。"""
    assert W == 1080 and H == 1350
    assert _pct(10, 0)[0] == "—"
    assert _pct(10, 5)[0].startswith("▲") and _pct(5, 10)[0].startswith("▼")
    assert _verdict(100, 50) == "高于月均 100%"
    assert _verdict(50, 50) == "接近月均"
    assert _verdict(0, 0) == ""
    tr = [[34.2 + i * 0.0002, 108.9 + (i % 7) * 0.0003] for i in range(40)]
    assert _path(tr, 100, 60), "轨迹应该能画出来"
    assert _path(tr[:4], 100, 60) == "", "点太少不该画"

    # 缺数据的月份要断开，不能跨空点连、更不能补 0
    sp = _spark([{"speed": 9}, {"speed": 10}, {"speed": None}, {"speed": 11}],
                "speed", 100, 40)
    assert sp.count("<polyline") == 2, "中间缺数据应该断成两段"

    base = {"month": "2026-11", "label": "11 月", "year": "2026",
            "count": 0, "km": 0, "dur_h": 0, "ascent": 0, "kcal": 0,
            "days_run": 0, "days_total": 30, "pace_s": 0, "streak": 0,
            "peak": "", "mark": {}, "prev": {}, "months": [], "most": [],
            "daily": {}, "weeks": []}
    h = build_html(base)
    assert 'class="page"' in h and str(W) in h, "画布尺寸没写进 HTML"
    assert "11 月" in h and "RunnerCoach" in h and "11/01 - 11/30" in h

    # 月历必须真的把轨迹画出来：第一版把 {"track","km"} 这种字典当轨迹数组
    # 传进 _path()，格子永远是空的，而空数据自检发现不了。
    day_tr = [[34.2 + i * 0.0004, 108.9 + (i % 9) * 0.0005] for i in range(120)]
    one = dict(base, km=6.2, count=1, days_run=1, streak=4,
               daily={"05": [{"track": day_tr, "km": 6.2}]},
               mark={"long": "05"})
    h1 = build_html(one)
    assert "p-long" in h1, "单次最长那天要描绿框"
    assert '<svg viewBox="0 0 118 58">' in h1, "月历格子没画轨迹"
    assert "周累计" in h1 and 'class="cw"' in h1, "月历要有周累计"
    assert 'class="nogo"' in h1, "休息日要放月亮占位"

    # 一天两练：两条轨迹叠画，还要标 ×2
    two = dict(one, count=2,
               daily={"05": [{"track": day_tr, "km": 4.0},
                             {"track": day_tr, "km": 2.2}]})
    h2 = build_html(two)
    assert "×2" in h2, "一天多练要标 ×2"


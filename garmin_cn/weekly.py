# -*- coding: utf-8 -*-
"""周报：一周压成一张 1080×1350 的画报，版式与月报同源。

为什么另开一张，而不是把月报改成「周模式」
------------------------------------------
月历是 7 列 × 5~6 行，周历是 7 列 × 1 行，格子能大近三倍——轨迹、徽章、
训练重点色带都放得下。两者的「纪录卡」「负荷卡」口径也不同（月报有全马/
半马/10K 的截取最快一程，周报只看本周单次），硬塞进一个函数会到处 if。

复用月报的 CSS 与配色，只追加周历需要的几条规则；数据全部来自
`appapi.week_data()`，与月报同源，两处数字不会打架。
"""
from __future__ import annotations

import html as _html

from .monthly import CSS as MONTH_CSS
from .monthly import MOON, _ability, _icon, _path, _pct

W, H = 1080, 1350

_TR = "#5CE1D0"
_OK = "#4FD6A6"
_AMBER = "#D6A75A"
_BLUE = "#5FA8E0"
_BAD = "#E06A5F"

_WD = ("一", "二", "三", "四", "五", "六", "日")


def esc(v) -> str:
    return _html.escape(str(v if v is not None else ""))


def _num(v, digits: int = 1) -> str:
    try:
        return f"{float(v):.{digits}f}"
    except (TypeError, ValueError):
        return "—"


def _week_days(d: dict) -> list[tuple[str, str, dict]]:
    """7 天的 (星期, MM-DD, 当日数据)。日期从 start 顺推，不依赖库里有没有。"""
    import datetime as dt

    try:
        start = dt.date.fromisoformat(str(d.get("start") or ""))
    except (TypeError, ValueError):
        return []
    daily = d.get("daily") or {}
    meta = d.get("days") or {}
    out = []
    for i in range(7):
        day = start + dt.timedelta(days=i)
        key = day.strftime("%m-%d")
        out.append((_WD[i], key,
                    {"runs": daily.get(key) or [], "meta": meta.get(key) or {},
                     "date": day}))
    return out


def _summary(d: dict) -> str:
    prev = d.get("prev") or {}
    km = float(d.get("km") or 0)
    txt, col = _pct(km, float(prev.get("km") or 0))
    tint = ("rgba(79,214,166,.12)" if txt.startswith("▲")
            else "rgba(224,106,95,.14)" if txt.startswith("▼")
            else "rgba(143,164,191,.12)")
    count = int(d.get("count") or 0)
    dur = float(d.get("dur_h") or 0)
    days_run = int(d.get("days_run") or 0)
    fact = [
        (f"{count} 次 · {dur:.1f} h" if dur else f"{count} 次", "次数 · 时长"),
        (f"{km / 7:.1f} km", "日均"),
        (f"{days_run}/7 天", f"出勤 {days_run / 7 * 100:.0f}%"),
    ]
    # 结论句：本周最值得说的一件事（课次密度 / 强度 / 缺失）
    focus = d.get("focus") or {}
    hard = int(focus.get("threshold") or 0) + int(focus.get("anaerobic") or 0)
    if not count:
        note = "这周还没有记录，先跑一次吧"
    elif hard:
        note = f"有 <b>{hard} 天</b>上了强度，其余以有氧为主"
    elif days_run >= 5:
        note = "本周 <b>出勤扎实</b>，但强度课偏少"
    else:
        note = "本周以有氧为主，<b>没有强度课</b>"

    pace = int(d.get("pace_med") or 0)
    sides = []
    for ic, val, unit, label in (
        ("mountain", f'{float(d.get("ascent") or 0):,.0f}', "m", "累计爬升"),
        ("flame", f'{float(d.get("kcal") or 0):,.0f}', "kcal", "消耗"),
        ("stopwatch", f"{pace // 60}′{pace % 60:02d}″" if pace else "—", "/km", "平均配速"),
    ):
        sides.append(
            f'<div class="hs"><span class="hi">{_icon(ic, 17)}</span>'
            f'<b>{val}<small>{unit}</small></b>'
            f'<span class="hk">{label}</span></div>')

    return (
        '<div class="card hero">'
        '<div class="hmain">'
        f'<div class="hl">本周跑量<em>对比 {esc(prev.get("label") or "上周")}</em></div>'
        f'<div class="hn">{km:.1f}<small>km</small>'
        f'<b class="pct" style="color:{col};background:{tint}">{esc(txt)}</b></div>'
        f'<div class="hnote">{note}</div>'
        '<div class="hfact">' + "".join(
            f'<div class="fb"><b>{esc(v)}</b><span>{esc(k)}</span></div>'
            for v, k in fact) + '</div>'
        '</div>'
        f'<div class="hside">{"".join(sides)}</div>'
        '</div>')


def _records(d: dict) -> str:
    items = d.get("most") or []
    if not items:
        return ""
    cells = []
    for i, x in enumerate(items):
        color = (_OK, _AMBER, _BLUE)[i % 3]
        cells.append(
            f'<div class="rk"><span class="rkl">{esc(x.get("k"))}</span>'
            f'<b style="color:{color}">{esc(x.get("v"))}<small>{esc(x.get("u"))}</small></b>'
            f'<span class="rkd">· {esc(x.get("d"))}</span></div>')
    return ('<div class="card wrec">'
            '<div class="wrect">这一周的单次</div>'
            f'<div class="wrecb">{"".join(cells)}</div></div>')


def _cal_meta(d: dict) -> str:
    """「这一周」标题栏右侧：出勤 + 训练重点 + 负荷，一行读完。

    原来训练重点和负荷是底部两张独立卡，占掉 300px 却只有 6 行字；
    挪到标题栏后，省下的高度全给周历（格子 270 → 380），轨迹也大了。
    """
    from kernel import focus as FOC

    focus = d.get("focus") or {}
    load = d.get("load") or {}
    total = int(d.get("focus_total") or 0)
    dots = "".join(
        f'<i style="background:{FOC.colors()[k]}"></i>'
        f'<span class="fl2">{FOC.LABELS[k]} {int(focus.get(k) or 0)}</span>'
        for k in ("aerobic", "threshold", "anaerobic"))
    wk = load.get("week_load")
    acwr = load.get("acwr")
    state = str(load.get("acwr_state") or "")
    bits = [f'<span>{int(d.get("days_run") or 0)} 天有跑 · '
            f'{int(d.get("count") or 0)} 次</span>',
            '<b class="sep"></b>']
    if total:
        bits.append(f'<span class="fgrp">{dots}</span>')
        bits.append('<b class="sep"></b>')
    if wk is not None:
        bits.append(f'<span>负荷 <b>{float(wk):.0f}</b></span>')
    if acwr is not None:
        col = _OK if float(acwr) <= 1.3 else _BAD
        bits.append(f'<span>ACWR <b style="color:{col}">{float(acwr):.2f}</b></span>')
    if state:
        bits.append('<b class="sep"></b>')
        bits.append(f'<span class="st">{esc(state)}</span>')
    return '<span class="wmeta">' + "".join(bits) + "</span>"


def _calendar(d: dict) -> str:
    days = _week_days(d)
    if not days:
        return ""
    out = []
    for wd, key, v in days:
        runs = sorted(v["runs"], key=lambda t: float(t.get("km") or 0), reverse=True)
        km = sum(float(t.get("km") or 0) for t in runs)
        track = (runs[0].get("track") if runs else []) or []
        # 格子显示宽度约 95 px，轨迹点抽稀必须按像素容差来（_path 内部做），
        # 这里只留一个防 HTML 膨胀的上限——原来的 44 会把拐角全削平。
        path = _path(track, 100, 300, pad=4, keep=220) if len(track) >= 8 else ""
        meta = v["meta"]
        cls = "wd" + ("" if km else " rest")
        if path:
            art = f'<svg viewBox="0 0 100 300"><path d="{path}"/></svg>'
        elif km:
            # 有里程没轨迹：跑步机（室内跑没有 GPS）画跑步机，其余画鞋印——
            # 空着看像那天没记录（2026-12-06 反馈）。
            indoor = any("treadmill" in str(t.get("type") or "") for t in runs)
            art = (_treadmill(58) if indoor else _icon("shoe", 46))
        else:
            art = (f'<svg class="mo" viewBox="0 0 24 24" fill="none" '
                   f'stroke-linecap="round" stroke-linejoin="round">{MOON}</svg>')
        badges = ""
        if meta.get("strength"):
            badges += f'<i class="bstr">{_icon("dumbbell", 12)}</i>'
        if meta.get("bike"):
            badges += f'<i class="bbike">{_icon("bike", 12)}</i>'
        # 门槛从 100 降到 50：一天只有 79 m 爬升时格子是空的，而这一天的
        # 爬升明明进了周合计（用户对着 858 m 找不到它的出处，2026-12-11 反馈）。
        # 50 以下基本都是短距离碎跑的气压噪声，不值一个徽章。
        if float(meta.get("ascent") or 0) >= 50:
            badges += f'<i class="basc">+{float(meta["ascent"]):.0f}</i>'
        if int(meta.get("pain") or 0) > 0:
            badges += f'<i class="bpain">{int(meta["pain"])}</i>'
        from kernel import focus as FOC
        foc = (meta.get("focus") or {}).get("key")
        band = (f'<i class="fbd" style="background:{FOC.colors()[foc]}"></i>'
                if foc in FOC.colors() else "")
        out.append(
            f'<div class="{cls}">'
            f'<div class="wdh"><b>{wd}</b><span>{key[3:]}</span>'
            + (f'<em>{km:.1f}</em>' if km else '')
            + '</div>'
            f'<div class="wdd">{art}</div>'
            f'<div class="wdb">{badges}</div>{band}</div>')
    # 带复盘横条时版面多占一行（.wrv 约 40px）：周报 .page 高度写死 1350，
    # 周历格子让出对应高度（380→340），否则最下面的落款会被裁掉。
    # 用类名而不是 :has()——App 里的 WebView 旧版本不认 :has。
    tight = " tight" if (d.get("review") or {}).get("decisions") else ""
    return ('<div class="card wcal"><div class="ctitle">这一周'
            f'{_cal_meta(d)}'
            f'</div><div class="wcalg{tight}">' + "".join(out) + '</div></div>')


def _dual(d: dict) -> str:
    from kernel import focus as FOC

    focus = d.get("focus") or {}
    total = max(1, int(d.get("focus_total") or 0))
    fcolor = FOC.colors()
    rows = "".join(
        f'<div class="fl"><i style="background:{fcolor[k]}"></i>'
        f'<span>{FOC.LABELS[k]}</span><b>{int(focus.get(k) or 0)} 天</b></div>'
        for k in ("aerobic", "threshold", "anaerobic"))
    left = ('<div class="card wcol"><div class="ctitle">训练重点<span>按天</span></div>'
            f'<div class="wfocus">{rows}</div></div>')

    load = d.get("load") or {}
    ctl = load.get("ctl")
    acwr = load.get("acwr")
    state = str(load.get("acwr_state") or "")
    wk = load.get("week_load")
    pv = load.get("prev_load")
    stat = [("本周负荷", f"{wk:.0f}" if wk is not None else "—", _TR),
            ("CTL 长期", f"{ctl:.1f}" if ctl is not None else "—", _BLUE),
            ("ACWR", f"{acwr:.2f}" if acwr is not None else "—",
             _OK if (acwr or 0) <= 1.3 else _BAD)]
    cells = "".join(
        f'<div class="ws"><b style="color:{c}">{v}</b><span>{esc(k)}</span></div>'
        for k, v, c in stat)
    right = ('<div class="card wcol"><div class="ctitle">负荷'
             f'<span>{esc(state) or "—"}</span></div>'
             f'<div class="wstat">{cells}</div></div>')
    return f'<div class="wdual">{left}{right}</div>'


def _stats(d: dict) -> str:
    """近 8 周：直接复用月报的「负荷 / 状态」两张卡。

    自己画过一版四合一折线（柱+爬升+配速+心率塞两张 SVG），信息全但读不清——
    月报那套已经调过：负荷是双柱、状态是两条泳道折线、每个点都标数值，
    读者不用量高度。周报没必要再发明一遍，结构对得上就直接用。
    """
    from . import monthly as M

    series = [{"label": t.get("label"), "km": t.get("km"),
               "ascent": t.get("ascent"), "on": t.get("on"),
               "pace": t.get("pace"), "hr": t.get("hr")}
              for t in (d.get("trends") or [])]
    if len(series) < 2:
        return ""
    fake = {"months": series}
    load, status = M._load(fake), M._status(fake)
    if not load and not status:
        return ""
    return f'<div class="dual">{load}{status}</div>'


def _treadmill(size: float = 40) -> str:
    """跑步机图案：室内跑的格子没有 GPS，不能空着——那看起来像没记录。"""
    # 侧视：加厚的跑带 + 一条纹理 + 右侧立柱 + 顶部控制台。
    # 别再画小人：显示尺寸只有 50 px 上下，头/身/腿三条线会糊成一团黑点，
    # 「跑带 + 立柱 + 控制台」三个部件反而一眼能认（2026-12-06 第二版）。
    body = ('<rect x="2.6" y="14.4" width="15" height="3.6" rx="1.8"/>'
            '<path d="M5.8 16.2h7.4"/>'
            '<path d="M17.6 14.4 20.2 6.6"/>'
            '<rect x="18.7" y="4" width="3.9" height="2.9" rx=".9"/>')
    return (f'<svg class="tm" viewBox="0 0 24 24" width="{size:g}" '
            f'height="{size:g}" fill="none" stroke-linecap="round" '
            f'stroke-linejoin="round">{body}</svg>')


def _loadbars(d: dict) -> str:
    """每日训练负荷：7 根柱，能看出强度是摊开的还是堆在周末。"""
    series = d.get("load_series") or []
    if not series:
        return ""
    top = max([float(x.get("v") or 0) for x in series] + [1.0])
    total = float((d.get("load") or {}).get("week_load")
                  or sum(float(x.get("v") or 0) for x in series))
    # 柱子单独装一层 .lbb：数字与日期是固定行高，柱子只在中间那层按比例长。
    # 直接给 <i> 写 height:100% 会让「542」顶到卡片标题上（W45 实测重叠）。
    cells = "".join(
        f'<div class="lb"><b>{int(x.get("v") or 0)}</b>'
        f'<div class="lbb"><i style="height:'
        f'{max(2.0, float(x.get("v") or 0) / top * 100):.0f}%"></i></div>'
        f'<span>{esc(str(x.get("d") or "")[3:])}</span></div>'
        for x in series)
    return ('<div class="card wload"><div class="ctitle">每日负荷'
            f'<span>合计 {total:.0f}</span></div>'
            f'<div class="lbars">{cells}</div></div>')


def _others(d: dict) -> str:
    items = d.get("others") or []
    if not items:
        return ""
    txt = " · ".join(f'{esc(o.get("label"))} {int(o.get("n") or 0)} 次' for o in items)
    return f'<div class="others">另有 {txt}</div>'


def _review(d: dict) -> str:
    """周复盘接进周报：下周只调一件事 + 一句回应统计（来自 weekreview.brief）。

    没建议记录（decisions=0）整块不画——分享图不放「这周没有记录」的空提示；
    有记录时也只写一句可执行的事，和复盘页同一个 `adjust` 来源，不另写文案。
    做成一条紧凑横条而不是新卡：周报 .page 是固定 1350 高，多一张 90px 的卡
    会把最下面的落款挤出画布（overflow:hidden 直接裁掉）。
    """
    rv = d.get("review") or {}
    if not int(rv.get("decisions") or 0):
        return ""
    adj = rv.get("adjust") or {}
    text = str(adj.get("text") or "")
    if not text:
        return ""
    adopted = int(rv.get("adopted") or 0)
    useless = int(rv.get("useless") or 0)
    bits = [f'本周 {int(rv.get("decisions") or 0)} 条建议']
    bits.append(f'采纳 {adopted} · 没用 {useless}' if (adopted + useless)
                else "还没表态")
    why = str(adj.get("why") or "")
    return (
        '<div class="wrv">'
        '<span class="wrv-k">下周只调一件事</span>'
        f'<span class="wrv-t">{esc(text)}</span>'
        f'<span class="wrv-m">{esc(" · ".join(bits))}'
        + (f'（{esc(why)}）' if why else "")
        + '</span></div>')


def _foot(d: dict) -> str:
    from . import brand

    return ('<div class="foot">'
            f'<span class="fmark">{brand.mark_svg(28, tile=True)}</span>'
            '<span class="fname">RunnerCoach</span>'
            '<span class="fsep"></span>'
            f'<span class="fdesc">{esc(d.get("year") or "")} 年 '
            f'{esc(d.get("label") or "")} · 周度回顾</span>'
            '<span class="trail"></span>'
            '<span class="flink">runnercoach.cn</span>'
            '</div>')


EXTRA_CSS = """
/* 月报的 .page 宽高是 %(w)d 占位符（历史遗留、替换不掉），这里写死 */
.page{width:1080px;height:1350px;justify-content:space-between;gap:10px}
.wrec{padding:14px 22px 15px;flex:0 0 auto}
.wrect{font-size:12px;letter-spacing:1.6px;color:%(t3)s}
.wrecb{display:flex;gap:18px;margin-top:9px}
.rk{flex:1;display:flex;align-items:baseline;gap:8px;min-width:0}
.rk + .rk{border-left:1px solid rgba(255,255,255,.1);padding-left:20px}
.rkl{font-size:12px;color:%(mut)s;white-space:nowrap}
.rk b{font-size:25px;font-weight:600;letter-spacing:-.6px;
  font-variant-numeric:tabular-nums}
.rk b small{font-size:12px;font-weight:400;color:%(t21)s;margin-left:2px}
.rkd{margin-left:auto;font-size:11.5px;color:%(t2)s}

.wcal{flex:0 0 auto;padding:12px 14px 8px}
.wcal .ctitle{margin-bottom:8px;align-items:center}
.wmeta{display:flex;align-items:center;gap:9px;font-size:11px;color:%(mut)s;
  flex-wrap:nowrap;white-space:nowrap;overflow:hidden}
.wmeta b{font-weight:600;color:%(t17)s}
.wmeta .sep{width:1px;height:11px;background:rgba(255,255,255,.13);flex:none}
.wmeta .fgrp{display:flex;align-items:center;gap:5px}
.wmeta .fgrp i{width:7px;height:7px;border-radius:2px;flex:none}
.wmeta .fl2{color:%(t20)s}
.wmeta .st{color:%(t1)s}
.wcalg{display:grid;grid-template-columns:repeat(7,1fr);gap:9px}
.wd{height:380px;border-radius:12px;background:%(cellrun)s;border:1px solid %(line2)s;
  position:relative;overflow:hidden;padding:9px 10px 0;display:flex;
  flex-direction:column}
/* 有「下周只调一件事」横条时让周历格子变矮：导出卡固定 1350 高 */
.wcalg.tight .wd{height:340px}
.wd.rest{background:%(cellrest)s;border-color:%(line4)s}
.wdh{display:flex;align-items:baseline;gap:5px;font-size:12px;color:%(t3)s}
.wdh b{font-size:14px;color:%(t17)s;font-weight:600}
.wdh span{font-size:11px;color:%(t2)s}
.wdh em{margin-left:auto;font-style:normal;font-size:14px;font-weight:600;
  color:%(t9)s;font-variant-numeric:tabular-nums}
.wdd{flex:1 1 auto;min-height:0;display:flex;align-items:center;justify-content:center;
  padding:4px 0 2px}
.wdd svg{width:100%;height:100%;display:block}
.wd path{fill:none;stroke:#5CE1D0;stroke-width:2.6;stroke-linecap:round;
  stroke-linejoin:round;opacity:.9}
/* 休息日的月牙：.wd path 的 stroke 会盖掉 svg 上的 stroke，必须写到 path 上，
   否则七个月牙全变成亮青色、还跟轨迹一个粗细。 */
.wd .mo{width:34px;height:34px}
.wdd .tm{width:62%;height:auto;max-height:70%}
.wd .tm path,.wd .tm rect{fill:none;stroke:%(tm)s;
  stroke-width:1.9;stroke-linecap:round;stroke-linejoin:round}
.wdd .ic{width:46px;height:46px;color:%(t23)s}
.wd .mo path{stroke:%(moon)s;stroke-width:1.1;fill:none}
.wdb{display:flex;align-items:center;gap:5px;height:20px;font-size:11px;
  color:%(t10)s;flex:none;padding-bottom:8px}
.wdb i{font-style:normal;display:inline-flex;align-items:center;gap:1px}
.wdb .bstr{color:%(str)s}
.wdb .bbike{color:#5FA8E0}
.wdb .basc{color:#D6A75A;font-weight:600}
.wdb .bpain{background:#E06A5F;color:#fff;font-size:11px;font-weight:700;
  line-height:11px;padding:0 4px;border-radius:6px}
.wd .fbd{position:absolute;left:0;right:0;bottom:0;height:3px}

.ctitle{display:flex;align-items:baseline;justify-content:space-between;
  font-size:15px;font-weight:600;color:%(t18)s;margin-bottom:9px}
.ctitle span{font-size:12px;font-weight:400;color:%(t22)s}

.wtr{flex:0 0 auto;padding:12px 18px 10px}
.trsvg{width:100%;height:auto;display:block;margin-top:4px}
.wtr{padding-bottom:12px}
.trsvg text{font-family:inherit}

.wload{flex:0 0 auto;padding:12px 20px 8px}
.lbars{display:grid;grid-template-columns:repeat(7,1fr);gap:9px;
  height:150px;margin-top:6px}
.lb{display:flex;flex-direction:column;align-items:center;height:100%;gap:3px}
.lb b{font-size:12px;color:%(t9)s;font-variant-numeric:tabular-nums;
  line-height:1.1;flex:none}
.lbb{flex:1 1 auto;min-height:0;width:64%;display:flex;align-items:flex-end}
.lbb i{display:block;width:100%;background:%(bar2)s;border-radius:7px 7px 0 0}
.lb span{font-size:11px;color:%(t2)s;flex:none}

/* 月报的负荷/状态卡是按 5 个月排的，周报有 8 周：不改列数会折成两行、
   柱子还会溢出卡片（2026-12-06 截图）。 */
.dual .bars,.dual .labs{grid-template-columns:repeat(8,minmax(0,1fr))}
.dual .bars{gap:6px}
.dual .labs{font-size:11px}
.dual .grp b{font-size:11px}
/* 8 周只有月报一半的列宽：两个数值各让一点字号，并锁死不换行，
   否则 W44 的 10/14 会糊成一坨。爬升柱头必须有数——只靠柱高读不出量。 */
.dual .grp b{font-size:11px;white-space:nowrap;letter-spacing:-.3px}
.dual .grp .bb i{margin:0 -2px}
/* 爬升的数字用琥珀，和跑量的灰青分开：两列数挨着，同色根本分不清谁是谁 */
.dual .grp i.as b{color:%(amber3)s}
.dual .grp.on i.as b{color:#D6A75A}
.dual .grp span{font-size:11px}

.wdual{display:flex;gap:14px;flex:0 0 auto}
.wcol{flex:1;padding:16px 22px 18px}
.wcol .ctitle{margin-bottom:6px}
.wfocus,.wstat{display:flex;flex-direction:column;gap:7px}
.fl{display:flex;align-items:center;gap:9px;font-size:14px;color:%(t19)s}
.fl i{width:9px;height:9px;border-radius:2px;flex:none}
.fl b{margin-left:auto;color:%(ink)s;font-weight:600;font-variant-numeric:tabular-nums}
.ws{display:flex;align-items:baseline;gap:9px}
.ws b{font-size:26px;font-weight:600;letter-spacing:-.6px;
  font-variant-numeric:tabular-nums;min-width:74px}
.ws span{font-size:12.5px;color:%(mut)s}

/* 周复盘（weekreview.brief）接进周报：一条紧凑横条，不新起卡面，
   避免把固定 1350 高的版面顶出画布。 */
.wrv{flex:0 0 auto;display:flex;align-items:baseline;gap:10px;
  padding:9px 18px;border-radius:12px;background:%(surf)s;
  border:1px solid %(line2)s;border-left:3px solid %(tr)s;min-width:0}
.wrv-k{font-size:11px;letter-spacing:.8px;color:%(tr)s;font-weight:600;flex:none}
.wrv-t{font-size:14px;font-weight:600;color:%(ink)s;flex:none;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:560px}
.wrv-m{font-size:11px;color:%(mut)s;flex:1 1 auto;min-width:0;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
"""


def build_html(d: dict, theme: str = "dark") -> str:
    """返回周报整页 HTML（1080×1350）。`theme` 只换配色，不动版式。"""
    from . import exporttheme as ET
    from .monthly import _css as _mcss
    year = str(d.get("year") or "")
    label = str(d.get("label") or "")
    span = str(d.get("span") or "")
    prev = d.get("prev") or {}
    body = (
        '<div class="page">'
        f'<div class="hd"><div><div class="eb">WEEKLY · {esc(year)} · 跑步</div>'
        f'<div class="ttl"><span class="big">{esc(label)}</span></div></div>'
        f'<div class="rt">{esc(span)}'
        f'<span>上周同期 {float(prev.get("km") or 0):.1f} km</span></div></div>'
        + _summary(d)
        + _records(d)
        + _calendar(d)
        + _ability(d)
        + _stats(d)
        + _others(d)
        + _review(d)
        + _foot(d)
        + "</div>")
    html = ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=1080">'
            f'<style>{_mcss(theme, EXTRA_CSS)}</style>'
            f'</head><body>{body}</body></html>')
    out = ET.recolor(html, theme)
    # arknights：在 recolor 之后追加，避免设计稿的青/玻璃色被主题重映射改掉
    if str(theme) == "arknights":
        from .actcard import _ARKNIGHTS_CARD
        out = out.replace("</style>", _ARKNIGHTS_CARD + "</style>", 1)
    return out


def check() -> None:
    """空数据也要能出一张不崩的图。"""
    assert W == 1080 and H == 1350
    base = {"ok": True, "week": "2026-W49", "year": "2026", "label": "第 49 周",
            "span": "11/30 - 12/06", "start": "2026-11-30", "end": "2026-12-06",
            "km": 0, "count": 0, "dur_h": 0, "ascent": 0, "kcal": 0,
            "days_run": 0, "pace_med": 0, "prev": {"label": "上周同期", "km": 0},
            "most": [], "daily": {}, "days": {}, "focus": {},
            "focus_total": 0, "load": {}, "others": []}
    h = build_html(base)
    assert 'class="page"' in h and "第 49 周" in h
    assert (h.count('class="wd"') + h.count('class="wd rest"')) == 7,         "周历要正好 7 格"
    assert "RunnerCoach" in h

    tr = [[34.2 + i * 0.0004, 108.9 + (i % 9) * 0.0005] for i in range(120)]
    one = dict(base, km=6.2, count=1, days_run=1,
               daily={"12-01": [{"track": tr, "km": 6.2}]},
               days={"12-01": {"focus": {"key": "aerobic"}, "strength": 1,
                               "ascent": 320}},
               most=[{"k": "最长一次", "v": "6.2", "u": "km", "d": "12-01"}])
    h1 = build_html(one)
    assert '<svg viewBox="0 0 100 300">' in h1, "周历格子没画轨迹"
    assert "bstr" in h1 and "basc" in h1, "徽章没画"
    assert 'class="fbd"' in h1, "训练重点色带没画"

# -*- coding: utf-8 -*-
"""「历史」tab 的两个页面：每日看板 + 历史活动列表。

  /view?date=YYYY-MM-DD   按需生成该日看板，注入统一移动端适配与日期导航
  /history                 历史活动列表（区间 / 类型 / 分页 / 点一行出活动图）

页面外壳、色板、卡片和点击转发全部走 `ui.py`，和其它 tab 保持一致。
全程只读本地库、不联网；`data-aid` 由 ui.BRIDGE_JS 转给原生出图。
"""
from __future__ import annotations

import datetime as dt
import html
from pathlib import Path
from urllib.parse import urlencode

from . import i18n as I18N
from . import ui

PAGE = 60          # 一页活动条数


def _esc(v) -> str:
    return html.escape(str(v if v is not None else ""), quote=True)


def _one(qs: dict, key: str, default: str = "") -> str:
    vals = qs.get(key) or [default]
    return str(vals[0] if vals and vals[0] is not None else default).strip()


def _date(qs: dict, key: str, default: str = "") -> str:
    s = _one(qs, key, default)
    try:
        dt.date.fromisoformat(s)
        return s
    except (TypeError, ValueError):
        return default


def _shift(day: str, n: int) -> str:
    try:
        return (dt.date.fromisoformat(day) + dt.timedelta(days=n)).isoformat()
    except (TypeError, ValueError):
        return day


def _q(**kw) -> str:
    return urlencode({k: v for k, v in kw.items() if v not in (None, "")})


def coverage() -> dict:
    """兼容入口：真正的实现在 ui.coverage，所有 tab 共用一份。"""
    return ui.coverage()


def nav_html(day: str, cov: dict, from_: str = "history") -> str:
    """兼容入口：导航条由 ui 统一渲染。"""
    return ui.nav_html(day, cov, from_)


def index_section(cov: dict) -> str:
    """「历史」页顶部的覆盖情况与按日期查看看板的入口。"""
    if not cov.get("days"):
        return ('<div class="card"><div class="empty">还没有同步运动数据。'
                '回到「今日」下拉同步，App 会在后台补齐更早的记录。</div></div>')
    first, last = cov["first"], cov["last"]
    quick = "".join(
        f'<a class="chip" href="/view?date={_esc(d)}&from=history" data-nopush>{_esc(d[5:])}</a>'
        for d in (cov.get("recent") or [])[:12])
    dates = (f'<form class="filters" method="get" action="/view" data-nopush style="margin-top:12px">'
             f'<input type="hidden" name="from" value="history">'
             f'<label>看板日期 <input type="date" name="date" '
             f'min="{_esc(first)}" max="{_esc(last)}" value="{_esc(last)}"></label>'
             f'<button class="btn primary" type="submit">查看看板</button></form>')
    return (f'<div class="grid three">' +
            ui.stat("每日数据", f"{cov['days']} 天", f"{first} ~ {last}") +
            ui.stat("活动", f"{cov['activities']} 条", f"最早 {cov['act_first'] or '—'}") +
            ui.stat("每日看板", "已就绪", "选择日期查看") +
            '</div>' + f'<div class="card" style="margin-top:10px">{dates}'
            f'<div class="tags">{quick}</div></div>')


def _message(title: str, text: str, cov: dict) -> str:
    links = '<div class="pager">'
    if cov.get("last"):
        links += (f'<a class="btn" href="/view?date={cov["last"]}&from=history">'
                  '看最新一天的看板</a>')
    links += '</div>'
    return ui.page("HISTORY · 历史", title, "本地 · 离线可用",
                   ui.sec("提示", f'<div class="card"><div class="empty">{_esc(text)}'
                          f'</div>{links}</div>'), ui.chip("本机数据", "ok"),
                   back=("返回历史", "/history"))


def view_page(qs: dict) -> str:
    """按日期出看板：调 dashboard(..., live=False) 生成，再注入统一导航与适配样式。"""
    from . import appapi as A

    cov = coverage()
    today = dt.date.today().isoformat()
    day = _date(qs, "date", cov.get("last") or today)
    from_ = "today" if _one(qs, "from") == "today" else "history"
    if cov.get("first") and not (cov["first"] <= day <= cov["last"]):
        return _message(
            "这一天还没有每日数据",
            f"{day} 不在已同步的日期范围 {cov['first']} ~ {cov['last']} 内。"
            "更早的每日数据会在后台陆续补齐。已同步的活动"
            "可以直接在「历史活动」里查到。", cov)
    r = A.dashboard(day, False)
    if not r.get("ok"):
        return _message("看板生成失败", str(r.get("error") or "未知错误"), cov)
    try:
        doc = Path(str(r["html"])).read_text(encoding="utf-8")
    except OSError as e:
        return _message("看板打不开", str(e), cov)
    # 看板是独立产物，桌面 file:// 打开时不带这些；只有走 /view 才注入。
    from . import theme as TH

    fix = f"<style>{ui.DASH_FIX}{TH.report_css()}</style>"
    return doc.replace("</head>", fix + "</head>", 1).replace(
        "<body>", "<body>" + ui.nav_html(day, cov, from_), 1)


def _month_end(key: str) -> str:
    """`2026-11` → `2026-11-30`。月长度不一致，不能一律拼 -31。"""
    try:
        y, m = int(key[:4]), int(key[5:7])
    except (ValueError, IndexError):
        return key
    d = dt.date(y, m, 28)
    while (d + dt.timedelta(days=1)).month == m:
        d += dt.timedelta(days=1)
    return d.isoformat()


def _month_bars(months: list[dict], hot: str = "", link: str = "") -> str:
    """周期柱状图（纯 SVG，不引第三方库，离线可用）。

    `hot` 是「当前这一根」的 key（日期 `2026-11-08` 或月份 `2026-11`）。
    旧版固定把最后一根画成实色 —— 那只对「近 12 个月」成立；一旦柱状图
    跟着选中的历史月份走，最后一根不再是「本月」，实色就成了误导。
    """
    today_hint = hot
    if not months:
        return '<div class="empty">还没有活动记录。可以回到「今日」下拉同步。</div>'
    n = len(months)
    # 周/月视图会给到 28~31 根：密排时隐藏数值、轴标签每 5 格标一次，
    # 否则 9px 宽的柱子上挤一堆字比柱子本身还乱。
    dense = n > 14
    vapor = max((float(m.get("km") or 0) for m in months), default=0.0) or 1.0
    # viewBox 按手机实际宽度设计（不是 792）：按 792 画再缩到 420 屏，
    # 11px 的刻度字会被缩成 6px，等于没标。桌面端用 max-width 兜住。
    W, H = 400, 210
    pad_b, pad_t, gap = 38, 24, (3 if dense else 6)
    bw = (W - gap * (n - 1)) / n
    bars = []
    for i, m in enumerate(months):
        km = float(m.get("km") or 0)
        x = i * (bw + gap)
        cur = bool(today_hint) and str(m.get("key") or "") == today_hint
        show_lab = (not dense) or i == 0 or ((i + 1) % 5 == 0 and (n - 1 - i) >= 3) or i == n - 1
        lab = (f'<text x="{x + bw / 2:.0f}" y="{H - 12}" text-anchor="middle" '
               f'font-size="11" fill="var(--ink-3,#8296AE)">{_esc(m.get("label") or "")}</text>'
               if show_lab else "")
        if km <= 0:
            # 没跑的日子画一个基线点，不再画 6px 的「假柱」。
            bars.append(f'<circle cx="{x + bw / 2:.0f}" cy="{H - pad_b - 2.5:.0f}" '
                        f'r="2" fill="var(--ink-3,#8296AE)" opacity=".55"/>' + lab)
            if link and not dense:
                hit = (f'<rect x="{x:.0f}" y="{pad_t - 12:.0f}" width="{bw:.0f}" '
                       f'height="{H - pad_b - pad_t + 12:.0f}" fill="transparent" '
                       f'pointer-events="all"/>')
                href = link.format(key=str(m.get("key") or ""))
                bars[-1] = f'<a href="{_esc(href)}" data-nopush>{hit}{bars[-1]}</a>'
            continue
        h = 6 + (H - pad_b - pad_t) * (km / vapor)
        y = H - pad_b - h
        bars.append(
            f'<rect x="{x:.0f}" y="{y:.0f}" width="{bw:.0f}" height="{h:.0f}" rx="4" '
            f'fill="url(#mb)" opacity="{1 if cur else 0.44}"/>'
            + (f'<text x="{x + bw / 2:.0f}" y="{y - 7:.0f}" text-anchor="middle" '
               f'font-size="11" fill="{"var(--brand-ink,#9CC6FF)" if cur else "var(--ink-3,#8296AE)"}">{km:.0f}</text>'
               if not dense else "")
            + lab)
        if link and not dense:
            hit = (f'<rect x="{x:.0f}" y="{pad_t - 12:.0f}" width="{bw:.0f}" '
                   f'height="{H - pad_b - pad_t + 12:.0f}" fill="transparent" '
                   f'pointer-events="all"/>')
            href = link.format(key=str(m.get("key") or ""))
            bars[-1] = (f'<a href="{_esc(href)}" data-nopush>{hit}'
                        f'{bars[-1]}</a>')
    return (f'<svg viewBox="0 0 {W} {H}" width="100%" '
            f'xmlns="http://www.w3.org/2000/svg" '
            f'style="display:block;max-width:520px;margin:0 auto">'
            f'<defs><linearGradient id="mb" x1="0" y1="1" x2="0" y2="0">'
            f'<stop offset="0" stop-color="var(--brand,#2563EB)"/>'
            f'<stop offset="1" stop-color="var(--blue,#5EA0FF)"/>'
            f'</linearGradient></defs>{"".join(bars)}</svg>')


def _week_span(key: str) -> tuple[str, str]:
    """`2026-W45` → 该 ISO 周的周一 / 周日。

    不能直接用活动里的 min/max 日期：那只是「这周有跑的那几天」，
    周视图的柱状图要的是完整一周（没跑的日子也该占一根空柱）。
    """
    try:
        y, w = int(str(key)[:4]), int(str(key)[6:])
        mon = dt.date.fromisocalendar(y, w, 1)
    except (TypeError, ValueError):
        return "", ""
    return mon.isoformat(), (mon + dt.timedelta(days=6)).isoformat()


_WEEKDAY = "一二三四五六日"


def _weekday_series(days: list[dict]) -> list[dict]:
    """逐日序列的刻度从「8」换成「日」：周视图里光看数字读不出星期几。"""
    out = []
    for d in days:
        try:
            i = dt.date.fromisoformat(str(d.get("key"))).weekday()
        except (TypeError, ValueError):
            out.append(d)
            continue
        out.append({**d, "label": _WEEKDAY[i]})
    return out


def _bucket_rows(items: list[dict], mode: str, kind: str, sel: str = "") -> str:
    """周/月/年分组列表：每行是一个周期汇总。

    点一行**留在当前粒度**、把柱状图和汇总切到那个周期（`sel`），
    不再直接跳去活动明细 —— 以前一律 `mode=list`，于是「点哪个月都只看到
    最新那个月的图」。明细改成周期卡片上的「看这 N 次活动」按钮。
    """
    if not items:
        return '<div class="empty">这个范围里还没有活动。</div>'

    # 空周期不单独占一行：12 个月里 7 个是 0 次时，列表一半是空白，
    # 真正的月份被稀释掉（设计语言 §4.10）。单个空周期直接不渲染，
    # 连续的空周期合并成一条虚线行，展开才看。
    def _gap(chunk: list[dict]) -> str:
        if not chunk:
            return ""
        if len(chunk) == 1:
            return ""          # 单个空月：直接不画
        a, b = str(chunk[0].get("key") or ""), str(chunk[-1].get("key") or "")
        unit = {"week": "周", "month": "个月", "year": "年"}.get(mode, " 个周期")
        inner = "".join(
            f'<div class="gi">{_esc(str(x.get("key") or ""))}·无记录</div>'
            for x in chunk)
        return (f'<details class="gap"><summary>'
                f'<span>{_esc(a)} – {_esc(b)} · {len(chunk)} {unit}无记录</span>'
                f'<span class="gx">展开</span></summary>{inner}</details>')

    # 进度条的基准：这批周期里跑量最多的那个。用「占最大值多少」而不是
    # 「占目标多少」——历史没有目标，横向比较才是这一列要回答的问题。
    _maxkm = max([float(b.get("km") or 0) for b in items] or [0.0]) or 1.0
    _today = dt.date.today()
    if mode == "week":
        iso = _today.isocalendar()
        _cur_key = f"{iso.year}-W{iso.week:02d}"
    elif mode == "month":
        _cur_key = _today.strftime("%Y-%m")
    else:
        _cur_key = str(_today.year)

    rows = []
    _empty: list[dict] = []
    for b in items:
        if not (b.get("count") or 0):
            _empty.append(b)
            continue
        if _empty:
            rows.append(_gap(_empty))
            _empty = []
        key = str(b.get("key") or "")
        span = ""
        if mode == "week":
            # 行的日期用**完整 ISO 周**（周一到周日），不用活动里的 min/max：
            # 某一周只跑了周二、周四时，min/max 会显示成「11-03~11-05」，
            # 看着像这周只有三天，和柱状图的 7 根对不上。
            ws, we = _week_span(key)
            span = f"{ws[5:]}~{we[5:]}" if ws and we else (b.get("label") or "")
            title = key[5:] or key
        elif mode == "month":
            title = key
        else:
            title = key
        # 左列第二行：说清这一段是「正在进行」还是「有多长」，比写次数有用
        if key == _cur_key:
            sub = "进行中"
        elif mode == "week":
            sub = span
        elif mode == "month":
            end = str(b.get("end") or _month_end(key) or "")
            sub = f"{int(end[8:10])} 天" if len(end) >= 10 else "整月"
        else:
            sub = "12 个月"
        km = float(b.get("km") or 0)
        pct = max(3, min(100, round(100 * km / _maxkm))) if km > 0 else 0
        desc = (f"{b.get('count') or 0} 次 · {km:.1f} km"
                f" · {float(b.get('dur_h') or 0):.1f} 小时")
        href = f"/history?{_q(mode=mode, sel=key, type=kind)}"
        _on = " on" if (bool(sel) and key == sel) else ""
        row = (
            f'<a class="prow{_on}" href="{_esc(href)}" data-nopush>'
            f'<span class="pm">{_esc(title)}'
            f'<i{" class=\"now\"" if key == _cur_key else ""}>{_esc(sub)}</i></span>'
            f'<span class="pd">{_esc(desc)}'
            f'<span class="pb"><i style="width:{pct}%"></i></span></span>'
            '<span class="go" aria-hidden="true">›</span></a>')
        if mode == "week":
            # 周视图行上挂「周报」：和月报同一个按钮位、同一套兜底
            # （网页版没有原生桥就打开 /app/weekly 自己截图）。
            fallback = f"location.href='/app/weekly?d={_esc(key)}'"
            row = (
                '<div class="pmwrap">' + row +
                f'<button class="pmbtn" data-act="weekly:{_esc(key)}" '
                f'onclick="if(!(window.GC&&GC.action)){{{fallback}}}'
                f'event.preventDefault()">周报</button></div>')
        if mode == "month":
            # 「月报」按钮只挂在月视图的行上。它不能塞进 .prow 里——那是 <a>，
            # 套 <a> 是非法的；所以另起一层 wrapper，按钮绝对定位压在行右端。
            # 没有原生桥（网页版）就退回 /app/monthly 看图，不留死按钮。
            fallback = f"location.href='/app/monthly?month={_esc(key)}'"
            row = (
                '<div class="pmwrap">' + row +
                f'<button class="pmbtn" data-act="monthly:{_esc(key)}" '
                f'onclick="if(!(window.GC&&GC.action)){{{fallback}}}'
                f'event.preventDefault()">月报</button></div>')
        rows.append(row)
    if _empty:
        rows.append(_gap(_empty))
    return "".join(rows)


def history_page(qs: dict) -> str:
    """历史页：页首月度跑量统计 + 按周/月/年管理 + 活动明细列表。

    三种视图共用同一个 `mode` 参数：`list` 是原来的活动分页列表；
    `week` / `month` / `year` 显示周期汇总，点一行再回到该周期的明细。
    """
    from . import appapi as A

    cov = coverage()
    start = _date(qs, "start")
    end = _date(qs, "end")
    kind = _one(qs, "type", "run") or "all"
    if kind not in ("", "all", "run", "bike"):
        kind = ""
    stats_kind = kind if kind else "run"
    sport_name = "骑行" if stats_kind == "bike" else "运动" if stats_kind == "all" else "跑步"
    volume_name = "骑行里程" if stats_kind == "bike" else "运动距离" if stats_kind == "all" else "跑量"
    mode = _one(qs, "mode", "list")
    if mode not in ("list", "week", "month", "year", "compare"):
        mode = "list"
    pick = mode == "list" and _one(qs, "pick") == "1"
    addto = _one(qs, "addto")
    page_msg = _one(qs, "msg")
    try:
        offset = max(0, int(_one(qs, "offset", "0") or 0))
    except ValueError:
        offset = 0

    stats = A.history_stats(None, None, stats_kind)
    if not stats.get("ok"):
        stats = {}
    total = stats.get("total") or {}
    cur_m = stats.get("month") or {}
    cur_y = stats.get("year") or {}
    months = stats.get("months") or []

    # 「多少次」「累计多少公里」在下面的概览里已经写着——页头再来一遍，
    # 读者会以为上下两个数不一样。页头只留「从哪天开始」和「数据在哪」。
    _first = str((stats.get("range") or {}).get("first") or "").strip()
    chips = ((ui.chip(f"since {_first}" if I18N.is_en() else f"{_first} 起", "ok") if _first else "") +
             ui.chip("本机 · 离线可用"))

    # ---- 页首：三个数和一张柱状图
    # 单位从值里拆出去：`.val` 只放数字（21px，约 55px 宽），
    # 「13.5 km」整串塞进去要 82px，而卡片内容宽就是 82px —— 必然折行。
    # 三个数字是一句话的三个时间尺度（本月/本年/累计），拆成三张卡反而
    # 读不出递进关系；一行摆开，一眼能看出「这个月占全年多少」。
    hero = (f'<div class="ovrow">'
            f'<div class="ovc"><div class="v">{float(cur_m.get("km") or 0):.1f}'
            f'<small>km</small></div><div class="k">本月{volume_name}</div></div>'
            f'<div class="ovc"><div class="v">{float(cur_y.get("km") or 0):.0f}'
            f'<small>km</small></div><div class="k">本年{volume_name}</div></div>'
            f'<div class="ovc"><div class="v">{float(total.get("km") or 0):.0f}'
            f'<small>km</small></div><div class="k">累计{volume_name}</div></div></div>'
            f'<div class="tinyline">'
            f'本月 {cur_m.get("count") or 0} 次 · '
            f'今年 {cur_y.get("count") or 0} 次 · '
            f'共 {total.get("count") or 0} 次 · {float(total.get("dur_h") or 0):.0f} 小时'
            f'</div>')
    today = dt.date.today().isoformat()

    def chart_card(title: str, series: list, hot: str = "", foot: str = "",
                   link: str = "") -> str:
        """柱状图卡片。series 为空（例如这段确实没数据）就不占位置。"""
        if not series:
            return ""
        return (f'<div class="card" style="margin-bottom:10px">'
                f'<h3>{_esc(title)}</h3>{_month_bars(series, hot, link)}{foot}</div>')

    def range_stats(rs: str, re_: str) -> dict:
        """按周期范围再取一次统计；取不到就用空序列。"""
        if not (rs and re_):
            return {}
        got = A.history_stats(rs, re_, stats_kind)
        return got if got.get("ok") else {}

    def period_foot(rs: str, re_: str, count, km, dur_h) -> str:
        """柱状图下面那行「这个周期跑了多少」+ 进明细的按钮。

        以前「点月份」就是进明细；现在点行是**选中**这个月，
        进明细挪到这个按钮上，两条路都还在。
        """
        if not (rs and re_):
            return ""
        # 英文日期在 360 宽下会在连字符处折成「2026- / 12-31」，很难看；
        # 同年只保留月日。
        _span = (f"{rs[5:]} ~ {re_[5:]}"
                 if I18N.is_en() and len(rs) >= 10 and len(re_) >= 10
                 and rs[:4] == re_[:4] else f"{rs} ~ {re_}")
        if not count:
            return (f'<div class="note" style="margin-top:8px">'
                    f'这个周期没有活动 · {_span}</div>')
        href = f"/history?{_q(mode='list', start=rs, end=re_, type=kind)}"
        return (f'<div class="note" style="margin-top:8px">'
                f'{float(km or 0):.1f} km · {count} 次 · '
                f'{float(dur_h or 0):.1f} 小时 · {_span}</div>'
                f'<div class="pager" style="margin-top:8px">'
                f'<a class="btn primary" href="{href}" data-nopush>'
                f'看这 {count} 次活动的明细</a></div>')

    # ---- 视图切换
    def mchip(label: str, m: str) -> str:
        on = ' class="ok"' if mode == m else ""
        return (f'<a{on} href="/history?{_q(mode=m, type=kind)}" '
                f'data-nopush>{label}</a>')

    # 分段控件：一条胶囊槽 + 选中块（§5 历史页、§4.5）
    # 原来是两排散装 chip，选中态靠加个绿点，看不出「这是一组单选」。
    switch = ('<div class="seg">' + mchip("活动列表", "list") +
              mchip("按周", "week") + mchip("按月", "month") +
              mchip("按年", "year") + mchip("同类", "compare") + '</div>')
    if mode != "compare":
        # 「同类」看的是课程主题维度，和 跑步/骑行 的运动类型筛选无关
        switch += '<div class="seg">' + ''.join(
            f'<a class="{"ok" if stats_kind == key else ""}" '
            f'href="/history?{_q(mode=mode, type=key)}" data-nopush>{label}</a>'
            for key, label in (("run", "跑步"), ("bike", "骑行"), ("all", "全部运动"))) + '</div>'

    # ---- 分组视图
    # `sel` 是「当前选中的周期 key」。点下面任意一行都会带着它回到本粒度，
    # 柱状图/汇总跟着它走；不传就默认最新一期。旧版没有这个参数，
    # 于是无论点哪个月，图上永远是最近那个月。
    if mode == "week":
        weeks = list(stats.get("weeks") or [])        # 旧 → 新
        keys = [str(w.get("key") or "") for w in weeks]
        sel = _one(qs, "sel")
        if sel not in keys:
            sel = keys[-1] if keys else ""
        cur = next((w for w in weeks if str(w.get("key")) == sel), {})
        rs, re_ = _week_span(sel) if sel else ("", "")
        # 同上：整周 7 根都画，周中打开也是 7 根（后几天是 0），
        # 否则周三只画 3 根，和月视图的疏密完全对不上。
        bs = range_stats(rs, re_)
        chart = chart_card(f"{sel} 每日{volume_name}（km）" if sel else f"本周每日{volume_name}（km）",
                           _weekday_series(bs.get("days") or []),
                           hot=today,
                           foot=period_foot(rs, re_, cur.get("count"),
                                            cur.get("km"), cur.get("dur_h")))
        groups = _bucket_rows(list(reversed(weeks)), "week", kind, sel)
        grouping = ui.sec("最近 12 周", switch + chart
                          + '<div style="margin-top:10px">' + groups + '</div>')
    elif mode == "month":
        keys = [str(m.get("key") or "") for m in months]
        sel = _one(qs, "sel")
        if sel not in keys:
            sel = keys[-1] if keys else ""
        cur = next((m for m in months if str(m.get("key")) == sel), {})
        rs = f"{sel}-01" if sel else ""
        re_ = _month_end(sel) if sel else ""
        # 整月都要铺出来：11 月才到 9 号也画满 30 根，后面是 0。
        # 以前这里把 re_ 截到今天，月初打开只有 9 根柱子，图被压成一条窄带，
        # 也看不出「这个月还剩多少天」。柱状图的刻度本来就是按月数量身定的
        # （dense 分支就是为 28~31 根写的）。
        bs = range_stats(rs, re_)
        chart = chart_card(f"{sel} 每日{volume_name}（km）" if sel else f"本月每日{volume_name}（km）",
                           bs.get("days") or [], hot=today,
                           foot=period_foot(rs, re_, cur.get("count"),
                                            cur.get("km"), cur.get("dur_h")))
        groups = _bucket_rows(
            [{"key": m["key"], "count": m["count"], "km": m["km"],
              "dur_h": m.get("dur_h") or 0,
              "start": m["key"] + "-01", "end": _month_end(m["key"])}
             for m in reversed(months)], "month", kind, sel)
        grouping = ui.sec("最近 12 个月", switch + chart
                          + '<div style="margin-top:10px">' + groups + '</div>')
    elif mode == "year":
        years = list(stats.get("years") or [])        # 新 → 旧
        keys = [str(y.get("key") or "") for y in years]
        sel = _one(qs, "sel")
        if sel not in keys:
            sel = keys[0] if keys else ""
        cur = next((y for y in years if str(y.get("key")) == sel), {})
        rs = f"{sel}-01-01" if sel else ""
        re_ = f"{sel}-12-31" if sel else ""
        bs = range_stats(rs, re_)
        # 年视图固定 12 根：当年没到的月份是空柱，不裁剪，
        # 否则「1~11 月」和「1~12 月」的图长得不一样，反而不易横向比较。
        chart = chart_card(f"{sel} 年各月{volume_name}（km）" if sel else f"本年各月{volume_name}（km）",
                           bs.get("months") or [], hot=today[:7],
                           link="/history?mode=month&type=" + kind + "&sel={key}",
                           foot=period_foot(rs, re_, cur.get("count"),
                                            cur.get("km"), cur.get("dur_h")))
        groups = _bucket_rows(
            [{"key": y["key"], "count": y["count"], "km": y["km"],
              "dur_h": y.get("dur_h") or 0, "start": y["key"] + "-01-01",
              "end": y["key"] + "-12-31"}
             for y in years], "year", kind, sel)
        grouping = ui.sec("按年份", switch + chart
                          + '<div style="margin-top:10px">' + groups + '</div>')
    elif mode == "compare":
        # 同类训练对比：我的对比组（手动注册）+ 系统建议（结构指纹）
        # 口径与判读在 similar.py，用户组在 comparegroups.py，页面在 compare.py。
        from . import compare as _CMP

        _m = f'<div class="cmp-msg">{_esc(page_msg)}</div>' if page_msg else ""
        grouping = ui.sec("同类训练", switch + _m + _CMP.groups_list_html())
    else:
        grouping = ui.sec("按周期查看", switch)

    # ---- 活动明细（mode == list）
    detail = ""
    if mode == "list":
        r = A.activities(start or None, end or None, kind or None, PAGE, offset)
        if not r.get("ok"):
            return _message("历史活动查询失败", str(r.get("error") or "未知错误"), cov)
        items = r.get("items") or []
        # 底纹素材：轨迹 / 力量课肌肉图，**只读本地明细**。一页 60 条，
        # 一条条打网络会把页面拖到转圈；拿不到就不画，列表照样读。
        try:
            A.decorate_art(items)
        except Exception:      # noqa: BLE001 - 装饰失败不该让历史页挂掉
            pass
        s = r.get("start") or cov.get("act_first") or ""
        e = r.get("end") or dt.date.today().isoformat()
        scope = f"{s} ~ {e}" if s else "全部"

        selected_all = " selected" if kind in ("", "all") else ""
        selected_run = " selected" if kind == "run" else ""
        selected_bike = " selected" if kind == "bike" else ""
        form = f"""<form class="card filters" method="get" action="/history" data-nopush>
      <input type="hidden" name="mode" value="list">
      <label>开始日期 <input type="date" name="start" value="{_esc(start)}"></label>
      <label>结束日期 <input type="date" name="end" value="{_esc(end)}"></label>
      <label>运动类型 <select name="type">
        <option value="all"{selected_all}>全部运动</option>
        <option value="run"{selected_run}>只看跑步</option>
        <option value="bike"{selected_bike}>只看骑行</option>
      </select></label>
      <button class="btn primary" type="submit">筛选</button>
      <div class="tags" style="width:100%">
        <a class="chip" href="/history?{_q(mode='list', type=kind, start=_shift(e, -29), end=e)}" data-nopush>近 30 天</a>
        <a class="chip" href="/history?{_q(mode='list', type=kind, start=_shift(e, -89), end=e)}" data-nopush>近 90 天</a>
        <a class="chip" href="/history?{_q(mode='list', type=kind, start=_shift(e, -364), end=e)}" data-nopush>近 365 天</a>
        <a class="chip" href="/history?{_q(mode='list', type=kind)}" data-nopush>全部</a>
      </div></form>"""

        from . import artbg as _AB
        from . import icons as _IC

        def _art(i: dict) -> str:
            """一行活动的底纹：有轨迹给路线，力量课给肌肉图，其余留空。"""
            svg, _k = _AB.for_item(i, w=96.0, h=56.0, keep=70, pad=4.0,
                                   right_pad=4.0, tr_cls="rb-tr", mu_cls="rb-mu")
            return svg

        if pick:
            # 「挑活动建对比组」模式（?pick=1）：行变多选 checkbox，整页一个 POST 表单。
            # 不需要原生改动：本地 serve / 网页版都接 `/__compare/<act>` 写路由。
            def _pick_row(i):
                aid = _esc(i.get("id") or "")
                title = f"{i.get('date')} {i.get('start')} · {i.get('name')}"
                desc = (f"{i.get('dist', 0):.2f} km · {i.get('metric_text') or i.get('pace')} · "
                        f"时长 {i.get('dur')} · 心率 {i.get('hr') or '—'}")
                return (f'<label class="row cmp-pickrow">'
                        f'<input class="cmp-pick-cb" type="checkbox" name="aid" value="{aid}">'
                        f'<span class="cmp-pick-main"><span class="cmp-pick-t">{_esc(title)}</span>'
                        f'<span class="cmp-pick-d">{_esc(desc)}</span></span></label>')

            _pr = "".join(_pick_row(i) for i in items)
            if not _pr:
                _pr = '<div class="empty">这个范围没有可选活动。</div>'
            from . import comparegroups as _CG

            _ugs = _CG.list_groups()
            _sel_opts = "".join(
                f'<option value="{_esc(u.get("id"))}"'
                f'{" selected" if u.get("id") == addto else ""}>'
                f'{_esc(u.get("name"))}（{len(u.get("aids") or [])} 次）</option>'
                for u in _ugs)
            _sel_add = ((f'<select name="gid" aria-label="选择已有对比组">{_sel_opts}</select>'
                         '<button class="btn" type="submit">加入所选对比组</button>'
                         '<span class="cmp-muted">或</span>') if _ugs else '')
            _next = "/history?mode=list&pick=1" + (f"&addto={addto}" if addto else "")
            _msg_html = (f'<div class="cmp"><div class="cmp-msg">{_esc(page_msg)}</div></div>'
                         if page_msg else "")
            _pick_head = (
                '<div class="cmp-pickbar">'
                '<b>勾选 2 次以上结构相近的活动</b>'
                '<span class="cmp-muted">系统按分圈/动作组自动识别类型；活动名字不规整也能建组</span>'
                '</div>')
            _pick_foot = (
                '<div class="cmp-pickbar">'
                f'<input type="hidden" name="next" value="{_esc(_next)}">'
                + _sel_add +
                '<input type="text" name="name" maxlength="40" placeholder="新对比组名称（可留空自动起名）">'
                '<button class="btn primary" type="submit" formaction="/__compare/create">新建对比组</button>'
                '<a class="chip" href="/history?mode=list">取消</a>'
                '</div>')
            rows = (_msg_html +
                    '<form method="post" action="/__compare/add" class="cmp-pickform">'
                    + _pick_head + _pr + _pick_foot + '</form>')
        else:
            rows = "".join(
                ui.row(_IC.sport_ico(str(i.get("type") or i.get("kind") or "")),
                       f"{i.get('date')} {i.get('start')} · {i.get('name')}",
                       f"{i.get('dist', 0):.2f} km · {i.get('metric_text') or i.get('pace')} · "
                       f"时长 {i.get('dur')} · 心率 {i.get('hr') or '—'}",
                       aid=str(i.get("id") or ""), tone="b", bg=_art(i))
                for i in items)
            if not rows:
                # 空态即入口（引导设计 §5）：筛选筛空了和一条记录都没有是两件事，
                # 前者给「清除筛选」，后者给「去连接数据源」，别都写「暂无数据」。
                _any = int(total.get("count") or 0) > 0
                _filtered = _any and (bool(start or end) or stats_kind != "run")
                if not _any:
                    rows = ('<div class="empty">还没有活动记录。</div>'
                            '<a class="gaprow" href="/me">还没有连接数据源'
                            '<b>去连接 →</b></a>')
                elif _filtered:
                    rows = (f'<div class="empty">这段时间没有{sport_name}记录。'
                            '可以扩大日期范围，或换个运动类型。</div>'
                            '<a class="gaprow" href="/history?mode=list">清除筛选'
                            '<b>看全部活动 →</b></a>')
                else:
                    rows = ('<div class="empty">这段时间没有更多活动了。</div>'
                            '<a class="gaprow" href="/history?mode=list">回到最新'
                            '<b>看最近的活动 →</b></a>')
            rows = ('<div class="tags" style="margin:8px 0 2px">'
                    '<a class="chip" href="/history?mode=list&pick=1">＋ 挑活动建对比组</a>'
                    '<span class="note">自己选成员、起名，不依赖活动名称</span></div>') + rows

        pager = '<div class="pager">'
        _pickq = {"pick": "1" if pick else "", "addto": addto if pick else ""}
        if offset:
            pager += (f'<a class="btn" href="/history?'
                      f'{_q(mode="list", start=start, end=end, type=kind, offset=max(0, offset - PAGE), **_pickq)}" '
                      f'data-nopush>↑ 较新的活动</a>')
        if r.get("has_more"):
            pager += (f'<a class="btn primary" href="/history?'
                      f'{_q(mode="list", start=start, end=end, type=kind, offset=offset + PAGE, **_pickq)}" '
                      f'data-nopush>↓ 加载更早的活动</a>')
        pager += '</div>'

        # 柱子可点：点哪个月就切到「按月」并选中它，省得先去按月再翻。
        chart = chart_card(f"近 12 个月{volume_name}（km）", months,
                           hot=str((stats.get("month") or {}).get("key") or ""),
                           foot='<div class="note" style="margin-top:6px">点击柱子查看对应月份</div>',
                           link="/history?mode=month&type=" + kind + "&sel={key}")
        _total_n = int(r.get("total") or 0)
        _range_txt = (f"当前 {offset + 1}~{offset + len(items)} 条 · 共 {_total_n} 条"
                      if items else f"共 {_total_n} 条")
        detail = (ui.sec("活动", chart + rows + pager +
                         '<div class="note" style="margin-top:8px">'
                         f'{_range_txt} · {_esc(scope)}'
                         '</div>') +
                  '<details class="fold"><summary>按日期或类型筛选'
                  '<span class="fx">›</span></summary>' + form + '</details>')

    # 日汇总与活动明细是**两张表、两条补全路径**：日汇总按天拉，活动靠翻列表。
    # 出过「日汇总补到 3 年前、活动只到 8 个月前」的事故（2026-11-27 那个
    # 「一段只补 10 天」），页面当时完全不解释，用户只看到「说 3 年却只有 8 个月」。
    # 现在只要两张表的起点差出 3 个月以上，就把实情写在概览下面。
    gap_note = ""
    try:
        import datetime as _dt

        _d1 = _dt.date.fromisoformat(str(cov.get("first") or "")[:10])
        _d2 = _dt.date.fromisoformat(str(cov.get("act_first") or "")[:10])
        if (_d2 - _d1).days >= 90:
            gap_note = ('<div class="note" style="margin-top:-2px">'
                        f'每日体征已同步至 {cov.get("first")}（共 {cov.get("days")} 天），'
                        f'活动明细从 {cov.get("act_first")} 起；更早的记录会在后台陆续补齐。</div>')
    except (TypeError, ValueError):
        gap_note = ""

    body = ui.sec("概览", hero + gap_note) + grouping + detail
    page_css = ""
    if mode == "compare" or pick:
        from . import compare as _CMP

        page_css = _CMP.CSS
    return ui.page("HISTORY · 历史", "历史数据",
                   "按周、月、年回顾你的训练与里程", body, chips, css=page_css)

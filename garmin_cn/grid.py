# -*- coding: utf-8 -*-
"""朋友圈九宫格：9 张 1080×1080 的单格拼成一张 3240×3240。

为什么不是「一张 3×3 的图直接发」
--------------------------------
微信九宫格是**九张独立图片**按 3×3 排出来的。所以这里按「一格一个主题」
拼成一张大图（预览 / 一次保存），边距按 0 算——切九张时每张正好 1080×1080，
不会因为缝隙裁掉内容。网页端用 canvas 切（见 webapp 的「保存九张」）。

九格的主题（顺序即发布顺序）
----------------------------
1 封面      月份 + 跑量           2 构成    跑步/力量/骑行/徒步
3 跑量趋势  近 5 个月              4 月历    每天的跑量深浅 + 关键日
5 训练重点  有氧/阈值/无氧          6 状态    平均配速 / 平均心率
7 纪录      最长 / 爬升 / 最快      8 距离段  全马 / 半马 / 10K
9 落款      一句总结

数据全部来自 `appapi.monthly_data()`，和月报同源——两处数字对不上是最难解释
的 bug，所以这里不重新算任何指标。
"""
from __future__ import annotations

import datetime as dt
import html as _html

CELL = 1080
W = CELL * 3

_TR = "#5CE1D0"
_OK = "#4FD6A6"
_AMBER = "#D6A75A"
_BLUE = "#5FA8E0"
_INK = "#EDF1F5"
_MUT = "#8FA4BF"
_FAINT = "#5C6B80"


def esc(v) -> str:
    return _html.escape(str(v if v is not None else ""))


def _num(v, digits: int = 1) -> str:
    try:
        return f"{float(v):.{digits}f}"
    except (TypeError, ValueError):
        return "—"


def _cell(kicker: str, title: str, body: str, cls: str = "",
          idx: int = 0) -> str:
    # 右上角的大号序号是纯装饰：1080 的格子里内容只有 3–4 行，不加点东西
    # 会显得空；01–09 的水印同时给九张图一个阅读顺序。
    no = f'<div class="no">{idx:02d}</div>' if idx else ""
    return (f'<div class="c {cls}">{no}'
            f'<div class="kk">{esc(kicker)}</div>'
            f'<div class="t">{esc(title)}</div>'
            f'{body}</div>')


def _focus_days(d: dict) -> tuple[dict[str, int], int]:
    """训练重点的天数分布（按天，不按课）。"""
    cnt = {"aerobic": 0, "threshold": 0, "anaerobic": 0}
    for v in (d.get("days") or {}).values():
        f = (v or {}).get("focus") or {}
        if f.get("key") in cnt:
            cnt[f["key"]] += 1
    return cnt, sum(cnt.values())


def _heat(d: dict) -> str:
    """轨迹月历：一天一格，格子里放当天那条轨迹的剪影。

    只放色块太单薄——9 宫里这一格本来就该是「这个月我都在哪跑」的地图感，
    和月报的轨迹月历同一口径：底色按跑量分 4 档，轨迹用青色细线，
    三类关键日描琥珀框，休息日放月牙。
    """
    from .monthly import MOON, _path

    month = str(d.get("month") or "")
    try:
        y, m = (int(x) for x in month.split("-"))
        first = dt.date(y, m, 1)
        ndays = (dt.date(y + (m == 12), (m % 12) + 1, 1) - dt.timedelta(days=1)).day
    except (TypeError, ValueError):
        return ""
    daily = d.get("daily") or {}
    mark = d.get("mark") or {}
    keys = {str(mark.get(k) or "") for k in ("long", "climb", "fast")}
    top = max((sum(float(t.get("km") or 0) for t in v) for v in daily.values()),
              default=1.0) or 1.0
    cells = ['<div class="hk"></div>'] * first.weekday()
    for day in range(1, ndays + 1):
        key = f"{day:02d}"
        runs = [t for t in (daily.get(key) or []) if isinstance(t, dict)]
        km = sum(float(t.get("km") or 0) for t in runs)
        best = max(runs, key=lambda t: float(t.get("km") or 0), default={})
        track = best.get("track") or []
        path = _path(track, 96, 54, pad=3, keep=40) if len(track) >= 8 else ""
        lv = 0 if km <= 0 else min(4, max(1, int(round(km / top * 4))))
        cls = "tc rest" if km <= 0 else f"tc l{lv}"
        if key in keys:
            cls += " mk"
        art = ""
        if path:
            art = f'<svg viewBox="0 0 96 54"><path d="{path}"/></svg>'
        elif km <= 0:
            art = (f'<svg class="mo" viewBox="0 0 24 24" fill="none" '
                   f'stroke-linecap="round" stroke-linejoin="round">{MOON}</svg>')
        cells.append(f'<div class="{cls}"><b>{day}</b>{art}</div>')
    while len(cells) % 7:
        cells.append('<div class="hk"></div>')
    return '<div class="heat">' + "".join(cells) + "</div>"


def _bars(d: dict) -> str:
    rows = d.get("months") or []
    top = max([float(r.get("km") or 0) for r in rows] + [1.0])
    out = []
    for r in rows:
        km = float(r.get("km") or 0)
        h = max(2.0, km / top * 100)
        on = " on" if r.get("on") else ""
        out.append(f'<div class="bc{on}"><i style="height:{h:.0f}%"></i>'
                   f'<b>{km:.0f}</b><span>{esc(r.get("label"))}</span></div>')
    return '<div class="bars">' + "".join(out) + "</div>"


def build_html(d: dict) -> str:
    """返回 3240×3240 的整页 HTML（9 格）。"""
    label = str(d.get("label") or "")
    km = float(d.get("km") or 0)
    count = int(d.get("count") or 0)
    days_run = int(d.get("days_run") or 0)
    hours = float(d.get("dur_h") or 0)
    prev = d.get("prev") or {}
    pace = int(d.get("pace_med") or 0)
    hr = int(d.get("hr") or 0)
    others = d.get("others") or []
    most = {str(x.get("k")): x for x in (d.get("most") or [])}
    prs = {str(x.get("label")): x for x in (d.get("prs") or [])}
    fcnt, ftot = _focus_days(d)

    # 1 封面
    delta = ""
    try:
        pv = float(prev.get("km") or 0)
        if pv > 0:
            pct = (km - pv) / pv * 100
            delta = (f'<div class="dlt {"up" if pct >= 0 else "dn"}">'
                     f'{"▲" if pct >= 0 else "▼"} {abs(pct):.0f}% · 对比上月</div>')
    except (TypeError, ValueError):
        pass
    c1 = _cell("RUNNERCOACH · MONTHLY", label, (
        f'<div class="big">{_num(km)}<small>km</small></div>{delta}'
        f'<div class="sub">{count} 次 · {days_run} 天 · {hours:.1f} 小时</div>'
    ), "cover", 1)

    # 2 构成
    rows2 = "".join(
        f'<div class="row"><span>{esc(o.get("label"))}</span>'
        f'<b>{int(o.get("n") or 0)} 次</b><em>{float(o.get("h") or 0):.1f} h</em></div>'
        for o in others) or '<div class="row empty">这个月只有跑步</div>'
    c2 = _cell("训练构成", "除了跑步", (
        f'<div class="row first"><span>跑步</span><b>{count} 次</b>'
        f'<em>{km:.1f} km</em></div>{rows2}'), "", 2)

    # 3 跑量趋势
    c3 = _cell("近 5 个月", "跑量", _bars(d), "", 3)

    # 4 月历热力
    _ran = len([1 for v in (d.get("daily") or {}).values()
                if sum(float(t.get("km") or 0) for t in v) > 0])
    _rest = max(0, int(d.get("days_total") or 0) - _ran)
    c4 = _cell("每天的跑量", "月历", _heat(d) + (
        f'<div class="sub">{_ran} 天有跑 · {_rest} 天休息</div>' if _ran else ""),
        "", 4)

    # 5 训练重点
    fcolor = {"aerobic": _OK, "threshold": _AMBER, "anaerobic": "#F87171"}
    bar = "".join(
        f'<i style="flex:{max(1, fcnt[k])} 0 0;background:{fcolor[k]}"></i>'
        for k in ("aerobic", "threshold", "anaerobic") if fcnt[k])
    leg = "".join(
        f'<div class="fl"><i style="background:{fcolor[k]}"></i>'
        f'<span>{n}</span><b>{fcnt[k]} 天</b></div>'
        for k, n in (("aerobic", "有氧"), ("threshold", "阈值"), ("anaerobic", "无氧")))
    c5 = _cell("训练重点", "强度分布", (
        f'<div class="fbar">{bar}</div>'
        f'<div class="fleg">{leg}</div>'
        f'<div class="sub">按心率分区：有氧 Z1–Z3 · 阈值 Z4 · 无氧 Z5</div>'), "", 5)

    # 6 状态
    c6 = _cell("平均", "状态", (
        f'<div class="kv"><div><b>{pace // 60}′{pace % 60:02d}″</b>'
        f'<span>平均配速 /km</span></div>'
        f'<div><b>{hr or "—"}</b><span>平均心率 bpm</span></div></div>'), "", 6)

    # 7 纪录
    def _most(k: str, unit: str, title: str) -> str:
        x = most.get(k) or {}
        return (f'<div class="row"><span>{title}</span>'
                f'<b>{esc(x.get("v") or "—")}</b><em>{unit}</em></div>')
    c7 = _cell("这个月的单次", "纪录", (
        _most("单次最长", "km", "最长一次")
        + _most("单次爬升最多", "m", "爬升最多")
        + _most("最快配速", "/km", "最快配速")), "", 7)

    # 8 距离段
    def _pr(k: str) -> str:
        x = prs.get(k) or {}
        return (f'<div class="row"><span>{k}</span>'
                f'<b>{esc(x.get("v") or "—")}</b><em>{esc(x.get("txt") or "")}</em></div>')
    c8 = _cell("截取最快一程", "距离段", _pr("全马") + _pr("半马") + _pr("10K"), "", 8)

    # 9 落款
    c9 = _cell("RUNNERCOACH", "在路上", (
        f'<div class="slogan">{esc(label)} · {days_run} 天在路上</div>'
        '<div class="foot">下次见。</div>'), "last", 9)

    css = """
*{box-sizing:border-box;margin:0;padding:0}
body{width:3240px;height:3240px;background:#0C1016;overflow:hidden;
  font-family:"PingFang SC","Noto Sans CJK SC","Microsoft YaHei",sans-serif;
  -webkit-font-smoothing:antialiased}
.g{display:grid;grid-template-columns:repeat(3,1080px);grid-template-rows:repeat(3,1080px)}
.c{width:1080px;height:1080px;padding:96px 88px;background:#12161B;
  display:flex;flex-direction:column;justify-content:center;position:relative;
  overflow:hidden;color:#EDF1F5}
.c:nth-child(2n){background:#10151B}
.no{position:absolute;right:70px;top:60px;font-size:150px;font-weight:800;
  color:rgba(255,255,255,.045);letter-spacing:-6px;line-height:1;
  font-variant-numeric:tabular-nums}
.c::after{content:"";position:absolute;inset:0;
  box-shadow:inset 0 0 0 1px rgba(255,255,255,.045)}
.kk{font-size:23px;letter-spacing:4px;color:#5CE1D0;font-weight:700}
.t{font-size:68px;font-weight:800;margin-top:12px;letter-spacing:1px}
.big{font-size:184px;font-weight:800;line-height:1;margin-top:26px;
  font-variant-numeric:tabular-nums;letter-spacing:-3px}
.big small{font-size:44px;font-weight:600;color:#8FA4BF;margin-left:14px;letter-spacing:0}
.sub{font-size:26px;color:#8FA4BF;margin-top:26px;line-height:1.5}
.dlt{font-size:25px;color:#4FD6A6;margin-top:22px;font-weight:600}
.dlt.dn{color:#E06A5F}
.cover .t{font-size:76px}
.row{display:flex;align-items:baseline;gap:18px;padding:26px 0;
  border-bottom:1px solid rgba(255,255,255,.07);font-size:32px;color:#9FB0C4}
.row.first{margin-top:22px}
.row b{color:#EDF1F5;font-size:40px;font-variant-numeric:tabular-nums}
.row em{color:#5C6B80;font-style:normal;font-size:24px;margin-left:auto}
.row.empty{color:#5C6B80;font-size:26px;border:0}
.bars{display:flex;align-items:flex-end;gap:26px;height:560px;margin-top:34px}
.bc{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;
  height:100%;gap:12px}
.bc i{display:block;width:100%;background:#243247;border-radius:10px 10px 0 0}
.bc.on i{background:#5CE1D0}
.bc b{font-size:26px;color:#9FB0C4;font-variant-numeric:tabular-nums}
.bc.on b{color:#EDF1F5}
.bc span{font-size:24px;color:#5C6B80}
.bc.on span{color:#8FA4BF}
.heat{display:grid;grid-template-columns:repeat(7,1fr);gap:9px;margin-top:26px}
.hk{height:112px;border-radius:11px;background:rgba(255,255,255,.018)}
.tc{height:112px;border-radius:11px;background:#18212D;position:relative;
  overflow:hidden;padding:7px 8px}
.tc b{position:relative;z-index:1;font-size:17px;color:#7A8A9E;font-weight:600;
  font-variant-numeric:tabular-nums}
.tc svg{position:absolute;left:5px;right:5px;top:21px;bottom:4px;
  width:calc(100% - 10px);height:calc(100% - 25px)}
.tc path{fill:none;stroke:#5CE1D0;stroke-width:2.8;stroke-linecap:round;
  stroke-linejoin:round}
.tc.l1{background:#17232C}.tc.l2{background:#17302A}
.tc.l3{background:#1B4034}.tc.l4{background:#20513F}
.tc.l1 path{opacity:.5}.tc.l2 path{opacity:.7}
.tc.l3 path{opacity:.88}.tc.l4 path{opacity:1;stroke-width:2.7}
.tc.mk{box-shadow:inset 0 0 0 2px #D6A75A}
.tc.rest{background:#141B24}
.tc .mo{left:50%;top:50%;width:44px;height:44px;transform:translate(-50%,-46%);
  stroke:#3E4C5E;stroke-width:1.1}
.tc.rest b{color:#4C5B70}
.fbar{display:flex;height:34px;border-radius:17px;overflow:hidden;margin-top:40px;
  background:#1A2331}
.fleg{margin-top:34px}
.fl{display:flex;align-items:center;gap:16px;font-size:30px;color:#9FB0C4;
  padding:13px 0}
.fl i{width:18px;height:18px;border-radius:5px}
.fl b{margin-left:auto;color:#EDF1F5;font-size:32px;font-variant-numeric:tabular-nums}
.kv{display:flex;gap:70px;margin-top:40px}
.kv b{display:block;font-size:104px;font-weight:800;letter-spacing:-2px;
  font-variant-numeric:tabular-nums}
.kv span{display:block;font-size:24px;color:#8FA4BF;margin-top:8px}
.slogan{font-size:46px;margin-top:34px;color:#9FB0C4}
.foot{font-size:28px;color:#5C6B80;margin-top:22px}
.last .t{font-size:86px;color:#5CE1D0}
"""
    return (f'<!DOCTYPE html><html><head><meta charset="utf-8">'
            f'<style>{css}</style></head><body>'
            f'<div class="g">{c1}{c2}{c3}{c4}{c5}{c6}{c7}{c8}{c9}</div>'
            '</body></html>')


def check() -> None:
    """最小自检：9 格、尺寸、没有未替换的占位。"""
    d = {"label": "11 月", "month": "2026-11", "km": 270.9, "count": 29,
         "days_run": 26, "days_total": 30, "dur_h": 38.6, "pace_med": 326,
         "hr": 146, "prev": {"km": 163.0}, "months": [], "most": [], "prs": [],
         "others": [], "daily": {}, "mark": {}, "days": {}}
    h = build_html(d)
    assert h.count('class="c') == 9, "九宫格不是 9 格"
    assert h.count('class="no"') == 9, "九格序号不齐"
    assert "3240px" in h and "1080px" in h
    assert "None" not in h

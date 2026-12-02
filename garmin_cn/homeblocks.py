# -*- coding: utf-8 -*-
"""首页可插拔模块的实际渲染。

`ui._home_html` 只负责按布局拼接；具体每一块长什么样放在这里。分两类：

* **本地模块**：历史概览 / 最近活动 / 常用工具，直接读本机库或拼按钮，
  进首页就有，不联网。
* **远程模块**：AI 今日建议 / 教练点评 / 训练小组。首页只放占位，
  页面加载后由 `/__block/<id>` 取片段；慢和失败都只影响这一块。

所有函数返回一个完整的 `<section class="rc-panel">`，方便前端直接
`outerHTML` 替换占位。远程模块只允许本机访问（serve._block 校验）。
"""
from __future__ import annotations

import datetime as dt
import time

from .ui import esc

# AI 建议/小组失败后短时间内别再重试：首页每次打开都触发一次远程请求，
# 服务不可用或模型报错时会变成「一开首页就卡一块 + 反复花钱」。只记进程内，
# 不落盘——重启 App 相当于允许再试一次。
_FAIL_AT: dict[str, float] = {}
_FAIL_HTML: dict[str, str] = {}
_FAIL_TTL = 600.0


def _fail_block(key: str, html: str) -> str:
    _FAIL_AT[key] = time.time()
    _FAIL_HTML[key] = html
    return html


def _recent_fail(key: str) -> str:
    if time.time() - _FAIL_AT.get(key, 0.0) < _FAIL_TTL:
        return _FAIL_HTML.get(key, "")
    return ""


def _clear_fail(key: str) -> None:
    _FAIL_AT.pop(key, None)
    _FAIL_HTML.pop(key, None)


def _panel(title: str, body: str, *, win: str = "", extra: str = "") -> str:
    win_html = f'<span class="rc-win">{esc(win)}</span>' if win else ""
    return ('<section class="rc-panel">'
            f'<div class="rc-panel-hd"><span class="rc-eyebrow">{esc(title)}</span>'
            f'{win_html}</div>{body}{extra}</section>')


def _prompt(text: str, href: str = "", label: str = "") -> str:
    """空态即入口：先说要什么，再给一个能点的去处。"""
    if not href:
        return f'<p class="note">{esc(text)}</p>'
    return (f'<p class="note">{esc(text)}</p>'
            f'<div class="pager"><a class="btn sm primary" href="{esc(href)}">'
            f'{esc(label or "去看看")}</a></div>')


# ---------------------------------------------------------------- 历史

def hist_overview() -> str:
    """历史概览：本月 / 本年 / 累计 + 近 12 个月柱状图。本地库，离线可用。"""
    from . import appapi as A
    from . import history as H

    try:
        stats = A.history_stats(None, None, "run") or {}
    except Exception as e:      # noqa: BLE001 - 首页不能因为一块可选内容变空
        return _panel("历史概览", _prompt(f"读不到历史统计：{type(e).__name__}",
                                          "/history", "打开历史"))
    total = stats.get("total") or {}
    if not stats.get("ok") or not int(total.get("count") or 0):
        return _panel("历史概览",
                      _prompt("还没有活动记录，先同步一次。", "/me", "去连接数据源"))
    cur_m = stats.get("month") or {}
    cur_y = stats.get("year") or {}
    months = stats.get("months") or []
    hero = (
        '<div class="ovrow">'
        f'<div class="ovc"><div class="v">{float(cur_m.get("km") or 0):.1f}'
        f'<small>km</small></div><div class="k">本月跑量</div></div>'
        f'<div class="ovc"><div class="v">{float(cur_y.get("km") or 0):.0f}'
        f'<small>km</small></div><div class="k">本年跑量</div></div>'
        f'<div class="ovc"><div class="v">{float(total.get("km") or 0):.0f}'
        f'<small>km</small></div><div class="k">累计跑量</div></div></div>'
        '<div class="tinyline">'
        f'本月 {int(cur_m.get("count") or 0)} 次 · '
        f'今年 {int(cur_y.get("count") or 0)} 次 · '
        f'共 {int(total.get("count") or 0)} 次 · '
        f'{float(total.get("dur_h") or 0):.0f} 小时</div>')
    chart = ""
    if months:
        chart = ('<div class="rc-hist-chart">'
                 + H._month_bars(
                     months,
                     hot=str(cur_m.get("key") or ""),
                     link="/history?mode=month&type=run&sel={key}")
                 + '</div>')
    more = ('<div class="pager"><a class="btn sm" href="/history">'
            '看全部历史 →</a></div>')
    return _panel("历史概览", hero + chart + more, win="本机 · 离线")


def hist_recent() -> str:
    """最近 5 条活动，点开进活动图（和「历史」页同一条路）。"""
    from . import appapi as A
    from .ui import row

    try:
        r = A.activities(None, None, None, 5, 0) or {}
    except Exception as e:      # noqa: BLE001
        return _panel("最近 5 条活动", _prompt(f"读不到活动：{type(e).__name__}",
                                               "/history", "打开历史"))
    if not r.get("ok"):
        return _panel("最近 5 条活动", _prompt(str(r.get("error") or "读取失败"),
                                               "/history", "重试"))
    items = r.get("items") or []
    if not items:
        return _panel("最近 5 条活动",
                      _prompt("还没有活动记录，先同步一次。", "/me", "去连接数据源"))
    rows = "".join(
        row("▶", f"{i.get('date')} {i.get('start')} · {i.get('name')}",
            f"{i.get('dist', 0):.2f} km · {i.get('metric_text') or i.get('pace')}"
            f" · 时长 {i.get('dur')} · 心率 {i.get('hr') or '—'}",
            aid=str(i.get("id") or ""), tone="b")
        for i in items)
    more = '<div class="pager"><a class="btn sm" href="/history">看全部历史 →</a></div>'
    return _panel("最近 5 条活动", '<div class="rc-recent">' + rows + '</div>' + more,
                  win=f"最近 {len(items)} 条")


# ---------------------------------------------------------------- 工具

def tools() -> str:
    """常用工具的 2 列网格。

    刻意只放「从首页顺手做一下」的动作：出图、素材、底图、运动设置、
    导入高驰、诊断。导出/导入整包数据属于换手机时才做的事，留在「我的」。
    """
    from .ui import act, acts_grid

    tiles = acts_grid([
        act("⇪", "导出今日看板", "生成长图", action="export"),
        act("✂", "回放素材", "照片和视频", action="clips"),
        act("⌖", "地图底图", "查看或更换底图", action="amap"),
        act("⚙", "运动设置", "心率区间与骑行 FTP", href="/sports"),
        act("⇧", "导入到高驰", "预览训练课表", href="/training"),
        act("!", "诊断日志", "复制日志排查问题", action="diag"),
    ])
    return _panel("常用工具", tiles, win="本机动作")


# ---------------------------------------------------------------- AI

def _ai_unavailable(j: dict) -> str:
    """AI 没配好时的空态：别只说「失败」，要说去哪配。"""
    kind = str(j.get("kind") or "")
    err = str(j.get("error") or "暂时拿不到建议")
    if kind in ("off", "config", "not_configured") or j.get("off"):
        return _prompt("AI 还没开启或没配置模型。", "/ai#settings", "去设置模型")
    return _prompt(err, "/ai", "打开 AI 教练")


def ai_today() -> str:
    """AI 今日建议。模型结果按「日期 + 数据指纹」缓存，同一天只真正生成一次。"""
    from . import aicoach

    hit = _recent_fail("ai_today")
    if hit:
        return hit
    try:
        j = aicoach.daily_advice()
    except Exception as e:      # noqa: BLE001 - 只坏这一张卡
        return _fail_block("ai_today", _panel(
            "AI 今日建议",
            _prompt(f"生成失败：{type(e).__name__}", "/ai", "打开 AI 教练")))
    if not j.get("ok"):
        html = _panel("AI 今日建议", _ai_unavailable(j))
        # 「没开/没配」不节流：用户去设置一下回来就该能试；
        # 网络或模型错误才停 10 分钟，避免一开首页就重试。
        if str(j.get("kind") or "") in ("off", "config", "not_configured") \
                or j.get("off"):
            return html
        return _fail_block("ai_today", html)
    _clear_fail("ai_today")
    body = (f'<b class="rc-ai-h">{esc(j.get("headline") or "今日建议")}</b>')
    if j.get("focus"):
        body += f'<p class="rc-ai-f">{esc(j.get("focus"))}</p>'
    dos = j.get("dos") or []
    donts = j.get("donts") or []
    if dos or donts:
        body += '<ul class="rc-ai-ul">'
        body += "".join(f'<li><i class="yes">✓</i><span>{esc(x)}</span></li>'
                        for x in dos)
        body += "".join(f'<li><i class="no">×</i><span>{esc(x)}</span></li>'
                        for x in donts)
        body += '</ul>'
    if j.get("watch"):
        body += f'<div class="rc-ai-warn">⚠ {esc(j.get("watch"))}</div>'
    if j.get("why"):
        body += (f'<details class="fold"><summary>为什么这么安排'
                 f'<span class="fx">›</span></summary>'
                 f'<div class="foldbody"><p class="note">{esc(j.get("why"))}</p>'
                 '</div></details>')
    meta = ("缓存" if j.get("cached") else "刚刚生成")
    body += (f'<div class="rc-ai-meta">{esc(str(j.get("model") or ""))}'
             f' · {esc(meta)}</div>'
             '<div class="pager"><a class="btn sm" href="/ai#today">'
             '打开 AI 教练 →</a></div>')
    return _panel("AI 今日建议", body, win=str(j.get("date") or ""))


def ai_coach() -> str:
    """教练点评：只读缓存，不因为这 块去调一次模型（那是按次计费的）。"""
    from . import aicoach

    try:
        hit = aicoach.cached_note()
    except Exception:      # noqa: BLE001
        hit = None
    if not hit or not hit.get("text"):
        return _panel("教练点评",
                      _prompt("今天还没生成点评。打开教练页会顺手写好。",
                              "/ai#today", "去教练页"))
    body = (f'<p class="rc-ai-note">{esc(hit.get("text"))}</p>'
            f'<div class="rc-ai-meta">{esc(str(hit.get("model") or ""))}'
            f' · {esc(str(hit.get("at") or ""))}</div>'
            '<div class="pager"><a class="btn sm" href="/ai#today">'
            '打开 AI 教练 →</a></div>')
    return _panel("教练点评", body)


# ---------------------------------------------------------------- 小组

def _group_cards(items: list[dict]) -> str:
    """多组时的汇总卡：不猜「该看哪个组」，把每个组本周过得怎么样摆出来。"""
    cards = ""
    for g in items:
        role = {"owner": "组长", "admin": "管理员",
                "coach": "教练"}.get(g.get("role") or "", "成员")
        wk = g.get("week") or {}
        hon = g.get("honors") or {}
        n = int(g.get("member_count") or 0)
        km = float(wk.get("km") or 0)
        tot = float(hon.get("total_km") or 0)
        rk, tt = hon.get("rank"), int(hon.get("total") or 0)
        meta = (f"{n} 人 · 本周全组 {tot:g} km" if tot > 0
                else f"{n} 人 · 本周还没有里程")
        who = (f"第 {int(rk)} 名" if rk and tt > 1
               else ("本周成绩" if rk else "本周还没有记录"))
        cards += (
            f'<a class="gcard" href="/groups/{int(g.get("id") or 0)}">'
            '<div class="gc-h">'
            f'<span class="gc-n">{esc(g.get("name") or "小组")}</span>'
            f'<span class="pill ghost">{esc(role)}</span>'
            '<span class="chev">›</span></div>'
            f'<p class="gc-m">{esc(meta)}</p>'
            f'<div class="gc-me"><span class="rk">{esc(who)}</span>'
            f'<span class="km">{km:g}<i>km</i></span></div></a>')
    return cards


def group() -> str:
    """训练小组：单组看本周榜/赛事/动态，多组看汇总卡。

    只做只读渲染：首页不挂评论框、建赛事表单这些写操作——它们要页面令牌，
    而且用户本来就要进组页看上下文。远程调用失败只坏这一块。
    """
    from . import account as AC
    from . import group as G
    from .ui import row

    try:
        st = AC.state()
    except Exception:      # noqa: BLE001
        st = {}
    if not st.get("logged_in"):
        return _panel("训练小组",
                      _prompt("登录后可以看到小组本周榜、赛事和动态。",
                              "/account?from=groups", "去登录"))
    hit = _recent_fail("group")
    if hit:
        return hit
    try:
        r = G.groups()
    except Exception as e:      # noqa: BLE001
        return _fail_block("group", _panel(
            "训练小组", _prompt(f"连接组服务失败：{type(e).__name__}",
                                "/groups", "重试")))
    if not r.get("ok"):
        if r.get("need_login"):
            return _panel("训练小组",
                          _prompt("登录已过期，重新登录一下。",
                                  "/account?from=groups", "去登录"))
        return _fail_block("group", _panel(
            "训练小组",
            _prompt(str(r.get("error") or "拉不到小组列表"), "/groups", "重试")))
    _clear_fail("group")
    items = r.get("groups") or []
    if not items:
        return _panel("训练小组",
                      _prompt("还没有加入小组。可以建一个，或用邀请码加入。",
                              "/groups", "去小组页"))
    if len(items) > 1:
        more = ('<div class="pager"><a class="btn sm" href="/groups?list=1">'
                '全部小组 →</a></div>')
        return _panel("训练小组", _group_cards(items) + more,
                      win=f"{len(items)} 个组")

    gid = int(items[0].get("id") or 0)
    today = dt.date.today().isoformat()
    try:
        h = G.home(gid, "week", today)
    except Exception:      # noqa: BLE001
        h = {}
    if not h.get("ok"):
        h = {}
    board = h.get("board") or {}
    chals = h.get("challenges") or {}
    if not board:
        try:
            board = G.board(gid, "week", today)
        except Exception:      # noqa: BLE001
            board = {}
    if not chals:
        try:
            chals = G.challenge_list(gid, today)
        except Exception:      # noqa: BLE001
            chals = {}

    # 本周榜（前 5 + 我自己）
    from .groupui import _rank_row, _chal_prog

    rows = board.get("rows") or []
    top = rows[:5]
    rank_html = "".join(_rank_row(i, x) for i, x in enumerate(top, 1))
    my_at = next((i for i, x in enumerate(rows, 1) if x.get("is_me")), 0)
    if my_at > 5:
        rank_html += ('<div class="rk-gap" aria-hidden="true">⋯</div>'
                      + _rank_row(my_at, rows[my_at - 1]))
    if not rank_html:
        rank_html = '<p class="note">本周还没有人上报。打开 App 才会同步。</p>'
    rank_block = ('<div class="rc-g-sub">本周榜</div>'
                  '<div class="flat">' + rank_html + '</div>')

    # 赛事（前 3）
    ch_html = ""
    for c in (chals.get("challenges") or [])[:3]:
        pct = float(c.get("pct") or 0)
        ch_html += (f'<a class="chal" href="/groups/{gid}/challenge/'
                    f'{int(c.get("id") or 0)}">'
                    f'<div class="t">{esc(c.get("title"))}'
                    '<span class="chev">›</span></div>'
                    f'<div class="m">{esc(_chal_prog(c))} · {pct:.0f}%</div>'
                    f'<div class="bar{" done" if pct >= 100 else ""}">'
                    f'<i style="width:{min(100, pct):.0f}%"></i></div></a>')
    if ch_html:
        rank_block += ('<div class="rc-g-sub">赛事</div>'
                       '<div class="flat">' + ch_html + '</div>')

    # 动态（前 3，只读摘要）
    try:
        fd = G.feed(gid, today)
    except Exception:      # noqa: BLE001
        fd = {}
    feed_rows = ""
    for a in (fd.get("rows") or [])[:3]:
        km = float(a.get("distance_m") or 0) / 1000.0
        dur = int(a.get("duration_s") or 0)
        bits = []
        if km > 0:
            bits.append(f"{km:.1f} km")
        if dur:
            bits.append(f"{dur // 60}:{dur % 60:02d}")
        feed_rows += row("▶", f'{a.get("alias") or "队友"} · '
                         f'{a.get("kind_name") or "运动"}',
                         f'{str(a.get("date") or "")[5:]} · ' + " · ".join(bits),
                         href=f"/groups/{gid}")
    if feed_rows:
        rank_block += ('<div class="rc-g-sub">大家的动态</div>'
                       '<div class="rc-recent">' + feed_rows + '</div>')

    more = (f'<div class="pager"><a class="btn sm" href="/groups/{gid}">'
            '进入小组 →</a></div>')
    return _panel("训练小组", rank_block + more,
                  win=f'{items[0].get("name") or "小组"}')

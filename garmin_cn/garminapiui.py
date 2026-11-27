# -*- coding: utf-8 -*-
"""佳明官方 Personal API 的配置页（`/garmin-api`）。

按 `docs/设计语言.md` §4.11 的五段范式搭：页头 → hero（结论 + 一个动作）→
三格数据 → 三级辅助区（怎么拿 key / 密钥 / 对比 / 另一条通道）。

之前的版本是五个同权卡片加一张裸表格，没有 hero、没有分级，所以看起来
「不像这个 App 的页面」——不是颜色问题，是层级问题。
"""
from __future__ import annotations

import html as _h

from . import garmin_api as GA
from . import ui

KEY_URL = "https://connect.garmin.cn/app/settings/personalApiToken"


def _e(v) -> str:
    return _h.escape(str(v if v is not None else ""), quote=True)


CSS = """
/* 表单：全局 input 已经是 44 高 / 10 圆角 / surface-2，这里只补满宽与间距 */
.ga-form label{display:block;font-size:12px;color:var(--muted);margin:14px 0 6px}
.ga-form input,.ga-form select{width:100%;min-height:44px;padding:0 12px;
  box-sizing:border-box;font-size:14px}
/* 三级区头：12/600 灰字，不画竖条（§4.11 铁律 4） */
.ga-h{font-size:12px;font-weight:600;color:var(--muted);letter-spacing:.4px;
  margin:26px 0 8px}
/* 对比用的两列说明：上项目名、下一句解释 */
.ga-def div{padding:8px 0;border-bottom:1px solid var(--line2)}
.ga-def div:last-child{border-bottom:0}
.ga-def b{display:block;font-size:12px;font-weight:600;color:var(--muted)}
.ga-def span{display:block;margin-top:3px;font-size:14px;color:var(--ink2);
  line-height:1.65}
"""


def _hero(t: str, d: str, n: str, actions: str) -> str:
    rows = f'<div class="n">{n}</div>' if n else ""
    act = f'<div class="pager">{actions}</div>' if actions else ""
    return (f'<div class="plan-hero"><div class="t">{t}</div>'
            f'<div class="d">{d}</div>{rows}{act}</div>')


def _steps() -> str:
    items = (
        ("①", "点「打开佳明设置页」，用佳明账号登录（只需一次）"),
        ("②", "点 Create Key，有效期选 90 天或一年"),
        ("③", "复制那一串 key，回到这一页粘上（它只显示一次）"),
    )
    body = "".join(f'<span class="k">{k}</span><span class="v wrap">{v}</span>'
                   for k, v in items)
    return f'<div class="card"><div class="kvrows">{body}</div></div>'


def render(qs: dict | None = None, web: bool = False) -> str:
    """`web=True` 时给网页版用：表单打到 `/app/garmin-api`，文案改成服务器口径。

    同一个函数出两种外壳，是为了不让「App 里一套、网页里另一套」慢慢长歪——
    上次两套前端并存就是这么返工的。差别只有三处：表单地址、密钥存在哪、
    另一条通道怎么走。
    """
    q = qs or {}
    one = lambda k: (q.get(k) or [""])[0]           # noqa: E731
    form_act = "/app/garmin-api" if web else "/garmin-api"
    tail_hint = "加密存在服务器" if web else "只存在本机"

    try:
        st = GA.state()
    except Exception as e:      # noqa: BLE001 - 配置坏了也要能看到这一页
        st = {"has_key": False, "error": f"{type(e).__name__}: {e}"}

    has = bool(st.get("has_key"))
    left = st.get("days_left")
    expired = bool(st.get("expired"))

    # ---- 结论提示（表单 303 回来时的一句话）----
    flash = ""
    kind = one("r")
    if kind in ("saved", "ok", "fail"):
        head = {"saved": "已保存", "ok": "连上了", "fail": "没成功"}[kind]
        msg = {"saved": "点「保存并测试」确认它能用。",
               "ok": one("msg"), "fail": one("msg")}[kind]
        flash = (f'<div class="card"><div class="lab">{head}</div>'
                 f'<div class="note">{_e(msg)}</div></div>')

    # ---- ① hero：一句结论 + 一个主动作 ----
    if not has:
        hero = _hero(
            "还没连佳明",
            "配一张密钥，之后 90 天到一年不用再管：不要密码，"
            "也不会半夜被弹「请重新登录」。",
            "这条通道只读活动和健康数据；写训练计划到手表仍要登录一次。",
            f'<a class="btn primary" href="{KEY_URL}">打开佳明设置页</a>')
    elif expired:
        hero = _hero(
            "密钥过期了",
            "去佳明重新生成一张粘进来就行，历史和设置都不受影响。",
            "过期期间同步会退回原来的登录通道，不会丢数据。",
            f'<a class="btn primary" href="{KEY_URL}">重新生成一张</a>')
    else:
        life = f"还剩 {left} 天" if left is not None else "有效期未记录"
        warn = left is not None and left <= 7
        hero = _hero(
            f"已连着佳明 · {life}",
            "同步走这条通道，不再依赖两小时过期的网页会话。",
            f"密钥 ••••{_e(st.get('tail'))} · 上次同步 "
            f"{_e(st.get('last_sync') or '还没跑过')}",
            ('<form method="post" action="' + form_act + '" style="margin:0">'
             '<button class="btn primary" name="action" value="sync">'
             '立即同步最近 7 天</button></form>'
             + ('<a class="btn" href="#key">换一张 key</a>' if warn else '')))

    # ---- ② 数据区：三格 ----
    stats = ""
    if has:
        _left_txt = (f"{left} 天" if left is not None and left >= 0
                     else ("已过期" if expired else "未记录"))
        stats = ('<div class="grid three" style="margin-top:12px">'
                 + ui.stat("密钥剩余", _left_txt, "剩 7 天会提醒")
                 + ui.stat("上次同步", st.get("last_sync") or "—",
                           "还没同步过" if not st.get("last_sync")
                           else "可以随时手动跑")
                 + ui.stat("密钥尾号", str(st.get("tail") or "—"), tail_hint)
                 + '</div>')

    # ---- ③ 辅助区 ----
    steps = ('<div class="ga-h">怎么拿到 key</div>' + _steps()
             + f'<div class="pager"><a class="btn" href="{KEY_URL}">'
               '打开佳明「个人 API 令牌」页</a></div>')

    form = (
        '<div class="ga-h" id="key">密钥</div>'
        '<div class="card"><form class="ga-form" method="post" action="'
        + form_act + '">'
        '<label for="gk">API Key</label>'
        '<input id="gk" name="key" autocomplete="off" spellcheck="false" '
        'autocapitalize="off" placeholder="粘贴个人 API Key">'
        '<label for="gd">这张 key 在佳明那边选了多久</label>'
        '<select id="gd" name="days">'
        '<option value="90" selected>90 天（推荐）</option>'
        '<option value="30">30 天</option>'
        '<option value="180">180 天</option>'
        '<option value="365">一年</option>'
        '</select>'
        '<div class="note">只用来算「还剩几天」并提前提醒。</div>'
        '<div class="pager">'
        '<button class="btn primary" name="action" value="test">保存并测试</button>'
        '<button class="btn" name="action" value="save">只保存</button>'
        + ('<button class="btn danger" name="action" value="clear">清除</button>'
           if has else "")
        + '</div></form></div>')

    diff = (
        '<div class="ga-h">它和「浏览器登录」有什么不同</div>'
        '<div class="card"><div class="ga-def">'
        '<div><b>凭据</b><span>这张 key 用 30 天到一年；换来的访问令牌 24 小时，'
        '到期用 key 再换一次</span></div>'
        '<div><b>要密码吗</b><span>不要，也不会弹人机验证或半夜要求重新登录</span></div>'
        '<div><b>能拿到</b><span>活动（JSON 与原始 FIT）、日汇总、睡眠、HRV、'
        '身体电量、压力、血氧、体重</span></div>'
        '<div><b>拿不到</b><span>只读：不能把训练计划写进手表；VO2max 等高阶指标'
        '佳明不在 API 里给</span></div>'
        '</div></div>')

    legacy_note = ("写训练计划到手表、看课表日历都做不到（只读接口）。"
                   if web else
                   "写训练计划到手表、看课表日历都做不到（只读接口），还是要走浏览器登录。"
                   "那条通道会周期性过期（令牌两小时），但它是唯一能写的。")
    legacy_act = ('<a class="btn" href="/app/connect">用密码或登录态连接佳明</a>'
                  if web else
                  '<button class="btn" data-act="login:garmin">用浏览器登录佳明</button>')
    # 数据不全时自己先查一遍：同步只会说「成功」，拿不到睡眠/HRV 时一声不响，
    # 界面上就是几个空格。这两个按钮把「哪一步没拿到」和「能不能补回来」变成
    # 一次点击，不用来回猜。
    tools = (
        '<div class="ga-h">数据不全？</div>'
        '<div class="card"><form class="ga-form" method="post" action="'
        + form_act + '">'
        '<div class="note" style="margin:0 0 4px">体检会逐个问佳明：日汇总 / 睡眠 / '
        'HRV / 电量各自有没有返回、能解析出哪些字段。只读，不改数据。</div>'
        '<div class="pager">'
        '<button class="btn" name="action" value="health">体检一次</button>'
        '<button class="btn" name="action" value="repair">补最近 7 天</button>'
        '</div></form></div>')

    legacy = (
        '<div class="ga-h">另一条通道</div>'
        '<div class="card"><div class="note" style="margin:0">'
        + legacy_note + '</div>'
        '<div class="pager">' + legacy_act + '</div></div>')

    body = flash + hero + stats + steps + form + tools + diff + legacy

    foot = ("密钥加密后保存在服务器上，只用来读你自己的佳明数据；可随时清除。"
            if web else
            "密钥只存在这台设备上，直接发给佳明；不经过 RunnerCoach 的服务器。")
    return ui.page(
        "数据源 · 佳明",
        "官方 API",
        "用一张长期密钥读你自己的佳明数据，不再需要反复登录。",
        body,
        ui.chip("只读", "ok") + ui.chip("不需要密码"),
        back=("返回我的", "/me"),
        css=CSS,
        foot=foot,
    )

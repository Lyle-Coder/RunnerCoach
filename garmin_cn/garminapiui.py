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
            "也不会半夜弹出重新登录提示。",
            "此通道仅用于读取活动与健康数据；如需向手表推送训练计划，仍需浏览器登录一次。",
            f'<a class="btn primary" href="{KEY_URL}" target="_blank" rel="noopener">打开佳明设置页</a>')
    elif expired:
        hero = _hero(
            "密钥已过期",
            "前往佳明重新生成个人 API 密钥并粘贴到下方，历史数据与设置均不受影响。",
            "过期期间同步会自动回退至原登录通道，不会丢失数据。",
            f'<a class="btn primary" href="{KEY_URL}" target="_blank" rel="noopener">前往重新生成</a>')
    else:
        life = f"还剩 {left} 天" if left is not None else "有效期未记录"
        warn = left is not None and left <= 7
        hero = _hero(
            f"已连接佳明 · {life}",
            "当前通过官方 API 同步数据，无需频繁重新登录。",
            f"密钥 ••••{_e(st.get('tail'))} · 上次同步 "
            f"{_e(st.get('last_sync') or '尚未同步')}",
            ('<form method="post" action="' + form_act + '" style="margin:0">'
             '<button class="btn primary" name="action" value="sync">'
             '立即同步最近 7 天</button></form>'
             + ('<a class="btn" href="#key">更换密钥</a>' if warn else '')))

    # ---- ② 数据区：三格 ----
    stats = ""
    if has:
        _left_txt = (f"{left} 天" if left is not None and left >= 0
                     else ("已过期" if expired else "未记录"))
        stats = ('<div class="grid three" style="margin-top:12px">'
                 + ui.stat("密钥剩余", _left_txt, "剩 7 天会提醒")
                 + ui.stat("上次同步", st.get("last_sync") or "—",
                           "尚未同步过" if not st.get("last_sync")
                           else "可随时手动同步")
                 + ui.stat("密钥尾号", str(st.get("tail") or "—"), tail_hint)
                 + '</div>')

    # ---- ③ 辅助区 ----
    steps = ('<div class="ga-h">如何获取个人 API 密钥</div>' + _steps()
             + f'<div class="pager"><a class="btn" href="{KEY_URL}" target="_blank" rel="noopener">'
               '打开佳明「个人 API 令牌」页</a></div>')

    form = (
        '<div class="ga-h" id="key">个人 API 密钥</div>'
        '<div class="card"><form class="ga-form" method="post" action="'
        + form_act + '">'
        '<label for="gk">个人 API 密钥</label>'
        '<input id="gk" name="key" autocomplete="off" spellcheck="false" '
        'autocapitalize="off" placeholder="粘贴个人 API 密钥">'
        '<label for="gd">在佳明页面设置的有效期</label>'
        '<select id="gd" name="days">'
        '<option value="90" selected>90 天（推荐）</option>'
        '<option value="30">30 天</option>'
        '<option value="180">180 天</option>'
        '<option value="365">一年</option>'
        '</select>'
        '<div class="note">仅用于计算剩余天数并提前提醒续期。</div>'
        '<div class="pager">'
        '<button class="btn primary" name="action" value="test">保存并测试</button>'
        '<button class="btn" name="action" value="save">仅保存</button>'
        + ('<button class="btn danger" name="action" value="clear">清除</button>'
           if has else "")
        + '</div></form></div>')

    diff = (
        '<div class="ga-h">与浏览器登录的区别</div>'
        '<div class="card"><div class="ga-def">'
        '<div><b>有效期</b><span>30 天至 1 年，期间自动续期无需反复登录</span></div>'
        '<div><b>登录方式</b><span>无需密码，也不会弹出人机验证</span></div>'
        '<div><b>可同步数据</b><span>运动记录（含完整轨迹与分圈）、日汇总、睡眠、HRV、'
        '身体电量、压力、血氧与体重</span></div>'
        '<div><b>限制</b><span>只读接口，无法向手表推送训练计划；VO2max 等部分高阶指标暂未开放</span></div>'
        '</div></div>')

    legacy_note = ("官方 API 为只读接口，暂无法向手表推送训练计划或读取课表日历。"
                   if web else
                   "官方 API 为只读接口，如需向手表推送训练计划或查看课表日历，请使用浏览器登录。")
    legacy_act = ('<a class="btn" href="/app/connect">用佳明账号密码连接</a>'
                  if web else
                  '<button class="btn" data-act="login:garmin">用浏览器登录佳明</button>')
    tools = (
        '<div class="ga-h">数据不完整？</div>'
        '<div class="card"><form class="ga-form" method="post" action="'
        + form_act + '">'
        '<div class="note" style="margin:0 0 4px">逐项检测佳明是否正常返回日汇总、睡眠、'
        'HRV 和身体电量数据（仅做读取检测，不会修改数据）。</div>'
        '<div class="pager">'
        '<button class="btn" name="action" value="health">体检一次</button>'
        '<button class="btn" name="action" value="repair">补最近 7 天</button>'
        '</div></form></div>')

    legacy = (
        '<div class="ga-h">其他连接方式</div>'
        '<div class="card"><div class="note" style="margin:0">'
        + legacy_note + '</div>'
        '<div class="pager">' + legacy_act + '</div></div>')

    foot = ("密钥加密后保存在服务器上，仅用于读取你自己的佳明数据，可随时清除。"
            if web else
            "密钥仅保存在这台设备中，直接与佳明通信，不经过第三方服务器。")
    # 存哪的说明进正文：`ui.page` 页脚只留品牌行，挂在 foot= 上用户看不到
    body = (flash + hero + stats + steps + form + tools + diff + legacy
            + f'<p class="note" style="padding:8px 4px 0">{foot}</p>')
    return ui.page(
        "数据源 · 佳明",
        "官方 API",
        "使用长期个人 API 密钥同步佳明数据，免去反复登录。",
        body,
        ui.chip("只读", "ok") + ui.chip("免密码"),
        back=("返回我的", "/app/me" if web else "/me"),
        css=CSS,
        foot=foot,
    )

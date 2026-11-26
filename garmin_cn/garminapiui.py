# -*- coding: utf-8 -*-
"""佳明官方 Personal API 的配置页（`/garmin-api`）。

只做三件事：粘贴 key、保存、测一次通不通。真正的数据接入还没做——先让人
拿到「这条通道是通的」这个结论，再按真实 JSON 定映射，别拿猜的字段写库。
"""
from __future__ import annotations

import html as _h

from . import garmin_api as GA
from . import ui


def _e(v) -> str:
    return _h.escape(str(v if v is not None else ""), quote=True)


CSS = """
.ga{margin-top:12px}
.ga label{display:block;font-size:12px;color:var(--ink-3);margin:0 0 6px}
.ga select{width:100%;height:44px;padding:0 10px;box-sizing:border-box;
  border-radius:10px;border:1px solid var(--line);background:var(--surface-2);
  color:var(--ink);font:inherit;font-size:14px}
.ga input{width:100%;height:44px;padding:0 12px;box-sizing:border-box;
  border-radius:10px;border:1px solid var(--line);background:var(--surface-2);
  color:var(--ink);font:inherit;font-size:14px;letter-spacing:.4px}
.ga .row{display:flex;gap:8px;margin-top:10px;flex-wrap:wrap}
.ga .row .btn{flex:1;min-width:120px;text-align:center}
.ga .kv{display:flex;flex-wrap:wrap;gap:8px 18px;margin-top:4px}
.ga .kv div{font-size:13px;color:var(--ink-2)}
.ga .kv b{color:var(--ink);font-weight:600}
.ga table{width:100%;border-collapse:collapse;margin-top:6px}
.ga td{font-size:13px;padding:6px 0;border-bottom:1px solid var(--line);
  color:var(--ink-2);vertical-align:top}
.ga td:first-child{width:96px;color:var(--ink-3)}
"""


def _card(title: str, body: str, note: str = "") -> str:
    n = f'<div class="note">{note}</div>' if note else ""
    return (f'<div class="card ga"><div class="rc-eyebrow">{_e(title)}</div>'
            f'{body}{n}</div>')


def render(qs: dict | None = None) -> str:
    q = qs or {}
    one = lambda k: (q.get(k) or [""])[0]           # noqa: E731

    try:
        st = GA.state()
    except Exception as e:      # noqa: BLE001 - 配置坏了也要能看到这一页
        st = {"has_key": False, "error": f"{type(e).__name__}: {e}"}

    # 结果提示：保存 / 测试都会 303 回来，用查询串带一句结论
    flash = ""
    kind = one("r")
    if kind == "saved":
        flash = ('<div class="card ga"><b>已保存</b>'
                 '<div class="note">下次同步开始就会带这张 key 换 token。'
                 '点「测试连接」确认它能用。</div></div>')
    elif kind == "ok":
        flash = ('<div class="card ga"><b>连上了</b>'
                 f'<div class="note">{_e(one("msg"))}</div></div>')
    elif kind == "fail":
        flash = ('<div class="card ga"><b>没连上</b>'
                 f'<div class="note">{_e(one("msg"))}</div></div>')

    left = st.get("days_left")
    if st.get("has_key"):
        if left is None:
            life = "没记有效期"
        elif left < 0:
            life = f"<b style=\"color:var(--bad)\">已过期</b>"
        elif left <= 7:
            life = f"<b style=\"color:var(--warn)\">还剩 {left} 天，该换一张了</b>"
        else:
            life = f"还剩 {left} 天"
        status = (
            '<div class="kv">'
            f'<div>密钥 <b>••••{_e(st.get("tail"))}</b></div>'
            f'<div>保存于 <b>{_e(st.get("saved_at") or "—")}</b></div>'
            f'<div>有效期 {life}</div>'
            f'<div>Token <b>{"有效（到 " + _e(st.get("token_exp")) + "）" if st.get("token_alive") else "需要时自动换"}</b></div>'
            f'<div>上次同步 <b>{_e(st.get("last_sync") or "还没跑过")}</b></div>'
            '</div>'
            '<form method="post" action="/garmin-api" style="margin-top:12px">'
            '<button class="btn" name="action" value="sync">立即同步最近 7 天</button>'
            '</form>')
    else:
        status = ('<div class="note">还没配。去 connect.garmin.cn 登录 → 设置 → '
                  '个人 API 令牌 → 生成，有效期选 90 天或一年，复制后粘到下面。</div>')

    # 最短路径：佳明把入口藏得深（设置 → 个人 API 令牌），页面上直接给链接，
    # 少一步「自己去翻」。key 只显示一次，所以「先复制再关」写在按钮旁边。
    steps = (
        '<div style="font-size:13px;line-height:1.9;color:var(--ink-2)">'
        '① 点下面的按钮，用佳明账号登录（只需一次）<br>'
        '② 页面里点 <b>Create Key</b>，有效期选 90 天或一年<br>'
        '③ 复制那一串 key，返回本页粘贴（<b>它只显示这一次</b>）'
        '</div>'
        '<a class="btn" style="display:block;margin-top:12px;text-align:center" '
        'href="https://connect.garmin.cn/app/settings/personalApiToken">'
        '打开佳明「个人 API 令牌」页</a>')

    form = (
        '<form method="post" action="/garmin-api">'
        '<label for="gk">API Key</label>'
        '<input id="gk" name="key" autocomplete="off" spellcheck="false" '
        'autocapitalize="off" placeholder="粘贴个人 API Key（只显示一次，别弄丢）">'
        '<label for="gd" style="margin-top:10px">这张 key 在佳明那边选了多久？</label>'
        '<select id="gd" name="days">'
        '<option value="90" selected>90 天（推荐）</option>'
        '<option value="30">30 天</option>'
        '<option value="180">180 天</option>'
        '<option value="365">一年</option>'
        '</select>'
        '<div class="note">只用来算「还剩几天」并提前提醒，不上传也不影响使用。</div>'
        '<div class="row">'
        '<button class="btn primary" name="action" value="test">保存并测试</button>'
        '<button class="btn" name="action" value="save">只保存</button>'
        + ('<button class="btn" name="action" value="clear">清除</button>'
           if st.get("has_key") else "")
        + '</div></form>')

    # 旧通道留着：官方 API 是只读的，写训练计划、看课表还得靠网页会话。
    # 放在页面底部，不抢 API 的位置，但不能没有——否则「我的 → 佳明」
    # 改成了这一页之后，浏览器登录就再也进不去了。
    legacy = (
        '<div class="note" style="margin-bottom:10px">'
        '写训练计划到手表、看课表这些只读接口做不到的事，还是要走浏览器登录。'
        '那条通道会周期性过期（JWT 两小时），但它是唯一能写的。</div>'
        '<button class="btn" data-act="login:garmin">用浏览器登录佳明</button>')

    diff = (
        '<table>'
        '<tr><td>凭据</td><td>这张 key：30 / 90 / 180 天或一年；'
        '换来的访问令牌 24 小时，到期用 key 再换一次</td></tr>'
        '<tr><td>要密码吗</td><td>不要。也不会弹人机验证，不会半夜让你重新登录</td></tr>'
        '<tr><td>能拿什么</td><td>活动（JSON + 原始 FIT）、日汇总、睡眠、HRV、'
        '身体电量、压力、血氧、体重</td></tr>'
        '<tr><td>拿不到什么</td><td>只读：不能把训练计划写进手表（Training / Courses '
        '只给企业版）；部分高阶指标（VO2max 等）在 API 里被佳明摘掉</td></tr>'
        '<tr><td>到期怎么办</td><td>到期前 App 会提醒一次，重新生成一张粘进来，'
        '历史和设置都不受影响</td></tr>'
        '</table>')

    if st.get("has_key") and (st.get("expiring") or st.get("expired")):
        flash += ('<div class="card ga"><b>'
                  + ("密钥已过期" if st.get("expired") else "密钥快到期了") + '</b>'
                  '<div class="note">去 connect.garmin.cn 设置里生成一张新的，粘进来即可；'
                  '历史和设置都不受影响。</div></div>')

    body = (flash
            + _card("三步拿到 key", steps)
            + _card("当前状态", status)
            + _card("配置", form)
            + _card("它和「浏览器登录」有什么不同", diff)
            + _card("另一条通道：浏览器登录", legacy))

    return ui.page(
        "数据源 · 佳明",
        "官方 API",
        "用一张长期密钥读你自己的佳明数据，不再需要反复登录。",
        body,
        ui.chip("只读", "ok") + ui.chip("不需要密码"),
        back=("返回我的", "/me"),
        css=CSS,
        foot="密钥只存在这台设备上，直接发给佳明；不经过 RunnerCoach 的服务器。",
    )

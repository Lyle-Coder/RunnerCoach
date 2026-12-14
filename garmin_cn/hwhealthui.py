# -*- coding: utf-8 -*-
"""网页版「华为健康」连接页：授权、同步、断开。

只做运动记录。页面不碰 token，也不显示 token；状态由 appapi 在子进程里读。
"""
from __future__ import annotations

import html as H


def render(qs: dict | None = None, web: bool = True) -> str:
    from . import appapi as A, ui

    qs = qs or {}
    msg = str((qs.get("msg") or [""])[0] or "")
    st = A.hwhealth_status()
    configured = bool(st.get("configured"))
    logged = bool(st.get("logged_in"))
    raw_err = str(st.get("error") or "")
    exp = int(st.get("expires_in") or 0)
    exp_txt = (f"{exp // 60} 分钟" if exp >= 120 else "不到 2 分钟") if exp else "—"

    if not configured:
        state = (
            '<div class="card" style="padding:18px">'
            '<div style="font-size:16px;font-weight:700;margin-bottom:8px">'
            '华为健康接入还没开通</div>'
            '<div style="font-size:13px;line-height:1.7;color:var(--ink-2,#9AA9BC)">'
            '需要在华为 AGC 申请「锻炼记录」读权限，并配置 Client ID / Secret。'
            '开通后这里会出现「连接华为账号」。</div>'
            + (f'<div style="margin-top:10px;font-size:12px;color:#E08A6A">{H.escape(raw_err)}</div>'
               if raw_err else "")
            + '</div>')
        actions = ""
    elif logged:
        state = (
            '<div class="card" style="padding:18px">'
            '<div style="display:flex;align-items:center;gap:8px;margin-bottom:8px">'
            '<span style="width:8px;height:8px;border-radius:50%;background:#5BD08A"></span>'
            '<span style="font-size:16px;font-weight:700">已连接华为健康</span></div>'
            '<div style="font-size:13px;line-height:1.7;color:var(--ink-2,#9AA9BC)">'
            '只同步跑步、骑行、健走、力量等运动记录，含运动心率、步频、海拔。'
            '睡眠、连续心率、血氧不读取。</div>'
            f'<div style="margin-top:8px;font-size:12px;color:var(--ink-3,#7A8DA4)">'
            f'授权剩余 {exp_txt}，过期会自动续期。</div>'
            '</div>')
        actions = (
            '<form method="post" action="/app/huawei/sync" style="display:inline">'
            '<button class="btn" type="submit">立即同步最近 30 天</button></form>'
            ' <form method="post" action="/app/huawei/logout" style="display:inline">'
            '<button class="btn" type="submit" style="background:transparent;'
            'border:1px solid var(--line,rgba(255,255,255,.14))">断开</button></form>')
    else:
        state = (
            '<div class="card" style="padding:18px">'
            '<div style="font-size:16px;font-weight:700;margin-bottom:8px">'
            '连接华为账号</div>'
            '<div style="font-size:13px;line-height:1.7;color:var(--ink-2,#9AA9BC)">'
            '授权后只读取运动记录，不读取睡眠、连续心率、血氧。'
            '可以随时在这里断开。</div>'
            '</div>')
        actions = (
            '<form method="post" action="/app/huawei/start">'
            '<button class="btn" type="submit">去华为账号授权</button></form>')

    tip = ('<div style="margin:16px 4px 0;font-size:12px;line-height:1.7;'
           'color:var(--ink-3,#7A8DA4)">'
           '华为的开放规则：运动记录个人开发者可申请；睡眠、连续心率、血氧'
           '属于高阶数据，只对企业开放，所以这里只做运动记录。</div>')
    banner = (f'<div class="webbanner">{H.escape(msg)}</div>' if msg else "")
    body = banner + state + '<div style="margin-top:14px">' + actions + '</div>' + tip
    return ui.page("HUAWEI · 华为健康", "华为健康",
                   "只同步运动记录，不碰日常体征", body,
                   back=("返回我的", "/app/me"))

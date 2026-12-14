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

    _base = "/app" if web else ""
    if not configured:
        state = (
            '<div class="card">'
            '<div style="font-size:16px;font-weight:600;margin-bottom:8px">'
            '暂未开通华为健康同步</div>'
            '<div style="font-size:14px;line-height:1.7;color:var(--ink-2)">'
            '当前服务暂未开通华为健康连接，开通后可在此授权同步运动记录。</div>'
            + (f'<div style="margin-top:10px;font-size:12px;color:var(--bad)">{H.escape(raw_err)}</div>'
               if raw_err else "")
            + '</div>')
        actions = ""
    elif logged:
        state = (
            '<div class="card">'
            '<div style="display:flex;align-items:center;gap:8px;margin-bottom:8px">'
            '<span style="width:8px;height:8px;border-radius:50%;background:var(--ok)"></span>'
            '<span style="font-size:16px;font-weight:600">已连接华为健康</span></div>'
            '<div style="font-size:14px;line-height:1.7;color:var(--ink-2)">'
            '仅同步跑步、骑行、健走、力量等运动记录（含运动心率、步频与海拔），'
            '不读取睡眠、日常连续心率与血氧。</div>'
            '<div style="margin-top:8px;font-size:12px;color:var(--ink-3)">'
            '已授权连接，到期将自动续期。</div>'
            '</div>')
        actions = (
            '<div class="pager">'
            f'<form method="post" action="{_base}/huawei/sync" style="margin:0">'
            '<button class="btn primary" type="submit">立即同步最近 30 天</button></form>'
            f'<form method="post" action="{_base}/huawei/logout" style="margin:0">'
            '<button class="btn danger" type="submit">断开连接</button></form></div>')
    else:
        state = (
            '<div class="card">'
            '<div style="font-size:16px;font-weight:600;margin-bottom:8px">'
            '连接华为账号</div>'
            '<div style="font-size:14px;line-height:1.7;color:var(--ink-2)">'
            '授权后仅读取运动记录，不读取睡眠、日常心率与血氧，可随时在此断开。</div>'
            '</div>')
        actions = (
            f'<div class="pager"><form method="post" action="{_base}/huawei/start" style="margin:0">'
            '<button class="btn primary" type="submit">前往华为账号授权</button></form></div>')

    tip = ('<div style="margin:14px 4px 0;font-size:12px;line-height:1.7;'
           'color:var(--ink-3)">'
           '说明：受华为健康开放权限限制，目前仅支持同步运动记录，暂不支持读取睡眠、日常连续心率与血氧数据。</div>')
    banner = (f'<div class="webbanner">{H.escape(msg)}</div>' if msg else "")
    body = banner + state + actions + tip
    return ui.page("HUAWEI · 华为健康", "华为健康",
                   "同步跑步、骑行与力量等运动记录", body,
                   back=("返回我的", "/app/me" if web else "/me"))

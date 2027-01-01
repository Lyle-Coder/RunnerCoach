# -*- coding: utf-8 -*-
"""一图流署名牌：用户定制的像素跑者 + 账号昵称。

一图流（活动图 / 今日看板 / 赛事分析 / 能力画像）的抬头都带一枚小署名：
左边是「我的跑者」形象（`runnerart`，36×43 像素，1× 原尺寸贴进 1080 宽画布），
右边是账号昵称（≤16 字，来自 `account.nickname()` 的本地缓存）。
**导出必须离线可用**：这里只读缓存，绝不发网络请求；没登录 / 没填昵称时
只画跑者不写名字。

四个导出都是 1080×1920 固定画幅 + overflow:hidden，署名牌是塞进现有抬头/
页脚的留白里，不能把行高撑大（会裁掉页脚）。样式全部走内联，四张图各有一套
配色/皮肤（含方舟皮肤）也不会互相打架；颜色通过参数传。
"""
from __future__ import annotations

import html as _html

from . import account as _AC
from . import runnerart as _RA


def nickname() -> str:
    """当前账号昵称（只读本地缓存，没登录/没缓存返回空串）。"""
    try:
        return str(_AC.nickname() or "").strip()[:16]
    except Exception:      # noqa: BLE001 - 账号模块异常不影响出图
        return ""


def html(scale: int = 1, *, name_color: str = "#EDF1F5", name_size: int = 19,
         max_name_px: int = 188, gap: int = 9, opacity: float = 1.0,
         show_id: bool = True, cls: str = "rs-sig") -> str:
    """署名牌 HTML（内联样式，不依赖调用方 CSS）。昵称为空时只剩跑者小人。"""
    s = max(1, int(scale))
    w, h = _RA.W * s, _RA.H * s
    img = (f'<img class="rs-run" alt="" aria-hidden="true" width="{w}" height="{h}" '
           f'style="display:block;flex:none;width:{w}px;height:{h}px;'
           f'image-rendering:pixelated" '
           f'src="data:image/png;base64,{_RA.png_b64()}">')
    nick = nickname() if show_id else ""
    txt = ""
    if nick:
        txt = (f'<span class="rs-id" style="display:block;max-width:{int(max_name_px)}px;'
               f'overflow:hidden;text-overflow:ellipsis;white-space:nowrap;'
               f'font-size:{int(name_size)}px;font-weight:600;line-height:1.2;'
               f'letter-spacing:.3px;color:{name_color}">'
               f'{_html.escape(nick)}</span>')
    op = f';opacity:{opacity:g}' if opacity != 1 else ""
    return (f'<span class="{_html.escape(cls)}" '
            f'style="display:inline-flex;align-items:center;gap:{int(gap)}px;'
            f'line-height:1;vertical-align:middle{op}">{img}{txt}</span>')

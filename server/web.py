# -*- coding: utf-8 -*-
"""成员视角的 Web 端：用浏览器看组里的榜单、赛事与远征。

和 `/manage` 的分工
-------------------
`/manage` 是**组长工具**（审核、导出、改设置），整页都是管理动作。
内测群里更多人需要的是另一件事：在电脑、平板，或者装不上 App 的手机上，
看一眼组里谁跑得多、赛事还差多少、远征走到哪。两类人混在一页，要么
权限说不清，要么组长在一堆信息里找按钮。

三条规矩
--------
1. **基本只读**，唯一的写操作是「加入 / 创建小组」（`POST /w/join`、
   `/w/create`）：组员经常在电脑上拿到邀请码，以前只能被一句「去 App 里做」
   打发。写操作走表单 + 会话派生的表单令牌（见 `_form_token`），不提供
   任何「点链接就生效」的 GET 动作。建赛事、审核、改设置仍在 App 和 /manage。
2. **同一套账号**：登录走 `app.api_sms_send` / `app.api_auth`（和 App、
   和 /manage 完全一样），会话直接放设备令牌，由 `manage.me_of` 校验。
   不新造一套口令，少一处可能对不上的地方。
3. **数据调内部函数**（`groups.api_*`），不绕一圈 HTTP 调自己——省一次
   序列化，也免了自己给自己发令牌。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import secrets
import urllib.parse

import groups as G
import manage as M

try:
    import expedition as X
except Exception:      # noqa: BLE001 - 远征模块没部署时其余页面照样能开
    X = None

# 组页正文专用的几个 class（.glist/.rk/.seg/.post/.sub2）。
# **只在 ui.CSS 之上补缺**：颜色、字号、圆角都从 token 来，不重新定义
# 基础样式——两套壳就是这么分叉的（见 docs/设计语言.md）。
EXTRA_CSS = """
.glist a{display:block;padding:14px 16px;border-radius:12px;margin-bottom:10px;
  background:var(--card,#151b26);text-decoration:none;color:inherit;
  border:1px solid rgba(128,128,128,.18)}
.glist a:hover{border-color:rgba(128,128,128,.38)}
.glist b{display:block;font-size:16px;margin-bottom:4px}
.rk{display:flex;align-items:center;gap:10px;padding:9px 0;
  border-bottom:1px solid rgba(128,128,128,.14);font-size:15px}
.rk:last-child{border-bottom:0}
.rk .no{width:26px;color:#8a93a3;font-variant-numeric:tabular-nums}
.rk .nm{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.rk .km{font-variant-numeric:tabular-nums;color:#cfd6e2}
.rk.me{font-weight:600}
.rk.me .no,.rk.me .km{color:#e8b06a}
.seg{display:flex;gap:8px;margin:14px 0}
.seg a{padding:6px 14px;border-radius:99px;text-decoration:none;
  color:inherit;border:1px solid rgba(128,128,128,.28);font-size:14px}
.seg a.ok{background:#e8b06a;color:#1a1206;border-color:#e8b06a}
.post{display:grid;grid-template-columns:1fr auto;gap:10px;align-items:baseline}
.sub2{color:#8a93a3;font-size:13px}
/* 「自己建一个组」默认收起：加入靠邀请码是主路径，创建是少数人的动作。
   标题做成 44px 的一行，手指点得住。 */
.wf{margin-top:14px;border-top:1px solid rgba(128,128,128,.14);padding-top:6px}
.wf summary{min-height:44px;display:flex;align-items:center;cursor:pointer;
  font-size:14px;color:#9fb0c6;list-style:none}
.wf summary::-webkit-details-marker{display:none}
.wf summary::after{content:"›";margin-left:auto;transform:rotate(90deg);
  transition:transform .15s}
.wf[open] summary::after{transform:rotate(-90deg)}
.wf form{margin-top:6px}
"""


def _e(v) -> str:
    return M._e(v)


_WEB_TABS = (("/app", "今日"), ("/app/ai", "教练"), ("/w", "小组"),
             ("/app/history", "历史"), ("/app/me", "我的"))


def _page(title: str, body: str, me=None, msg: str = "",
          css: str = "", back: tuple | None = None) -> bytes:
    """小组页的外壳：**和 /app/* 完全同一套**（ui.page + webapp._shell）。

    以前这里是第二套壳（`manage.CSS` + `.wrap` + 自己那份 `<nav class=wnav>`）：
    底栏长得像，页头/卡片/字号全不一样，从「今日」点进「小组」像换了个 App。
    现在只保留一个外壳来源，组页的正文照样用原来的语义化 class（EXTRA_CSS
    里那些 .rk / .seg / .glist），所以正文一行没改。

    `me` 只为兼容旧调用保留：App 侧也没有「已登录 · 退出」这一行——退出在
    「我的」里，页头不该重复一个账号状态。
    """
    import webapp as W
    from garmin_cn import ui as U

    note = (f'<div class="webbanner">{_e(msg)}</div>' if msg else "")
    inner = U.page("小组", title, "", note + body, back=back,
                   css=EXTRA_CSS + css)
    return W._shell(inner, "/w").encode("utf-8")


def _km(m) -> str:
    return f"{float(m or 0) / 1000:.1f}"


def _today() -> str:
    return dt.date.today().isoformat()


# ---------------------------------------------------------------- 我的小组
def _my_groups(me) -> tuple[list, str]:
    """(小组列表, 错误文案)。读失败时给空列表和一句能看懂的说明。"""
    try:
        return ((G.api_list(me) or {}).get("groups") or []), ""
    except Exception as e:      # noqa: BLE001
        return [], str(e)


def _form_token(cookie: str | None) -> str:
    """表单令牌：`sha256(会话令牌 + 固定盐)[:16]`。

    Cookie 是 `SameSite=Lax`，跨站 POST 本来就带不上来；这一层再挡一遍
    「别的页面自动提交一个表单」。**不用**新造服务端状态：令牌由会话本身
    派生，登出即失效，多标签页也不会互相踩。
    """
    tok = M._cookie_token(cookie) or ""
    return hashlib.sha256((tok + "rc-wform").encode("utf-8")).hexdigest()[:16]


def _join_card(me, cookie: str | None, n_groups: int) -> str:
    """加入 / 创建小组。两件事都在这一张卡里，表单各自独立。

    为什么放到网页版：`/w` 以前写的是「加入或创建要在 App 里做，这里只能看」。
    可组员经常在电脑上被拉群、拿到邀请码，然后被一句话打发去装 App。
    两个动作都是 POST + 表单令牌，不会变成「点个链接就进组」。
    """
    tok = _form_token(cookie)
    left = max(0, int(G.MAX_GROUPS_PER_USER) - int(n_groups or 0))
    add = (f'<form class="webform" method="post" action="/w/join">'
           f'<input type="hidden" name="t" value="{tok}">'
           '<label class="sub2" for="jcode">有邀请码？直接加入</label>'
           '<input id="jcode" type="text" name="code" inputmode="latin" '
           'autocapitalize="characters" autocomplete="off" spellcheck="false" '
           'maxlength="8" placeholder="8 位邀请码（如 XJ3K7QPM）" required>'
           '<button class="btn primary full" type="submit">加入小组</button></form>')
    new = (f'<details class="wf">'
           '<summary>没有邀请码 · 自己建一个组</summary>'
           '<form class="webform" method="post" action="/w/create">'
           f'<input type="hidden" name="t" value="{tok}">'
           '<input type="text" name="name" maxlength="20" '
           'placeholder="组名（1–20 个字）" required>'
           '<input type="text" name="intro" maxlength="60" '
           'placeholder="一句话介绍（可选）">'
           '<button class="btn full" type="submit">创建小组</button></form>'
           '</details>')
    tip = ""
    if left <= 0:
        # 上限从 `groups.MAX_GROUPS_PER_USER` 读。写死数字的话，服务端改上限时
        # 这句就开始撒谎，而没人会记得回来改它。
        add = (f'<p class="sub2">已经是上限了（最多同时 '
               f'{int(G.MAX_GROUPS_PER_USER)} 个组）。想进新组，先退出一个。</p>')
        new = ""
    return ('<div class="sec"><h2>加入 / 创建</h2><div class="card">'
            + add + new + tip + '</div></div>')


def home(me, lst=None, msg: str = "", cookie: str | None = None) -> bytes:
    if lst is None:
        lst, err = _my_groups(me)
        if err:
            return _page("我的小组",
                         f'<div class=card><p class=sub>读不到小组：{_e(err)}</p></div>',
                         me, msg=msg)
    if not lst:
        return _page("我的小组",
                     '<div class="card"><p class="sub">还没有加入小组。'
                     '用邀请码加入一个，或者自己建一个——建完就有邀请码，'
                     '发给队友就行。</p></div>'
                     + _join_card(me, cookie, 0), me, msg=msg)

    items = ""
    for g in lst:
        w = g.get("week") or {}
        rank, km = int(w.get("rank") or 0), float(w.get("km") or 0)
        line = (f"本周第 {rank} 名 · {km:g} km" if rank else "本周还没有记录")
        h = g.get("honors") or {}
        extra = ""
        if h.get("total_km"):
            extra = f" · 全组 {h['total_km']:g} km"
        # 组长的邀请码直接印在卡上：这一页是「别人问我要码」时最常打开的
        # 地方，藏在组页二级入口里等于没有。
        code = str(g.get("invite_code") or "")
        role = ""
        # 键名是 `role`（`_group_brief` 里那个），不是 `my_role`——列表接口
        # 只在 SQL 里叫 my_role，出参已经改名了。
        _my_role = str(g.get("role") or "")
        if _my_role == "owner":
            role = " · 组长"
        elif _my_role == "admin":
            role = " · 管理员"
        if code:
            role += f' · 邀请码 {code}'
        items += (f'<a href="/w/g/{int(g["id"])}"><b>{_e(g.get("name"))}</b>'
                  f'<span class=sub2>{int(g.get("member_count") or 0)} 人 · '
                  f'{_e(line)}{extra}{_e(role)}</span></a>')

    body = '<div class="card glist">' + items + '</div>'
    if len(lst) > 1:
        body += ('<p class="sub2">点一个组进去看榜单。每个组的名次、'
                 '赛事和足迹都是分开的。</p>')
    body += _join_card(me, cookie, len(lst))
    return _page("我的小组", body, me, msg=msg)


# ---------------------------------------------------------------- 路由
def handle_get(path: str, query: dict, cookie: str | None) -> tuple:
    html = "text/html; charset=utf-8"
    me = M.me_of(cookie)
    if path in ("", "/w"):
        if me is None:
            # 登录页只有一份（/app/login），这里不再维护第二套：
            # 以前 /w 那份文案还写着「今日训练、历史分析网页上没有」，
            # 而 /app 早就有了，两页同时存在只会让人怀疑登录坏了。
            q = urllib.parse.urlencode({"next": "/w"})
            return (303, b"", "text/plain", {"Location": f"/app/login?{q}"})
        lst, err = _my_groups(me)
        # 只有一个组时直达组页，和 App 一样（带 ?list=1 才看列表）。
        # 「我的小组」那个返回链接走的是 `/w?list=1`——组页里 back 指向 /w
        # 时会被这条重定向原样弹回来，看着像「点了没反应、列表根本没有」
        # （2026-11-28 用户报的「无法进入、没有对应路径」就是它）。
        if not err and len(lst) == 1 and not (query.get("list") or [""])[0]:
            return (303, b"", "text/plain",
                    {"Location": f"/w/g/{int(lst[0]['id'])}"})
        msg = (query.get("msg") or [""])[0]
        return (200, home(me, None if err else lst, msg=msg, cookie=cookie),
                html, {})

    parts = [p for p in path.strip("/").split("/") if p]
    if len(parts) >= 3 and parts[0] == "w" and parts[1] == "g" and parts[2].isdigit():
        if me is None:
            q = urllib.parse.urlencode({"next": path})
            return (303, b"", "text/plain", {"Location": f"/app/login?{q}"})
        import webgroup as WG

        return WG.handle(me, int(parts[2]), parts[3:], query)
    return (404, "<h3>404</h3><p><a href='/w'>回到我的小组</a></p>".encode("utf-8"),
            html, {})


def handle_post(path: str, form: dict, cookie: str | None,
                ip: str = "") -> tuple:
    def s(k: str, d: str = "") -> str:
        v = form.get(k)
        return str(v[0]) if isinstance(v, list) and v else d

    def back(q: str = "") -> tuple:
        loc = "/w?list=1" + (("&" + q) if q else "")
        return (303, b"", "text/plain", {"Location": loc})

    if path in ("/w", "/w/"):
        return (303, b"", "text/plain", {"Location": "/w"})
    if path in ("/w/join", "/w/create"):
        me = M.me_of(cookie)
        if me is None:
            q = urllib.parse.urlencode({"next": "/w"})
            return (303, b"", "text/plain", {"Location": f"/app/login?{q}"})
        # 表单令牌：由会话派生。缺了或对不上就当成别的站点代提交，不执行。
        if not secrets.compare_digest(s("t"), _form_token(cookie)):
            return back(urllib.parse.urlencode({"msg": "页面过期了，再点一次"}))
        try:
            if path == "/w/join":
                r = G.api_join(me, {"code": s("code")}, ip or "web")
            else:
                r = G.api_create(me, {"name": s("name"), "intro": s("intro")})
        except G.GroupError as e:
            return back(urllib.parse.urlencode({"msg": str(e.message or e)}))
        except Exception as e:      # noqa: BLE001 - 表单页白屏比报错更难查
            return back(urllib.parse.urlencode({"msg": f"操作失败：{e}"}))
        gid = int(((r.get("group") or {}).get("id")) or 0)
        if not gid:
            return back(urllib.parse.urlencode({"msg": "操作完成，刷新看看"}))
        # 直接进那个组：加入/创建之后想看的就是它的榜单，回列表还得多点一下。
        return (303, b"", "text/plain", {"Location": f"/w/g/{gid}"})
    if path in ("/w/send", "/w/login"):
        # 老地址留着不至于 404：把动作交给统一登录页。表单内容带不过去，
        # 但没人会点到——未登录看到的就是 /app/login。
        return (303, b"", "text/plain", {"Location": "/app/login"})
    if path == "/w/logout":
        return (303, b"", "text/plain",
                {"Location": "/app/login",
                 "Set-Cookie": f"{M.COOKIE}=; Path=/; HttpOnly; SameSite=Lax; "
                               "Max-Age=0"})
    return (404, b"<h3>404</h3>", "text/plain; charset=utf-8", {})

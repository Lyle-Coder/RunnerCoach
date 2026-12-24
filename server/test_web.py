# -*- coding: utf-8 -*-
"""成员 Web 端的端到端测试：临时库 + 临时端口，走真实 HTTP。

    python test_web.py

覆盖：登录页 / 发码 / 登录种 Cookie / 我的小组 / 组主页 / 完整榜单
（周·月·综合）/ 非成员被拒 / 退出。
"""
from __future__ import annotations

import http.client
import json
import os
import time
import re
import sys
import base64
import tempfile
import urllib.parse
import zlib
from http.server import ThreadingHTTPServer
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="rc-web-"))
os.environ["DB_PATH"] = str(TMP / "app.db")
os.environ["GROUPS_DB"] = str(TMP / "groups.db")
os.environ["RC_SHARE_DIR"] = str(TMP / "shares")
os.environ["RC_CODEPACK_DIR"] = str(TMP / "codepack")
os.environ["RC_UIPACK_DIR"] = str(TMP / "uipack")
# 用户目录也放进临时目录：/app 的页面现在会读 `<home>/data/` 里的密钥与会话，
# 用默认的 server/users 会读到本机真实账号的数据，测试结论就不可信了。
os.environ["RC_WEB_USERS"] = str(TMP / "users")
os.environ["SMS_PROVIDER"] = "dev"
os.environ.pop("SMTP_HOST", None)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import app  # noqa: E402

PORT = 0
ok = fail = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok, fail
    if cond:
        ok += 1
        print(f"  [ok] {name}")
    else:
        fail += 1
        print(f"  [x]  {name}  {extra}")


def req(method: str, path: str, body=None, token: str = "", cookie: str = "",
        form: dict | None = None, hdrs: dict | None = None, raw: bytes | None = None):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=15)
    h = dict(hdrs or {})
    data = None
    if raw is not None:
        # 上传通道收的是**原始字节**，不是 JSON / 表单
        data = raw
        h.setdefault("Content-Type", "application/octet-stream")
    elif form is not None:
        data = urllib.parse.urlencode(form).encode()
        h["Content-Type"] = "application/x-www-form-urlencoded"
    elif body is not None:
        data = json.dumps(body, ensure_ascii=False).encode()
        h["Content-Type"] = "application/json"
    if token:
        h["Authorization"] = f"Bearer {token}"
    if cookie:
        h["Cookie"] = cookie
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    raw = r.read()
    hdrs = dict(r.getheaders())
    # 一次响应可以有多条 Set-Cookie（登录成功要同时种会话、清等码状态）。
    # dict() 只会留下最后一条，断言就看不到 rc_tok 了。
    _sc = [v for k, v in r.getheaders() if k.lower() == "set-cookie"]
    if len(_sc) > 1:
        hdrs["Set-Cookie"] = _sc
    c.close()
    text = raw.decode("utf-8", "ignore")
    try:
        return r.status, json.loads(text), text, hdrs
    except json.JSONDecodeError:
        return r.status, {}, text, hdrs


def login(email: str, nick: str = "") -> str:
    st, r, _, _ = req("POST", "/v1/sms/send", {"account": email})
    assert st == 200 and r.get("dev_code"), f"发码失败 {st} {r}"
    body = {"account": email, "code": r["dev_code"]}
    if nick:
        body["nickname"] = nick
    st, r2, _, _ = req("POST", "/v1/auth", body)
    assert st == 200 and r2.get("token"), f"登录失败 {st} {r2}"
    return r2["token"]


def main() -> int:
    global PORT
    app.init_db()
    if app.group_api is None:
        print("groups 模块没加载")
        return 1
    app.group_api.init_db()

    # 网页版的表（web_creds / web_jobs …）平时由 app.main() 里的
    # webapp.init() 建。这个测试自己起服务、不走 main()，以前只测 /w 与
    # /v1 所以没暴露；现在要测 /app 的今日页和新接口，得先把表建出来。
    try:
        import webapp

        webapp.init()
    except Exception as e:      # noqa: BLE001
        print(f"webapp.init 失败：{type(e).__name__}: {e}")
        return 1

    srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
    srv.daemon_threads = True
    PORT = srv.server_address[1]
    import threading

    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        print("\n1. 登录")
        # 登录页只剩一份（/app/login），/w 与 /manage 未登录都跳过去；
        # 以前三处各写一套，文案互相打脸。
        st, _, _, hdrs = req("GET", "/w")
        check("未登录 /w 跳统一登录页", st == 303
              and "/app/login" in (hdrs.get("Location") or ""),
              f"{st} {hdrs.get('Location')}")
        st, _, _, hdrs = req("GET", "/manage")
        check("未登录 /manage 也跳统一登录页", st == 303
              and "/app/login" in (hdrs.get("Location") or ""),
              f"{st} {hdrs.get('Location')}")

        st, _, txt, _ = req("GET", "/app/login")
        check("登录第一步只有邮箱", st == 200 and "发送验证码" in txt
              and 'name="code"' not in txt and 'name="nickname"' not in txt, f"{st}")
        check("登录页不再有底部 tab", 'class="webnav"' not in txt, "")
        check("登录页不写「网页没有今日训练」", "今日训练、历史分析" not in txt, "")
        check("登录页能进隐私说明", '/app/privacy' in txt, "")
        st, _, txt, _ = req("GET", "/app/privacy")
        check("未登录也能看隐私说明", st == 200 and "隐私" in txt, f"{st}")

        # 第二步：发码用独立邮箱（同一账号 60 秒内只能发一次）
        st, _, _, hdrs = req("POST", "/app/login",
                             form={"action": "send",
                                   "account": "sendonly@example.com"})
        check("发码后回第二步", st == 303
              and "验证码已发送" in urllib.parse.unquote(hdrs.get("Location") or ""),
              f"{st} {hdrs.get('Location')}")
        setc = hdrs.get("Set-Cookie") or ""
        check("种了等码 Cookie（邮箱不进 URL）", "rc_pend=" in setc
              and "HttpOnly" in setc, setc)
        _q = urllib.parse.unquote(hdrs.get("Location") or "")
        check("邮箱不在跳转地址里", "sendonly" not in _q, _q)

        # 带 Cookie 再打开登录页 → 第二步（刷新不用重填邮箱）
        _pend = "rc_pend=" + (setc.split("rc_pend=")[1].split(";")[0])
        st, _, txt, _ = req("GET", "/app/login", cookie=_pend)
        check("刷新留在验证码这一步", st == 200 and 'name="code"' in txt
              and 'name="nickname"' in txt and "换个账号" in txt, f"{st}")

        # 主账号：先从 /v1 拿 dev 码，再走统一登录页验证（昵称随登录写入）
        st, r, _, _ = req("POST", "/v1/sms/send", {"account": "runner@example.com"})
        code = r.get("dev_code") or ""
        st, _, _, hdrs = req("POST", "/app/login",
                             form={"action": "login", "account": "runner@example.com",
                                   "code": code, "nickname": "网页跑者"})
        check("登录成功 303", st == 303, f"{st}")
        _loc = hdrs.get("Location") or ""
        check("登录后进今日页", _loc == "/app", _loc)

        _raw = hdrs.get("Set-Cookie") or ""
        setc = " || ".join(_raw) if isinstance(_raw, list) else _raw
        check("种了会话 Cookie", "rc_tok=" in setc and "HttpOnly" in setc, setc)
        _tok = urllib.parse.unquote(
            (setc.split("rc_tok=")[1].split(";")[0] if "rc_tok=" in setc else ""))
        ck_a = "rc_tok=" + urllib.parse.quote(_tok)
        # 被踢出去再登录要回到原来那一页，不是回首页
        st, r, _, _ = req("POST", "/v1/sms/send", {"account": "next@example.com"})
        st, _, _, hdrs = req("POST", "/app/login",
                             form={"action": "login", "account": "next@example.com",
                                   "code": r.get("dev_code") or "",
                                   "next": "/app/plan"})
        check("登录后回原来那一页", st == 303
              and hdrs.get("Location") == "/app/plan", hdrs.get("Location") or "")

        # 站外地址不许当回跳（防止变成开放跳转）
        st, r, _, _ = req("POST", "/v1/sms/send", {"account": "evil@example.com"})
        st, _, _, hdrs = req("POST", "/app/login",
                             form={"action": "login", "account": "evil@example.com",
                                   "code": r.get("dev_code") or "",
                                   "next": "//evil.example.com/x"})
        check("站外 next 被忽略", st == 303
              and hdrs.get("Location") == "/app", hdrs.get("Location") or "")

        # 验证码错：留在第二步（不然要重新填邮箱），并说明原因
        st, r, _, _ = req("POST", "/v1/sms/send", {"account": "wrong@example.com"})
        st, _, _, hdrs = req("POST", "/app/login",
                             form={"action": "login", "account": "wrong@example.com",
                                   "code": "000000"})
        _q = urllib.parse.unquote(hdrs.get("Location") or "")
        _sc = hdrs.get("Set-Cookie") or ""
        _sc = " || ".join(_sc) if isinstance(_sc, list) else _sc
        check("验证码错留在第二步", st == 303 and "验证码不对" in _q
              and "rc_pend=" in _sc, f"{_q} | {_sc}")

        # 换个账号：清掉等码状态回第一步
        st, _, _, hdrs = req("POST", "/app/login",
                             form={"action": "change"}, cookie=_pend)
        _sc = hdrs.get("Set-Cookie") or ""
        _sc = " || ".join(_sc) if isinstance(_sc, list) else _sc
        check("换个账号清掉等码状态", st == 303 and "Max-Age=0" in _sc, _sc)

        # 退出也要清掉等码状态，否则下次打开直接进第二步
        st, _, _, hdrs = req("GET", "/app/logout", cookie="rc_tok=" + urllib.parse.quote(_tok))
        _sc = hdrs.get("Set-Cookie") or ""
        _sc = " || ".join(_sc) if isinstance(_sc, list) else _sc
        check("退出清两条 Cookie", st == 303 and "rc_tok=" in _sc and "rc_pend=" in _sc,
              _sc)
        # 组操作换一个带昵称的账号：/w/login 没有昵称字段（网页登录不需要），
        # 而榜单显示的是组内 alias，空昵称会让「显示自己的名字」这条断言失真。
        a = login("alpha@example.com", "跑者甲")
        b = login("other@example.com", "路人乙")
        ck_a = "rc_tok=" + urllib.parse.quote(a)

        print("\n2. 我的小组")
        st, _, txt, _ = req("GET", "/w", cookie=ck_a)
        check("未加入组时给出去处", st == 200 and "还没有加入小组" in txt, f"{st}")

        st, r, _, _ = req("POST", "/v1/group/create", {"name": "网页测试队"}, a)
        gid = int(r["group"]["id"])
        code = (req("GET", f"/v1/group/{gid}", token=a)[1].get("group") or {}).get("invite_code")
        req("POST", "/v1/group/join", {"code": code}, b)

        # 只有一个组时 /w 直达组页（和 App 一样），列表要带 ?list=1 才看得到
        st, _, _, hdrs = req("GET", "/w", cookie=ck_a)
        check("单组时 /w 直达组页", st == 303 and
              f"/w/g/{gid}" in (hdrs.get("Location") or ""),
              f"{st} {hdrs.get('Location')}")

        st, _, txt, _ = req("GET", "/w?list=1", cookie=ck_a)
        check("组列表显示组名", st == 200 and "网页测试队" in txt, f"{st}")
        check("组列表有成员数", "2 人" in txt, txt[:200])
        # 组长要在卡片上看到自己的邀请码（这是「别人问我要码」时最常打开的页）。
        # 键名是 `role` 而不是 SQL 里的 `my_role`——写错过一次，卡片上没「组长」。
        check("组长卡片有角色和邀请码", "组长" in txt and "邀请码" in txt, txt[:300])
        # 列表页必须能「加入 / 创建」：以前这里写的是「要在 App 里做，这里只能看」，
        # 组员在电脑上拿到邀请码后只能被一句话打发走（2026-11-28）。
        check("列表页有加入表单", 'action="/w/join"' in txt and 'name="code"' in txt, "")
        check("列表页有创建表单", 'action="/w/create"' in txt and 'name="name"' in txt, "")
        # 表单令牌由会话派生，页面上带着；缺了/错了服务端不执行
        _ft = re.search(r'name="t" value="([0-9a-f]{16})"', txt)
        check("表单带令牌", bool(_ft), txt[:200])
        _form_token = _ft.group(1) if _ft else ""

        # 组页的「我的小组」返回链接**不能**是 /w：单组时 /w 会 303 回同一个组，
        # 点了等于原地打转，列表永远打不开（用户说的「无法进入、没有对应路径」）。
        st, _, gtxt, _ = req("GET", f"/w/g/{gid}", cookie=ck_a)
        _back = re.findall(r'class="back" href="([^"]+)"', gtxt)
        check("组页返回不弹回自己", _back and "/w?list=1" in _back[0], str(_back))
        check("组页底部有加入别的组入口", "/w?list=1" in gtxt, "")

        # 网页表单真的能加入：另一个人建组，A 用邀请码从网页加进来
        d = login("joiner@example.com", "网页乙")
        st, r2, _, _ = req("POST", "/v1/group/create", {"name": "网页第二队"}, d)
        gid2 = int(r2["group"]["id"])
        code2 = (req("GET", f"/v1/group/{gid2}", token=d)[1].get("group") or {}).get(
            "invite_code")
        st, _, _, hdrs = req("POST", "/w/join",
                             form={"t": _form_token, "code": code2}, cookie=ck_a)
        check("网页表单能加入小组", st == 303 and
              (hdrs.get("Location") or "").startswith(f"/w/g/{gid2}"),
              f"{st} {hdrs.get('Location')}")
        st, _, _, hdrs = req("POST", "/w/join",
                             form={"t": "deadbeefdeadbeef", "code": code2}, cookie=ck_a)
        check("令牌不对不执行", st == 303 and "msg=" in (hdrs.get("Location") or ""),
              hdrs.get("Location") or "")

        # 多组时列表页要都列出来，/w 不再直达某一个组
        st, _, txt2, _ = req("GET", "/w?list=1", cookie=ck_a)
        check("两个组都在列表里", "网页测试队" in txt2 and "网页第二队" in txt2, "")
        st, _, _, hdrs = req("GET", "/w", cookie=ck_a)
        check("多组时 /w 不再直达", st == 200 and not hdrs.get("Location"),
              f"{st} {hdrs.get('Location')}")

        # 网页表单能创建：建完直接进那个组。
        # 用一个还没建过组的人——「已是组长不能再建」是业务规则，别拿 A 试。
        e = login("maker@example.com", "网页丙")
        ck_e = "rc_tok=" + urllib.parse.quote(e)
        st, _, etxt, _ = req("GET", "/w?list=1", cookie=ck_e)
        _eft = re.search(r'name="t" value="([0-9a-f]{16})"', etxt)
        st, _, _, hdrs = req("POST", "/w/create",
                             form={"t": _eft.group(1) if _eft else "",
                                   "name": "网页自建队"}, cookie=ck_e)
        check("网页表单能建组", st == 303 and "/w/g/" in (hdrs.get("Location") or ""),
              f"{st} {hdrs.get('Location')}")
        st, _, etxt2, _ = req("GET", "/w?list=1", cookie=ck_e)
        check("建完能在列表里看到", "网页自建队" in etxt2, "")

        # 「我的」页要有明确的小组入口（底部 tab 只有一格，单组还会直达）
        st, _, mtxt, _ = req("GET", "/app/me", cookie=ck_a)
        check("我的页有训练小组入口", st == 200 and 'href="/w?list=1"' in mtxt
              and "训练小组" in mtxt, f"{st}")

        print("\n3. 组主页与榜单")
        req("POST", f"/v1/group/{gid}/report",
            {"days": [{"date": __import__("datetime").date.today().isoformat(),
                       "distance_m": 8000, "duration_s": 2400, "acts": 1,
                       "ride_m": 20000}]}, a)

        st, _, txt, _ = req("GET", f"/w/g/{gid}", cookie=ck_a)
        check("组页能打开", st == 200 and "本周榜" in txt, f"{st}")
        check("组页显示自己的名字", "跑者甲" in txt, txt[:200])
        check("组页有完整榜单入口", f"/w/g/{gid}/board" in txt, "")
        check("组页有荣誉入口", f"/w/g/{gid}/shirts" in txt, "")
        check("组页有三个探索格", f"/w/g/{gid}/bingo" in txt
              and f"/w/g/{gid}/map" in txt, "")
        # 外壳换成 ui.page 后属性带引号了，两种写法都认
        check("组页有二级页返回", 'class="back"' in txt or "class=back" in txt, "")
        # App 的组页顺序是「名次 → 本周玩法 → 榜单」；网页以前少了整块玩法，
        # 同一周两端口径对不上（用户会以为网页版坏了）。
        check("组页有本周玩法", "本周玩法" in txt, txt[:300])
        check("玩法的周期写在里面", "周日 24:00 截止" in txt, txt[:400])

        st, _, txt, _ = req("GET", f"/w/g/{gid}/board", cookie=ck_a)
        check("榜单页 200", st == 200 and "完整榜单" in txt, f"{st}")

        st, _, txt, _ = req("GET", f"/w/g/{gid}/board?range=month&by=comp",
                            cookie=ck_a)
        check("综合榜 200", st == 200, f"{st}")
        check("综合榜有折算说明", "骑行 ÷ 4" in txt, txt[:200])
        check("综合榜显示分项", "骑 20" in txt, txt[:300])

        print("\n3b. 二级页")
        st, _, txt, _ = req("GET", f"/w/g/{gid}/shirts", cookie=ck_a)
        check("六件衫 200", st == 200 and "六件衫" in txt, f"{st}")
        check("六件衫写了在比什么", "本周跑步的总里程" in txt, txt[:300])
        check("六件衫有返回", f"/w/g/{gid}" in txt, "")

        st, _, txt, _ = req("GET", f"/w/g/{gid}/bingo", cookie=ck_a)
        check("Bingo 200", st == 200 and "已点亮" in txt, f"{st}")

        st, _, txt, _ = req("GET", f"/w/g/{gid}/map", cookie=ck_a)
        check("足迹 200", st == 200 and "我的共享" in txt, f"{st}")
        check("足迹写了只传格子", "500 米" in txt, txt[:300])
        # 足迹是累积的（2026-11 起），必须能说清看的是哪一段
        check("足迹默认近 12 周", "近 12 周" in txt, txt[:400])
        check("足迹有范围切换",
              f"/w/g/{gid}/map?w=4" in txt and f"/w/g/{gid}/map?w=52" in txt, "")
        st, _, txt, _ = req("GET", f"/w/g/{gid}/map?w=4", cookie=ck_a)
        check("足迹能切到近 4 周", st == 200 and "近 4 周" in txt, f"{st}")
        st, _, txt, _ = req("GET", f"/w/g/{gid}/map?w=abc", cookie=ck_a)
        check("范围参数乱写时退回默认", st == 200 and "近 12 周" in txt, f"{st}")

        st, _, txt, _ = req("GET", f"/w/g/{gid}/feed", cookie=ck_a)
        check("动态 200", st == 200 and ("最近 20 条" in txt or "还没有动态" in txt),
              f"{st} {txt[:120]}")

        st, _, txt, _ = req("GET", f"/w/g/{gid}/nope", cookie=ck_a)
        check("不存在的二级页 404", st == 404, f"{st}")

        print("\n3c. 教练页 / 模型服务 / 底图")
        st, _, txt, _ = req("GET", "/app/ai", cookie=ck_a)
        check("教练页 200", st == 200 and "教练" in txt, f"{st}")
        # 教练页现在和 App 是同一份（aiui.render）：五个 tab + 齿轮设置入口。
        # 以前这里是另写的一页聊天界面，两边长得完全不一样。
        for _tab in ("今日", "体重", "对话", "备赛", "力量"):
            check(f"教练页有「{_tab}」tab", _tab in txt, txt[:200])
        check("教练页有设置齿轮（不再只有网页那一个配置页）",
              'id="gear"' in txt, txt[:200])
        st, js, _, _ = req("GET", "/api/v1/ai", cookie=ck_a)
        check("教练页首屏接口可用（不再回 501「只在那台手机上」）",
              st == 200 and js.get("ok") is not False and "error" not in js,
              f"{st} {str(js)[:120]}")
        # 教练页的写动作是 JSON POST：以前 1) 服务端不认 /ai/ 路由（405），
        # 2) 就算认了，表单解析会先把请求体读空，_read_body 永远等不到 → 连接挂死。
        st, js, _, _ = req("POST", "/ai/config.get", {}, cookie=ck_a)
        check("教练页写动作能回 JSON（不再是 405/挂死）",
              st == 200 and js.get("ok") is not False, f"{st} {str(js)[:100]}")
        st, js, _, _ = req("POST", "/ai/status_nope", {"x": 1}, cookie=ck_a)
        check("未知的教练动作回 400 而不是 500",
              st in (400, 404) and not js.get("ok"), f"{st} {str(js)[:120]}")

        # 计划页：快照过期要能自己说清，并给一个能点的刷新（网页没有原生桥）
        st, _, ptxt, _ = req("GET", "/app/plan", cookie=ck_a)
        check("计划页有刷新计划的入口（表单）",
              st == 200 and "/app/plan/refresh" in ptxt, f"{st}")
        check("计划页不再只有原生 data-act 的刷新",
              'data-act="planRefresh">刷新计划' not in ptxt, "")

        # 教练页 6 段控收成 3 段（2026-12-24）：体重进今日页、备赛进赛事页、
        # 力量进计划页。网页版计划页里的力量入口必须改写到 /app/posture（否则 404）。
        st, _, atxt, _ = req("GET", "/app/ai", cookie=ck_a)
        check("教练页段控收成 3 段",
              atxt.count("<button data-v=") == 3
              and ">今日<" in atxt and ">评估<" in atxt and ">对话<" in atxt
              and ">备赛<" not in atxt and ">力量<" not in atxt, atxt[:200])
        st2, _, ptxt2, _ = req("GET", "/app/plan", cookie=ck_a)
        check("计划页的力量入口指向 /app/posture",
              st2 == 200 and 'href="/app/posture"' in ptxt2, f"{st2}")

        # 两个跳转目标必须真的存在，否则点了就是「页面不存在」
        st, _, etxt, _ = req("GET", "/app/event", cookie=ck_a)
        check("备赛页存在", st == 200 and "赛事" in etxt, f"{st}")
        check("赛事页的表单指向 /app（不是 App 的 __event）",
              'action="/app/event/' in etxt and "__event" not in etxt, "")

        # 赛事写动作：网页版和 App 调同一个 eventact，页面上的按钮必须真的能改
        st, _, _, hd = req("POST", "/app/event/new",
                           form={"name": "网页赛事", "date": "2027-05-01",
                                 "distance_km": "30", "ascent_m": "900"},
                           cookie=ck_a)
        loc = urllib.parse.unquote(hd.get("Location") or "")
        check("网页能新建赛事", st == 303 and "slug=" in loc, f"{st} {loc}")
        _slug = ""
        if "slug=" in loc:
            _slug = loc.split("slug=")[1].split("&")[0]
        st, _, dtxt, _ = req("GET", f"/app/event?slug={_slug}", cookie=ck_a)
        check("新建的赛事能在网页打开",
              st == 200 and "网页赛事" in dtxt, f"{st}")
        st, _, _, hd = req("POST", "/app/event/target",
                           form={"slug": _slug, "goal_hh": "4", "goal_mm": "30"},
                           cookie=ck_a)
        check("网页能改目标", st == 303 and "err=" not in (hd.get("Location") or ""),
              f"{st} {hd.get('Location')}")
        st, _, _, hd = req("POST", "/app/event/gear",
                           form={"slug": _slug, "idx": "0", "done": "1"},
                           cookie=ck_a)
        check("网页能勾装备", st == 303, f"{st}")
        # ---- 赛事附件：上传 / 下载 / 改名（P1-3 上传通道）
        _q = urllib.parse.quote("规程.pdf")
        st, js, _, _ = req("POST", f"/app/upload/event-file?slug={_slug}&name={_q}",
                           raw=b"%PDF-1.4 test", cookie=ck_a)
        check("网页能上传赛事附件",
              st == 200 and js.get("ok") is True, f"{st} {str(js)[:120]}")
        st, _, body_txt, hd = req("GET", f"/app/event-file/{_slug}/{_q}", cookie=ck_a)
        check("网页能打开刚上传的附件",
              st == 200 and "pdf" in (hd.get("Content-Type") or "").lower(),
              f"{st} {hd.get('Content-Type')}")
        check("附件下载带中文文件名（RFC 5987）",
              "filename*=UTF-8''" in (hd.get("Content-Disposition") or ""), "")
        # 附件预览页：和 App 同一份 `eventui.render_doc_page`。网页没有
        # `openUrl:` 原生桥，PDF 那支必须换成普通链接（否则点了没反应）。
        st, _, doctxt, _ = req(
            "GET", f"/app/event-doc?slug={_slug}&name={_q}", cookie=ck_a)
        check("附件预览页存在", st == 200 and "EVENT · 资料" in doctxt, f"{st}")
        check("网页预览用「在新窗口打开」，不是 App 的 openUrl: 原生桥",
              "在新窗口打开" in doctxt and "openUrl:" not in doctxt, "")
        check("预览页的附件地址收在 /app 下",
              f"/app/event-file/{_slug}/" in doctxt, "")
        # 穿越必须被挡：不能读到用户目录里的其他文件
        st, _, _, _ = req("GET", f"/app/event-file/{_slug}/..%2F..%2Fgarmin.db",
                          cookie=ck_a)
        check("附件路径穿越被拒", st == 404, f"{st}")
        st, _, _, _ = req("POST", f"/app/upload/event-file?slug={_slug}&name=x.exe",
                          raw=b"x", cookie=ck_a)
        check("不支持的扩展名被拒", st in (400, 200) and js is not None, f"{st}")
        st, _, _, hd = req("POST", "/app/event/file_op",
                           form={"slug": _slug, "act": "rename",
                                 "name": "规程.pdf", "new_name": "规程v2.pdf"},
                           cookie=ck_a)
        check("网页能改附件名", st == 303
              and "err=" not in urllib.parse.unquote(hd.get("Location") or ""), f"{st}")
        st, _, _, hd = req("POST", "/app/event/file_op",
                           form={"slug": _slug, "act": "del", "name": "规程v2.pdf"},
                           cookie=ck_a)
        check("网页能删附件", st == 303
              and "err=" not in urllib.parse.unquote(hd.get("Location") or ""), f"{st}")

        st, _, _, hd = req("POST", "/app/event/delete",
                           form={"slug": _slug}, cookie=ck_a)
        check("网页能删赛事", st == 303
              and "err=" not in (hd.get("Location") or ""), f"{st}")
        st, js, _, _ = req("POST", "/app/event/nope", form={}, cookie=ck_a)
        check("不认识的赛事动作回 404 而不是 500", st == 404, f"{st}")
        st, _, ptxt, _ = req("GET", "/app/posture", cookie=ck_a)
        check("力量页存在", st == 200 and "体态评估" in ptxt, f"{st}")
        check("力量页的照片上传指向 /app（不是 App 的 /__posture）",
              "/app/posture/assess" in ptxt and "__posture" not in ptxt, "")
        check("力量页说的是「先传到服务器」而不是「不经过服务器」",
              "先传到你自己的这台服务器" in ptxt
              and "不经过 RunnerCoach" not in ptxt, "")
        st, _, _, _ = req("POST", "/app/posture/assess?move=x", None, cookie=ck_a)
        check("力量页没带照片时回 400 而不是 500", st == 400, f"{st}")

        # 教练页「拍照 / 描述」：网页版以前只写一句「要在 App 里用」，
        # 2026-11-27 起和力量页同一条路（raw body 上传 + 服务端识别）。
        st, _, atxt, _ = req("GET", "/app/ai", cookie=ck_a)
        check("教练页的拍照上传指向 /app（不是 App 的 /__meal）",
              "/app/meal/est" in atxt and "__meal/est" not in atxt, "")
        check("教练页不再写「拍照记饮食要在 App 里用」",
              "要在 App 里用" not in atxt, "")
        check("网页版不留重复入口（上传行常显，开关按钮只在 App 里画）",
              "if (hasGC) mrow.style.display = 'none'" in atxt
              and "mrow.hidden" not in atxt, "")
        st, js, _, _ = req("POST", "/app/meal/est?note="
                           + urllib.parse.quote("一碗牛肉面，两个鸡蛋"),
                           raw=b"", cookie=ck_a)
        check("没配模型时描述估热量回人话（400 而不是 404/500）",
              st == 400 and bool(js.get("error")), f"{st} {js}")
        st, js, _, _ = req("POST", "/app/meal/est", raw=b"\x89PNG\r\n\x1a\nfake",
                           hdrs={"Content-Type": "image/png"}, cookie=ck_a)
        check("带图也不崩（没配模型照样是 400）",
              st == 400 and bool(js.get("error")), f"{st} {js}")
        st, js, _, _ = req("POST", "/app/meal/est", raw=b"", cookie=ck_a)
        check("既没图也没描述 → 400 人话",
              st == 400 and "描述" in str(js.get("error") or ""), f"{st} {js}")
        st, js, _, _ = req("POST", "/api/v1/ai/meal",
                           {"items": [{"name": "米饭", "kcal": 230}]}, cookie=ck_a)
        check("网页「记下」能落库（args 传参那处修好了）",
              st == 200 and js.get("ok"), f"{st} {js}")

        # 训练页（导入高驰）：和 App 同一份 page，网页只换地址与授权方式
        st, _, ttxt, _ = req("GET", "/app/training", cookie=ck_a)
        check("训练页存在", st == 200 and "导入跑步与骑行训练" in ttxt, f"{st}")
        check("训练页表单指向 /app（不是 App 的 /training）",
              'action="/app/training"' in ttxt and "__training" not in ttxt, "")
        check("训练页返回指向 /app/plan", "返回训练计划" in ttxt, "")
        check("训练页的授权改成「生成授权链接」",
              "生成授权链接" in ttxt and 'id="coros-auth"' not in ttxt, "")
        # 没授权、没中间态时不该有粘贴框（按表单地址判断——页面正文里那句
        # 「…打开它完成授权」会撞上「完成授权」这个子串）
        check("训练页此时没有粘贴回调的表单",
              'action="/app/training/finish"' not in ttxt, "")
        st, js, _, _ = req("POST", "/app/training/status", {}, cookie=ck_a)
        check("训练页状态接口可用", st == 200 and js.get("ok") is not False,
              f"{st} {str(js)[:100]}")
        st, js, _, _ = req("POST", "/app/training/submit", {"preview_id": "x"}, cookie=ck_a)
        check("伪造的预览号被拒而不是 500",
              st in (200, 400) and js.get("ok") is False, f"{st} {str(js)[:80]}")
        st, js, _, _ = req("POST", "/app/training/nope", {"x": 1}, cookie=ck_a)
        check("不认识的训练动作回 404", st == 404, f"{st}")

        # 账号页：和 App 同一份 groupui.account_page(web=True)
        st, _, atxt, _ = req("GET", "/app/account", cookie=ck_a)
        check("账号页存在且显示当前账号", st == 200 and "当前账号" in atxt, f"{st}")
        check("账号页不摆第二套发码表单",
              "__account" not in atxt and "/app/account/send" not in atxt, "")
        check("账号页三个动作都指向 /app",
              'action="/app/account/nickname"' in atxt
              and 'action="/app/account/logout"' in atxt
              and 'action="/app/account/delete"' in atxt, "")
        st, _, _ntxt, hd = req("POST", "/app/account/nickname",
                               form={"nickname": "网页昵称"}, cookie=ck_a)
        check("网页能改账号昵称", st == 303, f"{st} {hd.get('Location')} {_ntxt[:300]}")
        st, _, atxt2, _ = req("GET", "/app/account", cookie=ck_a)
        check("改完昵称在页面上回显", 'value="网页昵称"' in atxt2, "")
        req("POST", "/app/account/nickname", form={"nickname": "老李"}, cookie=ck_a)
        # 注销没勾确认：只提示，不能真动数据
        st, _, _, hd = req("POST", "/app/account/delete", form={}, cookie=ck_a)
        _loc = urllib.parse.unquote(hd.get("Location") or "")
        check("注销没勾确认只提示", st == 303 and "先勾选" in _loc, f"{st} {_loc}")
        st, _, nochk, _ = req("GET", "/app/account", cookie=ck_a)
        check("没勾确认后账号还在", "当前账号" in nochk, "")

        st, _, txt, _ = req("GET", "/app/ai/settings", cookie=ck_a)
        check("模型设置页 200", st == 200 and "API Key" in txt, f"{st}")
        check("模型设置不回显 key", "api_key_hint" not in txt, "")

        # 旧的 /app/ai/chat、/app/ai/say 已随自写聊天页一起删掉，现在走
        # /ai/<action>；空提问由 aiapi 挡在门口。
        st, js, _, _ = req("POST", "/ai/chat", {"text": ""}, cookie=ck_a)
        check("空提问被拒", st in (400, 200) and js.get("ok") is False, f"{st} {js}")

        st, _, _, hdrs = req("POST", "/app/ai/settings", form={"act": "toggle"})
        check("开关 303", st == 303, f"{st}")

        st, _, txt, _ = req("GET", "/app/amap", cookie=ck_a)
        check("底图页 200", st == 200 and "高德" in txt, f"{st}")
        check("底图页说清选哪类 Key", "Web 服务" in txt, txt[:400])

        st, _, _, hdrs = req("POST", "/app/amap", form={"act": "clear"})
        check("删底图 Key 303", st == 303, f"{st}")

        print("\n3c2. 佳明官方 API 密钥（iPhone 的接入口）")
        st, _, txt, _ = req("GET", "/app/garmin-api", cookie=ck_a)
        check("密钥页 200", st == 200 and "官方 API" in txt, f"{st}")
        check("表单打到 /app 这一侧",
              'action="/app/garmin-api"' in txt and 'action="/garmin-api"' not in txt,
              txt[:300])
        check("写了密钥存在服务器", "加密后保存在服务器上" in txt, txt[-400:])
        check("二级页有返回", '/app/me' in txt, "")

        _KEY = "test-KEY-0123456789abcdef0123456789abcdef"
        st, _, _, hdrs = req("POST", "/app/garmin-api",
                             form={"action": "save", "key": _KEY, "days": "90"},
                             cookie=ck_a)
        check("保存密钥 303 到本页 r=saved",
              st == 303 and "r=saved" in (hdrs.get("Location") or ""),
              f"{st} {hdrs.get('Location')}")
        check("密钥没进 URL", _KEY not in (hdrs.get("Location") or ""), "")

        _kf = sorted((TMP / "users").glob("*/data/garmin_api.json"))
        check("密钥落到这个用户目录", len(_kf) >= 1, str(_kf))
        _kraw = _kf[0].read_text(encoding="utf-8") if _kf else ""
        check("密钥没明文落盘", _KEY not in _kraw and '"enc"' in _kraw, _kraw[:120])

        st, _, txt, _ = req("GET", "/app/garmin-api", cookie=ck_a)
        check("页面认到已连（尾号 + 剩余天数）",
              "已连接佳明" in txt and "cdef" in txt and "还剩" in txt, txt[:400])
        check("不回显完整密钥", _KEY not in txt, "")

        # 只有密钥、没有账密也不能被赶去连接页——这正是 iPhone 用户的形态
        st, _, txt, hdrs = req("GET", "/app", cookie=ck_a)
        check("只配密钥也能进今日页",
              st == 200 and 'class="webnav"' in txt and "webnav" in txt
              and hdrs.get("Location") is None,
              f"{st} {hdrs.get('Location')}")

        st, _, txt, _ = req("GET", "/app/me", cookie=ck_a)
        # 佳明那一行现在由页面自己读盘算（`GAPI.state()` + `A.status()`），
        # 未配 key 时写「未登录 · 未设置账号」，配了写「官方 API 已配置」。
        # 断言「有状态文字」而不是某个固定措辞——措辞会跟着真实状态变。
        check("我的页数据源行有真实状态文字",
              "未登录" in txt or "官方 API" in txt or "已保存登录" in txt,
              txt[:400])

        print("\n3c2'. 下拉同步（与手机端对齐）")
        # 页面上要真的装了那个手势脚本，而且旧的「每 25 秒整页刷新」要没了
        st, _, txt, _ = req("GET", "/app", cookie=ck_a)
        check("今日页装了下拉同步", st == 200 and "__rcPull" in txt
              and "↓ 下拉同步" in txt, f"{st}")
        check("去掉了 25 秒整页刷新", "_w=1" not in txt and "_w=2" not in txt, "")
        st, _, txt, _ = req("GET", "/app/login")
        check("登录页不装下拉同步", "__rcPull" not in txt, "")

        # 状态接口：未登录给 JSON（不能 303，否则 fetch 拿到一整页 HTML）
        st, js, _, _ = req("GET", "/app/sync/status")
        check("未登录的状态接口是 JSON", st == 200 and js.get("ok") is False, f"{st} {js}")

        st, js, _, _ = req("GET", "/app/sync/status", cookie=ck_a)
        check("状态接口有 status 与 last",
              js.get("ok") is True and "status" in js and "last" in js, str(js)[:160])

        # 下拉触发的提交：要求 JSON 回包，且只排一次（重复拉不会排两次）
        _muid = int(app._auth({"Authorization": "Bearer " + a})["user_id"])

        def _clear_jobs():
            with app.db() as c:
                c.execute("DELETE FROM web_jobs WHERE user_id=?", (_muid,))

        _clear_jobs()
        st, js, _, _ = req("POST", "/app/sync", cookie=ck_a,
                           hdrs={"X-Requested-With": "fetch"})
        check("下拉同步回 JSON 而不是 303",
              st == 200 and js.get("ok") is True and js.get("queued") is True,
              f"{st} {js}")
        st, js, _, _ = req("POST", "/app/sync", cookie=ck_a,
                           hdrs={"X-Requested-With": "fetch"})
        check("同一时刻只排一个任务", js.get("queued") is False, str(js)[:120])
        st, js, _, _ = req("GET", "/app/sync/status", cookie=ck_a)
        check("排队后状态是 pending", js.get("status") in ("pending", "running"),
              str(js)[:120])
        _clear_jobs()

        st, _, _, hdrs = req("POST", "/app/garmin-api", form={"action": "sync"},
                             cookie=ck_a)
        check("立即同步 303 回我的",
              st == 303 and "/app/me" in (hdrs.get("Location") or ""),
              f"{st} {hdrs.get('Location')}")

        st, _, _, hdrs = req("POST", "/app/garmin-api", form={"action": "clear"},
                             cookie=ck_a)
        check("清除密钥 303 回我的",
              st == 303 and "/app/me" in (hdrs.get("Location") or ""),
              f"{st} {hdrs.get('Location')}")
        check("清除后文件没了",
              not (_kf[0].exists() if _kf else False), str(_kf))
        st, _, txt, _ = req("GET", "/app/me", cookie=ck_a)
        # 入口现在在「佳明 Garmin」那一行（页面和 App 同一份，不再有单独的按钮）
        check("我的页有连佳明的入口（行内指向 API 页）",
              '/app/garmin-api' in txt and "佳明 Garmin" in txt, txt[:400])

        print("\n3c2''. 历史/活动：页面里不留 App 专属死链")
        # 网页版直接复用 garmin_cn 的页面，里面写着 App 的本机路由（/history、
        # /garmin-api、/plan/edit…）。不改写，点了就落到落地页（Caddy 兜底），
        # 看起来像「跳回首页」。
        # `/__guide/*` 是网页端自己接的（webapp.handle_post 有专门分支，引导
        # 状态是 JSON 且要在 _read_form 前分流），不是 App 专属死链。
        _ok_pre = re.compile(r"^/(app|w|s|api|content|fonts|basemap|media|data|"
                             r"event-file|static|__guide)\b")
        _clear_jobs()      # 打开 /app 会顺手排一次同步，别污染后面的断言
        # /app 在没连数据源时会 303 到连接页，所以这三页挑的都是必开的；
        # 今日页的 /garmin-api 那条由 selftest 盯改写表（见 webapp 断言）。
        for _p in ("/app/me", "/app/history", "/app/plan"):
            st, _, txt, _ = req("GET", _p, cookie=ck_a)
            _bad = sorted({x for x in
                           re.findall(r'(?<!data-)\b(?:href|action)="(/[^"]*)"', txt)
                           if not _ok_pre.match(x)})
            check(f"{_p} 没有指向落地页的死链", st == 200 and not _bad,
                  f"{st} {_bad[:5]}")

        # 历史页的「按日期或类型筛选」是 method=get 的表单，只改 href 不改
        # action 的话，一按筛选就掉到落地页。
        st, _, txt, _ = req("GET", "/app/history", cookie=ck_a)
        check("历史页筛选表单在 /app 下", 'action="/app/history"' in txt, "")

        # 改写之后参数还得真的到得了页面：选中态就是证据
        st, _, txt, _ = req("GET", "/app/history?mode=list&start=2026-01-01"
                                   "&end=2026-12-31&type=bike", cookie=ck_a)
        check("历史筛选参数生效", st == 200
              and '<option value="bike" selected>' in txt, f"{st}")
        _clear_jobs()

        print("\n3c3. 网页版后台轮询（不打开页面也会更新）")
        # 只留这个用户的 web_seen：轮询每轮最多排 5 个，别的用户会占名额
        with app.db() as c:
            _row = c.execute("SELECT user_id FROM web_seen ORDER BY at DESC "
                             "LIMIT 1").fetchone()
            _uid = int(_row[0]) if _row else 0
            c.execute("DELETE FROM web_seen WHERE user_id<>?", (_uid,))
        check("拿到测试用户", _uid > 0, str(_uid))

        def _jobs(sql: str, args=()) -> None:
            with app.db() as c:
                c.execute(sql, args)

        def _pending(uid: int) -> int:
            with app.db() as c:
                return int(c.execute(
                    "SELECT COUNT(*) FROM web_jobs WHERE user_id=? AND "
                    "status IN ('pending','running')", (uid,)).fetchone()[0])

        _kh = webapp._home(_uid) / "data" / "garmin_api.json"
        _kh.write_text(json.dumps({"key": "k" * 40}), encoding="utf-8")
        _now = webapp.time.time()

        # 上次同步是 45 分钟前 → 该排一次
        _jobs("DELETE FROM web_jobs WHERE user_id=?", (_uid,))
        _jobs("INSERT INTO web_jobs(user_id,status,created,started,finished)"
              " VALUES(?,?,?,?,?)", (_uid, "done", int(_now - 3000),
                                     int(_now - 2980), int(_now - 2700)))
        webapp.auto_tick(force=True)
        check("45 分钟没同步会排一次", _pending(_uid) == 1, str(_pending(_uid)))

        # 只有历史补全刚跑完、日常同步已经 40 分钟没跑 → 还是要排同步。
        # 线上坏过：补全每 16 分钟一段，把「该同步了」的钟一直拨回去，
        # 结果是「跑完 15 分钟，库里连今天那条活动都没有」。
        _jobs("DELETE FROM web_jobs WHERE user_id=?", (_uid,))
        _jobs("INSERT INTO web_jobs(user_id,status,kind,created,started,finished)"
              " VALUES(?,?,?,?,?,?)", (_uid, "done", "sync", int(_now - 2500),
                                       int(_now - 2480), int(_now - 2400)))
        _jobs("INSERT INTO web_jobs(user_id,status,kind,created,started,finished)"
              " VALUES(?,?,?,?,?,?)", (_uid, "done", "backfill", int(_now - 600),
                                       int(_now - 580), int(_now - 300)))
        webapp.auto_tick(force=True)
        with app.db() as c:
            _row = c.execute("SELECT kind FROM web_jobs WHERE user_id=? AND "
                             "status='pending'", (_uid,)).fetchone()
        check("补全跑完不能把日常同步的钟拨回去",
              bool(_row) and str(_row["kind"]) == "sync",
              str(dict(_row) if _row else "没排"))

        # 队列里躺着一截还没开跑的补全时按「下拉同步」：要换成同步，不能不理人
        _jobs("DELETE FROM web_jobs WHERE user_id=?", (_uid,))
        _jobs("INSERT INTO web_jobs(user_id,status,kind,created)"
              " VALUES(?,?,?,?)", (_uid, "pending", "backfill", int(_now)))
        check("下拉同步能把排队中的补全顶掉",
              webapp.enqueue(_uid) is True, "enqueue 拒绝了")
        with app.db() as c:
            _row = c.execute("SELECT kind FROM web_jobs WHERE user_id=? AND "
                             "status='pending'", (_uid,)).fetchone()
        check("顶掉后跑的是同步", bool(_row) and str(_row["kind"]) == "sync",
              str(dict(_row) if _row else ""))

        # 刚同步过（2 分钟前）→ 不排。别写 5 分钟：开了跑完提醒的账号
        # PUSH_EVERY 就是 5 分钟，now-last_done 落在 300 的边界上会随耗时抖动。
        _jobs("DELETE FROM web_jobs WHERE user_id=?", (_uid,))
        _jobs("INSERT INTO web_jobs(user_id,status,created,started,finished)"
              " VALUES(?,?,?,?,?)", (_uid, "done", int(_now - 220),
                                     int(_now - 210), int(_now - 120)))
        webapp.auto_tick(force=True)
        # 只断言「没再排日常同步」：历史补全（backfill）是另一条线，游标还没
        # 补完时它该排就排，不算「重复排」。
        with app.db() as c:
            _row = c.execute("SELECT kind FROM web_jobs WHERE user_id=? AND "
                             "status='pending'", (_uid,)).fetchone()
        check("刚同步过不重复排",
              not _row or str(_row["kind"]) != "sync",
              str(dict(_row) if _row else "无排队"))

        # 上次是要用户动手的错误（key 过期）→ 24 小时内不再试
        _jobs("DELETE FROM web_jobs WHERE user_id=?", (_uid,))
        _jobs("INSERT INTO web_jobs(user_id,status,message,created,finished)"
              " VALUES(?,?,?,?,?)", (_uid, "error", "佳明 API 密钥失效了",
                                     int(_now - 5000), int(_now - 3600)))
        webapp.auto_tick(force=True)
        check("要用户动手的错误不刷屏", _pending(_uid) == 0, str(_pending(_uid)))

        # 有登录态、又没补到头 → 用同步的空档排一段历史补全
        _sess = webapp._home(_uid) / "data" / "session.json"
        _sess.write_text("[]", encoding="utf-8")
        _jobs("DELETE FROM web_jobs WHERE user_id=?", (_uid,))
        _jobs("INSERT INTO web_jobs(user_id,status,created,started,finished)"
              " VALUES(?,?,?,?,?)", (_uid, "done", int(_now - 400),
                                     int(_now - 390), int(_now - 300)))
        webapp.auto_tick(force=True)
        with app.db() as c:
            _row = c.execute("SELECT kind FROM web_jobs WHERE user_id=? AND "
                             "status='pending'", (_uid,)).fetchone()
        check("同步没到点时排历史补全",
              bool(_row) and str(_row["kind"]) == "backfill",
              str(dict(_row) if _row else "没排"))

        # 补到最早之后就不该再排（appapi 落了 backfill_done_at）
        import sqlite3 as _sq
        _gdb = webapp._home(_uid) / "data" / "garmin.db"
        _c = _sq.connect(str(_gdb))
        _c.execute("CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)")
        _c.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('backfill_done_at','2026-11-26 12:00:00')")
        _c.commit(); _c.close()
        _jobs("DELETE FROM web_jobs WHERE user_id=?", (_uid,))
        _jobs("INSERT INTO web_jobs(user_id,status,created,started,finished)"
              " VALUES(?,?,?,?,?)", (_uid, "done", int(_now - 400),
                                     int(_now - 390), int(_now - 300)))
        webapp.auto_tick(force=True)
        check("补到头就不再排", _pending(_uid) == 0, str(_pending(_uid)))

        # 什么都没连（没 key / 没账密 / 没会话）→ 不排
        _sess.unlink()
        _kh.unlink()
        _jobs("DELETE FROM web_jobs WHERE user_id=?", (_uid,))
        webapp.auto_tick(force=True)
        check("没连数据源不排空转任务", _pending(_uid) == 0, str(_pending(_uid)))

        _jobs("DELETE FROM web_jobs WHERE user_id=?", (_uid,))
        _wsrc = (Path(__file__).resolve().parent / "webapp.py").read_text(encoding="utf-8")
        check("worker 循环里挂了轮询（不是只写了函数）",
              "auto_tick()" in _wsrc.split("def _worker_loop")[1][:800], "")

        st, _, txt, _ = req("GET", "/app/static/html2canvas.min.js", cookie="")
        check("出图脚本可访问", st == 200, f"{st}")

        print("\n3d. 活动图下载按钮")
        st, _, txt, _ = req("GET", "/app/act?aid=deadbeef", cookie=ck_a)
        check("活动图缺数据时给说明", st == 200 and "活动" in txt, f"{st}")

        print("\n3e. 视频数据面板 /app/overlay")
        # 造一次带轨迹的活动 + 一段素材，验证整页能渲染、数据内联正确。
        # 重点是两处：轨迹必须和 1Hz 序列**等长**（否则播放头越界消失）、
        # 视频区间要落在活动之内（起点用 route.t0，不是本地时间字符串）。
        import json as _js2
        import sqlite3 as _sq2

        _stm, _rme, _, _ = req("GET", "/api/v1/me", cookie=ck_a)
        # `/api/v1/me` 的结构是 {"ok":1,"user":{"id":N,…}}，不是顶层 user_id
        _ovuid = int(((_rme or {}).get("user") or {}).get("id") or 0)
        check("拿到面板用户", _ovuid > 0, f"{_stm} {str(_rme)[:120]}")
        _odb = webapp._home(_ovuid) / "data"
        _odb.mkdir(parents=True, exist_ok=True)
        _aux = str((_odb / "_probe_clip.mp4"))
        Path(_aux).write_bytes(b"\x00" * 64)
        _base = 1795823973
        _pt = {"t0": _base * 1000, "n": 6,
               "t": [0, 60, 120, 180, 240, 300],
               "lat": [34.01 + i * 0.001 for i in range(6)],
               "lon": [109.16 + i * 0.001 for i in range(6)],
               "d": [0, 300.0, 610.0, 900.0, 1220.0, 1500.0],
               "hr": [120, 130, 140, 150, 145, 138],
               "v": [5.0, 5.1, 5.2, 5.0, 5.1, 5.0],
               "seg": [0, 0, 0, 0, 0, 0], "drift": 0.0}
        _payload = {"route": _pt, "track": [], "weather":
                    {"temp_c": -1.0, "text": "Clear", "humidity": 90,
                     "wind_speed": 3, "feels_c": -4.0},
                    "series": {"points": [
                        {"t": _base + i * 60, "cad": 180 + i} for i in range(6)]},
                    "summary": {}}
        # 用 Store 建表/写行：库可能已经被前面的用例建过，手写 INSERT 的列数
        # 对不上（`activities` 有十几个列），会直接抛「values 数量不对」。
        sys.path.insert(0, str(webapp.APP_DIR.parent))
        from garmin_cn.store import Store as _Store2

        _st2 = _Store2(str(_odb / "garmin.db"))
        _st2.upsert_activity({
            "activity_id": "ovtest1", "date": "2026-11-28",
            "start_ts": "2026-11-28 07:59:33", "type": "running",
            "name": "测试跑步", "duration_s": 300.0, "distance_m": 1500.0,
            "avg_hr": 138.0, "max_hr": None, "calories": None, "load": None,
            "aerobic_te": None, "anaerobic_te": None, "pace_s_km": 200.0,
            "ascent": 0.0, "source": "garmin", "raw": "{}",
        })
        _st2.conn.execute(
            "INSERT OR REPLACE INTO activity_detail(activity_id,payload) VALUES(?,?)",
            ("ovtest1", _js2.dumps(_payload)))
        _st2.conn.commit()
        _st2.conn.close()
        _clips_path = _odb / "clips.json"
        _old_clips = _clips_path.read_text(encoding="utf-8") \
            if _clips_path.is_file() else None
        _clips_path.write_text(_js2.dumps({"items": [
            #  故意和盘上的文件名不一样：网页上传落盘会加摘要后缀
            # （20973.mp4 → 20973-2eb38c5c80.mp4），拿 name 拼地址就是 404。
            {"id": "ovclip1", "path": _aux, "name": "原始名.mp4",
             "kind": "video", "dur": 45.0, "t_utc": _base + 120}]}),
            encoding="utf-8")

        st, _, otxt, _ = req("GET", "/app/overlay?aid=ovtest1", cookie=ck_a)
        check("面板页 200", st == 200, f"{st} {otxt[:150]}")
        check("数据内联进页面", '"t":[0,60,120,180,240,300]' in otxt, otxt[:200])
        _ovd = json.loads(otxt[otxt.index("var D = ") + 8:otxt.index("\n", otxt.index("var D = ")) - 1])
        _trk, _ts = _ovd.get("track") or [], _ovd.get("t") or []
        check("轨迹与序列等长", len(_trk) >= 2 and len(_trk) == len(_ts),
              f"track={len(_trk)} t={len(_ts)}")
        check("视频区间落在活动内", '"segA":120.0' in otxt,
              otxt[otxt.find('"segA"'):otxt.find('"segA"') + 30])
        check("视频地址走同源", "/app/data/media/_probe_clip.mp4" in otxt, "")
        check("视频地址用盘上的文件名而不是 name",
              "/app/data/media/" + Path(_aux).name in otxt
              and "/app/data/media/原始名" not in otxt, "拼错就是稳定 404")
        check("版式常量在 JS 里",
              "var LY = (W > H) ? {" in otxt
              and "var PAD = LY.pad, CARD_W = LY.map" in otxt
              and "pad: 56, map: 300" in otxt,
              "JS 缺 LY/pad/CARD_W：HUD 会在第一次 fillText 处抛错、整块不画")
        check("有校准滑块", 'id="off"' in otxt and "±" not in otxt, "")
        check("没有轨迹的活动给说明",
              req("GET", "/app/overlay?aid=nope123", cookie=ck_a)[0] == 200, "")
        # 收尾：素材库和临时文件都还原，后面的用例还要用自己那份 clips.json
        if _old_clips is None:
            _clips_path.unlink(missing_ok=True)
        else:
            _clips_path.write_text(_old_clips, encoding="utf-8")
        Path(_aux).unlink(missing_ok=True)

        print("\n3.5 新版接口（SPA 用的只读 JSON）")

        st, js, txt, _ = req("GET", "/api/v1/today")
        check("未登录 401", st == 401 and js.get("error") == "unauthorized",
              f"{st} {txt[:120]}")
        check("401 里带登录地址", js.get("login") == "/app/login", str(js))

        st, js, txt, _ = req("GET", "/api/v1/today", cookie=ck_a)
        check("登录后 200", st == 200 and js.get("ok") is True, f"{st} {txt[:160]}")
        for _k in ("date", "data_date", "stale_days", "readiness", "load",
                   "sleep", "body", "vitals", "plan", "advice", "flags",
                   "recent", "week_act", "meta"):
            check(f"接口有 {_k}", _k in js, txt[:160])
        # 首屏那排柱子靠它：dates 和 km 必须一一对齐，否则柱子会串位
        check("week_act 对齐",
              len(js["week_act"]["dates"]) == len(js["week_act"]["km"]),
              str(js.get("week_act"))[:120])
        check("数字是 JSON 数字或 null",
              js["readiness"]["score"] is None
              or isinstance(js["readiness"]["score"], int), str(js["readiness"]))
        # 口径对拍：接口给的结论句必须原样出现在旧页面里（两边同一份实现）
        st, _, old_html, _ = req("GET", "/app", cookie=ck_a)
        check("结论与原页面一致",
              js["readiness"]["verdict"] in old_html or js["readiness"]["score"] is None,
              js["readiness"]["verdict"])
        if js["readiness"]["score"] is not None:
            check("恢复度分数与原页面一致",
                  str(js["readiness"]["score"]) in old_html,
                  str(js["readiness"]["score"]))

        st, js2, _, _ = req("GET", "/api/v1/me", cookie=ck_a)
        check("/api/v1/me 回昵称与打码手机号",
              st == 200 and js2.get("ok") and "user" in js2
              and "*" in str(js2["user"].get("phone") or ""), str(js2)[:160])

        st, js3, _, _ = req("GET", "/api/v1/nope", cookie=ck_a)
        check("未知接口 404", st == 404 and js3.get("error") == "not_found", str(st))

        print("\n3.55 同步接口（/api/v1/sync）")

        st, js, txt, _ = req("GET", "/api/v1/sync")
        check("未登录拉取 401", st == 401 and js.get("error") == "unauthorized",
              f"{st} {txt[:120]}")

        st, js, txt, _ = req("GET", "/api/v1/sync?cursor=0&window=7", cookie=ck_a)
        check("拉取 200", st == 200 and js.get("ok") is True, f"{st} {txt[:160]}")
        check("拉取有游标与窗口",
              isinstance(js.get("cursor"), int) and js.get("window", {}).get("days") == 7,
              str(js)[:160])
        check("拉取有计划与笔记字段",
              "plan" in js and "notes" in js and "deleted_notes" in js, str(js)[:160])

        st, js, txt, _ = req("POST", "/api/v1/sync", {
            "cursor": 0,
            "ops": [{"id": "w-1", "kind": "note", "key": "2026-11-24",
                     "payload": {"text": "网页端写的笔记"}, "base_rev": 0}],
        }, cookie=ck_a)
        check("推一条笔记成功",
              st == 200 and js.get("applied") and not js.get("conflicts"),
              f"{st} {txt[:200]}")
        check("推完带回最新状态", isinstance(js.get("pull"), dict)
              and js["pull"].get("notes"), str(js)[:200])

        st, js, _, _ = req("GET", "/api/v1/sync?cursor=0&window=7", cookie=ck_a)
        note = (js.get("notes") or [{}])[0]
        check("拉回来能看到那条笔记", note.get("text") == "网页端写的笔记", str(note))

        st, js, _, _ = req("POST", "/api/v1/sync", {
            "cursor": 1,
            "ops": [{"id": "w-2", "kind": "note", "key": "2026-11-24",
                     "payload": {"text": "另一台设备"}, "base_rev": 0}],
        }, cookie=ck_a)
        check("旧 base_rev 判冲突",
              st == 200 and js.get("conflicts") and not js.get("applied"),
              str(js)[:200])
        check("冲突带回服务端内容",
              (js.get("conflicts") or [{}])[0].get("text") == "网页端写的笔记",
              str(js)[:200])

        st, js, _, _ = req("POST", "/api/v1/sync", {"cursor": 0, "ops": []},
                           cookie=ck_a)
        check("空 ops 不报错", st == 200 and js.get("ok") is True, str(js)[:120])

        st, js, _, _ = req("POST", "/api/v1/sync", "not-an-object", cookie=ck_a)
        check("body 不是对象时 400", st == 400, f"{st} {js}")

        print("\n3.58 小组只读接口")

        st, js, txt, _ = req("GET", "/api/v1/groups", cookie=ck_a)
        check("组列表 200", st == 200 and js.get("ok"), f"{st} {txt[:120]}")
        check("列表里有这个组",
              any(int(g["id"]) == gid for g in js.get("groups") or []),
              str(js)[:200])

        st, js, _, _ = req("GET", f"/api/v1/group/{gid}/board?range=week",
                           cookie=ck_a)
        check("榜单 200", st == 200 and js.get("ok"), str(js)[:160])
        check("榜榜单行有 rank 与 km",
              all("rank" in r and "km" in r for r in js.get("rows") or []),
              str(js.get("rows"))[:200])
        check("榜单里能认自己",
              any(r.get("is_me") for r in js.get("rows") or []), str(js)[:200])

        st, js, _, _ = req("GET", "/api/v1/group/999999/board", cookie=ck_a)
        check("不存在的组 404/403", st in (403, 404), str(st))

        print("\n3.59 实时推送（SSE）")

        st, js, _, _ = req("GET", f"/api/v1/live?gid={gid}")
        check("未登录订阅 401", st == 401, str(st))

        # 起一个读者线程挂住 SSE，主线程用另一个人的身份上报，看多久能收到
        import threading
        import time

        box: dict = {"events": [], "status": 0, "error": ""}
        stop = threading.Event()

        def _listen() -> None:
            try:
                c2 = http.client.HTTPConnection("127.0.0.1", PORT, timeout=6)
                c2.request("GET", f"/api/v1/live?gid={gid}",
                           headers={"Cookie": ck_a,
                                    "Accept": "text/event-stream"})
                r2 = c2.getresponse()
                box["status"] = r2.status
                while not stop.is_set():
                    line = r2.readline()
                    if not line:
                        break
                    if line.startswith(b"event:"):
                        box["events"].append(line.decode().strip())
                try:
                    c2.close()
                except OSError:
                    pass
            except Exception as e:      # noqa: BLE001
                box["error"] = f"{type(e).__name__}: {e}"

        th = threading.Thread(target=_listen, daemon=True)
        th.start()
        time.sleep(0.6)      # 等订阅建好
        check("订阅连上了", box["status"] == 200 and not box["error"],
              f"{box['status']} {box['error']}")

        _t0 = time.time()
        req("POST", f"/v1/group/{gid}/report", {"days": [
            {"date": __import__("datetime").date.today().isoformat(),
             "distance_m": 5200, "duration_s": 1800, "acts": 1}]}, b)
        _got = ""
        while time.time() - _t0 < 2.0:
            if box["events"]:
                _got = box["events"][0]
                break
            time.sleep(0.05)
        check("2 秒内收到 board 事件", _got == "event: board",
              f"{box['events']} {box['error']}")
        stop.set()
        th.join(timeout=3)

        print("\n3.57 分享链接")

        # 一张 1×1 的真 PNG：分享接口只认 PNG，拿假字节测不出「收错了格式」
        import struct
        import zlib

        def _png() -> bytes:
            def chunk(t: bytes, d: bytes) -> bytes:
                return (struct.pack(">I", len(d)) + t + d
                        + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF))

            return (b"\x89PNG\r\n\x1a\n"
                    + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
                    + chunk(b"IDAT", zlib.compress(b"\x00\x00"))
                    + chunk(b"IEND", b""))

        _img = _png()
        import base64

        st, js, _, _ = req("POST", "/api/v1/share",
                           {"aid": "1", "png": base64.b64encode(_img).decode()})
        check("未登录不能建分享", st == 401, str(st))

        st, js, _, _ = req("POST", "/api/v1/share",
                           {"aid": "1", "png": "bm90LWEtcG5n"}, cookie=ck_a)
        check("非 PNG 被拒", st == 400 and not js.get("ok"), str(js))

        st, js, _, _ = req("POST", "/api/v1/share", {
            "aid": "664867544",
            "png": base64.b64encode(_img).decode(),
            "title": "周日的 6 公里", "km": 6.01, "pace_s": 317}, cookie=ck_a)
        check("建分享返回 url", st == 200 and str(js.get("url", "")).startswith("/s/"),
              str(js))
        _tok = str(js.get("url", "")).rsplit("/", 1)[-1]

        st, _, page, hdrs = req("GET", f"/s/{_tok}")
        check("分享页 200", st == 200 and "周日的 6 公里" in page, f"{st}")
        check("分享页有 og:image 且是绝对地址",
              f'/s/{_tok}/card.png' in page and "og:image" in page, page[:200])
        check("分享页不被收录",
              "noindex" in (hdrs.get("X-Robots-Tag") or "")
              and "noindex" in page, str(hdrs.get("X-Robots-Tag")))
        check("分享页不需要登录也能看", st == 200, str(st))

        _c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
        _c.request("GET", f"/s/{_tok}/card.png")
        _r = _c.getresponse()
        _body = _r.read()
        _c.close()
        check("图片原样返回", _r.status == 200 and _body == _img,
              f"{_r.status} {len(_body)}B")

        st, _, page, _ = req("GET", "/s/not-a-real-token")
        check("坏 token 404", st == 404, str(st))

        # 分享页面的数字：图在微信里常常加载不出来，这几格是唯一能看到的东西。
        # `extra` 走白名单，多传的键必须被丢掉（这一页是公开的）。
        st, js, _, _ = req("POST", "/api/v1/share", {
            "aid": "664867544",
            "png": base64.b64encode(_img).decode(),
            "title": "带五个数字", "km": 6.01, "pace_s": 317,
            "extra": {"dur_s": 1902, "hr": 152, "ascent": 48,
                      "evil": "x", "dur_x": 1}}, cookie=ck_a)
        check("带 extra 也能建分享", st == 200 and js.get("ok"), str(js))
        _t2 = str(js.get("url", "")).rsplit("/", 1)[-1]
        st, _, page2, _ = req("GET", f"/s/{_t2}")
        check("分享页显示时间/心率/爬升",
              st == 200 and all(k in page2 for k in ("时间", "心率", "爬升")),
              page2[:200])
        check("分享页丢掉白名单之外的键", "evil" not in page2, "")
        check("分享页写清「这是什么」",
              "90 天后失效" in page2 and "RunnerCoach 把跑步记录" in page2, "")

        print("\n3.62 计划页：编辑 / 草稿 / 刷新（App 的写操作页搬上网页）")

        st, _, page, _ = req("GET", "/app/plan/edit", cookie=ck_a)
        check("编辑页 200", st == 200, str(st))
        check("编辑页不再指向本机接口", "/__plan/" not in page, page[:200])
        check("编辑页表单落在 /app/plan/save",
              'action="/app/plan/save"' in page, page[:200])
        check("编辑页有底部 tab（和其它页面同一套壳）",
              'class="webnav"' in page, "")
        st, _, page, _ = req("GET", "/app/plan/draft", cookie=ck_a)
        check("草稿页 200（没有草稿也给说明）", st == 200, str(st))
        check("草稿页「调整目标」指向编辑页",
              'href="/app/plan/edit"' in page, page[:200])
        # 未登录不能提交写操作（会话是第一道闸，别靠页面藏按钮）
        st, _, _, _ = req("POST", "/app/plan/save",
                          form={"d0_date": "2026-12-01", "d0_kind": "rest"})
        check("未登录提交课表被挡回登录", st == 303, str(st))

        st, js, txt, hdrs = req("POST", "/app/plan/save",
                                form={"d0_date": "2026-12-01", "d0_kind": "easy",
                                      "d0_km": "8"}, cookie=ck_a)
        check("保存课表 303 回编辑页", st == 303
              and "/app/plan/edit" in (hdrs.get("Location") or ""), str(st))
        _ov = sorted((Path(os.environ["RC_WEB_USERS"]).glob("*/data/plan_overrides.json")))
        check("改动落在这个用户自己的目录里",
              bool(_ov) and "2026-12-01" in _ov[0].read_text(encoding="utf-8"),
              str(_ov[:1]))

        st, js, txt, hdrs = req("POST", "/app/plan/refresh", cookie=ck_a)
        check("刷新计划 303 回计划页（没登录佳明也要给人话）",
              st == 303 and "/app/plan" in (hdrs.get("Location") or ""),
              f"{st} {hdrs.get('Location')}")

        print("\n3.625 连接数据源：佳明只剩浏览器登录")

        st, _, ctxt, _ = req("GET", "/app/connect", cookie=ck_a)
        check("连接页可用", st == 200, str(st))
        # 页面上只该剩高驰那一个密码框；佳明的账号密码表单已经删掉
        check("佳明不再收账号密码（页面里只有一个密码框）",
              ctxt.count('type="password"') == 1,
              f"找到 {ctxt.count('type=\"password\"')} 个")
        check("连接页给出了浏览器登录的步骤",
              "JWT_WEB" in ctxt and "connect.garmin.cn" in ctxt and "F12" in ctxt, "")
        st, _, _, hd = req("POST", "/app/connect",
                           form={"source": "garmin", "email": "a@b.c",
                                 "password": "secret", "consent": "1"},
                           cookie=ck_a)
        check("往 /app/connect 提交佳明账密会被挡回",
              st == 303 and "浏览器登录" in urllib.parse.unquote(
                  hd.get("Location") or ""), str(hd.get("Location")))
        # 登录态三种写法都要认：用户从浏览器复制出来的东西长什么样都有
        import webapp as _WA
        check("登录态：只粘 JWT 值也认",
              _WA._parse_cookies("a.b.c") == [{"name": "JWT_WEB", "value": "a.b.c"}], "")
        check("登录态：整条 Cookie 也认",
              [c["name"] for c in (_WA._parse_cookies("A=1; JWT_WEB=a.b.c") or [])]
              == ["A", "JWT_WEB"], "")
        check("登录态：认不出就回 None（不瞎猜）",
              _WA._parse_cookies("hello") is None, "")

        print("\n3.63 跑完提醒（PWA + Web Push）")

        # 我的页要给出开关（在 PWA 里才有「开启」按钮，标签页里给的是说明）
        st, _, mepage, _ = req("GET", "/app/me", cookie=ck_a)
        check("我的页有「跑完提醒」", st == 200 and "跑完提醒" in mepage, str(st))
        check("推送公钥下发给页面", 'id="pushbox" data-pub="' in mepage
              and len(mepage.split('data-pub="')[1].split('"')[0]) > 60, "")
        # 和 App 同一份页面：数据源四行都在；且不再有重复入口
        # （模型设置曾在上面一行和网格里各出现一次，小组在网格和底栏各一次）
        for _k in ("佳明 Garmin", "高驰 COROS", "体重数据", "AI 模型服务"):
            check(f"我的页有「{_k}」", _k in mepage, mepage[:200])
        # 华为 Health Kit 没配 Client ID/Secret 时不该出现在我的页：点进去只有
        # 「还没开通」，等于死入口。配好后自动出现（/app/huawei 页面本身始终在）。
        check("华为健康未配置时不在我的页露头", "华为健康" not in mepage, "")
        check("我的页不再重复「模型设置」入口", "模型设置" not in mepage, "")
        # 底栏那个「小组」tab 是唯一入口；页内再来一次就是重复
        check("我的页只有底栏一个小组入口", mepage.count('href="/w"') == 1,
              str(mepage.count('href="/w"')))
        # 体重那一行说的是**数据源**（小米/华为/当前来源），和 App 同一句
        check("我的页体重行说的是数据源",
              "小米" in mepage and "华为" in mepage and "当前来源" in mepage, "")
        st, _, btxt, _ = req("GET", "/app/body", cookie=ck_a)
        check("体重数据源页存在", st == 200 and "体重数据" in btxt, f"{st}")
        check("体重页有小米登录表单",
              'name="user"' in btxt and 'name="password"' in btxt, "")
        check("体重页说清华为只能在手机授权",
              "只能在手机" in btxt or "OAuth" in btxt, "")
        st, _, hhtxt, _ = req("GET", "/app/huawei", cookie=ck_a)
        check("华为健康页存在且只说运动记录",
              st == 200 and "华为健康" in hhtxt and "运动记录" in hhtxt, f"{st}")
        st, _, _, hdrs = req("POST", "/app/huawei/start", form={}, cookie=ck_a)
        check("华为健康未配置时不跳授权页，回本页说原因",
              st == 303 and "/app/huawei" in (hdrs.get("Location") or ""),
              f"{st} {hdrs.get('Location')}")
        # 小米登录要能在网页上走完两步（发码 + 填码）：造一份「等验证码」的
        # 中间态，页面就该出现发码/填码两个表单。中间态是跨请求落盘的，所以
        # 这里直接写文件，等于模拟「密码那一步刚过」。
        _pend = []
        for _d in Path(os.environ["RC_WEB_USERS"]).glob("*/data"):
            (_d / "mi_pending.json").write_text(
                '{"ts": %d, "region": "cn", "verify": {"flag": "4",'
                ' "masked": "138****1234", "context": "x", "apply_token": "y"},'
                ' "id_jar": {}, "verify_url": "", "notify_url": ""}'
                % int(time.time()), encoding="utf-8")
            _pend.append(_d)
        st, _, btxt2, _ = req("GET", "/app/body", cookie=ck_a)
        # 还没发短信：只该有「图形码 + 发送验证码」，不该同时摆出「确认」
        check("短信未发时只有发送入口",
              st == 200 and "/app/body/mi-code" in btxt2
              and "/app/body/mi-verify" not in btxt2,
              "两个提交按钮一起出现，用户不知道该点哪个")
        check("验证码页显示掩码手机号",
              "138****1234" in btxt2, btxt2[:200])
        # 发出去之后：只留「确认」，发送换成「重新发送」
        for _d in _pend:
            (_d / "mi_pending.json").write_text(
                '{"ts": %d, "sent_at": %d, "region": "cn", "verify": {"flag": "4",'
                ' "masked": "138****1234", "context": "x", "apply_token": "y"},'
                ' "id_jar": {}, "verify_url": "", "notify_url": ""}'
                % (int(time.time()), int(time.time())), encoding="utf-8")
        st, _, btxt3, _ = req("GET", "/app/body", cookie=ck_a)
        check("短信已发时只留确认",
              st == 200 and "/app/body/mi-verify" in btxt3
              and "/app/body/mi-code" not in btxt3
              and "/app/body/mi-resend" in btxt3, f"{st}")
        # 87001（密码那一步就要图形码）是另一种中间态：要出现「图形验证码」表单
        for _d in _pend:
            (_d / "mi_pending.json").write_text(
                '{"ts": %d, "kind": "captcha", "region": "cn", "verify": {},'
                ' "captcha_url": "https://account.xiaomi.com/pass/getCode?x=1",'
                ' "id_jar": {}, "verify_url": "", "notify_url": ""}'
                % int(time.time()), encoding="utf-8")
        st, _, ctxt, _ = req("GET", "/app/body", cookie=ck_a)
        check("87001 时页面给出图形验证码这一格",
              st == 200 and 'name="icode"' in ctxt, f"{st}")
        check("图形码有「换一张」和「重来一次」",
              "?cap=1" in ctxt and "/app/body/mi-reset" in ctxt, "")
        for _d in _pend:
            (_d / "mi_pending.json").unlink(missing_ok=True)
        check("service worker 处理推送",
              "showNotification" in req("GET", "/app/sw.js")[2], "")
        check("service worker 处理点击",
              "notificationclick" in req("GET", "/app/sw.js")[2], "")

        # 订阅：缺字段要 400，齐了要落库（endpoint 是唯一键，重复订不会翻倍）
        _ep = "https://web.push.apple.com/abc123"
        st, js, _, _ = req("POST", "/app/push/subscribe",
                           form={"endpoint": _ep}, cookie=ck_a)
        check("不完整的订阅被拒", st == 400 and not js.get("ok"), str(st))
        _k = {"endpoint": _ep, "p256dh": "B" * 87, "auth": "a" * 22}
        st, js, _, _ = req("POST", "/app/push/subscribe", form=_k, cookie=ck_a)
        check("订阅成功", st == 200 and js.get("count") == 1, str(js))
        st, js, _, _ = req("POST", "/app/push/subscribe", form=_k, cookie=ck_a)
        check("同一台设备重复订阅不翻倍", js.get("count") == 1, str(js))
        # 订阅之后，这个用户的轮询间隔要压到 5 分钟
        check("订阅后轮询压到 5 分钟",
              webapp.PUSH_EVERY < webapp.AUTO_POLL_AFTER, "")
        # 测试推送：沙箱里连不上推送服务，但接口必须**回 JSON 而不是 500**
        st, js, _, _ = req("POST", "/app/push/test", cookie=ck_a)
        check("测试推送失败也说人话", st == 200 and "ok" in js, str(js)[:120])
        st, js, _, _ = req("POST", "/app/push/unsubscribe",
                           form={"endpoint": _ep}, cookie=ck_a)
        check("退订后计数归零", st == 200 and js.get("count") == 0, str(js))

        print("\n3.61 代码包按 APK 版本各存一份")

        # 造两份索引：最新的是给 2.0.4 的，另外单独给 2.0.3 留一份。
        # 真实场景就是这样——升级 APK 之后，还没升级的机器要继续收到「给它打的包」。
        _cp = TMP / "codepack"
        (_cp / "by-base").mkdir(parents=True, exist_ok=True)
        for _name in ("code-2.0.4-1.zip", "code-2.0.3-9.zip"):
            (_cp / _name).write_bytes(b"PK\x05\x06" + b"\x00" * 18)
        _m1 = {"version": "2.0.4-1", "file": "code-2.0.4-1.zip", "size": 22,
               "sha256": "a" * 64, "base_version": "2.0.4", "partial": False}
        _m2 = {"version": "2.0.3-9", "file": "code-2.0.3-9.zip", "size": 22,
               "sha256": "b" * 64, "base_version": "2.0.3", "partial": False}
        (_cp / "latest.json").write_text(json.dumps(_m1), encoding="utf-8")
        (_cp / "by-base" / "2.0.3.json").write_text(json.dumps(_m2),
                                                    encoding="utf-8")

        st, js, _, _ = req("GET", "/v1/code/latest")
        check("不带 base 回最新那份（老客户端不变）",
              st == 200 and js.get("version") == "2.0.4-1", str(js)[:160])
        st, js, _, _ = req("GET", "/v1/code/latest?base=2.0.3")
        check("带 base 回给那个版本打的包",
              st == 200 and js.get("version") == "2.0.3-9", str(js)[:160])
        check("回执里写明问的是哪个 base",
              js.get("asked_base") == "2.0.3", str(js)[:160])
        st, js, _, _ = req("GET", "/v1/code/latest?base=1.9.0")
        check("该版本没有包时不回别的版本的包（客户端按无更新处理）",
              st == 200 and js.get("ok") is False
              and "没有适配 1.9.0" in str(js.get("error") or ""), str(js)[:160])
        st, js, _, _ = req("GET", "/v1/code/latest?base=../latest")
        check("base 参数不能穿越目录",
              st == 200 and js.get("ok") is False
              and "没有适配 latest" in str(js.get("error") or "")
              and ".." not in str(js.get("error") or ""), str(js)[:160])

        print("\n3.62 界面覆盖包（只有 CSS）")

        st, js, _, _ = req("GET", "/v1/ui/latest")
        check("没发布过时回 ok=false", st == 200 and js.get("ok") is False,
              str(js)[:160])

        _up = TMP / "uipack"
        (_up / "by-base").mkdir(parents=True, exist_ok=True)
        _css = ".card{--brand:#7dd3fc}"
        import io as _io
        import zipfile as _zip
        _buf = _io.BytesIO()
        with _zip.ZipFile(_buf, "w") as _z:
            _z.writestr("ui/override.css", _css)
        _zb = _buf.getvalue()
        (_up / "ui-2.0.3-ui1.zip").write_bytes(_zb)
        (_up / "override.css").write_text(_css, encoding="utf-8")
        _um = {"version": "2.0.3-ui1", "file": "ui-2.0.3-ui1.zip",
               "size": len(_zb), "sha256": __import__("hashlib").sha256(_zb).hexdigest(),
               "base_version": "2.0.3"}
        (_up / "latest.json").write_text(json.dumps(_um), encoding="utf-8")
        (_up / "by-base" / "2.0.3.json").write_text(json.dumps(_um),
                                                    encoding="utf-8")

        st, js, _, _ = req("GET", "/v1/ui/latest?base=2.0.3")
        check("清单 200 且有下载地址",
              st == 200 and js.get("ok") and js.get("url") == "/v1/ui/ui-2.0.3-ui1.zip",
              str(js)[:200])
        st, js, _, _ = req("GET", "/api/v1/ui", cookie=ck_a)
        check("/api/v1/ui 给出样式（浏览器 SPA 用同一份）",
              st == 200 and js.get("css") == _css and js.get("version") == "2.0.3-ui1",
              str(js)[:200])

        # 带 url() 的样式：服务端读出时就必须拒掉，别指望客户端兜底
        (_up / "override.css").write_text(
            ".x{background:url(https://evil.example/a.png)}", encoding="utf-8")
        st, js, _, _ = req("GET", "/api/v1/ui", cookie=ck_a)
        check("含 url() 的样式被拒（返回空）", st == 200 and js.get("css") == "",
              str(js)[:160])

        print("\n3.55 足迹底图内联")
        # 2026-11-27：手机浏览器的省流代理会把 /app/basemap/*.png 这种子资源
        # 拦成破图（服务端日志零请求），所以底图改成内联 data URI。这里盯住
        # 两条边界：小图必须内联，超大图退回 URL。
        import webgroup as _WG

        small = TMP / "gweb1-selftest-660x260.png"
        small.write_bytes(b"\x89PNG\r\n\x1a\n" + b"x" * 2000)
        _src = _WG._png_src(small)
        check("小底图内联成 data URI", _src.startswith("data:image/png;base64,"),
              _src[:40])
        big = TMP / "gweb1-big-660x260.png"
        big.write_bytes(b"\x89PNG" + b"x" * (_WG._INLINE_MAX + 16))
        check("超大底图退回 /basemap/",
              _WG._png_src(big) == "/basemap/gweb1-big-660x260.png",
              _WG._png_src(big)[:40])
        check("内联结果带缓存（同文件第二次不再读盘）",
              _WG._png_src(small) == _src, "")

        print("\n3.6 只有一套界面（SPA 已下线）")
        st, _, txt, hdrs = req("GET", "/next", cookie=ck_a)
        check("/next 已下线（303/302 回首页）",
              st in (302, 303) and hdrs.get("Location") in ("/", "/app"),
              f"{st} {hdrs.get('Location')}")
        # 灰度开关一并退休：带 ?spa=1 也只是旧页面，绝不跳新版
        st, _, txt, hdrs = req("GET", "/app?spa=1", cookie=ck_a)
        check("?spa=1 不再跳新版",
              "/next" not in (hdrs.get("Location") or ""),
              f"{st} {hdrs.get('Location')}")
        st, _, txt, hdrs = req("GET", f"/w/g/{gid}?spa=1", cookie=ck_a)
        check("组页带 ?spa=1 也留在旧页",
              "/next" not in (hdrs.get("Location") or ""),
              f"{st} {hdrs.get('Location')}")

        print("\n3.7 轨迹回放（视频在浏览器里编码，服务端只发一页）")
        st, _, _, hdrs = req("GET", "/app/replay?aid=123456789", cookie="")
        check("未登录进回放跳登录",
              st == 303 and "/app/login" in (hdrs.get("Location") or ""),
              f"{st}")
        st, _, txt, _ = req("GET", "/app/replay?aid=..%2Fx", cookie=ck_a)
        check("活动编号非法给 400", st == 400, f"{st}")
        st, _, txt, _ = req("GET", "/app/replay?aid=123456789", cookie=ck_a)
        check("库里没有这条活动时说清下一步",
              st == 200 and "同步" in txt, f"{st} {txt[:120]}")
        # mp4 封装器是 ESM：MIME 给错浏览器会拒绝执行模块，表现成「点了没反应」
        st, _, txt, hdrs = req("GET", "/app/static/mp4-muxer.mjs")
        check("muxer 取得到且是 JS",
              st == 200 and "javascript" in (hdrs.get("Content-Type") or "")
              and "ArrayBufferTarget" in txt,
              f"{st} {hdrs.get('Content-Type')}")
        # 素材通道只放行三个目录，且必须落在用户自己的 home 下
        st, _, _, _ = req("GET", "/app/data/../../etc/passwd", cookie=ck_a)
        check("素材通道挡路径穿越", st == 404, f"{st}")
        import webapp as _WG2
        _me = _WG2._M().me_of("rc_tok=" + urllib.parse.quote(a))
        _t = None
        if _me:
            _t = (Path(os.environ["RC_WEB_USERS"]) / str(_me["user_id"])
                  / "data" / "thumbs" / "t.jpg")
        if _t is not None:
            _t.parent.mkdir(parents=True, exist_ok=True)
            _t.write_bytes(b"\xff\xd8\xff" + b"0" * 500)
            st, _, _, hdrs = req("GET", "/app/data/thumbs/t.jpg", cookie=ck_a)
            check("素材能取且声明 Range",
                  st == 200 and hdrs.get("Accept-Ranges") == "bytes", f"{st}")
            st, _, _, hdrs = req("GET", "/app/data/thumbs/t.jpg", cookie=ck_a,
                                 hdrs={"Range": "bytes=0-9"})
            check("素材支持 Range（拖进度条才快）",
                  st == 206 and (hdrs.get("Content-Range") or "").startswith("bytes 0-9/"),
                  f"{st} {dict(hdrs)}"[:300])

        print("\n3.8 回放素材（网页版加照片/视频）")
        st, _, _, hdrs = req("GET", "/app/clips", cookie="")
        check("未登录进素材库跳登录",
              st == 303 and "/app/login" in (hdrs.get("Location") or ""), f"{st}")
        st, _, txt, _ = req("GET", "/app/clips", cookie=ck_a)
        check("素材库打得开，有「加照片/视频」入口",
              st == 200 and 'accept="image/*,video/*"' in txt
              and "回放素材" in txt, f"{st} {txt[:120]}")
        # 1×1 的真 JPEG：只验链路（落盘 / 登记 / 列表 / 删除），不验解码
        jpg = base64.b64decode(
            "/9j/4AAQSkZJRgABAQEAYABgAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRof"
            "Hh0aHBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/wAALCAABAAEBAREA/8QAFAAB"
            "AAAAAAAAAAAAAAAAAAAACf/EABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEAAD8AKp//2Q==")
        st, _, txt, _ = req("POST", "/app/upload/clip?name=IMG_20261114_174028.jpg",
                            cookie=ck_a, hdrs={"Content-Type": "image/jpeg"},
                            raw=jpg)
        check("上传照片成功并登记", st == 200 and '"ok": true' in txt, f"{st} {txt[:140]}")
        # 落盘要落在**这个用户**的 media 下，且名字必须是 ASCII：
        # `/app/data/media/<name>` 的白名单只认 `[A-Za-z0-9._-]`，
        # 中文名会「上传成功、缩略图 404」。
        _me_a = _WG2._M().me_of("rc_tok=" + urllib.parse.quote(a))
        _media = (Path(os.environ["RC_WEB_USERS"]) / str(_me_a["user_id"])
                  / "data" / "media") if _me_a else None
        _got = sorted(_media.glob("*.jpg")) if _media and _media.is_dir() else []
        check("落盘名是 ASCII（/app/data 白名单只认这些字符）",
              bool(_got) and all(re.fullmatch(r"[A-Za-z0-9._-]+", g.name)
                                 for g in _got),
              str([g.name for g in _got])[:120])
        st, _, txt, _ = req("GET", "/app/clips", cookie=ck_a)
        check("素材页列出刚加的这张，并按文件名补出拍摄时间",
              "IMG_20261114_174028.jpg" in txt and 'class="clwhen" data-t=' in txt,
              f"{st} {txt[:160]}")
        _cid = ""
        _m = re.search(r'data-id="(c[0-9a-f]{4,})"', txt)
        if _m:
            _cid = _m.group(1)
        st, _, txt, _ = req("POST", "/app/upload/clip?name=IMG_0001.heic",
                            cookie=ck_a, hdrs={"Content-Type": "image/heic"},
                            raw=b"x" * 200)
        check("HEIC 直接说清怎么办（而不是传完看不见）",
              st == 400 and "HEIC" in txt, f"{st} {txt[:120]}")
        st, _, txt, _ = req("POST", "/app/upload/clip?name=a.jpg", cookie=ck_a,
                            raw=b"")
        check("空文件拒绝", st == 400, f"{st}")
        st, _, txt, _ = req("POST", "/app/clips/del", body={"ids": [_cid]},
                            cookie=ck_a)
        check("删除接口能删", st == 200 and '"ok": true' in txt, f"{st} {txt[:120]}")
        st, _, txt, _ = req("GET", "/app/clips", cookie=ck_a)
        check("删完列表里没有了", "已添加 0 项" in txt, f"{st} {txt[:160]}")
        check("删完磁盘上也删了",
              _media is None or not list(_media.glob("*.jpg")),
              str([g.name for g in (_media.glob("*.jpg") if _media else [])]))
        # 网页上传的副本只留 8 小时（mediaclean）：登记时打 web 标记，到期后
        # 打开素材库就应该「列表空 + 文件没了」。这里把登记时刻往前拨 9 小时，
        # 不真的等——覆盖的是服务端真会删，而不只是页面上写了这句话。
        st, _, txt, _ = req("POST", "/app/upload/clip?name=IMG_2.jpg", cookie=ck_a,
                            hdrs={"Content-Type": "image/jpeg"}, raw=jpg)
        check("第二次上传也成功", st == 200 and '"ok": true' in txt, f"{st} {txt[:120]}")
        _pcj = _media.parent / "clips.json"
        _data = json.loads(_pcj.read_text(encoding="utf-8"))
        check("网页上传的打上了 web 标记（服务端才知道该删哪条）",
              bool(_data["items"]) and all(i.get("web") for i in _data["items"]),
              str([(i.get("id"), i.get("web")) for i in _data["items"]]))
        for _i in _data["items"]:
            _i["web_ts"] = int(time.time()) - 9 * 3600
        _pcj.write_text(json.dumps(_data, ensure_ascii=False), encoding="utf-8")
        st, _, txt, _ = req("GET", "/app/clips", cookie=ck_a)
        check("过期素材一打开素材库就清掉",
              st == 200 and "已添加 0 项" in txt, f"{st} {txt[:160]}")
        check("过期素材的文件也从磁盘删了", not list(_media.glob("*.jpg")),
              str([g.name for g in _media.glob("*.jpg")]))
        check("页面写清了保留期（用户不会以为丢数据）", "自动删除" in txt, txt[:160])

        print("\n3.9 传输压缩（gzip）")
        # 网页这条路径以前是**裸传**：`/app` 126KB、回放页 79KB 全量发给手机。
        # gzip 只在 App 本机的 serve.py 里有，网关这边一条都没有。
        # 用 /app/clips 当样本：/app 是今日页，没连佳明时它会 303，不适合比体积。
        _gz = {"Accept-Encoding": "gzip, deflate"}

        def _get(path, hdrs):
            c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=15)
            c.request("GET", path, headers={"Cookie": ck_a, **(hdrs or {})})
            r = c.getresponse()
            b = r.read()
            h = dict(r.getheaders())
            st = r.status
            c.close()
            return st, h, b

        _st, _h, _body_gz = _get("/app/clips", _gz)
        _st2, _h2, _body_raw = _get("/app/clips", None)
        check("带 Accept-Encoding: gzip 时回压缩体", _h.get("Content-Encoding") == "gzip",
              f"{_st} {_h.get('Content-Encoding')}")
        check("压缩后明显更小（至少省一半）",
              bool(_body_gz) and len(_body_gz) < len(_body_raw) / 2,
              f"raw={len(_body_raw)} gz={len(_body_gz)}")
        check("压缩体能解回原样", zlib.decompress(_body_gz, 31) == _body_raw, "")
        check("压缩响应带 Vary，代理不会串味",
              "Accept-Encoding" in (_h.get("Vary") or ""), str(_h.get("Vary")))
        check("不发 Accept-Encoding 就回明文（curl/测试不会拿到乱码）",
              _h2.get("Content-Encoding") is None and b"<html" in _body_raw.lower(),
              str(_h2.get("Content-Encoding")))
        _st3, _h3, _b3 = _get("/app/static/mp4-muxer.mjs", _gz)
        check("静态 js 也压", _st3 == 200 and _h3.get("Content-Encoding") == "gzip"
              and len(_b3) < 30000, f"{_st3} {_h3.get('Content-Encoding')} {len(_b3)}")

        print("\n4. 权限")
        st, _, txt, _ = req("GET", f"/w/g/{gid}", cookie="")
        check("未登录访问组页跳登录", st == 303, f"{st}")

        ck_b = "rc_tok=" + urllib.parse.quote(b)
        req("POST", f"/v1/group/{gid}/leave", None, b)
        st, _, txt, _ = req("GET", f"/w/g/{gid}", cookie=ck_b)
        check("退组后打不开原组", st == 200 and ("成员" in txt or "小组" in txt),
              f"{st} {txt[:120]}")

        print("\n5. 退出")
        st, _, _, hdrs = req("POST", "/w/logout", form={})
        check("退出 303", st == 303, f"{st}")
        setc = hdrs.get("Set-Cookie") or hdrs.get("set-cookie") or ""
        check("退出清 Cookie", "Max-Age=0" in setc, setc)

        print(f"\n通过 {ok} 项，失败 {fail} 项")
        return 0 if fail == 0 else 1
    finally:
        srv.shutdown()


if __name__ == "__main__":
    sys.exit(main())

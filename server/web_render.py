# -*- coding: utf-8 -*-
"""网页版渲染子进程：一个进程只服务一个用户。

为什么用子进程
--------------
`garmin_cn.appapi` 把 `HOME` / `DB` 做成模块级常量，一个进程只能指一个
`GARMIN_HOME`。网页版是多用户的，直接 import 会串数据。这里让父进程
（app.py）带 `GARMIN_HOME=/opt/runnercoach/users/<uid>` 起一个短命子进程，
渲染完就退出：简单、天然隔离，几十个用户够用。

用法（只由 webapp.py 调用）：
    GARMIN_HOME=... python3 web_render.py today '{}'
    GARMIN_HOME=... python3 web_render.py history '{"mode":["month"]}'
    GARMIN_HOME=... python3 web_render.py view '{"date":["2026-11-23"]}'
"""
from __future__ import annotations

import json
import sys


def main() -> int:
    kind = sys.argv[1] if len(sys.argv) > 1 else "today"
    try:
        qs = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
    except ValueError:
        qs = {}

    from garmin_cn import history, ui

    if kind == "today":
        html = ui.home_page()
    elif kind == "profile":
        # 画像与记忆：和 App 同一份（ui.profile_page），表单动作由 webapp 换到 /app
        html = ui.profile_page()
    elif kind == "weekreview":
        # 周复盘：和 App 同一份（weekreview.render），读用户自己的 decision_log / 画像
        from garmin_cn import weekreview

        html = weekreview.render()
    elif kind == "history":
        html = history.history_page(qs)
    elif kind == "view":
        html = history.view_page(qs)
    elif kind == "compare":
        # 同类训练对比：和 App 同一份（compare.compare_page，纯服务端渲染 + inline SVG）。
        from garmin_cn import compare

        html = compare.compare_page(qs)
    elif kind == "ability_share":
        # 能力画像一屏分享图（1080×1920）：和 App 同一份 abilityshare.build_html。
        from garmin_cn import abilityshare, assess as _AS

        try:
            html = abilityshare.build_html(_AS.cached())
        except Exception as e:      # noqa: BLE001 - 子进程只回正文，不抛栈
            html = ("<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
                    "<meta name='viewport' content='width=1080'></head>"
                    f"<body><p style='padding:40px;font-size:20px'>生成能力分享图失败：{e}</p>"
                    "</body></html>")
    elif kind == "monthly":
        # 月度回顾画报：和 App 同一份 build_html。这里直接返回整页 HTML
        # （自带 <html>），不落盘——服务器上没有 WebView 去截它，
        # 网页版就是「打开 → 截图 / 长按保存」。
        from garmin_cn import appapi, monthly

        month = str((qs.get("month") or [""])[0]) or None
        # 和 App 一条路：缺明细的那几天先补一次（网页版用的是这个用户自己的
        # 会话，抓不到就退回鞋印，不会卡住整页）
        try:
            appapi._top_up_details(month or appapi._shift_month(
                __import__("datetime").date.today().strftime("%Y-%m"), -1))
        except Exception:      # noqa: BLE001
            pass
        data = appapi.monthly_data(month)
        if not data.get("ok"):
            html = ui.page("MONTHLY · 月度回顾", "打不开这个月",
                           "这个月还没同步到数据，或月份格式不对。",
                           '<div class="empty">换一个月份再试。</div>')
        else:
            html = monthly.build_html(appapi.attach_ability(data, "month"))
    elif kind == "weekly":
        # 周报画报：和 App 同一份 build_html，整页返回（自带 <html>）。
        from garmin_cn import appapi, weekly

        day = str((qs.get("d") or [""])[0]) or None
        data = appapi.week_data(day)
        if not data.get("ok"):
            html = ui.page("WEEKLY · 周度回顾", "打不开这一周",
                           "这一周还没同步到数据。",
                           '<div class="empty">换一周再试。</div>')
        else:
            html = weekly.build_html(appapi.attach_ability(data, "week"))
    elif kind == "plan":
        # web=True：快照过期时把「刷新计划」渲染成表单（网页没有原生桥）
        html = ui.plan_page(qs, web=True)
    elif kind == "account":
        # 账号：和 App 同一份（groupui.account_page）。web=True 时不渲染发码
        # 表单——网页有统一登录页 `/app/login`，这里再摆一套就是两个入口；
        # 账号现状由 acct_state 传（App 读本机 account.json，网页读 users 表）。
        from garmin_cn import groupui

        html = groupui.account_page("", web=True,
                                    acct=qs.get("acct_state") or {},
                                    from_=str((qs.get("from") or [""])[0]))
    elif kind == "training":
        # 导入训练到高驰：和 App 同一份（trainingui.render），web=True 只把
        # 「授权」换成「生成链接 + 粘贴回调」——高驰回调钉在 127.0.0.1:53682，
        # 服务器上点开等于永远收不到 code。
        from garmin_cn import trainingui

        html = trainingui.render(qs, web=True)
    elif kind == "privacy":
        # 隐私说明：和 App 同一份渲染（`ui.privacy_page`），正文换网页那一组
        # ——App 的承诺是「不收集、无账号体系」，网页版有账号也有服务器。
        html = ui.privacy_page(web=True)
    elif kind == "help":
        # 帮助页：和 App 同一份（`guide.help_page`）。这条路径以前网页版没有，
        # 页内引导里「怎么算的 ›」指过来直接 404，于是那个入口被摘掉了；
        # 现在补回来 —— 引导的终点不该只存在于手机上。
        from garmin_cn import guide

        guide.record("help_view")
        html = guide.help_page()
    elif kind == "theme":
        # 皮肤选择：和 App 同一份（`ui.theme_page`）。写操作在 webapp 里换成
        # `/app/theme`（App 那张表单打的是 `/__theme`，只认本机回环）。
        html = ui.theme_page((qs.get("msg") or [""])[0])
    elif kind == "posture":
        # 力量（体态评估）：和 App 同一份（postureui.render）。
        from garmin_cn import postureui

        html = postureui.render(web=True)
    elif kind == "hwhealth":
        # 华为健康：官方 Health Kit，只同步运动记录。
        from garmin_cn import hwhealthui

        html = hwhealthui.render(qs, web=True)
    elif kind == "route":
        # 路线规划：规划在常驻进程里算，这一页只画。web=True 只影响文案与
        # 表单落点（`?gpx=` 下载在两侧分别是 `/app/route` 与 `/route`）。
        from garmin_cn import routeui

        html = routeui.render(qs, web=True)
    elif kind == "route_import":
        # 导入 GPX 补路网：纯表单页，真正的合并落在规划进程里（`act=import`）。
        from garmin_cn import routeui

        html = routeui.import_page(msg=(qs.get("msg") or [""])[0])
    elif kind == "year":
        # 年报（网页版）：和 App 同一份 yearui.render（12 屏故事），自带 <html>。
        # 解锁口径直接走 yearui.status（12/20 预览、1/1 完整）；`all=1` 网格预览。
        import datetime as _dt

        from garmin_cn import appapi as _A
        from garmin_cn import yearui
        from garmin_cn.store import Store

        try:
            _yr = int((qs.get("year") or [str(_dt.date.today().year)])[0])
        except ValueError:
            _yr = _dt.date.today().year
        _force = (qs.get("force") or [""])[0] == "1"
        _all = (qs.get("all") or [""])[0] == "1"
        html = yearui.render(Store(_A.DB), _yr, force=_force, all_screens=_all)
    elif kind == "year_poster":
        # 年度总成绩单一图流（网页版）：1080×1920 静态海报 HTML，自带 <html>。
        # 和 App 的 /year/poster.png 同一份 yearcard.html，用户长按/截图保存。
        import datetime as _dt

        from garmin_cn import appapi as _A
        from garmin_cn import yearcard
        from garmin_cn.store import Store

        try:
            _yr = int((qs.get("year") or [str(_dt.date.today().year)])[0])
        except ValueError:
            _yr = _dt.date.today().year
        from garmin_cn import yearui as _YU
        if _YU.status(_yr) == "closed":
            html = ("<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
                    f"<title>{_yr} 年度总成绩单</title></head>"
                    f"<body><p style='padding:40px;font-size:20px'>{_yr} 年报已于 "
                    "1 月 20 日收官，不再生成一图流。</p></body></html>")
        else:
            try:
                html = yearcard.html(Store(_A.DB), _yr)
            except Exception as e:      # noqa: BLE001 - 子进程只回正文，不抛栈
                html = ("<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
                        f"<title>{_yr} 年度总成绩单</title></head>"
                        f"<body><p style='padding:40px;font-size:20px'>这张图暂时打不开：{e}</p>"
                        "</body></html>")
    elif kind == "race_poster":
        # 赛事分析一图流（网页版）：1080×1920 静态海报，长按/截图保存。
        from garmin_cn import appapi as _A
        from garmin_cn import racereport
        from garmin_cn.store import Store

        _slug = (qs.get("slug") or [""])[0]
        try:
            html = racereport.html(Store(_A.DB), _slug)
        except Exception as e:      # noqa: BLE001 - 子进程只回正文，不抛栈
            html = ("<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
                    "<title>赛事分析一图流</title></head>"
                    f"<body><p style='padding:40px;font-size:20px'>这张图暂时打不开：{e}</p>"
                    "</body></html>")
    elif kind == "runner":
        # 我的跑者（网页版）：和 App 同一份 runnerui.page，表单/JS 都打 /app/runner。
        from garmin_cn import runnerui

        html = runnerui.page(web=True, msg=(qs.get("msg") or [""])[0])
    elif kind == "year_share":
        # 单屏分享卡（网页版）：返回静态 1080×1350 HTML，用户自己截图保存。
        import datetime as _dt

        from garmin_cn import appapi as _A
        from garmin_cn import yearui
        from garmin_cn.store import Store

        try:
            _idx = int((qs.get("idx") or ["0"])[0])
        except ValueError:
            _idx = 0
        _idx = max(0, min(11, _idx))
        try:
            _yr = int((qs.get("year") or [str(_dt.date.today().year)])[0])
        except ValueError:
            _yr = _dt.date.today().year
        try:
            html = yearui.share_html(Store(_A.DB), _yr, _idx)
        except Exception as e:      # noqa: BLE001 - 子进程只回正文，不抛栈
            html = ("<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
                    f"<title>{_yr} 年报 · {_idx}</title></head>"
                    f"<body><p style='padding:40px;font-size:20px'>这一屏暂时打不开：{e}</p>"
                    "</body></html>")
    elif kind == "me-web":
        # 「我的」页：和 App 同一份 `ui.me_page(web=True)`。网页做不了的那些
        # 本机动作（导出长图、导入文件、日历、账号卡片）不出现，能落地的改成
        # /app 的 href；网页独有的（立即同步、跑完提醒、退出）也在这一份里。
        # `grow` 由 webapp 的 `_me_page` 算好传进来：小组列表在服务器库里
        # （groups.db），渲染子进程不该再去连一次库；这里只负责摆到页面上。
        html = ui.me_page(web=True, group_row=(qs.get("grow") or [""])[0])
    elif kind == "ai-page":
        # 教练页：**和 App 同一份**（`aiui.render`），页面自己用 fetch 打
        # `/api/v1/ai*` 与 `/ai/<action>`；那两套路径在网页版都由
        # `server/api`、`webapp` 转发到同一个 `native`。以前网页版是另写一页
        # 聊天界面，于是「教练」tab 两边完全不同。
        from garmin_cn import aiui

        html = aiui.render()
    elif kind in ("plan-edit", "plan-draft"):
        # 编辑 / 草稿页在 App 里是「仅回环 + 页面令牌」的写操作页；网页版靠
        # 会话鉴权（`webapp._me`），所以令牌传空串——两边的写动作走同一个
        # `server/web_plan.py` 子进程，校验在哪一层不改变业务口径。
        msg = (qs.get("msg") or [""])[0]
        html = (ui.plan_draft_page("", msg) if kind == "plan-draft"
                else ui.plan_edit_page("", msg))
    elif kind == "event":
        # web=True：附件上传/改名、GPX、规程截图 OCR 都不渲染（走 raw 通道，
        # 网页端还没有），改成一句「请在手机上添加」。
        from garmin_cn import eventui

        html = eventui.render_page(qs, web=True)
    elif kind == "event-doc":
        # 附件预览：图片直接显示、文本原样排版、PDF 给「在新窗口打开」。
        # `web=True` 只换附件地址与那个按钮（网页没有 `openUrl:` 原生桥）。
        from garmin_cn import eventui

        html = eventui.render_doc_page(qs, web=True)
    elif kind == "sports":
        # 运动设置：心率区间 / FTP。表单提交到 /app/sports，由 webapp 转成
        # sports.save_settings()，不经过 App 的 /__sports（那条只认本机）。
        html = ui.sports_page("", (qs.get("msg") or [""])[0])
    elif kind == "nap":
        # 补录小睡：表单提交到 /app/nap/add（`_webify` 会把 action 改写过去）。
        html = ui.nap_page(qs, back="/app")
    elif kind == "garmin-api":
        # 佳明官方 API 配置页：网页版（iPhone 没有 App）唯一的接入口。
        # 同一份渲染函数，`web=True` 只换表单地址和几句文案。
        from garmin_cn import garminapiui

        html = garminapiui.render(qs, web=True)
    elif kind == "replay":
        # 轨迹回放：和 App **同一份播放器**（`motion.build_html`），差别只在
        # 编码器放哪——App 交给原生 MediaCodec（页面逐帧 POST 到 `/__frame`），
        # 网页版交给浏览器自带的 WebCodecs（见 `motion.web_player` 的内联脚本）。
        # 服务端只生成这一页 HTML，**一帧都不渲染、一秒视频都不编码**。
        from pathlib import Path

        from garmin_cn import appapi, motion

        # 先清一遍过期素材（网页上传的只留 8 小时，见 `mediaclean.py`）。
        # 素材库列表也清，但「传完直接开回放、根本不进列表」的人不会经过那里，
        # 不清就会出现「列表里已经没了、回放里还在」。失败不影响渲染。
        try:
            import mediaclean as MC

            MC.purge(appapi.HOME)
        except Exception:        # noqa: BLE001
            pass

        aid = str((qs.get("aid") or [""])[0] or "").strip()
        if not aid:
            raise SystemExit("replay: 缺少 aid")
        try:
            fps = int((qs.get("fps") or ["30"])[0] or 30)
            dur = int((qs.get("dur") or ["30"])[0] or 30)
        except (TypeError, ValueError):
            fps, dur = 30, 30
        res = appapi.motion_html(aid, fps=fps, duration=dur)
        if not res.get("ok"):
            raise SystemExit("replay: " + str(res.get("error") or "未知错误"))
        html = Path(str(res["html"])).read_text(encoding="utf-8")
        html = motion.web_player(
            html,
            back=str((qs.get("back") or ["/app"])[0] or "/app"),
            # 「＋ 素材」的落点：加完照片/视频回到这一页（页面服务端渲染，
            # 回来时自然带上新素材，不用前端自己重排时间轴）。
            clips=str((qs.get("clips") or [""])[0] or ""))
    elif kind == "overlay":
        # 视频数据面板：整页自己算（不经过 appapi），因为要同时读
        # activities / activity_detail / clips.json 三份，走子进程各读一遍更省事。
        from garmin_cn import overlay as OV

        aid = str((qs.get("aid") or [""])[0] or "").strip()
        if not aid:
            raise SystemExit("overlay: 缺少 aid")
        html = OV.page(aid, clip_id=str((qs.get("clip") or [""])[0] or ""),
                       back=str((qs.get("back") or ["/app"])[0] or "/app"),
                       web=True)
    elif kind == "act":
        # 单次活动图：act_card_html 会把成品写进 output/，这里把内容读出来。
        # 网页版没有原生桥，`data-aid` 的点击由 webapp 注入的 JS 接住，
        # 转到 /app/act 来渲染这一页。
        from garmin_cn import appapi

        aid = str((qs.get("aid") or [""])[0] or "")
        if not aid:
            raise SystemExit("act: 缺少 aid")
        res = appapi.act_card_html(
            aid, privacy=str((qs.get("privacy") or ["none"])[0] or "none"))
        if not res.get("ok"):
            raise SystemExit("act: " + str(res.get("error") or "未知错误"))
        from pathlib import Path

        html = Path(str(res["html"])).read_text(encoding="utf-8")
    else:
        raise SystemExit(f"unknown page: {kind}")

    # 网页版不要首页的自动同步：它打的是本机 `/__sync/today`，服务端没这条路由。
    # 同步由「我的 → 立即同步」按钮触发，走服务端队列。
    try:
        from garmin_cn.ui import _AUTO_SYNC_JS

        html = html.replace(_AUTO_SYNC_JS, "")
    except Exception:      # noqa: BLE001 - 私有常量改名了也不该让页面挂掉
        pass

    # 网页渲染子进程的出口统一翻一次：monthly / weekly / act / overlay 这些
    # 直接返回整页 HTML 的路径不经过 `ui.page()`，在这里兜住。
    try:
        from garmin_cn import i18n as I18N

        if I18N.is_en():
            if "__rcI18n" not in html:
                html = html.replace("</body>", I18N.client_js() + "</body>", 1)
            html = I18N.localize_html(html)
    except Exception:      # noqa: BLE001 - 翻译层坏了不能挡住页面
        pass

    sys.stdout.write(html)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

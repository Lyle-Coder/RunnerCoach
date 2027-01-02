# -*- coding: utf-8 -*-
"""手机看板服务：把 output/ 只读地挂到局域网上，手机浏览器直接看。

为什么需要这一层
----------------
看板本身就是自包含 HTML，问题只在于"怎么递到手机上"：微信传文件要手动找路径、
数据线要驱动、放到网盘又等于把健康数据交给第三方。同一 WiFi 下起一个只读服务，
手机打开一串地址就能看——iPhone 也不用装任何东西。

三条硬规则
----------
1. **局域网只读**：只读页面与产物；设置及高驰训练写入仅供本机、需页面令牌。
2. **默认只听 127.0.0.1**：本机看不需要暴露端口；`--lan` 才绑 0.0.0.0。
3. **绑 0.0.0.0 必须有访问码**：output/ 里是健康数据、体重、轨迹。
   同一 WiFi 不等于可信网络（宿舍、共享办公、咖啡馆都算）。

访问码用 cookie 记住，地址栏里的 `?k=` 会立刻重定向掉，
避免手机截图或投屏时把令牌一起带出去。
"""
from __future__ import annotations

import datetime as dt
import gzip
import hmac
import json
import os
import re
import secrets
import socket
import sys
import threading
import time
from functools import partial
from http.cookies import SimpleCookie
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlparse

from . import history, ui

SERVE_EXT = {".html", ".htm", ".png", ".jpg", ".jpeg", ".mp4", ".json", ".csv"}
# 产物清单的口径只有一份，在 `outfiles.py`（旧 /files 页、SPA、删除接口共用）。
# 这里保留这三个别名，是因为 `ui.files_page` 与历史调用点写的是 `serve._title`。
from .outfiles import LIST_EXT, size_text as _size, title_of as _title  # noqa: E402,F401

# 首页自动同步的节流（秒）。一次增量同步约 8 个请求、两秒，
# 但每进一次首页都跑会白耗电，佳明那边也会觉得异常。
# 首页自动同步的节流（秒）。原来 10 分钟太长：用户 10 分钟前开过一次页
# 但还没跑步，跑完回来正好落在窗口里，那次同步被挡掉，于是又变成「手拉」。
# 3 分钟足够挡住「来回切页面」的重复请求，又不会挡掉真实的「跑完回来」。
AUTO_SYNC_GAP = 3 * 60


def _lan_ip() -> str:
    """取本机在局域网里的地址；UDP connect 不会真的发包。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("223.5.5.5", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def _with_fix(doc: str, css: str) -> str:
    """给已有的自包含 HTML（AI 页 / 看板）补一段统一外壳样式，不动它的 DOM。"""
    return doc.replace("</head>", f"<style>{css}</style></head>", 1)


def _plan_float(v, cap: float = 600.0) -> float:
    """表单里的数字：空串、负数、超上限都当 0，不抛。"""
    try:
        f = float(str(v or "").strip() or 0)
    except ValueError:
        return 0.0
    return f if 0 < f <= cap else 0.0


def _gpx_xml(rt: dict, pts: list) -> str:
    """把一条组内共享路线拼成 GPX 1.1。

    只写轨迹点，**不写时间与心率**：`group_route.points` 里本来就只有坐标
    （上传时为隐私只传了坐标），硬塞一个 `T00:00:00Z` 会让导入方以为这是
    带时序的实录，进而算出错误的配速和分段。
    """
    from xml.sax.saxutils import escape as _x

    title = _x(str(rt.get("title") or "路线"))
    day = str(rt.get("date") or "")[:10]
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<gpx version="1.1" creator="RunnerCoach"'
           ' xmlns="http://www.topografix.com/GPX/1/1"'
           ' xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
           ' xsi:schemaLocation="http://www.topografix.com/GPX/1/1'
           ' http://www.topografix.com/GPX/1/1/gpx.xsd">',
           "<metadata><name>" + title + "</name>"
           + (f"<time>{day}T00:00:00Z</time>" if day else "") + "</metadata>",
           "<trk><name>" + title + "</name><type>running</type><trkseg>"]
    for p in pts:
        try:
            lat, lon = float(p[0]), float(p[1])
        except (TypeError, ValueError, IndexError, KeyError):
            continue
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue          # 越界点会让部分软件整条轨迹都打不开
        out.append(f'<trkpt lat="{lat:.6f}" lon="{lon:.6f}"/>')
    out.append("</trkseg></trk></gpx>")
    return "\n".join(out)


def _plan_days_from_form(values: dict) -> list[dict]:
    """把编辑页的扁平字段还原成 `[{date, items, rest}, ...]`。

    单独拿出来是为了能离线测：这一层最容易出现「存进去少了一天」「休息日变成
    一条 0 km 的课」这类静默错误，埋进 HTTP 处理里就没法验。

    跳过 `d<i>_skip=1` 的日子——那是「一天多条课次」，这一页不处理，宁可不改
    也不能悄悄把另一条删掉。
    """
    days = []
    for i in range(7):
        date = str(values.get(f"d{i}_date") or "").strip()[:10]
        if not date or str(values.get(f"d{i}_skip") or "") == "1":
            continue
        kind = str(values.get(f"d{i}_kind") or "rest").strip().lower()
        km = _plan_float(values.get(f"d{i}_km"), cap=60)
        minutes = _plan_float(values.get(f"d{i}_minutes"), cap=600)
        if kind == "rest" or (km <= 0 and minutes <= 0):
            days.append({"date": date, "items": [], "rest": True})
            continue
        item = {"km": km, "minutes": minutes, "kind": kind}
        if kind == "strength":
            item.update({"sport": "力量", "sport_key": "strength_training"})
        else:
            item.update({"sport": "跑步", "sport_key": "running"})
        days.append({"date": date, "items": [item], "rest": False})
    return days


def _int(v, default: int = 0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


class _Handler(SimpleHTTPRequestHandler):
    server_version = "garmin-coach/0.1"

    # AI 页面与接口：只有本机能调。局域网访问者即便拿到访问码，
    # 也进不了这条通道——它会把健康数据发给模型服务商，还会花钱。
    _AI_PAGES = ("/ai", "/ai.html")

    def _is_loopback(self) -> bool:
        ip = (self.client_address or ("",))[0]
        return ip in ("127.0.0.1", "::1", "localhost")

    def do_GET(self) -> None:  # noqa: N802
        """GET 的最外层兜底。

        原来任何一处渲染异常都会让连接**没有任何响应就断掉**，WebView 收到
        `net::ERR_EMPTY_RESPONSE`，用户看到的是一整片黑，连「哪一页错了」
        都没有。排查时只能靠猜（月榜黑屏那次就是这样，云端一条请求都没有，
        因为崩在发请求之前）。

        现在统一转成一个 500 页面，并把 traceback 打到 stderr（logcat 可见）。
        """
        try:
            self._do_GET()
        except (BrokenPipeError, ConnectionResetError):
            pass                      # 用户切走/刷新，不是错误
        except Exception as e:        # noqa: BLE001 - 兜底就是兜所有
            self._error_page(e)

    def _error_page(self, e: BaseException) -> None:
        import traceback
        from html import escape as _esc

        traceback.print_exc()
        try:
            body = ("<!doctype html><meta charset=utf-8>"
                    "<meta name=viewport content='width=device-width,initial-scale=1'>"
                    "<body style='font-family:-apple-system,BlinkMacSystemFont,\"PingFang SC\",sans-serif;"
                    "padding:32px 20px;line-height:1.75;color:#EDF3FA;background:#070B12'>"
                    "<div style='max-width:460px;margin:0 auto;padding:20px;border-radius:18px;"
                    "background:#0E1624;border:1px solid rgba(255,255,255,.075)'>"
                    "<h3 style='margin:0 0 10px;font-size:18px'>页面暂时无法打开</h3>"
                    "<p style='color:#8296AE;margin:0 0 16px;"
                    "word-break:break-word;font-size:13px'>"
                    + _esc(f"{type(e).__name__}: {e}")[:400]
                    + "</p><p style='margin:0'><a href='/' style='display:inline-flex;align-items:center;"
                    "min-height:44px;padding:0 16px;border-radius:999px;background:#2563EB;"
                    "color:#F4F8FF;text-decoration:none;font-size:14px;font-weight:600'>返回首页</a>"
                    "</p></div></body>")
            b = body.encode("utf-8")
            self.send_response(500)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b)
        except Exception:             # noqa: BLE001 - 响应已经发出去了就没法补救
            pass

    def _auto_sync(self) -> None:
        """首页加载时自动拉一次佳明云（今天/昨天）。

        为什么需要：`onResume` 只调 `BgSync.nudge`（把**本地已有**数据补传到
        服务器），后台任务也只调 `bg_catch_up`，两者都**不拉佳明**。所以
        「跑完回来打开 App 看不到新活动」的原因不是「拿不到 Push」，而是
        连轮询都只在手动点「数据源 → 同步」时才发生。

        节流 10 分钟：一次增量约 8 个请求、两秒，但每进一次页面都跑会白耗电。
        失败（会话过期/离线）把时间戳清掉，下次打开还能再试。
        """
        from . import appapi as A
        from .store import Store

        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机"}, 403)
        try:
            st = Store(A.DB)
            try:
                now = time.time()
                try:
                    last = dt.datetime.strptime(
                        str(st.get_meta("auto_sync_at") or ""), "%Y-%m-%d %H:%M:%S")
                    last_ts = last.timestamp()
                except ValueError:
                    last_ts = 0.0
                if now - last_ts < AUTO_SYNC_GAP:
                    return self._json({"ok": True, "skip": "throttled"})
                # 判据是「配过源」而不是「同步成功过」：刚装完 App 或清过数据
                # 时 last_sync 还是空的，但会话票据在，这时候更该试一次。
                # Keep 只看本地登录态：last_sync_keep 可能是旧版本留下的残值，
                # 用户从没登录过时不该因为它触发一次同步（更不该提示失效）。
                # `garmin_api.usable()` 也算「配过源」：只配了 API key、
                # 从没走浏览器登录的机器，否则会被判成没源、永远不自动同步。
                from . import garmin_api as _GA3

                if not (st.get_meta("last_sync") or st.get_meta("last_sync_coros")
                        or A.keep_status().get("logged_in")
                        or A._garmin_session_ok() or A._coros_session_ok()
                        or _GA3.usable()):
                    return self._json({"ok": True, "skip": "no-source"})
                st.set_meta("auto_sync_at", time.strftime("%Y-%m-%d %H:%M:%S"))
            finally:
                st.conn.close()
        except Exception as e:      # noqa: BLE001 - 库打不开就静默失败
            return self._json({"ok": False, "error": f"{type(e).__name__}"})

        try:
            # 佳明 / 高驰 / Keep 一起拉，按配过的源走
            r = A.sync_all(days=2)
        except Exception as e:      # noqa: BLE001 - 会话过期/离线都走这里
            try:
                st2 = Store(A.DB)
                try:
                    st2.set_meta("auto_sync_at", "")
                finally:
                    st2.conn.close()
            except Exception:
                pass
            return self._json({"ok": False, "error": f"{type(e).__name__}"})

        # 一个源都没成功（会话过期是常态）→ 把戳清掉，下次打开还能再试。
        # 不清的话这次失败会被当成「刚同步过」，白等 10 分钟才重试。
        if not r.get("ok"):
            try:
                st2 = Store(A.DB)
                try:
                    st2.set_meta("auto_sync_at", "")
                finally:
                    st2.conn.close()
            except Exception:
                pass
        out = {"ok": True, "new": int(r.get("new") or 0),
               "sources": r.get("sources") or [], "failed": r.get("failed") or []}
        # 密钥过期必须单独转达：它不走「去登录」那条引导（只配 key 的机器
        # 登录不了），界面上对应的是「去换一张」。
        _nk = [str(x) for x in (r.get("need_key") or []) if x]
        if _nk:
            out["need_key"] = _nk
        _nl = [str(x) for x in (r.get("need_login") or []) if x]
        if _nl:
            # 静默过太久是这次报障的根源：会话过期 → 什么都没发生 → 用户以为
            # 「自动同步失效」。现在把这件事交给界面说清楚，让人知道该去重连。
            #
            # **24 小时内只提醒一次**（以前是 6 小时，用户一晚上被弹 3 次）。
            # 窗口按时间算，不按「哪个源」算：源集合一变（比如 keep 也过期）
            # 就重新计时，会变成另一种「越弹越勤」。
            #
            # 戳存 meta 而不是 localStorage——本地服务每次启动换端口，
            # localStorage 的 origin 跟着变，存不住。
            # **同步成功也不清戳**：清了就等于「每次 JWT 到期都提醒一次」，
            # 而 JWT 只有两小时。清戳只发生在用户手动重连成功时
            # （`appapi.garmin_adopt` → `_clear_login_nag`）。
            _who = ",".join(sorted(_nl))
            _now = time.time()
            try:
                st3 = Store(A.DB)
                try:
                    _raw = str(st3.get_meta("login_nag") or "")
                    _ts, _, _prev = _raw.partition("|")
                    try:
                        _recent = _now - float(_ts or 0) < 24 * 3600
                    except ValueError:
                        _recent = False
                    if _recent:
                        _nl = []
                    else:
                        st3.set_meta("login_nag", f"{int(_now)}|{_who}")
                finally:
                    st3.conn.close()
            except Exception:      # noqa: BLE001 - 写不进就照常提示
                pass
            if _nl:
                out["need_login"] = _nl
        return self._json(out)

    def _do_GET(self) -> None:
        u = urlparse(self.path)
        if u.path == "/__ping":
            # App 启动时先用它确认服务真的能应答，再让 WebView loadUrl。
            # 只看 bind 成功不够：真机上偶发「先加载后 accept」，那一下就是黑屏。
            return self._json({"ok": True})
        if u.path == "/__sync/today":
            return self._auto_sync()
        if u.path in self._AI_PAGES:
            if not self._is_loopback():
                return self._json({"ok": False, "error": "AI 页面只允许本机打开"}, 403)
            from . import aiui

            # AI 页有自己的 CSS，只补统一外框与标题节奏，不动它的交互。
            return self._html(_with_fix(aiui.render(), ui.AI_FIX))
        if u.path.startswith("/fonts/"):
            return self._font(u.path.rsplit("/", 1)[-1])
        if u.path.startswith("/content/"):
            return self._content(u.path.rsplit("/", 1)[-1])
        token = getattr(self.server, "token", "")
        if token and not self._gate(u, token):
            return
        # 2.1.12 起没有「新版界面」了。旧书签、外部链接、以前分享出去的
        # `/next/...` 一律回首页，不留死链。
        if u.path == "/next" or u.path.startswith("/next/"):
            self.send_response(302)
            self.send_header("Location", "/")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.close_connection = True
            return
        if u.path in ("/photo-share", "/photo-share.html"):
            return self._photo_share_page(u)
        if u.path in ("/photo-share/export", "/photo-share/export.html"):
            return self._photo_share_export(u)
        if u.path.startswith("/photo-share/photo/"):
            return self._photo_share_photo(u)
        if u.path == "/photo_share/widgets":
            return self._photo_share_widgets(u)
        if u.path == "/photo_share/template":
            return self._photo_share_template(u)
        if u.path == "/photo_share/holo":
            return self._photo_share_holo(u)
        if u.path == "/photo_share/reset":
            return self._photo_share_reset(u)
        if u.path.startswith("/api/v1/"):
            return self._native_api(u)
        if u.path.startswith("/__block/"):
            # 首页远程模块的懒加载片段（AI / 小组）。同源取回后原地替换占位。
            return self._block(u.path[len("/__block/"):])
        # 五个 tab 的页面：同源、只读本地库，App 的 JS 桥照常挂在上面。
        # 放在 gate 之后，局域网带访问码的访问也受同一套保护。
        root = Path(self.directory)
        if u.path == "/__progress":
            # 产物页轮询它画「正在生成」进度条：原生侧把进度写在
            # output/_progress/<run>.json，这里只负责读和清理残留。
            return self._json(self._progress(root))
        if u.path == "/view":
            # 某一天看板。新版 `/next/day/{date}` 只能看当天汇总，旧页有完整
            # 图表与逐条明细——2.1.2 起先回旧页，等新版把图表补齐再切。
            return self._html(history.view_page(parse_qs(u.query)))
        if u.path in ("/history", "/history.html"):
            return self._html(cached_page(
                "history?" + (u.query or ""),
                lambda: history.history_page(parse_qs(u.query))))
        if u.path in ("/compare", "/compare.html"):
            # 同类训练对比：A/B/指标走查询参数，纯服务端渲染；同页切参数缓存按整串区分
            from . import compare as _CMP

            return self._html(cached_page(
                "compare?" + (u.query or ""),
                lambda: _CMP.compare_page(parse_qs(u.query))))
        if u.path in ("/ability-share", "/ability-share.html"):
            # 能力画像一屏分享图（1080×1920）：App 里走原生离屏 WebView 截图，
            # 桌面/浏览器打开这页自己截图保存。
            try:
                from . import abilityshare, assess as _AS

                return self._html(abilityshare.build_html(_AS.cached()))
            except Exception as e:      # noqa: BLE001
                return self._html(f"<!doctype html><meta charset='utf-8'>"
                                  f"<p>生成能力分享图失败：{e}</p>")
        if u.path in ("/me", "/me.html"):
            # 2.1.12 起 `/me` 就是这一页本身（以前会 303 到 SPA 的我的页）。
            return self._html(cached_page("me", ui.me_page))
        if u.path in ("/connect", "/connect.html"):
            # 新手引导首启页的主按钮指向这里（网页版有真正的 `/app/connect`，
            # App 里没有单独一页，数据源就在「我的 → 账号与数据」）。没有这条
            # 别名，App 里点「去连接数据源」是 404 —— 2026-12-08 用户报的就是它。
            return self._see_other("/me")
        if u.path in ("/help", "/help.html", "/app/help"):
            from . import guide as _G

            _G.record("help_view")
            return self._html(_G.help_page())
        if u.path in ("/theme", "/theme.html"):
            if not self._is_loopback():
                return self._json({"ok": False, "error": "只允许本机操作"}, 403)
            msg = (parse_qs(u.query).get("msg") or [""])[0]
            return self._html(ui.theme_page(msg))
        if u.path in ("/me/runner", "/me/runner.html"):
            # 我的跑者：每个用户自己定制像素形象（存 HOME/data/runner.json）。
            # 路径挂在 /me 下：App 的底部 tab 同步按前缀认「我的」。
            from . import runnerui

            msg = (parse_qs(u.query).get("msg") or [""])[0]
            return self._html(runnerui.page(web=False, msg=msg))
        if u.path in ("/runner", "/runner.html"):
            return self._see_other("/me/runner")
        if u.path in ("/profile", "/profile.html"):
            # 画像与记忆：目标/频率/伤病/作息 + 近 14 天结论与反馈（本机数据）
            if not self._is_loopback():
                return self._json({"ok": False, "error": "只允许本机操作"}, 403)
            return self._html(ui.profile_page())
        if u.path in ("/weekreview", "/weekreview.html"):
            # 周复盘：本周 3 条建议 → 回应 → 下周只调一件事（模板，不调模型）
            if not self._is_loopback():
                return self._json({"ok": False, "error": "只允许本机操作"}, 403)
            return self._html(ui.weekreview_page())
        if u.path in ("/storage", "/storage.html"):
            # 存储占用：进页面才开始统计（`/__storage/*` 三个接口本来就只认
            # 回环，页面同样只对本机有意义）。
            if not self._is_loopback():
                return self._json({"ok": False, "error": "只允许本机操作"}, 403)
            return self._html(ui.storage_page())
        if u.path in ("/run", "/run.html"):
            return self._html(self._run_page(parse_qs(u.query)))
        # 训练小组：三个页面共用同一个页面令牌，写操作全部 POST + 303
        if u.path in ("/account", "/account.html", "/groups", "/groups.html") \
                or u.path.startswith("/groups/"):
            if not self._is_loopback():
                return self._json({"ok": False, "error": "只允许本机操作"}, 403)
            if not getattr(self.server, "group_token", ""):
                self.server.group_token = secrets.token_urlsafe(32)
            tok = self.server.group_token
            q = parse_qs(u.query)
            msg = (q.get("msg") or [""])[0]
            from . import groupui
            if u.path.startswith("/account"):
                return self._html(groupui.account_page(
                    tok, msg, (q.get("account") or [""])[0],
                    (q.get("code") or [""])[0], (q.get("from") or [""])[0]))
            if u.path.rstrip("/") in ("/groups", "/groups.html"):
                # ?list=1 强制显示列表：只有一个组时默认会直达组详情，
                # 那样「再加入一个 / 建组」的入口就永远看不到。
                _force = (q.get("list") or [""])[0] == "1"
                return self._html(groupui.groups_page(tok, msg, _force))
            seg = u.path.rstrip("/").split("/")[2:]
            if len(seg) == 2 and seg[0].isdigit() and seg[1] == "bingo":
                return self._html(groupui.bingo_page(tok, int(seg[0]), msg))
            if len(seg) == 2 and seg[0].isdigit() and seg[1] == "map":
                return self._html(groupui.map_page(
                    tok, int(seg[0]), msg, (q.get("w") or [None])[0]))
            if len(seg) == 2 and seg[0].isdigit() and seg[1] == "shirts":
                return self._html(groupui.shirts_page(tok, int(seg[0]), msg))
            if len(seg) == 2 and seg[0].isdigit() and seg[1] == "settings":
                return self._html(groupui.settings_page(tok, int(seg[0]), msg))
            if len(seg) == 2 and seg[0].isdigit() and seg[1] == "feed":
                # 动态页已经并进组页（用户要求：底部接着数据流，滑回顶部就是小组）。
                # 旧链接（收藏、以前发的）落到对应的组页并锚到动态区。
                return self._see_other(f"/groups/{int(seg[0])}#feed")
            if len(seg) == 2 and seg[0].isdigit() and seg[1] == "audit":
                return self._html(groupui.audit_page(tok, int(seg[0]), msg))
            if len(seg) == 2 and seg[0].isdigit() and seg[1] == "export.csv":
                return self._group_csv(int(seg[0]))
            if len(seg) == 2 and seg[0].isdigit() and seg[1] == "board":
                # 完整榜单：周/月口径在这一页里切；月榜还有里程/综合两套排序
                _r = "month" if (q.get("range") or [""])[0] == "month" else "week"
                _by = "comp" if (q.get("by") or [""])[0] == "comp" else "dist"
                return self._html(groupui.board_page(tok, int(seg[0]), msg, _r, _by))
            if len(seg) == 6 and seg[0].isdigit() and seg[1] == "route" \
                    and seg[3] == "note" and seg[5] == "img":
                # 批注照片：本地代理到云端。不让浏览器直连云端地址：
                # WebView 面对自签证书会拦掉 <img>，等于每条图都要过一次错误。
                return self._note_img(int(seg[0]), int(seg[2]), int(seg[4]))
            if len(seg) == 3 and seg[0].isdigit() and seg[1] == "route" \
                    and seg[2].endswith(".gpx"):
                # 导出：同一条路线存成 GPX。放在 .isdigit() 判断之前，
                # 否则 `12.gpx` 进不了数字分支也进不了这里。
                return self._route_gpx(int(seg[0]), seg[2][:-4])
            if len(seg) == 3 and seg[0].isdigit() and seg[1] == "route" \
                    and seg[2].isdigit():
                # 单条路线：点开才取坐标，清单不带点
                return self._html(groupui.route_page(tok, int(seg[0]), int(seg[2]), msg))
            if len(seg) == 3 and seg[0].isdigit() and seg[1] == "challenge" \
                    and seg[2].isdigit():
                # 单个赛事的完成度榜：谁跑了多少、谁已达标的那个页面
                return self._html(groupui.challenge_page(tok, int(seg[0]), int(seg[2]), msg))
            if len(seg) == 1 and seg[0].isdigit():
                # 老链接的 ?range=month（组页曾支持月榜）统一送到榜单页：
                # 组页只做本周榜，月口径归 /board 管。
                if (q.get("range") or [""])[0] == "month":
                    return self._see_other(f"/groups/{int(seg[0])}/board?range=month")
                try:
                    _fn = int((q.get("feed") or ["0"])[0] or 0)
                    _fc = int((q.get("open") or ["0"])[0] or 0)
                except ValueError:
                    _fn, _fc = 0, 0
                return self._html(groupui.group_page(
                    tok, int(seg[0]), msg, _fn, _fc, (q.get("at") or [""])[0]))
            return self._json({"ok": False, "error": "没有这个页面"}, 404)
        if u.path == "/nap":
            return self._html(ui.nap_page(parse_qs(u.query)))
        if u.path == "/sports":
            if not self._is_loopback():
                return self._json({"ok": False, "error": "只允许本机操作"}, 403)
            if not getattr(self.server, "sports_token", ""):
                self.server.sports_token = secrets.token_urlsafe(32)
            return self._html(ui.sports_page(self.server.sports_token))
        if u.path in ("/home-layout", "/home-layout.html"):
            # 只改本机界面偏好，和运动设置一样只许回环访问。
            if not self._is_loopback():
                return self._json({"ok": False, "error": "只允许本机操作"}, 403)
            msg = (parse_qs(u.query).get("msg") or [""])[0]
            return self._html(cached_page(
                "home-layout?" + (u.query or ""),
                lambda: ui.home_layout_page(msg)))
        if u.path in ("/year", "/year.html"):
            # 年报：本地渲染，数据全部来自本机库。`?force=1` 只给开发预览
            # （正式口径是 12/20 预览、1/1 解锁）。
            from . import appapi as _A
            from . import yearui
            from .store import Store

            q = parse_qs(u.query)
            # 没带 year 时走 open_year：跨年 1/1–1/20 新一年 locked、去年仍
            # full 要落到去年（和「我的」页入口一致），不能直接取当前年份
            try:
                year = int((q.get("year") or [str(yearui.open_year())])[0])
            except ValueError:
                year = yearui.open_year()
            force = (q.get("force") or [""])[0] == "1"
            alls = (q.get("all") or [""])[0] == "1"
            return self._html(yearui.render(Store(_A.DB), year,
                                           force=force, all_screens=alls))
        if u.path.startswith("/year/card/"):
            # 单屏分享卡：1080×1350 PNG，按需生成并落盘缓存
            from . import appapi as _A
            from . import yearui
            from .store import Store

            m = re.fullmatch(r"/year/card/(\d{1,2})\.png", u.path)
            if not m:
                return self._json({"ok": False, "error": "没有这一屏"}, 404)
            idx = int(m.group(1))
            q = parse_qs(u.query)
            try:
                year = int((q.get("year") or [str(yearui.open_year())])[0])
            except ValueError:
                year = yearui.open_year()
            out = _A.DB.parent / "year" / f"{year}-{idx}.png"
            if not out.exists():
                try:
                    yearui.render_card(Store(_A.DB), year, idx, out)
                except Exception as e:      # noqa: BLE001
                    return self._json({"ok": False,
                                       "error": f"生成失败：{e}"}, 500)
            return self._send_body(out.read_bytes(), "image/png")
        if u.path in ("/year/poster.png", "/year/poster"):
            # 年度总成绩单一图流（1080×1920）：和 12 屏故事并存，同一份 Facts
            from . import appapi as _A
            from . import yearcard
            from .store import Store

            from . import yearui
            q = parse_qs(u.query)
            try:
                year = int((q.get("year") or [str(yearui.open_year())])[0])
            except ValueError:
                year = yearui.open_year()
            if yearui.status(year) == "closed":
                return self._json({"ok": False,
                                   "error": f"{year} 年报已于 1 月 20 日收官，不再生成"}, 410)
            # 缓存文件名带版式修订号（yearcard.REV）：新版式/新内容要能顶掉旧图，
            # 不然之前保存过的 2026-poster.png 会让用户一直看到旧版一图流
            out = _A.DB.parent / "year" / f"{year}-poster-r{getattr(yearcard, 'REV', 0)}.png"
            if not out.exists():
                try:
                    yearcard.render(Store(_A.DB), year, out)
                except Exception as e:      # noqa: BLE001
                    return self._json({"ok": False,
                                       "error": f"生成失败：{e}"}, 500)
            return self._send_body(out.read_bytes(), "image/png")
        if u.path in ("/route", "/route.html"):
            # 路线规划：页面和网页版同一份（`routeui.render`）。规划本身走
            # `routing.client`——手机上没有共享路网，它会落到云端接口。
            q = parse_qs(u.query)
            pin = (q.get("sethome") or [""])[0]
            if pin:
                from .routing import prefs as RP
                pt = RP.parse_point(pin)
                if pt:
                    RP.set_home(*pt)
                back = "/route?start=" + quote("家")
                km = (q.get("km") or [""])[0]
                if km:
                    back += "&km=" + quote(km)
                return self._see_other(back)
            tok = (q.get("gpx") or [""])[0]
            if tok:
                return self._route_gpx(str(tok))
            from . import routeui as R

            return self._html(R.render(q))
        if u.path in ("/route/import", "/route/import.html"):
            # App 内的导入页：**本机渲染**，不跳外部浏览器。文件由本机小服务
            # 收下（同源 POST），再走 `routing.client.import_gpx` 转给云端合并。
            from . import routeui as R

            return self._html(R.import_page(
                msg=(parse_qs(u.query).get("msg") or [""])[0],
                post_url="/route/import", back=("路线规划", "/route")))
        if u.path in ("/plan", "/plan.html"):
            return self._html(cached_page(
                "plan?" + (u.query or ""),
                lambda: ui.plan_page(parse_qs(u.query))))
        if u.path in ("/plan/edit", "/plan/edit.html", "/plan/draft", "/plan/draft.html"):
            if not self._is_loopback():
                return self._json({"ok": False, "error": "只允许本机操作"}, 403)
            # 编辑页能改课表，和运动设置一样要页面令牌 + 仅回环访问
            if not getattr(self.server, "plan_token", ""):
                self.server.plan_token = secrets.token_urlsafe(32)
            msg = (parse_qs(u.query).get("msg") or [""])[0]
            fn = ui.plan_draft_page if "/draft" in u.path else ui.plan_edit_page
            return self._html(fn(self.server.plan_token, msg))
        if u.path == "/__storage/clean/plan":
            # 只读：列出"将删什么"。执行是 POST，且要指纹一致。
            if not self._is_loopback():
                return self._json({"ok": False, "error": "只允许本机操作"}, 403)
            from . import appapi as _A
            from . import storage
            try:
                _d = (parse_qs(u.query).get("days") or ["30"])[0]
                _days = max(0.0, min(3650.0, float(_d)))
            except (TypeError, ValueError):
                _days = storage.OUT_KEEP_DAYS
            try:
                r = storage.clean_plan(_A.HOME, out_days=_days)
            except Exception as e:      # noqa: BLE001
                return self._json({"ok": False,
                                   "error": f"{type(e).__name__}: {e}"}, 500)
            r["ok"] = True
            r["parts_meta"] = [{"key": k, "label": lb, "note": nt}
                               for k, lb, nt in storage.CLEAN_PARTS]
            return self._json(r)
        if u.path == "/__storage/report":
            # 存储体检：**只读**。本机接口，不对外暴露（磁盘结构不该外泄）。
            if not self._is_loopback():
                return self._json({"ok": False, "error": "只允许本机操作"}, 403)
            from . import appapi as _A
            from . import storage
            q = parse_qs(u.query)
            want = (q.get("dupes") or ["0"])[0] in ("1", "true", "yes")
            try:
                r = storage.report(_A.HOME, with_dupes=want)
            except Exception as e:      # noqa: BLE001
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"},
                                  500)
            r["ok"] = True
            return self._json(r)
        if u.path in ("/training", "/__training/status"):
            if not self._is_loopback():
                return self._json({"ok": False, "error": "只允许本机操作"}, 403)
            from . import trainingui
            if u.path.endswith("/status"):
                return self._json(trainingui.auth_status())
            if not getattr(self.server, "training_token", ""):
                self.server.training_token = secrets.token_urlsafe(32)
            return self._html(trainingui.render(parse_qs(u.query), self.server.training_token))
        if u.path in ("/files", "/files.html"):
            return self._html(ui.files_page(root))
        if u.path in ("/privacy", "/privacy.html"):
            return self._html(ui.privacy_page())
        if u.path in ("/event", "/event.html"):
            # 2.1.12：备赛页回旧版。`6e9c7b4` 曾把它整体交给 SPA，但真机对比
            # 下来新版不如原来（用户明确要求放弃那一版）。
            from . import eventui
            return self._html(eventui.render_page(parse_qs(u.query)))
        if u.path in ("/event-doc", "/event-doc.html"):
            from . import eventui
            return self._html(eventui.render_doc_page(parse_qs(u.query)))
        if u.path in ("/garmin-api", "/garmin-api.html"):
            from . import garminapiui

            return self._html(garminapiui.render(parse_qs(u.query)))
        if u.path in ("/posture", "/posture.html"):
            # 和 AI 页面同一条闸门：它会把照片发给模型服务商，只许本机打开
            if not self._is_loopback():
                return self._json({"ok": False, "error": "姿态评估只允许本机打开"}, 403)
            # 2.1.12 起这一页就是普通页面（服务端渲染），不再有「新版」那一份。
            from . import postureui
            return self._html(cached_page("posture", postureui.render))
        if u.path.startswith("/event-file/"):
            return self._event_file(u.path)
        if u.path.startswith("/basemap/"):
            return self._basemap(u.path)
        if u.path.startswith("/media/"):
            return self._media(u.path)
        if u.path.startswith("/data/"):
            return self._data(u.path)
        if u.path in ("", "/", "/index.html"):
            return self._send_index()
        return super().do_GET()

    def _basemap(self, path: str) -> None:
        """活动图底图：同源提供 `data/basemaps/*.png`。

        App 的 WebView 加载的是 http 页面，页面里 `file://` 图片会被拦，
        所以底图必须走同一个 127.0.0.1 服务。文件名串与尺寸/版本绑定，
        内容不变，给长缓存；路径先 resolve 再校验是否还在缓存目录内。
        """
        from . import basemap as BM

        name = path[len("/basemap/"):]
        if not re.fullmatch(r"[A-Za-z0-9._-]+\.png", name):
            return self._json({"ok": False, "error": "底图名不合法"}, 404)
        try:
            p = (BM.CACHE / name).resolve()
            p.relative_to(BM.CACHE.resolve())
        except (ValueError, OSError):
            return self._json({"ok": False, "error": "底图不存在"}, 404)
        if not p.is_file():
            return self._json({"ok": False, "error": "底图不存在"}, 404)
        data = p.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "public, max-age=2592000")
        self.end_headers()
        try:
            self.wfile.write(data)
        except BrokenPipeError:
            pass

    def _progress(self, root: Path) -> dict:
        """正在生成的任务。

        判活靠 `at`（原生每涨 1% 写一次）：超过 30 分钟没动静就当作残留删掉，
        否则 App 被杀之后产物页会永远显示一条 42% 的假进度。
        """
        d = root / "_progress"
        jobs: list[dict] = []
        now = dt.datetime.now().timestamp()
        if d.is_dir():
            for f in sorted(d.glob("*.json")):
                try:
                    j = json.loads(f.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                try:
                    age = now - float(j.get("at") or 0) / 1000
                except (TypeError, ValueError):
                    age = 1e9
                if age > 1800:
                    try:
                        f.unlink()
                    except OSError:
                        pass
                    continue
                j["pct"] = int(max(0, min(100, int(j.get("pct") or 0))))
                jobs.append(j)
        jobs.sort(key=lambda x: x.get("at") or 0)
        return {"ok": True, "jobs": jobs}

    def _frame_post(self, u) -> None:
        """回放视频的逐帧上传。

        动画页带 `?export=1` 时，每画完一帧就 POST 一张 JPEG；这里按 run 落到
        `output/_frames/<run>/f_00001.jpg`。run、帧号都做白名单与范围校验，
        避免被当成任意文件写入。
        """
        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机"}, 403)
        q = parse_qs(u.query)
        run = (q.get("run") or [""])[0]
        if not re.fullmatch(r"[A-Za-z0-9_-]{6,32}", run):
            return self._json({"ok": False, "error": "run 不合法"}, 400)
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n > 12 * 1024 * 1024:
            return self._json({"ok": False, "error": "帧过大"}, 413)
        body = self.rfile.read(n) if n else b""
        root = Path(self.directory) / "_frames" / run
        try:
            root.mkdir(parents=True, exist_ok=True)
            if u.path.startswith("/__frame"):
                try:
                    i = int((q.get("i") or ["0"])[0])
                except ValueError:
                    i = -1
                if not 0 <= i <= 20000:
                    return self._json({"ok": False, "error": "帧号越界"}, 400)
                # 先写临时文件再原子改名：导出改成「边收边编」之后，编码器会
                # 盯着 f_XXXXX.jpg 出现就立刻读，直接 write_bytes 会读到写了一半
                # 的 JPEG（花屏甚至解码失败）。.tmp 不匹配 f_*.jpg，进度不受影响。
                target = root / f"f_{i:05d}.jpg"
                tmp = root / f".f_{i:05d}.tmp"
                tmp.write_bytes(body)
                os.replace(tmp, target)
            elif u.path.startswith("/__hud"):
                # HUD 图层（透明 PNG）：页面只画 12fps 的 HUD，视频帧由原生按
                # **原片帧率**抽好、由编码器叠上去 —— 这样视频不会被 HUD 的
                # 帧率带下去（2026-11-30 用户报「视频帧率不该降」）。
                try:
                    i = int((q.get("i") or ["0"])[0])
                except ValueError:
                    i = -1
                if not 0 <= i <= 20000:
                    return self._json({"ok": False, "error": "帧号越界"}, 400)
                target = root / f"hud_{i:05d}.png"
                tmp = root / f".hud_{i:05d}.tmp"
                tmp.write_bytes(body)
                os.replace(tmp, target)
            elif u.path.startswith("/__timeline"):
                (root / "_timeline.json").write_bytes(body or b"[]")
            elif u.path.startswith("/__diag"):
                # 页面自报「底图/照片/视频加载到哪一步」：导出卡住时
                # 原生侧靠它给出具体原因，不用再猜
                (root / "_diag.json").write_bytes(body or b"{}")
            else:
                (root / "_done.json").write_text(
                    json.dumps({"from": (q.get("from") or ["0"])[0]}),
                    encoding="utf-8")
        except OSError as e:
            return self._json({"ok": False, "error": f"写帧失败：{e}"}, 500)
        self.send_response(204)
        self.end_headers()

    def _media(self, path: str) -> None:
        """素材片段/照片：`data/media/` 下的文件，给播放器的 `<video>` 用。

        `file://` 在 WebView 里会被拦，所以和底图一样走同源 URL；`<video>`
        要 seek 就必须支持 Range，否则 `currentTime` 设不上去。
        """
        base = Path(getattr(self.server, "media_dir", self.directory))
        name = path[len("/media/"):]
        if not re.fullmatch(r"[A-Za-z0-9._-]+\.(mp4|mov|m4v|jpg|jpeg|png)", name):
            return self._json({"ok": False, "error": "素材名不合法"}, 404)
        try:
            p = (base / name).resolve()
            p.relative_to(base.resolve())
        except (ValueError, OSError):
            return self._json({"ok": False, "error": "素材不存在"}, 404)
        if not p.is_file():
            return self._json({"ok": False, "error": "素材不存在"}, 404)
        data = p.read_bytes()
        ext = p.suffix.lower()
        ctype = ("video/mp4" if ext in (".mp4", ".m4v") else
                 "video/quicktime" if ext == ".mov" else
                 "image/png" if ext == ".png" else "image/jpeg")
        return self._send_file(data, ctype, cache="public, max-age=600")

    def _data(self, path: str) -> None:
        """只读放行 `data/` 下的底图、素材与回放缓存。

        播放器 HTML 里存的是本机绝对路径，到了 http 页面会被解析成 `/data/...`。
        这里按「目录前缀 + 扩展名」双白名单放行；`config.json`、`session.json`、
        `*.db` 这些一律 404，不会因为多开一条路由就把私有数据暴露出去。
        """
        name = path[len("/data/"):]
        if not re.fullmatch(
                r"(basemaps|media|motion_cache|thumbs)/"
                r"[A-Za-z0-9._-]+\.(png|jpg|jpeg|mp4|mov|m4v)",
                name):
            return self._json({"ok": False, "error": "不允许读取"}, 404)
        base = Path(getattr(self.server, "data_dir", self.directory))
        try:
            p = (base / name).resolve()
            p.relative_to(base.resolve())
        except (ValueError, OSError):
            return self._json({"ok": False, "error": "不存在"}, 404)
        if not p.is_file():
            return self._json({"ok": False, "error": "不存在"}, 404)
        ext = p.suffix.lower()
        ctype = ("video/mp4" if ext in (".mp4", ".m4v") else
                 "video/quicktime" if ext == ".mov" else
                 "image/png" if ext == ".png" else "image/jpeg")
        return self._send_file(p.read_bytes(), ctype, cache="public, max-age=86400")

    def _send_file(self, data: bytes, ctype: str, *, cache: str) -> None:
        """带 Range 的文件响应：`<video>` 要 seek 就必须支持 206。"""
        m = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
        if m and (m.group(1) or m.group(2)):
            start = max(0, min(int(m.group(1) or 0), len(data) - 1))
            end = min(int(m.group(2)) if m.group(2) else len(data) - 1, len(data) - 1)
            end = max(start, end)
            chunk = data[start:end + 1]
            self.send_response(206)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
            self.send_header("Content-Length", str(len(chunk)))
            self.end_headers()
            try:
                self.wfile.write(chunk)
            except BrokenPipeError:
                pass
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        try:
            self.wfile.write(data)
        except BrokenPipeError:
            pass

    def _event_race(self, u) -> None:
        """赛中打点：开始 / 到达 / 撤销 / 重置（业务在 eventact）。"""
        return self._event_do("race", cap=4096)

    def _event_edit(self, u) -> None:
        """目标 / CP 表 / 补给参数：同一个入口，按路径分动作。"""
        kind = {"/__event/fuel": "fuel", "/__event/target": "target"}.get(
            u.path, "course")
        return self._event_do(kind)

    def _event_file(self, path: str) -> None:
        """赛事目录里的附件（规程 PDF、海报、参赛号截图）。

        单独一条路由而不是放开 `/data/`：`data/` 下有 session.json 与数据库。
        **路径校验只有一份**（`eventact.attachment_path`），网页版调同一个，
        否则两边白名单迟早在扩展名上漂。
        """
        from urllib.parse import unquote
        from . import appapi as _A
        from . import eventact

        rel = unquote(path[len("/event-file/"):])
        if "/" not in rel:
            return self._json({"ok": False, "error": "路径不合法"}, 404)
        slug, fn = rel.split("/", 1)
        p = eventact.attachment_path(_A.HOME, slug, fn)
        if p is None:
            return self._json({"ok": False, "error": "不存在"}, 404)
        ext = p.suffix.lower()
        ctype = {".pdf": "application/pdf", ".png": "image/png",
                 ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                 ".txt": "text/plain; charset=utf-8",
                 ".md": "text/plain; charset=utf-8",
                 ".csv": "text/csv; charset=utf-8",
                 ".gpx": "application/gpx+xml", ".ics": "text/calendar",
                 ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                 ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                 }.get(ext, "application/octet-stream")
        return self._send_file(p.read_bytes(), ctype, cache="no-store")

    def _event_attach(self, u) -> None:
        """把手机里选中的文件（规程 PDF、参赛号截图）存进赛事目录。

        业务在 `eventact.act("attach", ..., blob)`（网页版调同一个）：
        文件名清洗只有 `event.save_attachment` 一份，这里不重复造。
        """
        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机上传"}, 403)
        from urllib.parse import unquote

        qs = parse_qs(u.query)
        name = unquote((qs.get("name") or [""])[0]).strip()
        slug = (qs.get("slug") or [""])[0].strip()
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        # 请求体先读掉再校验：提前 return 而不读 body，会让 keep-alive 连接里
        # 残留一段未消费的数据，客户端读响应时会拿到 IncompleteRead（实测踩过）
        data = self.rfile.read(n) if 0 < n <= 20 * 1024 * 1024 else b""
        from . import eventact

        return self._event_reply(
            eventact.act("attach", {"slug": slug, "name": name}, blob=data))

    def _posture_assess(self, u) -> None:
        """一张照片 + 一个动作 → 判读 + 方案。返回 JSON，由页面自己插进 DOM。

        照片只在内存里过一遍：base64 之后交给 llm，不落盘。姿态照片比附件敏感，
        留在磁盘上没有任何必要——用户要留证据的话，相册里有原图。
        """
        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机操作"}, 403)
        import base64
        from . import posture as P

        qs = parse_qs(u.query)
        move = (qs.get("move") or [""])[0].strip()
        if move not in P.MOVES:
            return self._json({"ok": False, "error": "未知动作"}, 400)
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        # 先读掉 body 再校验：提前 return 会让 keep-alive 里残留一段没消费的数据，
        # 下一次请求直接 IncompleteRead（附件上传踩过同一个坑）
        data = self.rfile.read(n) if 0 < n <= 12 * 1024 * 1024 else b""
        if not data:
            return self._json({"ok": False, "error": "没收到照片，或文件超过 12 MB"}, 400)
        mime = (self.headers.get("Content-Type") or "image/jpeg").split(";")[0].strip()
        if not mime.startswith("image/"):
            mime = "image/jpeg"
        from . import llm as _llm

        try:
            res = P.assess(base64.b64encode(data).decode(), move, mime=mime)
        except ValueError as e:
            # 判读内容的问题（JSON 被截断、照片没传等）：原样给，别扯模型能力
            return self._json({"ok": False, "error": str(e)}, 502)
        except _llm.LLMError as e:
            d = e.as_dict()
            d["error"] = (d.get("error") or "模型调用失败") + \
                "。确认这个模型支持图片输入（deepseek-v4.1-flash / mimo-v2.5 / kimi-k3）"
            return self._json(d, 502)
        except Exception as e:                    # noqa: BLE001
            return self._json(
                {"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
        # 判读结果落盘：切出页面再回来要能接着看（照片本身不进磁盘）
        try:
            from . import posturestore as _PS
            _PS.save_result(move, res)
        except Exception:                          # noqa: BLE001
            pass                                   # 存历史失败不该让判读白跑
        return self._json({"ok": True, "result": res})

    def _posture_clear(self, u) -> None:
        """清空本机的判读记录（照片本来就没存）。"""
        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机操作"}, 403)
        from . import posturestore as PS

        PS.clear()
        return self._json({"ok": True})

    def _posture_plan(self, u) -> None:
        """把已完成的几张判读合成一页：逐项摘要 + 一份统一方案。

        为什么不每张各出一份方案：同一块薄弱项（比如两侧都膝内扣）会被
        重复安排三遍，用户还得自己合并。`posture.plan()` 本来就接多份结果，
        按命中次数排序，这里只负责把前端攒的结果传进去。
        """
        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机操作"}, 403)
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0 or n > 256 * 1024:
            return self._json({"ok": False, "error": "参数不合法"}, 400)
        try:
            payload = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        except Exception:
            return self._json({"ok": False, "error": "参数不是合法 JSON"}, 400)
        from . import posture as P, postureui

        raw = payload.get("results")
        if not isinstance(raw, list):
            return self._json({"ok": False, "error": "缺少 results"}, 400)
        # 结果来自前端，只用于渲染；仍然只接受本模块认识的动作 id
        clean = [r for r in raw[:8]
                 if isinstance(r, dict) and r.get("move") in P.MOVES]
        return self._json({"ok": True, "html": postureui.summary_html(clean)})

    def _event_doc(self, u) -> None:
        """资料条目：加一条 / 改一条 / 删一条（业务在 eventact）。"""
        return self._event_do("doc", cap=16 * 1024)

    def _event_file_op(self, u) -> None:
        """附件的写操作（改名 / 删除）。

        ⚠ 方法名不能叫 `_event_file`：同名会把上面那个 GET 读附件的
        `_event_file(path)` 整个覆盖掉，`/event-file/...` 一律 500。
        """
        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机操作"}, 403)
        form = self._event_form(8 * 1024)
        if form is None:
            return None
        from . import eventact

        return self._event_reply(eventact.act("file_op", form))

    def _event_trip(self, u) -> None:
        """行程与住宿：增 / 删 / 补地址 / 改提前量 / 按类型关开提醒。"""
        return self._event_do("trip", cap=16 * 1024)

    def _event_remind(self, u) -> None:
        """首页「临近」里的提醒开关（回到 / 而不是 /event，由 eventact 说明）。"""
        return self._event_do("remind", cap=4 * 1024)

    def _event_form(self, cap: int) -> dict | None:
        """读表单体并转成**单值** dict；为空/超限时自己回 400 并返回 None。"""
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0 or n > cap:
            self._json({"ok": False, "error": "参数不合法"}, 400)
            return None
        qs = parse_qs(self.rfile.read(n).decode("utf-8", "replace"))
        return {k: (v[0] if v else "") for k, v in qs.items()}

    def _redirect(self, loc: str) -> None:
        self.send_response(303)
        self.send_header("Location", loc)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _event_reply(self, r: dict) -> None:
        """把 `eventact` 的回包翻成一个 303。两个端只有这一步不同。"""
        if r.get("path") == "/":
            return self._redirect("/")
        return self._back(r.get("slug") or None, err=r.get("err") or "",
                          ok=r.get("msg") or "", anchor=r.get("anchor") or "")

    def _event_do(self, kind: str, cap: int = 8192) -> None:
        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机操作"}, 403)
        form = self._event_form(cap)
        if form is None:
            return None
        from . import eventact

        return self._event_reply(eventact.act(kind, form))

    def _back(self, slug: str | None, err: str = "", ok: str = "",
              anchor: str = "") -> None:
        """统一的 PRG 回跳：把 slug / 结果 / 锚点一次带齐。"""
        q = []
        if slug:
            q.append("slug=" + quote(slug))
        if err:
            q.append("err=" + quote(err))
        elif ok:
            q.append("ok=" + quote(ok))
        if anchor:
            # at= 告诉页面「提示该出现哪一块」：只跳到 #anchor 的话，
            # 提示条留在页面顶端，用户在底部看不到，等于没反馈
            q.append("at=" + quote(anchor))
        loc = "/event" + (("?" + "&".join(q)) if q else "") + (("#" + anchor) if anchor else "")
        self.send_response(303)
        self.send_header("Location", loc)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _event_delete(self, u) -> None:
        """删除整场赛事（目录连同附件）；不可逆，确认是 UI 的事。"""
        return self._event_do("delete", cap=4096)

    def _event_ingest(self, u) -> None:
        """新建 / 沿用上一届 / 粘贴规程导入 CP 表。"""
        kind = {"/__event/new": "new", "/__event/prev": "prev"}.get(
            u.path, "import")
        return self._event_do(kind, cap=64 * 1024)

    def _event_cp_ocr(self, u) -> None:
        """CP 表截图 → 结构化 CP 行（走大模型视觉，校验不过不写盘）。

        和 GPX 一样：App 把图片原样 POST 过来，服务端只认回环。识别结果
        先过 cpocr.clean 的递增/合理范围校验，再交给 ingest.apply 走和
        「粘贴文字」完全相同的写盘路径——两条入口在档案里没有区别。
        """
        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机操作"}, 403)
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0:
            return self._json({"ok": False, "error": "没收到图片"}, 400)
        if n > 12 * 1024 * 1024:
            return self._json({"ok": False, "error": "图片太大（上限 12 MB）"}, 413)
        data = self.rfile.read(n)
        mime = (self.headers.get("Content-Type") or "image/jpeg").split(";")[0].strip()
        if not mime.startswith("image/"):
            return self._json({"ok": False, "error": "只收图片"}, 400)

        import base64

        from . import cpocr
        from . import event as E
        from . import ingest as I
        from . import llm

        try:
            ev = E.load_event(parse_qs(u.query).get("slug", [None])[0])
        except Exception as e:
            return self._json({"ok": False, "error": "赛事不存在：%s" % e}, 400)

        try:
            r = cpocr.parse_image(base64.b64encode(data).decode("ascii"), mime, ev)
        except llm.LLMError as e:
            return self._json({"ok": False, "error": e.message, "code": e.kind}, 400)
        except ValueError as e:
            return self._json({"ok": False, "error": str(e)}, 400)
        except Exception as e:                      # noqa: BLE001
            return self._json({"ok": False, "error": "识别失败：%s" % e}, 500)

        if not r["segments"]:
            return self._json({
                "ok": False,
                "error": "这张图里没认出 CP 行。表格要尽量裁到只剩表格、别带页眉页脚；"
                         "实在认不出就手动贴文字。"}, 400)
        if r["problems"]:
            return self._json({"ok": False,
                               "error": "识别结果没通过校验，未写入："
                                        + "；".join(r["problems"][:2])}, 400)

        try:
            out = I.apply(ev, {"segments": r["segments"]}, by="ocr")
        except Exception as e:                      # noqa: BLE001
            return self._json({"ok": False, "error": "写入失败：%s" % e}, 500)
        if not out.get("ok"):
            bad = "；".join(i["msg"] for i in I.errors(out.get("issues") or [])[:2])
            return self._json({"ok": False,
                               "error": "数据没通过校验，未写入：" + (bad or "未知原因")}, 400)
        return self._json({"ok": True, "n": out.get("n_segments") or len(r["segments"]),
                           "model": r.get("model") or "",
                           "km": r["segments"][-1]["km"]})

    def _event_gear(self, u) -> None:
        """勾选一条强制装备（checkbox 直接 POST，不写 JS）。"""
        return self._event_do("gear", cap=4096)

    def _event_gpx(self, u) -> None:
        """接收 App 从系统文件选择器 / 分享进来的 GPX，落到赛事目录并解析。

        走本机回环 + 大小上限：GPX 是几十 KB 到几 MB 的文本，给 40 MB 足够，
        再大就当异常请求拒掉（避免有人从局域网灌文件）。
        """
        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机导入"}, 403)
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0:
            return self._json({"ok": False, "error": "空文件"}, 400)
        if n > 40 * 1024 * 1024:
            return self._json({"ok": False, "error": "文件过大（上限 40 MB）"}, 413)
        raw = self.rfile.read(n)
        from . import event as E
        ev = E.load_event(parse_qs(u.query).get("slug", [None])[0])
        d = E._dir(ev["slug"])
        d.mkdir(parents=True, exist_ok=True)
        dst = d / "track.gpx"
        dst.write_bytes(raw)
        try:
            r = E.parse_gpx(dst, slug=ev["slug"])
        except Exception as e:
            try:
                dst.unlink()
            except OSError:
                pass
            return self._json({"ok": False, "error": "解析失败：%s" % e}, 400)
        off = abs(r["ascent_m"] - ev["ascent_m"]) > ev["ascent_m"] * 0.1
        return self._json({
            "ok": True, "slug": ev["slug"], "km": r["total_km"],
            "ascent": r["ascent_m"], "descent": r["descent_m"],
            "points": r["points"], "profile": len(r["profile"]),
            "official_ascent": ev["ascent_m"], "ascent_off": off,
        })

    def _block(self, key: str) -> None:
        """首页远程模块片段。只允许本机：AI 会花钱，小组数据也不该给局域网看。"""
        from . import homeblocks

        fn = {
            "ai_today": homeblocks.ai_today,
            "ai_coach": homeblocks.ai_coach,
            "group": homeblocks.group,
        }.get(key)
        if not fn:
            return self._json({"ok": False, "error": "没有这个首页模块"}, 404)
        if not self._is_loopback():
            return self._html('<section class="rc-panel"><p class="note">'
                              '这个模块只允许在本机 App 里查看。</p></section>')
        try:
            return self._html(fn())
        except Exception as e:      # noqa: BLE001 - 一块可选内容不能拖垮首页
            from . import diag

            diag.log_exc(f"home.block.{key}", e)
            return self._html('<section class="rc-panel"><p class="note">'
                              '这一块暂时加载失败，其它内容不受影响。</p>'
                              '</section>')

    # ---------------------------------------------------------------- 照片海报
    def _photo_share_mode(self, q) -> str:
        from . import privacy as PV

        m = str((q.get("privacy") or ["trim"])[0] or "").strip()
        return m if m in PV.MODES else PV.MODE_TRIM

    def _photo_share_page(self, u) -> None:
        """编辑器页：本机 WebView 打开，参数 aid + privacy。"""
        if not self._is_loopback():
            return self._json({"ok": False, "error": "照片海报只允许本机打开"}, 403)
        from . import appapi as A
        from . import photoeditor as PE

        q = parse_qs(u.query)
        aid = str((q.get("aid") or [""])[0] or "").strip()
        if not aid:
            return self._html('<!doctype html><meta charset="utf-8">'
                              '<p style="padding:24px;color:#EDF3FA;background:#070B12">缺少活动编号</p>', 400)
        mode = self._photo_share_mode(q)
        ctx = A.photo_share_context(aid, mode)
        if not ctx.get("ok"):
            return self._html(
                '<!doctype html><meta charset="utf-8">'
                '<body style="font-family:-apple-system,\'PingFang SC\',sans-serif;'
                'padding:30px;color:#EDF3FA;background:#070B12">'
                '<h3>照片海报暂时打不开</h3><p style="color:#8296AE">'
                + ui_esc(ctx.get("error") or "未知原因")
                + '</p><p><a href="/history" style="color:#7DD3FC">返回历史</a></p>',
                200)
        html = PE.render(ctx["row"], ctx["detail"], ctx["layout"], aid=ctx["aid"],
                         privacy=mode, photo_url=ctx.get("photo_url") or "",
                         back="/history", home=A.HOME)
        return self._html(html)

    def _photo_share_export(self, u) -> None:
        """成图纯页面（桌面/网页版预览用；App 走原生 renderToPng 截图同一份 HTML）。"""
        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机操作"}, 403)
        from . import appapi as A
        from . import photocard as PC

        q = parse_qs(u.query)
        aid = str((q.get("aid") or [""])[0] or "").strip()
        mode = self._photo_share_mode(q)
        ctx = A.photo_share_context(aid, mode)
        if not ctx.get("ok"):
            return self._json(ctx, 404)
        if not ctx.get("detail"):
            w = ctx.get("warning") or {}
            return self._json({"ok": False, "error": w.get("error") or "没拿到活动明细"}, 400)
        html = PC.build_html(ctx["row"], ctx["detail"], ctx["layout"],
                             ctx.get("photo_url") or "", privacy=mode)
        return self._html(html)

    def _photo_share_photo(self, u) -> None:
        """派生底图：只放行 data/photos/share 下校验过的 jpg 文件名。"""
        from . import appapi as A
        from . import photocard as PC

        name = u.path.rsplit("/", 1)[-1]
        p = PC.photo_path(A.HOME, name)
        if p is None:
            return self._json({"ok": False, "error": "照片不存在"}, 404)
        return self._send_file(p.read_bytes(), "image/jpeg",
                               cache="public, max-age=31536000, immutable")

    def _photo_share_widgets(self, u) -> None:
        """切换脱敏档位后重算组件 HTML：轨迹裁切/隐藏 + 起跑时间隐藏。"""
        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机操作"}, 403)
        from . import appapi as A
        from . import photocard as PC

        q = parse_qs(u.query)
        aid = str((q.get("aid") or [""])[0] or "").strip()
        mode = self._photo_share_mode(q)
        ctx = A.photo_share_context(aid, mode)
        if not ctx.get("ok"):
            return self._json(ctx, 404)
        out = PC.widgets_payload(ctx["row"], ctx["detail"], ctx["layout"],
                                 privacy=mode)
        return self._json(out)

    def _photo_share_template(self, u) -> None:
        """套用模板：只换组件排布与蒙版；保留底图/裁切/文字（配当前草稿）。"""
        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机操作"}, 403)
        from . import appapi as A
        from . import photocard as PC

        q = parse_qs(u.query)
        aid = str((q.get("aid") or [""])[0] or "").strip()
        tpl = str((q.get("id") or [""])[0] or "").strip()
        mode = self._photo_share_mode(q)
        ctx = A.photo_share_context(aid, mode)
        if not ctx.get("ok"):
            return self._json(ctx, 404)
        layout = PC.with_template(tpl, ctx["row"], ctx.get("layout"),
                                  home=A.HOME)
        if layout is None:
            return self._json({"ok": False, "error": "没有这个模板"}, 400)
        out = PC.editor_payload(ctx["row"], ctx["detail"], layout,
                                privacy=mode,
                                photo_url=ctx.get("photo_url") or "",
                                home=A.HOME)
        out["ok"] = True
        out["template"] = tpl
        out["name"] = next((t["name"] for t in PC.templates_meta(A.HOME)
                            if t["id"] == tpl), tpl)
        return self._json(out)

    def _photo_share_holo(self, u) -> None:
        """全息模板：按形态参数与脱敏档位重算叠加层 SVG（仅本机）。"""
        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机操作"}, 403)
        from . import appapi as A
        from . import photocard as PC

        q = parse_qs(u.query)
        aid = str((q.get("aid") or [""])[0] or "").strip()
        mode = self._photo_share_mode(q)
        ctx = A.photo_share_context(aid, mode)
        if not ctx.get("ok"):
            return self._json(ctx, 404)
        params = {}
        for k in ("spread", "base", "tilt", "yaw", "roll", "radius", "focal", "alpha", "dim"):
            if q.get(k):
                params[k] = q[k][0]
        for k in ("scan", "particles", "curve", "glow"):
            if q.get(k):
                params[k] = str(q[k][0]).lower() in ("1", "true", "on", "yes")
        out = PC.holo_update(ctx["row"], ctx["detail"], params, privacy=mode)
        return self._json(out)

    def _photo_share_reset(self, u) -> None:
        """复位到默认模板（保留当前底图，但裁切回居中）。"""
        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机操作"}, 403)
        from . import appapi as A
        from . import photocard as PC

        q = parse_qs(u.query)
        aid = str((q.get("aid") or [""])[0] or "").strip()
        mode = self._photo_share_mode(q)
        ctx = A.photo_share_context(aid, mode)
        if not ctx.get("ok"):
            return self._json(ctx, 404)
        layout = PC.default_layout(ctx["row"])
        old = ctx.get("layout") or {}
        ph = old.get("photo") or {}
        if ctx.get("photo_url") and ph.get("file"):
            layout["photo"]["file"] = ph["file"]
            layout["photo"]["ar"] = ph.get("ar") or 1.0
        layout["photo"]["scrim"] = (ph.get("scrim") or "auto")
        out = PC.editor_payload(ctx["row"], ctx["detail"], layout,
                                privacy=mode,
                                photo_url=ctx.get("photo_url") or "",
                                home=A.HOME)
        out["ok"] = True
        return self._json(out)

    def _photo_share_post(self, u) -> None:
        """照片上传 / 保存布局 / 设为默认布局（全部仅回环）。"""
        from . import appapi as A
        from . import photocard as PC

        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机操作"}, 403)
        q = parse_qs(u.query)
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if u.path == "/__photo_share/photo":
            if n <= 0 or n > 12 * 1024 * 1024 + 1024:
                return self._json({"ok": False, "error": "照片为空或过大（上限 12 MB）"}, 413)
            raw = self.rfile.read(n) if n else b""
            aid = str((q.get("aid") or [""])[0] or "").strip()
            if not aid:
                return self._json({"ok": False, "error": "缺少活动编号"}, 400)
            try:
                w = int((q.get("w") or ["0"])[0] or 0)
                h = int((q.get("h") or ["0"])[0] or 0)
            except ValueError:
                w, h = 0, 0
            out = PC.save_photo(A.HOME, aid, raw, w, h)
            return self._json(out, 200 if out.get("ok") else 400)
        if n <= 0 or n > 256 * 1024:
            return self._json({"ok": False, "error": "参数过大或为空"}, 400)
        try:
            payload = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            if not isinstance(payload, dict):
                raise ValueError("body 必须是对象")
        except Exception as e:     # noqa: BLE001
            return self._json({"ok": False, "error": f"参数不合法：{e}"}, 400)
        if u.path == "/__photo_share/template/save":
            out = PC.save_user_template(A.HOME, payload.get("name"),
                                        payload.get("layout"))
            if out.get("ok"):
                out["templates"] = PC.templates_meta(A.HOME)
            return self._json(out, 200 if out.get("ok") else 400)
        if u.path == "/__photo_share/template/rename":
            out = PC.rename_user_template(A.HOME, payload.get("id"),
                                          payload.get("name"))
            if out.get("ok"):
                out["templates"] = PC.templates_meta(A.HOME)
            return self._json(out, 200 if out.get("ok") else 400)
        if u.path == "/__photo_share/template/delete":
            out = PC.delete_user_template(A.HOME, payload.get("id"))
            if out.get("ok"):
                out["templates"] = PC.templates_meta(A.HOME)
            return self._json(out, 200 if out.get("ok") else 400)
        layout = payload.get("layout")
        if not isinstance(layout, dict):
            return self._json({"ok": False, "error": "缺少布局"}, 400)
        if u.path == "/__photo_share/layout":
            aid = str(payload.get("aid") or "").strip()
            if not aid:
                return self._json({"ok": False, "error": "缺少活动编号"}, 400)
            out = PC.save_layout(A.HOME, aid, layout)
            return self._json({"ok": True, "layout": out})
        if u.path == "/__photo_share/default":
            out = PC.save_default(A.HOME, layout)
            return self._json({"ok": True, "layout": out})
        return self._json({"ok": False, "error": "不支持的操作"}, 404)

    def _theme_post(self) -> None:
        """切换皮肤：普通表单 POST，303 回皮肤页。"""
        from . import theme as TH

        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机操作"}, 403)
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= 1024:
                raise ValueError("参数为空")
            v = {k: x[0] for k, x in
                 parse_qs(self.rfile.read(n).decode("utf-8"),
                          keep_blank_values=True).items()}
            TH.save(str(v.get("theme") or ""))
        except (ValueError, OSError, UnicodeDecodeError) as e:
            return self._see_other("/theme?msg=" + quote(f"没切换：{e}"))
        _RENDER_CACHE.clear()
        _HOME_CACHE.update(key=None, html="", at=0.0)
        return self._see_other("/theme?msg=" + quote("已切换皮肤"))

    def _runner_post(self) -> None:
        """保存「我的跑者」形象：普通表单 303 回 /runner；fetch 调用回 JSON（含新 PNG）。"""
        from . import runnerart as RA

        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机操作"}, 403)
        ajax = (self.headers.get("X-Requested-With") == "fetch"
                or "ajax=1" in (self.path or ""))
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= 2048:
                raise ValueError("参数为空")
            v = {k: x[0] for k, x in parse_qs(
                self.rfile.read(n).decode("utf-8"),
                keep_blank_values=True).items()}
            key = str(v.get("key") or "")
            val = str(v.get("val") or "")
            if key == "reset":
                out = RA.save(RA.DEFAULTS)
            elif key in RA.DEFAULTS:
                out = RA.save({key: val})
            else:
                out = {"ok": False, "error": "没有这个选项"}
            if not out.get("ok"):
                if ajax:
                    return self._json(out, 400)
                return self._see_other("/me/runner?msg=" + quote(
                    str(out.get("error") or "没保存成功")))
        except (ValueError, OSError, UnicodeDecodeError) as e:
            if ajax:
                return self._json({"ok": False, "error": str(e)}, 400)
            return self._see_other("/me/runner?msg=" + quote(f"没保存：{e}"))
        msg = "已恢复默认形象" if key == "reset" else "已保存"
        _RENDER_CACHE.clear()
        _HOME_CACHE.update(key=None, html="", at=0.0)
        if ajax:
            return self._json({"ok": True, "spec": out.get("spec"), "msg": msg,
                               "png": RA.png_b64(out.get("spec"))})
        return self._see_other("/me/runner?msg=" + quote(msg))

    def _focus_post(self, action: str) -> None:
        """焦点首页的三个写动作：换一个 / 固定这块 / 恢复自动。

        都是普通表单 POST → 303 回首页（PRG，不依赖 JS）；只认本机回环。
        状态只有 `data/home_focus.json` 一个文件（`homefocus` 管读写），
        写完清掉首页渲染缓存，否则 120s 内回来还是旧排布。
        """
        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机操作"}, 403)
        from . import homefocus as HF

        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n < 0 or n > 2048:
                raise ValueError("参数过大")
            # 空 body 合法：`/__focus/auto` 的「恢复自动」按钮不传参数
            raw = self.rfile.read(n) if n else b""
            vals = ({k: v[0] for k, v in
                     parse_qs(raw.decode("utf-8"), keep_blank_values=True).items()}
                    if raw else {})
        except (ValueError, OSError, UnicodeDecodeError):
            return self._json({"ok": False, "error": "参数不合法"}, 400)
        if action == "event":
            # 首屏到首动作耗时（页面里的 sendBeacon 打过来）：只记毫秒数，不记内容
            if str(vals.get("k") or "") == "action":
                HF.record_event("focus_action", ms=str(vals.get("ms") or ""))
            return self._json({"ok": True})
        if action == "feedback":
            # 结论反馈：采纳 / 没用（写 decision_feedback，一条决策只留最新一次）
            from . import memory as _MEM

            res = _MEM.give_feedback(vals.get("id"), str(vals.get("verdict") or ""))
            if not res.get("ok"):
                return self._json({"ok": False,
                                   "error": res.get("error") or "没记上"}, 400)
            try:
                HF.record_event("decision_" + str(res.get("verdict") or ""),
                                id=str(res.get("decision_id") or ""))
            except Exception:          # noqa: BLE001
                pass
            # 从周复盘页点进来的回周复盘页（只认白名单，防开放重定向）
            nxt = str(vals.get("next") or "").strip()
            return self._see_other(nxt if nxt in ("/", "/weekreview") else "/")
        if action == "mute":
            # 主动洞察「以后别提醒这类」：永久静音（data/insight_state.json）
            from . import insights as _INS

            res = _INS.mute(str(vals.get("key") or ""))
            if not res.get("ok"):
                return self._json({"ok": False,
                                   "error": res.get("error") or "没记上"}, 400)
            try:
                HF.record_event("insight_mute", key=str(vals.get("key") or ""))
            except Exception:      # noqa: BLE001
                pass
            _RENDER_CACHE.clear()
            _HOME_CACHE.update(key=None, html="", at=0.0)
            return self._see_other("/")
        if action == "mode":
            # 首页样式开关：classic=固定模块首页，focus=自适应首页（默认）
            _m = str(vals.get("mode") or "").strip()
            if _m not in ("focus", "classic"):
                return self._json({"ok": False, "error": "不支持的首页样式"}, 400)
            if not HF.set_mode(_m):
                return self._json({"ok": False, "error": "没存上"}, 400)
            try:
                HF.record_event("focus_mode", mode=_m)
            except Exception:      # noqa: BLE001 - 埋点失败不影响切换
                pass
            _RENDER_CACHE.clear()
            _HOME_CACHE.update(key=None, html="", at=0.0)
            return self._see_other("/")
        if action == "rotate":
            res = HF.set_swap(str(vals.get("ctx") or ""),
                              str(vals.get("to") or ""))
        elif action == "pin":
            topic = str(vals.get("topic") or "").strip()
            res = HF.set_pinned(topic)
            if topic and res.get("ok"):
                HF.clear_swap()
        elif action == "auto":
            HF.set_pinned("")
            HF.clear_swap()
            res = {"ok": True}
        else:
            return self._json({"ok": False, "error": "不支持的操作"}, 404)
        if not res.get("ok"):
            return self._json({"ok": False, "error": res.get("error") or "没改成"}, 400)
        try:                           # 本地埋点：用户主动改了排布（失败不影响动作）
            if action == "rotate":
                HF.record_event("focus_rotate", ctx=str(vals.get("ctx") or ""),
                                to=str(vals.get("to") or ""))
            elif action == "pin":
                _tp = str(vals.get("topic") or "").strip()
                HF.record_event("focus_pin" if _tp else "focus_unpin", topic=_tp)
            elif action == "auto":
                HF.record_event("focus_auto")
        except Exception:              # noqa: BLE001
            pass
        _RENDER_CACHE.clear()
        _HOME_CACHE.update(key=None, html="", at=0.0)
        return self._see_other("/")

    def _profile_post(self) -> None:
        """保存画像（目标/频率/伤病/作息）：普通表单 POST → 303 /profile。

        只认本机回环；每项空值 = 删掉那一项（见 memory.set_profile_field）。
        """
        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机操作"}, 403)
        from . import memory as _MEM

        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n < 0 or n > 4096:
                raise ValueError("参数过大")
            raw = self.rfile.read(n) if n else b""
            vals = ({k: v[0] for k, v in
                     parse_qs(raw.decode("utf-8"), keep_blank_values=True).items()}
                    if raw else {})
        except (ValueError, OSError, UnicodeDecodeError):
            return self._json({"ok": False, "error": "参数不合法"}, 400)
        for k in _MEM.PROFILE_KEYS:
            if k in vals:
                r = _MEM.set_profile_field(k, vals.get(k))
                if not r.get("ok"):
                    return self._json({"ok": False,
                                       "error": r.get("error") or "没存上"}, 400)
        _RENDER_CACHE.clear()
        _HOME_CACHE.update(key=None, html="", at=0.0)
        return self._see_other("/profile")

    def _home_layout_post(self) -> None:
        """保存首页模块布局。

        两条通道：
        * `application/json`：设置页的拖动/箭头/勾选自动保存用，返回 JSON，
          不导航，所以滚动位置不会跳回页首；
        * 普通表单：没有 JS 时的兜底，仍走 303 PRG。
        """
        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机操作"}, 403)
        from . import homelayout as HL

        is_json = "application/json" in (
            self.headers.get("Content-Type") or "").lower()
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= 8192:
                raise ValueError("参数过大或为空")
            raw = self.rfile.read(n)
        except (ValueError, OSError):
            if is_json:
                return self._json({"ok": False, "error": "参数不合法"}, 400)
            return self._see_other("/home-layout?msg=" + quote("参数不合法"))

        if is_json:
            try:
                values = json.loads(raw.decode("utf-8") or "{}")
                if not isinstance(values, dict):
                    raise ValueError("body 必须是对象")
            except (ValueError, UnicodeDecodeError) as e:
                return self._json(
                    {"ok": False, "error": f"参数不合法：{e}"}, 400)
            if values.get("reset"):
                HL.reset()
                return self._json({"ok": True})
            # 首页卡片只改「展开/收起」：不动顺序和开关
            if "expanded" in values and not values.get("order") \
                    and not values.get("on"):
                HL.set_expanded(values.get("expanded") or [])
                return self._json({"ok": True})
            order = [str(x) for x in (values.get("order") or []) if x]
            ons = {str(x) for x in (values.get("on") or []) if x}
            move = str(values.get("move") or "")
            if move:
                direction, _, mid = move.partition(":")
                if mid in order:
                    i = order.index(mid)
                    j = i - 1 if direction == "up" else i + 1
                    if 0 <= j < len(order):
                        order[i], order[j] = order[j], order[i]
            if not ons:
                return self._json(
                    {"ok": False, "error": "至少保留一个板块"}, 400)
            try:
                # 以注册表全集算 off：调用方只传部分顺序时，没勾的模块也要关掉
                _exp = values.get("expanded") if "expanded" in values else None
                if _exp is None:
                    HL.save(order, [k for k in HL.IDS if k not in ons])
                else:
                    HL.save(order, [k for k in HL.IDS if k not in ons], _exp)
            except OSError as e:
                return self._json(
                    {"ok": False, "error": f"保存失败：{e}"}, 500)
            return self._json({"ok": True})

        try:
            values = parse_qs(raw.decode("utf-8"), keep_blank_values=True)
        except UnicodeDecodeError:
            return self._see_other("/home-layout?msg=" + quote("参数不合法"))
        if (values.get("reset") or [""])[0]:
            HL.reset()
            return self._see_other("/home-layout?msg=" + quote("已恢复默认布局"))
        order = [str(x) for x in (values.get("item") or []) if x]
        ons = {str(x) for x in (values.get("on") or []) if x}
        move = (values.get("move") or [""])[0]
        if move:
            direction, _, mid = move.partition(":")
            if mid in order:
                i = order.index(mid)
                j = i - 1 if direction == "up" else i + 1
                if 0 <= j < len(order):
                    order[i], order[j] = order[j], order[i]
        if not ons:
            return self._see_other(
                "/home-layout?msg=" + quote("至少保留一个板块"))
        try:
            HL.save(order, [k for k in HL.IDS if k not in ons])
        except OSError as e:
            return self._see_other(
                "/home-layout?msg=" + quote(f"保存失败：{e}"))
        return self._see_other("/home-layout?msg=" + quote("已保存"))

    def _files_delete(self) -> None:
        """批量删除产物。只允许本机。

        规则（能删哪些、怎么挡 `..`）在 `outfiles.delete_files` 一处，和列表用的
        是同一套判断——否则会出现「列表里有、点了删不掉」或者更糟的反过来。
        """
        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许在本机删除"}, 403)
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n > 256 * 1024:
            return self._json({"ok": False, "error": "请求过大"}, 413)
        try:
            payload = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            return self._json({"ok": False, "error": "参数不合法"}, 400)
        from . import outfiles as OF

        try:
            out = OF.delete_files(self.directory, payload.get("names") or [])
        except ValueError as e:
            return self._json({"ok": False, "error": str(e)}, 400)
        return self._json(out)

    def _compare_post(self, act: str) -> None:
        """用户对比组写操作（本地内置服务；只认回环，表单 POST）。"""
        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机操作"}, 403)
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        form = {}
        if 0 < n <= 65536:
            try:
                form = parse_qs(self.rfile.read(n).decode("utf-8", "replace"),
                                keep_blank_values=True)
            except Exception:      # noqa: BLE001
                form = {}
        from . import compareact as CA

        r = CA.handle(act, form)
        back = str(r.get("back") or "/history?mode=compare")
        if not back.startswith("/") or back.startswith("//"):
            back = "/history?mode=compare"
        msg = str(r.get("msg") or "")
        if msg:
            sep = "&" if "?" in back else "?"
            back = back + sep + urlencode({"msg": msg})
        return self._see_other(back)

    def do_POST(self) -> None:  # noqa: N802
        u = urlparse(self.path)
        if u.path.startswith("/__compare/"):
            return self._compare_post(u.path.rstrip("/").rsplit("/", 1)[-1])
        if u.path in ("/route/import", "/route/import.html"):
            return self._route_import_post()
        if u.path in ("/garmin-api", "/garmin-api.html"):
            return self._garmin_api_post()
        if u.path.startswith("/__photo_share/"):
            return self._photo_share_post(u)
        if u.path.startswith("/api/v1/"):
            token = getattr(self.server, "token", "")
            if token and not self._gate(u, token):
                return
            return self._native_post(u)
        if u.path in ("/__guide/ack", "/__guide/done"):
            # 引导状态：只认本机，且只写 data/guide.json 一个文件。
            # 两种入口：**表单**（页面上的按钮，提交后 303 回原页；不依赖 JS）
            # 和 JSON（老页面/脚本）。表单那条是 2026-12-08 之后的主力 ——
            # 引导脚本曾经被塞进 `<style>` 里执行不到，`onclick` 全哑。
            if not self._is_loopback():
                return self._json({"ok": False, "error": "只允许本机操作"}, 403)
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = 0
            raw = b""
            if 0 < n <= 8192:
                raw = self.rfile.read(n)
            ctype = str(self.headers.get("Content-Type") or "")
            is_form = "x-www-form-urlencoded" in ctype
            payload = {}
            if raw:
                try:
                    if is_form:
                        payload = {k: v[0] for k, v in
                                   parse_qs(raw.decode("utf-8", "replace"),
                                            keep_blank_values=True).items()}
                    else:
                        payload = json.loads(raw.decode("utf-8") or "{}")
                except Exception:      # noqa: BLE001
                    payload = {}
            from . import guide as _G

            back = self._guide_back(payload.get("next"), payload.get("action"))
            try:
                if u.path.endswith("/ack"):
                    key = str(payload.get("key") or "").strip()
                    if not key.startswith("tip:"):
                        return self._json({"ok": False, "error": "key 不合法"}, 400)
                    _G.mark(key)
                    _G.record("tip_ack")
                else:
                    how = str(payload.get("action") or "skip")
                    _G.mark("onboard")
                    _G.record("onboard_" + ("connect" if how == "connect" else "skip"))
            except Exception as e:      # noqa: BLE001
                return self._json({"ok": False,
                                   "error": f"{type(e).__name__}: {e}"}, 500)
            if is_form:
                return self._see_other(back)
            return self._json({"ok": True})
        if u.path == "/__storage/clean":
            # 真删。三重守卫：仅回环 / 必须带 confirm / 指纹要和刚算的一致
            # （中间有新文件进来就拒删，避免拿旧清单删新东西）。
            if not self._is_loopback():
                return self._json({"ok": False, "error": "只允许本机操作"}, 403)
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = 0
            if n <= 0 or n > 64 * 1024:
                return self._json({"ok": False, "error": "参数不合法"}, 400)
            try:
                payload = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except Exception:
                return self._json({"ok": False, "error": "参数不是合法 JSON"}, 400)
            if str(payload.get("confirm") or "") != "delete":
                return self._json({"ok": False, "error": "缺少确认"}, 400)
            parts = payload.get("parts")
            if not isinstance(parts, list):
                return self._json({"ok": False, "error": "缺少清理项"}, 400)
            from . import appapi as _A
            from . import storage
            try:
                _days = float(payload.get("days", storage.OUT_KEEP_DAYS))
            except (TypeError, ValueError):
                _days = storage.OUT_KEEP_DAYS
            try:
                r = storage.clean_apply(_A.HOME, [str(x) for x in parts],
                                        str(payload.get("fingerprint") or ""),
                                        out_days=max(0.0, min(3650.0, _days)))
            except Exception as e:      # noqa: BLE001
                return self._json({"ok": False,
                                   "error": f"{type(e).__name__}: {e}"}, 500)
            return self._json(r)
        if u.path == "/__route/note":
            # 批注带 base64 照片，body 远大于通用上限，这里自己读
            return self._route_note_post()
        if u.path.startswith("/__training/"):
            if not self._is_loopback():
                return self._json({"ok": False, "error": "只允许本机操作"}, 403)
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if not 0 < n <= 4096:
                    raise ValueError("参数过大或为空")
                values = json.loads(self.rfile.read(n).decode("utf-8"))
                token = getattr(self.server, "training_token", "")
                if not isinstance(values, dict) or not token or not isinstance(values.get("token"), str) or not hmac.compare_digest(values["token"], token):
                    return self._json({"ok": False, "error": "页面已过期，请重新打开训练导入"}, 403)
                from . import appapi as A, trainingui
                if u.path == "/__training/auth":
                    return self._json(trainingui.start_auth())
                if u.path == "/__training/recheck":
                    return self._json(A.coros_workout_check(str(values.get("import_key") or "")))
                if u.path not in ("/__training/submit", "/__training/check"):
                    return self._json({"ok": False, "error": "不支持的操作"}, 404)
                return self._json(A.coros_workout_submit(str(values.get("preview_id") or ""), u.path.endswith("/check")))
            except (ValueError, OSError) as e:
                return self._json({"ok": False, "error": str(e)}, 400)
        if u.path.startswith("/__focus/"):
            return self._focus_post(u.path.rsplit("/", 1)[-1])
        if u.path == "/__profile/save":
            return self._profile_post()
        if u.path == "/__home-layout":
            return self._home_layout_post()
        if u.path == "/__theme":
            return self._theme_post()
        if u.path == "/__runner":
            return self._runner_post()
        if u.path == "/__nap/quick":
            return self._nap_quick()
        if u.path == "/__weight/quick":
            return self._weight_quick()
        if u.path == "/__sports":
            if not self._is_loopback():
                return self._json({"ok": False, "error": "只允许本机操作"}, 403)
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if not 0 < n <= 4096:
                    raise ValueError("参数过大或为空")
                values = {k: v[0] for k, v in parse_qs(self.rfile.read(n).decode("utf-8"), keep_blank_values=True).items()}
                token = getattr(self.server, "sports_token", "")
                if not token or not hmac.compare_digest(values.get("token", ""), token):
                    return self._json({"ok": False, "error": "页面已过期，请重新打开运动设置"}, 403)
                from .sports import save_settings
                save_settings(values)
            except (ValueError, OSError) as e:
                return self._html(ui.sports_page(getattr(self.server, "sports_token", ""), str(e)))
            self.send_response(303)
            self.send_header("Location", "/sports")
            self.end_headers()
            return
        if u.path == "/__plan/quick":
            return self._plan_quick()
        if u.path == "/__plan/mark":
            return self._plan_mark()
        if u.path.startswith("/__plan/"):
            return self._plan_post(u)
        if u.path.startswith(("/__group/", "/__account/")):
            return self._group_post(u)
        if u.path.startswith("/__run/"):
            return self._run_post(u)
        if u.path == "/__nap/add":
            return self._nap_post(u)
        # 回放视频：动画页 `?export=1` 会自己逐帧 POST 上来，这里只负责收。
        if u.path.startswith(("/__frame", "/__hud", "/__done", "/__timeline", "/__diag")):
            return self._frame_post(u)
        if u.path == "/__event/gpx":
            return self._event_gpx(u)
        if u.path == "/__event/cp_ocr":
            return self._event_cp_ocr(u)
        if u.path == "/__event/gear":
            return self._event_gear(u)
        if u.path in ("/__event/target", "/__event/course", "/__event/fuel"):
            return self._event_edit(u)
        if u.path == "/__event/race":
            return self._event_race(u)
        if u.path in ("/__event/new", "/__event/import", "/__event/prev"):
            return self._event_ingest(u)
        if u.path == "/__event/delete":
            return self._event_delete(u)
        if u.path == "/__event/doc":
            return self._event_doc(u)
        if u.path == "/__event/trip":
            return self._event_trip(u)
        if u.path == "/__event/attach":
            return self._event_attach(u)
        if u.path in ("/__event/file", "/__event/file_op"):
            return self._event_file_op(u)
        if u.path == "/__event/remind":
            return self._event_remind(u)
        if u.path == "/__posture/assess":
            return self._posture_assess(u)
        if u.path == "/__posture/plan":
            return self._posture_plan(u)
        if u.path == "/__posture/clear":
            return self._posture_clear(u)
        if u.path == "/__files/delete":
            # 产物页的批量删除。放在 gate 之前反而更安全：这里自己做本机校验，
            # 不带访问码的局域网访客一律 403。
            return self._files_delete()
        if not u.path.startswith("/ai/"):
            return self._json({"ok": False, "error": "不支持的接口"}, 404)
        if not self._is_loopback():
            return self._json({"ok": False, "error": "AI 接口只允许本机调用"}, 403)

        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n > 512 * 1024:          # 对话历史再长也不该超过这个量级
            return self._json({"ok": False, "error": "请求过大"}, 413)
        raw = self.rfile.read(n) if n else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
            if not isinstance(payload, dict):
                raise ValueError("body 必须是对象")
        except Exception as e:
            return self._json({"ok": False, "error": f"参数不合法：{e}"}, 400)

        action = u.path[len("/ai/"):].strip("/") or "status"
        from . import aiapi

        try:
            out = aiapi.dispatch(action, payload)
        except Exception as e:      # dispatch 内部已兜底，这里只防万一
            out = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        return self._json(out, 200 if out.get("ok") else 400)

    # ---------------------------------------------------------------- 计划编辑
    def _font(self, name: str) -> None:
        """包内的字体文件。

        只白名单一个文件名，不做路径拼接——`../../` 这类穿越在本地服务上
        同样能读到用户目录，没必要为了通用性留个洞。
        """
        allowed = {"expedition-serif.woff2": "font/woff2"}
        ctype = allowed.get(name)
        if not ctype:
            return self._json({"ok": False, "error": "没有这个文件"}, 404)
        from . import contentpack

        f = contentpack.path(name)
        if f is None:
            # 素材是按需下发的：第一次进远征页时可能还没下完。回 404，
            # CSS 那边有系统衬线兜底，页面照常可读。
            return self._json({"ok": False, "error": "素材还没下发"}, 404)
        data = f.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        # 字体只在重打包时变，长缓存让 WebView 不必每次重新解析 1.5 MB
        self.send_header("Cache-Control", "public, max-age=31536000, immutable")
        self.end_headers()
        self.wfile.write(data)

    # 白名单：结局底图。和字体同一个理由——只认文件名，不做路径拼接，
    # 免得 `../../` 在这条本地服务上读出用户目录。
    CONTENT_TYPES = {".webp": "image/webp", ".png": "image/png",
                     ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                     ".svg": "image/svg+xml", ".woff2": "font/woff2"}

    def _content(self, name: str) -> None:
        """包内静态资源（结局底图、字体）。"""
        import os as _os
        from pathlib import Path as _P

        ctype = self.CONTENT_TYPES.get(_os.path.splitext(name)[1].lower())
        if not ctype or "/" in name or "\\" in name or name.startswith("."):
            return self._json({"ok": False, "error": "没有这个文件"}, 404)
        from . import contentpack

        f = contentpack.path(name)
        if f is None:
            return self._json({"ok": False, "error": "没有这个文件"}, 404)
        data = f.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "public, max-age=31536000, immutable")
        self.end_headers()
        self.wfile.write(data)

    def _run_page(self, q: dict) -> str:
        from . import group as G, runsui

        if not self._is_loopback():
            return runsui.empty_page("offline", "页面只能在手机上打开")
        # 页面令牌要在这里也生成：用户可能直接从「我的」点进 /run，
        # 没经过小组页。不生成的话页面能打开，但一选选项就报「页面已过期」。
        if not getattr(self.server, "group_token", ""):
            self.server.group_token = secrets.token_urlsafe(32)
        gid = 0
        try:
            gid = int((q.get("gid") or ["0"])[0])
        except (TypeError, ValueError):
            gid = 0
        if not gid:
            # 没指定组时取第一个——从「我的」点进来时不该再选一次
            lst = G.groups()
            items = lst.get("groups") or []
            gid = int(items[0]["id"]) if items else 0
        if not gid:
            return runsui.empty_page("nogroup")
        msg = (q.get("msg") or [""])[0]
        st = G.run_state(gid)
        if not st.get("ok"):
            # 三种打不开要分开引导：没登录去账号页、不是成员去建组、其余重试。
            # 直接把「HTTP 403」糊上去，玩家除了退回上一页没别的可做。
            if st.get("need_login"):
                return runsui.empty_page("login")
            err = str(st.get("error") or "")
            if "成员" in err or "小组" in err:
                return runsui.empty_page("nogroup")
            return runsui.empty_page("offline", err[:60])
        # 赛季结束就直接进结算页：玩家下次打开想看到的是结果，
        # 不是一条停在最后一幕、还在催他跑步的路线。
        if (st.get("season") or {}).get("ended"):
            return runsui.outcome_page(getattr(self.server, "group_token", ""),
                                       G.run_outcome(gid), gid)
        return runsui.run_page(getattr(self.server, "group_token", ""), msg, st, gid)

    def _run_post(self, u) -> None:
        """远征的写接口。和小组页同一套「本机 + 页面令牌 + 303 回跳」。"""
        from . import group as G

        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机操作"}, 403)
        token = getattr(self.server, "group_token", "")
        gid = 0
        note = ""
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= 65536:
                raise ValueError("参数过大或为空")
            vals = {k: v[0] for k, v in
                    parse_qs(self.rfile.read(n).decode("utf-8"),
                             keep_blank_values=True).items()}
            # gid 要**在令牌校验之前**解出来：令牌过期时也得能回到远征页
            # 显示提示，否则因为 gid 还是 0 会被踢到组列表 —— 那看起来同样像
            # 「点了一下、什么都没发生」，只是换了个页面。
            try:
                gid = int(vals.get("gid") or 0)
            except (TypeError, ValueError):
                gid = 0
            if not token or not hmac.compare_digest(vals.get("token", ""), token):
                raise PermissionError("页面已过期，请重新打开")
            act = u.path.rstrip("/").split("/")[-1]
            if u.path.rstrip("/").endswith("/camp/upgrade"):
                # 营地在远征页里，但数据存在小组库
                r = G.camp_upgrade(gid)
            elif act == "fork":
                r = G.run_fork(gid, vals.get("option") or "")
            elif act == "event":
                r = G.run_event(gid, int(vals.get("slot") or 0),
                                vals.get("option") or "")
            elif act == "trial":
                tid = vals.get("trial_id") or ""
                done = str(vals.get("done") or "") in ("1", "true", "True")
                evid, note = self._trial_evidence(gid, tid)
                r = G.run_trial(gid, tid, done, evidence=evid)
                note = note or (r.get("note") or "")
            elif act == "rescue":
                r = G.run_rescue(gid, int(vals.get("user_id") or 0))
            elif act == "target":
                r = G.run_target(gid, float(vals.get("km") or 0))
            else:
                raise ValueError("不支持的操作")
            msg = "" if r.get("ok") else (r.get("error") or "操作失败")
            if not msg and note:
                msg = note
        except PermissionError as e:
            msg = str(e)
        except (ValueError, TypeError) as e:
            msg = str(e) or "参数不对"
        except Exception as e:  # noqa: BLE001 - 网络异常不能让页面白屏
            msg = f"{type(e).__name__}: {e}"
        back = f"/run?gid={gid}" if gid else "/groups"
        sep = "&" if "?" in back else "?"
        return self._see_other(back + (sep + "msg=" + quote(msg) if msg else ""))

    def _route_import_post(self) -> None:
        """App 内导入 GPX：本机收原始字节，转给云端合并。

        为什么不在页面上直接 POST 云端：手机会话令牌在 `account` 里，页面拿
        不到也不该拿到；另外自签证书的信任只在进程内装过。走本机这一跳，
        鉴权和 TLS 都用现成的那套，页面只跟同源打交道。
        """
        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机操作"}, 403)
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if not 0 < n <= 8 * 1024 * 1024:
            return self._json({"ok": False,
                               "error": "文件为空或超过 8 MB"}, 400)
        blob = b""
        left = n
        while left > 0:
            chunk = self.rfile.read(min(1 << 20, left))
            if not chunk:
                break
            blob += chunk
            left -= len(chunk)
        from .routing import client as RC

        try:
            out = RC.import_gpx(blob)
        except Exception as e:          # noqa: BLE001 - 网络异常要回话，不能 500 白屏
            out = {"ok": False, "error": f"导入失败：{type(e).__name__}: {e}"}
        return self._json(out, 200 if out.get("ok") else 400)

    def _route_gpx(self, token: str) -> None:
        """路线的 GPX 下载。手机上没有文件，代理到云端取一份。"""
        from .routing import client as RC

        data = RC.gpx(token)
        if not data:
            return self._json({"ok": False, "error": "这条 GPX 已经过期"}, 404)
        self.send_response(200)
        self.send_header("Content-Type", "application/gpx+xml")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Disposition",
                         f'attachment; filename="route-{token}.gpx"')
        self.send_header("Cache-Control", "private, max-age=600")
        self.end_headers()
        try:
            self.wfile.write(data)
        except BrokenPipeError:
            pass

    def _note_img(self, gid: int, rid: int, nid: int) -> None:
        """批注照片。本地代理到云端，鉴权仍在云端做（组内成员才给）。"""
        from . import group as G

        ok, data, ctype = G.note_image(gid, rid, nid)
        if not ok or not data:
            return self._json({"ok": False, "error": "照片取不到"}, 404)
        self.send_response(200)
        self.send_header("Content-Type", ctype or "image/jpeg")
        self.send_header("Content-Length", str(len(data)))
        # private：这是组内可见的照片，不该被任何中间缓存留下来
        self.send_header("Cache-Control", "private, max-age=3600")
        self.end_headers()
        try:
            self.wfile.write(data)
        except BrokenPipeError:
            pass

    def _route_note_post(self) -> None:
        """批注的写接口（新建 / 删除）。

        **自己读 body**，不走 `_read_body`：照片以 base64 上送，压过的
        ~100 KB 图片转成 base64 就是 ~140 KB，超过通用请求体的上限，
        走那条路会被判「请求过大」。
        """
        import json as _js

        from . import group as G

        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机操作"}, 403)
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if not 0 < n <= 2 * 1024 * 1024:
            return self._json({"ok": False, "error": "数据过大或为空"}, 413)
        try:
            d = _js.loads(self.rfile.read(n).decode("utf-8"))
            if not isinstance(d, dict):
                raise ValueError
        except Exception:      # noqa: BLE001
            return self._json({"ok": False, "error": "参数不合法"}, 400)
        tok = getattr(self.server, "group_token", "")
        if not tok or not hmac.compare_digest(str(d.get("token") or ""), tok):
            return self._json({"ok": False, "error": "页面已过期，请重新打开"}, 403)
        try:
            gid, rid = int(d.get("gid") or 0), int(d.get("rid") or 0)
        except (TypeError, ValueError):
            return self._json({"ok": False, "error": "参数不合法"}, 400)
        if d.get("op") == "del":
            r = G.note_del(gid, rid, int(d.get("nid") or 0))
        else:
            r = G.note_add(gid, rid, d.get("x") or 0, d.get("y") or 0,
                           str(d.get("text") or ""), str(d.get("image") or ""))
        return self._json(r, 200 if r.get("ok") else 400)

    def _route_gpx(self, gid: int, rid_s: str) -> None:
        """下载一条组内共享路线的 GPX。

        文件名只用 ASCII：中文名要靠 RFC 5987 的 `filename*`，而 Android
        WebView 对它的支持不一致，下载后经常变成一串百分号。用日期+id
        反而更好认。
        """
        from . import group as G

        try:
            rid = int(rid_s)
        except ValueError:
            return self._json({"ok": False, "error": "路线 id 不合法"}, 400)
        r = G.route(gid, rid)
        if not r.get("ok"):
            return self._json(
                {"ok": False, "error": r.get("error") or "打不开这条路线"}, 404)
        rt = r.get("route") or {}
        pts = rt.get("points") or []
        if len(pts) < 2:
            return self._json({"ok": False, "error": "这条路线没有轨迹点"}, 404)
        data = _gpx_xml(rt, pts).encode("utf-8")
        day = str(rt.get("date") or "")[:10] or "route"
        name = f"RunnerCoach-{day}-{rid}.gpx"
        self.send_response(200)
        self.send_header("Content-Type", "application/gpx+xml; charset=utf-8")
        self.send_header("Content-Disposition", f'attachment; filename="{name}"')
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(data)
        except BrokenPipeError:
            pass

    def _see_other(self, url: str) -> None:
        """PRG 回跳。手机上按返回/下拉刷新不会重复提交上一次操作。"""
        self.send_response(303)
        self.send_header("Location", url)
        self.send_header("Content-Length", "0")
        self.end_headers()
        self.close_connection = True

    def _guide_back(self, nxt, action) -> str:
        """引导表单提交后回哪一页。

        模板里不写死页面（遮罩只在首页，提示条在任何 tab），所以优先用浏览器
        带的 Referer；`next` 只认站内路径 —— 拿参数直接跳是开放重定向。
        """
        cand = str(nxt or "").strip()
        if cand.startswith("//") or ":" in cand or "\\" in cand:
            cand = ""
        if not cand:
            try:
                cand = urlparse(str(self.headers.get("Referer") or "")).path
            except ValueError:
                cand = ""
        return cand if cand.startswith("/") else "/"

    def _group_csv(self, gid: int) -> None:
        """本周每人一行，给组长导到表格里看。数据只出本机，不上传。"""
        from . import group as G

        today = dt.date.today().isoformat()
        b = G.board(gid, "week", today)
        if not b.get("ok"):
            return self._json({"ok": False, "error": b.get("error") or "拉不到榜单"}, 404)
        try:
            # 每人的本周目标在 /week 的 goal_rows 里（/season 只给「我」的那一个）
            _wk = G.week(gid, today)
            _goal = ({int(r["user_id"]): float(r.get("km") or 0)
                      for r in (_wk.get("goal_rows") or [])} if _wk.get("ok") else {})
        except Exception:      # noqa: BLE001 - 导出不该因为目标读不到就失败
            _goal = {}
        _from, _to = str(b.get("from") or ""), str(b.get("to") or "")
        lines = ["昵称,本周里程 km,天数,次数,计划完成率,本周目标 km,目标完成度"]
        for x in (b.get("rows") or []):
            _km = float(x.get("distance_m") or 0) / 1000.0
            _g = _goal.get(int(x.get("user_id") or 0)) or None
            _rate = x.get("plan_rate")
            lines.append(",".join([
                '"%s"' % str(x.get("alias") or "").replace('"', '""'),
                f"{_km:.1f}", str(int(x.get("days") or 0)), str(int(x.get("acts") or 0)),
                (f"{float(_rate) * 100:.0f}%" if _rate is not None else ""),
                (f"{float(_g):g}" if _g else ""),
                (f"{min(100.0, _km / float(_g) * 100):.0f}%" if _g else ""),
            ]))
        if b.get("hidden"):
            lines.append('"#另有 %d 人关闭了共享，未列入"' % int(b["hidden"]))
        name = f"group-{gid}-{_from}-{_to}.csv"
        return self._csv("\n".join(lines), name)

    def _group_report(self, gid: int) -> dict:
        """手动上报一次。首次加入发 30 天，之后 14 天。

        顺手给「没有明细」的活动补抓一次：明细是按需懒抓的（打开详情才抓），
        骑行、走路这类不常点开的活动本来永远没有轨迹，动态里就一直是
        「无轨迹」。拿不到客户端（没登录/离线）就照旧只报里程，不阻塞。
        """
        from . import appapi as A, group as G
        from .store import Store

        store = Store(A.DB)
        client = None
        try:
            # revalidate=True：票据死了先续一次。否则这一轮补抓全是 401，
            # 动态里就一片「无轨迹」——上报里程本身不需要佳明，但剪影需要。
            client = A._client(revalidate=True)
        except Exception:      # noqa: BLE001 - 没客户端就不补抓，上报照常
            client = None
        try:
            return G.report_group(store, gid, first=not G.seen(gid, store),
                                  client=client)
        finally:
            store.conn.close()

    def _share_route(self, gid: int, act_id: str, confirmed: bool) -> dict:
        """把一条活动的轨迹传到组里。

        轨迹从本地库现读：点有 600 个，塞进表单会撞 64 KB 上限，也不该让
        浏览器经手这些坐标。所以表单只传活动 id，服务端读库、抽稀、再上传。
        """
        from . import appapi as A, group as G
        from .store import Store

        if not confirmed:
            return {"ok": False, "error": "要先勾「知道会包含位置」"}
        act_id = (act_id or "").strip()
        if not act_id:
            return {"ok": False, "error": "没选活动"}
        st = Store(A.DB)
        try:
            act = st.get_activity(act_id)
            if not act:
                return {"ok": False, "error": "本地找不到这条活动"}
            dist = int(float(act.get("distance_m") or 0))
            if dist < 3000:
                return {"ok": False, "error": "短于 3 km 的路线不收录"}
            det = st.get_detail(act_id) or {}
            # 缓存的明细是精简版：轨迹在 `track`（[[lat,lon],...]），
            # 不是云端原始的 geoPolylineDTO。build_track 在这里只会返回空。
            pts = det.get("track") or []
            if len(pts) > 600:                 # 服务端上限 800，600 够画
                pts = pts[::max(1, len(pts) // 600)][:600]
            if len(pts) < 3:
                return {"ok": False, "error": "这条活动没有轨迹"}
            return G.share_route(gid, act_id, str(act.get("name") or "")[:24],
                                 dist, str(act.get("date") or "")[:10], pts)
        finally:
            st.conn.close()

    def _trial_evidence(self, gid: int, trial_id: str) -> tuple[dict, str]:
        """给一条试炼配证据：从本周活动里抽原始分圈。

        返回 (evidence, 提示)。提示只用来解释「为什么没核验成」，不预判结论——
        结论由服务端算，这里说「达标了」就成了第二个判定点。
        """
        from . import appapi as A, group as G
        from .store import Store

        try:
            st = G.run_state(gid)
            season = (st or {}).get("season") or {}
            ev = next((e for e in ((st or {}).get("events") or [])
                       if e.get("id") == trial_id), None)
            q = (ev or {}).get("quality") or {}
            if not q or not season.get("week_from"):
                return {}, ""
            store = Store(A.DB)
            try:
                evid = G.trial_evidence(store, q,
                                        str(season["week_from"])[:10],
                                        str(season["week_to"])[:10])
            finally:
                store.conn.close()
        except Exception:            # noqa: BLE001 - 抽不到证据不该让上报失败
            return {}, ""
        if not evid:
            return {}, "本周还没同步到能核验的跑步记录，先按未核验记。"
        return evid, ""

    def _nap_quick(self) -> None:
        """首页小睡补录：JSON 写入，不跳 /nap 页。"""
        import datetime as dt

        from . import manual as MAN

        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机操作"}, 403)
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= 2048:
                raise ValueError("参数为空")
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            if not isinstance(body, dict):
                raise ValueError("body 必须是对象")
        except (ValueError, OSError, UnicodeDecodeError) as e:
            return self._json({"ok": False, "error": f"参数不合法：{e}"}, 400)
        day = str(body.get("date") or dt.date.today().isoformat())[:10]
        try:
            dt.date.fromisoformat(day)
        except ValueError:
            day = dt.date.today().isoformat()
        try:
            if body.get("del"):
                MAN.del_nap(day)
            else:
                minutes = float(body.get("minutes") or 0)
                if not 0 < minutes <= 600:
                    return self._json(
                        {"ok": False, "error": "分钟数要在 1–600 之间"}, 400)
                MAN.add_nap(day, minutes, body.get("time") or None)
        except (OSError, ValueError) as e:
            return self._json({"ok": False, "error": f"没记上：{e}"}, 500)
        _RENDER_CACHE.clear()
        _HOME_CACHE.update(key=None, html="", at=0.0)
        return self._json({"ok": True, "date": day,
                           "minutes": int(MAN.nap_of(day).get("minutes") or 0)})

    def _weight_quick(self) -> None:
        """首页手动记体重：写 body 表（source=manual），返回最新一条。"""
        import datetime as dt

        from . import body as B
        from .appapi import DB
        from .store import Store

        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机操作"}, 403)
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= 2048:
                raise ValueError("参数为空")
            payload = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            if not isinstance(payload, dict):
                raise ValueError("body 必须是对象")
            kg = float(payload.get("kg") or 0)
            if not 20 <= kg <= 300:
                return self._json(
                    {"ok": False, "error": "体重请在 20–300 kg 之间"}, 400)
        except (ValueError, OSError, UnicodeDecodeError) as e:
            return self._json({"ok": False, "error": f"参数不合法：{e}"}, 400)
        today = dt.date.today().isoformat()
        ts = dt.datetime.now().strftime("%H:%M")
        try:
            store = Store(DB)
            try:
                # 同一天手动改多次只留最后一次：否则日汇总会把手动条目做平均，
                # 用户看到 66.6 保存后变成 66.7 这种“越改越奇怪”的结果。
                store.conn.execute(
                    "DELETE FROM body WHERE date=? AND source='manual'", (today,))
                B.save(store, [{"date": today, "ts": ts, "weight_kg": round(kg, 2)}],
                       "manual")
                rows = B.selected_rows(store, days=60)
                latest = rows[-1] if rows else {}
            finally:
                store.conn.close()
        except Exception as e:      # noqa: BLE001
            return self._json({"ok": False, "error": f"没存上：{e}"}, 500)
        _RENDER_CACHE.clear()
        _HOME_CACHE.update(key=None, html="", at=0.0)
        return self._json({"ok": True,
                           "weight_kg": latest.get("weight_kg"),
                           "body_fat_pct": latest.get("body_fat_pct"),
                           "date": today, "ts": ts})

    def _nap_post(self, u) -> None:
        """补录 / 撤销一条日间小睡，回跳补录页。

        只允许回环：这一页在 App 里是本机页面，网页版走 `webapp` 的
        `/app/nap/add`（会话鉴权），两条入口最终都调 `manual.add_nap`。
        """
        from . import manual as MAN

        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机操作"}, 403)
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= 4096:
                raise ValueError("参数为空")
            v = {k: x[0] for k, x in
                 parse_qs(self.rfile.read(n).decode("utf-8"),
                          keep_blank_values=True).items()}
        except (ValueError, OSError):
            return self._see_other("/nap")
        import datetime as _dt

        date = (v.get("date") or "").strip() or _dt.date.today().isoformat()
        try:
            minutes = float(v.get("minutes") or 0)
        except (TypeError, ValueError):
            minutes = 0.0
        try:
            if (v.get("del") or "") == "1":
                MAN.del_nap(date)
            elif 0 < minutes <= 600:
                MAN.add_nap(date, minutes, v.get("time") or None)
        except OSError:
            pass
        # 补录完马上回「今日」看数字：不主动失效的话，页缓存（按数据文件
        # mtime 判）和这里的写入是同一次操作，容易撞在 120 秒 TTL 里，
        # 用户看到的是「补了没反应」。文件指纹已经包含 manual.json，
        # 这里再兜一次，保证下一屏一定是新的。
        _RENDER_CACHE.clear()
        _HOME_CACHE.update(key=None, html="", at=0.0)
        return self._see_other("/nap")

    def _group_post(self, u) -> None:
        """训练小组的写接口：登录、建组、加入、共享、上报、赛事、退出。"""
        from . import account as AC, group as G

        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机操作"}, 403)
        token = getattr(self.server, "group_token", "")
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= 65536:
                raise ValueError("参数过大或为空")
            values = {k: v[0] for k, v in
                      parse_qs(self.rfile.read(n).decode("utf-8"),
                               keep_blank_values=True).items()}
            if not token or not hmac.compare_digest(values.get("token", ""), token):
                raise PermissionError("页面已过期，请重新打开")
        except PermissionError as e:
            return self._see_other("/groups?msg=" + quote(str(e)))
        except (ValueError, OSError) as e:
            return self._see_other("/groups?msg=" + quote(str(e)))

        def as_int(v, default=0):
            try:
                return int(str(v).strip() or 0)
            except (TypeError, ValueError):
                return default

        parts = [p for p in u.path.strip("/").split("/") if p]
        msg, back = "", "/groups"
        try:
            if parts and parts[0] == "__account":
                act = parts[1] if len(parts) > 1 else ""
                acct = (values.get("account") or "").strip()
                if act == "send":
                    r = AC.send_code(acct)
                    if r.get("ok"):
                        q = {"account": acct, "sent": "1"}
                        # 从小组进来登录的，回跳后页内「返回」还要指回小组；
                        # 丢了 from 会变成「原生返回回小组、页内返回回我的」。
                        if (values.get("from") or "") == "groups":
                            q["from"] = "groups"
                        if r.get("dev_code"):
                            q["code"] = r["dev_code"]
                        return self._see_other("/account?" + urlencode(q))
                    msg, back = r.get("error") or "发送失败", "/account"
                elif act == "login":
                    # 昵称只在服务端判定为新账号时生效，老账号传了也不会被覆盖
                    r = AC.verify(acct, values.get("code"),
                                  values.get("nickname") or "")
                    if r.get("ok"):
                        return self._see_other("/groups")
                    msg = r.get("error") or "登录失败"
                    _q = {"account": acct}
                    if (values.get("from") or "") == "groups":
                        _q["from"] = "groups"
                    back = "/account?" + urlencode(_q)
                elif act == "nickname":
                    r = AC.set_nickname(values.get("nickname") or "")
                    if r.get("ok"):
                        return self._see_other(
                            "/account?" + urlencode({"msg": f"昵称已改成「{r['nickname']}」"}))
                    msg, back = r.get("error") or "改名失败", "/account"
                elif act == "logout":
                    AC.logout()
                    return self._see_other("/account")
                elif act == "delete":
                    # 注销是不可逆的：表单要勾确认，服务端也只认 confirm=1
                    if (values.get("confirm") or "") != "1":
                        raise ValueError("注销要先勾确认")
                    r = AC.delete_account()
                    if r.get("ok"):
                        return self._see_other("/me")
                    msg, back = r.get("error") or "注销失败", "/account"
                else:
                    raise ValueError("不支持的操作")
            else:
                second = parts[1] if len(parts) > 1 else ""
                if second == "create":
                    r = G.create(values.get("name"), values.get("intro"),
                                 as_int(values.get("max_members"), 20), values.get("alias"))
                    if r.get("ok"):
                        return self._see_other(f"/groups/{r['group']['id']}")
                    msg = r.get("error") or "建组失败"
                    # 失败回列表页并强制出列表：否则只有 1 个组的人会被
                    # 「单组直达」弹回组详情，错误提示连同表单一起消失
                    back = "/groups?list=1"
                elif second == "join":
                    r = G.join(values.get("code"), values.get("alias"))
                    if r.get("ok"):
                        # 需要批准的组：申请已发出但还不是成员，送去组页会看到
                        # 「你不是这个组的成员」，所以回列表并把话说清。
                        if r.get("pending"):
                            return self._see_other(
                                "/groups?list=1&msg=" + quote("申请已发出，等组长批准"))
                        return self._see_other(f"/groups/{r['group']['id']}")
                    msg = r.get("error") or "加入失败"
                    back = "/groups?list=1"
                else:
                    gid = as_int(second)
                    if not gid:
                        raise ValueError("组 id 不对")
                    act = parts[2] if len(parts) > 2 else ""
                    back = f"/groups/{gid}"
                    if act == "leave":
                        r = G.leave(gid)
                        if r.get("ok"):
                            back = "/groups"
                        else:
                            msg = r.get("error") or "退出失败"
                    elif act == "share":
                        r = G.set_share(gid, values.get("share") or "summary")
                        msg = "已保存" if r.get("ok") else (r.get("error") or "保存失败")
                        back = f"/groups/{gid}/settings"
                    elif act == "relay":
                        on = (values.get("on") or "").strip() == "1"
                        r = G.set_relayshare(gid, on)
                        if r.get("ok"):
                            msg = ("已开启：队友登录过期时可以用这台手机帮他登一次"
                                   if on else "已关闭：不再替队友登录")
                        else:
                            msg = r.get("error") or "保存失败"
                        back = f"/groups/{gid}/settings"
                    elif act == "alias":
                        r = G.set_alias(gid, values.get("alias") or "")
                        msg = (f'昵称已改成「{r.get("alias")}」' if r.get("changed")
                               else "昵称没变") if r.get("ok") \
                            else (r.get("error") or "改名失败")
                        back = f"/groups/{gid}/settings"
                    elif act == "archive":
                        # 解散是不可逆的：表单里必须勾「确认」，服务端也要求 confirm=1
                        if (values.get("confirm") or "") != "1":
                            raise ValueError("解散要先勾确认")
                        r = G.archive(gid)
                        if r.get("ok"):
                            return self._see_other(
                                "/groups?list=1&msg=" + quote("已解散这个组"))
                        msg = r.get("error") or "解散失败"
                        back = f"/groups/{gid}/settings"
                    elif act == "transfer":
                        r = G.transfer(gid, as_int(values.get("uid")))
                        msg = "已转让" if r.get("ok") else (r.get("error") or "转让失败")
                        back = f"/groups/{gid}/settings"
                    elif act == "purge":
                        # 删完这个组就不存在了，不能回 /groups/{gid}
                        r = G.purge(gid, values.get("confirm") or "")
                        if r.get("ok"):
                            return self._see_other(
                                "/groups?list=1&msg=" + quote("已彻底删除这个组"))
                        msg = r.get("error") or "删除失败"
                        back = "/groups?list=1"
                    elif act == "route_share":
                        r = self._share_route(
                            gid, values.get("act") or "",
                            (values.get("confirm") or "") == "1")
                        msg = ("路线已分享" if r.get("ok")
                               else (r.get("error") or "分享失败"))
                        back = f"/groups/{gid}/map"
                    elif act == "route_del":
                        r = G.unshare_route(gid, as_int(values.get("rid")))
                        msg = "已撤回" if r.get("ok") else (r.get("error") or "撤回失败")
                        back = f"/groups/{gid}/map"
                    elif act == "role":
                        # 任命/撤销教练。服务端只让组长调用，这里不重复判。
                        _role = values.get("role") or "member"
                        r = G.set_role(gid, as_int(values.get("uid")), _role)
                        if r.get("ok"):
                            msg = "已任命为教练" if _role == "coach" else "已撤销教练"
                        else:
                            msg = r.get("error") or "改角色失败"
                        back = f"/groups/{gid}/settings"
                    elif act == "report":
                        r = self._group_report(gid)
                        msg = (f'已上报 {r.get("saved", 0)} 天'
                               if r.get("ok") else (r.get("error") or "上报失败，已排队"))
                        back = f"/groups/{gid}/settings"
                    elif act == "goal":
                        # 目标是可选的：空着就是「只改预言」。以前这里硬要求
                        # 填 km，于是「我只想猜别人」这件事根本做不了。
                        raw = (values.get("km") or "").strip()
                        km = None
                        if raw:
                            try:
                                km = float(raw)
                            except ValueError:
                                raise ValueError("目标要是数字，单位 km") from None
                        pred = (values.get("predict") or "").strip()
                        _p = int(pred) if pred.isdigit() else None
                        r = G.set_goal(gid, km, _p, touch_predict=True)
                        if not r.get("ok"):
                            msg = r.get("error") or "保存失败"
                        elif km is not None and _p:
                            msg = f"本周目标 {r.get('km'):g} km，预言已记下"
                        elif km is not None:
                            msg = f"本周目标 {r.get('km'):g} km"
                        elif _p:
                            msg = "预言已记下"
                        else:
                            # 目标没改、也没选人 = 撤掉这周的预言（或本来就空）
                            msg = "已保存"
                    elif act == "mapshare":
                        from . import appapi as _A
                        from .store import Store as _Store

                        on = (values.get("on") or "").strip() == "1"
                        _st = _Store(_A.DB)
                        try:
                            r = G.set_mapshare(gid, on, store=_st)
                            # 刚打开就把本周已经跑过的格子推上去，不用等下次上报；
                            # 关掉时服务端已经删干净，不用再发。
                            if r.get("ok") and on:
                                from . import explore as EX

                                mm = EX.week_cell_meters(_st)
                                if mm:
                                    G.push_cells(gid, list(mm), mm)
                        finally:
                            _st.conn.close()
                        msg = ("路线共享已打开" if on else "已关闭，格子已删除") \
                            if r.get("ok") else (r.get("error") or "设置失败")
                        back = f"/groups/{gid}/map"
                    elif act == "comment":
                        # 表情和留言走同一个接口：只点了表情也要发一次空文本
                        _aid = as_int(values.get("act"))
                        if not _aid:
                            raise ValueError("找不到这条动态")
                        r = G.comment(gid, _aid,
                                      values.get("text") or "", values.get("emoji") or "")
                        if r.get("ok"):
                            # 回到**这条动态**，不是组页顶部：动态已经并进组页，
                            # 原来跳 `/feed` 会被 303 到 `#feed`，等于重新加载
                            # 整页——刚打的那条评论连同所有展开的卡片一起收起。
                            # `?open=` 让服务端把这条的评论区默认展开，滚到哪
                            # 由 KEEP_JS 记住的位置决定。
                            return self._see_other(
                                f"/groups/{gid}?open={_aid}#a{_aid}")
                        msg = r.get("error") or "发不出去"
                        back = f"/groups/{gid}?open={_aid}#a{_aid}"
                    elif act in ("comment_edit", "comment_del"):
                        # 改和删共用一张表单（按钮带 op=save / del），所以这里
                        # 先看 op 再决定走哪条。只能动自己的：服务端按 user_id
                        # 校验，别人的回 404——这里不做「是不是我的」判断。
                        _cid = as_int(values.get("id"))
                        if not _cid:
                            raise ValueError("找不到这条评论")
                        _aid = as_int(values.get("act"))
                        _del = act == "comment_del" or (values.get("op") or "save") == "del"
                        if _del:
                            r = G.comment_del(gid, _cid)
                            msg = "已删除" if r.get("ok") else (r.get("error") or "删不掉")
                        else:
                            r = G.comment_edit(gid, _cid,
                                               values.get("text") or "",
                                               values.get("emoji") or "")
                            msg = "已改好" if r.get("ok") else (r.get("error") or "改不了")
                        # 改完/删完回原动态，别把人扔回列表
                        if _aid:
                            return self._see_other(
                                f"/groups/{gid}?open={_aid}"
                                + (f"&msg={quote(msg)}" if msg and not r.get("ok") else "")
                                + f"#a{_aid}")
                    elif act == "joinmode":
                        _m = values.get("mode") or "open"
                        r = G.set_join_mode(gid, _m)
                        msg = ("已改成「需我批准」" if _m == "approve" else "已改成「扫码即入」") \
                            if r.get("ok") else (r.get("error") or "保存失败")
                        back = f"/groups/{gid}/settings"
                    elif act == "decide":
                        _u = as_int(values.get("uid"))
                        _ok = (values.get("ok") or "") == "1"
                        r = G.decide(gid, _u, _ok)
                        msg = ("已批准" if _ok else "已拒绝") if r.get("ok") \
                            else (r.get("error") or "处理失败")
                        back = f"/groups/{gid}/settings"
                    elif act == "rotate":
                        r = G.rotate(gid)
                        msg = (f'新邀请码 {r["invite_code"]}' if r.get("ok")
                               else (r.get("error") or "换码失败"))
                    elif act == "challenge":
                        # 建/结束赛事都锚回「赛事」这一块，并让错误提示就落在
                        # 那个区块里（?at=chal）：表单在页面中部，提示却渲染
                        # 在页首——不这么做的话，建失败看起来就是「点了没反应」。
                        back = f"/groups/{gid}?at=chal#chal"
                        if len(parts) > 3 and parts[3].isdigit() and parts[-1] == "close":
                            r = G.challenge_close(gid, int(parts[3]))
                            msg = "已结束" if r.get("ok") else (
                                "结束赛事失败：" + str(r.get("error") or "未知原因"))
                        else:
                            r = G.challenge_create(
                                gid, values.get("title"), values.get("kind") or "distance",
                                as_int(values.get("target")),
                                values.get("start_date") or "", values.get("end_date") or "")
                            # 前缀写「建赛事失败」而不是只给原因：`_msg` 按关键词
                            # 判红绿，光靠「标题 1–30 个字」这种句子会被渲染成
                            # 绿色的成功提示。
                            msg = "已建赛事" if r.get("ok") else (
                                "建赛事失败：" + str(r.get("error") or "未知原因"))
                    else:
                        raise ValueError("不支持的操作")
        except (ValueError, TypeError) as e:
            msg = str(e)
        except Exception as e:  # noqa: BLE001 - 网络异常不能让页面白屏
            msg = f"{type(e).__name__}: {e}"
        # back 可能带 #锚点（比如 #chal）：msg 必须拼在 # 前面，
        # 否则 query 会变成 fragment 的一部分，服务端和 JS 都读不到。
        frag = ""
        if "#" in back:
            back, frag = back.split("#", 1)
            frag = "#" + frag
        sep = "&" if "?" in back else "?"
        return self._see_other(f"{back}{sep}msg=" + quote(msg or "") + frag)

    def _plan_quick(self) -> None:
        """首页「今天改休息/恢复课表」：只写 plan_overrides，不跳计划页。"""
        import datetime as dt

        from . import appapi as A

        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机操作"}, 403)
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= 1024:
                raise ValueError("参数为空")
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            if not isinstance(body, dict):
                raise ValueError("body 必须是对象")
        except (ValueError, OSError, UnicodeDecodeError) as e:
            return self._json({"ok": False, "error": f"参数不合法：{e}"}, 400)
        today = dt.date.today().isoformat()
        rest = bool(body.get("rest"))
        try:
            if rest:
                out = A.plan_save(today, "", rest=True,
                                  note="首页一键改为休息")
            else:
                out = A.plan_clear(today)
        except Exception as e:      # noqa: BLE001
            return self._json({"ok": False, "error": f"没保存：{e}"}, 500)
        if not out.get("ok"):
            return self._json({"ok": False,
                               "error": out.get("error") or "没保存"}, 400)
        title = "休息" if rest else "训练"
        try:
            pl = A.plan(False, fetch_missing=False) or {}
            items = []
            for w in pl.get("week") or []:
                if str(w.get("date") or "") == today:
                    items = [x for x in (w.get("items") or [])
                             if not x.get("rest")]
                    break
            if not items:
                tp = pl.get("today") or {}
                if str(tp.get("date") or "") == today:
                    items = [x for x in (tp.get("items") or [])
                             if not x.get("rest")]
            if items:
                title = str(items[0].get("name") or title)
        except Exception:      # noqa: BLE001
            pass
        _RENDER_CACHE.clear()
        _HOME_CACHE.update(key=None, html="", at=0.0)
        return self._json({"ok": True, "rest": rest, "date": today,
                           "title": title})

    def _plan_mark(self) -> None:
        """今日课次「完成 / 跳过」（POST /__plan/mark）。

        只改 `data/plan_marks.json`、不改课表，所以不走 `_plan_post` 的编辑令牌
        （计划主页面上没有令牌）。仍然只许回环 POST，303 回 `/plan`。
        """
        from . import planmark as PM

        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机操作"}, 403)
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= 4096:
                raise ValueError("参数过大或为空")
            values = {k: v[0] for k, v in
                      parse_qs(self.rfile.read(n).decode("utf-8"),
                               keep_blank_values=True).items()}
        except (ValueError, OSError):
            return self._json({"ok": False, "error": "参数不对"}, 400)
        day = str(values.get("day") or dt.date.today().isoformat())[:10]
        mark = str(values.get("mark") or "").strip()
        r = PM.set_mark(day, mark)
        if not r.get("ok"):
            return self._json({"ok": False, "error": r.get("error") or "没记上"}, 400)
        nxt = str(values.get("next") or "")
        self.send_response(303)
        self.send_header("Location", nxt if nxt in ("/plan", "/") else "/plan")
        self.end_headers()

    def _plan_post(self, u) -> None:
        """计划的写接口：保存 / 生成 / 确认 / 放弃 / 推送 / 撤销 / 开关。

        全部 303 回跳（PRG）：手机上按返回、下拉刷新都不会重复提交。
        """
        from . import appapi as A

        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机操作"}, 403)
        token = getattr(self.server, "plan_token", "")
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= 65536:
                raise ValueError("参数过大或为空")
            values = {k: v[0] for k, v in
                      parse_qs(self.rfile.read(n).decode("utf-8"),
                               keep_blank_values=True).items()}
            if not token or not hmac.compare_digest(values.get("token", ""), token):
                raise PermissionError("页面已过期，请回到计划页重新打开")
        except PermissionError as e:
            return self._html(ui.plan_edit_page(token, str(e)), 403)
        except (ValueError, OSError) as e:
            return self._html(ui.plan_edit_page(token, str(e)), 400)

        act = u.path.rsplit("/", 1)[-1]
        msg, back = "", "/plan/edit"
        try:
            if act == "save":
                days = _plan_days_from_form(values)
                if not days:
                    msg = "没有可保存的改动"
                else:
                    r = A.plan_save_week(json.dumps(days, ensure_ascii=False))
                    msg = f'已保存 {r.get("saved")} 天' if r.get("ok") \
                        else (r.get("error") or "保存失败")
            elif act == "generate":
                try:
                    run_days = int(values.get("run_days") or 0)
                except ValueError:
                    run_days = 0
                try:
                    week_km = float(values.get("week_km") or 0)
                except ValueError:
                    week_km = 0.0
                A.plan_rules_set(values.get("race_deload") == "1")
                r = A.plan_generate(run_days, week_km)
                if r.get("ok") and r.get("week_km"):
                    back = "/plan/draft"
                else:
                    msg = (r.get("error") or r.get("reason")
                           or "还没有跑量可参考。可以填写每周跑量，或在今日页同步跑步记录后重试。")
            elif act == "confirm":
                r = A.plan_confirm(values.get("override") == "1")
                back = "/plan"
                msg = (f'已保存 {r.get("saved")} 天的训练安排，下周起会自动安排训练'
                       if r.get("ok") else (r.get("error") or "确认失败"))
            elif act == "discard":
                A.plan_discard()
                msg = "草稿已放弃"
            elif act == "clear":
                r = A.plan_clear()
                msg = (f'已撤销 {r.get("cleared")} 天改动' if r.get("ok")
                       else (r.get("error") or "撤销失败"))
            elif act == "rules":
                r = A.plan_rules_set(values.get("race_deload") == "1")
                msg = ("已关闭赛前减量" if r.get("race_deload") is False
                       else "已开启赛前减量") if r.get("ok") else (r.get("error") or "保存失败")
            elif act == "push":
                r = A.plan_push(False)
                back = "/plan"
                if r.get("ok"):
                    msg = (f'已发送 {r.get("created")} 节训练到佳明日历，共 {r.get("days")} 天'
                           if r.get("created") else "没有需要推送的课")
                elif r.get("need_login"):
                    msg = r.get("error") or "佳明未登录，先去「我的」登录"
                else:
                    msg = r.get("error") or "推送失败"
            else:
                return self._json({"ok": False, "error": f"不支持的操作：{act}"}, 404)
        except Exception as e:                                  # noqa: BLE001
            msg = f"{type(e).__name__}: {e}"

        self.send_response(303)
        self.send_header("Location", f"{back}?msg={quote(msg)}")
        self.end_headers()

    def _native_api(self, u) -> None:
        """`/api/v1/*`：内嵌 SPA 要的那几个接口，数据来自本机。"""
        qs = parse_qs(u.query)
        path = u.path.rstrip("/") or "/api/v1"

        def one(key: str, default: str = "") -> str:
            return (qs.get(key) or [default])[0]

        try:
            from . import native as N

            if path == "/api/v1/today":
                out = N.today(one("date") or None)
                # 记「今天用户已经打开过首页」：早上的训练提醒据此决定要不要
                # 弹——他已经看过了，再叫一遍就是噪音。放在返回之前，失败也
                # 不影响这次请求（_mark_seen 自己吞异常）。
                _mark_seen()
                return self._json(out)
            if path == "/api/v1/sync":
                return self._json(N.sync_pull(_int(one("cursor")),
                                              _int(one("window"), 35)))
            if path == "/api/v1/ui":
                # 只下发 CSS（见 garmin_cn/uipack.py）。没有就回空串，
                # 前端不用判断 404 和「空样式」的区别。
                from . import uipack

                return self._json({"ok": True,
                                   "version": uipack.current_version(),
                                   "css": uipack.current_css()})
            if path == "/api/v1/me":
                # 「我的」页的全部状态（版本 / 覆盖 / 数据源 / AI / 两个开关）。
                # 页面只排版，口径留在 native.me() 一处。
                out = N.me()
                out["user"] = {"id": 0, "nickname": "本机", "phone": ""}
                return self._json(out)
            if path == "/api/v1/event":
                # 备赛页第一层：列表 / 概览 / 检查点余量 / 补给。只读本地。
                return self._json(N.event_home(one("slug") or None))
            if path == "/api/v1/event/track":
                # 赛道轨迹（俯视图 + 剖面 + CP 对照）：慢块，页面自己带骨架屏。
                return self._json(N.track_home(one("slug") or None))
            if path == "/api/v1/account":
                # 账号页：登录状态 + 昵称。只读本机配置（外加一次 /v1/me）。
                return self._json(N.account_home())
            if path == "/api/v1/posture":
                # 体态评估页首屏：动作表 + 已评 + 方案 + 趋势。只读本地，秒回。
                return self._json(N.posture_home())
            if path == "/api/v1/ai":
                # 教练页首屏：只读本地（开关 / 快捷食物 / 今日饮食）。秒回。
                return self._json(N.ai_home())
            if path == "/api/v1/ai/weight":
                # 体重页的即时部分：折线与数字。读本地库，不联网。
                return self._json(N.ai_weight_local(_int(one("days"), 60)))
            if path == "/api/v1/ai/config":
                # 模型服务设置（key 只回显前 4 位）。关掉 AI 也要能读，
                # 否则设置页打不开、开关点不回来。
                return self._json(N.ai_config())
            if path == "/api/v1/ai/chat":
                # 对话历史：服务端存着，切页面回来还接得上。读文件，不联网。
                return self._json(N.ai_chat_history(_int(one("offset")),
                                                    _int(one("limit"), 80)))
            if path == "/api/v1/training":
                return self._json(N.training())
            if path == "/api/v1/privacy":
                return self._json(N.privacy())
            if path == "/api/v1/files":
                # 产物清单（output 里的 html / png / mp4）。列什么、怎么命名、
                # 删哪些，规则都在 `outfiles.py` 一处。
                from . import outfiles as OF

                return self._json({"ok": True,
                                   "items": OF.list_files(self.directory)})
            if path == "/api/v1/sports":
                # 运动设置（心率 / FTP / 骑行模板）。只读配置，不碰网络。
                return self._json(N.sports())
            if path == "/api/v1/groups":
                # 组是共享状态，只能在云端；本机用账号令牌代取一次，
                # 形状映射在 `groupview`（和云端网页版同一份）。
                return self._json(N.group_list())
            if path.startswith("/api/v1/group/"):
                # /api/v1/group/{gid}/board?range=week
                seg = [x for x in path.split("/") if x]
                try:
                    gid = int(seg[3])
                except (IndexError, ValueError):
                    return self._json({"ok": False, "error": "路径里没有组号"}, 400)
                if len(seg) < 5 or seg[4] != "board":
                    return self._json({"ok": False, "error": "not_found"}, 404)
                return self._json(N.group_board(
                    gid, (parse_qs(u.query).get("range") or ["week"])[0]))
            if path == "/api/v1/live":
                # 实时推送要云端会话（SSE 走 Cookie），App 只有账号令牌。
                # 这里明说「没有实时」，页面据此改成定时刷新，而不是每 3 秒
                # 重连一次把电池耗掉（EventSource 的默认重连就是 3 秒）。
                return self._json({"ok": False, "native": True, "poll": True,
                                   "error": "原生版没有实时推送，改为定时刷新"}, 200)
        except Exception as e:      # noqa: BLE001 - 接口坏了也要回 JSON，别断连
            return self._json({"ok": False,
                               "error": f"{type(e).__name__}: {e}"}, 503)
        return self._json({"ok": False, "error": "not_found"}, 404)

    def _garmin_api_post(self) -> None:
        """保存 / 测试 / 清除佳明个人 API Key。

        表单提交（不是 JSON）：这一页不需要 JS，普通 form + 303 回来就够，
        省掉「WebView 里 fetch 失败就白屏」这类问题。
        """
        if not self._is_loopback():
            return self._json({"ok": False, "error": "只允许本机配置"}, 403)
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= 8192:
                raise ValueError("参数过大或为空")
            form = parse_qs(self.rfile.read(n).decode("utf-8"))
        except (ValueError, OSError) as e:
            return self._json({"ok": False, "error": str(e)}, 400)

        from . import garmin_api as GA

        act = (form.get("action") or ["save"])[0]
        if act == "sync":
            if not GA.usable():
                return self._see_other(
                    "/garmin-api?r=fail&msg=" + quote("先保存一张可用的 Key"))
            try:
                got = GA.sync(days=7)
            except GA.ApiAuthError as e:
                return self._see_other("/garmin-api?r=fail&msg=" + quote(str(e)))
            except Exception as e:      # noqa: BLE001
                return self._see_other(
                    "/garmin-api?r=fail&msg=" + quote(f"{type(e).__name__}: {e}"))
            msg = (f"拉了 {got.get('days')} 天、{got.get('activities')} 条活动"
                   f"（{got.get('requests')} 次请求）")
            return self._see_other("/garmin-api?r=ok&msg=" + quote(msg))
        if act == "health":
            # 逐端点体检：只读，问清日汇总/睡眠/HRV/电量各有没有、解析出什么。
            # 同步只会说「成功」，拿不到时一声不响，这条是给用户（也给我）看的。
            try:
                txt = GA.health_text(GA.health())
            except Exception as e:      # noqa: BLE001
                txt = f"体检失败：{type(e).__name__}: {e}"[:160]
            bad = any(k in txt for k in ("空", "错", "缺", "读不懂"))
            return self._see_other(
                ("/garmin-api?r=fail&msg=" if bad else "/garmin-api?r=ok&msg=")
                + quote(txt))
        if act == "repair":
            # 补数：强制重拉最近 7 天（API 优先，缺的字段用会话补），
            # 完事再体检一次，把「补齐没有」如实说出来。
            from . import appapi as A

            try:
                rr = A.sync(days=7, force=True)
            except Exception as e:      # noqa: BLE001
                rr = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            ok = bool(rr.get("ok"))
            note = "已重拉最近 7 天" if ok else (
                "重拉失败：" + str(rr.get("error") or "")[:80])
            try:
                note += "；" + GA.health_text(GA.health())
            except Exception:      # noqa: BLE001 - 体检失败不影响「已重拉」这句
                pass
            return self._see_other(
                ("/garmin-api?r=ok&msg=" if ok else "/garmin-api?r=fail&msg=")
                + quote(note[:200]))
        if act == "clear":
            GA.clear()
            return self._see_other("/garmin-api?r=saved")
        key = (form.get("key") or [""])[0].strip()
        try:
            days = int((form.get("days") or ["0"])[0])
        except ValueError:
            days = 0
        if key:
            r = GA.save_key(key, days=days)
            if not r.get("ok"):
                return self._see_other(
                    "/garmin-api?r=fail&msg=" + quote(str(r.get("error") or "")))
        elif act == "test":
            return self._see_other(
                "/garmin-api?r=fail&msg=" + quote("先把 Key 粘进来"))
        if act != "test":
            return self._see_other("/garmin-api?r=saved")

        p = GA.probe()
        if p.get("ok"):
            la = p.get("last_activity") or {}
            msg = str(p.get("name") or "已连接")
            if la:
                msg += " · 最近一次：" + str(la.get("name") or "活动")
                if la.get("date"):
                    msg += "（" + str(la["date"]) + "）"
            else:
                msg += " · 还没有活动记录"
            return self._see_other("/garmin-api?r=ok&msg=" + quote(msg))
        return self._see_other(
            "/garmin-api?r=fail&msg=" + quote(str(p.get("error") or "未知错误")))

    def _see_other(self, location: str) -> None:
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.close_connection = True

    def _native_post(self, u) -> None:
        """写操作：`POST /api/v1/sync`（笔记 / 计划覆盖）、`POST /api/v1/plan/check`、
        `POST /api/v1/sports`（运动设置）。

        `plan/check` **不写盘**：它只是把草稿交给 `planedit.clean_day` 过一遍，
        让编辑页在保存前就能说清「哪儿填错了」。放在这里而不是在 JS 里再写一套
        上下限，是因为规则一分为二之后必然走样。

        `/api/v1/sports` 同理：校验在 `sports.save_settings`，旧表单页
        （`/__sports`）走的也是它。
        """
        path = u.path.rstrip("/")
        account = path.startswith("/api/v1/account/")
        ev_act = path.startswith("/api/v1/event/")
        training = path.startswith("/api/v1/training/")
        ai = path.startswith("/api/v1/ai/")
        posture = path.startswith("/api/v1/posture/")
        if not (training or ai or posture or account or ev_act) and path not in (
                "/api/v1/sync", "/api/v1/plan/check", "/api/v1/sports",
                "/api/v1/files/delete"):
            return self._json({"ok": False, "error": "not_found"}, 404)
        # 判读要带一张照片（base64）：上限单独放宽。客户端会先压到 1280px，
        # 这里留 12 MB 是给「压缩失败、原图直传」留的余量，不是鼓励原图。
        if path == "/api/v1/event/attach":
            # 附件走 base64 上传：旧页允许 20 MB，编码后约 27 MB，
            # 再留一点 JSON 与字段的余量。
            cap = 40 * 1024 * 1024
        elif path == "/api/v1/event/cp_ocr":
            # 检查点表截图：客户端已压到 1280px，12 MB 是「压缩失败、原图直传」的余量
            cap = 12 * 1024 * 1024
        elif path == "/api/v1/event/gpx":
            # GPX 是纯文本，42 km 的官方轨迹通常 1–3 MB；40 MB 是上限不是常态
            cap = 40 * 1024 * 1024
        elif posture:
            cap = 12 * 1024 * 1024
        else:
            cap = 1024 * 1024
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= cap:
                raise ValueError("请求体为空或过大")
            body = json.loads(self.rfile.read(n).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError("请求体必须是对象")
        except (ValueError, OSError) as e:
            return self._json({"ok": False, "error": str(e)}, 400)
        try:
            from . import native as N

            if ai:
                # AI 会花钱、会把健康数据发出去：和旧 /ai 页同一条闸门，只许本机。
                if not self._is_loopback():
                    return self._json(
                        {"ok": False, "error": "AI 接口只允许本机调用"}, 403)
                act = path.rsplit("/", 1)[-1]
                if act == "meal":
                    out = N.ai_meal_add(body)
                elif act == "quick":
                    # 快捷食物的增删：热量由模型估（`nutrition.quick_estimate`），
                    # 页面只传名字。会联网，所以和 AI 用同一道「只许本机」的闸。
                    out = N.ai_quick_edit(body)
                elif act == "chat":
                    out = N.ai_chat(str(body.get("text") or ""))
                elif act == "chat_clear":
                    out = N.ai_chat_clear()
                else:
                    out = N.ai_action(act, body)
                return self._json(out, 200 if out.get("ok") else 400)
            if ev_act:
                # 改目标 / 改状态都会写 events/<slug>/event.json，只许本机。
                if not self._is_loopback():
                    return self._json(
                        {"ok": False, "error": "赛事设置只允许在本机"}, 403)
                out = N.event_action(path.rsplit("/", 1)[-1], body)
                return self._json(out, 200 if out.get("ok") else 400)
            if account:
                # 登录 / 退出 / 注销都会改这台机器上的账号令牌，和小组同一条闸门：
                # 只许本机。局域网访客不该能把主人的账号退掉。
                if not self._is_loopback():
                    return self._json(
                        {"ok": False, "error": "账号操作只允许在本机"}, 403)
                out = N.account_action(path.rsplit("/", 1)[-1], body)
                return self._json(out, 200 if out.get("ok") else 400)
            if posture:
                # 照片会发给用户自己配的模型服务商：和 AI 页同一条闸门，只许本机。
                if not self._is_loopback():
                    return self._json(
                        {"ok": False, "error": "体态判读只允许在本机操作"}, 403)
                act = path.rsplit("/", 1)[-1]
                if act == "assess":
                    out = N.posture_assess(body)
                elif act == "clear":
                    out = N.posture_clear()
                else:
                    out = {"ok": False, "error": f"不支持的操作：{act}"}
                return self._json(out, 200 if out.get("ok") else 400)
            if training:
                # 导入会拿本机的高驰凭据往用户账号里写课程，和 AI 页同一条闸门：
                # 只许本机。局域网访客即便拿到访问码也不该能往里写。
                if not self._is_loopback():
                    return self._json(
                        {"ok": False, "error": "导入高驰只允许在本机操作"}, 403)
                out = N.training_action(path.rsplit("/", 1)[-1], body)
                return self._json(out, 200 if out.get("ok") else 400)
            if path == "/api/v1/files/delete":
                from . import outfiles as OF

                try:
                    out = OF.delete_files(self.directory,
                                          body.get("names") or [])
                except ValueError as e:
                    return self._json({"ok": False, "error": str(e)}, 400)
                return self._json(out)
            if path == "/api/v1/sports":
                # 和云端 `api.handle_post` 取同一个位置：请求体是
                # `{"values": {...}}`，不是裸的字段表
                out = N.sports_save(body.get("values") or body)
                return self._json(out, 200 if out.get("ok") else 400)
            if path == "/api/v1/plan/check":
                out = N.plan_check(str(body.get("date") or ""),
                                   body.get("items") or [],
                                   rest=bool(body.get("rest")),
                                   note=str(body.get("note") or ""))
                return self._json(out, 200 if out.get("ok") else 400)
            return self._json(N.sync_push(body.get("ops") or [],
                                          _int(body.get("cursor"))))
        except Exception as e:      # noqa: BLE001
            return self._json({"ok": False,
                               "error": f"{type(e).__name__}: {e}"}, 503)

    def _maybe_gzip(self, raw: bytes) -> tuple[bytes, bool]:
        """按 Accept-Encoding 压一下。小于 1 KB 的不值得压。"""
        if len(raw) <= 1024:
            return raw, False
        if "gzip" not in (self.headers.get("Accept-Encoding") or "").lower():
            return raw, False
        try:
            return gzip.compress(raw, 6), True
        except Exception:      # noqa: BLE001 - 压不了就发明文
            return raw, False

    def _send_body(self, body: bytes, ctype: str, code: int = 200) -> None:
        body, gz = self._maybe_gzip(body)
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        if gz:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass

    def _json(self, obj, code: int = 200) -> None:
        self._send_body(json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                        "application/json; charset=utf-8", code)

    def _html(self, html: str, code: int = 200) -> None:
        # 旧页面每张 100–130 KB，其中 90 KB 是同一份内联 CSS，而 WebView 每次
        # 都带 `Accept-Encoding: gzip`。压完首屏从 117 KB 降到 ~16 KB——弱网和
        # 低端机上这部分是实打实的传输与内存拷贝。
        self._send_body(html.encode("utf-8"),
                        "text/html; charset=utf-8", code)

    def _csv(self, text: str, filename: str) -> None:
        """下载一个 CSV。带 BOM：Excel 直接打开中文不乱码。"""
        body = ("\ufeff" + text).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/csv; charset=utf-8")
        self.send_header("Content-Disposition",
                         f"attachment; filename=\"{filename}\"")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass

    def _gate(self, u, token: str) -> bool:
        """返回 True 表示放行；False 表示已经自己响应过了。"""
        got = (parse_qs(u.query).get("k") or [""])[0]
        if got and hmac.compare_digest(got, token):
            # 种 cookie 后重定向掉 ?k=：地址栏不留令牌，截图/投屏不会带走
            self.send_response(302)
            self.send_header("Set-Cookie", f"gc={token}; Path=/; HttpOnly; SameSite=Lax")
            self.send_header("Location", u.path or "/")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return False
        c = SimpleCookie()
        try:
            c.load(self.headers.get("Cookie", ""))
        except Exception:
            pass
        if "gc" in c and hmac.compare_digest(c["gc"].value, token):
            return True
        body = (
            '<!doctype html><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<body style="font-family:-apple-system,BlinkMacSystemFont,\'PingFang SC\',sans-serif;'
            'padding:36px 20px;line-height:1.8;color:#EDF3FA;background:#070B12">'
            '<div style="max-width:460px;margin:0 auto;padding:20px;border-radius:18px;'
            'background:#0E1624;border:1px solid rgba(255,255,255,.075)">'
            '<h3 style="margin:0 0 8px;font-size:18px">需要访问码</h3>'
            '<p style="margin:0;color:#AFC0D6;font-size:14px">请使用电脑端生成的<b>完整访问链接</b>（含 <code>?k=…</code>）打开，'
            '或扫码访问，仅输入 IP 地址无法进入。</p></div></body>'
        ).encode("utf-8")
        self.send_response(401)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        return False

    def _send_index(self) -> None:
        # 首页不再是产物文件列表：改成「今日」概览，文件清单降级到 /files。
        self._html(home_html())

    def end_headers(self) -> None:
        if self.path.rsplit(".", 1)[-1].lower() in ("html", "htm"):
            self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, fmt: str, *args) -> None:
        # 只记路径，不记查询串（里面可能带令牌）
        sys.stderr.write("  %s %s\n" % (self.address_string(), self.path.split("?")[0]))


# 首页缓存的键：这些文件一改就重渲染。比 TTL 靠谱——同步完立刻能看到新数字，
# 又不会每次切 tab 都把 30 天指标重算一遍。
_HOME_CACHE: dict = {"key": None, "html": "", "at": 0.0}
_RENDER_CACHE: dict[str, tuple] = {}
_HOME_LOCK = threading.Lock()
_HOME_TTL = 120.0
_HOME_FILES = (
    "data/garmin.db", "data/garmin.db-wal", "data/garmin.db-shm",
    "data/sync.db", "data/plan.json",
    "data/plan_overrides.json", "data/coach_notes.json",
    "data/posture.json", "data/event.json", "data/settings.json",
    # 首页模块布局：改了顺序/显隐要立刻重新渲染，别让用户回到旧页面
    "data/home_layout.json",
    # 焦点首页的固定/换一个/今日焦点（换一个、固定、取消固定都要立刻生效）
    "data/home_focus.json",
    # 皮肤：切换后所有缓存页都要重新渲染
    "data/theme.json",
    # 引导状态：首启遮罩和页内提示都由它决定。不列进来的话，用户点了
    # 「知道了」还会在缓存页上再看见一次（2026-12-08 实测）。
    "data/guide.json",
    # 这几份也直接决定页面内容：模型配置决定体态页 hero 走哪条分支，
    # 饮食记录是首页营养行，行程规则决定赛事提醒显不显示。少一个就是
    # 「改完配置回来看见旧页面」。
    "data/llm_config.json", "data/meals.json", "data/quick_foods.json",
    "data/trip_rules.json",
    # 佳明 API key 决定「我的」那行的文案（配没配、还剩几天），少一个就是
    # 「刚配完回去看还是未配置」。
    "data/garmin_api.json",
    # 手动补录的小睡/主睡眠：直接进睡眠债和恢复度，少一个就是
    # 「补录完回来发现数字没变」（真机问过两次）。
    "data/manual.json",
)


_SEEN = {"day": ""}


def _mark_seen() -> None:
    """记一笔「今天打开过首页」。

    进程内缓存一天只写一次：首页是最高频的请求，每次都开一次 sqlite
    连接去写同一个值不值得。跨进程（网页版另起进程）会各写一次，但写的
    是同一个值，无害。
    """
    import datetime as _dt

    day = _dt.date.today().isoformat()
    if _SEEN["day"] == day:
        return
    try:
        from . import appapi as A
        from .store import Store

        st = Store(A.DB)
        try:
            st.set_meta("app_seen_day", day)
        finally:
            st.conn.close()
        _SEEN["day"] = day
    except Exception:      # noqa: BLE001 - 记账失败绝不该影响首页
        pass


def _home_stamp(home: Path) -> tuple:
    # 日期进戳：能力评估的「今日状态」按自然日滚动（与首页今日同口径），
    # 跨天即使库文件没动也要重新渲染一次，否则首页模块还停在昨天。
    out = [dt.date.today().isoformat()]
    for rel in _HOME_FILES:
        try:
            st = (home / rel).stat()
        except OSError:
            out.append(None)
            continue
        out.append((st.st_mtime_ns, st.st_size))
    return tuple(out)


def cached_page(key: str, fn) -> str:
    """按数据版本缓存任意一张服务端渲染的页面。

    `key` 里要带上路径和查询串（`plan?week=2026-11-24` 与 `/plan` 是两张页）。
    失效条件同 `home_html`：数据文件变了就重渲染，另外 120 秒兜底。
    """
    from . import appapi as A

    now = time.time()
    stamp = _home_stamp(A.HOME)
    hit = _RENDER_CACHE.get(key)
    if hit and hit[0] == stamp and now - hit[2] < _HOME_TTL:
        return hit[1]
    html = fn()
    if len(_RENDER_CACHE) > 24:      # 查询串会造出很多键，别让它无限长
        _RENDER_CACHE.clear()
    _RENDER_CACHE[key] = (stamp, html, now)
    return html


def home_html() -> str:
    """渲染「今日」，带一层按数据版本失效的缓存。

    为什么要缓存：这张页 117 KB、要算 30 天指标，切一次 tab 就重来一遍。
    真机上「今日 → 小组 → 今日」能明显看到重画。缓存的失效条件不是时间，
    而是**数据文件有没有变**（mtime+size），所以同步完不会看到旧数字。
    """
    from . import appapi as A

    stamp = _home_stamp(A.HOME)
    now = time.time()
    if (_HOME_CACHE["html"] and _HOME_CACHE["key"] == stamp
            and now - _HOME_CACHE["at"] < _HOME_TTL):
        return _HOME_CACHE["html"]
    # 服务启动时会有一个线程预热这张页（见 run_server）。两个调用方同时
    # 渲染就是白算两遍 30 天指标，所以未命中时排队，进门后再查一次缓存。
    with _HOME_LOCK:
        stamp = _home_stamp(A.HOME)
        now = time.time()
        if (_HOME_CACHE["html"] and _HOME_CACHE["key"] == stamp
                and now - _HOME_CACHE["at"] < _HOME_TTL):
            return _HOME_CACHE["html"]
        html = ui.home_page()
        _HOME_CACHE.update(key=stamp, html=html, at=now)
    return html


def run_server(root: Path, lan: bool = False, port: int = 8765,
               open_: bool = False, token: str | None = None) -> int:
    root = Path(root)
    if not root.is_dir():
        print(f"× 目录不存在：{root}")
        return 2

    host = "0.0.0.0" if lan else "127.0.0.1"
    if lan and not token:
        token = secrets.token_urlsafe(5)

    handler = partial(_Handler, directory=str(root))
    srv = None
    for p in range(port, port + 12):
        try:
            srv = ThreadingHTTPServer((host, p), handler)
            port = p
            break
        except OSError:
            continue
    if srv is None:
        print(f"× {port} 起连续 12 个端口都被占用，换个 --port")
        return 3
    srv.token = token or ""  # type: ignore[attr-defined]
    srv.daemon_threads = True

    # 首屏预热：从 loadUrl 到浏览器真的发出 `/` 请求，中间还要建进程、初始化
    # 网络栈（真机上这是几百毫秒）。这段时间用来把首页算出来，请求到达时直接
    # 读缓存——桌面 curl 看不出差别，但 Chaquopy 里编译 3000 行 ui.py 加算 30
    # 天指标是秒级的，重叠掉就是首屏少等一秒。失败一律吞掉，不影响服务。
    def _warm() -> None:
        try:
            home_html()
        except Exception:      # noqa: BLE001 - 预热失败只是没省下时间
            pass

    threading.Thread(target=_warm, name="rc-home-warm", daemon=True).start()

    # 素材（远征字体 / 结局插画）后台补。放在服务起来之后：先让首屏能开，
    # 再慢慢下那 1.7 MB。失败也不影响任何页面（有兜底）。
    try:
        from . import contentpack
        contentpack.prefetch_async()
    except Exception:      # noqa: BLE001
        pass

    q = f"?k={token}" if token else ""
    print("√ 只读看板服务已启动（关掉本窗口即停止）")
    print(f"   本机  http://127.0.0.1:{port}/{q}")
    if lan:
        ip = _lan_ip()
        print(f"   手机  http://{ip}:{port}/{q}   ← 手机连同一个 WiFi")
        print(f"   访问码 {token}")
        print("   ⚠ 同一 WiFi 下的人拿到这串地址就能看，用完请关掉")
    else:
        print("   手机看：加 --lan 重新启动，会给出局域网地址")
    print()

    if open_:
        from .sysopen import open_any

        open_any(f"http://127.0.0.1:{port}/{q}")

    try:
        from . import races_fetch

        races_fetch.start_background()
    except Exception:
        pass

    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        srv.server_close()
    return 0

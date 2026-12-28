# -*- coding: utf-8 -*-
"""路由矩阵：两端页面路由的**差集**有登记，新增路由不登记就会红。

为什么要有它
------------
「力量页不存在」那次事故：页面上出现了一个链接，可那个地址根本没有路由，
点下去 404。两端各有三十多个页面、十来个写动作，靠人记「哪些网页做了、
哪些故意不做」是记不住的；忘了就会做一半——控件在、路由没接。

所以这里做两件事：

1. `--save` 生成 `docs/路由矩阵.md`：一张表，逐行写手机端路径、网页端路径、
   状态（同源 / 网页独有 / 仅手机 / 待做）和原因。**这张表就是差集登记。**
2. `--check` 反向校验：扫 `garmin_cn/serve.py`、`server/webapp.py`、`server/web.py`、
   `server/webgroup.py` 里的静态路由字面量，凡是不在表里的报「未登记」；
   表里写了「同源」的路径也必须两端源码里都真存在（写错了同样能发现）。

不做的：不校验 POST 的业务逻辑（那是 `test_eventact` / `test_web` 的事），
只校验**路由有没有**。写动作只校验赛事那批（`eventact.KINDS` 是唯一来源）。

用法
----
    python tools/route_matrix.py --save     # 改完路由后重新生成文档
    python tools/route_matrix.py --check    # gate 里跑，有未登记就红
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

APP_SRC = ROOT / "garmin_cn" / "serve.py"
WEB_SRC = ROOT / "server" / "webapp.py"
WEBPY_SRC = ROOT / "server" / "web.py"
WEBG_SRC = ROOT / "server" / "webgroup.py"
DOC = ROOT / "docs" / "路由矩阵.md"

SAME, WEB, APP, TODO = "same", "web", "app", "todo"
STATE_LABEL = {
    SAME: "同源",
    WEB: "网页独有",
    APP: "仅手机",
    TODO: "待做",
}

# (功能, 手机端, 网页端, 状态, 说明)
# 路径里的 `{x}` 是占位；空串表示这一端没有。
MATRIX = [
    # ---- 五个 tab + 二级页 -------------------------------------------
    ("今日", "/", "/app", SAME, "`ui.home_page`，两端同一份"),
    ("历史", "/history", "/app/history", SAME, "`history.history_page`"),
    ("某天看板", "/view", "/app/view", SAME, "`history.view_page`"),
    ("计划", "/plan", "/app/plan", SAME, "`ui.plan_page`"),
    ("计划编辑", "/plan/edit", "/app/plan/edit", SAME, "写操作，两端同样鉴权"),
    ("计划草稿", "/plan/draft", "/app/plan/draft", SAME, ""),
    ("我的", "/me", "/app/me", SAME, "`ui.me_page(web=True)`"),
    ("账号", "/account", "/app/account", SAME, "`groupui.account_page`"),
    ("教练", "/ai", "/app/ai", SAME,
     "`aiui.render`，三段（今日/评估/对话）；体并在今日页，备赛→赛事页，力量→计划页"),
    ("能力画像分享图", "/ability-share", "/app/ability-share", SAME,
     "`abilityshare.build_html`；App 走原生导出，网页/本地打开自己截图"),
    ("AI 设置", "", "/app/ai/settings", WEB, "App 在教练页内直接改，没有独立页"),
    ("力量（体态）", "/posture", "/app/posture", SAME, "`postureui.render`"),
    ("赛事", "/event", "/app/event", SAME, "`eventui.render_page`"),
    ("赛事文档", "/event-doc", "/app/event-doc", SAME,
     "附件预览；网页端 PDF 用「在新窗口打开」代替 App 的原生桥"),
    ("导入高驰", "/training", "/app/training", SAME, "`trainingui.render`"),
    ("训练授权状态", "/__training/status", "", APP,
     "App 轮询本机授权结果；网页版授权是「生成链接 + 粘回调」，不需要轮询"),
    ("运动设置", "/sports", "/app/sports", SAME, "`ui.sports_page`"),
    ("佳明 API", "/garmin-api", "/app/garmin-api", SAME, "`garminapiui.render`"),
    ("隐私", "/privacy", "/app/privacy", SAME, "正文两组在 `privacytext`"),
    ("活动图", "", "/app/act", WEB, "App 直接开本机生成的 HTML 文件"),
    ("产物", "/files", "", APP, "产物在手机本地 output/，服务器没有"),
    ("跑步执行", "/run", "", APP, "App 端就限定只在手机上打开"),

    # ---- 小组 ---------------------------------------------------------
    ("小组列表", "/groups", "/w", SAME,
     "**两套渲染器**：App `groupui`、网页 `webgroup`（全站唯一没同源的地方），"
     "差异靠 `audit_ui --both` 两端各量一遍 + `test_web` 兜着"),
    ("小组详情", "/groups/{id}", "/w/g/{id}", SAME, ""),
    ("完整榜单", "/groups/{id}/board", "/w/g/{id}/board", SAME, ""),
    ("六件衫", "/groups/{id}/shirts", "/w/g/{id}/shirts", SAME, ""),
    ("Bingo", "/groups/{id}/bingo", "/w/g/{id}/bingo", SAME, ""),
    ("足迹图", "/groups/{id}/map", "/w/g/{id}/map", SAME, ""),
    ("动态流", "/groups/{id}/feed", "/w/g/{id}/feed", SAME,
     "App 302 到组页锚点 #feed"),
    ("赛事挑战", "/groups/{id}/challenge/{cid}",
     "/w/g/{id}/challenge/{cid}", SAME, ""),
    ("组设置", "/groups/{id}/settings", "", APP, "网页版没做（成员/审批/解散）"),
    ("跑量审计", "/groups/{id}/audit", "", APP, "网页版没做"),
    ("单条路线", "/groups/{id}/route/{n}", "", APP, "网页版没做路线详情"),
    ("导出 CSV", "/groups/{id}/export.csv", "", APP, "网页版没做导出"),
    ("远征摘要", "", "/w/g/{id}/exp", WEB, "网页只有摘要，交互在 App 里做"),

    # ---- 网页独有：账号体系与数据源 -----------------------------------
    ("登录", "", "/app/login", WEB, "全站唯一登录入口，`next=` 回跳"),
    ("退出", "", "/app/logout", WEB, "清 `rc_tok`"),
    ("连接数据源", "", "/app/connect", WEB, "App 在「我的」页内联操作"),
    ("体重数据源", "", "/app/body", WEB, "小米/华为，App 在「我的」页内联"),
    ("底图 Key", "", "/app/amap", WEB, "高德 Key，App 在底图页内填"),
    ("导入登录态", "", "/app/import", WEB, "把手机上的登录态导到网页"),
    ("手动同步", "", "/app/sync", WEB, "App 用 JobScheduler 自动补传"),
    ("同步状态", "", "/app/sync/status", WEB, "页面轮询它画进度"),
    ("删凭据", "", "/app/forget", WEB, "只删网页侧保存的凭据"),

    # ---- 静态资源 -----------------------------------------------------
    ("页面内容", "/content/{name}", "/app/static/{name}", SAME,
     "同一批文件，网页改了前缀"),
    ("活动附件", "/event-file/{slug}/{name}", "/app/event-file/{slug}/{name}",
     SAME, "RFC 5987 中文名"),
    ("底图文件", "/basemap/{name}", "/app/basemap/{name}", SAME, ""),
    ("字体", "/fonts/{name}", "", APP, "网页版字体内联在 CSS 里"),
    ("媒体", "/media/{name}", "", APP,
     "回放素材在手机本地；网页版自己的那份在 `/app/data/media/`"),
    ("数据文件", "/data/{name}", "", APP, "本机数据库，不给网页"),
    ("PWA 清单", "", "/app/manifest.webmanifest", WEB, ""),
    ("Service Worker", "", "/app/sw.js", WEB, ""),
    ("PWA 图标", "", "/app/icon-{name}.png", WEB, ""),
    ("上传通道", "", "/app/upload/{kind}", WEB, "raw body，赛事附件在用"),

    ("画像与记忆", "/profile", "/app/profile", SAME,
     "`ui.profile_page`：目标/频率/伤病/作息 + 近 14 天结论与反馈"),
    ("周复盘", "/weekreview", "/app/weekreview", SAME,
     "`weekreview.render`：本周 3 条建议 → 回应 → 下周只调一件事"),
    ("照片海报编辑器", "/photo-share", "", APP,
     "`photoeditor.render`：实测实拍底图 + 组件拖动/裁切（仅本机 WebView）"),
    ("照片海报成图", "/photo-share/export", "", APP,
     "成图纯 HTML（桌面预览）；App 走原生 renderToPng 截同一份"),
    ("照片海报底图", "/photo-share/photo/{name}", "", APP,
     "`data/photos/share/` 派生 JPEG（≤2048、去 EXIF/GPS）"),
    ("照片海报组件刷新", "/photo_share/widgets", "", APP,
     "切脱敏档位重算轨迹/日期等组件 HTML"),
    ("照片海报套模板", "/photo_share/template", "", APP,
     "换组件排布+蒙版（经典/晨跑日常/比赛日/越野爬升），保留底图与文字"),
    ("照片海报复位", "/photo_share/reset", "", APP,
     "恢复默认模板（保留底图）"),
    ("照片海报全息形态", "/photo_share/holo", "", APP,
     "`photocard.holo_update`：按形态参数/脱敏档位重算全息模板叠加 SVG（仅本机）"),

    # ---- 二级页与导出画布（2026-12-25 补齐登记，零新增路由） ------------
    ("同类训练对比", "/compare", "/app/compare", SAME,
     "`compare.compare_page`，A/B/指标走查询参数"),
    ("帮助", "/help", "/app/help", SAME,
     "`guide.help_page`；App 把 `/app/help` 当旧链接别名收在同一处理分支"),
    ("换皮肤", "/theme", "/app/theme", SAME,
     "`ui.theme_page`；App 仅回环（只改本机界面的皮肤偏好）"),
    ("年报", "/year", "/app/year", SAME,
     "`yearui.render`，12 屏故事；App 走本机库，网页按用户库渲染"),
    ("年报单屏卡", "/year/card/{n}", "/app/year/card/{n}", SAME,
     "长按/截图保存的静态屏（1080×1350 PNG 按需生成）"),
    ("年报一图流", "/year/poster.png", "/app/year/poster", SAME,
     "年度总成绩单 1080×1920；App 出 PNG（缓存名带 yearcard.REV），网页出同份静态海报 HTML"),
    ("年报一图流别名", "/year/poster", "", APP,
     "与 /year/poster.png 同一路由（dir=year 本地页面直链）"),
    ("小睡补录", "/nap", "/app/nap", SAME, "`ui.nap_page`"),
    ("路线规划", "/route", "/app/route", SAME,
     "`routeui.render`；规划走 `routing.client` 云端接口"),
    ("导入路线", "/route/import", "/app/route/import", SAME,
     "GPX 导入页（体校 `routeui.import_page`，两端同一套）"),

    # ---- 仅手机：本机统计/界面偏好 ------------------------------------
    ("帮助（App 旧别名）", "/app/help", "", APP,
     "旧链接仍落到帮助页；网页端 `/app/help` 本身是主路径"),
    ("连接数据源（旧别名）", "/connect", "", APP,
     "303 回 `/me`；网页端 `/app/connect` 是独立页（见上）"),
    ("首页布局", "/home-layout", "", APP,
     "只改本机界面偏好（板块与顺序），仅回环；网页版不做"),
    ("存储占用", "/storage", "", APP,
     "统计的是手机本机目录，网页没有产物/离线包"),
    ("首页远程模块", "/__block/{key}", "", APP,
     "首页懒加载片段（AI / 小组），同源取回原地替换；仅回环"),
    ("存储清理预检", "/__storage/clean/plan", "", APP,
     "只读列出「将删什么」；执行是 POST，需指纹一致"),
    ("存储体检", "/__storage/report", "", APP,
     "只读磁盘报告（重复文件/缓存），仅回环"),

    # ---- 仅网页：按用户存储的报表与授权页 -----------------------------
    ("月报", "", "/app/monthly", WEB,
     "网页版渲染月报画布；App 用导出长图/分享卡（不在页面里看）"),
    ("周报", "", "/app/weekly", WEB,
     "同上；App 的周报是导出分享图"),
    ("语言", "", "/app/lang", WEB,
     "网页版按登录用户存语言偏好；App 在「我的」行内切"),
    ("语言预览", "", "/app/lang/preview", WEB,
     "切之前先看一段示例文案"),
    ("华为健康", "", "/app/huawei", WEB,
     "授权页；App 在「我的 → 账号与数据」内联操作"),
    ("华为健康回调", "", "/app/huawei/callback", WEB,
     "授权回跳（换 token 并触发一次同步）"),

    # ---- 接口与内部 ---------------------------------------------------
    ("接口", "/api/v1/{name}", "/api/v1/{name}", SAME,
     "网页由 `server/api` 转发到同一份 `native`"),
    ("接口根", "", "/api", WEB,
     '`app.py` 的 `_p0 == "/api"` 分流到 `api.handle`（App 那边没有这层）'),
    ("删产物接口", "/api/v1/files/delete", "/api/v1/files/delete", SAME,
     "网页接了这个接口，但网页没有产物页（见「产物」行）"),
    ("计划自检接口", "/api/v1/plan/check", "/api/v1/plan/check", SAME, ""),
    ("健康检查", "/__ping", "", APP, "App 启动前确认本机服务应答"),
    ("自动同步", "/__sync/today", "", APP, "打本机同步；网页用 /app/sync"),
    ("产物进度", "/__progress", "", TODO, "P2-2：网页要 /app/progress?job="),
    ("旧版界面", "/next", "/next", SAME,
     "两端都 302 回各自首页（App → /，网页 → /app），旧书签不留死链"),

    # ---- 网页端独有、由 `app.py` 前置分流的 ---------------------------
    ("公开分享页", "", "/s/{token}", WEB,
     "别人打开就能看图；noindex、90 天过期，服务端不做 HTML→PNG"),
    ("应用内更新", "", "/v1/{kind}/latest", WEB,
     "`/v1/app/latest` 与 `/v1/code/latest`，App 自己来取"),
    ("轨迹回放", "", "/app/replay", WEB,
     "和 App 同一份播放器；视频在浏览器里用 WebCodecs 编码，服务端只发一页"),
    ("回放素材", "", "/app/data/{dir}/{name}", WEB,
     "只放行 basemaps/media/motion_cache/thumbs 四个目录，支持 Range"),
    ("回放素材库", "", "/app/clips", WEB,
     "网页版加照片/视频的唯一入口（App 是「我的 → 回放素材」浮层）；"
     "上传走 `/app/upload/clip`，删走 `/app/clips/del`，没有裁剪"),
    ("视频数据面板", "", "/app/overlay", WEB,
     "自拍视频铺满 + 整场路线进度/配速/心率/步频；导出走浏览器 WebCodecs，"
     "带 ±120 秒时钟校准（手机与手表不一定对得上）"),
]

# ---- 写动作（POST）：同一条业务两个入口，只校验赛事那批 ---------------
# (动作, 手机端, 网页端, 说明)
POSTS = [
    ("新建/切换赛事", "/__event/new", "/app/event/new", ""),
    ("上一场", "/__event/prev", "/app/event/prev", ""),
    ("导入赛事", "/__event/import", "/app/event/import", ""),
    ("目标", "/__event/target", "/app/event/target", ""),
    ("补给", "/__event/fuel", "/app/event/fuel", ""),
    ("赛道", "/__event/course", "/app/event/course", ""),
    ("成绩", "/__event/race", "/app/event/race", ""),
    ("行程", "/__event/trip", "/app/event/trip", ""),
    ("预订提醒", "/__event/remind", "/app/event/remind", ""),
    ("装备", "/__event/gear", "/app/event/gear", ""),
    ("删除赛事", "/__event/delete", "/app/event/delete", ""),
    ("赛事文档", "/__event/doc", "/app/event/doc", ""),
    ("传附件", "/__event/attach", "/app/upload/event-file", "网页走 raw 上传通道"),
    ("附件改名/删除", "/__event/file_op", "/app/event/file_op",
     "动作名三处统一（页面/URL/kind）"),
    ("导入 GPX", "/__event/gpx", "", "**网页未接**：不渲染控件"),
    ("规程截图 OCR", "/__event/cp_ocr", "", "**网页未接**：不渲染控件"),
    ("运动设置保存", "/__sports", "/app/sports", ""),
    ("焦点换一个", "/__focus/rotate", "/app/focus/rotate",
     "焦点首页：只对当前情境生效；网页走 native 子进程写用户目录"),
    ("焦点固定", "/__focus/pin", "/app/focus/pin", "焦点首页：固定/取消固定焦点"),
    ("焦点恢复自动", "/__focus/auto", "/app/focus/auto", "焦点首页：清掉固定与换一个"),
    ("焦点计时埋点", "/__focus/event", "/app/focus/event",
     "焦点首页：首屏到首动作 sendBeacon，只记毫秒数"),
    ("首页样式开关", "/__focus/mode", "/app/focus/mode",
     "自适应首页 / 经典首页 互切（home_focus.json mode）"),
    ("结论反馈", "/__focus/feedback", "/app/focus/feedback",
     "采纳 / 没用 → memory.decision_feedback"),
    ("洞察静音", "/__focus/mute", "/app/focus/mute",
     "主动洞察「以后别提醒这类」→ data/insight_state.json"),
    ("保存画像", "/__profile/save", "/app/profile/save",
     "写 memory.user_profile；空值 = 删掉那一项"),
    ("计划动作", "/__plan/{act}", "/app/plan/{act}", ""),
    ("计划推送", "/__plan/push", "/app/plan/push", ""),
    ("体态评估", "/__posture/assess", "/app/posture/assess", ""),
    ("体态计划", "/__posture/plan", "/app/posture/plan", ""),
    ("体态清除", "/__posture/clear", "/app/posture/clear", ""),
    ("训练授权", "/__training/auth", "/app/training/auth", ""),
    ("训练提交", "/__training/submit", "/app/training/submit", ""),
    ("训练检查", "/__training/check", "/app/training/check", ""),
    ("训练复查", "/__training/recheck", "/app/training/recheck", ""),
    ("训练完成", "", "/app/training/finish", "网页独有：收尾清理"),
    ("账号改名", "/__account/nickname", "/app/account/nickname", ""),
    ("退出账号", "/__account/logout", "/app/account/logout", ""),
    ("删账号", "/__account/delete", "/app/account/delete", ""),
    ("体重源保存", "", "/app/body/{act}", "网页独有"),
    ("教练动作", "/ai/{act}", "/ai/{act}", "网页转发到同一份 `native`"),
    ("删产物", "/__files/delete", "", "网页没有产物页"),
    ("跑步动作", "/__run/{act}", "", "只在手机上"),
    ("小组动作", "/__group/{act}", "/w/g/{id}/{act}", "网页在 webgroup 里"),
    ("批注取图", "/groups/{id}/route/{n}/note/{i}/img", "", "手机本地代理"),
    ("上传海报底图", "/__photo_share/photo", "", "raw JPEG；服务端只收校验过的派生图"),
    ("保存海报布局", "/__photo_share/layout", "", "写 data/photo_share/<aid>.json"),
    ("设为默认海报布局", "/__photo_share/default", "", "写 data/photo_share.json（不含照片）"),
    ("保存自定义海报模板", "/__photo_share/template/save", "", "写 data/photo_share_templates.json（只存组件+蒙版，最多 10 套）"),
    ("重命名自定义海报模板", "/__photo_share/template/rename", "", "只改 name"),
    ("删除自定义海报模板", "/__photo_share/template/delete", "", "删一条；已有活动草稿不受影响"),
]


# --------------------------------------------------------------- 源码提取
def _slice(text: str, start: str, end: str) -> str:
    """截取 `start` 到 `end` 之间——只扫路由那一段，别把别处的字符串全捞进来。"""
    i = text.index(start)
    j = text.index(end, i)
    return text[i:j]


def _vars(seg: str, var: str, drop_empty: bool = False) -> tuple[set[str], set[str]]:
    """从一段代码里抠 `var == "x"` / `var in (…)` / `var.startswith("x")`。

    返回 (精确路由, 前缀路由)。前缀单独放，因为 `/groups/` 这种不能用精确
    匹配去比——它代表一整棵子树。
    `drop_empty` 给 `web.py` 用：那里 `path in ("", "/w")` 的空串是「根路径
    兜底」，不能当成网页端有一个 `/` 首页（网页首页是 `/app`）。
    """
    exact = set(re.findall(rf'{var} == "([^"]*)"', seg))
    for grp in re.findall(rf"{var} in \(([^)]*)\)", seg):
        exact |= set(re.findall(r'"([^"]*)"', grp))
    prefix = set(re.findall(rf'{var}\.startswith\("([^"]*)"\)', seg))
    if drop_empty:
        exact.discard("")
    return {_clean(p) for p in exact}, {_clean(p) for p in prefix}


def _clean(p: str) -> str:
    """归一化：`.html` 别名、`/index.html`、空串。"""
    if p in ("", "/", "/index", "/index.html"):
        return "/"
    return p[:-5] if p.endswith(".html") else p


def app_routes() -> tuple[set[str], set[str]]:
    text = APP_SRC.read_text(encoding="utf-8")
    seg = _slice(text, "def _do_GET", "def _basemap")
    exact, prefix = _vars(seg, "u.path")
    # 教练页走的是类常量 `_AI_PAGES = ("/ai", "/ai.html")`，不是字面量判断。
    m = re.search(r"_AI_PAGES\s*=\s*\(([^)]*)\)", text)
    if m:
        exact |= {_clean(p) for p in re.findall(r'"([^"]*)"', m.group(1))}
    return exact, prefix


def web_routes() -> tuple[set[str], set[str]]:
    seg = _slice(WEB_SRC.read_text(encoding="utf-8"), "def handle_get", "def _flat")
    exact, prefix = _vars(seg, "path")
    # 小组列表页 / 二级页在 web.py 里，`path in ("", "/w")` 的空串要丢掉。
    seg2 = _slice(WEBPY_SRC.read_text(encoding="utf-8"), "def handle_get",
                  "def handle_post")
    e2, p2 = _vars(seg2, "path", drop_empty=True)
    # `/api/v1/*` 网页端由 `server/api/__init__.py` 分发（app 侧是 serve 里那段）。
    api = (ROOT / "server" / "api" / "__init__.py")
    if api.is_file():
        e3, p3 = _vars(api.read_text(encoding="utf-8"), "path")
        e2 |= e3
        p2 |= p3
    return exact | e2, prefix | p2


def web_front_routes() -> tuple[set[str], set[str]]:
    """`server/app.py` 的前置分流（变量 `_p0`）：/app、/next、/api、/s。

    `/app` `/api` 已经由 `webapp.py`、`server/api/` 覆盖，这里补上
    `/s/<token>`（公开分享页）和 `/next`——它们在这层就 return 了，不进 webapp。
    """
    text = (ROOT / "server" / "app.py").read_text(encoding="utf-8")
    return _vars(text, "_p0", drop_empty=True)


def webgroup_routes() -> set[str]:
    """`/w/g/{id}` 之后的分支：`head == "board" and len(rest) == 1` 这种。"""
    seg = _slice(WEBG_SRC.read_text(encoding="utf-8"), "def handle(", "def _expedition")
    out = {"/w/g/{id}"}
    for name in re.findall(r'head == "([a-z]+)" and len\(rest\) == 1', seg):
        out.add(f"/w/g/{{id}}/{name}")
    if 'head == "challenge" and len(rest) == 2' in seg:
        out.add("/w/g/{id}/challenge/{cid}")
    return out


# --------------------------------------------------------------- 匹配
def _static_prefix(p: str) -> str:
    """`/groups/{id}/board` → `/groups/`（占位符之前的静态部分）。"""
    i = p.find("{")
    return p if i < 0 else p[:i]


def _hit(pattern: str, route: str, prefix: bool = False) -> bool:
    """矩阵里的路径（可含 `{x}`）是否覆盖源码里的一条路由。

    `prefix=True` 表示源码那条是 `startswith("/groups/")` 这种前缀判断：
    矩阵只要写了它底下的任一子路径（`/groups/{id}/board`）就算登记。
    """
    if not pattern:
        return False
    if pattern == route:
        return True
    if "{" in pattern:
        rx = "^" + re.sub(r"\{[^}]+\}", "[^/]+", pattern) + "/?$"
        if re.match(rx, route):
            return True
        # 前缀型：`/groups/` 对应矩阵里 `/groups/{id}/board` 的静态前缀
        if _static_prefix(pattern).rstrip("/") == route.rstrip("/"):
            return True
        return prefix and pattern.startswith(route)
    # 精确路径：`/next` 与 `/next/`、`/content/{name}` 与 `/content/` 都算同一条
    if pattern.rstrip("/") == route.rstrip("/"):
        return True
    return prefix and pattern.startswith(route)


def _registered(route: str, patterns: list[str], prefix: bool = False) -> bool:
    """一条源码路由是否被矩阵里某行登记过。"""
    return any(_hit(p, route, prefix) for p in patterns)


# --------------------------------------------------------------- 文档
def render_doc() -> str:
    lines = [
        "# 路由矩阵（自动生成，别手改）",
        "",
        "由 `python tools/route_matrix.py --save` 生成。`--check` 会扫源码，",
        "**新增路由不登记就报红**——这是「点下去 404」那类事故的机器防线。",
        "",
        "状态：**同源**（两端都有一份，同一套模板）/ **网页独有** / "
        "**仅手机**（网页不做，写了原因）/ **待做**（该做还没做）。",
        "",
        "## 一、页面与静态资源",
        "",
        "| 功能 | 手机端 | 网页端 | 状态 | 说明 |",
        "|---|---|---|---|---|",
    ]
    for name, a, w, st, note in MATRIX:
        lines.append(f"| {name} | {a and '`' + a + '`' or '—'} "
                     f"| {w and '`' + w + '`' or '—'} | {STATE_LABEL[st]} | {note} |")

    lines += ["", "## 二、两端的差集（这一节就是「为什么不一样」的答案）", ""]
    for st, title in ((WEB, "只在网页端"), (APP, "只在手机端"),
                      (TODO, "该做还没做")):
        rows = [(n, a, w, note) for n, a, w, s, note in MATRIX if s == st]
        lines += [f"### {title}", "", "| 功能 | 手机端 | 网页端 | 原因 |",
                  "|---|---|---|---|"]
        for n, a, w, note in rows:
            lines.append(f"| {n} | {a and '`' + a + '`' or '—'} "
                         f"| {w and '`' + w + '`' or '—'} | {note} |")
        lines.append("")

    lines += ["## 三、写动作（POST）", "",
              "同一件业务两个入口，业务代码只有一份（赛事走 `eventact.act`，"
              "其余走同一个子进程）。", "",
              "| 动作 | 手机端 | 网页端 | 说明 |", "|---|---|---|---|"]
    for name, a, w, note in POSTS:
        lines.append(f"| {name} | {a and '`' + a + '`' or '—'} "
                     f"| {w and '`' + w + '`' or '—'} | {note} |")
    lines.append("")
    return "\n".join(lines)


# --------------------------------------------------------------- 校验
def check() -> int:
    a_exact, a_prefix = app_routes()
    w_exact, w_prefix = web_routes()
    e0, p0 = web_front_routes()
    w_exact |= e0
    w_prefix |= p0
    w_group = webgroup_routes()

    app_pats = [a for _, a, _w, _s, _n in MATRIX if a]
    web_pats = [w for _n, _a, w, _s, _note in MATRIX if w]
    a_all = sorted(a_exact | a_prefix)
    w_all = sorted(w_exact | w_prefix | w_group)

    bad = 0

    # 1) 源码里有、矩阵没登记 —— 这是最危险的方向（新页面没人知道它存在）
    for route in a_all:
        if not _registered(route, app_pats, prefix=route in a_prefix):
            print(f"× 手机端路由未登记：{route}")
            bad += 1
    for route in w_all:
        if not _registered(route, web_pats, prefix=route in w_prefix):
            print(f"× 网页端路由未登记：{route}")
            bad += 1

    # 2) 矩阵写了「两端都有」，源码里却找不到 —— 写了但没做
    for name, a, w, st, _n in MATRIX:
        if st != SAME:
            continue
        if a and not any(_hit(a, r, prefix=r in a_prefix) for r in a_all):
            print(f"× 「{name}」手机端路径在 serve.py 里找不到：{a}")
            bad += 1
        if w and not any(_hit(w, r, prefix=r in w_prefix) for r in w_all):
            print(f"× 「{name}」网页端路径在 webapp/web/webgroup 里找不到：{w}")
            bad += 1

    # 3) 赛事写动作：`eventact.KINDS` 是唯一来源，表里必须一个不少
    from garmin_cn import eventact

    listed = {a.rsplit("/", 1)[-1] for _n, a, _w, _note in POSTS
              if a.startswith("/__event/")}
    for kind in eventact.KINDS:
        if kind not in listed:
            print(f"× 赛事动作未登记：{kind}（eventact.KINDS 里有）")
            bad += 1

    # 4) 网页端赛事写动作：`handle_post` 里必须有 `/app/event/` 的前缀分流，
    #    否则页面上点了没反应（P0-2 之前就是这个状态）。
    seg = WEB_SRC.read_text(encoding="utf-8")
    post = seg[seg.index("def handle_post"):]
    if '"/app/event/"' not in post:
        print("× 网页端 handle_post 没有 /app/event/ 前缀分流")
        bad += 1

    if bad:
        print(f"\n{bad} 处不一致。新增/删除路由后跑一次："
              f"python tools/route_matrix.py --save")
        return 1
    print(f"√ 路由矩阵一致：手机端 {len(a_all)} 条、网页端 {len(w_all)} 条，"
          f"登记 {len(MATRIX)} 行页面 / {len(POSTS)} 个写动作")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="两端路由矩阵与差集登记")
    ap.add_argument("--save", action="store_true", help="生成 docs/路由矩阵.md")
    ap.add_argument("--check", action="store_true", help="校验源码路由是否都登记")
    a = ap.parse_args()
    if not (a.save or a.check):
        print("用法：--save 生成文档 / --check 校验")
        return 2
    if a.save:
        DOC.write_text(render_doc(), encoding="utf-8", newline="\n")
        print(f"√ 已生成 {DOC.relative_to(ROOT)}（{len(MATRIX)} 行页面、"
              f"{len(POSTS)} 个写动作）")
        if not a.check:
            return 0
    return check()


if __name__ == "__main__":
    raise SystemExit(main())

# -*- coding: utf-8 -*-
"""给 App / 图形界面调用的接口层（不依赖终端，不打印进度条）。

为什么要有这一层
----------------
`cli.py` 的每个 cmd_* 都是「读 argparse → print 一堆 → return 退出码」，
Android 里既看不到 stdout、也不该靠退出码判断成功。这里把同样的流程重写成
「进 dict、出 dict」，异常一律转成 `{"ok": false, "error": "..."}`。

三条设计约定
------------
1. **不落密码**。`login()` 成功只保留 `data/session.json` 会话，config 里只记邮箱。
   App 那边把密码存进 Android Keystore，每次启动时传进来续期——Python 侧不留。
2. **不做交互**。需要邮箱验证码时返回 `need_mfa`，由界面再调 `submit_mfa()`。
3. **不假设有浏览器**。`card_html()` 只出 HTML，PNG 由 WebView 自己截。
   返回的 `width/height` 是 HTML 布局基准，`export_*` 是成品 9:16 画幅契约
   （见 `exportspec.py`）：旧 APK 只读前者，新 APK 两个都用。

命令行用法（调试用）：
    py -3 -m garmin_cn.appapi status
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import sys
import threading
import time
import zipfile
from pathlib import Path

from . import __version__
from . import fetch as _fetch
from . import i18n as I18N
from .auth import AuthError, GarminCNAuth, MfaRequired
from .client import GarminCNClient, SessionExpired
from .exportspec import BG_ACT, BG_CARD, TALL_MIN_LAPS


def _spec(trim: bool = False, height: int | None = None, *,
          tall: bool = False, act: bool = False, follow: bool = False,
          max_h: int | None = None) -> dict:
    """导出契约：底色跟着当前皮肤走。

    活动图与看板的深色底不一样（#0F1319 / #12161B），浅色主题下都取皮肤的
    bg——否则浅色页面配深色边，成品四周会留一圈黑。
    """
    from . import exporttheme as ET
    from . import theme as TH

    pal = ET.palette(TH.current())
    return export_spec(pal["bg_act"] if act else pal["bg"],
                       trim=trim, height=height, tall=tall, max_h=max_h)
from .exportspec import spec as export_spec
from .metrics import derive
from .store import Store
from .sync import SyncService
from .sports import family as sport_family

# 数据放哪：桌面/ Termux 用项目目录；APK 里代码在只读的 assets 里，
# 由 Kotlin 侧在启动 Python 前设 GARMIN_HOME 指到 filesDir。
_env_home = os.environ.get("GARMIN_HOME")
HOME = Path(_env_home).expanduser() if _env_home else Path(__file__).resolve().parent.parent
DB = HOME / "data" / "garmin.db"
OUT = HOME / "output"
CONFIG = HOME / "config.json"

for _d in (HOME / "data", OUT):
    try:
        _d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass

# 验证码是一次性的，`login()` 到 `submit_mfa()` 之间必须复用同一个 auth 实例
_pending: dict = {"auth": None}


# ---------------------------------------------------------------- 内部
def _cfg() -> dict:
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except Exception:
        return {}


def lang() -> str:
    """界面语言：`zh`（默认）或 `en`。

    和 simple_mode 一样存 config.json：它也是「这台设备怎么用」的偏好。
    只认这两个值，旧配置/手改坏了都退回中文，页面不会因为一个错字变空白。
    """
    value = str(_cfg().get("lang") or "").strip().lower()
    return value if value in ("zh", "en") else "zh"


def set_lang(value: str) -> dict:
    value = str(value or "").strip().lower()
    if value not in ("zh", "en"):
        return {"ok": False, "error": "不支持的语言"}
    cfg = _cfg()
    cfg["lang"] = value
    try:
        CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        CONFIG.chmod(0o600)
    except Exception as e:
        return {"ok": False, "error": f"写不进配置：{e}"}
    return {"ok": True, "lang": value}


def focus_action(action: str, ctx: str = "", to: str = "", topic: str = "",
                 k: str = "", ms: str = "") -> dict:
    """焦点首页的写动作（网页版 `/app/focus/*` 走 native 子进程调这里）。

    和 App 本机 `/__focus/*` 同一套状态与埋点：rotate=只对 ctx 生效的「换一个」，
    pin=固定/取消固定，auto=恢复自动，event=首屏到首动作耗时（k=action&ms=...）。
    """
    from . import homefocus as HF

    act = str(action or "").strip()
    ctx, to, topic = str(ctx or "").strip(), str(to or "").strip(), str(topic or "").strip()
    if act == "rotate":
        res = HF.set_swap(ctx, to)
        if res.get("ok"):
            HF.record_event("focus_rotate", ctx=ctx, to=to)
        return res
    if act == "pin":
        res = HF.set_pinned(topic)
        if res.get("ok"):
            if topic:
                HF.clear_swap()
            HF.record_event("focus_pin" if topic else "focus_unpin", topic=topic)
        return res
    if act == "auto":
        HF.set_pinned("")
        HF.clear_swap()
        HF.record_event("focus_auto")
        return {"ok": True}
    if act == "event":
        if str(k or "") == "action":
            HF.record_event("focus_action", ms=str(ms or ""))
        return {"ok": True}
    if act == "mode":
        # 首页样式开关（网页版 /app/focus/mode）：mode 放在 topic 位传
        _m = str(topic or "").strip()
        if _m not in ("focus", "classic"):
            return {"ok": False, "error": "不支持的首页样式"}
        if not HF.set_mode(_m):
            return {"ok": False, "error": "没存上"}
        HF.record_event("focus_mode", mode=_m)
        return {"ok": True}
    if act == "mute":
        # 主动洞察静音（key 放在 topic 参数里传：native 桥只收字符串位置参数）
        from . import insights as _INS

        res = _INS.mute(topic)
        if res.get("ok"):
            HF.record_event("insight_mute", key=topic)
        return res
    return {"ok": False, "error": "不支持的操作"}


def memory_action(action: str, payload: str = "") -> dict:
    """画像 / 结论反馈的写动作（网页版 `/app/profile/save`、`/app/focus/feedback`
    经 native 子进程调这里；和 App 本机同一套 memory 表）。

    `payload` 是 JSON 字符串（native 桥只传字符串参数）：
      feedback → {"id": 结论编号, "verdict": "adopted" | "useless"}
      profile  → {key: value, ...}（空串 = 删掉那一项）
    """
    import json as _J

    try:
        p = _J.loads(payload or "{}") or {}
    except (TypeError, ValueError):
        p = {}
    if not isinstance(p, dict):
        p = {}
    from . import memory as MEM

    act = str(action or "").strip()
    if act == "feedback":
        return MEM.give_feedback(p.get("id"), str(p.get("verdict") or ""))
    if act == "profile":
        hit = False
        for k in MEM.PROFILE_KEYS:
            if k in p:
                r = MEM.set_profile_field(k, p.get(k))
                if not r.get("ok"):
                    return r
                hit = True
        if not hit:
            return {"ok": False, "error": "没有要保存的画像项"}
        return {"ok": True}
    return {"ok": False, "error": "不支持的操作"}


def runner_state() -> dict:
    """「我的跑者」当前形象：spec + 72×86 PNG（base64），给网页版和原生壳读。"""
    from . import runnerart as R

    spec = R.current()
    return {"ok": True, "spec": spec, "png": R.png_b64(spec)}


def runner_save(key: str = "", val: str = "") -> dict:
    """保存「我的跑者」形象里的一项（`key="reset"` 恢复默认）。

    存 `HOME/data/runner.json`，和 theme.json 一样是每人一份；网页版走
    `_api_call(uid, "native", {"fn": "runner_save", ...})`，App 走本机表单
    `POST /__runner`（直接调 `runnerart.save`）。
    """
    from . import runnerart as R

    key = str(key or "")
    val = str(val or "")
    if key == "reset":
        out = R.save(R.DEFAULTS)
    elif key in R.DEFAULTS:
        out = R.save({key: val})
    else:
        out = {"ok": False, "error": "没有这个选项"}
    if not out.get("ok"):
        return out
    spec = out.get("spec") or R.current()
    return {"ok": True, "spec": spec, "png": R.png_b64(spec)}


def set_theme(name: str) -> dict:
    """换界面皮肤。网页版走这条（App 自己走 `/__theme` 本机表单）。

    皮肤只存在 `HOME/data/theme.json` 一个文件里，所以两边共用一份判断：
    App 换了，网页打开就是同一套配色（渲染子进程的 GARMIN_HOME 是同一个人）。
    """
    from . import theme as T

    try:
        return T.save(str(name or "").strip())
    except Exception as e:      # noqa: BLE001 - 名字非法/写不进都回一句话
        return {"ok": False, "error": str(e)}


def theme_state() -> dict:
    from . import theme as T

    return {"ok": True, "theme": T.current(), "all": [t["id"] for t in T.THEMES]}


def lang_state() -> dict:
    """给原生壳读的语言状态（启动时同步 tab 文案）。"""
    return {"ok": True, "lang": lang()}


def simple_mode() -> bool:
    """简洁模式：教练页只留「今日 / 体重」，备赛 / 力量 / 对话这些入口都不出现。

    读的是 config.json，不另开文件——它本来就是「这台设备怎么用」的偏好。
    """
    return bool(_cfg().get("simple_mode"))


def set_simple_mode(on: bool) -> dict:
    cfg = _cfg()
    cfg["simple_mode"] = bool(on)
    try:
        CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        CONFIG.chmod(0o600)
    except Exception as e:
        return {"ok": False, "error": f"写不进配置：{e}"}
    return {"ok": True, "simple_mode": bool(on)}


def simple_toggle() -> dict:
    """「我的」页那个开关：只翻一下，不改别的配置。"""
    return set_simple_mode(not simple_mode())


def simple_state() -> dict:
    """只读状态，给原生底部导航用。

    简洁模式下「小组」tab 要一起藏起来：这个模式下留的就是「今日 / 教练 /
    历史 / 我的」四个，再多一个主打功能反而让"简洁"名不副实。原生那边
    启动时读一次、切换时再读一次。
    """
    return {"ok": True, "simple_mode": simple_mode()}


def _remember_email(email: str) -> None:
    """只记邮箱，不记密码。"""
    cfg = _cfg()
    cfg["email"] = email
    cfg.pop("password", None)          # 老版本留下的明文密码，顺手清掉
    try:
        CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        CONFIG.chmod(0o600)
    except Exception:
        pass


def _client(email: str | None = None, password: str | None = None,
            revalidate: bool = False,
            min_interval: float = 0.5) -> GarminCNClient:
    from .net import Net

    auth = GarminCNAuth(HOME)
    net = Net(auth.session_path, min_interval=min_interval)
    ok = bool(net.get_cookie("JWT_WEB") or net.get_cookie("SESSIONID"))

    # 有票据不等于票据还有效：Garmin 的 JWT 几小时就会失效，服务端直接 401。
    # 旧版只看「有没有」，于是带着死票据跑完整轮同步才失败，用户看到的就是
    # 「关掉再开一刷新就要重新登录」。这里先花一次轻量请求验一下，失效且
    # 本地存了凭据就当场续期，不用再让用户手输密码。
    if ok and revalidate:
        if not auth.ensure_session():
            # JWT 几小时就过期，但 SSO 会话还在的话能自己续回来（不碰密码）。
            # 以前这里直接落到「用密码重登」，现在密码要人机验证，所以必须先
            # 试这条免密码的路，否则每次 JWT 到期都会弹一次登录框。
            ok = auth.renew()
        if ok:
            # 校验/续期过程中服务端可能轮换过 Cookie，重新从磁盘读一次最新值
            net = Net(auth.session_path, min_interval=min_interval)

    # 票被服务端清掉了，但 SSO 会话还在（浏览器托管登录后很常见）：先免密码续
    # 一次。少了这一步会直接落到「还没有登录，或会话已过期」——用户明明刚登录过，
    # 却被要求再登一次。
    if not ok and auth.has_sso_session():
        ok = auth.renew()
        if ok:
            net = Net(auth.session_path, min_interval=min_interval)

    if not ok and email and password:
        auth.login(email, password)      # 可能要验证码，交给上层处理
        net = Net(auth.session_path, min_interval=min_interval)
        ok = bool(net.get_cookie("JWT_WEB") or net.get_cookie("SESSIONID"))

    if not ok:
        # 带上具体原因：只说「会话已过期」时，用户看到「我的」页明明写着已登录
        # 就会以为 App 在乱报。last_verify 里有 HTTP 码或异常类型。
        _why = str(getattr(auth, "last_verify", "") or "").strip()
        raise AuthError("还没有登录，或会话已过期" + (f"（{_why}）" if _why else ""))
    return GarminCNClient(net)


def _renew_client(revalidate: bool = False,
                  min_interval: float = 0.5):
    """票已经死了时，**免密码**续一次并返回新的 client；续不上返回 None。

    为什么要有它
    ------------
    「有票」≠「票还能用」。`JWT_WEB` 只有几小时，`_client()` 默认只看本地
    Cookie 有没有，于是票死了它照样返回一个 client，要等真正发请求才拿到
    401（`SessionExpired`）。这条路以前只在同步里补过（先 `renew()` 再重试），
    其它取数入口全靠用户自己救：刷新计划提示「会话过期」→ 用户去点登录
    （点击登录做的就是续签）→ 立刻又能用。用户看到的就成了「为什么不能自动」。

    所以把那段逻辑提成公共的，**只在已经失败之后调用**：正常路径一次请求
    都不多付。`renew()` 本身不碰密码（靠 SSO 会话 Cookie），续不上说明 SSO
    也过期了/佳明要求人机验证，那一步只能人来做。
    """
    try:
        if not GarminCNAuth(HOME).renew():
            return None
    except Exception:      # noqa: BLE001 - 续签失败就是「需要人登一次」，不抛
        return None
    try:
        return _client(revalidate=revalidate, min_interval=min_interval)
    except Exception:      # noqa: BLE001
        return None


# 佳明续签登记给统一取数层：新入口走 fetch.call / fetch.first 时不用再自己接续签
# （以前 38 处引用各写一遍，漏一次就表现成「会话过期，去点一次登录」）。
_fetch.register_renew("garmin", _renew_client)


def _login_hint(err: object = "") -> str:
    """「需要登录」这句话该怎么说。

    能续却没续上时别喊「未登录」——用户会以为密码丢了、去翻账号，而其实
    只是这一次网络没通。反过来 SSO 真的过期了，就得说清「需要人登一次」，
    否则他会一直点刷新。
    """
    if _garmin_renewable():
        return "佳明这次没连上，稍后会自动重试"
    return "佳明登录已过期，去「我的 → 佳明」登录一次即可恢复"


def _today(store: Store) -> dict:
    """一眼能用的今日摘要，给 App 首页用。算不出来就返回空壳，不抛。"""
    try:
        from .coach import brief as _brief

        res = derive(store, dt.date.today().isoformat())
        r = res.get("readiness") or {}
        s = (_brief(res) or {}).get("session") or {}
        return {
            "date": res.get("date"),
            "readiness": r.get("score"),
            "level": r.get("level"),
            "session": s.get("type") or s.get("title"),
            "flags": len(res.get("flags") or []),
        }
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}


# ---------------------------------------------------------------- 桥
# Kotlin 侧只调这一个函数：名字 + JSON 参数数组 → JSON 字符串。
# 为什么不直接 callAttr 再转 map：Chaquopy 不支持把 dict 转成 java.util.Map 接口，
# 会抛 "Cannot convert dict Object to java.util.Map"；而 JSON 是字符串，
# 两边都不用做类型映射，嵌套结构也不会丢。
_API = {
    "env_info", "status", "login", "submit_mfa", "sync", "sync_range",
    "dashboard", "card_html", "ability_card_html", "act_card_html", "expedition_card_html",
    "photo_share_html",
    "monthly_html", "monthly_data", "pain_save", "pain_get", "pain_list",
    "grid_html", "week_html", "week_data",
    "year_poster_html", "year_card_html", "race_report_html",
    "runs", "activities", "days_index",
    "history_stats", "backfill_next",
    "plan", "plan_week", "plan_save", "plan_save_week", "plan_clear",
    "plan_overrides", "plan_generate", "plan_draft", "plan_confirm",
    "plan_discard", "plan_rules", "plan_rules_set",
    "plan_renew", "plan_push", "plan_push_clear", "plan_push_info", "plan_target",
    "set_amap_key", "start_server", "recent", "read_html",
    "db_export", "db_import", "diag_text", "diag_clear", "apk_fetch",
    "motion_html", "motion_status", "motion_cleanup", "motion_audio",
    "panel_html", "panel_plan", "panel_commit", "clips_restore",
    "clips_list", "clips_add", "clips_remove", "clips_reprobe",
    "clips_remove_many", "clips_update",
    "set_llm_config", "get_llm_config", "ai", "ai_toggle", "simple_toggle",
    "simple_state", "lang_state", "set_lang", "theme_state", "set_theme",
    "runner_state", "runner_save",
    "focus_action", "memory_action",
    "mi_status", "mi_login", "mi_captcha", "mi_send_code", "mi_verify_code",
    "mi_logout", "mi_sync", "mi_pending_info", "mi_login_captcha",
    "mi_pending_clear", "mi_prepare_login", "mi_pend_unsend",
    "hw_status", "hw_import", "hw_login", "hw_probe", "hw_sync", "hw_logout",
    "hw_login_start", "hw_login_finish", "hw_login_cancel",
    "hwhealth_status", "hwhealth_login_start", "hwhealth_login_finish",
    "hwhealth_login_cancel", "hwhealth_sync", "hwhealth_logout",
    "body_sources", "body_set_source", "check_update",
    "account_info", "garmin_logout", "garmin_adopt", "data_source",
    "garmin_renew_prepare",
    "coros_status", "coros_login", "coros_logout", "coros_sync",
    "coros_mcp_status", "coros_mcp_login_url", "coros_mcp_finish",
    "coros_mcp_pending_info",
    "coros_mcp_sleep", "coros_mcp_logout",
    "coros_workout_preview", "coros_workout_submit", "coros_workout_check",
    "keep_status", "keep_login", "keep_logout", "keep_sync",
    "meal_today", "meal_add", "meal_estimate",
    "calendar_list",
    "bg_catch_up", "bg_status", "note_notify", "notify_state",
}

# 模型接口配置（App「设置」写入）：未来的 AI 点评等功能从这里读。
# key 属敏感信息：落盘 0600，get 时打码，永不整串返回。
LLM_CONFIG = HOME / "data" / "llm_config.json"


def set_llm_config(base_url: str = "", api_key: str = "", model: str = "") -> dict:
    """保存模型接口配置（兼容老 APK 的三参数形式，内部转发到 llm 模块）。

    新版走「模型服务」页面（ai 页面的设置抽屉），那份配置在
    `data/llm_config.json`（0600），字段更全（模式/供应商/平台地址/令牌）。
    这里保留是让旧版 APK 的「设置」菜单不至于报「没有这个接口」。
    """
    from . import llm as L

    L.save_config(base_url=base_url.strip(), api_key=api_key.strip(), model=model.strip())
    return {"ok": True, "configured": L.is_configured()}


def ai_toggle() -> dict:
    """「我的」页的 AI 总开关：只翻开关，不动 provider / key / 模型。

    关掉后 aiapi 会拒绝所有要花钱的动作，但配置保留——重新打开不用重填。
    """
    from . import llm as L

    cfg = L.load_config()
    on = not bool(cfg.get("ai_enabled", True))
    L.save_config(ai_enabled=on)
    cfg = L.load_config()
    return {"ok": True, "ai_enabled": on, "configured": L.is_configured(cfg)}


def get_llm_config() -> dict:
    """读回模型接口配置；key 只给前 4 位 + 长度，方便确认配没配对。"""
    from . import llm as L

    return L.public_config()


def ai(action: str = "status", payload_json: str = "{}") -> dict:
    """AI 能力的统一入口（名字 + JSON 参数），与 serve 的 /ai/* 同一套动作。"""
    from . import aiapi

    try:
        payload = json.loads(payload_json or "{}")
        if not isinstance(payload, dict):
            raise ValueError("payload 必须是 JSON 对象")
    except Exception as e:
        return {"ok": False, "error": f"参数不合法：{e}"}
    return aiapi.dispatch(str(action or "status"), payload)

from .sports import RUN_TYPES as _RUN_TYPES


def call(name: str, args_json: str = "[]") -> str:
    """按名字调用上面这些接口，参数与结果都走 JSON。

    `args_json` 是 JSON 数组，例如 `[30, "a@b.com", "pwd"]`。
    永远返回一个 JSON 对象，失败也带 ok=false，不往外抛。
    """
    if name not in _API:
        return json.dumps({"ok": False, "error": f"没有这个接口：{name}"}, ensure_ascii=False)
    try:
        args = json.loads(args_json or "[]")
        if not isinstance(args, list):
            raise ValueError("args 必须是 JSON 数组")
    except Exception as e:
        return json.dumps({"ok": False, "error": f"参数不合法：{e}"}, ensure_ascii=False)
    try:
        return json.dumps(globals()[name](*args), ensure_ascii=False)
    except Exception as e:
        # 异常在 App 里只表现为一句 toast，用户复述不清。留一份到 diag.log，
        # 「我的 → 诊断日志」能一键复制，远程排查才有依据。
        from . import diag

        diag.log_exc(f"api:{name}", e)
        return json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}"},
                          ensure_ascii=False)


# ---------------------------------------------------------------- 环境
def env_info() -> dict:
    from . import video
    from .card import can_shot
    from .sysopen import is_termux

    return {
        "ok": True,
        "python": sys.version.split()[0],
        "home": str(HOME),
        "platform": "android" if is_termux() else sys.platform,
        "can_shot": can_shot(),
        "ffmpeg": bool(video.ffmpeg()),
        "data": str(DB),
        "output": str(OUT),
    }


def status(with_today: bool = True) -> dict:
    try:
        store = Store(DB)
        st = store.stats()
    except Exception as e:
        return {"ok": False, "error": f"数据库打不开：{type(e).__name__}: {e}"}

    # 会话判定抽成 _garmin_session_ok()：计划页也要用它决定显示哪个推送入口，
    # 两处各写一份迟早会不一致。
    session_ok = _garmin_session_ok()

    # `with_today=False`：首页自己会 `derive` 一次，别再算第二遍（首屏渲染
    # 少一次 30 天指标计算）。App 顶栏要 `today`，那边保持默认 True。
    today_info = (_today(store) if (with_today and st.get("days")) else None)
    last_sync = store.get_meta("last_sync")
    # 只接了高驰的账号没有 `last_sync`，界面「上次同步」就剩一个空串
    # （2026-11-28 用户看到的「上次同步 」后面什么都没有）。两个都取出来。
    # **必须在这里取**：函数后半段 store 已经关了（下面会 close）。
    last_sync_coros = store.get_meta("last_sync_coros")
    # 「补全历史」是后台慢慢往前挪的游标：退到下限之前都算还欠着。
    # 下限不再固定 8 年，而是数据源里最早那条活动（缓存值，这里不联网探测）。
    _cursor = store.get_meta(BACKFILL_META)
    try:
        _cur_day = dt.date.fromisoformat(str(_cursor)) if _cursor else None
    except ValueError:
        _cur_day = None
    _earliest = _earliest_cached(store)
    need_bf = (_cur_day is None
               or _cur_day > _backfill_floor(dt.date.today(), _earliest))
    # 高驰单独一条游标：以前只有佳明会补历史，高驰用户刷新多少次都只有 30 天
    if _coros_session_ok():
        _c_cur = store.get_meta(COROS_BACKFILL_META)
        try:
            _c_day = dt.date.fromisoformat(str(_c_cur)) if _c_cur else None
        except ValueError:
            _c_day = None
        _c_ear = store.get_meta(COROS_EARLIEST_META)
        if (_c_day is None
                or _c_day > _backfill_floor(dt.date.today(), _c_ear)):
            need_bf = True
    try:
        store.conn.close()
    except Exception:
        pass

    # 官方 API 密钥是第三条通道：它没有会话，`logged_in` 永远是 False。
    # App 的「下拉同步」和首启登录框以前只认 `logged_in`，于是**只配了 key
    # （没存密码——那正是用 key 的目的）的机器一拉就弹登录框**，明明能同步。
    # 把这条判据显式交出去，让界面按「有没有可用数据源」判断，而不是按会话。
    try:
        from . import garmin_api as _GA_S

        _api = _GA_S.state()
        _api_set = bool(_api.get("has_key"))
        _api_exp = bool(_api.get("expired"))
        _api_left = _api.get("days_left")
    except Exception:      # noqa: BLE001 - 读不到 key 就当没有，不影响状态页
        _api_set, _api_exp, _api_left = False, False, None

    return {
        "ok": True,
        "logged_in": session_ok,
        "email": _cfg().get("email"),
        # 只用 API key 的机器：这三个字段是它「接通过佳明」的唯一凭据。
        # 分开给「配过」和「过期」，界面才能说对那句话——过期的 key 该去换一张，
        # 不是去登录（佳明登录页强制人机校验，这类机器根本登不进去）。
        "api_key": _api_set,
        "api_expired": _api_exp,
        "api_days_left": _api_left,
        "days": st.get("days", 0),
        "activities": st.get("activities", 0),
        "first": st.get("first"),
        "last": st.get("last"),
        "last_sync": last_sync,
        "last_sync_coros": last_sync_coros,
        "today": today_info,
        "needs_backfill": need_bf,
        # 数据源里最早一条活动的日期（空 = 还没有记录）；界面用它说明「补到哪为止」
        "earliest_record": _earliest or "",
    }


# ---------------------------------------------------------------- 登录
def login(email: str, password: str) -> dict:
    if not email or not password:
        return {"ok": False, "error": "邮箱和密码都要填"}

    auth = GarminCNAuth(HOME)
    try:
        result = auth.login(email, password)
    except MfaRequired:
        _pending["auth"] = auth
        _remember_email(email)
        return {"ok": True, "need_mfa": True,
                "message": "Garmin 把验证码发到了注册邮箱（也翻一下垃圾箱）"}
    except AuthError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    _pending["auth"] = None
    _remember_email(email)
    p = result.get("profile") or {}
    name = " ".join(x for x in (p.get("displayName"), p.get("fullName")) if x) or email
    return {"ok": True, "need_mfa": False, "name": name}


def _clear_login_nag() -> None:
    """手动重连成功后清掉提示节流戳。

    自动同步的提醒是「同一源 24 小时内只弹一次」；用户按提示重连好了，下一次
    真过期应该立刻还能提醒，而不是被上一次的戳压住。
    """
    try:
        store = Store(DB)
        try:
            store.set_meta("login_nag", "")
        finally:
            store.conn.close()
    except Exception:      # noqa: BLE001 - 清不掉不影响登录
        pass


# ---------------------------------------------------------------- 隐藏 WebView 续签（App 前台）
# 原生 `SilentGarmin` 在 onResume 调 `garmin_renew_prepare` 起隐藏 WebView 换票，
# 成功/失败都回到 `garmin_adopt`。这个账本记「这一次续签什么时候开始的、成了没」：
#   - 首屏自动同步会跟它并发（sync 遇 AuthError 时 `wait_silent_renew` 等几秒再重试一次）；
#   - 失败原因落 diag（原来只在 logcat，远程看不出是超时/被挑战/校验没过）；
#   - 成功时把保鲜账本（garmin_ka.json）改回 ok，界面不再说「不能自动续签」。
_SILENT = {"at": 0.0, "ok_at": 0.0, "fail_at": 0.0, "logged_at": 0.0}


def _silent_pending() -> bool:
    at = float(_SILENT.get("at") or 0.0)
    if not at:
        return False
    return (float(_SILENT.get("ok_at") or 0.0) < at
            and float(_SILENT.get("fail_at") or 0.0) < at
            and time.time() - at < 55.0)


def wait_silent_renew(timeout: float = 6.0) -> bool:
    """隐藏 WebView 正在续签时等它落盘：等到了新会话返回 True，否则 False。

    只在**已经失败一次**之后调（sync 的 AuthError 分支）：正常路径不等待。
    隐藏 WebView 不是严格 25 秒超时——两轮尝试 + 页面加载可能拖到一分钟，
    所以 pending 的窗口取 55 秒；调用方自己控制最多等几秒。
    """
    if not _silent_pending():
        return False
    end = time.time() + max(0.0, float(timeout))
    while time.time() < end:
        at = float(_SILENT.get("at") or 0.0)
        if float(_SILENT.get("ok_at") or 0.0) >= at:
            return True
        if float(_SILENT.get("fail_at") or 0.0) >= at:
            return False
        time.sleep(0.15)
    at = float(_SILENT.get("at") or 0.0)
    return float(_SILENT.get("ok_at") or 0.0) >= at


def _silent_stale_check() -> None:
    """上一次隐藏 WebView 续签没回音（超时/被杀）：惰性补一条 diag。只记一次。"""
    at = float(_SILENT.get("at") or 0.0)
    if not at or float(_SILENT.get("ok_at") or 0.0) >= at \
            or float(_SILENT.get("fail_at") or 0.0) >= at \
            or float(_SILENT.get("logged_at") or 0.0) == at:
        return
    if time.time() - at < 55.0:
        return
    _SILENT["logged_at"] = at
    try:
        from . import diag as _dg

        _dg.log("garmin.silent", "隐藏 WebView 续签超时：没等到新 JWT（被挑战/卡登录页/无 SSO 会话）")
    except Exception:      # noqa: BLE001
        pass


def _silent_mark_fail(why: str) -> None:
    at = float(_SILENT.get("at") or 0.0)
    if at and float(_SILENT.get("ok_at") or 0.0) < at \
            and float(_SILENT.get("fail_at") or 0.0) < at:
        _SILENT["fail_at"] = time.time()
        _SILENT["logged_at"] = at
        try:
            from . import diag as _dg

            _dg.log("garmin.silent", f"隐藏 WebView 续签未生效：{why}")
        except Exception:      # noqa: BLE001
            pass


def _ka_mark_ok() -> None:
    """手动或隐藏 WebView 换到新会话后，把保鲜账本改回 ok（界面才会说「可续签」）。"""
    try:
        from .auth import ka_reset as _kr

        _kr(HOME)
    except Exception:      # noqa: BLE001
        pass


def garmin_renew_prepare() -> dict:
    """给原生「静默续签」准备 Cookie。只看本地文件，不联网。

    为什么要这一步：隐藏 WebView 用的是系统的 CookieManager，和我们
    `data/session.json` 是**两套存储**。用户若从浏览器导入过会话，WebView 里
    可能一条佳明 Cookie 都没有，打开登录页只会看到空登录框，等于白跑一次。
    所以先把本地这份灌进去，WebView 才带着 SSO 会话上路。

    返回的 `need` 是「值不值得开一次页面」：只有本地确实有会话（JWT_WEB /
    SESSIONID / CASTGC）才开。没有会话时静默刷新什么也做不了——那要人输密码。
    """
    _silent_stale_check()
    try:
        from . import auth as AA

        a = AA.GarminCNAuth(HOME)
        if not a.session_path.exists():
            return {"ok": True, "need": False, "cookies": [],
                    "reason": "本地没有会话，需要人来登录"}
        items = []
        for c in a.net.jar:
            dom = (getattr(c, "domain", "") or "")
            if not dom.endswith("garmin.cn"):
                continue
            name = getattr(c, "name", "") or ""
            value = getattr(c, "value", "") or ""
            if not name or not value:
                continue
            items.append({
                "name": name,
                "value": value,
                "domain": dom.lstrip(".") or "connect.garmin.cn",
                "path": getattr(c, "path", "/") or "/",
            })
        names = {i["name"] for i in items}
        need = bool(names & {"JWT_WEB", "SESSIONID", "session", "SESSION", "CASTGC"})
        if need:
            _SILENT["at"] = time.time()
        return {"ok": True, "need": need, "cookies": items,
                "count": len(items),
                "reason": "" if need else "会话里没有任何佳明凭据"}
    except Exception as e:      # noqa: BLE001 - 原生那边只按 ok/need 走
        return {"ok": False, "need": False, "cookies": [],
                "error": f"{type(e).__name__}: {e}"}


def garmin_adopt(cookies_json: str) -> dict:
    """接住应用内浏览器登录拿回来的 Cookie。

    佳明登录页上了 reCAPTCHA 复选框之后，密码登录在程序里过不去，只能由人在
    WebView 里点一次。Kotlin 那边把 `.garmin.cn` 的 Cookie 收成
    `[{name,value,domain}]` 交过来，这里交给 `auth.adopt_cookies()`：补 CSRF、
    落盘、用数据接口验一遍，验证不过就不算登录成功。
    """
    _silent_stale_check()
    silent = _silent_pending()
    try:
        items = json.loads(cookies_json or "[]")
    except ValueError:
        err = "登录态格式不对，重开一次浏览器登录"
        if silent:
            _silent_mark_fail(err)
        return {"ok": False, "error": err}
    if not isinstance(items, list) or not items:
        err = "浏览器里没拿到任何 Cookie，登录可能没做完"
        if silent:
            _silent_mark_fail(err)
        return {"ok": False, "error": err}
    names = {str(x.get("name") or "") for x in items if isinstance(x, dict)}
    if "JWT_WEB" not in names:
        err = "登录态里没有 JWT_WEB，佳明那边可能还没登录成功"
        if silent:
            _silent_mark_fail(err)
        return {"ok": False, "error": err}

    auth = GarminCNAuth(HOME)
    try:
        result = auth.adopt_cookies(items)
    except AuthError as e:
        if silent:
            _silent_mark_fail(str(e))
        return {"ok": False, "error": str(e)}
    except Exception as e:      # noqa: BLE001
        if silent:
            _silent_mark_fail(f"{type(e).__name__}: {e}")
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    _clear_login_nag()
    _ka_mark_ok()
    if silent:
        _SILENT["ok_at"] = time.time()
        try:
            from . import diag as _dg

            _dg.log("garmin.silent", "隐藏 WebView 续签成功：已换到新票")
        except Exception:      # noqa: BLE001
            pass
    p = result.get("profile") or {}
    name = " ".join(x for x in (p.get("displayName"), p.get("fullName")) if x)
    return {"ok": True, "name": name, "fresh": bool(result.get("fresh"))}


def submit_mfa(code: str) -> dict:
    auth = _pending.get("auth")
    if auth is None:
        return {"ok": False, "error": "没有等待验证码的登录，请重新输入账号密码"}
    if not code:
        return {"ok": False, "error": "验证码不能为空"}
    try:
        auth.submit_mfa(code)
    except AuthError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    _pending["auth"] = None
    return {"ok": True}


# ---------------------------------------------------------------- 小米健康云
# 与 Garmin 的 _pending 同一思路：短信验证链路上的图形验证码、identity_session
# 都挂在 MiCloud 实例上，`mi_login()` 到 `mi_verify_code()` 之间必须复用同一个
# 实例，否则小米会把后续请求当成新设备重新要求验证。
_MI: dict = {"cloud": None, "lock": threading.Lock()}


def _mask_uid(uid: str) -> str:
    s = str(uid or "")
    return (s[:3] + "****" + s[-2:]) if len(s) > 7 else (s or "未知")


def body_sources() -> dict:
    from . import body as B
    store = Store(DB)
    try:
        return {"ok": True, **B.source_settings(store)}
    finally:
        store.conn.close()


def body_set_source(source: str) -> dict:
    from . import body as B
    store = Store(DB)
    try:
        B.set_preferred_source(store, source)
        return {"ok": True, **B.source_settings(store)}
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    finally:
        store.conn.close()


def mi_status() -> dict:
    """小米登录态：只看凭据文件是否存在（不联网验证，别让面板卡住）。

    顺手带上 `saved_at` / `age_days`：小米的票是**会轮换**的（换一次旧的作废），
    所以「多久没换过票」是离线能判断它是否还活着的唯一线索。以前界面只有
    「已保存登录信息」一句，读到就是「应该还有效」，可同步那天直接说失效，
    看着像 App 自相矛盾。
    """
    try:
        from . import mi as M

        cloud = M.MiCloud(HOME)
        loaded = cloud.load()
        out = {"ok": True, "logged_in": bool(loaded),
               "user_id": _mask_uid(cloud.user_id) if loaded else "",
               "saved_at": cloud.saved_at if loaded else "",
               "age_days": None}
        if loaded and cloud.saved_at:
            try:
                at = dt.datetime.strptime(cloud.saved_at, "%Y-%m-%d %H:%M")
                out["age_days"] = max(0, (dt.datetime.now() - at).days)
            except ValueError:
                pass
        return out
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def mi_login(user: str, password: str, icode: str = "") -> dict:
    """账号密码登录小米健康云。要求安全验证时返回 need_verify=True。

    密码只在本次调用里用（MiCloud 也只在内存留一份用于验证后自动重登），
    落盘的 data/mi_auth.json 只有 userId / passToken / ssecurity。
    """
    if not user or not password:
        return {"ok": False, "error": "账号和密码都要填"}
    from . import mi as M

    # 老版本把表单列表直接 str() 了，存下来是 "['1529…']"。这里兜一次：
    # 去掉方括号和引号，别让脏账号继续被提交（用户看不出区别，只会觉得
    # 「怎么填都说验证码错」）。
    _u = str(user or "").strip()
    if _u.startswith("[") and _u.endswith("]"):
        _u = _u.strip("[]").strip().strip("'").strip('"').strip()
    user = _u
    cloud = M.MiCloud(HOME)
    # 上一跳（87001）留下的设备 Cookie / 图形码配对标识要带上，
    # 否则填完码再提交，小米会当成另一台设备重新拦一次。
    _prev = _mi_pend_load()
    _seed = ""
    if _prev is not None and _prev.captcha_url:
        cloud.captcha_url = _prev.captcha_url
        cloud._id_jar = dict(_prev._id_jar)
        cloud._ick = _prev._ick
        # **Cookie 也要带上**：图形码和这台「设备」绑在一起，只把 ick 当表单
        # 字段传是不够的——auth2 那次请求得是同一份会话，否则小米认不出
        # 你看的是哪张图，永远回「验证码输入错误」。
        _seed = M._cookie_str(cloud._id_jar)
    with _MI["lock"]:
        try:
            cloud.login(user, password, icode=icode, seed=_seed)
        except M.MiNeedCaptcha as e:
            _MI["cloud"] = cloud
            _mi_pend_save(cloud, user=user)
            return {"ok": False, "need_captcha": True,
                    "error": "小米要图形验证码（新设备/异地登录会拦）"}
        except M.MiNeedVerify as e:
            _MI["cloud"] = cloud          # 验证材料挂在这个实例上，后续步骤要用
            _mi_pend_save(cloud, user=user)   # 网页版跨请求要用（App 常驻进程用不到）
            info = e.info or {}
            flag = str(info.get("flag") or "")
            return {"ok": True, "need_verify": True,
                    "channel": "sms" if flag == "4" else
                               ("email" if flag == "8" else "unknown"),
                    "masked": info.get("masked") or "绑定的手机号"}
        except M.MiAuthError as e:
            _MI["cloud"] = None
            return {"ok": False, "error": str(e)}
        except M.MiError as e:
            _MI["cloud"] = None
            return {"ok": False, "error": f"连不上小米服务器：{e}"}
        _MI["cloud"] = None
        _mi_pend_clear()
    return {"ok": True, "logged_in": True, "user_id": _mask_uid(cloud.user_id)}


# 小米登录的**中间态**。App 里 `_MI["cloud"]` 常驻一个进程，登录→图形码→短信码
# 三步共用同一个对象；网页版每个请求是一个新进程，所以必须把这一小份状态
# 落盘（10 分钟有效，过时就删）。
# 只存「验证链路」需要的东西：**不存密码**——密码只在判断 ssecurity 缺失时
# 用来重登，那条路失败会让人重来一次（和 App 的提示一致），不值得为它落盘。
_MI_PEND = "data/mi_pending.json"
_MI_PEND_TTL = 600


def _mi_pend_path():
    return HOME / _MI_PEND


def _mi_pend_save(cloud, user: str = "") -> None:
    import base64 as _b64
    import json as _json
    import time as _t

    p = _mi_pend_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(_json.dumps({
            "ts": _t.time(),
            "user": user,
            "kind": ("verify" if cloud._verify else
                     ("captcha" if cloud.captcha_url else "")),
            "captcha_url": cloud.captcha_url,
            "region": cloud.region,
            "verify_url": cloud.verify_url,
            "notify_url": cloud.notify_url,
            "verify": cloud._verify,
            "id_jar": cloud._id_jar,
            "ick": cloud._ick,
            "user_id": cloud.user_id,
            "pass_token": cloud.pass_token,
            "cookie_raw": cloud.cookie_raw,
            "cookie": cloud._cookie,
            "ssecurity": (_b64.b64encode(cloud._ssecurity).decode()
                          if cloud._ssecurity else ""),
            "pragma": cloud.pragma_security,
        }, ensure_ascii=False), encoding="utf-8")
        try:
            p.chmod(0o600)
        except OSError:
            pass
    except Exception:      # noqa: BLE001 - 存不下来就退回「请重新登录」
        pass


def _mi_pend_load():
    """把落盘的中间态还原成一个 MiCloud（过期/损坏都返回 None）。"""
    import base64 as _b64
    import json as _json
    import time as _t

    from . import mi as M

    p = _mi_pend_path()
    if not p.is_file():
        return None
    try:
        d = _json.loads(p.read_text(encoding="utf-8"))
        if _t.time() - float(d.get("ts") or 0) > _MI_PEND_TTL:
            p.unlink(missing_ok=True)
            return None
        cloud = M.MiCloud(HOME, region=str(d.get("region") or "cn"))
        cloud.captcha_url = str(d.get("captcha_url") or "")
        cloud.verify_url = str(d.get("verify_url") or "")
        cloud.notify_url = str(d.get("notify_url") or "")
        cloud._verify = d.get("verify") or {}
        cloud._id_jar = d.get("id_jar") or {}
        cloud._ick = str(d.get("ick") or "")
        cloud.user_id = str(d.get("user_id") or "")
        cloud.pass_token = str(d.get("pass_token") or "")
        cloud.cookie_raw = str(d.get("cookie_raw") or "")
        cloud._cookie = str(d.get("cookie") or "")
        cloud.pragma_security = str(d.get("pragma") or "")
        if d.get("ssecurity"):
            cloud._ssecurity = _b64.b64decode(str(d["ssecurity"]))
        # 有两种中间态：等图形码（只有 captcha_url）或等短信号。
        return cloud if (cloud._verify or cloud.captcha_url) else None
    except Exception:      # noqa: BLE001 - 文件坏了就当没有
        return None


def _mi_pend_clear() -> None:
    try:
        _mi_pend_path().unlink(missing_ok=True)
    except OSError:
        pass


def _mi_pend_mark_sent() -> None:
    """记下「验证码已经发出去了」——页面据此把「发送」表单收起来，只留「确认」。"""
    import json as _json
    import time as _t

    p = _mi_pend_path()
    try:
        d = _json.loads(p.read_text(encoding="utf-8"))
    except Exception:      # noqa: BLE001
        return
    d["sent_at"] = _t.time()
    try:
        p.write_text(_json.dumps(d, ensure_ascii=False), encoding="utf-8")
        p.chmod(0o600)
    except Exception:      # noqa: BLE001
        pass


def mi_pend_unsend() -> dict:
    """「没收到？重新发送」：把已发状态清掉，回去显示图形码 + 发送。"""
    import json as _json

    p = _mi_pend_path()
    try:
        d = _json.loads(p.read_text(encoding="utf-8"))
        d.pop("sent_at", None)
        d.pop("cap_b64", None)          # 重新发要换一张图
        p.write_text(_json.dumps(d, ensure_ascii=False), encoding="utf-8")
        p.chmod(0o600)
    except Exception:      # noqa: BLE001
        return {"ok": False}
    return {"ok": True}


def mi_pending_info() -> dict:
    """有没有「等验证码」的登录在进行（网页要据此显示对应表单）。

    `kind` 有两种：
    - `captcha`：密码那一步就被 87001 拦下，要图形验证码（连密码都还没验）；
    - `verify`：密码过了，要短信/邮件验证码。
    """
    cloud = _MI.get("cloud") or _mi_pend_load()
    if cloud is None:
        return {"ok": True, "pending": False}
    if not cloud._verify:
        if not cloud.captcha_url:
            return {"ok": True, "pending": False}
        return {"ok": True, "pending": True, "kind": "captcha",
                "user": _mi_pend_user()}
    v = cloud._verify or {}
    flag = str(v.get("flag") or "")
    _sent = False
    try:
        import json as _json

        _sent = bool(_json.loads(_mi_pend_path().read_text(encoding="utf-8"))
                     .get("sent_at"))
    except Exception:      # noqa: BLE001
        _sent = False
    return {"ok": True, "pending": True, "kind": "verify", "sent": _sent,
            "user": _mi_pend_user(),
            "channel": "sms" if flag == "4" else ("email" if flag == "8" else ""),
            "masked": str(v.get("masked") or "绑定的手机号")}


def _mi_pend_user() -> str:
    """中间态里记的账号（只用来回填输入框，不是秘密）。"""
    import json as _json

    p = _mi_pend_path()
    if not p.is_file():
        return ""
    try:
        return str(_json.loads(p.read_text(encoding="utf-8")).get("user") or "")
    except Exception:      # noqa: BLE001
        return ""


def mi_prepare_login(force: bool = False) -> dict:
    """进页面就先备好一张图形验证码（小米登录页就是这么做的）。

    这样「账号 + 密码 + 图形码」**一次提交**，不会出现
    「填密码 → 报验证码错 → 再填一遍密码」的来回。图缓存在中间态里，
    和 ick 一起，保证「看到的」就是「提交时用的」。
    """
    import base64
    import json as _json

    from . import mi as M

    p = _mi_pend_path()
    if not force and p.is_file():
        try:
            d = _json.loads(p.read_text(encoding="utf-8"))
            if d.get("cap_b64"):
                return {"ok": True, "jpeg_b64": str(d["cap_b64"]),
                        "user": str(d.get("user") or "")}
        except Exception:      # noqa: BLE001
            pass
    cloud = M.MiCloud(HOME)
    with _MI["lock"]:
        try:
            img = cloud.prefetch_captcha()
        except M.MiError as e:
            return {"ok": False, "error": str(e)}
    _mi_pend_save(cloud, user=_mi_pend_user())
    try:
        d = _json.loads(p.read_text(encoding="utf-8"))
    except Exception:      # noqa: BLE001
        d = {}
    d["cap_b64"] = base64.b64encode(img).decode()
    try:
        p.write_text(_json.dumps(d, ensure_ascii=False), encoding="utf-8")
        p.chmod(0o600)
    except Exception:      # noqa: BLE001
        pass
    return {"ok": True, "jpeg_b64": d["cap_b64"], "user": d.get("user") or ""}


def mi_login_captcha(force: bool = False) -> dict:
    """「密码那一步」的图形验证码（JPEG base64）。

    **默认返回缓存的那张**：每取一次小米都会换图并换掉配对 Cookie（ick），
    页面一刷新就重取的话，用户看到的是上一张、提交的是下一张的 ick——永远
    「验证码输入错误」。只有用户主动点「换一张」才重新取。
    """
    import base64
    import json as _json

    cloud = _MI.get("cloud") or _mi_pend_load()
    if cloud is None or not cloud.captcha_url:
        return {"ok": False, "error": "没有待验证的登录，请重新输入账号密码"}
    p = _mi_pend_path()
    cached = ""
    if not force and p.is_file():
        try:
            cached = str(_json.loads(p.read_text(encoding="utf-8")).get("cap_b64") or "")
        except Exception:      # noqa: BLE001
            cached = ""
    if cached:
        return {"ok": True, "jpeg_b64": cached}
    from . import mi as M

    with _MI["lock"]:
        try:
            img = cloud.login_captcha()
        except M.MiError as e:
            return {"ok": False, "error": str(e)}
    b64 = base64.b64encode(img).decode()
    _mi_pend_save(cloud)              # 新的 ick 先落盘（这一步会整份重写）
    # 再把图追加进去：图和 ick 必须一起存，下次渲染直接拿这张，
    # 提交时用的还是同一个 ick（顺序反了会被 _mi_pend_save 整份覆盖掉）。
    try:
        d = _json.loads(p.read_text(encoding="utf-8"))
    except Exception:          # noqa: BLE001
        d = {}
    d["cap_b64"] = b64
    try:
        p.write_text(_json.dumps(d, ensure_ascii=False), encoding="utf-8")
        p.chmod(0o600)
    except Exception:          # noqa: BLE001
        pass
    return {"ok": True, "jpeg_b64": b64}


def mi_captcha() -> dict:
    """取一张图形验证码（JPEG），base64 给界面直接显示。"""
    cloud = _MI.get("cloud") or _mi_pend_load()
    if cloud is None:
        return {"ok": False, "error": "没有进行中的登录，请重新输入账号密码"}
    from . import mi as M

    with _MI["lock"]:
        try:
            img = cloud.captcha()
        except M.MiError as e:
            return {"ok": False, "error": str(e)}
    import base64

    return {"ok": True, "jpeg_b64": base64.b64encode(img).decode()}


def mi_send_code(icode: str) -> dict:
    """带图形验证码请求下发短信/邮件验证码。码不对时 need_captcha=True。"""
    cloud = _MI.get("cloud") or _mi_pend_load()
    if cloud is None:
        return {"ok": False, "error": "没有进行中的登录，请重新输入账号密码"}
    from . import mi as M

    with _MI["lock"]:
        try:
            r = cloud.send_code(icode or "")
        except M.MiError as e:
            return {"ok": False, "error": str(e), "need_captcha": True}
    ok = str(r.get("code")) == "0"
    if ok:
        _mi_pend_mark_sent()
    out = {"ok": ok, "code": r.get("code"),
           "desc": str(r.get("desc") or r.get("reason") or "")}
    if not ok:
        out["need_captcha"] = True        # 码错/过期都要换一张图再来
    return out


def mi_verify_code(code: str) -> dict:
    """提交短信/邮件验证码。`retry=True` 表示码填错，可以重输。"""
    cloud = _MI.get("cloud") or _mi_pend_load()
    if cloud is None:
        return {"ok": False, "error": "没有进行中的登录，请重新输入账号密码"}
    from . import mi as M

    with _MI["lock"]:
        try:
            r = cloud.verify_code(code or "")
        except M.MiCodeError as e:
            return {"ok": False, "retry": True, "error": str(e)}
        except M.MiAuthError as e:
            return {"ok": False, "error": str(e)}
        except M.MiError as e:
            return {"ok": False, "error": f"连不上小米服务器：{e}"}
        _MI["cloud"] = None
        _mi_pend_clear()                  # 登录链路走完，落盘的中间态一并删掉
        cloud._cred = ("", "")            # 登录链路走完，内存里的账号密码不再需要
    return {"ok": True, "user_id": _mask_uid(r.get("userId") or cloud.user_id),
            "relogged": bool(r.get("relogged")), "partial": bool(r.get("partial"))}


def mi_logout() -> dict:
    """删除 data/mi_auth.json（云端数据不受影响）。"""
    try:
        from . import mi as M

        M.MiCloud(HOME).clear()
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def _friendly_mi_error(msg: str) -> str:
    """同步失败时别把网关 JSON / 加密外壳原文甩给界面。"""
    low = str(msg).lower()
    if ("连不上" in msg or "timed out" in low or "urlopen" in low
            or "network is unreachable" in low):
        return "连不上小米服务器，检查网络后再试"
    if ("http 5" in low or "gateway" in low or "503" in low or "502" in low
            or "504" in low):
        return "小米云端暂时不可用，稍后再试"
    if "{" in msg or "响应无法解密" in msg:
        return "小米接口返回异常，稍后再试"
    return str(msg)[:160]


def mi_sync(days: int = 30) -> dict:
    """拉一次小米秤的体重/体成分并入库（body 表 + 回填 daily）。"""
    from . import mi as M

    store = Store(DB)

    # 走统一取数入口（fetch.call）：失败归类 / 数据健康 / 诊断事件一处管。
    # 小米没有「免密续签再重试」这一步（令牌在 MiCloud 内部换），所以不传 renew。
    res = _fetch.call(
        "mi", "weight",
        lambda _t: M.sync(store, HOME, days=min(max(int(days), 7), 120)),
        auto_renew=False)
    if not res["ok"]:
        raw = res["error"]
        name, sep, text = raw.partition(": ")
        if not sep:
            name, text = "", raw
        if name == "MiAuthError":
            # 登录换票路径会把网关的一小段 JSON 带进异常消息；need_login 已经
            # 说明情况，error 只留一句能照着做的话，别再让界面显示原始报文。
            msg = text if "{" not in text else "小米登录已失效，请重新授权"
            return {"ok": False, "need_login": True, "error": msg}
        if name == "MiError":
            # 兜底：小米换个状态码或换句文案时也要弹重新登录，别只甩一段 JSON。
            if res["reason"] == "auth" or M.is_auth_error(text):
                return {"ok": False, "need_login": True,
                        "error": "小米登录已失效，请重新授权"}
            return {"ok": False, "error": _friendly_mi_error(text)}
        return {"ok": False, "error": _friendly_mi_error(raw)}
    n, recs = res["value"]
    return {"ok": True, "count": n,
            "latest": recs[-1]["date"] if recs else None,
            "weight": recs[-1].get("weight_kg") if recs else None}


# ---------------------------------------------------------------- 华为运动健康
# 与小米同一套交互：状态 → 登录/导入授权 → 同步 → 退出。
# 差别只在闸门：华为没走完协议验证时，`hw_sync` 会明确拒绝，不会装作同步成功。
_HW_LOGIN: dict = {"state": "", "started": 0, "lock": threading.Lock()}


def hw_login_start() -> dict:
    import secrets
    import time
    from . import huawei as H

    with _HW_LOGIN["lock"]:
        state = secrets.token_urlsafe(32)
        _HW_LOGIN.update(state=state, started=time.monotonic())
    return {"ok": True, "url": H.login_url(state), "redirect_uri": H.LOGIN_REDIRECT}


def hw_login_cancel() -> dict:
    with _HW_LOGIN["lock"]:
        _HW_LOGIN.update(state="", started=0)
    return {"ok": True}


def hw_login_finish(callback: str) -> dict:
    import time
    from . import huawei as H

    with _HW_LOGIN["lock"]:
        state, started = _HW_LOGIN["state"], _HW_LOGIN["started"]
        _HW_LOGIN.update(state="", started=0)  # 一次性消费，拒绝重复回调
    if not state or time.monotonic() - started > 900:
        return {"ok": False, "error": "登录已过期，请重新登录"}
    try:
        code = H.login_code(callback, state)
        cloud = H.HuaweiCloud(HOME)
        cloud.login(code)
        return {"ok": True, "logged_in": True, "open_id": _mask_uid(cloud.uid)}
    except H.HwError as e:
        return {"ok": False, "error": str(e)}
    except Exception:
        return {"ok": False, "error": "华为登录未完成，请重试"}


def hw_status() -> dict:
    """华为登录态与协议状态（只看本地文件，不联网）。"""
    try:
        from . import huawei as H

        s = H.status(HOME)
        return {"ok": True, **s, "open_id": _mask_uid(s.get("uid", ""))}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def hw_import(payload: str) -> dict:
    """导入会话 JSON 文本（healthsession 的 obtain 响应即可）。"""
    import json as _json
    try:
        from . import huawei as H

        try:
            d = _json.loads(payload or "")
        except Exception:
            return {"ok": False, "error": "这不是 JSON：请粘贴华为会话响应"}
        r = H.HuaweiCloud(HOME).import_payload(d)
        return {"ok": True, "open_id": _mask_uid(r["uid"]),
                "has_refresh": r["hasRefresh"]}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def hw_login(user: str, password: str, client_id: str = "") -> dict:
    """密码模式已证实走不通（App 的 client_id 不给密码授权），保留入口只为给出明确提示。"""
    return {"ok": False, "need_verify": False,
            "error": "华为不支持密码模式。请在 App 里登录一次，用 hw import 导入会话；"
                     "或直接抓包后 hw import --capture <HAR>"}


def hw_probe() -> dict:
    """跑三道闸门：账号 / 体重读取 / 会话续期，逐项报告卡在哪。"""
    try:
        from . import huawei as H

        cloud = H.HuaweiCloud(HOME)
        cloud.load()
        return {"ok": True, **cloud.probe()}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def hw_sync(days: int = 0) -> dict:
    """拉一次华为体重并入库（body 表 + 回填 daily）。"""
    from . import huawei as H

    store = Store(DB)
    try:
        # 统一取数入口：失败归类 / 数据健康（huawei 源）/ 诊断事件一处管。
        # 华为体重没有「免密续签再重试」这一步（refresh 在 HuaweiCloud 内部换）。
        res = _fetch.call(
            "huawei", "weight",
            lambda _t: H.sync(store, HOME, days=max(int(days), 0)),
            auto_renew=False)
    finally:
        store.conn.close()
    if not res["ok"]:
        raw = res["error"]
        name, sep, text = raw.partition(": ")
        if not sep:
            name, text = "", raw
        if name == "HwAuthError" or res.get("reason") == "auth":
            return {"ok": False, "need_login": True, "error": text or raw}
        if name == "HwError":
            return {"ok": False, "error": text}
        return {"ok": False, "error": raw}
    n, recs = res["value"]
    return {"ok": True, "count": n,
            "latest": recs[-1]["date"] if recs else None,
            "weight": recs[-1].get("weight_kg") if recs else None}


def hw_logout() -> dict:
    """删除 data/huawei_auth.json（云端数据不受影响）。"""
    try:
        from . import huawei as H

        H.HuaweiCloud(HOME).clear()
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


# ---------------------------------------------------------------- 华为 Health Kit（官方）
# 与上面的「华为体重」是两条完全不同的链路：
#   - 体重走运动健康 App 自己的 client（私有协议），只读体重；
#   - 这里走 RunnerCoach 在 AGC 注册的 OAuth client，只读**锻炼记录**。
# 日常体征（连续心率/睡眠/血氧）属于高阶数据，个人开发者拿不到，这里不碰。
_HWH_LOGIN: dict = {"state": "", "started": 0, "lock": threading.Lock()}


def hwhealth_status() -> dict:
    """配置、授权、token 剩余时间。只看本地文件，不联网。"""
    try:
        from . import hwhealth as HH

        return {"ok": True, **HH.status(HOME)}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def hwhealth_login_start() -> dict:
    import time
    from . import hwhealth as HH

    with _HWH_LOGIN["lock"]:
        state = secrets.token_urlsafe(32)
        _HWH_LOGIN.update(state=state, started=time.monotonic())
    try:
        HH.save_pending(HOME, state)
        url = HH.login_url(state)
    except HH.HwHealthError as e:
        with _HWH_LOGIN["lock"]:
            _HWH_LOGIN.update(state="", started=0)
        HH.clear_pending(HOME)
        return {"ok": False, "error": str(e), "configured": HH.configured()}
    return {"ok": True, "url": url, "configured": True,
            "redirect_uri": HH.config()["redirect_uri"]}


def hwhealth_login_cancel() -> dict:
    from . import hwhealth as HH

    with _HWH_LOGIN["lock"]:
        _HWH_LOGIN.update(state="", started=0)
    HH.clear_pending(HOME)
    return {"ok": True}


def hwhealth_login_finish(callback: str) -> dict:
    """回调 URL（或 query 串）→ 校验 state → code 换 token。"""
    import hmac
    import time
    import urllib.parse
    from . import hwhealth as HH

    with _HWH_LOGIN["lock"]:
        state, started = _HWH_LOGIN["state"], _HWH_LOGIN["started"]
        _HWH_LOGIN.update(state="", started=0)      # 一次性消费
    stale = bool(state) and time.monotonic() - started > 900
    if not state:
        # 网页版每条请求都是新进程，内存里的 state 读不到，退回落盘那份
        state, started_ts = HH.load_pending(HOME)
        stale = bool(state) and bool(started_ts) and time.time() - started_ts > 900
    HH.clear_pending(HOME)
    if not state or stale:
        return {"ok": False, "error": "授权已过期，请重新连接"}
    raw = str(callback or "").strip()
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(raw).query)
    if not q:
        q = urllib.parse.parse_qs(raw)
    got = (q.get("state") or [""])[0]
    if not got or not hmac.compare_digest(got.encode(), state.encode()):
        return {"ok": False, "error": "授权校验失效，请重新连接"}
    if "error" in q:
        return {"ok": False, "error": "华为授权未完成或已取消"}
    code = (q.get("code") or [""])[0].strip()
    if not code:
        return {"ok": False, "error": "华为没有返回授权码，请重新连接"}
    try:
        HH.HwHealthCloud(HOME).exchange(code)
        return {"ok": True, "logged_in": True}
    except HH.HwHealthAuthError as e:
        return {"ok": False, "error": str(e)}
    except HH.HwHealthError as e:
        return {"ok": False, "error": str(e)}
    except Exception:
        return {"ok": False, "error": "华为授权未完成，请重试"}


def hwhealth_sync(days: int = 30) -> dict:
    """拉最近 N 天的华为运动记录并入库。"""
    from . import hwhealth as HH

    store = Store(DB)
    try:
        # 统一取数入口：失败归类 / 数据健康（hwhealth 源）/ 诊断事件一处管；
        # 华为体重没有免密续签换票这一步，失败就是要人重新授权一次。
        res = _fetch.call(
            "hwhealth", "weight",
            lambda _t: HH.sync(store, HOME, days=max(1, min(int(days), 365))),
            auto_renew=False)
    finally:
        store.conn.close()
    if not res["ok"]:
        raw = res["error"]
        name, sep, text = raw.partition(": ")
        if not sep:
            name, text = "", raw
        if name == "HwHealthAuthError":
            return {"ok": False, "need_login": True, "error": text}
        if name == "HwHealthError":
            return {"ok": False, "error": text}
        return {"ok": False, "error": raw}
    n, recs = res["value"]
    return {"ok": True, "count": n,
            "latest": recs[-1]["date"] if recs else None}


def hwhealth_logout() -> dict:
    try:
        from . import hwhealth as HH

        HH.HwHealthCloud(HOME).clear()
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


# ---------------------------------------------------------------- 高驰
def _mask_mail(mail: str | None) -> str:
    """邮箱只露首字母：截图/录屏时别把人家的完整邮箱带出去。"""
    t = str(mail or "")
    if "@" not in t:
        return t
    head, _, domain = t.partition("@")
    if len(head) <= 2:
        return head[:1] + "*@" + domain
    return head[:2] + "***@" + domain


def _src_stats(source: str) -> dict:
    """某个数据源在本地库里的覆盖：活动数、首末日期、最近同步时间。"""
    try:
        store = Store(DB)
        try:
            row = store.conn.execute(
                "SELECT COUNT(*) AS n, MIN(date) AS first, MAX(date) AS last "
                "FROM activities WHERE source = ?", (source,)).fetchone()
            days = store.conn.execute(
                "SELECT COUNT(*) AS n FROM daily").fetchone()
            return {"activities": int(row["n"] or 0) if row else 0,
                    "first": (row["first"] if row else "") or "",
                    "last": (row["last"] if row else "") or "",
                    "days": int(days["n"] or 0) if days else 0,
                    "last_sync": store.get_meta(
                        "last_sync_coros" if source == "coros"
                        else "last_sync_keep" if source == "keep"
                        else "last_sync") or ""}
        finally:
            store.conn.close()
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}


def _garmin_device() -> str:
    """佳明设备名（例如 Forerunner 570）。取不到就空串，不阻断任何流程。

    设备列表接口不常变，但每开一次卡片就联网没必要：缓存 7 天。
    """
    store = Store(DB)
    try:
        cached = store.get_meta("garmin_device")
        at = store.get_meta("garmin_device_at")
        if cached is not None and at:
            try:
                ts = dt.datetime.strptime(str(at), "%Y-%m-%d %H:%M:%S")
                if (dt.datetime.now() - ts).total_seconds() < 7 * 86400:
                    return str(cached)
            except ValueError:
                pass
    finally:
        store.conn.close()
    name = ""
    try:
        client = _client(min_interval=0.5)
        name = client.primary_device() or ""
    except Exception:
        return ""
    store = Store(DB)
    try:
        store.set_meta("garmin_device", name)
        store.set_meta("garmin_device_at",
                       dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    finally:
        store.conn.close()
    return name


def account_info(source: str = "garmin") -> dict:
    """账号卡片：已登录时点账号行看这个，**不再弹登录框**。

    只做只读状态汇总：账号、设备、会话能否续期、本地覆盖范围。
    换账号/退出走卡片上的按钮，不再要求用户重输一遍密码。
    """
    low = str(source or "").lower()
    src = ("coros" if low.startswith("coros")
           else "keep" if low.startswith("keep") else "garmin")
    stats = _src_stats(src)
    if src == "keep":
        from . import keep as K

        cloud = K.KeepCloud(HOME)
        ok = bool(cloud.load())
        return {"ok": True, "source": "keep", "logged_in": ok,
                "account": _mask_phone(cloud.mobile) if ok else "",
                "label": "Keep",
                "region": "国内",
                "device": "手机（Keep App 记录）" if ok else "",
                "session": "token 过期后自动重登" if ok else "",
                **stats}
    if src == "coros":
        from . import coros as C

        cloud = C.CorosCloud(HOME)
        ok = bool(cloud.load())
        return {"ok": True, "source": "coros", "logged_in": ok,
                "account": _mask_uid(cloud.user_id) if ok else "",
                "label": "COROS 高驰",
                "region": C.REGION_CN.get(cloud.region, cloud.region) if ok else "",
                "device": "高驰手表（由 Training Hub 提供）" if ok else "",
                "session": "token 过期后自动续期" if ok else "",
                **stats}
    cfg = _cfg()
    ok = _garmin_session_ok()
    _ren = _garmin_renewable() if ok else False
    if not ok:
        _sess = "会话已失效，需要重新登录"
    elif _ren:
        _sess = "会话可用 · 票过期会自动续签"
    else:
        _sess = "会话可用 · 没有 SSO 会话，过期后要重新登录"
    return {"ok": True, "source": "garmin", "logged_in": ok,
            "account": _mask_mail(cfg.get("email")) if ok else "",
            "label": "Garmin 佳明",
            "region": "国区",
            "device": _garmin_device() if ok else "",
            "session": _sess,
            "renewable": _ren,
            **stats}


def garmin_logout() -> dict:
    """退出佳明账号：删会话文件 + 清配置里的邮箱。**不动数据库**。"""
    cfg_path = HOME / "config.json"
    try:
        auth = GarminCNAuth(HOME)
        if auth.session_path.exists():
            auth.session_path.unlink()
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    try:
        import json as _json

        if cfg_path.exists():
            cfg = _json.loads(cfg_path.read_text(encoding="utf-8"))
            cfg.pop("email", None)
            cfg.pop("password", None)
            cfg_path.write_text(_json.dumps(cfg, ensure_ascii=False, indent=2),
                                encoding="utf-8")
    except Exception:
        pass
    return {"ok": True}


def coros_status() -> dict:
    """高驰登录态（只看凭据文件，不联网）。"""
    try:
        from . import coros as C

        cloud = C.CorosCloud(HOME)
        ok = cloud.load()
        return {"ok": True, "logged_in": ok,
                "user_id": _mask_uid(cloud.user_id) if ok else "",
                "region": cloud.region if ok else "",
                "region_cn": C.REGION_CN.get(cloud.region, cloud.region) if ok else ""}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def coros_login(email: str, password: str, region: str = "asia") -> dict:
    """账号密码登录高驰（Training Hub）。密码不落盘，token 存 0600。"""
    if not email or not password:
        return {"ok": False, "error": "账号和密码都要填"}
    from . import coros as C

    cloud = C.CorosCloud(HOME)
    try:
        r = cloud.login(email, password, region or "asia")
    except C.CorosError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    return {"ok": True, "user_id": _mask_uid(r.get("user_id")),
            "region": r.get("region"),
            "region_cn": C.REGION_CN.get(r.get("region"), r.get("region"))}


_MCP_PENDING: dict[str, object] = {}

# 高驰授权的中间态。App 里 `_MCP_PENDING["cloud"]` 挂在一个常驻进程上：
# 「点授权 → 用户在浏览器里同意 → 回调打回本机 53682 → finish 换 token」
# 全程是同一个对象，PKCE 的 verifier / state 都还在。网页版每个请求是新进程，
# 不落盘的话 `finish` 只会得到「请在同一个进程里重新发起」。
# 只存这次授权要用的：region / client_id / verifier / state，**不存 token**
# （token 由 CorosMcp.save() 自己写到 coros_mcp.json）。
_MCP_PEND = "data/coros_pending.json"
_MCP_PEND_TTL = 900


def _mcp_pend_path():
    return HOME / _MCP_PEND


def _mcp_pend_save(cloud, url: str = "") -> None:
    import json as _json
    import time as _t

    p = _mcp_pend_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(_json.dumps({
            "ts": _t.time(),
            "region": cloud.region,
            "client_id": cloud.client_id,
            "verifier": cloud._verifier,
            "state": cloud._state,
            # 授权页地址也存下来：网页版生成完链接要跳到下一页显示它，
            # 重新调 authorize_url() 会换一整套 verifier/state，等于白点。
            "url": url,
        }, ensure_ascii=False), encoding="utf-8")
        try:
            p.chmod(0o600)
        except OSError:
            pass
    except OSError:
        pass                    # 存不下来就退回「重新点一次授权」，不影响主流程


def _mcp_pend_load():
    """把落盘的中间态还原成 CorosMcp；过期/损坏返回 None。"""
    import json as _json
    import time as _t

    from . import coros_mcp as MC

    p = _mcp_pend_path()
    if not p.is_file():
        return None
    try:
        d = _json.loads(p.read_text(encoding="utf-8"))
        if _t.time() - float(d.get("ts") or 0) > _MCP_PEND_TTL:
            p.unlink(missing_ok=True)
            return None
        cloud = MC.CorosMcp(HOME, str(d.get("region") or "auto"))
        cloud.client_id = str(d.get("client_id") or "")
        cloud._verifier = str(d.get("verifier") or "")
        cloud._state = str(d.get("state") or "")
        return cloud if (cloud.client_id and cloud._verifier) else None
    except Exception:      # noqa: BLE001 - 文件坏了就当没有
        return None


def _mcp_pend_clear() -> None:
    try:
        _mcp_pend_path().unlink(missing_ok=True)
    except OSError:
        pass


def coros_mcp_pending_info() -> dict:
    """有没有「等授权回调」的会话（网页版据此显示粘贴框）。

    `url` 是建议用户在**自己电脑**上打开的授权页——回调固定
    `http://127.0.0.1:53682/callback`，在服务器上点开也回不来。
    """
    import json as _json

    cloud = _MCP_PENDING.get("cloud") or _mcp_pend_load()
    if cloud is None:
        return {"ok": True, "pending": False}
    url = ""
    try:
        url = str(_json.loads(_mcp_pend_path().read_text(encoding="utf-8"))
                  .get("url") or "")
    except (OSError, ValueError):
        url = ""
    return {"ok": True, "pending": True, "url": url}



def _coros_region() -> str:
    """高驰账号所在区域。

    已登录 REST 账号时沿用其区域；否则由 MCP 官方统一入口发现区域。
    已保存的 MCP 凭据始终固定到原 issuer。
    """
    try:
        from . import coros as C

        cloud = C.CorosCloud(HOME)
        if cloud.load() and cloud.region:
            return cloud.region
    except Exception:
        pass
    return "auto"


def coros_mcp_status() -> dict:
    """官方 MCP（睡眠及训练导入）的授权状态。只看本地 token，不联网。"""
    try:
        from . import coros_mcp as MC

        cloud = MC.CorosMcp(HOME, _coros_region())
        st = cloud.status()
        return {"ok": True, **st,
                "region_cn": MC.REGION_CN.get(st["region"], st["region"])}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def coros_mcp_login_url(region: str = "") -> dict:
    """生成授权页地址。verifier 留在进程里，回调回来后用 coros_mcp_finish 收尾。

    `region` 留空时跟随高驰账号所在区域；调用方不用再关心国内/欧洲/美国。
    """
    try:
        from . import coros_mcp as MC

        cloud = MC.CorosMcp(HOME, region or _coros_region())
        url = cloud.authorize_url()
        _MCP_PENDING["cloud"] = cloud
        _mcp_pend_save(cloud, url)   # 网页版跨请求要用（App 常驻进程用不到）
        return {"ok": True, "url": url, "callback": MC.CALLBACK,
                "region": cloud.region,
                "region_cn": MC.REGION_CN.get(cloud.region, cloud.region)}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def coros_mcp_finish(callback: str) -> dict:
    """把 WebView 截到的回调地址换成 token。

    网页版是「用户在自己浏览器里授权 → 复制地址栏那条 127.0.0.1 回调 →
    粘贴回来」，中间隔了两个请求，所以内存里没有就还原落盘的那份。
    """
    try:
        from . import coros_mcp as MC

        cloud = _MCP_PENDING.get("cloud")
        if not isinstance(cloud, MC.CorosMcp):
            cloud = _mcp_pend_load()
        if not isinstance(cloud, MC.CorosMcp):
            return {"ok": False, "error": "授权会话已失效，请重新点一次授权"}
        r = cloud.finish(callback)
        _MCP_PENDING.pop("cloud", None)
        _mcp_pend_clear()
        _mcp_sleep_set(0.0)      # 重新授权成功：解除「睡眠失效」冷却
        return {"ok": True, **r}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def coros_mcp_sleep(days: int = 30, region: str = "") -> dict:
    """拉高驰睡眠并写入日汇总（merge，不动佳明已写的字段）。"""
    from . import coros_mcp as MC

    try:
        from .store import Store

        cloud = MC.CorosMcp(HOME, region or _coros_region())
        rows = cloud.sleep(days)
        store = Store(DB)
        for row in rows:
            store.upsert_daily(dict(row), merge=True)
        hrv = cloud.hrv(min(int(days or 7), 7))
        for day, ms in hrv.items():
            store.upsert_daily({"date": day, "hrv_night": ms}, merge=True)
        return {"ok": True, "sleep_days": len(rows), "hrv_days": len(hrv),
                "first": rows[0]["date"] if rows else "",
                "last": rows[-1]["date"] if rows else "",
                # 0 条时把原始返回带出去：日志/弹窗里能直接看到接口到底给了什么
                "raw": "" if rows else (getattr(cloud, "last_text", "") or "")[:600]}
    except MC.McpAuthError as e:
        return {"ok": False, "auth": True, "error": str(e)[:300]}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


# 高驰 MCP 授权被判失效后，自动同步在这段时间内不再去试睡眠：重试只会每轮
# 多打两三次失败请求。用户重新授权（coros_mcp_finish）会立刻解除冷却。
MCP_SLEEP_BLOCK = "coros_mcp_sleep_block"      # 冷却到期时间（epoch 秒）
MCP_SLEEP_COOL_S = 6 * 3600


def _mcp_sleep_blocked() -> bool:
    try:
        store = Store(DB)
        try:
            return float(store.get_meta(MCP_SLEEP_BLOCK) or 0) > time.time()
        finally:
            store.conn.close()
    except Exception:          # noqa: BLE001 - 读不到就别拿冷却挡住同步
        return False


def _mcp_sleep_set(until: float = 0.0) -> None:
    try:
        store = Store(DB)
        try:
            store.set_meta(MCP_SLEEP_BLOCK, str(int(until)))
        finally:
            store.conn.close()
    except Exception:          # noqa: BLE001
        pass


def coros_mcp_logout() -> dict:
    try:
        from . import coros_mcp as MC

        MC.CorosMcp(HOME, _coros_region()).clear()
        _MCP_PENDING.pop("cloud", None)
        _mcp_pend_clear()      # 顺手把「等回调」的中间态也清掉
        _mcp_sleep_set(0.0)    # 退出授权顺手解除睡眠冷却
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def coros_workout_preview(source_date: str = "", sport: str = "auto",
                          destination: str = "calendar", date: str = "",
                          no_intensity: bool = False) -> dict:
    """离线生成高驰训练预览；不会创建或安排任何远程课程。"""
    try:
        from . import coros_workout as CW
        from .coros_mcp import CorosMcp
        if destination not in ("calendar", "library") or not isinstance(no_intensity, bool):
            raise ValueError("导入选项无效")
        info = CW.local_session(HOME, DB, source_date, sport)
        courses, warnings = CW.build(info, no_intensity=no_intensity)
        return CW.prepare(HOME, courses, CorosMcp(HOME, _coros_region()),
                          date=(date or source_date or dt.date.today().isoformat()) if destination == "calendar" else "",
                          warnings=warnings)
    except Exception as e:
        return {"ok": False, "error": str(e)}


def coros_workout_submit(preview_id: str, check_only: bool = False) -> dict:
    """只提交已冻结的预览；check_only 只读核对，不补发写入。"""
    try:
        from .coros_workout import submit
        from .coros_mcp import CorosMcp
        if not isinstance(check_only, bool):
            raise ValueError("核对选项无效")
        return submit(HOME, preview_id, CorosMcp(HOME, _coros_region()), check_only=check_only)
    except Exception as e:
        return {"ok": False, "error": str(e)}


def coros_workout_check(import_key: str) -> dict:
    """从持久化记录只读核对导入结果，进程重启后仍可使用。"""
    try:
        from .coros_workout import check_import
        from .coros_mcp import CorosMcp
        return check_import(HOME, import_key, CorosMcp(HOME, _coros_region()))
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ---------------------------------------------------------------- 饮食 / 拍照识热量
def meal_today(date: str = "") -> dict:
    """当天已记录的饮食合计（meals.json）。"""
    from . import nutrition as N

    d = date or dt.date.today().isoformat()
    data = N.intake(d)
    # intake 的 ok 表示「有没有记录」，别让它把接口层的 ok=True 覆盖掉
    has = bool(data.pop("ok", False))
    return {"ok": True, "date": d, "has": has, **data}


def meal_add(items, date: str = "") -> dict:
    """把识别/编辑后的食物写进 meals.json，一图流与教练上下文随后自动读到。"""
    from . import nutrition as N

    d = date or dt.date.today().isoformat()
    if isinstance(items, str):
        try:
            items = json.loads(items)
        except ValueError:
            return {"ok": False, "error": "items 不是合法 JSON"}
    if not isinstance(items, list) or not items:
        return {"ok": False, "error": "没有可记录的食物"}
    r = N.add_meals(d, items)
    return {"ok": True, "date": d, **r}


def meal_estimate(image_b64: str, mime: str = "image/jpeg", note: str = "") -> dict:
    """拍照识热量：图片（+ 可选一句描述）交给视觉模型，返回食物清单（不落库）。"""
    from . import llm
    from . import nutrition as N

    if not llm.is_enabled():
        return {"ok": False, "code": "off",
                "error": "AI 功能已关闭。在「我的 → AI 模型服务」里打开后再拍。"}
    try:
        return {"ok": True, **N.estimate_meal(image_b64, mime or "image/jpeg", note)}
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    except llm.LLMError as e:
        return {"ok": False, "error": e.message, "code": e.kind}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


# ---------------------------------------------------------------- Keep
def _mask_phone(p: str) -> str:
    p = str(p or "")
    return (p[:3] + "****" + p[-4:]) if len(p) >= 8 else p


def keep_status() -> dict:
    """Keep 登录态（只看本地凭据，不联网）。"""
    try:
        from . import keep as K

        cloud = K.KeepCloud(HOME)
        ok = cloud.load()
        return {"ok": True, "logged_in": ok,
                "mobile": _mask_phone(cloud.mobile) if ok else "",
                "user_id": cloud.user_id if ok else "",
                "can_relogin": bool(cloud.mobile and cloud.password)}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def keep_login(mobile: str, password: str) -> dict:
    """账号密码登录 Keep（私有接口）。账密用 secretstore 加密后存 0600。"""
    if not mobile or not password:
        return {"ok": False, "error": "账号和密码都要填"}
    from . import keep as K

    cloud = K.KeepCloud(HOME)
    cloud.load()
    try:
        r = cloud.login(mobile, password)
    except K.KeepError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    return {"ok": True, "user_id": r.get("user_id"), "mobile": _mask_phone(mobile)}


def keep_logout() -> dict:
    try:
        from . import keep as K

        K.KeepCloud(HOME).clear()
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def _act_count(store) -> int:
    try:
        return int(store.conn.execute(
            "SELECT COUNT(*) FROM activities").fetchone()[0])
    except Exception:      # noqa: BLE001
        return 0


def _latest_run(store) -> dict | None:
    """最新一条跑步活动的摘要，给「刚跑完」通知用。

    只在**真的刚跑完**时返回：后台第一次全量拉历史、或者在地铁里憋了两小时
    才连上网，都会「拉到新活动」，但那时候弹「刚跑完」是撒谎。所以按活动
    结束时间卡一个 3 小时的窗，超了就只入库、不通知。
    """
    try:
        r = store.conn.execute(
            "SELECT type, distance_m, duration_s, start_ts, date, activity_id"
            " FROM activities ORDER BY date DESC, activity_id DESC LIMIT 1").fetchone()
        from .explore import is_run

        if not r or not is_run(r["type"]):
            return None
        km = round(float(r["distance_m"] or 0) / 1000.0, 2)
        if km <= 0.2:
            return None       # 误触记录不值得弹通知
        dur = float(r["duration_s"] or 0)
        try:
            start = float(r["start_ts"] or 0)
        except (TypeError, ValueError):
            start = 0.0
        if start and time.time() - (start + dur) > 3 * 3600:
            return None
        return {
            "km": km,
            "mins": int(dur // 60),
            # 每公里秒数：通知里显示成 4'58"，比「42 分钟」更像个跑者关心的数
            "pace_s": int(round(dur / km)) if dur and km else 0,
            "date": str(r["date"] or ""),
            "aid": str(r["activity_id"] or ""),
        }
    except Exception:      # noqa: BLE001
        return None


_CREDS_WARNED = False


def _native_creds() -> dict:
    """Android Keystore 里已保存的账密，只用于**静默续期**。

    自动同步是纯 Python 触发的，拿不到 `MainActivity` 手里的 `secrets`；
    但 Chaquopy 允许 Python 调 Android/Java 类，所以这里分两条路读：

    1. 先试 `mm.runnercoach.app.Secrets`（debug 包 / 已加 keep 规则时最省事）。
    2. **release 包会被 R8 改名**（实测 `Secrets` → `K4`），类名查不到；
       于是直接按同一套约定读 `gc_secrets` 的 SharedPreferences，
       用 AndroidKeyStore 的 `garmin_coach_master` 密钥解密。只用标准类，
       R8 不会动，和 `Secrets.kt` 的格式一一对应（AES/GCM/NoPadding）。

    桌面没有 `java` 模块 → 返回空 dict，调用方退回「只用 token」的旧行为。
    **不落盘、不写 meta、不打日志**：只在本次同步的内存里用一次。
    这也是手动下拉刷新早就在做的事（`doSync` 把账密传进 `sync()`），
    自动同步以前没传，才会出现「账号明明是好的，每次打开都提示过期」。
    """
    try:
        from java import jclass

        ctx = jclass("com.chaquo.python.Python").getPlatform().getApplication()
    except Exception:      # noqa: BLE001 - 桌面 / 非 Chaquopy 环境
        return {}

    def _s(fn):
        try:
            return fn() or None
        except Exception:      # noqa: BLE001 - 解密失败就当没存
            return None

    # 路线 1：直接调 App 的 Secrets（类名未被混淆时）
    try:
        s = jclass("mm.runnercoach.app.Secrets")(ctx)
        out = {
            "garmin": (_s(s.email), _s(s.password)),
            "coros": (_s(s.corosEmail), _s(s.corosPassword)),
            "keep": (_s(s.keepMobile), _s(s.keepPassword)),
        }
        if any(v[0] or v[1] for v in out.values()):
            return out
    except Exception:      # noqa: BLE001 - release 改名后走路线 2
        pass

    # 路线 2：按 Secrets.kt 的存储约定直接解密
    try:
        prefs = ctx.getSharedPreferences("gc_secrets", 0)
        Base64 = jclass("android.util.Base64")
        Cipher = jclass("javax.crypto.Cipher")
        GCMSpec = jclass("javax.crypto.spec.GCMParameterSpec")
        ks = jclass("java.security.KeyStore").getInstance("AndroidKeyStore")
        ks.load(None)
        entry = ks.getEntry("garmin_coach_master", None)
        if entry is None:
            return {}
        key = entry.getSecretKey()

        def dec(iv_key: str, ct_key: str):
            iv = prefs.getString(iv_key, None)
            ct = prefs.getString(ct_key, None)
            if not iv or not ct:
                return None
            c = Cipher.getInstance("AES/GCM/NoPadding")
            c.init(2, key, GCMSpec(128, Base64.decode(iv, Base64.NO_WRAP)))
            raw = c.doFinal(Base64.decode(ct, Base64.NO_WRAP))
            return bytes(raw).decode("utf-8", "replace") or None

        def plain(key_name: str):
            try:
                return prefs.getString(key_name, None) or None
            except Exception:      # noqa: BLE001
                return None

        return {
            "garmin": (plain("email"), _s(lambda: dec("iv", "pwd"))),
            "coros": (plain("coros_email"),
                      _s(lambda: dec("coros_iv", "coros_pwd"))),
            "keep": (plain("keep_mobile"),
                     _s(lambda: dec("keep_iv", "keep_pwd"))),
        }
    except Exception as e:      # noqa: BLE001 - Keystore 被清 / 格式变了
        # 只记一次：这条链路坏了不会让同步崩，但会退回「过期只能提示」，
        # 排查时要能在诊断日志里看到原因。不记凭据本身。
        global _CREDS_WARNED
        if not _CREDS_WARNED:
            _CREDS_WARNED = True
            try:
                from . import diag
                diag.log_exc("sync.creds", e)
            except Exception:      # noqa: BLE001
                pass
        return {}


def sync_all(days: int = 1) -> dict:
    """按用户已配置的数据源依次同步，返回新增活动数。

    为什么要有这个
    --------------
    首页自动同步和后台定时同步原先都只调 `sync()`（佳明），高驰和 Keep 的
    用户每次都得手动点「数据源 → 同步」。这里把三个源收成一个入口，两处
    复用，免得以后再加一个源要改两遍。

    **只同步有凭据的源**：看本地会话/登录态，不再靠 `last_sync*` 反推。
    没配过的源不试——高驰要 24h 过期的 token、Keep 要登录态，白试一次
    要多等两秒；更糟的是失败会被当成「登录已失效」去打扰用户。

    **能续期就续期**：Android 上从 Keystore 取已存账密传给各源，佳明 JWT
    过期、Keep token 过期都能在后台静默重登一次。只有确实需要验证码/密码
    错误时才把源放进 `need_login`。
    """
    from .store import Store

    creds = _native_creds()

    store = Store(DB)
    try:
        before = _act_count(store)
        used: list[str] = []
        failed: list[str] = []
        need_login: list[str] = []
        need_key: list[str] = []
        # 佳明「配过源」的判据：有会话 **或** 有 API key。
        # 只配了 key（从没走浏览器登录）的机器，以前会被判成没配、永远不同步。
        # key **过期**也算「配过」：跳过它只会让数据悄悄停更，用户什么提示都
        # 收不到。让它跑一次，`sync()` 会回 need_key，界面才说得清「去换一张」。
        from . import garmin_api as _GA4

        def _garmin_alive() -> bool:
            if _garmin_session_ok() or _GA4.usable():
                return True
            try:
                return bool(_GA4.state().get("has_key"))
            except Exception:      # noqa: BLE001 - 读不到状态就当没配
                return False

        for name, fn, key, alive in (
            ("garmin", sync, "last_sync", _garmin_alive),
            ("coros", coros_sync, "last_sync_coros", _coros_session_ok),
            # Keep 的 alive 以前是 None：只认「同步成功过」的 last_sync_keep。
            # 这有两个坑：①刚登录、还没同步过 → 永远不试；②从没登录过但
            # 库里留着一个空的 last_sync_keep → 也不该试，却会在某些旧库里
            # 被当成「配过」。现在判据改成**本地真有登录凭据**，没登录就不碰。
            ("keep", keep_sync, "last_sync_keep",
             lambda: bool(keep_status().get("logged_in"))),
            # 华为官方 Health Kit：只有锻炼记录，没有日常体征。
            # 没授权就跳过，不要把「没连过」当成「登录失效」去打扰用户。
            ("huawei_health", hwhealth_sync, "last_sync_hwhealth",
             lambda: bool(hwhealth_status().get("logged_in"))),
        ):
            # 判据：**有会话或有账密**。以前是 `last_sync* or 有票据`，于是
            # 「从没登录过、但库里留着一个空/旧 last_sync_keep」也会被当成
            # 配过源去试一次，失败后把 Keep 塞进 need_login——用户明明没登录
            # Keep，每次打开 App 都被提示「Keep 登录已失效」。
            # 现在：有 alive 判据的源（三个都有）只看**本地会话或已存账密**；
            # 两者都没有就是用户自己退出/没配过，不该再当成「过期」反复提示。
            _e, _p = creds.get(name) or (None, None)
            if alive is not None:
                if not (alive() or (_e and _p)):
                    continue
            elif not store.get_meta(key):
                continue
            try:
                if name == "garmin":
                    _e, _p = creds.get("garmin") or (None, None)
                    r = fn(days=days, email=_e, password=_p)
                elif name == "coros":
                    _e, _p = creds.get("coros") or (None, None)
                    r = fn(days=days, email=_e or "", password=_p or "")
                elif name == "huawei_health":
                    r = fn(days=days)
                else:
                    _m, _p = creds.get("keep") or (None, None)
                    r = fn(days=days, mobile=_m or "", password=_p or "")
            except Exception:      # noqa: BLE001 - 一个源坏了不该影响别的
                failed.append(name)
                continue
            # **关键**：sync()/coros_sync() 失败时是「返回 ok=False」，不抛异常。
            # 原来这里只看有没有抛，于是会话过期被当成同步成功，前端收到
            # ok=True + new=0 就静默什么都不做——用户看到的永远是「没自动更新」。
            if isinstance(r, dict) and r.get("ok") is False:
                failed.append(name)
                if r.get("need_login") or r.get("need_mfa"):
                    need_login.append(name)
                # key 失效单独记：这不是「该登录了」，而是「该换一张 key」。
                # 混进 need_login 会让用户去重新登录（登了也没用，那条路还过不了
                # 验证码），是最招人烦的一种错误引导。
                if r.get("need_key"):
                    need_key.append(name)
                continue
            used.append(name)
        after = _act_count(store)
        out = {"ok": bool(used), "sources": used, "failed": failed,
               "new": max(0, after - before)}
        if need_key:
            out["need_key"] = need_key
        if need_login:
            # 交给界面提示「去「我的」重新连一下」。这是自动同步唯一救不了
            # 的情况：后台不能存密码，佳明 JWT 几小时一过期。
            out["need_login"] = need_login
        if out["new"] > 0:
            run = _latest_run(store)
            if run:
                out["run"] = run
        return out
    finally:
        try:
            store.conn.close()
        except Exception:      # noqa: BLE001
            pass


def keep_sync(days: int = 30, mobile: str = "", password: str = "") -> dict:
    """拉 Keep 运动摘要并写入 activities（source=keep，无轨迹）。"""
    from . import keep as K
    from .store import Store

    store = Store(DB)
    try:
        # 统一取数入口：失败归类 / 数据健康（keep 源）/ 诊断事件一处管。
        # 账密重登在 K.sync 内部按 401 自动做一次，不经过续签钩子。
        res = _fetch.call(
            "keep", "sync",
            lambda _t: K.sync(store, HOME, days=days, mobile=mobile,
                              password=password),
            auto_renew=False)
    finally:
        store.conn.close()
    if not res["ok"]:
        raw = res["error"]
        name, sep, text = raw.partition(": ")
        if not sep:
            name, text = "", raw
        if name == "KeepAuthError" or res.get("reason") == "auth":
            return {"ok": False, "need_login": True, "error": text or raw}
        if name == "KeepError":
            return {"ok": False, "error": text}
        return {"ok": False, "error": raw}
    return {"ok": True, **(res["value"] or {})}


def coros_logout() -> dict:
    try:
        from . import coros as C

        C.CorosCloud(HOME).clear()
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def coros_sync(days: int = 30, email: str = "", password: str = "") -> dict:
    """拉高驰每日指标 + 活动入库。token 24h 过期，带凭据就静默重登一次。"""
    from . import coros as C

    _t0 = time.monotonic()
    store = Store(DB)
    try:
        # 统一取数入口：失败归类 / 数据健康（coros 源）/ 诊断事件一处管。
        # 静默重登在 C.sync → _with_relogin 里做，不经过续签钩子。
        res = _fetch.call(
            "coros", "sync",
            lambda _t: C.sync(store, HOME, days=days,
                              email=email or None, password=password or None),
            auto_renew=False)
    finally:
        store.conn.close()
    if not res["ok"]:
        raw = res["error"]
        name, sep, text = raw.partition(": ")
        if not sep:
            name, text = "", raw
        if name == "CorosAuthError" or res.get("reason") == "auth":
            return {"ok": False, "need_login": True, "error": text or raw}
        if name == "CorosError":
            return {"ok": False, "error": text}
        return {"ok": False, "error": raw}
    r = res["value"] or {}
    # 授权过官方 MCP 的话顺带补睡眠：REST 里没有睡眠，这一步失败不影响同步结果。
    # 授权被服务端判失效时（credentials missing / identity mismatched），同一个
    # token 重试没用：自动同步冷却 6 小时，别每轮都白打两三次请求（2026-12-28
    # 用户反馈「双源同步特别慢」，diag 里每轮同步都是一样的 MCP 失败）。
    sleep_days = 0
    try:
        from . import coros_mcp as MC

        if (MC.CorosMcp(HOME, _coros_region()).status()["authorized"]
                and not _mcp_sleep_blocked()):
            _sr = coros_mcp_sleep(days)
            sleep_days = int(_sr.get("sleep_days") or 0)
            if not _sr.get("ok") and _sr.get("auth"):
                _mcp_sleep_set(time.time() + MCP_SLEEP_COOL_S)
                from . import diag as _dg

                _dg.log_exc("coros_mcp.sleep",
                            "授权失效，6 小时内不再自动拉睡眠：" + str(_sr.get("error") or "")[:200])
    except Exception as e:
        from . import diag as _dg

        _dg.log_exc("coros_mcp.sleep", e)
    # 同步收尾顺手补几条评估用的旧活动明细——和 `_sync_with_body` 里给佳明挂的
    # 那一段是同一个理由：高驰的明细也只在「点开某次活动」时才抓，旧课缺
    # laps/series 会让能力评估的 5 km 连续跑 / 长跑 / 心率分区缺证据、分数
    # 失真（2026-12-23 用户反馈「数据错误」）。高驰走 REST 通道，由
    # `ability_topup` 按来源分派；失败不影响同步结果。
    tp = {}
    try:
        tp = ability_topup(cap=3, budget=2.5)
    except Exception as e:      # noqa: BLE001
        from . import diag as _dg2

        _dg2.log_exc("coros.ability_topup", e)
    return {"ok": True, "daily": r.get("daily", 0), "activities": r.get("activities", 0),
            "range": r.get("range"), "relogged": r.get("relogged", False),
            "sleep_days": sleep_days,
            "details_filled": int(tp.get("filled") or 0),
            "sec": round(time.monotonic() - _t0, 1)}


# ---------------------------------------------------------------- 同步
def _sync_needs_full() -> bool:
    """这次同步是否应该按 `days` 拉满、而不是被「增量只看最近 10 天」截断。

    首次同步 / 久未同步时 `daily` 为空或最后一条已是一周前：`SyncService.sync`
    的 `INCREMENTAL_DAYS=10` 上限只是给「每天打开刷一下」省请求用的，套在
    30 天的首同步上会只落最近 10 天日数据，前 20 天再也没人补（之后日常只拉 days=3）。
    2026-12-19 新用户 19：网页版首同步（days=30）后 60 条活动却只有
    12-10~12-19 十天 daily。库里有近期数据时才保留 10 天上限。
    """
    try:
        p = Path(DB)
        if not p.is_file():
            return True
        con = sqlite3.connect(str(p), timeout=5)
        try:
            r = con.execute("SELECT MAX(date) FROM daily").fetchone()
        finally:
            con.close()
        mx = str(r[0] or "")[:10] if r else ""
    except Exception:              # noqa: BLE001 - 查不到就按「该拉满」处理
        return True
    if not mx:
        return True
    try:
        return (dt.date.today() - dt.date.fromisoformat(mx)).days > 7
    except ValueError:
        return True


def sync(days: int = 30, email: str | None = None, password: str | None = None,
         with_body: bool = True, progress=None, force: bool = False,
         end: str | None = None, activity_pages: int = 1,
         bulk: bool = False, incremental: bool = True,
         deep: bool = False) -> dict:
    """拉数据。`email/password` 只在会话过期时用来续一次，不会被写盘。

    增量是默认行为：已有数据且早已过完的日子不会再请求一遍，
    所以「下拉刷新」通常只拉今天一天——一轮 8 个请求（会话校验 1 +
    日数据 3 + 活动 1 + 近三个月日历 3），两秒左右结束。
    远期课表每周才全量补一次，日常不为它多等 4 次往返。
    需要整段重拉（换表盘 / 补历史字段）时传 `force=True`。

    `end` 是区间结束日（默认今天），`activity_pages` 是活动列表翻页数——
    两个都是末尾新增参数，旧 APK 的四参数调用完全不受影响。
    """

    def cb(i, n, d):
        if progress:
            try:
                progress(i, n, d)
            except Exception:
                pass

    # 首次 / 超过一周没同步：按 days 拉满，别被增量 10 天上限截断（见上面注释）
    if incremental and _sync_needs_full():
        incremental = False

    # ---- 通道选择：官方 API 优先，浏览器会话兜底 -------------------------
    # 为什么优先：会话两小时过期、续期要过 Cloudflare 门户，一夜能弹三次登录；
    # API key 是长期的，换 token 不需要人。这条通道**只读健康与活动**，
    # 课表（日历）仍然只能由会话拉——`SyncService.sync_plan` 会自己跳过。
    #
    # 冲突规则（很重要，别以后改成「两边都拉再合并」）：
    #   1. 一轮同步只走一条通道，不做双写合并——半新半旧比整份旧更难解释；
    #   2. API 失败（网络 / key 失效）**静默退到会话**，不因此弹登录；
    #   3. 只有「会话也失败」才报 need_login，而且写操作（推课表）才值得打扰。
    from . import garmin_api as GA

    _api_auth_failed = False
    _api_tried = GA.usable()
    if _api_tried:
        try:
            got = GA.sync(days=days, end=end, force=force,
                          activity_pages=activity_pages, progress=cb, bulk=bulk,
                          incremental=incremental, deep=deep)
        except GA.ApiAuthError as e:
            from . import diag as _dg2

            _dg2.log_exc("sync.api.auth", e)
            _api_auth_failed = True
            got = None
            _fetch.record("garmin_api", False, reason="auth")
        except Exception as e:      # noqa: BLE001 - 任何意外都退回会话
            from . import diag as _dg2

            _dg2.log_exc("sync.api", e)
            got = None
            _fetch.record("garmin_api", False, reason=_fetch.classify(e))
        else:
            # 数据健康账本：API 通道这一轮到底成没成（健康条据此显示 佳明 API ✓）
            _fetch.record("garmin_api", bool(got and got.get("ok")),
                          reason="" if (got and got.get("ok")) else "empty")
        if got and got.get("ok"):
            # 官方 API 有几天只回活动、不回日汇总/睡眠/HRV（端点权限或返回体差异）。
            # 那几天的关键格会空着，首页就只剩「—」。有会话时用会话补一次——
            # 只补最近 3 天、只补缺的那几天，补不到就算了，绝不反过来覆盖 API 写的数据。
            try:
                _fill_gaps()
            except Exception as e:      # noqa: BLE001 - 补缺失败不能影响本轮结果
                from . import diag as _dg3

                _dg3.log_exc("sync.gapfill", e)
            return _sync_with_body(got, days=days, with_body=with_body)

    # 有 key 但已经过期（或没有密码可续期）：这时候该说「换一张 key」，
    # 而不是「请登录」。只配 key 的机器没有账密，登录这条路对它根本走不通——
    # 佳明登录页强制人机校验，程序里登不进去。
    _key_expired = False
    if not _api_auth_failed and not (email and password):
        try:
            _ks = GA.state()
            _key_expired = bool(_ks.get("has_key")) and bool(_ks.get("expired"))
        except Exception:      # noqa: BLE001 - 状态读不到就按原逻辑走
            _key_expired = False

    # 日常增量一轮只有 8 个请求，0.5s 间隔在里面占三四秒；
    # 补历史、日常都收紧，靠 net.py 的 429 自适应兜底
    _gap = BULK_MIN_INTERVAL if bulk else FAST_MIN_INTERVAL
    # 顺手续一口 SSO（40 分钟一次，自带节流）：**票还没过期时也要换一次**，
    # 因为佳明 SSO 会话空闲一小时就作废，等 JWT 到期才续必然 403
    # （2026-12-08 实测：35 分钟前的会话能换票，1.5 小时前的一律失败）。
    # 后台同步 15 分钟一轮，这里 40 分钟节流 = 每条命都喂得住。
    try:
        from .auth import keepalive as _g_ka

        _g_ka(HOME, 40)
    except Exception:      # noqa: BLE001 - 保鲜失败不能挡住同步
        pass
    try:
        client = _client(email, password, revalidate=True, min_interval=_gap)
    except MfaRequired:
        return {"ok": False, "need_mfa": True, "error": "续期需要邮箱验证码，请重新登录"}
    except AuthError as e:
        # App 刚回到前台时，首屏自动同步和 onResume 触发的隐藏 WebView 续签
        # 是并发的：WebView 换到新票通常要几秒，这里若续签正在进行就等它落盘
        # 再建一次 client——否则先报「需要登录」，几秒后续上了提示还挂着，
        # 用户就以为必须去点网页登录。
        client = None
        if wait_silent_renew(6.0):
            try:
                client = _client(email, password, revalidate=True,
                                 min_interval=_gap)
            except MfaRequired:
                return {"ok": False, "need_mfa": True,
                        "error": "续期需要邮箱验证码，请重新登录"}
            except AuthError as e2:
                e = e2
            except Exception:      # noqa: BLE001 - 照样按下面的原因说
                pass
        if client is None:
            if _api_auth_failed or _key_expired:
                # key 失效 + 会话也不行：这时候喊「请登录」是错的引导——用户手里
                # 有一张坏 key，去换一张比再登一次更快，而且不会让人以为密码丢了。
                return {"ok": False, "need_key": True,
                        "error": "佳明 API 密钥已失效，去「我的 → 佳明」换一张"}
            if _api_tried and not (email and password):
                # 有 key 但这次没连上（网络/DNS/佳明抽风）：不是「该登录」。
                # 只配 key 的机器没有密码，弹登录框会把人引到一条走不通的路。
                return {"ok": False, "error": "佳明这次没连上，稍后会自动重试"}
            return {"ok": False, "need_login": True, "error": str(e)}

    store = Store(DB)

    def _sync_try(cli):
        return SyncService(cli, store).sync(
            days=days, end=end, extras=False, progress=cb, force=force,
            activity_pages=activity_pages, bulk=bulk,
            incremental=incremental, deep=deep)

    _renew_err = {"mfa": False, "err": ""}

    def _sync_renew():
        """会话在同步途中过期：先试免密码续期再重建 client（旧逻辑原样保留）。

        旧代码在这条分支里分三层说话（SSO 还在只是没连上 / key 失效别喊登录 /
        真的只剩登一次）；fetch.call 只看到「续上没续上」，所以这里把需要
        单独说清的两种情况记下来，失败分支再按老口径返回。
        """
        renewed = False
        try:
            renewed = bool(GarminCNAuth(HOME).renew())
        except Exception:      # noqa: BLE001 - 续期失败按「需要登录」处理
            renewed = False
        if not renewed and not (email and password):
            return None
        try:
            return _client(email, password, min_interval=_gap)
        except MfaRequired:
            _renew_err["mfa"] = True
            return None
        except Exception as e:  # noqa: BLE001
            _renew_err["err"] = f"{type(e).__name__}: {e}"
            return None

    # 会话在同步途中过期：走统一取数入口（fetch.call），401 类失败免密续签重试一次。
    # 这里以前只在「存了邮箱+密码」时才重试，而明文密码早已按安全口径删掉
    # （`_save_cfg` 里 pop），于是这个分支永远走到「请重新登录」——真机一天被弹
    # 好几次，就是它。`renew()` 不碰密码，失败也不比原来糟。
    _sres = _fetch.call(
        "garmin", "sync",
        lambda ticket: _sync_try(client if ticket is None else ticket),
        renew=_sync_renew)
    if not _sres["ok"]:
        if str(_sres["error"]).startswith("MfaRequired"):
            return {"ok": False, "need_mfa": True, "error": "续期需要验证码"}
        if _sres["attempts"] > 1:
            # 续签后重试仍失败：旧口径一律按「需要登录」（即便这次是断网/解析错），
            # 带上具体异常。
            return {"ok": False, "need_login": True,
                    "error": _sres["error"] or "会话已过期"}
        if _sres["reason"] != "auth":
            # 非登录类失败（断网 / 解析 / 服务端错误）：带原始异常说话，延续老口径
            return {"ok": False, "error": _sres["error"] or "同步失败"}
        if _renew_err["mfa"]:
            return {"ok": False, "need_mfa": True, "error": "续期需要验证码"}
        if _renew_err["err"]:
            return {"ok": False, "need_login": True, "error": _renew_err["err"]}
        if _api_auth_failed or _key_expired:
            return {"ok": False, "need_key": True,
                    "error": "佳明 API 密钥已失效，去「我的 → 佳明」换一张"}
        if _api_tried:
            # 有 key 只是这次没连上：别喊登录（理由同上）
            return {"ok": False, "error": "佳明这次没连上，稍后会自动重试"}
        return {"ok": False, "need_login": True, "error": "会话已过期"}
    res = _sres["value"]

    out = {"ok": True, "range": res["range"], "days": res["days"],
           "fetched": res.get("fetched", res["days"]),
           "skipped": res.get("skipped", 0),
           "requests": res.get("requests", 0),
           "activities": res["activities"], "errors": res["errors"],
           # 数据源自己交代的「最早一条记录」：列表翻到底时它才是权威值，
           # 补历史靠它决定什么时候停。
           "earliest_activity": res.get("earliest_activity"),
           "list_exhausted": bool(res.get("list_exhausted"))}

    return _sync_with_body(out, days=days, with_body=with_body)


def _fill_gaps(days: int = 7) -> int:
    """用会话把最近几天缺的关键格补上，返回补了几天。

    为什么只补「最近 7 天」：远端日期的睡眠/HRV 不会变，缺了多半是当时那轮
    没拉到；补一次就够，不必把 30 天全再走一遍会话。之所以从 3 天放宽到 7 天：
    整行覆盖那个 bug 会把连续几天的值一起抹掉，只补 3 天留了个尾巴。

    为什么要存在：API 通道是**只读的官方接口**，字段覆盖面和网页会话不完全
    一致。以前一条通道走到底，API 拉不到的部分就永远空着——用户看到的是
    「首页的 HRV、睡眠、心率都没了」。这里只在**确实缺**的时候才多打几次请求，
    补不到（会话过期/接口没给）也不报错、不打扰。
    """
    if not _garmin_session_ok():
        return 0
    try:
        store = Store(DB)
    except Exception:      # noqa: BLE001
        return 0
    try:
        today = dt.date.today()
        missing = []
        for i in range(max(1, min(7, int(days)))):
            d = (today - dt.timedelta(days=i)).isoformat()
            try:
                row = store.day(d) or {}
            except Exception:      # noqa: BLE001
                continue
            if not (row.get("sleep_total_min") and row.get("hrv_night")
                    and row.get("resting_hr")):
                missing.append(d)
        if not missing:
            return 0
        # 补一次就够，但**失败也会留下空洞**（会话过期、那天真没有）。不节流的话
        # 每次同步都会走一遍会话：创建客户端、可能还要续期，几秒起步，而且永远
        # 补不上——用户的感觉就是「更新越来越慢」。6 小时内只试一次。
        now = dt.datetime.now()
        try:
            last = dt.datetime.strptime(
                str(store.get_meta("gapfill_at") or ""), "%Y-%m-%d %H:%M:%S")
            if (now - last).total_seconds() < 6 * 3600:
                return 0
        except ValueError:
            pass
        try:
            store.set_meta("gapfill_at", now.strftime("%Y-%m-%d %H:%M:%S"))
        except Exception:      # noqa: BLE001 - 记不上就退化成不节流，不影响正确性
            pass
        client = _client(None, None, min_interval=FAST_MIN_INTERVAL)
        svc = SyncService(client, store)
        ok = 0
        for d in missing:
            try:
                svc.sync_day(d)
                ok += 1
            except Exception:      # noqa: BLE001 - 一天失败不耽误别的天
                break
        return ok
    finally:
        try:
            store.conn.close()
        except Exception:      # noqa: BLE001
            pass


def ability_topup(db_path=None, cap: int = 8, budget: float = 6.0,
                  days: int = 270) -> dict:
    """补抓评估窗口内缺明细的跑步课（laps/series），供同步收尾与评估页懒补。

    背景：活动详情平时只在**点开某次活动**时才抓；手机端绝大多数旧课没点开
    过，`activity_detail` 缺 payload。能力评估的 5km 连续跑 / 分圈 / 爬楼 VAM /
    比赛后段 / 漂移全读它，缺了就会缺证据、分数偏乐观（真机网页 63 / 手机 73
    就是这个差）。这里按近→远补一批：最多 `cap` 条、最多 `budget` 秒；单条
    失败记 `adtop:<aid>`，同一条最多试 2 次（`assess.detail_gaps` 会跳过）。

    **按每条活动的来源选通道**（2026-12-19 高驰用户反馈显示「佳明未登录」）：
      - 高驰活动（source=coros）→ `coros.fetch_detail`（高驰 REST，token 失效时报
        「高驰登录已过期」而不是佳明）；
      - 佳明活动：会话（session.json）优先，失败/没有则官方 API 密钥
        `activity.ensure_api`（单活动+FIT，见 activity.fetch_api 的兜底）。
    只有对应来源确实没连接才报错；错误文案必须点名来源。
    """
    from . import activity as ACT
    from . import assess as AS

    db = Path(db_path or DB)
    data_dir = db.parent
    gaps = AS.detail_gaps(db, days=days)
    out = {"ok": True, "gaps": len(gaps), "filled": 0, "tried": 0, "error": ""}
    if not gaps:
        return out

    has_session = (data_dir / "session.json").is_file()
    has_coros = (data_dir / "coros_auth.json").is_file()
    try:
        from . import garmin_api as GA

        has_key = bool(GA.usable())
    except Exception:              # noqa: BLE001
        has_key = False
    # 高驰活动要 coros_auth；佳明活动要会话或 key。全都没有才早退。
    kinds = {str(g.get("src") or "garmin") for g in gaps}
    if not (has_session or has_key or has_coros):
        out.update(ok=False,
                   error="还没有连接数据源（佳明登录 / 佳明 API 密钥 / 高驰都不在），拉不到分圈/时序明细")
        return out

    client = None
    session_err = ""
    if has_session and (kinds - {"coros"}):
        try:
            client = _client(min_interval=0.25)
        except AuthError as e:
            # 票可能过期但 SSO 还在：免密续一次（手机网络通常能过门户）
            try:
                client = _renew_client(min_interval=0.25)
            except Exception:      # noqa: BLE001
                client = None
            if client is None:
                session_err = _login_hint(e)
        except Exception as e:     # noqa: BLE001 - 没会话/网络不通：不补
            session_err = f"{type(e).__name__}: {e}"
            client = None

    store = Store(db)
    t0 = time.monotonic()
    try:
        for it in gaps:
            if out["tried"] >= cap or time.monotonic() - t0 > budget:
                break
            aid = str(it.get("aid") or "")
            if not aid:
                continue
            src = str(it.get("src") or "garmin")
            if src == "coros":
                if not has_coros:
                    out.update(ok=False,
                               error="还没有连接高驰（高驰登录已过期或未连接），补不了高驰活动的分圈/时序")
                    break
            elif client is None and not has_key:
                out.update(ok=False,
                           error=session_err or "没有可用的佳明登录态（API 密钥也不可用）")
                break
            out["tried"] += 1
            try:
                row = store.get_activity(activity_id=aid) or {}
                if src == "coros":
                    from . import coros as C

                    pay = C.fetch_detail(store, data_dir.parent, row)
                    store.save_detail(aid, pay)
                    det = store.get_detail(aid) or pay or {}
                elif client is not None:
                    ACT.ensure(store, client, aid, force=bool(it.get("stale")))
                    det = store.get_detail(aid) or {}
                else:
                    _p = ACT.ensure_api(store, aid, sport=str(row.get("type") or ""),
                                        force=bool(it.get("stale")))
                    det = store.get_detail(aid) or _p or {}
                if not AS._has_eval_detail(det):
                    raise ValueError("详情仍缺 laps/series")
                store.set_meta(f"adtop:{aid}", "ok")
                out["filled"] += 1
            except Exception as e:  # noqa: BLE001 - 单条失败不影响其余
                name = type(e).__name__
                if name == "CorosAuthError":
                    out.update(ok=False,
                               error="高驰登录已过期，去账号页重新连接高驰即可恢复")
                    break
                if name in ("SessionExpired", "AuthError"):
                    out.update(ok=False, error=_login_hint(e))
                    break
                old = str(store.get_meta(f"adtop:{aid}") or "")
                n = int(old) if old.isdigit() else 0
                try:
                    store.set_meta(f"adtop:{aid}", str(n + 1))
                except Exception:  # noqa: BLE001
                    pass
    finally:
        try:
            store.conn.close()
        except Exception:  # noqa: BLE001
            pass
    if out["filled"]:
        try:
            AS._BUILD_MEM.clear()   # 详情变了：评估缓存下一轮立刻重算
        except Exception:  # noqa: BLE001
            pass
    return out


def _sync_with_body(out: dict, days: int, with_body: bool) -> dict:
    """同步成功后的收尾：体重来源、以及把会话交给云端网页版。

    抽出来是因为现在有两条取数通道（API / 会话），收尾逻辑必须完全一样——
    抄两遍的话，早晚有一边忘了补体重。
    """
    # 同步收尾顺手补几条评估用的旧活动明细（手机端旧课大多没点开过；缺
    # laps/series 会让能力评估缺证据、分数偏乐观）。每次几条 + 预算，失败
    # 不影响同步结果；后面的同步轮次与评估页懒补会继续把缺口补完。
    if out.get("ok"):
        try:
            _tp = ability_topup(cap=3, budget=2.5)
            if _tp.get("filled"):
                out["ability_topup"] = {"filled": int(_tp.get("filled") or 0)}
        except Exception:          # noqa: BLE001
            pass
    if with_body:
        try:
            from . import body as B

            n, recs = B.sync_preferred(Store(DB), HOME, days=min(max(days, 7), 120))
            out["body"] = {"count": n, "latest": recs[-1]["date"] if recs else None}
        except Exception as e:      # noqa: BLE001
            out["body"] = {"count": 0, "error": f"{type(e).__name__}: {e}"}

    # 顺手把登录态交给平台：网页版在服务器上，而服务器（机房 IP）过不了佳明
    # 登录页的 Cloudflare 挑战。走 API 通道时本地可能没有新鲜 Cookie，
    # push 自己会 skip，失败也不影响同步结果。
    try:
        from . import websession

        _push = websession.push()
        if _push.get("ok") and not _push.get("skipped"):
            out["web_session"] = "已同步"
    except Exception:      # noqa: BLE001 - 回传是附赠动作
        pass
    return out


def sync_range(start: str, end: str | None = None,
               email: str | None = None, password: str | None = None,
               with_body: bool = True, force: bool = False,
               activity_pages: int | None = None,
               bulk: bool = False, deep: bool = False) -> dict:
    """按日期区间补历史数据（App「拉取更多历史」用）。

    `start` / `end` 是 YYYY-MM-DD，end 默认今天。一次最多 3 年，
    防止误点一次发几百个请求；活动列表按 60 条一页自动翻到区间起点。
    返回结构与 `sync()` 一致，额外带 `start` / `end` / `activity_pages`。

    `deep=True` 时分析窗口之外的老日期也拉睡眠 / HRV（请求翻倍）。
    「补全年」——为了让年报/身体趋势有整年数据——必须带它，否则 120 天
    以前只有日汇总，年报的身体屏就只剩后半年一条线。
    """
    try:
        s = dt.date.fromisoformat(str(start))
        e = dt.date.fromisoformat(str(end)) if end else dt.date.today()
    except (TypeError, ValueError):
        return {"ok": False, "error": "日期格式应为 YYYY-MM-DD"}
    if s > e:
        return {"ok": False, "error": "开始日期不能晚于结束日期"}
    days = (e - s).days + 1
    if days > 1095:
        return {"ok": False, "error": "一次最多补 3 年（1095 天），请分段拉取"}
    pages = activity_pages if activity_pages is not None else min(
        20, max(1, (days + 29) // 30))
    # incremental=False：区间是调用方点名要的，不能再被「只看最近 10 天」截断
    out = sync(days=days, email=email, password=password,
               with_body=with_body, progress=None, force=force,
               end=e.isoformat(), activity_pages=pages, bulk=bulk,
               incremental=False, deep=deep)
    if out.get("ok"):
        out["start"] = s.isoformat()
        out["end"] = e.isoformat()
        out["activity_pages"] = pages
    return out


# ---------------------------------------------------------------- 产出
def _refresh_live(store, date: str) -> None:
    """出图/出报告前刷新一次「会随时间变」的指标（身体电量）。

    `daily` 里的 `bb_high / bb_low` 来自 daily summary，是当天第一次同步的
    快照；「此刻还剩多少」只存在于 bodyBattery 的日内序列里。CLI 出图前本来
    就会拉，App 侧以前没拉 —— 于是手机上一图流的身体电量永远是「未测量」。
    没登录 / 离线都静默跳过，退回库里上一次的值。

    两次提前退出，都是为了别让出图白等一次网络往返（实测一次约 280ms）：
    - **历史日期**：昨天以前的卡不存在「此刻」，库里已有曲线就直接用；
    - **TTL 内**：刚刚拉过（连点两次导出最常见），连客户端都不建。
    """
    from . import live as L

    if date < dt.date.today().isoformat():
        if L._load_series((store.day(date) or {}).get("bb_series")):
            return

    last = store.get_meta(f"bb_fetch:{date}")
    if last:
        try:
            age = (dt.datetime.now()
                   - dt.datetime.strptime(last, "%Y-%m-%d %H:%M:%S")).total_seconds()
            if 0 <= age < L.TTL:
                return
        except ValueError:
            pass

    client = None
    try:
        client = _client()
    except Exception:
        client = None
    try:
        L.body_battery(store, date, client)
    except Exception:
        pass


def dashboard(date: str | None = None, live: bool = True) -> dict:
    """出网页看板，返回文件路径（App 用 WebView 直接读它，或走 start_server）。"""
    store = Store(DB)
    if store.stats()["days"] == 0:
        return {"ok": False, "error": "还没有数据，先同步一次"}

    d = date or dt.date.today().isoformat()
    if live:
        _refresh_live(store, d)
        try:
            from . import live as L

            L.scale(store, HOME)
        except Exception:
            pass

    from .report import render

    out = OUT / f"dashboard-{d}.html"
    try:
        path = render(derive(store, d), store, out)
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    try:
        # latest.html 代表「今天的看板」。查历史日期时不能覆盖它，否则
        # 首页第一项会悄悄变成刚看过的那天，返回今日也回不去。
        if d == dt.date.today().isoformat():
            shutil.copyfile(path, OUT / "latest.html")
    except Exception:
        pass
    return {"ok": True, "html": str(path), "date": d}


def widget_data(date: str | None = None) -> dict:
    """桌面小组件用的「今日数据看板」数据。

    和 `card_html` 的区别：**不做任何网络请求**。小组件会被系统随时拉起
    （每次 onUpdate / 改尺寸），取数必须快；AI 点评只读本地缓存，
    没缓存就用当天的提醒兜底，绝不为了一段话去等模型。
    营养 / 训练 / 活动 / 备赛 / 恢复度全部从本地库与本地 JSON 派生。
    """
    store = Store(DB)
    if store.stats()["days"] == 0:
        return {"ok": False, "error": "还没有数据，先同步一次"}
    d = date or dt.date.today().isoformat()
    try:
        from .metrics import derive
        from .plan import attach
        res = attach(derive(store, d))
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    t = res.get("today") or {}
    rd = res.get("readiness") or {}
    sl = res.get("sleep") or {}
    wk = res.get("week") or {}

    def num(v, dg=0):
        try:
            f = float(v)
        except (TypeError, ValueError):
            return None
        return round(f, dg) if f == f else None

    try:
        day = dt.date.fromisoformat(str(res.get("date") or d))
        label = "%d月%d日" % (day.month, day.day)
        weekday = "周" + "一二三四五六日"[day.weekday()]
    except (TypeError, ValueError):
        label, weekday, day = str(d)[:10], "", dt.date.today()

    # 主指标：恢复度优先，没有就退回睡眠分；两个都没有就只显示「待同步」
    score = num(rd.get("score"))
    level = str(rd.get("level") or "")
    color = str(rd.get("color") or "")
    main_kind = "readiness"
    if score is None:
        score = num(sl.get("score") or sl.get("score_est"))
        if score is not None:
            main_kind, level = "sleep", "睡眠评分"
    if score is None:
        main_kind, level = "none", str(res.get("readiness", {}).get("level") or "待同步")

    wk_dist = None
    if isinstance(wk, dict):
        wk_dist = num((wk.get("dist") or {}).get("now") if isinstance(wk.get("dist"), dict)
                      else wk.get("dist"), 1)

    out = {
        "ok": True,
        "date": label, "weekday": weekday,
        "iso": d,
        "stale": int(res.get("data_stale_days") or 0),
        "main": {"kind": main_kind, "score": score, "level": level, "color": color},
        "sleep_h": num(sl.get("total_h"), 1),
        "sleep_score": num(sl.get("score") or sl.get("score_est")),
        "rhr": num(t.get("resting_hr")),
        "hrv": num(t.get("hrv_night") or t.get("hrv_weekly")),
        "hrv_status": str(t.get("hrv_status") or ""),
        "steps": num(t.get("steps")),
        "step_goal": num(t.get("step_goal")),
        "dist_km": num((num(t.get("distance_m")) or 0) / 1000.0, 2) if t.get("distance_m") else None,
        "bb": num(t.get("bb_now") or t.get("bb_low")),
        "week_km": wk_dist,
        "synced": str(t.get("synced_at") or store.get_meta("last_sync") or ""),
    }
    # 近 7 天的柱状图数据：小组件要想「像看板」，光有数字不够，
    # 得有一条能看出起伏的细柱（活动里程 / 睡眠时长 / 消耗）。
    days = []
    for hh in (res.get("history") or [])[-7:]:
        days.append({
            "d": str(hh.get("date") or "")[5:],
            "km": round(float(hh.get("distance_m") or 0) / 1000.0, 1),
            "sleep": round(float(hh.get("sleep_total_min") or 0) / 60.0, 1),
            "kcal": int(hh.get("calories_total") or 0),
            "steps": int(hh.get("steps") or 0),
        })
    out["days"] = days
    nut = res.get("nutrition") or {}
    it = nut.get("intake") or {}
    out["intake"] = {
        "kcal": int(it.get("kcal") or 0),
        "target": int(nut.get("target_kcal") or 0),
        "goal": str(nut.get("goal_label") or ""),
    }

    # ---- 营养三元素：目标来自 nutrition.targets()，已摄入来自 meals.json。
    # 没记餐也要把目标摆出来：桌面看板回答的是「今天还差多少」，
    # 不是「今天没数据」。蛋白/碳水是下限，脂肪是上限（渲染端按这个着色）。
    out["macro"] = {
        "goal": str(nut.get("goal_label") or ""),
        "logged": bool(it.get("ok")),
        "kcal": int(it.get("kcal") or 0),
        "kcal_target": int(nut.get("target_kcal") or 0),
        "protein": [num(it.get("protein_g")) or 0, num(nut.get("protein_g")) or 0],
        "carb": [num(it.get("carb_g")) or 0, num(nut.get("carb_g")) or 0],
        "fat": [num(it.get("fat_g")) or 0, num(nut.get("fat_g")) or 0],
    }

    # ---- 恢复度分项：环形仪表旁边那几条小横条（睡眠 / HRV / 静息 / 电量）
    out["readiness"] = {
        "score": num(rd.get("score")),
        "level": str(rd.get("level") or ""),
        "color": str(rd.get("color") or ""),
        "parts": [{"name": str(p.get("name") or ""), "score": num(p.get("score")) or 0}
                  for p in (rd.get("parts") or [])][:4],
    }

    # ---- 今日训练计划：日历快照优先；没排课用本地教练处方兜底（纯本地计算）
    plan = res.get("plan")
    # `attach()` 已按 `d` 从周表里重定位，但快照若是上周的（周表里没有今天）
    # 仍会留着旧的 today：小组件绝不能把昨天/上周的课当「今日训练」
    # （2026-12-22 反馈「显示的规划总是 1 天前」）。日期对不上就退回本地处方。
    pt0 = (plan.get("today") or {}) if isinstance(plan, dict) else {}
    try:
        if (not isinstance(plan, dict)
                or str(pt0.get("date") or "")[:10] != d
                or not pt0.get("items")):
            from .plan import from_coach
            plan = from_coach(res, today=d)
    except Exception:
        pass
    # 快照里的 done / trained 是**生成快照那天**标注的：练完之后小组件被系统
    # 重新拉起也只是读旧快照，会一直显示「待完成」（2026-12-26 反馈）。
    # 与 appapi.plan() 同一口径：本地库活动日 + 近 21 天活动行都算完成证据，
    # 每次出组件数据前重算一遍，不靠等下一次日历同步。
    try:
        from .plan import annotate as _annotate
        _ad = _activity_days(d)
        _aev = store.activities(
            (dt.date.fromisoformat(d) - dt.timedelta(days=21)).isoformat(), d)
        plan = _annotate(plan if isinstance(plan, dict) else {}, _ad, d,
                         _aev or (res.get("activities") or []))
    except Exception:                 # noqa: BLE001 - 标注失败也要把课表画出来
        pass
    plan = plan if isinstance(plan, dict) else {}
    pt = plan.get("today") or {}
    first = (pt.get("items") or [{}])[0] or {}
    week_states = []
    for w in (plan.get("week") or [])[:7]:
        if w.get("done"):
            state = "done"
        elif w.get("missed"):
            state = "missed"
        elif w.get("extra"):
            state = "extra"
        elif w.get("items"):
            state = "plan"
        else:
            state = "rest"
        week_states.append({"d": str(w.get("dow") or "")[-1:], "state": state})
    out["plan"] = {
        "name": str(plan.get("name") or ""),
        "title": str(first.get("name") or ("休息日" if pt.get("rest") else "自主训练")),
        "detail": str(first.get("detail") or pt.get("note") or ""),
        "km": num(first.get("km"), 1),
        "minutes": num(first.get("minutes")),
        "rest": bool(pt.get("rest")) or not (pt.get("items")),
        "done": bool(pt.get("done")),
        "trained": bool(pt.get("trained")),
        "week_done": int(plan.get("week_done") or 0),
        "week_planned": int(plan.get("week_planned") or 0),
        "week": week_states,
    }

    # ---- 今日活动：每条活动一条横条（里程），最多 3 条，避免把卡片撑破
    acts = []
    for a in (res.get("activities") or []):
        if str(a.get("date") or "")[:10] != d:
            continue
        acts.append({
            "name": str(a.get("name") or "训练")[:12],
            "km": round((num(a.get("distance_m")) or 0) / 1000.0, 2),
            "min": int(round((num(a.get("duration_s")) or 0) / 60.0)),
            "kcal": int(num(a.get("calories")) or 0),
        })
    out["acts"] = acts[:3]

    # ---- AI 建议：只读当天缓存；没缓存就用第一条提醒，卡片不留空。
    # 绝不调 coach_note()：那会触发后台生成，小组件会被系统反复拉起。
    ai_text, ai_kind = "", "none"
    try:
        from . import aicoach
        hit = aicoach.cached_note(d) or {}
        ai_text = re.sub(r"\s+", " ", str(hit.get("text") or "")).strip()
        if ai_text:
            ai_kind = "ai"
    except Exception:
        pass
    if not ai_text:
        fl = res.get("flags") or []
        if fl:
            ai_text = re.sub(r"\s+", " ", str((fl[0] or {}).get("text") or "")).strip()
            ai_kind = "tip"
    out["ai"] = {"text": ai_text[:96], "kind": ai_kind}

    # ---- 备赛：下一场比赛倒计时 + 本周跑量进度。
    # raceplan 的课表脚本属于个人数据、不随 APK 分发，手机上 available()
    # 几乎必然是 False；这时周目标退回日历课表的 km 之和，再取不到就只画实际值。
    race = {}
    try:
        from . import event as evmod
        nxt = evmod.nearest_upcoming(today=day)
        if nxt:
            race = {"name": str(nxt.get("short") or nxt.get("name") or ""),
                    "days": int(nxt.get("days") or 0),
                    "distance_km": num(nxt.get("distance_km")) or 0}
    except Exception:
        pass
    mon = day - dt.timedelta(days=day.weekday())
    week_km = 0.0
    # 与看板「计划 vs 实际」同口径：只累计跑步活动，骑行/步行的距离不算备赛跑量
    for a in (res.get("activities") or []):
        ad = str(a.get("date") or "")[:10]
        if mon.isoformat() <= ad <= day.isoformat() and sport_family(a.get("type")) == "run":
            week_km += (num(a.get("distance_m")) or 0) / 1000.0
    race["week_km"] = round(week_km, 1)
    wk_tgt = None
    try:
        from . import raceplan
        if raceplan.available():
            info = raceplan.day_info(day)
            if info:
                wk_tgt = num(info.get("week_km")) or None
                race["week_no"] = info.get("week")
                race["phase"] = info.get("phase")
                race["today_km"] = num(info.get("km"), 1)
    except Exception:
        pass
    if not wk_tgt:
        s = sum(num(x.get("km")) or 0 for w in (plan.get("week") or [])
                for x in (w.get("items") or []))
        if s > 0:
            wk_tgt = round(s)
    race["week_target"] = wk_tgt
    out["race"] = race
    return out


def decorate_art(items, *, store: Store | None = None, day: str | None = None,
                 online: bool = False) -> int:
    """给活动条目挂上底纹素材：`track`（轨迹）+ `exercise`（力量课动作组）。

    一图流、今日页「最近活动」、历史页活动列表三处共用。**默认只读本地**：
    历史页一页 60 条，一条条打网络会把页面拖到转圈；列表里的底纹是锦上添花，
    拿不到就不画。一图流传 `online=True`——它本来就要为当天那几条补一次。

    `day` 给了就只处理那一天（一图流的用法）。返回实际补到的条数。
    """
    from . import exercise as EX
    from .sports import family

    st = store or Store(DB)
    n = 0
    for a in items or []:
        if day and (a.get("date") or "")[:10] != day:
            continue
        # `activities()` 返回的行用 `id`，一图流的活动结构用 `activity_id`
        aid = str(a.get("activity_id") or a.get("id") or "")
        if not aid:
            continue
        det = st.get_detail(aid)
        if det:
            # 少于 8 个点画不出形状，塞过去也只是让渲染多做一次投影
            tr = det.get("track") or []
            if len(tr) >= 8:
                a["track"] = tr
        ex = (det or {}).get("exercise")
        # 动作组**优先从本地活动行 raw 解析**：同步时佳明列表就带
        # summarizedExerciseSets，parse_activity 存进了 activities.raw。这条
        # 零网络、不依赖 key/登录态——App 没配 key 的普通用户也画得出人体图。
        # 首页只读缓存（online=False）也靠它，不必为了一行剪影去联网。
        if not (isinstance(ex, dict) and ex.get("cats")):
            try:
                row = st.get_activity(activity_id=aid) or {}
                raw = row.get("raw")
                if raw:
                    import json as _json
                    obj = _json.loads(raw) if isinstance(raw, str) else raw
                    got_local = EX.from_raw(obj)
                    if got_local:
                        ex = got_local
            except Exception:      # noqa: BLE001 - raw 坏了就走下面的联网通道
                pass
        if isinstance(ex, dict) and ex.get("cats"):
            a["exercise"] = ex
        elif online and family(a.get("type")) not in ("run", "bike", "swim"):
            # 动作组走 EX.fetch()：官方 key 的活动明细 → FIT set → 登录态，
            # 前两条不依赖网页会话。只在出图时补。
            #
            # **明细不在也要抓**：力量课刚练完、还没点开过活动图，这时候库里
            # 没有 detail，以前 `if not det: continue` 直接跳过，肌肉图永远
            # 画不出来（2026-12-04「力量B 核心」就是这样）。但这种情况不能
            # 走 ensure+save——那会落一条只有 exercise、没有轨迹的空明细，
            # 之后 act.ensure 认为「已缓存」，活动图就再也拉不到真实明细。
            # 所以无 detail 时只 fetch、不落库。
            if det:
                got = EX.ensure(aid, det,
                                save=lambda i=aid, dd=det: st.save_detail(i, dd))
            else:
                try:
                    got = EX.fetch(aid)
                except Exception:      # noqa: BLE001 - 抓不到就不画底纹
                    got = None
            if got:
                a["exercise"] = got
        n += 1
    return n


def _fill_activity_extra(store: Store, res: dict, day: str) -> None:
    """一图流出图前补底纹素材：当天的轨迹 + 力量课动作组。"""
    decorate_art(res.get("activities"), store=store, day=day, online=True)


def card_html(date: str | None = None) -> dict:
    """竖版一图流的 HTML（1080×1920）。PNG 交给 WebView 截，不依赖无头浏览器。"""
    store = Store(DB)
    if store.stats()["days"] == 0:
        return {"ok": False, "error": "还没有数据，先同步一次"}

    d = date or dt.date.today().isoformat()
    from .card import ark_skin_css, build_html
    from .plan import attach

    _refresh_live(store, d)

    try:
        res = attach(derive(store, d))
        _fill_activity_extra(store, res, d)
        from .report import source_badge

        # 一图流是「点一下就要出图」的场景，等太久会显得卡住。
        # 这里最多等 6 秒把 AI 点评补上；等不到就不放这段文字，
        # 图本身照常出——点评是锦上添花，不能拖累出图。
        ai_note = ""
        try:
            from . import aicoach

            ai_note = (aicoach.coach_note(d, wait=6) or {}).get("text") or ""
        except Exception:
            ai_note = ""

        _label, _ts = source_badge(store)
        html = build_html(res,
                          sync_at=store.get_meta("last_sync") or store.get_meta("last_sync_coros"),
                          src=_label, ai_note=ai_note)
        from . import exporttheme as _ET
        from . import theme as _TH

        _th = _TH.current()
        html = _ET.recolor_export(html, _th)
        # 方舟皮肤的形状层（切角/准星/网格/禁圆角）必须挂在换色之后：
        # recolor_export 会按色值整篇重映射，先挂会把形状层的固定钢青改掉。
        # 与活动图 actcard._ARKNIGHTS_CARD、月度/周报的注入顺序一致。
        _skin = ark_skin_css(_th)
        if _skin:
            html = html.replace("</style>", _skin + "</style>", 1)
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    out = OUT / f"card-{d}.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(I18N.localize_html(html), encoding="utf-8")
    # width/height 是 HTML 的布局基准，旧 APK 仍按它建 View；export_* 是
    # 新 APK 用的成品画幅契约（9:16），两者含义不同，别混用。
    return {"ok": True, "html": str(out), "date": d, "width": 1080, "height": 1920,
            **_spec(trim=False)}


def ability_card_html() -> dict:
    """跑者能力画像一屏分享图（1080×1920「一图流」）。PNG 交给 WebView 截。

    和月度/周报同一条导出链：`render_scale=2` 超采样，`export_bg` 固定为
    设计稿底色 #070C11（分享图不随界面皮肤反色）。数据走 `assess.cached()`，
    首次 ~1.3s，之后磁盘/内存命中 ~0.02s。
    """
    try:
        from . import abilityshare
        from . import assess as _AS

        data = _AS.cached(DB)
        html = abilityshare.build_html(data)
        date = str((data.get("meta") or {}).get("date") or "latest")
        out = OUT / f"ability-share-{date}.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(I18N.localize_html(html), encoding="utf-8")
        return {"ok": True, "html": str(out), "date": date,
                "width": 1080, "height": 1920, "render_scale": 2,
                **export_spec("#070C11", trim=False, height=1920)}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def _shift_month(month: str, n: int) -> str:
    """`YYYY-MM` 加减 n 个月。不用 dateutil：一行算得清，少一个依赖。"""
    y, m = (int(x) for x in str(month).split("-"))
    t = y * 12 + (m - 1) + n
    return f"{t // 12:04d}-{t % 12 + 1:02d}"


def _month_bounds(month: str) -> tuple[str, str]:
    y, m = (int(x) for x in str(month).split("-"))
    start = dt.date(y, m, 1)
    end = dt.date(y + (m == 12), (m % 12) + 1, 1) - dt.timedelta(days=1)
    return start.isoformat(), end.isoformat()


def _magg(rows: list[dict]) -> dict:
    """一个月（或任意一批活动）的汇总。

    `pace_s` 用总时长 ÷ 总距离算，不是各次配速的平均——后者会让 1 公里的
    短课和 30 公里的长课等权，月度配速被短课带偏。缺心率的课不进心率加权。
    """
    km = sum(float(r.get("distance_m") or 0) for r in rows) / 1000.0
    dur = sum(float(r.get("duration_s") or 0) for r in rows)
    hrs = [(float(r.get("avg_hr") or 0), float(r.get("duration_s") or 0))
           for r in rows]
    hrs = [(h, s) for h, s in hrs if h > 0 and s > 0]
    return {
        "count": len(rows),
        "km": round(km, 1),
        "dur_h": round(dur / 3600.0, 1),
        "ascent": round(sum(float(r.get("ascent") or 0) for r in rows)),
        "kcal": round(sum(float(r.get("calories") or 0) for r in rows)),
        "pace_s": int(dur / km) if km > 0.05 else 0,
        "hr": round(sum(h * s for h, s in hrs) / sum(s for _, s in hrs)) if hrs else 0,
    }


def _median(vals: list[float]) -> float:
    """中位数：月度配速/心率用中位数而不是均值。

    均值会被那两条超长时长的课（45.6 km 记了 349 分钟、20.1 km 记了 469 分钟）
    一把拽走；中位数只取「大多数课是什么水平」，趋势线要的是这个。
    """
    xs = sorted(v for v in vals if v and v > 0)
    if not xs:
        return 0.0
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2.0


def _streak(days: list[str]) -> int:
    """最长连续跑步天数。日期是 `YYYY-MM-DD` 字符串，按字典序排就是日期序。"""
    best = run = 0
    last = None
    for d in sorted(set(days)):
        try:
            cur = dt.date.fromisoformat(d)
        except ValueError:
            continue
        run = run + 1 if last and (cur - last).days == 1 else 1
        best = max(best, run)
        last = cur
    return best


def _dist_seq(det: dict | None, act: dict | None = None) -> list[tuple[float, float]]:
    """一次跑步的「累计距离 m → 时间戳 s」序列，用来切最快分段。

    采样点约 70 m 一个（75 分钟以上的课会被抽稀到 600 点），对「哪一段最快」
    这个精度够用：距离和时间都是真实值，算出来的只是边界上的插值误差。
    """
    pts = ((det or {}).get("series") or {}).get("points") or []
    seq: list[tuple[float, float]] = []
    for o in pts:
        d, t = o.get("dist"), o.get("t")
        if d is None or not t:
            continue
        seq.append((float(d), float(t)))
    if not seq:
        return []
    # 采样序列的末端常比活动总距离短十几米（最后一个点之后还有几秒），
    # 不补这段，10.01 km 的课就取不出 10K 的最快分段。
    if act:
        total = float(act.get("distance_m") or 0)
        dur = float(act.get("duration_s") or 0)
        if total > seq[-1][0] + 1 and dur > 0:
            seq.append((total, seq[0][1] + dur))
        if seq[0][0] > 1:
            seq.insert(0, (0.0, seq[0][1]))
    return seq


def _best_seg(seq: list[tuple[float, float]], target: float) -> tuple[float, float] | None:
    """滑窗找「跑满 target 米用时最短」的那一段，返回 (秒, 结束时刻)。

    45.6 km 那次的总时长里含着前后各 3 km 的热身和收操，拿它当全马成绩
    会慢出四十多分钟；跑者说的「全马」本来就是其中最快的 42.195 km。
    """
    n = len(seq)
    if n < 2 or seq[-1][0] - seq[0][0] < target:
        return None
    best = None
    j = 0
    for i in range(n):
        while j < n and seq[j][0] - seq[i][0] < target:
            j += 1
        if j >= n:
            break
        d0, t0 = seq[j - 1]
        d1, t1 = seq[j]
        if d1 <= d0:
            continue
        # 终点插值到「恰好跑满 target 米」的那一刻
        t_end = t0 + (seq[i][0] + target - d0) / (d1 - d0) * (t1 - t0)
        dur = t_end - seq[i][1]
        if best is None or dur < best[0]:
            best = (dur, t_end)
    return best


# 疼痛部位：固定 8 个，够覆盖跑者常见位置，又不至于让滑杆底下排三行。
# 存的是中文本身（不存编码）：导出数据包给人看时不用再查表。
PAIN_SITES = ("膝", "胫骨", "跟腱", "足底", "髋", "腰", "肩背", "其他")


def _pain_text(row: dict) -> str:
    parts = [str(row.get("site") or "疼痛")]
    if row.get("km"):
        parts.append(f'{float(row["km"]):g} km')
    parts.append(f'{int(row.get("score") or 0)} 分')
    return " · ".join(parts)


def pain_save(activity_id: str = "", date: str = "", score: int = 0,
              site: str = "", km=None, note: str = "") -> dict:
    """记一笔疼痛。1–5 分、可选部位与公里段，跑完顺手三秒录完。

    `date` 为空时用活动的日期（这样从活动图进来不用自己选日期）。
    """
    store = Store(DB)
    try:
        day = str(date or "")[:10]
        if not day and activity_id:
            row = store.get_activity(activity_id=str(activity_id)) or {}
            day = str(row.get("date") or "")[:10]
        pid = store.save_pain(date=day, score=score, site=site, km=km,
                              note=note, activity_id=activity_id)
        got = next((r for r in store.pains(activity_id=str(activity_id or ""))
                    if r["id"] == pid), {})
        return {"ok": True, "id": pid, "date": day,
                "text": _pain_text(got), "sites": list(PAIN_SITES)}
    except Exception as e:         # noqa: BLE001
        return {"ok": False, "error": f"记录失败：{type(e).__name__}: {e}"}
    finally:
        store.conn.close()


def pain_get(activity_id: str = "") -> dict:
    """这次活动记过的疼痛（最近 5 条）。"""
    store = Store(DB)
    try:
        rows = store.pains(activity_id=str(activity_id or ""))[:5]
        return {"ok": True, "items": rows, "sites": list(PAIN_SITES),
                "text": _pain_text(rows[0]) if rows else ""}
    finally:
        store.conn.close()


def pain_list(month: str = "") -> dict:
    """某月的疼痛记录（默认本月），给「我的」页与月报复用。"""
    store = Store(DB)
    try:
        m = month or dt.date.today().strftime("%Y-%m")
        start, end = _month_bounds(m)
        rows = store.pains(start=start, end=end)
        return {"ok": True, "month": m, "items": rows,
                "days": {str(r["date"]): int(r["score"]) for r in rows},
                "sites": list(PAIN_SITES)}
    except (TypeError, ValueError):
        return {"ok": False, "error": "月份格式应为 YYYY-MM"}
    finally:
        store.conn.close()


def monthly_data(month: str | None = None, types: str = "run") -> dict:
    """月度回顾的数据：当月汇总 + 上月 + 近 5 个月 + 每日轨迹 + 本月之最。

    默认给**上个月**。月初打开时当月才过了几天，「本月回顾」全是零，
    看着像坏了；真要看当月就用日历页。
    """
    from .sports import allowed_types

    if not month:
        month = _shift_month(dt.date.today().strftime("%Y-%m"), -1)
    try:
        start, end = _month_bounds(month)
    except (TypeError, ValueError):
        return {"ok": False, "error": "月份格式应为 YYYY-MM"}

    store = Store(DB)
    try:
        allow = allowed_types(types)
        rows = store.activities(start, end)
        picked = [r for r in rows if allow is None or (r.get("type") or "") in allow]
        prev_start, prev_end = _month_bounds(_shift_month(month, -1))
        prev = [r for r in store.activities(prev_start, prev_end)
                if allow is None or (r.get("type") or "") in allow]

        # 每日轨迹：一天可能多条（热身 + 正课），同一格里叠着画
        daily: dict[str, list] = {}
        all_tr: list[list] = []
        seqs: dict[str, list] = {}
        for r in picked:
            aid = str(r.get("activity_id") or "")
            det = store.get_detail(aid) if aid else None
            # 只有够长的课才可能进「距离段最快」，其余的不用建距离序列
            if aid and float(r.get("distance_m") or 0) >= 9000:
                seqs[aid] = _dist_seq(det, r)
            tr = (det or {}).get("track") or []
            day = str(r.get("date") or "")[8:10]
            km = round(float(r.get("distance_m") or 0) / 1000.0, 2)
            if not day or (not km and len(tr) < 8):
                continue
            # 没有轨迹（跑步机 / 明细还没拉下来）也要留一条：以前 `len(tr)<8`
            # 直接 continue，那几天在月历上**连公里数都没有**，看着像没跑
            # （2026-12-03 用户报「1/2/3 号明明跑了但月报没记录」）。
            if len(tr) >= 8:
                all_tr.append(tr)
            daily.setdefault(day, []).append(
                {"track": tr if len(tr) >= 8 else [], "km": km})
    finally:
        store.conn.close()

    # 训练构成：月报的汇总只算跑步，但「力量 8 次」本身是用户要看的数，
    # 单独统计非跑步运动给底部一行（没有就整行不画）。
    from .sports import family as _fam

    _LAB = {"strength_training": "力量", "strength": "力量", "bike": "骑行",
            "walking": "徒步", "hiking": "徒步", "swimming": "游泳"}
    others: dict[str, list] = {}
    for r in rows:
        fam = _fam(r.get("type"))
        if fam == "run":
            continue
        key = _LAB.get(fam) or _LAB.get(str(r.get("type") or ""))
        if not key:
            continue
        cell = others.setdefault(key, [0, 0.0])
        cell[0] += 1
        cell[1] += float(r.get("duration_s") or 0) / 3600.0
    others_out = [{"label": k, "n": v[0], "h": round(v[1], 1)}
                  for k, v in sorted(others.items(), key=lambda kv: -kv[1][0])][:3]

    # 每日徽章：训练重点（心率三分）+ 力量/骑行次数 + 爬升合计。
    # 分区时长就在 `activities.raw.hrTimeInZone_1..5`，不用拉明细，一个月
    # 三十条也不会为徽章多打一次网络。跑步日的训练重点取当天最长那一次
    # （一天两练时，主课才代表这天的性质）。
    from kernel import focus as _FOC

    day_meta: dict[str, dict] = {}
    for r in rows:
        day = str(r.get("date") or "")[8:10]
        if not day:
            continue
        raw = r.get("raw")
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except Exception:      # noqa: BLE001
                raw = {}
        raw = raw if isinstance(raw, dict) else {}
        cell = day_meta.setdefault(day, {"focus": None, "strength": 0,
                                         "bike": 0, "ascent": 0.0})
        fam = _fam(r.get("type"))
        # 爬升只记跑步：月合计（_magg(picked)）本来就只算跑步，日格子把骑行
        # 也算进来，日历上的数字加总就永远比顶部大（2026-12-12 统一口径）。
        if fam == "run":
            cell["ascent"] += float(r.get("ascent") or 0)
        # family() 对力量课返回原样的 "strength_training"（它只归并跑/骑/游），
        # 写成 == "strength" 会让 💪 徽章永远不出现。
        if fam.startswith("strength") or fam in ("indoor_cardio", "yoga"):
            cell["strength"] += 1
        elif fam == "bike":
            cell["bike"] += 1
        elif fam == "run":
            f = _FOC.of(raw)
            km = float(r.get("distance_m") or 0)
            if f and (cell.get("_km") is None or km > cell["_km"]):
                cell["focus"], cell["_km"] = f, km
    for c in day_meta.values():
        c.pop("_km", None)
        c["ascent"] = round(c["ascent"])
    # 疼痛角标：只取当天最高分。没运动的日子也可能是「休息但还疼」，
    # 所以单独补一遍——月历上那格没有轨迹，但角标要有。
    try:
        st3 = Store(DB)
        try:
            for day, sc in st3.pain_days(start, end).items():
                cell = day_meta.setdefault(day[8:10], {"focus": None, "strength": 0,
                                                       "bike": 0, "ascent": 0})
                cell["pain"] = int(sc)
        finally:
            st3.conn.close()
    except Exception:          # noqa: BLE001 - 老库没有 pain 表也不该让月报挂掉
        pass

    cur = _magg(picked)
    y, m = (int(x) for x in month.split("-"))
    months = []
    for i in range(4, -1, -1):
        key = _shift_month(month, -i)
        s0, e0 = _month_bounds(key)
        st2 = Store(DB)
        try:
            rs = [r for r in st2.activities(s0, e0)
                  if allow is None or (r.get("type") or "") in allow]
        finally:
            st2.conn.close()
        pace = _median([float(r.get("pace_s_km") or 0) for r in rs])
        months.append({
            "label": f"{int(key[5:7])}月",
            "km": round(sum(float(r.get("distance_m") or 0) for r in rs) / 1000.0, 1),
            "ascent": round(sum(float(r.get("ascent") or 0) for r in rs)),
            # 趋势卡用配速（秒/公里），速度只在需要跨运动比较时才用
            "speed": round(3600.0 / pace, 1) if pace else None,
            "pace": int(round(pace)) if pace else None,
            "hr": round(_median([float(r.get("avg_hr") or 0) for r in rs])) or None,
            "on": key == month})

    longest = max(picked, key=lambda r: float(r.get("distance_m") or 0), default=None)
    climb = max(picked, key=lambda r: float(r.get("ascent") or 0), default=None)
    fast = [r for r in picked
            if float(r.get("distance_m") or 0) >= 5000 and float(r.get("pace_s_km") or 0) > 0]
    quick = min(fast, key=lambda r: float(r.get("pace_s_km") or 0), default=None)
    # 距离段的最快纪录（全马 / 半马 / 10K）：在一次更长的跑步里**截出**
    # 跑满这个距离的最快那一程，不是整次的总时长——45.6 km 那趟带着前后
    # 各 3 km 的热身和收操，直接用总时长会慢出四十多分钟。
    prs = []
    for dist, dist_txt, label in ((42.195, "42.195", "全马"),
                             (21.0975, "21.097", "半马"), (10.0, "10K", "10K")):
        cand = [r for r in picked
                if float(r.get("distance_m") or 0) / 1000.0 >= dist - 0.01]
        sec, day = 0.0, ""
        for r in cand:
            seg = _best_seg(seqs.get(str(r.get("activity_id") or "")) or [],
                            dist * 1000.0)
            if seg and (not sec or seg[0] < sec):
                sec, day = seg[0], str(r.get("date") or "")
        if not sec and cand:
            # 没有明细（老数据 / 没拉过 series）才退回整次时长
            fb = min(cand, key=lambda r: float(r.get("duration_s") or 10**9))
            sec, day = float(fb.get("duration_s") or 0), str(fb.get("date") or "")
        if sec:
            n = int(round(sec))
            hh, mm, ss = n // 3600, n % 3600 // 60, n % 60
            t = f"{hh}:{mm:02d}:{ss:02d}" if hh else f"{mm}:{ss:02d}"
            prs.append({"label": label, "txt": dist_txt, "v": t, "d": day[5:]})
        else:
            prs.append({"label": label, "txt": dist_txt, "v": "", "d": ""})

    # 口径写在标签里：右列是「本月合计」，这里是「单次最多」，两边都叫「爬升」
    # 会让人以为是同一个数（3716 vs 1367）。
    most = []
    mark: dict[str, str] = {}
    if longest:
        most.append({"k": "单次最长", "v": f"{float(longest['distance_m']) / 1000:.1f}",
                     "u": "km", "d": str(longest.get("date") or "")[5:]})
        mark["long"] = str(longest.get("date") or "")[8:10]
    if climb and float(climb.get("ascent") or 0) > 0:
        most.append({"k": "单次爬升最多", "v": f"{float(climb['ascent']):.0f}",
                     "u": "m", "d": str(climb.get("date") or "")[5:]})
        mark["climb"] = str(climb.get("date") or "")[8:10]
    if quick:
        p = int(float(quick["pace_s_km"]))
        most.append({"k": "最快配速", "v": f"{p // 60}′{p % 60:02d}″", "u": "/km",
                     "d": str(quick.get("date") or "")[5:]})
        mark["fast"] = str(quick.get("date") or "")[8:10]

    return {
        "ok": True,
        "month": month,
        "label": f"{m} 月",
        "year": str(y),
        "days_run": len({str(r.get("date") or "") for r in picked}),
        "days_total": int((dt.date.fromisoformat(end) - dt.date.fromisoformat(start)).days) + 1,
        "longest": round(float((longest or {}).get("distance_m") or 0) / 1000.0, 1),
        "streak": _streak([str(r.get("date") or "") for r in picked]),
        # 平均配速用中位数：总时长÷总距离会被那两条脏时长课拽到 8:33
        "pace_med": int(_median([float(r.get("pace_s_km") or 0) for r in picked])),
        # 月历里标出跑得最远的那天：29 个格子里总得有个视觉焦点
        "peak": max(((k, sum(float(t.get("km") or 0) for t in v))
                     for k, v in daily.items()), key=lambda kv: kv[1], default=("", 0.0))[0],
        "prev": {**_magg(prev), "label": f"{int(_shift_month(month, -1)[5:7])} 月"},
        "months": months,
        "most": most,
        "others": others_out,
        "prs": prs,
        # 三类关键日：月历上分别描绿 / 琥珀 / 青框，跟之最卡一一对应
        "mark": mark,
        "daily": daily,
        "days": day_meta,
        "all": all_tr,
        **cur,
    }


def _top_up_details(month: str, cap: int = 10, budget: float = 12.0) -> int:
    """出月报前把当月缺轨迹的课补拉一次明细，返回拉到的条数。

    明细平时只在「点开某次活动」时抓（`activity.ensure`），所以月初没点开过
    的那几次在月历上只剩一个鞋印——用户会以为没记录。月报是「一次看整月」
    的场景，值得多等几秒。

    三道闸门，任何一个不满足就退回鞋印，绝不让出图卡住：
    - 最多 `cap` 条、总耗时 `budget` 秒；
    - 没登录 / 离线（`_client` 抛错）直接跳过；
    - 每条约过一次就记 `mdet:<aid>`，跑步机那种「拉下来也没轨迹」的不会
      每次出图都重拉。
    """
    from . import activity as ACT
    from .sports import allowed_types

    allow = allowed_types("run")
    store = Store(DB)
    try:
        start, end = _month_bounds(month)
        need = []
        for r in store.activities(start, end):
            if allow is not None and (r.get("type") or "") not in allow:
                continue
            aid = str(r.get("activity_id") or "")
            if not aid or float(r.get("distance_m") or 0) <= 0:
                continue
            if store.get_meta(f"mdet:{aid}"):
                continue
            det = store.get_detail(aid)
            if len(((det or {}).get("track") or [])) >= 8:
                continue
            need.append(aid)
        if not need:
            return 0
        try:
            client = _client(min_interval=0.25)
        except Exception:          # noqa: BLE001 - 没登录就退鞋印
            return 0
        t0, done = time.monotonic(), 0
        for aid in need[:cap]:
            if time.monotonic() - t0 > budget:
                break
            try:
                if ACT.ensure(store, client, aid):
                    done += 1
            except Exception:      # noqa: BLE001 - 单条失败不影响别的
                pass
            try:
                store.set_meta(f"mdet:{aid}", "1")
            except Exception:      # noqa: BLE001
                pass
        return done
    finally:
        store.conn.close()


def attach_ability(data: dict, kind: str = "month", db_path=None) -> dict:
    """给周报/月报数据挂上六维能力快照（能力雷达 + 六维趋势）。

    期数跟各自底部趋势卡对齐：周报近 8 周（每个周末）、月报近 5 月（每个月末）。
    每期只用 <= 该期末的数据（`assess.trend`）；算不出来就挂 None，报表照出。
    """
    if not isinstance(data, dict) or not data.get("ok"):
        return data
    try:
        from . import assess
        ends, labels = [], []
        if kind == "week":
            end = dt.date.fromisoformat(str(data.get("end") or "")[:10])
            for i in range(7, -1, -1):
                d0 = end - dt.timedelta(days=7 * i)
                ends.append(d0.isoformat())
                labels.append(f"W{d0.isocalendar()[1]:02d}")
            unit = "周"
        else:
            month = str(data.get("month") or "")
            for i in range(4, -1, -1):
                key = _shift_month(month, -i)
                y, m = (int(x) for x in key.split("-"))
                last = dt.date(y + (m == 12), (m % 12) + 1, 1) - dt.timedelta(days=1)
                ends.append(last.isoformat())
                labels.append(f"{m}月")
            unit = "月"
        snaps = assess.trend(db_path or DB, ends)
        pts = []
        for lab, s in zip(labels, snaps):
            if s:
                pts.append({"label": lab, **s})
        data["ability"] = {"points": pts, "unit": unit,
                           "end": ends[-1] if ends else ""}
    except Exception:              # noqa: BLE001 - 评估失败不拖垮报表
        data["ability"] = None
    return data


def monthly_html(month: str | None = None) -> dict:
    """月度回顾的 HTML（1080×1350）。PNG 交给 App 的 WebView 截。"""
    from .monthly import H as MH
    from .monthly import build_html

    m = month or _shift_month(dt.date.today().strftime("%Y-%m"), -1)
    try:
        _top_up_details(m)          # 缺明细的那几天先补一次，否则只有鞋印
    except Exception:               # noqa: BLE001 - 补拉失败不影响出图
        pass
    data = monthly_data(m)
    if not data.get("ok"):
        return data
    attach_ability(data, "month")
    from . import theme as _TH

    html = build_html(data, theme=_TH.current())
    out = OUT / f"monthly-{data['month']}.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(I18N.localize_html(html), encoding="utf-8")
    return {"ok": True, "html": str(out), "month": data["month"],
            "width": 1080, "height": MH,
            "count": data["count"], "km": data["km"],
            # 2 倍栅格：1080 宽的画布在 6.7 寸屏上全屏看会被放大近两倍，
            # 字就发虚。新 APK 按这个倍数放大控件与 initialScale 再截图，
            # 文字/SVG 以矢量重绘，成品 2160×2700。旧 APK 不认这个字段，
            # 仍按 1080 出图，行为不变。
            "render_scale": 2,
            **_spec(trim=False, height=MH, follow=True)}


def week_data(day: str | None = None, types: str = "run") -> dict:
    """一周回顾的数据（周一为一周之始）。

    与月报同源同口径：跑量/纪录/周历/训练重点都与 `monthly_data` 一致，
    这样「周报 42 km、月报 42.0 km」不会对不上。
    """
    from kernel import focus as FOC
    from .sports import allowed_types, family as _fam

    base = dt.date.fromisoformat(str(day)[:10]) if day else dt.date.today()
    start = base - dt.timedelta(days=base.weekday())
    end = start + dt.timedelta(days=6)
    # 对比用**完整上周**：按「同期」算的话，周一打开时上周只有周一一天，
    # 会显示「上周同期 0.0 km」——那不是训练变好了，是日历只过了一天。
    # 标签写「上周」而不是「上周同期」，避免语义骗人。
    prev_start = start - dt.timedelta(days=7)
    prev_end = start - dt.timedelta(days=1)

    store = Store(DB)
    try:
        allow = allowed_types(types)
        rows = store.activities(start.isoformat(), end.isoformat())
        picked = [r for r in rows if allow is None or (r.get("type") or "") in allow]
        prev_rows = store.activities(prev_start.isoformat(), prev_end.isoformat())
        prev = [r for r in prev_rows if allow is None or (r.get("type") or "") in allow]

        daily: dict[str, list] = {}
        days: dict[str, dict] = {}
        all_tr: list[list] = []
        for r in picked:
            aid = str(r.get("activity_id") or "")
            det = store.get_detail(aid) if aid else None
            tr = (det or {}).get("track") or []
            key = str(r.get("date") or "")[5:10]
            km = round(float(r.get("distance_m") or 0) / 1000.0, 2)
            if key and (km or len(tr) >= 8):
                if len(tr) >= 8:
                    all_tr.append(tr)
                daily.setdefault(key, []).append(
                    {"track": tr if len(tr) >= 8 else [], "km": km,
                     "type": str(r.get("type") or "")})

        # 每日徽章：与月报同一套（训练重点 / 力量 / 骑行 / 爬升 / 疼痛）
        for r in rows:
            key = str(r.get("date") or "")[5:10]
            if not key:
                continue
            raw = r.get("raw")
            if isinstance(raw, str):
                try:
                    raw = json.loads(raw)
                except Exception:      # noqa: BLE001
                    raw = {}
            raw = raw if isinstance(raw, dict) else {}
            cell = days.setdefault(key, {"focus": None, "strength": 0,
                                         "bike": 0, "ascent": 0.0})
            fam = _fam(r.get("type"))
            # 爬升只记跑步：顶部的「累计爬升」也只加跑步，日卡片把骑行的
            # 算进来就会对不上账（用户会拿日历上的数字去加总，2026-12-11）。
            if fam == "run":
                cell["ascent"] += float(r.get("ascent") or 0)
            if fam.startswith("strength") or fam in ("indoor_cardio", "yoga"):
                cell["strength"] += 1
            elif fam == "bike":
                cell["bike"] += 1
            elif fam == "run":
                f = FOC.of(raw)
                km = float(r.get("distance_m") or 0)
                if f and (cell.get("_km") is None or km > cell["_km"]):
                    cell["focus"], cell["_km"] = f, km
        for c in days.values():
            c.pop("_km", None)
            c["ascent"] = round(c["ascent"])
        try:
            for d0, sc in store.pain_days(start.isoformat(), end.isoformat()).items():
                cell = days.setdefault(d0[5:10], {"focus": None, "strength": 0,
                                                 "bike": 0, "ascent": 0})
                cell["pain"] = int(sc)
        except Exception:              # noqa: BLE001
            pass

        fcnt = {"aerobic": 0, "threshold": 0, "anaerobic": 0}
        for v in days.values():
            k = (v.get("focus") or {}).get("key")
            if k in fcnt:
                fcnt[k] += 1

        others: dict[str, int] = {}
        for r in rows:
            fam = _fam(r.get("type"))
            if fam == "run":
                continue
            label = {"strength_training": "力量", "strength": "力量",
                     "bike": "骑行", "walking": "徒步", "hiking": "徒步",
                     "swimming": "游泳"}.get(fam)
            if label:
                others[label] = others.get(label, 0) + 1

        # 近 8 周趋势：周报要能看出「这周在整条线里是什么位置」。
        # 8 次按周查询，走 date 索引，本地几十毫秒。
        trends = []
        for i in range(7, -1, -1):
            ws = start - dt.timedelta(days=7 * i)
            we = ws + dt.timedelta(days=6)
            rs = [r for r in store.activities(ws.isoformat(), we.isoformat())
                  if allow is None or (r.get("type") or "") in allow]
            a = _magg(rs)
            iso_w = ws.isocalendar()
            # 配速用中位数、不用总量：爬楼课的水平位移小、耗时长，算进去
            # 一周配速会跳到 12 分钟（W46 实测 753 s/km），趋势线直接压平。
            pmed = int(_median([float(r.get("pace_s_km") or 0) for r in rs]))
            trends.append({
                "label": f"W{iso_w[1]:02d}",
                "week": f"{iso_w[0]}-W{iso_w[1]:02d}",
                "on": i == 0,
                "km": a["km"], "ascent": a["ascent"],
                "pace": pmed, "hr": a["hr"], "runs": a["count"],
            })

        # 每日训练负荷：周报底部那排柱子用它（和「今日」页同一个 load 字段）
        load_by_day: dict[str, float] = {}
        for r in picked:
            k0 = str(r.get("date") or "")[5:10]
            if k0:
                load_by_day[k0] = load_by_day.get(k0, 0.0) + float(r.get("load") or 0)

        longest = max(picked, key=lambda r: float(r.get("distance_m") or 0), default=None)
        climb = max(picked, key=lambda r: float(r.get("ascent") or 0), default=None)
        fast = [r for r in picked
                if float(r.get("distance_m") or 0) >= 3000
                and float(r.get("pace_s_km") or 0) > 0]
        quick = min(fast, key=lambda r: float(r.get("pace_s_km") or 0), default=None)
    finally:
        store.conn.close()

    def _most(row, kind: str) -> dict | None:
        if not row:
            return None
        if kind == "km":
            return {"k": "最长一次", "v": f"{float(row.get('distance_m') or 0) / 1000:.1f}",
                    "u": "km", "d": str(row.get("date") or "")[5:]}
        if kind == "climb":
            v = float(row.get("ascent") or 0)
            if v <= 0:
                return None
            return {"k": "爬升最多", "v": f"{v:.0f}", "u": "m",
                    "d": str(row.get("date") or "")[5:]}
        pc = int(float(row.get("pace_s_km") or 0))
        return {"k": "最快配速", "v": f"{pc // 60}'{pc % 60:02d}''", "u": "/km",
                "d": str(row.get("date") or "")[5:]}

    most = [x for x in (_most(longest, "km"), _most(climb, "climb"),
                        _most(quick, "fast")) if x]

    cur = _magg(picked)
    pv = _magg(prev)
    iso = start.isocalendar()
    load = {}
    try:
        from . import metrics as M
        res = M.derive(Store(DB), min(end, dt.date.today()).isoformat())
        L = res.get("load") or {}
        load = {"ctl": L.get("ctl"), "atl": L.get("atl"), "tsb": L.get("tsb"),
                "acwr": L.get("acwr"), "acwr_state": L.get("acwr_state") or "",
                "week_load": round(sum(float(r.get("load") or 0) for r in picked)),
                "prev_load": round(sum(float(r.get("load") or 0) for r in prev))}
    except Exception:                  # noqa: BLE001 - 负荷算不出来不影响整张图
        load = {"week_load": round(sum(float(r.get("load") or 0) for r in picked))}

    return {
        "ok": True,
        "week": f"{iso[0]}-W{iso[1]:02d}",
        "year": str(iso[0]),
        "label": f"第 {iso[1]} 周",
        "span": f"{start.month:02d}/{start.day:02d} - {end.month:02d}/{end.day:02d}",
        "start": start.isoformat(), "end": end.isoformat(),
        "days_run": len({str(r.get("date") or "") for r in picked}),
        "days_total": 7,
        "pace_med": int(_median([float(r.get("pace_s_km") or 0) for r in picked])),
        "hr": round(_median([float(r.get("avg_hr") or 0) for r in picked])) or None,
        "prev": {"label": "上周", "km": pv["km"], "count": pv["count"]},
        "most": most,
        "daily": daily,
        "days": days,
        "focus": fcnt,
        "focus_total": sum(fcnt.values()),
        "others": [{"label": k, "n": v} for k, v in
                   sorted(others.items(), key=lambda kv: -kv[1])][:3],
        "all": all_tr,
        "load": load,
        # 补齐 7 天（没负荷的那天给 0）：周报的负荷柱要和周历一样是 7 列，
        # 只画有数据的那几天，柱子会按 flex 摊宽，和上面对不齐。
        "trends": trends,
        "load_series": [
            {"d": (start + dt.timedelta(days=i)).strftime("%m-%d"),
             "v": round(load_by_day.get(
                 (start + dt.timedelta(days=i)).strftime("%m-%d"), 0.0))}
            for i in range(7)],
        **cur,
    }


def _attach_review(data: dict) -> None:
    """周报卡接周复盘：往 `data["review"]` 挂 `weekreview.brief()`。

    周报按自然周（周一~周日），复盘页按「截至今天的最近 7 天」；两者在周末
    正好重合。看历史周报用那一周的周日，当周还没过完用今天（`start` 传周报
    自己的周一，窗口就对齐成「周一..今天」）。读不到 memory 就当没记录，
    不影响出图。
    """
    if not data.get("ok"):
        return
    end = str(data.get("end") or "")[:10]
    today = dt.date.today().isoformat()
    day = min(end, today) if end else today
    start = str(data.get("start") or "")[:10] or None
    st = None
    try:
        from . import weekreview as WR

        st = Store(DB)
        data["review"] = WR.brief(st, db=DB, today=day, start=start)
    except Exception:              # noqa: BLE001 - 复盘读不到不影响周报出图
        data.setdefault("review", {})
    finally:
        if st is not None:
            try:
                st.conn.close()
            except Exception:      # noqa: BLE001
                pass


def week_html(day: str | None = None) -> dict:
    """周报 HTML（1080x1350）。"""
    from .weekly import H as WH
    from .weekly import build_html as build_week

    data = week_data(day)
    if not data.get("ok"):
        return data
    attach_ability(data, "week")
    _attach_review(data)
    from . import theme as _TH

    html = build_week(data, theme=_TH.current())
    out = OUT / f"weekly-{data['week']}.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(I18N.localize_html(html), encoding="utf-8")
    return {"ok": True, "html": str(out), "week": data["week"],
            "width": 1080, "height": WH, "render_scale": 2,
            "km": data["km"], "count": data["count"],
            **_spec(trim=False, height=WH, follow=True)}


def year_poster_html(year: str | int | None = None) -> dict:
    """年度总成绩单一图流 HTML（1080×1920）。PNG 交给 App 的离屏 WebView 截。

    App 里 `GC.action('yearPoster:<年>')` 调这里。以前「保存一图流」是
    `<a href="/year/poster.png" download>`：WebView 不认 download（点了没反应），
    而且本机路由那条路要无头 Chrome 截图，手机上没有，等于两条都走不通。
    """
    from . import yearcard
    from .exportspec import spec as _export_spec

    try:
        y = int(str(year or "").strip() or dt.date.today().year)
    except ValueError:
        y = dt.date.today().year
    try:
        html = yearcard.html(Store(DB), y)
    except Exception as e:      # noqa: BLE001
        return {"ok": False, "error": f"生成年度总成绩单失败：{e}"}
    out = OUT / f"year-poster-{y}.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    # 一图流是固定画幅（自有底色与内边距）：fill=True 原尺寸铺满，不补安全边
    return {"ok": True, "html": str(out), "year": y,
            "width": yearcard.W, "height": yearcard.H,
            **_export_spec("#070B12", trim=False, height=yearcard.H, fill=True)}


def year_card_html(idx: int | str = 11, year: str | int | None = None) -> dict:
    """年报单屏分享卡 HTML（1080×1350）。PNG 交给 App 的离屏 WebView 截。"""
    from . import yearui
    from .exportspec import spec as _export_spec

    try:
        i = max(0, min(11, int(str(idx).strip())))
    except (TypeError, ValueError):
        i = 11
    try:
        y = int(str(year or "").strip() or dt.date.today().year)
    except ValueError:
        y = dt.date.today().year
    try:
        html = yearui.share_html(Store(DB), y, i)
    except Exception as e:      # noqa: BLE001
        return {"ok": False, "error": f"生成这一屏失败：{e}"}
    out = OUT / f"year-card-{y}-{i}.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    return {"ok": True, "html": str(out), "year": y, "idx": i,
            "width": 1080, "height": 1350,
            **_export_spec("#070B12", trim=False, height=1350, fill=True)}


def race_report_html(slug: str = "") -> dict:
    """已完成赛事的「赛事分析一图流」HTML（1080×1920）。PNG 交给 App 离屏 WebView 截。

    App 里 `GC.action('racePoster:<slug>')`（赛事页赛后复盘区按钮）调这里；
    网页版走 `/app/event/race-poster?slug=...` 同一份 racereport.html。
    """
    import re as _re

    from . import racereport
    from .exportspec import spec as _export_spec

    slug = str(slug or "").strip()
    if not slug:
        return {"ok": False, "error": "缺少赛事标识"}
    try:
        html = racereport.html(Store(DB), slug)
    except Exception as e:      # noqa: BLE001
        return {"ok": False, "error": f"生成赛事一图流失败：{e}"}
    safe = _re.sub(r"[^A-Za-z0-9_-]", "_", slug)[:40] or "race"
    out = OUT / f"race-poster-{safe}.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    return {"ok": True, "html": str(out), "slug": slug,
            "width": racereport.W, "height": racereport.H,
            **_export_spec("#060A10", trim=False, height=racereport.H, fill=True)}


def grid_html(month: str | None = None) -> dict:
    """朋友圈九宫格：3240×3240 的整页 HTML（9 张 1080×1080 拼成）。

    边距为 0、每格正好 1080——网页端用 canvas 切九张，切出来不会带缝。
    """
    from .grid import W as GW
    from .grid import build_html as build_grid

    m = month or _shift_month(dt.date.today().strftime("%Y-%m"), -1)
    try:
        _top_up_details(m)
    except Exception:               # noqa: BLE001 - 补拉失败不影响出图
        pass
    data = monthly_data(m)
    if not data.get("ok"):
        return data
    html = build_grid(data)
    out = OUT / f"grid-{data['month']}.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(I18N.localize_html(html), encoding="utf-8")
    # 成品是正方形：spec() 的 export_width 固定 1080（给长图用），这里必须
    # 覆盖成 3240，否则 fitToFrame 会把它压成 1080×3240 的窄条。
    spec = export_spec("#0C1016", trim=False, height=GW)
    spec["export_width"] = GW
    return {"ok": True, "html": str(out), "month": data["month"],
            "width": GW, "height": GW, "count": data["count"], "km": data["km"],
            "cols": 3, "rows": 3, "cell": GW // 3, **spec}


# ---------------------------------------------------------------- 历史补全
# 「历史补全」以前是「我的」里的一个按钮，选区间再点确定。问题是它点开只有一个
# 弹窗、跑完也只是「跳过 90 天缓存」，用户看完只觉得没反应。现在改成**游标式**：
# 每次刷新由近到远补一段，游标存进 meta，直到回到最早年为止，全程后台。
BACKFILL_META = "backfill_cursor"
# 一段半年：单段 180 天 ≈ 360 次请求，按批量节流约 1.5 分钟；
# 以前一年一段是 700+ 次、4 分钟以上，用户在这段时间里看不到任何新数据。
BACKFILL_SPAN_DAYS = 180
# 最小请求间隔（秒）。补历史是后台批量，日常同步是交互场景。
#
# 日常原来固定 0.5s，可一轮增量只有 8 个请求（会话校验 1 + 日数据 3 +
# 活动 1 + 近 3 个月日历 3），光等间隔就三四秒——「下拉刷新要 5 秒」主要
# 卡在这里。批量补历史用 0.25 一直没触发限流，日常取同一档 0.2；
# 真吃到 429 时 net.py 会把间隔自动抬到 0.75 以上并退避重试。
BULK_MIN_INTERVAL = 0.25
FAST_MIN_INTERVAL = 0.2
BACKFILL_MAX_YEARS = 8        # 硬下限：账号再老也不翻 8 年以上
BACKFILL_PAGES = 20           # 每段最多翻 20 页活动（约 1200 条）

# 「数据到哪天为止」不再按年数猜，而是问数据源：活动列表翻到底时，
# 最早那条活动就是账号的第一条记录。缓存 30 天，避免每次刷新都翻一遍列表。
EARLIEST_META = "earliest_activity"      # 空串 = 账号里一条活动都没有
EARLIEST_AT_META = "earliest_activity_at"
EARLIEST_TTL = 30 * 86400
EARLIEST_PROBE_PAGES = 60                # 最多翻 60 页（3600 条活动）
EMPTY_STREAK_META = "backfill_empty_streak"
# 补到头之后记一笔：网页版后台靠它决定「不用再排了」，不必每轮都去算一遍
BACKFILL_DONE_META = "backfill_done_at"
# 一次性自愈标记：修「API 通道每段只补 10 天」那个 bug（见 _daily_big_gap）
BACKFILL_HEAL_META = "backfill_healed_at"
# 高驰自己一套游标：口径与佳明一样，但区间更短（90 天），因为它一次要拉的
# 是「区间日汇总」，一年请求在手机上又慢又容易被限流。
COROS_BACKFILL_META = "backfill_cursor_coros"
COROS_EARLIEST_META = "earliest_activity_coros"
COROS_EARLIEST_AT_META = "earliest_activity_coros_at"
COROS_EMPTY_META = "backfill_empty_streak_coros"
COROS_SPAN_DAYS = 90
# 账号里一条活动都没有时的下限：日汇总（步数/睡眠）仍有意义，但没必要翻八年
BACKFILL_NO_ACT_DAYS = 730


def _hard_floor(today: dt.date | None = None) -> dt.date:
    t = today or dt.date.today()
    try:
        return t.replace(year=t.year - BACKFILL_MAX_YEARS)
    except ValueError:                 # 2 月 29 日
        return t.replace(year=t.year - BACKFILL_MAX_YEARS, day=28)


def _backfill_floor(today: dt.date | None = None,
                    earliest: str | None = None) -> dt.date:
    """补到哪天为止。有「数据源里的第一条记录」就以它为界。

    `earliest` 为空串表示「账号里确实没有活动」，这时只往前补两年日汇总；
    `None` 表示还不知道，退回 8 年硬下限。
    """
    t = today or dt.date.today()
    hard = _hard_floor(t)
    if earliest is None:
        return hard
    if not earliest:
        return max(hard, t - dt.timedelta(days=BACKFILL_NO_ACT_DAYS))
    try:
        e = dt.date.fromisoformat(str(earliest)[:10])
    except ValueError:
        return hard
    # 留一天余量：最后一段要能包含第一条记录当天
    return max(hard, e - dt.timedelta(days=1))


def _earliest_cached(store) -> str | None:
    """读缓存的「第一条记录」。只在 meta 里有记录时返回（可能是空串）。"""
    v = store.get_meta(EARLIEST_META)
    return None if v is None else str(v)


def _earliest_fresh(store) -> bool:
    at = store.get_meta(EARLIEST_AT_META)
    if not at:
        return False
    try:
        ts = dt.datetime.strptime(str(at), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return False
    return (dt.datetime.now() - ts).total_seconds() < EARLIEST_TTL


def _probe_earliest(store, max_pages: int = EARLIEST_PROBE_PAGES) -> str | None:
    """问数据源「最早一条活动是哪天」，成功就写进 meta。

    只在缓存过期时调用，命不中（未登录 / 网络不通）就沿用旧值，
    不因为这一点失败影响补全本身。
    """
    client = None
    try:
        client = _client()
    except Exception:              # noqa: BLE001 - 无会话：试官方 API 通道
        try:
            from . import garmin_api as GA

            client = GA.ApiClient() if GA.usable() else None
        except Exception:          # noqa: BLE001
            client = None
        if client is None:
            return _earliest_cached(store)
    try:
        got = client.activities_earliest(max_pages=max_pages)
    except Exception:
        return _earliest_cached(store)
    if not got.get("exhausted"):
        # 没翻到底就说明更早还有，这个值不能当停止线
        return _earliest_cached(store)
    val = got.get("date") or ""
    try:
        store.set_meta(EARLIEST_META, val)
        store.set_meta(EARLIEST_AT_META,
                       dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    except Exception:
        pass
    return val


def _backfill_segment(cur: dt.date, floor: dt.date,
                      span: int = BACKFILL_SPAN_DAYS):
    """算出这一段该补哪一截：返回 (start, end, next_cursor, done)。

    纯函数，不碰网络也不碰库 —— 自检直接测它，就不必为了验一段逻辑
    真去拉一年数据。
    """
    if cur <= floor:
        return cur, cur, floor, True
    start = max(floor, cur - dt.timedelta(days=max(1, int(span)) - 1))
    nxt = start - dt.timedelta(days=1)
    if nxt < floor:
        nxt = floor
    return start, cur, nxt, nxt <= floor


def _segment_has_data(store, start: str, end: str) -> bool:
    """这一段区间里，库里到底有没有真数据。

    sync 会给每一天写一行（哪怕全空），所以不能拿「拉了几行」判断；
    只看有意义的三项指标，外加活动表。
    """
    try:
        r = store.conn.execute(
            "SELECT COUNT(*) FROM daily WHERE date BETWEEN ? AND ? AND "
            "(steps IS NOT NULL OR sleep_total_min IS NOT NULL OR resting_hr IS NOT NULL)",
            (start, end)).fetchone()
        if r and r[0]:
            return True
        a = store.conn.execute(
            "SELECT COUNT(*) FROM activities WHERE date BETWEEN ? AND ?",
            (start, end)).fetchone()
        return bool(a and a[0])
    except Exception:
        return True          # 查不出来就当有数据，宁可多补一段也不要漏


def _coros_session_ok() -> bool:
    try:
        from .coros import CorosCloud

        return bool(CorosCloud(HOME).load())
    except Exception:
        return False


def _garmin_renewable() -> bool:
    """能不能**不碰密码**换一张新票。

    靠的是 SSO 会话 Cookie（`CASTGC` / `GARMIN-SSO` / `session`）：带着它访问
    一次 SSO 门户登录页，CAS 会自己 302 回来并下发新的 `JWT_WEB`（见
    `auth.renew()`）。密码这条路已经没了——佳明登录页强制人机校验。

    所以「有票」和「能续」是两件事：只导入了 `JWT_WEB`（比如从 F12 里只复制
    了这一个值）时，票能用几小时，到期就只能重新登录。这里只读本地 Cookie
    文件，不联网。

    还要看**最近喂得动吗**：SSO 的 Cookie 可能还在文件里，服务端那边早作废了。
    连续两次换不到票就说明人得登一次了 —— 继续说「稍后会自动重试」只会让
    用户一直等，日志也一直报（2026-12-08 用户反馈）。
    """
    _silent_stale_check()
    try:
        auth = GarminCNAuth(HOME)
        if not auth.has_sso_session():
            return False
        from .auth import ka_state

        ka = ka_state(HOME)
        if ka and ka.get("ok") is False and int(ka.get("fails") or 0) >= 2:
            return False
        return True
    except Exception:      # noqa: BLE001 - 读不到就当不能续，界面会说清
        return False


def _garmin_session_ok() -> bool:
    """佳明会话是否还在。只看本地 cookie，不联网。"""
    try:
        auth = GarminCNAuth(HOME)
        if not auth.session_path.exists():
            return False
        from .net import Net

        net = Net(auth.session_path)
        return bool(net.get_cookie("JWT_WEB") or net.get_cookie("SESSIONID"))
    except Exception:
        return False


def data_source() -> dict:
    """当前连了哪些平台，用来决定「计划推到哪」。

    不同用户的数据源不一样：只连高驰的人看到「推到佳明手表」会莫名其妙，
    反之亦然。所以这个接口只回答「有哪些可以推」，界面按它渲染，
    不在模板里写死某一个平台。
    """
    garmin = _garmin_session_ok()
    coros = _coros_session_ok()
    try:
        from . import hwhealth as HH

        huawei_health = bool(HH.status(HOME).get("logged_in"))
    except Exception:      # noqa: BLE001 - 新模块坏了不该让整页打不开
        huawei_health = False
    mcp = False
    if coros:
        try:
            mcp = bool(coros_mcp_status().get("authorized"))
        except Exception:
            mcp = False
    return {"ok": True, "garmin": garmin, "coros": coros,
            # 华为官方 Health Kit：只同步锻炼记录，不含日常体征
            "huawei_health": huawei_health,
            # 导入高驰训练走官方 MCP；账号登录了但没授权，仍要引导去授权
            "coros_import": mcp,
            "any": garmin or coros or huawei_health}


def _daily_big_gap(store, start: str, end: str, min_gap: int = 15) -> str:
    """[start, end] 里最长的一段「一天记录都没有」的区间；够长就返回它的起点。

    为什么要它：2026-11-27 发现补历史有个 bug——配了 API key 的账号，一段
    60 天只补最后 10 天（`incremental` 没透传到 API 通道，被
    `INCREMENTAL_DAYS` 截断），而游标照样往前跳 60 天，中间 50 天永久丢失；
    更麻烦的是 `backfill_done_at` 也写了，之后再也不补。用户看到的就是
    「历史数据还没拉完」，任务日志却写着「已到最早记录」。

    bug 修好之后，这类库需要**再走一遍**。判据只读本地：`daily` 里有一段
    连续 ≥15 天没有记录，就当作「补漏」而不是「那天没戴表」。
    """
    try:
        rows = store.conn.execute(
            "SELECT date FROM daily WHERE date BETWEEN ? AND ? ORDER BY date",
            (start, end)).fetchall()
    except Exception:      # noqa: BLE001 - 读不了就当没有洞
        return ""
    have = {str(r["date"])[:10] for r in rows}
    try:
        d = dt.date.fromisoformat(str(start)[:10])
        stop = dt.date.fromisoformat(str(end)[:10])
    except ValueError:
        return ""
    run = best_run = 0
    cur = best = ""
    while d <= stop:
        key = d.isoformat()
        if key in have:
            run = 0
            cur = ""
        else:
            if run == 0:
                cur = key
            run += 1
            if run > best_run:
                best_run, best = run, cur
        d += dt.timedelta(days=1)
    return best if best_run >= min_gap else ""


def _backfill_garmin(span_days: int = BACKFILL_SPAN_DAYS) -> dict:
    """由近到远补**一段**历史，返回这一段的结果和「是否已经补到头」。

    游标 `meta.backfill_cursor` 记住「下次该从哪天往前补」，默认今天；
    每段跑完把游标往前挪一年，刷新几次就把全部历史补齐。

    **补到哪为止由数据源决定**：账号第一条活动就是终点。以前只认「往前退
    8 年」，哪怕注册才两年也会一年年空拉（每段 365 次日汇总），用户看到的
    就是「一直在拉」。现在的顺序是：
      1. 活动列表翻到底 → 最早那条活动（缓存 30 天，不重复翻）；
      2. 本段同步时如果刚好翻到底，顺手更新（比专门探测更省）；
      3. 都拿不到时退回 8 年，并加一条兜底：连续两段完全没数据就收工。
    """
    today = dt.date.today()
    store = Store(DB)
    try:
        earliest = _earliest_cached(store)
        fresh = _earliest_fresh(store)
        raw = store.get_meta(BACKFILL_META) or today.isoformat()
        try:
            streak = int(store.get_meta(EMPTY_STREAK_META) or 0)
        except (TypeError, ValueError):
            streak = 0
        # ---- 一次性自愈：修「每段只补 10 天」留下的空洞 ------------------
        # 只在「已标记补完 + 没自愈过 + 确实有大段空洞」时重走一遍；自愈标记
        # 落盘，所以「那天真没戴表」的库不会被反复重跑。
        if (store.get_meta(BACKFILL_DONE_META)
                and not store.get_meta(BACKFILL_HEAL_META) and earliest):
            if _daily_big_gap(store, str(earliest), today.isoformat()):
                store.set_meta(BACKFILL_META, today.isoformat())
                store.set_meta(BACKFILL_DONE_META, "")
                store.set_meta(EMPTY_STREAK_META, "0")
                store.set_meta(BACKFILL_HEAL_META,
                               dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
                raw = today.isoformat()
                streak = 0
    finally:
        store.conn.close()
    try:
        cur = dt.date.fromisoformat(str(raw))
    except ValueError:
        cur = today
    if cur > today:
        cur = today

    floor = _backfill_floor(today, earliest)
    # 只有「确实还要补」时才去探测：已经补到头的库每次刷新都不该联网。
    if cur > floor and not fresh:
        store = Store(DB)
        try:
            earliest = _probe_earliest(store)
        finally:
            store.conn.close()
        floor = _backfill_floor(today, earliest)

    if cur <= floor:
        return {"ok": True, "done": True, "ran": False, "start": "", "end": "",
                "fetched": 0, "skipped": 0, "cursor": floor.isoformat(),
                "floor": floor.isoformat(), "earliest": earliest or "",
                "reason": "reached_earliest" if earliest else "reached_floor"}

    if not _garmin_session_ok():
        # 没会话时官方 API 密钥也能补历史：`sync_range` 调的是 `sync()` 的
        # 双通道，API 通道按日期拉日汇总/睡眠/HRV 并翻活动列表。网页版只配
        # key 的用户（没有 App 可登录佳明）以前在这一行直接返回 no_garmin，
        # 所以「网页端只配 API 拉不到历史」——现在只有会话+密钥都没有才不补。
        try:
            from . import garmin_api as GA

            _api_ok = bool(GA.usable())
        except Exception:          # noqa: BLE001
            _api_ok = False
        if not _api_ok:
            return {"ok": True, "done": True, "ran": False, "fetched": 0,
                    "skipped": 0, "start": "", "end": "", "earliest": earliest or "",
                    "cursor": cur.isoformat(), "floor": floor.isoformat(),
                    "reason": "no_garmin"}

    start, end, nxt, done = _backfill_segment(cur, floor, span_days)
    # 今年 / 去年这两段要「深补」：年报与身体趋势按整年出图，只拉日汇总
    # 会让 120 天以前的睡眠、HRV 永远是空（用户看到的就是「只有半年数据」）。
    # 更早的年份只服务历史对比，不值得为它们把请求翻倍。
    deep = start.year >= today.year - 1
    out = sync_range(start.isoformat(), end.isoformat(),
                     with_body=False, force=False, activity_pages=BACKFILL_PAGES,
                     bulk=True, deep=deep)
    if not out.get("ok"):
        return {"ok": False, "done": False, "ran": True,
                "start": start.isoformat(), "end": cur.isoformat(),
                "need_login": bool(out.get("need_login")),
                "need_mfa": bool(out.get("need_mfa")),
                "error": out.get("error") or "补全失败"}

    store = Store(DB)
    reason = ""
    try:
        # 这一趟如果刚好翻到活动列表底，最早那条就是账号第一条记录：
        # 比专门探测更权威，顺手写进缓存，下一次起就不再翻列表了。
        if out.get("list_exhausted"):
            got = out.get("earliest_activity") or ""
            if got or earliest is None:
                store.set_meta(EARLIEST_META, str(got))
                store.set_meta(EARLIEST_AT_META,
                               dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
                earliest = str(got)
                floor = _backfill_floor(today, earliest)
                if nxt < floor:
                    nxt = floor
                done = done or nxt <= floor
                if done:
                    reason = "reached_earliest" if earliest else "empty_account"

        # 兜底：探测拿不到时，连续两段一行数据都没有，就认为早于账号起点。
        # 只认「完全没有」——哪天只有步数没有活动，也算有数据。
        if _segment_has_data(store, start.isoformat(), end.isoformat()):
            streak = 0
        else:
            streak += 1
            if streak >= 2 and earliest is None:
                done = True
                reason = "empty_segments"
        store.set_meta(EMPTY_STREAK_META, str(streak))
        store.set_meta(BACKFILL_META, nxt.isoformat())
        if done:
            # 记一笔「已经补到头」。网页版后台只读这个标记，不重复排任务。
            store.set_meta(BACKFILL_DONE_META,
                           dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    finally:
        store.conn.close()

    # 补到头了，如果活动表还明显短于日汇总，补一次明细（每次升级只做一次）
    if done:
        _maybe_repair_activities()

    return {"ok": True, "done": done, "ran": True,
            "start": start.isoformat(), "end": end.isoformat(),
            "fetched": out.get("fetched", 0), "skipped": out.get("skipped", 0),
            "activities": out.get("activities", 0),
            "cursor": nxt.isoformat(), "floor": floor.isoformat(),
            "earliest": earliest or "", "reason": reason}


#: 活动明细补全的一次性标记。日汇总补齐了、活动表却只到近几个月时用一次。
ACTS_REPAIR_META = "activities_repaired_at"


def activities_gap() -> dict:
    """日汇总 vs 活动明细的覆盖差。只读库，不联网。

    「拉了三年数据」说的是日汇总（步数/睡眠/静息心率），而历史页列的是
    **活动明细**。这两张表各有各的补全路径：日汇总按天拉，活动靠翻列表。
    2026-11-27 那次「一段只补 10 天」的事故里，日汇总被自愈补回来了，
    活动明细没有——于是网页版写着 974 天数据、历史页只有 8 个月活动。
    """
    out = {"ok": True, "daily_first": "", "act_first": "", "act_total": 0,
           "daily_days": 0, "missing_days": 0}
    try:
        store = Store(DB)
        try:
            r = store.conn.execute(
                "SELECT MIN(date) a, COUNT(*) n FROM daily").fetchone()
            out["daily_first"] = str(r["a"] or "")
            out["daily_days"] = int(r["n"] or 0)
            r = store.conn.execute(
                "SELECT MIN(date) a, COUNT(*) n FROM activities").fetchone()
            out["act_first"] = str(r["a"] or "")
            out["act_total"] = int(r["n"] or 0)
        finally:
            store.conn.close()
        if out["daily_first"] and out["act_first"]:
            try:
                d1 = dt.date.fromisoformat(out["daily_first"])
                d2 = dt.date.fromisoformat(out["act_first"])
                out["missing_days"] = max(0, (d2 - d1).days)
            except ValueError:
                pass
    except Exception as e:      # noqa: BLE001 - 读不到就什么都不做
        out = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    return out


def repair_activities(max_pages: int = 24, stamp: bool = True) -> dict:
    """把活动列表一路翻到最早那条，补进库里缺的。

    为什么需要它：`SyncService.sync_activities` 是**每轮同步顺手翻几页**，
    它只负责「最近的别漏」，不管「历史上缺的」。补历史那套游标只盯日汇总，
    活动表短了没人发现。这里给一次性的补齐：翻到空页或到上限，
    逐条 upsert（`ON CONFLICT` 幂等，重复跑不会翻倍）。

    只在有会话时跑；没会话回 `ran=False`，让上层别把它当失败。
    """
    if not _garmin_session_ok():
        return {"ok": True, "ran": False, "reason": "no_garmin", "saved": 0}
    from .sync import SyncService

    store = Store(DB)
    try:
        svc = SyncService(_client(), store)
        n = svc.sync_activities(limit=60, max_pages=max(1, min(60, int(max_pages))),
                                oldest=None)
        out = {"ok": True, "ran": True, "saved": int(n or 0),
               "earliest": svc.earliest_activity or "",
               "exhausted": bool(svc.activities_exhausted),
               "errors": svc.errors[:3]}
        if stamp:
            store.set_meta(ACTS_REPAIR_META,
                           dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        return out
    except Exception as e:      # noqa: BLE001 - 补明细失败不能拖垮补历史
        return {"ok": False, "ran": True, "saved": 0,
                "error": f"{type(e).__name__}: {e}"}
    finally:
        try:
            store.conn.close()
        except Exception:
            pass


def _maybe_repair_activities() -> None:
    """补到头之后，若活动表明显短于日汇总，补一次明细（每次升级只做一次）。

    判据用「活动表起点比日汇总起点晚 90 天以上」：正常补全的库两张表基本同一天
    起步；只有出过「只补 10 天」那种事故才会差出几个月。
    """
    try:
        store = Store(DB)
        try:
            if store.get_meta(ACTS_REPAIR_META):
                return
        finally:
            store.conn.close()
        gap = activities_gap()
        if not gap.get("ok") or gap["missing_days"] < 90:
            return
        r = repair_activities()
        from . import diag as _dg

        if not r.get("ok"):
            _dg.log_exc("appapi.repair_activities", RuntimeError(str(r.get("error"))))
    except Exception as e:      # noqa: BLE001 - 自愈失败不影响任何正常流程
        from . import diag as _dg

        _dg.log_exc("appapi.repair_activities", e)


def backfill_step(span_days: int = 60) -> dict:
    """由近到远补**一段**历史。网页版后台调这个，App 直接调 `_backfill_garmin`。

    窗口比 App 小（App 180 天）：服务器上一个任务限 300 秒，还可能有别的用户
    排队；60 天约 120 次请求，跑得稳，也比一次拉半年更早看见新数据。
    """
    return _backfill_garmin(span_days=max(14, min(180, int(span_days or 60))))


def _fresh_at(store, key: str, ttl: int = EARLIEST_TTL) -> bool:
    at = store.get_meta(key)
    if not at:
        return False
    try:
        ts = dt.datetime.strptime(str(at), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return False
    return (dt.datetime.now() - ts).total_seconds() < ttl


def _days_in(store, start: str, end: str) -> int:
    try:
        row = store.conn.execute(
            "SELECT COUNT(*) AS n FROM daily WHERE date BETWEEN ? AND ?",
            (start, end)).fetchone()
        return int(row["n"] if row else 0)
    except Exception:
        return 0


def _coros_has_data(store, start: str, end: str) -> bool:
    """区间里有没有**高驰自己**的数据。

    不能复用 `_days_in`：`daily` 是两个源共用的表，佳明补历史写进去的行也
    会计数。双源用户（尤其高驰账号没有那一段历史、或最早活动探测失败退回
    8 年硬下限）会被判成「高驰有数据」，`empty_segments` 永远不触发，高驰
    回填就一直往 8 年前空跑 32 个 90 天段，每轮刷新都拖很久。
    """
    try:
        r = store.conn.execute(
            "SELECT 1 FROM daily WHERE date BETWEEN ? AND ? "
            "AND raw LIKE '%\"rhr\"%' LIMIT 1", (start, end)).fetchone()
        if r:
            return True
        a = store.conn.execute(
            "SELECT 1 FROM activities WHERE date BETWEEN ? AND ? "
            "AND source = 'coros' LIMIT 1", (start, end)).fetchone()
        return bool(a)
    except Exception:      # noqa: BLE001 - 读不了就保守当有数据
        return True


def _backfill_coros(span_days: int = COROS_SPAN_DAYS) -> dict:
    """高驰的历史补全：与佳明同一套游标，区间 90 天。

    **以前补历史是佳明专用**：`backfill_next` 直接调佳明的 `sync_range`，
    高驰用户不管刷新多少次，都只有刷新时那 30 天（上限 180）——
    真机反馈「高驰只能拉到最近 30 天」就是这个原因。

    高驰没有「列活动翻到底」那种便宜探测，停止线改用活动列表的 totalCount
    直接翻到最后一页（两次请求，缓存 30 天）；拿不到时退回「连续两段没数据」。
    """
    if not _coros_session_ok():
        return {"ok": True, "done": True, "ran": False, "fetched": 0,
                "skipped": 0, "start": "", "end": "", "earliest": "",
                "reason": "no_coros"}
    from . import coros as C
    from .coros import CorosAuthError

    today = dt.date.today()
    store = Store(DB)
    try:
        cached = store.get_meta(COROS_EARLIEST_META)      # "" / None / 日期
        raw = store.get_meta(COROS_BACKFILL_META) or today.isoformat()
        fresh = _fresh_at(store, COROS_EARLIEST_AT_META)
        try:
            streak = int(store.get_meta(COROS_EMPTY_META) or 0)
        except (TypeError, ValueError):
            streak = 0
    finally:
        store.conn.close()
    try:
        cur = dt.date.fromisoformat(str(raw))
    except ValueError:
        cur = today
    if cur > today:
        cur = today

    floor = _backfill_floor(today, cached)
    if cur > floor and not fresh:
        # 探测「最早一条活动」失败不该拖垮整段补历史：拿不到就沿用旧停止线
        # 继续补，下次刷新再试。真机上 /activity/query 的 startTime 是 int
        # 毫秒时间戳，以前会在这里抛 TypeError 一直冒到 backfill_next。
        try:
            got = C.earliest_activity(HOME)      # 两次请求；结果缓存 30 天
        except Exception as e:
            from . import diag as _dg

            _dg.log_exc("coros.earliest", e)
            got = None
        if got is not None and (got or cached is None):
            store = Store(DB)
            try:
                store.set_meta(COROS_EARLIEST_META, got or "")
                store.set_meta(COROS_EARLIEST_AT_META,
                               dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            finally:
                store.conn.close()
            cached = got or ""
            floor = _backfill_floor(today, cached)

    if cur <= floor:
        return {"ok": True, "done": True, "ran": False, "start": "", "end": "",
                "fetched": 0, "skipped": 0, "cursor": floor.isoformat(),
                "floor": floor.isoformat(), "earliest": cached or "",
                "reason": "reached_earliest" if cached else "reached_floor"}

    start, end, nxt, done = _backfill_segment(cur, floor, span_days)
    store = Store(DB)
    reason = ""
    try:
        out = C.sync_range(store, HOME, start.isoformat(), end.isoformat())
        if _coros_has_data(store, start.isoformat(), end.isoformat()):
            streak = 0
        else:
            streak += 1
            if streak >= 2 and not cached:
                done = True
                reason = "empty_segments"
        store.set_meta(COROS_EMPTY_META, str(streak))
        store.set_meta(COROS_BACKFILL_META, nxt.isoformat())
    except CorosAuthError as e:
        return {"ok": False, "done": False, "ran": True,
                "start": start.isoformat(), "end": cur.isoformat(),
                "need_login": True, "error": str(e)}
    except Exception as e:
        return {"ok": False, "done": False, "ran": True,
                "start": start.isoformat(), "end": cur.isoformat(),
                "error": f"{type(e).__name__}: {e}"}
    finally:
        store.conn.close()

    daily = int(out.get("daily") or 0)
    new_days = int(out.get("new_days") or 0)
    return {"ok": True, "done": done, "ran": True,
            "start": start.isoformat(), "end": end.isoformat(),
            "fetched": new_days, "skipped": max(0, daily - new_days),
            "activities": out.get("activities", 0),
            "cursor": nxt.isoformat(), "floor": floor.isoformat(),
            "earliest": cached or "", "reason": reason}


BACKFILL_TURN_META = "backfill_turn_at"    # 上一次真正推进回填的时间（epoch 秒）
BACKFILL_TURN_GAP = 60.0                   # 同一轮刷新（60 秒内）只真推一段


def _backfill_throttled() -> bool:
    """这次 backfill_next 是不是同一轮刷新里的重复调用。

    App 的 `runBackfill` 在一次下拉刷新里最多连调 3 次 backfill_next，
    每次同时推佳明（180 天 ≈ 数百个请求、一分多钟）和高驰（90 天）各一段。
    双源用户刚同步完，后台还要连拉三五分钟、还占着同一批网络连接——
    体感就是「同步特别慢、一直在拉」。这里按时间节流：60 秒内只真推一段，
    剩下的调用立即返回，下一次刷新再接着往前补（补完同样会到达 done）。
    """
    if BACKFILL_TURN_GAP <= 0:
        return False
    try:
        store = Store(DB)
        try:
            last = float(store.get_meta(BACKFILL_TURN_META) or 0)
        finally:
            store.conn.close()
    except Exception:          # noqa: BLE001 - 读不到就按「该跑」处理
        return False
    return bool(last) and time.time() - last < BACKFILL_TURN_GAP


def _backfill_mark_turn() -> None:
    if BACKFILL_TURN_GAP <= 0:     # 测试可把间隔置 0 关闭节流，同时不记账
        return
    try:
        store = Store(DB)
        try:
            store.set_meta(BACKFILL_TURN_META, str(time.time()))
        finally:
            store.conn.close()
    except Exception:          # noqa: BLE001
        pass


def backfill_next(span_days: int = BACKFILL_SPAN_DAYS) -> dict:
    """补**一段**历史：佳明与高驰各推一步，两个都到终点才算 done。

    两个数据源各有自己的游标与停止线（佳明看活动列表最早一条，高驰看
    列表 totalCount），互不影响；只有一个账号时另一侧直接跳过。

    **单侧异常必须就地兜住**：以前任何一侧抛出去，异常会一路冒到 `call()`，
    另一侧已经跑完的结果也一起丢掉，用户只看到一句
    "TypeError: 'int' object is not subscriptable"。现在转成该侧的
    ok=false，另一侧照常推进游标。

    同一轮刷新里（60 秒内）重复调用会被节流：`throttled=True, ran=False,
    done=False`（不能报 done——这一轮确实还没补完，调用方别误判到终点）。
    """
    if _backfill_throttled():
        return {"ok": True, "done": False, "ran": False, "throttled": True,
                "start": "", "end": "", "fetched": 0, "skipped": 0,
                "activities": 0, "earliest": "", "cursor": "", "floor": "",
                "reason": "throttled",
                "garmin": {"done": False, "ran": False, "sec": 0.0},
                "coros": {"done": False, "ran": False, "sec": 0.0},
                "seconds": 0.0}

    def _guard(tag: str, fn) -> dict:
        try:
            return fn()
        except Exception as e:
            from . import diag as _dg

            _dg.log_exc(f"backfill:{tag}", e)
            return {"ok": False, "done": False, "ran": True,
                    "start": "", "end": "", "fetched": 0, "skipped": 0,
                    "error": f"{type(e).__name__}: {e}"}

    _t0 = time.time()
    g = _guard("garmin", lambda: _backfill_garmin(span_days))
    _gt = round(time.time() - _t0, 1)
    _t1 = time.time()
    c = _guard("coros", lambda: _backfill_coros())
    _ct = round(time.time() - _t1, 1)
    _backfill_mark_turn()      # 无论成败都记一次，避免失败时被反复重试（60 秒后再来）
    parts = [p for p in (g, c) if p.get("ran")]
    failed = [p for p in parts if not p.get("ok")]
    if failed:
        f = failed[0]
        # 失败也要带回两侧的明细：单侧炸掉时，另一侧其实已经推进了游标，
        # App 和诊断日志都得看得见，否则「补历史没反应」无从排查。
        return {"ok": False, "done": False,
                "start": f.get("start", ""), "end": f.get("end", ""),
                "need_login": any(p.get("need_login") for p in failed),
                "need_mfa": any(p.get("need_mfa") for p in failed),
                "error": f.get("error") or "补全失败",
                "garmin": {"done": g.get("done"), "ran": g.get("ran"),
                           "ok": g.get("ok"), "start": g.get("start"),
                           "end": g.get("end"), "sec": _gt},
                "coros": {"done": c.get("done"), "ran": c.get("ran"),
                          "ok": c.get("ok"), "start": c.get("start"),
                          "end": c.get("end"), "sec": _ct}}
    done = bool(g.get("done", True)) and bool(c.get("done", True))
    ran = parts[0] if parts else {}
    return {
        "ok": True, "done": done,
        "start": ran.get("start", ""), "end": ran.get("end", ""),
        "fetched": sum(int(p.get("fetched") or 0) for p in parts),
        "skipped": sum(int(p.get("skipped") or 0) for p in parts),
        "activities": sum(int(p.get("activities") or 0) for p in parts),
        "earliest": (g.get("earliest") or c.get("earliest") or ""),
        "cursor": ran.get("cursor", ""), "floor": ran.get("floor", ""),
        "reason": ",".join(x for x in (g.get("reason"), c.get("reason"))
                           if x and not str(x).startswith("no_")),
        "garmin": {"done": g.get("done"), "ran": g.get("ran"),
                   "start": g.get("start"), "end": g.get("end"), "sec": _gt},
        "coros": {"done": c.get("done"), "ran": c.get("ran"),
                  "start": c.get("start"), "end": c.get("end"), "sec": _ct},
        "seconds": round(_gt + _ct, 1),
    }


def _activity_days(today: str) -> set[str]:
    """本地库里有活动的日期（含高驰）。

    高驰记录的活动根本不会出现在佳明日历里，只看日历会把「已经练了」算成
    「没练」——所以完成度必须以本地库为准，日历只是补充。
    """
    try:
        store = Store(DB)
        try:
            lo = (dt.date.fromisoformat(today) - dt.timedelta(days=21)).isoformat()
            hi = (dt.date.fromisoformat(today) + dt.timedelta(days=1)).isoformat()
            rows = store.conn.execute(
                "SELECT DISTINCT date FROM activities WHERE date >= ? AND date <= ?",
                (lo, hi)).fetchall()
            return {r[0] for r in rows if r[0]}
        finally:
            store.conn.close()
    except Exception:
        return set()


def _plan_local(today: str, days: set[str], note: str = "") -> dict:
    """没有佳明会话时的本地课表兜底。

    纯高驰用户没有佳明日历快照（当前首页尚未接高驰 MCP 日历），以前这里直接
    返回 ok:false，今日页整块课表就不渲染。现在退成「备赛计划 > 今日处方」，
    至少让人看到今天该练什么。
    """
    from .plan import annotate, apply_overrides, from_coach, load_overrides

    try:
        store = Store(DB)
        try:
            res = derive(store, today)
        finally:
            store.conn.close()
        data = from_coach(res, today, days)
        # 本地兜底同样要吃用户改动，否则「没登录佳明」的人改完计划跟没改一样
        data = apply_overrides(data, load_overrides(HOME / "data"), today)
        data = annotate(data, days, today, res.get("activities") or [])
    except Exception as e:  # noqa: BLE001 - 兜底失败就老实说，别假装有计划
        from . import diag

        diag.log_exc("plan:local", e)
        return {"ok": False, "kind": "local",
                "error": f"本地课表算不出来：{type(e).__name__}: {e}"}
    if note:
        data["note"] = note
    return {"ok": True, **data}


def plan(refresh: bool = False, date: str | None = None,
         source: str = "auto", fetch_missing: bool = True) -> dict:
    """训练安排（佳明日历优先，Garmin Coach 兜底）。

    默认读同步时落下的 `data/plan.json`——零请求，断网也能看。
    `refresh=True` 才联网拉一次，失败不影响已有快照。
    `source`：auto / calendar / coach，见 `plan.fetch()`。
    `fetch_missing=False`：快照不存在时**不联网**，直接走本地课表。首屏的
    `/api/v1/today` 必须用这个——没同步过的人一开 App 就等佳明日历，
    网络稍差就是十几秒的白屏。
    此读取入口只处理佳明快照与本地兜底；高驰导入在 coros_workout_*。
    """
    from .plan import annotate, fetch, load

    today = date or dt.date.today().isoformat()
    path = HOME / "data" / "plan.json"
    days = _activity_days(today)
    data = None if refresh else load(path)
    if not data and not fetch_missing:
        return _plan_local(today, days, note="课表还没同步")
    if not data:
        try:
            client = _client()
        except AuthError as e:
            # 没登录不是错误，是「换个数据源」：本地兜底比空白页有用。
            # 但话要说准：`_client()` 在没有 Cookie 时已经试过续签，走到这里
            # 说明 SSO 会话也没了——只有人登一次能恢复，别写「稍后自动重试」。
            return _plan_local(today, days, note=_login_hint(e))
        except Exception as e:
            return _plan_local(today, days,
                               note=f"佳明连接失败：{type(e).__name__}")
        # 票死了但 SSO 会话多半还在：走统一取数入口（fetch.call），401 时免密
        # 续签再重拉一次。少了这一步，用户点了「刷新计划」看到的是「会话过期」→
        # 再去点登录（点击登录做的就是续签）→ 立刻又能用，等于让他替程序点一次。
        def _attempt(ticket):
            return fetch(ticket if ticket is not None else client, today,
                         out_path=path, source=source, activity_days=days)

        res = _fetch.call("garmin", "plan", _attempt, renew=_renew_client,
                          empty_ok=True)
        if res["ok"]:
            data = res["value"]
            if data is None:
                return _plan_local(today, days, note="佳明会话过期，已改用本地课表")
        elif res["reason"] == "auth":
            if res["attempts"] > 1 and res["error"]:
                # 续签后重拉仍失败：老口径说清是哪类错，再退本地课表
                note = "佳明读取失败：" + (res["error"].split(":", 1)[0] or "Error")
            else:
                # 续不上（没有 SSO 会话）：只能人去登一次，别写「稍后自动重试」
                note = _login_hint()
            return _plan_local(today, days,
                               note=note or "佳明会话过期，已改用本地课表")
        else:
            # 非登录类失败（断网 / 超时 / 服务端错误）：下游按「佳明无课表：原因」兜底
            data = {"available": False, "reason": res["error"]}
    if not data or not data.get("available"):
        reason = (data or {}).get("reason") or ""
        local = _plan_local(today, days, note=f"佳明无课表：{reason}" if reason else "")
        if local.get("ok"):
            return local
        return {"ok": False, "error": reason or "当前没有可用的训练安排",
                "empty": True}
    # 快照里的 `today` 是生成那天算的：缓存隔天再读会把昨天的课当今天的
    # 安排（小组件「规划总是 1 天前」就是这个）。按日期从周表重定位今天的行，
    # 再进入下面的完成度标注。
    try:
        from .plan import row_for as _row_for
        if isinstance(data, dict):
            _td = str((data.get("today") or {}).get("date") or "")[:10]
            if _td != today:
                _row = _row_for(data, today)
                if _row is not None:
                    data = {**data, "today": _row}
    except Exception:      # noqa: BLE001 - 重定位失败就按原样
        pass
    # 新拉的与缓存的都重新标注一次：同步之后「今天练没练」会变，
    # 缓存里的 done 不能一直用旧的。
    store = Store(DB)
    try:
        start = (dt.date.fromisoformat(today) - dt.timedelta(days=21)).isoformat()
        evidence = store.activities(start, today)
    finally:
        store.conn.close()
    return {"ok": True, **annotate(data, days, today, evidence)}


def plan_week(date: str | None = None) -> dict:
    """本周课表的编辑视图：每天当前的课、来源、是不是本地改过、过去没有。"""
    from . import planedit as PE

    try:
        data = plan(date=date)
        if not data.get("ok"):
            return data
        return PE.week_edit_view(data, today=date or dt.date.today().isoformat())
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def plan_save(date: str, items: str = "", rest: bool = False,
              note: str = "") -> dict:
    """保存某一天的课。`items` 是 JSON 字符串（桥只传 JSON）。

    只写 `data/plan_overrides.json`，不动日历快照——这样下次同步不会把它冲掉。
    """
    from . import planedit as PE

    try:
        rows = json.loads(items) if isinstance(items, str) and items.strip() else []
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"items 不是合法 JSON：{e}"}
    try:
        return PE.save_day(date, rows, rest=bool(rest), note=note)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def plan_save_week(days: str) -> dict:
    """整周保存。`days` 是 JSON 字符串：[{date, items, rest, note}, ...]。

    一天不合法就整体不落盘：宁可让用户改那一行，也不要留半周改一半的计划。
    """
    from . import planedit as PE

    try:
        rows = json.loads(days) if isinstance(days, str) and days.strip() else []
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"days 不是合法 JSON：{e}"}
    try:
        return PE.save_week(rows)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def plan_clear(date: str = "") -> dict:
    """撤销改动。传日期只撤那天，不传就全撤，回到数据源的说法。"""
    from . import planedit as PE

    try:
        return PE.clear_all() if not str(date or "").strip() else PE.clear_day(date)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def plan_overrides() -> dict:
    """列出所有本地改动（「哪些天被我改过」）。"""
    from . import planedit as PE

    try:
        return PE.list_overrides()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def plan_generate(run_days: int = 0, week_km: float = 0.0) -> dict:
    """按近 4 周跑量生成一份下周草稿。**不落正式计划**，要 `plan_confirm`。"""
    from . import plangen as PG

    try:
        store = Store(DB)
        try:
            return PG.build_draft(store, today=dt.date.today().isoformat(),
                                  run_days=int(run_days) or None,
                                  week_km=float(week_km) or None)
        finally:
            store.conn.close()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def plan_draft() -> dict:
    """读现有草稿（上次生成但还没确认的那一份）。"""
    from . import plangen as PG

    try:
        d = PG.load_draft()
        return {"ok": True, "draft": d} if d else {"ok": False, "empty": True}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def plan_confirm(override_manual: bool = False) -> dict:
    """确认草稿：写进改动表，并开启「每周一自动续」。

    `override_manual=True` 才会盖掉手改过的天；默认只补空缺。
    """
    from . import plangen as PG

    try:
        return PG.confirm(today=dt.date.today().isoformat(),
                          override_manual=bool(override_manual))
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def plan_discard() -> dict:
    """放弃草稿。"""
    from . import plangen as PG

    try:
        return PG.discard()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def plan_rules() -> dict:
    """生成规则现状：自动续、是否按赛事减量、第几周。"""
    from . import plangen as PG

    try:
        return {"ok": True, **PG.rules()}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def plan_rules_set(race_deload: bool = True) -> dict:
    """开关「按赛事减量」。关了之后，赛前不再自动压周量。"""
    from . import plangen as PG

    try:
        return {"ok": True, **PG.set_rules(race_deload=bool(race_deload))}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def plan_renew() -> dict:
    """App 启动时调一次：每周一给确认过的生成型计划自动续下周。"""
    from . import plangen as PG

    try:
        store = Store(DB)
        try:
            return PG.auto_renew(store, today=dt.date.today().isoformat())
        finally:
            store.conn.close()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def plan_push(dry: bool = False, phase: str = "BASE") -> dict:
    """把本周计划推成佳明训练课并排进日历。`dry=True` 只返回将要提交的内容。"""
    from . import planpush as PP
    from .plan import week_target

    try:
        data = plan()
        if not data.get("ok"):
            return data
        week = data.get("week") or []
        if not [w for w in week if w.get("items")]:
            return {"ok": False, "error": "本周没有排课，不用推送"}
        km = week_target(data).get("km") or 0
        if dry:
            return PP.push(None, week, km, phase, dry=True)
        # **必须 revalidate=True**：推课表是「此刻就要一张能写的手」，票过期
        # 是最常见的情况（JWT 只有几小时）。以前这里用裸 `_client()`，票一死
        # 就 401 → 直接弹「需要登录」——而其实 SSO 会话还在，能静默换一张。
        # 用户报的「手机上老让我重新登录、电脑上却好好的」就是它：电脑那边
        # 随便渲染一个页面都会走 revalidate，把票顺手刷新了。
        return PP.push(_client(revalidate=True), week, km, phase)
    except AuthError as e:
        # 写操作（推课表到手表）**只能**走浏览器会话：个人 API 是只读的。
        # 所以这里的提示要说得更准确——不是「佳明坏了」，而是「这一步需要登录」。
        return {"ok": False, "need_login": True,
                "error": f"推送到手表需要佳明登录（只读 API 做不到）：{e}"}
    except SessionExpired:
        return {"ok": False, "need_login": True, "error": "佳明会话已过期，请重新登录"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def plan_push_clear() -> dict:
    """删掉自己推到佳明的课（只删记录里的，不碰官方计划）。"""
    from . import planpush as PP

    try:
        return PP.clear(_client(revalidate=True))
    except AuthError as e:
        return {"ok": False, "need_login": True, "error": f"佳明未登录：{e}"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def plan_push_info() -> dict:
    """已推送到佳明的课（按日期）。"""
    from . import planpush as PP

    try:
        return PP.record()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def plan_target(date: str | None = None) -> dict:
    """本周计划里的跑步里程合计——需要周目标的地方直接读这个。

    返回 `available/km/days/rest_days/source/by_date`。没有计划时
    `available=false`，上层据此提示「先设置本周计划」，不要自己编一个数。
    """
    from .plan import week_target

    try:
        data = plan(date=date)
        if not data.get("ok"):
            return {"ok": False, "available": False,
                    "error": data.get("error") or "读不到计划"}
        return {"ok": True, **week_target(data)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "available": False,
                "error": f"{type(e).__name__}: {e}"}


def runs(limit: int = 30, days: int = 180) -> dict:
    """最近的跑步活动，给 App 的「选一条出图」列表用。

    只查本地库，不联网。带 activity_id 才能继续出图。
    `days` 是回溯天数，补过历史之后可以传更大值（默认仍兼容旧 APK）。
    """
    try:
        store = Store(DB)
        end = dt.date.today()
        start = end - dt.timedelta(days=max(1, int(days or 180)))
        out = []
        for r in store.activities(start.isoformat(), end.isoformat()):
            if (r.get("type") or "") not in _RUN_TYPES:
                continue
            dist = (r.get("distance_m") or 0) / 1000
            pace = r.get("pace_s_km") or 0
            pace_s = f"{int(pace) // 60}'{int(pace) % 60:02d}\"" if pace else "—"
            out.append({
                "id": str(r["activity_id"]),
                "date": r.get("date") or "",
                "name": r.get("name") or "跑步",
                "dist": round(dist, 2),
                "pace": pace_s,
                "label": f"{r.get('date') or ''}  {r.get('name') or '跑步'}  "
                         f"{dist:.2f}km  {pace_s}",
            })
            if len(out) >= max(1, int(limit)):
                break
        return {"ok": True, "items": out}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def history_stats(start: str | None = None, end: str | None = None,
                  types: str = "run") -> dict:
    """历史页首的统计：本月 / 本年 / 累计 + 近 12 个月柱状图 + 周/月/年分组。

    一次把活动表全读出来在 Python 里聚合（几千行也就几十毫秒），比在 SQL 里
    拼 ISO 周函数干净——SQLite 没有 `isocalendar()`，而周分组是用户明确要的。
    `types="run"` 只看跑步（和列表的「只看跑步」同一套 `_RUN_TYPES`）；
    传空串则统计全部运动。
    """
    try:
        store = Store(DB)
        try:
            e = end or dt.date.today().isoformat()
            try:
                dt.date.fromisoformat(e)
            except (TypeError, ValueError):
                return {"ok": False, "error": "日期格式应为 YYYY-MM-DD"}
            # 起点不设上限：活动表里最早那条就是全部家当
            rows = store.activities(start or "2000-01-01", e)
        finally:
            store.conn.close()
    except Exception as ex:
        return {"ok": False, "error": f"{type(ex).__name__}: {ex}"}

    kind = (types or "").strip().lower()
    from .sports import allowed_types
    allow = allowed_types(kind)
    picked = [r for r in rows if allow is None or (r.get("type") or "") in allow]

    months: dict[str, dict] = {}
    years: dict[str, dict] = {}
    weeks: dict[str, dict] = {}
    days: dict[str, dict] = {}

    def bump(bucket: dict, key: str, km: float, dur: float) -> dict:
        b = bucket.get(key)
        if b is None:
            b = bucket[key] = {"km": 0.0, "count": 0, "dur_h": 0.0}
        b["km"] += km
        b["count"] += 1
        b["dur_h"] += dur
        return b

    for r in picked:
        d = str(r.get("date") or "")
        if len(d) < 10:
            continue
        km = float(r.get("distance_m") or 0) / 1000.0
        dur = float(r.get("duration_s") or 0) / 3600.0
        bump(months, d[:7], km, dur)
        bump(years, d[:4], km, dur)
        bump(days, d, km, dur)
        try:
            iso = dt.date.fromisoformat(d).isocalendar()
        except ValueError:
            continue
        wk = f"{iso[0]}-W{iso[1]:02d}"
        b = weeks.get(wk)
        if b is None:
            b = weeks[wk] = {"km": 0.0, "count": 0, "dur_h": 0.0,
                             "start": d, "end": d}
        b["km"] += km
        b["count"] += 1
        b["dur_h"] += dur
        if d < b["start"]:
            b["start"] = d
        if d > b["end"]:
            b["end"] = d

    today = dt.date.fromisoformat(e)
    ds = de = None
    if start and end:
        try:
            ds, de = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
        except ValueError:
            ds = de = None
    # 月份序列：给了范围就按范围铺（年视图要正好 12 根），
    # 没给就是「近 12 个月」——两种都连续，没跑的月份占一根空柱
    keys: list[str] = []
    if ds and de:
        yy, mm = ds.year, ds.month
        while (yy, mm) <= (de.year, de.month):
            keys.append(f"{yy:04d}-{mm:02d}")
            mm += 1
            if mm > 12:
                mm = 1
                yy += 1
    else:
        for i in range(11, -1, -1):
            mm, yy = today.month - i, today.year
            while mm <= 0:
                mm += 12
                yy -= 1
            keys.append(f"{yy:04d}-{mm:02d}")
    months_out = [{"key": k, "label": f"{int(k[5:7])}月",
                   "km": round(months.get(k, {}).get("km", 0), 1),
                   "count": months.get(k, {}).get("count", 0),
                   "dur_h": round(months.get(k, {}).get("dur_h", 0), 1)}
                  for k in keys]

    # 周用 start 排序（ISO 周号跨年会回绕，字符串排序不可靠）
    wk_sorted = sorted(weeks.items(), key=lambda kv: kv[1]["start"], reverse=True)[:12]
    wk_sorted.reverse()
    weeks_out = [{"key": k, "label": f"{v['start'][5:]}~{v['end'][5:]}",
                  "start": v["start"], "end": v["end"],
                  "km": round(v["km"], 1), "count": v["count"],
                  "dur_h": round(v["dur_h"], 1)} for k, v in wk_sorted]

    years_out = [{"key": k, "km": round(v["km"], 1), "count": v["count"],
                  "dur_h": round(v["dur_h"], 1)}
                 for k, v in sorted(years.items(), key=lambda kv: kv[0], reverse=True)]

    # 逐日序列只给周/月视图用：范围上限 400 天，误传 3 年也不会把页面撑爆
    days_out: list[dict] = []
    if ds and de and 0 < (de - ds).days + 1 <= 400:
        cur = ds
        while cur <= de:
            k = cur.isoformat()
            b = days.get(k, {})
            days_out.append({"key": k, "label": str(cur.day),
                             "km": round(b.get("km", 0), 1),
                             "count": b.get("count", 0)})
            cur += dt.timedelta(days=1)

    cur_m = months.get(today.strftime("%Y-%m"), {})
    cur_y = years.get(today.strftime("%Y"), {})
    total_km = sum(v["km"] for v in months.values())
    total_h = sum(v["dur_h"] for v in months.values())
    return {
        "ok": True,
        "total": {"km": round(total_km, 1), "count": len(picked),
                  "dur_h": round(total_h, 1)},
        "month": {"key": today.strftime("%Y-%m"),
                  "km": round(cur_m.get("km", 0), 1),
                  "count": cur_m.get("count", 0)},
        "year": {"key": today.strftime("%Y"),
                 "km": round(cur_y.get("km", 0), 1),
                 "count": cur_y.get("count", 0)},
        "months": months_out,
        "days": days_out,
        "weeks": weeks_out,
        "years": years_out,
        "range": {"first": min((r["date"] for r in picked), default=""),
                  "last": max((r["date"] for r in picked), default="")},
    }


def activities(start: str | None = None, end: str | None = None,
               types: str | None = None, limit: int = 100,
               offset: int = 0) -> dict:
    """查询本地库里的历史活动（不联网），给 App「历史活动」列表用。

    `start` / `end` 是 YYYY-MM-DD；`types` 传 `run` 只筛跑步，也可以传
    逗号分隔的 typeKey，留空表示全部。`limit` / `offset` 分页，界面用
    `has_more` 决定要不要显示「加载更早」。
    """
    try:
        store = Store(DB)
        st = store.stats()
        # 起点以「活动表」最早日期为准，不能用 daily.first：佳明活动列表
        # 一次返回最近 60 条，往往横跨到日汇总窗口之前（本机就有 33 条
        # 9 月的活动），按 daily.first 查会把这些已落库的历史活动漏掉。
        try:
            act_first = store.conn.execute(
                "SELECT MIN(date) FROM activities").fetchone()[0]
        except Exception:
            act_first = None
        e = end or dt.date.today().isoformat()
        s = start or act_first or st.get("first") or (
            dt.date.today() - dt.timedelta(days=3650)).isoformat()
        try:
            dt.date.fromisoformat(s)      # 非法日期直接报错，别悄悄查出空集
            dt.date.fromisoformat(e)
        except (TypeError, ValueError):
            return {"ok": False, "error": "日期格式应为 YYYY-MM-DD"}
        if s > e:
            return {"ok": False, "error": "开始日期不能晚于结束日期"}
        rows = store.activities(s, e)
        kind = (types or "").strip().lower()
        from .sports import (allowed_types, family, metric, metric_text,
                             pace_seconds)
        allow = allowed_types(kind)
        picked = [r for r in rows if allow is None or (r.get("type") or "") in allow]
        lim = max(1, min(500, int(limit or 100)))
        off = max(0, int(offset or 0))
        page_rows = picked[off:off + lim]
        items = []
        for base in page_rows:
            aid = str(base.get("activity_id") or "")
            # Store.activities 已把明细 row_metrics 合并进活动行，与活动卡分享同口径。
            r = base
            dist = (r.get("distance_m") or 0) / 1000
            psec = pace_seconds(r)
            if family(r.get("type")) == "bike":
                pace_s = metric_text(r) if psec else "—"
            else:
                pace_s = (f"{int(round(psec)) // 60}'{int(round(psec)) % 60:02d}\"" if psec else "—")
            dur = r.get("duration_s") or 0
            dur_s = f"{int(dur) // 60}:{int(dur) % 60:02d}"
            items.append({
                "id": aid,
                "date": r.get("date") or "",
                "start": (r.get("start_ts") or "")[11:16],
                "name": r.get("name") or "活动",
                "type": r.get("type") or "",
                "dist": round(dist, 2),
                "pace": pace_s,
                "metric": metric(r),
                "metric_text": metric_text(r, label=True),
                "dur": dur_s,
                "hr": r.get("avg_hr"),
                "load": r.get("load"),
                "label": (f"{r.get('date') or ''}  "
                          f"{(r.get('start_ts') or '')[11:16]}  "
                          f"{r.get('name') or '活动'}  {dist:.2f}km  {pace_s}"),
            })
        return {"ok": True, "items": items, "total": len(picked),
                "offset": off, "has_more": off + lim < len(picked),
                "start": s, "end": e,
                "first": st.get("first"), "last": st.get("last")}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def days_index(limit: int = 400) -> dict:
    """库里已有数据的日期清单（倒序），给 App 的日期选择器划范围。"""
    try:
        store = Store(DB)
        st = store.stats()
        rows = store.conn.execute(
            "SELECT date FROM daily ORDER BY date DESC LIMIT ?",
            (max(1, min(2000, int(limit or 400))),),
        ).fetchall()
        return {"ok": True, "items": [r["date"] for r in rows],
                "count": st.get("days", 0), "activities": st.get("activities", 0),
                "first": st.get("first"), "last": st.get("last")}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def career() -> dict:
    """生涯合计：只算跑步。次数 / 里程 / 单次最长 / 累计爬升 / 首末日期。

    为什么要单独一条：`stats()` 只给「有多少天、多少条」，而「我的」页的
    身份卡要的是「一共跑了多少」——那是用户对账号的第一印象。
    一条 SQL 聚合，不读明细、不联网，空库也返回 0 而不是报错。
    口径与今日页一致：只认 `kernel/constants.RUN_TYPES`（骑行/游泳不算跑步里程）。
    """
    out = {"ok": False, "runs": 0, "km": 0.0, "best_km": 0.0,
           "ascent_m": 0.0, "first": "", "last": ""}
    try:
        from kernel.constants import RUN_TYPES

        store = Store(DB)
        marks = ",".join("?" * len(RUN_TYPES))
        row = store.conn.execute(
            "SELECT COUNT(*) n, COALESCE(SUM(distance_m),0) d,"
            " COALESCE(MAX(distance_m),0) best, COALESCE(SUM(ascent),0) asc,"
            f" MIN(date) f, MAX(date) l FROM activities WHERE type IN ({marks})",
            tuple(RUN_TYPES)).fetchone()
        if row is not None:
            out.update(ok=True, runs=int(row["n"] or 0),
                       km=round(float(row["d"] or 0) / 1000.0, 1),
                       best_km=round(float(row["best"] or 0) / 1000.0, 1),
                       ascent_m=round(float(row["asc"] or 0)),
                       first=str(row["f"] or ""), last=str(row["l"] or ""))
    except Exception as e:      # noqa: BLE001 - 空库/老库都照常出页面
        out["error"] = f"{type(e).__name__}: {e}"
    return out


def _looks_interval(row: dict) -> bool:
    """这节像不像「按组切」的课：名字带层/组/间歇，或 raw 里有间歇标记。"""
    raw = row.get("raw")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:      # noqa: BLE001
            raw = {}
    if isinstance(raw, dict) and raw.get("hasIntensityIntervals"):
        return True
    name = str(row.get("name") or "")
    return bool(re.search(r"间歇|组|层[x×*]|楼梯|爬楼|\d+\s*[x×]\s*\d+", name))


# 分圈补抓的节奏
# --------------
# 佳明对「按组切」的课是**事后**补分圈的：刚跑完那会儿只给 1 km 自动圈
# （12-03 20:15 跑完、20:16 打开就是这种），过一阵才换成上/下楼短圈。
# 所以「抓过一次」不等于「抓到了」：只要拿回来的还是整公里自动圈，就隔
# 10 分钟再抓，最多 12 次（约 2 小时）。抓到真分圈就停；试满次数也不再
# 上网，免得每次点开都拉一遍明细。
#
# meta 值：`done` = 已拿到真分圈；`<时间戳>:<次数>` = 上几次都还是自动圈。
_SPL_RETRY_S = 600.0
_SPL_MAX_TRIES = 12


def _spl_state(store, aid: str) -> tuple[float, int, bool]:
    """(上次尝试时间, 已尝试次数, 是否已完成)。"""
    raw = (store.get_meta(f"spl:{aid}") or "").strip()
    if raw == "done":
        return 0.0, _SPL_MAX_TRIES, True
    if ":" in raw:
        ts, _, n = raw.partition(":")
        try:
            return float(ts), int(n), False
        except ValueError:
            return 0.0, 0, False
    # 旧版本只写过一个 "1"：分不清它代表「真分圈」还是「自动圈也认了」。
    # 当作没抓过处理，由 `_need_split` 再看一遍圈本身——已经分好的课不会
    # 被无谓重抓（它压根不是自动圈）。
    return 0.0, 0, False


def _laps_series_based(detail: dict) -> bool:
    """这份明细的分圈是不是「按 1 km 从时序切出来的」（没有课表步骤/强度）。

    官方 API key 通道没有 splits 端点，`fetch_api` 只能用 `_laps_by_km` 切，
    并标 `laps_source="series"`；老缓存没标来源，就看圈是不是清一色整公里
    且没有强度标记。这种圈对间歇课是**倒退**：不能拿它覆盖登录态抓的真分圈。
    """
    d = detail or {}
    if d.get("laps_source") == "series":
        return True
    laps = d.get("laps") or []
    if not laps:
        return False
    if any(l.get("step") is not None or l.get("intensity") for l in laps):
        return False
    return all(abs((l.get("dist_m") or 0) - 1000) <= 60 for l in laps)


def _spl_need(store, aid: str, detail: dict, row: dict) -> bool:
    """这份明细的分圈要不要再抓一次。"""
    from kernel import interval as IV

    laps = (detail or {}).get("laps") or []
    # 只有「像按组切却没切出来」的课才补抓：普通跑步的 1 km 自动圈就是
    # 它本来的样子，没有「补」这回事。
    if not laps or not IV.auto_laps(laps, detail.get("lap_distance_m")):
        return False
    if not _looks_interval(row):
        return False
    ts, n, done = _spl_state(store, aid)
    if done or n >= _SPL_MAX_TRIES:
        return False
    return (time.time() - ts) >= _SPL_RETRY_S


def _spl_note(store, aid: str, detail: dict) -> None:
    """抓完记一笔：真分圈就 `done`，还是自动圈就记时间与次数。"""
    from kernel import interval as IV

    laps = (detail or {}).get("laps") or []
    still_auto = (not laps) or IV.auto_laps(laps, detail.get("lap_distance_m"))
    _, n, _ = _spl_state(store, aid)
    try:
        store.set_meta(f"spl:{aid}",
                       f"{time.time():.0f}:{n + 1}" if still_auto else "done")
    except Exception:          # noqa: BLE001
        pass


def act_card_html(activity_id: str, title: str | None = None,
                  email: str | None = None, password: str | None = None,
                  privacy: str = "none",
                  coros_email: str = "", coros_password: str = "",
                  lap_km: float = 0.0) -> dict:
    """单次活动图的 HTML（布局基准 1160×2250，成品统一 1080×1920），PNG 交给 WebView 截。

    `privacy` 是分享脱敏档位：`none` 原图 / `trim` 首尾各裁 200 m /
    `hide` 完全隐藏轨迹。放在参数末尾且默认 `none`，**旧 APK 传 4 个参数时
    行为完全不变**；新 APK 多传一个档位即可。脱敏在生成 HTML 前完成，
    产物里不会有原始折线、底图或精确起跑时间。

    `coros_email/coros_password` 是高驰凭据：活动行带 source=coros 时走高驰
    明细接口（GPX 轨迹 + frequencyList/lapList），绝不弹佳明登录框；token
    过期就用它们静默重登一次。旧 APK 不传也兼容（届时提示登录高驰）。

    `lap_km` 是分享弹窗选的「每 N 公里分圈」（0 = 跟随手表原始分圈）：
    只重画分圈表，旧 APK 只传 7 个参数时行为不变。

    `height=2250` 只表示 HTML 需要多高的画布，不是成品尺寸；App 会按
    `export_*` 把内容等比收进 9:16，避免分享面板对超长图二次裁切。

    与 `cli.py act --card` 的区别：直接调 `actcard.build_html`，不碰 `shoot()`
    （那要无头 Chrome）。底图会取，但给的是**同源 URL** `/basemap/<png>`：
    `file://` 图片在 http 页面里加载不了，而相对根路径在 App 与网页版都成立
    （网页版由 `webapp._asset_urls` 再改写成 `/app/basemap/`）。取不到底图时
    轨迹回落到纯 SVG 矢量，断网也能出图。

    明细优先读库里的缓存；没有才联网抓一次并落库，之后就一直离线可用。
    高驰按原始活动记录识别，凭据由末尾两个独立参数传入；旧五参数调用保持兼容。
    """
    try:
        store = Store(DB)
        row = store.get_activity(activity_id=str(activity_id))
        if not row:
            return {"ok": False, "error": "库里没有这条活动，先同步一次"}
        aid = str(row["activity_id"])

        from . import coros_activity as CA
        from .coros import CorosAuthError
        provider = CA.source(row)

        detail = store.get_detail(aid)
        # 分圈还没长出来（佳明事后补）：这一轮要不要再抓一次。放在分支外，
        # 抓完用它决定记「done」还是「还是自动圈，过会儿再来」。
        spl_retry = bool(detail) and _spl_need(store, aid, detail, row)
        # 官方 API key 通道没有 splits：那份分圈是按 1 km 从时序切的，
        # 没有 wktStepIndex/intensity，间歇结构在数据层面就不存在。
        # 这类课要单独触发一次「用登录态补抓真实分圈」，否则卡片永远是
        # 23 个整公里圈（2026-12-15 用户报「间歇总是画不对」的真因）。
        # 老缓存没有 `laps_source`：分圈全是整公里就同样当作按 1 km 切的。
        _laps_need_real = False
        if detail and _looks_interval(row) and (detail.get("laps") or []):
            if detail.get("laps_source") == "series":
                _laps_need_real = True
            elif detail.get("laps_source") is None:
                _laps_need_real = all(
                    abs((l.get("dist_m") or 0) - 1000) <= 60
                    for l in (detail.get("laps") or []))
        before_detail = detail
        did_fetch = False
        spl_login = False
        if provider == "coros":
            # 高驰明细走同一条链路：缓存版本不对（旧口径把 lap 距离当成米，
            # 1 km 圈会显示成 100.00 km）就重抓一次，别让错数据一直留在库里。
            try:
                detail = CA.ensure(store, HOME, row, coros_email or None,
                                   coros_password or None)
            except CorosAuthError as e:
                return {"ok": False, "need_login": True, "source": "coros",
                        "error": f"{e}（高驰明细需联网抓一次）"}
            except Exception as e:
                return {"ok": False, "source": "coros",
                        "error": f"抓高驰明细失败（需要联网）：{type(e).__name__}: {e}"}
        elif (not detail
              or (sport_family(row.get("type")) == "bike"
                  and detail.get("adapter_version", 0) < 4)
              # 老缓存里没有 `intensity` 标记（那是 2.1.49 才开始存的）。
              # 分圈是佳明**事后补全**的：刚跑完只给 1 km 自动圈，过一阵才
              # 换成按组的短圈。只要还是自动圈就隔 10 分钟再抓（`_spl_need`），
              # 抓满 12 次或拿到真分圈才停。
              or spl_retry
              # v3 起 lap 用时改用 movingDuration（佳明口径）：有分圈的老明细
              # 重抓一次，否则「分圈配速和佳明不一样」修了也看不到效果。
              or (detail.get("laps") and detail.get("adapter_version", 0) < 4)
              or _laps_need_real):
            did_fetch = True
            from . import activity as act
            from . import garmin_api as GA

            # 缓存版本落后就**必须 force**：两条通道的 ensure 都是「库里有旧的
            # 就先信旧的」，只把外层条件改成 `< 4` 的话，这里还是原样返回旧明细，
            # 合并逻辑永远跑不到（2026-12-15 真机：17 个 1 km 圈一直不合并）。
            _stale = bool(detail) and detail.get("adapter_version", 0) < 4
            # `_laps_need_real` 也必须 force：否则 ensure_api 会把缓存里的
            # 时序圈原样返回，FIT/splits 重抓永远跑不到。
            _force = bool(spl_retry or _stale or _laps_need_real)

            # 先走官方 API key：它是「iPhone 上唯一的接入口」，而活动明细以前
            # 只认登录态，于是配了 key 的人点开活动图还是被弹「登录佳明」。
            # API 拿不到（没 key / 没额度 / 接口变了）再退回登录态通道。
            # API 通道的分圈现在来自原始 FIT（自带强度/步骤），已经够出卡；
            # 万一下载/解析失败退回按 1 km 切的时序圈，下面的登录块仍会补
            # splits，且最终有「时序圈不能覆盖真分圈」的回写兜底。
            if GA.usable():
                detail = act.ensure_api(store, aid, sport=str(row.get("type") or ""),
                                       force=_force) or detail
                # API key 通道现在的 FIT 分圈自带强度（FIT lap 消息），间歇课
                # 拿到的就是「步骤圈」，不用再依赖网页登录态补 splits；只有
                # 仍是按 1 km 切的时序圈时才继续找登录通道。
                if (detail and detail.get("adapter_version", 0) >= 4
                        and not (_looks_interval(row) and _laps_series_based(detail))):
                    _force = False
            # 官方 API key 档位没有 splits 端点：那份分圈是按 1 km 从时序切的，
            # 没有 wktStepIndex / intensityType，间歇结构根本不存在。
            # 这一类课只要有登录态，就再用 splits 抓一次——只有那条通道能拿到
            # 「4×10min 是 4 段还是 23 个 1 km」的真相。
            # 老缓存没有 `laps_source`（这一版才写）：分圈全是整公里就当成
            # 「按 1 km 切的」，一样补抓——否则升级后老活动永远停在 17 个圈。
            _laps_auto = bool(detail) and all(
                abs((l.get("dist_m") or 0) - 1000) <= 60
                for l in (detail.get("laps") or [])) if (detail or {}).get("laps") else False
            if (detail and (detail.get("laps_source") == "series"
                            or (detail.get("laps_source") is None and _laps_auto))
                    and _looks_interval(row)):
                # 票过期但 SSO 会话还在：走统一取数入口，401 时免密续一次再抓。
                # splits 只有登录态通道有，API key 档位是 404——续不上就真的
                # 拿不到分圈，卡片上要说「重登」，别只说「待补全」。
                def _splits_attempt(ticket):
                    cli = ticket if ticket is not None else _client(email, password)
                    return act.ensure(store, cli, aid, force=True)

                _sres = _fetch.call("garmin", "splits", _splits_attempt,
                                    renew=_renew_client)
                _real = _sres["value"] if _sres["ok"] else None
                if not _real and (_sres["reason"] == "auth" or _sres["attempts"] > 1):
                    spl_login = True
                if _real and _real.get("laps_source") != "series":
                    detail = _real
                    _force = False
            if not detail or _force:
                # 点开活动图才走到这里：票死了但 SSO 会话多半还在，续一次再抓，
                # 别一上来就弹「需要登录」。走统一取数入口（fetch.call），
                # 续上的新 client 作为 ticket 传回第二次 attempt。
                def _detail_attempt(ticket):
                    if ticket is None:
                        return act.ensure(store, _client(email, password), aid,
                                          force=_force)
                    return act.ensure(store, ticket, aid)

                _dres = _fetch.call("garmin", "activity_detail", _detail_attempt,
                                    renew=_renew_client, empty_ok=True)
                if _dres["ok"] and _dres["value"]:
                    detail = _dres["value"]
                    if _dres["attempts"] > 1:
                        # 票死了、续签后才拿到：分圈补不全，卡片上要说清是登录的事，
                        # 别让用户以为是分组丢了（2026-12-03 现场就是 401）。
                        spl_login = True
                elif _dres["reason"] == "auth" and _dres["attempts"] == 1 and detail:
                    spl_login = True
                elif _dres["reason"] == "auth" or _dres["attempts"] > 1:
                    return {"ok": False, "need_login": True, "source": "garmin",
                            "error": "这条活动的明细还没缓存，" + _login_hint()}
                else:
                    if not detail:
                        if _dres["error"]:
                            return {"ok": False,
                                    "source": provider,
                                    "error": f"获取佳明活动明细失败：{_dres['error']}"}
                        detail = None
        if not detail:
            return {"ok": False, "error": "没拿到活动明细"}
        # 兜底：任何路径都不能用「按 1 km 切的时序圈」覆盖已有的真分圈。
        # 登录通道失败时，API 通道那份可能已经被 ensure_api 落库了，这里把
        # 旧的那份写回去（分圈是用户看「分组对不对」唯一的依据）。
        if (detail is not before_detail and before_detail
                and _laps_series_based(detail) and not _laps_series_based(before_detail)):
            try:
                store.save_detail(aid, before_detail)
            except Exception:      # noqa: BLE001 - 回写失败不挡住出图
                pass
            detail = before_detail
        # 只有真抓回来一份新的才记账：登录失败/断网时 detail 还是原对象，
        # 记次数会把 12 次配额白白用光——用户重登之后再也不会补抓。
        if did_fetch and detail is not before_detail and _looks_interval(row):
            _spl_note(store, aid, detail)

        # 天气不在明细里（另一个端点，而且只有登录态通道有；官方 API key 档位
        # 是 404）。所以「用 key 抓的明细」天生没有天气 —— 用户看到的就是
        # 「这张活动图以前有天气，现在没了」。渲染前补一次，补到就落库。
        try:
            from . import weather as WX
            WX.ensure(aid, detail, save=lambda: store.save_detail(aid, dict(detail)))
        except Exception:      # noqa: BLE001 - 补不到就少一行环境信息
            pass

        from . import privacy as PV
        from .actcard import H, W, build_html, track_box

        mode = PV.normalize(privacy)
        from .activity import detail_track as _detail_track
        m_track, mask_info = PV.mask_track(_detail_track(detail), mode)

        # 底图：`hide` 档完全不碰；`trim` 只裁首尾，用**裁剪后**的轨迹取景，
        # 起终点区域不会出现在底图上。没有 Key / 断网 / 接口失败时静默回落矢量。
        # 页面走 http://127.0.0.1，`file://` 图片加载不了，所以用同源 URL。
        bm = None
        if mode != PV.MODE_HIDE and os.environ.get("GARMIN_MAP", "1") != "0":
            from . import basemap as BM

            ident = aid if mode == PV.MODE_NONE else f"{aid}-{mode}"
            # fit 用**实际模板的轨迹框尺寸**（方舟皮肤跑步是 478×330，旧模板
            # 422×225）；用错尺寸底图会整张缩小且盖不满卡片
            got = BM.ensure(m_track, *track_box(row), ident)
            if got:
                name = Path(got["png"]).name
                # `ver` 给下游缀在 URL 上：底图文件名只含「活动 + bounds」的
                # hash，图重生成后名字不变，浏览器就会一直用缓存里那份（可能
                # 是坏的）。mtime 一变 URL 就变，强制回源（2026-11-28）。
                try:
                    _ver = int(Path(got["png"]).stat().st_mtime)
                except OSError:
                    _ver = 0
                bm = {"png": f"/basemap/{name}", "meta": got["meta"], "ver": _ver}
        # 佳明还没补全这节课的分圈（拿到的全是整公里自动圈）时，标题要说明，
        # 不能让用户以为我们把他的分组弄丢了。
        from kernel import interval as _IV
        laps_pending = bool(_looks_interval(row)
                            and _IV.auto_laps((detail.get("laps") or []),
                                              detail.get("lap_distance_m")))
        html = build_html(row, detail, None, bm, title, privacy=mode,
                          laps_pending=laps_pending, laps_login=spl_login,
                          lap_km=lap_km)
        from . import exporttheme as _ET
        from . import theme as _TH

        _th = _TH.current()
        html = _ET.recolor_export(html, _th)
        # 档位不同就换文件名：别让脱敏版和原图互相覆盖，也便于事后自证
        suffix = "" if mode == PV.MODE_NONE else f"-{mode}"
        out = OUT / f"act-{row.get('date') or 'unknown'}-{aid}{suffix}.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(I18N.localize_html(html), encoding="utf-8")
        # 分圈超过 10 张就出长图：宽度铺满 1080、高度随内容延展。
        # 分圈不再合并之后，十几圈收进 9:16 要缩到 60%，字全糊（用户报过）。
        n_laps = len([l for l in (detail or {}).get("laps") or []
                      if (l.get("pace_s") or 0) > 0])
        # 长图按**里程**分档（用户定稿）：≤10 km 收成一屏完整版，>10 km 才转长图，
        # 宽度始终 1080 不变。不再按圈数/估高猜 —— 那套会让 8 km 也被拉长。
        try:
            _km = float(row.get("distance_m") or 0) / 1000.0
        except Exception:
            _km = 0.0
        # 宽度始终 1080（按内容铺满，不缩边）；高度上限分两档：
        # ≤10 km 收在一屏内（现代手机 1080×2300 就是一屏），>10 km 才放长。
        _tall = True
        _max_h = 6000 if _km > 10.0 else 2600
        # 2 倍超采样：1080 宽的成品在高分屏上全屏看要放大 2–3 倍，1 倍栅格就发虚
        # （月报早就是 render_scale=2，活动图一直漏着 —— 用户报「放大后是糊的」）。
        # 画布 CSS 尺寸不变，只是让文字/SVG 按更大栅格重绘。
        return {"ok": True, "html": str(out), "name": row.get("name") or "活动",
                "date": row.get("date"), "width": W, "height": H,
                "privacy": mode, "privacy_note": PV.note(mode, mask_info),
                "laps": n_laps, "render_scale": 2,
                **_spec(trim=True, tall=_tall, act=True, max_h=_max_h)}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def _photo_share_detail(store, row: dict, aid: str, email=None, password=None,
                        coros_email: str = "", coros_password: str = ""):
    """照片海报需要的活动明细：有缓存就用，没有才联网抓（与活动图同一通道）。

    返回 `(detail, err)`：`err` 为 None 表示正常；可能是 `need_login` 的字典。
    编辑器页（没有凭据）也会调这里——能靠会话续签拿到就拿，拿不到返回
    `(None, err)`，页面仍可只用行数据出图，只是轨迹/曲线禁用。
    """
    detail = store.get_detail(aid)
    if detail:
        return detail, None
    from . import coros_activity as CA
    try:
        provider = CA.source(row)
    except Exception:              # noqa: BLE001
        provider = "garmin"
    if provider == "coros":
        from .coros import CorosAuthError
        try:
            d = CA.ensure(store, HOME, row, coros_email or None,
                          coros_password or None)
            return store.get_detail(aid) or d, None
        except CorosAuthError as e:
            return None, {"need_login": True, "source": "coros", "error": str(e)}
        except Exception as e:     # noqa: BLE001
            return None, {"source": "coros",
                          "error": f"抓高驰明细失败（需要联网）：{type(e).__name__}: {e}"}
    try:
        from . import activity as act
        cli = _client(email, password)
        d = act.ensure(store, cli, aid)
        detail = store.get_detail(aid) or d
    except Exception as e:         # noqa: BLE001
        name = type(e).__name__
        msg = str(e) or name
        if name in ("AuthError", "SessionExpired") or "登录" in msg or "过期" in msg \
                or "auth" in msg.lower():
            return None, {"need_login": True, "source": "garmin",
                          "error": f"这条活动的明细还没缓存，{_login_hint(e)}"}
        return None, {"source": "garmin",
                      "error": f"获取佳明活动明细失败：{name}: {msg}"}
    # 天气不在明细里（另一个端点、只有登录态有）：补一次，成功落库
    try:
        from . import weather as WX
        if detail:
            WX.ensure(aid, detail, save=lambda: store.save_detail(aid, dict(detail)))
            detail = store.get_detail(aid) or detail
    except Exception:              # noqa: BLE001 - 补不到就少一行天气
        pass
    return detail, None


def photo_share_context(activity_id: str, privacy: str = "trim",
                        email=None, password=None, coros_email: str = "",
                        coros_password: str = "") -> dict:
    """照片海报的一整组上下文：活动行、明细、布局、底图 URL。

    编辑器页 / 成图接口 / 复位接口都走它，保证「同一活动同一份布局与数值」。
    明细抓不到不阻断（只返回 warning + detail=None）；只有活动不存在才 ok=False。
    """
    from . import photocard as PC

    try:
        store = Store(DB)
    except Exception as e:         # noqa: BLE001
        return {"ok": False, "error": f"读库失败：{type(e).__name__}: {e}"}
    try:
        row = store.get_activity(activity_id=str(activity_id))
        if not row:
            return {"ok": False, "error": "库里没有这条活动，先同步一次"}
        aid = str(row["activity_id"])
        detail, err = _photo_share_detail(
            store, row, aid, email, password, coros_email, coros_password)
        layout = PC.load_layout(HOME, aid, row)
        f = (layout.get("photo") or {}).get("file") or ""
        photo_url = (f"/photo-share/photo/{f}" if f and PC.photo_path(HOME, f) else "")
        if not photo_url:
            layout["photo"]["file"] = ""
        return {"ok": True, "row": row, "detail": detail, "aid": aid,
                "layout": layout, "photo_url": photo_url,
                "home": str(HOME), "warning": err}
    finally:
        try:
            store.conn.close()
        except Exception:          # noqa: BLE001
            pass


def photo_share_html(activity_id: str, privacy: str = "trim",
                     email=None, password=None, coros_email: str = "",
                     coros_password: str = "") -> dict:
    """照片海报成图 HTML：1080×1350 固定画幅，App 离屏 WebView 截图。

    与 `act_card_html` 分开（不改它的签名/行为，旧 APK 完全不受影响）。
    脱敏在渲染前完成：轨迹用同一条 `PV.mask_track`，hide 档不画轨迹、
    日期不带时分；照片底图是配送时已去除 EXIF/GPS 的派生 JPEG。
    """
    from . import photocard as PC
    from . import privacy as PV

    try:
        ctx = photo_share_context(activity_id, privacy, email, password,
                                  coros_email, coros_password)
        if not ctx.get("ok"):
            return ctx
        row, detail, aid = ctx["row"], ctx["detail"], ctx["aid"]
        if not detail:
            w = ctx.get("warning") or {}
            out = {"ok": False, "error": w.get("error") or "没拿到活动明细"}
            if w.get("need_login"):
                out["need_login"] = True
                out["source"] = w.get("source") or "garmin"
            return out
        layout, photo_url = ctx["layout"], ctx["photo_url"]
        mode = PV.normalize(privacy)
        html = PC.build_html(row, detail, layout, photo_url, privacy=mode)
        from . import i18n as I18N
        html = I18N.localize_html(html)
        suffix = "" if mode == PV.MODE_NONE else f"-{mode}"
        out_p = OUT / f"poster-{row.get('date') or 'unknown'}-{aid}{suffix}.html"
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(html, encoding="utf-8")
        mask_info = {}
        try:
            from . import actfacts as AF
            mask_info = (AF.facts(row, detail, privacy=mode) or {}).get("mask") or {}
        except Exception:          # noqa: BLE001
            pass
        return {"ok": True, "html": str(out_p), "name": row.get("name") or "活动",
                "date": row.get("date"), "width": PC.W, "height": PC.H,
                "privacy": mode, "privacy_note": PV.note(mode, mask_info),
                "render_scale": 2,
                **export_spec(PC.BG, trim=False, height=PC.H, fill=True)}
    except Exception as e:         # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def expedition_card_html(gid: int = 0) -> dict:
    """赛季结算分享图：出 1080 宽 HTML，App 的离屏 WebView 截成 1080×1920。

    和活动图走同一条出图链路（契约见 `exportspec.py`），只是内容不同：
    这张图不带任何 GPS、不带昵称、不带别人的名字——只写「一队人这一季走到了
    哪里」。分享出去最多暴露「我参加了一个跑步小组」，不会暴露住址或谁跑得
    多谁跑得少（榜单才看得到那种东西，这张图刻意没有）。

    没结束的赛季**拒绝出图**：那时候没有结局，出出来的是一张空壳，
    而「分享一张没有结论的图」比不能分享更尴尬。
    """
    try:
        from . import group as G
        from . import runcard as RC

        gid = int(gid or 0)
        if not gid:
            items = (G.groups() or {}).get("groups") or []
            gid = int(items[0]["id"]) if items else 0
        if not gid:
            return {"ok": False, "error": "还没有加入任何小组"}
        d = G.run_outcome(gid)
        if not d.get("ok"):
            return {"ok": False, "error": d.get("error") or "拿不到赛季结果"}
        if not d.get("ended"):
            return {"ok": False, "error": "这一季还没结束，先走到终点"}

        html = RC.build_html(d)
        out = OUT / f"run-share-{gid}.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(I18N.localize_html(html), encoding="utf-8")
        return {"ok": True, "html": str(out), "ending": d.get("ending"),
                "title": (d.get("ending_detail") or {}).get("title") or "",
                "width": RC.W, "height": RC.H,
                **export_spec(RC.BG)}
    except Exception as e:  # noqa: BLE001 - 出图失败要让界面能说话
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def set_amap_key(key: str = "") -> dict:
    """保存高德 Web 服务 Key（只落本机 `data/amap.json`，0600，不上传）。

    没有 Key 时活动图回落到矢量轨迹；配了之后**轨迹中心点会发给高德**换底图，
    属于「位置数据出本机」，所以只在使用者主动填写后生效。传空串表示清除。
    """
    p = HOME / "data" / "amap.json"
    k = (key or "").strip()
    if not k:
        try:
            p.unlink()
        except OSError:
            pass
        return {"ok": True, "configured": False,
                "message": "已清除，活动图回落到矢量轨迹"}
    if len(k) < 16:
        return {"ok": False, "error": "Key 看起来不完整，重新复制一次"}
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"key": k}, ensure_ascii=False) + "\n", encoding="utf-8")
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass
    except OSError as e:
        return {"ok": False, "error": f"写入失败：{e}"}
    from . import basemap as BM

    ok, msg = BM.probe(k)
    return {"ok": True, "configured": True, "probe": ok, "message": msg}


CLIPS = HOME / "data" / "clips.json"
MEDIA = HOME / "data" / "media"
_RUN_RE = re.compile(r"[A-Za-z0-9_-]{6,32}")


def _clip_id(it: dict) -> str:
    """素材的稳定 id。

    1.3.3 之前登记的素材没有 `id` 字段，列表里勾选拿到的是空串，批量删除
    就报「选中的素材已经不在列表里」。这里按 path 生成一个稳定的，
    同一文件永远得到同一个 id，列表/删除/更新都用它。
    """
    got = str(it.get("id") or "").strip()
    if got:
        return got
    raw = str(it.get("path") or it.get("name") or "").strip()
    if not raw:
        return ""
    return "c" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]


def _clips_read() -> list[dict]:
    try:
        data = json.loads(CLIPS.read_text("utf-8"))
        items = data.get("items") if isinstance(data, dict) else data
        return [x for x in (items or []) if isinstance(x, dict)]
    except Exception:
        return []


def _clips_write(items: list[dict]) -> None:
    """原子写：先写临时文件再 rename。

    这份文件现在有**两个进程**会写（页面渲染/上传请求，和一个脱离会话的
    转码进程），直接 `write_text` 会让读到的人碰上「写了一半的 JSON」——
    解析失败就是「素材全没了」，比丢一次转码状态严重得多。
    """
    CLIPS.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps({"items": items}, ensure_ascii=False, indent=1) + "\n"
    tmp = CLIPS.with_name(CLIPS.name + ".tmp")
    tmp.write_text(body, encoding="utf-8")
    os.replace(tmp, CLIPS)


def _synth_route(detail: dict) -> dict:
    """从本地缓存的 track + 1Hz 序列合成播放器要的轨迹时间轴。

    云端原始明细里有 `geoPolylineDTO`（每个点都带时间），但缓存的精简版没有，
    只有抽稀后的经纬度和 1Hz 序列。这里按**累计里程**把两者对齐：轨迹点落在
    线上多少米，就取序列里对应里程那一秒的时间 / 心率 / 速度。
    """
    import bisect

    from .route import haversine

    # 只认 detail["track"]：调用方已按隐私档位裁过才塞进来的，
    # 这里若再从 route 的原始折线拿全量坐标，等于把裁掉的起终点又画回去。
    track = [(float(a), float(b)) for a, b in (detail.get("track") or [])
             if a is not None and b is not None]
    pts = (detail.get("series") or {}).get("points") or []
    if len(track) < 2 or len(pts) < 2:
        return {}
    dist = [0.0]
    for i in range(1, len(track)):
        dist.append(dist[-1] + haversine(track[i - 1][0], track[i - 1][1],
                                         track[i][0], track[i][1]))
    sdist = [float(p.get("dist") or 0) for p in pts]
    for i in range(1, len(sdist)):            # 单调化，二分才成立
        if sdist[i] < sdist[i - 1]:
            sdist[i] = sdist[i - 1]
    if sdist[-1] <= 0:
        return {}
    t0 = float(pts[0].get("t") or 0)
    # **两套里程必须换算到同一把尺子上**：track 是抽稀后的折线，haversine 累加
    # 出来比 Garmin 记录的里程短（直线段替代曲线），总里程常常少几个百分点。
    # 不缩放就直接二分，最后一个 track 点只能匹配到中途的序列点，时间轴被
    # 整体压缩——照片按绝对时间挂上去就会「越往后越晚」，13 点的照片跑到
    # 15 点的位置。按总里程缩放到 Garmin 的尺子后，时间轴能完整覆盖活动。
    scale = (sdist[-1] / dist[-1]) if dist[-1] > 0 else 1.0
    ts, hrs, vs = [], [], []
    for dd in dist:
        x = dd * scale
        j = min(max(bisect.bisect_left(sdist, dd * scale), 0), len(pts) - 1)
        p = pts[j]
        # 时间不能直接抄序列点的：series 抽稀到 600 点，长活动 ~100 秒/点
        # （~340 m/点），而 track 点 50 m 一个 —— 连续五六个 track 点会被发到
        # 同一个时间戳上（实测 3564 个点里 2964 个 dt=0）。回放按 2 秒重采样
        # 配速表时，重复时间戳那一组的边界会出现一次「距离瞬移」，15 秒窗口
        # 撞上就报 1'31"/km 这种鬼速（2027-01-02 用户报「视频速度漂移很严重」）。
        # 改成在相邻两个序列点之间按里程比例插值时间：时间严格递增，HUD 的
        # 里程、配速、走势都连续。
        f = 0.0
        if j > 0 and sdist[j] > sdist[j - 1]:
            lo = sdist[j - 1]
            f = min(max((x - lo) / (sdist[j] - lo), 0.0), 1.0)
            tl = float(pts[j - 1].get("t") or 0)
            th = float(p.get("t") or 0)
            t_sec = tl + (th - tl) * f
            q = p if f >= 0.5 else pts[j - 1]
        else:
            t_sec = float(p.get("t") or 0)
            q = p
        ts.append(int(round(t_sec - t0)))
        hrs.append(int(round(float(q["hr"]))) if q.get("hr") else None)
        vs.append(round(float(q["spd"]), 2) if q.get("spd") else None)
    for i in range(1, len(ts)):
        if ts[i] < ts[i - 1]:
            ts[i] = ts[i - 1]
    if ts[-1] <= 0:
        return {}
    # t0 必须是**毫秒**：`photo.match` 用 (t_utc_ms - t0) / 1000 算相对秒。
    # 这里原来直接给秒，照片和素材全部被判成「不在活动时段」丢掉——
    # 手机上「加了素材但回放里没有」就是这个原因（桌面路径走 route.build，
    # 那边的 t0 本来就是毫秒，只有这条合成路径漏了换算）。
    # 心率网格：优先用明细里那份 5 秒网格（`hrgrid`，从 1 Hz 原始序列生成），
    # 没有就退回 series 抽稀点。视频 HUD 的走势图靠它画「窗口内每个采样点」——
    # series 是 600 点（4.5 小时 ≈ 27 秒一格），直接画出来全是台阶。
    hs = None
    grid = detail.get("hrgrid") or {}
    if grid.get("v"):
        try:
            # off 是**格数**不是秒：网格下标单位是 step 秒
            _st = max(1, int(grid.get("step") or 5))
            off = int(round((float(grid.get("t0") or 0) - t0) / _st))
        except (TypeError, ValueError):
            off = 0
        if off > 0:
            gv = list(grid["v"])[off:]           # 网格起点比序列晚，裁掉前面
        elif off < 0:
            gv = [None] * (-off) + list(grid["v"])
        else:
            gv = list(grid["v"])
        if any(v is not None for v in gv):
            hs = {"step": int(grid.get("step") or 5), "v": gv}
    if hs is None:
        hs = _grid_from_points(pts, t0, step=5)
    # 距离网格：配速曲线要 5 秒粒度，而轨迹点只有 61 个（间隔中位 148 秒），
    # 直接用 d/t 算出来是一级级台阶。和心率同一套逻辑，只是换成累计距离。
    ds = None
    dg = detail.get("dgrid") or {}
    if dg.get("v"):
        try:
            _st2 = max(1, int(dg.get("step") or 5))
            off2 = int(round((float(dg.get("t0") or 0) - t0) / _st2))
        except (TypeError, ValueError):
            off2 = 0
        if off2 > 0:
            dv = list(dg["v"])[off2:]
        elif off2 < 0:
            dv = [None] * (-off2) + list(dg["v"])
        else:
            dv = list(dg["v"])
        if any(v is not None for v in dv):
            ds = {"step": _st2, "v": dv}
    if ds is None:
        ds = _dist_grid_from_points(pts, t0, step=5)
    return {"t0": int(t0 * 1000), "n": len(track), "t": ts,
            "lat": [round(a, 6) for a, _ in track],
            "lon": [round(b, 6) for _, b in track],
            # 里程也用缩放后的值：卡片上显示的公里数要跟 Garmin 一致
            "d": [round(x * scale, 1) for x in dist],
            "hr": hrs, "v": vs, "seg": [0] * len(track), "drift": 0.0,
            "hs": hs, "ds": ds}


def _dist_grid_from_points(pts: list[dict], t0: float,
                           step: int = 5) -> dict | None:
    """老明细没有 `dgrid` 时的兜底：用 series 的累计里程铺 5 秒网格。

    密度受 series 限制（600 点，长活动 20–30 秒一格），但比 61 个轨迹点
    好一个量级，配速曲线不会再是一级一级的台阶。
    """
    if len(pts) < 2:
        return None
    t1 = float(pts[-1].get("t") or 0)
    if t1 <= t0:
        return None
    n = int((t1 - t0) // step) + 1
    vals: list[float | None] = [None] * n
    last = 0.0
    for p in pts:
        try:
            d = float(p.get("dist") or 0.0)
            i = int(round((float(p.get("t") or 0) - t0) / step))
        except (TypeError, ValueError):
            continue
        if 0 <= i < n:
            last = max(last, d)
            vals[i] = round(last, 1)
    if all(v is None for v in vals):
        return None
    known = [(i, v) for i, v in enumerate(vals) if v is not None]
    for (i1, v1), (i2, v2) in zip(known, known[1:]):
        if i2 - i1 <= 1:
            continue
        for k in range(i1 + 1, i2):
            f = (k - i1) / (i2 - i1)
            vals[k] = round(v1 + (v2 - v1) * f, 1)
    return {"step": step, "v": vals}


def _grid_from_points(pts: list[dict], t0: float, step: int = 5) -> dict | None:
    """老明细没有 `hrgrid` 时的兜底：用抽稀后的 series 点铺一张同样的网格。

    密度受 series 限制（长活动仍是 20–30 秒一格）。**相邻有效点之间要插值填满**：
    只把真实点写进去、中间留 null 的话，8 分钟窗口里只有 20 来个孤立的点，
    曲线看着是一串珠子，当前心率还会因为落在空格上显示成「—」（真机上就是
    这个现象）。间隔超过 `GAP_FILL_S` 的当作真断档（信号丢了 / 停表），
    仍然留空、曲线断开，不拉直线穿过去。
    """
    GAP_FILL_S = 90          # 超过 90 秒没采样就是真断档，不插值
    if len(pts) < 2:
        return None
    t1 = float(pts[-1].get("t") or 0)
    if t1 <= t0:
        return None
    n = int((t1 - t0) // step) + 1
    vals: list[float | None] = [None] * n
    known: list[tuple[int, float]] = []
    for p in pts:
        h = p.get("hr")
        if not h:
            continue
        try:
            i = int(round((float(p.get("t") or 0) - t0) / step))
        except (TypeError, ValueError):
            continue
        if 0 <= i < n:
            vals[i] = round(float(h), 1)
            known.append((i, round(float(h), 1)))
    if not known:
        return None
    gap_max = max(2, int(GAP_FILL_S / step))
    for (i1, v1), (i2, v2) in zip(known, known[1:]):
        if i2 - i1 <= 1 or i2 - i1 > gap_max:
            continue
        for k in range(i1 + 1, i2):
            f = (k - i1) / (i2 - i1)
            vals[k] = round(v1 + (v2 - v1) * f, 1)
    return {"step": step, "v": vals}


def _activity_for_clip(store, clip_item: dict) -> str:
    """按素材的拍摄时间找活动：落在谁的时间窗里就是谁。

    素材是从相册导的，用户不会（也不该）记得它属于哪次跑步。这里用
    `t_utc`（毫秒）去比对活动的 `start_ts + duration_s`，前后各留 5 分钟
    容差（手机与手表时钟常有几十秒差）。找不到完全包含的就取**最近的**
    那条——差的距离由页面上的「不在本次活动时段内」提示说明。
    """
    try:
        t = float(clip_item.get("t_utc") or 0) / 1000.0
    except (TypeError, ValueError):
        t = 0.0
    if t <= 0:
        return ""
    import datetime as _dt

    try:
        d0 = _dt.date.fromtimestamp(t - 86400).isoformat()
        d1 = _dt.date.fromtimestamp(t + 86400).isoformat()
        rows = store.activities(d0, d1)
    except Exception:      # noqa: BLE001 - 匹配不上就回空，让调用方报错
        return ""
    best, best_gap = "", 1e18
    for a in rows:
        try:
            sec = _dt.datetime.strptime(
                str(a.get("start_ts") or ""), "%Y-%m-%d %H:%M:%S").timestamp()
        except (TypeError, ValueError):
            continue
        dur = float(a.get("duration_s") or 0)
        if sec - 300 <= t <= sec + dur + 300:
            return str(a.get("activity_id") or "")
        gap = min(abs(t - sec), abs(t - (sec + dur)))
        if gap < best_gap:
            best, best_gap = str(a.get("activity_id") or ""), gap
    return best


def _epoch_of(raw) -> int:
    """出发时刻 → epoch 秒。支持 "YYYY-mm-dd HH:MM:SS" 字符串和数字两种形态。"""
    import datetime as _dt
    import time as _t
    if isinstance(raw, (int, float)) and raw > 0:
        return int(raw)
    s = str(raw or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return int(_t.mktime(_dt.datetime.strptime(s, fmt).timetuple()))
        except (TypeError, ValueError):
            continue
    return 0


def clips_restore(clip_id: str = "") -> dict:
    """把「已被面板版顶替」的原片恢复回回放（清掉 `replaced_by`）。

    用户选了面板版进回放，但可能后来想换回原片，或者想两段都不要面板效果。
    面板版本身不删 —— 它还在素材列表里，可以单独删。
    """
    cid = str(clip_id or "").strip()
    if not cid:
        return {"ok": False, "error": "缺少素材 id"}
    items = _clips_read()
    hit = None
    for it in items:
        if str(it.get("id") or "") == cid:
            it.pop("replaced_by", None)
            hit = it
            break
    if hit is None:
        return {"ok": False, "error": "没有这段素材"}
    _clips_write(items)
    return {"ok": True, "items": items}


def panel_commit(path: str, clip_id: str = "") -> dict:
    """面板出片完成：把成片登记成**素材**，让它能进轨迹回放。

    用户的原话是「让素材叠加完 hud 后拍摄时间不变，我希望能插入之前的轨迹
    回放中」。叠加 HUD 没有改动画面时间轴，所以成片仍然是那一刻拍的 —— 这里
    把原素材的 `t_utc` 继承过来（同时写回 mp4 的 mvhd，见 `clip.stamp_creation`），
    回放按拍摄时间对齐就能把它放回原位。

    原片会被标成 `replaced_by`：回放和默认选中都跳过它，否则同一时刻会并排
    播两遍（原片 + 面板版）。原片**不删**，列表里还能看到、点「恢复」还能用。
    """
    p = Path(str(path or ""))
    if not p.is_file():
        return {"ok": False, "error": "成片文件不在（可能被清理了）"}
    items = _clips_read()
    src = None
    for it in items:
        if str(it.get("id") or "") == str(clip_id):
            src = it
            break
    t = 0
    if src is not None:
        try:
            t = int(float(src.get("t_utc") or 0))
        except (TypeError, ValueError):
            t = 0
    base = str((src or {}).get("name") or p.stem)
    name = (base + " · 面板版") if src is not None else "面板版"
    r = clips_add(str(p), name=name, kind="video", t_utc_ms=t,
                  derived=str(clip_id or ""), hud=True)
    if not r.get("ok"):
        return r
    if src is not None:
        its = r.get("items") or []
        for it in its:
            if str(it.get("id") or "") == str(clip_id):
                it["replaced_by"] = r.get("id")
        _clips_write(its)
    return {"ok": True, "id": r.get("id"), "t_utc": r.get("t_utc"),
            "t_source": r.get("t_source"), "replaced": str(clip_id or "")}


def panel_plan(clip_id: str = "") -> dict:
    """出片前的对齐信息：这段素材落在**哪次活动**、从第几秒开始。

    App 点「生成面板视频」先弹一个校准框，显示：
    「视频拍摄 21:14:09 · 轨迹 21:14:06 出发，从第 3 秒开始」

    之所以要让人看一眼：素材的 `t_utc` 来自相册/文件系统，手机和手表的钟
    常差几十秒，差一点整条 HUD（心率、配速、里程）就一起错位。给一个
    ±120 秒的滑块比让人重拍一段现实得多。
    """
    from . import overlay as OV

    try:
        store = Store(DB)
        items = (clips_list() or {}).get("items") or []
        clip_item = None
        for it in items:
            if str(it.get("id") or "") == str(clip_id):
                clip_item = it
                break
        if clip_item is None:
            return {"ok": False, "error": "找不到这段素材（可能已被删除）"}
        aid = _activity_for_clip(store, clip_item) or ""
        row = store.get_activity(activity_id=aid)
        if not row:
            return {"ok": False,
                    "error": "这段素材对不上任何活动（拍摄时间不在活动时段内）"}
        data = OV.build(str(row["activity_id"]), str(clip_id), web=False)
        if data is None:
            return {"ok": False,
                    "error": "这次活动没有轨迹数据（室内跑 / 未抓明细 / 无 GPS）"}
        clip = data.get("clip") or {}
        dur = float(clip.get("dur") or clip_item.get("dur") or 0)
        t_utc = float(clip_item.get("t_utc") or 0) / 1000.0
        shot = ""
        if t_utc > 0:
            import time as _t
            shot = _t.strftime("%m-%d %H:%M:%S", _t.localtime(t_utc))
        # 校准要能「看画面 + 看数字」：把 1Hz 的轨迹序列一起发过去，原生拖动
        # 滑块时自己插值（不要再一问一答，拖动会卡）。t 秒 / d 米 / hr bpm。
        series = {
            "t": [round(float(x), 1) for x in (data.get("t") or [])],
            "d": [round(float(x), 1) for x in (data.get("d") or [])],
            "hr": [int(x or 0) for x in (data.get("hr") or [])],
            # 步频：校准框里也要能看到（用户报「校准数据里没有步频」）
            "cad": [int(x or 0) for x in (data.get("cad") or [])],
        }
        return {
            "ok": True,
            "aid": str(data.get("aid") or ""),
            "title": str(row.get("name") or "跑步"),
            "dateLabel": str(data.get("dateLabel") or ""),
            "totalDur": float(data.get("dur") or 0),
            "clipDur": round(dur, 1),
            "shotLabel": shot,
            "segA": float(data.get("segA") or 0),
            "approx": bool(data.get("approx")),
            "segWhy": str(data.get("segWhy") or ""),
            "segGap": float(data.get("segGap") or 0),
            "series": series,
            # 下面这些是**原生 HUD 渲染**要用的：面板出片不再让浏览器画 HUD
            # （1080p 带 alpha 的 PNG 在手机上编码要几百毫秒，一帧一次没法用）。
            "w": int(data.get("w") or 1080),
            "h": int(data.get("h") or 1920),
            # `data["start"]` 是 "2026-11-29 20:54:51" 这种**字符串**（数据库里的
            # 出发时刻），不是时间戳。HUD 要 epoch 秒来算墙上时间，这里转换一次；
            # 转不动就给 0，PanelHud 会显示 "--:--:--" 而不是整段出不了片。
            "start": _epoch_of(data.get("start")),
            "dist": float(data.get("dist") or 0),
            "dur": float(data.get("dur") or 0),
            # 心率区间（Z1–Z5）判定用；0 表示没配最大心率，HUD 不上区间色
            "hrMax": int(data.get("hrmax") or 0),
            "segDur": float(data.get("segDur") or 0),
            "track": data.get("track") or [],
            "weather": data.get("weather"),
            "path": str(clip_item.get("path") or ""),
            "clip": {
                "id": str(clip_item.get("id") or ""),
                "w": int(clip.get("w") or clip_item.get("w") or 0),
                "h": int(clip.get("h") or clip_item.get("h") or 0),
                "rotate": int(clip.get("rotate") or clip_item.get("rotate") or 0) % 360,
            },
        }
    except Exception as e:      # noqa: BLE001 - 原生侧只认 ok/error
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def panel_html(activity_id: str, clip_id: str = "", fps: int = 30,
               offset: float = 0.0) -> dict:
    """App 端出片：把「视频面板」这一页准备成离屏 WebView 能跑的形态。

    和回放出片是同一套管线（原生抽帧 → 离屏 WebView 逐帧渲染 → MediaCodec
    编码 → 混原声），区别只有一处：这里视频是**整幅背景**，帧要按成片分辨率
    抽（`longEdge=1080`），不是卡片缩略图。

    为什么不在 WebView 里直接画 `<video>`：`seek` 之后 `drawImage` 拿到的
    常常还是上一帧，成片就是「HUD 流畅、画面卡顿」（2026-11-30 折腾了三次）。
    视频帧交给原生解码器抽，浏览器只负责贴图和画 HUD，帧率天然对齐。

    返回给原生的字段：`html`（页面路径）、`dir`（帧目录）、`frames`/`fps`
    （抽多少帧、多少帧率）、`clip`（源文件、时长、旋转）。

    `offset` 是**时间轴校准**（秒）：手机和手表的钟常差几十秒，素材的拍摄时刻
    和轨迹对不上时，整条 HUD 会一起错位。正数表示「视频再往后挪」，等于把
    画面时间映射到更晚的轨迹位置。
    """
    from . import overlay as OV

    try:
        store = Store(DB)
        items = (clips_list() or {}).get("items") or []
        clip_item = None
        for it in items:
            if str(it.get("id") or "") == str(clip_id):
                clip_item = it
                break
        if clip_item is None:
            return {"ok": False, "error": "找不到这段素材（可能已被删除）"}
        path = str(clip_item.get("path") or "")
        if not path or not Path(path).is_file():
            return {"ok": False,
                    "error": "这段素材不在本机了（可能被清理过），重新导入一次"}
        # 没给活动就**按拍摄时间匹配**：素材时间落在哪次活动的时间窗里就用哪次。
        # 这是 App 端"选素材直接生成"的关键——用户在素材页不该再挑活动。
        if not str(activity_id or "").strip():
            activity_id = _activity_for_clip(store, clip_item) or ""
        row = store.get_activity(activity_id=str(activity_id or ""))
        if not row:
            return {"ok": False,
                    "error": "这段素材对不上任何活动（拍摄时间不在活动时段内），"
                             "先从活动页出一次图再试"}
        aid = str(row["activity_id"])
        data = OV.build(aid, str(clip_item.get("id") or ""), web=False)
        if data is None:
            return {"ok": False,
                    "error": "这次活动没有轨迹数据（室内跑 / 未抓明细 / 无 GPS）"}
        clip = data.get("clip") or {}
        src = str(clip.get("file") or "")
        dur = float(clip.get("dur") or 0)
        if dur <= 0.2:
            return {"ok": False, "error": "这段素材读不出时长，先在素材页重新探测"}
        try:
            fps = max(10, min(int(fps or 12), 30))
        except (TypeError, ValueError):
            fps = 12
        # HUD 数据是 1Hz，12fps 已经够（只有进度头逐帧动）。长素材再往上加帧是
        # 白烧时间：封顶 1800 帧（2.5 分钟 12fps），超了自动降帧。
        if dur * fps > 1800:
            fps = max(6, int(1800 / max(1.0, dur)))
        frames = max(1, int(round(dur * fps)))
        _sweep_motion_frames()
        run = "p" + secrets.token_hex(5)
        root = OUT / "_frames" / run
        (root / "v").mkdir(parents=True, exist_ok=True)
        # 原声：整段素材原样搬到成片开头。原生 `MotionEncoder` 通过
        # `motion_audio(run)` 读这份清单去解码混音（页面不参与）。
        try:
            (root / "_timeline.json").write_text(
                json.dumps([{"file": str(Path(path)), "a": 0.0,
                             "dur": round(dur, 3)}], ensure_ascii=False),
                encoding="utf-8")
        except OSError:
            pass
        html = OUT / ("panel-%s.html" % run)
        try:
            off = max(-600.0, min(600.0, float(offset or 0.0)))
        except (TypeError, ValueError):
            off = 0.0
        html.write_text(
            OV.page(aid, str(clip.get("id") or ""), export=True, total=frames,
                    fps=fps, frames_url=f"_frames/{run}/v/", offset=off),
            encoding="utf-8")
        return {
            "ok": True, "html": str(html), "run": run,
            "dir": str(root), "frames": frames, "fps": fps,
            "width": int(data.get("w") or 1080), "height": int(data.get("h") or 1920),
            "duration": round(dur, 2), "offset": round(off, 1),
            "name": str(row.get("name") or "跑步") + " · 视频面板",
            "clip": {
                "path": path, "file": src or Path(path).name,
                "dur": round(dur, 3),
                # 用户旋转（素材页「旋转 90°」累计值）：抽帧由原生按它把画面
                # 摆正。和 panel_plan 一样兜底读素材记录——以前只读 overlay
                # 的 clip（没带 rotate），恒为 0，旋转过的素材成片方向被还原。
                "rotate": int(clip.get("rotate") or clip_item.get("rotate") or 0) % 360,
                "w": int(clip.get("w") or clip_item.get("w") or 0),
                "h": int(clip.get("h") or clip_item.get("h") or 0),
            },
        }
    except Exception as e:      # noqa: BLE001 - 原生侧只认 ok/error
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def motion_html(activity_id: str, fps: int = 24, duration: int = 30,
                privacy: str = "none") -> dict:
    """生成回放视频用的动画 HTML 与收帧参数。

    手机上不跑 ffmpeg：App 把这个 HTML 加载到离屏 WebView
    （`?export=1&total=<frames>&fps=<fps>&run=<run>`），页面逐帧 POST 到
    `/__frame`，再由原生 `MediaCodec` 编码成 MP4。
    """
    from . import motion as M

    try:
        store = Store(DB)
        row = store.get_activity(activity_id=str(activity_id))
        if not row:
            return {"ok": False, "error": "库里没有这条活动，先同步一次"}
        aid = str(row["activity_id"])
        detail = store.get_detail(aid)
        if not detail:
            return {"ok": False, "need_login": True,
                    "error": "这条活动的明细还没缓存，先出一次图或同步一次"}
        # 老明细没有心率网格（`hrgrid` 是 2026-12-12 才加的）：走势图只能拿
        # 600 点抽稀序列凑，长活动就是 27 秒一格、全是台阶。这里顺手重抓一次
        # ——只在「第一次给这条活动出视频」时多一次请求，之后直接命中缓存。
        # 抓不到（离线 / 没登录）就继续用旧的，不阻断出片。
        if (not (detail.get("hrgrid") or {}).get("v")
                or not (detail.get("dgrid") or {}).get("v")):
            try:
                from . import activity as _ACT

                client = _client()
                fresh = _ACT.ensure(store, client, aid, force=True)
                if (fresh or {}).get("hrgrid"):
                    detail = fresh
            except Exception:      # noqa: BLE001 - 补数据失败不影响出片
                pass
        from . import privacy as PV

        mode = PV.normalize(privacy)
        detail = dict(detail)
        from .activity import detail_track as _detail_track
        track_trim, _ = PV.mask_track(_detail_track(detail), mode)
        if len(track_trim) < 2:
            return {"ok": False, "error": "按所选方式处理后，没有可用于回放的轨迹"}
        detail["track"] = track_trim
        # 轨迹被裁过，旧时间轴不能再用；缓存里也没有带时间的原始折线，
        # 所以统一按「累计里程」把 track 与 1Hz 序列对齐后现场合成一条。
        rt = _synth_route(detail)
        if not rt:
            return {"ok": False,
                    "error": "这次活动的轨迹点太少，做不了回放（室内跑或无 GPS）"}
        detail["route"] = rt
        try:
            fps = max(12, min(int(fps or 24), 30))
            dur = max(8, min(int(duration or 30), 60))
        except (TypeError, ValueError):
            fps, dur = 24, 30
        run = secrets.token_hex(6)
        # 超时/失败后用户会反复重试，每次都是新 run，旧帧目录（一版 720 帧
        # 几百 MB）却一直留在磁盘上。开新一轮时顺手清掉过期的，正在导出的
        # run 远没到这个年龄，不会被误删。
        _sweep_motion_frames()
        out = OUT / f"motion-{aid}.html"
        # 传 rt 进去：素材按这次活动的时间窗过滤，库里残留的旧素材
        # （上一次跑步加的）不会被贴到活动两端混进成片
        clips = _clips_for_motion(rt)
        pl: dict = {}
        # web=True：App 里的播放器走 http，必须把底图/照片/视频换成本源 URL，
        # 否则真机上绝对路径 404 → 页面 ready=false → 一帧都不推
        M.render(row, detail, None, out, duration=float(dur), clips=clips,
                 clip_cache=HOME / "data" / "motion_cache", web=True,
                 payload_out=pl)
        # 帧数必须按**真实总时长**算：巡航 30 秒 + 素材停留（视频自身时长、
        # 图片 3 秒/张）。以前按 30 秒算，素材一多尾巴就被截掉——最后几段
        # 视频干脆没出现在成片里，看起来就像「锚点错了」。
        total = float(pl.get("total") or dur)
        # 视频素材清单交给原生抽帧：WebView 里 `drawImage(<video>)` 会同步等
        # 解码，真机上一段 6 秒素材要 5 分钟，直接把导出拖到「5 分钟没有新帧」
        # 判死（提示「第 N 帧没送到」）。原生 MediaMetadataRetriever 快一两个
        # 数量级，页面只读抽好的 <img>。`ci` 与页面 payload 里的 clip.ci 一致。
        clip_list = [{"ci": (p["clip"].get("ci") if p["clip"].get("ci") is not None else -1),
                      "name": p["clip"].get("name") or "",
                      "file": p["clip"].get("local") or "",
                      "dur": float(p["clip"].get("dur") or 0),
                      "w": int(p["clip"].get("w") or 0),
                      "h": int(p["clip"].get("h") or 0),
                      "rotate": int(p["clip"].get("rotate") or 0) % 360}
                     for p in (pl.get("photos") or [])
                     if p.get("clip") and p["clip"].get("kind") != "image"]
        return {"ok": True, "html": str(out), "run": run,
                "frames": max(1, int(round(total * fps))), "fps": fps,
                "duration": round(total, 2), "play": dur,
                "width": 1080, "height": 1920, "clips": clip_list,
                "dir": str(OUT / "_frames" / run),
                "privacy": mode, "name": row.get("name") or "跑步回放",
                # 真机排查「底图缩放」用：App 会写进 Logcat
                "view": pl.get("view") or {}}
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


STILL_SEC = 3.0          # 图片素材在回放里停留多久


def _meta_val(it: dict, info: dict, key: str):
    """记录里存过就用存的，否则回落到现场探测。

    登记时从源文件读到的拍摄时间比成品的更可信（重封装会丢 creation_time），
    所以存下来的值优先。
    """
    v = it.get(key)
    return v if v is not None else info.get(key)


def _clips_for_motion(rt: dict | None = None,
                      pre_s: float = 24 * 3600, post_s: float = 24 * 3600) -> list[dict]:
    """素材（视频 / 图片）→ motion.build_payload 要的 shot 结构。

    必须带上 `t_utc`：`photo.match` 靠拍摄时间把素材挂到轨迹上。
    之前这里只给路径和时长，结果全部以「没有拍摄时间」被丢掉 ——
    表现就是「加了素材，回放里却什么都没有」。
    视频读 mvhd 的 creation_time，图片读 EXIF；都没有的留空，
    由 `motion` 那边均匀铺开，至少能出现在画面上。

    时长以**文件真实时长**为准，不信登记时记的那个值：
    登记时传的 dur 可能为 0（原生侧还没量出来），这里如果照用就退化成
    3 秒——用户加了一段 51 秒的视频，回放里只播 3 秒，等于被裁掉了。
    所以视频一律重新探文件，读不到才退回登记值。

    `rt` 是这次活动的路线（带 t0 与时序）。给了它就按**活动时间附近**过滤：
    素材登记在手机上是全局的，上一次跑步/上一次比赛加的素材还留在库里，
    不筛的话 `photo.match(clamp_ends=True)` 会把那些「时间离这次活动很远的」
    素材强行贴到活动两端塞进成片——上次比赛（11-03）的视频就混进了这次
    （11-08）的回放，看着像放错了片子。
    容差取 24 小时：差几小时的素材照旧保留（用户加的不许凭空消失），
    差好几天的才剔除。读不到拍摄时间的素材一律保留（无法判定归属）。
    """
    t0 = (rt or {}).get("t0")
    act_dur = 0.0                     # 活动时长；**别叫 dur**，下面循环里
    ts = (rt or {}).get("t") or []    # 会拿素材时长覆盖同名变量
    if ts:
        act_dur = float(ts[-1])
    out = []
    seen_path = set()
    for it in _clips_read():
        # 已被面板版顶替的原片不再进回放：同一时刻并排播两遍，看着像放重了
        if it.get("replaced_by"):
            continue
        p = Path(str(it.get("path") or ""))
        if not p.is_file():
            continue
        # 同一个文件被登记两次（用户重复选、或列表里残留）只留一次：
        # 否则回放里同一处并排两张一模一样的图，看着像 bug。
        _key = str(p.resolve()).lower()
        if _key in seen_path:
            continue
        seen_path.add(_key)
        info = _probe_material(p, name_hint=str(it.get("name") or ""))
        kind = it.get("kind") or info.get("kind") or "video"
        # 视频：文件真实时长优先；探不到才用登记值
        dur = float(info.get("dur") or 0) or float(it.get("dur") or 0)
        if dur <= 0:
            dur = STILL_SEC if kind == "image" else 3.0
        t_utc = _meta_val(it, info, "t_utc")
        if t0 and t_utc:
            rel = (float(t_utc) - float(t0)) / 1000.0
            if rel < -pre_s or rel > act_dur + post_s:
                # 时间明确不在这次活动里 → 跳过，别让它贴到活动两端
                continue
        out.append({
            "path": str(p),
            "name": it.get("name") or p.stem,
            "kind": kind,
            "dur": round(dur, 2),
            "w": int(it.get("w") or info.get("w") or 1080),
            "h": int(it.get("h") or info.get("h") or 1920),
            "orientation": int(info.get("orientation") or 1),
            "t_utc": t_utc,
            "t_source": str(it.get("t_source") or info.get("t_source") or ""),
            "lat": _meta_val(it, info, "lat"),
            "lon": _meta_val(it, info, "lon"),
            "codec": info.get("codec") or "",
            "bytes": info.get("bytes") or 0,
            # 显示旋转：无损剪辑不转码，方向只能在绘制/抽帧时兑现。
            # 0/90/180/270，只影响呈现，不影响锚定。
            "rotate": int(it.get("rotate") or 0) % 360,
        })
    # 交给回放前先按拍摄时间排好：下游 `photo.match` 也会排，但这里排一次
    # 能保证「就算某张时间缺失走了均布，也按真实先后铺，不会倒序」。
    out.sort(key=lambda c: (0, int(c["t_utc"])) if c.get("t_utc") else (1, 0))
    # 曾经在这里把「每张素材读到的拍摄时间」整串写进日志，排查时序那阵子
    # 很有用；问题定位完就撤掉了，否则每次生成都往诊断日志里灌一整行。
    return out


def _probe_material(p: Path, name_hint: str = "") -> dict:
    """按扩展名判类型再读元数据。读不出来也返回带 kind 的骨架，绝不抛异常——
    素材缺元数据只该「定位不准」，不该让整次回放失败。

    `name_hint` 是登记时的原始文件名：成品被改名成 `clip-…` 之后，
    相机名里的 `20261103_180036` 还能兜出拍摄时间。
    """
    ext = p.suffix.lower()
    if ext in (".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"):
        from . import photo as photo_mod
        try:
            j = photo_mod.read(p)
        except Exception as e:
            j = {"error": f"{type(e).__name__}: {e}"}
        # 图片也要有文件名兜底：微信转发 / 编辑过的图常被剥掉 EXIF，
        # 而 `IMG_20261114_174028` 这种相机命名还在。没有这一步，
        # 回放链路（`_clips_for_motion` → `_probe_material`）拿到的时间是空，
        # 素材会被当「没有拍摄时间」均布，顺序就按文件名/登记顺序乱排。
        t_utc = j.get("t_utc")
        t_src = j.get("t_source") or ""
        if not t_utc:
            for hint in (name_hint, p.name):
                got = _name_time_ms(hint)
                if got:
                    t_utc, t_src = got, "文件名"
                    break
        return {"kind": "image",
                "w": j.get("w"), "h": j.get("h"),
                "orientation": j.get("orientation") or 1,
                "t_utc": t_utc, "t_source": t_src,
                "t_why": "" if t_utc else (j.get("error") or "图片里没有 EXIF 拍摄时间"),
                "lat": j.get("lat"), "lon": j.get("lon"),
                "bytes": j.get("bytes") or 0, "dur": None}
    from . import clip as clip_mod
    try:
        v = clip_mod.probe(p, name_hint=name_hint)
    except Exception as e:
        # 以前这里静默吞掉异常，界面只显示「加入 xx」，用户完全无从判断
        # 是「文件没时间」还是「读崩了」。现在把原因带出去。
        v = {"t_why": f"读取失败：{type(e).__name__}: {e}"}
    return {"kind": "video",
            "w": v.get("w"), "h": v.get("h"), "orientation": 1,
            "t_utc": v.get("t_utc"), "t_source": v.get("t_source") or "",
            "t_why": v.get("t_why") or "",
            "lat": v.get("lat"), "lon": v.get("lon"), "dur": v.get("dur"),
            "codec": v.get("codec") or "", "bytes": v.get("bytes") or 0}


def motion_status(run: str) -> dict:
    """查收帧进度：原生拿它判断页面推到第几帧、有没有推完。"""
    run = str(run or "")
    if not _RUN_RE.fullmatch(run):
        return {"ok": False, "error": "run 不合法"}
    d = OUT / "_frames" / run
    if not d.is_dir():
        return {"ok": True, "frames": 0, "done": False, "dir": str(d)}
    diag = {}
    try:
        f = d / "_diag.json"
        if f.is_file():
            diag = json.loads(f.read_text(encoding="utf-8")) or {}
    except (OSError, ValueError):
        diag = {}
    return {"ok": True, "frames": len(list(d.glob("f_*.jpg"))),
            "done": (d / "_done.json").is_file(), "dir": str(d),
            "diag": diag}


def _audio_local(raw: str) -> Path | None:
    """时间轴里的素材标识 → 本机磁盘路径。

    页面给 WebView 用的是 `/data/media/xxx.mp4` 这种同源 URL（见 motion._web_url），
    MediaExtractor 打不开 URL；桌面导出的老页面则直接回传绝对路径。两种都认，
    但**只放行 data/ 下的素材目录**：时间轴是页面 POST 上来的，不能让一个
    JSON 就把任意文件交给解码器。
    """
    s = str(raw or "").strip()
    if not s:
        return None
    data = (HOME / "data").resolve()
    try:
        # 真机上素材的绝对路径是 /data/user/0/<包名>/files/data/media/...，
        # 开头也是 /data/！先按「确实存在的绝对路径」认，别把它当成同源 URL
        # 再拼一次家目录（那样拼出的文件不存在，原声会整段丢掉）。
        if Path(s).is_absolute() and Path(s).is_file():
            p = Path(s).resolve()
        elif s.startswith("/data/"):
            p = (data / s[len("/data/"):]).resolve()
        elif s.startswith("/media/"):
            p = (data / "media" / s[len("/media/"):]).resolve()
        elif s.startswith("/") or re.match(r"^[A-Za-z]:[\\/]", s):
            return None                    # 绝对路径但文件不在，不做二次解释
        else:
            return None
        p.relative_to(data)
        # 只允许素材与转码缓存，basemaps / garmin.db 一律不碰
        if p.parent.name not in ("media", "motion_cache"):
            return None
        if p.suffix.lower() not in (".mp4", ".mov", ".m4v"):
            return None
        return p if p.is_file() else None
    except (OSError, ValueError):
        return None


def motion_audio(run: str) -> dict:
    """给原生侧的混音清单：把 `/__timeline` 回传的素材窗口翻译成磁盘文件 + 起点。

    手机端的 `MotionEncoder` 没有 ffmpeg，靠 MediaCodec 自己解码原声；它需要知道
    每段素材的**本地文件**和在成片里的**起始秒**。页面只给 URL 和窗口位置，
    这里做 URL→路径的映射与白名单校验，顺便丢掉图片段（dur=0）、越界和丢文件的。

    返回 `items: [{file, at, dur}]`；空列表是正常情况（没加视频素材 / 导出失败），
    原生侧据此退回原来的无音轨编码。
    """
    run = str(run or "")
    if not _RUN_RE.fullmatch(run):
        return {"ok": False, "error": "run 不合法"}
    f = OUT / "_frames" / run / "_timeline.json"
    if not f.is_file():
        return {"ok": True, "items": [], "total": 0}
    try:
        rows = json.loads(f.read_text("utf-8"))
    except (OSError, ValueError) as e:
        return {"ok": False, "error": f"时间轴读不出来：{e}"}
    items: list[dict] = []
    for w in rows if isinstance(rows, list) else []:
        if not isinstance(w, dict):
            continue
        try:
            dur = float(w.get("dur") or 0)
        except (TypeError, ValueError):
            continue
        if dur <= 0:
            continue                     # 图片素材没有音轨
        p = _audio_local(str(w.get("file") or w.get("src") or ""))
        if p is None:
            continue
        try:
            at = max(0.0, float(w.get("a") or 0) + float(w.get("lead") or 0))
        except (TypeError, ValueError):
            at = 0.0
        items.append({"file": str(p), "at": round(at, 3), "dur": round(dur, 3)})
    items.sort(key=lambda x: x["at"])
    return {"ok": True, "items": items, "total": len(items)}


def _sweep_motion_frames(max_age_h: float = 24) -> int:
    """清掉上次导出（尤其是超时重试）留下的过期帧目录，返回删掉的个数。

    只认 `output/_frames/<合法 run>` 且最后写入超过 `max_age_h` 小时的目录；
    别的目录、别的命名一律不碰。24 小时的门槛远长于一次正常导出，就算
    慢机器跑满一两个小时，重试也不会把正在收帧的目录删掉。
    """
    root = OUT / "_frames"
    if not root.is_dir():
        return 0
    cutoff = time.time() - max_age_h * 3600
    n = 0
    for d in root.iterdir():
        try:
            if not d.is_dir() or not _RUN_RE.fullmatch(d.name):
                continue
            if d.stat().st_mtime > cutoff:
                continue
            shutil.rmtree(d, ignore_errors=True)
            if not d.exists():
                n += 1
        except OSError:
            continue
    return n


def motion_cleanup(run: str) -> dict:
    """出片后清掉帧序列（几百张 JPEG 很占地方）。"""
    run = str(run or "")
    if not _RUN_RE.fullmatch(run):
        return {"ok": False, "error": "run 不合法"}
    shutil.rmtree(OUT / "_frames" / run, ignore_errors=True)
    return {"ok": True}


def clips_list() -> dict:
    """素材清单。顺便把拍摄时间/真实时长探出来，界面上要显示给用户看。

    文件可能被外部删掉（清缓存、换机），所以每条都带 `exists`，
    界面据此标「文件已丢失」而不是让人对着一条点不动的记录发呆。
    """
    MEDIA.mkdir(parents=True, exist_ok=True)
    items = _clips_read()
    # 老素材没有 id：先补齐，列表勾选、批量删除全靠它
    missing_id = False
    for it in items:
        if not str(it.get("id") or "").strip():
            it["id"] = _clip_id(it)
            missing_id = True
    repairs: dict[str, tuple] = {}
    for it in items:
        p = Path(str(it.get("path") or ""))
        it["kind"] = it.get("kind") or _kind_of(p)
        it["exists"] = p.is_file()
        if not it["exists"]:
            it["t_why"] = "文件已丢失"
            continue
        info = _probe_material(p, name_hint=str(it.get("name") or ""))
        native = _norm_taken_ms(it.get("t_native"))
        had = bool(it.get("t_utc"))
        # 老版本登记时探不到时间。现在能从 udta / 原始文件名 / 原生兜底
        # 补回来的直接落盘，免得界面一直显示「加入」、回放一直按数量均分。
        typed = info.get("t_utc")
        named = 0 if (typed or native) else _name_time_ms(
            it.get("name") or p.name)
        found = typed or native or named
        if not had and found:
            if typed:
                src = info.get("t_source") or "成品文件"
            elif native:
                src = "相册/视频日期标签"
            else:
                src = "文件名"
            it["t_utc"], it["t_source"] = found, src
            repairs[str(it.get("id") or it.get("path") or "")] = (found, src)
        it["t_utc"] = _meta_val(it, info, "t_utc") or native or named or None
        it["t_source"] = it.get("t_source") or info.get("t_source") \
            or ("相册/视频日期标签" if native else "")
        it["t_why"] = "" if it.get("t_utc") else (info.get("t_why") or "读不到拍摄时间")
        it["w"] = it.get("w") or info.get("w") or 0
        it["h"] = it.get("h") or info.get("h") or 0
        # 视频用文件的真实时长：登记时传的是剪辑结果，可能和时间轴差几十毫秒
        if info.get("dur"):
            it["dur"] = round(float(info["dur"]), 2)
    if repairs or missing_id:
        # 只把补到的字段写回原始记录，别把 exists/t_why 这些临时字段落盘
        raw = _clips_read()
        for x in raw:
            x["id"] = _clip_id(x)
            got = repairs.get(str(x.get("id") or ""))
            if got and not x.get("t_utc"):
                x["t_utc"], x["t_source"] = got
        _clips_write(raw)
    # 按拍摄时间升序：回放也是按这个时间插入的，列表跟它一致，才不会出现
    # 「下午拍的排在早上那条前面」。没有时间的按登记顺序排在后面（sort 稳定）。
    items.sort(key=lambda x: (0, int(x["t_utc"])) if x.get("t_utc") else (1, 0))
    return {"ok": True, "items": items, "dir": str(MEDIA)}


# 相机/相册导出的文件名几乎都带拍摄时刻：`IMG_20261114_174028`、
# `VID_20261103_180036`、`PXL_20261114_174028123`。微信转发、编辑过的照片
# 常被剥掉 EXIF，这是最后一道能拿到**真实**拍摄时间的来源——比按数量均布
# 准得多，也不会出现「下午 5 点那张排在早上 10 点前面」。
_NAME_STAMP_RE = re.compile(
    r"(20\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])[_\-\sT]?"
    r"([01]\d|2[0-3])([0-5]\d)([0-5]\d)")


def _name_time_ms(name: str) -> int:
    """从文件名里的 `20261114_174028` 抠拍摄时间（本地时区 → UTC 毫秒）。

    抠不出来或不像日期就返回 0，绝不猜。文件名记的是**本地时间**，
    与 EXIF 的本地时间口径一致，所以同样按本地时区换算。
    """
    m = _NAME_STAMP_RE.search(str(name or ""))
    if not m:
        return 0
    try:
        t = dt.datetime(*(int(x) for x in m.groups()))
    except ValueError:
        return 0
    return int(t.timestamp() * 1000)


def _norm_taken_ms(v) -> int:
    """原生侧传来的拍摄时间统一成 UTC 毫秒。

    各 ROM 的 `DATE_TAKEN` 有给毫秒的、也有给秒的；`MediaMetadataRetriever`
    解析出来也是毫秒。范围外的（0、1970、加进来时的系统时间被误传）一律
    丢掉——把「加入时间」当拍摄时间会直接把素材锚到错误的轨迹位置。
    """
    try:
        n = int(float(v or 0))
    except (TypeError, ValueError):
        return 0
    if 1_000_000_000 <= n < 100_000_000_000:
        n *= 1000
    if not (946_684_800_000 <= n < 4_102_444_800_000):   # 2000-01-01 ~ 2100-01-01
        return 0
    return n


def _kind_of(p: Path) -> str:
    return "image" if p.suffix.lower() in (
        ".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif") else "video"


def clips_reprobe(clip_id: str) -> dict:
    """素材列表里的「重新读取时间」：成品、原始文件名、原生兜底时间再探一遍。

    以前这个按钮只是把列表重刷一次，成品被改名成 `clip-…`、又没写回时间时，
    点多少次都一样。现在会重新探测、把补到的时间写回成品的 mvhd 并落盘。
    """
    items = _clips_read()
    for it in items:
        if str(it.get("id") or "") != str(clip_id):
            continue
        p = Path(str(it.get("path") or ""))
        if not p.is_file():
            return {"ok": False, "error": "文件已丢失，删掉重新添加一次"}
        info = _probe_material(p, name_hint=str(it.get("name") or ""))
        native = _norm_taken_ms(it.get("t_native"))
        t = (info.get("t_utc") or it.get("t_utc") or native
             or _name_time_ms(it.get("name") or p.name))
        if not t:
            why = info.get("t_why") or "文件里没有拍摄时间，剪辑前的源文件也没留下"
            it["t_why"] = why
            _clips_write(items)
            return {"ok": True, "t_utc": 0,
                    "error": "还是读不到：" + why + "。请删掉这条，重新从相册添加一次"}
        it["t_utc"] = int(t)
        it["t_source"] = (info.get("t_source") or it.get("t_source")
                          or "相册/剪辑前")
        it["t_why"] = ""
        if (it.get("kind") or _kind_of(p)) == "video":
            from . import clip as clip_mod
            clip_mod.stamp_creation(p, int(t))
        _clips_write(items)
        return {"ok": True, "t_utc": int(t), "t_source": it["t_source"]}
    return {"ok": False, "error": "没有这段素材"}


# 网页版能收的素材扩展名。`/app/data/` 的读取白名单只认这几个
# （见 `webapp._app_data` 的正则），多一个 HEIC 进来就是「上传成功、
# 缩略图 404、回放黑卡」，不如在入口就拒绝并说清楚怎么办。
CLIP_UPLOAD_EXT = {".jpg", ".jpeg", ".png", ".webp", ".mp4", ".m4v", ".mov"}


def _ascii_stem(name: str, n: int = 24) -> str:
    """落盘用的 ASCII 文件名主体（`/app/data/media/<name>` 只认这些字符）。"""
    stem = Path(str(name or "")).stem
    got = re.sub(r"[^A-Za-z0-9._-]+", "-", stem).strip("-._")
    return got[:n] or "clip"


def clips_upload(tmp: str, name: str = "", taken_ms: float = 0) -> dict:
    """网页版上传一段素材：字节先到 `tmp/`，这里搬进 `data/media/` 再登记。

    App 那条是「相册选完 → 原生拷进 data/media → clips_add」；网页版没有
    原生，上传的字节只能先落到服务器。除了这一步落盘，后面全是同一套代码
    （探拍摄时间、挂到轨迹、回放插播），所以两端看到的效果一致。

    文件名必须 ASCII 化：`/app/data/media/<name>` 的白名单是
    `[A-Za-z0-9._-]{1,80}`，中文名会让「上传成功、缩略图 404」。原始名
    （可能带 `IMG_20261114_174028` 这种时间戳）另存在 `name` 里，
    `clips_add` 还要靠它抠拍摄时间。

    `taken_ms` 是浏览器的 `File.lastModified`：EXIF / mvhd 都被剥掉时
    （微信转发、截图、网页下载的图）这是最后一个「大致正确」的锚点。
    """
    src = Path(str(tmp or ""))

    def _bail(msg: str) -> dict:
        """失败就别把上传的临时文件留在 `tmp/` 里。

        网页版一次最多传 160 MB，「拒收但留一份副本」等于每个失败的上传都
        白占一块磁盘。`mediaclean` 两小时后会兜底扫掉，但没必要等它。
        """
        try:
            src.unlink()
        except OSError:
            pass
        return {"ok": False, "error": msg}

    try:
        size = src.stat().st_size
    except OSError as e:
        return {"ok": False, "error": f"没收到文件：{e}"}
    if not src.is_file() or size <= 0:
        return _bail("没收到文件")
    real_name = (str(name or "").strip() or src.name)[:120]
    ext = Path(real_name).suffix.lower()
    if ext not in CLIP_UPLOAD_EXT:
        if ext in (".heic", ".heif"):
            return _bail("iPhone 的 HEIC 照片浏览器里显示不了：在「设置 → "
                         "相机 → 格式」里选「兼容性最佳」，或者截图后再传")
        return _bail(f"不支持的格式 {ext or '（没有扩展名）'}："
                     "只收 JPG / PNG / WEBP / MP4 / MOV")
    try:
        h = hashlib.md5()
        with src.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        digest = h.hexdigest()[:10]
    except OSError as e:
        return _bail(f"读不到上传的文件：{e}")
    MEDIA.mkdir(parents=True, exist_ok=True)
    dst = MEDIA / f"{_ascii_stem(real_name)}-{digest}{ext}"
    # 同一份文件重复上传（多选时手滑选了两遍）：回「已经有了」。
    # 不这么做的话，同一条轨迹位置上会并排两张一模一样的图。
    for it in _clips_read():
        if Path(str(it.get("path") or "")).name == dst.name:
            # 重复上传：临时文件要自己清掉。这里提前 return，走不到下面的
            # `shutil.move`，不清的话上传目录里会一直留着这份副本。
            try:
                src.unlink()
            except OSError:
                pass
            return {"ok": True, "dup": True, "id": _clip_id(it),
                    "name": it.get("name") or real_name,
                    "kind": it.get("kind") or _kind_of(dst),
                    "t_utc": it.get("t_utc"),
                    "t_source": it.get("t_source") or "",
                    "warn": "", "items": _clips_read()}
    try:
        if dst.exists():
            dst.unlink()
        shutil.move(str(src), str(dst))
    except OSError as e:
        return _bail(f"保存失败：{e}")
    kind = _kind_of(dst)
    out = clips_add(str(dst), name=real_name, kind=kind, taken_ms=taken_ms,
                    web=True)
    if not out.get("ok"):
        try:
            dst.unlink()          # 登记失败就别在磁盘上留孤儿
        except OSError:
            pass
        return out
    info = _probe_material(dst, name_hint=real_name)
    codec = str(info.get("codec") or "").lower()
    warn = ""
    tc = ""
    if kind == "video":
        # 手机拍的多半是 4K HEVC + moov 在末尾：浏览器要下完整个文件才出第一帧，
        # 部分安卓内核还解不了。转成 1080p H.264 + faststart 之后秒开、全网可播。
        from . import transcode as TC

        if TC.available() and TC.needs(dst):
            # `detach=True` 是必须的：`clips_upload` 在网页版是跑在
            # `api_worker.py` 短命子进程里的，线程活不过这个请求（见
            # `transcode.submit` 的说明）。
            if TC.submit(dst, detach=True):
                tc = "doing"
                warn = "正在转成 1080p H.264（4K 大视频要 1–3 分钟），转完刷新就能看"
        elif codec and codec != "avc1":
            warn = (f"这段视频是 {codec} 编码，Chrome 里放不出来；"
                    "iPhone 上用 Safari 打开，或先在相册里导出成 H.264")
    item = {}
    for it in out.get("items") or []:
        if str(it.get("id") or "") == str(out.get("id") or ""):
            item = it
            break
    return {"ok": True, "id": out.get("id"), "name": real_name, "kind": kind,
            "bytes": size, "codec": codec, "warn": warn, "tc": tc,
            "t_utc": out.get("t_utc"), "t_source": out.get("t_source") or "",
            "dur": item.get("dur") or 0, "w": item.get("w") or 0,
            "h": item.get("h") or 0, "items": out.get("items") or []}


def clips_add(path: str, name: str = "", dur: float = 0,
              w: int = 0, h: int = 0, kind: str = "",
              probe_from: str = "", taken_ms: float = 0,
              rotate: int = 0, keep_src: str = "",
              web: bool = False, t_utc_ms: float = 0,
              derived: str = "", hud: bool = False) -> dict:
    """登记一段素材。视频的剪辑由原生侧用 MediaExtractor/Muxer 无损完成，
    图片直接拷进来即可；这里只记录结果（文件应落在 `data/media/` 下）。

    `probe_from` 是**剪辑前的源文件**：视频一旦被 MediaMuxer 重封装，
    `mvhd.creation_time` 就没了（实测转码/重封装后的 mp4 一律读不到），
    只探成品会永远拿不到拍摄时间，回放里就只能按数量均匀铺开、位置不准。

    `taken_ms` 是原生侧从**相册/视频解码器**读到的拍摄时间。真机上「相册里
    明明显示拍摄时间、App 里却是无拍摄时间」多半就是这个：时间只存在于
    MediaStore 的 DATE_TAKEN 或 MediaMetadataRetriever 的日期标签里，
    拷进 cache 的 mp4、以及裁出来的成品都不带它。所以必须在一开始就取出来。

    `rotate` 是显示旋转（0/90/180/270）。无损剪辑不能真的转码旋转，所以
    记在素材上，回放绘制和原生抽帧时再转 —— 竖拍视频才不会在卡片里被压成横屏。

    `keep_src` 是**保留下来**的原始文件（不是临时 cache）：再次剪辑要回到
    未裁的原片，否则只能在已经裁过的成品上二次裁，首段永远找不回来。

    `t_utc_ms` 是**显式指定**的拍摄时间（毫秒），优先级最高。面板成片用它
    继承原素材的拍摄时刻：叠加 HUD 时画面时间轴没变，所以它仍然是那一刻拍的，
    回放按 `t_utc` 对齐才能把它放回原位（见 `panel_commit`）。

    `derived` / `hud` 标记「这条是由哪段素材派生出来的面板成片」。

    `web=True` 标记「网页上传的副本」，只在这种情况下才写 `web_ts`。
    服务端按它决定谁可以到期删（见 `server/mediaclean.py`，默认 8 小时）；
    App 从相册导入的素材没有这个标记，永远不删——那是用户自己的东西。
    """
    p = Path(str(path or ""))
    if not p.is_file():
        return {"ok": False, "error": "素材文件不存在"}
    items = _clips_read()
    cid = f"c{secrets.token_hex(4)}"
    k = kind or _kind_of(p)
    if k == "image" and dur <= 0:
        dur = STILL_SEC
    # 源文件优先：它才带得住拍摄时间。name 是原始文件名，
    # 即使源片自己没写 creation_time，也能从 VID_20261103_180036 兜出来。
    src = Path(str(probe_from)) if probe_from else p
    meta = _probe_material(src, name_hint=str(name)) if src.is_file() else {}
    fallback = _probe_material(p, name_hint=str(name))
    # 时长也以文件为准：原生侧传的 dur 可能是剪辑结果的估算值，
    # 有真实时长就别用它——登记 0 更糟（后面会退化成 3 秒）。
    if k == "video":
        dur = float(fallback.get("dur") or meta.get("dur") or 0) or float(dur or 0)
    native = _norm_taken_ms(taken_ms)
    # 显式给的时间最可信（面板成片继承原素材的拍摄时刻）
    forced = _norm_taken_ms(t_utc_ms)
    t_utc = forced or meta.get("t_utc") or fallback.get("t_utc") or native or None
    if forced:
        t_src = "继承原素材"
    elif meta.get("t_utc"):
        t_src = meta.get("t_source") or "剪辑前源文件"
    elif fallback.get("t_utc"):
        t_src = fallback.get("t_source") or "成品文件"
    elif native:
        t_src = "相册/视频日期标签"
    else:
        # 最后一道：文件名里的拍摄时刻。微信转发 / 编辑过的照片 EXIF 常被剥掉，
        # 但 `IMG_20261114_174028` 这种相机命名还在 —— 有真实时间就不用均布。
        t_utc = _name_time_ms(name or p.name) or None
        t_src = "文件名" if t_utc else ""
    t_why = "" if t_utc else (meta.get("t_why") or fallback.get("t_why") or "读不到拍摄时间")
    # 把时间写回成品的 mvhd：以后就算 clips.json 丢了，也还能从文件本身读回来。
    if t_utc and k == "video":
        from . import clip as clip_mod
        clip_mod.stamp_creation(p, int(t_utc))
    try:
        rot = int(rotate or 0) % 360
    except (TypeError, ValueError):
        rot = 0
    if rot not in (0, 90, 180, 270):
        rot = 0
    items.append({
        "id": cid, "path": str(p), "name": (name or p.stem)[:60],
        "kind": k,
        "dur": round(float(dur or 0), 2), "w": int(w or 0), "h": int(h or 0),
        "t_utc": t_utc, "t_source": t_src, "t_why": t_why,
        # 原生兜底时间存下来：以后「重新读取时间」、clips.json 被重写都还在
        "t_native": native or None,
        "lat": meta.get("lat") if meta.get("lat") is not None else fallback.get("lat"),
        "lon": meta.get("lon") if meta.get("lon") is not None else fallback.get("lon"),
        "added_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        # 显示旋转：无损剪辑不转码，方向只能在绘制端兑现
        "rotate": rot,
        # 原始文件（再次剪辑用）。为空表示这条是旧记录或图片，不能再改起点
        "src": str(Path(keep_src)) if keep_src else "",
        # 网页上传的副本：带上登记时刻，服务端据此到期清理（`mediaclean`）。
        # 不写这两个字段的老记录、以及 App 相册导入的素材都不受影响。
        "web": bool(web),
        "web_ts": int(time.time()) if web else 0,
        # 面板成片：记下它是从哪段素材派生的，以及「原片已被它顶替」
        "derived": str(derived or ""),
        "hud": bool(hud),
    })
    _clips_write(items)
    return {"ok": True, "id": cid, "t_utc": t_utc, "t_source": t_src,
            "items": items}


def clips_remove(clip_id: str) -> dict:
    r = clips_remove_many([clip_id])
    if not r.get("ok"):
        return {"ok": False, "error": "没有这段素材"}
    return {"ok": True, "items": r.get("items") or []}


def _id_list(v) -> list:
    """把批量接口的 id 参数归一成字符串列表。

    App 端 `apiCall` 用 `JSONArray.put(...)` 打包参数，而 Android 的
    `JSONArray.put(Object)` 对 Kotlin `List` **不做展开**，`toString()` 会把
    整个列表变成一个字符串（`"[c12ab, c34cd]"`）。以前直接
    `{str(x) for x in ids}` 是在逐字符遍历，一条都匹配不上 —— 表现就是
    「勾了几个素材、点删除什么也没发生（或提示不在列表里）」。

    这里兼容三种形态：JSON 数组字符串、逗号/空白分隔的字符串、嵌套列表。
    """
    if v is None:
        return []
    if isinstance(v, str):
        s = v.strip()
        if not s:
            return []
        if s[0] in "[{":
            try:
                got = json.loads(s)
            except Exception:
                got = None
            if isinstance(got, (list, tuple, set)):
                return _id_list(list(got))
            if isinstance(got, str):
                return _id_list(got)
            s = s.strip("[]{}()")
        parts = (t.strip().strip("\"'") for t in re.split(r"[,;\s]+", s))
        return [p for p in parts if p]
    if isinstance(v, (list, tuple, set)):
        out = []
        for x in v:
            out.extend(_id_list(x))
        return out
    return [str(v)]


def clips_remove_many(ids: list) -> dict:
    """一次删多条：写一次盘、删一批文件。

    批量删除时逐条调 `clips_remove` 会写 N 次 clips.json，几十条就明显卡；
    而且要删的文件里还有「保留的原始片」，不一起删会一直占着几百 MB。
    """
    want = set(_id_list(ids))
    if not want:
        return {"ok": False, "error": "没有选中素材"}
    items = _clips_read()
    keep, gone = [], []
    for it in items:
        cid = _clip_id(it)
        if cid and cid in want:
            it["id"] = cid          # 老素材补上，写回后就固定了
            gone.append(it)
        else:
            keep.append(it)
    if not gone:
        return {"ok": False, "error": "选中的素材已经不在列表里"}

    # 先删文件、再决定谁从列表里消失：以前是「先写 JSON 再删文件，删失败
    # 直接 pass」，结果素材从列表里没了、磁盘上还在，用户以为删干净了。
    removed, failed = [], []
    for it in gone:
        bad = []
        for key in ("path", "src"):
            raw = str(it.get(key) or "").strip()
            if not raw:
                continue
            fp = Path(raw)
            try:
                if fp.is_file():
                    fp.unlink()
            except OSError as e:
                bad.append(f"{key}: {e.strerror or e}")
                continue
            if fp.exists():
                bad.append(f"{key}: 文件仍存在（被占用？）")
        if bad:
            failed.append({"id": str(it.get("id") or ""),
                           "name": str(it.get("name") or ""),
                           "error": "；".join(bad)})
        else:
            removed.append(it)

    # 删不掉的留在列表里，用户还能重试；不要让它「消失但没删」
    fail_ids = {f["id"] for f in failed}
    survivors = keep + [it for it in gone if str(it.get("id") or "") in fail_ids]
    _clips_write(survivors)
    return {"ok": not failed,
            "removed": len(removed), "failed": failed,
            "error": (f"{len(failed)} 个文件删不掉（仍在列表里）" if failed else ""),
            "items": survivors}


def clips_update(clip_id: str, dur: float = 0, w: int = 0, h: int = 0,
                 rotate: int = -1, name: str = "") -> dict:
    """再次剪辑 / 手动旋转后回写记录（成品文件已由原生侧替换好）。

    `rotate=-1` 表示这次不动旋转，避免只想改时长时把方向写回 0。
    """
    items = _clips_read()
    hit = None
    for it in items:
        if str(it.get("id") or "") == str(clip_id):
            hit = it
            break
    if hit is None:
        return {"ok": False, "error": "没有这段素材"}
    if dur > 0:
        hit["dur"] = round(float(dur), 2)
    if w > 0:
        hit["w"] = int(w)
    if h > 0:
        hit["h"] = int(h)
    if name:
        hit["name"] = str(name)[:60]
    if rotate is not None and int(rotate) >= 0:
        try:
            rot = int(rotate) % 360
        except (TypeError, ValueError):
            rot = 0
        hit["rotate"] = rot if rot in (0, 90, 180, 270) else 0
    _clips_write(items)
    return {"ok": True, "item": hit, "items": items}


# ---------------------------------------------------------------- 数据搬迁
# 换手机 / 重装 App 时把历史带走。App 是 allowBackup=false，不导出就等于清零。
#
# 只搬「自己练出来的东西」：日汇总、活动、明细、体成分、成绩、教练点评，
# 再带上计划快照、手工补录、饮食与素材清单。
# **账号凭据一律不进包**（session.json / coros_auth.json / mi_auth.json / amap.json）：
# 那些是登录态，换机应该重新登录，复制过去只会让两台设备抢同一个会话。

BUNDLE_KIND = "runnercoach-data"
BUNDLE_VER = 1
BUNDLE_EXTRAS = ("plan.json", "manual.json", "meals.json", "clips.json",
                 "sports.json", "ai_chat.json", "posture.json",
                 # 首页模块顺序/显隐属于「换手机也想要」的设置
                 "home_layout.json",
                 # 焦点首页的固定偏好（换一个只对当天情境生效，不必带）
                 "home_focus.json",
                 # 皮肤选择也是界面偏好，换机跟着走
                 "theme.json")
BUNDLE_TABLES = ("daily", "activities", "activity_detail", "body",
                 "race_results", "coach_notes")

_BUNDLE_README = """RunnerCoach 数据包
==================

这个包里是你的训练与健康数据，用来换手机或重装后恢复。

包含：
  garmin.db      日汇总、活动、活动明细、体成分、赛事成绩、教练点评
  extras/        计划快照、手工补录、饮食记录、素材清单、AI 对话与姿态评估记录（有就带）
  events/        赛事档案（报名信息、赛道分段、换装与补给，换机别丢）
  manifest.json  导出时间、版本与各表条数

不包含（故意的）：
  * 任何账号凭据与会话（换机后在新设备上重新登录即可）
  * 照片与视频原文件（相册里还有原件，导入后重新添加素材即可）
  * 高德底图 Key

怎么导入：
  App 里：我的 → 本地数据 → 导入数据，选这个 zip。
  命令行：run.bat import <这个文件.zip>

导入会用包里的库**覆盖**当前数据，覆盖前自动备份一份 garmin.db.bak-时间戳。
"""


def _db_stats(path: Path) -> dict:
    """各表条数。导出时给人看，导入后用来核对是否一致。"""
    out: dict = {}
    try:
        conn = sqlite3.connect(str(path))
    except sqlite3.Error as e:
        return {"error": str(e)}
    try:
        for t in BUNDLE_TABLES:
            try:
                out[t] = conn.execute(f"select count(*) from {t}").fetchone()[0]
            except sqlite3.Error:
                out[t] = -1
    finally:
        conn.close()
    return out


def db_export() -> dict:
    """把本地库打成一个 zip，返回路径给系统分享。"""
    if not DB.is_file():
        return {"ok": False, "error": "还没有本地数据，先同步一次"}
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M")
    # 每次现算：OUT 会被测试/调用方替换，模块级常量会指向老路径
    out = OUT / "exports" / f"RunnerCoach-data-{stamp}.zip"
    tmp = out.with_suffix(".db.part")
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        # 用 sqlite 的 backup API 复制，避免直接抄一个正在写的库
        src = sqlite3.connect(str(DB))
        try:
            dst = sqlite3.connect(str(tmp))
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
        counts = _db_stats(tmp)
        extras = [n for n in BUNDLE_EXTRAS if (HOME / "data" / n).is_file()]
        from . import sports
        sport_cfg = sports.config()
        sport_values = {"preferred_sport": sports.preferred()}
        for key in ("run", "bike"):
            p = sports.profile(key, sport_cfg)
            for field in ("max_hr", "lthr", "ftp_w"):
                sport_values[f"{key}_{field}"] = p.get(field) or ""
            sport_values[f"{key}_hr_zone_names"] = ','.join(p.get("hr_zone_names") or [])
        sport_values["bike_workout"] = sports.profile("bike", sport_cfg).get("workout", "endurance")
        if "sports.json" not in extras:
            extras.append("sports.json")
        # 赛事档案（data/events/<slug>/...）也是用户自己攒的数据：换机/恢复到新
        # 设备必须跟着走。2026-12-28 踩过：手机上没这份档案，年报赛事清单就少了
        # 「秦岭山地马拉松」，只剩能从活动名推断的那几场。
        ev_files: list[tuple[str, Path]] = []
        ev_root = HOME / "data" / "events"
        if ev_root.is_dir():
            for fp in sorted(ev_root.rglob("*")):
                if not fp.is_file():
                    continue
                try:
                    rel = fp.relative_to(ev_root).as_posix()
                except ValueError:
                    continue
                if any(part.startswith(".") for part in rel.split("/")):
                    continue
                ev_files.append((rel, fp))
        ev_slugs = sorted({rel.split("/")[0] for rel, _ in ev_files if "/" in rel})
        manifest = {
            "kind": BUNDLE_KIND,
            "bundle": BUNDLE_VER,
            "app": __version__,
            "exported_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "counts": counts,
            "extras": extras,
            "events": ev_slugs,
        }
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            z.writestr("manifest.json",
                       json.dumps(manifest, ensure_ascii=False, indent=1) + "\n")
            z.write(tmp, "garmin.db")
            for n in extras:
                if n == "sports.json":
                    z.writestr("extras/sports.json", json.dumps(sport_values, ensure_ascii=False))
                else:
                    z.write(HOME / "data" / n, f"extras/{n}")
            for rel, fp in ev_files:
                z.write(fp, f"events/{rel}")
            z.writestr("README.txt", _BUNDLE_README)
    except (OSError, sqlite3.Error, zipfile.BadZipFile) as e:
        return {"ok": False, "error": f"导出失败：{type(e).__name__}: {e}"}
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    return {"ok": True, "path": str(out), "name": out.name,
            "size": out.stat().st_size, "counts": counts, "extras": extras,
            "events": len(ev_slugs),
            # 明确列出「没带什么」：换机后这些要重做，界面直接照这个渲染，
            # 别让用户以为导入完就万事大吉。
            "excluded": ["佳明 / 高驰 / 小米的账号与会话", "高德底图 Key",
                         "照片与视频原文件"]}


def _restore_events(z: zipfile.ZipFile, names: set[str]) -> int:
    """把包里的 `events/<slug>/...` 写回 data/events（不删除现有档案）。

    只接受落在 data/events 内的相对路径（拒绝 .. / 绝对路径）；返回恢复出的
    赛事场数（按含 event.json 的 slug 计）。
    """
    root = (HOME / "data" / "events").resolve()
    slugs: set[str] = set()
    for name in sorted(names):
        if not name.startswith("events/") or name.endswith("/"):
            continue
        rel = name[len("events/"):]
        parts = [x for x in rel.split("/") if x]
        if len(parts) < 2 or any(x in (".", "..") or x.startswith(".") for x in parts):
            continue
        target = root.joinpath(*parts).resolve()
        try:
            target.relative_to(root)
        except ValueError:
            continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(z.read(name))
            if parts[-1] == "event.json":
                slugs.add(parts[0])
        except (OSError, KeyError, ValueError):
            continue
    return len(slugs)


def db_import(zip_path: str = "") -> dict:
    """用数据包覆盖本地库。覆盖前一定先备份，失败也能退回去。

    也接受**只含赛事档案**的包（`events/...` + manifest，没有 garmin.db）：
    这种包只追加/更新赛事档案，不动训练库 —— 给「换机时赛事档案漏带」留的
    补丁入口（2026-12-28：手机上缺秦岭 43K，年报就少一场）。
    """
    p = Path(str(zip_path or "")).expanduser()
    if not p.is_file():
        return {"ok": False, "error": "找不到这个文件"}
    try:
        z = zipfile.ZipFile(p)
    except (zipfile.BadZipFile, OSError):
        return {"ok": False, "error": "不是有效的 zip 文件"}
    with z:
        names = set(z.namelist())
        has_db = "garmin.db" in names
        has_events = any(n.startswith("events/") and not n.endswith("/") for n in names)
        if "manifest.json" not in names or (not has_db and not has_events):
            return {"ok": False, "error": "包不完整：缺 garmin.db 或赛事档案"}
        try:
            man = json.loads(z.read("manifest.json").decode("utf-8"))
        except (KeyError, ValueError):
            return {"ok": False, "error": "manifest.json 读不出来"}
        if man.get("kind") != BUNDLE_KIND:
            return {"ok": False, "error": "这不是 RunnerCoach 的数据包"}
        try:
            newer = int(man.get("bundle") or 0) > BUNDLE_VER
        except (TypeError, ValueError):
            newer = False
        if newer:
            return {"ok": False,
                    "error": "这个包版本更高，先升级 App 再导入"}

        backup = ""
        restored = []
        if has_db:
            tmp = HOME / "data" / ".import.part"
            try:
                tmp.write_bytes(z.read("garmin.db"))
            except (KeyError, OSError) as e:
                return {"ok": False, "error": f"解包失败：{type(e).__name__}"}

            try:
                if DB.is_file():
                    bp = DB.with_name(f"garmin.db.bak-{dt.datetime.now():%Y%m%d-%H%M%S}")
                    shutil.copy2(DB, bp)
                    backup = str(bp)
                src = sqlite3.connect(str(tmp))
                try:
                    dst = sqlite3.connect(str(DB))
                    try:
                        src.backup(dst)
                    finally:
                        dst.close()
                finally:
                    src.close()
            except (OSError, sqlite3.Error) as e:
                return {"ok": False, "error": f"写库失败：{type(e).__name__}: {e}"}
            finally:
                try:
                    tmp.unlink()
                except OSError:
                    pass

            for n in BUNDLE_EXTRAS:
                key = f"extras/{n}"
                if key in names:
                    try:
                        if n == "sports.json":
                            from .sports import save_settings
                            save_settings(json.loads(z.read(key)))
                        else:
                            (HOME / "data" / n).write_bytes(z.read(key))
                        restored.append(n)
                    except (KeyError, OSError, ValueError, TypeError):
                        pass

        ev_n = _restore_events(z, names)

    try:
        counts = _db_stats(DB)
    except Exception:            # noqa: BLE001
        counts = {}
    out = {"ok": True, "events": ev_n, "counts": counts, "restored": restored,
           "backup": backup, "exported_at": str(man.get("exported_at") or "")}
    if not has_db:
        out["events_only"] = True
    return out


def check_update() -> dict:
    """查 Gitee 上是否有新版本（App 侧 24 小时节流，手动检查不节流）。

    只读公开 Release 接口，不上报任何用户数据；失败按「没有新版本」处理，
    不打断任何流程。
    """
    try:
        from . import update as UP

        return UP.check()
    except Exception as e:
        return {"ok": False, "newer": False, "error": f"{type(e).__name__}: {e}"[:160]}


def diag_text(lines: int = 200) -> dict:
    """最近若干条异常，给「我的 → 诊断日志」弹窗用。

    开头几行是「现在跑的是哪份代码」：版本、代码包有没有挂上、挂的是哪一版。
    代码包是覆盖式的，出问题时最先要分清的就是「这是包里的代码还是下发的那份」，
    否则同一个 bug 在两个版本上表现不同，排查会绕很远。
    """
    from . import __version__ as VER
    from . import diag

    head = [f"RunnerCoach {VER}"]
    # 连的是哪个服务器：换过 IP、或者用户手填了地址时，这一行是第一现场。
    try:
        from . import llm
        head.append(f"服务端 {llm.load_config().get('platform_base') or '（未配置）'}")
    except Exception:      # noqa: BLE001
        pass
    try:
        from . import codepack
        st = codepack.status()
        if st.get("applied"):
            _b = st.get("base_version") or ""
            head.append(f"代码包 {st['applied']}（已挂载"
                        + (f"，适用 {_b}" if _b else "，未标注适用版本") + "）")
        elif st.get("pending"):
            head.append(f"代码包 未挂载（已下载 {st['pending']}，重启后生效）")
        else:
            head.append(f"代码包 未使用（{st.get('note') or '没有代码包'}）")
    except Exception as e:      # noqa: BLE001 - 老包没有这个模块
        head.append(f"代码包 不可用（{type(e).__name__}）")
    try:
        # 发布验证用的探针：只有「代码包真的接管了导入」才 import 得到
        from . import _packprobe
        head.append(f"包外代码 {getattr(_packprobe, 'VERSION', '?')}")
    except Exception:           # noqa: BLE001
        pass
    txt = diag.read_text(lines)
    return {"ok": True,
            "text": "\n".join(head) + "\n\n" + (txt or "（还没有异常记录）"),
            "path": str(diag.log_path())}


def diag_clear() -> dict:
    """清空诊断日志（「我的 → 诊断日志」里的那个按钮）。"""
    from . import diag

    r = diag.clear()
    r["path"] = str(diag.log_path())
    return r


UPDATES = HOME / "updates"
APK_MAX_BYTES = 200 * 1024 * 1024       # 200 MB 上限，防止被喂一个巨大的文件


def apk_fetch(url: str = "", sha256: str = "", name: str = "") -> dict:
    """把更新安装包下载到 HOME/updates/，返回本地路径给 Kotlin 去安装。

    为什么不用系统下载管理器
    ------------------------
    它跑在系统进程里，**只认系统根证书**，我们这张自签证书握手直接失败；
    而退回明文 http 又会被 networkSecurityConfig 拦住（targetSdk 34 默认禁
    明文，这条策略同样覆盖 DownloadManager），表现就是任务创建后立刻失败、
    0 字节——用户看到的就是「下载失败 0.00 B」。

    Python 这条链路已经在用了（代码包就走它），所以安装包也走它：
    HTTPS + 内置证书 + sha256 校验。额外好处是**不用再开着 8088 明文端口**。

    参数给空就按「用已配置的服务器 + 最新版本」推出来，方便手动调用。
    """
    import hashlib
    import urllib.error
    import urllib.parse
    import urllib.request

    from . import __version__ as _VER
    from . import llm, tlstrust

    tlstrust.install()

    if not url:
        # 不给 url 就自己查一次最新版本（手动触发时用）
        from . import update
        r = update.check(current=_VER)
        if not r.get("ok") or not r.get("newer"):
            return {"ok": False, "error": "已经是最新版本"}
        url = str(r.get("url_tls") or r.get("url") or "")
        sha256 = str(r.get("sha256") or sha256)
        name = str(r.get("apk") or name)

    # 只走 https：明文既过不了策略，也没必要
    if not url.startswith("https://") or "://" not in url:
        return {"ok": False, "error": f"安装包地址必须是 https（收到 {url[:40]}）"}

    base = os.path.basename(urllib.parse.urlsplit(url).path) or "RunnerCoach.apk"
    fname = os.path.basename(name) if name else base
    if not fname.lower().endswith(".apk") or "/" in fname or "\\" in fname:
        return {"ok": False, "error": "安装包文件名不合法"}

    UPDATES.mkdir(parents=True, exist_ok=True)
    dest = UPDATES / fname
    part = dest.with_suffix(dest.suffix + ".part")

    # 已经下过并且校验通过：直接给路径，不重复下 21 MB
    if dest.is_file() and dest.stat().st_size > 0:
        if not sha256:
            return {"ok": True, "path": str(dest), "size": dest.stat().st_size,
                    "sha256": "", "reused": True}
        h = hashlib.sha256(dest.read_bytes()).hexdigest()
        if h == sha256:
            return {"ok": True, "path": str(dest), "size": dest.stat().st_size,
                    "sha256": h, "reused": True}

    req = urllib.request.Request(url, headers={"User-Agent": f"RunnerCoach/{_VER}"})
    h = hashlib.sha256()
    got = 0
    try:
        with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as f:
            while True:
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                got += len(chunk)
                if got > APK_MAX_BYTES:
                    raise ValueError(f"安装包超过 {APK_MAX_BYTES // 1048576} MB，已中止")
                h.update(chunk)
                f.write(chunk)
    except (urllib.error.URLError, OSError, ValueError) as e:
        try:
            part.unlink()
        except OSError:
            pass
        return {"ok": False, "error": f"下载失败：{type(e).__name__}: {e}"}

    digest = h.hexdigest()
    if sha256 and digest != sha256:
        try:
            part.unlink()
        except OSError:
            pass
        return {"ok": False,
                "error": f"校验不通过（拿到 {digest[:12]}…，应为 {sha256[:12]}…）"}
    if got < 1024:
        try:
            part.unlink()
        except OSError:
            pass
        return {"ok": False, "error": f"下载到的文件太小（{got} 字节）"}

    # 先写 part 再改名：中途失败不会留下一个「看起来完整」的包
    part.replace(dest)
    return {"ok": True, "path": str(dest), "size": got,
            "sha256": digest, "reused": False}


def read_html(path: str) -> dict:
    """把产物原文交给 WebView（路径必须落在 output/ 里，避免被当成任意文件读取）。"""
    p = Path(path).resolve()
    try:
        p.relative_to(OUT.resolve())
    except ValueError:
        return {"ok": False, "error": "只允许读 output/ 下的文件"}
    if not p.is_file():
        return {"ok": False, "error": f"文件不存在：{p.name}"}
    return {"ok": True, "html": p.read_text(encoding="utf-8", errors="replace")}


def start_server(port: int = 0) -> dict:
    """在 127.0.0.1 起只读服务，返回实际端口。App 把 WebView 指过去。

    只绑回环地址：手机上没有「局域网」这回事，暴露出去只有风险。
    """
    from functools import partial
    from http.server import ThreadingHTTPServer

    from .serve import _Handler

    try:
        srv = ThreadingHTTPServer(("127.0.0.1", port),
                                  partial(_Handler, directory=str(OUT)))
    except OSError as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    srv.token = ""          # type: ignore[attr-defined]
    srv.media_dir = str(HOME / "data" / "media")   # type: ignore[attr-defined]
    srv.data_dir = str(HOME / "data")              # type: ignore[attr-defined]
    srv.daemon_threads = True
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    # 首屏预热：从 loadUrl 到浏览器真的发出 `/` 请求，中间还要建 WebView 进程、
    # 初始化网络栈（真机上几百毫秒）。这段时间把首页算出来，请求到达时直接读
    # 缓存——Chaquopy 里 import 一遍 ui.py 加算 30 天指标是秒级的，重叠掉就是
    # 首屏少等一秒。失败一律吞掉：预热只是没省下时间，不影响服务。
    def _warm() -> None:
        try:
            from .serve import home_html

            home_html()
        except Exception:      # noqa: BLE001
            pass

    threading.Thread(target=_warm, name="rc-home-warm", daemon=True).start()
    # 赛事数据每天抓一次（后台线程，失败静默）。放在这里而不是首页渲染里：
    # 服务起来就说明用户在用，晚 6 秒抓不会和首屏抢带宽。
    try:
        from . import races_fetch as _RF

        _RF.start_background()
    except Exception:
        pass
    return {"ok": True, "port": srv.server_address[1],
            "url": f"http://127.0.0.1:{srv.server_address[1]}/"}


def calendar_list() -> dict:
    """系统日历同步清单：Kotlin 只按 uid 增删改，不自己算日期。

    每条带本地时间 `at`（`YYYY-MM-DDTHH:MM`）、提前提醒分钟数 `minutes`
    和描述里的 `#RunnerCoach rcuid=...` 标记；原生靠这个标记找回自己
    建过的事件，即使 App 数据被清掉也不会留下一堆孤儿日历项。
    """
    from . import event as E

    items = E.calendar_items()
    return {"ok": True, "items": items, "count": len(items)}


def recent(limit: int = 20) -> dict:
    """近期产物清单，给 App 的「历史」页用。"""
    from .serve import _title

    items = []
    if OUT.is_dir():
        for p in OUT.iterdir():
            if not p.is_file() or p.suffix.lower() not in (".html", ".png", ".mp4"):
                continue
            if p.name.startswith("_") or p.stat().st_size == 0:
                continue
            title, group, kind = _title(p.name)
            items.append({"name": p.name, "title": title, "group": group, "kind": kind,
                          "mtime": int(p.stat().st_mtime), "size": p.stat().st_size})
    items.sort(key=lambda x: -x["mtime"])
    return {"ok": True, "items": items[:limit]}


# ---------------------------------------------------------------- 后台补传
def bg_catch_up(force: bool = False) -> dict:
    """把本地库里还没传上去的组数据补发一次。

    两个调用方：原生 JobService（每 6 小时 + 回前台 nudge）和
    「诊断日志」里的手动触发（force=True 跳过 20 分钟节流）。
    不碰佳明账号，见 `bg` 模块头部的说明。
    """
    from . import bg

    return bg.catch_up(force=bool(force))


def bg_status() -> dict:
    """上次补传跑到什么时候、结果如何。只读本地 meta。"""
    from . import bg
    from .store import Store

    store = Store(DB)
    try:
        return bg.status(store)
    finally:
        store.conn.close()


def note_notify(flag: str = "") -> dict:
    """Kotlin 侧回写「通知能不能弹」（`1` / `0`）。

    Android 的通知权限只有原生知道，而「我的」页是 Python 渲染的。启动时和
    点「发一条测试通知」时各回写一次；这里只存，不判断。
    """
    from .store import Store

    store = Store(DB)
    try:
        store.set_meta("notify_ok", "1" if str(flag) == "1" else "0")
    finally:
        store.conn.close()
    return {"ok": True}


def notify_state() -> dict:
    """「跑完提醒」现在的状态：权限 + 后台最近一次跑佳明的时间。

    只读本地：`notify_ok` 由原生于启动时写入，`bg_sync_at` 由后台补传写入。
    没跑过/没写过都返回空串，让界面自己决定怎么说。
    """
    from . import bg
    from .store import Store

    store = Store(DB)
    try:
        try:
            ok = str(store.get_meta("notify_ok") or "")
        except Exception:      # noqa: BLE001
            ok = ""
        try:
            sync_at = str(store.get_meta(bg.BG_SYNC_META) or "")
        except Exception:      # noqa: BLE001
            sync_at = ""
        st = bg.status(store)
    finally:
        store.conn.close()
    return {"ok": True, "allowed": ok, "sync_at": sync_at,
            "sent": st.get("result") or "", "due": st.get("due")}


# ---------------------------------------------------------------- 自测
def _main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "status"
    call = {
        "env": env_info,
        "status": status,
        "dashboard": dashboard,
        "card": card_html,
        "recent": recent,
    }.get(cmd)
    if not call:
        print(f"用法：python -m garmin_cn.appapi [{'|'.join(['env', 'status', 'dashboard', 'card', 'recent'])}]")
        return 2
    print(json.dumps(call(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv))

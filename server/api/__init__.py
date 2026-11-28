# -*- coding: utf-8 -*-
"""只读 JSON 接口（SPA 用）。

设计约束
--------
1. **不在服务进程里 import `garmin_cn`**：`garmin_cn.appapi` 把 `HOME`/`DB`
   做成模块级常量，一个进程只能指一个用户，直接 import 会串数据。
   （和 `web_render.py` 同一个理由，同一个解法：短命子进程。）
2. **不重写算法**：DTO 由 `garmin_cn.todayapi` 组装，服务端只负责鉴权、
   调用、缓存、序列化。哪天算法改了，接口跟着改，不存在「两份」。
3. **契约稳定**：字段名就是前端类型定义，改字段等于改协议，要在
   `web/src/api/types.ts` 同步，并在 `docs/rearch/api.md` 记一笔。

路由由 `server/app.py` 分派到 `handle()`。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent

# 每个用户每种视图缓存 45 秒：SPA 切 tab 回来不该再起一个子进程（约 300ms），
# 但也不能把「刚同步完、回来还是旧数」放大成一分钟。
_TTL = {"today": 45}
_CACHE: dict[tuple[int, str], tuple[float, dict]] = {}
_LOCK = threading.Lock()


def _cache_get(uid: int, kind: str) -> dict | None:
    ttl = _TTL.get(kind, 0)
    if ttl <= 0:
        return None
    with _LOCK:
        got = _CACHE.get((int(uid), kind))
    if not got:
        return None
    at, data = got
    if time.time() - at > ttl:
        return None
    return data


def _cache_put(uid: int, kind: str, data: dict) -> None:
    if _TTL.get(kind, 0) <= 0:
        return
    with _LOCK:
        # 顺手清掉别的用户的过期项，避免常驻内存无限长
        now = time.time()
        for k, (at, _v) in list(_CACHE.items()):
            if now - at > 600:
                _CACHE.pop(k, None)
        _CACHE[(int(uid), kind)] = (now, data)


def invalidate(uid: int, kind: str | None = None) -> None:
    """同步完成 / 改过数据后调一下，别让用户看到缓存的旧数字。"""
    with _LOCK:
        for k in list(_CACHE):
            if k[0] == int(uid) and (kind is None or k[1] == kind):
                _CACHE.pop(k, None)


def _home(uid: int) -> Path:
    import webapp

    return webapp._home(uid)


def call(uid: int, kind: str, payload: dict | None = None,
         timeout: int = 40) -> dict:
    """起一个短命子进程算好 DTO，返回 dict。失败时抛 RuntimeError。"""
    env = os.environ.copy()
    env["GARMIN_HOME"] = str(_home(uid))
    env["PYTHONPATH"] = str(APP_DIR) + os.pathsep + str(APP_DIR.parent)
    env["PYTHONUNBUFFERED"] = "1"
    try:
        p = subprocess.run(
            [sys.executable, str(APP_DIR / "api_worker.py"), kind,
             json.dumps(payload or {}, ensure_ascii=False)],
            env=env, cwd=str(APP_DIR), capture_output=True, text=True,
            timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise RuntimeError("数据组装超时") from e
    out = (p.stdout or "").strip()
    if p.returncode != 0 or not out:
        err = (p.stderr or "").strip().splitlines()
        raise RuntimeError(err[-1] if err else "数据组装失败")
    try:
        return json.loads(out.splitlines()[-1])
    except ValueError as e:
        raise RuntimeError("接口返回的不是 JSON") from e


def sync_pull(uid: int, cursor: int = 0, window: int = 35) -> dict:
    """拉一次：设备数据整窗口 + 计划整周 + 我还没见过的笔记改动。

    不进缓存：同步要的是「此刻」，缓存会让客户端以为已经是最新。
    """
    return call(uid, "sync_pull", {"cursor": int(cursor or 0),
                                   "window": int(window or 35)}, timeout=45)


def sync_push(uid: int, ops: list, cursor: int = 0) -> dict:
    """推一批 ops。成功/冲突/失败分开回，冲突带上服务端版本。"""
    return call(uid, "sync_push", {"ops": ops, "cursor": int(cursor or 0)},
                timeout=60)


def sports(uid: int) -> dict:
    """运动设置的表单值。和 App 里同一个形状（`sports.settings_payload`）。"""
    return call(uid, "sports_get", {}, timeout=20)


def sports_save(uid: int, values: dict) -> dict:
    """保存运动设置。校验在 `sports.save_settings`，这里只转发。"""
    return call(uid, "sports_save", {"values": values or {}}, timeout=20)


def plan_check(uid: int, date: str, items: list, rest: bool = False,
               note: str = "") -> dict:
    """编辑器保存前的一次校验。**不落盘**，所以不进缓存。

    规则只有一份：`garmin_cn.planedit.clean_day`。这个接口存在的意义就是让
    前端不必复制「单次上限 100km / 一天最多 5 条」这类数字——复制出去的那份
    迟早和这里对不上，而用户看到的是「网页说能存，存了又报错」。
    """
    return call(uid, "plan_check", {"date": str(date or ""),
                                    "items": items or [],
                                    "rest": bool(rest),
                                    "note": str(note or "")}, timeout=20)


def today(uid: int, date: str | None = None) -> dict:
    """今日视图。带 45 秒缓存。"""
    kind = "today"
    if date:
        # 指定日期（回看）不进缓存，免得把「今天」的位置占了
        return call(uid, kind, {"date": date})
    got = _cache_get(uid, kind)
    if got is not None:
        return got
    t0 = time.time()
    data = call(uid, kind, {})
    data.setdefault("meta", {})["elapsed_ms"] = int((time.time() - t0) * 1000)
    _cache_put(uid, kind, data)
    return data


# --------------------------------------------------------------------------
# 路由
# --------------------------------------------------------------------------
def _json(handler, obj, code: int = 200) -> None:
    raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    handler.send_response(code)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(raw)))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Connection", "close")
    handler.end_headers()
    try:
        handler.wfile.write(raw)
    except (BrokenPipeError, ConnectionResetError):
        pass
    handler.close_connection = True


def _qs(handler) -> dict:
    import urllib.parse

    q = urllib.parse.urlparse(handler.path).query
    return {k: v[-1] for k, v in urllib.parse.parse_qs(q).items() if v}


def handle(handler) -> None:
    """`/api/v1/*` 的分派。未登录一律 401（SPA 据此跳登录页）。"""
    import webapp

    path = handler.path.split("?")[0].rstrip("/") or "/api/v1"
    me = webapp._me(handler)
    if not me:
        return _json(handler, {"ok": False, "error": "unauthorized",
                               "login": "/app/login"}, 401)
    uid = int(me["user_id"])
    qs = _qs(handler)

    if path == "/api/v1/me":
        # `webapp._me()` 回的是 sqlite3.Row（不是 dict）：取字段要用键索引，
        # 用 .get() 会直接 AttributeError，连接被服务器关掉、前端看到的是
        # 「网络不可用」而不是 500——这种错最难查，所以在这里按行取值。
        return _json(handler, {"ok": True, "user": {
            "id": uid,
            "nickname": str(_field(me, "nickname") or ""),
            "phone": _mask(str(_field(me, "phone") or "")),
        }})

    if path == "/api/v1/groups":
        try:
            from api import groupapi

            return _json(handler, groupapi.list_groups(_me_dict(me)))
        except Exception as e:      # noqa: BLE001 - 组模块坏了也要回 JSON
            return _json(handler, {"ok": False, "error": _group_err(e)}, 503)

    if path.startswith("/api/v1/group/"):
        try:
            from api import groupapi

            parts = [x for x in path.split("/") if x]
            if parts[-1] == "board":
                return _json(handler, groupapi.board(
                    _me_dict(me), groupapi._gid(path),
                    str(qs.get("range") or "week")))
        except Exception as e:      # noqa: BLE001
            return _json(handler, {"ok": False, "error": _group_err(e)},
                         _group_code(e))
        return _json(handler, {"ok": False, "error": "not_found"}, 404)

    if path == "/api/v1/live":
        # SSE：这个请求不结束，别再说 Content-Length、别关连接
        from api import live as liveapi
        from groups import GroupError

        try:
            return liveapi.stream(handler, _me_dict(me),
                                  int(qs.get("gid") or 0),
                                  _int(handler.headers.get("Last-Event-ID")
                                       or qs.get("last") or 0))
        except GroupError as e:
            return _json(handler, {"ok": False, "error": e.message}, e.code)
        except ValueError as e:
            return _json(handler, {"ok": False, "error": str(e)}, 400)

    if path == "/api/v1/sync":
        try:
            return _json(handler, sync_pull(
                uid, int(qs.get("cursor") or 0), int(qs.get("window") or 35)))
        except (RuntimeError, ValueError) as e:
            return _json(handler, {"ok": False, "error": str(e)}, 503)

    if path == "/api/v1/ui":
        # 浏览器里的 SPA 也要同一层覆盖样式。这里没有 GARMIN_HOME，直接读
        # 服务器上的 uipack 目录（和 App 里那份是同一个文件格式）。
        try:
            import ui_override

            return _json(handler, {"ok": True,
                                   "version": ui_override.version(),
                                   "css": ui_override.css()})
        except Exception:      # noqa: BLE001 - 没有就是空样式，不是错误
            return _json(handler, {"ok": True, "version": "", "css": ""})

    if path.startswith("/api/v1/event"):
        # 赛事档案在 App 本机的 events/ 目录里（含真实 CP 表与装备清单），
        # 云端没有这批文件。
        return _json(handler, {"ok": False, "native": True,
                               "error": "备赛页只在那台手机上",
                               "hint": "在 App 里打开「教练 → 备赛」"}, 501)

    if path.startswith("/api/v1/account"):
        # 账号令牌存在那台手机上（本机配置文件），云端只有会话 Cookie。
        return _json(handler, {"ok": False, "native": True,
                               "error": "账号页只在那台手机上",
                               "hint": "/app/account"}, 501)

    if path.startswith("/api/v1/posture"):
        # 体态判读要把照片发给用户自己配的模型、结果存在那台手机的本机文件里，
        # 云端两样都没有。说清楚，并指向能在哪儿做。
        return _json(handler, {"ok": False, "native": True,
                               "error": "体态评估只在那台手机上",
                               "hint": "在 App 里打开「教练 → 力量」"}, 501)

    if path.startswith("/api/v1/ai"):
        # 教练页现在两边共用 `aiui.py`，接口也按 App 那一组路径转发到 `native`。
        # 这里以前回 501「只在那台手机上」，等于把这个 tab 钉死在 App 里。
        return _ai_get(handler, uid, path, qs)

    if path.startswith("/api/v1/training"):
        # 高驰课表导入要用本机存的高驰凭据往用户账号里写课程，云端没有这份凭据。
        return _json(handler, {"ok": False, "native": True,
                               "error": "高驰课表导入只在那台手机上",
                               "hint": "在 App 里打开「我的 → 导入到高驰」"}, 501)

    if path == "/api/v1/privacy":
        # 纯静态正文，没有用户数据：直接读模块，不起子进程。
        # （`garmin_cn.privacytext` 不读 HOME/DB，和 appapi 不是一类东西。）
        from garmin_cn import privacytext as PT

        return _json(handler, {"ok": True, "title": PT.TITLE, "lede": PT.LEDE,
                               "chip": PT.CHIP, "sections": PT.sections()})

    if path == "/api/v1/files" or path == "/api/v1/files/delete":
        # 产物只存在于那台手机上（output 目录随 App 走），云端没有这批文件。
        # 如实回 501 并给出路，而不是回一个空列表让人以为「文件都丢了」。
        return _json(handler, {"ok": False, "native": True,
                               "error": "产物文件只在那台手机上",
                               "hint": "在 App 里打开「我的 → 导出文件」"}, 501)

    if path == "/api/v1/sports":
        try:
            return _json(handler, sports(uid))
        except RuntimeError as e:
            return _json(handler, {"ok": False, "error": str(e)}, 503)

    if path == "/api/v1/today":
        date = str(qs.get("date") or "")[:10] or None
        try:
            return _json(handler, today(uid, date))
        except RuntimeError as e:
            return _json(handler, {"ok": False, "error": str(e)}, 503)

    return _json(handler, {"ok": False, "error": "not_found"}, 404)


def _ai_get(handler, uid: int, path: str, qs: dict) -> None:
    """`/api/v1/ai*` 的只读部分。模型调用要等十几秒，超时给足。"""
    tail = path[len("/api/v1/ai"):].strip("/")
    try:
        if tail == "":
            return _json(handler, call(uid, "native", {"fn": "ai_home"}))
        if tail == "weight":
            days = int(qs.get("days") or 60)
            return _json(handler, call(uid, "native",
                                      {"fn": "ai_weight_local", "kwargs": {"days": days}}))
        if tail == "config":
            return _json(handler, call(uid, "native", {"fn": "ai_config"}))
        if tail == "chat":
            return _json(handler, call(uid, "native", {
                "fn": "ai_chat_history",
                "kwargs": {"offset": int(qs.get("offset") or 0),
                           "limit": int(qs.get("limit") or 80)}}))
    except RuntimeError as e:
        return _json(handler, {"ok": False, "error": str(e)}, 503)
    return _json(handler, {"ok": False, "error": "not_found"}, 404)


def _me_dict(me) -> dict:
    """sqlite3.Row → dict：groups 里到处用 me.get()，Row 没有这个方法。"""
    try:
        return {k: me[k] for k in me.keys()}
    except AttributeError:
        return dict(me or {})


def _int(v, default: int = 0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _group_code(e) -> int:
    return int(getattr(e, "code", 503) or 503)


def _group_err(e) -> str:
    return str(getattr(e, "message", "") or e)


def _field(row, key: str):
    """sqlite3.Row 没有 .get()，这里统一成「取不到就是空串」。"""
    try:
        return row[key]
    except (IndexError, KeyError, TypeError):
        return ""


def handle_post(handler) -> None:
    """`POST /api/v1/sync`：把客户端攒下的改动落盘。"""
    import webapp

    path = handler.path.split("?")[0].rstrip("/") or "/api/v1"
    me = webapp._me(handler)
    if not me:
        return _json(handler, {"ok": False, "error": "unauthorized",
                               "login": "/app/login"}, 401)
    uid = int(me["user_id"])
    try:
        body = handler._read_body()
    except Exception as e:      # noqa: BLE001 - Gate(400/413) 也走这里
        return _json(handler, {"ok": False, "error": str(e)}, 400)
    if path == "/api/v1/share":
        return _share(handler, uid, body)

    if path == "/api/v1/sports":
        try:
            out = sports_save(uid, body.get("values") or body)
        except RuntimeError as e:
            return _json(handler, {"ok": False, "error": str(e)}, 503)
        return _json(handler, out, 200 if out.get("ok") else 400)

    if path == "/api/v1/plan/check":
        # 校验不通过回 400 + 人话原因：前端只要照抄那句话显示，不用自己拼文案
        try:
            out = plan_check(uid, str(body.get("date") or ""),
                             body.get("items") or [],
                             rest=bool(body.get("rest")),
                             note=str(body.get("note") or ""))
        except RuntimeError as e:
            return _json(handler, {"ok": False, "error": str(e)}, 503)
        return _json(handler, out, 200 if out.get("ok") else 400)

    # 教练页的写操作：和 App 的 `/api/v1/ai/{meal,quick,chat,chat_clear}`
    # 同一组路径、同一个 native 函数，页面代码两边共用一份（`garmin_cn/aiui.py`）。
    if path.startswith("/api/v1/ai/"):
        act = path[len("/api/v1/ai/"):].strip("/")
        fn = {"meal": "ai_meal_add", "quick": "ai_quick_edit",
              "chat": "ai_chat", "chat_clear": "ai_chat_clear"}.get(act)
        if not fn:
            return _json(handler, {"ok": False, "error": "not_found"}, 404)
        # `ai_meal_add` / `ai_quick_edit` 只收一个 payload dict：用 kwargs 传
        # body 会变成 `items=` / `action=`，直接 TypeError「参数不对」
        # ——网页版「记下」「编辑快捷食物」以前就是这么静默失败的。按位置传。
        spec = {"fn": fn}
        if act in ("meal", "quick"):
            spec["args"] = [body]
        elif act == "chat":
            spec["kwargs"] = {"text": str(body.get("text") or "")}
        # chat_clear 不收参数，空的 spec 就是「调一次 fn()」
        try:
            # 估热量/对话会等模型，和 App 一样给 75 秒
            out = call(uid, "native", spec, timeout=75)
        except RuntimeError as e:
            return _json(handler, {"ok": False, "error": str(e)}, 503)
        return _json(handler, out, 200 if out.get("ok") else 400)

    if path != "/api/v1/sync":
        return _json(handler, {"ok": False, "error": "not_found"}, 404)
    try:
        return _json(handler, sync_push(
            uid, body.get("ops") or [], int(body.get("cursor") or 0)))
    except RuntimeError as e:
        return _json(handler, {"ok": False, "error": str(e)}, 503)


#: 分享页上额外展示的几个数字。只认这些键——`extra` 会原样出现在**公开**
#: 页面上，任意键值漏过去就等于给自己开了个内容注入口子。
_SHARE_EXTRA = ("dur_s", "hr", "ascent")


def _clean_extra(raw) -> dict:
    """白名单 + 数值 + 上界。非数字/超范围的直接丢掉，不报错（缺就不显示）。"""
    out: dict = {}
    if not isinstance(raw, dict):
        return out
    for k in _SHARE_EXTRA:
        v = raw.get(k)
        if v is None or isinstance(v, bool):
            continue
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if 0 <= f <= 100000:
            out[k] = int(f) if f == int(f) else round(f, 1)
    return out


def _share(handler, uid: int, body: dict) -> None:
    """收一张图，发一个短链。图片以 base64 传（浏览器拿不到文件路径）。"""
    import base64
    import binascii

    import share

    raw = str(body.get("png") or "")
    if raw.startswith("data:"):
        raw = raw.split(",", 1)[-1]
    try:
        png = base64.b64decode(raw, validate=False)
    except (binascii.Error, ValueError):
        return _json(handler, {"ok": False, "error": "图片数据不合法"}, 400)
    aid = str(body.get("aid") or "")
    title = str(body.get("title") or "")
    km, pace_s = body.get("km"), body.get("pace_s")
    extra = _clean_extra(body.get("extra"))
    if not title or km is None:
        # 客户端不需要知道标题和配速：让子进程去用户自己的库里取一次，
        # 存进 shares 表。分享页之后就只读那一行，不再起子进程。
        try:
            meta = call(uid, "share_meta", {"aid": aid}, timeout=30)
            if meta.get("ok"):
                title = title or str(meta.get("title") or "")
                km = km if km is not None else meta.get("km")
                pace_s = pace_s or meta.get("pace_s")
                # 库里的值优先于客户端传的：客户端只是「能省一次子进程」，
                # 真数据口径在库里。
                extra = {**_clean_extra(meta.get("extra")), **extra}
        except RuntimeError:
            pass       # 取不到就退化成「一次跑步」，不影响建链接
    try:
        res = share.create(uid, aid, png, title=title, km=km, pace_s=pace_s,
                           extra=extra or None)
    except ValueError as e:
        return _json(handler, {"ok": False, "error": str(e)}, 400)
    except Exception as e:      # noqa: BLE001 - 磁盘满了之类
        return _json(handler, {"ok": False,
                               "error": f"{type(e).__name__}: {e}"}, 503)
    return _json(handler, res)


def _mask(phone: str) -> str:
    """手机号打码：和网页版其它地方一个口径，别在接口里漏全号。"""
    if len(phone) >= 11:
        return phone[:3] + "****" + phone[-4:]
    return phone

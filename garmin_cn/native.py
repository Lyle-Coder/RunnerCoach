# -*- coding: utf-8 -*-
"""App 内嵌 SPA 用的接口：同一个协议，只是「服务器」在手机里。

App 里的新前端（`/next`）和网页版调用同一套 `/api/v1/*`。区别只有数据从哪来：

| 接口 | 云端 `server/api/` | App（这里） |
|---|---|---|
| `/api/v1/today` | 子进程 + `GARMIN_HOME` 隔离 | 直接读本机库 |
| `/api/v1/sync` | 用户目录下的 `sync.db` 记 rev | 同一个 `syncapi`，`home` 是本机 |
| `/api/v1/groups` | 云端组服务 | 不支持（原生版走 `/groups` 旧页面） |

所以同步协议一行没重写——`garmin_cn/syncapi.py` 是云端和 App 共用的那份。
这里只负责「把本机的库和计划交出去」，以及把 appapi 的错误翻成人话。
"""
from __future__ import annotations

import datetime as dt
import time
import xml.etree.ElementTree as ET
from pathlib import Path


def _deps():
    """延迟导入：appapi 会读环境变量定 HOME/DB，尽量在请求时才碰。"""
    from . import appapi as A
    from . import store as ST
    from . import syncapi as SY

    return A, ST, SY


def _last_day(store, day: str) -> str:
    """那一天（含）之前最后有数据的日子。没有数据就原样返回。"""
    row = store.conn.execute(
        "SELECT MAX(date) FROM activities WHERE date<=?", (day,)).fetchone()
    have = store.conn.execute(
        "SELECT MAX(date) FROM daily WHERE date<=?", (day,)).fetchone()
    return max([x[0] for x in (row, have) if x and x[0]] or [""]) or day


def today(date: str | None = None) -> dict:
    """和云端 `/api/v1/today` 同一个 DTO。

    指定日期＝回看：那天有数据就用那天，没有就退回「最后一天」，`data_date`
    会如实告诉前端这是哪天的数。
    """
    A, ST, _ = _deps()
    from . import todayapi as T

    today_s = dt.date.today().isoformat()
    want = str(date or "")[:10]
    store = ST.Store(A.DB)
    try:
        day = _last_day(store, want or today_s)
        try:
            plan = A.plan(False, fetch_missing=False) or {}
        except Exception:      # noqa: BLE001 - 计划坏了不该让整页空着
            plan = {}
        dto = T.build(store, day, today=today_s if not want else day, plan=plan)
    finally:
        _close(store)
    # 首屏的「赛事提醒」：旧页由 `ui._upcoming_html` 直接渲染，新版只能从这里拿。
    # 只取最近 3 条、30 天窗口——首页不是赛事列表，多了就把「今天怎么练」挤下去。
    try:
        from . import event as E

        rows = E.upcoming(days=30)[:3]
        dto["upcoming"] = [{
            "at": str(r.get("at") or ""),
            "label": str(r.get("label") or ""),
            "event": str(r.get("event") or ""),
            "slug": str(r.get("slug") or ""),
            "days": int(r.get("days") or 0),
            "booking": bool(r.get("booking")),
            "due": str(r.get("due") or ""),
        } for r in rows]
    except Exception:      # noqa: BLE001 - 赛事档案坏了不该让今日开不了
        dto["upcoming"] = []
    return dto


def me() -> dict:
    """「我的」页要的全部状态：版本、覆盖范围、数据源、AI、两个开关。

    这一页原来由 `ui.me_page()` 渲染成 HTML。搬进 SPA 之后，**数据只能从这里出**，
    否则又会出现「App 一个说法、网页一个说法」。所以这里刻意返回「已经算好的
    文案片段」（`sub` 之类），页面只负责排版——口径留在 Python 一处。

    全部只读、不联网：数据源只报「本地凭据文件在不在」，不验证有效性。
    写「已登录」会被读成「现在还有效」，同步报 401 时就像 App 在自相矛盾。
    """
    A, ST, _ = _deps()
    from . import ui as U

    out: dict = {"ok": True, "native": True}
    try:
        from . import __version__ as VER
    except Exception:      # noqa: BLE001
        VER = ""
    out["version"] = str(VER)

    st: dict = {}
    try:
        st = A.status() or {}
    except Exception as e:      # noqa: BLE001 - 数据源坏了也要能打开这页
        out["status_error"] = f"{type(e).__name__}: {e}"
    cov = {}
    try:
        cov = U.coverage() or {}
    except Exception:      # noqa: BLE001
        cov = {}
    out["coverage"] = {
        "days": int(cov.get("days") or 0),
        "activities": int(cov.get("activities") or 0),
        "first": str(cov.get("first") or "")[:10],
        "last": str(cov.get("last") or "")[:10],
    }
    out["last_sync"] = str(st.get("last_sync") or "")

    def _flag(fn) -> dict:
        try:
            d = fn() or {}
        except Exception:      # noqa: BLE001
            d = {}
        return {"logged_in": bool(d.get("logged_in")),
                "account": str(d.get("account") or "")[:60]}

    garmin = {"logged_in": bool(st.get("logged_in")),
              "account": str(st.get("email") or "")[:60]}
    out["sources"] = {
        "garmin": garmin,
        "coros": _flag(A.coros_status),
        "keep": _flag(A.keep_status),
        "mi": _flag(A.mi_status),
        "hw": _flag(A.hw_status),
    }
    try:
        bs = A.body_sources() or {}
        out["body"] = {"preferred": str(bs.get("preferred") or "mi"),
                       "label": str((bs.get("labels") or {}).get(
                           bs.get("preferred") or "mi", ""))}
    except Exception:      # noqa: BLE001
        out["body"] = {"preferred": "mi", "label": ""}

    try:
        from . import aiapi as AIAPI

        ai = AIAPI.dispatch("config.get", {}) or {}
    except Exception:      # noqa: BLE001
        ai = {}
    base = str(ai.get("base_url") or "")
    out["ai"] = {
        "enabled": bool(ai.get("ai_enabled", True)),
        "configured": bool(ai.get("configured")),
        "model": str(ai.get("model") or ""),
        "host": base.split("//")[-1].split("/")[0] if base else "本地",
    }
    try:
        out["simple"] = bool(A.simple_mode())
    except Exception:      # noqa: BLE001
        out["simple"] = False
    try:
        from . import basemap as BM

        out["map"] = bool(BM.available())
    except Exception:      # noqa: BLE001
        out["map"] = False
    try:
        out["clips"] = len(A.clips_list().get("items") or [])
    except Exception:      # noqa: BLE001
        out["clips"] = 0
    return out


def sync_pull(cursor: int = 0, window: int = 35) -> dict:
    """拉一次。App 里「服务端」就是自己，所以这里返回的是本机最新状态。"""
    A, ST, SY = _deps()

    store = ST.Store(A.DB)
    try:
        out = SY.pull(store, Path(A.HOME), int(cursor or 0), int(window or 35),
                      plan=_plan())
    finally:
        _close(store)
    # 告诉前端「这次没有云端参与」：状态条要写「本机」而不是「已同步」，
    # 否则用户会以为改动已经传到别的设备上了。
    out["native"] = True
    out["server_time"] = int(time.time())
    return out


def sync_push(ops: list, cursor: int = 0) -> dict:
    """把客户端攒的 ops 落盘（写的就是本机的计划覆盖与笔记）。"""
    A, ST, SY = _deps()

    store = ST.Store(A.DB)
    try:
        out = SY.push(store, Path(A.HOME), ops or [], int(cursor or 0))
        out["pull"] = SY.pull(store, Path(A.HOME), int(cursor or 0), 35,
                              plan=_plan())
    finally:
        _close(store)
    out["native"] = True
    return out


def ai_home() -> dict:
    """教练页首屏：**全部本地、秒回**。

    刻意只放「不花钱也不联网」的东西：AI 开关、模型名、快捷食物、今日饮食合计。
    今日建议是一次会等几秒的模型调用，它单独一条接口——页面把饮食放在它前面，
    用户想记一口吃的不用等建议回来（这正是旧页最别扭的地方：整页骨架屏，连
    「今天吃了什么」都跟着一起转圈）。
    """
    from . import appapi as A
    from . import llm
    from . import nutrition as N

    try:
        cfg = llm.public_config()
    except Exception:      # noqa: BLE001 - 配置坏了也要能打开这页
        cfg = {}
    try:
        enabled = bool(llm.is_enabled())
    except Exception:      # noqa: BLE001
        enabled = False
    try:
        simple = bool(A.simple_mode())
    except Exception:      # noqa: BLE001
        simple = False
    meal = {}
    try:
        meal = A.meal_today()
    except Exception as e:      # noqa: BLE001
        meal = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    return {"ok": True,
            "enabled": enabled,
            "configured": bool(cfg.get("configured")),
            "model": str(cfg.get("model") or ""),
            "host": str(cfg.get("base_url") or "").split("//")[-1].split("/")[0],
            "simple": simple,
            "today": dt.date.today().isoformat(),
            "meal": meal,
            "quick": N.quick_foods()}


def ai_meal_add(payload: dict) -> dict:
    """手记一条饮食。**不调模型**：名称 + 热量在手，就直接落盘。

    旧流程只有「拍照 / 描述」，两者都要过一遍 AI；想快就得等。这里把「已知热量
    的一条」做成同步写，AI 留给真正需要估算的场合。
    """
    from . import appapi as A

    body = payload or {}

    # 批量：界面是「先选定几颗，再按记下」，一次请求落盘，别拆成 N 次写。
    # 单条解析规则和下面完全一致，跳过不合法的条目而不是整批失败——点错
    # 一颗不该把其它几颗一起废掉。
    items = body.get("items")
    if isinstance(items, list) and items:
        clean = []
        for it in items[:20]:
            if not isinstance(it, dict):
                continue
            nm = str(it.get("name") or "").strip()[:30]
            try:
                kc = float(it.get("kcal") or 0)
            except (TypeError, ValueError):
                continue
            if not nm or not 0 < kc <= 3000:
                continue
            pr = it.get("protein_g")
            try:
                pr = float(pr) if pr not in (None, "") else 0
            except (TypeError, ValueError):
                pr = 0
            clean.append({"name": nm, "kcal": kc, "protein_g": pr})
        if not clean:
            return {"ok": False, "error": "选中的食物没有可记录的热量"}
        date = str(body.get("date") or "")
        out = A.meal_add(clean, date)
        if not out.get("ok"):
            return out
        return {"ok": True, "count": len(clean), "meal": A.meal_today(date)}

    name = str(body.get("name") or "").strip()[:30]
    if not name:
        return {"ok": False, "error": "先写吃了什么"}
    try:
        kcal = float(body.get("kcal") or 0)
    except (TypeError, ValueError):
        return {"ok": False, "error": "热量要填数字"}
    if not 0 < kcal <= 3000:
        return {"ok": False, "error": "热量看起来不对（1–3000 kcal）"}
    protein = body.get("protein_g")
    try:
        protein = float(protein) if protein not in (None, "") else 0
    except (TypeError, ValueError):
        protein = 0
    out = A.meal_add([{"name": name, "kcal": kcal, "protein_g": protein}],
                     str(body.get("date") or ""))
    if not out.get("ok"):
        return out
    return {"ok": True, "meal": A.meal_today(str(body.get("date") or ""))}


def ai_quick_edit(payload: dict) -> dict:
    """快捷食物的增 / 删 / 恢复默认。**只写名字，热量由模型估。**

    为什么把「手填名称 + 热量」那条去掉：用户并不知道 230 kcal 还是 260，
    自己填等于逼他先查一遍食物库；而模型按常见份量估一次、存下来，
    之后每次都是一次点击。估错了删掉重加即可，不必给一个「改热量」的输入框。
    """
    from . import nutrition as N

    body = payload or {}
    act = str(body.get("action") or "add").strip().lower()
    items = N.quick_foods()

    if act == "add":
        name = str(body.get("name") or "").strip()[:20]
        if not name:
            return {"ok": False, "error": "先写食物名字"}
        if any(x["name"] == name for x in items):
            return {"ok": False, "error": "这个已经在了"}
        if len(items) >= N.QUICK_MAX:
            return {"ok": False, "error": f"最多 {N.QUICK_MAX} 个，先删掉几个"}
        try:
            est = N.quick_estimate(name)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        except Exception as e:      # noqa: BLE001 - 模型没配 / 超时都走这里
            return {"ok": False,
                    "error": f"估不出来：{type(e).__name__}: {e}"[:160]}
        # 新加的放最前面：快捷区只显示前几个，放后面等于加了却看不见
        items.insert(0, {"name": est["name"], "kcal": est["kcal"],
                         "protein_g": est.get("protein_g") or 0})
        out = N.quick_save(items)
        return {"ok": True, "items": out["items"], "added": est}

    if act == "remove":
        name = str(body.get("name") or "").strip()
        if not name:
            return {"ok": False, "error": "没说要删哪个"}
        left = [x for x in items if x["name"] != name]
        if len(left) == len(items):
            return {"ok": False, "error": "列表里没有这个"}
        out = N.quick_save(left)
        return {"ok": True, "items": out["items"]}

    if act == "reset":
        # 恢复默认 = 删掉用户那份文件，读的时候自动回落到内置八样
        try:
            N.QUICK_FILE.unlink()
        except OSError:
            pass
        return {"ok": True, "items": N.quick_foods()}

    return {"ok": False, "error": f"不支持的操作：{act}"}


def ai_weight_local(days: int = 60) -> dict:
    """体重页的即时部分：折线点、最新值、变化速率、目标。**不调模型。**

    和教练首页同一个套路：先给数字（几十毫秒），解读慢慢来。剥掉下划线字段
    （那是给 `weight_review` 复用的中间结果，不对外）。
    """
    from . import aicoach

    ser = aicoach.weight_series(days)
    if not ser.get("ok"):
        return ser
    return {k: v for k, v in ser.items() if not k.startswith("_")}


# 空对话时的引导问题。放在服务端而不是页面里：这三句和教练的提示词是一套话术，
# 两边各写一份，早晚会出现「页面问的问题教练答不上」。
CHAT_HINTS = (
    "今天的心率区间怎么控制？",
    "这周跑量是不是加太快了？",
    "比赛前两周该怎么减量？",
)


def ai_chat_history(offset: int = 0, limit: int = 80) -> dict:
    """对话历史（在服务端，切页面回来还接得上）。只在本地文件里，不联网。"""
    from . import aiapi

    j = aiapi.dispatch("chat_history", {"offset": offset, "limit": limit})
    if not j.get("ok"):
        return j
    j["hints"] = list(CHAT_HINTS)
    return j


def ai_chat(text: str) -> dict:
    """问一句。**会等模型**（几秒），所以单独一条接口、单独一块转圈。"""
    from . import aiapi

    txt = str(text or "").strip()
    if not txt:
        return {"ok": False, "error": "没有要问的内容"}
    if len(txt) > 2000:
        return {"ok": False, "error": "一次最多 2000 字"}
    j = aiapi.dispatch("chat", {"text": txt})
    return {"ok": True, "data": j}


def ai_chat_clear() -> dict:
    from . import aiapi

    return aiapi.dispatch("chat_clear", {})


def ai_config() -> dict:
    """模型服务设置的当前值（key 只回显前 4 位）。

    读取不走闸门：AI 关着的时候也要能打开设置页把它开回来。
    """
    from . import aiapi

    return aiapi.dispatch("config.get", {})


def ai_action(action: str, payload: dict) -> dict:
    """会花钱/联网的那几个：今日建议、训练解读。"""
    from . import aiapi

    body = payload or {}
    if action == "weight":
        try:
            days = max(14, min(365, int(body.get("days") or 60)))
        except (TypeError, ValueError):
            days = 60
        j = aiapi.dispatch("weight", {"days": days,
                                      "force": bool(body.get("force"))})
    elif action == "advice":
        j = aiapi.dispatch("daily", {"force": bool(body.get("force"))})
    elif action == "activity":
        j = aiapi.dispatch("activity", {"id": str(body.get("id") or "")})
    elif action == "config":
        # 模型服务设置：可写字段的校验与「切供应商要清掉手填地址」都在
        # `aiapi` 的 config.set 里，页面只负责收集。
        j = aiapi.dispatch("config.set", body)
    elif action == "test":
        # 连通性测试：发一句最短的问候，把耗时与模型名带回来
        j = aiapi.dispatch("test", {})
    else:
        return {"ok": False, "error": f"不支持的操作：{action}"}
    # 两层返回（和训练导入同一个理由）：`aiapi` 的 ok:false 里带着 kind（off /
    # config / rate / net…），页面据此给「去打开」还是「重试」。混在外层的话
    # `api/client` 直接抛，kind 就丢了，所有失败只能显示一句话。
    return {"ok": True, "data": j}


def _hm_text(sec) -> str:
    """秒 → 「6h32m」。余量表要的是「差多少」，h:mm:ss 多两位没人读。"""
    s = int(round(float(sec or 0)))
    sign = "-" if s < 0 else ""
    s = abs(s)
    return f"{sign}{s // 3600}h{s % 3600 // 60:02d}m"


def _clock(d) -> str:
    return d.strftime("%m-%d %H:%M") if d else ""


def ev_slug(E, slug: str | None) -> str:
    """把「没传 slug」归一到当前赛事：写操作必须落在具体一场上。"""
    try:
        return E.active_slug(slug or None)
    except ValueError:
        return str(slug or "")


def _trips_payload(slug: str) -> list[dict]:
    """行程与预订里的行程：手填 + 从资料正文认出来的，按时间排好。

    出错就给空表：赛事资料是用户手写的，一条格式不对不该让整页打不开。
    """
    from . import event as E

    try:
        rows = E.trips(slug)
    except Exception:      # noqa: BLE001
        return []
    out = []
    for x in rows[:16]:
        out.append({"at": x.get("at") or "", "label": x.get("label") or "",
                    "kind": x.get("kind") or "other", "days": x.get("days") or 0,
                    "place": x.get("place") or "",
                    "manual": bool(x.get("manual")),
                    "booked": bool(x.get("booked")),
                    "source": x.get("source") or "",
                    # 只有手填的能删、能补地址：资料里认出来的那些删了也会
                    # 下一轮重新出现，给了按钮只是骗人
                    "idx": x.get("idx") if x.get("manual") else None,
                    "pinned": bool(x.get("lat") and x.get("lon"))})
    return out


def _bookings_payload(slug: str) -> list[dict]:
    """按比赛日倒推的预订提醒（机票 / 高铁 / 住宿）。"""
    from . import event as E

    try:
        rows = E.bookings(slug)
    except Exception:      # noqa: BLE001
        return []
    return [{"kind": b["kind"], "label": b["label"], "due": b["due"],
             "days": b["days"], "lead": b["lead"], "booked": bool(b["booked"]),
             "auto": bool(b["auto"]), "reason": b.get("reason") or "",
             "overdue": bool(b["overdue"])} for b in rows]


def _gear_items(slug: str) -> list[dict]:
    from . import event as E

    try:
        return E.gear_items(slug)[:40]
    except Exception:      # noqa: BLE001
        return []


def _docs_payload(slug: str) -> dict:
    """资料条目 + 目录附件。正文只给一小段预览，长文在旧页。

    附件链接走老的 `/event-file/<slug>/<name>`（那边已经做了路径防护），
    不在这里重写一份读取逻辑。
    """
    import urllib.parse

    from . import event as E

    try:
        d = E.docs(slug)
    except Exception:      # noqa: BLE001
        return {"items": [], "files": []}
    items = [{"idx": i.get("idx"), "locked": bool(i.get("locked")),
              "kind": str(i.get("kind") or "misc"),
              "title": str(i.get("title") or "")[:80],
              "kind_cn": str(i.get("kind_cn") or ""),
              "body": str(i.get("body") or "").strip()[:240],
              "url": str(i.get("url") or ""),
              "at": str(i.get("at") or "")} for i in (d.get("items") or [])[:12]]
    files = [{"name": str(f.get("name") or ""),
              "ext": str(f.get("ext") or ""),
              "size_text": E.human_size(f.get("size") or 0),
              "at": str(f.get("at") or ""),
              "url": "/event-file/%s/%s" % (urllib.parse.quote(slug),
                                            urllib.parse.quote(str(f.get("name") or "")))}
             for f in (d.get("files") or [])[:12]]
    return {"items": items, "files": files,
            "kinds": [{"id": k, "label": v} for k, v in E.DOC_KINDS.items()],
            "accept": list(E.ATTACH_EXT)}


def group_list() -> dict:
    """本机的组列表：用账号令牌问云端要，形状交给 `groupview`。

    组是**共享状态**，只能在云端：本机既没有别人上周跑了多少，也没有审核与
    审计表。所以这里不做任何缓存或二次计算，拉回来直接给页面。
    """
    from . import account as AC
    from . import group as G
    from . import groupview as GV

    if not AC.token():
        return {"ok": False, "native": True, "need_login": True,
                "error": "小组要云端数据，先在「我的 → 账号」登录",
                "hint": "/app/me"}
    try:
        res = G.groups()
    except Exception as e:      # noqa: BLE001 - 断网/超时都当「拿不到」
        return {"ok": False, "error": f"连不上服务器：{type(e).__name__}"}
    if not res.get("ok"):
        return {"ok": False, "error": str(res.get("error") or "没拿到小组"),
                "need_login": bool(res.get("need_login"))}
    return GV.as_groups(res)


def group_board(gid: int, rng: str = "week") -> dict:
    """某一组的榜单（周/月）。名次、综合距离、计划完成率都由云端算一次。"""
    from . import account as AC
    from . import group as G
    from . import groupview as GV

    if not AC.token():
        return {"ok": False, "native": True, "need_login": True,
                "error": "小组要云端数据，先在「我的 → 账号」登录",
                "hint": "/app/me"}
    rng = rng if rng in ("week", "month") else "week"
    try:
        res = G.board(int(gid), rng)
    except Exception as e:      # noqa: BLE001
        return {"ok": False, "error": f"连不上服务器：{type(e).__name__}"}
    if not res.get("ok"):
        return {"ok": False, "error": str(res.get("error") or "没拿到榜单"),
                "need_login": bool(res.get("need_login"))}
    name = ""
    try:
        name = str((G.detail(int(gid)).get("group") or {}).get("name") or "")
    except Exception:      # noqa: BLE001 - 名字取不到不该让榜单打不开
        name = ""
    return GV.as_board(res, int(gid), name)


def _cp_rows(slug: str, course: dict | None = None) -> list[dict]:
    """检查点表 + 关门余量：只算 CP 这一段。

    页面改完一格要立刻看到余量变化，所以这段单独拎出来——`event_home`
    和「保存检查点表」的返回都从这里取，不然两边迟早算出两套数字。

    `cutoff_in` 是**可编辑的原始值**（"08:05"）：`cutoff` 那份是给人看的
    「12-19 08:05」，塞回输入框会变成一堆没人想看的日期。
    """
    from . import event as E

    try:
        rows = E.plan_and_margin(slug)
    except Exception:      # noqa: BLE001 - 数据缺字段不该让整页打不开
        rows = []
    if course is None:
        try:
            course = E.load_course(slug)
        except Exception:      # noqa: BLE001
            course = {}
    by_idx = {int(s.get("idx") or 0): s for s in (course.get("segments") or [])}

    out = []
    for r in rows:
        m = r.get("margin_s")
        level = _margin_level(m)
        seg = by_idx.get(int(r["idx"])) or {}
        out.append({
            "idx": r["idx"], "name": r["name"], "km": r["km"],
            "dplus": r.get("dplus") or 0,
            "cutoff": _clock(r.get("cutoff")),
            "cutoff_in": str(seg.get("cutoff") or ""),
            "arrive": _clock(r.get("arrive")),
            "margin_s": None if m is None else int(round(m)),
            "margin_text": "—" if m is None else _hm_text(m),
            "level": level,
            "dropbag": bool(r.get("dropbag")), "finish": bool(r.get("finish")),
            "features": list(r.get("features") or [])[:3],
        })
    return out


def _course_payload(slug: str, ev: dict, course: dict) -> dict:
    """检查点表的「可编辑」部分：来源、待核对项、能不能增删。

    校验规则在 `ingest.validate`（里程递增、末点等于总距离、关门递增、
    等效速度在人区间）——页面只显示它给的结果，不再自己写一套判据。
    """
    from . import event as E
    from . import ingest as I

    prov = course.get("provenance") or {}
    src = str(prov.get("source") or "")
    src_cn = {"poster-2027": "2027 官方海报", "manual": "手工填写",
              "text": "从规程文字导入", "gpx": "GPX 解析"}.get(src, src)
    if src.startswith("copy:"):
        src_cn = "沿用 %s 的赛道" % src.split(":", 1)[1]
    issues = []
    try:
        issues = [{"level": i["level"], "msg": i["msg"]}
                  for i in I.validate(ev, course)][:8]
    except Exception:      # noqa: BLE001 - 校验自己坏了不该挡住编辑
        issues = []
    segs = course.get("segments") or []
    return {
        "provenance": {"source": src_cn or "手工填写",
                       "at": str(prov.get("at") or ""),
                       "by": {"user": "本人确认", "ocr": "截图识别",
                              "official": "官方页面"}.get(
                                  str(prov.get("by") or ""),
                                  str(prov.get("by") or "")),
                       "pending": len(prov.get("checked") or [])},
        "issues": issues,
        "can_edit_structure": E.can_edit_cps(slug),
        "distance_km": float(ev.get("distance_km") or 0),
        "duration_h": ev.get("duration_h"),
        "start_time": str(ev.get("start_time") or ""),
        "cutoffs": sum(1 for s in segs if s.get("cutoff")),
        "points": len(segs),
    }


def _margin_level(m) -> str:
    """余量 → 等级。门槛只写这一处：CP 表和赛中预测必须同一套颜色。"""
    if m is None:
        return "none"
    if m < 0:
        return "bad"
    if m < 1800:
        return "warn"
    return "ok"


def _mmdd(t) -> str:
    """datetime → 「03-27 08:05」；空值给空串（页面据此显示「—」）。"""
    return t.strftime("%m-%d %H:%M") if t else ""


def _race_payload(slug: str, days: int) -> dict:
    """赛中状态：开始 / 到达 / 撤销 / 完赛，以及按实际进度重算的预测。

    比赛前三个月就把「开始比赛」摆在备赛页上很吵，所以 `visible` 只在
    赛前 3 天或已经开赛/完赛时为真。判据留在这里，页面不自作主张。
    """
    from . import event as E

    try:
        r = E.race_projection(slug)
    except Exception:      # noqa: BLE001 - 赛况算不出来不该让整页打不开
        return {"visible": False, "state": "pre", "rows": []}

    rows = []
    for x in r.get("rows") or []:
        rows.append({
            "idx": x["idx"], "name": x["name"], "km": x["km"],
            "done": bool(x["done"]), "dropbag": bool(x.get("dropbag")),
            "planned": _mmdd(x.get("planned")),
            "actual": _mmdd(x.get("actual")),
            "projected": _mmdd(x.get("projected")),
            "cutoff": _mmdd(x.get("cutoff")),
            "margin_s": None if x.get("margin_s") is None else int(x["margin_s"]),
            "margin_text": "—" if x.get("margin_s") is None else _hm_text(x["margin_s"]),
            "level": _margin_level(x.get("margin_s")),
            "delta_s": int(x.get("delta_s") or 0),
        })

    state = str(r.get("state") or "pre")
    finished = r.get("finished") or ""
    total_s = 0
    try:
        if finished and r.get("start"):
            total_s = int((dt.datetime.fromisoformat(finished)
                           - r["start"]).total_seconds())
    except (TypeError, ValueError):
        total_s = 0
    delay = int(r.get("delay_s") or 0)
    return {
        "visible": bool(state != "pre" or days <= 3),
        "state": state,
        "start": _mmdd(r.get("start")),
        "finished": _mmdd(dt.datetime.fromisoformat(finished)) if finished else "",
        "total_text": _hm_text(total_s) if finished else "",
        "elapsed_s": int(r.get("elapsed_s") or 0),
        "elapsed_text": _hm_text(r.get("elapsed_s") or 0),
        "passed": int(r.get("passed_count") or 0),
        "total": int(r.get("total") or 0),
        "delay_s": delay,
        "delay_text": _hm_text(abs(delay)),
        # 0 = 持平，负 = 领先：颜色与文案都由页面按这个符号决定
        "req_factor": (None if r.get("req_factor") is None
                       else round(float(r["req_factor"]), 2)),
        "warn": str(r.get("warn") or ""),
        "rows": rows,
    }


def _fuel_payload(slug: str) -> dict:
    """补给假设：当前值 + 允许范围。

    范围读 `event.FUEL_LIMITS` 那一份（页面渲染 min/max 用它），否则前端
    迟早抄错一个数，出现「输入框允许 150、后端只认 120」。
    """
    from . import event as E

    cfg = E.fuel_cfg(slug)
    fields = ("carb_g_h", "fluid_ml_h", "sodium_mg_h", "carry_ratio",
              "carry_ml", "stop_min", "dropbag_stop_min")
    return {
        "cfg": {k: cfg.get(k) for k in fields},
        "limits": {k: list(E.FUEL_LIMITS[k]) for k in fields},
    }


def event_home(slug: str | None = None) -> dict:
    """备赛页第一层：列表 + 概览 + 检查点余量 + 补给 + 行程 + 装备 + 资料。

    只读本地（`events/<slug>/*.json`），不联网、不调模型。轨迹（含底图）单独
    走 `track_home`：取底图可能联网几秒，不该拖住首屏。
    """
    from . import event as E

    evs = E.list_events()
    today = dt.date.today().isoformat()
    if not evs:
        return {"ok": True, "today": today, "events": [], "empty": True,
                "note": "还没有赛事。新建一场就能按关门时间算余量和补给。"}
    try:
        ev = E.load_event(slug)
    except ValueError:
        ev = E.load_event()
    cd = E.countdown(ev)
    try:
        course = E.load_course(ev["slug"])
    except Exception:      # noqa: BLE001
        course = {}
    out_rows = _cp_rows(ev["slug"], course)
    try:
        fuel = E.fuel_plan(ev["slug"])
    except Exception:      # noqa: BLE001
        fuel = {"rows": [], "totals": {}, "cfg": {}}

    out_fuel = []
    for f in fuel.get("rows") or []:
        out_fuel.append({
            "idx": f["idx"], "name": f["name"], "km": f["km"],
            "leg_h": f["leg_h"], "carb_g": f["carb_g"],
            "carry_g": f["carry_g"], "carb_station_g": f["carb_station_g"],
            "fluid_ml": f["fluid_ml"], "carry_ml": f["carry_ml"],
            "sodium_mg": f["sodium_mg"], "gels": f["gels"],
            "stop_min": f["stop_min"], "dropbag": bool(f["dropbag"]),
            "night": bool(f["night"]), "warn": list(f.get("warn") or []),
        })

    # 目标范围与 `set_target` 的校验一致：页面只做提示，真校验仍在服务端
    dist = float(ev.get("distance_km") or 0)
    lo = max(0.5, dist * 0.045)
    hi = float(ev.get("duration_h") or max(2.0, dist * 0.5))
    hi = max(hi, lo * 2)

    return {
        "ok": True,
        "today": today,
        "events": [{"slug": e["slug"], "name": e["name"], "short": e["short"],
                    "date": e["date"], "days": e["days"],
                    "status": e["status"],
                    "status_cn": E.STATUS_CN.get(e["status"], e["status"]),
                    "distance_km": e["distance_km"], "ascent_m": e["ascent_m"],
                    "done": bool(e["done"])} for e in evs],
        "slug": ev["slug"],
        "event": {
            "slug": ev["slug"], "name": ev["name"],
            "short": ev.get("short") or ev["name"],
            "date": ev.get("date") or "", "start_time": ev.get("start_time") or "",
            "venue": ev.get("venue") or "", "notes": ev.get("notes") or "",
            "distance_km": ev.get("distance_km") or 0,
            "ascent_m": ev.get("ascent_m") or 0,
            "duration_h": ev.get("duration_h"),
            "goal_s": int(ev.get("goal_s") or 0),
            "goal_text": _hms(ev.get("goal_s") or 0),
            "priority": ev.get("priority") or "C",
            "role": ev.get("role") or "",
            "status": ev.get("status") or "announced",
            "status_cn": E.STATUS_CN.get(ev.get("status"), "未报名"),
            "days": cd["days"],
            "has_course": bool(cd["has_course"]),
            "cps": cd["cps"],
            # 有 CP 表不等于有关门时间：两者都缺时页面要说不同的话
            "cutoffs": sum(1 for r in out_rows if r["cutoff"]),
            "gear_done": cd["gear_done"], "gear_total": cd["gear_total"],
            "gear_missing": list(cd.get("gear_missing") or [])[:6],
        },
        "rows": out_rows,
        # 检查点表的可编辑信息（来源 / 待核对 / 能不能增删）
        "course": _course_payload(ev["slug"], ev, course),
        "trips": _trips_payload(ev["slug"]),
        "bookings": _bookings_payload(ev["slug"]),
        "gear": {"items": _gear_items(ev["slug"]), "done": cd["gear_done"],
                 "total": cd["gear_total"]},
        "docs": _docs_payload(ev["slug"]),
        "fuel": {"rows": out_fuel, "totals": fuel.get("totals") or {},
                 "cfg": {k: fuel.get("cfg", {}).get(k) for k in
                         ("carb_g_h", "fluid_ml_h", "sodium_mg_h", "gel_g",
                          "stop_min", "carry_ml")},
                 # 可编辑的假设 + 允许范围（页面拿它渲染 min/max）
                 "edit": _fuel_payload(ev["slug"])},
        # 赛中打点：只有赛前 3 天或已经开赛才 visible
        "race": _race_payload(ev["slug"], int(cd["days"])),
        "goal_range": {"lo_h": round(lo, 1), "hi_h": round(hi, 1)},
        "note": "余量 = 关门时刻 − 计划到达。计划按目标成绩分摊到每段，"
                "夜间段和长段会自动放慢。",
    }


def _hms(sec) -> str:
    t = int(round(float(sec or 0)))
    return "%d:%02d:%02d" % (t // 3600, t % 3600 // 60, t % 60)


def _track_payload(slug: str) -> dict:
    """赛道轨迹：俯视图几何 + 海拔剖面 + CP 里程对照。

    单独一个载荷（`GET /api/v1/event/track`），不并进 `event_home`：底图缓存
    没命中时要联网取图（最多 6 秒），挂在首屏上会让整页等一张图。

    坐标一律在这里算好：底图版走 `basemap.frame`（和旧页同一份几何），没有
    底图就退成等距圆柱投影——前端只按 720×360 画，不需要知道用没用到高德。
    """
    from . import event as E

    try:
        stats = E._read(slug, "track_stats.json")
    except Exception:      # noqa: BLE001 - 坏文件当没有，别把整页拖挂
        stats = {}
    if not stats:
        return {"has": False, "slug": slug}
    try:
        ev = E._read(slug, "event.json") or {}
    except Exception:      # noqa: BLE001
        ev = {}

    line = E.track_line(slug, stats)
    total = float(stats.get("total_km") or 0)
    up = int(stats.get("ascent_m") or 0)
    dist = float(ev.get("distance_km") or 0)
    asc = int(ev.get("ascent_m") or 0)
    d_km = round(total - dist, 1) if dist else None
    d_up = up - asc if asc else None
    deviated = False
    edition = ""
    try:
        cmp = E.track_compare(slug)
        deviated = not cmp.get("same_course", True)
    except Exception:      # noqa: BLE001
        cmp = {"rows": []}
    try:
        # 届次属于赛道（course.json 的 reference），不在 event.json 里
        ref = (E.load_course(slug).get("reference") or {}).get("track") or {}
        edition = str(ref.get("edition") or "")
    except Exception:      # noqa: BLE001
        edition = ""
    # 相差 0.3 km / 三成爬升算「对不上」：0.1 的差别是四舍五入，不值得报警
    off = bool((d_km is not None and abs(d_km) >= 0.3)
               or (d_up is not None and abs(d_up) > max(50, asc * 0.3)))

    rows = []
    for x in (cmp.get("rows") or []):
        if x.get("km_gpx") is None:
            continue
        d = x["d_km"]
        # 差 0.8 km 内算走对了路，1.5 km 以上基本是改线：判据只写在这里
        rows.append({"idx": x["idx"], "name": x["name"],
                     "km_official": x["km_official"], "km_gpx": x["km_gpx"],
                     "d_km": d,
                     "level": "bad" if abs(d) > 1.5 else
                              ("warn" if abs(d) > 0.8 else "ok")})

    pins = []
    if len(line) >= 2:
        short = str(ev.get("short") or ev.get("name") or "赛事")[:12]
        for kind, label, p in (("start", "起点", line[0]),
                               ("end", "终点", line[-1])):
            pins.append({"kind": kind, "label": label,
                         "lat": p[0], "lon": p[1], "name": short + " · " + label})
        try:
            for p in E.trip_pins(slug):
                # 只认住宿：机场和车站在几十公里外，一起入画会把赛道压成一小团
                if p["kind"] != "stay":
                    continue
                pins.append({"kind": "stay", "label": "住宿", "lat": p["lat"],
                             "lon": p["lon"],
                             "name": str(p.get("place") or p.get("label") or "住宿")})
        except Exception:      # noqa: BLE001
            pass

    W, H = E.MAP_W, E.MAP_H
    img, path = None, ""
    if len(line) >= 2:
        extra = [[p["lat"], p["lon"]] for p in pins
                 if p["kind"] not in ("start", "end")]
        ident = E.map_ident(slug) + E.pin_tag(extra)
        bm = None
        try:
            from . import basemap as BM

            if BM.available():
                # 导入时已经预取过一次，这里命中缓存是秒回；没命中最多等 6 秒
                bm = BM.ensure(line, W, H, ident=ident, timeout=6, extra=extra)
        except Exception:      # noqa: BLE001 - 取不到底图就画矢量轨迹
            bm = None
        if bm:
            xy, g = BM.frame(line, bm["meta"], W, H)
            img = {"url": "/basemap/%s-%dx%d.png" % (ident, W, H),
                   "w": g["w"], "h": g["h"], "s": round(g["s"], 4),
                   "tx": round(g["tx"], 2), "ty": round(g["ty"], 2)}
            pts = g["pts"]
        else:
            from . import activity as A

            pts, xy = A.projector(line + extra, W, H, pad=16)
            pts = pts[:len(line)]
        from . import amap as AM

        for p in pins:
            try:
                p["x"], p["y"] = (round(v, 1) for v in xy(p["lat"], p["lon"]))
            except Exception:      # noqa: BLE001
                p["x"] = p["y"] = 0
            # 导航链接在这里算好：坐标→GCJ 的转换只该有一处（`amap.gcj`），
            # 页面不碰坐标系，点一下就能拉起高德
            p.update({k: v for k, v in
                      AM.pin(p["lat"], p["lon"], p["name"]).items()
                      if k.endswith("url") or k.endswith("act")})
        path = "M " + " L ".join("%.1f,%.1f" % (x, y) for x, y in pts)

    return {
        "has": bool(len(line) >= 2),
        "slug": slug,
        "km": total, "ascent": up,
        "descent": int(stats.get("descent_m") or 0),
        "points": int(stats.get("points") or 0),
        "min_ele": int(stats.get("min_ele") or 0),
        "max_ele": int(stats.get("max_ele") or 0),
        # 刻度疏密跟着赛程走：全马 5 km、百公里 10 km、168 用 20 km
        "tick_km": 5 if total <= 45 else (10 if total <= 120 else 20),
        "profile": [list(p) for p in (stats.get("profile") or [])],
        "waypoints": len(stats.get("waypoints") or []),
        "compare": rows,
        "same_course": not deviated,
        "unmatched": list(cmp.get("unmatched") or [])[:6],
        "vs": {"km": d_km, "up": d_up, "off": off, "edition": edition},
        "map": {"w": W, "h": H, "img": img, "path": path, "pins": pins},
    }


def track_home(slug: str | None = None) -> dict:
    """赛道轨迹（`GET /api/v1/event/track`）：慢块，单独一个接口。

    底图可能联网、剖面有几百个点，所以不跟 `event_home` 挤在一起——首屏该
    秒开，轨迹卡自己带骨架屏。
    """
    from . import event as E

    try:
        s = E.active_slug(slug or None)
    except ValueError:
        return {"ok": True, "has": False, "slug": "",
                "note": "还没有赛事，先建一场再看赛道。"}
    return dict(ok=True, **_track_payload(s))


def event_action(action: str, payload: dict) -> dict:
    """目前只有一个写动作：改目标完赛。校验在 `event.set_target`。"""
    from . import event as E

    body = payload or {}
    slug = str(body.get("slug") or "") or None
    if action == "goal":
        try:
            goal_h = float(body.get("goal_h") or 0)
        except (TypeError, ValueError):
            return {"ok": False, "error": "目标要填小时数，比如 5.5"}
        try:
            ev = E.set_target(slug, goal_h=goal_h)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "data": {"slug": ev["slug"],
                                     "goal_s": int(ev.get("goal_s") or 0),
                                     "goal_text": _hms(ev.get("goal_s") or 0)}}
    if action == "doc":
        act = str(body.get("act") or "add")
        try:
            if act == "add":
                E.add_doc(slug, str(body.get("kind") or "misc"),
                          str(body.get("title") or ""),
                          str(body.get("body") or ""),
                          str(body.get("url") or ""))
            elif act == "edit":
                E.update_doc(slug, int(body.get("idx")),
                             title=str(body.get("title") or ""),
                             body=str(body.get("body") or ""),
                             url=str(body.get("url") or ""))
            elif act == "del":
                if not E.del_doc(slug, int(body.get("idx"))):
                    raise ValueError("这条资料已经不存在了")
            else:
                raise ValueError(f"不认识的资料操作：{act}")
        except (TypeError, ValueError) as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "data": _docs_payload(ev_slug(E, slug))}
    if action == "file":
        act = str(body.get("act") or "")
        name = str(body.get("name") or "")
        try:
            if act == "del":
                E.remove_file(slug, name)
            elif act == "rename":
                E.rename_file(slug, name, str(body.get("new_name") or ""))
            else:
                raise ValueError(f"不认识的文件操作：{act}")
        except (TypeError, ValueError) as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "data": _docs_payload(ev_slug(E, slug))}
    if action == "attach":
        import base64

        name = str(body.get("name") or "")
        raw = body.get("data") or ""
        if isinstance(raw, str) and raw.startswith("data:"):
            raw = raw.partition(",")[2]
        try:
            blob = base64.b64decode(raw, validate=True) if raw else b""
        except Exception:      # noqa: BLE001
            return {"ok": False, "error": "文件内容不是有效的 base64"}
        # 20 MB：和旧页的上传上限一致；再大就说明选错了文件
        if len(blob) > 20 * 1024 * 1024:
            return {"ok": False, "error": "文件太大了（上限 20 MB）"}
        try:
            got = E.save_attachment(slug, name, blob)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "data": {"file": got,
                                     "docs": _docs_payload(ev_slug(E, slug))}}
    if action == "gpx":
        # 导入 / 换一条轨迹。先落临时文件再解析：`parse_gpx(save=True)` 只在
        # 解析成功后才把文件拷进赛事目录，所以选错文件不会把已有轨迹弄没。
        import base64
        import tempfile

        name = str(body.get("name") or "track.gpx")
        raw = body.get("data") or ""
        if isinstance(raw, str) and raw.startswith("data:"):
            raw = raw.partition(",")[2]
        try:
            blob = base64.b64decode(raw, validate=True) if raw else b""
        except Exception:      # noqa: BLE001
            return {"ok": False, "error": "文件内容不是有效的 base64"}
        if not blob:
            return {"ok": False, "error": "空文件"}
        if len(blob) > 30 * 1024 * 1024:
            # base64 之后约 40 MB，正好撞上接口的请求体上限；客户端拦在 20 MB
            return {"ok": False, "error": "GPX 太大了（上限 20 MB）"}
        # 按内容认，不看扩展名：手机分享出来的常常叫 `无标题.gpx` 或 `1.gpx`
        head = blob[:4096].lower()
        if b"<gpx" not in head:
            return {"ok": False,
                    "error": "这个文件里没有 GPX 轨迹（开头找不到 <gpx>）"}
        s = ev_slug(E, slug)
        tmp = Path(tempfile.mkdtemp(prefix="rc-gpx-")) / "track.gpx"
        try:
            tmp.write_bytes(blob)
            try:
                E.parse_gpx(tmp, slug=s)
            except ValueError as e:
                return {"ok": False, "error": str(e)}
        except (OSError, ET.ParseError) as e:
            return {"ok": False, "error": "解析失败：%s" % e}
        return {"ok": True, "data": _track_payload(s),
                "name": name}
    if action == "gpx_del":
        # 清空轨迹：GPX 和统计一起删，只删一个会留下「没有 GPX 却还有剖面」
        s = ev_slug(E, slug)
        gone = 0
        for nm in ("track.gpx", "track_stats.json"):
            p = E._dir(s) / nm
            try:
                if p.is_file():
                    p.unlink()
                    gone += 1
            except OSError:
                pass
        if not gone:
            return {"ok": False, "error": "还没有导入轨迹"}
        return {"ok": True, "data": {"has": False, "slug": s}}
    if action == "cp":
        # 检查点表：改里程/关门、加点、删点、粘贴规程文字。四条入口写的是
        # 同一份 course.json，校验也都在 event / ingest 里，页面只管排版。
        act = str(body.get("act") or "save")
        s = ev_slug(E, slug)
        if act == "text":
            from . import ingest as I

            text = str(body.get("text") or "").strip()
            if not text:
                return {"ok": False, "error": "先粘贴规程里的检查点表"}
            ev = E.load_event(s)
            try:
                draft = I.from_text(text, ev)
            except Exception as e:      # noqa: BLE001
                return {"ok": False, "error": "这段文字读不出来：%s" % e}
            if not draft.get("segments"):
                return {"ok": False,
                        "error": "没认出 CP 表：要「CP1 仙山雅宿 10.9km 08:05」"
                                 "这样的行，整段粘贴规程里的表格最稳"}
            r = I.apply(ev, draft, by="user")
            if not r.get("ok"):
                bad = "；".join(i["msg"] for i in I.errors(
                    r.get("issues") or [])[:2])
                return {"ok": False, "error": "数据没通过校验，未写入：" + bad}
            return {"ok": True, "data": {"msg": "已导入 %d 个检查点" % r["n_segments"],
                                         "points": r["n_segments"]}}
        if act == "prev":
            # 沿用另一场（通常是上一届）的赛道：只复制，并在每段标 copy:，
            # 校验会把「请核对今年是否改线」作为待确认项记下来
            from . import ingest as I

            src = str(body.get("from") or "").strip()
            if not src:
                return {"ok": False, "error": "先选要沿用哪一场"}
            try:
                ev2 = E.load_event(s)
                draft = I.from_prev(src, ev2)
                if not (draft.get("segments") or []):
                    return {"ok": False, "error": "那一场还没有检查点表，没得沿用"}
                r = I.apply(ev2, draft, by="user")
            except (TypeError, ValueError) as e:
                return {"ok": False, "error": str(e)}
            if not r.get("ok"):
                return {"ok": False, "error": r.get("error") or "没写入"}
            return {"ok": True,
                    "data": {"msg": "已沿用 %d 段，记得核对今年有没有改线"
                                    % r["n_segments"],
                             "n": r["n_segments"]}}
        if act in ("add", "del") and not E.can_edit_cps(s):
            return {"ok": False,
                    "error": "比赛已经开始，不能再增删检查点：编号一挪，"
                             "已经记录过的到达时间就挂到别的点上了。"
                             "现在还能改里程和关门。"}
        try:
            if act == "save":
                course = E.load_course(s)
                by = {int(x.get("idx") or 0): x
                      for x in (course.get("segments") or [])}
                changes = {}
                for r in body.get("rows") or []:
                    try:
                        idx = int(r.get("idx"))
                    except (TypeError, ValueError):
                        continue
                    seg = by.get(idx)
                    if seg is None:
                        continue
                    ch = {}
                    raw_km = r.get("km")
                    if raw_km not in (None, ""):
                        try:
                            km = round(float(raw_km), 1)
                        except (TypeError, ValueError):
                            return {"ok": False, "error": "CP%d 的里程要填数字" % idx}
                        if abs(km - float(seg.get("km") or 0)) > 0.001:
                            ch["km"] = km
                    cut = str(r.get("cutoff") or "").strip().replace("：", ":")
                    if cut != str(seg.get("cutoff") or ""):
                        ch["cutoff"] = cut
                    # 只发真正改过的那几格：全表重发会把「官方海报」的
                    # 来源标记全刷成 manual，分不清哪些是自己填的
                    if ch:
                        changes[str(idx)] = ch
                if not changes:
                    return {"ok": True, "data": {"msg": "没有改动"}}
                E.set_cps(s, changes)
                return {"ok": True,
                        "data": {"msg": "已保存 %d 个点，余量已重算" % len(changes),
                                 "changed": len(changes)}}
            if act == "add":
                course = E.add_cp(s, str(body.get("name") or ""),
                                  body.get("km"), str(body.get("cutoff") or ""))
                return {"ok": True, "data": {"msg": "加了一个检查点，编号已重排",
                                             "points": len(course["segments"])}}
            if act == "del":
                try:
                    idx = int(body.get("idx"))
                except (TypeError, ValueError):
                    return {"ok": False, "error": "删第几个点没说清"}
                course = E.del_cp(s, idx)
                return {"ok": True, "data": {"msg": "删掉了，编号已重排",
                                             "points": len(course["segments"])}}
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": False, "error": f"不认识的检查点操作：{act}"}
    if action == "cp_ocr":
        # 检查点表截图 → 结构化 CP 行。走 `cpocr.parse_image`（和旧页完全
        # 同一条链路）：识别结果先过递增/合理范围校验，再交给 `ingest.apply`
        # 写盘，所以「截图 / 粘贴 / 沿用」三条入口在档案里没有区别。
        from . import cpocr
        from . import ingest as I
        from . import llm

        s = ev_slug(E, slug)
        raw = str(body.get("image") or "")
        if raw.startswith("data:"):
            raw = raw.partition(",")[2]
        if not raw:
            return {"ok": False, "error": "没收到图片"}
        try:
            ev = E.load_event(s)
            r = cpocr.parse_image(raw, str(body.get("mime") or "image/jpeg"), ev)
        except llm.LLMError as e:
            return {"ok": False, "error": e.message, "kind": e.kind}
        except ValueError as e:
            msg = str(e)
            # 没配模型不是「识别失败」，页面要指去设置
            return {"ok": False, "error": msg,
                    "kind": "config" if "配置模型" in msg else ""}
        except Exception as e:      # noqa: BLE001
            return {"ok": False, "error": "识别失败：%s" % e}
        if not r.get("segments"):
            return {"ok": False,
                    "error": "这张图里没认出 CP 行：裁到只剩表格、别带页眉页脚再试，"
                             "或者直接粘贴文字"}
        if r.get("problems"):
            return {"ok": False,
                    "error": "识别结果没通过校验，未写入："
                             + "；".join(r["problems"][:2])}
        try:
            out = I.apply(ev, {"segments": r["segments"]}, by="ocr")
        except Exception as e:      # noqa: BLE001
            return {"ok": False, "error": "写入失败：%s" % e}
        if not out.get("ok"):
            bad = "；".join(i["msg"] for i in I.errors(out.get("issues") or [])[:2])
            return {"ok": False, "error": "数据没通过校验，未写入：" + (bad or "未知原因")}
        n = out.get("n_segments") or len(r["segments"])
        return {"ok": True, "data": {"msg": "已从截图认出 %d 个检查点，核对一遍" % n,
                                     "n": n, "model": r.get("model") or ""}}
    if action == "race":
        # 赛中打点：start / pass / unpass / finish / reset。
        # 状态机与「点完最后一个 CP 自动完赛」都在 `event.set_race`。
        act = str(body.get("act") or "")
        s = ev_slug(E, slug)
        idx = body.get("idx")
        try:
            E.set_race(s, act, idx=(None if idx in (None, "") else int(idx)))
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        try:
            days = int(E.countdown(E.load_event(s))["days"])
        except Exception:      # noqa: BLE001
            days = 0
        return {"ok": True, "data": _race_payload(s, days)}
    if action == "fuel":
        # 补给假设：碳水/水/钠、自带比例、携水量、停留时间。
        # 范围校验在 `event.set_fuel`，页面把它的原话显示出来。
        s = ev_slug(E, slug)
        vals = {}
        for k in ("carb_g_h", "fluid_ml_h", "sodium_mg_h", "carry_ratio",
                  "carry_ml", "stop_min", "dropbag_stop_min"):
            v = body.get(k)
            if v not in (None, ""):
                vals[k] = v
        if not vals:
            return {"ok": False, "error": "没有要保存的补给参数"}
        try:
            E.set_fuel(s, **vals)
            fuel = E.fuel_plan(s)
        except (TypeError, ValueError) as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True,
                "data": {"msg": "已保存，下面每段该吃多少都重算了",
                         "cfg": _fuel_payload(s),
                         "totals": fuel.get("totals") or {}}}
    if action == "gear":
        # 勾选强制装备：只改 gear.md 里那一行，说明行原样保留（event.set_gear）
        try:
            idx = int(body.get("idx"))
        except (TypeError, ValueError):
            return {"ok": False, "error": "第几项不对"}
        try:
            ok = E.set_gear(slug, idx, bool(body.get("done")))
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        if not ok:
            return {"ok": False, "error": "清单里没有这一项（重新打开页面再试）"}
        g = E.gear_progress(slug)
        return {"ok": True, "data": {"done": g["done"], "total": g["total"],
                                     "missing": g["missing"][:6]}}
    if action == "new":
        # 新建赛事：只要求名字 + 日期 + 距离，其余能推就推（`event.new_event`）
        def _num(v, default=0.0):
            try:
                return float(v)
            except (TypeError, ValueError):
                return default

        try:
            ev = E.new_event(str(body.get("name") or ""),
                             str(body.get("date") or ""),
                             _num(body.get("distance_km")),
                             ascent_m=int(_num(body.get("ascent_m"))),
                             start_time=str(body.get("start_time") or "08:00"),
                             priority=str(body.get("priority") or "C"),
                             kind=str(body.get("kind") or "trail"))
        except (TypeError, ValueError) as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "data": {"slug": ev["slug"], "name": ev["name"],
                                     "msg": "已建好「%s」，接着贴 CP 表" % ev["name"]}}
    if action == "delete":
        # 删除整场（连目录一起）。不可逆，所以要求把 slug 原样传回来当确认位，
        # 不能被一条手滑的 POST 抹掉一整场比赛。
        s = str(body.get("slug") or "") or ev_slug(E, slug)
        if not s or str(body.get("confirm") or "") != s:
            return {"ok": False, "error": "删除要二次确认（把赛事标识原样传回来）"}
        try:
            gone = E.delete_event(s)
        except (TypeError, ValueError) as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "data": {"slug": gone["slug"],
                                     "msg": "已删除「%s」" % gone["short"]}}
    if action == "trip":
        # 行程的增 / 删 / 补地址。地址解析要联网（高德），失败也照存文字——
        # 不能因为定位没成功就把用户订好的酒店信息丢掉。
        act = str(body.get("act") or "add")
        s = ev_slug(E, slug)
        try:
            if act == "add":
                item = E.trip_add(s, str(body.get("kind") or "other"),
                                  str(body.get("at") or ""),
                                  str(body.get("label") or ""),
                                  str(body.get("place") or ""))
                msg = "已加进行程"
                if item.get("kind") in E.BOOKING_KINDS:
                    msg += "，这一类不用再催预订了"
                if str(body.get("place") or "").strip() and not item.get("lat"):
                    msg += "；地址没定位到（写具体一点，或确认配了高德 Key）"
            elif act == "geo":
                got = E.trip_geo(s, int(body.get("idx")),
                                 str(body.get("place") or ""))
                msg = ("已定位，赛道图上会标出来" if got and got.get("lat")
                       else "地址还是没定位到（写具体一点，比如「彭州市 白鹿镇」）")
            elif act == "del":
                if not E.trip_del(s, int(body.get("idx"))):
                    raise ValueError("这条行程已经不存在了")
                msg = "已删除这条行程"
            else:
                raise ValueError(f"不认识的行程操作：{act}")
        except (TypeError, ValueError) as e:
            return {"ok": False, "error": str(e)}
        # 填了航班/住宿会连带把那一类预订标成已订，所以两样一起回
        return {"ok": True, "data": {"msg": msg,
                                     "trips": _trips_payload(s),
                                     "bookings": _bookings_payload(s)}}
    if action in ("gear_add", "gear_del"):
        # 清单条目的增删。勾选还是走原来的 "gear"（只改一行，解析快）
        s = ev_slug(E, slug)
        try:
            if action == "gear_add":
                items = E.gear_add(s, str(body.get("text") or ""))
                msg = "加了一条"
            else:
                items = E.gear_del(s, int(body.get("idx")))
                msg = "删掉了"
        except (TypeError, ValueError) as e:
            return {"ok": False, "error": str(e)}
        g = E.gear_progress(s)
        return {"ok": True, "data": {"msg": msg, "items": items[:40],
                                     "done": g["done"], "total": g["total"],
                                     "missing": g["missing"][:6]}}
    if action == "booking":
        # 标「已订 / 不用提醒」或「仍需提醒」。按类型，不按行程下标（会漂）。
        kind = str(body.get("kind") or "")
        done = bool(body.get("done"))
        try:
            E.set_booking_done(slug, kind, done)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "data": {"kind": kind, "booked": done}}
    if action in ("status", "meta"):
        # 赛事设置：状态 + 起跑时间。两样都走 `event.set_target` 的校验，
        # 空值表示「这一项不改」（页面只发改过的）
        st = str(body.get("status") or "").strip()
        stime = str(body.get("start_time") or "").strip()
        if not st and not stime:
            return {"ok": False, "error": "没有要改的内容"}
        try:
            ev = E.set_target(slug, status=st or None, start_time=stime or None)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        cd = E.countdown(ev)
        return {"ok": True, "data": {"slug": ev["slug"],
                                     "status": ev.get("status") or "",
                                     "status_cn": E.STATUS_CN.get(
                                         ev.get("status"), ""),
                                     "start_time": ev.get("start_time") or "",
                                     "days": cd["days"],
                                     "msg": "已保存"}}
    return {"ok": False, "error": f"不支持的操作：{action}"}


def account_home() -> dict:
    """账号页：登录状态 + 昵称。只读本机配置，外加一次 `/v1/me`（拿昵称）。

    `configured=False` 时页面先说「还没有服务器地址」，而不是给一个点了没反应的
    登录按钮——没有地址的话 `send_code` 一定失败。
    """
    from . import account as AC

    st = AC.state()
    nick, perr = "", ""
    if st.get("logged_in"):
        try:
            me = AC.me() or {}
            if me.get("ok"):
                nick = str(me.get("nickname") or "")
                # 顺手缓存：一图流署名要离线可用，不能让导出时再请求 /v1/me
                AC.remember_nickname(nick)
            else:
                perr = str(me.get("error") or "")
        except Exception as e:      # noqa: BLE001 - 网络坏了也要能打开这页
            perr = f"{type(e).__name__}: {e}"
    return {
        "ok": True,
        "logged_in": bool(st.get("logged_in")),
        "label": str(st.get("label") or ""),
        "hint": str(st.get("hint") or ""),
        "nickname": nick,
        "profile_error": perr,
        "base": str(st.get("base") or ""),
        "configured": bool(st.get("base")),
        "note": "令牌只存在这台手机里，不上传。换手机重新登录就能找回小组和榜单。",
    }


def account_action(action: str, payload: dict) -> dict:
    """发码 / 登录 / 改昵称 / 退出 / 注销。

    两层返回（外层 ok＝请求跑通，内层 data＝平台结果）：发码成功时会带
    `dev_code`（内测渠道会回显验证码），失败时带平台原话。
    """
    from . import account as AC

    body = payload or {}
    if action == "send":
        acct = str(body.get("account") or "").strip()
        r = AC.send_code(acct)
        if not r.get("ok"):
            return {"ok": False, "error": str(r.get("error") or "发送失败")}
        return {"ok": True, "data": {
            "dev_code": str(r.get("dev_code") or ""),
            "channel": str(r.get("channel") or ""),
            "notice": str(r.get("notice") or ""),
            "account": acct}}
    if action == "login":
        r = AC.verify(str(body.get("account") or ""),
                      str(body.get("code") or ""),
                      str(body.get("nickname") or ""))
        if not r.get("ok"):
            return {"ok": False, "error": str(r.get("error") or "登录失败")}
        return {"ok": True, "data": {"label": str(r.get("label") or "")}}
    if action == "nickname":
        r = AC.set_nickname(str(body.get("nickname") or ""))
        if not r.get("ok"):
            return {"ok": False, "error": str(r.get("error") or "改名失败")}
        return {"ok": True, "data": {"nickname": str(body.get("nickname") or "")[:16]}}
    if action == "logout":
        AC.logout()
        return {"ok": True, "data": {}}
    if action == "delete":
        # 注销是不可恢复的：服务端要 confirm=1，页面自己做两步确认。
        if str(body.get("confirm") or "") != "1":
            return {"ok": False, "error": "注销需要确认"}
        r = AC.delete_account()
        if not r.get("ok"):
            return {"ok": False, "error": str(r.get("error") or "注销失败")}
        return {"ok": True, "data": {}}
    return {"ok": False, "error": f"不支持的操作：{action}"}


def posture_home() -> dict:
    """体态评估页：动作清单 + 当前这一轮的判读 + 方案 + 趋势 + 历史。

    只读本地（动作表是常量，判读记录在 `posture.json`），毫秒级。判读本身
    是另一个接口——一次要等模型几秒，混在这里会让整页跟着转圈。
    """
    from . import llm
    from . import posture as P
    from . import posturestore as PS

    try:
        _cfg = llm.public_config() or {}
    except Exception:      # noqa: BLE001 - 配置坏了也要能打开这页
        _cfg = {}
    cur = PS.current()
    hist = PS.load()["history"][:12]
    rows = []
    for r in cur:
        txt, lvl = P.brief(r)
        rows.append({**{k: r.get(k) for k in
                        ("move", "name", "checks", "shot_quality", "coverage",
                         "observed", "note", "via")},
                     "brief": {"text": txt, "level": lvl}})
    return {
        "ok": True,
        "moves": P.moves_payload(),
        "groups": list(P.GROUPS),
        "current": rows,
        "plan": P.plan(cur),
        "trend": P.trend(PS.load()["history"]),
        "history": [{"at": h.get("at") or "", "move": h.get("move") or "",
                     "name": h.get("name") or "",
                     "brief": {"text": P.brief(h.get("result") or {})[0],
                               "level": P.brief(h.get("result") or {})[1]}}
                    for h in hist],
        "enabled": bool(llm.is_enabled()),
        "configured": bool(_cfg.get("configured")),
        "model": str(_cfg.get("model") or ""),
        "today": dt.date.today().isoformat(),
        # 顺手给一份「评估说明」，页面不用自己编
        "note": "一张照片只评一个动作、一个角度。照片只用于这一次判读，不存本机。",
    }


def posture_assess(payload: dict) -> dict:
    """一张照片 + 一个动作 → 判读，并把结果记进本机历史。

    两层返回：外层 `ok` 是这次请求跑通没有，内层 `data` 是判读结果。
    `posture.assess` 失败时带的是人话（哪一步没成、可以怎么办），
    原样给页面显示，别在这里包一层「评估失败」。
    """
    import base64

    from . import llm
    from . import posture as P
    from . import posturestore as PS

    body = payload or {}
    move = str(body.get("move") or "").strip()
    if move not in P.MOVES:
        return {"ok": False, "error": "未知动作"}
    raw = body.get("image") or ""
    if isinstance(raw, str) and raw.startswith("data:"):
        head, _, raw = raw.partition(",")          # 页面偶尔会直接丢 dataURL 过来
        if "base64" not in head:
            raw = ""
    try:
        blob = base64.b64decode(raw, validate=True) if raw else b""
    except Exception:                              # noqa: BLE001
        return {"ok": False, "error": "照片不是有效的 base64"}
    # 6 MB：1280px 的 JPEG 通常 200–400 KB，超过这个数说明客户端没压缩，
    # 再往上发只会让上游超时——不如直接说清楚。
    if not blob:
        return {"ok": False, "error": "没收到照片"}
    if len(blob) > 6 * 1024 * 1024:
        return {"ok": False, "error": "照片太大了（超过 6 MB），换一张或先裁剪"}
    mime = str(body.get("mime") or "image/jpeg").split(";")[0].strip()
    if not mime.startswith("image/"):
        mime = "image/jpeg"
    try:
        res = P.assess(raw, move, str(body.get("note") or ""), mime)
    except llm.LLMError as e:
        d = e.as_dict()
        d["error"] = (d.get("error") or "模型调用失败") + \
            "。确认这个模型支持图片输入（deepseek-v4.1-flash / mimo-v2.5 / kimi-k3）"
        return {"ok": False, **d}
    except ValueError as e:
        return {"ok": False, "kind": "data", "error": str(e)}
    try:
        PS.save_result(move, res)
    except Exception:                              # noqa: BLE001
        pass                                       # 存历史失败不该让判读白跑
    txt, lvl = P.brief(res)
    return {"ok": True, "data": {"result": res,
                                 "brief": {"text": txt, "level": lvl}}}


def posture_clear() -> dict:
    """清空本机的判读记录（照片本来就没存）。"""
    from . import posturestore as PS

    PS.clear()
    return {"ok": True}


def training() -> dict:
    """高驰课表导入：授权状态 + 最近的导入记录。

    只读：预览/导入都是 `training_action`。授权状态来自本地 token，不联网。
    """
    from . import trainingui as T

    out = T.status_payload()
    try:
        out["recent"] = T.recent_payload()
    except Exception as e:      # noqa: BLE001 - 记录坏了不该让整页打不开
        out["recent"] = []
        out["recent_error"] = f"{type(e).__name__}: {e}"
    return out


def training_action(action: str, payload: dict) -> dict:
    """预览 / 导入 / 核对 / 授权。

    返回**两层**：外层 `ok` 是「这次请求有没有跑通」，内层 `data` 是操作结果。
    混成一层的话，「导入结果待核对」这种业务状态会被当成请求失败，页面就拿不到
    `uncertain` 与逐条明细了（`api/client` 见到 ok:false 直接抛）。
    """
    from . import appapi as A
    from . import trainingui as T

    body = payload or {}
    if action == "preview":
        p = T.preview_payload(str(body.get("source_date") or ""),
                              str(body.get("sport") or "auto"),
                              str(body.get("destination") or "calendar"),
                              str(body.get("date") or ""),
                              bool(body.get("no_intensity")))
        if not p.get("ok"):
            return {"ok": False, "error": str(p.get("error") or "预览失败")}
        return {"ok": True, "data": p}
    if action == "auth":
        return {"ok": True, "data": T.start_auth()}
    if action in ("submit", "check"):
        out = A.coros_workout_submit(str(body.get("preview_id") or ""),
                                     action == "check")
        return {"ok": True, "data": out}
    if action == "recheck":
        return {"ok": True, "data": A.coros_workout_check(
            str(body.get("import_key") or ""))}
    return {"ok": False, "error": f"不支持的操作：{action}"}


def privacy() -> dict:
    """隐私说明的正文（静态）。旧页与 SPA 页读的是 `privacytext` 同一份。"""
    from . import privacytext as PT

    return {"ok": True, "title": PT.TITLE, "lede": PT.LEDE, "chip": PT.CHIP,
            "sections": PT.sections()}


def sports() -> dict:
    """运动设置的表单值（心率阈值 / FTP / 骑行模板 / 区间名称）。

    只读本地 `config.json`，不联网。形状由 `sports.settings_payload()` 决定，
    POST 回来时用同一份键名喂 `sports.save_settings()`——所以校验（上下限、阈值
    必须小于最大心率、区间名称要五个）只有 Python 那一份，页面不重复。
    """
    from . import sports as S

    try:
        return {"ok": True, "values": S.settings_payload()}
    except Exception as e:      # noqa: BLE001 - 配置坏了也要能把页面打开
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def sports_save(values: dict) -> dict:
    """保存运动设置。返回保存后的完整值，页面不用自己拼「刚存进去的是什么」。"""
    from . import sports as S

    try:
        # 表单里空着的是「不设置」，不能变成字符串 "None"
        clean = {str(k): ("" if v is None else str(v))
                 for k, v in (values or {}).items()}
        S.save_settings(clean)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    except OSError as e:
        return {"ok": False, "error": f"配置写不进去：{e}"}
    return {"ok": True, "values": S.settings_payload()}


def plan_check(date: str, items=None, rest: bool = False, note: str = "") -> dict:
    """编辑器保存前的一次校验（不落盘）。规则在 `planedit.clean_day` 一处。"""
    from . import planedit as PE

    try:
        day = PE.check_day(date, items, rest=rest, note=note)
    except (ValueError, TypeError) as e:
        return {"ok": False, "error": str(e) or "这一天的安排不合法"}
    return {"ok": True, "day": day}


def _plan() -> dict:
    A, _, _ = _deps()
    try:
        return A.plan(False, fetch_missing=False) or {}
    except Exception:      # noqa: BLE001 - 计划坏了不该让同步整体失败
        return {}


def _close(store) -> None:
    try:
        store.conn.close()
    except Exception:      # noqa: BLE001
        pass

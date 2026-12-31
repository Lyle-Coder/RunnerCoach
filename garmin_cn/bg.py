# -*- coding: utf-8 -*-
"""后台补传：把本地库里还没传上去的组数据补发一次。

原生侧 JobScheduler 每 6 小时唤起一次，App 回到前台再补一次（nudge）。
入口只有 `catch_up()`，别在别处另写一套上报逻辑——小组上报的规则
（首轮 30 天、之后 14 天、地图与动态是全量覆盖）都在 `group.report_group`，
这里只负责「什么时候调、调几次、失败怎么记」。

为什么也顺手去佳明拉数据
------------------------
以前不拉：后台拉佳明得有会话，而 JWT 几小时就失效、项目刻意不存密码，
后台硬拉多数时候卡在 401，还要多背一份重登与验证码分支。

现在有了官方 API key 就不同了：key 几十天到一年有效、换 token 不需要人，
后台完全可以自己把数据拉回来——这才有了「跑完没多久手机自己弹一条」。
仍然守两条规矩：
1. **跟云账号解耦**：拉数据只需要会话或 key，没登录云账号（没进组）也照拉，
   否则「不在组里的人」永远只有打开 App 才能更新；
2. **每 10 分钟最多拉一次**（`BG_SYNC_GAP`），失败不重试、不写错误日志——
   佳明限流和手机电量都要顾，网络回来了下一轮自然会补上。

隐私口径
--------
地图格子只在本地缓存明确记着「这个组开着」时才发（`group._map_on`）。
缓存是 None（这台设备从没进过这个组的页面）时，这里**先拉一次 detail
补缓存**，而不是默认当成开着——宁可少传，也不能因为一个后台任务把位置
悄悄传上去。

关于 `_client()`：这里会建一个**不带账号密码**的客户端，只为了在补传时
给缺失的活动补抓明细（足迹格子是从明细的轨迹算出来的，见
`group._ensure_detail`）。它不会去登录：没有会话就直接放弃，失败只记 diag。
后台没有输入验证码的地方，密码登录在佳明那边也过不了，所以这条线永远
不会变成「后台偷偷用你的密码登录」。
"""
from __future__ import annotations

import datetime as dt
import threading

__all__ = ["catch_up", "status", "KEY_AT", "KEY_RES", "MIN_GAP"]

# 同进程互斥：JobService 与前台页面可能同时触发。Python 侧只有一个
# runtime（Chaquopy 的 Python 是进程级单例），所以内存锁足够。
_LOCK = threading.Lock()

KEY_AT = "bg_last_at"          # 上次真正跑完的时间（ISO）
KEY_RES = "bg_last_res"        # 上次结果，形如 "2/2"
KEY_NEWS = "news_at_"          # 每组一个：通知游标（unix 秒），拼组 id

# 距上次不到这么久就跳过。前台来回切不该反复上报：一次全量覆盖虽然幂等，
# 但白耗流量，队友的榜单也会被无谓刷新。
MIN_GAP = 20 * 60


def status(store) -> dict:
    """上次补传的时间和结果，给「诊断日志」/设置页显示。

    只读本地 meta，不联网。没跑过时返回空字段，由界面决定怎么说。
    """
    try:
        at = store.get_meta(KEY_AT) or ""
        res = store.get_meta(KEY_RES) or ""
    except Exception:      # noqa: BLE001 - 读不到就当没跑过
        at, res = "", ""
    return {"ok": True, "at": at, "result": res,
            "due": _due(at)}


# 「今早该提醒一句」的记账键。两个都要：
#   NOTICE_DAY —— 今天发过就不要再发（一天一条封顶）
#   SEEN_DAY   —— 用户今天已经打开过页面，那就不用再叫他（发了是噪音）
NOTICE_DAY = "bg_notice_day"
SEEN_DAY = "app_seen_day"
# 只在早上这个窗口发。「该跑步了」在下午三点弹出来，对已经跑过或已经放弃
# 今天的人来说都是笑话；夜里弹更是纯粹的骚扰。
NOTICE_FROM, NOTICE_TO = 6, 10

# 「跨年看年报」：12 月 31 日晚 22 点以后弹一条。窗口留到午夜（22:00–23:59），
# 一年只提醒一次（`bg_year_notice` 记年份）；和早安提醒共用 `notice` 字段，
# 原生只负责弹，不改 Android 侧。
YEAR_NOTICE_KEY = "bg_year_notice"
YEAR_NOTICE_FROM, YEAR_NOTICE_TO = 22, 24
YEAR_NOTICE_MD = (12, 31)


def _coach_notice(store, day: str) -> dict | None:
    """今天早上要提醒的那一句，没有就返回 None。

    只回答一个问题：**今天该练什么**。休息日、已经练完、数据不足这三种都
    不发——那不是提醒，是打扰。真正的重活（算恢复度、排课表）都在
    `coach.brief` 里，这里只裁一句话出来。
    """
    now = dt.datetime.now()
    if not (NOTICE_FROM <= now.hour < NOTICE_TO):
        return None
    try:
        if str(store.get_meta(NOTICE_DAY) or "") == day:
            return None
        if str(store.get_meta(SEEN_DAY) or "") == day:
            return None
    except Exception:      # noqa: BLE001 - 记账读不到就照发，别漏提醒
        pass

    try:
        from . import coach, metrics

        out = _notice_of(coach.brief(metrics.derive(store, day)))
    except Exception:      # noqa: BLE001 - 算不出来就不发，不能因为通知拖垮补传
        return None
    if out is None:
        return None
    try:
        store.set_meta(NOTICE_DAY, day)
    except Exception:      # noqa: BLE001
        pass
    return out


def _notice_of(brief: dict) -> dict | None:
    """从今日简报里裁出通知该说的那一句；说明白点：哪些情况**不该**发。

    抽成纯函数是为了能直接测：`_coach_notice` 要现算恢复度，测试没法注入
    一个「今天是休息日」的场景。
    """
    s = brief.get("session") or {}
    kind = str(s.get("type") or "").strip()
    # 这几种都不该弹：「休息」是让人别练，弹出来只会让人以为有安排；
    # 「已完成 / 已训练」是今天已经练过了；「数据不足」是没同步上，弹了也没内容。
    # 注意 coach 这两类措辞并不统一（"课表已完成" / "今日已训练"），
    # 只判「已完成」会漏掉后者。
    if (not kind) or any(k in kind for k in ("休息", "已完成", "已训练", "数据不足")):
        return None

    bits = [x for x in (str(s.get("duration") or "").strip(),
                        str(s.get("intensity") or "").strip())
            if x and x != "—"]
    why = str(s.get("why") or "").split("。")[0].strip()
    body = " · ".join(bits)
    if why:
        body = (body + "。" if body else "") + why + "。"

    return {"title": kind[:40], "body": body[:140], "kind": "coach"}


def _year_notice(store, day: str, now: dt.datetime | None = None) -> dict | None:
    """12 月 31 日晚 22 点：告诉用户「年报已就绪」。

    一年只发一条，窗口 22:00–23:59（`YEAR_NOTICE_FROM/TO`）；日期和年份从
    本机时间与 `day` 取。`now` 只给测试注入时间，平时不传。返回的 dict 和
    早安提醒同一个形状（title/body/kind），前端走同一个 `notice` 通道。
    """
    now = now or dt.datetime.now()
    if (now.month, now.day) != YEAR_NOTICE_MD:
        return None
    if not (YEAR_NOTICE_FROM <= now.hour < YEAR_NOTICE_TO):
        return None
    try:
        year = int(str(day)[:4])
    except (TypeError, ValueError):
        year = now.year
    try:
        if str(store.get_meta(YEAR_NOTICE_KEY) or "") == str(year):
            return None
    except Exception:      # noqa: BLE001 - 记账读不到就照发，别漏提醒
        pass
    try:
        store.set_meta(YEAR_NOTICE_KEY, str(year))
    except Exception:      # noqa: BLE001
        pass
    return {"title": f"{year} 年报已就绪",
            "body": "12 屏，回顾这一年的跑步。点开直接翻开看看。",
            "kind": "year", "path": "/year"}


def catch_up(store=None, today: str | None = None, force: bool = False) -> dict:
    """补传一轮。失败不抛，异常一律落 diag 并返回 ok=false。

    `force=True` 跳过「刚跑过」的节流，只给手动验证用。
    `store` 传进来就用它（调用方负责关），不传就自己开自己关。
    """
    if not _LOCK.acquire(blocking=False):
        return {"ok": True, "skip": "busy"}
    try:
        return _run(store, today, force)
    except Exception as e:      # noqa: BLE001 - 后台任务不能崩
        from . import diag

        diag.log_exc("bg.catch_up", e)
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    finally:
        _LOCK.release()


# ---------------------------------------------------------------- 内部
def _due(at: str) -> bool:
    """距上次够久了就该跑。时间解析不了（老库/被改坏）按该跑处理。"""
    if not at:
        return True
    try:
        last = dt.datetime.fromisoformat(str(at))
    except ValueError:
        return True
    return (dt.datetime.now() - last).total_seconds() >= MIN_GAP


def _run(store, today: str | None, force: bool) -> dict:
    from . import account
    from . import diag
    from . import group as G
    from .store import Store

    own = store is None
    if own:
        from . import appapi as A

        store = Store(A.DB)
    try:
        day = today or dt.date.today().isoformat()
        # 12/31 晚 22 点那条「年报已就绪」：和云账号、节流都无关，下面每个
        # 出口都先过一遍 `_attach`，别让「没登录小组」把这条提醒吞掉。
        ynot = None
        try:
            ynot = _year_notice(store, day)
        except Exception as e:      # noqa: BLE001 - 提醒算不出来不能拖垮补传
            diag.log_exc("bg.year_notice", e)

        def _attach(out: dict) -> dict:
            if ynot and not out.get("notice"):
                out["notice"] = ynot
            return out

        # **先拉数据，再看有没有云账号。**
        # 以前这里是「没登录就 return」，于是没进组 / 没登录云账号的机器后台
        # 一步都不跑——表现就是「只有打开 App 才更新」。拉佳明需要的是会话或
        # API key，跟云账号没关系，这两件事不该绑在一起。
        # 拉一次（可能被 10 分钟闸挡掉，也可能首页刚拉过）。**拉没拉成功
        # 与「要不要弹跑完提醒」是两个问题**：提醒看的是库里有没有一条
        # 「刚跑完、还没通知过」的跑步，见 `_pending_run()`。
        _try_sync(store)
        run_new = _pending_run(store)

        if not account.logged_in():
            # 没登录就没有组可补传，静默跳过：这不是错误，不该写日志。
            # 但跑完提醒、年报提醒跟云账号无关，还是要带出去。
            return _with_run(store, _attach({"ok": True, "skip": "no_account"}),
                             run_new, force)

        # 先看一眼有没有「替别人登录」的任务：这个不受 _due 节流影响，
        # 只在服务器显式把这台设备设成中转机时才有任务（否则 403，静默跳过）。
        relay_info = {}
        try:
            from . import relay as R

            relay_info = R.poll()
        except Exception:      # noqa: BLE001 - 中转失败不能挡住正常补传
            relay_info = {}

        at = store.get_meta(KEY_AT) or ""
        if not force and not _due(at):
            # 节流只是「这一轮不用再上报」，但手上这条跑完提醒还得带出去：
            # 周期性任务（force=False）会真的弹，用户不必等到下一轮。
            return _with_run(store, _attach({"ok": True, "skip": "recent",
                                             "at": at, "relay": relay_info}),
                             run_new, force)

        # 小米体重：趁这一轮顺手把会话续一下。App 不是每天开，`passToken`
        # 靠「隔段时间回 serviceLogin 换一次票」活着；这里 12 小时最多一次，
        # 失败只记账不打扰（有退避，见 mi.keepalive）。
        # **必须放在拉小组之前**：原先排在 `G.groups()` 的 ok 检查之后，组的
        # token 一过期就直接 return，小米票据也跟着没人续——两条完全不相关的
        # 凭据被绑在了一起，用户看到的是「隔一阵体重就要重新授权」。
        try:
            from . import appapi as A
            from . import mi as MI

            MI.keepalive(A.HOME, store=store)
        except Exception as e:      # noqa: BLE001 - 续期失败不能挡住补传
            diag.log_exc("bg.mi_keepalive", e)

        lst = G.groups()
        if not lst.get("ok"):
            # token 过期也会走到这里。不写 KEY_AT：失败不该把节流推后，
            # 否则用户重登后要等 20 分钟才轮到下一轮。
            # 拉不到组不影响「我刚跑完」这件事，提醒照样带出去。
            return _with_run(store, _attach({
                                 "ok": False,
                                 "error": lst.get("error") or "拉不到小组列表"}),
                             run_new, force)

        # 界面覆盖包：和代码包同一个地址、同一个「下次生效」语义，但它只有
        # CSS，所以可以放心在有网的时候悄悄取（改动下一次加载页面就生效）。
        try:
            from . import uipack as UI

            UI.refresh_async()
        except Exception as e:      # noqa: BLE001 - 拿不到就继续用包里那份
            diag.log_exc("bg.uipack", e)

        gids = [int(x["id"]) for x in (lst.get("groups") or []) if x.get("id")]
        names = {int(x["id"]): str(x.get("name") or "小组")
                 for x in (lst.get("groups") or []) if x.get("id")}
        # 上报时补抓活动明细需要一个客户端。**必须在这里建**：足迹格子是
        # 从活动明细里的轨迹算出来的，而后台同步从来不抓明细——不传 client
        # 的话，绝大多数人（只有后台同步、不点活动卡）的足迹永远是空的。
        #
        # 只在**本地确实有会话**时才建：没登录佳明（只用高驰）的人没必要
        # 每 20 分钟撞一次 AuthError 往诊断里写一条。`_garmin_session_ok()`
        # 只读 cookie 文件不联网。API key 那条路由 `group._ensure_detail`
        # 自己判断，跟这里无关。
        _client = None
        try:
            from . import appapi as _A

            if _A._garmin_session_ok():
                _client = _A._client()
        except Exception as e:      # noqa: BLE001 - 没登录/离线都照常上报
            diag.log_exc("bg.group_client", e)
            _client = None
        sent = failed = 0
        for gid in gids:
            try:
                _prime_map(store, gid, day)
                r = G.report_group(store, gid, day, first=not G.seen(gid, store),
                                   client=_client)
                if r.get("ok"):
                    sent += 1
                else:
                    failed += 1
            except Exception as e:      # noqa: BLE001 - 一个组坏了不耽误别的组
                diag.log_exc(f"bg.report:{gid}", e)
                failed += 1

        # 队列里还压着更早失败的行，顺手再试一次（没到退避时间的会自动跳过）
        try:
            G.flush(store, day)
        except Exception as e:      # noqa: BLE001
            diag.log_exc("bg.flush", e)

        # 通知：拉「跟我有关」的新东西，原生拿它发系统通知。
        # 放在上报之后：上报失败的组，通知同样发不出去（同一套 token），
        # 先报数据再谈提醒，顺序上不吃亏。
        news: list[dict] = []
        for gid in gids:
            try:
                news.extend(_news_of(store, gid, names.get(gid, "小组")))
            except Exception as e:      # noqa: BLE001 - 通知拉不到不影响上报
                diag.log_exc(f"bg.news:{gid}", e)

        stamp = dt.datetime.now().isoformat(timespec="seconds")
        try:
            store.set_meta(KEY_AT, stamp)
            store.set_meta(KEY_RES, f"{sent}/{len(gids)}")
        except Exception:      # noqa: BLE001 - 记账失败不影响本次已传上去的数据
            pass
        # 原生拿 run_new 发「刚跑完」通知。放在 news 之外单列：一个是组里的
        # 社交消息，一个是自己的运动记录，两者不该混在同一个数组里。
        # 今早该练什么。和 news 分开一个字段：一个是"别人干了什么"，
        # 一个是"我该干什么"，客户端要分渠道、分优先级处理。
        notice = None
        try:
            notice = _coach_notice(store, day)
        except Exception as e:      # noqa: BLE001
            diag.log_exc("bg.notice", e)
        # 早安提醒（6–10 点）和年报送达（12/31 22 点）时段不重叠，正常不会
        # 同时命中；万一撞上，早安提醒优先，空着才由 `_attach` 补 year notice。
        return _with_run(store, _attach({"ok": True, "groups": len(gids),
                                         "sent": sent, "failed": failed,
                                         "at": stamp, "news": news,
                                         "notice": notice}),
                         run_new, force)
    finally:
        if own:
            try:
                store.conn.close()
            except Exception:      # noqa: BLE001
                pass


# 后台拉佳明的最小间隔（秒）。后台任务本身 15 分钟一轮（JobScheduler 的下限），
# 这里再留 10 分钟的余量：nudge（回前台）与周期任务撞在一起时不会连着打两次。
# 佳明的个人 API 有速率限制，太密会被 429。
BG_SYNC_GAP = 10 * 60
# 后台和首页各有各的节流戳。**不能共用一个写入口**：后台每 15 分钟就刷新
# 一次的话，用户打开 App 时永远落在「刚同步过」的窗口里，首页那次同步被
# 一直挡掉——表现就是「打开软件不自动更新，还得手拉」。
# 读的时候两个都看：首页刚拉过，后台这一轮就不必再拉一遍（同一次打开里
# 页面和 nudge 会挨着触发，不合并就是双倍请求）。反过来后台拉过不影响
# 首页——首页只有 3 分钟闸，以用户当下的数据为准。
BG_SYNC_META = "bg_sync_at"
PAGE_SYNC_META = "auto_sync_at"


def _last_pull(store) -> float:
    """最近一次「任何通道」拉过佳明云的时间戳，读不到就当 0。"""
    newest = 0.0
    for k in (BG_SYNC_META, PAGE_SYNC_META):
        raw = str(store.get_meta(k) or "")
        try:
            newest = max(newest, dt.datetime.strptime(
                raw, "%Y-%m-%d %H:%M:%S").timestamp())
        except ValueError:
            continue
    return newest


def _try_sync(store) -> dict | None:
    """后台拉一次佳明云（今天）。

    这是「跑完一段时间后手机自己弹一条」的唯一实现方式：佳明不给我们 Push
    （那要 Business 档 + 法人实体），只能自己按周期去问。周期越短越接近实时，
    但受限于 JobScheduler（最小 15 分钟）和佳明限流。

    失败一律返回 None：会话过期是常态，不该每小时往诊断里写一条错误。

    **返回值不再用来决定要不要通知**（以前是 `r["run"] if r["new"]`）。原因
    见 `_pending_run()`：`new` 是「这一轮新入库几条」，而首页同步会先把活动
    写进库，等到后台这一轮拉的时候 `new` 已经是 0 了。
    """
    from . import appapi as A

    now = dt.datetime.now()
    if now.timestamp() - _last_pull(store) < BG_SYNC_GAP:
        return None

    try:
        # sync_all 会按「配了哪个源」依次拉：佳明 / 高驰 / Keep。
        # 它内部自己开 Store、自己算新增数，这里只管节流。
        r = A.sync_all(days=1)
    except Exception:      # noqa: BLE001 - 离线/会话过期都走这里
        try:
            store.set_meta(BG_SYNC_META, "")
        except Exception:
            pass
        return None
    try:
        store.set_meta(BG_SYNC_META, now.strftime("%Y-%m-%d %H:%M:%S"))
    except Exception:
        pass
    return r


# 「已经弹过跑完提醒」的那条活动 id。游标只在这条真的会被弹出去时推进。
NOTIFY_RUN_META = "notify_run"


def _pending_run(store) -> dict | None:
    """库里有一条「刚跑完、还没通知过」的跑步就返回它。

    为什么不能只看「这一轮拉到了几条新活动」（以前的做法）
    --------------------------------------------------
    首页自动同步（`serve._auto_sync`）也会拉数据，而且写的是同一套时间戳。
    于是最典型的顺序是：

        跑完 → 打开 App 看一眼 → 首页把活动拉进库 → 后台这一轮被 10 分钟闸
        挡掉，或者拉到时 `new` 已经是 0 → `run_new` 永远为空 → 不弹通知。

    用户看到的就是「数据明明同步到了，通知一条都没有」。所以判据改成
    **库里有没有一条「3 小时内结束、还没通知过」的跑步**，跟谁拉进来的无关。

    游标按 activity_id 存：换一条活动才会再弹一次，同一条不会重复打扰。
    """
    from . import appapi as A

    try:
        run = A._latest_run(store)
    except Exception:      # noqa: BLE001 - 读不到就当作没有
        return None
    if not run:
        return None
    # 再卡一道日期：`_latest_run` 只在**有 start_ts** 时才判 3 小时窗，
    # 高驰 / Keep 的记录没有 start_ts，那道窗会被整个跳过——第一次跑这个
    # 判据时就会把上周的跑步弹成「刚跑完」。日期按本地算，昨天也算：
    # 23:50 跑完、00:10 才同步的情况是真实的。
    try:
        today = dt.date.today()
        d = dt.date.fromisoformat(str(run.get("date") or "")[:10])
        if (today - d).days > 1:
            return None
    except ValueError:
        return None       # 日期读不出来就别赌
    aid = str(run.get("aid") or "")
    try:
        done = str(store.get_meta(NOTIFY_RUN_META) or "")
    except Exception:      # noqa: BLE001
        done = ""
    if aid and aid == done:
        return None
    return run


def _with_run(store, out: dict, run_new: dict | None, force: bool) -> dict:
    """把「刚跑完」挂到补传结果上，并决定要不要推进游标。

    **只有会真的弹出来的那一轮才推进**：`SyncJob` 对 nudge（`force=True`）
    刻意不弹跑完提醒（用户正回到前台，页面已经刷新过了），所以 nudge 这一轮
    绝不能把游标吃掉——否则用户在 App 里瞄一眼，这条提醒就永久丢了。
    """
    if not run_new:
        return out
    out["run_new"] = run_new
    if not force:
        try:
            store.set_meta(NOTIFY_RUN_META, str(run_new.get("aid") or ""))
        except Exception:      # noqa: BLE001 - 游标记不下最多再弹一次，不影响数据
            pass
    return out


def _news_of(store, gid: int, gname: str) -> list[dict]:
    """拉一次「跟我有关的新东西」，顺手把游标推到现在。

    第一次（本地没有游标）只记时间、不返回条目：装完就弹一屏三个月前的
    评论，用户第一件事就是把通知关掉。
    """
    from . import group as G

    key = KEY_NEWS + str(int(gid))
    try:
        since = int(store.get_meta(key) or 0)
    except Exception:      # noqa: BLE001 - 游标读不出来就当第一次
        since = 0

    r = G.news(gid, since)
    if not r.get("ok"):
        return []

    out: list[dict] = []
    if since:
        for c in (r.get("comments") or []):
            out.append({"gid": int(gid), "gname": gname, "kind": "comment",
                        "by": str(c.get("by") or "队友"),
                        "text": str(c.get("text") or ""),
                        "on_my_act": bool(c.get("on_my_act")),
                        "at": int(c.get("at") or 0)})
        for c in (r.get("challenges") or []):
            out.append({"gid": int(gid), "gname": gname, "kind": "challenge",
                        "by": str(c.get("by") or "队友"),
                        "title": str(c.get("title") or "新赛事"),
                        "ckind": str(c.get("kind") or ""),
                        "at": int(c.get("at") or 0)})
        # 队友今天的运动。服务端只给「活动日期 = 今天」的，补传历史不会触发。
        # `sport`（run/ride/walk）决定动词：骑行不能说成「跑了」；`text` 是
        # 服务端拼好的整句，客户端优先用它，改措辞不用发 APK。
        for c in (r.get("acts") or []):
            out.append({"gid": int(gid), "gname": gname, "kind": "act",
                        "by": str(c.get("by") or "队友"),
                        "sport": str(c.get("kind") or ""),
                        "sport_name": str(c.get("kind_name") or ""),
                        "text": str(c.get("text") or ""),
                        "km": round(float(c.get("distance_m") or 0) / 1000.0, 1),
                        "at": int(c.get("at") or 0)})

    now = int(r.get("now") or 0)
    if now:
        try:
            store.set_meta(key, str(now))
        except Exception:      # noqa: BLE001 - 游标写不进去下次重复提醒，不影响别的
            pass
    return out


# 开关缓存多久算「新」。超过就重拉一次 detail 校准。
MAP_CACHE_DAYS = 3


def _prime_map(store, gid: int, today: str | None = None) -> None:
    """本地缓存过期或没有时，拉一次 detail 把「这个组开没开路线共享」校准。

    缓存成 "0"（明确关着）和没有记录（从没进过这组页面）是两件事，
    但**两者都会过期**：
    - 没有记录 = 这台设备从没进过组页，`_map_on` 返回 False，永远不传；
    - 记成 "0" 也可能过时——服务端的默认值在 2026-11-23 从「默认关」改成
      「默认开」，一台在那之前进过组页的设备会一直把 "0" 当真理，用户看着
      队友都有足迹、自己没有（用户报的「很多人没同步」有一部分就是这个）。

    所以只读本地、不联网是不够的：`_map_on` 为假时**最多 3 天**就要问一次
    服务端。读不到 detail（离线/没登录）就保持原值，下次再试。
    """
    try:
        val = store.get_meta(f"group_map_{int(gid)}")
        at = store.get_meta(f"group_map_at_{int(gid)}") or ""
    except Exception:      # noqa: BLE001
        return
    if val is not None and at:
        try:
            _t0 = dt.date.fromisoformat((today or dt.date.today().isoformat())[:10])
            age = (_t0 - dt.date.fromisoformat(str(at)[:10])).days
        except ValueError:
            age = MAP_CACHE_DAYS + 1        # 时间戳坏了当成过期
        if 0 <= age < MAP_CACHE_DAYS:
            return
    from . import group as G

    d = G.detail(gid)
    if not d.get("ok"):
        return
    me = d.get("me") or {}
    if "map_share" in me:
        G.note_map(store, gid, bool(me.get("map_share")), today)

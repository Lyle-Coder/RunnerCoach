# -*- coding: utf-8 -*-
"""网页版同步子进程：一个进程只同步一个用户。

父进程（webapp.py）通过 stdin 传 JSON（含账密），避免出现在命令行参数 /
`ps` / 日志里。`GARMIN_HOME` 指向该用户的目录，同步完把数据写进
`<home>/data/garmin.db`，父进程再起渲染子进程出页面。

只输出一行 JSON；账密绝不回显。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import sys
import time
from pathlib import Path


def _plan_stale() -> bool:
    """`plan.json` 停的那天是不是今天。没有 / 读不出来都算过期。

    只看这一个字段就够：`today.date` 是拉取当时写在快照里的「今天」，它不是
    今天就说明这份课表是旧的。
    """
    home = os.environ.get("GARMIN_HOME") or ""
    if not home:
        return False
    try:
        d = json.loads((Path(home) / "data" / "plan.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True
    got = str((d.get("today") or {}).get("date") or "")[:10]
    return got != dt.date.today().isoformat()


def main() -> int:
    try:
        req = json.load(sys.stdin)
    except Exception as e:      # noqa: BLE001
        print(json.dumps({"ok": False, "error": f"bad request: {type(e).__name__}"},
                         ensure_ascii=False))
        return 2
    email = str(req.get("email") or "")
    password = str(req.get("password") or "")
    source = str(req.get("source") or "garmin")
    action = str(req.get("action") or "sync")
    try:
        days = max(1, min(365, int(req.get("days") or 3)))
    except (TypeError, ValueError):
        days = 3
    try:
        span = max(14, min(180, int(req.get("span") or 60)))
    except (TypeError, ValueError):
        span = 60

    t0 = time.time()
    _before = _acts()
    try:
        from garmin_cn import appapi as A

        if action == "backfill":
            # 历史补全：与 App 同一套游标（meta.backfill_cursor），一次只补一段。
            # 高驰走 backfill_next（佳明+高驰各推一步，高驰用 coros 游标）；纯
            # 佳明仍用 backfill_step（与旧行为一致）。
            r = A.backfill_next(span) if source == "coros" else A.backfill_step(span)
        elif source == "coros":
            r = A.coros_sync(days=days, email=email, password=password)
        else:
            r = A.sync(days=days, email=email or None,
                       password=password or None, with_body=True,
                       activity_pages=1)
    except Exception as e:      # noqa: BLE001 - 任何异常都要变成 JSON，不然父进程只看到崩
        r = {"ok": False, "error": f"{type(e).__name__}: {e}"}

    # 「新增几条」要真算差：`A.sync` 只回「这次取到几条」（一页 20 条），
    # 直接拿它当新增，任务日志会永远是「新增 20 条」，看着像每次都重复入库。
    _new = r.get("new")
    if _new is None:
        _new = max(0, _acts() - _before)

    out = {
        "ok": bool(r.get("ok")),
        "error": str(r.get("error") or "")[:300],
        "need_login": bool(r.get("need_login") or r.get("need_mfa")),
        "need_mfa": bool(r.get("need_mfa")),
        # 密钥过期和「会话过期」要分开：前者换一张 key 就好，不该弹登录。
        "need_key": bool(r.get("need_key")),
        "new": int(_new or 0),
        "days": days,
        "seconds": round(time.time() - t0, 1),
        "action": action,
    }
    if action == "backfill":
        # 补历史只回游标进度：父进程拿它写任务日志（「已补到 2024-03」）
        out.update({
            "done": bool(r.get("done")), "ran": bool(r.get("ran")),
            "start": str(r.get("start") or ""), "end": str(r.get("end") or ""),
            "cursor": str(r.get("cursor") or ""),
            "floor": str(r.get("floor") or ""),
            "earliest": str(r.get("earliest") or ""),
            "reason": str(r.get("reason") or ""),
            "fetched": int(r.get("fetched") or 0),
        })

    # 计划快照要和活动一起刷。
    #
    # App 的 `SyncService.run()` 每次同步都会 `sync_plan()`，但**官方 API 那条
    # 通道没有日历代办**（`garmin_api.supports_plan = False`，Training/Calendar
    # 只给企业版），于是配了 API key 的用户（网页版很常见）活动天天更新、
    # `plan.json` 却停在**上一次手动点「刷新计划」**的那天。用户看到的就是
    # 「同步过了，计划还停在半年前」——这一条以前只在 App 侧有兜底，网页端没有。
    #
    # 补救用会话通道（`A.plan(True)` 走 `_client()`，和手动刷新同一条路），
    # 并且**只在快照过期时做**：拉一次要 7 个日历请求，每次同步都做既慢又容易
    # 被限频。拉完 `today.date` 就是今天，当天不会再来一次。
    if out["ok"] and action != "backfill" and source != "coros" and _plan_stale():
        try:
            _p2 = A.plan(True)
            out["plan"] = ("ok" if _p2.get("ok") and not _p2.get("note")
                           else str(_p2.get("note") or _p2.get("error") or "")[:80])
        except Exception as e:      # noqa: BLE001 - 计划是附带品，不能拖垮同步
            out["plan"] = f"skip: {type(e).__name__}"

    # 顺手把最近几条活动的明细抓下来。为什么在这里做：活动图要用
    # `activity_detail`（轨迹 + 分段），而它只在打开图纸时才按需抓。登录态
    # 一旦被 App 的新登录顶掉（佳明一个账号同时只认最新会话），没缓存的图就
    # 永远打不开。趁这次登录态还有效，把最近几条先存进库，之后过期也能出图。
    # 补历史不抓活动明细：那是「打开图纸」的预热，一次六张图只会拖慢补全。
    # 高驰跳过这一步：`coros_sync` 收尾已按来源走 REST 通道补过评估明细
    # （见 appapi.ability_topup），这里再走佳明客户端只会报错。
    if out["ok"] and action != "backfill" and source != "coros":
        try:
            out["details"] = _prefetch_details(A, limit=6)
        except Exception as e:      # noqa: BLE001 - 抓明细失败不能影响同步结果
            out["details"] = f"skip: {type(e).__name__}"

    # 只输出一行；父进程按最后一行解析，防止 import 时有别的输出混进来。
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out["ok"] else 1


def _acts() -> int:
    """这个用户库里有多少条活动。只用来算「这一轮新增了几条」。

    库还没建时返回 0，**不建库**（`sqlite3.connect` 会凭空造一个空文件，
    随后「我的」页会把它当成「已同步过」）。
    """
    try:
        from garmin_cn import appapi as A

        if not os.path.isfile(str(A.DB)):
            return 0
        c = sqlite3.connect(str(A.DB), timeout=5)
        try:
            return int(c.execute("SELECT COUNT(*) FROM activities").fetchone()[0])
        finally:
            c.close()
    except Exception:      # noqa: BLE001 - 算不准比崩掉强
        return 0


def _prefetch_details(A, limit: int = 6) -> int:
    """把最近没有明细的活动补齐，返回抓到几条。失败就停，别硬撑。"""
    from garmin_cn import activity as ACT
    from garmin_cn.store import Store

    store = Store(A.DB)
    rows = store.conn.execute(
        "SELECT a.activity_id FROM activities a "
        "LEFT JOIN activity_detail d ON d.activity_id = a.activity_id "
        "WHERE d.activity_id IS NULL ORDER BY a.date DESC LIMIT ?",
        (int(limit),)).fetchall()
    if not rows:
        return 0
    client = A._client(None, None)
    got = 0
    for row in rows:
        aid = str(row[0])
        try:
            if ACT.ensure(store, client, aid):
                got += 1
        except Exception:      # noqa: BLE001 - 认证失败/网络抖动就收手
            break
    return got


if __name__ == "__main__":
    raise SystemExit(main())

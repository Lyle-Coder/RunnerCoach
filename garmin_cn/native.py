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
            plan = A.plan(False) or {}
        except Exception:      # noqa: BLE001 - 计划坏了不该让整页空着
            plan = {}
        dto = T.build(store, day, today=today_s if not want else day, plan=plan)
    finally:
        _close(store)
    return dto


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


def _plan() -> dict:
    A, _, _ = _deps()
    try:
        return A.plan(False) or {}
    except Exception:      # noqa: BLE001 - 计划坏了不该让同步整体失败
        return {}


def _close(store) -> None:
    try:
        store.conn.close()
    except Exception:      # noqa: BLE001
        pass

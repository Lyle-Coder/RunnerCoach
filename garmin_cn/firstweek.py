# -*- coding: utf-8 -*-
"""首周三件事（引导设计 §3.3）：行内三张 44px 提示条，做完一件消失一件。

三件事都是「做过一次」而不是「看过」，判据全部从既有数据推出来，不写状态文件、
不改任何库——做完即消失（下次渲染自然不再出现）：
  1. 连一个数据源：任一数据源已登录（佳明 / 高驰 / Keep / 小米 / 华为健康）或佳明官方 API key；
  2. 设一次周目标：画像里填了「每周想跑几次」或「目标」（`memory.profile`）；
  3. 看到一次结论因这次跑步而变：近 14 天里有跑步活动，且近 14 天里有结论记录
     （`decision_log`——就是打开过今日页看过那条规则判断）。
三件全部完成 → `render()` 返回空串（老用户页面不变）。
"""
from __future__ import annotations

import datetime as dt
import html as _H

WINDOW_DAYS = 14


def _has_source() -> bool:
    try:
        from . import appapi as A
    except Exception:              # noqa: BLE001
        return False
    for fn in ("status", "coros_status", "mi_status", "hw_status",
               "hwhealth_status", "keep_status"):
        try:
            if (getattr(A, fn)() or {}).get("logged_in"):
                return True
        except Exception:          # noqa: BLE001
            continue
    try:
        from . import garmin_api as GA

        if (GA.state() or {}).get("has_key"):
            return True
    except Exception:              # noqa: BLE001
        pass
    return False


def _has_goal(db=None) -> bool:
    try:
        from . import memory as MEM

        p = MEM.profile(db=db) or {}
        return bool(str(p.get("weekly_runs") or "").strip()
                    or str(p.get("goal") or "").strip())
    except Exception:              # noqa: BLE001
        return False


def _saw_change(store=None, db=None, today: str | None = None) -> bool:
    """近 14 天跑过，并且看过今天的结论（decision_log 有记录）。"""
    today = str(today or dt.date.today().isoformat())[:10]
    try:
        since = (dt.date.fromisoformat(today)
                 - dt.timedelta(days=WINDOW_DAYS)).isoformat()
    except ValueError:
        return False
    has_run = False
    own = False
    try:
        if store is None:
            from . import appapi as A
            from .store import Store

            store = Store(A.DB)
            own = True
        for a in store.activities(since, today) or []:
            if "run" in str(a.get("type") or "").lower():
                has_run = True
                break
    except Exception:              # noqa: BLE001
        has_run = False
    finally:
        if own and store is not None:
            try:
                store.conn.close()
            except Exception:      # noqa: BLE001
                pass
    if not has_run:
        return False
    try:
        from . import memory as MEM

        return bool(MEM.decisions_between(since, today, limit=5, db=db))
    except Exception:              # noqa: BLE001
        return False


def items(db=None, today: str | None = None, store=None) -> list[dict]:
    """三件事的完成状态（按展示顺序）。可注入 store/db/today 供测试与预览。"""
    return [
        {"key": "source", "n": 1, "done": _has_source(),
         "title": "连一个数据源", "hint": "手表或体重秤连上后，每天自动同步",
         "href": "/me"},
        {"key": "goal", "n": 2, "done": _has_goal(db=db),
         "title": "设一次周目标", "hint": "每周想跑几次（填在「画像与记忆」）",
         "href": "/profile"},
        {"key": "change", "n": 3, "done": _saw_change(store=store, db=db, today=today),
         "title": "看一次结论因这次跑步而变", "hint": "跑完一次后回今日页看恢复度",
         "href": "/"},
    ]


def _esc(v) -> str:
    return _H.escape(str(v if v is not None else ""))


def render(items_: list[dict] | None = None, *, db=None, today: str | None = None,
           store=None) -> str:
    """未完成时输出提示条（`.fw`，3 行 × 44px）；全部完成返回空串。"""
    rows = items_ if items_ is not None else items(db=db, today=today, store=store)
    und = [x for x in (rows or []) if not x.get("done")]
    if not und:
        return ""
    links = "".join(
        f'<a class="fw-row" href="{_esc(x.get("href") or "/")}">'
        f'<span class="fw-n">{int(x.get("n") or 0)}</span>'
        f'<span class="fw-t">{_esc(x.get("title") or "")}</span>'
        f'<span class="fw-h">{_esc(x.get("hint") or "")}</span>'
        '<span class="fw-go">›</span></a>'
        for x in und)
    return ('<div class="fw">'
            f'<div class="fw-hd">开始用 · 还差 {len(und)} 件（做完自动消失）</div>'
            + links + '</div>')

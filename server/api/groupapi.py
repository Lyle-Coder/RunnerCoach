# -*- coding: utf-8 -*-
"""小组的只读 JSON（给 SPA 用）。

和 `/v1/group/*` 的关系：那边是**设备接口**（Bearer token、给 App 用），这边是
**网页接口**（Cookie、给 SPA 用）。两边都调 `groups.api_*`，不各算一套榜单——
2026-11 之前网页版自己拼过一次数字，结果是「App 说 12.4、网页说 12.1」。

只做读：建组、审核、改设置、开关共享仍在 App 与 `/manage`。理由和网页版一致：
写操作要处理权限矩阵、审计、通知，搬一份就多一份要同步的规则。
"""
from __future__ import annotations

import datetime as dt


def _gid(path: str) -> int:
    """从 `/api/v1/group/12/board` 里取 12。"""
    parts = [x for x in path.split("/") if x]
    for i, p in enumerate(parts):
        if p == "group" and i + 1 < len(parts) and parts[i + 1].isdigit():
            return int(parts[i + 1])
    raise ValueError("路径里没有组号")


def list_groups(me) -> dict:
    import groups

    res = groups.api_list(me)
    out = []
    for g in res.get("groups") or []:
        out.append({
            "id": int(g.get("id") or 0),
            "name": str(g.get("name") or ""),
            "intro": str(g.get("intro") or "")[:60],
            "members": int(g.get("member_count") or 0),
            "role": str(g.get("role") or g.get("my_role") or ""),
            "camp": int(g.get("camp_level") or 1),
            # 本周名次：没跑过就是 None（不是最后一名）
            "week": g.get("week"),
        })
    return {"ok": True, "groups": out}


def board(me, gid: int, rng: str = "week") -> dict:
    import groups

    rng = rng if rng in ("week", "month") else "week"
    res = groups.api_board(me, gid, {"range": [rng]})
    rows = []
    for i, x in enumerate(res.get("rows") or []):
        rows.append({
            "rank": i + 1,
            "user_id": int(x.get("user_id") or 0),
            "alias": str(x.get("alias") or ""),
            "is_me": bool(x.get("is_me")),
            "km": round(float(x.get("distance_m") or 0) / 1000.0, 1),
            "ride_km": round(float(x.get("ride_m") or 0) / 1000.0, 1),
            "days": int(x.get("days") or 0),
            "acts": int(x.get("acts") or 0),
            "plan_rate": x.get("plan_rate"),
            "explorer": int(x.get("explorer") or 0),
        })
    name = ""
    try:
        name = str((groups.api_get(me, gid).get("group") or {}).get("name") or "")
    except Exception:      # noqa: BLE001 - 名字取不到不该让榜单打不开
        name = ""
    return {
        "ok": True,
        "gid": int(gid),
        "name": name,
        "range": res.get("range"),
        "from": res.get("from"),
        "to": res.get("to"),
        "rows": rows,
        "hidden": int(res.get("hidden") or 0),
        "summary": res.get("summary") or {},
        "server_time": int(dt.datetime.now().timestamp()),
    }

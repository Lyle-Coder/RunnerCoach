# -*- coding: utf-8 -*-
"""小组的只读 JSON（给 SPA 用）。

和 `/v1/group/*` 的关系：那边是**设备接口**（Bearer token、给 App 用），这边是
**网页接口**（Cookie、给 SPA 用）。两边都调 `groups.api_*`，不各算一套榜单——
2026-11 之前网页版自己拼过一次数字，结果是「App 说 12.4、网页说 12.1」。

只做读：建组、审核、改设置、开关共享仍在 App 与 `/manage`。理由和网页版一致：
写操作要处理权限矩阵、审计、通知，搬一份就多一份要同步的规则。
"""
from __future__ import annotations

def _gid(path: str) -> int:
    """从 `/api/v1/group/12/board` 里取 12。"""
    parts = [x for x in path.split("/") if x]
    for i, p in enumerate(parts):
        if p == "group" and i + 1 < len(parts) and parts[i + 1].isdigit():
            return int(parts[i + 1])
    raise ValueError("路径里没有组号")


def list_groups(me) -> dict:
    from garmin_cn import groupview

    import groups

    return groupview.as_groups(groups.api_list(me))


def board(me, gid: int, rng: str = "week") -> dict:
    from garmin_cn import groupview

    import groups

    rng = rng if rng in ("week", "month") else "week"
    res = groups.api_board(me, gid, {"range": [rng]})
    name = ""
    try:
        name = str((groups.api_get(me, gid).get("group") or {}).get("name") or "")
    except Exception:      # noqa: BLE001 - 名字取不到不该让榜单打不开
        name = ""
    return groupview.as_board(res, gid, name)

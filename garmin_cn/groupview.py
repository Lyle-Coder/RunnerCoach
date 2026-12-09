# -*- coding: utf-8 -*-
"""小组数据的「给页面看」形状：榜单行、组列表项。

为什么单独一个模块
------------------
同一份设备接口（`/v1/group/list`、`/v1/group/{id}/board`）有两个消费者：

* 云端 SPA：`server/api/groupapi.py`，用会话 Cookie 拿到 `me` 再去查库；
* App 本地：`garmin_cn/native.py`，用本机账号令牌直接打设备接口。

数据库那边算出来的字段名是 `distance_m` / `ride_m` / `member_count`，
页面要的是 `km` / `ride_km` / `members`，还得把名次编上号。这段映射以前
只写在云端那一侧，App 打通小组时如果照着抄一份，就会重演「列表说第 3、
点进去第 4」那类 bug——两套映射迟早对不上。

所以形状只在这里写一次：`as_groups()` / `as_board()` 只认输入字典的形状，
不碰数据库、不发请求，两边拿到同一份原始 payload 就得到同一个结果。
"""
from __future__ import annotations

import time


def as_groups(res: dict) -> dict:
    """`api_list` / `/v1/group/list` 的原始返回 → 页面用的组列表。"""
    out = []
    for g in (res or {}).get("groups") or []:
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


def as_board(res: dict, gid: int, name: str = "", now: int | None = None) -> dict:
    """`api_board` / `/v1/group/{id}/board` 的原始返回 → 页面用的榜单。

    名次在这里按顺序编（服务端已经排好序，页面不重新排）：重排一次就可能
    出现「同名次并列」和「综合距离」两种口径打架，那种争议不该在客户端解决。
    """
    res = res or {}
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
    return {
        "ok": True,
        "gid": int(gid),
        "name": str(name or ""),
        "range": res.get("range"),
        "from": res.get("from"),
        "to": res.get("to"),
        "rows": rows,
        "hidden": int(res.get("hidden") or 0),
        "summary": res.get("summary") or {},
        # 页面用它判断「数据是几秒前的」。设备接口不回这个字段，就填「现在」：
        # 客户端时钟和服务器可能有偏差，但这一份数据确实是刚拉到的。
        "server_time": int(now or res.get("server_time") or time.time()),
    }

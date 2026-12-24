# -*- coding: utf-8 -*-
"""活动天气：**唯一入口**。

为什么单独一个模块：天气不在活动明细里，是另一个端点
（`/activity-service/activity/{id}/weather`），而且只有**登录态**通道有——
官方 API key 档位是 404。于是所有「只取明细」的路径（`activity.fetch_api`、
早先缓存下来的 payload）都天然没有天气，而天气在界面上是**环境信息**：
活动图的副标题有它、面板 HUD 右上角有它。

散在各处写 `try/except` 的后果已经见过了：活动图突然少一行、HUD 右上角整块
消失，用户以为是「数据丢了」，其实是那次请求 401 被吞了。所以收成一个函数，
谁要谁调，失败一律返回 None（少一行字而已，不该打断出图）。

取不到不算错：没登录、没网、佳明那次返回空 DTO，都是 None。
"""
from __future__ import annotations


def ok(wx) -> bool:
    """天气「有没有用」只看温度：空 DTO 会返回一整个全 None 的 dict。"""
    return isinstance(wx, dict) and wx.get("temp_c") is not None


def fetch(activity_id) -> dict | None:
    """取一次天气。走统一取数入口（fetch.call）：续签重试、失败归类、记账都在那里。

    **必须兜 `appapi._renew_client`**：手机上的 `JWT_WEB` 只有几小时有效，票过期
    但 SSO 会话还在时，`_client()` 照样返回一个能发请求的 client，只是每个
    请求都 401。同步早就补了「续签再重试」，这里没补就会静默返回 None ——
    表现正是「天气一直补不上」。现在续签作为 renew 传给 fetch.call：只在
    401 类失败后调一次，续上的新 client 会作为 ticket 传回 _attempt。
    """
    from . import appapi
    from . import fetch as F
    from .activity import build_weather

    aid = str(activity_id)

    def _attempt(ticket):
        client = ticket if ticket is not None else appapi._client()
        return build_weather(client.get(
            f"/activity-service/activity/{aid}/weather", timeout=6, retries=1))

    res = F.call("garmin", "weather", _attempt, renew=appapi._renew_client, valid=ok)
    return res["value"] if res["ok"] else None


def ensure(activity_id, detail: dict | None, save=None) -> dict | None:
    """缺天气就补一次，补到写回 `detail`（并调 `save` 落库）。

    `save` 传一个无参函数（调用方知道该往哪儿写），写失败不影响本次渲染。
    """
    detail = detail if isinstance(detail, dict) else {}
    cur = detail.get("weather")
    if ok(cur):
        return cur
    fresh = fetch(activity_id)
    if not ok(fresh):
        # 留一句证词：手机上没日志可看，用户能发的只有「诊断日志」那几行
        try:
            from . import diag
            diag.log("wx", f"{activity_id} 天气补不上（接口空或没登录）")
        except Exception:      # noqa: BLE001
            pass
        return None
    detail["weather"] = fresh
    if save is not None:
        try:
            save()
        except Exception:      # noqa: BLE001 - 写不进库也不该让这一页挂掉
            pass
    try:
        from . import diag
        diag.log("wx", f"{activity_id} 补到天气 {fresh.get('temp_c')}℃ / "
                       f"湿度 {fresh.get('humidity')}%")
    except Exception:          # noqa: BLE001
        pass
    return fresh

# -*- coding: utf-8 -*-
"""AI 接口层：把 `llm` / `aicoach` 的调用收成一组「动作名 → 数据」的入口。

为什么要单独一层
----------------
同一套能力有三个调用方：WebView 里的 fetch、Kotlin 的 JS 桥、命令行调试。
如果各自写一遍参数拼装，迟早出现「App 里能用、命令行不能用」这类问题。
这里统一成 `dispatch(action, payload)`，HTTP 层和 appapi 都只做转发。

安全边界
--------
这些动作会**花钱**、会**把健康数据发出去**，所以：
- HTTP 层只允许 127.0.0.1 调用（见 serve.py），局域网访问者拿不到；
- `config.set` 的字段走白名单，界面传什么脏键都不会写进配置；
- key / 令牌永远不回显完整值，只回前 4 位。
"""
from __future__ import annotations

import datetime as dt

from . import aicoach, llm

# 界面能改的配置字段（白名单）。故意不含 updated_at 之类内部字段。
_WRITABLE = ("mode", "provider", "base_url", "model", "api_key", "proxy",
             "reasoning_effort",
             "platform_base", "platform_auto", "platform_token",
             "temperature", "auto_advice", "auth_style", "ai_enabled")

# 关掉 AI 后仍要能读/改配置，否则开关本身点不动。
# 历史是用户资产：AI 关着也该能翻、能清，所以这两个动作不进闸门。
# `chat` 也放进来：高频问题走本地规则问答（不调模型、不花钱），关掉 AI 只是
# 不再自由追问；`aicoach.chat` 里自己按 configured && enabled 决定走不走模型。
_ALWAYS = ("config.get", "config.set", "test", "status",
           "chat_history", "chat_clear", "ability", "ability_topup",
           "feedback", "chat")


def _truthy(v) -> bool:
    return v is True or str(v).lower() in ("1", "true", "yes", "on")


def dispatch(action: str, payload: dict | None = None) -> dict:
    """执行一个 AI 动作。任何异常都转成 ok=false，调用方不用 try。"""
    p = payload or {}
    try:
        # 总开关：关掉后任何会花钱的动作都直接拒绝，文案说清去哪打开，
        # 否则界面只会转圈或者报一串看不懂的上游错误。
        if action not in _ALWAYS and not llm.is_enabled():
            return {"ok": False, "kind": "off", "off": True,
                    "error": "AI 功能已关闭。在「我的 → AI 模型服务」里打开后再用。"}

        if action == "status":
            return aicoach.status()

        if action == "config.get":
            return llm.public_config()

        if action == "config.set":
            patch = {k: p[k] for k in _WRITABLE if k in p}
            if "temperature" in patch:
                try:
                    patch["temperature"] = max(0.0, min(1.5, float(patch["temperature"])))
                except Exception:
                    patch.pop("temperature")
            if "auto_advice" in patch:
                patch["auto_advice"] = _truthy(patch["auto_advice"])
            if "ai_enabled" in patch:
                patch["ai_enabled"] = _truthy(patch["ai_enabled"])
            if "platform_auto" in patch:
                patch["platform_auto"] = _truthy(patch["platform_auto"])
            # 切换供应商时清掉手填的地址/模型，否则会继续用上一家的
            if p.get("reset_provider"):
                patch["base_url"] = ""
                patch["model"] = ""
            llm.save_config(**patch)
            cfg = llm.public_config()
            cfg["msg"] = "已保存"
            return cfg

        if action == "test":
            return llm.ping()

        if action == "daily":
            return aicoach.daily_advice(force=_truthy(p.get("force")))
        if action == "feedback":
            # 教练页「今日建议」的采纳 / 没用：写 memory（decision_log/feedback），
            # 纯本地不花钱，所以进 _ALWAYS（AI 关闭时也不会走到这里）。
            from . import memory as _MEM

            did = p.get("id") if p.get("id") is not None else p.get("decision_id")
            verdict = str(p.get("verdict") or "").strip()
            r = _MEM.give_feedback(did, verdict)
            if not r.get("ok"):
                return {"ok": False, "kind": "input",
                        "error": str(r.get("error") or "没记上")}
            return {"ok": True, "id": int(r.get("decision_id") or 0),
                    "verdict": verdict}
        if action == "note":
            # 看板的「教练点评」用它轮询：没写好就返回 pending，页面继续等。
            return aicoach.coach_note(
                str(p.get("date") or "").strip() or None,
                force=_truthy(p.get("force")))
        if action == "meal.today":
            from . import appapi as _A

            return _A.meal_today(str(p.get("date") or ""))

        if action == "ability":
            # 能力评估（教练页「评估」tab）：纯本地计算，不调用模型，
            # 所以放在 _ALWAYS 里——AI 关闭时也要能看。
            from . import ability as ABV
            from . import assess as AS

            data = AS.cached()
            meta = data.get("meta") or {}
            prof = data.get("profile") or {}
            axes = data.get("axes") or {}
            order = sorted(
                ABV.RADAR_ORDER,
                key=lambda k: ((axes.get(k) or {}).get("score")
                               if (axes.get(k) or {}).get("score") is not None else 999))
            weak_k = order[0] if order else "late"
            weak = axes.get(weak_k) or {}
            return {
                "ok": True,
                "html": ABV.render(data),
                "date": meta.get("date") or "",
                "score": prof.get("overall_road"),
                "level": prof.get("level") or "",
                "weak": ABV.SHORT.get(weak_k, weak_k),
                "weak_score": weak.get("score"),
                # 评估窗口内还缺明细的旧课数；>0 时前端循环调 ability_topup 补齐
                # （手机端详情只在点开活动时抓，旧课缺 laps/series 会让分偏乐观）
                "missing": len(AS.detail_gaps(AS.default_db())),
            }

        if action == "ability_topup":
            # 评估页懒补：一次补一小批缺明细的旧活动（cap 8 / 6 秒）。
            # 前端拿到 ability.missing>0 后循环调它，直到 remaining==0 或补不动。
            # 纯本地/不调模型 → 同样放 _ALWAYS（AI 关闭也能补）。
            from . import appapi as AP
            from . import assess as AS

            r = AP.ability_topup(db_path=AS.default_db(), cap=8, budget=6.0)
            remain = len(AS.detail_gaps(AS.default_db()))
            return {
                "ok": bool(r.get("ok", True)),
                "filled": int(r.get("filled") or 0),
                "gaps": int(r.get("gaps") or 0),
                "remaining": remain,
                "error": str(r.get("error") or ""),
            }

        if action == "weight":
            try:
                days = max(14, min(365, int(p.get("days") or 60)))
            except Exception:
                days = 60
            return aicoach.weight_review(
                days=days, force=_truthy(p.get("force")))
        if action == "activity":
            # id 可空：空表示「最近一次训练」，界面上的快捷按钮就走这条
            return aicoach.activity_review(str(p.get("id") or "").strip())

        if action == "chat":
            msgs = p.get("messages")
            txt = str(p.get("text") or "").strip()
            if not txt and (not isinstance(msgs, list) or not msgs):
                return {"ok": False, "kind": "input", "error": "没有要问的内容"}
            return aicoach.chat(msgs if isinstance(msgs, list) else None, text=txt)

        if action == "chat_history":
            # 历史存在服务端，切页面回来还能接着看。
            # offset = 从最新往回跳过多少条（前端「加载更早」传上一次的 offset），
            # 所以这批拿到的是 [total-offset-limit, total-offset)。
            from . import chatstore as CS

            try:
                lim = max(10, min(500, int(p.get("limit") or 80)))
                off = max(0, int(p.get("offset") or 0))
            except Exception:
                lim, off = 80, 0
            d = CS.load()
            allm = d["messages"]
            end = max(0, len(allm) - off)
            start = max(0, end - lim)
            return {"ok": True, "messages": allm[start:end], "digest": d["digest"],
                    "total": len(allm), "offset": off + (end - start),
                    "has_more": start > 0, "from": start}

        if action == "chat_clear":
            from . import chatstore as CS

            CS.clear()
            return {"ok": True}

        if action == "balance":
            return llm.balance()
        if action == "redeem":
            return llm.redeem(str(p.get("code") or ""))
        if action == "order.create":
            return llm.order_create(p.get("amount"))
        if action == "order.query":
            return llm.order_query(p.get("order_id"))
        if action == "device":
            # 旧版兼容：匿名设备令牌。新界面走 sms + auth（余额挂账号，不丢）
            return llm.device_login(str(p.get("name") or ""))
        if action == "sms":
            return llm.sms_send(str(p.get("account") or p.get("phone") or ""))
        if action == "auth":
            return llm.auth_login(str(p.get("account") or p.get("phone") or ""),
                                  str(p.get("code") or ""),
                                  str(p.get("device_name") or ""))
        if action == "logout":
            llm.save_config(platform_token="")
            return {"ok": True}

        if action == "clear_cache":
            n = 0
            if aicoach.CACHE_DIR.is_dir():
                for f in aicoach.CACHE_DIR.glob("*.json"):
                    try:
                        f.unlink()
                        n += 1
                    except Exception:
                        pass
            return {"ok": True, "cleared": n}

        return {"ok": False, "error": f"没有这个动作：{action}"}
    except llm.LLMError as e:
        return e.as_dict()
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def page_state() -> dict:
    """页面首屏要的一次性状态，省掉三次往返。"""
    st = aicoach.status()
    cfg = llm.public_config()
    st["config"] = cfg
    st["today"] = dt.date.today().isoformat()
    return st

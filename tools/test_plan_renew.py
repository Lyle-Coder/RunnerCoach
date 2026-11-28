# -*- coding: utf-8 -*-
"""「票死了会不会先自己续一次」的回归：刷新计划 / 活动明细。

    python tools/test_plan_renew.py

为什么单测这一条
----------------
佳明的 `JWT_WEB` 只有几小时，SSO 会话活得更久。`_client()` 默认只看本地
Cookie 有没有，所以「有票但票死了」这件事只有真发请求才暴露成
`SessionExpired`。老代码在这条路上直接退本地课表 / 弹「需要登录」，
用户去点一次登录（点击登录做的就是续签）立刻又好了——于是永远觉得
「为什么不能自动」。

这个测试不联网：把 `_client` / `GarminCNAuth` / `plan.fetch` 换成假的，
只验证「失败了会不会去续、续完会不会重试、续不上时话有没有说错」。
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="rc-renew-"))
os.environ["GARMIN_HOME"] = str(TMP)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import garmin_cn.appapi as AP  # noqa: E402
import garmin_cn.plan as PLAN  # noqa: E402
from garmin_cn.auth import AuthError  # noqa: E402
from garmin_cn.client import SessionExpired  # noqa: E402

ok = fail = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok, fail
    if cond:
        ok += 1
        print(f"  [ok] {name}")
    else:
        fail += 1
        print(f"  [x]  {name}  {extra}")


class FakeStore:
    def __init__(self, *a, **k):
        pass

    def activities(self, *a, **k):
        return []

    class conn:               # noqa: N801 - 只当 `conn.close()` 用
        @staticmethod
        def close():
            return None


def setup(renew_ok: bool, sso: bool):
    """装好一批假件，返回调用记录。"""
    calls = {"renew": 0, "client": 0, "fetch": 0}

    class FakeAuth:
        def __init__(self, home=None):
            pass

        def renew(self):
            calls["renew"] += 1
            return renew_ok

        def has_sso_session(self):
            return sso

    def fake_client(*a, **k):
        calls["client"] += 1
        return {"gen": calls["client"]}

    def fake_fetch(client, today, out_path=None, source="auto", activity_days=None):
        calls["fetch"] += 1
        # 第一只手是死票（老 client 发请求就 401），续出来的新 client 才行
        if client.get("gen") == 1:
            raise SessionExpired("401")
        return {"available": True, "days": [{"date": today, "items": []}]}

    AP._client = fake_client
    AP.GarminCNAuth = FakeAuth
    AP.Store = FakeStore
    AP._activity_days = lambda today: []
    AP._plan_local = lambda today, days, note="": {"ok": True, "local": True,
                                                   "note": note, "days": []}
    AP._garmin_renewable = lambda: sso
    PLAN.load = lambda path: None
    PLAN.fetch = fake_fetch
    PLAN.annotate = lambda data, days, today, evidence: {"days": data.get("days") or []}
    return calls


def main() -> int:
    today = "2026-11-28"

    print("\n1. 票死了但 SSO 还在 → 自己续一次再重拉")
    calls = setup(renew_ok=True, sso=True)
    r = AP.plan(refresh=True, date=today)
    check("刷新成功（不再退本地课表）", r.get("ok") is True and not r.get("local"), str(r)[:120])
    check("只续了一次", calls["renew"] == 1, str(calls))
    check("确实重试了取数", calls["fetch"] == 2, str(calls))

    print("\n2. 续签失败（SSO 也过期）→ 退本地课表，话说「需要登一次」")
    calls = setup(renew_ok=False, sso=False)
    r = AP.plan(refresh=True, date=today)
    check("退回本地课表而不报错", r.get("ok") is True and r.get("local"), str(r)[:120])
    note = str(r.get("note") or "")
    check("提示指向「登录一次」", "登录一次" in note, note)
    check("不误导成「稍后自动重试」", "自动重试" not in note, note)
    check("续签失败后没有瞎重试取数", calls["fetch"] == 1, str(calls))

    print("\n3. SSO 还在但这次没连上 → 提示是「稍后重试」，不是「未登录」")
    calls = setup(renew_ok=False, sso=True)
    r = AP.plan(refresh=True, date=today)
    note = str(r.get("note") or "")
    check("说「稍后会自动重试」", "自动重试" in note, note)
    check("不说「未登录」", "未登录" not in note, note)

    print("\n4. 根本没登录（AuthError）→ 不要拿「网络问题」糊过去")
    calls = setup(renew_ok=False, sso=False)

    def dead_client(*a, **k):
        calls["client"] += 1
        raise AuthError("还没有登录，或会话已过期")

    AP._client = dead_client
    r = AP.plan(refresh=True, date=today)
    check("退回本地课表", r.get("ok") is True and r.get("local"), str(r)[:120])
    check("提示指向登录", "登录一次" in str(r.get("note") or ""), str(r.get("note")))

    print(f"\n{ok} 通过，{fail} 失败")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

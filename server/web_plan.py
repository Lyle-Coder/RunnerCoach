# -*- coding: utf-8 -*-
"""网页版计划页的写操作：一个进程只做一件事，做完就退。

为什么不在主进程里 import appapi
--------------------------------
`garmin_cn.appapi` 把 `HOME` / `DB` 做成**模块级常量**，一个进程只能指一个
`GARMIN_HOME`。网页服务是多用户的，主进程里一 import 就固定成
`/opt/runnercoach` 了——那样「保存课表」会写进服务器自己的库、
「推到佳明日历」会拿服务器那份会话去推，用户看到的是「没有需要推送的课」。

所以和 `web_render.py` / `web_key.py` 一样：父进程带 `GARMIN_HOME=<用户目录>`
起一个短命子进程，只做这一次写，最后一行回 JSON。

用法（只由 webapp.py 调用）
--------------------------
    GARMIN_HOME=... python web_plan.py '{"act":"save","values":{...}}'
"""
from __future__ import annotations

import json
import sys


def _num(v, cap: float = 600.0) -> float:
    """表单里的数字：空串、负数、超上限都当 0，不抛。"""
    try:
        f = float(str(v or "").strip() or 0)
    except ValueError:
        return 0.0
    return f if 0 < f <= cap else 0.0


def days_from_form(values: dict) -> list[dict]:
    """把编辑页的扁平字段还原成 `[{date, items, rest}, ...]`。

    口径与 App 的 `serve._plan_days_from_form` 逐字一致（两边都写会漂，所以
    selftest 固定比对这两处）。跳过 `d<i>_skip=1`：那天有多节课，这一页不处理，
    宁可不改也不能悄悄删掉另一节。
    """
    days = []
    for i in range(7):
        date = str(values.get(f"d{i}_date") or "").strip()[:10]
        if not date or str(values.get(f"d{i}_skip") or "") == "1":
            continue
        kind = str(values.get(f"d{i}_kind") or "rest").strip().lower()
        km = _num(values.get(f"d{i}_km"), cap=60)
        minutes = _num(values.get(f"d{i}_minutes"), cap=600)
        if kind == "rest" or (km <= 0 and minutes <= 0):
            days.append({"date": date, "items": [], "rest": True})
            continue
        item = {"km": km, "minutes": minutes, "kind": kind}
        if kind == "strength":
            item.update({"sport": "力量", "sport_key": "strength_training"})
        else:
            item.update({"sport": "跑步", "sport_key": "running"})
        days.append({"date": date, "items": [item], "rest": False})
    return days


def run(act: str, values: dict) -> dict:
    """执行一个动作，回 `{ok, msg, back}`（back 是做完该回哪一页）。"""
    from garmin_cn import appapi as A

    msg, back = "", "/app/plan/edit"
    if act == "save":
        days = days_from_form(values)
        if not days:
            msg = "没有可保存的改动"
        else:
            r = A.plan_save_week(json.dumps(days, ensure_ascii=False))
            msg = (f'已保存 {r.get("saved")} 天' if r.get("ok")
                   else (r.get("error") or "保存失败"))
    elif act == "generate":
        try:
            run_days = int(values.get("run_days") or 0)
        except ValueError:
            run_days = 0
        try:
            week_km = float(values.get("week_km") or 0)
        except ValueError:
            week_km = 0.0
        A.plan_rules_set(values.get("race_deload") == "1")
        r = A.plan_generate(run_days, week_km)
        if r.get("ok") and r.get("week_km"):
            back = "/app/plan/draft"
        else:
            msg = (r.get("error") or r.get("reason")
                   or "还没有跑量可参考。可以填写每周跑量，或同步跑步记录后重试。")
    elif act == "confirm":
        r = A.plan_confirm(values.get("override") == "1")
        back = "/app/plan"
        msg = (f'已保存 {r.get("saved")} 天的训练安排，下周起会自动安排训练'
               if r.get("ok") else (r.get("error") or "确认失败"))
    elif act == "discard":
        A.plan_discard()
        back = "/app/plan/draft"
        msg = "草稿已放弃"
    elif act == "clear":
        r = A.plan_clear()
        msg = (f'已撤销 {r.get("cleared")} 天改动' if r.get("ok")
               else (r.get("error") or "撤销失败"))
    elif act == "rules":
        r = A.plan_rules_set(values.get("race_deload") == "1")
        msg = ("已关闭赛前减量" if r.get("race_deload") is False
               else "已开启赛前减量") if r.get("ok") else (r.get("error") or "保存失败")
    elif act == "refresh":
        # 与 App 的「刷新计划」同一个动作：重新拉一次佳明日历/教练计划
        r = A.plan(True)
        back = "/app/plan"
        if not r.get("ok"):
            msg = r.get("error") or "暂时读不到训练计划"
        elif str(r.get("note") or ""):
            # `A.plan(True)` 在没登录/会话过期时**不报错**，而是退回本地课表
            # （`_plan_local`，ok=True 且带一句 note）。以前这里只看 ok，于是
            # 「佳明未登录」也会显示「训练计划已更新」——用户点了刷新、看到
            # 成功提示、页面还是半年前的快照，再点一次还是这样。必须说实话。
            # 判据用 note 而不是 source：兜底的 source 是 raceplan/coach，
            # 和真·Garmin Coach 的 coach 撞了，分不出来。
            msg = ("没读到佳明日历（%s），当前显示的是本地课表"
                   % str(r.get("note"))[:60])
        else:
            msg = "训练计划已更新"
    elif act == "mark":
        # 今日课次「完成 / 跳过」：只写 data/plan_marks.json，不改课表
        import datetime as _dt

        from garmin_cn import planmark as PM

        day = str(values.get("day") or _dt.date.today().isoformat())[:10]
        mark = str(values.get("mark") or "").strip()
        r = PM.set_mark(day, mark)
        if not r.get("ok"):
            return {"ok": False, "error": r.get("error") or "没记上"}
        back = "/app/plan"
        msg = {"done": "已标记今天完成", "skip": "今天已跳过",
               "": "已撤销标记"}.get(mark, "已更新")
    elif act == "push":
        r = A.plan_push(False)
        back = "/app/plan"
        if r.get("ok"):
            msg = (f'已发送 {r.get("created")} 节训练到佳明日历，共 {r.get("days")} 天'
                   if r.get("created") else "没有需要推送的课")
        elif r.get("need_login"):
            msg = r.get("error") or "佳明未登录，先去「我的」登录"
        else:
            msg = r.get("error") or "推送失败"
    else:
        return {"ok": False, "error": f"不支持的操作：{act}"}
    return {"ok": True, "msg": msg, "back": back}


def main() -> int:
    raw = sys.stdin.read() if len(sys.argv) < 2 else sys.argv[1]
    try:
        job = json.loads(raw or "{}")
    except ValueError:
        job = {}
    try:
        out = run(str(job.get("act") or ""), job.get("values") or {})
    except Exception as e:                # noqa: BLE001 - 磁盘/网络/登录都可能炸
        out = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())

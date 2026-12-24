# -*- coding: utf-8 -*-
"""今日页的视图模型：一份口径，两种渲染。

为什么单独一个模块
------------------
「今日」的数字从 `metrics.derive()` 来是确定的，但**呈现口径**——结论怎么说、
建议给哪几条——原来散在 `ui.py` 里，而 `ui.py` 是 HTML 渲染层，迟早要退役。
新的 SPA 要的是同一份口径的 JSON，如果自己再写一遍，就会出现「App 说 78、
网页说 74」这类对不上，只是换了个形式。

所以把三件纯文本规则（结论 / 相对基线 / 今日建议）搬到这里，`ui.py` 里那三个
函数改成一行转发（只转发、不写逻辑，和内核那套做法一样）。
`build()` 产出 JSON 安全的 dict，`server/api` 直接序列化。

这个模块不做 I/O、不读环境变量：store 和 plan 由调用方传进来。
"""
from __future__ import annotations

from . import i18n as I18N
from . import metrics as M

__all__ = ["verdict", "baseline_delta", "delta_text", "para_text",
           "session", "advice", "build"]


# --------------------------------------------------------------------------
# 文本口径
# --------------------------------------------------------------------------
def stance(res: dict) -> dict:
    """今日结论的唯一来源：{label, tone, soft, why}。

    以前这里只看分数，处方（`coach.pick_session`）却还看睡眠债/ACWR/HRV，
    于是「恢复度 92 → 可以按计划练」和「近 7 天少睡 7.8 小时 → 轻松有氧」
    同屏出现。裁决搬到 `coach.stance`，这里只转发，页面和 AI 都读它。
    """
    from .coach import stance as _st

    return _st(res)


def verdict(score, res: dict | None = None) -> str:
    """一句话判断：先给答案，再给数字。

    传了 `res` 就按裁决（降级条件优先），只有分数时退回旧的分档——那是给
    还没有完整数据的调用方留的兼容路径。
    """
    if res is not None:
        return str(stance(res).get("label") or "")
    if score is None:
        return I18N.t("同步设备后查看训练建议")
    try:
        s = float(score)
    except (TypeError, ValueError):
        return I18N.t("同步设备后查看训练建议")
    if s >= 85:
        return I18N.t("今天可以按计划练")
    if s >= 70:
        return I18N.t("可以练，别加量")
    if s >= 55:
        return I18N.t("今天轻松活动就好")
    return I18N.t("今天先休息")


def baseline_delta(hist: list, score) -> int | None:
    """近 28 天恢复度中位数作基线，返回今天相对它的差。

    每天都用「当天之前的历史」重算一次 readiness，口径和 derive() 一致；
    样本不足就直接不给这个数，绝不编一个「+9」出来。
    """
    if score is None or len(hist) < 8:
        return None
    vals = []
    for i in range(max(0, len(hist) - 28), len(hist)):
        got = M.readiness(hist[i], hist[:i + 1]).get("score")
        if got is not None:
            try:
                vals.append(float(got))
            except (TypeError, ValueError):
                pass
    # 注意：样本为 0 时 sorted() 会在下面越界，所以先判长度
    if len(vals) < 5:
        return None
    # 中位数取 `sorted(vals)[len//2]`，和原来 ui 里的写法逐字一致：
    # 换成「中间两个取平均」会在偶数样本时差 1 分，页面数字就对不上了。
    base = sorted(vals)[len(vals) // 2]
    try:
        return int(round(float(score) - base))
    except (TypeError, ValueError):
        return None


def delta_text(delta: int | None) -> str:
    """相对基线的半句话：没有样本时不许编数字，直接说记录不足。"""
    if delta is None:
        return I18N.t("记录不足，还没有 28 天基准")
    if I18N.is_en():
        side = "below" if delta < 0 else "above"
        return f"{abs(delta)} {side} your 28-day baseline"
    return f"比近 28 天基准{'低' if delta < 0 else '高'} {abs(delta)}"


def para_text(score, delta: int | None, res: dict | None = None) -> str:
    """hero 里那句解释。恢复度 + 与自己的基线比，两句并一句。

    传了 `res` 时，**结论被降级就把原因补上**：恢复度 98 却写着「别上强度」，
    不解释一句，用户只会觉得分数和结论自相矛盾（2026-12-01 真机问过
    「为什么数据很好，还是对我评价不高」——就是这行没写）。
    """
    meta = delta_text(delta)
    try:
        out = (f"Recovery {float(score):.0f}, {meta}." if I18N.is_en()
               else f"恢复度 {float(score):.0f}，{meta}。")
    except (TypeError, ValueError):
        out = meta + "."
    if res:
        try:
            from .coach import stance

            st = stance(res)
            if st.get("soft") and st.get("why"):
                out += (f" Why today is easier: {st['why']}." if I18N.is_en()
                        else f"今天降级的原因：{st['why']}。")
        except Exception:      # noqa: BLE001 - 解释性文字，算不出来就不加
            pass
    return out


def session(res: dict) -> str:
    """今日处方：一句能直接执行的动作。"""
    s = (res.get("readiness") or {}).get("score")
    if s is None:
        return I18N.t("先同步数据")
    from .coach import pick_session

    return I18N.t(str(pick_session(res)["type"]))


def advice(res: dict) -> list[str]:
    """结论条下面那三个胶囊：处方 + 从 flags 里挑两条短的。

    原来这段写在 `ui.home_page` 里，网页版要同一份就得复制一遍。搬出来之后
    两端调同一个函数，改文案只改一处。
    """
    pills: list[str] = [session(res)]
    # 画像里的伤病：不自动降级（自述太模糊，不能当医生），但今天建议里要看得见；
    # 完整文本在 Evidence 的 `profile_injury`（结论可回放那一条）。
    if str((res.get("profile") or {}).get("injury") or "").strip():
        pills.append(I18N.t("注意伤病"))
    for f in (res.get("flags") or []):
        t = str(f.get("text") or "")
        if "，" in t:
            t = t.split("，", 1)[1]
        t = t.strip("。 ")
        if t and len(t) <= 8 and t not in pills:
            pills.append(t)
    return pills[:3]


# --------------------------------------------------------------------------
# 数字
# --------------------------------------------------------------------------
def _num(v, nd: int = 1):
    """JSON 安全的数字：None / 非数字一律 None，不让 float('nan') 漏到前端。"""
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f != f or f in (float("inf"), float("-inf")):
        return None
    return round(f, nd)


def _int(v):
    n = _num(v, 0)
    return None if n is None else int(n)


def _total_days(store) -> int | None:
    """库里一共攒了多少天记录（旧首页那颗「300 天数据」胶囊）。

    `stats_days` 只说明「这次算指标用了近 30 天」，不是用户的积累量；两个数
    并排会被读成「我的数据只剩 30 天了」。拿不到就返回 None，页面少显示一颗。
    """
    try:
        row = store.conn.execute(
            "SELECT COUNT(DISTINCT date) FROM daily").fetchone()
        return int(row[0]) if row and row[0] is not None else None
    except Exception:      # noqa: BLE001 - 老库没有 daily 表也不该让整页失败
        return None


def _text(v, limit: int = 0) -> str:
    s = str(v or "").strip()
    return s[:limit] if limit else s


def _plan_dto(plan: dict | None, today: str = "") -> dict:
    """计划只挑页面要用的字段：逐日 done / missed / rest 是 plan 自己算的，

    这里不重新判定——判定规则一改，就会出现「App 说没跑、网页说跑了」。
    """
    plan = plan or {}
    week = []
    for w in (plan.get("week") or []):
        items = w.get("items") or []
        km = 0.0
        for it in items:
            try:
                km += float(it.get("km") or 0)
            except (TypeError, ValueError):
                pass
        week.append({
            "date": _text(w.get("date"), 10),
            "dow": _text(w.get("dow"), 4),
            "rest": bool(w.get("rest")),
            "done": bool(w.get("done")),
            "missed": bool(w.get("missed")),
            "trained": bool(w.get("trained")),
            "km": _num(km, 1) if km else None,
            "count": len([x for x in items if not x.get("rest")]),
        })
    # 「今天的课」以日历今天为准：快照里的 today 是生成那一刻的日期，没同步
    # 的日子里会差一两天，直接把它的课当今天，用户会觉得课表错位。
    tdy = plan.get("today") or {}
    raw_items: list[dict] = []
    if today:
        raw_items = [x for w in (plan.get("week") or [])
                     if _text(w.get("date"), 10) == today
                     for x in (w.get("items") or []) if not x.get("rest")]
        if not raw_items and _text(tdy.get("date"), 10) == today:
            raw_items = [x for x in (tdy.get("items") or []) if not x.get("rest")]
    else:
        raw_items = [x for x in (tdy.get("items") or []) if not x.get("rest")]
    items = []
    for it in raw_items:
        items.append({
            "name": _text(it.get("name"), 40),
            "km": _num(it.get("km"), 1),
            "minutes": _int(it.get("minutes")),
            "sport": _text(it.get("sport"), 8),
        })
    return {
        "available": bool(plan.get("available", plan)),
        "source": _text(plan.get("source"), 12),
        "today": {"date": today or _text(tdy.get("date"), 10), "items": items},
        "week": week,
    }


# 今日结论的规则版本：改了 verdict / advice / stance 口径就 +1。
# decision_log 每条都记它，改公式前可以用它筛出「同一版本下的历史」做双跑对比。
RULE_VERSION = "today-v1"


def evidence(res: dict, day: str, delta: int | None = None,
             today: str | None = None) -> list[dict]:
    """把一次 derive 结果折算成 Evidence 列表——今日结论引用的就是这一份。

    只做「值 + 来源方式」的映射，不判断结论好坏：恢复度/负荷/睡眠债是
    本机按公式推的（derived），HRV/静息心率/睡眠时长是设备原值（measured），
    睡眠分在补录小睡后可能是估的（estimated），缺了就 missing。
    页面上的「估」标记、decision_log 的证据快照、以后的双跑对比，全都读这里。
    """
    from . import evidence as EV

    # 证据的「截至日期」是**数据实际日期**（`res["data_date"]`），不是请求日：
    # 数据停在 12-20、今天 12-24 时写 12-24 就是在撒谎，编号还会和规则问答 /
    # 首页两个样（`ev:2026-12-24:*` vs `ev:2026-12-20:*`）。没有 data_date
    # 的裸 res（单测）才退回传入的 day/today。
    day10 = str(res.get("data_date") or day or today or "")[:10]
    as_of = day10
    rd = res.get("readiness") or {}
    sleep = res.get("sleep") or {}
    load = res.get("load") or {}
    row = res.get("today") or {}
    out: list[dict] = []

    _ver = str((res.get("readiness_version") or "v1"))
    out.append(EV.derived("readiness", rd.get("score"), unit="分",
                          as_of=as_of, source="local",
                          note=("恢复度（v2）" if _ver == "v2" else "恢复度")))
    if delta is not None:
        out.append(EV.derived("readiness_delta", delta, unit="分",
                              as_of=as_of, source="local",
                              note="相对近 28 天基线"))
    if sleep.get("total_h") is not None:
        out.append(EV.measured("sleep_total_h", round(float(sleep["total_h"]), 2),
                               unit="h", as_of=day10, source="device"))
    if sleep.get("score_est") is not None:
        out.append(EV.estimated("sleep_score", sleep.get("score_est"), unit="分",
                                as_of=day10, source="local", note="补录小睡后估算"))
    elif sleep.get("score") is not None:
        out.append(EV.measured("sleep_score", sleep.get("score"), unit="分",
                               as_of=day10, source="device"))
    debt = (sleep.get("debt") or {}).get("deficit_h")
    if debt is not None:
        out.append(EV.derived("sleep_debt_h", round(float(debt), 1), unit="h",
                              as_of=day10, source="local", note="近 7 天累计缺口"))

    hrv = row.get("hrv_night")
    out.append(EV.measured("hrv_night", hrv, unit="ms", as_of=day10,
                           source="device")
               if hrv is not None else
               EV.missing("hrv_night", unit="ms", as_of=day10, source="device",
                          note="昨晚没有 HRV"))
    rhr = row.get("resting_hr")
    out.append(EV.measured("resting_hr", rhr, unit="bpm", as_of=day10,
                           source="device")
               if rhr is not None else
               EV.missing("resting_hr", unit="bpm", as_of=day10, source="device",
                          note="没有静息心率"))

    # 画像里的伤病（用户自述）：不进恢复度打分，但结论要引用它，可回放
    _inj = str((res.get("profile") or {}).get("injury") or "").strip()
    if _inj:
        out.append(EV.make("profile_injury", _inj[:40], as_of=day10, source="user",
                           method="measured", confidence="medium",
                           note="你填写的旧伤/当前不适"))

    # 训练负荷：有值才记（没练过的人这三项都是 None，记 missing 没意义）
    for key, val, unit, note in (
            ("load_acute_7d", load.get("acute_7d"), "", "7 天负荷"),
            ("load_ctl", load.get("ctl"), "", "长期负荷（42 天均值）"),
            ("load_tsb", load.get("tsb"), "", "训练状态（长期减短期）"),
            ("load_acwr", load.get("acwr"), "", "急慢性负荷比")):
        if val is not None:
            out.append(EV.derived(key, val, unit=unit, as_of=day10,
                                  source="local", note=note))
    return out


''
def build(store, day: str, today: str | None = None,
          plan: dict | None = None, res: dict | None = None) -> dict:
    """把一次「今日」要的全部数据算成 JSON 安全的 dict。

    `day` 是「最后有数据的那天」，`today` 是日历今天（不传就当同一天）。
    两者分开是因为没同步的日子里，恢复度看的是最后一次数据，而计划看日历。
    `res` 可选：调用方（对话规则层等）已经算过 `metrics.derive` 时直接传进来，
    避免同一份数在同一次请求里算两遍；不传就自己算。
    """
    import datetime as dt

    day = str(day)[:10]
    today = str(today or day)[:10]
    if res is None:
        res = M.derive(store, day)
    rd = res.get("readiness") or {}
    load = res.get("load") or {}
    sleep = res.get("sleep") or {}
    body = res.get("body") or {}
    series = res.get("series") or {}
    row = res.get("today") or {}
    hist = res.get("history") or []
    week = res.get("week") or {}

    score = rd.get("score")
    try:
        data_date = str(res.get("data_date") or day)[:10]
    except (TypeError, ValueError):
        data_date = day
    try:
        stale = max(0, (dt.date.fromisoformat(today)
                        - dt.date.fromisoformat(data_date)).days)
    except (TypeError, ValueError):
        stale = 0

    rhr_base = M.baseline(hist, "resting_hr") if hist else None
    hrv_base = M.baseline(hist, "hrv_night") if hist else None
    debt = sleep.get("debt") or {}
    sc = sleep.get("score_est")
    if sc is None:
        sc = sleep.get("score")

    recent = []
    for a in (res.get("activities") or [])[:8]:
        # `raw` 是整包设备 JSON（几 KB 一条），绝不进接口。
        recent.append({
            "aid": _text(a.get("activity_id"), 24),
            "date": _text(a.get("date"), 10),
            "type": _text(a.get("type"), 24),
            "name": _text(a.get("name"), 40),
            "km": _num((a.get("distance_m") or 0) / 1000.0, 2),
            "dur_s": _int(a.get("duration_s")),
            "pace_s": _int(a.get("pace_s_km")),
            "hr": _int(a.get("avg_hr")),
            # 旧首页每条活动右边写着「负荷 76」。列表里没有这个数，用户就得
            # 点进活动才知道今天练得重不重——那就不是首屏了。
            "load": _int(a.get("load") or a.get("training_load")),
        })

    # 「最近活动」的一周汇总：旧首页是一行大字（68.1 km · 最近 7 天 +
    # 10 次 · 13h39 · 爬升 1636 m）+ 七根按天的柱。**终点是数据最后一天**，
    # 不是今天：数据停了两天时按今天画会多出两根空柱，看着像这两天没练。
    try:
        _end = dt.date.fromisoformat(data_date)
        _dates = [(_end - dt.timedelta(days=6 - i)).isoformat() for i in range(7)]
    except (TypeError, ValueError):
        _dates = []
    _wacts = [a for a in (res.get("activities") or [])
              if _dates and _dates[0] <= str(a.get("date") or "") <= _dates[-1]]
    _by_day = {d: 0.0 for d in _dates}
    for a in _wacts:
        _d = str(a.get("date") or "")
        if _d in _by_day:
            _by_day[_d] += float(a.get("distance_m") or 0) / 1000.0
    week_act = {
        "dates": _dates,
        "km": [round(_by_day[d], 2) for d in _dates],
        "count": len(_wacts),
        "dur_s": int(sum(float(a.get("duration_s") or 0) for a in _wacts)),
        "ascent": int(sum(float(a.get("ascent") or 0) for a in _wacts)),
    }

    nut = res.get("nutrition") or {}
    nut_dto = {"ok": bool(nut.get("ok"))}
    if nut.get("ok"):
        eat = nut.get("intake") or {}
        nut_dto.update({
            "target_kcal": _int(nut.get("target_kcal")),
            "left_kcal": _int(nut.get("left_kcal")),
            "protein_g": _int(nut.get("protein_g")),
            "carb_g": _int(nut.get("carb_g")),
            "fat_g": _int(nut.get("fat_g")),
            "intake": {
                "kcal": _int(eat.get("kcal")),
                "protein_g": _int(eat.get("protein_g")),
                "carb_g": _int(eat.get("carb_g")),
                "fat_g": _int(eat.get("fat_g")),
            },
        })

    delta = baseline_delta(hist, score)
    evs = evidence(res, day, delta, today=today)
    from . import evidence as EV

    out = {
        "ok": True,
        "date": today,
        "data_date": data_date,
        "stale_days": stale,
        "readiness": {
            "score": _int(score),
            "level": _text(rd.get("level"), 8),
            "verdict": verdict(score, res),
            "delta": delta,
            "delta_text": delta_text(delta),
            "para": para_text(score, delta, res),
            "parts": [{
                "name": _text(p.get("name"), 8),
                "score": _int(p.get("score")),
                "detail": _text(p.get("detail"), 40),
            } for p in (rd.get("parts") or [])],
        },
        "load": {
            "acute_7d": _num(load.get("acute_7d"), 0),
            "ctl": _num(load.get("ctl"), 1),
            "tsb": _num(load.get("tsb"), 1),
            "acwr": _num(load.get("acwr"), 2),
            "acwr_state": _text(load.get("acwr_state"), 12),
            "label": _text(load.get("label"), 24),
            "dates": [_text(d, 10) for d in (load.get("series_dates") or [])],
            "ctl_series": [_num(x, 1) for x in (load.get("ctl_series") or [])],
            "atl_series": [_num(x, 1) for x in (load.get("atl_series") or [])],
        },
        "sleep": {
            "total_h": _num(sleep.get("total_h"), 2),
            "score": _int(sc),
            "estimated": sleep.get("score_est") is not None,
            "debt_h": _num(debt.get("deficit_h"), 1),
            "deep_min": _int(sleep.get("deep_min")),
            "rem_min": _int(sleep.get("rem_min")),
            "light_min": _int(sleep.get("light_min")),
            "start": _text(sleep.get("start"), 16),
            "end": _text(sleep.get("end"), 16),
        },
        "body": {
            "weight": _num(body.get("latest"), 2),
            "date": _text(body.get("latest_date"), 10),
            "body_fat": _num(body.get("body_fat"), 1),
            "muscle": _num(body.get("muscle"), 1),
            "bmi": _num(body.get("bmi"), 1),
            "avg7": _num(body.get("avg7"), 2),
            "delta_w": _num(body.get("delta_w"), 2),
            "stale_days": _int(body.get("stale_days")),
            "series": [{"date": _text(p[0], 10), "kg": _num(p[1], 2)}
                       for p in (body.get("series") or [])[-30:] if len(p) >= 2],
        },
        "vitals": {
            "hrv": _num(row.get("hrv_night"), 0),
            "hrv_base": _num(hrv_base, 0),
            "rhr": _num(row.get("resting_hr"), 0),
            "rhr_base": _num(rhr_base, 0),
            "rhr_src": _text(row.get("rhr_src"), 12),
            "week": {k: {"now": _num((week.get(k) or {}).get("now"), 1),
                         "prev": _num((week.get(k) or {}).get("prev"), 1),
                         "delta": _num((week.get(k) or {}).get("delta"), 1)}
                     for k in ("hrv", "rhr", "sleep_h")},
            "spark": {
                "hrv": [_num(x, 0) for x in (series.get("hrv") or [])[-14:]],
                "rhr": [_num(x, 0) for x in (series.get("rhr") or [])[-14:]],
                "sleep_h": [_num(x, 1) for x in (series.get("sleep_h") or [])[-14:]],
            },
        },
        "plan": _plan_dto(plan, today),
        "advice": advice(res),
        "flags": [{"level": _text(f.get("level"), 8),
                   "text": _text(f.get("text"), 60)}
                  for f in (res.get("flags") or [])][:6],
        "recent": recent,
        "week_act": week_act,
        "nutrition": nut_dto,
        "meta": {"stats_days": len(hist),
                 "total_days": _total_days(store)},
    }
    # 结论引用 Evidence：每个数都能回查「从哪来、截至何时、是不是估的」，
    # 决策日志（memory.decision_log）存的就是这份快照 + id 列表。
    out["evidence"] = evs
    out["decision"] = {
        "headline": out["readiness"]["verdict"],
        "action": session(res),
        "rule_version": ("today-v2" if str(res.get("readiness_version")) == "v2"
                         else RULE_VERSION),
        "evidence_ids": EV.ids(evs),
    }
    out["readiness_version"] = str(res.get("readiness_version") or "v1")
    # 决策上下文（与首页/教练/周复盘同一份，来自 metrics.derive 的统一注入）：
    # 画像摘要 + 最近赛事倒计时，页面要展示「依据」时不再自己去读一份画像。
    _prof = res.get("profile") or {}
    out["profile"] = {
        "injury": str(_prof.get("injury") or ""),
        "goal": str(_prof.get("goal") or ""),
        "weekly_target": _prof.get("weekly_target"),
        "sleep_need_h": _prof.get("sleep_need_h"),
    }
    out["race_days"] = res.get("race_days")
    return out

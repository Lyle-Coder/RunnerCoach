# -*- coding: utf-8 -*-
"""教练对话的规则问答层（P2 #12）：问 → 证据 → 动作。

没有配模型也能把高频问题答清楚：今天能不能上强度、为什么分数掉了、
这周是不是跑太快了、昨晚睡得怎么样、比赛前怎么减量、体重趋势。

三条纪律
--------
1. **一个数只有一个来源**：全部来自 `metrics.derive` + `todayapi.build`
   （与首页 / `/api/v1/today` / 周复盘同一份），不在这里重新算一套。
2. **每个数字都能回查**：答案带 `evidence`（`evidence.make` 的列表，带 id），
   页面在气泡下画「依据」；`evidence_ids` 给决策日志 / 测试用。
3. **越界就说不确定**：没匹配到、数据缺失、或者要求改课表这类写操作，
   都直说做不到 / 不确定，并给出能问的方向，不编。

中文 / 英文走同一套结构：句子用 `_L(zh, en)` 选，标签与快捷问用同一张表，
`detect()` 同时认中英文关键词（快捷问在英文界面里也是英文）。
"""
from __future__ import annotations

import datetime as dt
import re

from . import coach
from . import i18n as I18N
from . import metrics as M
from . import todayapi as T

SUGGESTIONS = [
    "今天能跑强度吗？",
    "为什么分数掉了？",
    "这周跑量是不是加太快了？",
    "昨晚睡得怎么样？",
    "比赛前怎么减量？",
]
SUGGESTIONS_EN = [
    "Can I run hard today?",
    "Why did my recovery score drop?",
    "Am I ramping up too fast this week?",
    "How did I sleep last night?",
    "How should I taper before the race?",
]

# 证据键 → 页面上的名字（与首页 todayapi.evidence 的 key 一一对应）
EV_LABEL = {
    "readiness": "恢复度",
    "readiness_delta": "相对基线",
    "sleep_total_h": "睡眠",
    "sleep_score": "睡眠分",
    "sleep_debt_h": "睡眠债",
    "hrv_night": "HRV",
    "resting_hr": "静息心率",
    "load_acute_7d": "7 天负荷",
    "load_ctl": "长期负荷",
    "load_tsb": "训练状态",
    "load_acwr": "负荷比",
    "profile_injury": "伤病",
    "body_weight": "体重",
    "body_fat": "体脂",
    "body_muscle": "肌肉",
}
EV_LABEL_EN = {
    "readiness": "Recovery",
    "readiness_delta": "vs baseline",
    "sleep_total_h": "Sleep",
    "sleep_score": "Sleep score",
    "sleep_debt_h": "Sleep debt",
    "hrv_night": "HRV",
    "resting_hr": "Resting HR",
    "load_acute_7d": "7-day load",
    "load_ctl": "Long-term load",
    "load_tsb": "Training status",
    "load_acwr": "ACWR",
    "profile_injury": "Injury",
    "body_weight": "Weight",
    "body_fat": "Body fat",
    "body_muscle": "Muscle",
}

# 气泡下「依据」默认展示的顺序：核心几条（太多会把对话淹没）
_CORE_KEYS = ("readiness", "sleep_total_h", "sleep_score", "sleep_debt_h",
              "hrv_night", "resting_hr", "load_acwr", "profile_injury")


# --------------------------------------------------------------------------
# 语言小工具
# --------------------------------------------------------------------------
def _en() -> bool:
    return I18N.is_en()


def _L(zh: str, en: str, **kw) -> str:
    """按当前语言选一句并填占位符（规则句子带数字，不适合塞进 en.py 静态表）。"""
    s = en if _en() else zh
    return s.format(**kw) if kw else s


def suggestions() -> list[str]:
    """教练页「快捷问」与「不确定时能给的方向」共用这一份（按语言分派）。"""
    return list(SUGGESTIONS_EN if _en() else SUGGESTIONS)


def ev_label_map() -> dict:
    """依据芯片的中文/英文名（aiui.render 注入给前端，不在 JS 里再抄一份）。"""
    return dict(EV_LABEL_EN if _en() else EV_LABEL)


# --------------------------------------------------------------------------
# 小工具
# --------------------------------------------------------------------------
def _norm(q: str) -> str:
    return re.sub(r"\s+", "", str(q or "")).lower()


def _has(q: str, words) -> bool:
    return any(w in q for w in words)


def fmt_value(v, unit: str = "") -> str:
    """数字转人话：整数不带小数点，小数十进制；None / 非数字给「—」。"""
    if v is None or isinstance(v, bool):
        return "—"
    if isinstance(v, (int, float)):
        f = float(v)
        if f != f or f in (float("inf"), float("-inf")):
            return "—"
        if abs(f - round(f)) < 1e-6:
            s = str(int(round(f)))
        else:
            s = f"{f:.2f}".rstrip("0").rstrip(".")
    else:
        s = str(v)
    if unit == "分" and _en():
        unit = "pts"
    return f"{s} {unit}".strip() if unit else s


def ev_text(ev: dict) -> str:
    """一条证据的人话值：估算补「（估）」，缺失给「—」。"""
    if not isinstance(ev, dict) or ev.get("method") == "missing":
        return "—"
    t = fmt_value(ev.get("value"), str(ev.get("unit") or ""))
    if ev.get("method") == "estimated":
        t += _L("（估）", " (est.)")
    return t


def _by_key(evs) -> dict:
    return {str(e.get("key") or ""): e for e in (evs or [])
            if isinstance(e, dict) and e.get("key")}


def pick_evidence(evs, keys=None) -> list[dict]:
    """按固定顺序挑出要展示 / 引用的证据（只留非缺失的）。"""
    by = _by_key(evs)
    out: list[dict] = []
    for k in (keys or _CORE_KEYS):
        e = by.get(k)
        if e and e.get("method") != "missing" and e.get("value") is not None:
            out.append(e)
    return out


def _ev_ids(evs) -> list[str]:
    return [str(e.get("id") or "") for e in (evs or [])
            if isinstance(e, dict) and e.get("id")]


def _data_day(store, day: str) -> str:
    """那一天（含）之前最后有数据的日子。没有数据就原样返回。"""
    row = store.conn.execute(
        "SELECT MAX(date) FROM activities WHERE date<=?", (day,)).fetchone()
    have = store.conn.execute(
        "SELECT MAX(date) FROM daily WHERE date<=?", (day,)).fetchone()
    return max([x[0] for x in (row, have) if x and x[0]] or [""]) or day


def _signed(n) -> str:
    try:
        v = int(round(float(n)))
    except (TypeError, ValueError):
        return "—"
    return f"+{v}" if v > 0 else str(v)


def _act_text(act: str) -> str:
    """动作那句话：中文原样；英文能翻就翻，翻不出来宁可不显示（别中英混排）。"""
    a = str(act or "").strip()
    if not _en():
        return a
    t = I18N.translate_text(a)
    return t if t and not re.search(r"[\u4e00-\u9fff]", t) else ""


def _profile(db=None) -> dict:
    try:
        from . import memory as _MEM

        return _MEM.profile(db=db) or {}
    except Exception:              # noqa: BLE001 - 读不到画像按没填
        return {}


# --------------------------------------------------------------------------
# 意图识别
# --------------------------------------------------------------------------
_MOVE_WORDS = ("挪", "改课", "调课", "换课", "改天", "调到", "移课", "改时间",
               "调整课表", "修改课表", "换一天", "换个日子", "帮我改")
_PLAN_WORDS = ("课表", "计划", "训练课")
_PLAN_VERBS = ("改", "调", "换", "挪", "删", "去掉")

# 英文关键词（英文界面 / 英文快捷问）
_EN_MOVE = ("move my", "move the workout", "move workout", "reschedule",
            "swap my", "swap the", "change my plan", "shift my", "move saturday",
            "move sunday", "move monday", "move tuesday", "move wednesday",
            "move thursday", "move friday")
_EN_WHY = ("why", "reason")
_EN_WHY_OBJ = ("score", "recovery", "drop", "dropped", "fell", "lower", "low",
               "down", "dip", "decline")
_EN_HARD = ("hard", "intensity", "interval", "intervals", "tempo",
            "quality session", "can i run", "can i train", "should i run",
            "should i train", "train today", "run today", "rest day",
            "push today", "workout today")
_EN_SLEEP = ("sleep", "slept", "nap")
_EN_RACE = ("race", "marathon", "half", "taper", "tapering", "event")
_EN_WEEK = ("mileage", "this week", "last week", "weekly", "volume",
            "training load", "too fast", "too much", "ramp", "acwr")
_EN_BODY = ("weight", "body fat", "bodyfat", "muscle", "lean")
_EN_STATE = ("how am i", "status", "state", "feeling", "ready", "shape",
             "how is my recovery")


def detect(q: str) -> str:
    """把一句中文/英文问题映射到意图键；匹配不到返回 unknown。"""
    s = _norm(q)                      # 去空格：中文匹配用（「能 跑」也认）
    sw = re.sub(r"\s+", " ", str(q or "")).strip().lower()  # 英文保留词边界
    if not s:
        return "unknown"
    if (_has(s, _MOVE_WORDS) or _has(sw, _EN_MOVE)) \
            and not _has(sw, ("为什么", "为啥", "原因", "why", "reason")):
        return "move_plan"
    if _has(s, _PLAN_WORDS) and _has(s, _PLAN_VERBS) and _has(s, ("帮我", "可以", "能不能", "挪", "改", "换", "调")):
        # 「今天练什么」也可能带「课表」：只有明确是改动的动词才落这里
        if _has(s, ("挪", "改天", "调到", "换一天", "换课", "调课", "改课", "移课", "改时间", "帮我改", "改一下")):
            return "move_plan"
    if _has(s, ("为什么", "为啥", "原因", "怎么会", "怎么才")) and \
            _has(s, ("分数", "恢复度", "降", "掉", "低", "跌", "少")):
        return "why_score"
    if _has(sw, _EN_WHY) and _has(sw, _EN_WHY_OBJ):
        return "why_score"
    # 强度 / 今天练什么：先判，因为它包含「跑」「练」等宽词
    if _has(s, ("强度", "间歇", "节奏跑", "加量", "能跑", "能练", "可以跑", "可以练",
                "该不该练", "要不要练", "今天练什么", "今天怎么练", "今天该练",
                "休息吗", "要不要休息", "能上", "能加", "上量", "多跑")) or _has(sw, _EN_HARD):
        return "intensity"
    if _has(s, ("睡眠", "睡了", "睡得", "缺觉", "熬夜", "小睡", "睡不够", "没睡好")) or _has(sw, _EN_SLEEP):
        return "sleep"
    if _has(s, ("比赛", "赛事", "全马", "半马", "马拉松", "赛前", "减量", "还有几天", "开赛", "备赛")) or _has(sw, _EN_RACE):
        return "race"
    if _has(s, ("跑量", "本周", "这周", "上周", "负荷", "练得", "训练量", "加太快",
                "跑太多", "跑太少", "周目标", "跑了几次")) or _has(sw, _EN_WEEK):
        return "week"
    if _has(s, ("体重", "体脂", "肌肉", "胖", "瘦了", "减脂")) or _has(sw, _EN_BODY):
        return "body"
    if _has(s, ("状态", "怎么样", "如何", "恢复得", "我今天", "现在")) or "恢复度" in s \
            or _has(sw, _EN_STATE):
        return "state"
    return "unknown"


# --------------------------------------------------------------------------
# 各意图的答案：返回 (reply, evidence_list, action, uncertain)
# --------------------------------------------------------------------------
def _ans_intensity(res, dto, evs) -> tuple[str, list, str, bool]:
    r = dto.get("readiness") or {}
    sl = dto.get("sleep") or {}
    ld = dto.get("load") or {}
    vt = dto.get("vitals") or {}
    st = coach.stance(res)
    ps = coach.pick_session(res)
    typ = str(ps.get("type") or "")
    inten = str(ps.get("intensity") or "")
    easy = coach._easy(inten)
    score = r.get("score")
    act = str((dto.get("decision") or {}).get("action") or T.session(res))
    if score is None:
        return (_L("今天的数据还没同步上来，强度这件事我不替你拍板——"
                   "先同步设备，没数据时按体感来，别硬上。",
                   "Today's data hasn't synced yet, so I won't decide intensity "
                   "for you. Sync your device first; without data, go by feel "
                   "and don't push hard."), [], "", True)
    done_today = ("已完成" in typ or "已训练" in typ or "加练" in typ
                  or st.get("tone") == "ok" and "练完" in str(st.get("label") or ""))
    if done_today:
        head = _L("今天已经练完了，不用再上强度；接下来做放松恢复，别加练。",
                  "You've already trained today — no need for more intensity. "
                  "Do some recovery work and don't add a session.")
    elif "休息" in typ or st.get("tone") == "bad":
        head = _L("今天别上强度，先休息。", "No hard session today — rest first.")
    elif easy:
        head = _L("今天先别上强度，按轻松档来。",
                  "No intensity today — keep it in the easy zone.")
    elif st.get("soft"):
        head = _L("今天先别上强度，降一档更稳。",
                  "Better drop a gear today and skip the intensity.")
    elif float(score) >= 85:
        head = _L("可以按计划练；强度课按课表来，别自己再加量。",
                  "You can train as planned; keep the quality session as "
                  "scheduled and don't add volume.")
    else:
        head = _L("可以练，但别加量；强度按课表走。",
                  "You can train, but don't add volume — keep the intensity "
                  "to the schedule.")
    _lv = str(r.get("level") or "—")
    if _en():
        _lv = I18N.translate_text(_lv)
    facts = [_L("恢复度 {v}（{lv}）", "Recovery {v} ({lv})",
                v=fmt_value(score, "分"), lv=_lv)]
    if sl.get("total_h") is not None:
        facts.append(_L("昨夜睡眠 {v}", "Sleep last night {v}",
                        v=fmt_value(sl.get("total_h"), "h")))
    if sl.get("debt_h") is not None:
        facts.append(_L("近 7 天睡眠债 {v}", "7-day sleep debt {v}",
                        v=fmt_value(sl.get("debt_h"), "h")))
    if vt.get("hrv") is not None:
        facts.append("HRV " + fmt_value(vt.get("hrv"), "ms"))
    if vt.get("rhr") is not None:
        facts.append(_L("静息心率 {v}", "Resting HR {v}",
                        v=fmt_value(vt.get("rhr"), "bpm")))
    if ld.get("acwr") is not None:
        facts.append(_L("负荷比 {v}", "ACWR {v}", v=fmt_value(ld.get("acwr"))))
    reply = head + "\n" + (", " if _en() else "，").join(facts) + ("." if _en() else "。")
    why = str(st.get("why") or "").strip()
    if why:
        reply += "\n" + _L("降级原因：{w}。", "Downgraded because: {w}.", w=why)
    rx = []
    for x in (typ, ps.get("duration"), inten):
        t = str(x or "").strip()
        if not t or t == "—":
            continue
        if _en():
            t = I18N.translate_text(t)
            # 词条缺了就跳过这一小段，别让英文句子里夹中文
            if re.search(r"[\u4e00-\u9fff]", t):
                continue
        rx.append(t)
    if rx and not done_today:
        reply += "\n" + _L("处方：", "Session: ") + " · ".join(rx) + ("." if _en() else "。")
    _a = _act_text(act)
    if _a and _a != head and not done_today:
        reply += "\n" + _L("今天先做：{a}。", "Do now: {a}.", a=_a)
    ev = pick_evidence(evs, ("readiness", "sleep_total_h", "sleep_debt_h",
                             "hrv_night", "resting_hr", "load_acwr",
                             "profile_injury"))
    return reply, ev, act, False


def _ans_why_score(res, dto, evs) -> tuple[str, list, str, bool]:
    r = dto.get("readiness") or {}
    score = r.get("score")
    delta = r.get("delta")
    dtxt = str(r.get("delta_text") or "").strip()
    level = str(r.get("level") or "—")
    if _en():
        level = I18N.translate_text(level)
    act = str((dto.get("decision") or {}).get("action") or "")
    if score is None:
        return (_L("今天还没有恢复度分数——最近一次数据没同步上来，"
                   "所以「为什么掉了」暂时答不了。先同步一次再看。",
                   "No recovery score yet — data hasn't synced, so I can't say "
                   "why it moved. Sync once and ask again."), [], "", True)
    if delta is None:
        _d = _L("还没有近 28 天基线", "no 28-day baseline yet")
    elif float(delta) >= 0:
        _n = int(round(abs(float(delta))))
        _d = _L(f"比近 28 天基线 +{_n}", f"{_n} above your 28-day baseline")
    else:
        _n = int(round(abs(float(delta))))
        _d = _L(f"比近 28 天基线 -{_n}", f"{_n} below your 28-day baseline")
    if dtxt and not _en():
        _d = dtxt
    if delta is None:
        head = _L("恢复度 {v}（{lv}）。{d}，暂时比不出「掉没掉」。",
                  "Recovery {v} ({lv}). {d}, so I can't tell if it dropped yet.",
                  v=fmt_value(score, "分"), lv=level, d=_d)
    elif float(delta) >= 0:
        head = _L("恢复度 {v}（{lv}），{d}，没有掉。",
                  "Recovery {v} ({lv}), {d} — no drop.",
                  v=fmt_value(score, "分"), lv=level, d=_d)
    else:
        head = _L("恢复度 {v}（{lv}），{d}。",
                  "Recovery {v} ({lv}), {d}.",
                  v=fmt_value(score, "分"), lv=level, d=_d)
    parts = [p for p in (r.get("parts") or []) if p.get("score") is not None]
    parts.sort(key=lambda p: float(p.get("score") or 0))
    lines = [head]
    if parts:
        def _part_txt(p):
            nm = str(p.get("name") or "")
            if _en():
                return f"{I18N.t(nm)} {fmt_value(p.get('score'), '分')}"
            sc = fmt_value(p.get("score"), "分")
            det = str(p.get("detail") or "").strip()
            # 详情只是把名字+分数念一遍时不重复（「睡眠 62 分（睡眠评分 62）」）；
            # 带「/」或「基线」的（如「75 ms / 基线 78」）是补充信息，保留。
            if det and not (det.startswith(nm) and "/" not in det and "基线" not in det):
                return f"{nm} {sc}（{det}）"
            return f"{nm} {sc}"

        weak = (", " if _en() else "、").join(_part_txt(p) for p in parts[:2])
        lines.append(_L("拖分最多的两项：{w}。", "Biggest drags: {w}.", w=weak))
    is_soft, why = coach.soft(res)
    if is_soft and why:
        lines.append(_L("被压低/降一档的原因：{w}。",
                        "Reason for the downgrade: {w}.", w=why))
    _a = _act_text(act)
    if _a:
        lines.append(_L("今天先做：{a}。", "Do now: {a}.", a=_a))
    ev = pick_evidence(evs, ("readiness", "readiness_delta", "sleep_score",
                             "sleep_total_h", "sleep_debt_h", "hrv_night",
                             "resting_hr", "load_acwr", "profile_injury"))
    return "\n".join(lines), ev, act, False


def _ans_sleep(res, dto, evs) -> tuple[str, list, str, bool]:
    sl = dto.get("sleep") or {}
    vt = dto.get("vitals") or {}
    act = str((dto.get("decision") or {}).get("action") or "")
    if sl.get("total_h") is None and sl.get("debt_h") is None:
        return (_L("昨晚的睡眠数据还没同步上来，这一项我现在看不到；"
                   "同步后我能说清了没睡够、睡了多久。",
                   "Last night's sleep hasn't synced yet — I can't see it right "
                   "now; sync and I can tell you how long you slept and whether "
                   "it was enough."), [], "", True)
    bits = []
    if sl.get("total_h") is not None:
        bits.append(_L("昨夜睡了 {v}", "Slept {v} last night",
                       v=fmt_value(sl.get("total_h"), "h")))
    if sl.get("score") is not None:
        bits.append(_L("睡眠分 {v}", "Sleep score {v}",
                       v=fmt_value(sl.get("score"), "分"))
                    + ((_L("（估）", " (est.)")) if sl.get("estimated") else ""))
    if sl.get("debt_h") is not None:
        bits.append(_L("近 7 天累计睡眠债 {v}", "7-day sleep debt {v}",
                       v=fmt_value(sl.get("debt_h"), "h")))
    sep = ", " if _en() else "，"
    lines = [sep.join(bits) + ("." if _en() else "。")]
    if vt.get("hrv") is not None:
        base = vt.get("hrv_base")
        if base is not None:
            _b = (f" / baseline {fmt_value(base, 'ms')}" if _en()
                  else f"（基线 {fmt_value(base, 'ms')}）")
        else:
            _b = ""
        lines.append(_L("夜间 HRV {v}{b}。", "Night HRV {v}{b}.",
                        v=fmt_value(vt.get("hrv"), "ms"), b=_b))
    debt = sl.get("debt_h")
    if debt is not None:
        try:
            if float(debt) >= 6:
                lines.append(_L("睡眠债已经 {v}（警戒 6 小时），今晚优先补觉、强度往后挪。",
                                "Sleep debt is {v} (6 h+ is the warning line) — "
                                "prioritize sleep tonight and move intensity back.",
                                v=fmt_value(debt, "h")))
            elif float(debt) >= 3:
                lines.append(_L("睡眠债 {v}，不算少，今晚尽量早 30 分钟睡。",
                                "Sleep debt {v} — not small; try to get to bed "
                                "30 minutes earlier tonight.", v=fmt_value(debt, "h")))
            else:
                lines.append(_L("睡眠债 {v}，在可控范围。",
                                "Sleep debt {v} is under control.", v=fmt_value(debt, "h")))
        except (TypeError, ValueError):
            pass
    _a = _act_text(act)
    if _a:
        lines.append(_L("今天先做：{a}。", "Do now: {a}.", a=_a))
    ev = pick_evidence(evs, ("sleep_total_h", "sleep_score", "sleep_debt_h",
                             "hrv_night", "readiness"))
    return "\n".join(lines), ev, act, False


def _ans_week(store, res, dto, evs, day, profile) -> tuple[str, list, str, bool]:
    from . import weekreview as WR

    try:
        d = dt.date.fromisoformat(str(day)[:10])
    except ValueError:
        return (_L("这周的数据还没法统计（日期解析失败），我不瞎猜。",
                   "I can't compute this week's stats (bad date) — I won't guess."),
                [], "", True)
    start = (d - dt.timedelta(days=d.weekday())).isoformat()
    cur = WR.runs_between(store, start, d.isoformat())
    ps = dt.date.fromisoformat(start) - dt.timedelta(days=7)
    pe = dt.date.fromisoformat(start) - dt.timedelta(days=1)
    prev = WR.runs_between(store, ps.isoformat(), pe.isoformat())
    ld = dto.get("load") or {}
    lines = [_L(
        "这周（周一到 {dd}）跑了 {r} 次、{km}；上周 {pr} 次、{pkm}。",
        "This week (Mon–{dd}) you ran {r} times for {km}; last week {pr} "
        "times for {pkm}.",
        dd=str(day)[5:], r=cur["runs"], km=fmt_value(cur["km"], "km"),
        pr=prev["runs"], pkm=fmt_value(prev["km"], "km"))]
    acwr = ld.get("acwr")
    state = str(ld.get("acwr_state") or "").strip()
    if acwr is not None:
        try:
            a = float(acwr)
            if a > 1.3:
                lines.append(_L(
                    "负荷比 {v}（{st}）——超过 1.3 了，这周别再往上加量。",
                    "ACWR {v} (above 1.3) — don't add more volume this week.",
                    v=fmt_value(a), st=state or "偏高"))
            elif a < 0.8:
                lines.append(_L(
                    "负荷比 {v}（{st}）——比平时低，慢慢加回来就行，别一次补太多。",
                    "ACWR {v} (below 0.8) — lower than usual; ease back in and "
                    "don't make it all up at once.", v=fmt_value(a), st=state or "偏低"))
            else:
                lines.append(_L(
                    "负荷比 {v}（{st}），在正常范围。",
                    "ACWR {v} — in the normal range.",
                    v=fmt_value(a), st=state or "合理"))
        except (TypeError, ValueError):
            pass
    target = None
    try:
        from . import memory as _MEM

        target = _MEM.weekly_target(profile or {})
    except Exception:              # noqa: BLE001
        target = None
    if target:
        left = int(target) - int(cur["runs"])
        if left > 0:
            lines.append(_L("你的周目标是 {t} 次，目前完成 {r} 次，还差 {l} 次。",
                            "Your weekly target is {t} runs — {r} done, {l} to go.",
                            t=target, r=cur["runs"], l=left))
        else:
            lines.append(_L("你的周目标是 {t} 次，已经完成 {r} 次。",
                            "Your weekly target is {t} runs — {r} already done.",
                            t=target, r=cur["runs"]))
    act = str((dto.get("decision") or {}).get("action") or "")
    _a = _act_text(act)
    if _a:
        lines.append(_L("今天先做：{a}。", "Do now: {a}.", a=_a))
    ev = pick_evidence(evs, ("load_ctl", "load_acwr", "load_tsb",
                             "load_acute_7d", "readiness"))
    return "\n".join(lines), ev, act, False


def _ans_race(res, dto, evs, today_s, profile) -> tuple[str, list, str, bool]:
    from . import event as EVT

    try:
        evn = EVT.nearest_upcoming(dt.date.fromisoformat(str(today_s)[:10]))
    except Exception:              # noqa: BLE001 - 赛事档案坏了按没有比赛
        evn = None
    if not evn:
        return (_L("你还没登记正在准备的比赛，所以「赛前怎么减量」没有具体日期可算。"
                   "去赛事页登记后，我可以按 D-天数 给安排。",
                   "You haven't registered an upcoming race, so there's no date "
                   "to count down to. Add it on the Events page and I can plan "
                   "by D-days."), [], "", True)
    days = evn.get("days")
    name = str(evn.get("name") or _L("最近一场比赛", "your next race"))
    at = str(evn.get("date") or "")[:10]
    lines = [_L("最近一场是 {n}（{at}），还有 {d} 天（D-{d}）。",
                "Next race: {n} ({at}), {d} days to go (D-{d}).",
                n=name, at=at, d=days)]
    try:
        n = int(days)
    except (TypeError, ValueError):
        n = None
    if n is not None:
        if n <= 7:
            lines.append(_L(
                "最后一周：跑量降到平时的 50–60%，赛前 2 天只做 20–30 分钟轻松跑 + 几组加速跑激活；"
                "比赛日别试新鞋新补给。",
                "Race week: cut volume to 50–60% of normal; 2 days out only a "
                "20–30 min easy run plus a few strides; don't try new shoes or "
                "fuel on race day."))
        elif n <= 21:
            lines.append(_L(
                "赛前两周：先把跑量降到平时的 70–80%，保留一次短节奏（距离不超过比赛配速的 1/3）；"
                "最后一周再降到 50–60%。",
                "Two weeks out: cut volume to 70–80% of normal, keep one short "
                "tempo (no more than 1/3 the race distance); drop to 50–60% in "
                "race week."))
        else:
            lines.append(_L("距离还远：先把有氧底子和长距离跑稳，赛前 2–3 周再开始减量。",
                            "Plenty of time: build your aerobic base and long "
                            "runs; start tapering 2–3 weeks out."))
    ld = dto.get("load") or {}
    bits = []
    if ld.get("ctl") is not None:
        bits.append("CTL " + fmt_value(ld.get("ctl")))
    if ld.get("acwr") is not None:
        bits.append(_L("负荷比 {v}", "ACWR {v}", v=fmt_value(ld.get("acwr"))))
    if ld.get("tsb") is not None:
        bits.append("TSB " + fmt_value(ld.get("tsb")))
    if bits:
        lines.append(_L("当前：", "Current: ") + (", " if _en() else "，").join(bits)
                     + ("." if _en() else "。"))
    goal = str((profile or {}).get("goal") or "").strip()
    if goal:
        lines.append(_L("你填的目标：{g}。", "Your goal: {g}.", g=goal))
    act = str((dto.get("decision") or {}).get("action") or "")
    _a = _act_text(act)
    if _a and (n is None or n > 7):
        lines.append(_L("今天先做：{a}。", "Do now: {a}.", a=_a))
    ev = pick_evidence(evs, ("readiness", "load_ctl", "load_acwr", "load_tsb"))
    return "\n".join(lines), ev, act, False


def _ans_body(res, dto, evs) -> tuple[str, list, str, bool]:
    from . import evidence as EV

    b = dto.get("body") or {}
    w = b.get("weight")
    if w is None:
        return (_L("还没有体重记录——连上体重秤或导入 CSV 后，我才能按趋势回答（现在不猜）。",
                   "No weight records yet — connect a scale or import CSV and I "
                   "can answer by trend (not guessing)."), [], "", True)
    if _en():
        head = "Latest weight " + fmt_value(w, "kg")
        if b.get("date"):
            head += f" (as of {b.get('date')}"
            if b.get("stale_days"):
                head += f", {b.get('stale_days')} days since last weigh-in"
            head += ")"
        bits = [head]
        comp = []
        if b.get("body_fat") is not None:
            comp.append("body fat " + fmt_value(b.get("body_fat"), "%"))
        if b.get("muscle") is not None:
            comp.append("muscle " + fmt_value(b.get("muscle"), "kg"))
        if comp:
            bits.append(", ".join(comp))
        if b.get("delta_w") is not None:
            try:
                d = float(b.get("delta_w"))
                bits.append("vs 7-day average "
                            + ("+" if d > 0 else "") + fmt_value(d, "kg"))
            except (TypeError, ValueError):
                pass
        reply = ("; ".join(bits) + ".\nBody composition fluctuates: ±0.5 kg "
                 "day to day on a home scale is noise — watch the two-week trend.")
    else:
        bits = [f"最近体重 {fmt_value(w, 'kg')}"]
        if b.get("date"):
            bits[0] += f"（{b.get('date')}"
            if b.get("stale_days"):
                bits[0] += f"，已 {b.get('stale_days')} 天没称"
            bits[0] += "）"
        comp = []
        if b.get("body_fat") is not None:
            comp.append(f"体脂 {fmt_value(b.get('body_fat'), '%')}")
        if b.get("muscle") is not None:
            comp.append(f"肌肉 {fmt_value(b.get('muscle'), 'kg')}")
        if comp:
            bits.append("，".join(comp))
        if b.get("delta_w") is not None:
            try:
                d = float(b.get("delta_w"))
                bits.append(f"较 7 天平均 {('+' if d > 0 else '')}{fmt_value(d, 'kg')}")
            except (TypeError, ValueError):
                pass
        reply = "；".join(bits) + "。\n体成分波动是正常的：家用秤一天浮动 ±0.5 kg 不用当真，看两周趋势。"
    out = []
    as_of = str(b.get("date") or "")[:10] or "na"
    out.append(EV.measured("body_weight", w, unit="kg", as_of=as_of,
                           source="device", note="最近一次称重"))
    if b.get("body_fat") is not None:
        out.append(EV.measured("body_fat", b.get("body_fat"), unit="%",
                               as_of=as_of, source="device"))
    if b.get("muscle") is not None:
        out.append(EV.measured("body_muscle", b.get("muscle"), unit="kg",
                               as_of=as_of, source="device"))
    return reply, out, "", False


def _ans_state(res, dto, evs) -> tuple[str, list, str, bool]:
    r = dto.get("readiness") or {}
    sl = dto.get("sleep") or {}
    vt = dto.get("vitals") or {}
    ld = dto.get("load") or {}
    st = coach.stance(res)
    score = r.get("score")
    act = str((dto.get("decision") or {}).get("action") or "")
    if score is None:
        return (_L("今天的数据还没同步上来，状态暂时说不清——同步后再问我。",
                   "Today's data hasn't synced yet, so I can't assess your "
                   "state — sync first and ask again."), [], "", True)
    lines = [f"{st.get('label') or '—'}" + ("." if _en() else "。")]
    sep = ", " if _en() else "，"
    _lv = str(r.get("level") or "—")
    if _en():
        _lv = I18N.translate_text(_lv)
    head = _L("恢复度 {v}（{lv}", "Recovery {v} ({lv}",
              v=fmt_value(score, "分"), lv=_lv)
    if r.get("delta") is not None:
        _n = _signed(r.get("delta"))
        head += _L(f"，比基线 {_n} 分", f", {_n} vs baseline")
    head += ")"
    if sl.get("total_h") is not None:
        head += sep + _L("昨夜睡眠 {v}", "sleep last night {v}",
                         v=fmt_value(sl.get("total_h"), "h"))
    if vt.get("hrv") is not None:
        head += sep + "HRV " + fmt_value(vt.get("hrv"), "ms")
    if ld.get("acwr") is not None:
        head += sep + _L("负荷比 {v}", "ACWR {v}", v=fmt_value(ld.get("acwr")))
    lines.append(head + ("." if _en() else "。"))
    why = str(st.get("why") or "").strip()
    if why:
        lines.append(_L("降级原因：{w}。", "Downgraded because: {w}.", w=why))
    _a = _act_text(act)
    if _a:
        lines.append(_L("今天先做：{a}。", "Do now: {a}.", a=_a))
    ev = pick_evidence(evs)
    return "\n".join(lines), ev, act, False


def _ans_move_plan() -> tuple[str, list, str, bool]:
    reply = _L("改课表这件事我不在对话里替你做——去「计划」页可以直接改日期、换课或跳过。"
               "对话这里我只读数据、给判断，不会偷偷改你的安排。",
               "I don't edit your plan in chat — go to the Plan page to move a "
               "session, swap it or skip it. Here I only read data and give a "
               "call; I won't change your schedule silently.")
    return reply, [], _L("去计划页改课表", "Open the Plan page"), False


def _boundary_reply() -> str:
    sug = suggestions()
    if _en():
        return ("I can't give a reliable answer from your data for that — I'd "
                "rather not guess. I can answer: "
                + "; ".join(s.rstrip("?") for s in sug) + ".")
    return ("这个问题我现在没法从你的数据里给出可靠的答案，不想瞎说。"
            "我能直接回答的是：" + "、".join(s.rstrip("？") for s in sug) + "。")


# --------------------------------------------------------------------------
# 入口
# --------------------------------------------------------------------------
def answer(question: str, *, date: str | None = None, today: str | None = None,
           store=None, db=None, res: dict | None = None,
           dto: dict | None = None, profile: dict | None = None) -> dict:
    """回答一句问题，返回 {handled, intent, reply, evidence, evidence_ids, ...}。

    `handled=False` 时 `uncertain=True`：调用方（`aicoach.chat`）在配了模型时
    会转给模型自由回答；没配模型就直接用这里的「不确定」回复。
    """
    q = str(question or "").strip()
    if not q:
        return {"ok": False, "handled": False, "intent": "input",
                "error": "没有要回答的问题", "uncertain": True}
    today_s = str(today or date or dt.date.today().isoformat())[:10]
    intent = detect(q)
    if intent == "unknown":
        return {"ok": True, "handled": False, "intent": "unknown",
                "reply": _boundary_reply(), "action": "", "uncertain": True,
                "evidence": [], "evidence_ids": [], "suggestions": suggestions()}
    if intent == "move_plan":
        reply, ev, act, unc = _ans_move_plan()
        return {"ok": True, "handled": True, "intent": intent, "reply": reply,
                "action": act, "uncertain": unc, "evidence": ev,
                "evidence_ids": _ev_ids(ev),
                "link": {"href": "/plan", "label": _L("去计划页", "Plan")}}

    own = False
    if store is None:
        from . import fetch
        from .store import Store

        store = Store(db or fetch.default_db())
        own = True
    try:
        day = _data_day(store, str(date or today_s)[:10])
        if res is None:
            res = M.derive(store, day)
        if dto is None:
            dto = T.build(store, day, today=today_s, res=res)
        evs = list(dto.get("evidence") or [])
        if profile is None:
            profile = _profile(db=getattr(store, "path", None) or db)
        if intent == "intensity":
            reply, ev, act, unc = _ans_intensity(res, dto, evs)
        elif intent == "why_score":
            reply, ev, act, unc = _ans_why_score(res, dto, evs)
        elif intent == "sleep":
            reply, ev, act, unc = _ans_sleep(res, dto, evs)
        elif intent == "week":
            reply, ev, act, unc = _ans_week(store, res, dto, evs, day, profile)
        elif intent == "race":
            reply, ev, act, unc = _ans_race(res, dto, evs, today_s, profile)
        elif intent == "body":
            reply, ev, act, unc = _ans_body(res, dto, evs)
        else:
            reply, ev, act, unc = _ans_state(res, dto, evs)
        # 数据过期时把「截至哪天」说清楚：别把旧数当今天
        stale = int(dto.get("stale_days") or 0)
        if stale > 0 and intent not in ("why_score", "week"):
            reply = _L("（数据截至 {d}，已 {n} 天没同步）\n",
                       "(Data as of {d}, {n} days since last sync)\n",
                       d=dto.get("data_date"), n=stale) + reply
        elif stale > 0 and intent == "week":
            reply = _L("（数据截至 {d}）\n", "(Data as of {d})\n",
                       d=dto.get("data_date")) + reply
        return {"ok": True, "handled": True, "intent": intent, "reply": reply,
                "action": act or "", "uncertain": bool(unc),
                "evidence": ev, "evidence_ids": _ev_ids(ev),
                "data_date": dto.get("data_date"), "stale_days": stale}
    finally:
        if own:
            try:
                store.conn.close()
            except Exception:      # noqa: BLE001
                pass

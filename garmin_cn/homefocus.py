# -*- coding: utf-8 -*-
"""首页焦点布局（S1）：按情境决定「此刻先看什么」，输出一份可回放的排布计划。

为什么是一个纯函数
------------------
首页顺序过去只能用户手动排（`homelayout` 的 order/off/expanded），早上、刚跑完、
赛前打开的是同一页 8 块等权卡片。这里把「先看哪块」收成纯函数：
输入一份 signals（时间、刚完成活动、数据陈旧、恢复度、赛事……）与 profile
（固定、上次焦点），输出 LayoutPlan。规则是显式表，可单测、可快照、可回放；
不训练模型、不做布局求解——十几个主题的量级，穷举规则就够。

输出只有三种槽
--------------
focus（1 个，大卡，L2 密度）/ secondary（最多 2 个，L1）/ deck（一行折叠余量）。
模板只有 focus-pair / focus-empty 两套（宽屏由 CSS 展开成 12 栅格）。

稳定比聪明重要
--------------
* `context_key` 不变 → plan 不变（同一情境内反复打开结果一样）；
* 只有情境切换（数据过期 / 刚跑完 / 赛前 / 早晨 / 恢复差 / 晚间 / 常态）才换焦点；
* 数据过期（stale >= 2）是硬规则：连用户固定也要让位——偏好像素不能盖过旧数据；
* 同一主题连续两天当焦点且今天没有新事件 → 让位给第一张次卡，防「天天一样」；
* 用户 `pinned`（固定）优先于一切普通规则；`rotate()` 是「换一个」。

设计依据：docs/首页自适应布局设计.md
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

PLAN_VERSION = 1

# 「还可以看看」最多几条（手机上两屏内能看完；更多入口仍在 Deck 折叠里）
MORE_MAX = 5

# 主题与它们在界面上的小标题。
LABELS = {
    "recover": "恢复 · 今天怎么练",
    "activity": "最近一次活动",
    "race": "备赛",
    "week": "本周进度",
    "plan": "训练计划",
    "body": "身体数据",
    "ability": "能力评估",
    "load": "训练负荷",
    "datafix": "数据同步",
    "health": "取数状态",
    "last_state": "上次状态",
    "upcoming": "赛事提醒",
    "reading": "延伸阅读",
    "group": "训练小组",
    "tools": "常用工具",
    "history": "历史",
}

# deck 里的展示顺序；被 focus / secondary 拿走的主题自动剔除。
ALL_TOPICS = (
    "recover", "activity", "race", "week", "ability", "plan", "body",
    "load", "health", "upcoming", "reading", "group", "tools",
)

DEFAULT_PROFILE = {"pinned": "", "prev_focus": "", "prev_day": "", "off": [],
                   "swap": {}}

# 主题关联度（0~1，对称）：Focus 定了之后，给「还可以看看」的信息排顺序。
# 这是一张静态表，不是知识图谱服务：没有实体/三元组、不查外部库、不训练模型；
# 单独一个主题的关联度可以在快照/单测里逐条核。B 侧直接按这个分数出次卡与
# Deck 富行，改表就是改产品口径。
REL = {
    "recover": {"body": 0.9, "plan": 0.9, "load": 0.7, "health": 0.6,
                "activity": 0.6, "week": 0.4, "ability": 0.4, "race": 0.3},
    "activity": {"week": 0.9, "ability": 0.8, "load": 0.7, "recover": 0.7,
                 "plan": 0.5, "body": 0.3, "race": 0.3, "upcoming": 0.2},
    "race": {"plan": 0.9, "load": 0.7, "week": 0.5, "activity": 0.4,
             "recover": 0.4, "ability": 0.3, "body": 0.3, "upcoming": 0.5},
    "week": {"activity": 0.8, "plan": 0.7, "load": 0.6, "ability": 0.5,
             "body": 0.4, "recover": 0.3, "race": 0.3},
    "datafix": {"health": 1.0, "last_state": 0.9, "recover": 0.4, "activity": 0.4,
                "body": 0.3, "week": 0.3},
    "plan": {"week": 0.7, "recover": 0.7, "activity": 0.5, "race": 0.5,
             "body": 0.4, "load": 0.4, "ability": 0.3},
    "body": {"recover": 0.9, "load": 0.4, "plan": 0.4, "week": 0.4,
             "ability": 0.3, "health": 0.4},
    "ability": {"activity": 0.8, "week": 0.5, "race": 0.4, "plan": 0.4,
                "recover": 0.4, "body": 0.3, "load": 0.3},
    "load": {"recover": 0.8, "week": 0.6, "plan": 0.5, "body": 0.5,
             "activity": 0.4, "race": 0.3},
    "health": {"recover": 0.6, "body": 0.5, "datafix": 0.5, "activity": 0.3},
    "last_state": {"datafix": 0.9, "recover": 0.4, "body": 0.3, "week": 0.3},
    "upcoming": {"race": 0.6, "plan": 0.4, "week": 0.3},
    "reading": {"recover": 0.2, "ability": 0.2},
    "group": {"week": 0.3, "activity": 0.2},
    "tools": {"plan": 0.2, "health": 0.2},
}


def rel(a: str, b: str) -> float:
    """两个主题的关联度（对称取大）。认不出的主题按 0.1 弱关联。"""
    if a == b:
        return 1.0
    va = (REL.get(a) or {}).get(b)
    vb = (REL.get(b) or {}).get(a)
    v = max([x for x in (va, vb) if x is not None] or [0.0])
    return v if v > 0 else 0.1


def _i(v, default=0):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


_int = _i


def _num(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _s(v):
    return "" if v is None else str(v).strip()


def _hint(topic, s):
    """次卡上那一行「看点」：有数据就给一句具体的，没有就空串。"""
    if topic == "plan":
        return _s(s.get("plan_today")) or _s(s.get("plan_next"))
    if topic == "body":
        return _s(s.get("body_hint"))
    if topic == "ability":
        return _s(s.get("ability_hint"))
    if topic == "week":
        wg = _num(s.get("week_goal"))
        if wg is not None:
            return f"周目标 {wg:.0f}%"
        return _s(s.get("week_hint"))
    if topic == "load":
        return _s(s.get("load_hint"))
    if topic == "recover":
        r = _num(s.get("readiness"))
        return f"恢复度 {r:.0f}" if r is not None else ""
    if topic == "last_state":
        return _s(s.get("last_hint"))
    if topic == "health":
        bad = s.get("sources_bad") or []
        if bad:
            return f"{len(bad)} 个源需要处理"
        return _s(s.get("health_hint"))
    if topic == "activity":
        return _s(s.get("activity_hint"))
    if topic == "race":
        rd = _int(s.get("race_days"), -1)
        return f"D-{rd}" if rd >= 0 else ""
    return _s(s.get(f"{topic}_hint"))


# ---------------------------------------------------------------- 规则表
# 每条规则：signals → {rule, focus, secondary, variant, reason, why[, tag]}。
# 顺序就是优先级（stale 是硬规则，见 plan()）。
def _rule_stale(s):
    n = _i(s.get("stale_days"))
    dd = _s(s.get("data_day"))[5:].replace("-", "/")
    return {"rule": "stale", "focus": "datafix", "variant": "focus-empty",
            "secondary": ["last_state", "health"],
            "reason": f"数据停在 {dd}（{n} 天前）" if dd else f"数据停在 {n} 天前",
            "why": "先不拿旧睡眠、HRV 给今天的建议",
            "tag": _s(s.get("data_day"))}


def _rule_post_run(s):
    jf = s.get("just_finished") or {}
    ago = _i(jf.get("ago_min"), 0)
    has_ab = bool(_s(s.get("ability_hint")))
    return {"rule": "post_run", "focus": "activity", "variant": "focus-pair",
            "secondary": (["ability", "week"] if has_ab else ["week", "body"]),
            "reason": f"刚完成一次跑步 · {ago} 分钟前",
            "why": ("刚跑完：先看这一次，再看评估变化" if has_ab
                    else "刚跑完：先看这一次，再看本周进度"),
            "tag": _s(jf.get("aid"))}


def _rule_race(s):
    rd = _int(s.get("race_days"), -1)
    name = _s(s.get("race_name")) or "比赛"
    return {"rule": "race", "focus": "race", "variant": "focus-pair",
            "secondary": ["plan", "load"],
            "reason": f"距{name} {rd} 天",
            "why": "赛前 3 周内：先看备赛，再看课表与负荷",
            "tag": str(rd)}


def _rule_morning(s):
    started = bool(s.get("has_activity_today"))
    return {"rule": "morning", "focus": "recover", "variant": "focus-pair",
            "secondary": ["plan", "body"],
            "reason": "早晨 · 今天已开始练" if started else "早晨 · 今天还没开始练",
            "why": "早上 5–10 点先看状态，再决定今天怎么练"}


def _debt_of(s: dict) -> tuple[float, bool]:
    """返回（睡眠缺口小时，是否 3 晚口径）。

    有 `sleep_debt_3n`（近 3 晚累计缺口，`_focus_signals` 从睡眠序列算）就优先用；
    没有时退回旧的 `sleep_debt_h`（7 天累计），保证旧信号/快照兼容。
    """
    d3 = _num(s.get("sleep_debt_3n"))
    if d3 is not None:
        return d3, True
    return (_num(s.get("sleep_debt_h")) or 0.0), False


def _need_low_ready(s: dict) -> bool:
    """是否由「恢复差 / 睡眠债」接管焦点。

    - 恢复度 < 50：直接接管；
    - 睡眠债 ≥2 h **且** 恢复度 < 60：一起看。7 天缺口大但今天状态正常的人，
      不该从早到晚都被「补觉」按住（2026-12-24 修：之前 7.9 h 让 low_ready 常驻，
      steady / evening 永远轮不到）；恢复度缺席时按缺口处理。
    """
    r = _num(s.get("readiness"))
    debt, _is3 = _debt_of(s)
    if r is not None and r < 50:
        return True
    return debt >= 2 and (r is None or r < 60)


def _rule_low_ready(s):
    r = _num(s.get("readiness"))
    debt, is3 = _debt_of(s)
    bits = []
    if r is not None and r < 50:
        bits.append(f"恢复度 {r:.0f}")
    if debt >= 2 and (r is None or r < 60):
        bits.append(f"近 3 晚少睡 {debt:.1f} 小时" if is3
                    else f"近 7 天少睡 {debt:.1f} 小时")
    return {"rule": "low_ready", "focus": "recover", "variant": "focus-pair",
            "secondary": ["body", "plan"],
            "reason": " · ".join(bits) or "恢复偏低",
            "why": "恢复或睡眠偏低：先看原因，再决定今天是否降量"}


def _rule_evening(s):
    return {"rule": "evening", "focus": "week", "variant": "focus-pair",
            "secondary": ["ability", "recover"],
            "reason": "今天练完了 · 晚间结算",
            "why": "今天收尾：先看本周进度，再看评估与明日恢复"}


def _rule_steady(s):
    return {"rule": "steady", "focus": "week", "variant": "focus-pair",
            "secondary": ["ability", "body"],
            "reason": "本周进度",
            "why": "没有新事件：先看本周进度，再看评估与身体"}


def normalize_profile(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    pinned = _s(raw.get("pinned"))
    if pinned not in LABELS:
        pinned = ""
    off = raw.get("off")
    off = [str(x) for x in off] if isinstance(off, (list, tuple)) else []
    sw = raw.get("swap")
    sw = ({"ctx": _s(sw.get("ctx")), "to": _s(sw.get("to"))}
          if isinstance(sw, dict) else {})
    return {"pinned": pinned, "prev_focus": _s(raw.get("prev_focus")),
            "prev_day": _s(raw.get("prev_day")), "off": off, "swap": sw}


def _rank_more(focus: str, secs: list, s: dict, pool: list) -> list:
    """「还可以看看」的顺序：与 Focus/次卡的关联度 × 当前情境加权。

    只排序不做决定——哪些主题进 Focus/次卡仍由规则表定；这里只给剩下的
    候选排个先后，并裁到 MORE_MAX 条。同分按 ALL_TOPICS 原顺序（稳定）。
    """
    rd = s.get("race_days")
    rd = None if rd is None else _int(rd, -1)
    bad = s.get("sources_bad") or []
    ab = bool(_s(s.get("ability_hint")))
    scored = []
    for i, t in enumerate(pool):
        sc = max([rel(focus, t)] + [rel(x, t) * 0.6 for x in secs])
        # 情境加权：今天真实发生的事优先（失败源 / 近赛 / 新评估）
        if bad and t == "health":
            sc += 0.5
        if rd is not None and 0 <= rd <= 21 and t in ("race", "upcoming", "plan"):
            sc += 0.3
        if ab and t == "ability":
            sc += 0.25
        scored.append((round(sc, 2), i, t))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [{"topic": t, "label": LABELS.get(t, t), "score": sc}
            for sc, _, t in scored[:MORE_MAX]]


def plan(signals: dict | None = None, profile: dict | None = None) -> dict:
    """算一份排布计划。纯函数：同样的 signals + profile 永远同样的结果。"""
    s = dict(signals or {})
    p = normalize_profile(profile)

    st = _i(s.get("stale_days"))
    hour = _i(s.get("hour"), 12)
    just = s.get("just_finished") or None
    if just and _i(just.get("ago_min"), 999) > 90:
        just = None                      # 超过 90 分钟不算「刚跑完」
    rd = s.get("race_days")
    rd = None if rd is None else _int(rd, -1)
    has_act = bool(s.get("has_activity_today"))

    if st >= 2:
        rule = _rule_stale(s)
    elif just:
        rule = _rule_post_run(s)
    elif rd is not None and 0 <= rd <= 21:
        rule = _rule_race(s)
    elif 5 <= hour < 10:
        rule = _rule_morning(s)
    elif _need_low_ready(s):
        rule = _rule_low_ready(s)
    elif 18 <= hour < 23 and has_act:
        rule = _rule_evening(s)
    else:
        rule = _rule_steady(s)

    focus = rule["focus"]
    secondaries = [t for t in rule["secondary"] if t in LABELS and t != focus][:2]
    why, reason = rule["why"], rule["reason"]
    pinned = p.get("pinned") or ""
    hard = rule["rule"] == "stale"
    rotated = False
    date = _s(s.get("today")) or _s(s.get("now"))[:10]
    role = _s(rule.get("tag"))
    ctx = "|".join(b for b in (date, rule["rule"], role) if b)

    if hard:
        pass                             # 硬规则：数据不可信时固定也让位
    elif pinned:
        if pinned != focus:
            secondaries = ([focus] + [t for t in secondaries if t != pinned])[:2]
            focus, reason, why = pinned, "你固定的焦点", "你固定了先看这块"
            rotated = True
    elif p.get("swap") and _s(p["swap"].get("ctx")) == ctx \
            and _s(p["swap"].get("to")) in LABELS and p["swap"].get("to") != focus:
        # 用户在本情境里按过「换一个」：把目标主题提成焦点，原焦点退回次卡
        to = _s(p["swap"].get("to"))
        secondaries = ([focus] + [t for t in secondaries if t != to])[:2]
        focus, reason, why = to, "你换的焦点", "你换了一个先看"
        rotated = True
    else:
        fresh = bool(just) or bool(_s(s.get("ability_hint")))
        # prev_day 防止当天第二次打开又让位一遍；缺 prev_day 的旧状态按跨天处理
        if (p.get("prev_focus") == focus and not fresh and secondaries
                and p.get("prev_day") != date):
            old = focus
            focus = secondaries[0]
            secondaries = ([old] + [t for t in secondaries[1:] if t != old])[:2]
            why = "昨天也是这块，今天换个先看"
            rotated = True

    off = set(p.get("off") or [])
    deck = [t for t in ALL_TOPICS if t not in [focus] + secondaries and t not in off]
    more = _rank_more(focus, secondaries, s, deck)
    key_bits = [date, rule["rule"], focus, role]
    if pinned:
        key_bits.append("pin:" + pinned)
    if rotated and not pinned:
        key_bits.append("rot")
    return {
        "version": PLAN_VERSION,
        "variant": rule["variant"],
        "context_key": "|".join(b for b in key_bits if b),
        "ctx": ctx,
        "rule": rule["rule"],
        "focus": {"topic": focus, "label": LABELS.get(focus, focus),
                  "density": "L2", "reason": reason},
        "secondary": [{"topic": t, "label": LABELS.get(t, t), "density": "L1",
                       "hint": _hint(t, s)} for t in secondaries],
        "more": more,
        "deck": deck,
        "why": why,
        "changed_at": _s(s.get("now")),
        "pinned": pinned,
    }


def rotate(pl: dict) -> dict:
    """「换一个」：焦点换成第一张次卡，原焦点退回次卡第一位。"""
    out = dict(pl or {})
    sec = [dict(x) for x in (out.get("secondary") or [])]
    cur = out.get("focus") or {}
    if not sec:
        return out
    old = {"topic": cur.get("topic"), "label": cur.get("label") or LABELS.get(cur.get("topic"), ""),
           "density": "L1", "hint": cur.get("reason") or ""}
    new = sec[0]
    out["focus"] = {"topic": new.get("topic"), "label": new.get("label") or LABELS.get(new.get("topic"), ""),
                    "density": "L2", "reason": "你换的焦点"}
    out["secondary"] = [old] + sec[1:]
    out["why"] = "你换了一个先看"
    out["rotated"] = True
    return out


# ---------------------------------------------------------------- 状态文件
# S1 只存三样：mode（classic/focus）、pinned（固定焦点）、prev_focus（防重复）。
# 位置和 home_layout.json 同一套规则：GARMIN_HOME 优先，否则仓库根。
def state_path() -> Path:
    env = os.environ.get("GARMIN_HOME")
    home = Path(env).expanduser() if env else Path(__file__).resolve().parent.parent
    return home / "data" / "home_focus.json"


def load_state(path: Path | None = None) -> dict:
    try:
        raw = json.loads((path or state_path()).read_text(encoding="utf-8"))
    except Exception:                  # noqa: BLE001 - 缺文件/坏 JSON 都当没有
        return {}
    return raw if isinstance(raw, dict) else {}


def save_state(state: dict, path: Path | None = None) -> bool:
    try:
        p = path or state_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        return True
    except Exception:                  # noqa: BLE001
        return False


def is_focus_mode(layout: dict | None = None, state: dict | None = None) -> bool:
    """首页走不走焦点布局：layout 显式指定 > 保存的开关 > **默认 true（焦点页）**。

    2026-12-24 起焦点布局是默认首页；`mode=classic` 可退回经典 8 块页（设置/自检用）。
    `ui.home_page` 还多一条：用户自定义过经典首页模块顺序/显隐（homelayout 非默认）
    时保留他的经典首页，不被默认切换覆盖。
    """
    if isinstance(layout, dict) and layout.get("mode") in ("focus", "classic"):
        return layout.get("mode") == "focus"
    st = load_state() if state is None else state
    return _s(st.get("mode")) != "classic"


def saved_mode(state: dict | None = None) -> str:
    """用户**显式**选过的首页样式（focus / classic）；没选过返回空串。

    区别在于「没选过」要走默认（焦点页，但保留自定义过的经典布局），
    「明确选了 focus」就连自定义经典布局也盖过去——首页底部的开关靠它生效。
    """
    st = load_state() if state is None else state
    m = _s(st.get("mode"))
    return m if m in ("focus", "classic") else ""


def set_mode(mode: str, path: Path | None = None) -> bool:
    if mode not in ("focus", "classic"):
        return False
    st = load_state(path)
    st["mode"] = mode
    return save_state(st, path)


def set_pinned(topic: str, path: Path | None = None) -> dict:
    """固定焦点；空串=取消固定。不认识的主题不写。固定会清掉临时「换一个」。"""
    topic = _s(topic)
    if topic and topic not in LABELS:
        return {"ok": False, "error": "不认识的主题"}
    st = load_state(path)
    st["pinned"] = topic
    if topic:
        st.pop("swap", None)
    ok = save_state(st, path)
    return {"ok": ok, "pinned": topic}


def set_swap(ctx: str, topic: str, path: Path | None = None) -> dict:
    """「换一个」：只对当前情境（ctx = 日期|规则|tag）生效，换情境自动失效。"""
    ctx, topic = _s(ctx), _s(topic)
    if topic not in LABELS or not ctx:
        return {"ok": False, "error": "参数不合法"}
    st = load_state(path)
    st["swap"] = {"ctx": ctx, "to": topic}
    ok = save_state(st, path)
    return {"ok": ok, "ctx": ctx, "to": topic}


def clear_swap(path: Path | None = None) -> bool:
    st = load_state(path)
    if "swap" not in st:
        return True
    st.pop("swap", None)
    return save_state(st, path)


def remember_focus(topic: str, day: str = "", path: Path | None = None) -> bool:
    """记下今天的焦点与日期，供第二天「同一主题连续两天」让位判断用。"""
    st = load_state(path)
    st["prev_focus"] = _s(topic)
    if day:
        st["prev_day"] = _s(day)[:10]
    return save_state(st, path)


# ---------------------------------------------------------------- 本地埋点
# 和 guide.py 同一套立场：只落本机（data/focus_stats.json），不上报云端。
# **故意不进 serve._HOME_FILES**：首屏每次渲染都会写 focus_view，若进缓存键
# 会让首页缓存永远失效（一渲染就改 mtime → 下次又重算）。
STATS_NAME = "focus_stats.json"


def stats_path() -> Path:
    return state_path().with_name(STATS_NAME)


def load_stats(path: Path | None = None) -> dict:
    try:
        raw = json.loads((path or stats_path()).read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:                  # noqa: BLE001 - 缺文件/坏 JSON 当空
        return {}


def _save_stats(d: dict, path: Path | None = None) -> bool:
    try:
        p = path or stats_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f".focus-stats-{os.getpid()}.tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False, separators=(",", ":")),
                       encoding="utf-8")
        tmp.replace(p)
        return True
    except Exception:                  # noqa: BLE001 - 埋点失败绝不影响页面
        return False


def record_event(event: str, path: Path | None = None, **fields) -> bool:
    """本地计数：counts[event]++，last[event] 记最后一次的取值。

    `focus_action`（首屏到首次点击的毫秒数）另外累计 n / sum / min / max，
    用 `action_ms_summary()` 看中位数近似（均值）。所有字段过滤空值。
    """
    event = _s(event)
    if not event:
        return False
    d = load_stats(path)
    counts = d.setdefault("counts", {})
    counts[event] = int(counts.get(event) or 0) + 1
    det = {k: (v if isinstance(v, (int, float)) else _s(v))
           for k, v in fields.items()
           if v is not None and v != ""}
    if det:
        d.setdefault("last", {})[event] = det
    if event == "focus_action":
        try:
            ms = int(fields.get("ms"))
        except (TypeError, ValueError):
            ms = -1
        if 0 <= ms <= 300000:
            st = d.setdefault("action_ms", {})
            st["n"] = int(st.get("n") or 0) + 1
            st["sum"] = round(float(st.get("sum") or 0.0) + ms, 1)
            st["min"] = ms if st.get("min") is None else min(ms, int(st["min"]))
            st["max"] = ms if st.get("max") is None else max(ms, int(st["max"]))
    d["updated"] = int(time.time())
    return _save_stats(d, path)


def action_ms_summary(path: Path | None = None) -> dict:
    """首屏到首动作的耗时摘要（只有 n>0 才有意义）。"""
    st = load_stats(path).get("action_ms") or {}
    n = int(st.get("n") or 0)
    if n <= 0:
        return {"n": 0, "mean": None, "min": st.get("min"), "max": st.get("max")}
    return {"n": n, "mean": round(float(st.get("sum") or 0.0) / n, 1),
            "min": st.get("min"), "max": st.get("max")}


if __name__ == "__main__":
    import datetime as dt

    _now = dt.datetime.now()
    _demo = plan({"today": _now.date().isoformat(), "now": _now.strftime("%Y-%m-%d %H:%M"),
                  "hour": _now.hour, "readiness": 82})
    print(json.dumps(_demo, ensure_ascii=False, indent=2))

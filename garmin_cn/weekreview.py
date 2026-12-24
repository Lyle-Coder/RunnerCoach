# -*- coding: utf-8 -*-
"""周复盘模板（不依赖大模型）：本周 3 条建议 → 你的回应 → 下周只调一件事。

为什么用模板而不是让模型写
--------------------------
「上周说过什么、我照做了没有、下周改哪一件」这三件事的答案本来就在库里：
`decision_log` 存了本周每天的建议（判断 + 动作 + 依据快照），
`decision_feedback` 存了「采纳 / 没用」，`user_profile` 存了每周次数 / 伤病 /
目标。把它们按固定模板摆出来，比让模型自由发挥更可信，也保证没有模型时
复盘照样成立（和「规则决策、模型只解释」同一条边界）。

下周只调一件事：只给**一件**、按固定优先级挑，理由一定引用本周数据：
  1. 本周还没有建议记录 → 先打开一次今日页、标一次采纳/没用
  2. 本周有 ≥2 条「没用」 → 先去画像补一条真实限制
  3. 填了每周次数且本周跑得不够 → 先补次数、不加量
  4. 睡眠缺口比平时多 ≥2 小时 → 每晚提前 20 分钟
  5. 本周有「采纳」 → 沿用被采纳的做法
  6. 兜底 → 保持节奏，打开今日页标一次回应

边界：只读（除渲染反馈按钮由既有 `/__focus/feedback` 写入外不改库）；不调模型；
时间窗口是「截至今天的最近 7 天」（不是自然周，任何一天打开都看得到最近一周）。
"""
from __future__ import annotations

import datetime as dt
import html as _H
import re

from . import evidence as EV
from . import memory as MEM

REVIEW_VERSION = "wr1"
WINDOW_DAYS = 7
ADVICE_MAX = 3

FB_LABEL = {"adopted": "已采纳", "useless": "没用", "": "未表态"}
FB_CLASS = {"adopted": "ok", "useless": "warn", "": "none"}


def _esc(v) -> str:
    return _H.escape(str(v if v is not None else ""))


def _md(day: str) -> str:
    d = str(day or "")[:10]
    return d[5:].replace("-", "/") if len(d) >= 10 else d


def _week(today: str, start: str | None = None) -> tuple[str, str]:
    """默认窗口 = 截至今天的最近 7 天；传 `start` 就按显式起点（周报按自然周）。

    `start` 只在 `<= today` 时生效（乱传一个未来日期也能退回到 7 天窗口）。
    """
    d = dt.date.fromisoformat(str(today)[:10])
    end = d.isoformat()
    if start:
        try:
            s = dt.date.fromisoformat(str(start)[:10]).isoformat()
        except ValueError:
            s = ""
        if s and s <= end:
            return s, end
    return (d - dt.timedelta(days=WINDOW_DAYS - 1)).isoformat(), end


def runs_between(store, start: str, end: str) -> dict:
    """区间内跑步次数 / 距离 / 用时（只算跑，不含骑行力量）。

    公开给别处复用（主动洞察「本周目标还差几次」等）：**「本周跑了几次」
    只有这一个算口**，别处不要再写第二套过滤。
    """
    try:
        acts = store.activities(start, end) or []
    except Exception:                  # noqa: BLE001 - 读不到就当没跑
        return {"runs": 0, "km": 0.0, "dur_min": 0}
    n, km, dur = 0, 0.0, 0.0
    for a in acts:
        t = str(a.get("type") or "").lower()
        if "run" not in t:
            continue
        n += 1
        try:
            km += float(a.get("distance_m") or 0) / 1000.0
        except (TypeError, ValueError):
            pass
        try:
            dur += float(a.get("duration_s") or 0)
        except (TypeError, ValueError):
            pass
    return {"runs": n, "km": round(km, 1), "dur_min": int(round(dur / 60.0))}


def _basis(decision: dict) -> list[str]:
    """从证据快照里挑出最多 3 条人话依据（只读快照，不重新算）。"""
    want = ("readiness", "sleep_score", "sleep_total_h", "hrv_night",
            "resting_hr", "load_acwr")
    by = {}
    for ev in (decision.get("evidence") or []):
        if isinstance(ev, dict) and ev.get("key"):
            by[str(ev["key"])] = ev
    names = {"readiness": "恢复度", "sleep_score": "睡眠", "sleep_total_h": "睡眠",
             "hrv_night": "HRV", "resting_hr": "静息心率", "load_acwr": "负荷比"}
    out = []
    for k in want:
        ev = by.get(k)
        if ev and EV.usable(ev):
            out.append(f"{names.get(k, k)} {EV.label(ev)}")
        if len(out) >= 3:
            break
    return out


def _sleep_excess(store, today: str) -> float | None:
    """最新数据日「7 天睡眠缺口 − 自己平时中位数」的小时数；过期/缺数据给 None。"""
    try:
        from . import metrics as M
        from . import readiness2 as R2

        row = store.conn.execute(
            "SELECT max(date) FROM daily WHERE date <= ?", (today,)).fetchone()
        latest = str(row[0] or "")[:10] if row else ""
        if not latest:
            return None
        start, _ = _week(today)
        if latest < start:             # 数据停更超过一周：不拿旧数据做下周计划
            return None
        res = M.derive(store, latest)
        debt = (res.get("sleep") or {}).get("debt_h")
        rows = store.recent_days(90, end=latest)
        _need_h = (res.get("profile") or {}).get("sleep_need_h")
        base = R2.debt_baseline(rows, need_min=(_need_h * 60 if _need_h else None))
        if debt is None or base is None:
            return None
        return round(float(debt) - float(base), 1)
    except Exception:                  # noqa: BLE001
        return None


def _adjust(profile: dict, stats: dict, excess: float | None) -> dict:
    """下周只调一件事：固定优先级 + 引用本周真实数字。"""
    if stats["decisions"] == 0:
        return {"key": "start", "text": "打开一次今日页，在结论下面点一次「采纳」或「没用」",
                "why": "这周还没有建议记录，系统还记不住你的回应"}
    if stats["useless"] >= 2:
        return {"key": "profile",
                "text": "去「画像与记忆」补一条真实限制（伤病 / 作息 / 目标）",
                "why": f"这周有 {stats['useless']} 条建议你标了没用，先让建议按你的情况来"}
    target = MEM.weekly_target(profile)
    runs = stats["runs"]
    if target and runs < target:
        return {"key": "runs",
                "text": f"把跑步次数从本周 {runs} 次补到 {target} 次，先不加量",
                "why": f"画像里填的是每周 {target} 次，这周跑了 {runs} 次"}
    if excess is not None and excess >= 2.0:
        return {"key": "sleep",
                "text": "每晚提前 20 分钟上床，把睡不够的补回来",
                "why": f"最新一周的睡眠缺口比你自己平时多 {excess:.1f} 小时"}
    if stats["adopted"] >= 1:
        return {"key": "keep",
                "text": "沿用这周采纳过的做法，每天打开今日页看一眼判断再决定",
                "why": f"这周有 {stats['adopted']} 条建议你采纳了"}
    if target and runs > target:
        return {"key": "rest",
                "text": f"比计划多跑了 {runs - target} 次，留一天完全休息",
                "why": f"画像里填的是每周 {target} 次，这周跑了 {runs} 次"}
    return {"key": "keep",
            "text": "保持当前节奏，打开今日页时把结论标一次「采纳 / 没用」",
            "why": "这周还没有足够回应来判断哪件事最该调"}


def build(store=None, db=None, today: str | None = None,
          start: str | None = None) -> dict:
    """生成一周复盘的结构化结果（可单测；只读库与 memory）。

    `start` 可选：周报按自然周（周一~周日）取用，传周四的周起点；
    复盘页不传，按「截至今天的最近 7 天」。
    """
    today = str(today or dt.date.today().isoformat())[:10]
    start, end = _week(today, start)
    own = False
    if store is None:
        from . import appapi as A
        from .store import Store

        store = Store(A.DB)
        own = True
    try:
        cur = runs_between(store, start, end)
        prev_start = (dt.date.fromisoformat(start) - dt.timedelta(days=WINDOW_DAYS)).isoformat()
        prev_end = (dt.date.fromisoformat(start) - dt.timedelta(days=1)).isoformat()
        prev = runs_between(store, prev_start, prev_end)
        decisions = MEM.decisions_between(start, end, limit=50, db=db)
        profile = MEM.profile(db=db)
        excess = _sleep_excess(store, today)
    finally:
        if own:
            try:
                store.conn.close()
            except Exception:          # noqa: BLE001
                pass

    stats = {
        "runs": cur["runs"], "km": cur["km"], "dur_min": cur["dur_min"],
        "prev_runs": prev["runs"], "prev_km": prev["km"],
        "decisions": len(decisions),
        "adopted": sum(1 for d in decisions
                       if (d.get("feedback") or {}).get("verdict") == "adopted"),
        "useless": sum(1 for d in decisions
                       if (d.get("feedback") or {}).get("verdict") == "useless"),
    }
    stats["unrated"] = max(0, stats["decisions"] - stats["adopted"] - stats["useless"])

    advices = []
    for d in decisions[:ADVICE_MAX]:
        v = str((d.get("feedback") or {}).get("verdict") or "")
        advices.append({
            "id": d.get("id"),
            "day": d.get("day") or "",
            "day_label": _md(d.get("day") or ""),
            "headline": str(d.get("headline") or ""),
            "action": str(d.get("action") or ""),
            "rule_version": str(d.get("rule_version") or ""),
            "response": v,
            "response_label": FB_LABEL.get(v, "未表态"),
            "basis": _basis(d),
        })
    return {
        "ok": True,
        "version": REVIEW_VERSION,
        "today": today,
        "start": start,
        "end": end,
        "label": f"{_md(start)} - {_md(end)}",
        "stats": stats,
        "advice": advices,
        "more": max(0, len(decisions) - len(advices)),
        "adjust": _adjust(profile, stats, excess),
        "profile": profile,
        "profile_brief": MEM.profile_brief(db=db),
        "sleep_excess": excess,
    }


def brief(store=None, db=None, today: str | None = None,
          start: str | None = None) -> dict:
    """导出链（周报卡 / 年报）复用的精简复盘：不渲染 HTML，只给要引用的字段。

    周报卡是分享图，不放「采纳/没用」按钮，只写「下周只调一件事」+ 一句回应
    统计；没有建议记录时 `decisions=0`，调用方据此整块不画（不让空库的分享图
    莫名其妙多一行提示）。
    """
    r = build(store, db, today, start=start)
    s = r["stats"]
    return {
        "label": r["label"], "start": r["start"], "end": r["end"],
        "decisions": s["decisions"], "adopted": s["adopted"],
        "useless": s["useless"], "unrated": s["unrated"],
        "adjust": r["adjust"],
    }


_WR_CSS = """
.wr-stats{display:flex;flex-wrap:wrap;gap:var(--sp-4,16px);align-items:baseline}
.wr-stats b{font-size:var(--fs-h2,20px);font-weight:600;color:var(--ink,#EDF3FA);
  font-variant-numeric:tabular-nums;margin-right:2px}
.wr-stats span{font-size:var(--fs-cap,12px);color:var(--ink-3,#8296AE)}
.wr-sub{font-size:var(--fs-cap,12px);color:var(--ink-2,#AFC0D6);line-height:1.65;margin-top:6px}
.wr-item{padding:var(--sp-3,12px) 0;border-bottom:1px solid var(--line,rgba(255,255,255,.075))}
.wr-item:last-child{border-bottom:0}
.wr-hd{display:flex;align-items:baseline;gap:var(--sp-2,8px);flex-wrap:wrap}
.wr-day{font-size:var(--fs-cap,12px);color:var(--ink-3,#8296AE);
  font-variant-numeric:tabular-nums;flex:0 0 auto}
.wr-b{font-size:var(--fs-body,14px);font-weight:600;color:var(--ink,#EDF3FA);line-height:1.5}
.wr-meta{font-size:var(--fs-cap,12px);color:var(--ink-2,#AFC0D6);line-height:1.65;margin-top:2px}
.wr-basis{font-size:var(--fs-cap,12px);color:var(--ink-3,#8296AE);line-height:1.65;margin-top:2px}
.wr-ft{display:flex;align-items:center;gap:var(--sp-2,8px);flex-wrap:wrap;margin-top:var(--sp-2,8px)}
.wr-resp{font-size:var(--fs-cap,12px);font-weight:600;line-height:1.6}
.wr-resp.ok{color:var(--brand-ink,#9CC6FF)}
.wr-resp.warn{color:var(--warn,#D89A3C)}
.wr-resp.none{color:var(--ink-3,#8296AE)}
.wr-ft form{display:inline;margin:0}
.wr-ft .wr-acts{margin-left:auto;display:flex;gap:var(--sp-2,8px)}
.wr-next{border-top:1px solid var(--line-brand,rgba(90,176,255,.3))}
.wr-next-hd{font-size:var(--fs-cap,12px);font-weight:600;letter-spacing:.6px;
  color:var(--brand-ink,#9CC6FF);margin-bottom:var(--sp-1,4px)}
.wr-next p{margin:0;font-size:var(--fs-title,16px);font-weight:600;line-height:1.55;
  color:var(--ink,#EDF3FA)}
.wr-why{margin-top:var(--sp-1,4px);font-size:var(--fs-cap,12px);line-height:1.65;
  color:var(--ink-3,#8296AE)}
.wr-links{display:flex;gap:var(--sp-3,12px);flex-wrap:wrap;margin-top:var(--sp-3,12px)}
.wr-links a{font-size:var(--fs-cap,12px);color:var(--brand-ink,#9CC6FF);text-decoration:none}
"""


def _fb_forms(decision_id) -> str:
    try:
        ident = int(decision_id or 0)
    except (TypeError, ValueError):
        ident = 0
    if ident <= 0:
        return ""
    forms = []
    for verdict, label in (("adopted", "采纳"), ("useless", "没用")):
        forms.append(
            '<form method="post" action="/__focus/feedback">'
            f'<input type="hidden" name="id" value="{ident}">'
            f'<input type="hidden" name="verdict" value="{verdict}">'
            '<input type="hidden" name="next" value="/weekreview">'
            f'<button class="btn ghost sm" type="submit">{label}</button></form>')
    return '<span class="wr-acts">' + "".join(forms) + "</span>"


def render(rep: dict | None = None, web: bool = False) -> str:
    """渲染周复盘页（`ui.page` 外壳，与产品其他二级页同一套 tokens）。"""
    from . import ui as _ui

    r = rep if rep is not None else build()
    s = r["stats"]
    delta_bits = []
    if s["prev_runs"] or s["prev_km"]:
        dk = s["km"] - s["prev_km"]
        delta_bits.append(f"上周 {s['prev_runs']} 次 · {s['prev_km']:.1f} km"
                          f"（{'+' if dk >= 0 else ''}{dk:.1f} km）")
    else:
        delta_bits.append("上周没有跑步记录")
    delta_bits.append(f"建议回应：采纳 {s['adopted']} · 没用 {s['useless']}"
                      f" · 未表态 {s['unrated']}")
    overview = (
        '<div class="card">'
        f'<div class="wr-stats"><b>{s["runs"]}</b><span>次跑步</span>'
        f'<b>{s["km"]:.1f}</b><span>km</span>'
        f'<b>{s["dur_min"]}</b><span>分钟</span></div>'
        f'<p class="wr-sub">{_esc(" · ".join(delta_bits))}</p></div>')

    items = []
    for a in r["advice"]:
        basis = ("依据：" + " · ".join(a["basis"])) if a.get("basis") else ""
        items.append(
            '<div class="wr-item">'
            f'<div class="wr-hd"><span class="wr-day">{_esc(a["day_label"])}</span>'
            f'<b class="wr-b">{_esc(a["headline"])}</b></div>'
            + (f'<div class="wr-meta">动作：{_esc(a["action"])}</div>' if a["action"] else "")
            + (f'<div class="wr-basis">{_esc(basis)}</div>' if basis else "")
            + '<div class="wr-ft">'
            f'<span class="wr-resp {FB_CLASS.get(a["response"], "none")}">'
            f'{_esc(a["response_label"])}</span>'
            + _fb_forms(a["id"]) + '</div></div>')
    if items:
        more = (f'<p class="wr-why">另有 {r["more"]} 条建议未列出，'
                '可在「画像与记忆」看最近 14 天。</p>' if r.get("more") else "")
        say = ('<div class="card"><h3>本周说过的话</h3>'
               + "".join(items) + more + '</div>')
    else:
        say = ('<div class="card"><h3>本周说过的话</h3>'
               '<p class="wr-why">这周还没有建议记录。打开一次今日页，'
               '在结论下面点「采纳 / 没用」，下周就能看到回应。</p></div>')

    adj = r["adjust"]
    nxt = ('<div class="card wr-next">'
           f'<div class="wr-next-hd">下周只调一件事</div>'
           f'<p>{_esc(adj["text"])}</p>'
           f'<div class="wr-why">{_esc(adj["why"])}</div>'
           '<div class="wr-links">'
           '<a href="/profile">画像与记忆</a>'
           '<a href="/">回今日页</a></div></div>')

    brief = ('<div class="card"><h3>画像</h3>'
             f'<p class="wr-sub">{_esc(r["profile_brief"])}</p>'
             '<div class="wr-links"><a href="/profile">修改画像</a></div></div>'
             if r.get("profile_brief") else
             '<div class="card"><h3>画像</h3>'
             '<p class="wr-why">还没填目标、每周次数或伤病。'
             '填了之后复盘会按你的计划判断「下周调什么」。</p>'
             '<div class="wr-links"><a href="/profile">去填画像</a></div></div>')

    body = overview + say + nxt + brief
    return _ui.page("WEEKLY REVIEW · 周复盘", "本周复盘",
                    f"{r['label']} · 本周说过的话、你的回应、下周只调一件事",
                    body, back=("返回今日", "/"), css=_WR_CSS)


if __name__ == "__main__":
    import json

    print(json.dumps(build(), ensure_ascii=False, indent=2)[:3000])

"""电子教练引擎：规则给出「今日怎么练」，并把结构化上下文交给模型写点评。

规则是可见、可改的——你完全可以按自己的训练哲学替换 SESSION_RULES。
"""
from __future__ import annotations

import datetime as dt

from .metrics import num
from . import i18n as I18N
from . import plan as plan_mod
from . import sports


def _today_acts(res: dict) -> list[dict]:
    """今天的活动记录（用于判断是不是已经练过了）。"""
    date = (res.get("date") or "")[:10]
    return [a for a in (res.get("activities") or []) if (a.get("date") or "")[:10] == date]


def _race_today(res: dict) -> dict | None:
    """本地 105K 备赛课表的今日课次。

    这份课表才是「以此为准」的那一份（看板上的执行卡、今日课表都来自它），
    佳明教练里那个计划只是参考，而且随时可能被暂停成「全周休息」。
    所以处方先读本地课表，读不到再退回佳明计划。
    """
    from . import raceplan

    if not raceplan.available():
        return None
    try:
        return raceplan.day_info(dt.date.fromisoformat((res.get("date") or "")[:10]))
    except Exception:
        return None


def _plan_today(res: dict) -> tuple[bool, str, str]:
    """读今天在佳明教练计划里的安排。

    返回 (是否休息日, 今日课表文字, 下一课提示)。没有计划快照时全部为空。
    """
    plan = res.get("plan") or {}
    if not plan.get("available"):
        return False, "", ""

    today = plan.get("today") or {}
    items = [x for x in (today.get("items") or []) if not x.get("rest")]

    nxt_date = plan.get("next_date")
    nxt_items = [x for x in (plan.get("next_items") or []) if not x.get("rest")]
    hint = ""
    if nxt_date and nxt_items:
        first = nxt_items[0]
        name = first.get("name") or "训练"
        mins = f" {first['minutes']} 分钟" if first.get("minutes") else ""
        hint = f"下一次训练是 {nxt_date[5:]}（{name}{mins}）"

    if items:
        return False, "；".join(plan_mod.item_line(x) for x in items), hint
    return True, "", hint


def _fmt(v, unit="", digits=0):
    if v is None:
        return "—"
    if digits == 0:
        return f"{v:.0f}{unit}"
    return f"{v:.{digits}f}{unit}"


def soft(res: dict) -> tuple[bool, str]:
    """今天该不该降级，以及为什么。**只在这一处判**。

    以前这套阈值写了两遍：`soft` 里有 HRV、下面那个 if 里没有，于是同一天
    可能「处方降级、结论说按计划练」。判定权重不同，页面上就是两个答案。
    """
    s = (res.get("readiness") or {}).get("score")
    acwr = (res.get("load") or {}).get("acwr")
    debt = (res.get("sleep") or {}).get("debt_h") or 0
    parts = {p.get("name"): p
             for p in ((res.get("readiness") or {}).get("parts") or [])}
    hrv_score = (parts.get("HRV") or {}).get("score")

    reasons = []
    if s is not None and s < 75:
        reasons.append(I18N.t("恢复度只有 {score}", score=s))
    if acwr is not None and acwr > 1.5:
        reasons.append(I18N.t("近 7 天负荷偏大（ACWR {acwr}）", acwr=f"{acwr:.2f}"))
    if debt >= 6:
        reasons.append(I18N.t("近 7 天少睡 {hours} 小时", hours=f"{debt:.1f}"))
    if hrv_score is not None and hrv_score < 70:
        reasons.append(I18N.t("HRV 低于平时"))
    return bool(reasons), (", " if I18N.is_en() else "、").join(reasons)


def _easy(intensity: str) -> bool:
    """这个强度算不算「轻松」：只有 Z1/Z2，没有 Z3 及以上。"""
    t = str(intensity or "").upper().replace(" ", "")
    if not t:
        return False
    return ("Z3" not in t and "Z4" not in t and "Z5" not in t
            and ("Z1" in t or "Z2" in t))


def stance(res: dict) -> dict:
    """今天的结论：{label, tone, soft, why}。**首页、教练页、聊天都读它**。

    写的是**处方的结论**，不是分数的分档：恢复度 92 但近 7 天少睡 7.8 小时时，
    处方已经是「轻松有氧」，结论就必须跟着说「轻松练」，不能再写「可以按计划
    练」。以前两边各按各的阈值判，于是同一天两个答案。
    """
    s = (res.get("readiness") or {}).get("score")
    if s is None:
        return {"label": I18N.t("同步设备后查看训练建议"), "tone": "mute",
                "soft": False, "why": ""}
    try:
        s = float(s)
    except (TypeError, ValueError):
        return {"label": I18N.t("同步设备后查看训练建议"), "tone": "mute",
                "soft": False, "why": ""}

    soft_flag, why = soft(res)
    ps = pick_session(res)
    typ = str(ps.get("type") or "")
    inten = str(ps.get("intensity") or "")

    # 处方已经说「今天练完了」：结论不能再劝人练，也不能说「先休息」
    if "已完成" in typ or "已训练" in typ or "加练" in typ:
        return {"label": I18N.t("今天已经练完，做点放松"), "tone": "ok",
                "soft": False, "why": ""}
    if "休息" in typ:
        return {"label": I18N.t("今天先休息"), "tone": "bad", "soft": True, "why": why}
    if _easy(inten):
        # 处方本身就是轻松档：结论只能说「轻松练」，不管理由是睡眠债还是分数
        return {"label": I18N.t("今天轻松练，别上强度"), "tone": "warn",
                "soft": soft_flag, "why": why}
    if s >= 85:
        return {"label": I18N.t("今天可以按计划练"), "tone": "ok", "soft": False, "why": ""}
    return {"label": I18N.t("可以练，别加量"), "tone": "run", "soft": False, "why": why}


def pick_session(res: dict) -> dict:
    """根据恢复度 / TSB / ACWR / 睡眠债给出今天的训练处方。"""
    s = res["readiness"]["score"]
    tsb = res["load"]["tsb"]
    acwr = res["load"]["acwr"]
    debt = res["sleep"]["debt_h"] or 0

    if s is None:
        return {
            "type": "数据不足", "duration": "—", "intensity": "—",
            "why": "先同步一下设备。数据补齐前，今天怎么练可以先看自己的体感。",
        }

    plan_rest, plan_text, plan_next = _plan_today(res)

    race = _race_today(res) if sports.preferred(res) == "run" else None
    items = [i for i in ((res.get("plan") or {}).get("today") or {}).get("items") or [] if not i.get("rest")]
    sport = "run" if race else (sports.item_family(items[0]) if items else sports.preferred(res))
    done_all = _today_acts(res)
    done = [a for a in done_all if sports.family(a.get("type")) == sport]
    all_min = sum((num(a.get("duration_s")) or 0) for a in done_all) / 60
    done_min = sum((num(a.get("duration_s")) or 0) for a in done) / 60
    # 课表进度仅累计同项目，其他运动只进入总负荷。
    done_km = sum((num(a.get("distance_m")) or 0) for a in done
                  if sports.family(a.get("type")) == sport) / 1000
    done_txt = ""
    if done_min >= 5:
        done_txt = f"今天已经练了 {done_min:.0f} 分钟"
        if done_km >= 0.1:
            done_txt += f" / {done_km:.2f} km"
        done_txt += "，安排接下来的训练时把这段也算进去。"
    if all_min - done_min >= 5:
        done_txt += f"另外还完成了 {all_min - done_min:.0f} 分钟其他运动（计入总负荷）。"

    parts = {p["name"]: p for p in (res["readiness"].get("parts") or [])}
    hrv_score = (parts.get("HRV") or {}).get("score")
    # 注意别用 soft 当变量名：那会让函数名在整个作用域里变成局部变量
    soft_flag, soft_why = soft(res)

    # 今天到底练没练，是排在最前面的一件事。
    # 之前只看恢复度：跑完 10.8 km 之后状态分自然被拉低，于是看板还在说
    # 「完全休息，课表建议改期」——等于把已经完成的训练当没发生。
    done_km_txt = f"{done_km:.2f} km" if done_km >= 0.1 else ""
    done_full = f"{done_min:.0f} 分钟" + (f" / {done_km_txt}" if done_km_txt else "")
    tgt_km = num((race or {}).get("km")) or 0
    tgt_min = num((race or {}).get("minutes")) or 0
    if race and race.get("is_rest"):
        finished = all_min >= 25
        done_full = f"{all_min:.0f} 分钟"
    else:
        targets = [{"sport_key": "running", "km": tgt_km, "minutes": tgt_min}] if race else items
        finished = sports.completion(targets, done_all) if targets else done_min >= 30

    if finished and not (race and race.get("is_race")):
        if race and race.get("is_rest"):
            return {
                "type": "休息日加练 · 补恢复",
                "duration": f"已练 {done_full}",
                "intensity": "Z1",
                "why": f"今天原本休息，已经练了 {done_full}。明天先别加量。"
                       "睡前补点碳水，再花 10 分钟放松小腿和髋部。",
                "source": "raceplan",
            }
        plan_txt = (f"今天的课是 {race['abbr']}" if race and race.get("abbr")
                    else (f"今天的课是 {plan_text}" if plan_text else "今天没有排课"))
        tgt_txt = ""
        if tgt_km > 0 or tgt_min > 0:
            tgt_txt = "（原排 " + " / ".join(x for x in [
                f"{tgt_km:g} km" if tgt_km else "", f"{tgt_min:.0f} 分钟" if tgt_min else ""] if x) + "）"
        tail = ("现在恢复度偏低，今天接下来就休息。" if s < 75 else
                "接下来补水、补点碳水，再拉伸 10 分钟。")
        return {
            "type": "课表已完成 · 放松恢复" if race or items else "今日已训练 · 放松恢复",
            "duration": f"已完成 {done_full}",
            "intensity": "—",
            "why": f"{plan_txt}{tgt_txt}。已经练了 {done_full}，今天不用再加量。{tail}",
            "source": "raceplan" if race else "garmin_plan" if items else "coach",
        }

    if s < 60 or tsb < -25:
        tail = f"原计划是 {race['abbr']}，" if race and not race.get("is_rest") else (
            f"原计划是 {plan_text}，" if plan_text else "")
        return {
            "type": "完全休息 / 主动恢复", "duration": "20–30 分钟", "intensity": "Z1",
            "why": "今天先留足时间恢复，想活动的话可以散步、滚泡沫轴，或做些髋踝放松。"
                   + (f"{tail}建议改期或降低强度。" if tail else "")
                   + (done_txt or ""),
            "source": "raceplan" if race else "",
        }

    # 本地备赛课表优先：它就是执行卡和看板上「以此为准」的那一份，
    # 佳明教练计划只当参考（被暂停时那份快照会整周全标休息，直接采信就错了）。
    if race and race.get("is_rest"):
        tip = str(race.get("tip") or "").strip().rstrip("。.")
        return {
            "type": "按计划休息", "duration": "0–20 分钟", "intensity": "Z1",
            "why": f"备赛第 {race['week']} 周（{race['phase']}期），今天按课表休息。恢复度 {s}，无需临时加课。"
                   + (f"{tip}。" if tip else "想活动的话，可以花 10–15 分钟做关节放松或滚泡沫轴。")
                   + (done_txt or ""),
            "source": "raceplan",
        }

    if race and race.get("is_race"):
        detail = (race.get("note") or race.get("tip") or "").strip().rstrip("。.")
        return {
            "type": f"{race.get('abbr') or '比赛'} · 比赛日",
            "duration": (race.get("sub") or (f"{int(race['minutes'])} 分钟" if race.get("minutes") else "—")),
            "intensity": "比赛强度",
            "why": "今天是比赛日，做好充分热身即可。"
                   + (f"备赛提醒：{detail}。" if detail else "")
                   + (f"当前恢复度 {s}" + (f"、HRV {hrv_score} 分" if hrv_score else "")
                      + "，按既定策略起跑。" if s >= 75 else
                      f"当前恢复度 {s} 偏低，建议前半程适当放慢，稳妥完赛。"),
            "source": "raceplan",
        }

    if race:
        abbr = race.get("abbr") or race.get("title") or "训练"
        kind_cn = race.get("title") or ""
        mins = int(race.get("minutes") or 0)
        hr = (race.get("hr") or "").strip()
        detail = (race.get("note") or race.get("tip") or "").strip().rstrip("。.")
        head = f"{abbr}" + (f" · {kind_cn}" if kind_cn and kind_cn not in abbr else "")
        # 状态一般时不动配速要求，只把量往下收一档，并在依据里写清楚为什么
        dur_txt = f"{mins} 分钟" if mins else (race.get("dur") or "—")
        why_bits = []
        if soft_flag:
            low = max(20, mins - 15) if mins else 0
            if low and low < mins:
                dur_txt = f"{low}–{mins} 分钟"
            why_bits.append(("今天状态一般（" + soft_why + "）。" if soft_why
                             else "今天状态一般。")
                            + "选较短的时长。心率快到上限就放慢，配速不用追。")
        else:
            why_bits.append("今天照课表练就好。")
        if detail:
            why_bits.append(f"{detail}。")
        if mins and done_min >= 5:
            left = max(0, mins - done_min)
            why_bits.append(
                f"今天已经练了 {done_min:.0f} 分钟"
                + (f" / {done_km:.2f} km" if done_km >= 0.1 else "")
                + (f"，离计划时长还差约 {left:.0f} 分钟。" if left >= 5 else "，今天的量够了，做点放松就好。"))
        elif done_txt:
            why_bits.append(done_txt)
        inten = hr if "Z" in hr.upper() else (f"Z2 ≤{hr}" if hr else (race.get("sub") or "Z2"))
        if soft_flag and not inten.startswith("Z1"):
            # 状态一般：课表照做，但强度封顶在 Z2，不要在「可以上强度」和
            # 「今天降级」之间来回横跳
            inten = "Z1–Z2"
            why_bits.append("今天强度封顶在 Z2。")
        return {
            "type": head,
            "duration": dur_txt,
            "intensity": inten,
            "why": "".join(why_bits),
            "source": "raceplan",
        }

    if plan_rest:
        return {
            "type": "按计划休息", "duration": "0–20 分钟", "intensity": "Z1",
            "why": f"佳明今天安排休息。恢复度 {s}，按课表走就好。"
                   "想活动的话，可以花 10–15 分钟做做关节活动或滚泡沫轴。"
                   + (f"{plan_next}。" if plan_next else "")
                   + (done_txt or ""),
            "source": "garmin_plan",
        }
    if sport == "bike":
        from .cycling import session
        profile = sports.profile("bike")
        result = session(s if not soft_flag else min(s, 74), tsb, profile.get("ftp_w"), profile.get("workout", "endurance"))
        if profile.get("lthr"):
            result["why"] += f"骑行阈值心率参考 {profile['lthr']:.0f} bpm，心率分区以设备设置为准。"
        if plan_text:
            result.update(type="按骑行课表训练", why=f"今天安排了 {plan_text}。" + result["why"])
        result["why"] += done_txt
        return result
    if soft_flag:
        extra = (soft_why + "，") if soft_why else ""
        plan_hint = f"原计划是 {plan_text}，今天建议适当减量。" if plan_text else ""
        return {
            "type": "轻松有氧", "duration": "30–50 分钟", "intensity": "Z1–Z2",
            "why": f"{extra}今天轻松练就好，保持能正常对话的强度，心率控制在 Z2 以内，先别加量。{plan_hint}",
        }
    if s < 88:
        return {
            "type": "常规训练", "duration": "50–70 分钟", "intensity": "Z2 + 少量 Z3",
            "why": "恢复得还可以，今天按平时的量练。大部分时间保持有氧，最后加 2–3 组短爬坡或节奏段。"
                   + (f"今天安排了 {plan_text}。" if plan_text else ""),
        }
    if tsb > 8:
        return {
            "type": "质量课", "duration": "60–75 分钟", "intensity": "Z3–Z4",
            "why": "今天恢复得不错，近期疲劳也低，可以做强度课。"
                   + (f"今天安排了 {plan_text}。" if plan_text else ""),
        }
    return {
        "type": "中等强度训练", "duration": "50–70 分钟", "intensity": "Z2–Z3",
        "why": "今天按计划练。把强度控制在能稳稳完成整节课的程度。"
               + (f"今天安排了 {plan_text}。" if plan_text else ""),
    }


def blocks(res: dict) -> list[dict]:
    out = []
    r = res["readiness"]
    parts = {p["name"]: p for p in r["parts"]}

    if "HRV" in parts:
        out.append({
            "title": "HRV",
            "text": f"{parts['HRV']['detail']}，恢复状态{'正常' if parts['HRV']['score'] >= 95 else ('略有疲劳' if parts['HRV']['score'] >= 70 else '偏疲劳')}。",
        })
    if "静息心率" in parts:
        out.append({
            "title": "静息心率",
            "text": f"{parts['静息心率']['detail']}，{'处于平时正常范围' if parts['静息心率']['score'] >= 99 else '略高于个人基线'}。",
        })

    sl = res["sleep"]
    if sl["total_min"]:
        text = f"昨晚睡了 {sl['total_h']} 小时"
        _sc = (sl.get("score_est") if sl.get("score_est") is not None
               else sl.get("score"))
        if _sc is not None:
            text += (f"，{'估算分' if sl.get('score_est') is not None else '评分'} "
                     f"{_sc:.0f}")
        if sl["debt_h"] and sl["debt_h"] > 0:
            text += f"；近 7 天累计缺口 {sl['debt_h']} 小时"
        out.append({"title": "睡眠", "text": text + "。"})

    ld = res["load"]
    out.append({
        "title": "训练负荷",
        "text": f"急性负荷 {ld['acute_7d']}，慢性负荷 {ld['chronic_28d']}，ACWR {ld['acwr'] or '—'}（{ld['acwr_state']}）；"
                f"CTL {ld['ctl']} / ATL {ld['atl']} / TSB {ld['tsb']}。",
    })
    return out


def brief(res: dict) -> dict:
    session = pick_session(res)
    r = res["readiness"]
    return {
        "date": res["date"],
        "headline": f"{r['level']} · 恢复度 {r['score'] if r['score'] is not None else '—'}",
        "session": session,
        "blocks": blocks(res),
        "flags": res["flags"],
    }


def _margin_txt(m: int) -> str:
    """秒 → +2h05m / -1m。负数先取绝对值再补符号（Python 地板除会把 -83s 算成 -2m）。"""
    a = abs(int(m))
    sign = "-" if m < 0 else "+"
    return ("%s%dh%02dm" % (sign, a // 3600, a % 3600 // 60) if a >= 3600
            else "%s%dm" % (sign, a // 60))


def _event_lines(d: str) -> list[str]:
    """赛事档案摘要：让模型知道你在备哪几场，而不是只看今天的恢复度。

    多赛事之后，「下一场」和「主赛」往往不是同一场（11/29 秦岭 43K 是训练赛，
    真正在备的是 3 月的 105K）。两条都给，模型才不会把训练赛当主赛来安排。
    只放会影响决策的几行：倒计时、目标与关门、最紧 CP 余量、装备缺口。
    """
    try:
        from . import event as E

        today = dt.date.fromisoformat(str(d)[:10])
        evs = [e for e in E.list_events(today=today)
               if e["status"] not in ("done", "cancelled") and e["days"] >= 0]
        if not evs:
            return []
        nxt = evs[0]
        a_race = next((e for e in evs if e["priority"] == "A"), None)
        picks = [nxt] + ([a_race] if a_race and a_race["slug"] != nxt["slug"] else [])

        out = ["", "## 备赛赛事（给训练建议时必须与课表一起考虑）"]
        for e in picks:
            ev = E.load_event(e["slug"])
            cd = E.countdown(ev, today=today)
            tag = "主赛" if e["priority"] == "A" else (e.get("role") or "下一场")
            dur = ("总关门 %g h" % ev["duration_h"]) if ev.get("duration_h") else "关门未公布"
            out.append("- 【%s】%s：%s 起跑，还有 %d 天；目标 %g h / %s，%.1f km / +%d m"
                       % (tag, cd["short"], ev["date"], e["days"],
                          (ev.get("goal_s") or 0) / 3600, dur,
                          cd["dist"], cd["ascent"]))

            known = [r for r in E.plan_and_margin(e["slug"])
                     if r.get("margin_s") is not None]
            if known:
                tight = min(known, key=lambda r: r["margin_s"])
                m = int(tight["margin_s"])
                out.append("  - 最紧关门 CP%d %s（%.1f km）：按目标时间推算余量 %s%s"
                           % (tight["idx"], tight["name"], tight["km"],
                              _margin_txt(m),
                              "，负值说明这个配速方案会被关门" if m < 0 else ""))
            elif not e["has_course"]:
                out.append("  - 无官方 CP 表与关门：只按整段估时，不提供中途余量")

            g = E.gear_progress(e["slug"])
            if g["total"] and g["done"] < g["total"]:
                out.append("  - 强制装备 %d/%d，未备：%s"
                           % (g["done"], g["total"], "、".join(g["missing"][:3])))

        # 近 7 天的训练赛（来自 week_overrides 的按日覆盖）
        try:
            from . import raceplan as RP

            ov = RP.overrides()
            for k in range(8):
                dd = today + dt.timedelta(days=k)
                w, i = RP.week_of(dd)
                if w is None:
                    continue
                o = ((ov.get(str(w["no"])) or {}).get("days") or {}).get(dd.isoformat())
                if o and o.get("kind") == "race":
                    out.append("- %s（%s）有训练赛：%s %s；按训练赛执行，不追成绩、"
                               "以补给与装备演练为目标，赛后一周降级"
                               % (dd.strftime("%m-%d"), RP._mp().DOW[i],
                                  o.get("abbr") or o.get("title"), o.get("sub") or ""))
        except Exception:
            pass

        if nxt["days"] <= 21:
            # 用 f-string：这段文案里有字面量 %（80–90%），用 % 格式化会直接抛
            # ValueError 并被外层 except 吞掉，整块赛事上下文都会静默消失
            out.append(f"- 距下一场 {nxt['days']} 天（3 周内）：不新增质量课；"
                       "长课按比赛配速的 80–90% 执行，装备与补给的演练优先于配速")
        return out
    except Exception:
        return []


def event_brief(d: str) -> str:
    """一行赛事摘要，给对话类提示词用（每轮都带，所以只留最关键的几件事）。"""
    try:
        from . import event as E

        today = dt.date.fromisoformat(str(d)[:10])
        evs = [e for e in E.list_events(today=today)
               if e["status"] not in ("done", "cancelled") and e["days"] >= 0]
        if not evs:
            return ""
        nxt = evs[0]
        ev = E.load_event(nxt["slug"])
        cd = E.countdown(ev, today=today)
        rows = [r for r in E.plan_and_margin(nxt["slug"])
                if r.get("margin_s") is not None]
        tail = ""
        if rows:
            tight = min(rows, key=lambda r: r["margin_s"])
            tail = "；最紧 CP%d %s 余量 %s" % (tight["idx"], tight["name"],
                                            _margin_txt(int(tight["margin_s"])))
        txt = ("%s：还有 %d 天，目标 %g h、%s；%.1f km / +%d m%s"
               % (cd["short"], nxt["days"], cd["goal_h"],
                  ("关门 %g h" % ev["duration_h"]) if ev.get("duration_h") else "关门未公布",
                  cd["dist"], cd["ascent"], tail))
        a_race = next((e for e in evs if e["priority"] == "A"
                       and e["slug"] != nxt["slug"]), None)
        if a_race:
            txt += "。主赛 %s 还有 %d 天" % (a_race["short"], a_race["days"])
        return txt
    except Exception:
        return ""


def context_markdown(res: dict) -> str:
    """给模型看的紧凑上下文。写点评时优先引用这里的数字，不要自己编。"""
    d = res["date"]
    t = res["today"]
    r = res["readiness"]
    L = res["load"]
    sl = res["sleep"]

    lines = [f"# Garmin 数据上下文 · {d}", ""]
    # 裁决放在最前面，并且写成「必须遵守」：模型看到 92 分和 7.8 小时睡眠债
    # 会各说一套，先给结论它就只负责解释，不再自行裁决强度。
    st = stance(res)
    lines.append("## 今日裁决（必须遵守）")
    lines.append(f"{st['label']}")
    if st.get("why"):
        lines.append(f"依据：{st['why']}。")
    lines.append("强度不得高于上面这条裁决；如果数据看起来和裁决不一致，"
                 "按裁决执行，并在解释里说明是哪个因素压低了强度。")
    lines.append("")
    lines.append(f"恢复度：{r['score']}（{r['level']}）")
    for p in r["parts"]:
        lines.append(f"- {p['name']}：{p['detail']}（{p['score']}/100）")
    lines.append("")
    lines.append("## 今日指标")
    lines.append(f"- 步数 {_fmt(t.get('steps'))}｜静息心率 {_fmt(t.get('resting_hr'),' bpm')}｜"
                 f"最高心率 {_fmt(t.get('max_hr'),' bpm')}")
    lines.append(f"- 睡眠 {_fmt(sl['total_min'] and sl['total_min']/60, ' h', 1)}（深睡 {_fmt(sl['deep_min'])} 分，"
                 f"REM {_fmt(sl['rem_min'])} 分，清醒 {_fmt(sl['awake_min'])} 分），睡眠债 {sl['debt_h']} h")
    if sl.get("nap_min"):
        lines.append(f"- 昨日小睡 {sl['nap_min']} 分（已计入睡眠债抵扣）")
    if (sl.get("debt") or {}).get("need_avg_min"):
        lines.append(f"- 佳明动态睡眠需求均值 {_fmt(sl['debt']['need_avg_min']/60, ' h', 1)}/晚"
                     f"（缺口已按此口径计算，非固定 8 小时）")
    lines.append(f"- 身体电量 {_fmt(t.get('bb_high'))}/{_fmt(t.get('bb_low'))}｜"
                 f"压力 {_fmt(t.get('avg_stress'))}｜SpO2 {_fmt(t.get('spo2_avg'),'%')}｜"
                 f"呼吸 {_fmt(t.get('resp_avg'),' 次/分')}")
    lines.append(f"- HRV {_fmt(t.get('hrv_night'),' ms')}｜周均 {_fmt(t.get('hrv_weekly'),' ms')}｜状态 {t.get('hrv_status') or '—'}")
    bt = res.get("body") or {}
    if bt.get("latest"):
        from . import body as body_mod

        lines += ["", "## 体重与体成分"]
        lines += ["- " + x for x in body_mod.text(bt, bt.get("ctl_delta")).splitlines()]

    # 营养目标：模型写点评时经常顺手给饮食建议，这里把算好的数字摆出来，
    # 免得它自己拿体重乘以一个想当然的系数。
    nt = res.get("nutrition") or {}
    if nt.get("ok"):
        from . import nutrition as nutri_mod

        body_lines = nutri_mod.text(nt).splitlines()
        lines += ["", "## 营养参考（已按体重与训练量算好）"]
        # text() 的每一行本身已带 "- "，别再加一次
        lines += [x if x.lstrip().startswith("-") else "- " + x
                  for x in body_lines[1:]]
    lines.append("")
    lines.append("## 训练负荷")
    lines.append(f"- 主要运动：{'骑行' if sports.preferred(res) == 'bike' else '跑步'}；{L.get('label') or '综合负荷'}")
    for key, label in (("run", "跑步"), ("bike", "骑行")):
        load = (res.get("load_by_sport") or {}).get(key) or {}
        if load:
            lines.append(f"- {label}近 7 天 {load.get('week_min', 0):.0f} 分钟，TRIMP {load.get('acute_7d', 0):.1f}")
    lines.append(f"- 7 天负荷 {L['acute_7d']}｜28 天负荷 {L['chronic_28d']}｜ACWR {L['acwr']}（{L['acwr_state']}）")
    lines.append(f"- CTL {L['ctl']}｜ATL {L['atl']}｜TSB {L['tsb']}")
    if L.get("missing_hr_count"):
        lines.append(f"- {L['missing_hr_count']} 次活动缺少心率，未计入 TRIMP；设备负荷与骑行 TSS 单独展示，不相加。")

    wk = res["week"]

    def _w(key, label, unit=""):
        x = wk.get(key) or {"now": None, "delta": None}
        if x["now"] is None:
            return f"- {label}：数据不足"
        delta = f"，较上周 {x['delta']:+}" if x.get("delta") is not None else ""
        return f"- {label}：本周均值 {x['now']}{unit}{delta}"

    lines.append("")
    lines.append("## 周对比")
    lines.append(_w("sleep_h", "睡眠", " 分钟/晚"))
    lines.append(_w("hrv", "HRV", " ms"))
    lines.append(_w("rhr", "静息心率", " bpm"))
    lines.append("")
    lines.append("## 最近活动")
    for a in res["activities"][:6]:
        dur = num(a.get("duration_s"), 0) / 60
        dist = num(a.get("distance_m"), 0) / 1000
        pace_s = "，" + sports.metric_text(a, label=True)
        lines.append(f"- {a.get('date')} {a.get('type')} {a.get('name') or ''}：{dur:.0f} 分钟，"
                     f"{dist:.2f} km，平均心率 {_fmt(a.get('avg_hr'))}{pace_s}")
    if not res["activities"]:
        lines.append("- 近 5 周无记录")

    lines.append("")
    lines.append("## 规则引擎给出今日处方")
    s = brief(res)["session"]
    lines.append(f"{s['type']}｜{s['duration']}｜{s['intensity']}")
    lines.append(f"依据：{s['why']}")
    lines.append("")
    lines.append("## 风险标记")
    for f in res["flags"]:
        lines.append(f"- [{f['level']}] {f['text']}")

    race = _race_today(res) if sports.preferred(res) == "run" else None
    if race:
        from . import raceplan as _rp

        lines.append("")
        lines.append(f"## 本地备赛课表（以此为准）W{race['week']} {race['phase']}期 · {race['focus']}")
        lines.append(f"- 今日课次：{race['abbr']}（{race['dur']}，心率 {race.get('hr') or '—'}）"
                     + (f"｜{race['note']}" if race.get("note") else ""))
        for r in _rp.week_rows(dt.date.fromisoformat(res["date"][:10])):
            lines.append(f"- {r['date']} {r['dow']}：{r['main']}"
                         + (f" · {r['sub']}" if r.get("sub") else ""))

    if sports.preferred(res) == "run":
        lines += _event_lines(res["date"])

    plan = res.get("plan")
    if plan and plan.get("available"):
        from .plan import item_line

        ph = plan.get("phase") or {}
        lines.append("")
        lines.append(f"## 佳明教练计划：{plan.get('name')}"
                     + (f"（{ph.get('label')}，{ph.get('start')} ~ {ph.get('end')}）" if ph else ""))
        lines.append(f"计划：{plan.get('weeks')} 周，每周约 {plan.get('per_week')} 次，"
                     f"{plan.get('start')} ~ {plan.get('end')}")
        for d in plan.get("week") or []:
            if d.get("rest"):
                lines.append(f"- {d['date']} {d['dow']}：休息")
            else:
                lines.append(f"- {d['date']} {d['dow']}：" + "；".join(item_line(x) for x in d["items"]))
        t = plan.get("today") or {}
        if t.get("rest"):
            lines.append("今日教练安排：休息日，没有指定训练。")
        else:
            lines.append("今日教练安排：" + "；".join(item_line(x) for x in t.get("items") or []))
        lines.append("说明：今日处方优先取本地 105K 备赛课表（与执行卡、看板同源）；"
                     "课表休息日就休息，不因恢复度尚可而加练；状态一般时只收量、不动配速要求，"
                     "并在依据里写清原因。佳明教练计划只作参考——它被暂停时整周都会标成休息，不能直接采信。")

    return "\n".join(lines)


def now_stamp() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M")

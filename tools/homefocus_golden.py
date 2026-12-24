# -*- coding: utf-8 -*-
"""首页焦点规则的黄金快照：给定信号 → 排布计划必须一字不差。

和 kernel_golden / page_golden 同一个思路：规则表是产品口径（「刚跑完先看什么」
「数据过期谁让位」），改规则必须有意为之；改了行为就用 --update，并在提交信息里
写清哪几条、为什么。

用法：
    python tools/homefocus_golden.py            # 校验（同 --check）
    python tools/homefocus_golden.py --update   # 故意改规则后重写基线
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
FIXTURE = ROOT / "tools" / "fixtures" / "homefocus" / "golden.json"

# 每条：名字、信号、profile；期望值 = homefocus.plan(signals, profile) 全量输出。
CASES = [
    {"name": "morning", "signals": {"today": "2026-12-24", "hour": 7, "readiness": 82}},
    {"name": "morning_after_run", "signals": {"today": "2026-12-24", "hour": 8,
                                               "has_activity_today": True, "readiness": 70}},
    {"name": "post_run_with_ability",
     "signals": {"today": "2026-12-24", "hour": 12, "just_finished": {"aid": "A1", "km": 10.2, "ago_min": 14},
                 "ability_hint": "后程维持 +4"}},
    {"name": "post_run_no_ability",
     "signals": {"today": "2026-12-24", "hour": 12, "just_finished": {"aid": "A2", "km": 6.0, "ago_min": 30}}},
    {"name": "post_run_too_old",   # 超过 90 分钟不算刚跑完 → 落到下一档
     "signals": {"today": "2026-12-24", "hour": 12, "just_finished": {"aid": "A3", "km": 5.0, "ago_min": 200}}},
    {"name": "race_d14", "signals": {"today": "2026-12-24", "hour": 19, "race_days": 14,
                                     "race_name": "福州全马"}},
    {"name": "race_day_edge", "signals": {"today": "2026-12-24", "hour": 6, "race_days": 0}},
    {"name": "race_far", "signals": {"today": "2026-12-24", "hour": 7, "race_days": 40, "readiness": 80}},
    {"name": "low_ready", "signals": {"today": "2026-12-24", "hour": 11, "readiness": 48}},
    # 2026-12-24 规则修正：睡眠债只在恢复度也偏低（<60）时抢焦点；7 晚大缺口但
    # 今天状态正常的日子不再整天「补觉」；有 3 晚口径优先用它。
    {"name": "sleep_debt", "signals": {"today": "2026-12-24", "hour": 11, "readiness": 55,
                                       "sleep_debt_h": 2.1}},
    {"name": "sleep_debt_3n", "signals": {"today": "2026-12-24", "hour": 15, "readiness": 52,
                                          "sleep_debt_3n": 2.6}},
    {"name": "sleep_debt_alone_normal_score",
     "signals": {"today": "2026-12-24", "hour": 15, "readiness": 81, "sleep_debt_3n": 4.83}},
    {"name": "evening", "signals": {"today": "2026-12-24", "hour": 20, "has_activity_today": True,
                                    "readiness": 70}},
    {"name": "steady", "signals": {"today": "2026-12-24", "hour": 15, "readiness": 70}},
    {"name": "stale_hard", "signals": {"today": "2026-12-24", "hour": 7, "stale_days": 4,
                                       "data_day": "2026-12-20", "readiness": 82}},
    {"name": "stale_beats_pinned", "profile": {"pinned": "plan"},
     "signals": {"today": "2026-12-24", "hour": 7, "stale_days": 2, "data_day": "2026-12-22"}},
    {"name": "pinned_overrides_morning", "profile": {"pinned": "plan"},
     "signals": {"today": "2026-12-24", "hour": 7, "readiness": 82}},
    {"name": "prev_focus_rotates", "profile": {"prev_focus": "recover"},
     "signals": {"today": "2026-12-24", "hour": 7, "readiness": 82}},
    {"name": "prev_focus_keeps_when_fresh", "profile": {"prev_focus": "activity"},
     "signals": {"today": "2026-12-24", "hour": 12, "just_finished": {"aid": "A9", "km": 8.0, "ago_min": 10},
                 "ability_hint": "后程维持 +4"}},
    {"name": "off_topic_hidden_from_deck", "profile": {"off": ["reading", "group"]},
     "signals": {"today": "2026-12-24", "hour": 15}},
    {"name": "sources_bad_hint", "signals": {"today": "2026-12-24", "hour": 15,
                                             "sources_bad": ["mi"], "race_days": 10}},
    # 第二轮：「还可以看看」的关联度排序 + 换一个/固定/prev_day
    {"name": "more_ranked_after_morning",
     "signals": {"today": "2026-12-24", "hour": 7, "readiness": 82}},
    {"name": "more_boost_bad_source",
     "signals": {"today": "2026-12-24", "hour": 15, "sources_bad": ["mi"],
                 "race_days": 40}},
    {"name": "more_excludes_off",
     "profile": {"off": ["activity", "health"]},
     "signals": {"today": "2026-12-24", "hour": 7, "readiness": 82}},
    {"name": "swap_moves_secondary_to_focus",
     "profile": {"swap": {"ctx": "2026-12-24|morning", "to": "plan"}},
     "signals": {"today": "2026-12-24", "hour": 7, "readiness": 82}},
    {"name": "swap_ignored_other_ctx",
     "profile": {"swap": {"ctx": "2026-12-24|evening", "to": "plan"}},
     "signals": {"today": "2026-12-24", "hour": 7, "readiness": 82}},
    {"name": "swap_ignored_when_pinned",
     "profile": {"pinned": "week", "swap": {"ctx": "2026-12-24|morning", "to": "plan"}},
     "signals": {"today": "2026-12-24", "hour": 7, "readiness": 82}},
    {"name": "prev_day_same_day_no_rotate",
     "profile": {"prev_focus": "recover", "prev_day": "2026-12-24"},
     "signals": {"today": "2026-12-24", "hour": 7, "readiness": 82}},
    {"name": "prev_day_next_day_rotates",
     "profile": {"prev_focus": "recover", "prev_day": "2026-12-23"},
     "signals": {"today": "2026-12-24", "hour": 7, "readiness": 82}},
]


def build() -> dict:
    from garmin_cn import homefocus as HF

    out = []
    for c in CASES:
        out.append({"name": c["name"], "signals": c.get("signals") or {},
                    "profile": c.get("profile") or {},
                    "plan": HF.plan(c.get("signals") or {}, c.get("profile") or {})})
    return {"version": HF.PLAN_VERSION, "cases": out}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--update", action="store_true")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    cur = build()
    if a.update or not FIXTURE.is_file() and not a.check:
        FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        FIXTURE.write_text(json.dumps(cur, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"√ 已写入黄金快照：{len(cur['cases'])} 条 → {FIXTURE.relative_to(ROOT)}")
        return 0
    old = json.loads(FIXTURE.read_text(encoding="utf-8"))
    old_map = {c["name"]: c["plan"] for c in old.get("cases") or []}
    bad = []
    for c in cur["cases"]:
        if old_map.get(c["name"]) != c["plan"]:
            bad.append((c["name"], old_map.get(c["name"]), c["plan"]))
    for n in old_map:
        if n not in {c["name"] for c in cur["cases"]}:
            bad.append((n, old_map[n], "（新用例集里没有这条）"))
    if bad:
        print(f"× 焦点规则快照不一致：{len(bad)} 条")
        for n, o, v in bad[:5]:
            print(f"  - {n}\n    旧: {json.dumps(o, ensure_ascii=False)}\n    新: {json.dumps(v, ensure_ascii=False)}")
        print("  改了规则请跑 --update，并在提交信息里写清哪条、为什么。")
        return 1
    print(f"√ 焦点规则快照一致：{len(cur['cases'])} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

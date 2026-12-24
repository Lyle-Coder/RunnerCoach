# -*- coding: utf-8 -*-
"""恢复度 v2 的黄金快照：给定信号 → v2 结果必须一字不差。

锁的是产品口径：权重何时回退默认、敏感度在什么相关/样本下才提升权重、
负荷比/训练状态/睡眠债各自扣几分、赛前减量周怎么豁免、缺分量时怎么归一。
改任何一条规则都必须有意识地更新基线并写清原因。

用法：
    python tools/readiness2_golden.py            # 校验（同 --check）
    python tools/readiness2_golden.py --update   # 故意改规则后重写基线
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
FIXTURE = ROOT / "tools" / "fixtures" / "readiness2" / "golden.json"

from garmin_cn import readiness2 as R2  # noqa: E402


def _dates(n: int, start: str = "2026-10-01") -> list[str]:
    d0 = dt.date.fromisoformat(start)
    return [(d0 + dt.timedelta(days=i)).isoformat() for i in range(n)]


def _row(date, sleep_min=480, sleep_score=80, hrv=70, rhr=50, bb=80,
         nap=0) -> dict:
    return {"date": date, "sleep_total_min": sleep_min,
            "sleep_score": sleep_score, "hrv_night": hrv,
            "resting_hr": rhr, "bb_high": bb, "nap_min": nap}


def _case(name: str, rows: list[dict], **kw) -> dict:
    today = rows[-1]
    out = R2.readiness_v2(today, rows, **kw)
    return {"name": name, "out": out}


def _hrv_sensitive_rows(n: int = 70) -> list[dict]:
    """偶数天 HRV 低、其他都好；奇数天睡眠/心率/电量都差（v1 低）。
    这样「当天 HRV 偏离大 → 次日 v1 低」是强负相关，只有 HRV 该被提权。"""
    rows = []
    for i, d in enumerate(_dates(n, "2026-11-01")):
        if i % 2 == 0:
            rows.append(_row(d, hrv=55, sleep_score=85, rhr=48, bb=85))
        else:
            rows.append(_row(d, sleep_min=360, hrv=75, sleep_score=50,
                             rhr=58, bb=45))
    return rows


CASES = [
    # 只有今天一行：没有历史 → 权重回退默认、敏感度全 None
    _case("no_history", [_row("2026-12-24", sleep_score=78, hrv=68, rhr=49, bb=85)]),
    # 20 天完全不变：没有方差 → 相关系数无法算，回退默认权重
    _case("steady_default", [_row(d) for d in _dates(20, "2026-12-01")]),
    # 个人 HRV 敏感：只有 HRV 被提权
    _case("hrv_sensitive", _hrv_sensitive_rows()),
    # 负荷护栏：ACWR 1.6 + TSB −40 + 睡眠缺口 9h（平时不缺） → −5 −3 −4
    _case("load_guard_high",
          [_row(d) for d in _dates(15, "2026-12-01")]
          + [_row("2026-12-16", sleep_score=60, hrv=60, rhr=55, bb=60)],
          load={"acwr": 1.6, "tsb": -40.0}, sleep_debt_h=9.0),
    # 赛前减量周：不因 TSB 扣分（−5 −4），并留下说明
    _case("taper_week",
          [_row(d) for d in _dates(15, "2026-12-01")]
          + [_row("2026-12-16", sleep_score=60, hrv=60, rhr=55, bb=60)],
          load={"acwr": 1.6, "tsb": -40.0}, sleep_debt_h=9.0, race_days=3),
    # 睡眠债按「比自己平时多多少」：长期只睡 6.5h 的人，缺口 1h 不扣
    _case("debt_relative_small",
          [_row(d, sleep_min=390) for d in _dates(26, "2026-11-20")]
          + [_row("2026-12-16", sleep_min=390, sleep_score=70)],
          sleep_debt_h=1.0),
    # 同一长期少睡者，缺口突然多 4.5h → 扣 4
    _case("debt_relative_big",
          [_row(d, sleep_min=390) for d in _dates(26, "2026-11-20")]
          + [_row("2026-12-16", sleep_min=390, sleep_score=70)],
          sleep_debt_h=15.0),
    # 只有一个分量（静息心率）：按该分量归一，不给其余项编数
    _case("single_component", [
        {"date": "2026-12-10", "resting_hr": 50},
        {"date": "2026-12-11", "resting_hr": 52},
        {"date": "2026-12-12", "resting_hr": 51},
        {"date": "2026-12-24", "resting_hr": 56},
    ]),
]


def build() -> dict:
    return {"version": R2.V2_VERSION, "cases": CASES}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--update", action="store_true")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    cur = build()
    if a.update or (not FIXTURE.is_file() and not a.check):
        FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        FIXTURE.write_text(json.dumps(cur, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
        print(f"√ 已写入恢复度 v2 快照：{len(cur['cases'])} 条 → {FIXTURE.relative_to(ROOT)}")
        return 0
    old = json.loads(FIXTURE.read_text(encoding="utf-8"))
    old_map = {c["name"]: c["out"] for c in old.get("cases") or []}
    bad = []
    for c in cur["cases"]:
        if old_map.get(c["name"]) != c["out"]:
            bad.append((c["name"], old_map.get(c["name"]), c["out"]))
    for n in old_map:
        if n not in {c["name"] for c in cur["cases"]}:
            bad.append((n, old_map[n], "（新用例集里没有这条）"))
    if bad:
        print(f"× 恢复度 v2 快照不一致：{len(bad)} 条")
        for n, o, v in bad[:3]:
            print(f"  - {n}\n    旧: {json.dumps(o, ensure_ascii=False)[:400]}"
                  f"\n    新: {json.dumps(v, ensure_ascii=False)[:400]}")
        print("  改了规则请跑 --update，并在提交信息里写清哪条、为什么。")
        return 1
    print(f"√ 恢复度 v2 快照一致：{len(cur['cases'])} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

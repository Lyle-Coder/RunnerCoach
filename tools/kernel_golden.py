# -*- coding: utf-8 -*-
"""内核回归：用真实活动明细给纯函数钉一份金标准。

    python tools/kernel_golden.py            # 校验（CI / 门禁跑这个）
    python tools/kernel_golden.py --update   # 重写金标准（只在**故意**改行为时用）

为什么需要它
------------
把 `interval` / `easteregg` 往 `kernel/` 搬的时候，最容易出的事不是搬错，
是搬完之后**顺手改了一点点**——阈值、四舍五入、某个边界。1 万行自检能发现
粗错，但"69 张真实明细里第 7 张的组数从 6 变成 5"这种细活只能靠对拍。

金标准只存**结果摘要**（组数、每组的距离/配速/心率、彩蛋判定），不存原始
轨迹：几十 KB，diff 时能看懂，也不会把用户轨迹抄进仓库。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kernel import easteregg as EG          # noqa: E402
from kernel import interval as IV           # noqa: E402

DB = ROOT / "data" / "garmin.db"
GOLDEN = ROOT / "kernel" / "tests" / "golden" / "interval.json"


def _n(v, nd: int = 2):
    """浮点统一位数：金标准要能对比，也要能读。"""
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, float):
        return round(v, nd)
    return v


def _digest(res: dict | None) -> dict:
    """把 detect() 的结果压成"人看得懂、比得动"的形状。"""
    if not res:
        return {"kind": "none"}
    out = {"kind": str(res.get("kind") or "")}
    bands = res.get("bands") or []
    out["bands"] = len(bands)
    groups = []
    for b in bands:
        if not isinstance(b, dict):
            continue
        groups.append({
            "label": str(b.get("label") or ""),
            "n": int(b.get("n") or 0),
            "dist_m": _n(float(b.get("dist_m") or 0), 0),
            "dur_s": _n(float(b.get("dur_s") or 0), 0),
            "pace": _n(float(b.get("pace_s") or 0), 1),
            "hr": _n(float(b.get("hr_avg") or 0), 0),
        })
    out["groups"] = groups
    return out


def _load_details() -> list[tuple[str, dict]]:
    con = sqlite3.connect(str(DB))
    rows = con.execute(
        "SELECT activity_id, payload FROM activity_detail ORDER BY activity_id"
    ).fetchall()
    con.close()
    out = []
    for aid, payload in rows:
        try:
            d = json.loads(payload)
        except (TypeError, ValueError):
            continue
        if isinstance(d, dict):
            out.append((str(aid), d))
    return out


def build() -> dict:
    data = {}
    for aid, d in _load_details():
        try:
            res = IV.detect(d)
        except Exception as e:      # noqa: BLE001 - 内核不该抛，抛了也要记下来
            data[aid] = {"error": f"{type(e).__name__}: {e}"}
            continue
        egg = None
        try:
            egg = EG.evaluate(d.get("laps") or [], res)
        except Exception:           # noqa: BLE001
            egg = None
        rec = _digest(res)
        rec["egg"] = bool(egg and egg.get("hit"))
        data[aid] = rec
    return {"v": 1, "count": len(data), "cases": data}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--update", action="store_true", help="重写金标准")
    a = ap.parse_args()

    if not DB.is_file():
        print(f"× 没有 {DB}（金标准要在有真实数据的机器上生成）")
        return 2

    got = build()
    if a.update:
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN.write_text(json.dumps(got, ensure_ascii=False, indent=1) + "\n",
                          encoding="utf-8")
        print(f"√ 已写入 {GOLDEN.relative_to(ROOT)}（{got['count']} 条）")
        return 0

    if not GOLDEN.is_file():
        print(f"× 没有金标准：{GOLDEN.relative_to(ROOT)}，先跑 --update")
        return 2
    want = json.loads(GOLDEN.read_text(encoding="utf-8"))
    wc, gc = want.get("cases") or {}, got.get("cases") or {}
    bad = []
    for aid in sorted(set(wc) | set(gc)):
        if wc.get(aid) != gc.get(aid):
            bad.append((aid, wc.get(aid), gc.get(aid)))
    if bad:
        print(f"× 内核行为变了：{len(bad)} / {len(gc)} 条对不上")
        for aid, w, g in bad[:3]:
            print(f"  · {aid}\n    期望 {json.dumps(w, ensure_ascii=False)[:220]}"
                  f"\n    实际 {json.dumps(g, ensure_ascii=False)[:220]}")
        print("  如果这次改动是有意的：python tools/kernel_golden.py --update")
        return 1
    print(f"√ 内核金标准一致（{len(gc)} 条真实明细）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

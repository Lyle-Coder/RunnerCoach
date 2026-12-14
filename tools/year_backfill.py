# -*- coding: utf-8 -*-
"""把某一年的活动明细补齐（本地跑，不上服务器）。

为什么需要
----------
明细平时只在「点开某次活动」时抓，月报最多补 10 条/月。新装、换机、或只在
手机上看过最近几个月的人，库里前半年可能只有活动摘要（距离/时长/心率均值），
没有 series / track / weather——年报的强度、地图、大日子三屏就会空。

用法
----
    python tools/year_backfill.py --year 2026            # 补到全
    python tools/year_backfill.py --year 2026 --limit 50 # 先补 50 条试试
    python tools/year_backfill.py --year 2026 --dry-run  # 只报缺多少

需要本机已登录佳明（`account` 里有令牌）；没登录会直接退出。每条间隔默认
0.6 秒，400 条约 4 分钟——佳明对高频请求会限流，别调太小。
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", type=int, default=time.localtime().tm_year)
    ap.add_argument("--limit", type=int, default=0, help="最多补多少条，0=全部")
    ap.add_argument("--interval", type=float, default=0.6)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    from garmin_cn import activity as ACT
    from garmin_cn import appapi as A
    from garmin_cn import yearreport as Y
    from garmin_cn.store import Store

    store = Store(A.DB)
    missing = Y.missing_details(store, args.year)
    total = len(store.activities(f"{args.year}-01-01", f"{args.year}-12-31"))
    print(f"{args.year}: 活动 {total} 条，缺明细 {len(missing)} 条")
    if not missing or args.dry_run:
        return 0
    if args.limit:
        missing = missing[:args.limit]

    try:
        client = A._client(min_interval=args.interval)   # noqa: SLF001
    except Exception as e:          # noqa: BLE001
        print(f"× 拿不到佳明客户端（先登录）：{type(e).__name__}: {e}")
        return 2

    ok = fail = 0
    t0 = time.time()
    for i, r in enumerate(missing, 1):
        aid = str(r.get("activity_id") or "")
        try:
            got = ACT.ensure(store, client, aid)
            if (got or {}).get("series", {}).get("points"):
                ok += 1
            else:
                fail += 1
        except Exception as e:      # noqa: BLE001 - 单条失败继续
            fail += 1
            print(f"  ! {r.get('date')} {aid}: {type(e).__name__}: {e}")
        if i % 10 == 0 or i == len(missing):
            print(f"  {i}/{len(missing)} · 成功 {ok} 失败 {fail} · "
                  f"{time.time() - t0:.0f}s", flush=True)

    left = len(Y.missing_details(store, args.year))
    print(f"完成：成功 {ok}，失败 {fail}，仍缺 {left} 条")
    return 0 if left == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

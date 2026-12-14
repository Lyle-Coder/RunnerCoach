# -*- coding: utf-8 -*-
"""补全 `daily` 里的睡眠 / HRV（本地跑，不上服务器）。

为什么需要
----------
`sync(bulk=True)` 补历史时会把 **120 天以前**的日期降级成「只拉日汇总」
（`LIGHT_AFTER_DAYS`），睡眠与 HRV 整段跳过——那是有意省请求，因为恢复度
/ ACWR / CTL 都只看最近 120 天。但年报要看**全年**：用户补过历史之后，
前半年每天的 `sleep_score` / `hrv_night` 仍是空，年报的「身体」屏只剩后
半年一条线，看起来就像「数据丢了」。

日汇总那行在，所以 `_settled()` 认为这天已经稳定，普通同步永远不会回头
补它——必须专门补一次。

用法
----
    python tools/restore_backfill.py --year 2026            # 补全年缺口
    python tools/restore_backfill.py --year 2026 --dry-run  # 只看缺多少
    python tools/restore_backfill.py --start 2026-01-01 --end 2026-08-12 --limit 20

HRV 走区间接口（一次请求覆盖整段），睡眠只能逐日，所以耗时基本等于
「缺失天数 × (间隔 + 一次请求)」。默认 0.35 秒/天，220 天约 1.5 分钟。
"""
from __future__ import annotations

import argparse
import datetime as dt
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _missing(store, start: str, end: str) -> list[str]:
    rows = store.conn.execute(
        "SELECT date, sleep_score, hrv_night FROM daily"
        " WHERE date BETWEEN ? AND ? ORDER BY date", (start, end))
    return [r["date"] for r in rows if r["sleep_score"] is None]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", type=int, default=time.localtime().tm_year)
    ap.add_argument("--start", default="")
    ap.add_argument("--end", default="")
    ap.add_argument("--interval", type=float, default=0.35)
    ap.add_argument("--limit", type=int, default=0, help="最多补多少天，0=全部")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    from garmin_cn import appapi as A
    from garmin_cn.store import Store
    from garmin_cn.sync import SyncService, parse_hrv, parse_sleep

    start = args.start or f"{args.year}-01-01"
    # 今天的数据还没长齐（睡眠结算到次日上午），留一天余量
    end = args.end or (dt.date.today() - dt.timedelta(days=1)).isoformat()
    store = Store(A.DB)
    todo = _missing(store, start, end)
    print(f"{start} ~ {end}: 缺睡眠 {len(todo)} 天")
    if not todo or args.dry_run:
        return 0
    if args.limit:
        todo = todo[:args.limit]

    try:
        client = A._client(min_interval=args.interval)   # noqa: SLF001
    except Exception as e:          # noqa: BLE001
        print(f"× 拿不到佳明客户端（先登录）：{type(e).__name__}: {e}")
        return 2

    # HRV 一次区间拿完：逐日拉 200 次换 1 次，值得
    hrv_map: dict[str, dict] = {}
    try:
        svc = SyncService(client, store)
        hrv_map = svc._hrv_range(todo[0], todo[-1])   # noqa: SLF001
        print(f"  HRV 区间拿到 {len(hrv_map)} 天")
    except Exception as e:          # noqa: BLE001 - 区间失败就逐日
        print(f"  ! HRV 区间失败，逐日拉：{type(e).__name__}: {e}")

    ok = fail = hrv_ok = 0
    t0 = time.time()
    for i, d in enumerate(todo, 1):
        row: dict = {"date": d}
        try:
            sl = client.sleep(d)
            if sl:
                row.update(parse_sleep(sl))
        except Exception as e:      # noqa: BLE001 - 单天失败继续
            fail += 1
            print(f"  ! {d} sleep: {type(e).__name__}: {e}")
            continue
        hv = hrv_map.get(d)
        if hv:
            row.update(parse_hrv(hv))
        else:
            try:
                raw = client.hrv(d)
                if raw:
                    row.update(parse_hrv(raw))
            except Exception:       # noqa: BLE001 - HRV 是附赠
                pass
        if row.get("sleep_score") is not None:
            ok += 1
        else:
            fail += 1
        if row.get("hrv_night") is not None:
            hrv_ok += 1
        try:
            # merge：只写拿到的列，绝不把体重 / 步数等已有字段抹空
            store.upsert_daily(row, merge=True)
        except Exception as e:      # noqa: BLE001
            print(f"  ! {d} 写库失败：{type(e).__name__}: {e}")
        if i % 20 == 0 or i == len(todo):
            print(f"  {i}/{len(todo)} · 睡眠 {ok} HRV {hrv_ok} 失败 {fail} · "
                  f"{time.time() - t0:.0f}s", flush=True)

    left = len(_missing(store, start, end))
    print(f"完成：睡眠 {ok}，HRV {hrv_ok}，失败 {fail}，仍缺 {left} 天")
    return 0 if left == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

# -*- coding: utf-8 -*-
"""把年报 12 屏拼成 3×4 预览图（本地看整体节奏用）。

    python tools/year_grid.py --year 2026
    python tools/year_grid.py --year 2026 --out preview/yearreport/12screens.png

单屏是 1080×1350 的分享卡，拼图缩到 360 宽，正好一屏一行三段。
"""
from __future__ import annotations

import argparse
import datetime as dt
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

BG = (14, 16, 22)
PAD, GAP = 20, 16
COLS, ROWS = 3, 4
TW, TH = 360, 450


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", type=int, default=dt.date.today().year)
    ap.add_argument("--today", default="")
    ap.add_argument("--out", default="preview/yearreport/12screens.png")
    ap.add_argument("--keep", default="data/year/grid", help="单屏缓存目录")
    args = ap.parse_args()

    from PIL import Image

    from garmin_cn import yearui
    from garmin_cn.store import Store

    today = dt.date.fromisoformat(args.today) if args.today else None
    store = Store(ROOT / "data" / "garmin.db")
    keep = ROOT / args.keep
    keep.mkdir(parents=True, exist_ok=True)

    tiles = []
    for idx in range(12):
        png = keep / f"{args.year}-{idx}.png"
        yearui.render_card(store, args.year, idx, png, today)
        tiles.append(Image.open(png).convert("RGB").resize((TW, TH), Image.LANCZOS))

    w = PAD * 2 + TW * COLS + GAP * (COLS - 1)
    h = PAD * 2 + TH * ROWS + GAP * (ROWS - 1)
    sheet = Image.new("RGB", (w, h), BG)
    for i, t in enumerate(tiles):
        r, c = divmod(i, COLS)
        sheet.paste(t, (PAD + c * (TW + GAP), PAD + r * (TH + GAP)))
    out = ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)
    print(f"{out} · {w}×{h}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# -*- coding: utf-8 -*-
"""把「我的跑者」姿势的 AI 图生图原稿转成 36×43 部位图（POSE_ROWS 的每一项）。

管线（必须在 `runnerart.py` 的 POSE_ROWS 里保留同样画风）：
  1. 以第一版 AI 像素跑者（`tools/make_runner.py` 的 `ORIG_B64`）为参考图
     做图生图，得到目标姿势的 1024×1024 像素稿（纯白底、粗像素块）。
  2. 本脚本自动估像素块步长与相位 → 每格取中位数颜色 → 按 色彩/明暗 映射到
     部位代码（肤色 1/2/3、背心 j/k/l、短裤 n/N、鞋面 B/b、鞋底 O/o）。
  3. 头（行 0–8、列 13–25）与躯干（行 8–21、列 14–22）永远保留基础跑者的
     原像素（`PARTS_ROWS`），只把生成稿的四肢/新短裤贴到其余格子——这样发型
     叠加、墨镜/号码布开关、女生收腰这些按坐标打的补丁在所有姿势上通用。

用法：
  python tools/gen_pose_parts.py <生成稿.png> --dx -5 --dy 0 --legs --sole 40 41
  # 输出 43 行字符串，贴进 garmin_cn/runnerart.py 的 POSE_ROWS["<姿势>"]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import garmin_cn.runnerart as RA  # noqa: E402

W, H = 36, 43
BASE = RA.PARTS_ROWS
PX, PY = 23, 24


def phases(path: str, px: int = PX, py: int = PY) -> tuple[int, int]:
    """按列/行方向色差能量的峰值相位，找像素块网格原点。"""
    g = np.asarray(Image.open(path).convert("RGB")).astype(np.int16)
    dx = np.abs(np.diff(g, axis=1)).sum(axis=2).mean(axis=0)
    dy = np.abs(np.diff(g, axis=0)).sum(axis=2).mean(axis=1)

    def best(vec, p):
        return max((vec[o::p].sum(), o) for o in range(p))[1]

    return best(dx, px), best(dy, py)


def sample(path: str, px: int = PX, py: int = PY, ox: int = 0, oy: int = 0):
    g = np.asarray(Image.open(path).convert("RGB")).astype(np.int16)
    bg = (g.min(axis=2) > 235) & ((g.max(axis=2) - g.min(axis=2)) < 18)
    nx, ny = (g.shape[1] - ox) // px, (g.shape[0] - oy) // py
    cells = []
    for j in range(ny):
        row = []
        y0 = oy + j * py
        for i in range(nx):
            x0 = ox + i * px
            sl = (slice(y0 + py // 4, y0 + py * 3 // 4 + 1),
                  slice(x0 + px // 4, x0 + px * 3 // 4 + 1))
            blk = g[sl].reshape(-1, 3)
            mask = bg[sl].reshape(-1)
            fg = blk[~mask]
            row.append(None if len(fg) < len(mask) * 0.4
                       else tuple(int(v) for v in np.median(fg, axis=0)))
        cells.append(row)
    return cells


def cls(c):
    """颜色分类：S 肤色 / T 蓝衣裤 / H 头发·深蓝 / G 鞋(绿)。"""
    if c is None:
        return "."
    r, g, b = c
    if g > r + 10 and g >= b - 5:
        return "G"
    if b > r + 15:
        return "H" if (r + g + b) / 3 < 75 else "T"
    if r > g and g >= b - 10:
        return "S"
    return "?"


def lum(c) -> float:
    return c[0] * 0.299 + c[1] * 0.587 + c[2] * 0.114


def skin_code(c) -> str:
    L = lum(c)
    return "3" if L >= 168 else ("2" if L >= 142 else "1")


def cloth_code(c) -> str:
    L = lum(c)
    return "l" if L >= 160 else ("k" if L >= 125 else "j")


def shoe_code(c) -> str:
    L = lum(c)
    return "B" if L >= 165 else ("b" if L >= 130 else "O")


def core(x: int, y: int) -> bool:
    return (0 <= y <= 8 and 13 <= x <= 25) or (8 <= y <= 21 and 14 <= x <= 22)


def build(path: str, dx: int, dy: int, legs: bool, soles: tuple[int, ...]) -> list[str]:
    ox, oy = phases(path)
    cells = sample(path, ox=ox, oy=oy)
    g = [list(r) for r in BASE]
    for y in range(9, 22):
        for x in range(0, 14):
            g[y][x] = "."
    for y in range(10, 19):
        for x in range(24, 36):
            g[y][x] = "."
    if legs:
        for y in range(22, H):
            for x in range(W):
                g[y][x] = "."
    for gy, row in enumerate(cells):
        for gx, c in enumerate(row):
            if c is None:
                continue
            bx, by = gx + dx, gy + dy
            if not (0 <= bx < W and 0 <= by < H) or core(bx, by):
                continue
            k = cls(c)
            if by <= 21:
                if k == "S":
                    g[by][bx] = skin_code(c)
                elif k == "T" and by >= 9:
                    g[by][bx] = cloth_code(c)
            elif legs:
                if k == "S":
                    g[by][bx] = skin_code(c)
                elif k == "G":
                    g[by][bx] = shoe_code(c)
                elif k == "T":
                    g[by][bx] = "N" if lum(c) >= 150 else "n"
    for y in soles:
        for x in range(W):
            if g[y][x] in "BbNn":
                g[y][x] = "O" if y == min(soles) else "o"
    return ["".join(r) for r in g]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("--dx", type=int, default=0)
    ap.add_argument("--dy", type=int, default=0)
    ap.add_argument("--legs", action="store_true", help="下半身也用生成稿（否则沿用基础跑姿）")
    ap.add_argument("--sole", type=int, nargs="*", default=[], help="要涂成鞋底的行号")
    a = ap.parse_args()
    for row in build(a.image, a.dx, a.dy, a.legs, tuple(a.sole)):
        print(f"        '{row}',")


if __name__ == "__main__":
    main()

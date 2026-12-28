# -*- coding: utf-8 -*-
"""从旧像素跑者「换装」成用户的定妆照形象（紫蓝背心 / 号码布 / 黑短裤 / 白粉鞋 / 蓝墨镜 / 黑帽）。

    python tools/make_runner.py            # 生成 tmp/yearcard/runner-new.png + 打印 b64

以第一版 AI 像素跑者（ORIG_B64，内嵌）为骨架，降采样回 36×43 网格，按旧像素的
部位与明暗重新上色，再叠墨镜 / 号码布 / 胸前 logo / 白袜细节，2× 放大回 72×86，
手工建 P 模式调色板（索引 0 透明，其余精确色，不经 quantize）→ 打出来贴回
garmin_cn/yearart.py 的 RUNNER_PNG。换账号形象只改色板 P 与细节坐标重跑。
"""
from __future__ import annotations

import base64
import io
from collections import Counter
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tmp" / "yearcard"

ORIG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAEgAAABWCAMAAABb7yCeAAAAwFBMVEX///////79///3+Pa8xM6vtMqZsdiLseGksM2Mr9+Lr999"
    "8LJ38a5+67B07KxqxqBrwZ9+t8VmvJfzrIb0qYPzqIP0p4Lxp4L0poHxpYHup4WWrdOJrd2Hrd2Hq9uEqdntoX7cknXajG7Xi23U"
    "jG3ViWuCmsZ1lsZzk8NyksRxkMJukMNvj8JujcBrjL7If2W+dlu+c1i9cle9b1OJf5FmhbS0a1Jff65YdaBQapREWoI/Unw7UXw6"
    "TXcsOFoAAADVTUlPAAAAQHRSTlP/////////////////////////////////////////////////////////////////////////"
    "//////////8AwnuxRAAABINJREFUeNrN11tzqkgQAOA8bMUDqMFw56ByFVExXFaUoOb//6vtZlDRgBInD9uV0kKoLz3XHl6+OsVx"
    "v98X+/2h/YmXzlBRFNTQodjM/f1+PpsdD4cDBQRGuICPuQ9pFVTQbLEoipk/o4IOhz0GGp/HIwUEg3VyCiroeDwQybIsQaAYNYQO"
    "CNm/AMFfUXguPSToelGoihBFvwKpChWEFECKpGiSILQ1rjukKxpCkkS1aLMosixFU1SZcvVncWJZGkAqLZRmtq1p2vNQjwT0cRTD"
    "zH5+PzpBuhBB49wnIE34d7PxZ/+8QlRJTWezZyAdIf+1Dk39n0GmqZt6CTFMj8FA6M8f+Pg7uTymC48gGSaxoiPEGixaLMv2TlF7"
    "THoEqYqiaARiMR8WPPaE1R6T70MaphPHSTKbTg0DEtrtjDKAYs5QHKeqJMt3IVhTegLxdzqdAMQANBmPxyVVgxJNuQ8peppk56td"
    "ni+XEwikypQIlSZJHNd7qQFSIJs6FC6nkBtQhnFpHIHuZ6SkSXq+yvN8vS6dyZhIDIFQ0tT7fVRvWrCE2G5JSuPedldBpmler7zG"
    "jLILtFyGYQlNy27anSBVewhpSv1qsQrDsIKAms8tS5RFUZQ069ES0bQrKAzXZ2gMkG2JkixJsmreh0zT826h9aVpHx+wMynK9TON"
    "kKw4ditkACTCxO8IuW1NMwCKBLEbhP8vqpVB7OuQDD/MounXVxRFjVXy5dvgI5TURo3Mo3JiGwDFHaG4vj5gFi0RmoxhyAz27uZ+"
    "CyW3EMakbBfzIyjLatP6axEsFsHcL3cj5mfQdZRQnhsTamhBILKrUUCfnxsS6/X6QSXtCG3Wm04Qzw8Gg4a7cz8IgqoObTYdoDee"
    "44bNfRQsoR5BReo9aFwFvXH9ZggyYsri1jWjfn84vGncdrVaoYS7IlZJaN64EzS4yWlDnAoi0n3o/R3zGQqCa9W3h024zHN4tfL9"
    "3W7KYP0AiXkADQnkXkMhQgFCE5YU7PacThAMP0Lu9Z72mft+mRGUbqzevdfXVuid5ANfeBgXbPu8zFYYUCCRykvr3tBdQ6Jgn3Ka"
    "LxYh9HYF7QBiH0LD4WhEqp4IFNT0OC5XR7iqFq3vQ1fB19yHqiZ2gkSAoKgnJbRahQQK5hDQ8f5DqL7V2hhpattJFGNK5crYwvbm"
    "e44HrRflxlP7Nyh2MNLUcWCTx4zCC+S60HYIuQOEguO4WeY4cZRA48j+sVuHQWABhEwz9O0Xx/U8xDzHtj8+rioMViJRlmW1E+SR"
    "AOobhJKstvRRw29wGHNKx264CS9JqtrwGtkO2fQQdhRE8500hbe27pDXCiXJzyDPsdsyMjWtO9QeaQaQKtJDWWaa8PJADwGVJKr4"
    "8DDaDZJgpfwClKay/BsQhGXJ8v8LihMRukmoDh5QgTjuaQh3ZY4rrziM5yCc+q5lcRyPB6I+NxiNnoVsF6A+987zmA411KeHeP6d"
    "60MgM8Jq9jSER5gz9EoNQdN6I4p5VIdGlBD/hq0CpjrpPAuVFs/TLpHq4FmH/gPSqSL3kBrAwwAAAABJRU5ErkJggg=="
)


# ---- 用户定妆照色板（紫蓝背心 / 黑短裤 / 白粉鞋 / 蓝墨镜 / 黑帽） ----
P = {
    "hair": "#212B43", "hair_h": "#4A5C86",
    "skin": "#F2B48C", "skin_l": "#F8C7A4", "skin_d": "#D08D6A",
    "j_l": "#8D7CF6", "j_m": "#6A55E8", "j_d": "#4634BF",
    "sh": "#232D48", "sh_h": "#3A4A72",
    "bib": "#F7F9FD", "txt": "#1B2233", "gold": "#E9C46A",
    "gl": "#2ED0F4", "gl_d": "#1190C8", "gl_h": "#D6FAFF",
    "shoe": "#F6F7FB", "shoe_d": "#C4CDE0", "sole": "#F2504A", "sole_d": "#B8362F",
    "sock": "#FDFDFE",
}


def rgb(k: str) -> tuple[int, int, int]:
    h = P[k].lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def load_grid() -> list[list[tuple]]:
    im = Image.open(io.BytesIO(base64.b64decode(ORIG_B64))).convert("RGBA")
    g = []
    for gy in range(43):
        row = []
        for gx in range(36):
            px = [im.getpixel((gx * 2 + dx, gy * 2 + dy)) for dx in (0, 1) for dy in (0, 1)]
            op = [p for p in px if p[3] > 128]
            row.append(Counter(op).most_common(1)[0][0] if len(op) >= 2 else (0, 0, 0, 0))
        g.append(row)
    return g


def cls(p) -> str:
    r, g, b, a = p
    if a < 128:
        return "."
    if b > r + 15 and b > g + 10:
        return "H" if (r + g + b) / 3 < 110 else "B"
    if g > r + 10:
        return "G"
    return "S"


def lum(p) -> float:
    return p[0] * 0.299 + p[1] * 0.587 + p[2] * 0.114


def build() -> list[list[tuple | None]]:
    old = load_grid()
    out: list[list[tuple | None]] = [[None] * 36 for _ in range(43)]
    for y in range(43):
        for x in range(36):
            p = old[y][x]
            c = cls(p)
            if c == ".":
                continue
            L = lum(p)
            if c == "S":
                k = "skin_d" if L < 165 else ("skin" if L < 195 else "skin_l")
            elif c == "H" or (c == "B" and y <= 4):
                k = "hair_h" if L >= 92 else "hair"
            elif c == "G":
                if L >= 170:
                    k = "shoe"
                elif L >= 145:
                    k = "shoe_d"
                else:
                    k = "sole"
            else:  # B：背心（上） / 短裤（下）
                if y <= 21:
                    # 背心：上浅紫、下深紫蓝，叠加旧图明暗
                    t = min(1.0, max(0.0, (y - 9) / 12.0))
                    hi = 172 - t * 16
                    lo = 150 - t * 14
                    k = "j_l" if L > hi else ("j_m" if L > lo else "j_d")
                else:
                    k = "sh_h" if L > 168 else "sh"
            out[y][x] = rgb(k)

    def put(x, y, k):
        if 0 <= x < 36 and 0 <= y < 43 and out[y][x] is not None:
            out[y][x] = rgb(k)

    def setp(x, y, k):
        if 0 <= x < 36 and 0 <= y < 43:
            out[y][x] = rgb(k)

    # ---- 黑色棒球帽反戴：帽檐从后脑（左侧）伸出；前额露出 ----
    for x, k in ((15, "hair"), (16, "hair_h")):
        setp(x, 2, k)
    for x in (13, 14, 15, 16):
        setp(x, 3, "hair")
    for x in (13, 14, 15, 16):
        setp(x, 4, "hair_h" if x <= 14 else "hair")
    setp(13, 3, "hair_h")                    # 帽檐上沿一点高光
    # 帽身前缘压住额头上沿（别露太多额头，否则像发际线后移/额头秃）
    for x, y in ((23, 3), (24, 3)):
        put(x, y, "hair")
    setp(24, 4, "hair")                      # 帽侧包到太阳穴（原图该格为空，要 setp）

    # ---- 无袖背心：肩头露皮肤，两侧袖口内收 ----
    for x, y in ((13, 10), (14, 10), (13, 11), (14, 11), (14, 12), (15, 12)):
        put(x, y, "skin")
    for x, y in ((22, 10), (23, 10), (22, 11), (23, 11), (22, 12), (23, 12)):
        put(x, y, "skin")
    # 肩带下沿压一格暗肤，读出「腋下/袖口」而不是袖子
    for x, y in ((14, 13), (15, 13), (22, 13), (23, 13)):
        put(x, y, "skin_d")

    # ---- 墨镜（脸部 y5-6，朝右） ----
    for x, k in ((20, "gl"), (21, "gl"), (22, "gl"), (23, "gl_h")):
        put(x, 5, k)
    for x, k in ((21, "gl_d"), (22, "gl"), (23, "gl")):
        put(x, 6, k)
    # 鼻梁/嘴角留出皮肤：唇下一格亮一点
    put(21, 8, "skin_l")

    # ---- 胸前 logo（西电，简化一行三点） ----
    for x in (17, 19, 21):
        if out[13][x]:
            put(x, 13, "bib")

    # ---- 号码布（腹部 5×4：白底 + 3 个深点代表号码） ----
    bib_rows = {
        18: [(x, "bib") for x in range(16, 21)],
        19: [(16, "bib"), (17, "txt"), (18, "bib"), (19, "txt"), (20, "bib")],
        20: [(16, "bib"), (17, "bib"), (18, "txt"), (19, "bib"), (20, "txt")],
        21: [(x, "bib") for x in range(16, 21)],
    }
    for y, row in bib_rows.items():
        for x, k in row:
            put(x, y, k)

    # ---- 白袜（脚踝，鞋前 1-2 格） ----
    for x in (4, 5):
        put(x, 28, "sock")
    for x in (26, 27):
        put(x, 37, "sock")

    # ---- 鞋底补粉：两只鞋的最低几行 ----
    for y in (28, 29):
        for x in range(0, 9):
            if out[y][x]:
                out[y][x] = rgb("sole_d")
    for y in (40, 41, 42):
        for x in range(26, 36):
            if out[y][x]:
                out[y][x] = rgb("sole_d") if y == 42 else rgb("sole")
    return out


def to_image(grid) -> Image.Image:
    im = Image.new("RGBA", (72, 86), (0, 0, 0, 0))
    px = im.load()
    for y in range(43):
        for x in range(36):
            c = grid[y][x]
            if c is None:
                continue
            for dy in (0, 1):
                for dx in (0, 1):
                    px[x * 2 + dx, y * 2 + dy] = (c[0], c[1], c[2], 255)
    return im


def png_bytes(im: Image.Image) -> bytes:
    """手工建 P 模式调色板：索引 0 透明，其余用精确色（不经过 quantize，色板 1:1 保留）。"""
    cols: dict[tuple, int] = {}
    px = im.load()
    idx = Image.new("P", im.size, 0)
    idx_px = idx.load()
    for y in range(im.height):
        for x in range(im.width):
            r, g, b, a = px[x, y]
            if a == 0:
                idx_px[x, y] = 0
                continue
            key = (r, g, b)
            if key not in cols:
                cols[key] = len(cols) + 1
            idx_px[x, y] = cols[key]
    pal = [0, 0, 0]
    for k, _ in sorted(cols.items(), key=lambda kv: kv[1]):
        pal += list(k)
    pal += [0, 0, 0] * (256 - len(pal) // 3)
    idx.putpalette(pal)
    buf = io.BytesIO()
    idx.save(buf, format="PNG", optimize=True, transparency=0)
    return buf.getvalue()


if __name__ == "__main__":
    g = build()
    im = to_image(g)
    raw = png_bytes(im)
    print("bytes", len(raw), "colors", len(im.convert("RGB").getcolors(maxcolors=99999)))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "runner-new.png").write_bytes(raw)
    # 预览：深色底（海报用）+ 放大 4×
    bg = Image.new("RGBA", (72, 86), (13, 20, 31, 255))
    bg.alpha_composite(im)
    bg.resize((72 * 4, 86 * 4), Image.NEAREST).convert("RGB").save(OUT / "_runner_preview_dark.png")
    bg2 = Image.new("RGBA", (72, 86), (245, 246, 250, 255))
    bg2.alpha_composite(im)
    bg2.resize((72 * 4, 86 * 4), Image.NEAREST).convert("RGB").save(OUT / "_runner_preview_light.png")
    b64 = base64.b64encode(raw).decode()
    (OUT / "runner-new.b64").write_text(b64, encoding="utf-8")
    print("b64 len", len(b64))

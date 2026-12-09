# -*- coding: utf-8 -*-
"""用 See-through 的分层 PSD 做骨骼动画（自研版）。

做法：
1. 把除「左臂」之外的所有层**预合成**成一张静态底图——24 层每帧重画太慢，
   而且除手臂外都不动；
2. 每帧只把 handwear-l 绕肩关节旋转，再叠回去；
3. 身体做轻微起伏（整张底图平移），头微微点。

挥手用 handwear-l 因为它从肩膀连到手套是**整条臂**，
旋转时袖子和手不会脱开；handwear-r 只有袖口那截，转了会断。

产物：preview/psd/wave.gif + wave-frames.png
"""
from __future__ import annotations

import math
import pathlib

from PIL import Image
from psd_tools import PSDImage

PSD = pathlib.Path(r"C:/Users/45164/Downloads/seethrough_output.psd")
OUT = pathlib.Path(r"E:/Run/garmin-coach/preview/psd")

# 绘制顺序（自底向上）。关键是**挥的那条手臂要压在坎肩下面**：
# 坎肩是外层衣物，手臂从它的开襟里伸出来，胳膊根必须被坎肩盖住；
# 拿礼物的那只手在胸前、在坎肩外面，所以还在上面。
ORDER = ["back hair", "legwear", "footwear", "handwear-l", "bottomwear",
         "topwear", "neck", "face", "ears-r", "ears-l", "eyewhite-r",
         "eyewhite-l", "irides-r", "irides-l", "eyelash-r", "eyelash-l",
         "eyebrow-r", "eyebrow-l", "nose", "mouth", "front hair",
         "headwear", "handwear-r", "objects"]
ARM = "handwear-l"


def main() -> None:
    psd = PSDImage.open(PSD)
    by = {l.name: l for l in psd}
    size = psd.size

    # ① 静态底图（去掉手臂）+ 手臂单独一张
    base = Image.new("RGBA", size, (0, 0, 0, 0))
    for name in ORDER:
        layer = by.get(name)
        if not layer:
            continue
        im = layer.topil()
        if im:
            base.alpha_composite(im, (layer.bbox[0], layer.bbox[1]))

    arm_layer = by[ARM]
    arm = Image.new("RGBA", size, (0, 0, 0, 0))
    arm.alpha_composite(arm_layer.topil(), (arm_layer.bbox[0], arm_layer.bbox[1]))

    # 肩关节：手臂 bbox 顶部的靠内一侧（手臂从肩上斜向下垂）
    bx0, by0, bx1, by1 = arm_layer.bbox
    # 肩点往身体内侧挪 8px：转开时手臂根部贴着躯干走，缝能小一半
    shoulder = (bx0 + int((bx1 - bx0) * 0.22) - 8, by0 + 14)
    print("肩点", shoulder, "手臂框", arm_layer.bbox)

    # ② 逐帧：手臂绕肩转 + 底图轻微起伏
    N = 16
    frames = []
    for i in range(N):
        t = i / N * 2 * math.pi
        # 手臂挂在画布右侧、从肩上向右下垂：**逆时针（正角）**才会向外抬起。
        # 上一版用了负角，手是往里收的——像是在抱肚子，不是挥手。
        ang = abs(math.sin(t * 2)) * 42        # 42° 是「抬手打招呼」，62° 像伸懒腰
        dy = int(round(math.sin(t) * 3))
        turned = arm.rotate(ang, center=shoulder, resample=Image.BICUBIC)
        canvas = Image.new("RGBA", size, (0, 0, 0, 0))
        shifted = Image.new("RGBA", size, (0, 0, 0, 0))
        shifted.alpha_composite(base, (0, dy))
        canvas.alpha_composite(shifted)
        canvas.alpha_composite(turned)
        frames.append(canvas)

    # ③ 先裁到人物框再缩放：PSD 是 1024 方画布，人物只占中间一小条，
    #    直接按整张缩，人在 GIF 里只有 150px 高
    # 裁框要留出举手后的空间：手臂绕肩转 62° 会伸到画布右侧外面，
    # 按人物原框裁会把手臂切掉（上一版的「断臂」）
    box = (290, 10, 960, 1005)
    frames = [f.crop(box) for f in frames]
    tw = 320
    th = int(frames[0].height * tw / frames[0].width)
    small = [f.resize((tw, th), Image.LANCZOS) for f in frames]

    gif = OUT / "wave.gif"
    pal = [f.convert("P", palette=Image.ADAPTIVE, colors=128) for f in small]
    pal[0].save(gif, save_all=True, append_images=pal[1:], duration=90,
                loop=0, disposal=2, optimize=True)
    print("gif", gif.stat().st_size // 1024, "KB")

    # 挑帧要看角度函数：|sin(2t)| 在 i=0/4/8/12 处全是 0（四帧一模一样）。
    # 取 0/2/4/6 才是「垂着 → 抬到最高 → 垂着 → 抬到最高」。
    picks = [small[0], small[2], small[4], small[6]]
    sheet = Image.new("RGB", (tw * 4, th), (20, 20, 24))
    for i, f in enumerate(picks):
        bg = Image.new("RGBA", (tw, th), (20, 20, 24, 255))
        bg.alpha_composite(f)
        sheet.paste(bg.convert("RGB"), (i * tw, 0))
    sheet.save(OUT / "wave-frames.png")
    print("frames", sheet.size)


if __name__ == "__main__":
    main()

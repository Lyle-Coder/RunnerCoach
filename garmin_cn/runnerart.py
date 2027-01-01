# -*- coding: utf-8 -*-
"""用户自定义像素跑者形象（「我的跑者」）。

数据与渲染
----------
- 形象存 `HOME/data/runner.json`（每个用户在各自 HOME 下，和 theme.json 同层）：
  `{"skin": "natural", "hair": "ink", "top": "violet", "shorts": "navy",
    "shoes": "white_red", "cap": "black", "glasses": "cyan", "bib": "on"}`。
- 像素骨架固定为 36×43 网格（`PARTS_ROWS`），每个格子是**部位代码**，渲染时
  按选择套色板：肤色 3 阶、发色 2 阶、背心 3 阶、短裤 2 阶、鞋 4 阶（含鞋底
  花纹）、墨镜 3 阶、号码布。帽子关掉时帽檐/帽身格子直接留空（回到原图的
  头发轮廓）；墨镜/号码布关掉时还原成脸部/背心的原始像素（`GL_OFF`/`BIB_OFF`）。
- 输出仍是 72×86 透明底 PNG（每格 2×2），纯 Python `zlib` 手写 PNG，**不依赖
  PIL**（App 里的 Chaquopy 不一定装了 Pillow），也仍然内联 data URI——省流代理
  会掐图片子资源（见 MEMORY.md）。
- `yearart.runner()` 直接委托这里，所以年报封面/结尾/一图流右上角会自动用上
  用户定制的形象；默认值与 2026-12-28 的定妆照（紫蓝无袖背心 + 号码布 + 黑
  短裤 + 白鞋红纹 + 蓝墨镜 + 反戴黑帽）完全一致，没改过设置的用户看到的图
  不变。

配色全部从下面这些预设里挑，不做任意取色：手机窄屏上点选、也没有色盘。
"""
from __future__ import annotations

import base64
import json
import struct
import zlib
from pathlib import Path

from .appapi import HOME

PATH = HOME / "data" / "runner.json"

W, H = 36, 43

# ---------------------------------------------------------------- 部位图
# 代码：. 透明 / 1 2 3 肤色(暗/中/亮) / h H 发色(暗/亮) / j k l 背心(暗/中/亮)
# n N 短裤(暗/亮) / b B 鞋(暗/亮) o O 鞋底(暗/亮) / w 袜 / g q G 墨镜(镜片/暗/高光)
# p P 号码布(白底/数字) / c C 帽子(暗/亮)
PARTS_ROWS = (
    '...................hhhh.............',
    '..................hHhhHhh...........',
    '...............cChhhhhHhh...........',
    '.............Cccchhhhh1hh...........',
    '.............CCcchhhhh12c...........',
    '.................hh2gggG............',
    '..................h22qgg2...........',
    '...................11122............',
    '................kkk21322............',
    '............21jkkkkk21k.............',
    '..........22222jlllll222.....2......',
    '.........222222lllllll22.....2......',
    '........22211k22ljkkkl22...1122.....',
    '........221....1jpkplp11l..1112.....',
    '........221....jjjkllllll..1212.....',
    '........221....jjjjkklljl22221......',
    '........22.....jjjjllllk22222.......',
    '.......221.....jjjjllll12221........',
    '.......2221....jpppppll.111.........',
    '.......111....kkpPpPpl..............',
    '........1.....kkppPpPl..............',
    '..............kkppppp...............',
    '...bB.........hhnnnNn...............',
    '..bBB.........nnnNNNNn..............',
    '..bbBB.......nnnnnNNNNN.............',
    '.bbBB211.....nnnnnnnNNNN............',
    'bbBBB211....nnnnnnnnnNNN............',
    'bbBBb222111.hnnnnnnnnNNn2...........',
    'ooo...ooo111hnnnnnnnnnn122..........',
    'ooo....oo111111nn..nnn12222.........',
    '........11111111.....111222.........',
    '.........111111.........1222........',
    '...........11...........1222........',
    '...........11...........1222........',
    '........................12222.......',
    '.........................1122.......',
    '..........................112.......',
    '..........................ww22B..BBB',
    '...........................111BbbBBn',
    '...........................111BbBBnn',
    '...........................OOOOOOOO.',
    '...........................OOOOOOO..',
    '.............................oo.....',
)

# ---------------------------------------------------------------- 姿势模板
# 4 个额外姿势的部位图（格式同 PARTS_ROWS）。都保持头部（行 0–8、列 13–25）与
# 躯干（行 8–21、列 14–22）在原位，所以发型叠加、墨镜/号码布开关、女生收腰
# 这些按坐标打的补丁在每种姿势上都照样成立。
# 做法：先用绘图模型以原始 AI 像素稿（tools/make_runner.py 的 ORIG_B64）为参考
# 做图生图换姿势，再把生成稿降采样回 36×43 网格、按肤色/衣服/鞋色套成部位代码，
# 与基础头/躯干拼合（头肩手肘接缝手工清理），保证四肢粗细和明暗与原稿同画风。
POSE_ROWS = {
    # 冲刺：AI 原稿（图生图）→ 与基础躯干拼合：前倾摆臂握拳、蹬伸大跨步
    "sprint": (
        '...................hhhh.............',
        '..................hHhhHhh...........',
        '...............cChhhhhHhh...........',
        '.............Cccchhhhh1hh...........',
        '.............CCcchhhhh12c...........',
        '.................hh2gggG............',
        '..................h22qgg2...........',
        '...................11122............',
        '.........1223...kkk21322......322...',
        '.........23331jkkkkk21k12....1132...',
        '.........231112jlllll22kk....11131..',
        '........2211..2lllllll2kkk....121...',
        '........221...22ljkkkl2kjkk..132....',
        '.......131.....1jpkplp1kjkk31331....',
        '.......31......jjjklllljkj21331.....',
        '......3331.....jjjjkkllj.12331......',
        '......1231.....jjjjllllk..111.......',
        '.......11......jjjjllll1............',
        '...............jpppppll.............',
        '............j.kkpPpPpl..............',
        '............j.kkppPpPl..............',
        '............jkkkppppp..22...........',
        '...........nnnnnnnnnNN3332..........',
        '...........nnnnnnnnnnn33333.........',
        '..........nnnnnnnnnnn111333.........',
        '..........nnnnnn.nnnn111133.........',
        '..........1nnnnn.......1331.........',
        '........1121nnn.......1332..........',
        '......1311121........13231..........',
        '....12311121.........1331...........',
        'bBb1322211...........133............',
        'BBb3111.............1331............',
        'bBBb................232.............',
        'BBb................bbBBb............',
        'Bb.................bBBBBbb..........',
        'OO..................OOOOOOO.........',
        'oo.....................oooo.........',
        '....................................',
        '....................................',
        '....................................',
        '....................................',
        '....................................',
        '....................................',
    ),
    # 完赛：双臂高举成 V（腿沿用基础跑姿）
    "finish": (
        '..........3........hhhh.............',
        '.........212......hHhhHhh........22.',
        '........2132...cChhhhhHhh......2.222',
        '........23313Cccchhhhh1hh......22123',
        '.........1133CCcchhhhh12c.......231.',
        '..........331....hh2gggG........133.',
        '..........123.....h22qgg2......1321.',
        '...........23......11122.......232..',
        '...........13...kkk21322.....11331..',
        '............13jkkkkk21kj31...1331...',
        '.............12jlllll223333j3331....',
        '..............2lllllll2233kk331.....',
        '..............22ljkkkl212kkk21......',
        '...............1jpkplp13kkkkj.......',
        '...............jjjkllllkkkjj........',
        '...............jjjjkkllkkkj.........',
        '...............jjjjllllkkj..........',
        '...............jjjjllllkkk..........',
        '...............jpppppllkk...........',
        '..............kkpPpPpl.kk...........',
        '..............kkppPpPl.kk...........',
        '..............kkppppp..k............',
        '...bB.........hhnnnNn...............',
        '..bBB.........nnnNNNNn..............',
        '..bbBB.......nnnnnNNNNN.............',
        '.bbBB211.....nnnnnnnNNNN............',
        'bbBBB211....nnnnnnnnnNNN............',
        'bbBBb222111.hnnnnnnnnNNn2...........',
        'ooo...ooo111hnnnnnnnnnn122..........',
        'ooo....oo111111nn..nnn12222.........',
        '........11111111.....111222.........',
        '.........111111.........1222........',
        '...........11...........1222........',
        '...........11...........1222........',
        '........................12222.......',
        '.........................1122.......',
        '..........................112.......',
        '..........................ww22B..BBB',
        '...........................111BbbBBn',
        '...........................111BbBBnn',
        '...........................OOOOOOOO.',
        '...........................OOOOOOO..',
        '.............................oo.....',
    ),
    # 站立：双臂垂在身侧、双腿直立、双脚着地
    "stand": (
        '...................hhhh.............',
        '..................hHhhHhh...........',
        '...............cChhhhhHhh...........',
        '.............Cccchhhhh1hh...........',
        '.............CCcchhhhh12c...........',
        '.................hh2gggG............',
        '..................h22qgg2...........',
        '...................11122............',
        '................kkk21322............',
        '..............jkkkkk21k.............',
        '............jk2jlllll222............',
        '...........jkk2lllllll2k............',
        '...........jkk22ljkkkl2k............',
        '..........jkkk.1jpkplp1k............',
        '..........kkkk.jjjkllllk............',
        '..........jkkj.jjjjkkllj............',
        '..........211j.jjjjllll22...........',
        '.........1331..jjjjllll33...........',
        '.........131...jpppppll33...........',
        '.........233.jkkpPpPpl.33...........',
        '.........333.jkkppPpPl.33...........',
        '.........131..kkppppp..23...........',
        '.........131..nnnnnnnnn133..........',
        '.........2331nnnNNNNNnn133..........',
        '.........3333nnNnnNNNnn233..........',
        '.........2313nnnnnnnnnN133..........',
        '.........123.nnnnnnnnnn113..........',
        '..........11nnNnNnnnnnn.1...........',
        '............nnnnn.nnnnnn............',
        '.............1111..1113.............',
        '.............1331..1233.............',
        '.............133....133.............',
        '.............311...3311.............',
        '............1333...1333.............',
        '............1333...1333.............',
        '............1332...1333.............',
        '............233.....133.............',
        '............ww2.....2ww.............',
        '...........B12Bb...b12BB............',
        '...........bbBbB...bbBbbB...........',
        '...........OOOOOO..OOOOOOO..........',
        '...........ooooooo.ooooooo..........',
        '....................................',
    ),
    # 挥手：后摆手臂举高张开手掌打招呼（腿沿用基础跑姿）
    "wave": (
        '........1.2........hhhh.............',
        '.......2132.......hHhhHhh...........',
        '......13131....cChhhhhHhh...........',
        '.......2333.2Cccchhhhh1hh...........',
        '.......133123CCcchhhhh12c...........',
        '........3133.....hh2gggG............',
        '........1331......h22qgg2...........',
        '.........11........11122............',
        '........132.....kkk21322............',
        '........133...jkkkkk21k.............',
        '........133...2jlllll222............',
        '........1331jk2lllllll22............',
        '........1333kk22ljkkkl22............',
        '.........111kk.1jpkplp11............',
        '...............jjjklllll............',
        '...............jjjjkkllj............',
        '...............jjjjllllk............',
        '...............jjjjllll2............',
        '...............jpppppll32...........',
        '..............kkpPpPpl.333..........',
        '..............kkppPpPl.11321........',
        '..............kkppppp...11322.......',
        '...bB.........hhnnnNn....11322......',
        '..bBB.........nnnNNNNn...1111.......',
        '..bbBB.......nnnnnNNNNN.............',
        '.bbBB321.....nnnnnnnNNNN............',
        'bbBBB332....nnnnnnnnnNNN............',
        'bbBBb333111.hnnnnnnnnN3n2...........',
        'ooo...ooo111hnnnnnnnnnn122..........',
        'ooo....oo111111nn..nnn12222.........',
        '........11111111.....111222.........',
        '.........111111.........1222........',
        '...........11...........1222........',
        '...........11...........1222........',
        '........................12222.......',
        '.........................1122.......',
        '..........................112.......',
        '..........................ww22B..BBB',
        '...........................111BbbBBn',
        '...........................111BbBBnn',
        '...........................OOOOOOOO.',
        '...........................OOOOOOO..',
        '.............................oo.....',
    ),
}

# 只有换了腿/裤子的姿势才需要单独的女生补丁——收腰共用原补丁，裤长不另改。
POSE_FEMALE = {
    "sprint": {
        (14, 19): '.', (14, 20): '.', (14, 21): '.', (21, 20): '.',
    },
    "stand": {
        (14, 19): '.', (14, 20): '.', (14, 21): '.', (21, 20): '.',
    },
}

# 号码布（含胸前 logo）关掉后还原成背心原本的明暗
BIB_OFF = {
    (16, 18): 'j', (17, 18): 'j', (18, 18): 'j', (19, 18): 'l', (20, 18): 'l',
    (16, 19): 'k', (17, 19): 'k', (18, 19): 'l', (19, 19): 'l', (20, 19): 'l',
    (16, 20): 'k', (17, 20): 'j', (18, 20): 'l', (19, 20): 'l', (20, 20): 'l',
    (16, 21): 'j', (17, 21): 'j', (18, 21): 'j', (19, 21): 'l', (20, 21): 'l',
    (17, 13): 'j', (19, 13): 'k', (21, 13): 'l',
}

# 墨镜关掉后还原成脸部（(21,5) 那一格是眼睛，用发色压暗）
GL_OFF = {
    (20, 5): '2', (21, 5): 'h', (22, 5): '2', (23, 5): '1',
    (21, 6): '2', (22, 6): '2', (23, 6): '2',
}

# ---------------------------------------------------------------- 预设色板
def _o(id: str, name: str, **kw) -> dict:
    d = {"id": id, "name": name}
    d.update(kw)
    return d


SKINS = (
    _o("natural", "自然", skin="#F2B48C", skin_l="#F8C7A4", skin_d="#D08D6A"),
    _o("fair", "冷白", skin="#F7CFB4", skin_l="#FFE3D2", skin_d="#D8A084"),
    _o("wheat", "小麦", skin="#DFA76B", skin_l="#F0C08A", skin_d="#B47C48"),
    _o("bronze", "古铜", skin="#B87B4E", skin_l="#D0986C", skin_d="#8F5A36"),
    _o("deep", "深棕", skin="#865C40", skin_l="#A27455", skin_d="#65412C"),
)

HAIRS = (
    _o("ink", "墨黑", hair="#212B43", hair_h="#4A5C86"),
    _o("brown", "栗棕", hair="#4A2E1C", hair_h="#7A4E30"),
    _o("ash", "灰白", hair="#AEB9CB", hair_h="#DDE5F0"),
    _o("sun", "亚麻", hair="#A9773F", hair_h="#D6A768"),
    _o("plum", "紫黑", hair="#3A2456", hair_h="#64428E"),
    _o("wine", "酒红", hair="#6E1E2C", hair_h="#A83246"),
)

TOPS = (
    _o("violet", "紫蓝", top="#6A55E8", top_l="#8D7CF6", top_d="#4634BF"),
    _o("flame", "烈焰橙", top="#F97316", top_l="#FFA25C", top_d="#B8460A"),
    _o("lime", "荧光绿", top="#84D93E", top_l="#B7F26B", top_d="#4A8C1E"),
    _o("ocean", "深海蓝", top="#2F7BE8", top_l="#6DB2FF", top_d="#1A4BA8"),
    _o("rose", "玫红", top="#E64B7F", top_l="#FF7FA8", top_d="#A82153"),
    _o("gold", "竞速金", top="#E8B23A", top_l="#FFD978", top_d="#A6761E"),
    _o("white", "纯白", top="#E6ECF5", top_l="#FFFFFF", top_d="#B9C6D8"),
    _o("ink", "曜黑", top="#222B3D", top_l="#3A465E", top_d="#121826"),
)

SHORTS = (
    _o("navy", "藏青", shorts="#232D48", shorts_h="#3A4A72"),
    _o("black", "纯黑", shorts="#1A1D24", shorts_h="#30343F"),
    _o("grey", "水泥灰", shorts="#4B5566", shorts_h="#6E7A8F"),
    _o("wine", "暗红", shorts="#7A1F2B", shorts_h="#A83244"),
    _o("olive", "军绿", shorts="#2C4A36", shorts_h="#446C52"),
    _o("bone", "米白", shorts="#D8D3C6", shorts_h="#F0ECE2"),
)

# 跑鞋拆成三层独立选色：鞋面（含明暗两阶）/ 鞋底（含暗阶）/ 袜子。
# 旧版把鞋面+鞋底捆成一个 `shoes` 预设（white_red 等 5 个），读到旧
# runner.json 时由 clean() 用 LEGACY_SHOES 拆回三层，老用户形象不变。
UPPERS = (
    _o("snow", "雪白", shoe="#F6F7FB", shoe_d="#C4CDE0"),
    _o("bone", "奶白", shoe="#EFE8DA", shoe_d="#C9BFA9"),
    _o("night", "曜黑", shoe="#2B2F38", shoe_d="#191C22"),
    _o("grey", "水泥灰", shoe="#6B7486", shoe_d="#454D5D"),
    _o("flame", "烈焰红", shoe="#E8452E", shoe_d="#AE2A1B"),
    _o("rose", "玫红", shoe="#FF6FA5", shoe_d="#C23A73"),
    _o("pink", "樱花粉", shoe="#FFE3EF", shoe_d="#F0B6D0"),
    _o("blue", "竞速蓝", shoe="#2F7BE8", shoe_d="#1A4BA8"),
    _o("ice", "冰蓝", shoe="#EAF7FF", shoe_d="#A9D4F2"),
    _o("cyan", "湖蓝", shoe="#22D3EE", shoe_d="#1597AD"),
    _o("lime", "荧光绿", shoe="#A6E22E", shoe_d="#6E9E18"),
    _o("volt", "荧光黄", shoe="#DDF74A", shoe_d="#A8C32A"),
    _o("orange", "活力橙", shoe="#FF9A3C", shoe_d="#D06A14"),
    _o("violet", "紫罗兰", shoe="#8D7CF6", shoe_d="#5B47C8"),
    _o("gold", "竞速金", shoe="#E8B23A", shoe_d="#A6761E"),
)

SOLES = (
    _o("red", "红", sole="#F2504A", sole_d="#B8362F"),
    _o("night", "黑", sole="#1E222B", sole_d="#0D1015"),
    _o("white", "白", sole="#F4F6FB", sole_d="#C2CADB"),
    _o("grey", "灰", sole="#8A93A6", sole_d="#5D6678"),
    _o("volt", "荧光黄", sole="#DDF74A", sole_d="#A8C32A"),
    _o("cyan", "湖蓝", sole="#22A8E0", sole_d="#146E9B"),
    _o("orange", "橙", sole="#FF8A2A", sole_d="#C25A10"),
    _o("gold", "金", sole="#F0C14B", sole_d="#B8872A"),
    _o("rose", "玫红", sole="#E7508E", sole_d="#A52E62"),
    _o("violet", "紫", sole="#A78BFA", sole_d="#6D4FD0"),
    _o("green", "绿", sole="#3FD39A", sole_d="#1F8A63"),
)

SOCKS = (
    _o("white", "白", sock="#FDFDFE"),
    _o("night", "黑", sock="#232A38"),
    _o("grey", "灰", sock="#AEB6C6"),
    _o("red", "红", sock="#E0483F"),
    _o("volt", "荧光黄", sock="#DDF74A"),
    _o("cyan", "湖蓝", sock="#22A8E0"),
    _o("pink", "粉", sock="#FF8FB8"),
    _o("violet", "紫", sock="#8D7CF6"),
)

# 旧 `shoes` 预设 → (鞋面, 鞋底)
LEGACY_SHOES = {
    "white_red": ("snow", "red"),
    "black_gold": ("night", "gold"),
    "volt": ("volt", "night"),
    "ice": ("ice", "cyan"),
    "pink": ("pink", "rose"),
}

CAPS = (
    _o("none", "不戴帽"),
    _o("black", "反戴黑帽", cap="#212B43", cap_h="#4A5C86"),
    _o("white", "白帽", cap="#DCE5F2", cap_h="#FFFFFF"),
    _o("red", "红帽", cap="#B3202F", cap_h="#E0586A"),
    _o("blue", "湖蓝帽", cap="#2360C8", cap_h="#6EA3F2"),
)

GLASSES = (
    _o("cyan", "蓝墨镜", gl="#2ED0F4", gl_d="#1190C8", gl_h="#D6FAFF"),
    _o("dark", "黑超", gl="#1B1F2A", gl_d="#0C1016", gl_h="#5A6478"),
    _o("pink", "粉紫", gl="#F472B6", gl_d="#B83A86", gl_h="#FFE0F2"),
    _o("off", "不戴"),
)

BIBS = (
    _o("on", "带号码布", bib="#F7F9FD", txt="#1B2233"),
    _o("off", "不带"),
)

GENDERS = (
    _o("male", "男生"),
    _o("female", "女生"),
)

STYLES = (
    _o("short", "短发"),
    _o("ponytail", "马尾"),
    _o("bun", "丸子头"),
    _o("long", "长发"),
    _o("bob", "波波头"),
)

POSES = (
    _o("run", "跑步"),
    _o("sprint", "冲刺"),
    _o("finish", "完赛"),
    _o("stand", "站立"),
    _o("wave", "挥手"),
)

GROUPS = (
    ("gender", "体型", GENDERS),
    ("pose", "姿势", POSES),
    ("skin", "肤色", SKINS),
    ("style", "发型", STYLES),
    ("hair", "发色", HAIRS),
    ("top", "背心", TOPS),
    ("shorts", "短裤", SHORTS),
    ("shoe", "鞋面", UPPERS),
    ("sole", "鞋底", SOLES),
    ("sock", "袜子", SOCKS),
    ("cap", "帽子", CAPS),
    ("glasses", "墨镜", GLASSES),
    ("bib", "号码布", BIBS),
)

# 默认形象 = 2026-12-28 的定妆照（老用户没改过设置时渲染出的像素与旧图一致）
DEFAULTS = {
    "gender": "male", "pose": "run", "skin": "natural", "style": "short",
    "hair": "ink", "top": "violet", "shorts": "navy",
    "shoe": "snow", "sole": "red", "sock": "white",
    "cap": "black", "glasses": "cyan", "bib": "on",
}

# 女生体型：腰收窄 1 格（左缘 x14 行 19–21、右缘 x21 行 20）、短裤改短
# （行 28–29 的裤腿还原成皮肤，行 28 中间开腿缝）。
FEMALE_EDITS = {
    (14, 19): '.', (14, 20): '.', (14, 21): '.', (21, 20): '.',
    (13, 28): '2', (14, 28): '2', (15, 28): '2', (16, 28): '2',
    (17, 28): '.', (18, 28): '.',
    (19, 28): '2', (20, 28): '2', (21, 28): '2', (22, 28): '2',
    (15, 29): '2', (16, 29): '2', (19, 29): '2', (20, 29): '2', (21, 29): '2',
}

# 发型：在基础短发上叠「发丝」（只填空白格 / 已有发色格，不盖帽子/皮肤/衣服）。
STYLE_CELLS = {
    "short": {},
    # 高马尾：从帽子/后脑下方甩向左侧的粗发束
    "ponytail": {
        (16, 3): 'h', (16, 4): 'h',
        (15, 5): 'h', (16, 5): 'H',
        (13, 6): 'h', (14, 6): 'h', (15, 6): 'H',
        (12, 7): 'h', (13, 7): 'H', (14, 7): 'h',
        (11, 8): 'H', (12, 8): 'h', (13, 8): 'h',
        (10, 9): 'h', (11, 9): 'H',
        (9, 10): 'h', (10, 10): 'h',
        (8, 11): 'H', (9, 11): 'h',
    },
    # 丸子头：顶后脑一个圆发髻（戴帽时被帽沿挡住下半截，像扎在帽后）
    "bun": {
        (13, 0): 'h', (14, 0): 'H', (15, 0): 'h', (16, 0): 'h',
        (13, 1): 'h', (14, 1): 'h', (15, 1): 'H', (16, 1): 'h',
        (13, 2): 'h', (14, 2): 'h', (15, 2): 'h', (16, 2): 'h',
    },
    # 披肩长发：整片头发从帽后/后脑垂到背中部
    "long": {
        (15, 3): 'h', (16, 3): 'h', (16, 4): 'h',
        (14, 5): 'h', (15, 5): 'H', (16, 5): 'h',
        (13, 6): 'h', (14, 6): 'h', (15, 6): 'H', (16, 6): 'h',
        (11, 7): 'h', (12, 7): 'h', (13, 7): 'h', (14, 7): 'H',
        (15, 7): 'h', (16, 7): 'h',
        (10, 8): 'h', (11, 8): 'h', (12, 8): 'H', (13, 8): 'h',
        (14, 8): 'h', (15, 8): 'h',
        (9, 9): 'h', (10, 9): 'H', (11, 9): 'h',
        (8, 10): 'h', (9, 10): 'h', (10, 10): 'H',
        (8, 11): 'h', (9, 11): 'h',
        (7, 12): 'h',
    },
    # 波波头：齐下巴的圆短发，只到后颈
    "bob": {
        (15, 3): 'h', (16, 3): 'h', (16, 4): 'h',
        (13, 5): 'h', (14, 5): 'H', (15, 5): 'h', (16, 5): 'h',
        (12, 6): 'h', (13, 6): 'h', (14, 6): 'H', (15, 6): 'h',
        (16, 6): 'h',
        (12, 7): 'h', (13, 7): 'h', (14, 7): 'h', (15, 7): 'H',
        (16, 7): 'h',
        (13, 8): 'h', (14, 8): 'h', (15, 8): 'h',
    },
}
_OPT = {key: {c["id"]: c for c in choices} for key, _label, choices in GROUPS}

_B64_CACHE: dict = {}


def clean(spec: dict | None) -> dict:
    """只保留认识的键，值不合法就退回默认值。"""
    out = dict(DEFAULTS)
    if isinstance(spec, dict):
        # 旧版 `shoes` 单预设 → 鞋面/鞋底 分层（袜子默认白）；有显式新键时以新键为准
        if "shoes" in spec and "shoe" not in spec and "sole" not in spec:
            leg = LEGACY_SHOES.get(str(spec.get("shoes") or "").strip())
            if leg:
                out["shoe"], out["sole"] = leg
        for key in DEFAULTS:
            v = str(spec.get(key) or "").strip()
            if v in _OPT.get(key, {}):
                out[key] = v
    return out


def current() -> dict:
    """读当前用户的形象；文件不存在/坏了都回默认值。"""
    try:
        raw = json.loads(Path(PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return dict(DEFAULTS)
    return clean(raw)


def save(spec: dict) -> dict:
    """保存形象（返回 {ok, spec}）。`spec` 可以只带要改的键，其余沿用当前值。"""
    cur = current()
    if isinstance(spec, dict):
        for key in DEFAULTS:
            if key in spec:
                v = str(spec.get(key) or "").strip()
                if v not in _OPT.get(key, {}):
                    return {"ok": False, "error": f"没有这个选项：{key}={v}"}
                cur[key] = v
    try:
        p = Path(PATH)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(cur, ensure_ascii=False), encoding="utf-8")
    except OSError as e:
        return {"ok": False, "error": f"保存失败：{e}"}
    _B64_CACHE.clear()
    return {"ok": True, "spec": cur}


def _palette(spec: dict) -> dict:
    """把选中项摊平成「部位代码 → 颜色」表（鞋面/鞋底/袜子各自独立一层）。"""
    p: dict[str, str] = {}
    for key in ("skin", "hair", "top", "shorts", "shoe", "sole", "sock"):
        opt = _OPT[key][spec[key]]
        for k, v in opt.items():
            if k not in ("id", "name"):
                p[k] = v
    cap = _OPT["cap"][spec["cap"]]
    if spec["cap"] != "none":
        p["cap"] = cap["cap"]
        p["cap_h"] = cap["cap_h"]
    gl = _OPT["glasses"][spec["glasses"]]
    if spec["glasses"] != "off":
        p["gl"] = gl["gl"]
        p["gl_d"] = gl["gl_d"]
        p["gl_h"] = gl["gl_h"]
    bb = _OPT["bib"][spec["bib"]]
    if spec["bib"] != "off":
        p["bib"] = bb["bib"]
        p["txt"] = bb["txt"]
    return p


_CODE_SLOT = {
    "1": "skin_d", "2": "skin", "3": "skin_l",
    "h": "hair", "H": "hair_h",
    "j": "top_d", "k": "top", "l": "top_l",
    "n": "shorts", "N": "shorts_h",
    "b": "shoe_d", "B": "shoe",
    "o": "sole_d", "O": "sole",
    "w": "sock",
    "g": "gl", "q": "gl_d", "G": "gl_h",
    "p": "bib", "P": "txt",
    "c": "cap", "C": "cap_h",
}
_FALLBACK_SLOT = {
    "1": "skin_d", "2": "skin", "3": "skin_l", "h": "hair", "H": "hair_h",
    "j": "top_d", "k": "top", "l": "top_l",
}


def _rgb(hexs: str) -> tuple[int, int, int]:
    h = hexs.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _grid(spec: dict) -> list[list[str]]:
    """按 姿势 / 体型 / 发型 / 帽子 把静态部位图加工成这张图要用的代码表。"""
    pose = spec.get("pose") or "run"
    g = [list(row) for row in POSE_ROWS.get(pose, PARTS_ROWS)]
    if spec["gender"] == "female":
        edits = POSE_FEMALE.get(pose, FEMALE_EDITS)
        for (x, y), code in edits.items():
            g[y][x] = code
    if spec["cap"] == "none":
        for y in range(H):
            row = g[y]
            for x in range(W):
                if row[x] in ("c", "C"):
                    row[x] = "."
    for (x, y), code in STYLE_CELLS.get(spec["style"], {}).items():
        if 0 <= x < W and 0 <= y < H and g[y][x] in (".", "h", "H"):
            g[y][x] = code
    return g


def _pixels(spec: dict) -> list[list]:
    """36×43 → 每格 (r,g,b,255) 或 None。"""
    spec = clean(spec)
    pal = _palette(spec)
    gl_off = spec["glasses"] == "off"
    bib_off = spec["bib"] == "off"
    grid = _grid(spec)
    out: list[list] = []
    for y in range(H):
        row = grid[y]
        line = []
        for x in range(W):
            code = row[x]
            if code == ".":
                line.append(None)
                continue
            if gl_off and (x, y) in GL_OFF:
                code = GL_OFF[(x, y)]
            elif bib_off and (x, y) in BIB_OFF:
                code = BIB_OFF[(x, y)]
            slot = _CODE_SLOT.get(code)
            if slot is None or slot not in pal:
                fb = _FALLBACK_SLOT.get(code)
                if fb is None or fb not in pal:
                    line.append(None)
                    continue
                slot = fb
            r, g, b = _rgb(pal[slot])
            line.append((r, g, b, 255))
        out.append(line)
    return out


def _chunk(tag: bytes, data: bytes) -> bytes:
    return (struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))


def png_bytes(spec: dict | None = None) -> bytes:
    """72×86 透明底真彩 PNG（每格 2×2）。纯 Python，不依赖 PIL。"""
    spec = clean(spec) if spec is not None else current()
    rows = _pixels(spec)
    raw = bytearray()
    for y in range(H):
        line = bytearray([0])
        for x in range(W):
            c = rows[y][x] or (0, 0, 0, 0)
            line += bytes(c) * 2
        raw += line
        raw += line
    ihdr = struct.pack(">IIBBBBB", W * 2, H * 2, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", ihdr)
            + _chunk(b"IDAT", zlib.compress(bytes(raw), 9))
            + _chunk(b"IEND", b""))


def png_b64(spec: dict | None = None) -> str:
    spec = current() if spec is None else clean(spec)
    key = tuple(spec[k] for k in DEFAULTS)
    hit = _B64_CACHE.get(key)
    if hit is None:
        hit = base64.b64encode(png_bytes(spec)).decode()
        if len(_B64_CACHE) > 64:
            _B64_CACHE.clear()
        _B64_CACHE[key] = hit
    return hit


def runner(scale: int = 2, cls: str = "", spec: dict | None = None) -> str:
    """inline data URI 像素跑者；36×43 逻辑网格，放大只改 width/height。"""
    s = max(1, int(scale))
    c = f"yr-run {cls}".strip() if cls else "yr-run"
    return (f'<img class="{c}" alt="" aria-hidden="true" '
            f'width="{W * s}" height="{H * s}" '
            f'style="image-rendering:pixelated" '
            f'src="data:image/png;base64,{png_b64(spec)}">')

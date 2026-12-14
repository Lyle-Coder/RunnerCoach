# -*- coding: utf-8 -*-
"""静态姿态评估 → 薄弱项 → 4 周力量方案。

为什么只做「静态照片」，不做跑姿视频
----------------------------------
issue 里原本写的是三角度跑姿视频。视频要端上模型（包体积、耗电）或上传云端，
两条路都不轻，而且跑姿是动态的，单帧判读反而更不稳。
静态筛查动作（过头深蹲、单腿蹲）本来就是「站着不动让人看」的设计，
拍照不影响判读，闭环能先跑通。

模型能看什么、不能看什么（本模块最需要守住的边界）
------------------------------------------------
能看：对齐关系——膝盖是否落在脚尖内侧、足跟是否离地、躯干是否明显前倾、
      两侧骨盆是否一高一低。这些是几何关系，一张正/侧面照足够。
不能看：关节角度精确值、动态过程、左右差多少度、疼不疼。
所以输出只有四档 ok / mild / clear / unclear，**从不给度数**；
疼痛（FMS 的 0 分）永远由人勾选，不由模型判——模型看不到疼。

一条照片只评一个动作、一个拍摄角度。多动作混在一张里，模型会给「平均印象」，
那是最没有用的东西。
"""
from __future__ import annotations

import json
import re
from typing import Any

from . import i18n as I18N

# ---- 可评估的动作 -----------------------------------------------------------
# 选动作的标准：有公开的观察点判据（FMS 七项 / NASM-CES 过顶深蹲），
# 且都是跑者薄弱项的直接投影。每张照片只评一个动作、一个角度。
# `group` 只用于页面分组，不参与判读；`brief` 是卡片上那一行（别写长）。
MOVES: dict[str, dict] = {
    "ohs_front": {
        "name": "过头深蹲 · 正面",
        "group": "lower",
        "brief": "蹲到大腿水平，看膝盖有没有往里塌",
        "how": "双脚与肩同宽，脚尖朝前，双手举过头顶；蹲到大腿接近水平，停 2 秒。",
        "shot": "手机放膝盖高度、正前方 2–3 米，全身入镜；穿短裤或紧身裤，别穿宽腿裤。",
        "checks": ["knee_valgus", "arch_collapse", "heel_lift", "pelvis_level"],
    },
    "ohs_side": {
        "name": "过头深蹲 · 侧面",
        "group": "lower",
        "brief": "看躯干前倾、蹲的深度、腰有没有塌",
        "how": "同上，但侧对镜头做一次，蹲到最低停 2 秒。",
        "shot": "手机放膝盖高度、正侧方 2–3 米，拍到整个人（含头顶和脚）。",
        "checks": ["torso_lean", "depth", "heel_lift", "lumbar_arch"],
    },
    # 单腿蹲拆成左右两条：一张照片只能判一条支撑腿，合成一条却写
    # 「左右各拍一张」会让用户以为能传多张（2026-11-12 用户反馈）。
    "sls_left": {
        "name": "单腿蹲 · 左腿支撑",
        "group": "lower",
        "brief": "抬右腿慢慢下蹲，看骨盆和膝盖",
        "how": "双手前平举，抬起右腿伸直；左腿慢慢蹲到大腿接近水平，停 1 秒再站起。",
        "shot": "正前方 2–3 米，膝盖高度；这一张只拍左腿支撑那一次。",
        "checks": ["knee_valgus", "pelvis_drop", "trunk_lateral", "heel_lift"],
    },
    "sls_right": {
        "name": "单腿蹲 · 右腿支撑",
        "group": "lower",
        "brief": "抬左腿慢慢下蹲，看骨盆和膝盖",
        "how": "双手前平举，抬起左腿伸直；右腿慢慢蹲到大腿接近水平，停 1 秒再站起。",
        "shot": "正前方 2–3 米，膝盖高度；这一张只拍右腿支撑那一次。",
        "checks": ["knee_valgus", "pelvis_drop", "trunk_lateral", "heel_lift"],
    },
    "inline_lunge": {
        "name": "直线弓步 · 侧面",
        "group": "lower",
        "brief": "前后脚踩一条线，下沉时看躯干有没有歪",
        "how": "前后脚踩在一条直线上（像走钢丝），下蹲到后膝接近地面再站起。",
        "shot": "正侧方 2–3 米，膝盖高度；前后脚都要在画面里。",
        "checks": ["trunk_lateral", "torso_lean", "knee_valgus"],
    },
    "hurdle_left": {
        "name": "跨栏步 · 左腿支撑",
        "group": "lower",
        "brief": "左腿站稳，抬右腿跨过膝盖高的栏",
        "how": "左腿支撑站直，抬右腿屈髋屈膝跨过膝盖高度的栏（或一根绳），再慢慢放下。",
        "shot": "正前方 2–3 米，膝盖高度；支撑脚和抬起的膝盖都要拍到。",
        "checks": ["pelvis_drop", "trunk_lateral", "knee_valgus"],
    },
    "hurdle_right": {
        "name": "跨栏步 · 右腿支撑",
        "group": "lower",
        "brief": "右腿站稳，抬左腿跨过膝盖高的栏",
        "how": "右腿支撑站直，抬左腿屈髋屈膝跨过膝盖高度的栏（或一根绳），再慢慢放下。",
        "shot": "正前方 2–3 米，膝盖高度；支撑脚和抬起的膝盖都要拍到。",
        "checks": ["pelvis_drop", "trunk_lateral", "knee_valgus"],
    },
    "calf_left": {
        "name": "单腿提踵 · 左腿",
        "group": "ankle",
        "brief": "单脚站到最高，看脚跟正不正",
        "how": "左脚单脚站立，慢慢提到最高，停 1 秒再数 3 秒落下；可轻扶墙保持平衡。",
        "shot": "正后方 2 米、小腿高度，跟腱和脚跟要清楚；别穿长裤。",
        "checks": ["ankle_track", "arch_collapse", "stability"],
    },
    "calf_right": {
        "name": "单腿提踵 · 右腿",
        "group": "ankle",
        "brief": "单脚站到最高，看脚跟正不正",
        "how": "右脚单脚站立，慢慢提到最高，停 1 秒再数 3 秒落下；可轻扶墙保持平衡。",
        "shot": "正后方 2 米、小腿高度，跟腱和脚跟要清楚；别穿长裤。",
        "checks": ["ankle_track", "arch_collapse", "stability"],
    },
    "plank": {
        "name": "平板支撑 · 侧面",
        "group": "core",
        "brief": "撑住 30 秒，看腰有没有塌",
        "how": "肘撑地，身体撑成一条线，保持 30 秒；正常呼吸，别憋气。",
        "shot": "正侧方 2 米、与身体同高；肩到脚要全在画面里。",
        "checks": ["hip_sag", "lumbar_arch", "scapula"],
    },
    "wall_angel": {
        "name": "靠墙滑臂 · 侧面",
        "group": "upper",
        "brief": "背贴墙上滑手臂，看腰会不会代偿",
        "how": "后脑、上背、臀贴墙站好，手臂贴墙上滑到最高再回来；腰不要离开墙。",
        "shot": "正侧方 2 米，与胸同高；手臂举到最高那一下拍下来。",
        "checks": ["thoracic_ext", "rib_flare", "lumbar_arch"],
    },
    "aslr_left": {
        "name": "直腿上抬 · 左腿",
        "group": "posterior",
        "brief": "躺着直腿抬高，看能到哪、腰离不离地",
        "how": "仰卧，双腿伸直；左腿保持直膝慢慢抬到最高，右腿始终贴地。",
        "shot": "正侧方 2 米、地面高度；抬起的脚和另一条腿都要拍到。",
        "checks": ["knee_bend", "pelvis_lift", "low_back_lift"],
    },
    "aslr_right": {
        "name": "直腿上抬 · 右腿",
        "group": "posterior",
        "brief": "躺着直腿抬高，看能到哪、腰离不离地",
        "how": "仰卧，双腿伸直；右腿保持直膝慢慢抬到最高，左腿始终贴地。",
        "shot": "正侧方 2 米、地面高度；抬起的脚和另一条腿都要拍到。",
        "checks": ["knee_bend", "pelvis_lift", "low_back_lift"],
    },
}

# 页面分组顺序。放在这里而不是页面里：新增动作只改这一份，前端自动归位。
GROUPS = [
    {"id": "lower", "label": "下肢对齐"},
    {"id": "ankle", "label": "足踝"},
    {"id": "core", "label": "核心"},
    {"id": "upper", "label": "肩背"},
    {"id": "posterior", "label": "后链"},
]

# ---- 观察点 ----------------------------------------------------------------
# `see` 是「看什么」（给用户复核，也给模型定位）；`levels` 是三档判据，
# 会原样进提示词。第一版只有 see，模型只能自己发挥——同一张照片两次判读
# 一轻一重，多半就是这里没有标尺（2026-11-24 反馈「识别有问题」）。
#
# 三档的写法要求：ok/mild/clear 都必须是一句能在照片上核对的话，
# 而且 mild 与 clear 的差别是「要不要仔细看」，不是程度形容词。
CHECKS: dict[str, dict] = {
    "knee_valgus": {
        "label": "膝内扣",
        "see": "膝盖中心与同侧第二脚趾的连线（膝往中间塌）",
        "levels": {"ok": "膝盖在脚尖外侧或正上方",
                   "mild": "膝盖略向内，但仍在脚尖以内",
                   "clear": "膝盖明显越过脚的内侧边"},
        "weak": "hip_abduct",
    },
    "arch_collapse": {
        "label": "足弓塌陷",
        "see": "内侧足弓离地的高度、脚踝是否向内倒",
        "levels": {"ok": "内侧足弓离地、脚踝直立",
                   "mild": "足弓略低但脚踝还正",
                   "clear": "足弓贴平、脚踝明显内倒"},
        "weak": "ankle_rom",
    },
    "heel_lift": {
        "label": "足跟离地",
        "see": "足跟与地面之间有没有缝",
        "levels": {"ok": "全程足跟贴地",
                   "mild": "最低点足跟刚离开一点",
                   "clear": "明显抬起，靠前掌撑"},
        "weak": "ankle_rom",
    },
    "pelvis_level": {
        "label": "骨盆不平",
        "see": "两侧裤腰 / 髂前上棘是否等高",
        "levels": {"ok": "两侧腰带线水平",
                   "mild": "略有一高一低，需要细看",
                   "clear": "一眼看出明显倾斜"},
        "weak": "hip_abduct",
    },
    "torso_lean": {
        "label": "躯干过度前倾",
        "see": "躯干与小腿是否大致平行",
        "levels": {"ok": "躯干与小腿接近平行",
                   "mild": "上身略多前倾，胸口还在膝前上方",
                   "clear": "上身快趴到大腿上"},
        "weak": "eccentric",
    },
    "depth": {
        "label": "蹲不到深度",
        "see": "髋褶（大腿根）与膝盖的高度关系",
        "levels": {"ok": "大腿到水平或更低",
                   "mild": "略高于水平线",
                   "clear": "只蹲到半程"},
        "weak": "ankle_rom",
    },
    "lumbar_arch": {
        "label": "腰椎过度前凸",
        "see": "下背的弧度、肋骨是否外翻",
        "levels": {"ok": "下背是自然弧度",
                   "mild": "腰略塌、肋骨略外翻",
                   "clear": "腰塌成明显弧线"},
        "weak": "core_anti",
    },
    "pelvis_drop": {
        "label": "骨盆侧倾",
        "see": "抬起那侧的骨盆有没有往下掉",
        "levels": {"ok": "两侧骨盆同高",
                   "mild": "非支撑侧略低一点",
                   "clear": "非支撑侧明显掉下去"},
        "weak": "hip_abduct",
    },
    "trunk_lateral": {
        "label": "躯干侧倾",
        "see": "肩线与髋线是否竖直、身体有没有倒向一侧",
        "levels": {"ok": "躯干竖直",
                   "mild": "略偏向一侧",
                   "clear": "明显倒向支撑腿一侧"},
        "weak": "core_anti",
    },
    "hip_sag": {
        "label": "髋部下沉",
        "see": "肩—髋—踝是否成一条直线",
        "levels": {"ok": "三点成一条线",
                   "mild": "髋略低于这条线",
                   "clear": "腰明显塌下去"},
        "weak": "core_anti",
    },
    "scapula": {
        "label": "肩胛塌陷",
        "see": "上背两肩之间是否凹下去",
        "levels": {"ok": "上背平",
                   "mild": "肩胛略向外突",
                   "clear": "上背明显塌在两手之间"},
        "weak": "thoracic",
    },
    "thoracic_ext": {
        "label": "胸椎伸展不足",
        "see": "手臂上滑时能否贴墙、腰是否代偿",
        "levels": {"ok": "手臂上滑时腰不离开墙",
                   "mild": "上滑到高处腰略离墙",
                   "clear": "手臂抬不到水平就得塌腰"},
        "weak": "thoracic",
    },
    "rib_flare": {
        "label": "肋骨外翻",
        "see": "胸廓下缘是否向前翘起、离墙",
        "levels": {"ok": "肋骨不外翻",
                   "mild": "略外翻",
                   "clear": "明显外翻、下背离墙"},
        "weak": "core_anti",
    },
    "ankle_track": {
        "label": "脚跟内外翻",
        "see": "跟腱与小腿的连线是否垂直",
        "levels": {"ok": "跟腱垂直向上",
                   "mild": "跟腱略向内或向外偏",
                   "clear": "明显内外翻，脚踝歪"},
        "weak": "ankle_rom",
    },
    "stability": {
        "label": "支撑不稳",
        "see": "身体晃动、脚趾抓地、是否需要扶墙",
        "levels": {"ok": "整个过程稳定",
                   "mild": "轻微晃动但能完成",
                   "clear": "明显晃、抓脚趾或扶墙才能完成"},
        "weak": "single_leg",
    },
    "knee_bend": {
        "label": "抬腿膝屈",
        "see": "抬起那条腿的膝盖是否伸直",
        "levels": {"ok": "膝盖伸直",
                   "mild": "膝盖略弯",
                   "clear": "明显屈膝才能抬到这个高度"},
        "weak": "posterior",
    },
    "pelvis_lift": {
        "label": "对侧腿离地",
        "see": "贴地那条腿的脚跟 / 膝窝是否离开地面",
        "levels": {"ok": "对侧腿始终贴地",
                   "mild": "对侧腿略微抬起",
                   "clear": "对侧腿明显抬起或屈膝"},
        "weak": "posterior",
    },
    "low_back_lift": {
        "label": "腰背离地",
        "see": "下背与地面之间的空隙是否变大",
        "levels": {"ok": "下背贴近地面",
                   "mild": "空隙略变大",
                   "clear": "腰明显拱起离地"},
        "weak": "posterior",
    },
}

STATES = {
    "ok": "正常",
    "mild": "轻度",
    "clear": "明显",
    "unclear": "看不清",
}

# ---- 薄弱项 → 训练方向 ------------------------------------------------------
# 动作全部取自 workout.POWER 那套动作池，保证「评估出来的弱项」和
# 「课表里练的东西」是同一批动作，不会出现评估说练 A、课表练 B。
WEAK: dict[str, dict] = {
    "hip_abduct": {
        "label": "髋外展 / 骨盆控制",
        "why": "臀中肌撑不住，膝盖就会往里塌，跑步时落地缓冲全压在膝内侧。",
        "moves": [
            ("弹力带侧向走", 3, "12 步/侧", "臀中肌发力，膝盖别内扣"),
            ("保加利亚分腿蹲", 3, "10 次/侧", "后脚垫高，前膝对准第二脚趾"),
            ("单腿硬拉", 3, "10 次/侧", "慢下快起，骨盆保持水平"),
        ],
    },
    "ankle_rom": {
        "label": "踝背屈活动度",
        "why": "踝背屈不够，蹲到底只能靠足跟离地或膝内扣代偿，下坡和落地都吃亏。",
        "moves": [
            ("提踵", 3, "15 次", "数 4 秒慢慢落下，顶端停 1 秒"),
            ("靠墙踝背屈推", 3, "10 次/侧", "膝盖压过脚尖，足跟不离地"),
            ("台阶落跟", 3, "12 次/侧", "前掌踩台阶，脚跟慢慢下沉"),
        ],
    },
    "single_leg": {
        "label": "单腿稳定性",
        "why": "单腿站不稳，每一步落地都在微调，长距离后段最先崩的就是这个。",
        "moves": [
            ("单脚站", 3, "45 秒/侧", "闭眼更难，脚趾别抓地"),
            ("台阶上步", 3, "10 次/侧", "全脚踩实，不借反弹"),
            ("单腿硬拉", 3, "10 次/侧", "支撑腿微屈，骨盆不转"),
        ],
    },
    "core_anti": {
        "label": "核心抗旋",
        "why": "核心抗不住旋，上下坡时骨盆会跟着腿转，力量传到地面就散了。",
        "moves": [
            ("死虫", 3, "10 次/侧", "腰贴地，对侧手脚同时伸"),
            ("鸟狗", 3, "10 次/侧", "骨盆不转，伸到最远停 1 秒"),
            ("侧平板", 3, "30 秒/侧", "髋别往下掉"),
        ],
    },
    "eccentric": {
        "label": "离心力量",
        "why": "下坡靠的是股四头离心刹车，离心不够就是「上坡还行、下坡腿软」。",
        "moves": [
            ("离心下蹲", 3, "8 次", "数 4 秒下，到底立刻起"),
            ("保加利亚分腿蹲", 3, "10 次/侧", "慢下，前膝别内扣"),
            ("台阶上步", 3, "10 次/侧", "下去那一下控制住"),
        ],
    },
    "thoracic": {
        "label": "胸椎活动度",
        "why": "胸椎伸展不开，手臂上举就得靠塌腰代偿；摆臂和呼吸都会跟着变浅。",
        # 活动度矫正不进课表动作池：`workout.POWER` 只放力量动作（要能被手表
        # 按组计数），胸椎伸展是牵伸/激活，硬塞进去会让手表显示成「开始」。
        # 所以这一项单独标注，selftest 只对力量类弱项要求「和课表同一批动作」。
        "outside_pool": True,
        "moves": [
            ("泡沫轴胸椎伸展", 3, "8 次", "滚轴垫在上背，向后展开，别塌腰"),
            ("靠墙滑臂", 3, "10 次", "腰贴墙，手臂只到不代偿的高度"),
            ("弹力带面拉", 3, "12 次", "拉到眼睛高度，肩胛往后下方收"),
        ],
    },
    "posterior": {
        "label": "后链柔韧与髋分离",
        "why": "后链紧会限制步幅，直腿上抬不够的人，跑起来骨盆会被拽着后倾。",
        "moves": [
            ("罗马尼亚硬拉", 3, "10 次", "髋往后推，背保持平，别蹲成硬拉"),
            ("单腿硬拉", 3, "10 次/侧", "支撑腿微屈，骨盆不转"),
            ("站姿体前屈", 3, "30 秒", "膝微屈，从髋折，不追求摸地"),
        ],
    },
}

# 4 周周期：第 4 周减量并复测，避免「练满四周直接加量」把疲劳堆上去
WEEKS = [
    {"wk": 1, "note": "适应：动作做对优先于重量", "sets": 3, "reps": "8"},
    {"wk": 2, "note": "加量：次数上去，节奏不变", "sets": 3, "reps": "10–12"},
    {"wk": 3, "note": "加强：组数加一组，最后两组接近力竭", "sets": 4, "reps": "8"},
    {"wk": 4, "note": "减量 + 复测：同一套动作重拍对比", "sets": 2, "reps": "8"},
]

SYSTEM = """你是跑步力量教练，正在看一张「静态动作筛查」照片。任务是找代偿，不是夸人。

## 先定位，再判断
先在画面里找到这些锚点：脚趾/足跟、膝盖（髌骨中心）、髋（裤腰两侧）、肩、后脑。
某个部位看不清、被衣服或画面边缘挡住，就说明这个观察点判不了，直接给 unclear。

## 只有四档
ok（正常）/ mild（有趋势，要细看才确认）/ clear（一眼看得出）/ unclear（看不清）。
用户消息里每个观察点都给了这三档的具体判据，**以那份判据为准**，不要自己另立标准，
也不要凭印象给「中等」「偏重」这类词。看不清一律 unclear，绝不猜。

## 铁律
1. 只判几何对齐关系：不猜哪块肌肉、不给角度、不给度数、不诊断疾病、不判疼痛。
2. evidence 只写你在这张照片里真的看到的画面，20 字以内，不要复述概念。
3. 照片模糊、遮挡、角度不对、衣服太宽，都是 shot_quality 不好的正当理由。
4. 只输出 JSON：不要 markdown 围栏、不要解释、不要前后加话。

## 输出（字段顺序照抄，不要加别的字段）
{"observed": "一句话：锚点是否齐全、人朝哪边",
 "checks": {"<观察点id>": {"state": "ok|mild|clear|unclear", "evidence": "20 字以内"}},
 "shot_quality": "good|usable|bad",
 "note": "shot_quality 不是 good 时说明哪里影响判读"}

## 示例（换成「单腿提踵」时的合格输出，只示范格式与粒度）
{"observed": "正后方全身入镜，两侧脚踝与脚跟都清楚",
 "checks": {"ankle_track": {"state": "mild", "evidence": "跟腱略向内偏约一指宽"},
            "arch_collapse": {"state": "ok", "evidence": "内侧足弓离地"},
            "stability": {"state": "clear", "evidence": "第 3 次明显左右晃，扶了墙"}},
 "shot_quality": "good", "note": ""}

示例里的动作和结论只是示范，**不要照抄**：这一次只判用户消息里列出的动作与观察点。"""


def _clean_json(text: str) -> dict:
    """模型偶尔会套 ```json 围栏或前后加话，这里只取第一个 JSON 对象。

    输出被 max_tokens 截断时（实测 900 tokens 就够呛），`raw_decode` 会抛
    「Unterminated string」——整页报错太亏，前面判完的观察点是有效信息。
    所以先正常解析，失败就按括号栈补齐再试一次。
    """
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.M)
    i = t.find("{")
    if i < 0:
        raise ValueError("模型没有返回 JSON，换一张再试")
    body = t[i:]
    try:
        obj, _ = json.JSONDecoder().raw_decode(body)
    except json.JSONDecodeError:
        obj = _repair_truncated(body)
        if obj is None:
            raise ValueError(
                "模型返回的 JSON 不完整（输出被截断）。换一张小一点的照片再试，"
                "或在设置里换一个支持图片输入的模型") from None
    if not isinstance(obj, dict):
        raise ValueError("模型返回的不是对象")
    return obj


def _repair_truncated(t: str) -> dict | None:
    """把被截断的 JSON 补齐：闭合未结束的字符串，再按栈补括号。

    只在 `_clean_json` 的异常路径里用。补出来的 evidence 可能少半句，
    但 state 通常是完整的；normalize 会丢掉不合法的值，不会把半句话写进方案。
    """
    depth: list[str] = []
    in_str = esc = False
    end = 0
    for i, ch in enumerate(t):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            end = i + 1
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            depth.append(ch)
        elif ch in "}]":
            if depth:
                depth.pop()
        end = i + 1
    fixed = t[:end] + ('"' if in_str else "")
    for op in reversed(depth):
        fixed += "}" if op == "{" else "]"
    try:
        obj = json.loads(fixed)
    except Exception:
        return None
    return obj if isinstance(obj, dict) else None


def _state_of(v) -> str:
    """把模型可能写出来的各种说法折成四档；认不出就 unclear。"""
    s = str(v or "").strip().lower().strip("*- 　")
    alias = {"normal": "ok", "good": "ok", "none": "ok", "fine": "ok",
             "正常": "ok", "良好": "ok", "无": "ok",
             "slight": "mild", "moderate": "mild", "minor": "mild",
             "轻": "mild", "轻度": "mild", "轻微": "mild", "偏": "mild",
             "明显": "clear", "严重": "clear", "severe": "clear", "bad": "clear",
             "unclear": "unclear", "unknown": "unclear", "n/a": "unclear",
             "na": "unclear", "看不清": "unclear", "无法判断": "unclear",
             "无法看清": "unclear", "不确定": "unclear", "?": "unclear"}
    if s in STATES:
        return s
    return alias.get(s, "unclear")


def normalize(raw: dict, move_id: str) -> dict:
    """把模型输出收敛到「这个动作允许的观察点 + 四个状态」。

    模型很爱自由发挥：多编几个观察点、用「中等」「偏重」这种词。
    一律丢弃或折算，宁可少判也不把噪声写进方案。
    """
    move = MOVES.get(move_id)
    if not move:
        raise ValueError(f"未知动作：{move_id}")
    allowed = set(move["checks"])
    got = raw.get("checks") if isinstance(raw.get("checks"), dict) else {}
    out: dict[str, dict] = {}
    for cid in move["checks"]:
        it = got.get(cid)
        if not isinstance(it, dict):
            out[cid] = {"state": "unclear", "evidence": "模型没提这一项"}
            continue
        out[cid] = {"state": _state_of(it.get("state")),
                    "evidence": str(it.get("evidence") or "")[:60]}
    quality = str(raw.get("shot_quality") or "usable").strip().lower()
    if quality not in ("good", "usable", "bad"):
        quality = "usable"
    judged = sum(1 for v in out.values() if v["state"] != "unclear")
    return {"move": move_id, "name": move["name"], "checks": out,
            "shot_quality": quality, "note": str(raw.get("note") or "")[:200],
            "observed": str(raw.get("observed") or "")[:120],
            # coverage：这一张实际判出来几项。页面据此说「这张只看清了 1/4」，
            # 比把 unclear 混在结论里诚实。
            "coverage": f"{judged}/{len(move['checks'])}",
            "extra_ignored": sorted(set(got) - allowed)}


# ---- 文本兜底 --------------------------------------------------------------
# 为什么需要这一层：一次请求里模型要「看图 + 组织 JSON」，上游偶发只回半截、
# 或者干脆回一段中文说明（「照片里能看到…」）。实测这类失败占了一多半，
# 而它们的**信息往往就在文本里**——只是不是 JSON。再把「看不清」当成结果
# 返回给用户，等于把上游的格式问题变成「模型瞎了」。
_STATE_WORDS = ("ok|mild|clear|unclear|normal|good|none|slight|moderate|"
                 "minor|severe|bad|unknown|n/a|正常|良好|轻度|轻微|明显|严重|"
                 "看不清|无法判断|不确定")
_LINE = re.compile(
    r"(?P<id>[a-z_]{4,20})\s*[=:：]\s*[*`\"']?(?P<state>" + _STATE_WORDS + ")",
    re.I)


def _parse_lines(text: str, move_id: str) -> dict | None:
    """从任意文本里抠 `观察点=状态`，返回 normalize 能吃的形状。

    宽松到「模型在回答里顺口提了一句 `knee_valgus: mild`」也能用。抠不到
    任何一项就返回 None（交给上层失败），绝不拿空结果冒充判读。
    """
    move = MOVES.get(move_id)
    if not move:
        return None
    allowed = set(move["checks"])
    found: dict[str, dict] = {}
    # 中文标签也要认：模型很爱答「膝内扣：明显」，只认 id 的话这一句就白费了。
    labels = {CHECKS[c]["label"]: c for c in allowed}
    cn = re.compile("(?P<label>" + "|".join(map(re.escape, sorted(labels)))
                    + r")\s*[=:：]?\s*(?:是|为|偏)?\s*(?P<state>"
                    + _STATE_WORDS + ")", re.I)
    for line in (text or "").splitlines():
        for m in _LINE.finditer(line):
            cid = m.group("id").lower()
            if cid not in allowed or cid in found:
                continue
            tail = line[m.end():].strip(" 　|·-—:：,，")
            found[cid] = {"state": m.group("state"),
                          "evidence": tail[:60] if tail else "模型未给依据"}
        for m in cn.finditer(line):
            cid = labels[m.group("label")]
            if cid in found:
                continue
            tail = line[m.end():].strip(" 　|·-—:：,，")
            found[cid] = {"state": m.group("state"),
                          "evidence": tail[:60] if tail else "模型未给依据"}
    if not found:
        return None
    return {"checks": found, "shot_quality": "usable",
            "observed": "", "note": ""}


def moves_payload() -> list[dict]:
    """动作清单（含分组与观察点）：页面只渲染，不抄任何判据。"""
    return [{"id": mid, "name": m["name"], "group": m["group"],
             "brief": m["brief"], "how": m["how"], "shot": m["shot"],
             "checks": [{"id": c, "label": CHECKS[c]["label"],
                         "see": CHECKS[c]["see"],
                         "levels": CHECKS[c]["levels"]} for c in m["checks"]]}
            for mid, m in MOVES.items()]


def _ask_text(move: dict, note: str) -> str:
    """给模型的这一张的判据表。三档原样进去，模型才有标尺。"""
    lines = []
    for cid in move["checks"]:
        c = CHECKS[cid]
        lv = c["levels"]
        lines.append(f"- {cid}（{c['label']}）\n"
                     f"  看什么：{c['see']}\n"
                     f"  ok={lv['ok']}；mild={lv['mild']}；clear={lv['clear']}")
    ask = (f"动作：{move['name']}\n标准做法：{move['how']}\n拍摄角度：{move['shot']}\n\n"
           f"逐个判断这些观察点（id 必须原样使用）：\n" + "\n".join(lines))
    if note.strip():
        ask += f"\n\n用户补充（只作背景，不要据此下结论）：{note.strip()[:200]}"
    ask += "\n\n只输出系统提示里那个 JSON，不要解释。"
    return ask


def assess(image_b64: str, move_id: str, note: str = "",
           mime: str = "image/jpeg") -> dict:
    """一张照片 + 一个动作 → 结构化判读。失败抛 llm.LLMError / ValueError。

    `note` 只用来补「照片看不出的东西」（「今天右膝有点胀」），
    **不要**写结论——那会把答案喂给模型。

    三次尝试，逐次放宽（2026-11-24 反馈「老是没有结果返回」就是硬要 JSON）：
    1. json_mode + 完整判据：最理想，结构最稳。
    2. 同样的提示但不要 json_mode：有的服务在多模态 + json_object 一起用时
       会返回空内容或半截。
    3. 退回「一行一项」的最短提示（不带 evidence）：只要状态，
       解析靠 `_parse_lines`——比让模型在几秒内组织好嵌套 JSON 容易得多。
    任何一次拿到至少一项有效判断就返回，`via` 记录是哪一层成功的。
    """
    from . import llm

    move = MOVES.get(move_id)
    if not move:
        raise ValueError(f"未知动作：{move_id}")
    if not image_b64:
        raise ValueError("没有照片")
    ask = _ask_text(move, note)
    img = {"type": "image_url", "image_url": {
        "url": f"data:{mime or 'image/jpeg'};base64,{image_b64}"}}

    def _one(text: str) -> dict | None:
        try:
            return normalize(_clean_json(text), move_id)
        except ValueError:
            pass
        raw = _parse_lines(text, move_id)
        if raw:
            return normalize(raw, move_id)
        return None

    last_err = "未知"
    plan = [(True, ask, 900), (False, ask, 900)]
    for attempt, (json_mode, text, cap) in enumerate(plan):
        _sys = SYSTEM
        if I18N.is_en():
            _sys += ("\n\nLanguage: write evidence/note/plan text in English. "
                     "Keep the JSON keys and the four levels unchanged.")
        r = llm.chat([{"role": "system", "content": _sys},
                      {"role": "user", "content": [
                          {"type": "text", "text": text}, img]}],
                     temperature=0.2, max_tokens=cap, json_mode=json_mode)
        body = (r.get("text") or "").strip()
        if not body:
            last_err = "模型返回了空内容"
            continue
        got = _one(body)
        if got:
            got["via"] = "json" if attempt == 0 else "text"
            got["attempts"] = attempt + 1
            if got["coverage"] != "0/" + str(len(move["checks"])):
                return got
            last_err = "模型把所有观察点都判成「看不清」"
        else:
            last_err = "模型没有按格式回答"

    # 第三层：只要状态的一行式。提示最短，失败率最低。
    ids = "、".join(move["checks"])
    short = (f"这张照片是「{move['name']}」。只回答下面这些观察点的状态，"
             f"每行一项，格式 `id=状态`：\n{ids}\n"
             "状态只能是 ok / mild / clear / unclear。看不清就写 unclear，不要解释。")
    r = llm.chat([{"role": "system", "content": "你只输出一行一项的状态，不要别的内容。"},
                  {"role": "user", "content": [
                      {"type": "text", "text": short}, img]}],
                 temperature=0, max_tokens=220, json_mode=False)
    body = (r.get("text") or "").strip()
    raw = _parse_lines(body, move_id) if body else None
    if raw:
        got = normalize(raw, move_id)
        got["via"] = "states"
        got["attempts"] = 3
        got["note"] = "这张只拿回了状态，没有判读依据"
        return got
    raise ValueError(
        f"模型连着三次都没给出可用结果（{last_err}）。可以试试："
        "① 换一张更小、更清楚的照片；② 在设置里换一个支持图片输入的模型"
        "（deepseek-v4.1-flash / mimo-v2.5 / kimi-k3）；"
        "③ 隔几分钟再试，上游偶发时会这样。")


def brief(result: dict) -> tuple[str, str]:
    """一张判读压成一句话 + 一个色档（ok/mild/clear/unclear）。

    旧页摘要、历史列表、SPA 都用这一份——三处各写一遍的话，同一张照片
    在这三个地方会说三种话（2026-11-12 已经因为「多张互相覆盖」踩过一次）。
    """
    checks = result.get("checks") or {}
    bad = [(c, it) for c, it in checks.items()
           if it.get("state") in ("mild", "clear")]
    un = [c for c, it in checks.items() if it.get("state") == "unclear"]
    if bad:
        txt = "、".join(f'{CHECKS[c]["label"]}{STATES[it["state"]]}'
                        for c, it in bad if c in CHECKS)
        lvl = "clear" if any(it["state"] == "clear" for _, it in bad) else "mild"
        return txt or "未发现明显代偿", lvl
    if un:
        return "看不清：" + "、".join(CHECKS[c]["label"] for c in un if c in CHECKS), \
            "unclear"
    return "未发现明显代偿", "ok"


def weak_points(result: dict) -> list[str]:
    """判读结果 → 薄弱项（去重、保持出现顺序）。

    只有 mild / clear 才算「弱」：mild 说明有代偿趋势，值得练；
    unclear 一律不算——把「看不清」当弱项，会让方案凭空调量。
    """
    seen: list[str] = []
    for cid, it in (result.get("checks") or {}).items():
        if it.get("state") not in ("mild", "clear"):
            continue
        w = (CHECKS.get(cid) or {}).get("weak")
        if w and w not in seen:
            seen.append(w)
    return seen


SCORE = {"ok": 0, "mild": 1, "clear": 2}


def trend(history: list[dict]) -> list[dict]:
    """判读历史 → 每个薄弱项的时间序列，给「4 周复测」看变化用。

    计分：ok=0 / mild=1 / clear=2，unclear 跳过（没看清不能当 0 分）。
    同一个弱项由多个观察点指向时取**当次最大值**——两个角度都说有问题，
    说明这块更硬，不该被平均稀释掉。

    `history` 是 posturestore 的记录（新→旧），这里翻成老→新，方便画折线。
    """
    seq: dict[str, list[dict]] = {}
    for h in reversed(history or []):
        res = h.get("result") or {}
        day = (h.get("at") or "")[:10]
        best: dict[str, tuple[int, str]] = {}
        for cid, it in (res.get("checks") or {}).items():
            v = SCORE.get(it.get("state"))
            if v is None:
                continue
            w = (CHECKS.get(cid) or {}).get("weak")
            if not w:
                continue
            if w not in best or v > best[w][0]:
                best[w] = (v, cid)
        for w, (v, cid) in best.items():
            seq.setdefault(w, []).append({"at": day, "score": v, "check": cid})
    out = [{"id": w, "label": WEAK[w]["label"], "points": pts}
           for w, pts in seq.items() if w in WEAK]
    # 问题最重的排前面；同分按名字，保证两次渲染顺序一致
    out.sort(key=lambda x: (-max(p["score"] for p in x["points"]), x["label"]))
    return out


def plan(results: list[dict], *, per_session: int = 5) -> dict:
    """多张判读 → 一份 4 周方案。

    动作按「触发它的观察点数量」排序：两个动作都指向同一个弱项时，
    说明这个弱项更硬，排前面。没有弱项时不硬凑，直接说「暂不需要专项」。
    """
    hit: dict[str, list[str]] = {}
    for r in results or []:
        for cid, it in (r.get("checks") or {}).items():
            if it.get("state") not in ("mild", "clear"):
                continue
            w = (CHECKS.get(cid) or {}).get("weak")
            if not w:
                continue
            tag = f"{r.get('name', '')} · {CHECKS[cid]['label']}"
            hit.setdefault(w, [])
            if tag not in hit[w]:
                hit[w].append(tag)
    order = sorted(hit, key=lambda k: (-len(hit[k]), list(WEAK).index(k)))
    moves: list[dict] = []
    used: set[str] = set()
    for w in order:
        for name, sets, reps, cue in WEAK[w]["moves"]:
            if name in used or len(moves) >= per_session:
                continue
            used.add(name)
            # 依据只写观察点名（「膝内扣」而不是「单腿蹲 · 正面 · 膝内扣」）：
            # 动作名在卡片标题里已经有了，重复一遍会把「为什么」撑成两行
            short = [x.split(" · ")[-1] for x in hit[w][:2]]
            moves.append({"name": name, "sets": sets, "reps": reps, "cue": cue,
                          "why": f"补{WEAK[w]['label']}：" + "、".join(short)})
    unclear_n = sum(1 for r in results or [] for it in (r.get("checks") or {}).values()
                    if it.get("state") == "unclear")
    bad = [r.get("name") for r in results or [] if r.get("shot_quality") == "bad"]
    return {
        "weak": [{"id": w, "label": WEAK[w]["label"], "why": WEAK[w]["why"],
                  "from": hit[w]} for w in order],
        "moves": moves,
        "weeks": [dict(x) for x in WEEKS],
        "unclear": unclear_n,
        "resheet": bad,
        "empty": not moves,
    }


def text_report(res: dict) -> str:
    """一句话版，给 AI 教练上下文和 CLI 用。"""
    p = plan(res.get("results") or [])
    if p["empty"]:
        return "姿态筛查：没发现需要专项补的弱项"
    labs = "、".join(w["label"] for w in p["weak"])
    return f"姿态筛查：{labs}（{len(p['moves'])} 个动作 / 4 周）"


# ---- 命令行 ----------------------------------------------------------------
def _list_text() -> str:
    out = ["可评估的动作（一张照片只评一个动作、一个角度）", ""]
    for mid, m in MOVES.items():
        out.append(f"{mid}　{m['name']}")
        out.append(f"  怎么做：{m['how']}")
        out.append(f"  怎么拍：{m['shot']}")
        out.append("  看什么：" + "、".join(CHECKS[c]["label"] for c in m["checks"]))
        out.append("")
    return "\n".join(out)


def _demo() -> None:
    """不调模型，用一份假判读跑通「薄弱项 → 方案」这段。"""
    fake = {"move": "sls_left", "name": MOVES["sls_left"]["name"],
            "checks": {"knee_valgus": {"state": "clear", "evidence": "支撑膝明显向内塌"},
                       "trunk_lateral": {"state": "ok", "evidence": "躯干基本竖直"},
                       "heel_lift": {"state": "unclear", "evidence": "脚被裤脚挡住"}},
            "shot_quality": "usable", "note": ""}
    p = plan([fake])
    print(text_report({"results": [fake]}))
    for w in p["weak"]:
        print(f"  弱项 {w['label']}：{w['why']}")
        print(f"       依据：{'、'.join(w['from'])}")
    print()
    for m in p["moves"]:
        print(f"  {m['name']}　{m['sets']} 组 × {m['reps']}　{m['cue']}")
        print(f"       为什么：{m['why']}")
    print()
    for w in p["weeks"]:
        print(f"  W{w['wk']}　{w['sets']} 组 × {w['reps']}　{w['note']}")


def main(argv: list[str] | None = None) -> int:
    import argparse
    import base64
    import sys
    from pathlib import Path

    ap = argparse.ArgumentParser(prog="posture", description="静态姿态评估 → 力量方案")
    ap.add_argument("--list", action="store_true", help="列出可评估的动作与拍摄要点")
    ap.add_argument("--demo", action="store_true", help="不调模型，演示方案生成")
    ap.add_argument("--move", help="动作 id（见 --list）")
    ap.add_argument("--photo", help="照片路径")
    ap.add_argument("--note", default="", help="补充说明（只作背景，别写结论）")
    ap.add_argument("--json", action="store_true", help="输出原始 JSON")
    a = ap.parse_args(argv)

    if a.list:
        print(_list_text())
        return 0
    if a.demo:
        _demo()
        return 0
    if not a.move or not a.photo:
        ap.print_help()
        return 2
    p = Path(a.photo)
    if not p.exists():
        print(f"× 照片不存在：{p}")
        return 2
    b64 = base64.b64encode(p.read_bytes()).decode()
    mime = "image/png" if p.suffix.lower() == ".png" else "image/jpeg"
    try:
        res = assess(b64, a.move, a.note, mime)
    except Exception as e:                       # noqa: BLE001
        print(f"× 评估失败：{e}")
        print("  模型需要支持图片输入（deepseek-v4.1-flash / mimo-v2.5 / kimi-k3）")
        return 1
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0
    print(f"{res['name']}　（照片质量 {res['shot_quality']}）")
    for cid, it in res["checks"].items():
        print(f"  {CHECKS[cid]['label']:<6} {STATES[it['state']]:<4} {it['evidence']}")
    if res.get("note"):
        print(f"  备注：{res['note']}")
    print()
    print(text_report({"results": [res]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

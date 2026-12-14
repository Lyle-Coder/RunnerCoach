# -*- coding: utf-8 -*-
"""远征界面：把服务端下发的 state 渲染成「一条在雪线上的路」。

设计取舍
--------
远征页和日常页是**两套气质，一套骨架**：

| | 日常页 | 远征页 |
|---|---|---|
| 信息 | 数字（配速、负荷、完成率） | 处境（走到哪、还剩多少、要不要冒险） |
| 正文字体 | 无衬线 | **衬线**（故事用衬线，数据用无衬线） |
| 进度 | 进度条 | **一条带折角的路 + 路名** |
| 暖色 | 无 | 赭石（当前所在、火、补给） |

骨架仍然是同一套：同样的深空底色、同样的卡片、同样的圆角与细线圈边。
换的只有「材质」和「隐喻」——这样它还是同一个 App，但一眼能看出这里在讲故事。

三处容易做错的地方：

1. **路名与幕名不写死**。它们属于内容（换一季就变了），由服务端随 state 下发。
2. **选项不显示数值**。服务端刻意不下发 `effect`，界面只能给 label + brief。
   前端一旦自己猜「哪个更划算」，前面四轮平衡做的「差 0.1 分只体现在情境里」就白做了。
3. **衬线字体要内嵌**。Android 的 WebView 里 `serif` 对中文没有可用字体，
   不内嵌就 fallback 成无衬线，故事感直接消失。见 `tools/build_font.py`。
"""

import json
from html import escape as _hes
from pathlib import Path

from . import ui
from .ui import esc

# 衬线正文用的字体。名字带前缀避免和系统字体撞；font-display:swap 让正文
# 先用无衬线顶上，字体到了再换——内嵌 1.5 MB，不能让首屏空着等。
FONT_CSS = """
/* font-display:swap：字体没下发（首次进远征页）时先用系统衬线渲染，
   拿到再换字体。不做 block——白屏等字体是最难受的一种等待。 */
@font-face{font-family:"RC Serif";font-weight:400;font-display:swap;
  src:url("/fonts/expedition-serif.woff2") format("woff2")}
"""

CSS = """
/* ---------- 页头山脊 ----------
   绝对定位在页头里，不参与布局。三层低多边形，总不透明度 11%——
   它是「环境」不是「插画」，超过这个强度就会和标题抢注意力。 */
#runbg{position:absolute;left:-14px;right:-14px;top:0;bottom:0;z-index:0;
  pointer-events:none;overflow:hidden}
#runbg svg{position:absolute;left:0;bottom:0;width:100%;height:100%}
.page-head>*:not(#runbg){position:relative;z-index:1}

/* ---------- 状态条：士气 / 补给 / 行程 ---------- */
.rbar{display:flex;align-items:center;gap:10px;padding:10px 13px;margin-top:16px;
  border-radius:14px;background:rgba(15,22,34,.82);border:1px solid var(--line2)}
.rbar .it{display:flex;align-items:center;gap:5px;font-size:12px;color:var(--ink2)}
.rbar .it b{font-weight:600;font-variant-numeric:tabular-nums}
.rbar .sep{width:1px;height:14px;background:var(--line);flex:0 0 auto}
.rbar .sp{flex:1 1 auto}
.rbar .note{font-size:11px;color:var(--faint)}
/* 补给见底要显眼：受困就是从这里开始的 */
.rbar .it.low{color:var(--amber)}
.rbar .it.zero{color:var(--red)}

/* ---------- 增益 ----------
   一条小横排，不占卡片位置。写法固定为「名字 + 数值 + 单位」，不解释效果
   ——效果本来就在事件卡里说过了，这里只提醒「本周你身上还挂着什么」。 */
.buffs{display:flex;flex-wrap:wrap;gap:6px;margin-top:9px}
.buffs .b{display:flex;align-items:center;gap:5px;padding:4px 9px;border-radius:999px;
  background:rgba(201,139,75,.10);border:1px solid rgba(201,139,75,.22);
  font-size:11px;color:#DCA269;line-height:1.4}
.buffs .b b{font-weight:600;font-variant-numeric:tabular-nums}
/* 营地那类「还没接上」的效果，灰着显示：告诉玩家它在了，但不装作有用 */
.buffs .b.dim{background:rgba(120,150,190,.07);border-color:var(--line2);color:var(--faint)}

/* ---------- 四段路 ---------- */
.route{margin-top:18px}
.route .rh{display:flex;align-items:baseline;justify-content:space-between;margin-bottom:3px}
.route svg{width:100%;height:auto;display:block;overflow:visible}
.route .gap{height:3px;border-radius:2px;background:var(--line2);overflow:hidden;margin-top:1px}
.route .gap i{display:block;height:100%;border-radius:2px;
  background:linear-gradient(90deg,var(--brand),var(--cyan))}
.route .rm{font-size:11px;color:var(--faint);margin-top:7px}

/* ---------- 事件卡 ----------
   数据卡是「面板」，叙事卡是「纸条」：圆角更小、边更暗、左侧一道类型色。 */
.ecard{position:relative;background:linear-gradient(180deg,rgba(19,28,43,.92),
  rgba(14,21,33,.95));border:1px solid var(--line2);border-radius:10px;
  overflow:hidden;margin-top:12px}
.ecard::before{content:"";position:absolute;left:0;top:0;bottom:0;width:3px;
  background:var(--ec,var(--brand))}
.ecard.fork{--ec:#C98B4B;border-color:rgba(201,139,75,.30)}
.ecard.trial{--ec:var(--cyan)}
.ecard.supply{--ec:var(--brand)}
.ecard.story{--ec:var(--brand-ink)}
/* 遗迹（旧日志）：暖边 + 稍亮的底，让它从一排事件里"跳"一下。
   只让人注意到"这个不一样"，不写有什么用——标成任务清单就不叫探索了。 */
.ecard.relic{--ec:#C98B4B;border-color:rgba(201,139,75,.34);
  background:linear-gradient(180deg,rgba(28,24,19,.92),rgba(18,21,30,.95))}
.ecard.relic .tag{background:rgba(201,139,75,.18);color:#DCA269}
.ecard.done{opacity:.9}
.ecard .in{padding:14px 15px 14px 18px}
.ecard .tag{display:inline-block;font-size:11px;line-height:1.5;padding:1px 7px;
  border-radius:4px;letter-spacing:.4px;background:rgba(94,160,255,.12);color:var(--brand-ink)}
.ecard.fork .tag{background:rgba(201,139,75,.15);color:#DCA269}
.ecard.trial .tag{background:rgba(34,211,238,.13);color:#5EE7F5}
.ecard .when{margin-left:6px;font-size:11px;color:var(--faint)}
.ecard h3{margin:7px 0 0;font-size:15.5px;font-weight:600;line-height:1.4}
.ecard.fork h3{font-size:16.5px}
/* 衬线正文：故事用宋，数据用黑。行高放到 1.85——宋体笔画细，挤在一起读不动 */
.ecard .lit{margin:7px 0 0;font-family:"RC Serif",Georgia,"Songti SC",serif;
  font-size:14px;line-height:1.85;color:#C6D4E6;
  text-align:justify;text-justify:inter-ideograph}
/* 选完之后的结论更暗、更短：是「回望」不是「继续」 */
.ecard .res{margin:8px 0 0;font-family:"RC Serif",Georgia,"Songti SC",serif;
  font-size:14px;line-height:1.72;color:var(--muted)}
.ecard .gain{margin-top:9px;display:flex;align-items:center;gap:6px;
  font-size:11.5px;color:#DCA269}

/* 选项：不是按钮，是「两条路」——整行可点，右侧一个指向 */
.opt{display:flex;align-items:center;gap:10px;margin-top:8px;padding:11px 12px;
  border-radius:10px;background:rgba(19,28,43,.55);border:1px solid var(--line2);
  color:inherit;text-decoration:none;min-height:52px}
.opt.on{background:var(--brand-soft);border-color:var(--line-brand)}
.opt:active{opacity:.72}
.opt .tx{flex:1 1 auto;min-width:0}
.opt .tx b{display:block;font-size:14px;font-weight:600;color:var(--ink)}
.opt .tx span{display:block;font-size:11.5px;color:var(--muted);margin-top:2px}
.opt .ar{flex:0 0 auto;color:var(--faint);font-size:14px;line-height:1}
/* 带天数成本的选项把代价标出来——「等一晚」的重点就是那一天 */
.opt .cost{flex:0 0 auto;font-size:11px;color:var(--amber);
  padding:1px 6px;border-radius:4px;background:var(--amber-soft)}

/* 试炼：两个按钮等宽。跑完了 / 没跑成都得报——不报不等于没跑 */
.tbtns{display:flex;gap:8px;margin-top:11px}
.tbtns button{flex:1 1 0;min-height:46px;border-radius:10px;font-family:inherit;
  font-size:14px;cursor:pointer;border:1px solid var(--line2);
  background:rgba(19,28,43,.7);color:var(--ink2)}
.tbtns button.ok{background:linear-gradient(135deg,var(--brand),var(--cyan));
  border-color:transparent;color:#04121F;font-weight:600}
.tbtns button:active{opacity:.75}
.treq{display:flex;align-items:center;gap:7px;margin-top:9px;padding:8px 11px;
  border-radius:10px;background:rgba(34,211,238,.07);
  border:1px solid rgba(34,211,238,.14);font-size:12px;color:#9FD9E4}
/* 核验说明：一句话而已，但要放在按钮上面——点完才解释就成了借口 */
.thint{margin-top:7px;font-size:11px;line-height:1.55;color:var(--faint)}
/* 结论的三种口径。未核验用灰，不是警告色——那不是惩罚，是「这次判断不了」 */
.lev{display:flex;align-items:center;gap:6px;margin-top:8px;font-size:11.5px}
.lev.verified{color:#6FD2A8}
.lev.claimed{color:var(--faint)}
.lev.failed{color:#F58C90}
/* 奖励那一行：「已拿到 / 完成可得」+ 若干「图标 数值 标签」。
   图标自带语义色（见 GAIN_META），所以这里只管排版不管颜色。 */
.gains{display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin-top:9px;
  font-size:12px;line-height:1.4}
.gains em{font-style:normal;font-size:11px;letter-spacing:.4px;color:var(--faint)}
.gains .g{display:inline-flex;align-items:center;gap:4px;font-weight:600}
.gains .g b{font-variant-numeric:tabular-nums;font-weight:600}
.gains .g span{font-weight:400;opacity:.82}
/* 还没跑的那一条压暗一档：它是预期，不该比「核验通过」更抢眼 */
.gains.todo{opacity:.86}

/* ---------- 营地 ---------- */
/* 五行等级表：名字 / 效果 / 代价。已解锁的整行提亮，未解锁的用灰——
   比「只列当前等级」能看出「还差几级」。 */
.cp-l{display:flex;align-items:baseline;gap:8px;padding:8px 0;
  border-bottom:1px solid var(--line2);font-size:12px;color:var(--muted)}
.cp-l:last-of-type{border-bottom:0}
.cp-l.got{color:var(--ink-2)}
.cp-l .cp-n{flex:0 0 78px;font-weight:600;white-space:nowrap}
.cp-l.got .cp-n{color:var(--ink)}
.cp-l .cp-e{flex:1 1 auto;min-width:0}
.cp-l .cp-c{flex:0 0 auto;font-size:11px;color:var(--ink-3);white-space:nowrap}
.cp-l.got .cp-c{color:var(--ok)}

/* ---------- 受困 ---------- */
.stuck{margin-top:14px;padding:13px 14px;border-radius:14px;
  background:rgba(242,85,90,.08);border:1px solid rgba(242,85,90,.26)}
.stuck .t{font-size:14px;font-weight:600;color:#F58C90}
.stuck .d{font-size:12px;color:var(--muted);margin-top:4px;line-height:1.6}
.stuck button{margin-top:10px;margin-right:8px;min-height:44px;padding:0 16px;
  border-radius:999px;border:1px solid rgba(242,85,90,.34);
  background:rgba(242,85,90,.12);color:#F58C90;font-family:inherit;
  font-size:14px;cursor:pointer}
.stuck button:active{opacity:.72}

.empty{text-align:center;padding:40px 16px;color:var(--muted);font-size:14px}
.empty a{display:inline-block;margin-top:14px}

/* ---------- 空态 ----------
   三种「打不开」要分开说：没登录、没队、连不上。混成一句「远征还没开始，
   xxx」的话，玩家不知道该去点哪儿——三种情况要办的事完全不同。 */
.emp{padding:44px 6px 0;text-align:center}
.emp h2{margin:0;font-size:24px;font-weight:600;letter-spacing:-.2px;
  line-height:1.35;color:var(--ink)}
.emp .pl{max-width:302px;margin:13px auto 0;text-align:left;
  font-family:"RC Serif",Georgia,"Songti SC",serif;font-size:14px;
  line-height:1.95;color:#C6D4E6}
.emp .why{margin:16px auto 0;max-width:290px;font-size:11.5px;
  line-height:1.7;color:var(--faint)}
.emp .cta{margin-top:22px}
.emp .cta .btn{display:inline-block;min-width:150px;text-align:center}
.emp .alt{display:inline-block;margin-top:13px;font-size:12px;
  color:var(--muted);text-decoration:none}

/* 上一季：页脚一句话。不做卡片、不加边框——它是回忆，不是待办 */
.recap{margin-top:20px;padding-top:14px;border-top:1px solid var(--line2);
  text-align:center;font-size:11.5px;color:var(--faint);line-height:1.7}
.recap b{color:var(--ink2);font-weight:600;font-variant-numeric:tabular-nums}
"""

# 结局画面：底图 + 矢量脚印。高度用 padding-top 顶（132/372 = 35.48%），
# 不用 aspect-ratio——WebView 版本差异大，padding 顶高是老办法但一定对。
SCENE_CSS = """
/* 圆角 + 细边：这张图会被当成"图"，不是一条通栏色带。分享卡外面还有一层
   `.scene` 的更宽圆角，套着也不冲突。 */
.escene{position:relative;width:100%;padding-top:35.48%;overflow:hidden;
  border-radius:14px;border:1px solid rgba(120,150,190,.14)}
.escene .plate{position:absolute;left:0;top:0;width:100%;height:100%;
  object-fit:cover;display:block}
.escene .prints{position:absolute;left:0;top:0;width:100%;height:100%;display:block}
"""


# 试炼类型的中文。这是「怎么演」不是「演什么」——它描述要跑什么，不涉及剧情。
METRIC_ZH = {
    "negative_split": "渐加速",
    "even_pace": "匀速",
    "cadence_stable": "步频稳定",
    "hr_drift": "心率漂移",
    "climb_steady": "爬升稳定",
}
# 增益的写法：数值 + 单位 + 频率。effect 是内部字段，页面只读它来选后缀，
# 不把它显示出来（玩家不该看到 weekly_cap_add 这种东西）。
BUFF_TEXT = {
    "weekly_cap_add": ("+{v:g} km/天", False),
    "weekly_advance_add": ("结算 +{v:g} 格", False),
    "weekly_morale_add": ("士气 +{v:g}", False),
    "weekly_supply_add": ("补给 +{v:g}", False),
    # 已废弃：营地接进来时把「发休整点」改成了「发补给」（act_vigor_add ->
    # weekly_supply_add）。留着是为了老赛季存档里的事件还能显示出名字，
    # 新事件不会再产生这个键。
    "act_vigor_add": ("休整点 +{v:g}", True),
}
TYPE_ZH = {"trial": "试炼", "supply": "补给", "story": "遭遇"}
KIND_ZH = {"fork": "岔路"}
CN_NUM = "一二三四五六"


# ---------------------------------------------------------------- 小工具
def _on(code: str) -> str:
    """把一段 JS 拼进 onclick 属性。

    **必须转义双引号**。属性本身是双引号包裹的，而 `json.dumps("a")` 的
    结果是 `"a"`（带双引号）。直接把后者拼进去，浏览器会在它那个双引号处
    提前结束属性：

        onclick="rcPick(0,"a");return false"
        → 实际值只剩 `rcPick(0,`

    点击时抛语法错误，一行 JS 都不执行，也不会发出任何请求。表现就是
    「所有按钮点了没反应」，而且没有任何报错可看——这个坑比参数缺失更彻底。
    """
    return f'onclick="{_hes(code, quote=True)}"'


# 数值图标：语义 + 颜色 + 中文标签，**唯一来源**。
# 与 `docs/用户组设计.md` 的「数值图标」一节一一对应；改颜色只改这里，
# 页头状态条、奖励行、增益胶囊三处一起跟着变。
GAIN_META = {
    "advance": ("行程", "#5CB8FF"),
    "supply": ("补给", "#F2B45C"),
    "morale": ("士气", "#5CE1D0"),
    "buff": ("增益", "#B98CFF"),
    "strand": ("受困", "#FF6B5E"),
    "camp": ("营地", "#FAC775"),
    "relic": ("遗迹", "#A8B4BC"),
    "vigor": ("休整", "#9FD8FF"),
}


def _icon(name: str, size: int = 16, color: str = "") -> str:
    """内联 SVG 图标。用 path 不用字体：图标字体在 WebView 里要么缺字要么糊。"""
    paths = {
        "fire": ('<path d="M8 2 C8 2 4 6.2 4 9 A4 4 0 0 0 12 9 C12 6.2 8 2 8 2 Z"'
                 ' fill="currentColor" opacity=".9"/>'
                 '<path d="M8 7 C8 7 6.4 9 6.4 10.2 A1.6 1.6 0 0 0 9.6 10.2'
                 ' C9.6 9 8 7 8 7 Z" fill="#F5C26B"/>'),
        "flask": ('<rect x="5.5" y="2.5" width="5" height="1.6" rx=".8" fill="currentColor"/>'
                  '<path d="M5.5 4.1 h5 v8.4 a1.2 1.2 0 0 1 -1.2 1.2 h-2.6'
                  ' a1.2 1.2 0 0 1 -1.2 -1.2 Z" stroke="currentColor" stroke-width="1.1"'
                  ' fill="none"/><path d="M5.5 8.4 h5" stroke="currentColor"'
                  ' stroke-width=".9" opacity=".55"/>'),
        "foot": ('<path d="M6 2.6 C7.6 2.2 8.4 3.4 8.2 4.6 C8 5.8 7 6.2 6 6'
                 ' C5 5.8 5.2 3 6 2.6 Z" fill="currentColor"/>'
                 '<ellipse cx="6.6" cy="8.4" rx="2" ry="1.1" fill="currentColor"'
                 ' opacity=".65"/>'),
        "check": ('<path d="M1 6.5 L4.5 10 L11 2.5" stroke="currentColor"'
                  ' stroke-width="1.6" fill="none" stroke-linecap="round"/>'),
        # 试炼的「要求」用一个靶心，不用对勾——对勾已经给了「核验通过」，
        # 两个对勾并排会让「要跑什么」和「跑成没跑成」看起来是同一件事。
        "target": ('<circle cx="8" cy="8" r="5.1" stroke="currentColor"'
                   ' stroke-width="1.2" fill="none"/>'
                   '<circle cx="8" cy="8" r="1.5" fill="currentColor"/>'),
        # ---- 远征的八个数值图标（设计语言里那一套，此前一个都没落地）----
        # advance 折线：行程是「走了多远」，折线比箭头更像路程
        "advance": ('<path d="M1.9 11.4 L5.7 7.3 L8.7 10.1 L13.9 4.7" fill="none"'
                    ' stroke="currentColor" stroke-width="1.5" stroke-linecap="round"'
                    ' stroke-linejoin="round"/>'
                    '<path d="M10.4 4.7 h3.5 v3.4" fill="none" stroke="currentColor"'
                    ' stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>'),
        # supply 背包：个人资源，背在身上
        "supply": ('<path d="M5.4 4.8 v-1.2 a2.6 2.6 0 0 1 5.2 0 v1.2" fill="none"'
                   ' stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/>'
                   '<rect x="2.4" y="4.8" width="11.2" height="8.8" rx="2.1" fill="none"'
                   ' stroke="currentColor" stroke-width="1.3"/>'
                   '<path d="M2.4 8.4 h11.2" stroke="currentColor" stroke-width="1"'
                   ' opacity=".55"/>'),
        # morale 旗：团队意志，插在营地上
        "morale": ('<path d="M4.3 1.9 v12.2" stroke="currentColor" stroke-width="1.4"'
                   ' stroke-linecap="round"/>'
                   '<path d="M4.3 2.6 h8.1 l-2.1 3.1 2.1 3.1 h-8.1 Z" fill="currentColor"'
                   ' opacity=".92"/>'),
        # buff 上升箭头：这一周身上挂着的临时加成
        "buff": ('<path d="M8 13.6 V3.4" stroke="currentColor" stroke-width="1.5"'
                 ' stroke-linecap="round"/>'
                 '<path d="M3.9 7.2 L8 3 L12.1 7.2" fill="none" stroke="currentColor"'
                 ' stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>'),
        # strand 警示三角：受困，红色
        "strand": ('<path d="M8 2.3 L14.2 12.9 H1.8 Z" fill="none" stroke="currentColor"'
                   ' stroke-width="1.3" stroke-linejoin="round"/>'
                   '<path d="M8 6.1 v3.4" stroke="currentColor" stroke-width="1.4"'
                   ' stroke-linecap="round"/>'
                   '<circle cx="8" cy="11.2" r=".85" fill="currentColor"/>'),
        # camp 营火：营地等级与休整点
        "camp": ('<path d="M8 2.5 c0 0 -3.1 3.3 -3.1 5.6 a3.1 3.1 0 0 0 6.2 0'
                 ' C11.1 5.8 8 2.5 8 2.5 Z" fill="currentColor" opacity=".9"/>'
                 '<path d="M3.6 14.2 L6 11.9 M12.4 14.2 L10 11.9" stroke="currentColor"'
                 ' stroke-width="1.3" stroke-linecap="round" opacity=".7"/>'),
        # relic 石碑：遗迹碎片
        "relic": ('<path d="M5.1 13.9 V6.7 a2.9 2.9 0 0 1 5.8 0 v7.2 Z" fill="none"'
                  ' stroke="currentColor" stroke-width="1.3"/>'
                  '<path d="M3.2 13.9 h9.6" stroke="currentColor" stroke-width="1.3"'
                  ' stroke-linecap="round"/>'),
        # vigor 月牙：休整点（营地货币）
        "vigor": ('<path d="M9.9 2.3 a5.7 5.7 0 1 0 3.7 9.6 A4.7 4.7 0 0 1 9.9 2.3 Z"'
                  ' fill="currentColor" opacity=".95"/>'),
    }
    p = paths.get(name)
    if not p:
        return ""
    col = f";color:{color}" if color else ""
    return (f'<svg width="{size}" height="{size}" viewBox="0 0 16 16"'
            f' aria-hidden="true" style="display:block;flex:0 0 auto{col}">{p}</svg>')


# ---------------------------------------------------------------- 山与路
def ridge_svg() -> str:
    """页头的山脊剪影。三层，越靠前越淡——雪线是远景，不该压过标题。"""
    return (
        '<svg viewBox="0 0 392 150" preserveAspectRatio="none" aria-hidden="true">'
        '<path d="M0 118 L34 88 L62 104 L96 62 L128 92 L158 74 L188 100 L214 82'
        ' L248 108 L282 78 L316 96 L352 70 L392 100 L392 150 L0 150 Z"'
        ' fill="#DCE7F5" opacity="0.062"/>'
        '<path d="M0 132 L40 116 L74 128 L112 100 L146 122 L182 108 L214 130'
        ' L252 112 L292 128 L330 110 L368 126 L392 118 L392 150 L0 150 Z"'
        ' fill="#DCE7F5" opacity="0.045"/>'
        '<path d="M96 62 L108 72 L120 66" stroke="#DCE7F5" stroke-width="1"'
        ' opacity="0.22" fill="none"/>'
        '<path d="M248 108 L258 116 L268 111" stroke="#DCE7F5" stroke-width="1"'
        ' opacity="0.18" fill="none"/>'
        '<circle cx="96" cy="55" r="1.6" fill="#DCE7F5" opacity="0.35"/>'
        '<circle cx="248" cy="101" r="1.2" fill="#DCE7F5" opacity="0.28"/>'
        '<circle cx="352" cy="62" r="1.4" fill="#DCE7F5" opacity="0.3"/>'
        "</svg>"
    )


# 五个途经点的纵向偏移：让路看起来在山间起伏，不是一条直线。
_Y = (34.0, 52.0, 40.0, 58.0, 46.0)


def _short(name: str) -> str:
    """路线上的地名缩写。

    五个站在 420 宽里每个只有 ~80px，10.5px 的字最多放三个字。
    「采药人小屋」五个字必然和邻居压在一起，取后两字「小屋」反而更像路标。
    """
    name = str(name or "")
    return name if len(name) <= 3 else name[-2:]


def route_svg(stops: list[str], act: int, stage_frac: float) -> str:
    """画一条四段的路，小旗放在**第 act 段的 `stage_frac` 处**。

    注意是单幕进度，不是整季累计。队伍超额时整季进度会超过 100%，拿它定位
    小旗会顶到最右端，看起来像这一季已经走完了——而其实才第二幕。
    """
    st = [_short(x) for x in (stops or [])]
    while len(st) < 5:
        st.append("")
    n = len(st)
    x0, x1 = 26.0, 346.0
    xs = [x0 + (x1 - x0) * i / (n - 1) for i in range(n)]
    ys = [_Y[i % len(_Y)] for i in range(n)]
    pts = list(zip(xs, ys))

    full = "M" + " L".join(f"{x:.1f} {y:.1f}" for x, y in pts)
    # 第 act 幕是「点 act-1 → 点 act」这一段（幕从 1 数，点从 0 数）
    at = max(0, min(n - 2, int(act) - 1))
    t = max(0.0, min(1.0, stage_frac))
    cur = (xs[at] + (xs[at + 1] - xs[at]) * t,
           ys[at] + (ys[at + 1] - ys[at]) * t)
    done = [(xs[i], ys[i]) for i in range(at + 1)] + [cur]
    done_path = "M" + " L".join(f"{x:.1f} {y:.1f}" for x, y in done) if len(done) > 1 else ""

    out = [
        '<svg viewBox="0 0 372 104" role="img" aria-label="这一季的路线与当前位置">',
        f'<path d="{full}" fill="none" stroke="rgba(124,143,168,.26)" stroke-width="1.6"'
        ' stroke-dasharray="3 5" stroke-linecap="round"/>',
    ]
    if done_path:
        out.append(f'<path d="{done_path}" fill="none" stroke="var(--brand-ink)" stroke-width="2.2"'
                   ' stroke-linecap="round" stroke-linejoin="round"/>')

    for i, (x, y) in enumerate(pts):
        passed = (i <= at)
        if i == 0 or passed:
            out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4" fill="var(--brand-ink)"/>')
        else:
            out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.4" fill="#070B12"'
                       ' stroke="rgba(124,143,168,.45)" stroke-width="1.4"/>')
        if st[i]:
            # 地名一律放在折线下方。上下交替本来是怕相邻压住，但缩写后
            # 最多三个字、站点间距 80px，本来就撞不上；而上方的位置会被
            # 「当前所在」的小旗占掉，交替反而更容易挤。
            color = "#B7C7DD" if passed else "#7689A2"
            out.append(f'<text x="{x:.1f}" y="{y + 18:.1f}" font-size="10.5"'
                       f' fill="{color}" text-anchor="middle">{esc(st[i])}</text>')

    # 当前所在：赭石小旗。全 App 唯一的暖色，只出现在这里
    cx, cy = cur
    out += [
        f'<line x1="{cx:.1f}" y1="{cy:.1f}" x2="{cx:.1f}" y2="{cy - 18:.1f}"'
        ' stroke="#C98B4B" stroke-width="1.3"/>',
        f'<path d="M{cx:.1f} {cy - 18:.1f} l10 3.2 l-10 3.2 z" fill="#C98B4B"/>',
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="5.6" fill="#070B12"'
        ' stroke="#C98B4B" stroke-width="2"/>',
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="1.7" fill="#C98B4B"/>',
        "</svg>",
    ]
    return "".join(out)


# ---------------------------------------------------------------- 事件卡
def _options_html(ev: dict, slot: int) -> str:
    """选项行。选过之后只留选中那条——其余收起，不让人以为还能改。"""
    opts = ev.get("options") or []
    if not opts:
        return ""
    chosen = str(ev.get("chosen") or "")
    out = []
    for o in opts:
        oid = str(o.get("id") or "")
        picked = chosen == oid
        if chosen and not picked:
            continue
        cost = int(o.get("time") or 0)
        cost_html = f'<span class="cost">慢 {cost} 天</span>' if cost else ""
        brief = esc(o.get("brief") or "")
        inner = (f'<span class="tx"><b>{esc(o.get("label") or "")}</b>'
                 + (f"<span>{brief}</span>" if brief else "")
                 + f'</span>{cost_html}'
                 f'<span class="ar">{"·" if picked else "›"}</span>')
        if picked:
            out.append(f'<div class="opt on">{inner}</div>')
        else:
            # 岔路和普通事件是**两个接口**：
            #   /run/fork  —— 只收 option，岔路是每幕一条，没有 slot 概念
            #   /run/event —— 要 slot，指这一幕里的第几条事件
            # 岔路卡片渲染时 slot 传的是 -1（见 cards += event_card(fork, -1)），
            # 如果照样发 rcPick(-1,...)，服务端会拿 slot=-1 去事件表里查，
            # 永远查不到 → 404「没有这条事件」→ 页面看起来毫无反应。
            _code = (f"rcFork({json.dumps(oid)});return false"
                     if str(ev.get("kind") or "") == "fork"
                     else f"rcPick({slot},{json.dumps(oid)});return false")
            out.append(f'<a class="opt" href="#" {_on(_code)}>{inner}</a>')
    return "".join(out)


def _gain_html(g: dict | None, todo: bool = False) -> str:
    """奖励那一行：「图标 + 数值 + 标签」，与页头状态条同一套图标。

    `todo=True` 表示「跑成了能得到什么」（还没跑），否则是「已经拿到什么」。
    两块刻意用同一套渲染：分成两套排版，迟早会写成「说给 3 格、实际 2 格」。
    """
    if not g:
        return ""
    parts = []
    for key in ("advance", "supply", "morale"):
        try:
            n = int(g.get(key) or 0)
        except (TypeError, ValueError):
            n = 0
        if not n:
            continue
        label, col = GAIN_META[key]
        parts.append(f'<span class="g" style="color:{col}">'
                     f'{_icon(key, 14)}<b>{n:+d}</b>'
                     f'<span>{label}</span></span>')
    b = g.get("buff")
    if isinstance(b, dict) and b.get("name"):
        col = GAIN_META["buff"][1]
        val = float(b.get("value") or 0)
        unit = str(b.get("unit") or "")
        num = f"{val:+g}{unit}" if val else ""
        parts.append(f'<span class="g" style="color:{col}">{_icon("buff", 14)}'
                     f'<b>{esc(str(b["name"]))}</b>'
                     + (f'<span>{esc(num)}</span>' if num else "") + "</span>")
    if not parts:
        return ""
    head = "完成可得" if todo else "已拿到"
    return (f'<div class="gains{" todo" if todo else ""}"><em>{head}</em>'
            + "".join(parts) + "</div>")


def event_card(ev: dict, slot: int) -> str:
    """一张事件卡。试炼与「有事要选」分两条渲染路径。

    试炼没有 options——要跑什么写在 `quality` 里，结果走 `/run/trial` 报。
    把两者混在一个分支里最容易出错：会渲染出一张没有任何按钮的空卡。
    """
    etype = str(ev.get("type") or "story")
    kind = str(ev.get("kind") or "")
    chosen = str(ev.get("chosen") or "")
    relic = bool(ev.get("relic"))
    cls = "ecard " + ("fork" if kind == "fork" else etype)
    if relic:
        cls += " relic"
    if chosen:
        cls += " done"

    label = "旧物" if relic else (KIND_ZH.get(kind) or TYPE_ZH.get(etype) or "事件")
    # 试炼不写「已选」：它的结论是「核验通过 / 未核验」，下面那行已经说了，
    # 头上再挂一个「已选」会让「试炼已选」连成一串，看着像个状态而不是标签。
    when = ("这一刻要定" if (kind == "fork" and not chosen)
            else ("已选" if (chosen and etype != "trial") else ""))
    head = (f'<span class="tag">{esc(label)}</span>'
            + (f'<span class="when">{esc(when)}</span>' if when else "")
            + f'<h3>{esc(ev.get("title") or "")}</h3>')

    body = f'<div class="lit">{esc(ev.get("text") or "")}</div>'
    tail = ""
    if etype == "trial":
        q = ev.get("quality") or {}
        metric = METRIC_ZH.get(str(q.get("metric") or ""), "")
        km = q.get("distance_km")
        req = " · ".join(x for x in ((f"{km:g} km" if km else ""), metric) if x)
        if req:
            tail += f'<div class="treq">{_icon("target", 13)}<span>{esc(req)}</span></div>'
        if not chosen:
            # 还没跑：把「跑成了给什么」写在要求下面。以前这条卡只有要求和
            # 两个按钮，跑完只剩一句「核验通过」，玩家始终不知道自己换到了什么。
            tail += _gain_html(ev.get("reward"), todo=True)
        if chosen:
            tail += f'<div class="res">{esc(ev.get("result") or "")}</div>'
            lv = str(ev.get("level") or "")
            if lv == "verified":
                verdict, vcls = "核验通过 · 这段记录对得上", "verified"
            elif lv == "unverified":
                verdict, vcls = "未核验 · 没找到记录，格数只算一半", "claimed"
            elif lv == "failed" or chosen == "fail":
                verdict, vcls = "没跑成", "failed"
            else:
                verdict, vcls = "已记录", "claimed"
            tail += (f'<div class="lev {vcls}">{_icon("check", 12)}'
                     f"<span>{esc(verdict)}</span></div>")
            # 实际拿到什么。未核验时服务端已经把格数折半、士气与增益剔掉，
            # 所以这里的数字就是账上的数字，不是「本该给」。
            tail += _gain_html(ev.get("gained"))
        else:
            tid = json.dumps(str(ev.get("id") or ""))
            tail += ('<div class="tbtns">'
                     f'<button class="ok" {_on(f"rcTrial({tid},true)")}>跑完了</button>'
                     f'<button {_on(f"rcTrial({tid},false)")}>没跑成</button>'
                     "</div>"
                     '<div class="thint">会拿本周的活动记录核一遍：'
                     "没有记录就按未核验记，格数只算一半。</div>")
    elif chosen:
        res = str(ev.get("result") or "")
        if res:
            tail += f'<div class="res">{esc(res)}</div>'
        tail += ('<div class="gain">' + _icon("check", 12)
                 + "<span>已选 · 这一步算数</span></div>")
    else:
        opts = _options_html(ev, slot)
        if opts:
            tail += opts
        else:
            # 没有选项的事件（路上白给的补给，比如顺风）：抽到就已经生效了。
            # 不给这一行的话，它看起来就是一张没画完的卡——有字、没处点。
            tail += ('<div class="gain">' + _icon("check", 12)
                     + "<span>路上遇到的，已经算上</span></div>")

    return f'<div class="{cls}"><div class="in">{head}{body}{tail}</div></div>'


def buff_chips(buffs: list[dict]) -> str:
    """本周挂着的增益。空就不占位置。"""
    out = []
    for b in buffs or []:
        eff = str(b.get("effect") or "")
        tpl, dim = BUFF_TEXT.get(eff, ("", True))
        if not tpl:
            # 认不出的效果宁可只显示名字，也不要瞎编一个数值
            txt = ""
        else:
            txt = tpl.format(v=float(b.get("value") or 0))
        name = str(b.get("name") or "")
        # 服务端每个增益都带 icon（advance/supply/morale/...），界面此前只
        # 拼了「名字 + 数值」，那套图标一直没落地。认不出的名字返回空串，
        # 退化成纯文字，不会画出半个方块。
        ico = _icon(str(b.get("icon") or "buff"), 13,
                    GAIN_META["buff"][1] if not dim else "")
        out.append(f'<span class="b{" dim" if dim else ""}">{ico}'
                   f'<span>{esc(name)}</span>'
                   + (f"<b>{esc(txt)}</b>" if txt else "") + "</span>")
    return f'<div class="buffs">{"".join(out)}</div>' if out else ""


# ---------------------------------------------------------------- 空态
EMPTY = {
    "login": {
        "title": "先知道你是谁",
        "prose": "远征是按队算的：谁在哪一队、这一周走了多少、上一段是谁先到的。"
                 "没有账号，这些对不上号。",
        "why": "账号只用来认人。里程仍然只在这台手机上报。",
        "cta": ("去连账号", "/account"),
    },
    "nogroup": {
        "title": "你还没有队",
        "prose": "这一段路按全队每周目标折算，需要先有队。",
        "why": "建一个队，或者拿邀请码加入。",
        "cta": ("去建队或加入", "/groups"),
    },
    "offline": {
        "title": "路还没开出来",
        "prose": "服务器没有回应。可能是这会儿没网，也可能正好在开季。",
        "why": "",
        "cta": ("重试", ""),
    },
}


def _back(gid: int = 0) -> tuple[str, str]:
    """远征页的返回目标。

    入口在「小组 → 组详情 → 雪线之前」（`/run?gid=N`），所以上一级是那个组，
    不是小组列表。以前一律回 `/groups`，用户按返回就丢了当前这季跑到哪了。
    """
    try:
        g = int(gid)
    except (TypeError, ValueError):
        g = 0
    return ("返回小组", f"/groups/{g}") if g else ("返回", "/groups")


def empty_page(kind: str = "offline", detail: str = "", gid: int = 0) -> str:
    """三种空态：没登录 / 没队 / 连不上。

    原来这地方只有一句「远征还没开始。<br>原始错误>[回到小组]」。原始错误
    对玩家没有意义（「HTTP 403」「你不是这个组的成员」），而且三种情况的
    出路完全不同：没登录要去账号页、没队要去建组、连不上只需要重试。
    """
    e = EMPTY.get(kind) or EMPTY["offline"]
    label, href = e["cta"]
    if href:
        cta = f'<a class="btn primary" href="{esc(href)}">{esc(label)}</a>'
    else:
        # 重试不回跳而是重载：连不上时带参数回跳会再做一次同样的失败请求
        cta = f'<a class="btn primary" href="#" onclick="location.reload();' \
              f'return false">{esc(label)}</a>'
    why = esc(detail) if detail else esc(e["why"])
    body = (f'<div class="emp"><h2>{esc(e["title"])}</h2>'
            f'<div class="pl">{esc(e["prose"])}</div>'
            + (f'<div class="why">{why}</div>' if why else "")
            + f'<div class="cta">{cta}</div>'
            f'<a class="alt" href="{_back(gid)[1]}">回到小组</a></div>')
    return ui.page("EXPEDITION · 雪线之前", "", "", body,
                   css=FONT_CSS + CSS,
                   head_bg=f'<div id="runbg">{ridge_svg()}</div>',
                   back=_back(gid))


# ---------------------------------------------------------------- 页面
def run_page(token: str, message: str = "", data: dict | None = None,
             gid: int = 0) -> str:
    """远征主页。`data` 是 `/v1/group/{id}/run/state` 的返回。"""
    if not data or not data.get("ok"):
        # 兜底：调用方没说是哪种情况时，别把原始错误糊在玩家脸上
        return empty_page("offline", str((data or {}).get("error") or "")[:80])

    s = data.get("season") or {}
    prog = data.get("progress") or {}
    mine = data.get("me") or {}
    act = int(s.get("act") or 1)
    acts = int(s.get("acts") or 4)
    stage = s.get("stage") or {}
    stops = [str(x) for x in (s.get("stops") or [])]
    # 两套数：整季累计（stage_hit 用）与本幕（小旗与「这周还差多少」用）
    st_team = float(prog.get("stage_team") or 0)
    st_target = float(prog.get("stage_target") or 0)
    frac = (st_team / st_target) if st_target > 0 else 0.0

    morale = int(s.get("morale") or 0)
    supply = int(mine.get("supply") or 0)
    status = str(mine.get("status") or "moving")
    pos = int(mine.get("pos") or 0)
    wt = float(mine.get("week_target_effective") or 0)

    # ---- 页头（复用 page() 的标题结构，山脊作为装饰层塞进去）
    title = f"第{CN_NUM[act - 1] if 1 <= act <= 4 else act}幕 · {stage.get('theme') or ''}"
    road = ""
    if stage.get("from") and stage.get("to"):
        road = f"{stage['from']} → {stage['to']}"
    chips = ui.chip(f"幕 {act} / {acts}")
    chips += ui.chip(f"士气 {morale}", "warn" if morale <= 3 else "")
    chips += ui.chip(f"{int(data.get('members') or 0)} 人在走")

    # ---- 状态条
    low = "zero" if supply <= 0 else ("low" if supply < 2 else "")
    bar = (f'<div class="rbar">'
           f'<span class="it">{_icon("morale", 15, GAIN_META["morale"][1])}'
           f'<span>士气</span><b>{morale}</b></span>'
           '<span class="sep"></span>'
           f'<span class="it {low}">{_icon("supply", 15, GAIN_META["supply"][1])}'
           f'<span>补给</span><b>{supply}</b></span>'
           '<span class="sep"></span>'
           f'<span class="it">{_icon("advance", 15, GAIN_META["advance"][1])}'
           f'<span>行程</span><b>{pos}</b><span>格</span></span>'
           f'<span class="sp"></span><span class="note">目标 {wt:g} km</span></div>')

    # ---- 四段路
    pct = max(0.0, min(100.0, frac * 100))
    left = st_target - st_team
    route = (f'<div class="route"><div class="rh">'
             f'<span style="font-size:11.5px;font-weight:600;letter-spacing:1.4px;'
             f'color:var(--muted)">这一路</span>'
             f'<span style="font-size:11.5px;color:var(--muted)">这一段 '
             f'<b style="color:var(--ink);font-size:14px">{st_team:g}</b>'
             f' / {st_target:g} 格</span></div>'
             f'{route_svg(stops, act, frac)}'
             f'<div class="gap"><i style="width:{pct:.1f}%"></i></div>'
             f'<div class="rm">'
             + (f"还差 {left:.1f} 格" if left > 0 else "这一段已经够数")
             + ' · 周日结算</div></div>')

    # ---- 事件
    cards = ""
    fork = data.get("fork")
    if fork:
        cards += event_card(fork, -1)
    for i, ev in enumerate(data.get("events") or []):
        cards += event_card(ev, i)
    if not cards:
        cards = ('<div class="ecard story"><div class="in">'
                 '<div class="lit">这一段还没有事发生。跑起来，路会自己长出内容。'
                 "</div></div></div>")

    # ---- 受困与救援
    stuck = ""
    stranded = data.get("stranded") or []
    if status == "stranded":
        stuck = ('<div class="stuck"><div class="t">你被困住了</div>'
                 '<div class="d">补给见底，走了冒险的路线。这周不产格，'
                 "等队友来救；24 小时内有人到就算数。</div></div>")
    elif stranded:
        stuck = ('<div class="stuck"><div class="t">有人困在路上了</div>'
                 f'<div class="d">{len(stranded)} 人在等你。去接他要花掉自己'
                 " 1 格行程和 1 份补给，换来全队士气 +1。</div>")
        for x in stranded[:3]:
            uid = int(x.get("user_id") or 0)
            stuck += f'<button {_on(f"rcRescue({uid})")}>去接他</button>'
        stuck += "</div>"

    # ---- 本周目标
    tgt = (f'<div class="card" style="margin-top:18px">'
           '<div class="kvline"><span>本周目标</span>'
           f'<b>{wt:g} km</b></div>'
           '<p class="note">报一个低于计划的量，这周按它算格数。只能调小。</p>'
           f'<form action="/__run/target" method="post" style="margin-top:6px">'
           f'<input type="hidden" name="token" value="{esc(token)}">'
           f'<input type="hidden" name="gid" value="{int(gid)}">'
           '<div class="kvline"><span>改成</span><b>'
           '<input type="number" inputmode="decimal" name="km" min="0" max="200"'
           ' step="1" placeholder="km"></b></div>'
           '<div class="pager"><button class="btn" type="submit">保存</button></div>'
           "</form></div>")

    # ---- 营地（局外养成）
    camp = data.get("camp") or {}
    camp_card = ""
    if camp:
        _lv = int(camp.get("level") or 1)
        _pool = int(camp.get("pool") or 0)
        _cap = int(camp.get("cap") or 0)
        _nxt = camp.get("next") or {}
        _rows = ""
        for l in (camp.get("levels") or []):
            _got = bool(l.get("got"))
            _rows += (f'<div class="cp-l{" got" if _got else ""}">'
                      f'<span class="cp-n">Lv{int(l.get("lv") or 0)} {esc(l.get("name"))}</span>'
                      f'<span class="cp-e">{esc(l.get("effect"))}</span>'
                      f'<span class="cp-c">{"已解锁" if _got else str(int(l.get("cost") or 0)) + " 点"}</span>'
                      '</div>')
        _up = ""
        if _nxt:
            _up = (f'<p class="note">升到 {esc(_nxt.get("name"))}（{esc(_nxt.get("effect"))}）'
                   f'要 {int(_nxt.get("cost") or 0)} 点'
                   + ("" if _nxt.get("afford") else "，还不够")
                   + '</p>')
            if _nxt.get("afford"):
                _up += (f'<form action="/__run/camp/upgrade" method="post">'
                        f'<input type="hidden" name="token" value="{esc(token)}">'
                        f'<input type="hidden" name="gid" value="{int(gid)}">'
                        '<div class="pager"><button class="btn sm primary" type="submit">'
                        '升级营地</button></div></form>')
        else:
            _up = '<p class="note">营地已满级。</p>'
        camp_card = (f'<div class="card" style="margin-top:18px">'
                     '<div class="kvline"><span>营地</span>'
                     f'<b>Lv{_lv} {esc(camp.get("name"))}</b></div>'
                     f'<div class="kvline"><span>休整点</span><b>{_pool}'
                     f'<i> / {_cap}</i></b></div>'
                     '<div class="bar"><i style="width:'
                     f'{(min(100.0, _pool / _cap * 100) if _cap else 0):.0f}%"></i></div>'
                     '<p class="note">按计划休息一天且当天没练，加 1 点；'
                     '每人每周最多 4 点，全组共用一个池。</p>'
                     + ''.join(_rows) + _up + '</div>')

    msg = f'<div class="note-box">{esc(message)}</div>' if message else ""
    # 上一季：一句话，放最后。它是回忆不是任务，不占上面任何位置。
    last = s.get("last") or {}
    recap = ""
    if last:
        # 不带日期：只留一季，说「上一季」就够了。写成 12-13 反而像一段区间。
        recap = (f'<div class="recap">上一季 · {esc(str(last.get("title") or ""))}'
                 f' <b>{float(last.get("team") or 0):g}</b> 格</div>')
    # 增益紧贴状态条：它和「士气/补给/行程」一样是「你现在身上有什么」，
    # 放到事件卡下面就会被当成某一条事件的注解。
    body = (msg + bar + buff_chips(mine.get("buffs") or []) + route + cards
            + stuck + tgt + camp_card + recap)

    js = ("<script>var TK=" + json.dumps(token) + ";"
          "var GID=" + json.dumps(int(gid)) + ";"
          # 必须用 URLSearchParams 发 urlencoded，**不能用裸 FormData**。
          # FormData 作为 body 时浏览器发的是 multipart/form-data，而服务端
          # `_run_post` 用 parse_qs 解析——那只能读 urlencoded。实测 multipart
          # 会被解析成一堆垃圾键，token 读不到，服务端当场判「页面已过期」，
          # 请求根本到不了业务逻辑，更不会去请求云端。表现就是所有按钮点下去
          # 毫无反应（连报错都没有），因为失败也是一次 reload。
          "function post(p,d){var f=new URLSearchParams();f.append('token',TK);"
          "f.append('gid',String(GID));"
          "for(var k in d){f.append(k,d[k]);}"
          "fetch(p,{method:'POST',body:f.toString(),"
          "headers:{'Content-Type':'application/x-www-form-urlencoded;charset=UTF-8'},"
          "credentials:'same-origin'})"
          # 服务端 303 回跳会带上 msg。跟到最终地址再跳过去，失败原因才看得见；
          # 原来无条件 reload，地址栏还是旧的，msg 直接丢掉，用户只看到页面闪一下。
          ".then(function(r){location.href=(r&&r.url)||location.href;})"
          ".catch(function(){location.reload();});}"
          "function rcPick(s,o){post('/__run/event',{slot:String(s),option:o});}"
          "function rcFork(o){post('/__run/fork',{option:o});}"
          "function rcTrial(i,d){post('/__run/trial',{trial_id:i,done:d?'1':'0'});}"
          "function rcRescue(u){post('/__run/rescue',{user_id:String(u)});}"
          "</script>")

    return ui.page("EXPEDITION · 雪线之前", title, road, body,
                   chips=chips, css=FONT_CSS + CSS,
                   head_bg=f'<div id="runbg">{ridge_svg()}</div>',
                   foot="进度来自你上报的里程，不上传轨迹与位置。",
                   back=_back(gid)).replace("</body>", js + "</body>")


# ---------------------------------------------------------------- 结算
# 场景的几何约定。**底图和脚印必须共用这一套数字**，否则接上真图之后
# 脚印会飘在天空里——原来的 SVG 没有雪地填充，雪线只是一条线，脚印画在
# 线上方也看不出来；换成有雪地的底图，这个错就全暴露了。
#
#   HORIZON_Y = 92   雪线（132 高的视图里 = 70%）。小屋底边压在这条线上，
#                    雪地占下面 30%——和生成底图的要求是同一个数。
#   脚印带 = 96..130 都在雪里。最左（远）在底部，靠近门口（近）抬高一点。
HORIZON_Y = 92

# 校准：底图上的**门**在哪。脚印的终点必须落在门口，而每张生成图里房子的
# 横向位置都可能差几个百分点——差 5% 就够让脚印走进墙里。
# 放在 `content/ending_scene.json`：{"door_x": 0.74, "door_y": 0.72}
# （都是相对宽高的 0-1 比例；默认值就是下面这套矢量场景的门）。
CAL_FILE = "ending_scene.json"
CAL_DEFAULT = {"door_x": 252 / 372, "door_y": 101 / 132}


def _cal() -> dict:
    """读校准值。读不到/坏掉就用默认——宁可脚印停在门外一点，也不能让
    结算页因为一个 JSON 打不开。"""
    import json as _json

    try:
        d = _json.loads((PLATE_DIR / CAL_FILE).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return dict(CAL_DEFAULT)
    out = dict(CAL_DEFAULT)
    for k in ("door_x", "door_y"):
        try:
            v = float(d.get(k))
        except (TypeError, ValueError):
            continue
        if 0.05 <= v <= 0.98:
            out[k] = v
    return out


def _scene_props(key: str, on_plate: bool = False) -> str:
    """脚印与道具。底图模式下这一层单独叠上去，纯 SVG 模式下跟底一起画。

    `on_plate` 决定脚印的颜色，这一步不能省：底图上的雪是**亮的**，
    白脚印铺上去等于没画。压在亮雪上的脚印应该是被踩实的那点灰蓝；
    纯 SVG 模式的雪是透明的（露出深色卡片），白脚印才看得见。
    """
    ink = "#8CA0BC" if on_plate else "#DCE7F5"
    # 亮雪比深色卡片「吃」颜色：同样的透明度在浅底上会淡一档，所以底图模式
    # 整体再压深 12%。不这一下的话，缩到 420 宽就只剩一排若有若无的点。
    gain = 1.12 if on_plate else 1.0

    def foot(x, y, op=1.0):
        # 脚印要看得见才有「有人走过」的意思。之前 rx=2.6、透明度从 0.3 起，
        # 在 420 宽的手机上几乎是一层噪点。
        return (f'<ellipse cx="{x:.1f}" cy="{y:.1f}" rx="3.4" ry="1.9"'
                f' fill="{ink}" opacity="{min(0.95, op * gain):.2f}"/>')

    def trail(x0, y0, x1, y1, n, op=0.62, fade=0.0):
        """一串脚印：从 (x0,y0) 走到 (x1,y1)。`fade` 是每一步减掉的透明度。"""
        out = []
        for i in range(n):
            k = i / max(1, n - 1)
            out.append(foot(x0 + (x1 - x0) * k, y0 + (y1 - y0) * k, op - fade * i))
        return out

    # 脚印的终点是「门口」，它由底图决定，所以走校准值而不是写死坐标
    cal = _cal()
    door_x, door_y = cal["door_x"] * 372, cal["door_y"] * 132

    prints: list[str] = []
    if key == "arrive":
        # 走到门廊前。脚印在雪里：远端压底，近端抬到门口。
        prints += trail(26, 127, door_x, door_y, 13, 0.6, fade=-0.025)
    elif key == "detour":
        # 三条散开：只最上面那条走到门口，另两条在雪里各自淡出
        prints += trail(26, 127, door_x, door_y + 1, 10, 0.62)
        prints += trail(26, 120, door_x * 0.6, 106, 7, 0.5, fade=0.03)
        prints += trail(26, 130, door_x * 0.53, 127, 6, 0.44, fade=0.03)
    elif key == "lost":
        # 走到一半就断了，后面什么都没有。
        # 断的地方放一块石头——文案里写的是「退回背风的那块石头下面」，
        # 图里没有它，那句话就是空的。
        prints += trail(26, 127, 146, 113, 8, 0.66, fade=0.045)
        prints.append('<path d="M158 118 L168 100 L186 108 L192 118 Z"'
                      ' fill="#1B2739" stroke="rgba(220,231,245,.24)"'
                      ' stroke-width="1" stroke-linejoin="round"/>')
    elif key == "missing":
        # 一串脚印到了门口，另一串在半路偏出去、越走越淡，断在雪里。
        # 断口不能画成地面下的黑影（最早那版画成了雪堆压在基线下面，
        # 看着像一块脏土），应该是往雪里越走越淡，最后一团浅雪堆。
        prints += trail(26, 127, door_x, door_y, 12, 0.66)
        prints += trail(40, 122, 118, 104, 6, 0.5, fade=0.075)
        # 雪堆：亮雪上是更亮的一小片（不是阴影），暗底上只是淡淡的
        prints.append(f'<ellipse cx="124" cy="102" rx="14" ry="3.6"'
                      f' fill="{"#FFFFFF" if on_plate else "#DCE7F5"}"'
                      f' opacity="{".5" if on_plate else ".13"}"/>')
    else:  # discoverer
        prints += trail(24, 127, door_x, door_y + 1, 12, 0.5, fade=-0.03)
        # 三本叠着的日志，压在路边、坐在雪上（底边贴雪线以下）
        prints += [
            '<rect x="44" y="120" width="26" height="6" rx="1" fill="#1B2739"'
            ' stroke="rgba(201,139,75,.55)" stroke-width=".9"/>',
            '<rect x="47" y="113" width="26" height="6" rx="1" fill="#16202F"'
            ' stroke="rgba(201,139,75,.4)" stroke-width=".9"/>',
            '<rect x="50" y="106" width="26" height="6" rx="1" fill="#121A28"'
            ' stroke="rgba(201,139,75,.28)" stroke-width=".9"/>',
        ]
    return "".join(prints)


def _ending_svg(key: str, props: bool = True) -> str:
    """结局画面（纯矢量版，没有底图时用）：同一片雪地，五种到达方式。

    `props=False` 只画底（夜空、雪地、小屋、灯），不画脚印与石头/日志——
    生成「底图」时用：底图上不该已经踩着别人的脚印。
    """
    # 小屋底边压在雪线上（HORIZON_Y），和底图的要求是同一个几何
    cabin = ('<rect x="262" y="54" width="66" height="38" rx="2" fill="#1B2739"'
             ' stroke="rgba(220,231,245,.28)" stroke-width="1"/>'
             '<path d="M256 54 l39 -22 l39 22 z" fill="#151F2E"'
             ' stroke="rgba(220,231,245,.3)" stroke-width="1" stroke-linejoin="round"/>')
    # 窗：唯一的暖光。「少一个人」也亮着——屋是到了的，只是人没全；
    # 灯亮着才是这件事难受的地方。真正熄灯的只有「没走完」和「人散了」。
    lit = ('<rect x="290" y="68" width="11" height="9" fill="#C98B4B" opacity=".9"/>'
           if key in LIT_KEYS else
           '<rect x="290" y="68" width="11" height="9" fill="#0B111B"'
           ' stroke="rgba(220,231,245,.2)" stroke-width=".8"/>')
    ground = (f'<path d="M8 {HORIZON_Y} H364" stroke="rgba(220,231,245,.16)"'
              ' stroke-width="1"/>')
    snow = ('<circle cx="60" cy="26" r="1.2" fill="#DCE7F5" opacity=".3"/>'
            '<circle cx="128" cy="44" r="1" fill="#DCE7F5" opacity=".22"/>'
            '<circle cx="196" cy="22" r="1.3" fill="#DCE7F5" opacity=".26"/>'
            '<circle cx="236" cy="50" r="1" fill="#DCE7F5" opacity=".2"/>'
            '<circle cx="330" cy="36" r="1.1" fill="#DCE7F5" opacity=".24"/>')
    inner = snow + ground + cabin + lit + (_scene_props(key) if props else "")
    if not props:
        return ('<svg viewBox="0 0 372 132" class="endsvg" role="img"'
                f' aria-hidden="true">{inner}</svg>')
    return ('<svg viewBox="0 0 372 132" class="endsvg" role="img"'
            f' aria-label="结局示意图：{esc(key)}">{inner}</svg>')


# 灯亮着的三种。判定和插画、底图选版共用这一份，避免「图换了灯没换」。
LIT_KEYS = ("arrive", "discoverer", "missing")


# 底图放这里：`ending_scene_lit.*` / `ending_scene_dark.*`。
# 之所以要两版：灯亮不亮是这五个结局唯一的信号，一张图靠后期压暗窗户会
# 变成一块贴上去的黑片。两版都必须**没有脚印、没有石头和日志**——那些由
# 代码画，换个底图不用重画脚印，缩放时也还是矢量。
PLATE_DIR = Path(__file__).resolve().parent / "content"
PLATE_EXTS = (".webp", ".png", ".jpg")


def _plates() -> tuple[str, str]:
    """(亮窗, 暗窗) 的 URL。缺一张就两个都不给——半套底图会在某个结局上
    亮错灯，比没有底图更糟。"""
    out = []
    for name in ("ending_scene_lit", "ending_scene_dark"):
        out.append(next((f"/content/{name}{e}" for e in PLATE_EXTS
                         if (PLATE_DIR / f"{name}{e}").is_file()), ""))
    return (out[0], out[1]) if all(out) else ("", "")


ENDING_EXTS = (".webp", ".png", ".jpg")
ENDING_KEYS = LIT_KEYS + ("detour", "lost")


def _ending_plate(key: str) -> str:
    """这张结局**自己的**图（`content/ending_<key>.*`）。

    这是现在用的形态：五张图各自画好了脚印和道具，接进来就完事。
    代价是以后改脚印走向、或者加第六种结局，都得重出图——所以另一条
    「两版底图 + 矢量脚印」的路留着（见 `_ending_scene`），需要时能切回去。
    """
    if key not in ENDING_KEYS:
        return ""
    from . import contentpack

    for e in ENDING_EXTS:
        name = f"ending_{key}{e}"
        # 素材是按需下发的（包体省 1.7 MB），所以要问 contentpack 而不是
        # 直接看包目录。没有就退到 SVG，画面朴素一点但不缺口。
        # 两处都认：下载目录（正式来源）和随包目录（本地开发 / 旧包）。
        # PLATE_DIR 留着是为了能在临时目录里造一张图来测这段逻辑。
        if contentpack.exists(name) or (PLATE_DIR / name).is_file():
            return f"/content/{name}"
    return ""


def _ending_scene(key: str) -> str:
    """结局画面。三种来源，优先级从高到低：

    1. `content/ending_<key>.*` —— 这张结局自己的图（**现在用的是这个**）。
       脚印、石头、书本都在图里，代码只负责摆位置；
    2. `content/ending_scene_lit/dark.*` —— 一张底图配矢量脚印；
    3. 都没有：纯 SVG 画出来（开发时可以没有图片就跑）。

    1 和 2 不能混：一张带脚印的底图再叠一层矢量脚印，就成两个人走过了。
    """
    own = _ending_plate(key)
    if own:
        return ('<div class="escene">'
                f'<img class="plate" src="{esc(own)}" alt="" aria-hidden="true">'
                "</div>")
    lit, dark = _plates()
    if not lit:
        return _ending_svg(key)
    # 「人散了」「没走完」是熄灯的；其余三个亮着（少一个人也亮——屋里到了，
    # 只是人没全，灯亮着才难受）
    plate = dark if key in ("detour", "lost") else lit
    # 只取「脚印 + 道具」那一层：底图已经有了夜空、地面、小屋和灯。
    props = _scene_props(key, on_plate=True)
    return ('<div class="escene">'
            f'<img class="plate" src="{esc(plate)}" alt="" aria-hidden="true">'
            '<svg class="prints" viewBox="0 0 372 132" preserveAspectRatio="none"'
            f' aria-label="结局示意图：{esc(key)}">{props}</svg>'
            "</div>")


def outcome_page(token: str, data: dict | None = None, gid: int = 0) -> str:
    """结算页。五个结局共用一套版式——变的是文案和画面。

    这一页的主角是**人**：谁走了多少、他这一段最亮的是哪一点。士气、旧日志
    这些局内数值留着，但压到页脚一行小字——它们是过程，不是这一季留下来的
    东西。排成排行榜也不对：一条队五个人的差别往往在「强在哪」，不在
    「谁多」，按总量排名会把后面四个人全抹平。
    """
    d = data or {}
    detail = d.get("ending_detail") or {}
    key = str(d.get("ending") or "lost")
    # 结算页是这一季唯一一次「看画面」的时刻，值得等一小会儿把那张图取回来。
    # 只等 1.2 秒：超过就让 SVG 兜底，不能让一张图拖住结算。
    try:
        from . import contentpack
        contentpack.ensure([f"ending_{key}.jpg"], budget=1.2)
    except Exception:      # noqa: BLE001
        pass
    title = str(detail.get("title") or "结束了")
    line = str(detail.get("line") or "")
    text = str(detail.get("text") or "")

    km = float(d.get("km") or 0)
    morale = int(d.get("morale") or 0)
    members = int(d.get("members") or 0)
    relics = int(d.get("relic_count") or 0)
    hidden = int(d.get("hidden") or 0)
    season = str(d.get("season") or "雪线之前")

    # 逐幕：显示「走够了没有」，不打分。远征不是考试，这里只是回放
    acts = ""
    for a in d.get("acts") or []:
        got = float(a.get("got") or 0)
        need = float(a.get("target") or 0)
        hit = bool(a.get("hit"))
        if need <= 0:
            # 这一段根本没结算过（赛季提前终止、或 cron 没跑到）。
            # 显示「0/0 没够」是在骗人——它不是没走够，是没走到。
            mark, cls, val = "没走到", "arow miss", "—"
        else:
            mark = "走够" if hit else "没够"
            cls = "arow ok" if hit else "arow"
            val = f'{got:g}<i>/{need:g}</i>'
        acts += (f'<div class="{cls}"><span class="an">'
                 f'第{CN_NUM[int(a.get("act") or 1) - 1]}段</span>'
                 f'<span class="at">{esc(a.get("theme") or "")}</span>'
                 f'<span class="av">{val}</span>'
                 f'<span class="am">{mark}</span></div>')

    body = (f'<div class="endwrap">{_ending_scene(key)}'
            f'<div class="endk">SEASON OVER · {esc(season)}</div>'
            f'<h1 class="endh">{esc(title)}</h1>'
            f'<div class="endl">{esc(line)}</div>'
            f'<div class="lit endt">{esc(text)}</div>'
            + _people_block(d.get("people") or [], km, hidden)
            + '<div class="endacts"><div class="ash"><span>四段路</span>'
              '<span>格 / 目标</span></div>' + acts + "</div>"
            + _meta_line(morale, relics, members)
            + '<p class="note" style="margin-top:14px">明天开新的一季。'
            "队还在，路会换一段。</p>"
            # 「保存这张图」走原生桥（data-act）：App 里由离屏 WebView 把同一份
            # 数据渲染成 1080×1920 的图。只是网页里点它没有反应——那是刻意的，
            # 网页里本来也没有相册。
            '<div class="pager endbar">'
            '<a class="btn primary" href="#" data-act="runShare">保存这张图</a>'
            f'<a class="btn" href="{_back(gid)[1]}">回到小组</a></div>'
            "</div>")

    # 页头不放 h1：结算页的大标题是结局名，页头再来一个「这一季」
    # 就是两个并列的主标题，谁也不是谁的上级。
    return ui.page("EXPEDITION · 雪线之前", "", "", body,
                   css=FONT_CSS + END_CSS + SCENE_CSS,
                   foot="进度来自你上报的里程，不上传轨迹与位置。",
                   back=_back(gid))


def _people_block(people: list, km: float, hidden: int) -> str:
    """「这一季，谁走了多少」——整页最重的一块。

    每人两行：名字 + 里程（大），下面一行是他这一段最亮的一点 + 出勤。
    没有可夸的那一点就不写，不硬凑（「参与奖」式的空话比不夸更伤）。
    """
    if not people:
        return ('<div class="psect"><div class="psh"><span>这一季，谁走了多少</span></div>'
                '<p class="note">这一段没有里程记录。可能只有你一个人，'
                '或大家都关了共享。</p></div>')

    rows = ""
    for p in people:
        alias = esc(str(p.get("alias") or "") or "一位队友")
        me = bool(p.get("me"))
        pkm = float(p.get("km") or 0)
        days = int(p.get("days") or 0)
        runs = int(p.get("runs") or 0)
        badge = str(p.get("badge") or "")
        status = str(p.get("status") or "")
        st = ""
        # 受困/缺席要写在名字旁边：把人列出来却不说他最后怎么了，
        # 等于让看的人自己去猜。
        if status == "stranded":
            st = '<span class="pst bad">最后没走出来</span>'
        elif p.get("excluded"):
            st = '<span class="pst">中途有段没出现</span>'
        tag = '<span class="pme">我</span>' if me else ""
        # 里程为 0 的人不显示「0.0 km」——那个数字比不写更刺眼，
        # 改成一句「没有记录」，事实一样，读起来不是判决。
        num = (f'{pkm:.1f}<i>km</i>' if pkm > 0 else '<em>没有记录</em>')
        sub = (f'{days} 天 · {runs} 次' if days or runs else "")
        chip = f'<span class="pbg">{esc(badge)}</span>' if badge else ""
        rows += (f'<div class="ppl{" me" if me else ""}">'
                 f'<div class="pr"><span class="pn">{alias}{tag}{st}</span>'
                 f'<span class="pk">{num}</span></div>'
                 f'<div class="ps">{chip}<span class="pd">{esc(sub)}</span></div>'
                 "</div>")

    more = (f'<p class="note">另有 {hidden} 人关掉了共享，不在名单里。</p>'
            if hidden else "")
    return (f'<div class="psect"><div class="psh"><span>这一季，谁走了多少</span>'
            f'<b><em>合计</em>{km:.1f}<i>km</i></b></div>{rows}{more}</div>')


def _meta_line(morale: int, relics: int, members: int) -> str:
    """局内数值：一行、小字、不抢眼。

    旧日志只在拿到过的时候才提——它是藏起来的东西，没找到的人不该在
    结算页被告知「本来有三本」，那是把探索变成补作业清单。
    """
    bits = [f"士气 {morale}"]
    if relics:
        bits.append(f"旧日志 {relics}/3")
    bits.append(f"走过 {members} 人")
    return ('<div class="pmeta">' + " · ".join(bits) + "</div>")



END_CSS = """
.endwrap{padding:6px 0 4px;text-align:center}
.endsvg{width:100%;height:auto;display:block;margin:0 auto}
.endk{margin-top:14px;font-size:11px;font-weight:600;letter-spacing:2px;color:var(--cyan)}
.endh{margin:8px 0 0;font-size:26px;font-weight:600;letter-spacing:-.3px;line-height:1.3}
.endl{margin-top:7px;font-size:12.5px;color:var(--muted)}
/* 结局正文：整页最重的一段字，所以给它最宽的行距和最慢的颜色 */
.endt{margin:17px auto 0;max-width:330px;text-align:left;
  font-size:14.5px;line-height:1.95;color:#C6D4E6}
/* ---------- 这一季，谁走了多少：整页最重的一块 ---------- */
.psect{margin-top:24px;padding-top:18px;border-top:1px solid var(--line2);
  text-align:left}
.psh{display:flex;align-items:baseline;justify-content:space-between;gap:10px;
  margin-bottom:4px}
.psh span{font-size:12px;font-weight:600;letter-spacing:1px;color:var(--ink2)}
.psh b{font-size:15px;font-weight:600;color:var(--ink);
  font-variant-numeric:tabular-nums;letter-spacing:-.2px}
.psh b i{font-style:normal;font-size:10px;color:var(--faint);margin-left:2px}
.psh b em{font-style:normal;font-size:10px;font-weight:400;color:var(--faint);
  margin-right:5px;letter-spacing:.5px}
/* 每人的一行：名字 + 里程在上，最亮的一点 + 出勤在下。行距留得开一点，
   五行叠在一起才不会糊成一张表。 */
.ppl{padding:10px 0;border-bottom:1px solid var(--line2)}
.ppl:last-of-type{border-bottom:0}
.ppl .pr{display:flex;align-items:baseline;justify-content:space-between;gap:10px}
.ppl .pn{font-size:14px;font-weight:600;color:var(--ink2);
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ppl .pk{font-size:16px;font-weight:600;color:var(--ink);white-space:nowrap;
  font-variant-numeric:tabular-nums;letter-spacing:-.2px}
.ppl .pk i{font-style:normal;font-size:10px;font-weight:400;
  color:var(--faint);margin-left:2px}
.ppl .pk em{font-style:normal;font-size:12px;font-weight:400;color:var(--faint)}
/* 我：名字换色 + 一个小标签。整行反白太重，结算页不需要一个「当前选中」 */
.ppl.me .pn{color:var(--cyan)}
.pme{margin-left:6px;font-size:9.5px;font-weight:600;color:#062028;
  background:var(--cyan);border-radius:4px;padding:1px 4px;vertical-align:1px}
/* 最后没走出来：琥珀，不是红色。他不是失败，是还留在上面 */
.pst{margin-left:6px;font-size:9.5px;font-weight:400;color:var(--faint)}
.pst.bad{color:#F5C26B}
/* 标签长的时候（「后两段多走 41%」）让出勤那行掉到下一行，
   而不是把整行撑出屏幕 */
.ppl .ps{display:flex;align-items:center;flex-wrap:wrap;gap:4px 7px;
  margin-top:3px;min-height:15px}
.ppl .pbg{font-size:11px;color:#F5C26B;background:rgba(245,165,36,.09);
  border:1px solid rgba(245,165,36,.2);border-radius:999px;padding:1px 7px;
  white-space:nowrap}
.ppl .pd{font-size:11px;color:var(--faint);
  font-variant-numeric:tabular-nums}
.endacts{margin-top:22px;text-align:left}
.ash{display:flex;align-items:baseline;justify-content:space-between;
  padding-bottom:6px;font-size:11px;letter-spacing:1px;color:var(--faint)}
.ash span:first-child{color:var(--muted);font-weight:600}
/* 局内数值压到页脚一行：能看见，但不是重点 */
.pmeta{margin-top:16px;font-size:11px;color:var(--faint);
  letter-spacing:.3px;font-variant-numeric:tabular-nums}
/* 结算页的两个入口并排：出图是主事，回小组是退出，主次要分明 */
.endbar{justify-content:center;margin-top:20px;padding-top:18px;
  border-top:1px solid var(--line2)}
.arow{display:grid;grid-template-columns:52px 1fr 62px 40px;gap:8px;
  align-items:center;padding:9px 0;border-bottom:1px solid var(--line2);
  font-size:12px;color:var(--muted)}
.arow:last-child{border-bottom:0}
.arow .an{font-size:11px;color:var(--faint)}
.arow .at{color:var(--ink2)}
.arow .av{text-align:right;font-variant-numeric:tabular-nums;color:var(--ink2)}
.arow .av i{font-style:normal;color:var(--faint);font-size:11px}
.arow .am{text-align:right;font-size:11px;color:var(--faint)}
.arow.ok .am{color:#5EE7F5}
.arow.miss .at{color:var(--faint)}
.arow.miss .av{color:var(--faint)}
.arow.ok .at{color:var(--ink)}
"""

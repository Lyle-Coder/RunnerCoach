# -*- coding: utf-8 -*-
"""App 内所有网页共用的一套外壳与视觉语言。

以前每个页面各写一份 CSS：文件列表首页 max-width 560、历史 680、AI 720、
看板 1120，字号/圆角/间距都不一样；功能又全挤在右上角 ⋮ 里。现在统一成：

  原生底部 5 个 tab（今日 / 教练 / 小组 / 历史 / 我的）
    └ 每个 tab 对应一个同源网页，都用本模块的 page() 外壳
       ├ 统一的 page-head（分区名 + 标题 + 状态 chip）
       ├ 分区 sec + 卡片/网格，信息分块而不是一长条堆在中间
       └ 统一的 data-act / data-aid 点击转发到原生桥

看板是独立产物（桌面 file:// 也要好看），不改它的 CSS，只在 /view 里注入
DASH_FIX 做移动端适配；AI 页同理注入 AI_FIX。这样一套改动两端都生效，
出图用的 card / actcard 完全不碰。
"""
from __future__ import annotations

import datetime as dt
import re
import html
from pathlib import Path

from . import brand as BR
from . import design as D
from . import i18n as I18N
from . import screen as SC
from . import todayapi as T
from .icons import ico

# 与 android values/colors.xml、aiui.CSS、report.CSS 保持同一组色值。
# 这套 token 是双向的唯一来源：改这里要同步 aiui.py 的 :root 与 MainActivity 的
# 颜色常量（docs/交互树.md 第五节有对照表）。
# token 统一来自 design.py（见 docs/设计语言.md §3）。
# 页面里不再写裸色值：颜色/字号/间距/圆角四类 token 只有这一个来源。
CSS = D.TOKENS + D.ALIASES + """
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
[hidden]{display:none!important}
html{-webkit-text-size-adjust:100%}
body{margin:0;color:var(--ink);line-height:1.6;font-size:14px;
  background:var(--bg);
  font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
  -webkit-font-smoothing:antialiased}
/* 一页一处辉光：顶部极淡的冷色渐晕，衬出页面层次，焦点留给主数据卡。 */
body::before{content:"";position:fixed;inset:0;z-index:-1;pointer-events:none;
  background:
    radial-gradient(900px 520px at 78% -8%, rgba(59,130,246,.12), transparent 62%),
    radial-gradient(640px 360px at 12% -10%, rgba(34,211,238,.05), transparent 60%)}
a{color:var(--brand-ink);text-decoration:none}
/* 全局左右留白统一 16：原来 14，返回链接、标题、卡片、榜单行四种左边界
   （14 / 16 / 14 / 25）混在一起，看着「说不上哪里没对齐」。
   16 也让卡片内边距 16 与页面边距重合，文字落在同一条竖线上。 */
.app{max-width:820px;margin:0 auto;padding:0 16px calc(30px + env(safe-area-inset-bottom))}
.back{display:inline-flex;align-items:center;gap:5px;margin:8px 0 -4px;
  min-height:44px;padding:0;
  font-size:12px;color:var(--brand-ink);text-decoration:none}
.back:active{opacity:.6}
/* 页头不再画收尾横线。
   原来用一道「蓝→青→透明」的 1px 渐变线给仪表盘收边，但页头下面紧跟着
   就是卡片：卡片自己有发丝线边框，再叠一条蓝渐变线，两条线相距 19px，
   看着像一条没对齐的分隔符。而且那条是蓝色的，和发丝线不是一套语言。 */
.page-head{padding:20px 0 15px;margin-bottom:4px;position:relative}
.page-head.after-back{padding-top:14px}
/* 页头不再挂右上角动作按钮：0.6.13 起一图流归到「我的」页的低频动作里。
   page() 的 action 参数仍留给二级页，首页不再传它。 */
/* 有右上角动作时给标题和副标题留出位置，长标题不会钻到按钮底下 */
.page-head.with-act h1,.page-head.with-act .lede{padding-right:92px}
/* 页头右上角的单动作按钮（组页那个齿轮）。44px 是触控目标的下限，
   不能只看图标 18px 就把它做小。 */
.hact{position:absolute;right:0;top:12px;width:44px;height:44px;border-radius:14px;
  display:flex;align-items:center;justify-content:center;font-size:16px;
  color:var(--ink2);text-decoration:none;border:1px solid var(--line);
  background:var(--surface-2)}
.hact:active{background:var(--brand-soft);border-color:var(--line-brand)}
/* kicker 不再做文字发光：11px 的字挂 12px 高斯模糊，在暗底上会糊成一团
   青色雾，读起来是「亮」而不是「清楚」。颜色本身已经够区分。 */
.kicker{font-size:11px;font-weight:600;letter-spacing:2px;color:var(--cyan)}
/* 页头标题降到 24（--fs-h1）：它和卡片里的主数据（32，--fs-dsp）必须差一档，
   否则「周末拉练队」和「63.8」一样大，第一眼不知道看哪个。
   数字一屏只有一个，标题一页只有一个，两者的层级关系是固定的。 */
.page-head h1{margin:6px 0 4px;font-size:var(--fs-h1,24px);font-weight:600;
  letter-spacing:-.5px;line-height:1.25}
.lede{margin:0;font-size:14px;color:var(--muted)}
.meta{display:flex;gap:6px;flex-wrap:wrap;margin-top:9px}
.chip{display:inline-flex;align-items:center;gap:5px;font-size:12px;padding:4px 10px;
  border-radius:999px;background:var(--surface-2);border:1px solid var(--line);color:var(--ink2);
  transition:background-color .16s,border-color .16s,color .16s}
.chip.ok{background:var(--brand-soft);border-color:var(--line-brand);color:var(--brand-ink)}
a.chip{min-height:44px;padding:0 14px;justify-content:center}
a.chip:active{transform:scale(.985)}
.chip b{font-weight:600;color:var(--ink)}
.chip.warn{background:var(--amber-soft);border-color:var(--warn);color:var(--warn)}
/* 状态胶囊：形状统一，只换色调。
   以前每处各写一套（绿的、蓝的、橙的、虚线的），同一屏里能出现三种圆角
   和三个字号，看着像不同人做的。现在只许用这一个组件 + 五种色调。 */
.pill{display:inline-flex;align-items:center;justify-content:center;height:26px;
  padding:0 10px;border-radius:var(--r-pill);font-size:var(--fs-micro,11px);
  font-weight:600;white-space:nowrap;border:1px solid transparent;
  font-variant-numeric:tabular-nums}
.pill.ok{color:var(--ok);background:var(--ok-soft);border-color:var(--ok-line)}
.pill.run{color:var(--brand-ink);background:var(--brand-soft);border-color:var(--line-brand)}
.pill.warn{color:var(--warn);background:var(--warn-soft);border-color:var(--warn-line)}
.pill.bad{color:var(--bad);background:var(--bad-soft);border-color:var(--bad-line)}
/* 虚线灰：计划外、跳过这类「有这件事但不算计划内」的状态 */
.pill.mute{color:var(--ink-3);background:transparent;border:1px dashed var(--line-strong)}
/* 中性胶囊：既不是状态也不是动作，只是「几个并列的选项」（今日建议、
   筛选条件）。用灰边灰字，别和表示状态的彩色胶囊抢注意力。 */
.pill.ghost{color:var(--ink-2);background:var(--surface-2);
  border-color:var(--line)}
/* 实心品牌色：只给「今天」这种唯一的当前项，一屏最多一个 */
.pill.brand{color:var(--ink-inv);background:var(--brand);border-color:transparent}
/* 区块间距统一 32：原来是 24 / 40 / 48 三种混着来（.sec 24、
   页头下 40、区块后 48），同一屏里三种节奏，眼睛会觉得「说不出的不整齐」。 */
.sec{margin-top:32px}
.sec-head{display:flex;align-items:center;justify-content:space-between;gap:10px;margin:0 0 10px}
/* 区块标题从 12px 字距 1.4px 的小标改成 16px 粗体：小标那套是「杂志目录」
   的做法，在手机上字太小、层级反而低于正文里的数字。 */
.sec-head h2{margin:0;font-size:var(--fs-title,16px);font-weight:600;letter-spacing:0;
  color:var(--ink);position:relative;padding-left:11px}
/* 竖条：纯品牌色、16px 高。原来用青→蓝渐变 + 青色外发光，一屏六七个
   区块就有六七个发光点，hero 的焦点被稀释掉了。 */
.sec-head h2::before{content:"";position:absolute;left:0;top:50%;width:3px;height:16px;
  margin-top:-8px;border-radius:2px;background:var(--brand)}
.sec-head .more{font-size:var(--fs-body,14px);color:var(--brand-ink);
  display:inline-flex;align-items:center;min-height:44px;padding:0 2px}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
.grid.three{grid-template-columns:repeat(3,minmax(0,1fr))}
.grid.one{grid-template-columns:1fr}
/* 恢复度卡里的 4 个分项：一行两项、各带一条 3px 的分数条。
   原来这里是「睡眠 35% / HRV 30% …」一整行字，读得出权重却读不出得分。 */
.mm{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;margin-top:14px}
.mm .i{background:var(--surface-2);border:1px solid var(--line2);
  border-radius:10px;padding:8px 10px;min-width:0}
.mm .n{font-size:11px;color:var(--muted);letter-spacing:.3px}
.mm .v{font-size:14px;font-weight:600;margin-top:1px;
  font-variant-numeric:tabular-nums;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.mm .d{font-size:11px;color:var(--faint);margin-top:1px;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.mm .b{height:3px;border-radius:999px;background:var(--line);
  overflow:hidden;margin-top:6px}
.mm .b i{display:block;height:100%;border-radius:999px;
  background:linear-gradient(90deg,var(--brand),var(--cyan))}
/* 睡眠 / 体重这类「一项一个数」的卡：大数字 + 一行说明 + 迷你趋势线 */
/* 竖向数据格：--surface-2 底，不加边框和阴影（卡里套卡会显脏） */
.vital{background:var(--surface-2);border-radius:var(--r-2);padding:12px 13px 10px;
  min-width:0}
.vital .k{font-size:11px;letter-spacing:.6px;color:var(--muted)}
.vital .num{font-size:24px;font-weight:600;line-height:1.15;margin-top:3px;
  letter-spacing:-.6px;font-variant-numeric:tabular-nums;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.vital .num small{font-size:12px;font-weight:500;letter-spacing:0;
  color:var(--muted);margin-left:3px}
.vital .sub{font-size:12px;color:var(--muted);margin-top:4px;line-height:1.5;
  display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;
  overflow:hidden}
.vital .sub2{font-size:12px;color:var(--faint);margin-top:2px;line-height:1.5;
  display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;
  overflow:hidden}
.vital .spark{margin-top:6px;display:block}
.vital .none{font-size:12px;color:var(--faint);margin-top:8px}
/* 普通卡片：--surface 平底 + 1px 发丝线（§4.3）。
   原来是 180° 深蓝渐变 + 顶沿一道蓝色高光：全站三十多张卡各有一道高光，
   叠在一起就是「满屏科技感」的来源，而参考稿的卡是平的。 */
.card{background:var(--surface);
  border:1px solid var(--line);border-radius:var(--r);padding:16px;
  box-shadow:var(--shadow);position:relative;overflow:hidden}
.card.flat{background:transparent;border-style:dashed;box-shadow:none}
/* 相邻两张卡必须留 12：设置页里「加入表单 + 原因提示」曾经是两张边框相贴，
   看上去像一张画坏了的卡。 */
.card+.card{margin-top:12px}
.card.flat::after{display:none}
.card.brand{background:
  radial-gradient(340px 190px at 84% -10%, rgba(59,130,246,.32), transparent 70%),
  linear-gradient(180deg,rgba(20,32,52,.96),rgba(12,19,31,.96));
  border-color:var(--line-brand);box-shadow:var(--glow)}
.card h3{margin:0 0 10px;font-size:12px;font-weight:600;letter-spacing:1.2px;color:var(--muted)}
.hero{display:flex;align-items:flex-end;justify-content:space-between;gap:14px;flex-wrap:wrap}
/* 主视觉数字：实色 + 负字距。
   原来走「白→蓝」渐变 + 投影辉光，被设计语言 §3.1 规则 6 明确禁掉——
   渐变文字在高分屏上边缘发虚，外发光又和 hero 的唯一焦点打架。
   现在是 --ink 实色，靠 32px 的字号和字重抓眼，不需要底色渐变。 */
.big{font-size:32px;font-weight:600;line-height:1;letter-spacing:-1.2px;
  font-variant-numeric:tabular-nums;color:var(--ink)}
.big small{font-size:14px;font-weight:500;letter-spacing:0;color:var(--muted);
  margin-left:6px;-webkit-text-fill-color:var(--muted);filter:none}
.hero-side{text-align:right;font-size:12px;color:var(--muted)}
.hero-side b{display:block;font-size:15px;color:var(--ink)}
.bar{height:6px;border-radius:999px;background:var(--brand-soft);overflow:hidden;margin-top:14px}
.bar i{display:block;height:100%;border-radius:999px;
  background:linear-gradient(90deg,var(--cyan),var(--brand))}
.lab{font-size:12px;color:var(--muted);letter-spacing:.2px}
.val{font-size:20px;font-weight:600;line-height:1.2;margin-top:4px;
  font-variant-numeric:tabular-nums;color:var(--ink);
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.val.sm{font-size:16px}
.note{font-size:12px;color:var(--faint);margin-top:3px}
.row{display:flex;align-items:center;gap:12px;
  background:var(--surface);
  border:1px solid var(--line);border-radius:14px;padding:12px 14px;margin-bottom:8px;
  color:inherit;cursor:pointer;box-shadow:var(--shadow);
  transition:opacity .14s,transform .14s}
.row:active{background:var(--brand-soft);border-color:var(--line-brand);transform:scale(.99)}
/* 当前选中的周期行：左侧一道蓝条 + 蓝底。滚动列表里要一眼看出
   「现在这张柱状图讲的是哪个月」，否则点完还是一排一模一样的行。 */
.row.on{background:var(--surface-2);border-color:var(--line-brand);
  box-shadow:inset 2px 0 0 var(--brand)}
.row.on .t{color:var(--ink)}
.row.on .go{color:var(--brand-ink)}
/* 图标底座：--surface-2 + 品牌色字形（§4.7）。
   原来是蓝青渐变 + 内发光，一屏十几行就是十几块霓虹方块。 */
.row .ic{flex:0 0 auto;width:34px;height:34px;border-radius:var(--r-1);display:flex;
  align-items:center;justify-content:center;font-size:15px;font-weight:600;
  background:var(--surface-2);color:var(--brand-ink);border:1px solid var(--line)}
.row .ic svg{display:block;width:18px;height:18px}
.row .ic.b{color:var(--brand-ink)}
.row .ic.a{color:var(--warn)}
.row .tx{min-width:0;flex:1}
/* 行右侧的「当前值」：和标题同一行、贴右，扫一列能看出每项现在的状态 */
.row .rv{flex:0 0 auto;font-size:12px;color:var(--ink3);white-space:nowrap;
  margin-right:2px}
/* 只有标题、没有副标题的行（偏好几行）：空的 .d 不要再占一行高度 */
.row .d:empty{display:none}
/* 标题最多两行：活动名是「日期 时间 · 名称」拼出来的，长一点就被截成
   省略号，看不出是哪次。参数行本来就会换行，不用 nowrap。 */
.row .t{font-size:14px;font-weight:600;line-height:1.35;
  display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;
  overflow:hidden;word-break:break-word}
.row .d{font-size:12px;color:var(--muted);margin-top:2px;font-variant-numeric:tabular-nums}
/* 活动底纹槽（轨迹剪影 / 肌肉图）：历史页活动行与今日页最近活动共用。
   尺寸、配色只在这里定义一次——两处各写一份，改色时迟早漏一处。
   页面只负责「槽放在哪」（right / 让位宽度）。 */
.rb{position:absolute;top:50%;right:34px;width:96px;height:56px;
  transform:translateY(-50%);pointer-events:none}
.rb svg{width:100%;height:100%;display:block}
.rb .rb-tr{opacity:.30}
.rb .rb-tr path{fill:none;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.rb .rb-mu{opacity:.55}
.rb .rb-mu .sil{fill:#33425A}
.rb .rb-mu .ms{fill:#4A5F7E}
.rb .rb-mu .m2{fill:#8B6FD8;opacity:.65}
.rb .rb-mu .m1{fill:#C2A8FF;opacity:.95}
.row{position:relative}
.row.has-art .tx{padding-right:92px}
.row .go{margin-left:auto;color:var(--faint);font-size:16px;flex:0 0 auto}
/* 行尾开关：和数据源那种「当前用哪个」不同，它表示服务开不开。
   视觉上只有 38×22，但**命中区做到 44×44**——22px 高的可点元素手指按不准，
   audit 也会判「矮可点」。轨道用 ::before 画，滑块仍由 <i> 表示。
   点击命中开关自己，事件委托从 e.target 往上找，不会连带触发整行动作。 */
.row .sw{position:relative;flex:0 0 auto;margin-left:auto;width:44px;height:44px;
  cursor:pointer}
.row .sw::before{content:"";position:absolute;left:3px;top:11px;width:38px;height:22px;
  box-sizing:border-box;border-radius:10px;background:var(--ink-3);opacity:.42;
  transition:background .18s,opacity .18s}
.row .sw i{position:absolute;left:5px;top:13px;width:18px;height:18px;border-radius:50%;
  background:var(--ink);transition:transform .18s,background .18s}
.row .sw.on::before{background:var(--ok);opacity:1}
.row .sw.on i{transform:translateX(16px);background:var(--bg)}
.acts{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}
/* 「我的」页 2 列网格：图标在左，标题 + 一行说明在右，整卡固定 68px，
   与账号行（67px）同一节奏。旧版是竖排「图标 / 标题 / 最多两行说明」，
   副标题有的 1 行有的 2 行，被 grid 拉伸后同排 136px、下一排只有 119px，
   两组网格之间也差一截；说明一律单行省略后所有卡片严格等高。 */
.act{display:grid;grid-template-columns:28px minmax(0,1fr);
  grid-template-rows:auto auto;column-gap:9px;row-gap:2px;
  align-content:center;box-sizing:border-box;height:68px;padding:8px 10px;
  background:var(--surface);
  border:1px solid var(--line);border-radius:var(--r);color:inherit;
  cursor:pointer;box-shadow:var(--shadow);min-width:0;
  transition:opacity .14s,transform .14s}
.act:active{background:var(--brand-soft);border-color:var(--line-brand);transform:scale(.985)}
.act .ai{grid-row:1/3;align-self:center;width:28px;height:28px;border-radius:10px;
  display:flex;align-items:center;justify-content:center;font-size:14px;
  background:var(--surface-2);
  color:var(--brand-ink);border:1px solid var(--line)}
.act .ai svg{display:block;width:18px;height:18px}
.act .at,.act .ad{min-width:0;white-space:nowrap;overflow:hidden;
  text-overflow:ellipsis}
.act .at{font-size:14px;font-weight:600;line-height:1.25;color:var(--ink)}
.act .ad{display:block;font-size:11px;line-height:1.35;color:var(--muted)}
/* 只读卡片（如「AI 模型服务」）：不暗示可点，也就不该有按下态 */
.act.flat{cursor:default}
.act.flat:active{background:var(--surface);border-color:var(--line)}
/* 只收紧「我的」页的节奏，别的 tab 留白一概不动 */
.me .sec{margin-top:16px}
.me .sec-head{margin-bottom:8px}
.me-diag{margin-top:10px}
.me .grid.three .card{box-sizing:border-box;height:88px;padding:7px 9px}
.me .grid.three .val{font-size:20px;line-height:1.15;margin-top:2px}
.me .grid.three .note{font-size:11px;line-height:1.3;margin-top:2px;
  display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;
  overflow:hidden}
.me .rc-about{padding:12px 14px}
.btn{display:inline-flex;align-items:center;justify-content:center;gap:6px;
  border:1px solid var(--line-strong);background:var(--surface-2);color:var(--ink);
  border-radius:999px;padding:0 16px;min-height:44px;font-size:14px;
  font-weight:500;font-family:inherit;cursor:pointer;
  transition:opacity .14s,transform .14s,background-color .16s,border-color .16s,color .16s}
/* 主按钮：品牌实色 + 对比字（§4.6），一屏最多一个。 */
.btn.primary{background:var(--brand);border-color:transparent;
  color:var(--ink-inv);font-weight:600;
  box-shadow:0 1px 0 rgba(255,255,255,.18) inset}
.btn.ghost{background:transparent;border-color:var(--line-strong);color:var(--ink-2)}
/* 危险按钮（解散组这类不可逆动作）：红描边 + 红字，不填实色。 */
.btn.danger{border-color:var(--bad-line);color:var(--bad);background:transparent}
.btn.danger:active{background:var(--bad-soft)}
.btn:active{opacity:.85;transform:scale(.98)}
.webbanner{padding:11px 14px;border-radius:var(--r-2);margin-bottom:12px;
  font-size:12px;line-height:1.55;background:var(--surface-2);
  border:1px solid var(--line);color:var(--ink-2)}
.webbanner.warn{background:var(--warn-soft);border-color:var(--warn-line);color:var(--warn)}
.empty{padding:20px 4px;font-size:14px;color:var(--muted);line-height:1.8}
.empty b{display:block;margin-bottom:4px;font-size:15px;color:var(--ink)}
/* 行内空态（引导设计 §5 / 设计语言 §4.15）：44px 虚线行，左「为什么空」、
   右「点这里能做什么」。空态必须带动作，只写一句「暂无数据」等于把用户
   留在原地。整行可点，命中区就是 44，不靠文字撑。 */
.gaprow{display:flex;align-items:center;gap:12px;min-height:44px;
  margin-top:12px;padding:0 12px;border:1px dashed var(--line-strong);
  border-radius:var(--r-2);font-size:var(--fs-body,14px);color:var(--ink-3);
  text-decoration:none;transition:background-color .16s,border-color .16s,transform .14s}
.gaprow:active{background:var(--brand-soft);border-color:var(--line-brand);
  transform:scale(.99)}
.gaprow b{margin-left:auto;font-weight:600;color:var(--brand-ink);white-space:nowrap}
.gaprow:active{background:var(--surface-2)}
.link-act{display:inline-flex;align-items:center;min-height:44px;
  color:var(--brand-ink);text-decoration:none}
.foot{margin-top:30px;padding-top:14px;border-top:1px solid var(--line2);
  font-size:11px;color:var(--faint);line-height:1.8;text-align:center}
.foot .rc-foot{margin-right:0;gap:6px}
.foot .rc-foot .copy{color:var(--faint);font-weight:400}
form.filters{display:flex;gap:9px;flex-wrap:wrap;align-items:center}
form.filters label{display:inline-flex;gap:5px;align-items:center;font-size:12px;color:var(--muted)}
input,select{font-family:inherit;font-size:14px;color:var(--ink);
  background:var(--surface-2);border:1px solid var(--line-strong);border-radius:10px;
  padding:8px 12px;max-width:100%;min-height:44px}
/* 触控目标：表单控件也是要点的东西，32px 高的输入框在手机上要瞄准。
   checkbox/radio/range 例外——它们的命中区是外面那个 label，撑到 40 只会
   把整行布局顶歪（`label.row.pick` 才是被量的那个）。 */
input[type=checkbox],input[type=radio],input[type=range],
input[type=hidden],input[type=file]{min-height:0}
input:focus,select:focus{outline:none;border-color:var(--brand);
  box-shadow:0 0 0 3px var(--brand-soft)}
.pager{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:12px}
.tags{display:flex;gap:6px;flex-wrap:wrap;margin-top:10px}
/* 训练计划：今日课表 + 本周 7 天 */
.plan-hero{background:var(--surface);
  border:1px solid var(--line);border-radius:var(--r-3);
  padding:16px 18px;position:relative;overflow:hidden}
.plan-hero .t{font-size:var(--fs-h1,24px);font-weight:600;line-height:1.3;
  letter-spacing:-.6px}
/* 标题 + 完成胶囊：首页与计划页共用一个函数渲染，样式也放一处 */
.plan-hero .ph{display:flex;align-items:flex-start;gap:10px}
.plan-hero .ph .t{flex:1;min-width:0}
.plan-hero .ph .pill{flex:0 0 auto;margin-top:3px}
/* 本周完成的 6 段小条：比「2/6 次」更容易一眼看出还剩几次 */
.wseg{display:flex;gap:4px;align-items:center;margin-top:12px}
.wseg i{flex:0 0 auto;width:26px;height:6px;border-radius:999px;
  background:var(--line-strong)}
.wseg i.on{background:var(--brand)}
.plan-hero .d{font-size:14px;color:var(--ink2);margin-top:6px;line-height:1.7}
.plan-hero .n{font-size:12px;color:var(--muted);margin-top:10px}
.plan-hero .n + .n{margin-top:4px}
/* 今日课次完成/跳过：两张并排；已标记时只留状态和取消按钮 */
.plan-mark{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:12px}
.plan-mark form{display:inline;margin:0}
.plan-mark .pill{margin-right:2px}
.wk{display:flex;flex-direction:column;gap:7px}
/* 周课表行：日期列 | 内容 | 状态贴右。
   日期列原来是 40px，「周二」两字加日期就装不下，中文被逐字折行、和卡片
   重叠——设计语言 §4.8 记的就是这个 bug。现在 56px + 一道竖发丝线，
   日期和课名分开，眼睛不用猜「周四」是日期还是课名的一部分。 */
.wrow{display:grid;grid-template-columns:56px minmax(0,1fr) auto;
  align-items:center;column-gap:12px;
  background:var(--surface);
  border-radius:var(--r-2);padding:11px 13px;border:1px solid var(--line)}
.wrow .wd{display:flex;flex-direction:column;gap:1px;white-space:nowrap;
  align-self:stretch;justify-content:center;padding-right:9px;
  box-shadow:inset -1px 0 0 var(--line);
  font-size:15px;font-weight:600;color:var(--ink);line-height:1.25}
.wrow .wd i{font-style:normal;font-size:11px;font-weight:400;color:var(--ink-3)}
.wrow .wb{min-width:0;font-size:16px;font-weight:600;line-height:1.4}
.wrow .wb em{display:block;font-style:normal;font-size:12px;color:var(--muted);
  font-weight:400;margin-top:2px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
/* 今天这一行：整行描品牌色边 + 抬升面。
   原来是「左侧 3px 条」——一条竖线在整行里太弱，扫一眼分不出哪行是今天。 */
.wrow.today{background:var(--surface-2);border-color:var(--line-brand);
  box-shadow:0 0 0 1px var(--line-brand)}
.wrow.today .wd{color:var(--brand-ink);box-shadow:inset -1px 0 0 var(--line-brand)}
.wrow.rest .wb{color:var(--muted);font-weight:400}
/* 草稿页要看清「为什么这么排」和每节课的说明，不能像周视图那样省略号截断 */
.whyrow{display:flex;gap:8px;font-size:12px;color:var(--ink2);
  padding:7px 0;border-bottom:1px solid var(--line2)}
.whyrow:last-child{border-bottom:0}
.whyrow .wno{flex:0 0 14px;color:var(--muted);font-variant-numeric:tabular-nums}
.whyrow .wtxt{flex:1 1 auto;min-width:0;line-height:1.55;word-break:break-word}
.wrow.dwk .wb em{white-space:normal;overflow:visible;text-overflow:clip;line-height:1.5}
.override{display:flex;align-items:center;gap:6px;font-size:12px;
  color:var(--muted);margin-top:10px;line-height:1.5}
.override input{width:16px;height:16px;accent-color:var(--brand)}
/* 表单里的开关：纯 CSS，状态由 input:checked 驱动，提交时跟着表单走。
   和「我的」页那个 .sw 不一样——那个走 data-act 调原生，这个必须能被 submit。 */
.tsw{position:relative;display:inline-block;width:46px;height:26px;
  flex:0 0 46px;cursor:pointer}
.tsw input{position:absolute;inset:0;width:100%;height:100%;margin:0;
  opacity:0;cursor:pointer;z-index:1}
.tsw i{position:absolute;inset:0;border-radius:999px;
  background:var(--line-strong);transition:background .16s;pointer-events:none}
.tsw i::after{content:"";position:absolute;left:3px;top:3px;width:20px;height:20px;
  border-radius:50%;background:var(--ink-3);
  transition:transform .16s,background .16s}
.tsw input:checked + i{background:var(--ok)}
.tsw input:checked + i::after{transform:translateX(20px);background:var(--bg)}
.tsw input:focus-visible + i{box-shadow:0 0 0 3px rgba(59,130,246,.3)}
.kvline{display:flex;justify-content:space-between;align-items:baseline;gap:12px;font-size:12px;
  color:var(--ink2);padding:7px 0;border-bottom:1px solid var(--line2)}
.kvline:last-child{border-bottom:0}
.kvline>span{flex:0 0 auto;max-width:55%}
.kvline b{font-weight:600;color:var(--ink);font-variant-numeric:tabular-nums;
  /* 长 URL / 长单词（计划的导入来源就是一条 https 链接）以前会撑破卡片，
     手机上更明显：右侧直接顶出屏幕。min-width:0 让 flex 子项能收缩，
     overflow-wrap 让它在任意位置断行，而不是整段挤成一条。 */
  flex:1 1 auto;min-width:0;overflow-wrap:anywhere;text-align:right}
/* ---- 训练小组：一组一张卡 ----
   原来是一行一条（组名 + 一句「本周第 N/M 名」）。三个组叠在一起是三条
   同构的细线，看完只知道「我有三个组」，不知道每个组里我过得怎么样。
   一组一卡，卡上回答三件事：这个组多大、我在里面第几、我在这儿拿到了什么。 */
.gcard{display:block;padding:16px;margin-bottom:12px;text-decoration:none;
  color:inherit;background:var(--surface);border:1px solid var(--line);
  border-radius:var(--r-3)}
.gcard:last-child{margin-bottom:0}
.gcard:active{background:var(--surface-2)}
.gc-h{display:flex;align-items:center;gap:8px}
.gc-n{flex:1 1 auto;min-width:0;font-size:var(--fs-title,16px);font-weight:600;
  color:var(--ink);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.gc-h .chev{flex:0 0 auto;color:var(--muted);font-size:15px}
/* 概述一行：几个人、全组这周跑了多少。名次放下一行单独说，不挤在这 */
.gc-m{margin:3px 0 0;font-size:var(--fs-cap,12px);color:var(--ink-3);
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
/* 我在这组的位置：左边名次、右边里程（里程是这一屏的第二个大数字） */
.gc-me{display:flex;align-items:baseline;gap:8px;margin-top:9px}
.gc-me .rk{font-size:var(--fs-body,14px);font-weight:600;color:var(--ink);
  white-space:nowrap}
.gc-me .rk i{font-style:normal;font-weight:400;font-size:var(--fs-micro,11px);
  color:var(--ink-3);margin-left:6px}
.gc-me .km{margin-left:auto;font-size:var(--fs-title,16px);font-weight:600;
  color:var(--brand-ink);font-variant-numeric:tabular-nums}
.gc-me .km i{font-style:normal;font-size:var(--fs-micro,11px);font-weight:400;
  color:var(--ink-3);margin-left:2px}
/* 目标：一条 3px 进度 + 一行小字。没有目标就整块不出现（不留空条） */
.gc-goal{margin-top:9px}
.gc-goal .bar{height:3px;border-radius:2px;background:var(--line);overflow:hidden}
.gc-goal .bar>i{display:block;height:100%;border-radius:2px;background:var(--brand)}
.gc-goal p{margin:5px 0 0;font-size:var(--fs-micro,11px);color:var(--ink-3)}
/* 成就：六件衫画满六个位置（没拿到的空心），右边挂探索徽章。
   只画拿到的那几件，就看不出「这组里我还有几件没拿到」。 */
.gc-hon{display:flex;align-items:center;gap:3px;margin-top:11px;padding-top:10px;
  border-top:1px solid var(--line2)}
.gc-hon .jsh{width:19px;height:19px}
.gc-hon .hn{margin-left:5px;font-size:var(--fs-micro,11px);font-weight:600;
  color:var(--ink-2);white-space:nowrap}
.gc-hon .jx{width:17px;height:17px;margin-left:auto;color:var(--brand-ink)}
.gc-hon .jsh.off + .jsh.off{margin-left:0}
.rank{display:flex;align-items:center;gap:9px;min-height:56px;padding:0;
  border-bottom:1px solid var(--line2)}
.rank:last-child{border-bottom:0}
.rank .no{flex:0 0 22px;font-size:12px;color:var(--muted);
  font-variant-numeric:tabular-nums}
/* 名字不再吃掉全部剩余宽度：flex 让名字紧贴图标，里程用 margin-left:auto 顶到右边。
   之前 .nm 是 1 1 auto，图标被推到最右侧，看着像「名字和徽章各在一头」。 */
.rank .nm{flex:0 1 auto;min-width:0;font-size:14px;color:var(--ink2);
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.rank .sub{font-size:11px;color:var(--muted);margin-left:5px}
/* 名字后面的标记位：只放图形（衫 + 探索徽章），不放文字。
   单独一层是为了不参与 .nm 的省略号——名字太长时截名字，图标不能被截掉。 */
.rank .mk{flex:0 0 auto;display:flex;align-items:center;gap:3px}
/* 15px：比名字的字号略大一点，才能在 14px 的字旁边看出是件衣服 */
.rank .jr{width:15px;height:15px}
.rank .km{flex:0 0 auto;margin-left:auto;font-size:14px;font-weight:600;
  color:var(--ink);font-variant-numeric:tabular-nums}
/* 单位不省：「42.3」单独一行是跑量还是配速、是公里还是英里，全靠猜。
   数字用 600，单位退成 11px 的 --ink-3——单位是注解，不是数据。 */
.rank .km i{font-style:normal;font-size:var(--fs-micro,11px);font-weight:400;
  color:var(--ink-3);margin-left:2px}
.rank.me{background:var(--brand-soft);border-radius:10px;margin:0 -8px;padding:0 8px}
/* 榜单被截到前 10 时，我和前 10 之间那一行省略号：不是数据，是「这里断了」。
   不给它 56px 行高，否则空出一块，看着像缺了第 11 名。 */
.rk-gap{display:flex;align-items:center;justify-content:center;height:24px;
  color:var(--ink-3);font-size:12px;letter-spacing:2px}
/* 「完整榜单」这类区块末尾的唯一动作：占满一行，和上面的榜单同宽 */
.btn.full{display:flex;width:100%;box-sizing:border-box}
.chal{padding:10px 0;border-bottom:1px solid var(--line2);display:block;
  color:inherit;text-decoration:none}
.chal:last-child{border-bottom:0}
.chal:active{opacity:.85}
.chal .t{font-size:14px;font-weight:600;color:var(--ink);display:flex;
  align-items:center;gap:8px}
/* 赛事卡整张可点：右侧 › 是唯一的「这里能进去」的线索 */
.chal .t .chev{margin-left:auto;color:var(--ink-3);font-size:15px;line-height:1}
.chal .m{font-size:11px;color:var(--muted);margin-top:3px}
/* 赛事详情里「已达成」的日期：绿、小、不换行，挂在名字后面 */
.rank .done{font-size:var(--fs-micro,11px);color:var(--ok);white-space:nowrap}
.bar{height:5px;border-radius:3px;background:var(--line2);margin-top:7px;overflow:hidden}
.bar i{display:block;height:100%;background:var(--brand);border-radius:3px}
.bar.done i{background:var(--ok)}
/* 无框区块：组页里除了「远征」那张入口，其余数据块都直接铺在页面上。
   每条卡都有 1px 边框 + 圆角 + 内阴影，六个区块叠起来就是一堵墙；
   数据本身有分隔线，不需要再给它们各发一个盒子。
   左边留 11px 是为了和区块标题对齐——标题前面有 3px 竖条 + 8px 间距，
   正文不缩进的话，榜单行会比「本周榜」这几个字明显靠左，看着像没对齐。 */
.flat{padding:2px 0 2px 11px}
/* 折叠：一年用一次的（建赛事、换邀请码）默认收起，行本身当标题用。
   summary 去掉默认三角，换成右侧一个会转的 ›，展开与否一眼能看出来。 */
.fold{border-top:1px solid var(--line2);margin-top:12px}
/* 卡片后面紧跟的折叠入口（组列表底部的「再加入一个组」）要再让开一点：
   12 是卡与卡的距离，卡片和「下一块」之间该是 20。 */
.fold-gap{margin-top:20px}
/* 卡后面紧跟一句说明时别贴着卡边 */
.card+.note{margin-top:12px}
.fold>summary{list-style:none;cursor:pointer;display:flex;align-items:center;
  gap:8px;min-height:44px;font-size:12px;color:var(--brand-ink)}
.fold>summary::-webkit-details-marker{display:none}
.fold>summary .fx{margin-left:auto;color:var(--muted);transition:transform .15s}
.fold[open]>summary .fx{transform:rotate(90deg)}
/* 折叠块里的正文（不给的话表单会贴着分隔线，还没有左右留白） */
.foldbody{padding:2px 0 10px}
/* 不可逆动作前的确认勾选：44 高、整行可点 */
.ckline{display:flex;align-items:center;gap:9px;min-height:44px;
  font-size:var(--fs-cap,12px);color:var(--ink-2);cursor:pointer}
.ckline input{width:18px;height:18px;margin:0;flex:0 0 auto;
  accent-color:var(--brand)}
/* 展开态的「再加一个 / 建一个」是个入口标题，不是「更多」小尾巴：
   提到正文档、改用正文色，并给下面卡片留出呼吸。 */
.fold-lg>summary{font-size:var(--fs-body,14px);font-weight:600;color:var(--ink);
  padding-bottom:8px}
.fold-lg>summary .fx{color:var(--ink-3)}
/* 数据源折叠：四家并排的小圆标 + 一句状态，收起来只占一行。
   颜色只做「这是谁」的标识，状态交给右下角那个点 —— 一屏里四块品牌色已经
   够花了，再用底色表达状态会看不清。 */
.srcfold{border-top:0;margin-top:0}
/* 摘要行自己就是一张卡（和下面的 `.row` 同一套盒模型）：不用 .card 包一层，
   否则行卡套在卡里，边框叠边框，看着像画坏了。 */
.srcfold>summary{position:relative;list-style:none;cursor:pointer;display:flex;
  align-items:center;gap:12px;min-height:64px;padding:10px 14px;color:inherit;
  background:var(--surface);border:1px solid var(--line);border-radius:14px;
  box-shadow:var(--shadow)}
.srcfold>summary::-webkit-details-marker{display:none}
.srcfold[open]>summary{margin-bottom:8px;border-color:var(--line-brand)}
.srcstack{display:flex;align-items:center;flex:0 0 auto}
.bmark{position:relative;display:inline-flex;flex:0 0 auto}
.bmark+.bmark{margin-left:7px}
.bmark>i{position:absolute;right:-1px;bottom:-1px;width:8px;height:8px;
  border-radius:50%;background:var(--muted);border:2px solid var(--surface)}
.bmark>i.ok{background:var(--ok)}
.srctext{min-width:0;flex:1;font-size:var(--fs-body,14px);font-weight:600;
  color:var(--ink)}
.srctext em{display:block;font-style:normal;font-size:11px;font-weight:400;
  color:var(--ink-3);margin-top:3px}
.row .ic.brand{background:none;border:0;padding:0;overflow:visible}
.row .ic.brand svg{display:block;border-radius:50%}
/* 设置项一行一个：左边名字、右边控件，没有外框，只靠间距分组 */
/* 分段控件：一条胶囊槽 + 选中块。一屏里两组（粒度 / 运动类型）用同一形态，
   比两排散装 chip 更容易看出「这是单选」。 */
/* 分段控件：一条胶囊槽 + 选中块。
   宽度跟内容走（max-content），不铺满整行——铺满时四五个选项被拉得一样宽，
   看着像导航栏，反而看不出「这是一组单选」。 */
.seg{display:flex;gap:3px;background:var(--surface-2);border:1px solid var(--line);
  border-radius:var(--r-pill);padding:3px;margin-bottom:8px;width:max-content;max-width:100%}
.seg a{flex:0 1 auto;min-height:44px;display:flex;align-items:center;
  justify-content:center;border-radius:var(--r-pill);text-decoration:none;
  font-size:var(--fs-cap,12px);color:var(--ink-2);white-space:nowrap;padding:0 14px;
  border:1px solid transparent;
  transition:opacity .14s,background-color .16s,border-color .16s,color .16s}
/* 选中块用品牌色描边 + 淡底：和 `.pill.run` 同一套语义，用户不用重新学 */
.seg a.ok{background:var(--brand-soft);border-color:var(--line-brand);
  color:var(--ink);font-weight:600}
/* 历史概览：三个数在一张卡里，用竖线切成三格。 */
.ovrow{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));
  background:var(--surface);border:1px solid var(--line);box-shadow:var(--e1);
  border-radius:var(--r-3);padding:14px 0;margin:2px 0 0}
.ovc{padding:0 12px;min-width:0}
.ovc+.ovc{border-left:1px solid var(--line)}
.ovc .v{font-size:var(--fs-h1,24px);font-weight:600;letter-spacing:-.8px;
  color:var(--ink);font-variant-numeric:tabular-nums;white-space:nowrap}
.ovc .v small{font-size:var(--fs-micro,11px);font-weight:500;letter-spacing:0;
  color:var(--ink-3);margin-left:3px}
.ovc .k{margin-top:2px;font-size:var(--fs-micro,11px);color:var(--ink-3);
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
/* 周期行：左列「周期 + 状态」/ 中列「数据 + 横条」/ 右侧箭头。
   原来一行里塞「图标 + 月份·中文月 + 次数·里程·小时」，中文月和数字挤在
   一起，一列读下来完全没有对齐的边。 */
.prow{display:grid;grid-template-columns:auto minmax(0,1fr) 12px;
  align-items:center;column-gap:14px;margin-bottom:8px;padding:11px 13px;
  border-radius:var(--r-2);background:var(--surface);border:1px solid var(--line);
  text-decoration:none;color:inherit}
.prow.on{background:var(--surface-2);border-color:var(--line-brand);
  box-shadow:0 0 0 1px var(--line-brand)}
.pm{display:flex;flex-direction:column;gap:3px;white-space:nowrap;
  font-size:var(--fs-lead,15px);font-weight:600;color:var(--ink);
  font-variant-numeric:tabular-nums}
.pm i{font-style:normal;font-size:var(--fs-micro,11px);font-weight:400;color:var(--ink-3)}
.pm i.now{color:var(--brand-ink)}
.pd{min-width:0;font-size:var(--fs-cap,12px);color:var(--ink-2);
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.pb{display:block;height:4px;margin-top:7px;border-radius:999px;
  background:var(--line);overflow:hidden}
.pb i{display:block;height:100%;border-radius:999px;background:var(--brand)}
.prow .go{font-size:16px;color:var(--ink-3);line-height:1}
.prow.on .go{color:var(--brand-ink)}
/* 「月报」按钮：不能塞进 .prow（那是 <a>，套 <a> 非法），所以另起一层
   wrapper 绝对定位压在行右端，给行留出 padding-right 免得压住描述。 */
.pmwrap{position:relative}
/* 右侧要给按钮留出「右偏移 + 按钮宽 + 间隙」：padding 小于这个值，按钮就会
   压在「38.6 小时」上面（2026-12-03 用户报的重叠）。箭头在月行上省掉，
   按钮本身就是那行的动作，留着箭头反而挤。 */
.pmwrap .prow{padding-right:82px;grid-template-columns:auto minmax(0,1fr)}
.pmwrap .prow .go{display:none}
.pmbtn{position:absolute;right:10px;top:50%;transform:translateY(-50%);
  display:inline-flex;align-items:center;justify-content:center;min-height:40px;
  padding:0 12px;border-radius:999px;font-size:11px;font-weight:600;
  line-height:1.2;letter-spacing:.2px;cursor:pointer;
  background:var(--brand-soft);color:var(--brand-ink);
  border:1px solid var(--line-brand)}
/* 连续空周期合并行：虚线边一眼看出「这里没有数据但可以展开」，
   实线会和真实数据行混在一起。 */
.gap{margin:0 0 8px}
.gap>summary{display:flex;align-items:center;justify-content:space-between;
  gap:10px;min-height:44px;padding:0 13px;list-style:none;cursor:pointer;
  border:1px dashed var(--line);border-radius:var(--r-2);
  font-size:12px;color:var(--ink-3)}
.gap>summary::-webkit-details-marker{display:none}
.gap[open]>summary{border-style:solid;color:var(--ink-2)}
.gap .gx{font-size:11px;color:var(--ink-3)}
.gap[open] .gx{opacity:0}
.gap .gi{padding:6px 13px;font-size:11px;color:var(--ink-3)}
/* 设置行按 §4.7 的列表行节奏：64 高、行间一条发丝线。
   原来是 44——和按钮同高，一列下来控件几乎连成一串，看着像贴住的卡片。 */
.setrow{display:flex;align-items:center;gap:10px;min-height:64px;
  border-bottom:1px solid var(--line2)}
.setrow:last-of-type{border-bottom:0}
/* 标签列固定 52px：「转让组长」「路线共享」都是四字，44px 会折成两行。
   只钉第一个 span，后面的说明文字要能自己撑开和换行。 */
.setrow>span{font-size:12px;color:var(--muted)}
.setrow>span:first-child{flex:0 0 52px;white-space:nowrap;
  overflow:hidden;text-overflow:ellipsis}
.setrow input,.setrow select{flex:1 1 auto;min-width:0;min-height:44px;
  max-width:240px}
/* 组页的表单输入：32px 是浏览器默认，手机上又细又难点。统一 44。 */
.kvline input,.kvline select{min-height:44px;min-width:0}
.setrow>.btn,.setrow>button{flex:0 0 auto}
/* 小号只缩字号和内边距，**不缩触控高度**：34px 的按钮在手机上一半按不中，
   体检（tools/audit_ui.py，阈值 40）也是这么判的。 */
.btn.sm{min-height:44px;padding:0 12px;font-size:12px;border-radius:10px}
/* 「我的」页三个数字一行说完：它们是一句话的三个分句，不需要各发一张卡 */
.minirow{display:flex;flex-wrap:wrap;gap:4px 16px;padding:2px 0;
  font-size:12px;color:var(--muted)}
.minirow b{font-size:14px;font-weight:600;color:var(--ink);
  font-variant-numeric:tabular-nums;margin-right:2px}
/* 一行小字：把「还有谁没共享 / 谁是组长」这种备注压在榜单底下，
   不再单开一个「成员」区块——成员就是榜上那些人。 */
.tinyline{font-size:11px;color:var(--faint);margin-top:8px;line-height:1.5}
/* 本周成绩条：我第几、多少分、穿着哪件衫。一行说完，不做榜单页。 */
.sline{display:flex;align-items:baseline;flex-wrap:wrap;gap:4px 9px;
  padding:9px 0 2px}
.sline .rk{font-size:12px;color:var(--ink2);font-weight:600}
.sline b{font-size:20px;font-weight:600;color:var(--ink);
  font-variant-numeric:tabular-nums;letter-spacing:-.4px;line-height:1}
.sline b i{font-style:normal;font-size:11px;font-weight:400;
  color:var(--faint);margin-left:2px}
.sline .tt{font-size:11px;color:var(--warn);background:var(--warn-soft);
  border:1px solid var(--warn-soft);border-radius:999px;padding:1px 7px}
/* 衫：一个小色块 + 名字。六件同时出现也不会挤，因为字号压到 10.5 */
.sbit{display:inline-flex;align-items:center;gap:5px;font-size:11px;
  color:var(--muted);white-space:nowrap}
/* 9px 而不是 8px：圆点衫要在这一颗小点上画波点，8px 只能塞下 2×2 个红点，
   远看和白衫没有区别；多给 1px 就能看出「白底红点」这件事。 */
.sbit i{width:9px;height:9px;border-radius:50%;flex:0 0 9px;
  box-shadow:0 0 0 1px rgba(255,255,255,.2) inset}
.sline2{display:flex;flex-wrap:wrap;gap:4px 10px;padding:2px 0 8px}
/* Bingo 5×5。grid item 默认 min-height:auto，会被文字撑高，一行里有长任务
   时整行就会变高、格子不再方正；所以显式 min-height:0 + overflow:hidden。 */
.bgrid{display:grid;grid-template-columns:repeat(5,1fr);gap:6px;margin:2px 0 10px}
.bcell{aspect-ratio:1/1;min-height:0;overflow:hidden;border-radius:10px;padding:3px;
  border:1px solid var(--line2);background:rgba(255,255,255,.015);
  display:flex;align-items:center;justify-content:center;text-align:center;
  font-size:11px;line-height:1.3;color:var(--faint);letter-spacing:-.2px}
.bcell.on{background:var(--brand-soft);border-color:var(--line-brand);color:var(--ink)}
.bcell.free{background:var(--cyan-soft);border-color:var(--cyan-line);color:var(--cyan)}
/* 组内路线图。卡片贴边、图例压在下面一行——地图是主体，图例别抢高度。 */
.gmapcard{padding:0;overflow:hidden}
.gmap{display:block;width:100%;height:auto}
.gmap .mapsrc{font:10px/1 -apple-system,system-ui,sans-serif;fill:rgba(232,240,251,.5)}
.lgs{display:flex;flex-wrap:wrap;gap:6px 12px;padding:10px 12px 12px;
  border-top:1px solid var(--line2)}
.lgi{display:inline-flex;align-items:center;gap:5px;font-size:11px;color:var(--ink2)}
.lgi i{width:9px;height:9px;border-radius:2px;flex:0 0 9px}
.lgi b{font-weight:600;color:var(--muted)}
/* 共同跑过的格子：白色,和地图上那条白带对应 */
.lgi i.sh{background:var(--map-shared)}
/* 跨省分片：每片一个小标题 + 一张图。标题给地名和格数，
   不然三张图排下来分不清哪张是哪儿。 */
.shard-h{display:flex;align-items:baseline;justify-content:space-between;
  gap:10px;padding:14px 2px 6px;font-size:12px;font-weight:600;color:var(--ink)}
.shard-h:first-child{padding-top:2px}
.shard-h i{font-style:normal;font-size:11px;font-weight:400;color:var(--faint)}
/* setrow 的左侧标签默认会被 flex 压缩换行（「路线共／享」），有需要时钉住 */
.nowrap{white-space:nowrap;flex:0 0 auto}
/* ---- 本周荣誉：六项收成一张卡里的六行，点哪行展哪行 ----
   目标是「一屏看完六项」。所以收起态只留一行：衫型图标 + 称号 + 得主 + 颜色，
   口径和完整榜都折在展开态里。六张独立卡片收起来也有 6 圈边框和 5 个 8px 间距，
   光边距就占掉小半屏，所以并进一个容器、用分隔线分。 */
.jsh{width:28px;height:28px;display:block;flex:0 0 auto}
.jsh.lg{width:30px;height:30px}
.hintro{margin:0 0 10px;font-size:var(--fs-cap,12px);color:var(--ink-3);
  line-height:1.6}
.hintro + .hintro{margin-top:4px}
/* 「为什么叫衫」折在页尾：谈资，不该占首屏 */
.hwhy{margin:12px 0 2px;font-size:var(--fs-cap,12px)}
.hwhy>summary{display:flex;align-items:center;min-height:44px;cursor:pointer;
  color:var(--brand-ink);list-style:none}
.hwhy>summary::-webkit-details-marker{display:none}
.hwhy .hintro{margin:0 0 4px}
.honbox{background:var(--surface);border:1px solid var(--line);
  border-radius:var(--r-3);padding:0 14px;margin-bottom:10px}
.hon{border-top:1px solid var(--line2)}
.hon:first-child{border-top:0}
/* 收起态一行：56px 高，和榜单行同节奏 */
.hon>summary{list-style:none;display:flex;align-items:center;gap:9px;
  min-height:56px;padding:5px 0;cursor:pointer}
.hon>summary::-webkit-details-marker{display:none}
.hon>summary:active{opacity:.72}
.hon .hn{flex:0 0 auto;font-size:var(--fs-body,14px);font-weight:600;color:var(--ink);
  white-space:nowrap}
/* 得主：一行放不下就省略号；没得主时说原因，不能空着 */
.hon .hw{flex:1 1 auto;min-width:0;font-size:var(--fs-cap,12px);color:var(--ink-3);
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.hon .hw b{font-weight:600;color:var(--ink-2)}
.hon .chev{flex:0 0 auto;color:var(--ink-3);font-size:15px;line-height:1;
  transition:transform .16s}
.hon[open] .chev{transform:rotate(90deg)}
.hon .hbody{padding:0 0 10px 39px}
.hon .hint{margin:0 0 2px;font-size:var(--fs-cap,12px);color:var(--ink-3);
  line-height:1.5}
/* 颜色标签：称号是主标，颜色退成第二层——收起态也能看出「这是黄衫那一项」 */
.hon-tag{flex:0 0 auto;display:inline-flex;align-items:center;gap:5px;height:22px;
  padding:0 8px;border-radius:var(--r-pill);font-size:var(--fs-micro,11px);
  font-weight:600;color:var(--ink-2);background:var(--surface-2);
  border:1px solid var(--line)}
.hon-tag i{width:6px;height:6px;border-radius:50%;background:var(--c)}
/* 探索徽章那行不是衫：图标是「虚线方框 + 定位点」，和六件衫区分开。
   边框画在 SVG 里（虚线描边），不是 CSS border——这样和衣服图标同尺寸对齐。 */
.hon .jx{width:30px;height:30px;flex:0 0 auto;color:var(--brand-ink)}
/* 完整榜：人少，全部列出来。每行 32px，比自己那行用品牌色标出来 */
.hlist{list-style:none;margin:2px 0 0;padding:0}
.hlist li{display:flex;align-items:center;gap:9px;min-height:32px;
  font-size:var(--fs-body,14px);color:var(--ink2);border-top:1px solid var(--line2)}
.hlist li:first-child{border-top:0}
.hlist .n{flex:0 0 18px;font-size:var(--fs-micro,11px);color:var(--muted);
  font-variant-numeric:tabular-nums}
.hlist .a{flex:1 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;
  white-space:nowrap}
.hlist .v{flex:0 0 auto;font-weight:600;color:var(--ink);
  font-variant-numeric:tabular-nums}
.hlist li.me{color:var(--brand-ink)}
.hlist li.me .a,.hlist li.me .v{color:var(--brand-ink)}
.hlist li.win .a{font-weight:600;color:var(--ink)}

/* ---- 小组页核心数据卡（名次 + 分数 + 称号 / 六件衫徽章） ----
   参考稿的「一卡收拢核心数据」：分数是这张卡的主数，六件衫从两行文字
   压成 6 枚 28px 圆徽章。得主信息进 title 和点击后的榜单页，不再铺在首屏。 */
.scorecard{position:relative;background:
    radial-gradient(320px 180px at 88% -8%, var(--brand-soft), transparent 70%),
    var(--surface);
  border:1px solid var(--line-brand);border-radius:var(--r-3);
  padding:16px 16px 14px;margin-bottom:12px;
  box-shadow:var(--e2)}
.sc-top{display:flex;align-items:flex-start;justify-content:space-between;gap:12px}
.sc-k{display:block;font-size:var(--fs-body,14px);color:var(--ink-2)}
.sc-v{margin-top:3px;font-size:var(--fs-dsp,32px);font-weight:600;line-height:1.05;
  letter-spacing:-1px;color:var(--brand-ink);
  font-variant-numeric:tabular-nums}
.sc-v i{font-style:normal;font-size:var(--fs-title,16px);font-weight:400;
  color:var(--ink-3);margin-left:3px;letter-spacing:0}
/* 口径行：这是全页最大的数字，必须自己说清是什么分，不能让人猜。
   12（--fs-cap）是能读的最小一档，再小就成了附注。 */
.sc-note{margin-top:6px;font-size:var(--fs-cap,12px);color:var(--ink-3);
  line-height:1.45}
.sc-shirts{display:flex;align-items:center;justify-content:space-between;gap:10px;
  margin-top:14px;padding-top:13px;border-top:1px solid var(--line);
  text-decoration:none;color:inherit;min-height:44px}
.sc-badges{display:flex;align-items:center;gap:12px}
/* 徽章就是那一组衫的小号版：没拿到是空心虚线衫，拿到了是实色衫。
   原来画圆点——六个彩色圆点谁也说不清是衫还是标签，圆点衫的波点在
   小圆上又和白衫糊成一片（1/6 看着像 6 件全有）。 */
.sc-badges .jsh{width:26px;height:26px}
.sc-more{font-size:var(--fs-micro,11px);color:var(--brand-ink);white-space:nowrap}
/* 分数与称号的说明：挂在核心卡底部，一点就展开。
   用户看到「50.6 分」和「同行者」两样东西，页面上没有任何地方能确认
   它们是怎么来的——这行入口就是给这两个疑问的。 */
.scorehow{margin-top:8px;border-top:1px solid var(--line)}
.scorehow>summary{list-style:none;cursor:pointer;display:flex;align-items:center;
  gap:8px;min-height:44px;font-size:var(--fs-cap,12px);color:var(--brand-ink)}
.scorehow>summary::-webkit-details-marker{display:none}
.scorehow>summary .fx{margin-left:auto;color:var(--muted);transition:transform .15s}
.scorehow[open]>summary .fx{transform:rotate(90deg)}
.scorehow .shbody{padding:2px 0 6px}
/* 一项一份分数：名称 + 得分/权重，下面一条「我 vs 满分」的小条，
   再下面一行原始数据（我 25.6 km · 最高 42.1 km）——没有最后这行，
   「12.3/30」还是算不出为什么。 */
.sp{padding:9px 0;border-bottom:1px solid var(--line2)}
.sp:last-child{border-bottom:0}
.sp-h{display:flex;align-items:baseline;justify-content:space-between;gap:10px;
  font-size:var(--fs-cap,12px);color:var(--ink-2)}
.sp-h b{font-weight:600;color:var(--ink);font-variant-numeric:tabular-nums}
.sp-h b i{font-style:normal;font-weight:400;color:var(--ink-3);
  font-size:var(--fs-micro,11px)}
.sp .bar{margin-top:6px}
.sp-s{margin-top:4px;font-size:var(--fs-micro,11px);color:var(--muted)}
.sp-t{margin:12px 0 4px;font-size:var(--fs-cap,12px);font-weight:600;
  color:var(--ink-2)}

/* ---- 目标入口行 ----
   56px、整行可点。48px 是个尴尬的高度：它既不是「列表行 64」，也不是
   「按钮 44」，在两组网格之间谁都不属于。取 56 = 44 触控区 + 上下各 6 的留白，
   和榜单行（56）同高，视线扫下来是一条节奏。 */
.goalrow{margin-bottom:12px}
.goalrow>summary{display:flex;align-items:center;gap:10px;min-height:56px;
  padding:0 14px;list-style:none;cursor:pointer;
  background:var(--surface);border:1px solid var(--line);
  border-radius:var(--r-2);color:inherit}
.goalrow>summary::-webkit-details-marker{display:none}
.goalrow .gk{font-size:var(--fs-lead,15px);font-weight:600;color:var(--ink);
  white-space:nowrap}
/* 12 而不是 11：这行里有「建议多少 km」「完成百分之几」，是影响决策的信息，
   不是附注。用 --fs-micro 会让人以为可以跳过。 */
.goalrow .gs{font-size:var(--fs-cap,12px);color:var(--ink-3);
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.goalrow .chev{margin-left:auto;color:var(--ink-3);font-size:16px;line-height:1}
.goalrow[open]>summary{border-radius:var(--r-2) var(--r-2) 0 0;
  background:var(--surface-2)}
.goalrow .gbody{padding:2px 14px 12px;background:var(--surface-2);
  border:1px solid var(--line);border-top:0;
  border-radius:0 0 var(--r-2) var(--r-2)}
/* 还没定目标时的一键入口气：和 goalrow 同高同底，只是右边多一个按钮。
   左列两行（标题 + 建议），按钮跨两行居中；360 宽下按钮 ≤92px，
   副文用省略号兜底，不把按钮挤出去。 */
.goalcta{display:grid;grid-template-columns:minmax(0,1fr) auto;
  grid-template-rows:auto auto;column-gap:12px;align-items:center;
  min-height:56px;margin-bottom:12px;padding:8px 12px 8px 14px;
  background:var(--surface);border:1px solid var(--line);
  border-radius:var(--r-2)}
.goalcta .gk{font-size:var(--fs-lead,15px);font-weight:600;color:var(--ink);
  white-space:nowrap}
.goalcta .gs{grid-column:1;font-size:var(--fs-cap,12px);color:var(--ink-3);
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.goalcta .btn.primary{grid-column:2;grid-row:1 / 3;white-space:nowrap}

/* 小组页的「衫 / 目标 / 结对 / 预言」四行。
   类名特意用 .kvrows 而不是 .wk——.wk 已经是计划页周课表的容器，
   两处同名会让周课表被套进这里的 24px 列里，变成竖排叠字。 */
/* 两列：标签列固定 24px，内容列自适应。原来那版把三项塞进 flex 换行，
   每项语序还不一样（目标…已跑…达成 / 结对…我/他…逆袭），读起来像三句
   不相干的话。 */
.kvrows{display:grid;grid-template-columns:24px minmax(0,1fr);gap:4px 8px;
  padding:2px 0 0;font-size:var(--fs-cap,12px);color:var(--ink2);line-height:1.5}
.kvrows .k{color:var(--ink-3)}

.kvrows .v{min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.kvrows .v.wrap{white-space:normal;overflow:visible;display:flex;flex-wrap:wrap;
  gap:2px 9px}
/* 左右都要留白：只给左边距的话，「已跑 38.1」会和「达成」粘成「38.1达成」 */
.kvrows .v s{text-decoration:none;color:var(--muted);margin:0 7px}
.kvrows .v b{font-weight:600;color:var(--ink)}
.kvrows .v b.hit{color:var(--cyan)}
/* 功能入口：4 列并列小图标。数据用行、功能用图标，两类东西形态不同才好扫。
   不加卡片边框——加了就是四张大卡片，占掉一行多的高度；这里要的是「一排
   应用图标」，主体应该是图标本身。 */
/* 三列：六件衫从这个入口里去掉了（核心数据卡的徽章行就是它），
   四个入口剩三个，还按四列排会在右边留一个空洞。
   三列之后每格有 110px 宽，光放一个 34px 图标太空——所以每格升级成
   「图标 + 名字 + 一个数 + 一条进度」，它才有资格占掉这一屏的高度。 */
.qgrid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;
  padding:4px 0 12px}
.qg{display:flex;flex-direction:column;align-items:center;gap:4px;
  padding:12px 6px 10px;border-radius:var(--r-2);text-decoration:none;min-width:0;
  min-height:118px;background:var(--surface);border:1px solid var(--line)}
.qg:active{background:var(--surface-2)}
/* 没有进度条的格子：内容垂直居中，不然三格里只有它顶在上面、底下空一块 */
.qg.nobar{justify-content:center}
/* 入口图标：和 .row .ic 同一套（--surface-2 + 品牌色字形）。
   原来是青→蓝渐变 + 内发光，四个方块在暗底上像四盏小灯。 */
.qg .qi{width:40px;height:40px;border-radius:var(--r-2);display:flex;align-items:center;
  justify-content:center;font-size:20px;font-style:normal;
  background:var(--surface-2);color:var(--brand-ink);border:1px solid var(--line)}
.qg .qn{font-size:12px;font-weight:600;color:var(--ink-2);white-space:nowrap;
  max-width:100%;overflow:hidden;text-overflow:ellipsis}
/* 数值和说明：一格只说一件事（Bingo 12/25 · 1 线 / 足迹 23 格 / 远征 128/240）。
   数值 15 而不是 14——它比标签高一档，扫一眼先看到数。 */
.qg .qv{margin-top:2px;font-size:var(--fs-lead,15px);font-weight:600;color:var(--ink);
  line-height:1.1;font-variant-numeric:tabular-nums;white-space:nowrap}
.qg .qs{font-size:var(--fs-micro,11px);color:var(--ink-3);white-space:nowrap}
/* 进度条：只在「有分母」的格子里出现（Bingo / 远征）。它比再写一行字便宜，
   而且三个格子高度靠 min-height 对齐，有没有条都不影响。 */
.qg .qb{width:100%;height:3px;border-radius:2px;background:var(--line);
  margin-top:auto;overflow:hidden}
.qg .qb>i{display:block;height:100%;background:var(--brand);border-radius:2px}
/* 邀请码 + 复制：空榜那一块要能直接把码发出去，不用先钻进设置页 */
.invrow{display:flex;align-items:center;gap:10px;margin-top:10px}
.invrow .iv{font-size:var(--fs-lead,15px);font-weight:600;letter-spacing:1.6px;
  color:var(--ink);font-variant-numeric:tabular-nums}
/* ---- 动态：一条活动一张卡 ----
   原来是一行一条：色点 + 昵称 + 「4.7 km · 26:41 · 爬升 32 m」+ 日期。
   十八行叠起来像一张流水账，读不出「这次跑得怎么样」，评论还挤成一个小数字。
   现在一条一卡：谁 / 多少（大字）/ 距离标尺 / 三项数据 / 最新三条评论。 */
/* 卡片本身**不再是链接**：里面现在有评论表单和 details，
   <a> 里嵌 form 是非法结构，点输入框会触发跳转。 */
.acard{display:block;padding:13px 14px;margin-bottom:10px;
  color:inherit;background:var(--surface);border:1px solid var(--line);
  border-radius:var(--r-3)}
.acard:last-child{margin-bottom:0}
.ac-h{display:flex;align-items:center;gap:7px;min-width:0}
.fd{width:8px;height:8px;flex:0 0 auto;border-radius:50%;
  box-shadow:0 0 0 1px rgba(255,255,255,.2) inset}
.ac-n{font-size:var(--fs-body,14px);font-weight:600;color:var(--ink);
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0}
.ac-h .fk{font-style:normal;flex:0 0 auto;font-size:var(--fs-micro,11px);
  color:var(--muted)}
.ac-d{flex:0 0 auto;margin-left:auto;font-size:var(--fs-micro,11px);
  color:var(--faint);white-space:nowrap}
/* 主数字：距离。这一屏只有一个 32 的字（和核心数据卡的分数同档） */
.ac-km{font-size:var(--fs-dsp,32px);font-weight:600;color:var(--ink);
  line-height:1;letter-spacing:-1px;font-variant-numeric:tabular-nums}
.ac-km i{font-style:normal;font-size:var(--fs-cap,12px);font-weight:400;
  color:var(--ink-3);margin-left:4px;letter-spacing:0}
/* 剪影 + 数据：左图右字。图 72 是「能看清形状」的下限，
   再小就只剩一团墨点；右侧两行（大数字 + 元信息）刚好和图等高。 */
.ac-mid{display:flex;align-items:center;gap:12px;margin-top:12px}
/* 轨迹剪影：浅底方块 + 成员色折线。底色比卡片亮一档，线才浮得出来 */
/* 88 而不是 72：轨迹的形状细节（小弯、折返的尖角）在 72 里会被压成
   「一条折线」，88 才看得出这是条真实的路线。 */
.ac-tr{width:88px;height:88px;flex:0 0 auto;border-radius:var(--r-2);
  background:var(--surface-2);border:1px solid var(--line2);
  padding:7px;box-sizing:border-box}
.ac-tr polyline{fill:none;stroke-width:2.4;stroke-linejoin:round;stroke-linecap:round}
/* 没有 GPS 的活动（室内/器械）或旧数据：占位方块，写「无轨迹」而不是画假线。
   画一条装饰性曲线会让人以为那是他的路线。 */
/* 占位用虚线框：视觉上像「这里本该有张图」，而不是一个空方块 */
.ac-ph{width:88px;height:88px;flex:0 0 auto;border-radius:var(--r-2);
  background:transparent;border:1px dashed var(--line-strong);
  display:flex;align-items:center;justify-content:center;
  font-size:var(--fs-micro,11px);color:var(--muted)}
.ac-body{flex:1 1 auto;min-width:0}
/* 元信息一行：时长 · 平均配速 · 爬升。放不下就省略，不折行——
   折行会让同一屏里卡片高度参差。 */
.ac-sub{margin:7px 0 0;font-size:var(--fs-cap,12px);color:var(--ink-3);
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap;
  font-variant-numeric:tabular-nums}
/* 最新三条评论：昵称淡一点、内容亮一点，一行一条，超出省略 */
.ac-c{margin-top:12px;padding-top:2px;border-top:1px solid var(--line2)}
/* 评论：收起时一行（最新一条 + 「共 N 条 ›」），点开在卡片里展开全部。
   44 高是因为它是个可点区，和站内其它行同一档。 */
.ac-cm>summary{display:flex;align-items:center;gap:8px;min-height:44px;
  list-style:none;cursor:pointer;font-size:var(--fs-cap,12px)}
.ac-cm>summary::-webkit-details-marker{display:none}
.ac-sumline{flex:1 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;
  white-space:nowrap;color:var(--ink2)}
.ac-sumline b{font-weight:600;color:var(--ink-3);margin-right:5px}
.ac-sumline em{font-style:normal;font-size:15px;vertical-align:-1px}
.ac-sumline.none{color:var(--muted)}
.ac-cnt{flex:0 0 auto;color:var(--brand-ink);white-space:nowrap}
/* 展开态：摘要行只剩「收起」，评论摘要和「去留一句」都该让位给下面的内容 */
.ac-cm>summary .ac-cnt.up{display:none}
.ac-cm[open]>summary{justify-content:flex-end}
.ac-cm[open]>summary .ac-sumline{display:none}
.ac-cm[open]>summary .ac-cnt:not(.up){display:none}
.ac-cm[open]>summary .ac-cnt.up{display:inline}
.ac-cb{padding:0 0 6px}
/* 卡片内的「说一句」：输入框 + 发，一行 */
.ac-say{display:flex;align-items:center;gap:8px;margin-top:4px}
/* 这里**不能用 width:100%**：.cm-in 的 100% 在 flex 里会反过来把容器撑开
   （百分比宽度 + flex-basis:auto 的循环依赖），评论一展开卡片就比屏幕宽，
   出现横向滚动。basis 归零、靠 flex-grow 填满才是可缩的。 */
.ac-say .cm-in{flex:1 1 0;width:auto;min-width:0}
.ac-say button{flex:0 0 auto}
.ac-c p{margin:0 0 5px;font-size:var(--fs-cap,12px);color:var(--ink2);
  line-height:1.5;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ac-c p:last-child{margin-bottom:0}
.ac-c p b{font-weight:600;color:var(--ink-3);margin-right:5px}
.ac-c p em{font-style:normal;font-size:15px;vertical-align:-1px}
.ac-c .ac-more{display:block;margin-top:7px;font-size:var(--fs-micro,11px);
  color:var(--brand-ink)}
.ac-c .none{font-size:var(--fs-cap,12px);color:var(--muted)}
/* 评论：表情一排按钮 + 一句话输入 */
.erow{display:flex;gap:6px;flex-wrap:wrap;padding:2px 0 8px}
.eform{margin:0}
.ebtn{font-size:20px;line-height:1;padding:7px 10px;min-width:44px;
  min-height:44px;border-radius:10px;
  border:1px solid var(--line2);background:rgba(255,255,255,.02);cursor:pointer}
.ebtn:active{background:var(--brand-soft);border-color:var(--line-brand)}
/* 每行至少 44：有 › 的那条是 44 高的点击区，不统一的话同一屏里
   评论行的行高会一条高一条矮，看着像漏了内边距。 */
.cm{display:flex;align-items:center;gap:7px;min-height:44px;padding:7px 0;
  border-bottom:1px solid var(--line2);font-size:12px;color:var(--ink2);
  flex-wrap:wrap}
.cm:last-child{border-bottom:0}
.cm b{font-size:12px;font-weight:600;color:var(--ink);white-space:nowrap}
.cm .ce{font-size:16px;line-height:1}
/* 评论正文：昵称 + 内容，占满剩余宽度，长句自然折行 */
.cm-b{flex:1 1 auto;min-width:0;display:flex;align-items:baseline;gap:7px;
  flex-wrap:wrap}
/* 自己的评论才有这个 ›：40×44 的点击区，折起来比直接摆删除按钮安全得多 */
.cm-more{flex:0 0 auto;margin-left:auto}
.cm-more>summary{width:40px;height:44px;display:flex;align-items:center;
  justify-content:center;list-style:none;cursor:pointer;color:var(--muted);
  font-size:15px;transition:transform .16s}
.cm-more>summary::-webkit-details-marker{display:none}
/* 铅笔图标不旋转：转 90° 的铅笔是歪的，只换颜色表示「已展开」 */
.cm-more[open]>summary{color:var(--brand-ink)}
/* 展开后独占一行，别挤在评论右边 */
.cm-more[open]{flex:1 1 100%;margin-left:0}
/* 展开后箭头**浮回评论行的右侧**（绝对定位，不占流）。
   留在流里的话，它那 44 高的点击区会在评论和操作区之间顶出一条空缝，
   而且看着像多出一个孤立的行。 */
.cm-more[open]{position:relative}
.cm-more[open]>summary{position:absolute;right:0;top:-38px;
  width:40px;height:36px;font-size:var(--fs-cap,12px)}
.cm-act{margin:2px 0 0;padding:10px 12px;
  border-radius:var(--r-1);background:var(--surface-2)}
/* 编辑区顶上那一行「编辑这条评论」：原来的 › 点开只有一个输入框，
   用户不知道这是编辑、还以为在评论「这条评论本身」。 */
.cm-ed{font-size:var(--fs-cap,12px);font-weight:600;color:var(--ink-3);
  margin:0 0 8px}
/* 编辑区里的表情条：和输入框是一组，压紧一点，别把卡片撑高半屏 */
.cm-act .erow{gap:5px;padding:7px 0 0}
.cm-act .ebtn{min-width:40px;padding:5px 8px;font-size:16px}
/* 发言表单：输入 + 发一行，表情插在下面。表情是「插进光标」不是「直接发」 */
.sayf{margin:0}
.sayf .erow{padding:7px 0 0}
/* 编辑框：44 高、占满宽度，和站内其它输入框同一套 */
.cm-in{width:100%;min-height:44px;padding:0 12px;box-sizing:border-box;
  border-radius:var(--r-1);border:1px solid var(--line);
  background:var(--surface);color:var(--ink);font-size:var(--fs-body,14px)}
.cm-in:focus{outline:none;border-color:var(--line-brand)}
/* 保存和删除并排：它们是一组操作，竖排会各占一行 */
.cm-act .pager{margin:8px 0 0;justify-content:flex-start;gap:8px}
/* 计划编辑：一行一天（左日期 / 中类型 / 右里程与时长）。
   手机上宽度紧，用 flex 固定前两列、只让数字输入弹性收缩。 */
/* 计划编辑：一行一天。用 grid 而不是 flex——select 的固有宽度由最长选项决定，
   flex 收缩时它会把后面的输入框挤出卡片；grid 的 minmax(0,1fr) 才是真的可缩。 */
/* 计划编辑：一天一块，两行堆叠（上：日期 + 类型；下：数值）。
   试过 flex/grid/table 三种横排，select 的固有宽度都会在 360 宽的手机上把
   输入框挤出卡片；堆成两行最笨但绝对不会溢出，手指也更好点。 */
/* 计划编辑行：独立类名 .ped-row，避免与历史页周期行 .prow 冲突 */
.ped-row{padding:12px 0;border-bottom:1px solid var(--line2)}
.ped-row:last-child{border-bottom:0}
.ped-row .p1{display:flex;align-items:center;justify-content:space-between;gap:10px}
.ped-row .p1 b{font-size:14px;color:var(--ink);font-weight:600}
.ped-row .p1 b span{font-size:11px;color:var(--muted);margin-left:6px;font-weight:400}
.ped-row .p1 select{width:124px;flex:0 0 124px;padding:6px 8px;font-size:12px}
.ped-row .p2{display:flex;align-items:center;gap:7px;margin-top:8px}
.ped-row .p2 input[type=number]{flex:1 1 auto;min-width:0;padding:8px 10px;
  font-size:14px;text-align:center}
.ped-row .p2 .unit{flex:0 0 auto;font-size:12px;color:var(--muted)}
.ped-row .pinfo{font-size:12px;color:var(--muted);margin-top:6px}
.ped-row.past{opacity:.5}
.ped-row.cur{background:var(--brand-soft);border-radius:14px;
  margin:0 -10px;padding:12px 10px}
/* 整块可点的计划条：点击面积从「一个小链接」扩到整张卡。
   里面的排版全交给 .rc-plan 的 flex，这里只负责别把链接样式漏进去。 */
a.rc-plan-link{display:block;color:inherit;text-decoration:none;cursor:pointer;
  -webkit-tap-highlight-color:transparent;transition:border-color .16s}
a.rc-plan-link:active{transform:scale(.997)}
a.rc-plan-link:focus-visible{outline:2px solid var(--line-brand);outline-offset:2px}
a.rc-plan-link .chev{flex:0 0 auto;font-size:20px;line-height:1;color:var(--muted);
  opacity:.65;margin-left:2px}
/* 表单里的数字输入统一收窄：默认宽度会把卡片撑破（手机上尤其明显） */
.kvline b{flex:1 1 auto;min-width:0;display:flex;justify-content:flex-end;align-items:center}
.kvline input[type=number]{width:88px;min-width:88px;padding:5px 6px;
  font-size:12px;text-align:center}
.kvline input[type=checkbox]{width:20px;height:20px;min-width:0;
  accent-color:var(--brand)}
@media(max-width:380px){
  /* 只有普通 .grid 退成单列；.acts 是 68px 的紧凑卡，360 宽下两列仍放得下，
     退成单列会让「我的」页凭空多出 4 行、又变回长列表。 */
  .grid{grid-template-columns:1fr}
  .big{font-size:32px}
}
@media(max-width:340px){.acts{grid-template-columns:1fr}}

/* 存储体检（独立页 `/storage`）。只读面板：表格 + 两个按钮，
   不出现任何删除动作。 */
.stor-top{display:block}
.stor-total{font-size:24px;font-weight:600;letter-spacing:-.4px;
  font-variant-numeric:tabular-nums}
.stor-rows{margin-top:10px;display:flex;flex-direction:column}
.stor-row{display:grid;grid-template-columns:1fr auto;gap:2px 10px;
  padding:8px 0;border-top:1px solid var(--line);align-items:baseline}
.stor-row .n{font-size:14px}
.stor-row .v{font-size:14px;font-weight:600;font-variant-numeric:tabular-nums}
.stor-row .d{grid-column:1/-1;font-size:11px;color:var(--ink-3);line-height:1.5}
.stor-tag{display:inline-block;margin-left:6px;padding:0 6px;border-radius:999px;
  font-size:11px;background:var(--surface-2);color:var(--ink-3)}
.stor-tag.cache{background:var(--brand-soft);color:var(--brand-ink)}
.stor-tag.stale{background:var(--brand-soft);color:var(--brand-ink);font-weight:600}
.stor-act{display:flex;gap:8px;margin-top:12px;flex-wrap:wrap}
.stor-hint{margin-top:10px;font-size:11px;color:var(--ink-3);line-height:1.6}
.stor-days{display:flex;gap:6px;align-items:center;flex-wrap:wrap;
  margin-top:10px;font-size:11px;color:var(--ink-3)}
.stor-chip{display:inline-flex;align-items:center;min-height:40px;font:inherit;
  font-size:12px;padding:0 12px;border-radius:999px;
  background:var(--surface-2);color:var(--ink-2);border:1px solid var(--line);
  cursor:pointer}
.stor-chip.on{background:var(--brand-soft);color:var(--brand-ink);
  border-color:var(--line-brand);font-weight:600}
.stor-picks{margin-top:10px;display:flex;flex-direction:column}
.stor-pick{display:flex;gap:10px;align-items:flex-start;padding:9px 0;
  border-top:1px solid var(--line)}
.stor-pick input{width:18px;height:18px;margin:2px 0 0;flex:none;
  accent-color:var(--brand)}
.stor-pick .t{display:flex;flex-direction:column;gap:3px;min-width:0}
.stor-pick .t b{font-size:14px;font-weight:500}
.stor-pick .t span{font-size:11px;color:var(--ink-3);line-height:1.5}
.btn.danger.armed{background:var(--bad);color:var(--ink-inv, #fff);
  border-color:transparent;font-weight:600}
/* 轻入场：切换页面时各段只做 3px 上浮 + 淡入（不牵扯布局尺寸，滚动条不会跳）。
   一屏内很多段时是一次性同时开始，不做逐段延迟——延迟多了反而显得慢。 */
@keyframes rc-in{from{opacity:0;transform:translateY(3px)}to{opacity:1;transform:none}}
.sec{animation:rc-in .2s ease-out both}
@media (prefers-reduced-motion: reduce){
  *,*::before,*::after{transition-duration:0s!important;animation-duration:0s!important}
}
/* 「我的」页里的开关行用 <button> 提交表单（不带 data-act，点击即切）。
   必须放在 ui.CSS 里：放进 DASH_FIX 的话普通页面拿不到，按钮会退回默认居中/窄宽。 */
.fm-form{display:block;margin:0}
button.row{width:100%;font:inherit;text-align:left;appearance:none;-webkit-appearance:none}
""" + BR.BRAND_CSS + SC.SCREEN_CSS

# 看板是独立的宽版 HTML：在 App 里强制单列/收紧留白，别让三栏挤成一小坨。
DASH_FIX = """
.wrap{max-width:820px;padding:0 14px calc(30px + env(safe-area-inset-bottom))}
.top{margin:0 0 14px}
.top h1{font-size:20px}
.hero,.two{grid-template-columns:1fr}
.metrics{grid-template-columns:repeat(3,minmax(0,1fr))}
table{display:block;overflow-x:auto;white-space:nowrap}
/* nav 挂在 <body> 下（不是 .wrap 里），本身已经是整屏宽；
   以前用 -14px 抵消 .wrap 的内边距，结果在 body 上反而多出 14px，
   整页能横向拖动一小截。 */
#gc-nav{margin:0 0 16px;padding:8px 14px;position:sticky;top:0;z-index:99;
  background:var(--surface,var(--bg));border-bottom:1px solid var(--line,var(--line-brand));
  display:flex;gap:7px;align-items:center;flex-wrap:wrap;
  font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif}
#gc-nav a,#gc-nav span,#gc-nav button{font-size:12px;text-decoration:none;
  display:inline-flex;align-items:center;justify-content:center;min-height:40px;padding:0 12px;
  border-radius:999px;background:var(--surface-2,var(--surface));border:1px solid var(--line,var(--line-brand));
  color:var(--ink);font-family:inherit;cursor:pointer;white-space:nowrap}
#gc-nav a.back{border:0;background:none;color:var(--brand-ink,var(--blue));font-weight:600;padding-left:0}
#gc-nav button{background:var(--brand-soft,var(--blue-soft));border-color:var(--line-brand);
  color:var(--brand-ink,var(--blue));font-weight:600}
#gc-nav span.off{opacity:.38}
#gc-nav input{font-size:12px;min-height:40px;padding:0 10px;border:1px solid var(--line,var(--line-brand));
  border-radius:10px;background:var(--surface-2,var(--surface));color:var(--ink);font-family:inherit}
#gc-nav form{display:inline-flex;gap:6px;align-items:center;margin:0}
#gc-nav .tag{margin-left:auto;border:0;background:none;color:var(--ink-3,var(--muted));min-height:auto;padding:0}
"""

# AI 页自带完整 CSS，只统一最大宽度与底部安全区；不再覆盖卡片阴影或注入旧蓝标。
AI_FIX = """
.wrap{max-width:820px;padding:0 16px calc(30px + env(safe-area-inset-bottom))}
.top{padding-top:16px;margin-bottom:12px}
""" + BR.BRAND_CSS

BRIDGE_JS = """<script>
(function(){
  if (window.__gcUI) return;
  window.__gcUI = true;
  document.addEventListener('click', function(e){
    var n = e.target;
    while (n && n !== document) {
      if (n.getAttribute) {
        var aid = n.getAttribute('data-aid');
        if (aid) { if (window.GC && GC.activity) GC.activity(aid); return; }
        var act = n.getAttribute('data-act');
        if (act) {
          /* 有原生桥就拦掉 <a href> 的默认跳转：导航按钮既要唤起高德 App，
             不能同时又开一次网页。桌面浏览器没有 GC，保留 href 兜底。
             只拦链接本身，别把表单里按钮的 submit 一并取消掉。 */
          if (window.GC && GC.action) {
            if (n.getAttribute('href')) e.preventDefault();
            GC.action(act);
          }
          return;
        }
      }
      n = n.parentNode;
    }
  }, false);
  /* 宽屏 / 横屏由 CSS 媒体查询自动铺成五面板，不再放按钮：倾斜手机时
     系统已经给了旋转入口，App 再放一个横屏按钮只会重复，而且强制
     requestedOrientation 还会额外弹出一次系统旋转提示。 */
  /* 同页参数变化（日期 / 筛选 / 分页）一律 replace：不往历史栈堆条目，
     返回键才能保持「二级页 → 所属 tab → 今日 → 退出」这条单一链路。 */
  document.addEventListener('click', function(e){
    var t = e.target, a = null;
    if (t && t.closest) a = t.closest('a[data-nopush]');
    if (!a) return;
    var href = a.getAttribute('href');
    if (!href) return;
    e.preventDefault();
    location.replace(href);
  }, false);
  document.addEventListener('submit', function(e){
    var f = e.target;
    if (!f || !f.hasAttribute || !f.hasAttribute('data-nopush')) return;
    e.preventDefault();
    var qs = new URLSearchParams(new FormData(f)).toString();
    location.replace((f.getAttribute('action') || location.pathname) + (qs ? '?' + qs : ''));
  }, false);
})();
</script>"""


def esc(v) -> str:
    return html.escape(str(v if v is not None else ""), quote=True)


def coverage() -> dict:
    """只读本地库：日汇总 / 活动各自的覆盖范围。不联网。"""
    from . import appapi as A

    cov = {"first": "", "last": "", "days": 0, "activities": 0,
           "act_first": "", "act_total": 0, "recent": []}
    try:
        d = A.days_index(14)
        if d.get("ok"):
            cov.update(first=d.get("first") or "", last=d.get("last") or "",
                       days=d.get("count") or 0, activities=d.get("activities") or 0,
                       recent=d.get("items") or [])
        a = A.activities(None, None, None, 1, 0)
        if a.get("ok"):
            cov["act_first"] = a.get("start") or ""
            cov["act_total"] = a.get("total") or 0
    except Exception:
        pass                       # 空库也照常出页面
    return cov


# 备案信息：工信部 ICP 与公安联网备案。法规要求网站在底部**可见并把备案号
# 链接到官方查询页**；移动应用备案同理，所以 App 页脚也放一份（审核会看）。
# 换主体/换域名时只改这里，页脚与「关于」两处同时生效。
BEIAN_ICP = ("陕ICP备2026035445号-1", "https://beian.miit.gov.cn/")
# App 备案是独立的一条记录（同一主体的 -2A），应用商店与通管局核查时看这个。
BEIAN_APP = ("陕ICP备2026035445号-2A", "https://beian.miit.gov.cn/")
BEIAN_POLICE = ("陕公网安备61019002004543号",
                "https://beian.mps.gov.cn/#/query/webSearch?code=61019002004543")


def beian_html(cls: str = "rc-beian", labels: bool = False) -> str:
    """备案那一行，只出现在「我的 → 关于」。

    `labels=True` 时三条各带一个标签，一眼分得清哪个是网站、哪个是 App、
    哪个是公安。页脚不再放备案号，只留品牌图标 + 版权。
    """
    items = (("网站备案", BEIAN_ICP), ("App 备案", BEIAN_APP),
             ("公安备案", BEIAN_POLICE))

    def link(item) -> str:
        num, url = item
        return f'<a href="{esc(url)}" target="_blank" rel="noopener">{esc(num)}</a>'

    if labels:
        rows = "".join(f'<div><span>{esc(lab)}</span> {link(it)}</div>'
                       for lab, it in items)
        return f'<div class="{cls} labeled">{rows}</div>'
    return f'<div class="{cls}">' + '<span>·</span>'.join(link(it) for _, it in items) + '</div>'



def page(kicker: str, title: str, lede: str, body: str,
         chips: str = "", foot: str = "数据只保存在本机，不上传任何第三方。",
         back: tuple[str, str] | None = None, action: str = "",
         screen: bool = False, css: str = "", head_bg: str = "") -> str:
    """所有 tab 页与二级页的统一外壳。

    `back` 只给二级页（/view、/files）用：一级 tab 之间靠底部导航切换，
    页内不再放返回链接，避免和底部 tab 形成两条并行导航。
    `action` 是页头右上角那个单动作按钮的 HTML（今日页放「分享/出图」）——
    低频但常用的动作放这儿，比在正文里占一整张卡片划算得多。
    `screen=True` 是 0.6.7 起「首屏即一页大屏」用的紧凑页头：去掉副标题、
    压低标题与留白，把视觉重心让给 main 里的 `.rc-hero`。
    `css` 是这一页独有的样式（远征页的衬线字体），追加在公共样式之后。
    `head_bg` 是塞进页头最底层的一段装饰 HTML（远征页的山脊剪影），绝对定位、
    不参与布局——这样不用为了背景图去改页头的结构。
    """
    from . import ornament as _ORN
    from . import theme as _TH

    _theme_css = _TH.css()
    # 装饰层：只有主题声明了 ART 才有内容，默认皮肤零开销
    _orn = _ORN.layer(_TH.current(), kicker)
    _orn_css = _ORN.CSS if _orn else ""
    _theme_bg = _TH.meta_color()
    back_html, head_cls = "", ""
    if back:
        back_html = f'<a class="back" href="{esc(back[1])}">← {esc(back[0])}</a>'
        head_cls += " after-back"
    if action:
        head_cls += " with-act"
    if screen:
        head_cls += " rc-compact"
    # 首屏要脱离 .app 的 820px 上限：宽屏时铺满 12 栅格，其它 tab 不受影响。
    app_cls = "app rc-page" if screen else "app"
    # 页脚居中：图标 + App 名字 + 版权。`foot` 参数保留给调用方兼容，
    # 但不再把长句铺在每页底部。备案号收进「我的 → 关于」。
    foot_html = ('<div class="rc-foot">' + BR.badge_html(18) +
                 '<span>RunnerCoach</span>'
                 '<span class="copy">All rights reserved</span></div>')
    lede_html = "" if screen else f'<p class="lede">{esc(lede)}</p>'
    # 新手引导：页内首次提示 + 首启一屏。都只在「没看过」时出，出过就是空串，
    # 默认用户页面一个字都不多（`guide.json` 不存在时首启那一次除外）。
    # CSS 与 JS **必须分开两个槽**：`GD_JS` 是一段 `<script>`，以前和 CSS
    # 一起塞进 `<style>`，浏览器把它当 CSS 文本吞掉 —— `gdAck`/`gdDone`
    # 从未定义过，于是「知道了」和「先随便看看」点了毫无反应（2026-12-08
    # 用户报「点下面的先随便看看没反应」）。
    _gd_tip = _gd_mask = _gd_css = _gd_js = ""
    try:
        from . import guide as _GD

        _gd_tip = _GD.tip_html(kicker)
        # 首启只压在首页：切到别的 tab 时突然盖一层遮罩很跳，而首页是每个人
        # 打开 App 的第一站，在这里出现一次就够了。
        if not back and str(kicker or "").upper().startswith("TODAY"):
            _gd_mask = _GD.overlay_html("/connect")
        if _gd_tip or _gd_mask:
            _gd_css = _GD.GD_CSS
            _gd_js = _GD.GD_JS
    except Exception:      # noqa: BLE001 - 引导挂了不能连累页面
        pass
    # arknights：页头换成深墨顶带（设计稿 §九），返回链接进带内，副标题收掉。
    # 其它皮肤一字不改——顶带只在 arknights 下生成。
    if _TH.current() == _TH.ARKNIGHTS:
        from . import arkskin as _AKS

        head_html = _AKS.band(kicker, title, back=back, action=action, chips=chips)
        ark_js = _AKS.js()
        back_html = ""
    else:
        meta_html = f'<div class="meta">{chips}</div>' if chips else ""
        head_html = (f'<header class="page-head{head_cls}">\n  {head_bg}\n  {action}\n'
                     f'  <div class="brandline"><div class="kicker">{esc(kicker)}</div></div>\n'
                     f'  {(f"<h1>{esc(title)}</h1>" if title else "")}{lede_html}\n'
                     f'  {meta_html}\n</header>')
        ark_js = ""
    return I18N.localize_html(f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="{_theme_bg}">
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='7' fill='%230F1B2A'/%3E%3Cg fill='%238CC2FF'%3E%3Crect x='8' y='17' width='3' height='7' rx='1.5'/%3E%3Crect x='14' y='11' width='3' height='13' rx='1.5'/%3E%3Crect x='20' y='14' width='3' height='10' rx='1.5'/%3E%3C/g%3E%3C/svg%3E">
<title>{esc(title)} · RunnerCoach</title>
<style>{CSS}{_theme_css}{_orn_css}{css}{_gd_css}</style></head><body>{_orn}{_gd_mask}<div class="{app_cls}">
{back_html}
{head_html}
<main>{_gd_tip}{body}</main>
<div class="foot">{foot_html}</div>
</div>{BRIDGE_JS}{I18N.client_js()}{_gd_js}{ark_js}</body></html>""")


def sec(title: str, body: str, more: str = "", anchor: str = "") -> str:
    """一个区块。anchor 给区块加 id，表单 303 回来时可以用 #id 停在原处。"""
    aid = f' id="{esc(anchor)}"' if anchor else ""
    return (f'<section class="sec"{aid}><div class="sec-head"><h2>{esc(title)}</h2>'
            f'{_more(more)}</div>{body}</section>')


def _more(more) -> str:
    """more 可以是 (文字, 链接) 或完整的 HTML 片段。"""
    if not more:
        return ""
    if isinstance(more, (tuple, list)) and len(more) == 2:
        return f'<a class="more" href="{esc(more[1])}">{esc(more[0])} →</a>'
    return str(more)


def chip(text: str, tone: str = "") -> str:
    """页头的一个信息胶囊。

    文字里第一个数字/日期自动加粗：胶囊里真正要读的是「297」「11-19」，
    标签只是说明它是什么。原来整条一样灰，扫一眼分不出哪个是数。
    """
    cls = f"chip {tone}" if tone else "chip"
    body = re.sub(r"(\d[\d\-/:.]*)", r"<b>\1</b>", esc(text), count=1)
    return f'<span class="{cls}">{body}</span>'


def _health_chips(day: str | None = None) -> str:
    """今日页页头的「数据健康条」：每个取过数的源一枚胶囊。

    `佳明 ✓ 15:08` 说明今天拉到过；`高驰需要重新登录` 换成 warn 语气。
    数据来自 `fetch.health_summary()`（source_health 表，统一取数层写），
    这里只排版，不读库、不判口径。今天还没有任何取数记录就返回空串 ——
    新装用户页头不会多出一枚空胶囊。
    """
    try:
        from . import fetch as F

        s = F.health_summary(day or dt.date.today().isoformat())
    except Exception:              # noqa: BLE001 - 健康条坏了不该拖垮今日页
        return ""
    out = []
    for it in s.get("items") or []:
        tone = "" if it.get("status") == "ok" else "warn"
        out.append(chip(it.get("text") or "", tone))
    return "".join(out)


def _today_load_txt(load: dict, day: str) -> str:
    """当天训练负荷。

    `derive()` 里的 `load` 是 `metrics.training_status()` 的结果，字段是
    `loads`（按日期）/ `ctl` / `atl` / `tsb` / `acute_7d` …，**没有 `load`
    这个键**。首页以前读 `load["load"]`，取到的永远是 None，于是「今日负荷」
    一直渲染成「—」。历史里一天都没有才显示「—」；没练的那天就该显示 0。
    """
    loads = load.get("loads") or {}
    if not loads and load.get("acute_7d") is None:
        return "—"
    return f"{(loads.get(day) or 0):.0f}"


def _week_load_txt(load: dict) -> str:
    """近 7 天累计负荷（就是 training_status 的 acute_7d）。"""
    v = load.get("acute_7d")
    return "—" if v is None else f"{v:.0f}"


def stat(label: str, value, note: str = "", unit: str = "") -> str:
    """统计卡。值太长时自动降一档字号。

    `.val` 是 nowrap + ellipsis：360 宽的屏上三列卡内容只有 ~82px，
    「1163 km」在 22px 下会超宽，被省略号吃掉尾数 —— 数字被截比字小更糟。
    """
    u = f'<small style="font-size:12px;color:var(--muted)"> {esc(unit)}</small>' if unit else ""
    long = len(str(value)) >= 4
    return (f'<div class="card"><div class="lab">{esc(label)}</div>'
            f'<div class="val{" sm" if long else ""}">{esc(value)}{u}</div>'
            f'<div class="note">{esc(note)}</div></div>')


_BRANDS = {
    # (圆底色, 图形)。只画**能认出是谁**的几何：佳明的三角、COROS 的 C、
    # Keep 的 K、小米的 mi、华为的花瓣。不去临摹完整商标——16px 下细节糊成
    # 一团，反而认不出；品牌色 + 主形态已经足够一眼分辨。
    "garmin": ("#007CC3", '<path d="M12 5.3 20.3 19.4H3.7z" fill="#fff"/>'),
    "coros": ("#121417", '<path d="M16.3 9.3a4.9 4.9 0 1 0 .1 5.5" fill="none" '
                         'stroke="#FF6A00" stroke-width="2.6" stroke-linecap="round"/>'),
    "keep": ("#121417", '<path d="M8.7 6.7v10.6M8.7 12.1l5.3-5.2M8.7 11.9l5.6 5.5" '
                        'fill="none" stroke="#fff" stroke-width="2.3" '
                        'stroke-linecap="round" stroke-linejoin="round"/>'),
    "mi": ("#FF6900", '<path d="M6.4 16.8v-5.6c0-1 .8-1.8 1.8-1.8s1.8.8 1.8 1.8v5.6'
                      'M10 16.8v-5.6c0-1 .8-1.8 1.8-1.8s1.8.8 1.8 1.8v5.6'
                      'M15.4 16.8v-7" fill="none" stroke="#fff" stroke-width="1.7" '
                      'stroke-linecap="round"/>'
                      '<circle cx="15.4" cy="7.4" r="1.05" fill="#fff"/>'),
    "huawei": ("#C7000B", '<path d="M12 5.1c1.45 2.1 1.45 5.35 0 7.45-1.45-2.1-1.45-5.35 0-7.45z'
                          'M12 18.9c-1.45-2.1-1.45-5.35 0-7.45 1.45 2.1 1.45 5.35 0 7.45z'
                          'M5.5 9.1c2.45.6 4.55 3.1 5.05 5.85-2.45-.6-4.55-3.1-5.05-5.85z'
                          'M18.5 14.9c-2.45-.6-4.55-3.1-5.05-5.85 2.45.6 4.55 3.1 5.05 5.85z" '
                          'fill="#fff"/>'),
}


def brand_svg(key: str, size: int = 34) -> str:
    """数据源的品牌标记：圆底 + 主形态，`size` 给多少就画多少。"""
    bg, inner = _BRANDS.get(key, ("#3A4351", ""))
    return (f'<svg width="{int(size)}" height="{int(size)}" viewBox="0 0 24 24" '
            f'aria-hidden="true"><circle cx="12" cy="12" r="12" fill="{bg}"/>'
            f'{inner}</svg>')


def brand_mark(key: str, ok: bool, size: int = 24) -> str:
    """折叠摘要里的小圆标，右下角一个点表示连没连上。"""
    return (f'<span class="bmark" aria-hidden="true">{brand_svg(key, size)}'
            f'<i class="{"ok" if ok else ""}"></i></span>')


_SRC_NAMES = {"garmin": "佳明", "coros": "高驰", "keep": "Keep",
              "mi": "小米体重", "huawei": "华为体重"}


def _body_brand(pref: str) -> str:
    """体重行的图标跟着「当前来源」走，而不是永远画小米。"""
    return "huawei" if str(pref or "").lower().startswith("hua") else "mi"


def _src_fold(rows: str, keys: tuple) -> str:
    """数据源折叠卡：摘要行**只画已连上**的品牌标，没连的不展示。

    只列已连接的数据源（图标 + 名字）；灰标和「还没连：高驰、Keep」只会让
    一张「已连接」的卡看着像待办清单。展开的行是连接/管理入口，保留原样，
    否则新用户没法连第一个数据源。
    默认收起；**一个都没连上时展开** —— 那是新用户唯一要做的事，收起来
    等于把入口藏了。
    """
    connected = [(k, ok) for k, ok in keys if ok]
    n = len(connected)
    marks = "".join(brand_mark(k, True) for k, _ in connected)
    if n == 0:
        title = "还没有连接数据源 ›"
        sub = "连一块手表或体重秤，后面每天自动更新"
    else:
        # 箭头写进文字流（不做定位）：`position:absolute` 挂 summary 或文字块
        # 都会算到视口外，390 宽真机上完全看不见（2026-12-08 截图试了三种写法）。
        title = f"{n} 个数据源已连接 ›"
        sub = " · ".join(_SRC_NAMES.get(k, k) for k, _ in connected)
    # 一个都没连时 marks 为空，别留一个空的 srcstack 占位（gap 会顶出空白）
    stack = f'<span class="srcstack">{marks}</span>' if marks else ""
    return (f'<details class="srcfold"{"" if n else " open"}>'
            f'<summary>{stack}'
            f'<span class="srctext">{esc(title)}<em>{esc(sub)}</em></span>'
            '</summary>'
            f'<div class="foldbody">{rows}</div></details>')


def _ico(icon: str) -> str:
    """行/格的图标。已传入内联 SVG 时直接输出；arknights 下把字符图标换成方头线段 SVG。"""
    if str(icon).lstrip().startswith("<svg"):
        return icon
    from . import theme as _TH

    if _TH.current() != _TH.ARKNIGHTS:
        return esc(icon)
    from . import icons as _I

    return _I.ark(_ICON_ARK.get(icon, ""), 18) or esc(icon)


# 线性图标名 → 方舟皮肤图标名（方头线段）。没收录的退回线性图标，不强行换。
_ICON_ARK_BY_NAME = {
    "cpu": "ai", "toggle": "simple", "user": "account", "globe": "lang",
    "pin": "map", "route": "route", "settings": "sports", "help": "help",
    "grid": "layout", "list": "calendar", "calendar": "calendar",
    "smartphone": "layout", "download": "export", "upload": "import",
    "film": "media", "trash": "layout", "folder": "files", "ruler": "ruler",
    "bell": "alert", "lock": "lock", "alert-circle": "diag",
    "refresh": "update",
}


def _svg_icon(name: str) -> str:
    """通用图标入口：普通皮肤给 `icons.ico` 线性 SVG，方舟皮肤换方头图标。

    页面里不再传字符（`◐ ◈ ▤ ◥` 这类方块/箭头符号各字体渲染不一致，像
    不同人拼的）；一个入口按皮肤分派，两套图标语言互不串台。
    """
    from . import icons as _I
    from . import theme as _TH

    if _TH.current() == _TH.ARKNIGHTS:
        return _I.ark(_ICON_ARK_BY_NAME.get(name, ""), 18) or _I.ico(name)
    return _I.ico(name)


# 字符 → 方舟图标名。没收录的（品牌 badge 之类）继续用字符。
_ICON_ARK = {
    "◍": "ai", "◐": "simple", "◎": "account", "A": "lang", "⌖": "map",
    "◈": "route", "⚙": "sports", "?": "help", "▤": "layout", "▥": "calendar",
    "▦": "calendar", "⇪": "export", "✂": "media", "⇧": "import", "⇩": "import",
    "◔": "alert", "!": "diag", "◫": "files", "⭡": "update",
    "⌗": "ruler", "⌾": "lock",
}


def row(icon: str, title: str, desc: str, *, act: str = "", href: str = "",
        aid: str = "", tone: str = "", go: bool = True,
        on: bool = False, nopush: bool = False,
        switch: str = "", sw_act: str = "", bg: str = "",
        badge: str = "", value: str = "") -> str:
    """列表行。

    `on=True` 表示「当前选中的那一条」，左侧加一道蓝条；
    `nopush=True` 走 `location.replace`，同页切参数不往历史栈里堆条目
    （否则连点五个月份，返回键要按五次才出得去）。
    `switch="on"/"off"` 在行尾放一个开关；它自己带 `data-act`，点击时
    事件委托从 e.target 往上找，先命中的是开关，不会误触整行的动作。
    """
    tag = "a" if href else "div"
    attr = f' href="{esc(href)}"' if href else ""
    if href and nopush:
        attr += " data-nopush"
    if act:
        attr += f' data-act="{esc(act)}"'
    if aid:
        attr += f' data-aid="{esc(aid)}"'
    arrow = '<span class="go" aria-hidden="true">›</span>' if go else ""
    sw = ""
    if switch in ("on", "off"):
        sw = (f'<span class="sw {switch}"'
              + (f' data-act="{esc(sw_act)}"' if sw_act else "")
              + f' role="switch" aria-checked="{"true" if switch == "on" else "false"}"'
              + ' aria-label="开关"><i></i></span>')
    # 底纹单独一层 `<span class="rb">`，绝对定位在右侧；`.tx` 靠 has-art 让位。
    # 不把 svg 直接塞进行里当背景：那会和标题抢地方，读起来是「字压线」。
    cls = "row on" if on else "row"
    if bg:
        cls += " has-art"
    # 可点元素要么是 <a>（天然可访问），要么补上 role/tabindex/aria-label
    a11y = ("" if href else
            f' role="button" tabindex="0" aria-label="{esc(title)}"')
    bg_html = f'<span class="rb" aria-hidden="true">{bg}</span>' if bg else ""
    # `badge` 给的是品牌 SVG（各数据源那张脸）；没给才退回字母底座。
    ic_html = (f'<span class="ic brand" aria-hidden="true">{badge}</span>' if badge
               else f'<span class="ic {esc(tone)}" aria-hidden="true">{_ico(icon)}</span>')
    # `value` 是行右侧的当前值（设计稿的「公里 / 配速」「训练日 07:00」）：
    # 放在标题右边、箭头左边，扫一列就能看出每项现在是什么状态。
    rv = f'<span class="rv">{esc(value)}</span>' if value else ""
    return (f'<{tag} class="{cls}"{attr}{a11y}>{bg_html}'
            f'{ic_html}'
            f'<span class="tx"><span class="t">{esc(title)}</span>'
            f'<span class="d">{esc(desc)}</span></span>{rv}{sw}{arrow}</{tag}>')


def act(icon: str, title: str, desc: str, action: str = "", href: str = "") -> str:
    """网格卡片（2 列）。`action`/`href` 都为空时是**只读卡片**：不加点击属性，
    TalkBack 也不会把它读成按钮——「AI 模型服务」这类纯展示项就靠这个。"""
    tag = "a" if href else "div"
    if href:
        attr = f' href="{esc(href)}"'
        a11y = ""
        cls = "act"
    elif action:
        attr = f' data-act="{esc(action)}"'
        a11y = f' role="button" tabindex="0" aria-label="{esc(title)}"'
        cls = "act"
    else:
        attr = ""
        a11y = ""
        cls = "act flat"
    return (f'<{tag} class="{cls}"{attr}{a11y}>'
            f'<span class="ai" aria-hidden="true">{_ico(icon)}</span>'
            f'<span class="at">{esc(title)}</span>'
            f'<span class="ad">{esc(desc)}</span></{tag}>')


def acts_grid(items: list[str]) -> str:
    """把若干 act() 排成 2 列网格。

    为什么「我的」页要用网格：竖排行每行 64px 起，十几个低频入口就是三屏，
    用户要一直往下拉。网格一行放两个，同样的入口只占一半高度，扫视也更快。
    """
    return '<div class="acts">' + "".join(items) + "</div>"




def nav_html(day: str, cov: dict, from_: str = "history") -> str:
    """二级页（按日期看板）的上下文导航。

    只负责三件事：回到来源 tab、在这一天前后翻、跳到指定日期。
    不再出现「历史活动 / 首页」这类横向入口——那是底部 tab 的职责，
    两套导航并存正是以前「返回在 tab 之间循环」的根源。
    """
    first, last = cov.get("first") or day, cov.get("last") or day

    def shift(n: int) -> str:
        try:
            return (dt.date.fromisoformat(day) + dt.timedelta(days=n)).isoformat()
        except (TypeError, ValueError):
            return day

    src = "today" if from_ == "today" else "history"
    back_href, back_txt = ("/", "今日") if src == "today" else ("/history", "历史")
    prev, nxt = shift(-1), shift(1)
    p = (f'<a href="/view?date={prev}&from={src}" data-nopush>← 前一天</a>'
         if first <= prev <= last else '<span class="off">← 前一天</span>')
    n = (f'<a href="/view?date={nxt}&from={src}" data-nopush>后一天 →</a>'
         if first <= nxt <= last else '<span class="off">后一天 →</span>')
    return f"""<div id="gc-nav">
  <a class="back" href="{back_href}">← {back_txt}</a>
  {p}
  <form method="get" action="/view" data-nopush>
    <input type="hidden" name="from" value="{src}">
    <input type="date" name="date" min="{esc(first)}" max="{esc(last)}" value="{esc(day)}">
    <button type="submit">查看</button>
  </form>
  {n}
  <a href="/view?date={esc(last)}&from={src}" data-nopush>最新</a>
  <span class="tag">{esc(first)} ~ {esc(last)}</span>
</div>"""


def _hm(minutes) -> str:
    """81 → `1h21`；不足一小时 → `45′`。睡眠分项用，比「81 分钟」短一截。"""
    m = int(minutes or 0)
    return f"{m // 60}h{m % 60:02d}" if m >= 60 else f"{m}′"


def _spark(pairs, *, w: int = 120, h: int = 30, pad: int = 2) -> str:
    """迷你趋势线（内联 SVG）：`pairs` 是 [(日期, 数值), ...]。

    值可能是 None（那天没测），跳过但**保留 x 位置**——否则缺测的日子会被
    挤掉，趋势看起来像连续记录，反而骗人。点数不足 2 个就返回空串，
    让卡片落到「未同步」文案上，而不是画一条假直线。
    """
    pts = [(i, v) for i, (_d, v) in enumerate(pairs or [])
           if isinstance(v, (int, float))]
    if len(pts) < 2:
        return ""
    vals = [v for _, v in pts]
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or 1.0
    n = max(len(pairs) - 1, 1)

    def x(i: int) -> float:
        return pad + (w - 2 * pad) * i / n

    def y(v: float) -> float:
        return h - pad - (h - 2 * pad) * (v - lo) / span

    line = " ".join(f"{x(i):.1f},{y(v):.1f}" for i, v in pts)
    area = (f"{x(pts[0][0]):.1f},{h - pad} " + line
            + f" {x(pts[-1][0]):.1f},{h - pad}")
    gid = f"sp{abs(hash(tuple(vals))) % 9999}"
    return (f'<svg class="spark" viewBox="0 0 {w} {h}" width="100%" height="{h}" '
            f'preserveAspectRatio="none" xmlns="http://www.w3.org/2000/svg">'
            f'<defs><linearGradient id="{gid}" x1="0" y1="0" x2="0" y2="1">'
            f'<stop offset="0" stop-color="var(--brand)" stop-opacity=".42"/>'
            f'<stop offset="1" stop-color="var(--brand)" stop-opacity="0"/>'
            f'</linearGradient></defs>'
            f'<polygon points="{area}" fill="url(#{gid})"/>'
            f'<polyline points="{line}" fill="none" stroke="var(--brand)" '
            f'stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round"/>'
            f'</svg>')


def _vital(label: str, value, unit: str, sub: str, spark: str,
           empty: str, sub2: str = "") -> str:
    """一项一个数的卡：大数字 + 一到两行说明 + 趋势线。

    两行是刻意的：半屏宽的卡片放不下「评分 80 · 深睡 1h25 · REM 1h51 · 欠债 11.3h」
    这么长一行，单行省略会把最后那个最该看的数字切掉。拆成两行短句，
    每行都能完整读完。
    """
    if value in (None, "", "—"):
        return (f'<div class="vital"><div class="k">{esc(label)}</div>'
                f'<div class="none">{esc(empty)}</div></div>')
    _s2 = f'<div class="sub2">{esc(sub2)}</div>' if sub2 else ""
    return (f'<div class="vital"><div class="k">{esc(label)}</div>'
            f'<div class="num">{esc(value)}<small>{esc(unit)}</small></div>'
            f'<div class="sub">{esc(sub)}</div>{_s2}{spark}</div>')


def _upcoming_html(days: int = 30, limit: int = 3) -> str:
    """首页「赛事提醒」：未来 N 天里的时间点 + 该订的待办（最多 limit 条）。

    一条都没有就整块不出现，不留空盒子。提醒开关走表单（/__event/remind），
    不依赖 JS。预订待办的文案带「该订」并强制标热色，避免和「开赛」混在一起。
    """
    try:
        from . import event as E

        rows = E.upcoming(days=days)[:limit]
    except Exception:
        return ""
    if not rows:
        return ""
    out = []
    for r in rows:
        slug = r.get("slug") or ""
        try:
            on = bool((E.reminders(slug) or {}).get("%s|%s" % (r["at"], r["label"])))
        except Exception:
            on = False
        d = r.get("days") or 0
        is_bk = bool(r.get("booking"))
        # 预订待办只给日期：截止日当天 09:00 是我们自己定的提醒时刻，
        # 显示成「01/25 09:00」会被误读成航班/入住的时刻
        hh = "" if (is_bk or r["at"][11:16] == "00:00") else r["at"][11:16]
        stamp = r["at"][5:10].replace("-", "/") + (f" {hh}" if hh else "")
        label = r.get("label") or "时间点"
        event = str(r.get("event") or "")

        # 标题：赛事 · 动作。原来把「预订过期 7 天」放最前面当主语，读的人要
        # 先看到状态才知道是哪场比赛，语序和实际关心顺序是反的。
        title = f"{event} · {label}" if event and label else (event or label)

        if is_bk:
            if d < 0:
                sub = f"{stamp} · 已过期 {-d} 天，尽快处理"
                pill, tone = f"逾期 {-d} 天", "warn"
            elif d == 0:
                sub = f"{stamp} · 今天该订"
                pill, tone = "今天该订", "warn"
            else:
                sub = f"{stamp} · 提前 {d} 天订"
                pill, tone = f"剩 {d} 天", "run"
        else:
            phrase = "就是今天" if d == 0 else ("明天" if d == 1 else f"{d} 天后")
            sub = f"{stamp} · {phrase}"
            if d == 0:
                pill, tone = "今天", "brand"
            else:
                pill, tone = f"{d} 天后", ("warn" if d <= 2 else "run")

        out.append(
            '<div class="rc-up">'
            f'<a class="rc-up-t" href="/event?slug={esc(slug)}">'
            f'<div class="tt">{esc(title)}</div>'
            f'<div class="ss">{esc(sub)}</div></a>'
            f'<div class="rc-up-r"><span class="pill {tone}">{esc(pill)}</span>'
            '<form method="post" action="/__event/remind" style="margin:0">'
            f'<input type="hidden" name="slug" value="{esc(slug)}">'
            f'<input type="hidden" name="at" value="{esc(r["at"])}">'
            f'<input type="hidden" name="label" value="{esc(label)}">'
            f'<input type="hidden" name="on" value="{"0" if on else "1"}">'
            f'<button class="rc-bell{" on" if on else ""}" type="submit" '
            f'aria-label="{"取消提醒" if on else "设为提醒"}">'
            f'{ico("bell" if on else "bell-off", 16)}</button></form></div></div>')
    return ('<section class="rc-panel rc-up-panel">'
            '<div class="rc-panel-hd"><span class="rc-eyebrow lvl3">赛事提醒</span></div>'
            + "".join(out) + "</section>")


def _reading_card(limit: int = 8) -> str:
    """首页最底部的「延伸阅读」：内容一行、换行、破折号接数据源。

    多条轮播（每 6 秒自动换一条），**也可以点一下换下一条**：
    自动轮播的问题是「刚看到一半就被换走」，或者想回头看上一条却要等一整圈。
    点击切换后重置计时器，刚点完不会立刻又被自动换掉。
    不发请求、不重排，内容取不到就整块不出现——首页不能因为一块可选内容变空。
    """
    try:
        from . import reading as RD

        items = RD.items(limit)
    except Exception:
        return ""
    if not items:
        return ""

    def _line(it: dict) -> str:
        # 术语的正文就是一句解释，直接用；赛事光有「报名剩 5 天 · 12月06日」
        # 不知道是哪场比赛，必须把名称带到前面。
        if it.get("kind") == "race":
            return f'{it.get("head") or ""} · {it.get("text") or ""}'.strip(" ·")
        return it.get("text") or ""

    slides = "".join(
        f'<div class="rdi{" on" if i == 0 else ""}">'
        f'<p class="rdt">{esc(_line(it))}</p>'
        f'<p class="rds">—— {esc(it["src"])}</p></div>'
        for i, it in enumerate(items))
    # 「轻点换一条」默认 hidden：只有一条时不该出现这个提示（点了没反应更差）。
    # JS 确认有多条之后才显示它。
    return ('<section class="rc-panel rc-rd-panel" id="rc-read">'
            '<div class="rc-panel-hd"><span class="rc-eyebrow lvl3">延伸阅读</span>'
            '<span class="rc-rd-more" hidden>轻点换一条</span></div>'
            f'<div class="rc-rd">{slides}</div></section>'
            '<script>(function(){var b=document.getElementById("rc-read");'
            'if(!b)return;var s=b.querySelectorAll(".rdi");'
            'if(s.length<2)return;'
            'var tip=b.querySelector(".rc-rd-more");if(tip)tip.hidden=false;'
            'var i=0,t=null;'
            # 只加 multi：cursor:pointer 和禁止选中都在 CSS 里，只有多条时才生效。
            'b.classList.add("multi");'
            'function next(){s[i].classList.remove("on");'
            'i=(i+1)%s.length;s[i].classList.add("on");}'
            'function tick(){t=setInterval(next,6000);}'
            'function go(){next();if(t)clearInterval(t);tick();}'
            'b.addEventListener("click",go);'
            'b.addEventListener("keydown",function(e){'
            'if(e.key==="Enter"||e.key===" "){e.preventDefault();go();}});'
            'tick();})();</script>')


def home_model() -> dict:
    """「今日」页的数据包（VM）：取数、口径、格式化全在这里。

    这一页要回答「今天怎么样、今天怎么练」。模板 `_home_html` 只读这个
    dict，不碰 `Store` / `derive` / `plan`——以后改版式不必再理解指标怎么
    算，写测试也只要断言这个 dict（`todayapi` 是同一条路）。

    `A.status(with_today=False)` 之后自己 `derive` 一次：默认的 `status()`
    也会算一遍今日，那份结果这里用不上，等于白算 30 天指标。
    """
    from . import appapi as A
    from . import metrics as M

    today = dt.date.today().isoformat()
    st = A.status(with_today=False)
    day = st.get("last") or today
    res: dict = {}
    try:
        from .appapi import DB
        from .store import Store

        s = Store(DB)
        try:
            res = M.derive(s, day)
        finally:
            s.conn.close()
    except Exception as e:      # noqa: BLE001
        # 以前这里是纯静默：整页的 HRV / 睡眠 / 静息心率 / 恢复度一起变空，
        # 而用户只看到「首页什么都没了」。教练页会报错，首页却一声不响，
        # 排查时只能靠猜。至少留一条进诊断日志。
        from . import diag

        diag.log_exc("ui.home.derive", e)
        res = {}

    rd = res.get("readiness") or {}
    load = res.get("load") or {}
    sleep = res.get("sleep") or {}
    body = res.get("body") or {}
    series = res.get("series") or {}
    today_row = res.get("today") or {}
    hist = res.get("history") or []
    acts = res.get("activities") or []
    score = rd.get("score")
    try:
        _sc0 = float(score) if score is not None else None
    except (TypeError, ValueError):
        _sc0 = None

    # ---- 结论：并进 hero 当标题 -------------------------------------------
    # 原来页首还有一条独立的「结论条」，和 hero 说的是同一句话，等于把同一个
    # 结论写两遍；参考稿是「一句结论 + 一段解释 + 环」同处一卡。
    delta = _baseline_delta(hist, score)

    # ---- 训练负荷 ---------------------------------------------------------
    acute, ctl, tsb = load.get("acute_7d"), load.get("ctl"), load.get("tsb")

    # ---- 身体面板：四格 ---------------------------------------------------
    wk = res.get("week") or {}

    def _wk(key: str) -> str:
        d = (wk.get(key) or {}).get("delta")
        return "—" if d is None else f"较上周 {d:+.1f}"

    hrv_base = M.baseline(hist, "hrv_night") if hist else None
    rhr_base = M.baseline(hist, "resting_hr") if hist else None
    _sleep_sub = []
    _sc_sleep = (sleep.get("score_est") if sleep.get("score_est") is not None
                 else sleep.get("score"))
    if _sc_sleep is not None:
        _sleep_sub.append(
            ("估算 " if sleep.get("score_est") is not None else "评分 ")
            + f"{_sc_sleep:.0f}")
    _debt = (sleep.get("debt") or {}).get("deficit_h")
    if _debt:
        _sleep_sub.append(f"近 7 天少睡 {_debt:.1f} 小时")
    _hrv = today_row.get("hrv_night")
    _rhr = today_row.get("resting_hr")
    # 「今天没同步」时 derive 会用库里最后一天顶上（见 metrics.derive）。
    # 把真实数据日期写进卡片标签，别再笼统写「昨夜」让人拿旧值去对 App。
    _data_date = str(res.get("data_date") or day)[:10]
    _dd = _data_date[5:].replace("-", "/")
    # today_page 传给 derive 的是「库里最后一天」，它自己算不出滞后，
    # 这里直接拿真实的今天比，别让「今日」页把昨天的数据当今天而不吭声。
    try:
        _stale = max(0, (dt.date.today()
                         - dt.date.fromisoformat(_data_date)).days)
    except (TypeError, ValueError):
        _stale = 0
    _w = body.get("latest")
    _wsub = []
    if body.get("stale_days") and body["stale_days"] >= 3:
        _wsub.append(f"{body['stale_days']} 天未称重")
    # 体成分挂在体重这一格的说明行里。四格是固定的 2×2 / 横屏 4 列 grid，
    # 多开一格会顶破布局；而用户要的就是「体重旁边看得见体脂」。
    # 只取首选秤（body_fat/muscle），不取 body_fat_any——那是别的来源。
    if body.get("body_fat"):
        _wsub.append(f"体脂 {float(body['body_fat']):.1f}%")
    if body.get("muscle"):
        _wsub.append(f"肌肉 {float(body['muscle']):.1f} kg")
    if body.get("avg7"):
        _wsub.append(f"7 天平均 {body['avg7']:.1f}")
    _dw = body.get("delta_w")
    if _dw is not None and abs(_dw) >= 0.05:
        _wsub.append(f"较前 7 天 {_dw:+.1f} kg")

    # 今日营养：贴在身体面板底部一行。不放新面板——四格是固定 grid，
    # 新增 grid 区域会顶破横屏布局（`.rc-screen` 是命名区域）。
    _nt = res.get("nutrition") or {}
    nut_rows = []
    if _nt.get("ok"):
        _eat = _nt.get("intake") or {}
        for _lab, _k, _kt, _unit in (("热量", "kcal", "target_kcal", ""),
                                     ("蛋白", "protein_g", "protein_g", "g"),
                                     ("碳水", "carb_g", "carb_g", "g"),
                                     ("脂肪", "fat_g", "fat_g", "g")):
            nut_rows.append((_lab,
                             str(round(float(_eat.get(_k) or 0))),
                             str(_nt.get(_kt)), _unit))

    # ---- 计划一条：以「真实今天」为准，不再拿最后同步日当今天 -------------
    # 旧版把 st["last"]（最后同步日）当 d0，而课表快照的 next_date 是相对
    # 真实今天算的：没同步的日子里两者错开一天，今天的课就被写成「明天」。
    # 恢复度/身体指标仍看最新有数据的那天，只有训练计划看日历今天。
    try:
        pl = A.plan(False, fetch_missing=False) or {}
    except Exception:
        pl = {}
    tday = dt.date.today()
    real_today = tday.isoformat()
    week_rows = pl.get("week") or []
    today_plan = pl.get("today") or {}

    def _items_on(d: str) -> list[dict]:
        for w in week_rows:
            if str(w.get("date") or "") == d:
                return [x for x in (w.get("items") or []) if not x.get("rest")]
        return []

    today_items = _items_on(real_today)
    if not today_items and str(today_plan.get("date") or "") == real_today:
        today_items = [x for x in (today_plan.get("items") or [])
                       if not x.get("rest")]
    nxt = pl.get("next_date")
    nxt_items = pl.get("next_items") or []
    when, subwhen, title, desc = "—", "", "按恢复度安排", "本周暂无训练安排"
    eyebrow, pick = "训练计划 · 今天", None
    if today_items or (nxt and str(nxt) == real_today and nxt_items):
        # next_date 偶尔就是今天（日历/教练两种数据源口径不同），一并归今天。
        pick = (today_items or nxt_items)[0]
        when = "今天"
        subwhen = "周" + "一二三四五六日"[tday.weekday()]
    elif nxt_items:
        pick = nxt_items[0]
        eyebrow = "训练计划 · 下一次"
        try:
            nd = dt.date.fromisoformat(str(nxt))
            when = "明天" if nd == tday + dt.timedelta(days=1) else str(nxt)[5:]
            subwhen = "周" + "一二三四五六日"[nd.weekday()]
        except (TypeError, ValueError):
            when = str(nxt)[5:]
    elif nxt:
        eyebrow = "训练计划 · 下一次"
        when = str(nxt)[5:]
    if pick:
        title = _plan_name(pick.get("name"))
        desc = _plan_meta(pick)
        hr_cap = pick.get("hr_max") or pick.get("hr_cap") or pick.get("target_hr")
        if hr_cap:
            desc += f" · 心率 ≤ {hr_cap}"
    # 右上角原来写死「按日课表」，重复说明了这一块是什么；换成「本周 3 练」
    # 这种能一眼判断的信息，体积不变、信息量更大。
    _wp, _wd = int(pl.get("week_planned") or 0), int(pl.get("week_done") or 0)
    win_txt = (f"本周已完成 {_wd}/{_wp} 次" if _wp else "本周暂无训练安排")
    # 今天这一课练完没有：只有「今天」那张才标，下一次的课没完成是正常的
    _row = _plan_row(pl, real_today) if when == "今天" else {}
    _pst, _pkind = _plan_state(_row)
    _pprog = _plan_progress(_row)

    # ---- 最近 7 天 --------------------------------------------------------
    try:
        d0 = dt.date.fromisoformat(day)
    except (TypeError, ValueError):
        d0 = dt.date.today()
    dates = [(d0 - dt.timedelta(days=6 - i)).isoformat() for i in range(7)]
    week_acts = [a for a in acts
                 if dates[0] <= str(a.get("date") or "") <= day]
    by_day: dict[str, float] = {}
    for a in week_acts:
        k = str(a.get("date") or "")
        by_day[k] = by_day.get(k, 0.0) + float(a.get("distance_m") or 0) / 1000.0
    pairs = [(d, round(by_day.get(d, 0.0), 2)) for d in dates]
    km7 = sum(v for _d, v in pairs)
    _secs = sum(float(a.get("duration_s") or 0) for a in week_acts)
    _asc = sum(float(a.get("ascent") or 0) for a in week_acts)
    dur_txt = f"{int(_secs // 3600)}h{int((_secs % 3600) // 60):02d}" if _secs else "0h00"
    side = f"{len(week_acts)} 次 · {dur_txt}"
    if _asc:
        side += f" · 爬升 {_asc:.0f} m"
    # 底纹素材只读本地明细（3 条，代价可以忽略）。拿不到就不画，绝不为了
    # 一行装饰去联网——首页首屏的速度比这枚剪影重要得多。
    try:
        from . import appapi as _A

        _A.decorate_art(acts[:3])
    except Exception:      # noqa: BLE001 - 装饰失败不该让首页挂掉
        pass
    samples = []
    for a in acts[:3]:
        _ld = a.get("training_load") or a.get("load")
        samples.append({
            "aid": str(a.get("activity_id") or ""),
            # 底纹素材原样带过去，渲染层再决定用轨迹还是肌肉图
            "track": a.get("track"),
            "exercise": a.get("exercise"),
            # 手表会把课名写进活动名（「西安市 - W2 周二 10km@E」）：这里也要洗
            # 一遍，否则首页最近活动会露出「W2」这种内部周标签。
            "name": _plan_name(str(a.get("name") or "活动")),
            "type": str(a.get("type") or ""),
            "metric": _act_metric(a, want_load=False),
            "load": f"负荷 {int(_ld)}" if _ld else "",
        })

    # 「上次同步」两个源都要看：只接高驰的账号 `last_sync` 是 None，
    # 以前拿它切片，界面上就剩一个空串（2026-11-28 CocoTang 的今日页）。
    _ls_sync = str(st.get("last_sync") or st.get("last_sync_coros") or "")
    # 今日结论引用的 Evidence + 决策摘要：结论、口径、决策日志三处读同一份
    # （todayapi.evidence / todayapi.RULE_VERSION），页面不自己再拼一套。
    from . import evidence as _EVEV
    _vd = _verdict(score, res)
    _pills = T.advice(res)[:3]
    _evs = T.evidence(res, day, delta)
    return {
        "today": today,
        "day": day,
        # 数据停在哪天、差几天：hero 在落后 ≥2 天时降级成「先同步」（见 _home_html），
        # 并给出回看那天的入口；只在落后 1 天（早上还没同步）时不降级。
        "data_day": _data_date,
        "stale_days": _stale,
        # 环读的是原始值（可能不是数字），标签读的是归一后的浮点。
        "score_raw": score,
        "score": _sc0,
        # 常态不发光；只有 <50 / >90 的异常日才点亮，辉光才有意义。
        "alert": _sc0 is not None and (_sc0 < 50 or _sc0 > 90),
        # 颜色跟结论走：结论已经因为睡眠债降级了，还挂个绿点等于自我否定
        "tone": _hero_tone(res, _sc0),
        "verdict": _vd,
        "para": T.para_text(_sc0, delta, res),
        "evidence": _evs,
        "decision": {"headline": _vd,
                     "action": (_pills or [""])[0],
                     "rule_version": ("today-v2"
                                      if str(res.get("readiness_version")) == "v2"
                                      else T.RULE_VERSION),
                     "evidence_ids": _EVEV.ids(_evs)},
        "readiness_version": str(res.get("readiness_version") or "v1"),
        "parts": rd.get("parts") or [],
        # 睡眠分是不是「估算」（小睡补录后按需求估的分）：是的话 hero 要标「估」，
        # 不然用户拿一个估算值当实测值看（Evidence 口径见 evidence.py）。
        "est_sleep": bool(sleep.get("score_est") is not None),
        # 近 7 天睡眠缺口（小时）：焦点布局「恢复差」规则要用；口径同身体面板那行小字。
        "sleep_debt_h": _debt,
        # 建议从一整句改成几个胶囊：一句话里塞「St24×2 · 优先补觉」时，
        # 谁都会把它当成一段说明文读过去，而不是三个可执行的动作。
        # 口径（处方 + 从 flags 挑两条短的）在 todayapi 里，网页版调同一个函数。
        "pills": _pills,
        "load": {
            "items": (
                ("7 天负荷",
                 f"{acute:.0f}" if isinstance(acute, (int, float)) else "—",
                 "心率估算 TRIMP"),
                ("长期负荷",
                 f"{ctl:.1f}" if isinstance(ctl, (int, float)) else "—",
                 "42 天均值"),
                ("训练状态",
                 f"{tsb:+.1f}" if isinstance(tsb, (int, float)) else "—",
                 "长期减短期"),
            ),
            "ctl_series": load.get("ctl_series"),
            "atl_series": load.get("atl_series"),
        },
        "body": {
            "dd": _dd,
            # 今日小睡（分钟）：佳明漏记午睡很常见，页面据此给「补录」入口
            "nap_min": int(sleep.get("nap_min") or 0),
            # (标签, 数值, 单位, 说明)；数值为空时组件自己画「—」
            "cells": [
                (f"睡眠 · {_dd}",
                 f"{sleep['total_h']:.1f}" if sleep.get("total_h") else None,
                 "h", " · ".join(_sleep_sub) or "暂无 7 天平均值"),
                (f"HRV · {_dd}", f"{_hrv:.0f}" if _hrv else None, "ms",
                 f"28 天基线 {hrv_base:.0f} · {_wk('hrv')}" if hrv_base
                 else _wk("hrv")),
                (f"静息心率 · {_dd}", f"{_rhr:.0f}" if _rhr else None, "bpm",
                 f"28 天基线 {rhr_base:.0f} · {_wk('rhr')}" if rhr_base
                 else _wk("rhr")),
                # 体重刻意给完整一行：不再 nowrap + ellipsis 把「较…」切掉。
                ("体重 · 近 7 天", f"{_w:.2f}" if _w else None, "kg",
                 " · ".join(_wsub) or "还没有体重记录"),
            ],
            "sparks": [
                (series.get("sleep_h") or [])[-14:],
                (series.get("hrv") or [])[-14:],
                (series.get("rhr") or [])[-14:],
                (body.get("series") or [])[-14:],
            ],
        },
        "nutrition": {"ok": bool(_nt.get("ok")), "rows": nut_rows},
        "plan": {
            "eyebrow": eyebrow,
            "win": win_txt,
            "when": when,
            "subwhen": subwhen,
            "title": title,
            "desc": desc,
            # 完成状态与「计划 vs 实际」：首页这一条以前只有课名，练完
            # 再回来看和没练时一模一样。
            "state": _pst,
            "state_kind": _pkind,
            "progress": _pprog,
        },
        "week": {
            "day": day,
            "pairs": pairs,
            "km7": km7,
            "side": side,
            "samples": samples,
            # 空态要分两种：「最近 7 天没有」和「一条记录都没有」是两件事。
            "has_acts": bool(acts),
        },
        "chips": {
            "days": st.get("days") or 0,
            # 数据停在旧日期时，把「上次同步」换成可执行的提示。
            "sync": (f"数据截至 {_dd} · 下拉同步" if _stale else
                     f"上次同步 {(_ls_sync[5:16] or '—')}"),
        },
    }


def home_page(layout: dict | None = None) -> str:
    """「今日」tab：把 `home_model()` 排成一页式大屏（0.6.7）。

    `layout` 为 None 时读用户保存的模块布局（`homelayout.load()`）；
    自检/测试可以显式传一份，避免读到本机偏好。

    依据《主页面设计说明》：主页不是展示全部数据的地方，是回答
    「今天怎么样、今天怎么练」的地方。竖屏 6 段（结论条 / 恢复环 /
    负荷带 / 身体 2×2 / 计划一条 / 最近 7 天），宽屏 ≥900px 由同一份
    DOM 重排成 12 栅格 5 面板；宽屏/横屏由 CSS 自动切换，不再放
    「大屏模式」按钮（系统旋转入口已覆盖这件事）；report.py 只保留
    按日期回看与导出，首页不再长出第二个产品。

    冗余入口一并收掉：四个 sec-head 的「完整 XX →」、两张快捷卡、
    卡底那条总进度条、和结论条重复的「今天休息」。
    """
    from . import homefocus as HF
    from . import homelayout as HL

    lay = HL.load() if layout is None else layout
    explicit = str(lay.get("mode") or "") if isinstance(lay, dict) else ""
    saved = HF.saved_mode()
    if explicit in ("focus", "classic"):
        focus = explicit == "focus"
    elif saved in ("focus", "classic"):
        # 用户在「自适应首页」开关里明确选过：以他为准（自定义过经典布局也照办）
        focus = saved == "focus"
    elif isinstance(lay, dict) and lay.get("order") and not HL.is_default(lay):
        # 用户自己排过经典首页（改过顺序/显隐）：保留他的经典首页，不被默认切换盖掉
        focus = False
    else:
        focus = HF.is_focus_mode(None)          # 默认 focus，除非保存了 mode=classic
    if focus:
        return home_focus_page(lay)
    # 只传了 {"mode": "classic"} 时补齐默认模块顺序，经典页才画得出来
    if isinstance(lay, dict) and not lay.get("order"):
        lay = {"mode": "classic", "order": list(HL.DEFAULT_ORDER),
               "off": list(HL.DEFAULT_OFF), "expanded": list(lay.get("expanded") or [])}
    return _home_html(home_model(), lay)


# 默认宽屏的 12 栅格是按这五块命名的；包一层折叠壳后，壳才是栅格子项。
_FOLD_AREA = {
    "hero": "rc-area-h", "load": "rc-area-l", "body": "rc-area-b",
    "plan": "rc-area-p", "week": "rc-area-w",
}
# 赛事提醒/延伸阅读在宽屏默认隐藏；壳也要一起隐藏，否则会留一个空壳。
_FOLD_HIDDEN = {"upcoming": "rc-fold-up", "reading": "rc-fold-rd",
                "ability": "rc-fold-ab"}


def _fold_module(html: str, key: str, opened: bool = False) -> str:
    """把一块首页模块包成「缩略 / 展开」卡片。

    壳只负责裁切和折叠按钮，原板块的 DOM 原样放进 `.rc-fold-clip`；默认宽屏
    的 12 栅格区域名转给壳（`rc-area-*`），否则外层壳不是栅格子项。
    """
    if not html:
        return ""
    cls = ["rc-fold", f"rc-mod-{key}"]
    if key in _FOLD_AREA:
        cls.append(_FOLD_AREA[key])
    if key in _FOLD_HIDDEN:
        cls.append(_FOLD_HIDDEN[key])
    cls.append("rc-open" if opened else "rc-collapsed")
    label = "收起" if opened else "展开详情"
    return (
        f'<div class="{" ".join(cls)}" data-key="{esc(key)}">'
        f'<div class="rc-fold-clip">{html}</div>'
        f'<button class="rc-foldbtn" type="button" data-fold="{esc(key)}" '
        f'aria-expanded="{"true" if opened else "false"}" '
        f'aria-label="{label}" title="{label}">'
        '<span class="rc-foldchev" aria-hidden="true"></span></button>'
        '</div>')


def _hero_block(m: dict) -> str:
    """恢复 hero（结论 + 环 + 三条分解 + 建议 + 口径折叠）。

    抽成函数是为了两处共用：classic 首页的 `_home_html` 与焦点布局（home_focus_page）
    的 recover / datafix 焦点卡。口径仍只读 `m`，这里不取数。
    数据停在两天前或更早时整块降级成「先同步」（见 stale 分支）。
    """
    # ---- 恢复 hero ≈176：一句结论 + 一句解释 + 环 + 3 条分解 + 建议 ---
    advice = ('<div class="rc-advice"><b>今日建议</b>'
              '<div class="rc-advice-list">' + "".join(
        f'<span class="pill ghost">{esc(x)}</span>' for x in m["pills"])
              + '</div></div>')
    # L3 口径：默认收起。分数是相对值，用户最容易问「75 是高还是低」——
    # 依据写在卡片里（para 那句对比），定义收进折叠，不占首屏。
    if m["score"] is not None:
        how = ('<details class="fold"><summary>恢复度怎么算的'
               '<span class="fx">›</span></summary><div class="foldbody">'
               '<p class="note">综合睡眠、HRV、静息心率和近期负荷四项指标，'
               '对照你近 28 天的个人基线打分（满分 100）。分数仅与自己的平时状态相比，'
               '偏低时说明今天适合收着练。</p>'
               '</div></details>')
    else:
        # 首次无数据：空态就是入口，不留一块什么都点不了的空白。
        how = ('<a class="gaprow" href="/me">还没有今日数据'
               '<b>去连接数据源 →</b></a>')
    _est = ('<span class="rc-est" title="睡眠分来自估算">估</span>'
            if m.get("est_sleep") else "")
    _stale_days = int(m.get("stale_days") or 0)
    if _stale_days >= 2:
        # 数据停在两天前或更早：hero 降级成「先同步」。拿旧睡眠 / HRV 算出来的
        # 「今天可以练」是错的建议，宁可让位给一个可执行动作；旧那天的数仍在
        # 「查看看板」里，点进去能回看（/view?date=…）。
        _old_day = str(m.get("data_day") or m.get("day") or "")[:10]
        _old_dd = _old_day[5:].replace("-", "/")
        hero = (
            '<section class="rc-panel rc-hero-panel rc-hero-stale">'
            '<div class="rc-hero"><div class="rc-hero-main">'
            '<div class="rc-hero-t"><i class="rc-dot warn"></i>先同步，再看今天怎么练</div>'
            f'<p class="rc-hero-p">数据停在 {esc(_old_dd)}（{_stale_days} 天前）。'
            '下拉同步拿到最新睡眠、HRV 和负荷后，这里会重新给出今天的判断。</p>'
            '</div></div>'
            f'<a class="gaprow" href="/view?date={esc(_old_day)}">'
            f'看看 {esc(_old_dd)} 那天的状态<b>查看看板 →</b></a>'
            '</section>')
    else:
        hero = (f'<section class="rc-panel rc-hero-panel">'
                f'<div class="rc-hero"><div class="rc-hero-main">'
                f'<div class="rc-hero-t"><i class="rc-dot {m["tone"]}"></i>'
                f'{esc(m["verdict"])}{_est}</div>'
                f'<p class="rc-hero-p">{esc(m["para"])}</p></div>'
                f'{SC.ring_svg(m["score_raw"], alert=m["alert"])}</div>'
                f'<div class="rc-parts">{SC.part_rows(m["parts"], 3)}</div>'
                f'{advice}{how}</section>')
    return hero


def _focus_signals(m: dict, now: dt.datetime | None = None) -> dict:
    """焦点布局的信号：只从 `m` 里挑现成的，不新增取数；缺的留空由 homefocus 回退。"""
    now = now or dt.datetime.now()
    today = now.date().isoformat()
    p = m.get("plan") or {}
    w = m.get("week") or {}
    cells = (m.get("body") or {}).get("cells") or ()
    items = (m.get("load") or {}).get("items") or ()
    try:
        km7 = float(w.get("km7") or 0)
    except (TypeError, ValueError):
        km7 = 0.0
    body_hint = ""
    # 次卡主值已经写「睡眠 x h」，那行看点就给下一格（HRV），别把同一个数说两遍。
    _bh = cells[1] if len(cells) >= 2 and cells[1][1] is not None else (
        cells[0] if cells and cells[0][1] is not None else None)
    if _bh is not None:
        body_hint = f"{str(_bh[0]).split(' · ')[0]} {_bh[1]} {_bh[2]}".strip()
    load_hint = f"{items[2][0]} {items[2][1]}" if len(items) >= 3 and items[2] else ""
    # 近 3 晚睡眠缺口（小时）：从身体面板的睡眠序列（14 天）取最近 3 个有效值，
    # 需求按 metrics.SLEEP_NEED_MIN（8 h）。7 天总缺口在恢复度正常时不该抢焦点
    # （见 homefocus._need_low_ready）；没有序列时留 None，规则退回旧口径。
    sleep_debt_3n = None
    try:
        from . import metrics as _M

        _sp = ((m.get("body") or {}).get("sparks") or [])
        _vals = [v for _d, v in ((_sp[0] if _sp else []) or [])
                 if isinstance(v, (int, float))]
        if _vals:
            _need_h = float(getattr(_M, "SLEEP_NEED_MIN", 480)) / 60.0
            sleep_debt_3n = round(sum(max(0.0, _need_h - v) for v in _vals[-3:]), 2)
    except Exception:              # noqa: BLE001 - 缺睡眠序列就不给这条信号
        sleep_debt_3n = None
    return {
        "now": now.strftime("%Y-%m-%d %H:%M"),
        "today": today,
        "hour": now.hour,
        "stale_days": int(m.get("stale_days") or 0),
        "data_day": str(m.get("data_day") or m.get("day") or "")[:10],
        "readiness": m.get("score"),
        "sleep_debt_h": m.get("sleep_debt_h"),
        "sleep_debt_3n": sleep_debt_3n,
        "has_activity_today": False,
        "just_finished": None,
        "plan_today": str(p.get("title") or "") if p.get("when") == "今天" else "",
        "plan_next": " ".join(x for x in (str(p.get("when") or ""),
                                           str(p.get("title") or "")) if x),
        "week_hint": "",          # 次卡主值已给 km7，那行看点由 _focus_sec 回退到 side
        "body_hint": body_hint,
        "load_hint": load_hint,
        "ability_hint": "",
        "race_name": "",
        "race_days": None,
        "race_hint": "",
        "sources_bad": [],
        "health_hint": "",
    }


def _focus_fill_db(s: dict) -> None:
    """补两条要查库的信号：今天有没有练、是不是 90 分钟内刚练完（只看本机库）。"""
    try:
        from .appapi import DB
        from .store import Store

        today = str(s.get("today") or "")[:10]
        try:
            now = dt.datetime.strptime(str(s.get("now") or ""), "%Y-%m-%d %H:%M")
        except ValueError:
            return
        store = Store(DB)
        try:
            acts = store.activities(today, today)
        finally:
            store.conn.close()
        s["has_activity_today"] = bool(acts)
        best = None
        for a in acts:
            raw = str(a.get("start_ts") or "").strip()
            if not raw:
                continue
            try:
                ts = dt.datetime.fromisoformat(raw[:19])
            except ValueError:
                continue
            ago = (now - ts).total_seconds() / 60.0
            if 0 <= ago <= 90 and (best is None or ago < best["ago_min"]):
                try:
                    km = round(float(a.get("distance_m") or 0) / 1000.0, 1)
                except (TypeError, ValueError):
                    km = 0.0
                # 佳明/高驰的 load 是 long 精度浮点（如 9.1832275390625），
                # 直接拼进文案会拖出一串小数把卡片撑爆；这里先取整再带出去。
                try:
                    _ld = a.get("load")
                    _ld = round(float(_ld)) if _ld not in (None, "") else None
                except (TypeError, ValueError):
                    _ld = None
                best = {"aid": str(a.get("activity_id") or ""), "km": km,
                        "ago_min": int(round(ago)),
                        "name": str(a.get("name") or ""),
                        "dur_s": float(a.get("duration_s") or 0),
                        "load": _ld}
        s["just_finished"] = best
    except Exception as e:             # noqa: BLE001 - 信号缺了只影响排布，不拖垮首页
        from . import diag

        diag.log_exc("ui.focus.signals", e)


def _focus_hms(sec) -> str:
    """秒 → H:MM:SS（赛事目标完赛）。读不到或非正数给空串。"""
    try:
        t = int(round(float(sec)))
    except (TypeError, ValueError):
        return ""
    if t <= 0:
        return ""
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}"


def _ability_brief() -> dict:
    """能力画像摘要（`assess.cached()`，磁盘/内存缓存，不重算）。

    返回 {"overall": 63, "level": "L3 良好", "weak": ("后程", 41),
    "weak_name": "后程维持", "strong": ("有氧", 70)}；没有评估数据就 {}。
    给焦点首页的「能力评估」次卡用，免得卡上只写一句「看能力画像」。
    """
    try:
        from . import ability as ABV
        from . import assess as AS

        d = AS.cached()
    except Exception:              # noqa: BLE001 - 评估缺了只影响一张次卡
        return {}
    scores = {}
    for k, v in (d.get("scores") or {}).items():
        if v is None:
            continue
        try:
            scores[k] = float(v)
        except (TypeError, ValueError):
            continue
    if not scores:
        return {}
    prof = d.get("profile") or {}
    axes = d.get("axes") or {}
    short = getattr(ABV, "SHORT", {}) or {}
    wk = min(scores, key=lambda k: scores[k])
    sk = max(scores, key=lambda k: scores[k])
    try:
        overall = int(round(float(prof.get("overall_road"))))
    except (TypeError, ValueError):
        overall = None
    return {
        "overall": overall,
        "level": str(prof.get("level") or ""),
        "weak": (short.get(wk, wk), int(round(scores[wk]))),
        "weak_key": wk,
        "weak_name": str((axes.get(wk) or {}).get("name") or short.get(wk, wk)),
        "strong": (short.get(sk, sk), int(round(scores[sk]))),
        # 六维分按雷达固定顺序（给次卡右上角的缩略柱用）
        "axes": [(short.get(k, k), int(round(scores[k])))
                 for k in (getattr(ABV, "RADAR_ORDER", ()) or list(scores))
                 if k in scores],
    }


def _ability_change_hint(day: str) -> str:
    """近 7 天评估变化：对比 `assess.trend()` 的今天与 7 天前六维快照。

    只报变化最大且 |Δ| >= 2 分的一维（"后程 +4" / "恢复 -3"）；没有变化、
    没数据或算不出来返回空串（`homefocus.plan()` 会据此退回不带评估的排布）。
    快照有磁盘缓存：命中 ~10ms，首次或新活动后要算一次（写到库旁边的
    `ability_snapshots_<库名>.json`）。
    """
    try:
        from . import ability as ABV
        from . import assess as AS

        d0 = dt.date.fromisoformat(str(day or "")[:10])
        ends = [(d0 - dt.timedelta(days=7)).isoformat(), d0.isoformat()]
        snaps = AS.trend(ends=ends)
    except Exception:              # noqa: BLE001 - 算不出就当没有新评估
        return ""
    if not snaps or len(snaps) < 2 or not snaps[0] or not snaps[1]:
        return ""
    a0 = snaps[0].get("axes") or {}
    a1 = snaps[1].get("axes") or {}
    short = getattr(ABV, "SHORT", {}) or {}
    best = None
    for k in getattr(ABV, "RADAR_ORDER", ()) or list(a1):
        v0, v1 = a0.get(k), a1.get(k)
        if v0 is None or v1 is None:
            continue
        delta = float(v1) - float(v0)
        if abs(delta) >= 2 and (best is None or abs(delta) > abs(best[1])):
            best = (k, delta)
    if not best:
        return ""
    k, delta = best
    lab = short.get(k, k)
    if abs(delta - round(delta)) < 0.05:
        return f"{lab} {int(round(delta)):+d}"
    return f"{lab} {delta:+.1f}"


def _focus_fill_world(s: dict) -> None:
    """补三条「外部状态」信号：最近赛事、数据源健康、近 7 天评估变化。

    都只读本机数据（赛事档案 / `source_health` / 能力快照缓存），取哪条都独立
     try：缺一条只留空，由 `homefocus.plan()` 回退到下一档规则，不拖垮首页。
    """
    today_s = str(s.get("today") or "")[:10]
    day = str(s.get("data_day") or today_s)[:10]

    # 1) 最近一场未完赛的赛事：赛前 3 周内 race 规则接管焦点
    try:
        from . import event as EV

        d = dt.date.fromisoformat(today_s) if today_s else dt.date.today()
        ev = EV.nearest_upcoming(today=d)
        if ev:
            s["race_days"] = int(ev.get("days") or 0)
            s["race_name"] = str(ev.get("short") or ev.get("name") or "比赛")
            bits = []
            try:
                dd = dt.date.fromisoformat(str(ev.get("date") or "")[:10])
                bits.append(dd.strftime("%m/%d") + " 起跑")
            except ValueError:
                pass
            try:
                if float(ev.get("distance_km") or 0) > 0:
                    bits.append(f"{float(ev['distance_km']):g} km")
            except (TypeError, ValueError):
                pass
            gs = _focus_hms(ev.get("goal_s"))
            if gs:
                bits.append(f"目标 {gs}")
            try:
                cd = EV.countdown(EV.load_event(ev["slug"]), today=d)
                if cd.get("gear_total"):
                    bits.append(f"装备 {cd.get('gear_done', 0)}/{cd['gear_total']}")
            except Exception:      # noqa: BLE001 - 装备缺了不算大问题
                pass
            s["race_hint"] = " · ".join(bits)
    except Exception as e:             # noqa: BLE001
        from . import diag

        diag.log_exc("ui.focus.race", e)

    # 2) 今天哪些源没取到：与页头健康条同一本账（source_health）
    try:
        from . import fetch as F

        hs = F.health_summary(day=today_s or dt.date.today().isoformat())
        s["sources_bad"] = list(hs.get("needs") or [])
        items = hs.get("items") or []
        if not items:
            s["health_hint"] = "今天还没取过数"
        elif not s["sources_bad"]:
            s["health_hint"] = "今天取数正常"
    except Exception as e:             # noqa: BLE001
        from . import diag

        diag.log_exc("ui.focus.health", e)

    # 3) 近 7 天评估变化（没有变化 / 没数据就是空，规则自然回退）
    s["ability_hint"] = _ability_change_hint(day)


_FOCUS_DECK_LINK = {
    "recover": "/", "activity": "/history", "race": "/event", "week": "/history?mode=week",
    "ability": "/ai#ability", "plan": "/plan", "body": "/view?date={day}", "load": "/history",
    "health": "/me", "upcoming": "/event", "reading": "/", "group": "/groups", "tools": "/me",
}

_FOCUS_DECK_LABEL = {
    "recover": "恢复", "activity": "最近活动", "race": "赛事", "week": "本周进度",
    "ability": "能力评估", "plan": "训练计划", "body": "身体数据", "load": "训练负荷",
    "health": "取数状态", "upcoming": "赛事提醒", "reading": "延伸阅读",
    "group": "训练小组", "tools": "常用工具",
}

# 主题 → icons.ICONS 的线性图标（§4.12：行图标 18px、只换色不改形状）
_FOCUS_ICON = {
    "recover": "heart", "activity": "run", "race": "flag", "week": "bars",
    "ability": "radar", "plan": "list", "body": "moon", "load": "pulse",
    "health": "sync", "last_state": "clock", "upcoming": "calendar",
    "reading": "book", "group": "users", "tools": "grid", "datafix": "sync",
    "history": "clock",
}


def _focus_icon(topic: str, size: int = 18) -> str:
    """行首图标：认不出的主题给四宫格，绝不返回空（行会少一块视觉锚点）。"""
    from . import icons as IC

    return IC.ico(_FOCUS_ICON.get(topic, "grid"), size)


def _focus_viz(topic: str, m: dict) -> str:
    """次卡右上角的缩略图：有真数据画迷你图（54×22），没有就给主题图标。

    只读 `m` 里现成的序列，不额外取数：
      week → 近 7 天柱；body → 睡眠 14 天趋势；ability → 六维分柱；
      load → 近 14 天 ATL 线；recover → 22px 小环；其余主题 → 18px 线性图标。
    """
    try:
        if topic == "week":
            vals = [v for _d, v in ((m.get("week") or {}).get("pairs") or [])]
            svg = SC.mini_bars(vals, hot=(len(vals) - 1 if vals and vals[-1] else -1))
            if svg:
                return svg
        elif topic == "body":
            sp = ((m.get("body") or {}).get("sparks") or [])
            svg = SC.mini_spark([v for _d, v in (sp[0] if sp else [])])
            if svg:
                return svg
        elif topic == "ability":
            ax = _ability_brief().get("axes") or []
            svg = SC.mini_bars([v for _n, v in ax], max_val=100.0)
            if svg:
                return svg
        elif topic == "load":
            atl = [x for x in ((m.get("load") or {}).get("atl_series") or [])
                   if isinstance(x, (int, float))]
            svg = SC.mini_spark(atl[-14:])
            if svg:
                return svg
        elif topic == "recover":
            svg = SC.mini_ring(m.get("score")) if m.get("score") is not None else ""
            if svg:
                return svg
    except Exception:              # noqa: BLE001 - 小图坏了退回图标，不影响数字
        pass
    return _focus_icon(topic, 18)


def _focus_dd(day: str) -> str:
    d = str(day or "")[:10]
    return d[5:].replace("-", "/") if len(d) >= 10 else ""


def _focus_sec(topic: str, item: dict, m: dict, day: str) -> tuple[str, str, str, str]:
    """一张次卡的（小标题, 主值, 一行看点, 链接）。认不出的主题给通用入口。"""
    hint = str(item.get("hint") or "")
    w = m.get("week") or {}
    p = m.get("plan") or {}
    cells = (m.get("body") or {}).get("cells") or ()
    try:
        km7 = float(w.get("km7") or 0)
    except (TypeError, ValueError):
        km7 = 0.0
    if topic == "plan":
        # 次卡左上角只留「训练计划」四个字：右上角有 54px 缩略图，长标签会被截成
        # 「训练计划 · 下…」；什么时候练已经在副行（明天 · …）里说清楚了。
        lab = "训练计划"
        big = str(p.get("title") or "—")
        # 副行给「什么时候 + 本周进度」；不再拼 plan_next 里的课名（和大值重复）
        hint = " · ".join(x for x in (str(p.get("when") or ""),
                                       str(p.get("win") or "")) if x)[:60]
        return lab, big, hint, "/plan"
    if topic == "body":
        big = "身体数据"
        if cells and cells[0][1] is not None:
            big = f"{str(cells[0][0]).split(' · ')[0]} {cells[0][1]} {cells[0][2]}"
        return "身体数据", big, hint, f"/view?date={day}"
    if topic == "week":
        return ("本周进度", f"{km7:.1f} km · 最近 7 天",
                hint or str(w.get("side") or ""), "/history?mode=week")
    if topic == "ability":
        # 大值优先给综合分（真实画像）；评估变化/最弱维放在看点行。
        br = _ability_brief()
        if br.get("overall"):
            return ("能力评估", f"综合 {br['overall']} 分",
                    hint or "六维雷达 · 证据口径", "/ai#ability")
        return "能力评估", hint or "看能力画像", "六维雷达 · 证据口径", "/ai#ability"
    if topic == "load":
        items = (m.get("load") or {}).get("items") or ()
        big = hint or (f"{items[0][0]} {items[0][1]}" if items else "训练负荷")
        return "训练负荷", big, str(items[2][2]) if len(items) >= 3 else "", "/history"
    if topic == "recover":
        # 大值给分数，副行给结论（`hint` 也是「恢复度 N」，别把同一个数说两遍）
        _sc = m.get("score")
        try:
            _sc = f"恢复度 {float(_sc):.0f}" if _sc is not None else ""
        except (TypeError, ValueError):
            _sc = ""
        _vd = str(m.get("verdict") or "")
        return ("恢复", _sc or _vd or "看今天状态",
                _vd if _vd != hint else "", "/")
    if topic == "last_state":
        dd = _focus_dd(day)
        return ("上次状态", str(m.get("verdict") or "回看那天"),
                hint or (dd + " 数据" if dd else ""), f"/view?date={day}")
    if topic == "health":
        return "取数状态", hint or "看数据源状态", str((m.get("chips") or {}).get("sync") or ""), "/me"
    if topic == "race":
        return "备赛", hint or "还没有赛事", "", "/event"
    if topic == "activity":
        # 富行/次卡都只要一行真值：取最近一次跑的配速/距离，别拿恢复结论顶替
        smps = ((m.get("week") or {}).get("samples") or [])
        smp = next((x for x in smps
                    if str(x.get("type") or "") in ("running", "trail_running", "track_running")),
                   smps[0] if smps else {})
        big = str(smp.get("metric") or smp.get("name") or "").strip()
        return "最近活动", big or str(m.get("verdict") or "看历史活动"), \
            str(smp.get("load") or ""), "/history"
    return str(item.get("label") or topic), hint or "—", "", "/history"


def _focus_body(topic: str, m: dict, s: dict) -> str:
    """Focus 槽的大卡内容：复用现有组件与口径，不另立第二套卡片样式。"""
    if topic == "datafix":
        # 焦点由 signals 判成「数据过期」时，hero 的 stale 分支必须以 signals 为准
        # （m 由调用方给，测试/预览注入的 signals 可能比 m 的 stale_days 更新）。
        mm = dict(m)
        mm["stale_days"] = max(2, int(s.get("stale_days") or 2))
        mm["data_day"] = (str(s.get("data_day") or "")[:10]
                          or m.get("data_day") or m.get("day"))
        return _hero_block(mm)
    if topic == "recover":
        return _hero_block(m)
    if topic == "week":
        w = m.get("week") or {}
        try:
            km7 = float(w.get("km7") or 0)
        except (TypeError, ValueError):
            km7 = 0.0
        bars = ""
        if w.get("pairs"):
            bars = f'<div class="rc-days">{SC.week_bars(w.get("pairs"), w.get("day") or "")}</div>'
        return (
            '<section class="rc-panel">'
            '<div class="rc-eyebrow">本周进度</div>'
            f'<div class="rc-focus-big">{km7:.1f} km · 最近 7 天</div>'
            f'<p class="rc-focus-sub">{esc(str(w.get("side") or "还没有训练记录"))}</p>'
            f'{bars}'
            '<div class="fh-actions"><a class="fh-cta" href="/history?mode=week">'
            '看本周明细</a><span class="fh-cta-note">按天 · 按类型</span></div>'
            '</section>')
    if topic == "activity":
        # 最近一次活动：富摘要（底图+完整轨迹+心率/配速/步频/爬升曲线）。
        # 有明细时由 home_focus_page 预取 `s["recent_act"]`；没有就降级用
        # just_finished / 本周样本的字段拼三格，绝不让卡片空着。
        from . import recentact as _RA

        jf = s.get("just_finished") or {}
        smp = ((m.get("week") or {}).get("samples") or [{}])[0] or {}
        ra = s.get("recent_act") or _RA.from_jf(jf, smp)
        try:
            km7 = float((m.get("week") or {}).get("km7") or 0)
        except (TypeError, ValueError):
            km7 = 0.0
        return _RA.card_html(ra, ago_min=int(jf.get("ago_min") or 0), km7=km7)
    if topic == "race":
        rd = str(s.get("race_days") if s.get("race_days") is not None else "—")
        name = str(s.get("race_name") or "比赛")
        return (
            '<section class="rc-panel">'
            f'<div class="rc-eyebrow">备赛 · D-{esc(rd)}</div>'
            f'<div class="rc-focus-big">距{esc(name)}还有 {esc(rd)} 天</div>'
            f'<p class="rc-focus-sub">{esc(str(s.get("race_hint") or "先看备赛清单，再看本周课表"))}</p>'
            '<div class="fh-actions"><a class="fh-cta" href="/event">'
            '看备赛清单</a><span class="fh-cta-note">课表 · 装备 · 补给</span>'
            '</div></section>')
    return _hero_block(m)


def _focus_mode_row(on: bool) -> str:
    """「我的」页里的「自适应首页」开关行（App / 网页版同一份）。

    和「简洁模式」同款开关视觉：整行是表单 POST → `/__focus/mode`（PRG 回原页），
    网页版由 `webapp._webify` 改写成 `/app/focus/mode`，不依赖 JS。默认自适应，
    给不习惯的人一个明确出口；不占首页正文，避免打断观感。
    """
    to = "classic" if on else "focus"
    desc = ("已开启 · 按情境推荐今天先看什么" if on
            else "已关闭 · 用固定模块首页")
    return ('<form method="post" action="/__focus/mode" class="fm-form">'
            f'<input type="hidden" name="mode" value="{to}">'
            '<button class="row" type="submit">'
            f'<span class="ic a" aria-hidden="true">{_ico(_svg_icon("toggle"))}</span>'
            '<span class="tx"><span class="t">自适应首页</span>'
            f'<span class="d">{esc(desc)}</span></span>'
            f'<span class="sw {"on" if on else "off"}" aria-hidden="true"><i></i></span>'
            '</button></form>')


def _focus_home_html(m: dict, s: dict, pl: dict, decision_id: int = 0,
                     fb: dict | None = None, fw: str = "") -> str:
    """焦点首页三槽：Focus + 最多 2 张次卡 + Deck 一行（只读 m/s/pl，不取数）。

    `decision_id` 是当天结论在 decision_log 的 id：>0 时在 Focus 底部渲染
    「采纳 / 没用」两个表单按钮（POST /__focus/feedback），`fb` 是当前表态。
    """
    day = str(s.get("data_day") or m.get("data_day") or m.get("day") or "")[:10]
    focus = pl.get("focus") or {}
    topic = str(focus.get("topic") or "recover")
    from . import homefocus as HF

    secs = pl.get("secondary") or []
    ctx = str(pl.get("ctx") or "")
    pinned = str(pl.get("pinned") or "")
    # 「为什么先看这块」右边放真按钮（表单 POST→303，不依赖 JS）：
    # 换一个 = 只对当前情境生效（ctx 变了自动失效）；固定 = 长期；恢复自动 = 清掉固定。
    acts = []
    if ctx and secs and not pinned:
        acts.append(
            '<form method="post" action="/__focus/rotate">'
            f'<input type="hidden" name="ctx" value="{esc(ctx)}">'
            f'<input type="hidden" name="to" value="{esc(str(secs[0].get("topic") or ""))}">'
            '<button class="fh-tact" type="submit">换一个</button></form>')
    if pinned:
        acts.append('<form method="post" action="/__focus/auto">'
                    '<button class="fh-tact" type="submit">恢复自动</button></form>')
    elif ctx and topic != "datafix":
        acts.append(
            '<form method="post" action="/__focus/pin">'
            f'<input type="hidden" name="topic" value="{esc(topic)}">'
            '<button class="fh-tact" type="submit">固定这块</button></form>')
    # 操作用「· 」开头接在说明文字后面，跟着段落自然换行（不再右对齐浮在边上）
    _acts = "".join('· ' + a for a in acts)
    why = ('<div class="fh-why"><span>为什么先看这块：'
           f'{esc(str(pl.get("why") or ""))} · {esc(str(focus.get("reason") or ""))}</span>'
           + (f'<span class="fh-acts">{_acts}</span>' if acts else "")
           + '</div>')
    fb_html = ""
    if decision_id:
        _v = str((fb or {}).get("verdict") or "")
        _hint = ("已记下：按这条练了" if _v == "adopted"
                 else "已记下：这条没用" if _v == "useless"
                 else "这个判断对你有帮助吗")
        fb_html = (
            '<div class="fh-fb">'
            f'<span class="fh-fb-t">{esc(_hint)}</span>'
            '<span class="fh-fb-acts">'
            '· <form method="post" action="/__focus/feedback">'
            f'<input type="hidden" name="id" value="{int(decision_id)}">'
            '<input type="hidden" name="verdict" value="adopted">'
            f'<button class="fh-tact{" fb-on" if _v == "adopted" else ""}" '
            'type="submit">采纳</button></form>'
            '· <form method="post" action="/__focus/feedback">'
            f'<input type="hidden" name="id" value="{int(decision_id)}">'
            '<input type="hidden" name="verdict" value="useless">'
            f'<button class="fh-tact{" fb-on" if _v == "useless" else ""}" '
            'type="submit">没用</button></form>'
            '</span></div>')
    focus_html = f'<div class="fh-focus">{_focus_body(topic, m, s)}{why}{fb_html}</div>'
    sec_html = []
    sec_topics = set()
    for it in secs[:2]:
        _t = str(it.get("topic") or "")
        sec_topics.add(_t)
        lab, big, hint, href = _focus_sec(_t, it, m, day)
        viz = _focus_viz(_t, m)
        sec_html.append(
            f'<a class="fh-sec" href="{esc(href)}">'
            f'<span class="fh-sec-hd"><span class="lab">{esc(lab)}</span>'
            + (f'<span class="fh-viz">{viz}</span>' if viz else "")
            + '</span>'
            f'<span class="big">{esc(big)}</span>'
            # 底行同一行放「看点 + 查看 ›」：之前两者各占一行，短文案右侧留一块死白
            f'<span class="fh-sec-ft"><span class="hint">{esc(hint)}</span>'
            '<span class="go">查看 ›</span></span></a>')
    secs_html = f'<div class="fh-secs">{"".join(sec_html)}</div>' if sec_html else ""

    # 「还可以看看」：按 homefocus 的主题关联度排的次要信息（带真值的一行一条），
    # 填补 Focus+次卡之后的大片空白；权重低的入口仍收在下面的折叠里。
    more_rows = []
    more_topics = set()
    for it in pl.get("more") or []:
        t = str(it.get("topic") or "")
        if not t or t in sec_topics or t == topic:
            continue
        lab, big, hint, href = _focus_sec(
            t, {"hint": HF._hint(t, s), "label": it.get("label") or ""}, m, day)
        if str(big).strip() in ("", "—") and not str(hint).strip():
            continue                      # 没真值的入口（如「赛事提醒」）不进富行，留在折叠里
        more_topics.add(t)
        # 富行的标签用短名（「训练计划」而不是「训练计划 · 下一次」），74px 里不折行
        rlab = _FOCUS_DECK_LABEL.get(t) or lab
        ic = _focus_icon(t, 18)
        more_rows.append(
            f'<a class="fh-row" href="{esc(href)}">'
            + (f'<i class="r-ic">{ic}</i>' if ic else "")
            + f'<span class="r-lab">{esc(rlab)}</span>'
            f'<span class="r-main"><b>{esc(big)}</b>'
            + (f'<em>{esc(hint)}</em>' if hint else "")
            + '</span><span class="r-go">›</span></a>')
    more_html = ""
    if more_rows:
        more_html = ('<div class="fh-more"><div class="fh-more-hd">还可以看看</div>'
                     f'<div class="fh-more-list">{"".join(more_rows)}</div></div>')

    links = []
    for t in pl.get("deck") or []:
        if t in more_topics:
            continue
        href = _FOCUS_DECK_LINK.get(t)
        if not href:
            continue
        links.append(f'<a href="{esc(href.replace("{day}", day))}">'
                     f'{esc(_FOCUS_DECK_LABEL.get(t, t))}</a>')
    # 画像与记忆 + 周复盘入口常驻折叠区
    links.append('<a href="/weekreview">本周复盘</a>')
    links.append('<a href="/profile">画像与记忆</a>')
    deck = ""
    if links:
        deck = (f'<details class="fh-deck"><summary><span>更多入口 · {len(links)} 项</span>'
                '<span class="fh-deck-n">展开 ▾</span></summary>'
                f'<div class="fh-links">{"".join(links)}</div></details>')
    return (f'<div class="fh-root" data-variant="{esc(str(pl.get("variant") or ""))}">'
            f'{fw}{focus_html}{secs_html}{more_html}{deck}</div>')


# 首屏到首动作的耗时：用户第一次点 Focus 主按钮 / 次卡 / 富行时，用
# sendBeacon 把毫秒数打回本机 `/__focus/event`（只记耗时，不记内容；失败静默）。
_FOCUS_BEACON_JS = (
    '<script>(function(){var t=Date.now(),sent=false;'
    'function hit(el){while(el&&el!==document){'
    'if(el.classList&&(el.classList.contains("fh-cta")||el.classList.contains("fh-row")'
    '||el.classList.contains("fh-sec")))return true;el=el.parentNode;}return false;}'
    'document.addEventListener("click",function(e){if(sent||!hit(e.target))return;'
    'sent=true;try{navigator.sendBeacon("/__focus/event",'
    '"k=action&ms="+(Date.now()-t));}catch(_){}},true);})();</script>')


def home_focus_page(layout: dict | None = None, signals: dict | None = None,
                    state: dict | None = None, model: dict | None = None) -> str:
    """焦点布局首页（S1）：三个槽由 `homefocus.plan()` 决定，服务端直出。

    开关：`home_focus.json` 的 `mode=focus`（`homefocus.set_mode("focus")`），
    或 `home_page({"mode": "focus"})` 显式指定。与经典首页共用 `home_model()`
    与 `_hero_block()`，口径只有一份。`signals/state/model` 只给测试与预览注入用。
    """
    from . import homefocus as HF

    m = model if model is not None else home_model()
    st = HF.load_state() if state is None else state
    sig = _focus_signals(m)
    _focus_fill_db(sig)
    _focus_fill_world(sig)
    if signals:
        sig.update(signals)
    prof = {"pinned": str(st.get("pinned") or ""),
            "prev_focus": str(st.get("prev_focus") or ""),
            "prev_day": str(st.get("prev_day") or ""),
            "off": st.get("off") or [],
            "swap": st.get("swap") or {}}
    pl = HF.plan(sig, prof)
    # 焦点是「最近活动」时才读这条活动的明细+底图（其他焦点不付这个成本）；
    # 注入 signals 的测试/预览不查库，走 _focus_body 里的降级摘要。
    if (pl.get("focus") or {}).get("topic") == "activity" and signals is None:
        try:
            from . import recentact as _RA
            from .appapi import DB as _DB
            from .store import Store as _Store

            _jf = sig.get("just_finished") or {}
            _st = _Store(_DB)
            try:
                sig["recent_act"] = _RA.summary(
                    _st, str(_jf.get("aid") or "") or None)
            finally:
                _st.conn.close()
        except Exception as e:          # noqa: BLE001 - 摘要失败降级为文本卡
            from . import diag as _dg

            _dg.log_exc("ui.focus.recent_act", e)
    if state is None:
        # 记下今天实际看到的焦点（只改一次，避免每次渲染都改文件 mtime→首页缓存失效）
        _day = str(sig.get("today") or "")
        if (str(st.get("prev_focus") or "") != str(pl["focus"]["topic"])
                or str(st.get("prev_day") or "") != _day[:10]):
            HF.remember_focus(pl["focus"]["topic"], _day)
        # 本地埋点：哪条规则命中了、焦点是谁（focus_stats.json 不进缓存键）
        try:
            HF.record_event("focus_view", day=_day[:10], rule=str(pl.get("rule") or ""),
                            focus=str((pl.get("focus") or {}).get("topic") or ""),
                            pinned=str(pl.get("pinned") or ""),
                            swap="1" if st.get("swap") else "")
        except Exception:          # noqa: BLE001 - 埋点失败绝不影响首页
            pass
    dec_id, fb = 0, None
    if state is None:
        # 记一条当日结论（判断 + 动作 + 规则版本 + Evidence 快照），幂等：
        # 同一天同一版本只留一行；读回当前反馈，页面按钮才知道自己点过没有。
        try:
            from . import memory as _MEM

            dec = m.get("decision") or {}
            _hd = str(dec.get("headline") or "")
            _act = str(dec.get("action") or "")
            if pl.get("variant") == "focus-empty":
                _hd = "数据停更，先同步再看今天"
                _act = "下拉同步设备数据"
            if _hd:
                dec_id = _MEM.log_decision(
                    str(sig.get("today") or "")[:10], _hd, action=_act,
                    rule_version=str(dec.get("rule_version") or ""),
                    evidence_items=m.get("evidence") or [],
                    payload={"rule": str(pl.get("rule") or ""),
                             "focus": str((pl.get("focus") or {}).get("topic") or ""),
                             "pinned": str(pl.get("pinned") or ""),
                             "stale_days": int(sig.get("stale_days") or 0),
                             "score": m.get("score")})
                fb = _MEM.feedback_of(dec_id) if dec_id else None
        except Exception:          # noqa: BLE001 - 记不了决策也不能让首页空着
            dec_id, fb = 0, None
    # 首周三件事（引导设计 §3.3）：行内三张 44px 提示条，做完一件消失一件；
    # 三件全完成返回空串（老用户页面不变）。只读既有数据，不写状态文件。
    fw = ""
    if state is None:
        try:
            from . import firstweek as _FW

            fw = _FW.render()
        except Exception:          # noqa: BLE001 - 引导条坏了不影响首页
            fw = ""
        try:
            # 触发式主动洞察（P2 #13）：只在条件命中时说；已静音的不会再画
            from . import insights as _INS

            fw += _INS.render()
        except Exception:          # noqa: BLE001 - 洞察坏了也不影响首页
            pass
    body = _focus_home_html(m, sig, pl, decision_id=dec_id, fb=fb, fw=fw) + _FOCUS_BEACON_JS
    chips = (chip(f"{m['chips']['days']} 天数据") + chip(m["chips"]["sync"])
             + _health_chips(sig.get("today")))
    _hour = dt.datetime.now().hour
    _greet = ("早上好" if 5 <= _hour < 12
              else "下午好" if 12 <= _hour < 18 else "晚上好")
    _h = page("TODAY · 今日", f"{_greet}，今日状态", "", body, chips,
              screen=True, css=SC.FOCUS_CSS,
              foot="数据在本机计算，离线也能查看，轨迹不会上传。")
    # 首页自动同步脚本：经典首页一直有（`/__sync/today`，含 `__gcOnRenew`）；
    # 自适应首页 2026-12-25 成默认时漏挂了，打开 App 不再自动拉数据——后台
    # 任务又被省电策略冻住的手机（尤其双源用户）数据就停在旧日期，首页只剩
    # 「数据同步」过期卡。这里跟经典页共用同一段脚本。
    return _h.replace("</body>", _AUTO_SYNC_JS + "</body>")


_PROFILE_SHORT = {"goal": "目标", "weekly_runs": "每周", "injury": "伤病",
                  "sleep_need_h": "睡眠", "prefer_time": "习惯", "notes": "备注"}
_FB_TEXT = {"adopted": "采纳了", "useless": "没用"}


def profile_page() -> str:
    """「画像与记忆」页：教练记得的事 + 近 14 天结论与反馈。

    表单逐项提交到 `/__profile/save`（空着就删掉那一项）；下面是
    decision_log / decision_feedback 的最近记录与采纳率（只读）。
    """
    from . import memory as MEM

    rows = []
    for it in MEM.profile_items():
        k = str(it.get("key") or "")
        rows.append(
            f'<label class="setrow"><span>{esc(_PROFILE_SHORT.get(k, it["label"]))}</span>'
            f'<input name="{esc(k)}" value="{esc(it["value"])}" '
            f'placeholder="{esc(it["hint"])}" maxlength="240" '
            'autocomplete="off"></label>')
    form = (
        '<form method="post" action="/__profile/save">'
        '<div class="card"><h3>教练记得的事</h3>'
        '<p class="note">填了之后，首页判断和教练建议会参考这些。空着就是没填。</p>'
        + "".join(rows)
        + '<div class="setrow"><span></span>'
          '<button class="btn primary" type="submit">保存</button></div>'
        '</div></form>')

    sm = MEM.feedback_summary(14)
    brief = MEM.profile_brief()
    if sm.get("rated"):
        line = (f'近 14 天记了 {sm["decisions"]} 条结论，{sm["rated"]} 条有反馈，'
                f'采纳 {sm["adopted"]} 条、没用 {sm["useless"]} 条，'
                f'采纳率 {sm["adoption_rate"]}%')
    elif sm.get("decisions"):
        line = f'近 14 天记了 {sm["decisions"]} 条结论，还没有人表过态'
    else:
        line = "近 14 天还没有结论记录（打开一次今日页就会记一条）"
    stat = ('<div class="card"><h3>最近 14 天</h3>'
            f'<p class="note">{esc(line)}</p>'
            + (f'<p class="tinyline">画像摘要：{esc(brief)}</p>' if brief else "")
            + '</div>')

    recs = MEM.recent_decisions(days=14, limit=8)
    if recs:
        rr = []
        for d in recs:
            _dd = str(d.get("day") or "")[5:].replace("-", "/")
            _fbv = ((d.get("feedback") or {}).get("verdict") or "")
            _tag = _FB_TEXT.get(_fbv, "未表态")
            _txt = str(d.get("headline") or "")
            _act = str(d.get("action") or "")
            rr.append(
                f'<div class="setrow"><span>{esc(_dd)}</span>'
                f'<span>{esc(_txt)}{(" · " + esc(_act)) if _act else ""}'
                f'　{esc(_tag)}</span></div>')
        rec_card = ('<div class="card"><h3>最近的结论</h3>'
                    + "".join(rr) + '</div>')
    else:
        rec_card = ""

    body = form + stat + rec_card
    return page("MEMORY · 画像", "画像与记忆", "教练记得的事，和它最近判断得准不准",
                body, back=("返回今日", "/"))


def weekreview_page() -> str:
    """周复盘页（`garmin_cn/weekreview.py`）：本周建议 → 回应 → 下周 1 件事。"""
    from . import weekreview as WR

    return WR.render()


def _home_html(m: dict, layout: dict | None = None) -> str:
    """今日页的模板：只读 `m`，不做任何取数。

    这里不出现 `Store` / `A.` / `M.`——一旦出现，就说明有口径漏回了模板层。

    板块由 `homelayout` 决定：`m` 仍一次算全（各板块共用同一份
    derive 结果），只是渲染时按用户顺序挑出要显示的那几块。
    """
    hero = _hero_block(m)

    # ---- 负荷带 60：三个数并列，不是三张卡；每个数都带窗口 ----------------
    load_html = ('<section class="rc-load rc-load-panel">'
                 '<div class="rc-load-hd"><span class="rc-eyebrow">训练负荷</span>'
                 '<span class="rc-win">近 7 天 / 42 天</span></div>' + "".join(
        f'<div class="item"><div class="k">{esc(k)}</div>'
        f'<div class="v rc-num">{esc(v)}</div><div class="w">{esc(w)}</div></div>'
        for k, v, w in m["load"]["items"])
        + '<div class="rc-load-chart">'
        + SC.load_chart(m["load"]["ctl_series"], m["load"]["atl_series"])
        + '</div></section>')

    # ---- 身体面板 ≈172：2×2，每格 数值 17 + 变化 + 22px sparkline --------
    b = m["body"]
    cells = tuple(
        SC.body_cell(lab, val, unit, sub, _spark(sp, h=22))
        for (lab, val, unit, sub), sp in zip(b["cells"], b["sparks"]))
    # 横屏由 CSS 隐藏：那边有负荷图和计划，一行小字反而挤。
    _nut_line = ""
    if m["nutrition"]["ok"]:
        _nut_line = ('<div class="rc-nutline">' + "".join(
            f'<span>{lab} {esc(v)}<i>/{esc(t)}{u}</i></span>'
            for lab, v, t, u in m["nutrition"]["rows"]) + '</div>')
    # 三格空着时明说「没同步到」并给出补数入口：以前就是几道「—」，
    # 用户只会以为坏了，也不知道该点哪里。只在前三格（睡眠/HRV/静息心率）里判，
    # 体重是另一条链（秤），不该混进这句话。
    _miss = [lab.split(" · ")[0] for (lab, val, _u, _s) in b["cells"][:3]
             if val is None]
    _miss_line = ("" if not _miss else
                  '<div class="rc-nutline"><a href="/garmin-api">'
                  + "、".join(_miss)
                  + " 今天还没同步到 · 检查连接或补拉近 7 天</a></div>")
    # 小睡单独一行：佳明漏记午睡很常见，而睡眠债是「主睡眠 + 小睡」算的，
    # 少记一段就高估缺口、把今日处方压低。入口放在数据旁边，才有人会去补。
    try:
        _nap_min = int((b.get("nap_min") or 0))
    except (TypeError, ValueError):
        _nap_min = 0
    _nap_line = ('<a class="rc-nutline rc-nap" href="/nap">'
                 + (f'今日小睡 {_nap_min} 分' if _nap_min else '午睡漏记了？')
                 + '<b>补录 →</b></a>')
    body_html = (f'<section class="rc-panel rc-body-panel">'
                 f'<div class="rc-panel-hd"><span class="rc-eyebrow">身体数据</span>'
                 f'<span class="rc-win">近 14 天趋势</span></div>'
                 f'<div class="rc-body">{"".join(cells)}</div>'
                 f'{_nut_line}{_miss_line}{_nap_line}</section>')

    # ---- 计划一条 --------------------------------------------------------
    p = m["plan"]
    # 完成状态：只有「今天」这一条会出现（下一次的课还没到，标「待完成」是错的）
    _st = str(p.get("state") or "")
    _pill = (f'<span class="pill {esc(str(p.get("state_kind") or "mute"))}">'
             f'{esc(_st)}</span>' if _st else "")
    # 进度并进副标题：两条 12px 小字会把计划条撑成三行，反而更难扫
    _desc = str(p.get("desc") or "")
    _prog = str(p.get("progress") or "")
    if _prog:
        _desc = (_desc + " · " + _prog) if _desc else _prog
    # 没有元信息就不渲染副标题，别留一行空白把计划条撑厚。
    desc_html = f'<div class="d">{esc(_desc)}</div>' if _desc else ""
    # 整块可点：原来只有右上角「课表 →」那个小链接能点，手机上根本点不准。
    # 现在整张卡就是一个链接，右侧留个 › 作为「可以进去」的暗示。
    plan_html = (f'<a class="rc-panel rc-plan-panel rc-plan-link" href="/plan?from=today">'
                 f'<div class="rc-panel-hd"><span class="rc-eyebrow">{esc(p["eyebrow"])}</span>'
                 f'<span class="rc-win">{esc(p["win"])}</span></div>'
                 f'<div class="rc-plan"><div class="when"><b>{esc(p["when"])}</b>'
                 f'{esc(p["subwhen"])}</div><div class="what"><div class="th"><div class="t">'
                 f'{esc(p["title"])}</div>{_pill}</div>{desc_html}</div>'
                 f'<span class="chev" aria-hidden="true">›</span>'
                 f'</div></a>')

    # ---- 最近 7 天 ≈300：一个大数 + 7 根柱 + 3 条样本 --------------------
    w = m["week"]
    def _sample(s: dict) -> str:
        """一行最近活动。底纹和文字**分列**：底纹绝对定位在右侧，`.m` 让出
        同样宽度——一图流那种「字压线上」在 44px 高的行里更难读。"""
        from . import artbg as _B

        svg, kind = _B.for_item(s, w=96.0, h=56.0, keep=70, pad=4.0,
                                right_pad=4.0, tr_cls="rb-tr", mu_cls="rb-mu")
        # 有负荷的行底纹要让开（负荷是右对齐的小字），没有就贴到右边
        cls = ("rc-sample" + (f" has-{kind}" if kind else "")
               + (" with-load" if s.get("load") else ""))
        bg = f'<span class="rb" aria-hidden="true">{svg}</span>' if svg else ""
        return (f'<div class="{cls}" data-aid="{esc(s["aid"])}" role="button" '
                f'tabindex="0" aria-label="{esc(s["name"])}">{bg}'
                f'<i class="ico">{_act_icon(s["type"])}</i>'
                f'<div class="m"><div class="t">{esc(s["name"])}</div>'
                f'<div class="d">{esc(s["metric"])}</div></div>'
                f'<div class="r">{esc(s["load"])}</div></div>')

    samples = "".join(_sample(s) for s in w["samples"])
    if not samples:
        # 空态即入口（引导设计 §5）：先说为什么空，再给一个能点的去处。
        if w["has_acts"]:
            samples = ('<a class="gaprow" href="/history">最近 7 天没有训练'
                       '<b>看全部历史 →</b></a>')
        else:
            samples = ('<a class="gaprow" href="/me">还没有跑步记录'
                       '<b>去连接数据源 →</b></a>')
    week_html = (f'<section class="rc-panel rc-week-panel">'
                 f'<div class="rc-panel-hd"><span class="rc-eyebrow lvl3">最近活动</span>'
                 f'<span class="rc-win">最近 7 天</span></div>'
                 f'<div class="rc-week"><div class="rc-week-hd">'
                 f'<div class="big-num rc-num">{w["km7"]:.1f}'
                 f'<small>km · 最近 7 天</small></div>'
                 f'<div class="side">{esc(w["side"])}</div></div>'
                 f'<div class="rc-days">{SC.week_bars(w["pairs"], w["day"])}</div>'
                 f'<div class="rc-samples">{samples}</div></div></section>')

    # ---- 模块化：按用户保存的顺序与开关拼装 ------------------------------
    # `m` 已经算全（各板块共用同一份 derive 结果），这里只决定渲染哪几块。
    from . import homelayout as HL
    from . import homeblocks as HB

    lay = layout or HL.load()
    enabled = HL.enabled(lay)
    parts = {
        "hero": hero,
        "load": load_html,
        "body": body_html,
        "plan": plan_html,
        "upcoming": _upcoming_html(),
        "week": week_html,
        "reading": _reading_card(),
    }
    # 本地模块按需构建：关掉的板块不查库、不读文件，首页不白算。
    _local = {
        "hist_overview": HB.hist_overview,
        "hist_recent": HB.hist_recent,
        "meal": HB.meal,
        "rest": HB.rest,
        "nap": HB.nap,
        "weight": HB.weight,
        "tools": HB.tools,
        "ability": HB.ability,
    }
    for key in enabled:
        if key in parts:
            continue
        if key in _local:
            try:
                parts[key] = _local[key]()
            except Exception:      # noqa: BLE001 - 一块可选内容坏了不该拖垮首页
                parts[key] = ""
        elif key in HL.LAZY:
            # 远程模块：先给占位，页面加载后由 /__block/<id> 换成真实片段。
            _meta = HL.META[key]
            parts[key] = (
                f'<section class="rc-panel rc-lazy" data-lazy="{esc(key)}">'
                f'<div class="rc-panel-hd"><span class="rc-eyebrow">'
                f'{esc(_meta["name"])}</span><span class="rc-win">加载中…</span>'
                f'</div><div class="sk" style="height:74px"></div></section>')
    # 自定义布局不再套宽屏「命名区域」栅格（区域名是按默认顺序写的）。
    # 宽屏用自适应多列（见 screen._CUSTOM），手机仍是单列，DOM 顺序即显示顺序。
    _expanded = set(lay.get("expanded") or ())
    # 训练负荷只有一行三个数（窄屏连曲线都不显示），折叠按钮点了没有任何
    # 可见变化。它不参与「缩略/展开」，直接平铺；宽屏的 grid-area 已经写在
    # `.rc-load` 自己身上（screen.py），不需要外壳。
    _flat = {"load"}
    _chunks = [parts.get(k, "") if k in _flat
               else _fold_module(parts.get(k, ""), k, k in _expanded)
               for k in enabled]
    _has_fold = any(k not in _expanded and k not in _flat for k in enabled)
    _cls = "rc-screen" if HL.is_default(lay) else "rc-screen rc-custom"
    if _has_fold:
        _cls += " rc-has-fold"
    body_html_all = (f'<div class="{_cls}">' + _FOLD_BOOT
                     + "".join(_chunks) + '</div>')
    # 只留两个数据胶囊：宽屏自动铺成大屏，不再需要第三个按钮。
    # 一图流也不再挂页头：那枚胶囊在横屏大屏里孤零零地压着结论条，
    # 0.6.13 起统一收进「我的」页的低频动作列表。
    chips = (chip(f"{m['chips']['days']} 天数据") + chip(m["chips"]["sync"])
             + _health_chips())
    _hour = dt.datetime.now().hour
    _greet = ("早上好" if 5 <= _hour < 12
              else "下午好" if 12 <= _hour < 18 else "晚上好")
    _h = page("TODAY · 今日", f"{_greet}，今日状态", "", body_html_all, chips,
              screen=True,
              foot=("数据在本机计算，离线也能查看，轨迹不会上传。"
                    "静息心率来自每天同步的记录，可能和设备里设置心率区间时用的数值不同。"))
    # 打开首页时自动拉一次佳明云（今天/昨天）。onResume 只补传本地数据，
    # 后台任务也只补传，两者都不拉佳明——所以跑完回来打开 App 看不到新活动，
    # 以前必须手动去「数据源」点同步。同步逻辑在 serve 的 /__sync/today。
    _scripts = _FOLD_JS + _AUTO_SYNC_JS
    if any(k in HL.LAZY for k in enabled):
        _scripts = _LAZY_JS + _scripts
    return _h.replace("</body>", _scripts + "</body>")


# 首页加载后静默同步一次。自包含（元素自己创建），不依赖页面结构。
# 三种结果分开处理：有新增就提示并刷新；要重新登录就明说；其余静默。
# 「要重新登录」是唯一必须打扰用户的情况——佳明 JWT 几小时过期，后台不能
# 存密码，所以它必然会周期性发生。以前这里一律静默，表现就是「打开软件
# 不自动更新，还得手拉」，而且完全看不出原因。
# 折叠开关：没有 JS 时按钮隐藏、卡片全展开；有 JS 时按保存的 expanded 状态裁切。
_FOLD_BOOT = '<script>document.documentElement.classList.add("rc-js")</script>'
_FOLD_JS = """<script>(function(){
  var btns=document.querySelectorAll('.rc-foldbtn');
  if(!btns.length)return;
  var timer=null;
  function expanded(){
    return Array.prototype.slice.call(document.querySelectorAll('.rc-fold.rc-open'))
      .map(function(e){return e.getAttribute('data-key');});
  }
  function save(){
    clearTimeout(timer);
    timer=setTimeout(function(){
      fetch('/__home-layout',{
        method:'POST',credentials:'same-origin',
        headers:{'Content-Type':'application/json'},
        body:JSON.stringify({expanded:expanded()})
      }).catch(function(){});
    },250);
  }
  Array.prototype.forEach.call(btns,function(b){
    b.addEventListener('click',function(){
      var fold=b.closest('.rc-fold');
      if(!fold)return;
      var open=fold.classList.contains('rc-open');
      fold.classList.toggle('rc-open',!open);
      fold.classList.toggle('rc-collapsed',open);
      b.setAttribute('aria-expanded',open?'false':'true');
      b.setAttribute('aria-label',open?'展开详情':'收起');
      b.title=open?'展开详情':'收起';
      var screen=document.querySelector('.rc-screen');
      if(screen)screen.classList.toggle('rc-has-fold',
        !!document.querySelector('.rc-fold.rc-collapsed'));
      save();
    });
  });
})();</script>"""


_AUTO_SYNC_JS = """<script>(function(){
  function tip(html,ms){
    var m=document.getElementById('rc-auto');
    if(!m){m=document.createElement('div');m.id='rc-auto';
      m.style.cssText='position:fixed;left:50%;top:14px;transform:translateX(-50%);'
        +'z-index:99;background:var(--surface,#0E1624);color:var(--ink,#EDF3FA);padding:10px 16px;'
        +'border:1px solid var(--line-brand);border-radius:999px;font-size:12px;'
        +'box-shadow:var(--e2);max-width:88vw';
      document.body.appendChild(m);}
    m.innerHTML=html;
    if(ms>0)setTimeout(function(){m&&m.parentNode&&m.remove();},ms);
    return m;
  }
  function run(){
    // 每次重跑前撤掉旧提示：隐藏 WebView 续签成功后要清掉「需要登录」那条
    var old=document.getElementById('rc-auto');
    if(old&&old.parentNode)old.parentNode.removeChild(old);
    fetch('/__sync/today',{credentials:'same-origin'})
     .then(function(r){return r.json();})
     .then(function(d){
       if(!d)return;
       if(d.need_key&&d.need_key.length){
         var t2=tip('',0);
         var a2=document.createElement('a');
         a2.href='/garmin-api';a2.textContent='佳明 API 密钥已失效，点此重新配置';
         a2.style.cssText='color:var(--brand-ink);text-decoration:underline';
         t2.appendChild(a2);
         var x2=document.createElement('span');
         x2.textContent='×';x2.setAttribute('role','button');
         x2.setAttribute('aria-label','关闭提示');
         x2.style.cssText='margin-left:10px;color:#8aa0b8;cursor:pointer;'
           +'padding:0 2px;font-size:15px;line-height:1';
         x2.onclick=function(){t2.remove();};
         t2.appendChild(x2);
         return;
       }
       if(d.need_login&&d.need_login.length){
         // 必须点名数据源：只说「登录已过期」会被理解成 App 账号出问题。
         var names={garmin:'佳明',coros:'高驰',keep:'Keep'};
         var who=d.need_login.map(function(n){return names[n]||n;}).join('、');
         var a=document.createElement('a');
         a.href='/me';a.textContent=who+'连接已过期，点这里重新连接';
         a.style.cssText='color:#7fd1ff;text-decoration:underline';
         var t=tip('',0);
         t.appendChild(a);
         // 提示本身可以收起；6 小时内不会重复弹（节流在服务端，见 serve._auto_sync）
         var x=document.createElement('span');
         x.textContent='×';x.setAttribute('role','button');
         x.setAttribute('aria-label','关闭提示');
         x.style.cssText='margin-left:10px;color:#8aa0b8;cursor:pointer;'
           +'padding:0 2px;font-size:15px;line-height:1';
         x.onclick=function(){t.remove();};
         t.appendChild(x);
         return;
       }
       if(!d.ok||!(d.new>0))return;
       tip('已同步 '+d.new+' 条新活动',0);
       setTimeout(function(){location.reload();},1200);
     }).catch(function(){});
  }
  setTimeout(run,2200);
  // 隐藏 WebView 续签成功后由原生调进来（SilentGarmin.onRenewed）：再同步一次
  window.__gcOnRenew=function(){ setTimeout(run,300); };
})();</script>"""


# 远程模块（AI / 小组）的懒加载：首页先渲染占位，脚本逐个换掉。
# 每个请求独立失败、独立重试，一块慢或一块挂了都不影响其它块。
_LAZY_JS = """<script>(function(){
  function fail(el){
    var w=el.querySelector('.rc-win');if(w)w.textContent='加载失败';
    var b=el.querySelector('.sk');if(!b)return;
    b.className='note';
    b.textContent='暂时加载不出来';
    var a=document.createElement('a');
    a.href='javascript:void(0)';
    a.textContent=' 重试';
    a.style.cssText='color:var(--brand-ink);text-decoration:underline';
    a.onclick=function(){location.reload();};
    b.appendChild(a);
  }
  function load(el){
    var key=el.getAttribute('data-lazy');if(!key)return;
    fetch('/__block/'+key,{credentials:'same-origin'})
      .then(function(r){
        if(!r.ok)throw new Error('status');
        return r.text();
      })
      .then(function(h){
        if(!h||!h.trim())throw new Error('empty');
        // 用 DOM 替换而不是 outerHTML：占位上的 rc-mod-<id> 要带到新节点上，
        // 否则宽屏按模块排版的类名会在远程内容回来那一刻丢掉。
        var t=document.createElement('template');
        t.innerHTML=h.trim();
        var node=t.content.firstElementChild;
        if(node){
          node.classList.add('rc-mod-'+key);
          el.replaceWith(node);
        }else{
          el.outerHTML=h;
        }
      })
      .catch(function(e){fail(el,e);});
  }
  var all=document.querySelectorAll('.rc-lazy[data-lazy]');
  for(var i=0;i<all.length;i++)load(all[i]);
})();</script>"""


def _hero_tone(res: dict, score) -> str:
    """hero 那颗状态点的颜色：优先用裁决的语气，退回去再按分数。"""
    try:
        t = str(T.stance(res).get("tone") or "")
    except Exception:      # noqa: BLE001 - 拿不到就按分数，不影响页面
        t = ""
    if t in ("ok", "warn", "bad"):
        return t
    if t == "run":         # 「可以练，别加量」不是警告，仍然算正常
        return "ok"
    return ("bad" if (score is not None and score < 50)
            else "warn" if (score is not None and score < 70) else "ok")


def _verdict(score, res: dict | None = None) -> str:
    """结论条的一句话判断。口径在 `todayapi.verdict`，这里只转发。

    一定要把 `res` 传下去：只给分数就会绕开「睡眠债/负荷/HRV」这些降级条件，
    首页说「可以按计划练」而处方说「轻松有氧」。
    """
    return T.verdict(score, res)


def _baseline_delta(hist: list, score) -> int | None:
    """相对近 28 天基线的差。口径在 `todayapi.baseline_delta`。"""
    return T.baseline_delta(hist, score)


def _session(res: dict) -> str:
    """今日处方。口径在 `todayapi.session`（网页版调同一个）。"""
    return T.session(res)


def _mask_email(v) -> str:
    """邮箱打码：`a***@qq.com`。

    页面里直接显示完整登录邮箱，和项目自己的隐私立场不一致
    （`appapi._mask_uid` 早就在打码了）。打码规则对短账号也要安全。
    """
    s = str(v or "").strip()
    if not s or "@" not in s:
        return s
    name, _, domain = s.partition("@")
    if not name:
        return s
    keep = name[0]
    return f"{keep}***@{domain}"


def _act_metric(a: dict, want_load: bool = True) -> str:
    """活动行的一行摘要。按类型给不同指标 —— 力量课写「0.00 km · 配速 —」
    会被读成「跑了 0 公里」，明明是没跑。

    `want_load=False` 时不带「负荷 N」：负荷挪到行尾单独一列，
    和参考稿「左边数据、右边负荷」的分栏一致。
    """
    dist = float(a.get("distance_m") or 0) / 1000.0
    dur = float(a.get("duration_s") or 0) / 60.0
    from .sports import metric_text
    kind = str(a.get("type") or "")
    bits: list[str] = []
    if kind in ("running", "trail_running", "walking") or dist >= 0.1:
        if dist >= 0.1:
            bits.append(f"{dist:.2f} km")
        if dist > 0:
            bits.append(metric_text(a, label=True))
        elif dur >= 1:
            bits.append(f"{dur:.0f} 分钟")
    else:
        # 骑行/力量/游泳这类：距离要么是 0 要么不是一个量级，只报时长
        if dist >= 0.1:
            bits.append(f"{dist:.2f} km")
        if dur >= 1:
            bits.append(f"{dur:.0f} 分钟")
        te = a.get("training_load") or a.get("load")
        if te and want_load:
            bits.append(f"负荷 {int(te)}")
    return " · ".join(bits) or "已记录"


# 活动类型 → 行首的小图标。用内联 SVG 而不是 emoji：emoji 在 WebView 里
# 是彩色位图，一列下来五颜六色，和「只有数据和状态着色」的规矩打架。
_ACT_ICONS = {
    "run": ('<circle cx="9.6" cy="3.6" r="1.5"/>'
            '<path d="M9.2 5.6L7.4 8.8"/>'
            '<path d="M7.4 8.8L5.4 12.4"/><path d="M7.4 8.8L10 12.2"/>'
            '<path d="M5.8 6.6l3.6 1.2"/>'),
    "bike": ('<circle cx="3.9" cy="11.2" r="2.5"/><circle cx="12.1" cy="11.2" r="2.5"/>'
             '<path d="M3.9 11.2l2.4-5.4h3.1l2.7 5.4"/><path d="M6.3 5.8l1.8 5.4"/>'),
    "strength": ('<path d="M4.3 6v4"/><path d="M5.9 4.9v6.2"/><path d="M10.1 4.9v6.2"/>'
                 '<path d="M11.7 6v4"/><path d="M5.9 8h4.2"/>'),
    "swim": ('<path d="M2.2 10.4c1.4-1.5 2.8-1.5 4.2 0s2.8 1.5 4.2 0 2.8-1.5 4.2 0"/>'
             '<path d="M2.2 13.2c1.4-1.5 2.8-1.5 4.2 0s2.8 1.5 4.2 0 2.8-1.5 4.2 0"/>'
             '<circle cx="10.6" cy="4.4" r="1.3"/>'),
    "walk": ('<path d="M8.6 5.6l-1 3.4 1.8 1.6"/>'
             '<path d="M7.6 9l-1.2 3.4"/><path d="M9.4 10.6l1.2 2.4"/>'
             '<circle cx="8.8" cy="3.4" r="1.4"/>'),
}


def _act_icon(kind: str) -> str:
    """按活动类型取行首图标。未知类型给一个中性圆点，不留空白方块。"""
    k = str(kind or "").lower()
    if "bik" in k or "cycl" in k:
        key = "bike"
    elif "swim" in k:
        key = "swim"
    elif "strength" in k or "weight" in k or "gym" in k:
        key = "strength"
    elif "walk" in k or "hik" in k:
        key = "walk"
    elif "run" in k:
        key = "run"
    else:
        key = ""
    if not key:
        return ('<svg viewBox="0 0 16 16" width="16" height="16" fill="none" '
                'stroke="currentColor" stroke-width="1.5" aria-hidden="true">'
                '<circle cx="8" cy="8" r="4.2"/></svg>')
    return ('<svg viewBox="0 0 16 16" width="16" height="16" fill="none" '
            'stroke="currentColor" stroke-width="1.5" stroke-linecap="round" '
            'stroke-linejoin="round" aria-hidden="true">'
            + _ACT_ICONS[key] + "</svg>")


def _plan_name(name) -> str:
    """课名去掉「W2 周二」这种内部周标签。

    它可能出现在开头（课表标题），也可能夹在活动名中间——手表会把课名写进
    活动名，于是变成「西安市 - W2 周二 10km@E」。左侧已经有星期，标题里
    再写一遍是重复，用户也不该看到「W2」这种开发口径。
    """
    t = str(name or "").strip()
    if not t:
        return "训练"
    t = re.sub(r"W\d+\s*周[一二三四五六日]\s*", "", t)
    t = t.strip(" -·—")
    return t or "训练"


def _plan_meta(item: dict) -> str:
    """一条课表的副标题：距离 · 时长 · 训练效果 · 运动类型。"""
    bits = []
    if item.get("km"):
        bits.append(f'{item["km"]} km')
    if item.get("minutes"):
        bits.append(f'{item["minutes"]} 分钟')
    if item.get("effect"):
        bits.append(str(item["effect"]))
    # 名字里已经带了这个词（「骑行 恢复」+ 骑行）就别再补一遍，副标题会重复
    _sp = str(item.get("sport") or "")
    if _sp and _sp != "跑步" and _sp not in str(item.get("name") or ""):
        bits.append(_sp)
    # 没有元信息就返回空串，由调用方决定不渲染副标题。
    # 以前兜底成「未标注强度」：七行课表七个「未标注」，像解析失败。
    return " · ".join(bits)


def _plan_items_line(items: list[dict]) -> str:
    return "；".join(
        _plan_name(x.get("name")) + (f' {x["minutes"]}′' if x.get("minutes") else "")
        for x in items) or "—"


def _plan_row(pl: dict, day: str) -> dict:
    """取某一天的课表行。本周那 7 行带着 done/acts，`today` 字段不一定齐。"""
    for w in pl.get("week") or []:
        if str(w.get("date") or "") == day:
            return w
    t = pl.get("today") or {}
    return t if str(t.get("date") or "") == day else {}


def _plan_state(row: dict) -> tuple[str, str]:
    """这一天练完没有：(文案, 胶囊类)。空文案表示不用标。

    口径直接用 `plan.annotate` 算出的 done/trained，首页和计划页调同一个
    函数——两处各判一次的话，同一天会出现「首页已完成、计划页待完成」。
    """
    its = [x for x in (row.get("items") or []) if not x.get("rest")]
    acts = row.get("acts") or []
    if row.get("done"):
        return "已完成", "ok"
    if its and acts:
        # 「已练」= 这门课开始了但没练够。**类型必须对得上**：课表是 6 km 跑步、
        # 当天只骑了 4.2 km 通勤，那门课根本没开始，说「已练」会让人以为做了
        # 一半（线上就是这么标的）。过去的日子算「未完成」，今天/将来算「待完成」。
        # `partial=None`（记录里没类型）时沿用旧口径，宁可宽不要误判成没练。
        if row.get("partial") is False:
            return ("未完成", "bad") if row.get("missed") else ("待完成", "mute")
        return "已练", "warn"
    if its:
        return "待完成", "mute"
    if acts:
        return "计划外", "mute"
    return "", ""


def _plan_progress(row: dict) -> str:
    """计划 vs 实际：有距离报距离，只有时长报时长，都没有就不编。"""
    def _f(v) -> float:
        try:
            return float(v or 0)
        except (TypeError, ValueError):
            return 0.0

    its = [x for x in (row.get("items") or []) if not x.get("rest")]
    acts = row.get("acts") or []
    pk = sum(_f(x.get("km")) for x in its)
    pm = sum(_f(x.get("minutes")) for x in its)
    # 「实际」只算**同类型**的活动：课表是跑步时把骑行里程算进来，会显示
    # 「实际 4.20 km」，看着像完成了一半。别类活动在卡片末尾「另练了」单列。
    from .sports import family, item_family

    fams = {item_family(x) for x in its}
    fams.discard("")
    if fams:
        acts = [a for a in acts
                if family(a.get("sport_key") or a.get("type")) in fams]
    # 活动记录有两种口径：日历那套给 km / minutes，本地库给 distance_m /
    # duration_s。只认一种，另一种就永远显示不出「实际」。
    ak = sum(_f(a.get("distance_m")) or _f(a.get("km")) * 1000
             for a in acts) / 1000
    am = sum(_f(a.get("duration_s")) or _f(a.get("minutes")) * 60
             for a in acts) / 60
    # 只报实际值：上面那行已经是计划值，再写一遍「计划 10 km」等于同一句说两次
    if pk and ak:
        return f"实际 {ak:.2f} km"
    if pm and am:
        return f"实际 {am:.0f} 分钟"
    return ""


def _plan_mark_form(day: str, mark: str = "") -> str:
    """今日课次「完成 / 跳过」的 CTA。普通 form POST `/__plan/mark`（网页版改写
    成 `/app/plan/mark`），不依赖原生桥——改动不需要重打 APK。

    没标 → 两个按钮「完成了」（主）/「今天跳过」；标过 → 只留状态胶囊 +「撤销」。
    """
    _next = '<input type="hidden" name="next" value="/plan">'
    _day = f'<input type="hidden" name="day" value="{esc(day)}">'
    if mark in ("done", "skip"):
        # 状态胶囊已经在卡片右上（「已完成」/「已跳过」），这里只留撤销
        return ('<div class="plan-mark">'
                '<form method="post" action="/__plan/mark">'
                + _day + _next +
                '<input type="hidden" name="mark" value="">'
                '<button class="btn ghost sm" type="submit">撤销</button></form>'
                '</div>')
    return ('<div class="plan-mark">'
            '<form method="post" action="/__plan/mark">'
            + _day + _next +
            '<button class="btn primary sm" type="submit" name="mark" value="done">完成了</button>'
            '</form>'
            '<form method="post" action="/__plan/mark">'
            + _day + _next +
            '<button class="btn sm" type="submit" name="mark" value="skip">今天跳过</button>'
            '</form></div>')


def _today_plan_card(pl: dict, when: str = "今天", mark: str = "") -> str:
    """今日课表卡片：**课表**只说计划，实际练了什么单列一行。

    这里有一条容易搞错的分界：日历里的 `activity` 是「已经做完的记录」，
    不是排课。所以通勤骑车、临时去跑的五公里，都不该把「今天休息」顶掉。
    以前把它当计划显示，结果课表上写着「骑行 409.3 公里 · 18 分钟」——
    那是早上骑车上班，跟今天的训练安排没关系。

    现在：没排课 → 标题就是「休息」；确实练过 → 底下加一行「今天练过：…」，
    数据仍可读，但不会被误当成课表。

    `when` 是「这一卡说的是哪天」：正常是「今天」，课表快照过期时由调用方传
    具体日期（「05/30」）——否则整页写着「今天休息」，而今天其实是半年后。
    """
    t = pl.get("today") or {}
    items = t.get("items") or []
    acts = t.get("acts") or []
    # trained 只表示「今天练过了」；没排课但去骑了车，不能算课表完成。
    # 状态文案统一走 `_plan_state`（和首页、本周 7 行同一个口径）。
    trained = bool(t.get("trained")) or bool(acts)
    _st, _kind = _plan_state(t)
    # 用户自己标的「完成 / 跳过」压过推断态：说完成了就是完成了
    if mark == "done":
        _st, _kind = "已完成", "ok"
    elif mark == "skip":
        _st, _kind = "已跳过", "mute"
    _st_html = f'<span class="pill {esc(_kind)}">{esc(_st)}</span>' if _st else ""
    _prog = _plan_progress(t)
    _prog_html = f'<div class="n">{esc(_prog)}</div>' if _prog else ""

    # 本地兜底（备赛课表 / 今日处方）不是佳明课表，必须写出来 —— 而且要写原因：
    # 只说「本地推算」，用户不知道该去重新登录还是该怪数据。
    _src = str(pl.get("source") or "")
    _why = str(pl.get("note") or "").strip() or "暂未同步到平台课表"
    local_tag = (f'<div class="n" style="color:var(--amber)">本地训练安排 · {esc(_why)}</div>'
                 if _src and _src != "calendar" else "")

    if items:
        it = items[0]
        # 副标题为空就别留一行空白（「12层×2」这种没有距离/时长的课会留个空 div）
        _meta = _plan_meta(it)
        _meta_html = f'<div class="n">{esc(_meta)}</div>' if _meta else ""

        def _tail(x: dict) -> str:
            m = _plan_meta(x)
            return f' · {esc(m)}' if m else ""

        more = "".join(
            f'<div class="n">另：{esc(x.get("name") or "训练")}{_tail(x)}</div>'
            for x in items[1:])
        # 计划里的课 + 实际做完了：把完成的记录也列出来，别只放一个小角标
        if acts:
            more += "".join(
                f'<div class="n">另练了：{esc(_plan_name(a.get("name")))}{_tail(a)}</div>'
                for a in acts[:2])
        # 本周完成度：一排小段（参考稿的做法）。超过 12 次就不画，
        # 十几段挤在 380px 里每段只剩几像素，反而看不出完成了几次。
        _wt = int(pl.get("week_planned") or 0)
        _wd = int(pl.get("week_done") or 0)
        wseg = ""
        if 0 < _wt <= 12:
            wseg = ('<div class="wseg" aria-label="本周已完成 '
                    f'{_wd} / {_wt} 次">' + "".join(
                        f'<i class="{"on" if i < _wd else ""}"></i>'
                        for i in range(_wt)) + "</div>")
        # 完成 / 跳过 CTA：只对「今天」、有课的日子、且还没被活动证实练完时给
        #（已练过/标过的不必再问；标过的只留撤销）
        _cta = ""
        _day = str(t.get("date") or "")[:10]
        if when == "今天" and _day and (mark or not trained):
            _cta = _plan_mark_form(_day, mark)
        return (f'<div class="plan-hero"><div class="ph"><div class="t">'
                f'{esc(_plan_name(it.get("name")))}</div>{_st_html}</div>'
                + (f'<div class="d">{esc(it.get("detail"))}</div>' if it.get("detail") else "")
                + f'{_meta_html}{_prog_html}{wseg}{more}{local_tag}{_cta}</div>')

    nxt = pl.get("next_date")
    if nxt:
        tip = f'下一次：{esc(nxt)} · {esc(_plan_items_line(pl.get("next_items") or []))}'
    elif t.get("note"):
        # 本地兜底给的「为什么休息」比「本周没有排课」有用得多
        tip = esc(t["note"])
    else:
        tip = "本周还没排课。想活动的话，按今天的状态轻松练一练。"

    # 今天确实练过：单独列一行，语气是「记录」而不是「课表」
    done_html = ""
    if acts:
        a = acts[0]
        done_html = (f'<div class="n">{esc(when)}练过：{esc(a.get("name") or "训练")}'
                     f' · {esc(_plan_meta(a))}</div>')
        done_html += "".join(
            f'<div class="n">另：{esc(x.get("name"))} · {esc(_plan_meta(x))}</div>'
            for x in acts[1:3])
    elif trained:
        # 本地库有活动但日历没有记录（高驰的活动不进佳明日历）。
        # 这句说的是「练过了」，不是「完成了课表」。
        done_html = f'<div class="n">{esc(when)}的活动已同步，可在历史页查看。</div>'

    return (f'<div class="plan-hero"><div class="ph"><div class="t">{esc(when)}休息</div>'
            f'{_st_html}</div><div class="d">{tip}</div>{_prog_html}{done_html}'
            f'{local_tag}</div>')


def plan_model(qs: dict | None = None) -> dict:
    """计划页的数据包：只做取数，不做排版。

    这一页要三样东西：课表（`A.plan`，没有快照时会联网一次）、骑行 FTP
    （步骤按它换成瓦数）、有没有连高驰（决定要不要显示导入入口）。
    模板 `plan_page` 用 `m` 排版，不再自己调这三处——和今日页同一套分法。
    """
    from . import appapi as A
    from .sports import profile

    # `?d=YYYY-MM-DD` 只给快照/回看用：页面结构里「今天」落在哪一行会跟着
    # 当天日期变，`tools/page_golden.py` 靠它把「今天」钉死，否则每天红一次。
    _qs = qs or {}
    _d = str((_qs.get("d") or [""])[0] if isinstance(_qs.get("d"), list)
             else (_qs.get("d") or ""))[:10] or None
    r = A.plan(False, date=_d)
    # 快照可能是很久以前那次同步落下的（网页版尤其：计划走日历接口，
    # 只有同步才会更新）。页面必须**如实说自己看的是哪一天**——否则
    # 「周六 05/30」旁边挂一个「今天」，用户会以为日期错了。
    _anchor = str((r.get("today") or {}).get("date") or "")
    _today = _d or dt.date.today().isoformat()
    return {
        "ok": bool(r.get("ok")),
        "error": str(r.get("error") or ""),
        "plan": r,
        "anchor": _anchor,
        "today_iso": _today,
        "stale": bool(_anchor and _anchor != _today),
        "ftp": profile("bike").get("ftp_w") or None,
        "coros": bool(A.data_source().get("coros")),
    }


def plan_page(qs: dict | None = None, web: bool = False) -> str:
    """训练计划二级页（属「今日」tab）：今日课表 + 本周 7 天 + 计划信息。

    数据来自佳明计划快照或本地教练建议；本地生成内容可预览后导入高驰。
    """
    m = plan_model(qs)
    r = m["plan"]
    if not m["ok"]:
        body = ('<div class="card"><div class="empty"><b>还没读到训练计划</b>'
                f'{esc(m["error"] or "先回今日页下拉同步一次")}</div>'
                '<div class="pager"><div class="btn primary" data-act="planRefresh">'
                '重新读取</div></div></div>')
        return page("PLAN · 训练计划", "今天练什么", "查看已同步的课表和本机训练建议",
                    sec("状态", body), chip("本机记录"), back=("返回今日", "/"))

    ph = r.get("phase") or {}
    if r.get("source") == "calendar":
        _wk = (f'{r.get("week_done") or 0}/{r.get("week_planned") or 0} 完成'
               if r.get("week_planned") else f'本周 {7 - (r.get("rest_days_in_week") or 0)} 练')
        chips = (chip("佳明日历", "ok") +
                 chip(f'{r.get("start")} ~ {r.get("end")}') +
                 (chip(f'更新于 {str(m.get("anchor") or "")[5:]}', "warn")
                  if m.get("stale") else chip(_wk)))
    elif r.get("source") in ("raceplan", "coach"):
        _pname = str(r.get("name") or "").strip()
        chips = (chip("本地生成", "ok") +
                 (chip(_pname) if _pname and _pname != "本地教练计划" else ""))
    else:
        chips = (chip("教练计划", "ok") +
                 (chip(str(r["level"])) if r.get("level") else "") +
                 (chip(f'{r["weeks"]} 周') if r.get("weeks") else "") +
                 (chip(f'当前 {ph["label"]}') if ph.get("label") else "") +
                 (chip(f'每周约 {r["per_week"]} 次') if r.get("per_week") else ""))

    # 快照过期时**不要**给任何一行挂「今天」：那行是半年多前的日期，
    # 旁边写个「今天」比不写更糟（用户会以为日期算错了）。横幅里已经说明
    # 今天是哪一天、快照是哪一天。
    today_iso = None if m.get("stale") else (r.get("today") or {}).get("date")
    # ---- arknights：周总量卡（大数字 + 周日期条 + 深墨数据带）-------------
    # 设计稿的「训练」页第一眼是「这周该跑多少 / 完成到哪」，然后才是逐日课表。
    # 原来只有一张卡片里的竖排 7 行，整周的形状和总量都看不出来。
    _ak_head = ""
    from . import theme as _THP
    if _THP.current() == _THP.ARKNIGHTS and r.get("week"):
        from . import arkskin as _AKP

        _days = []
        _planned = _done_km = 0.0
        for _d in r["week"]:
            _its = _d.get("items") or []
            _km = sum(float(x.get("km") or 0) for x in _its)
            _akm = sum(float(a.get("distance_m") or 0) / 1000.0
                       for a in (_d.get("acts") or []))
            _planned += _km
            _done_km += _akm
            # 计划 0 km 且当天没练 → REST。不能只看 rest 标记：课表里的「休息」
            # 有时是一条 km 为空的课，标记是 False，周条就会显示成缺数据的「—」。
            _rest = _km <= 0.001 and not (_d.get("acts") or [])
            _txt = (f"{_km:g}" if _km else (f"{_akm:g}" if _akm > 0.05
                                            else ("REST" if _rest else "—")))
            _days.append({"date": _d.get("date") or "", "dow": _d.get("dow") or "",
                          "rest": _rest, "txt": _txt,
                          "sub": "KM" if (_km or _akm > 0.05) else ""})
        # 快照可能没给 start/end，就用周条自己的首尾日期，别在卡头留一个孤零零的「~」
        _s1 = str(r.get("start") or (_days[0]["date"] if _days else ""))
        _s2 = str(r.get("end") or (_days[-1]["date"] if _days else ""))
        _range_txt = (f"{_s1[5:]} ~ {_s2[5:]}" if _s1 and _s2 else "") if _s1 == _s2 or (
            _s1[:4] == _s2[:4]) else f"{_s1} ~ {_s2}"
        _dn = int(r.get("week_done") or 0)
        _pn = int(r.get("week_planned") or 0)
        _pct = round(_dn * 100.0 / _pn) if _pn else 0
        _ak_head = ('<div class="card">'
                    '<div class="rc-panel-hd">'
                    '<span class="rc-eyebrow">WEEK VOLUME</span>'
                    f'<span class="rc-win">{esc(_range_txt)}</span></div>'
                    + _AKP.big(f"{_planned:g}", "KM", "本周计划",
                               f"完成 {_dn}/{_pn} 次 · {_pct}%")
                    + _AKP.week_strip(_days, str(today_iso or ""))
                    + _AKP.strip([("PLANNED", f"{_planned:g}", "km", "课表合计"),
                                  ("DONE", f"{_done_km:.1f}", "km", "实际完成"),
                                  ("SESSIONS", f"{_dn}/{_pn}", "次", f"完成率 {_pct}%")])
                    + '</div>')
    rows = ""
    for d in r.get("week") or []:
        is_today = d["date"] == today_iso
        cls = "wrow today" if is_today else "wrow"
        if d.get("rest"):
            cls += " rest"
        its = d.get("items") or []
        act = d.get("acts") or []
        if its:
            first = its[0]
            _meta = _plan_meta(first)
            wb = (f'<span class="wb">{esc(_plan_name(first.get("name")))}'
                  + (f'<em>{esc(_meta)}</em>' if _meta else "") + '</span>')
        elif act:
            # 当天没排课、却有实际训练：**标题仍然是「休息」**（这是课表），
            # 练了什么写在副行。以前直接把活动名顶上来，通勤骑车会看着像当天的课。
            a = act[0]
            _more = f"（另 {len(act) - 1} 项）" if len(act) > 1 else ""
            wb = (f'<span class="wb">休息'
                  f'<em>已练：{esc(a.get("name") or "训练")} · '
                  f'{esc(_plan_meta(a))}{esc(_more)}</em></span>')
        else:
            wb = '<span class="wb">休息</span>'
        _dd = str(d.get("date") or "")[5:].replace("-", "/")
        _is_future = str(d.get("date") or "") > str(today_iso or "")
        if is_today:
            # 今天这一行以前永远只写「今天」，练完也看不出来；把状态并进同一个
            # 胶囊（两个胶囊在 380px 里会挤成两行）。
            _st, _kind = _plan_state(d)
            if _st:
                _k = "brand" if _kind == "mute" else _kind
                tag = f'<span class="pill {esc(_k)}">今天 · {esc(_st)}</span>'
            else:
                tag = '<span class="pill brand">今天</span>'
        elif d.get("done"):
            tag = '<span class="pill ok">已完成</span>'
        elif d.get("missed"):
            # 计划了但没做：以前这种日子被直接标成「已完成」藏起来了
            tag = '<span class="pill bad">未完成</span>'
        elif d.get("extra"):
            # 没排课但练过：不叫「完成」，只如实说这是计划外的
            tag = '<span class="pill mute">计划外</span>'
        elif its and _is_future:
            # 还没到的课：说清「等着你」，否则一片空白分不出是没排还是没做
            tag = '<span class="pill run">待完成</span>'
        else:
            tag = ""
        # 日期列「周四 / 11-20」两行 + 一道竖向发丝线：只写周几时一眼看不出
        # 是哪天，而日期和课名之间没有分隔时，两列会读成一句话。
        rows += (f'<div class="{cls}"><span class="wd">{esc(d["dow"])}'
                 + (f'<i>{esc(_dd)}</i>' if _dd else "")
                 + f'</span>{wb}{tag}</div>')

    src_label = "佳明日历" if r.get("source") == "calendar" else (r.get("name") or "教练计划")
    # 下面这几个数都是**快照那一周**的（完成/休息/计划外），过期时不能叫「本周」
    _wl = "那周" if m.get("stale") else "本周"
    info = ('<div class="card">'
            f'<div class="kvline"><span>来源</span><b>{esc(src_label)}</b></div>'
            + (f'<div class="kvline"><span>覆盖</span><b>{esc(r.get("start") or "—")}'
               f' ~ {esc(r.get("end") or "—")}</b></div>'
               if (r.get("start") or r.get("end")) else "")
            + (f'<div class="kvline"><span>说明</span><b>{esc(r["note"])}</b></div>'
               if r.get("note") else "")
            + (f'<div class="kvline"><span>当前阶段</span><b>{esc(ph.get("label"))}</b></div>'
               if ph.get("label") else "")
            + f'<div class="kvline"><span>{_wl}完成</span>'
              f'<b>{r.get("week_done") or 0} / {r.get("week_planned") or 0} 次</b></div>'
            + f'<div class="kvline"><span>{_wl}休息</span>'
              f'<b>{r.get("rest_days_in_week") or 0} 天</b></div>'
            + (f'<div class="kvline"><span>计划外训练</span>'
               f'<b>{r["week_extra"]} 天</b></div>' if r.get("week_extra") else "")
            + '</div>')

    nxt = r.get("next_date")
    next_sec = ""
    if nxt:
        next_sec = sec("下一次训练",
                       f'<div class="card"><div class="kvline"><span>{esc(nxt)}</span>'
                       f'<b>{esc(_plan_items_line(r.get("next_items") or []))}</b></div></div>')

    steps_html = ""
    ftp = m["ftp"]
    for item in (r.get("today") or {}).get("items") or []:
        for step in item.get("steps") or []:
            power = (f"{ftp * step['ftp_low']:.0f}–{ftp * step['ftp_high']:.0f} W" if ftp
                     else f"FTP {step['ftp_low'] * 100:.0f}–{step['ftp_high'] * 100:.0f}%（未设置 FTP）")
            steps_html += f'<div class="kvline"><span>{esc(step["name"])} · {step["seconds"] / 60:g} 分钟</span><b>{esc(power)}</b></div>'
    steps_section = sec("骑行训练步骤", '<div class="card">' + steps_html + '</div>') if steps_html else ""
    # 只有连了高驰才显示这个入口：佳明用户点进去只会看到「请先授权高驰」
    import_link = ('<div class="pager"><a class="btn" href="/training">'
                   '导入本地训练到高驰</a></div>' if m["coros"] else "")
    # 编辑入口放在「本周」标题右侧，而不是只留在页脚：计划页一进来最想改的就是
    # 这一周，让人滚到底才能编辑，等于没有入口。
    # 快照过期：把「今天是哪一天」说清楚，并把刷新做成能点的东西。
    # App 里刷新走 data-act="planRefresh"；网页版没有原生桥，改成表单提交到
    # /app/plan/refresh（服务端跑 A.plan(True) 再跳回来）。
    stale_note = ""
    _when = "今天"
    _today_hd, _week_hd = "今日", "本周"
    if m.get("stale"):
        _a = str(m.get("anchor") or "")[5:].replace("-", "/")
        _t = str(m.get("today_iso") or "")[5:].replace("-", "/")
        _when = _a or "当天"
        # 标题必须跟着说清「这是哪一天 / 哪一周」。以前只在上面的横幅里说一次，
        # 下面照样写「今日」「本周」——用户看到「今天休息」会当成今天，而
        # 那份课表可能停在半年前（实测停在 05/30，当天已是 11/27）。
        _today_hd = f"{_a} 课表" if _a else "当日课表"
        try:
            _ad = dt.date.fromisoformat(str(m.get("anchor"))[:10])
            _mon = _ad - dt.timedelta(days=_ad.weekday())
            _sun = _mon + dt.timedelta(days=6)
            _week_hd = (f"{_mon.month}/{_mon.day}–{_sun.month}/{_sun.day} 周课表")
        except (ValueError, TypeError):
            _week_hd = "当周课表"
        _btn = ('<form method="post" action="/app/plan/refresh" style="display:inline">'
                '<button class="btn primary" type="submit">刷新计划</button></form>'
                if web else
                '<div class="btn primary" data-act="planRefresh">刷新计划</div>')
        stale_note = ('<div class="webbanner warn">当前课表更新于 '
                      f'<b>{_a}</b>（今天是 <b>{_t}</b>）。'
                      '点击下方「刷新计划」同步最新安排；如提示未登录，请先在「我的」连接数据源。</div>'
                      '<div class="pager">' + _btn + '</div>')
    # 今日课次的「完成 / 跳过」标记（本地 data/plan_marks.json）：快照过期不说「今天」
    _mark = ""
    if not m.get("stale"):
        try:
            from . import planmark as _PM

            _mark = _PM.get(str((r.get("today") or {}).get("date") or ""))
        except Exception:      # noqa: BLE001 - 标记文件坏了不影响出页面
            _mark = ""
    body = (stale_note + _ak_head +
            sec(_today_hd, _today_plan_card(r, _when, _mark)) + steps_section + import_link +
            sec(_week_hd, f'<div class="wk">{rows}</div>', more=("编辑课表", "/plan/edit")) +
            next_sec +
            sec("补充训练",
                '<div class="card"><a href="/posture" style="display:flex;'
                'align-items:center;gap:12px;text-decoration:none;color:inherit">'
                '<div style="flex:1;min-width:0"><div class="lab">力量训练</div>'
                '<div class="note" style="margin-top:2px">体态评估 · 4 周力量方案</div>'
                '</div><span style="color:var(--ink-3);font-size:18px">›</span>'
                '</a></div>') +
            sec("计划信息", info) +
            '<div class="pager"><a class="btn primary" href="/plan/edit">编辑本周课表</a>'
            '<a class="btn" href="/plan/draft">查看草稿</a>'
            + ('<form method="post" action="/app/plan/refresh" style="display:inline">'
               '<button class="btn" type="submit">刷新计划</button></form>'
               if web else
               '<div class="btn" data-act="planRefresh">刷新计划</div>') + '</div>')
    return page("PLAN · 训练计划", "今天练什么",
                (r.get("name") or "平台课表"), body, chips,
                back=("返回今日", "/"))


def _num_input(name: str, value, *, step: str = "0.5", lo=0, hi=60,
               disabled: bool = False, ph: str = "") -> str:
    v = "" if value in (None, 0, 0.0, "") else f"{float(value):g}"
    dis = " disabled" if disabled else ""
    return (f'<input type="number" inputmode="decimal" name="{esc(name)}"'
            f' step="{step}" min="{lo}" max="{hi}"'
            f' value="{esc(v)}" placeholder="{esc(ph)}"{dis}>')


def _plan_push_block(token: str, src: dict, today: str) -> str:
    """按「连了哪个平台」渲染推送入口。

    不同用户的数据源不一样：只连高驰的人看到「推到佳明手表」会莫名其妙，
    只连佳明的人也根本用不上高驰那套导入。所以入口由 `data_source()` 决定，
    模板里不写死任何一家。

    两家都连的人会看到两个按钮——这不是多余，双修的人确实两边都要推。
    """
    blocks = []
    if src.get("garmin"):
        blocks.append(
            '<form action="/__plan/push" method="post">'
            f'<input type="hidden" name="token" value="{esc(token)}">'
            '<div class="pager"><button class="btn" type="submit">推到佳明手表</button></div>'
            '<p class="note">本周的训练会排进佳明 Connect 日历，佳明教练原有的计划会保留。'
            '再次推送时，会替换上次从这里发出的课程。</p></form>')
    if src.get("coros"):
        href = f'/training?source_date={today}&date={today}'
        tip = ("先预览课程，确认后再导入。高驰里已有的课程会保留。"
               if src.get("coros_import") else
               "第一次导入时，按页面提示登录高驰并授权。")
        blocks.append(
            f'<div class="pager"><a class="btn" href="{esc(href)}">导入到高驰</a></div>'
            f'<p class="note">{esc(tip)}</p>')
    if not blocks:
        blocks.append(
            '<div class="pager"><a class="btn" href="/me">去「我的」连接账号</a></div>'
            '<p class="note">连接佳明或高驰后，就能从这里发送训练。</p>')
    return "".join(blocks)


def plan_edit_page(token: str, message: str = "", data: dict | None = None,
                   rules: dict | None = None, src: dict | None = None) -> str:
    """计划编辑页：一周 7 天逐块改，改完保存。

    只写 `plan_overrides.json`，不动日历快照——下次同步不会把这里改的东西冲掉。
    过去的日子标灰且不提交：改历史会让完成率凭空变化，也没有任何用处。

    一天有多条课次时这一块只读并提示去日历改：这个页面只处理「一天一条」，
    硬压成一条会把另一条悄悄删掉。

    `data` / `rules` 可以外部传入（自检用），不传就现读。
    """
    from . import appapi as A, plangen as PG
    import datetime as _dt

    r = data if isinstance(data, dict) else A.plan_week()
    rules = rules if isinstance(rules, dict) else PG.rules()
    today = _dt.date.today().isoformat()
    if not r.get("ok"):
        body = ('<div class="card"><div class="empty"><b>暂时打不开本周课表</b>'
                f'{esc(r.get("error") or "先回今日页下拉同步一次")}</div>'
                '<div class="pager"><div class="btn primary" data-act="planRefresh">'
                '重新读取</div></div></div>')
        return page("PLAN · 编辑计划", "编辑本周课表", "暂未加载课表",
                    body, back=("返回计划", "/plan"))

    rows, multi_days, past_days = "", 0, 0
    for i, d in enumerate(r.get("days") or []):
        its = d.get("items") or []
        first = its[0] if its else None
        kind = (first or {}).get("kind") or ("rest" if not its else "easy")
        multi = len(its) > 1
        past = bool(d.get("past"))
        if multi:
            multi_days += 1
        if past:
            past_days += 1

        cls = "ped-row"
        if past:
            cls += " past"
        if d["date"] == today:
            cls += " cur"

        # 不改的日子（多条 / 已过去）**整行不提交**：多条怕覆盖掉另一条，
        # 过去的日子改了会让完成率凭空变化。只留一行说明。
        if multi or past:
            why = (f'当天有 {len(its)} 节训练，请在平台日历里修改' if multi else '日期已过')
            rows += (f'<div class="{cls}">'
                     f'<input type="hidden" name="d{i}_skip" value="1">'
                     f'<div class="p1"><b>{esc(d["dow"])}<span>{esc(d["date"][5:])}</span></b></div>'
                     f'<div class="pinfo">{esc(why)}</div></div>')
            continue

        opts = ""
        for key, label in (("rest", "休息"), ("easy", "轻松跑"), ("tempo", "节奏跑"),
                           ("long", "长距离跑"), ("interval", "间歇跑"),
                           ("strength", "力量训练"), ("race", "比赛")):
            sel = " selected" if key == kind else ""
            opts += f'<option value="{key}"{sel}>{label}</option>'

        # 数值框的语义跟着类型走：力量课填分钟，其余填里程。只留一个输入框，
        # 两个并排在手机上必然挤成一团。
        if kind == "strength":
            num = _num_input(f"d{i}_minutes", (first or {}).get("minutes"),
                             step="5", lo=0, hi=600, ph="0")
            unit = "分钟"
        else:
            num = _num_input(f"d{i}_km", (first or {}).get("km"), ph="0")
            unit = "km"

        rows += (f'<div class="{cls}">'
                 f'<input type="hidden" name="d{i}_date" value="{esc(d["date"])}">'
                 f'<div class="p1"><b>{esc(d["dow"])}<span>{esc(d["date"][5:])}</span></b>'
                 f'<select name="d{i}_kind">{opts}</select></div>'
                 f'<div class="p2">{num}<span class="unit">{unit}</span></div></div>')

    chips = (chip(f'本周 {r.get("week_km") or 0:g} km', "ok") +
             chip(f'{r.get("monday")} 起') +
             (chip("本机课表已修改") if r.get("edited") else "") +
             (chip("课表需要刷新", "") if r.get("stale") else ""))
    msg = f'<p class="note">{esc(message)}</p>' if message else ""
    stale_tip = ('<p class="note">现在显示的是之前的课表。先返回计划页点「刷新计划」，'
                 '或在今日页下拉同步，再回来编辑。</p>' if r.get("stale") else "")

    save_form = (f'<form action="/__plan/save" method="post">'
                 f'<input type="hidden" name="token" value="{esc(token)}">'
                 + sec("本周课表", '<div class="card">' + rows + '</div>')
                 + '<p class="note">按训练类型填写里程或时长。休息日选「休息」即可。'
                   '保存后会立即更新本机课表。</p>'
                 + '<div class="pager"><button class="btn primary" type="submit">保存本周课表</button>'
                   '<a class="btn" href="/plan">取消</a></div></form>')

    gen_form = (f'<form action="/__plan/generate" method="post">'
                f'<input type="hidden" name="token" value="{esc(token)}">'
                + '<div class="card">'
                '<div class="kvline"><span>每周跑几天</span><b>'
                '<input type="number" inputmode="numeric" name="run_days" min="2" max="6"'
                ' step="1" value="" placeholder="参考最近 4 周"></b></div>'
                '<div class="kvline"><span>每周跑量（km）</span><b>'
                '<input type="number" inputmode="decimal" name="week_km" min="0" max="200"'
                ' step="1" value="" placeholder="参考最近 4 周"></b></div>'
                '<div class="kvline"><span>赛前减量</span><b>'
                f'<label class="tsw"><input type="checkbox" name="race_deload" value="1"'
                f'{" checked" if rules["race_deload"] else ""}><i></i></label>'
                '</b></div></div>'
                '<p class="note">留空将参考最近 4 周的跑步记录。此开关仅控制赛前减量，'
                '常规的每 4 周周期减量不受影响。</p>'
                '<div class="pager"><button class="btn" type="submit">生成计划草稿</button></div></form>')

    src = src if isinstance(src, dict) else A.data_source()
    push_form = _plan_push_block(token, src, today)

    clear_form = (f'<form action="/__plan/clear" method="post">'
                  f'<input type="hidden" name="token" value="{esc(token)}">'
                  '<div class="pager"><button class="btn" type="submit">撤销所有本地改动</button></div>'
                  '<p class="note">撤销后回到日历/教练计划的原始课表。</p></form>')

    # 区块标题跟着数据源走：只连高驰的人看不到「佳明」两个字
    _push_title = ("推送到手表" if src.get("garmin") else
                   "导出到手表" if src.get("coros") else "推送到手表")
    body = msg + stale_tip + save_form + sec("根据跑步记录生成计划", gen_form) \
        + sec(_push_title, '<div class="card">' + push_form + '</div>') \
        + sec("恢复原课表", '<div class="card">' + clear_form + '</div>') \
        + (f'<p class="note">本周有 {multi_days} 天安排了多节训练，{past_days} 天已过去。 '
           '这些日期在此页仅供查看。</p>' if (multi_days or past_days) else "")
    return page("PLAN · 编辑计划", "编辑本周课表", f'{r.get("monday")} 起这一周',
                body, chips, back=("返回计划", "/plan"))


def plan_draft_page(token: str, message: str = "", draft: dict | None = None) -> str:
    """草稿预览：生成的计划先看再决定，确认之前一个字都不落盘。"""
    from . import plangen as PG

    d = draft if isinstance(draft, dict) else PG.load_draft()
    if not d or not d.get("week"):
        body = ('<div class="card"><div class="empty"><b>没有待确认的草稿</b>'
                '可以根据最近的跑步记录生成一份训练计划。</div>'
                '<div class="pager"><a class="btn primary" href="/plan/edit">前往生成计划</a></div></div>')
        return page("PLAN · 草稿", "训练计划草稿", "还没有草稿",
                    body, back=("返回计划", "/plan"))

    rows = ""
    for w in d.get("week") or []:
        its = w.get("items") or []
        if not its:
            # 日期列「周四 / 11-20」两行；只写周几看不出是哪天
            _rd = str(w.get("date") or "")[5:].replace("-", "/")
            rows += (f'<div class="wrow rest"><span class="wd">{esc(w.get("dow"))}'
                     + (f"<i>{esc(_rd)}</i>" if _rd else "")
                     + '</span><span class="wb">休息</span></div>')
            continue
        it = its[0]
        meta = " · ".join(x for x in (
            f'{it.get("km") or 0:g} km' if it.get("km") else "",
            f'{it.get("minutes")}′' if it.get("minutes") else "",
            it.get("detail") or "") if x)
        _wd = str(w.get("date") or "")[5:].replace("-", "/")
        rows += (f'<div class="wrow dwk"><span class="wd">{esc(w.get("dow"))}'
                 + (f"<i>{esc(_wd)}</i>" if _wd else "")
                 + f'</span><span class="wb">{esc(it.get("name") or "训练")}'
                 f'<em>{esc(meta)}</em></span></div>')

    reasons = "".join(
        f'<div class="whyrow"><span class="wno">{i + 1}</span>'
        f'<span class="wtxt">{esc(x)}</span></div>'
        for i, x in enumerate(d.get("reason") or []))
    chips = (chip(f'{d.get("week_km") or 0:g} km', "ok") +
             chip(f'{d.get("days") or 0} 天') +
             chip(f'{d.get("monday")} 起') +
             (chip(f'目标跑量 ×{d.get("factor"):g}') if d.get("factor") not in (None, 1) else ""))
    msg = f'<p class="note">{esc(message)}</p>' if message else ""

    # 三个动作放进同一个表单，用 formaction 区分：两个 form 并排会让按钮和
    # 勾选框挤成两行，手机上很难看清哪个按钮对应哪个动作。
    ok_form = (f'<form action="/__plan/confirm" method="post">'
               f'<input type="hidden" name="token" value="{esc(token)}">'
               '<div class="pager">'
               '<button class="btn primary" type="submit">用这份计划</button>'
               '<a class="btn" href="/plan/edit">调整目标</a>'
               '<button class="btn" type="submit" formaction="/__plan/discard">放弃草稿</button>'
               '</div>'
               '<label class="override"><input type="checkbox" name="override" value="1">'
               '替换手动安排的课程和休息日</label></form>')
    body = (msg
            + sec("为什么这么排", '<div class="card">' + reasons + '</div>')
            + sec("这一周", f'<div class="wk">{rows}</div>')
            + ok_form
            + '<p class="note">确认后，草稿会加入本机课表，之后会自动安排下一周的训练。'
              '手动安排的课程和休息日默认保留。</p>')
    return page("PLAN · 草稿", "训练计划草稿", "先看看这一周怎么练，再决定是否采用。",
                body, chips, back=("返回计划", "/plan"))


def _map_on() -> bool:
    """活动图是否已配好底图 Key（只读配置，不联网）。"""
    try:
        from . import basemap as BM

        return BM.available()
    except Exception:
        return False


def _clip_count() -> int:
    """已登记的素材片段数（只读 JSON，不联网）。"""
    try:
        from . import appapi as A

        return len(A.clips_list().get("items") or [])
    except Exception:
        return 0


def sports_page(token: str, message: str = "") -> str:
    from . import sports as S
    cfg = S.config()
    select = '<label>主要运动 <select name="preferred_sport">' + ''.join(
        f'<option value="{key}"{" selected" if S.preferred() == key else ""}>{name}</option>'
        for key, name in (("run", "跑步"), ("bike", "骑行"))) + '</select></label>'
    fields = []
    for key, name in (("run", "跑步"), ("bike", "骑行")):
        p = S.profile(key, cfg)
        inputs = []
        for field, label, lo, hi in (("max_hr", "最大心率（次/分）", 80, 240), ("lthr", "阈值心率（次/分）", 60, 230), ("ftp_w", "功能阈值功率（FTP，瓦）", 30, 1000)):
            if key == "run" and field == "ftp_w":
                continue
            inputs.append(f'<label style="display:block;margin:12px 0">{label} '
                          f'<input type="number" name="{key}_{field}" min="{lo}" max="{hi}" step="1" value="{esc(p.get(field) or "")}" placeholder="未设置"></label>')
        names = ','.join(p.get("hr_zone_names") or [])
        if key == "bike":
            inputs.append('<label style="display:block;margin:12px 0">骑行课表类型 <select name="bike_workout">' + ''.join(
                f'<option value="{v}"{" selected" if p.get("workout", "endurance") == v else ""}>{label}</option>'
                for v, label in (("endurance", "有氧耐力骑行"), ("recovery", "轻松恢复骑行"), ("intervals", "功率间歇"))) + '</select></label>')
        inputs.append(f'<label style="display:block">心率区间名称（Z1–Z5） <input name="{key}_hr_zone_names" value="{esc(names)}" placeholder="热身,轻松,有氧,阈值,极限" style="width:100%;margin-top:8px"></label>')
        fields.append(sec(name, '<div class="card">' + ''.join(inputs) + '</div>'))
    body = (f'<p class="note">{esc(message)}</p>' if message else '')
    body += (f'<form action="/__sports" method="post"><input type="hidden" name="token" value="{esc(token)}">'
             + sec("训练偏好", '<div class="card">' + select + '</div>') + ''.join(fields)
             + f'<div class="note">{esc(S.NOTE)}</div>'
               '<div class="pager"><button class="btn primary" type="submit">保存运动设置</button></div></form>')
    return page("SPORTS · 运动设置", "运动设置", "可以分别设置跑步和骑行的参数", body, back=("返回我的", "/me"))


def nap_page(q: dict | None = None, back: str = "/") -> str:
    """补录小睡（近 7 天）。

    为什么要有这一页：佳明的小睡只在「设备长时间静止 + 不在常规睡眠时段 +
    单次不超过 3 小时」时才记（官方口径，且官方自己也说手动触发更可靠），
    午睡漏记非常常见。而睡眠债是「主睡眠 + 小睡」对动态需求算的——漏一段
    就高估一截，直接把今日处方压低（用户看到的正是「数据很好却让我别上强度」）。

    补录与佳明数据**二选一**（`manual.merge`：有佳明就信佳明），同一段小睡
    不会算两遍。
    """
    import datetime as _dt

    from . import manual as MAN
    from .appapi import DB
    from .store import Store

    today = _dt.date.today()
    try:
        store = Store(DB)
    except Exception:      # noqa: BLE001 - 读不到库就只显示手动那一列
        store = None
    rows = []
    for i in range(7):
        d = today - _dt.timedelta(days=i)
        ds = d.isoformat()
        row = {}
        if store is not None:
            try:
                row = store.day(ds) or {}
            except Exception:      # noqa: BLE001
                row = {}
        g = int(row.get("nap_min") or 0)
        man = MAN.nap_of(ds)
        lab = "今天" if i == 0 else ("昨天" if i == 1 else
                                    "周" + "一二三四五六日"[d.weekday()])
        bits = []
        if g:
            bits.append(f"佳明 {g} 分")
        if man.get("minutes"):
            bits.append(f"手动 {man['minutes']} 分")
        txt = " · ".join(bits) or "没有记录"
        btns = "".join(
            f'<button class="btn" name="minutes" value="{v}" '
            f'style="padding:5px 9px;font-size:13px">{v}′</button>'
            for v in (15, 30, 60, 90))
        undo = ""
        if man.get("minutes"):
            undo = ('<button class="btn" name="del" value="1" '
                    'style="padding:5px 9px;font-size:13px">撤销</button>')
        # 两行：上面「哪天 + 现在记了多少」，下面一排补录按钮。
        # 挤成一行在 430px 宽的手机上会把第 4 个按钮顶出去（还带歪整页宽度）。
        rows.append(
            '<div style="padding:12px 0;border-bottom:1px solid var(--line)">'
            '<div style="display:flex;align-items:baseline;gap:10px">'
            f'<b style="min-width:42px">{esc(lab)}</b>'
            f'<span class="note" style="font-size:12px">{esc(ds[5:])}</span>'
            f'<span style="flex:1;text-align:right;font-size:14px">{esc(txt)}</span>'
            '</div>'
            f'<form method="post" action="/__nap/add" '
            'style="display:flex;gap:6px;margin:8px 0 0;flex-wrap:wrap">'
            f'<input type="hidden" name="date" value="{esc(ds)}">{btns}{undo}</form>'
            '</div>')
    if store is not None:
        store.conn.close()
    # 把「现在欠多少」摆在最上面：补一条看不到数字变化时，人会以为没生效
    #（补到本来就够睡的那天，缺口确实一点都不会动——那不是 bug）。
    _debt = None
    try:
        from .metrics import derive as _derive

        # 上一步的 store 已经关了（逐行取完就 close），这里另开一个。
        _st2 = Store(DB)
        _debt = (_derive(_st2, today.isoformat()).get("sleep") or {}).get("debt_h")
        _st2.conn.close()
    except Exception:      # noqa: BLE001 - 算不出来就不显示这一句
        _debt = None
    _head = "近 7 天"
    if _debt is not None:
        _head += f" · 缺口 {_debt:g} h"
    body = ('<p class="note">手表偶尔会漏记午睡，可在此手动补录。'
            '补录后会立即重算睡眠缺口与恢复度，与手表记录不会重复累加。</p>'
            + sec(_head, '<div class="card">' + "".join(rows) + '</div>'))
    return page("NAP · 补录小睡", "补录小睡", "补充手表漏记的午睡时长", body,
                back=("返回今日", back))

_HOME_LAYOUT_CSS = """
.hmcard{padding:0 14px;position:relative}
.hmrow{display:flex;align-items:center;gap:8px;padding:9px 0;
  border-bottom:1px solid var(--line2)}
.hmrow:last-child{border-bottom:0}
/* 拖动手柄贴着行的左边缘：不抢正文宽度，又比整行拖拽更明确 */
.hmdrag{flex:0 0 34px;align-self:stretch;min-height:44px;border:0;
  border-radius:10px;background:transparent;color:var(--muted);
  font-size:14px;line-height:1;cursor:grab;padding:0;
  touch-action:none;-webkit-user-select:none;user-select:none;
  display:flex;align-items:center;justify-content:center}
.hmdrag span{letter-spacing:-2px;font-size:12px}
.hmdrag:active{background:var(--brand-soft);color:var(--brand-ink);
  cursor:grabbing}
.hmrow.dragging{background:var(--surface-2);
  box-shadow:0 12px 26px rgba(0,0,0,.38);border-radius:14px;
  opacity:.92;position:relative;z-index:2}
.hm-dragging,.hm-dragging *{cursor:grabbing!important;
  -webkit-user-select:none!important;user-select:none!important}
.hmon{display:flex;align-items:flex-start;gap:10px;flex:1;min-width:0;cursor:pointer}
.hmon input{width:18px;height:18px;margin:2px 0 0;accent-color:var(--brand);
  flex:0 0 auto}
.hmtx{display:flex;flex-direction:column;min-width:0}
.hmtx b{font-size:14px;color:var(--ink);line-height:1.3}
.hmtag{font-size:11px;font-style:normal;font-weight:500;color:var(--brand-ink);
  border:1px solid var(--line-brand);border-radius:999px;padding:0 6px;
  margin-left:6px;vertical-align:1px;white-space:nowrap}
.hmtx i{font-size:11px;font-style:normal;color:var(--muted);margin-top:2px;
  line-height:1.35}
.hmord{display:flex;gap:5px;flex:0 0 auto}
/* 44px 是触控目标下限：箭头在手机上点不准，尤其它还要和滚动抢手势 */
.hmbtn{min-width:44px;height:44px;border-radius:10px;border:1px solid var(--line);
  background:var(--surface-2);color:var(--ink2);font-size:15px;line-height:1;
  cursor:pointer}
.hmbtn:active{background:var(--brand-soft);border-color:var(--line-brand)}
.hmbtn:disabled{opacity:.28}
.hmstat{font-size:11px;color:var(--faint);margin:10px 2px 0;min-height:16px}
.hmstat.bad{color:var(--bad)}
"""


# 拖动排序 + 无刷新保存。所有改动都走 JSON POST，不再 form submit → 303，
# 所以当前滚动位置不会跳回页首。↑↓ 保留给键盘/无障碍，也走同一套逻辑。
_HOME_LAYOUT_JS = """<script>(function(){
  var card=document.getElementById('hmcard');
  var form=document.getElementById('hmform');
  var stat=document.getElementById('hmstat');
  if(!card||!form)return;
  document.documentElement.classList.add('js');
  var timer=null, busy=false, pending=false;
  function rows(){return Array.prototype.slice.call(card.querySelectorAll('.hmrow'));}
  function body(){
    return {
      order: rows().map(function(r){return r.getAttribute('data-key');}),
      on: Array.prototype.slice.call(card.querySelectorAll('input[name=on]:checked'))
            .map(function(i){return i.value;})
    };
  }
  function say(t,bad){
    if(!stat)return;
    stat.textContent=t;
    stat.className='hmstat'+(bad?' bad':'');
  }
  function refresh(){
    var rs=rows(), last=rs.length-1;
    rs.forEach(function(r,i){
      var up=r.querySelector('button[name=move][value^="up:"]');
      var down=r.querySelector('button[name=move][value^="down:"]');
      if(up)up.disabled=(i===0);
      if(down)down.disabled=(i===last);
    });
  }
  function flush(){
    if(busy){pending=true;return;}
    var data=body();
    if(!data.on.length){say('至少保留一个板块',true);return;}
    busy=true;say('保存中…');
    fetch('/__home-layout',{
      method:'POST',credentials:'same-origin',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify(data)
    }).then(function(r){return r.json();})
      .then(function(j){
        if(!j||!j.ok)throw new Error((j&&j.error)||'保存失败');
        say('已保存');
      })
      .catch(function(e){say('保存失败：'+(e.message||e),true);})
      .then(function(){
        busy=false;
        if(pending){pending=false;schedule();}
      });
  }
  function schedule(){
    say('未保存…');
    clearTimeout(timer);
    timer=setTimeout(flush,300);
  }
  card.addEventListener('change',function(e){
    var t=e.target;
    if(!t||t.name!=='on')return;
    if(!card.querySelector('input[name=on]:checked')){
      t.checked=true;say('至少保留一个板块',true);return;
    }
    refresh();schedule();
  });
  card.addEventListener('click',function(e){
    var b=e.target.closest('button[name=move]');
    if(!b||b.disabled)return;
    e.preventDefault();
    var row=b.closest('.hmrow');
    if(!row)return;
    var up=b.value.indexOf('up:')===0;
    var sib=up?row.previousElementSibling:row.nextElementSibling;
    if(!sib||!sib.classList.contains('hmrow'))return;
    if(up)card.insertBefore(row,sib);
    else card.insertBefore(row,sib.nextElementSibling);
    refresh();schedule();
    row.scrollIntoView({block:'nearest'});
  });
  /* 拖动：手柄上按下才启动，避免和勾选/滚动抢手势。拖动期间临时把被拖行
     设为 pointer-events:none，elementFromPoint 才能看见它下面的行。 */
  var drag=null,lastY=0,raf=0;
  function tick(){
    if(!drag)return;
    if(lastY<80)window.scrollBy(0,-10);
    else if(lastY>window.innerHeight-110)window.scrollBy(0,10);
    raf=requestAnimationFrame(tick);
  }
  card.addEventListener('pointerdown',function(e){
    var h=e.target.closest('.hmdrag');
    if(!h)return;
    var row=h.closest('.hmrow');
    if(!row)return;
    e.preventDefault();
    drag={row:row,id:e.pointerId};
    row.classList.add('dragging');
    document.body.classList.add('hm-dragging');
    lastY=e.clientY;
    try{h.setPointerCapture(e.pointerId);}catch(_){}
    raf=requestAnimationFrame(tick);
  });
  card.addEventListener('pointermove',function(e){
    if(!drag||e.pointerId!==drag.id)return;
    e.preventDefault();
    lastY=e.clientY;
    drag.row.style.pointerEvents='none';
    var el=document.elementFromPoint(e.clientX,e.clientY);
    drag.row.style.pointerEvents='';
    var over=el&&el.closest?el.closest('.hmrow'):null;
    if(!over||over===drag.row||!card.contains(over))return;
    var r=over.getBoundingClientRect();
    if(e.clientY<r.top+r.height/2)card.insertBefore(drag.row,over);
    else card.insertBefore(drag.row,over.nextElementSibling);
  });
  function stop(){
    if(!drag)return;
    var row=drag.row;
    drag=null;
    row.classList.remove('dragging');
    document.body.classList.remove('hm-dragging');
    cancelAnimationFrame(raf);
    refresh();schedule();
  }
  card.addEventListener('pointerup',stop);
  card.addEventListener('pointercancel',stop);
  window.addEventListener('pointerup',stop);
  card.addEventListener('keydown',function(e){
    var h=e.target.closest('.hmdrag');
    if(!h)return;
    if(e.key!=='ArrowUp'&&e.key!=='ArrowDown')return;
    e.preventDefault();
    var row=h.closest('.hmrow');
    var sib=e.key==='ArrowUp'?row.previousElementSibling:row.nextElementSibling;
    if(!sib||!sib.classList.contains('hmrow'))return;
    if(e.key==='ArrowUp')card.insertBefore(row,sib);
    else card.insertBefore(row,sib.nextElementSibling);
    refresh();schedule();
    row.scrollIntoView({block:'nearest'});
  });
  form.addEventListener('submit',function(e){e.preventDefault();flush();});
  var reset=document.getElementById('hmreset');
  if(reset)reset.addEventListener('submit',function(e){
    e.preventDefault();
    fetch('/__home-layout',{
      method:'POST',credentials:'same-origin',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({reset:true})
    }).then(function(r){return r.json();})
      .then(function(j){
        if(!j||!j.ok)throw new Error((j&&j.error)||'恢复失败');
        location.reload();
      }).catch(function(e){say('恢复失败：'+(e.message||e),true);});
  });
  refresh();
})();</script>"""


def home_layout_page(message: str = "") -> str:
    """首页模块编辑页（属「我的」）：勾选显示哪些板块，拖动或 ↑↓ 调顺序。

    有 JS 时拖动/箭头都只改 DOM 并 JSON 自动保存，不整页提交，所以位置不会
    跳回页首；没有 JS 时仍回退到原来的表单提交 + 303。
    """
    from . import homelayout as HL

    lay = HL.load()
    off = set(lay.get("off") or ())
    rows = []
    order = lay["order"]
    last = len(order) - 1
    for i, key in enumerate(order):
        name = HL.LABELS.get(key, key)
        cat = HL.CATS.get(key, "")
        desc = HL.DESCS.get(key, "")
        if key in HL.LAZY:
            desc += " · 联网加载"
        on = "" if key in off else " checked"
        # 边界按钮只加 disabled，不换成无名按钮：拖动后要能靠 JS 重新启用
        up_dis = " disabled" if i == 0 else ""
        down_dis = " disabled" if i == last else ""
        rows.append(
            f'<div class="hmrow" data-key="{esc(key)}">'
            f'<button class="hmdrag" type="button" tabindex="0" '
            f'aria-label="拖动排序，或用上下方向键移动 {esc(name)}" '
            f'title="拖动排序"><span aria-hidden="true">⋮⋮</span></button>'
            f'<label class="hmon">'
            f'<input type="checkbox" name="on" value="{esc(key)}"{on}>'
            f'<span class="hmtx"><b>{esc(name)}'
            f'<em class="hmtag">{esc(cat)}</em></b>'
            f'<i>{esc(desc)}</i></span>'
            f'</label><span class="hmord">'
            f'<button class="hmbtn" type="submit" name="move" '
            f'value="up:{esc(key)}" aria-label="上移 {esc(name)}"{up_dis}>↑</button>'
            f'<button class="hmbtn" type="submit" name="move" '
            f'value="down:{esc(key)}" aria-label="下移 {esc(name)}"{down_dis}>↓</button>'
            f'</span>'
            # item 按当前顺序提交，服务端据此交换上下位置
            f'<input type="hidden" name="item" value="{esc(key)}"></div>')
    msg = f'<p class="note">{esc(message)}</p>' if message else ""
    body = (
        msg
        + f'<form id="hmform" action="/__home-layout" method="post">'
        + sec("显示板块",
              '<div class="card hmcard" id="hmcard">' + "".join(rows) + '</div>'
              '<div id="hmstat" class="hmstat" role="status" aria-live="polite">'
              '拖动左侧手柄排序，或点 ↑ ↓；改动会自动保存</div>')
        + '<div class="note">勾选需要显示的板块，拖动左侧手柄或点击 ↑ ↓ 调整顺序（至少保留一个）。'
          '关闭板块仅隐藏展示，不会删除数据；带「联网加载」标记的板块需联网获取。</div>'
          '<div class="pager"><button class="btn primary" type="submit">'
          '保存布局</button></div></form>'
        + '<form id="hmreset" action="/__home-layout" method="post" '
          'style="margin-top:12px">'
          '<input type="hidden" name="reset" value="1">'
          '<button class="btn" type="submit">恢复默认布局</button></form>'
        + _HOME_LAYOUT_JS)
    return page("HOME · 首页模块", "首页模块",
                "决定「今日」页显示哪些板块，以及先后顺序",
                body, back=("返回我的", "/me"), css=_HOME_LAYOUT_CSS)


_SKIN_CSS = """
.theme-list{display:flex;flex-direction:column;gap:12px;margin-top:12px}
.skinopt{display:grid;grid-template-columns:minmax(0,1fr) 46%;
  grid-template-rows:auto auto;align-items:center;column-gap:12px;row-gap:8px;
  width:100%;min-height:74px;text-align:left;
  padding:14px 16px;border:1px solid var(--line);border-radius:18px;
  background:var(--surface);color:var(--ink);font:inherit;cursor:pointer;
  box-shadow:var(--shadow);position:relative;overflow:hidden;
  transition:opacity .14s,transform .14s}
.skinopt.on{border-color:var(--line-brand);box-shadow:var(--e2)}
.skinopt:active{background:var(--surface-2);transform:scale(.99)}
.skinmeta{grid-column:1;grid-row:1;min-width:0;position:relative;z-index:1}
.skinmeta b{display:block;font-size:15px;font-weight:600;line-height:1.3;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.skindots{grid-column:1;grid-row:2;display:flex;gap:6px;flex-wrap:nowrap;
  position:relative;z-index:1}
.skindots i{width:15px;height:15px;border-radius:50%;flex:0 0 auto;
  border:1px solid var(--line-strong,var(--line));display:block}
.skinnow{font-size:11px;font-weight:600;color:var(--brand-ink);
  border:1px solid var(--line-brand);border-radius:999px;padding:2px 8px;
  white-space:nowrap;
  position:absolute;right:10px;top:8px;z-index:3;
  background:var(--surface);
  -webkit-backdrop-filter:blur(6px);backdrop-filter:blur(6px)}
.skingap{grid-column:2;grid-row:1/3;height:1px}
.skinpeek{position:absolute;top:0;right:0;bottom:0;width:48%;
  pointer-events:none;overflow:hidden;
  -webkit-mask-image:linear-gradient(to right,rgba(0,0,0,0) 2%,#000 70%);
  mask-image:linear-gradient(to right,rgba(0,0,0,0) 2%,#000 70%)}
.skinpeek::before{content:"";position:absolute;inset:0;z-index:2;pointer-events:none;
  background:linear-gradient(to right,var(--surface) 3%,rgba(0,0,0,0) 62%)}
.skinpeek .skbg{position:absolute;inset:0;width:100%;height:100%;display:block}
.skinpeek .skart{position:absolute;display:block;opacity:1;
  filter:drop-shadow(0 2px 6px rgba(0,0,0,.45))}
.skinpeek .skart svg{display:block;width:100%;height:100%}
@media(max-width:340px){.skinopt{grid-template-columns:minmax(0,1fr) 40%}.skinpeek{width:42%}}
"""


def _skin_peek(t: dict) -> str:
    """皮肤选项右侧的整块预览：底色 + 真实轨迹 + 主题特征（含贴图）。

    为什么"整块"而不是小卡片：小卡片塞不下特征，也看不出这套皮肤什么感觉。
    这里让预览与卡片同高、贴住右缘，再向左渐隐，像卡片自己的右半边。

    取值全部来自真实出处（不臆造）：
    - 轨迹色/样式取 `exporttheme.ACTIVITY[主题]`：圣诞夜是红白糖果条纹
      （trail=candy），其余皮肤沿用一图流那支绿 —— 之前一律画绿，圣诞夜
      看着就是错的（用户报过）；
    - 底色、光晕用主题 bg/brand；
    - 贴图复用 `ornament.ART` 的手绘 SVG（花环/拐杖糖），所以真有图案；
    - 条形色块用主题 dots。
    """
    from . import ornament as _ORN
    from . import exporttheme as _ET

    tid = str(t.get("id") or "")
    bg = esc(str(t.get("bg") or "#0B0F14"))
    br = esc(str(t.get("brand") or "#2563EB"))
    dots = t.get("dots") or ()
    d1 = esc(str(dots[1] if len(dots) > 1 else br))
    act = _ET.ACTIVITY.get(tid) or {}
    track = esc(str(act.get("acc") or t.get("cyan") or br))
    candy = str(act.get("trail") or "") == "candy"

    path = "M6 68 C 40 60, 58 64, 82 46 S 126 38, 158 12"
    if candy:
        # 红白条纹：先铺红底，再用白色虚线段压上去，和导出图一致
        lines = (f'<path d="{path}" fill="none" stroke="{track}" stroke-width="6" '
                 f'stroke-linecap="round"/>'
                 f'<path d="{path}" fill="none" stroke="#FFF6EE" stroke-width="6" '
                 f'stroke-linecap="round" stroke-dasharray="5 5"/>')
    else:
        lines = (f'<path d="{path}" fill="none" stroke="{track}" stroke-width="5" '
                 f'stroke-linecap="round" opacity=".95"/>'
                 f'<path d="{path}" fill="none" stroke="{track}" stroke-width="1.4" '
                 f'stroke-linecap="round" opacity=".3" transform="translate(0,4)"/>')

    art = ""
    cfg = _ORN.ART.get(tid)
    if cfg:
        slots = [s0 for s0 in (cfg.get("slots") or ()) if s0[0] in
                 ("wreath", "cane", "bauble", "bell", "gift")]
        # 贴图都压在右侧“实色”区：越往左越透明，放左边等于没画
        pos = (("8%", "5%", 40, -10), ("42%", "3%", 34, 12),
               ("58%", "30%", 24, 18))
        for (name, *_rest), (top, right, size, rot) in zip(slots, pos):
            try:
                icon = _ORN._icon(name)
            except Exception:      # noqa: BLE001
                continue
            art += (f'<span class="skart" style="top:{top};right:{right};'
                    f'width:{size}px;height:{size}px;'
                    f'transform:rotate({rot}deg)">{icon}</span>')

    return (
        '<span class="skinpeek" aria-hidden="true">'
        '<svg class="skbg" viewBox="0 0 160 80" preserveAspectRatio="none">'
        f'<defs>'
        # 底色用**水平渐变**：左边全透明、右边满色。这样面板自身就没有硬边，
        # 不依赖 CSS mask（有些 WebView 对 mask 支持不全，会露出一道竖线）。
        f'<linearGradient id="skf-{esc(tid)}" x1="0" y1="0" x2="1" y2="0">'
        f'<stop offset="0" stop-color="{bg}" stop-opacity="0"/>'
        f'<stop offset=".42" stop-color="{bg}" stop-opacity=".72"/>'
        f'<stop offset="1" stop-color="{bg}" stop-opacity="1"/></linearGradient>'
        f'<radialGradient id="skr-{esc(tid)}" cx="0.84" cy="0.46" r="0.8">'
        f'<stop offset="0" stop-color="{br}" stop-opacity=".5"/>'
        f'<stop offset="1" stop-color="{br}" stop-opacity="0"/></radialGradient></defs>'
        f'<rect width="160" height="80" fill="url(#skf-{esc(tid)})"/>'
        f'<rect width="160" height="80" fill="url(#skr-{esc(tid)})"/>'
        f'{lines}'
        f'<circle cx="82" cy="46" r="4.6" fill="#fff" opacity=".92"/>'
        f'<rect x="124" y="52" width="28" height="5" rx="2.5" fill="{d1}" opacity=".9"/>'
        f'<rect x="132" y="62" width="20" height="4" rx="2" fill="{br}" opacity=".65"/>'
        '</svg>' + art + '</span>')


def theme_page(message: str = "") -> str:
    """皮肤选择页：从主题注册表读取配色和名称。"""
    from . import theme as T

    cur = T.current()
    opts = []
    for t in T.THEMES:
        on = t["id"] == cur
        dots = "".join(f'<i style="background:{c}"></i>' for c in t["dots"])
        badge = '<span class="skinnow">当前</span>' if on else ""
        opts.append(
            f'<form method="post" action="/__theme">'
            f'<input type="hidden" name="theme" value="{esc(t["id"])}">'
            f'<button class="skinopt{" on" if on else ""}" type="submit">'
            f'<span class="skindots">{dots}</span>'
            f'<span class="skinmeta"><b>{esc(t["name"])}</b></span>'
            f'{badge}<span class="skingap" aria-hidden="true"></span>'
            f'{_skin_peek(t)}</button></form>')
    msg = f'<p class="note">{esc(message)}</p>' if message else ""
    body = (msg + '<p class="note">选一个配色，立即生效并记住，界面与分享图都会随之换色。</p>'
            '<div class="theme-list">' + "".join(opts) + '</div>')
    return page("THEME · 皮肤", "皮肤", "选择界面配色", body,
                back=("返回我的", "/me"), css=_SKIN_CSS)



_STORAGE_JS = """
<script>(function(){
var btn=document.getElementById('storBtn'),dup=document.getElementById('storDupes');
var planBtn=document.getElementById('storPlan');
if(!btn||!dup||!planBtn)return;
function el(t,c,x){var e=document.createElement(t);if(c)e.className=c;
  if(x!=null)e.textContent=x;return e;}
var TAG={cache:'可清理缓存',stale:'旧版本',keep:''};

function load(dupes,quiet){
  var box=document.getElementById('storRows');
  var sub=document.getElementById('storSub');
  var tot=document.getElementById('storTotal');
  var hint=document.getElementById('storHint');
  box.innerHTML='';hint.textContent='';
  box.appendChild(el('div','stor-hint','正在统计…'));
  sub.textContent=dupes?'正在逐个比对文件内容，文件较多时可能需要十几秒':'仅统计文件大小，不读取文件内容';
  fetch('/__storage/report'+(dupes?'?dupes=1':''),{cache:'no-store'})
   .then(function(r){return r.json();})
   .then(function(d){
     if(!d||!d.ok){box.innerHTML='';
       box.appendChild(el('div','stor-hint','读取失败：'+((d&&d.error)||'请稍后重试')));
       return;}
     tot.textContent=d.total_h;
     box.innerHTML='';
     (d.rows||[]).forEach(function(x){
       var r=el('div','stor-row');
       var n=el('div','n',x.label);
       if(x.verdict!=='keep'&&TAG[x.verdict]){
         n.appendChild(el('span','stor-tag '+x.verdict,TAG[x.verdict]));
       }
       r.appendChild(n);
       r.appendChild(el('div','v',x.size_h));
       r.appendChild(el('div','d',x.files+' 个文件 · '+x.note));
       box.appendChild(r);
     });
     var tips=[];
     if(d.updates&&d.updates.stale_count>0){
       tips.push('安装包 '+d.updates.count+' 个，除最新外可清理 '+d.updates.stale_h);
     }
     if(d.code&&d.code.count>1&&d.code.current){
       tips.push('历史更新文件 '+d.code.count+' 份，当前使用 '+d.code.current
         +'，其余可清理 '+d.code.stale_h);
     }
     if(d.dupes){
       var g=d.dupes.groups||[];
       tips.push('重复文件 '+g.length+' 组，可释放 '+d.dupes.wasted_h
         +'（内容完全相同）');
       g.slice(0,5).forEach(function(x){
         var r=el('div','stor-row');
         r.appendChild(el('div','n','重复文件 × '+x.count));
         r.appendChild(el('div','v',x.size_h));
         r.appendChild(el('div','d',x.paths.join('  ·  ')));
         box.appendChild(r);
       });
     }
     hint.textContent=tips.join('；');
     sub.textContent='只读扫描，不会自动删除任何文件';
   })
   .catch(function(e){
     /* 清理面板会在点「检查可清理项」时顺手刷一次总量，那一次失败不该在
        界面上留一条红字——真正要看的是下面那份清理清单。 */
     if(quiet)return;
     box.innerHTML='';
     box.appendChild(el('div','stor-hint','出错：'+e));});
}

/* 清理：两步点击，不用 confirm —— WebView 里 confirm 没接 WebChromeClient
   就是静默 false，用户会以为点了没反应。 */
var armed=false,timer=null,plan=null,keepDays=30;
function resetGo(){
  armed=false;if(timer){clearTimeout(timer);timer=null;}
  var go=document.getElementById('storGo');
  if(go){go.classList.remove('armed');go.textContent='清理选中项';}
}
function loadPlan(){
  var box=document.getElementById('storClean');
  box.innerHTML='';
  box.appendChild(el('div','stor-hint','正在核对可清理项…'));
  fetch('/__storage/clean/plan?days='+keepDays,{cache:'no-store'})
   .then(function(r){return r.json();})
   .then(function(d){
     if(!d||!d.ok){box.innerHTML='';
       box.appendChild(el('div','stor-hint','读取失败：'+((d&&d.error)||'未知原因')));
       return;}
     plan=d;
     box.innerHTML='';
     // 保留天数只作用于「导出的成品」：相册里那份是用户自己存的，
     // App 私有目录这份是导出时留下的原文件，按天数清最省心。
     var drow=el('div','stor-days');
     drow.appendChild(el('span',null,'导出成品保留'));
     [['7','最近 7 天'],['30','最近 30 天'],['90','最近 90 天'],['0','全部']]
       .forEach(function(kv){
         var b=el('button','stor-chip'+(String(keepDays)===kv[0]?' on':''),kv[1]);
         b.type='button';
         b.onclick=function(){keepDays=kv[0];loadPlan();};
         drow.appendChild(b);
       });
     box.appendChild(drow);
     var wrap=el('div','stor-picks');
     var any=false;
     (d.parts_meta||[]).forEach(function(m){
       var info=(d.parts||{})[m.key]||{files:0,bytes:0,size_h:'0 B'};
       if(!info.files&&!info.blocked)return;
       any=true;
       var row=el('label','stor-pick');
       var ck=document.createElement('input');
       ck.type='checkbox';ck.className='ck';ck.setAttribute('data-k',m.key);
       ck.checked=!info.blocked&&info.files>0;
       if(info.blocked)ck.disabled=true;
       row.appendChild(ck);
       var t=el('div','t');
       t.appendChild(el('b',null,m.label+' · '+info.files+' 项 · '+info.size_h));
       t.appendChild(el('span',null,info.blocked?info.blocked:m.note));
       row.appendChild(t);
       wrap.appendChild(row);
     });
     if(!any){box.appendChild(el('div','stor-hint','没有可清理的内容'));return;}
     box.appendChild(wrap);
     var go=el('button','btn danger','清理选中项');
     go.type='button';go.id='storGo';
     var bar=el('div','stor-act');bar.appendChild(go);
     box.appendChild(bar);
     var tip=el('div','stor-hint','清理后不可恢复，仅删除缓存与旧文件，不影响训练记录');
     box.appendChild(tip);
     go.onclick=function(){
       var parts=[].slice.call(box.querySelectorAll('.stor-pick .ck'))
         .filter(function(c){return c.checked;})
         .map(function(c){return c.getAttribute('data-k');});
       if(!parts.length){tip.textContent='请先勾选需要清理的项目';return;}
       if(!armed){
         armed=true;go.classList.add('armed');
         go.textContent='再次点击确认删除（'+parts.length+' 项）';
         tip.textContent='此操作不可恢复，确认后将立即删除所选文件。';
         timer=setTimeout(resetGo,6000);
         return;
       }
       if(timer){clearTimeout(timer);timer=null;}
       go.disabled=true;go.textContent='清理中…';
       fetch('/__storage/clean',{method:'POST',
         headers:{'Content-Type':'application/json'},
         body:JSON.stringify({parts:parts,fingerprint:plan.fingerprint,
                              days:keepDays,confirm:'delete'})})
        .then(function(r){return r.json();})
        .then(function(r){
          if(!r||!r.ok){
            tip.textContent='清理失败：'+((r&&r.error)||'请稍后重试');
            go.disabled=false;resetGo();
            return;
          }
          box.innerHTML='';
          var ok=el('div','stor-hint','已清理 '+r.removed+' 项，释放 '+r.freed_h);
          box.appendChild(ok);
          if((r.skipped||[]).length){
            box.appendChild(el('div','stor-hint','跳过：'+r.skipped.join('；')));
          }
          load(false);
        })
        .catch(function(e){tip.textContent='出错：'+e;go.disabled=false;resetGo();});
     };
   })
   .catch(function(e){box.innerHTML='';
     box.appendChild(el('div','stor-hint','出错：'+e));});
}

btn.onclick=function(){load(false);};
dup.onclick=function(){load(true);};
planBtn.onclick=function(){resetGo();load(false,true);loadPlan();};
load(false);   // 独立页：进来就开始统计（「我的」那边只剩一个入口）
})();</script>
"""


def storage_page() -> str:
    """存储占用：读体积 → 列可清理项 → 两步确认才真删。

    为什么独立成一页、而不是塞在「我的」里：3GB 的目录要 stat 几千个文件，
    铺在 tab 页上等于每次翻到那儿都卡一下；而且那块面板本身就把「我的」撑得
    很长（2026-12-08 用户要求「收成一个按钮，进去再检索」）。现在「我的 →
    数据与备份 → 存储清理」是一张普通卡片，进来才开始统计。

    为什么不用 `confirm()`：这个页面跑在 WebView 里，没接
    WebChromeClient 的话 `confirm` 直接返回 false，用户会以为按钮坏了。
    改成「点一次变红、再点一次才删、6 秒不动自己复原」。
    """
    body = (
        '<div class="card stor-card">'
        '<div class="stor-top">'
        '<div class="stor-total" id="storTotal">—</div>'
        '<div class="stor-hint" id="storSub">正在统计…</div>'
        '</div>'
        '<div class="stor-rows" id="storRows"></div>'
        '<div class="stor-act">'
        '<button class="btn" id="storBtn" type="button">重新检查</button>'
        '<button class="btn" id="storDupes" type="button">找重复文件</button>'
        '<button class="btn" id="storPlan" type="button">检查可清理项</button>'
        '</div>'
        '<div id="storClean"></div>'
        '<div class="stor-hint" id="storHint"></div>'
        '</div>' + _STORAGE_JS
    )
    return page("STORAGE · 存储", "存储占用", "看看空间都被什么占了", body,
                back=("返回我的", "/me"))


def _ver_label(ver: str) -> str:
    """版本号展示串：App 版本 + 已挂载（或已下载待重启）的代码包版本。

    代码包是覆盖式下发的：「App 2.2.3」不代表实际跑的就是 2.2.3 原始代码，
    可能是 2.2.3-6。以前只有诊断日志第一行才写挂的是哪版，用户每次要翻日志
    （2026-12-19 反馈）。这里把代码包版本直接跟在「我的 → 关于」/「检查更新」
    的版本号后面。`codepack.status()` 只读本地指针与 meta.json，不联网。
    老包/读不到就只显示 App 版本，不抛错。
    """
    out = f"v{ver}"
    try:
        from . import codepack

        st = codepack.status()
        if st.get("applied"):
            out += f" · 包 {st['applied']}"
        elif st.get("pending"):
            out += f" · 包 {st['pending']} 待重启"
    except Exception:      # noqa: BLE001
        pass
    return out


def me_page(web: bool = False, group_row: str = "") -> str:
    """「我的」tab：数据源、低频动作、产物、关于。原本都在右上角 ⋮ 里。

    `web=True` 是网页版：**同一份页面**，只把「做不到的东西」换掉——
    App 专属的本机动作（导出长图、导入文件、日历、诊断日志、账号卡片、
    简洁模式、小米/华为体重）在网页上没有落点，就不出现；能落地的那些
    （佳明 API、高驰登录、模型设置、地图底图、运动设置、隐私）改成 href
    指向 /app 的页面。以前网页版是另写的一页，两边的条目和顺序都会各自漂。
    """
    from . import appapi as A

    # 数据源现状**两个端只有一份算法**：`status()` / `coros_status()` /
    # `mi_status()` / `hw_status()` 读的都是 `HOME/data/` 下的文件
    # （session.json / coros_auth.json / mi_auth.json …），而网页版渲染子进程
    # 的 `GARMIN_HOME` 就是这个人，读到的和 App 完全一样。
    # 以前这里是「父进程查服务器库 web_creds 再传进来」（web_state），
    # 于是同一件事有两套判断，`web_state` 少传一项就显示错。
    st = A.status()
    cov = coverage()
    try:
        c = A.coros_status()
    except Exception:
        c = {}
    try:
        m = A.mi_status()
    except Exception:
        m = {}
    try:
        h = A.hw_status()
    except Exception:
        h = {}
    try:
        hh = A.hwhealth_status()
    except Exception:
        hh = {}
    try:
        from . import __version__ as VER
    except Exception:
        VER = "—"
    _vlab = _ver_label(VER)

    # 「已保存登录」而不是「已登录」：这里只看本地凭据文件在不在，不联网。
    # 写「已登录」会被读成「现在还有效」，同步一旦报 401 就像 App 在乱说。
    g = "已保存登录" if st.get("logged_in") else "未登录"
    c_ok = "已保存登录" if c.get("logged_in") else "未连接"
    try:
        _sleep_ok = bool(A.coros_mcp_status().get("authorized"))
    except Exception:
        _sleep_ok = False
    # 睡眠授权并进高驰这一行：登录成功时会直接问一次意向，没同意也能从
    # 账号卡片里补，不必再单独占一行「高驰睡眠」。
    c_sub = (f"{c_ok} · {'睡眠已授权' if _sleep_ok else '睡眠未授权'}"
             + (" · 可查看或更换账号" if c_ok == "已保存登录"
                else " · 登录后可同步活动"))
    # 小米/华为只检查本地凭据文件在不在，刻意不联网验证。写「已登录」会被
    # 读成「凭据现在还有效」，于是同步报 401 时看着像 App 自相矛盾。
    m_ok = "已保存登录信息" if m.get("logged_in") else "未连接"
    # 小米的票会轮换：换一次旧票立刻作废，所以「几天前换的票」才是它是否
    # 还活着的线索。只写「已保存登录信息」等于说「应该还有效」，而同步那天
    # 直接报失效时，用户会觉得 App 前后矛盾（2026-12-01 反馈）。
    _m_age = m.get("age_days")
    if m.get("logged_in") and isinstance(_m_age, int):
        m_ok = "今天已更新登录" if _m_age <= 0 else f"登录于 {_m_age} 天前"
    h_ok = "已保存登录信息" if h.get("logged_in") else "未连接"
    hh_ok = "已连接" if hh.get("logged_in") else "未连接"
    try:
        k_ok = "已保存登录" if A.keep_status().get("logged_in") else "未连接"
    except Exception:
        k_ok = "未连接"
    # Keep 只有运动摘要（没有轨迹/分圈），文案里先说清楚，免得用户以为漏了图
    k_sub = (f"{k_ok} · 仅同步运动摘要（无轨迹）"
             + (" · 可查看或更换账号" if k_ok == "已保存登录" else ""))
    bs = A.body_sources()
    pref = bs.get("preferred", "mi")
    pref_label = bs.get("labels", {}).get(pref, pref)
    # 页头只留一个「本机数据」：版本号在「关于与诊断」里已经写着，
    # 三个数字在「本地数据」那一行也说了。同一份信息写两遍，读者会以为
    # 上面那个和下面那个不一样——这是把页面读长最省力的方式。
    chips = chip("数据只在本机", "ok")
    # 「自适应首页」开关状态（「我的」页开关行）
    from . import homefocus as _HFm
    _fm_on = _HFm.is_focus_mode(None)
    # AI 模型服务：和数据源并列——这两类都在回答「这台机器现在连着什么服务」。
    # 副标题要能一眼看出「开没开 / 用哪个模型 / 打到哪个域名」，
    # 具体的 Key 与供应商仍然点进去改（抽屉在教练页，这里用 aiSettings 直接拉起来）。
    try:
        from . import aiapi as AIAPI

        ai = AIAPI.dispatch("config.get", {}) or {}
    except Exception:
        ai = {}
    ai_on = bool(ai.get("ai_enabled", True))
    try:
        _simple = A.simple_mode()
    except Exception:
        _simple = False
    if not ai_on:
        ai_sub = "已关闭 · 点击设置"
    elif not ai.get("configured"):
        ai_sub = "未设置 · 点击填写 API 密钥"
    else:
        _base = str(ai.get("base_url") or "")
        _host = _base.split("//")[-1].split("/")[0] if _base else "本地"
        ai_sub = (("平台额度" if ai.get("mode") == "platform" else "自己的 API 密钥")
                  + f" · {ai.get('model') or '未指定模型'} · {_host}")

    # 账号与数据源：只有这一组继续用竖排行——每行都要说清「登没登、设备是谁」，
    # 网格卡片塞不下这些信息。已登录点进去是账号卡片（查看/更换/退出），
    # 没登录才进登录框。
    try:
        from . import account as ACC

        _acc = ACC.state()
    except Exception:  # noqa: BLE001 - 配置坏了不该让整页打不开
        _acc = {}
    _acc_desc = ((_acc.get("label") or "已登录") if _acc.get("logged_in")
                 else "未登录 · 去登录")

    # 佳明这一行进的是「怎么接佳明」的设置页：官方 API（长期、只读、不用密码）
    # 和浏览器登录（旧路、两小时过期）都在那一页里选。以前这里直接拉起登录，
    # 于是每次会话过期都得再点一次——现在默认走 API。
    try:
        from . import garmin_api as GAPI

        _ga = GAPI.state()
    except Exception:      # noqa: BLE001
        _ga = {}
    if _ga.get("has_key"):
        _left = _ga.get("days_left")
        if _left is None:
            _g_tail = "官方 API 已配置"
        elif _left < 0:
            _g_tail = "官方 API 密钥已过期，请重新配置"
        elif _left <= 7:
            _g_tail = f"官方 API 密钥还剩 {_left} 天，请及时更新"
        else:
            _g_tail = f"官方 API 已配置（••••{_ga.get('tail')} · 还剩 {_left} 天）"
        _g_desc = _g_tail
    else:
        _g_desc = f"{g} · {_mask_email(st.get('email')) or '未设置账号'}"

    # 数据源四行 + 其余设置行分开构造：数据源收进一张折叠卡（页面顶端只占
    # 一行），AI / 简洁模式 / 账号 / 语言留在外面——它们不是「跑步数据从哪来」，
    # 混在一起才是这页变乱的原因。
    if web:
        # 网页版能做的三件事：佳明 API/密钥、高驰登录、模型设置。其余行都是
        # 本机能力（Keep 登录、小米/华为体重、简洁模式、账号卡片），没有落点。
        src_rows = (
            row("", "佳明 Garmin", _g_desc, href="/app/garmin-api",
                badge=brand_svg("garmin")) +
            row("", "高驰 COROS", c_sub, href="/app/connect",
                badge=brand_svg("coros")) +
            # 体重：这一行说的是**数据源**（和 App 同一句话：小米/华为登没登、
            # 当前用哪个），不是光报一个数。网页版的账密在服务器上，所以状态
            # 由 webapp 算好传进来；数值只是附在后面。
            row("", "体重数据",
                f"小米 {m_ok} · 华为 {h_ok} · 当前来源 {pref_label}",
                href="/app/body", badge=brand_svg(_body_brand(pref))) +
            # 华为 Health Kit 没在服务器上配置好之前不进行：点进去只会是
            # 「还没开通」，等于给用户一个死入口。配好 Client ID/Secret 后自动出现。
            (row("", "华为健康",
                 f"{hh_ok} · 仅运动记录（跑步/骑行/力量）",
                 href="/app/huawei", badge=brand_svg("huawei"))
             if hh.get("configured") else "")
        )
        src_keys = (("garmin", bool(_ga.get("has_key"))),
                    ("coros", c.get("logged_in")),
                    ("mi" if _body_brand(pref) == "mi" else "huawei",
                     bool(m.get("logged_in") or h.get("logged_in"))),
                    ("huawei_health", bool(hh.get("logged_in"))))
        rest_rows = (
            row(_svg_icon("cpu"), "AI 模型服务", ai_sub,
                href="/app/ai/settings", tone="b") +
            _focus_mode_row(_fm_on) +
            # 账号卡片：网页版和 App 是同一份 `groupui.account_page`。
            row(_svg_icon("user"), "账号", "昵称、退出、注销", href="/app/account", tone="a") +
            row(_svg_icon("globe"), "Language / 语言",
                "English" if I18N.is_en() else "中文",
                href="/app/lang", tone="a"))
    else:
        src_rows = (row("", "佳明 Garmin", _g_desc, href="/garmin-api",
                        badge=brand_svg("garmin")) +
                    row("", "高驰 COROS", c_sub, act="login:coros",
                        badge=brand_svg("coros")) +
                    row("", "Keep", k_sub, act="login:keep",
                        badge=brand_svg("keep")) +
                    # 三个体重行并成一行：小米/华为的登录放进来源选择器的「登录账号」，
                    # 少两行，语义反而更清楚（都在说「体重数据从哪来」）。
                    row("", "体重数据",
                        f"小米 {m_ok} · 华为 {h_ok} · 当前来源 {pref_label}",
                        act="bodySource", badge=brand_svg(_body_brand(pref))))
        src_keys = (("garmin", bool(_ga.get("has_key")) or bool(st.get("logged_in"))),
                    ("coros", bool(c.get("logged_in"))),
                    ("keep", bool(A.keep_status().get("logged_in"))),
                    ("mi" if _body_brand(pref) == "mi" else "huawei",
                     bool(m.get("logged_in") or h.get("logged_in"))))
        rest_rows = (
            # 开关自己带 data-act，点它不会顺带打开设置；点行的其它地方才进配置
            row(_svg_icon("cpu"), "AI 模型服务", ai_sub, act="aiSettings", tone="b", go=False,
                switch=("on" if ai_on else "off"), sw_act="aiToggle") +
            # 简洁模式：把「先不用」的模块整个藏起来，而不是灰掉。
            # 灰按钮只会让人去点它试试，然后发现没什么用。
            row(_svg_icon("toggle"), "简洁模式",
                ("已开启 · 教练页仅显示「今日」" if _simple
                 else "已关闭 · 教练页显示今日 / 评估 / 对话"),
                act="simpleToggle", tone="a", go=False,
                switch=("on" if _simple else "off"), sw_act="simpleToggle") +
            _focus_mode_row(_fm_on) +
            # 账号是「这台机器连着谁」的一部分，和数据源同组。
            row(_svg_icon("user"), "账号", _acc_desc, href="/account", tone="a") +
            row(_svg_icon("globe"), "Language / 语言",
                "English" if I18N.is_en() else "中文",
                act="langPicker", tone="a"))
    sources = _src_fold(src_rows, src_keys)

    # 「补全历史」已经完全没有按钮了：它由 App 在每次刷新后**后台**由近到远
    # 自动往前挪，进度写在标题栏小字。这里只做只读展示，不提供点击 ——
    # 以前那个入口点开只有一个弹窗、跑完也只说「跳过 N 天」，用户只会觉得没反应。
    # 「跑完提醒」的状态：先算出来，下面的「常用」网格要用。
    # 为什么需要这一项：后台每 15 分钟（JobScheduler 最小周期）才可能弹一次，
    # 用户没法判断「是这轮还没跑、还是通知被系统关了」。点一下就有答案：
    # 弹得出来 = 权限和渠道都通；弹不出来 = 直接告诉他该去哪开。
    try:
        _ns = A.notify_state()
    except Exception:      # noqa: BLE001 - 读不到就按「未确认」显示，别让页面挂
        _ns = {}
    _allow = str(_ns.get("allowed") or "")
    _bg = str(_ns.get("sync_at") or "")
    if _allow == "1":
        _n_tile = "已开启 · 15 分钟一轮"
    elif _allow == "0":
        _n_tile = "系统通知已关闭"
    else:
        _n_tile = ("上次同步 " + _bg[5:16]) if _bg else "点击发送测试通知"
    # 「偏好」两行已删（2026-12-24 用户核对「点进去和标题没关系、平时用不上」）：
    # - 「单位与显示」→ /sports 其实是「运动设置」（最大心率/阈值/FTP/心率区间名），
    #   常用格里已有同名且入口正确；单位本机固定（公里 · 配速），没有可选项；
    # - 「隐私与分享」→ /privacy 其实是「隐私说明」（政策正文），「关于与诊断」里
    #   已有「隐私说明 →」；真正的分享脱敏档位是每次分享出图时弹窗选（默认首尾
    #   各裁 200 m，App 存在 gc_prefs.share_privacy），不是设置页里的一项。
    # 只留真的是开关状态的一行：通知与提醒（收编了原网格的跑完提醒）。
    # 网页版没有系统通知这件事（跑完提醒是下面那张 webpush 卡），这一行只给 App。
    pref_rows = ("" if web else
                 row(_svg_icon("bell"), "通知与提醒", "", act="notifyTest",
                     tone="a", go=False, value=_n_tile))

    # 常用动作走 2 列网格：每张卡固定 68px，和账号行一样高。
    # 说明文字一律控制在一行内（≤14 字），长文案改去别处说。
    if web:
        # 网页版能落地的六个动作：都有真实页面（_webify 会再把 /xxx 改写到 /app）。
        # 「跑完提醒」单独一张卡（下面 webpush-slot 注入），不在网格里——
        # 它要挂一段 JS，塞进网格会挤坏 68px 的固定高度。
        # 只放**别处没有**的两项。以前这里还有「模型设置」「我的小组」
        # 「隐私说明」——它们和上面的 AI 那一行、底部的小组 tab、关于里的
        # 隐私链接完全重复，同一屏出现三次，用户不知道点哪个才是对的。
        tool_tiles = acts_grid([
            act(_svg_icon("pin"), "地图底图",
                "已设置 · 显示地图" if _map_on() else "未设置 · 只画轨迹",
                href="/app/amap"),
            # 路线规划：和 App 同一页（`routeui.render`），规划本身在服务器上算，
            # 手机上走云端接口。放在「地图底图」旁边，因为这两个都是「去哪跑」。
            act(_svg_icon("route"), "路线规划", "按距离生成闭环", href="/app/route"),
            act(_svg_icon("settings"), "运动设置", "心率区间 / FTP", href="/app/sports"),
            # 帮助页现在网页版也有了（`/app/help`，和 App 同一份 `guide.help_page`），
            # 补回这张卡：网页版用户同样会遇到「不会用」，而它们多数是在电脑上。
            act(_svg_icon("help"), "使用帮助", "常见问题", href="/app/help"),
        ])
        data_tiles = ""
        more_tiles = ""
    else:
        # 三段化（2026-12-24）：「常用」只留 4 格日常最高频的
        #（导出看板 / 回放素材 / 训练导入 / 运动设置）；其余工具与备份
        # 折进「关于与诊断」，不再平铺一整屏——入口一个不少。
        tool_tiles = acts_grid([
            act(_svg_icon("download"), "导出今日看板", "生成长图", action="export"),
            act(_svg_icon("film"), "回放素材", f"已添加 {_clip_count()} 个素材", action="clips"),
            act(_svg_icon("upload"), "导入到高驰", "预览训练课表", href="/training"),
            act(_svg_icon("settings"), "运动设置", "心率区间 / FTP", href="/sports"),
        ])
        more_tiles = acts_grid([
            act(_svg_icon("route"), "路线规划", "按距离生成闭环", href="/route"),
            act(_svg_icon("grid"), "首页模块", "板块与顺序", href="/home-layout"),
            act(_svg_icon("list"), "训练计划", "今日课表与安排", href="/plan"),
            act(_svg_icon("pin"), "地图底图",
                "已设置 · 显示地图" if _map_on() else "未设置 · 只画轨迹",
                action="amap"),
            act(_svg_icon("calendar"), "日历提醒", "同步到日历", action="calendarSync"),
            # 帮助与诊断放一起：都是「出问题/看不懂时去哪」。帮助在前——
            # 大部分人是「不会用」而不是「有 bug」（2026-12-08 用户反馈）。
            act(_svg_icon("help"), "使用帮助", "常见问题与上手指南", href="/help"),
            # 国产 ROM（尤其 ColorOS）的「插件」入口不一定列出普通 AppWidget，
            # 这里直接请求桌面添加，绕过各家的卡片中心。网页没有「桌面」，
            # 这个 data-act 在浏览器里没有落点，只给 App。
            *([] if web else [act(_svg_icon("smartphone"), "桌面小组件", "把今日看板放到桌面",
                                  action="widgetPin")]),
            # 诊断日志从「关于」折叠里提上来：崩溃时能一键复制才有用，
            # 藏在折叠里等于没有（用户复述不清时，这个按钮是唯一的证据来源）。
            act(_svg_icon("alert-circle"), "诊断日志", "复制排查日志", action="diag"),
        ])
        # 数据与备份：导出/导入是「换手机保命」的两个动作，放同一排最显眼
        data_tiles = acts_grid([
            act(_svg_icon("download"), "导出数据", "打包历史与设置", action="dbExport"),
            act(_svg_icon("upload"), "导入数据", "先备份再覆盖", action="dbImport"),
            act(_svg_icon("folder"), "导出文件", "查看图片和视频", href="/files"),
            # 存储查询与清理：入口在这儿，真正统计放到 `/storage` 那一页去做
            # （3GB 目录要 stat 几千个文件，不该塞在 tab 页里每次都算）。
            act(_svg_icon("trash"), "存储清理", "旧安装包与导出图", href="/storage"),
            act(_svg_icon("refresh"), "检查更新", f"当前 {_vlab}", action="update"),
        ])
    # 诊断日志单独一行、样式压低：它只在出问题时才需要，不该抢网格的位置，
    # 但也不能藏进二级菜单——崩溃时用户复述不清，能一键复制才有用。

    # 关于那段话两边不一样：App 是「数据只存本机」，网页是「存在你这台服务器」。
    # 写反了就是在隐私说明里说假话，这条必须跟着平台走。
    _about_txt = (
        '数据保存在你使用的这台服务器上，可随时删除数据源或整份数据；'
        '网页版自动同步、手机不进后台也能看到最新训练。'
        '<a class="link-act" href="/app/privacy"> 隐私说明 →</a>'
        if web else
        '数据仅保存在这台手机中，看板、活动图与视频均在本地生成；'
        '不跟踪、不上传第三方，卸载即清除。'
        '<a class="link-act" href="/privacy"> 隐私说明 →</a>')
    about_inner = ('<div class="rc-about"><div class="rc-about-h">' +
             BR.badge_html(30) +
             f'<div><div class="lab">RunnerCoach · {esc(_vlab)}</div>' +
             '<div class="note" style="margin-top:2px">跑步与骑行训练助手</div>'
             '</div></div>'
             '<div class="note" style="margin-top:8px;font-size:12px;line-height:1.65">'
             + _about_txt + '</div>'
             # 应用备案号也放这儿：应用商店/通管局核查时看得到，用户也能自己验。
             + beian_html("rc-beian", labels=True) + '</div>')

    # 三个数字没必要各发一张卡：它们是一句话的三个分句。
    # 原来 3 张 stat 卡约 110px，换一行 30px，且一眼能连起来读。
    _ls = str(st.get("last_sync") or st.get("last_sync_coros") or "")
    stat_line = (f'<div class="minirow">'
                 f'<span><b>{cov["days"]}</b> 天数据</span>'
                 f'<span><b>{cov["activities"]}</b> 条活动</span>'
                 f'<span>上次同步 <b>{_ls[5:16] or "—"}</b></span></div>'
                 f'<div class="tinyline">'
                 f'{esc(str(cov["first"])[5:])} ~ {esc(str(cov["last"])[5:])}'
                 ' · 后台自动补齐更早的历史记录</div>')

    # 关于与诊断合成一块折叠：这两样都是「装完基本不再看」的东西，
    # 却原来各占一整块（logo + 两段说明 + 一行诊断），加起来接近半屏。
    # 默认收起时只留一行版本号——需要时点开，信息一条不少。
    about = ('<details class="fold"><summary>关于与诊断 · ' + esc(_vlab) +
             '<span class="fx">›</span></summary>' + about_inner + '</details>')

    # 年报时间状态先算好：方舟皮肤的年度档案卡和默认皮肤的「年报」卡片
    # 共用同一句文案（12/20 前倒计时、12/20–12/31 标预览版、1/1 后完整版、
    # 次年 1/20 之后收官关闭）。
    # 跨年那半个月（1/1–1/20）：新一年还是 locked，但上一年（比如 2026）仍开放，
    # 这时入口要指向仍开放的那一年，别让用户点进去只看到「还没到时间」。
    _yr_today = dt.date.today()
    _yr_year = _yr_today.year
    try:
        from . import yearui as _YU

        # 默认打开哪一年统一由 yearui.open_year 决定（跨年 1/1–1/20 新一年
        # locked、去年 full 时回落到去年）；链接必须带上年份，否则 /year 会
        # 按 today().year 打开新一年的「还没到时间」页（2027-01-02 实测）。
        _yr_year = _YU.open_year(_yr_today)
        _yr_st = _YU.status(_yr_year, _yr_today)
    except Exception:      # noqa: BLE001 - 年报模块缺失也不影响「我的」页
        _yr_st = ""
    if _yr_st == "closed":
        # 年报收官（次年 1/21 起）之后整块不展示
        _yr_st = ""
    if _yr_st == "locked":
        try:
            _yr_left = max(0, (dt.date(_yr_year, 12, 20) - _yr_today).days)
        except ValueError:
            _yr_left = 0
        _yr_note = f"12 月 20 日开放预览 · 还有 {_yr_left} 天"
    elif _yr_st == "preview":
        _yr_note = "预览版 · 1 月 1 日解锁完整版"
    elif _yr_st == "full":
        _yr_note = "全年 12 屏 · 每屏可单独保存 · 1 月 20 日收官"
    else:
        _yr_note = ""

    # 年报栏里的「生成一图流」单独按钮：不用先进 12 屏故事翻到第 12 屏。
    # App 走 GC.action 原生离屏 WebView 出图，网页（无 GC）跳到 HTML 海报页。
    _yr_shot = (f'<a class="btn sm" href="/year/poster.png?year={_yr_year}" '
                "onclick=\"if(window.GC&amp;&amp;GC.action)"
                f"{{GC.action('yearPoster:{_yr_year}');return false;}}\">生成一图流</a>")

    # ---- arknights：身份卡 + 年度档案入口 ---------------------------------
    # 设计稿的「我的」是「一个人 + 一串总账」：顶上身份卡（累计里程做主数字），
    # 卡底一条深墨数据带，再往下才是设置。原来这一页从数据源开始，用户看不到
    # 「我一共跑了多少」。其它皮肤不渲染这两块，信息层级保持原样。
    _ak_prof = _ak_year = ""
    from . import theme as _THME
    if _THME.current() == _THME.ARKNIGHTS:
        from . import arkskin as _AKS

        _care = A.career() or {}
        if _care.get("ok"):
            _first = str(_care.get("first") or "")
            _hd = ('<div class="rc-panel-hd">'
                   '<span class="rc-eyebrow">RUNNER PROFILE</span>'
                   + (f'<span class="rc-win">自 {esc(_first[:7])}</span>' if _first else "")
                   + "</div>")
            _ak_prof = ('<div class="card">' + _hd
                        + _AKS.big(f"{_care['km']:,.1f}", "KM", "累计里程", "跑步 · 生涯合计")
                        + _AKS.strip([("RUNS", f"{_care['runs']}", "次", "跑步次数"),
                                      ("BEST", f"{_care['best_km']:.1f}", "km", "单次最长"),
                                      ("ASCENT", f"{_care['ascent_m']:.0f}", "m", "累计爬升")])
                        + "</div>")
            _ak_year = ((_AKS.year_card(str(_yr_year), _yr_note or "年报 · 12 屏",
                                        "查看年报 →", f"/year?year={_yr_year}")
                         + '<div class="pager" style="margin-top:8px">' + _yr_shot + '</div>')
                        if _yr_st else "")

    # 年报入口：以前只有 arknights 皮肤有，默认深色/其它皮肤的「我的」页根本没有
    # 入口（只能手敲 /year）——上线前补上。位置放在页首（身份卡/数据源之后），
    # 原来排在「本地数据」下面、紧挨着「关于」，用户要翻到最底才看得见。
    if not _ak_year and _yr_st:
        _ak_year = sec("年报", '<div class="card">'
                       f'<a href="/year?year={_yr_year}" style="display:flex;align-items:center;'
                       'gap:12px;text-decoration:none;color:inherit">'
                       '<div style="flex:1;min-width:0">'
                       f'<div class="lab">{_yr_year} 年报 · 12 屏</div>'
                       f'<div class="note" style="margin-top:2px">{esc(_yr_note)}</div>'
                       '</div><span style="color:var(--ink-3);font-size:18px">›</span>'
                       '</a>'
                       '<div style="display:flex;align-items:center;gap:10px;'
                       'border-top:1px solid var(--line);margin-top:10px;padding-top:9px">'
                       '<div style="flex:1;min-width:0">'
                       '<div class="lab" style="font-size:12px">年度总成绩单 · 一图流</div>'
                       '<div class="note" style="margin-top:2px">'
                       '一张 1080×1920 海报，把这一年一次发出去</div>'
                       '</div>' + _yr_shot + '</div></div>')

    # 跑者形象入口：展示当前定制的像素小人，点进去换装（我的 → 跑者形象）
    try:
        from . import runnerart as _RA

        _rnr_mini = _RA.runner(1, "runner-mini")
    except Exception:      # noqa: BLE001 - 形象模块缺失不影响「我的」页
        _rnr_mini = ""
    # App 用 /me/runner 而不是 /runner：路径挂在 /me 下，底部 tab 高亮 / 返回键逻辑
    # 才会把它当成「我的」二级页（MainActivity.syncTabByUrl 按前缀认 tab）
    _rnr_href = "/app/runner" if web else "/me/runner"
    _runner_card = sec(
        "跑者形象",
        '<div class="card"><a href="' + _rnr_href + '" style="display:flex;'
        'align-items:center;gap:12px;text-decoration:none;color:inherit">'
        '<span style="width:44px;height:52px;display:flex;align-items:flex-end;'
        'justify-content:center;flex:0 0 auto">' + _rnr_mini + '</span>'
        '<span style="flex:1;min-width:0">'
        '<span class="lab" style="display:block">我的跑者 · 定制造型</span>'
        '<span class="note" style="display:block;margin-top:2px">'
        '姿势 / 体型 / 发型 / 肤色 / 发色 / 背心 / 短裤 / 鞋面·鞋底·袜子 / 帽子 / 墨镜 / 号码布</span>'
        '</span><span style="color:var(--ink-3);font-size:18px">›</span>'
        '</a></div>')

    if web:
        # 网页版独有的两块：
        # - 数据源下面那排按钮：立即同步（POST /app/sync）+ 管理数据源。App 里
        #   没有「手动同步」这个概念（它自己会在后台拉），所以只有 web 有。
        # - 「跑完提醒」：`webpush-slot` 由 webapp 换成真实卡片（要挂一段 JS），
        #   复用同一份页面又不用把网页脚本塞进 ui。
        # 皮肤按钮两端都给：网页版有 `/app/theme`（同一份 `ui.theme_page`），
        # 存的是这个人 `data/theme.json` —— 手机上换过的配色这里直接生效。
        _sync_row = ('<div class="pager">'
                     '<form method="post" action="/app/sync" style="display:inline">'
                     '<button class="btn primary" type="submit">立即同步</button></form>'
                     ' <a class="btn" href="/app/connect">管理数据源</a></div>')
        _logout = ('<form method="post" action="/app/logout" style="display:inline">'
                   '<button class="btn" type="submit">退出登录</button></form>')
        _skin = ('<a class="hact" href="/app/theme" aria-label="选择皮肤" '
                 'title="选择皮肤">' + ico("palette", 18) + '</a>')
        # 三段化（2026-12-24）：网页版同样只留 账号与数据 / 常用 / 关于与诊断。
        # 训练小组：底部 tab 只有一格，而**一个用户可能同时在几个组**，
        # 单组时那一格还会直接被送进组页（2026-11-28 用户报「我的小组
        # 进不去、没有对应路径」）。网页版在这里给一条明确的路，
        # 指向「我的小组」列表页，加入/创建也在那一页。
        body = ('<div class="me">' +
                _ak_prof +
                _ak_year +
                _runner_card +
                sec("账号与数据",
                    sources + _sync_row + rest_rows + pref_rows +
                    ('<div class="card"><div class="lab">训练小组</div>' + group_row
                     + '</div>' if group_row else "") +
                    '<div class="card"><div id="webpush-slot"></div></div>' +
                    stat_line) +
                sec("常用", tool_tiles) +
                sec("关于与诊断", about) +
                '<div class="pager">' + _logout + '</div>' +
                '</div>')
        return page("ME · 我的", "我的", "账号、数据源与隐私", body,
                    chip("网页版"), action=_skin,
                    foot="训练数据保存在你使用的服务器上；可随时删除。")
    # 三段化（2026-12-24）：账号与数据（数据源折叠 + 设置 4 行 + 通知开关 1 行
    # + 本地数据一句）/ 常用（4 格）/ 关于与诊断（关于 + 备份 5 格 + 更多工具 8 格，
    # 折进一个 details，默认收起）。原来 6 段平铺，入口一个不少，只是不再铺满整屏。
    _about_diag = ('<details class="fold"><summary>关于与诊断 · ' + esc(_vlab) +
                   '<span class="fx">›</span></summary>' + about_inner +
                   '<div class="lab" style="margin:14px 0 6px">数据与备份</div>'
                   + data_tiles +
                   '<div class="lab" style="margin:14px 0 6px">更多工具</div>'
                   + more_tiles + '</details>')
    body = ('<div class="me">' +
            _ak_prof +
            _ak_year +
            _runner_card +
            sec("账号与数据", sources + rest_rows + pref_rows + stat_line) +
            sec("常用", tool_tiles) +
            _about_diag +
            '</div>')
    _skin = ('<a class="hact" href="/theme" aria-label="选择皮肤" '
             'title="选择皮肤">' + ico("palette", 18) + '</a>')
    return page("ME · 我的", "数据与设置", "管理账号、数据备份和隐私", body,
                chips, action=_skin)


def privacy_page(web: bool = False) -> str:
    """隐私说明：App 内可独立引用的一页。

    正文都在 `garmin_cn/privacytext.py`（App 一组、网页一组，因为**事实不同**：
    App 说「不收集、无账号体系」，网页版有账号也有服务器，照抄就是假话）。
    这里只负责渲染，改文案别改这里。
    """
    from . import privacytext as PT

    # 网页版换那一组正文；渲染代码仍然是这一份
    _secs = PT.web_sections() if web else PT.sections()
    _lede = PT.WEB_LEDE if web else PT.LEDE
    _chip = PT.WEB_CHIP if web else PT.CHIP

    def _rich(txt: str) -> str:
        # `**粗体**` 与换行：先转义再套标签，顺序反了就会把用户文本当 HTML
        out = esc(txt)
        bits = out.split("**")
        out = "".join(f"<b>{x}</b>" if i % 2 else x for i, x in enumerate(bits))
        return out.replace("\n", "<br>")

    cards = "".join(
        sec(x["title"], '<div class="card"><div class="note" style="line-height:1.85">'
                        + _rich(x["text"]) + "</div></div>")
        for x in _secs)
    return page("PRIVACY · 隐私", PT.TITLE, _lede, cards, chip(_chip),
                back=("返回我的", "/app/me" if web else "/me"))


def files_page(root: Path) -> str:
    """原「首页」降级为产物清单：给需要找 HTML/PNG/MP4 文件的人。"""
    from .serve import LIST_EXT, _size, _title

    files = []
    if root.is_dir():
        for p in root.iterdir():
            if (p.is_file() and p.suffix.lower() in LIST_EXT
                    and not p.name.startswith("_") and p.stat().st_size > 0):
                files.append(p)
    files.sort(key=lambda x: -x.stat().st_mtime)
    cov = coverage()
    rows = ""
    for p in files[:60]:
        title, group, kind = _title(p.name)
        when = dt.datetime.fromtimestamp(p.stat().st_mtime).strftime("%m-%d %H:%M")
        href = p.name
        if p.name == "latest.html" and cov.get("last"):
            href = "/view?date=" + cov["last"]
        elif p.name.startswith("dashboard-") and p.name.endswith(".html"):
            d = p.name[len("dashboard-"):-5]
            try:
                dt.date.fromisoformat(d)
                href = "/view?date=" + d
            except ValueError:
                pass
        # 默认是「普通列表」：点整行打开文件；点右上角「管理」才进选择态，
        # 那时左侧才出现勾选框、点行变成勾选。一上来就给一堆方框，
        # 想打开文件还得躲着它们点，是这套交互最别扭的地方。
        rows += (f'<div class="row pick" data-href="{esc(href)}">'
                 f'<input type="checkbox" class="ck" value="{esc(p.name)}">'
                 f'<span class="ic b">{_svg_icon("folder")}</span>'
                 f'<span class="tx"><span class="t">{esc(title)}</span>'
                 f'<span class="d">{esc(group)} · {esc(kind)} · {esc(when)} · '
                 f'{esc(_size(p.stat().st_size))}</span></span>'
                 f'<a class="go" href="{esc(href)}" data-nopush>›</a></div>')
    if not rows:
        rows = '<div class="empty">还没有导出文件。同步后可查看每日看板，也可以导出活动图或回放视频。</div>'

    # 批量管理：全选 / 反选 / 二次确认删除。确认走页面内联，
    # 不用 window.confirm —— WebView 没挂 WebChromeClient，confirm 点了没反应。
    picker = f"""
<style>
.row.pick{{cursor:pointer;gap:10px}}
.row.pick .ck{{display:none;width:18px;height:18px;flex:0 0 auto;margin:0;
  accent-color:var(--brand)}}
/* 管理态：左侧让出勾选框，箭头变淡（仍可点开文件） */
body.manage .row.pick{{cursor:default;background:var(--brand-soft)}}
body.manage .row.pick .ck{{display:block}}
body.manage .row.pick .go{{opacity:.35}}
.row.pick .go{{text-decoration:none;font-size:20px;line-height:1;color:var(--muted);
  padding:0 4px;flex:0 0 auto}}
.row.pick .go:active{{color:var(--brand-ink)}}
.pickbar{{position:fixed;left:10px;right:10px;bottom:10px;z-index:40;display:none;
  gap:8px;align-items:center;padding:10px 12px;border-radius:18px;
  background:var(--surface);border:1px solid var(--line-strong);
  box-shadow:var(--e2)}}
.pickbar.on{{display:flex}}
.manage-btn{{font-size:12px;padding:5px 12px;line-height:1.2}}
.pickbar .n{{flex:1;font-size:12px;color:var(--ink2);min-width:0}}
.btn.danger{{border-color:var(--bad-soft);color:var(--bad)}}
.btn.danger.armed{{background:var(--bad);color:var(--bg);border-color:transparent;
  font-weight:600}}
body.has-pick{{padding-bottom:74px}}
</style>
<div class="pickbar" id="pickbar">
  <span class="n" id="pickinfo"></span>
  <button class="btn" id="pickall" type="button">全选</button>
  <button class="btn danger" id="pickdel" type="button">删除</button>
</div>
<script>(function(){{
  var boxes = Array.prototype.slice.call(document.querySelectorAll('.row.pick .ck'));
  var bar = document.getElementById('pickbar');
  if (!boxes.length || !bar) return;
  var info = document.getElementById('pickinfo');
  var all = document.getElementById('pickall');
  var del = document.getElementById('pickdel');
  var armed = false, timer = null;

  function chosen() {{
    return boxes.filter(function(b) {{ return b.checked; }});
  }}
  function reset() {{
    armed = false;
    if (timer) {{ clearTimeout(timer); timer = null; }}
    del.classList.remove('armed');
    del.textContent = '删除';
    del.disabled = false;
  }}
  function sync() {{
    var n = chosen().length;
    info.textContent = n ? ('已选 ' + n + ' 项') : '勾选要删除的文件';
    bar.classList.toggle('on', n > 0);
    document.body.classList.toggle('has-pick', n > 0);
    if (!n) reset();
  }}
  // 默认不是选择态：点整行打开文件。点右上角「管理」才进选择态。
  var modeBtn = document.getElementById('pickmode');
  var managing = false;
  function setManage(on) {{
    managing = on;
    document.body.classList.toggle('manage', on);
    if (modeBtn) modeBtn.textContent = on ? '完成' : '管理';
    if (!on) {{
      boxes.forEach(function(b) {{ b.checked = false; }});
      sync();
    }}
  }}
  if (modeBtn) modeBtn.addEventListener('click', function() {{ setManage(!managing); }});

  boxes.forEach(function(b) {{
    b.addEventListener('change', function() {{ if (managing) sync(); }});
    var r = b.closest('.row');
    if (!r) return;
    r.addEventListener('click', function(e) {{
      // 箭头任何时候都是「打开文件」；管理态下也不劫持它
      if (e.target.closest('a')) return;
      if (!managing) {{
        var href = r.getAttribute('data-href');
        if (href) location.href = href;
        return;
      }}
      b.checked = !b.checked;
      sync();
    }});
  }});
  all.addEventListener('click', function() {{
    var on = chosen().length === boxes.length;
    boxes.forEach(function(b) {{ b.checked = !on; }});
    sync();
  }});
  del.addEventListener('click', function() {{
    var list = chosen().map(function(b) {{ return b.value; }});
    if (!list.length) return;
    // 第一次点只是「备战」：按钮变红显示要删几项，5 秒内不确认就自动撤销
    if (!armed) {{
      armed = true;
      del.classList.add('armed');
      del.textContent = '确认删除 ' + list.length + ' 项？';
      timer = setTimeout(reset, 5000);
      return;
    }}
    reset();
    del.disabled = true;
    info.textContent = '删除中…';
    fetch('/__files/delete', {{
      method: 'POST',
      headers: {{'Content-Type': 'application/json'}},
      body: JSON.stringify({{names: list}})
    }}).then(function(r) {{ return r.json(); }}).then(function(d) {{
      if (d && d.ok) {{ location.reload(); return; }}
      del.disabled = false;
      info.textContent = '删除失败：' + ((d && d.error) || '未知错误');
    }}).catch(function() {{
      del.disabled = false;
      info.textContent = '删除失败：无法连接本机服务';
    }});
  }});
  sync();
}})();</script>
"""

    # 「正在生成」由 JS 轮询 /__progress 渲染：回放要跑几分钟，用户不必守在
    # 出图那一页看转圈，切到产物这里能看到真实百分比；生成完页面自动刷新。
    jobs = """
<div id="gc-jobs"></div>
<script>(function(){
  var box = document.getElementById('gc-jobs');
  if (!box) return;
  var lastKey = '', lastCount = 0, timer = null, busy = false;
  function escHtml(s){return String(s==null?'':s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');}
  function box_html(j){
    var pct = Math.max(0, Math.min(100, Number(j.pct)||0));
    return '<div class="card" style="margin-bottom:10px">' +
      '<div class="lab">正在生成 · ' + escHtml(j.name) + '</div>' +
      '<div style="height:8px;border-radius:999px;background:var(--line-brand);' +
      'overflow:hidden;margin-top:10px">' +
      '<i style="display:block;height:100%;width:' + pct + '%;' +
      'background:linear-gradient(90deg,var(--cyan),var(--brand));transition:width .4s"></i></div>' +
      '<div class="note" style="margin-top:8px">' + escHtml(j.stage) + ' ' + pct +
      '% · 可先切去其他页面，完成后会自动显示</div></div>';
  }
  function render(jobs){
    // 没变化就别碰 DOM：原来每 2 秒无条件重写 innerHTML，等于把进度条的
    // transition 反复打断，还白刷一帧。
    var key = jobs.map(function(j){ return j.name + '|' + j.pct + '|' + j.stage; }).join(';');
    if (key === lastKey) return;
    lastKey = key;
    if (!jobs.length) {
      box.innerHTML = '';
      if (lastCount > 0) { location.reload(); return; }
    } else {
      box.innerHTML = '<section class="sec"><div class="sec-head">' +
        '<h2>正在生成</h2></div>' + jobs.map(box_html).join('') + '</section>';
    }
    lastCount = jobs.length;
  }
  function tick(){
    if (busy) return;              // 上一次还没回来就别叠请求
    busy = true;
    fetch('/__progress', {cache:'no-store'})
      .then(function(r){ return r.json(); })
      .then(function(d){ render(d.jobs || []); })
      .catch(function(){})
      .then(function(){
        busy = false;
        if (timer) clearTimeout(timer);
        timer = setTimeout(tick, 1500);
      });
  }
  // 原生侧在生成期间会定时戳一下：WebView 空闲时可能把定时器节流，
  // 用户「不摸屏幕就不刷新」多半就是它。暴露成全局函数供 evaluateJavascript 调用。
  window.gcTick = tick;
  document.addEventListener('visibilitychange', function(){
    if (!document.hidden) tick();
  });
  tick();
})();</script>
"""
    manage_btn = ('<button class="btn manage-btn" id="pickmode" type="button">'
                  '管理</button>' if files else "")
    return page("FILES · 导出文件", "本机导出文件", "看板、图片、视频都只存在这台设备上",
                jobs + sec("最近生成", rows, manage_btn) + picker,
                chip(f"{len(files)} 个"), back=("返回我的", "/me"))

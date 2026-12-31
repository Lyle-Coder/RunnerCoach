# -*- coding: utf-8 -*-
"""首屏 = 一页大屏 的共用版式层（0.6.7）。

设计依据：飞书《主页面设计说明：从「卡片墙」到「身体数据大屏 + 活动概述」》。
文档把首页的毛病写成了一句结论：**主页不是展示全部数据的地方，是回答
「今天怎么样、今天怎么练」的地方**。所以这里不再有四个等高的 `sec()`，
而是同一份 DOM 的两种布局：

  * 竖屏 390：结论条 44 → 恢复环 ≈176 → 负荷带 60 → 身体 2×2 ≈172
               → 计划一条 72 → 最近 7 天 ≈300；
  * 宽屏 ≥900px：同一个 HTML 用 `@media (min-width:900px)` 重排成
               12 栅格 2 行 5 面板（恢复 4 / 负荷 4 / 身体 4；7 天 8 / 计划 4），
               Python 侧零改动、零新增请求；
  * 手机横屏（≥640 且高 ≤520）：0.6.11 起另有一套紧凑栅格，压页头页脚、
               缩恢复环、收起双线图与样本，五块数据仍在同一屏、页面不滚。
               首屏与「一页大屏」就此合一，`report.py` 只保留按日期导出/回看，
               不再是首页的第二套视觉。

三条原则也写进了 CSS：

1. **一屏一个主角**：L1 结论 + 26px 环内数 / L2 19px 关键值 /
   L3 11.5–12.5px 解释 / L4 11px 元信息，没有 10px 以下承载信息的字；
2. **数字先行**：环、条、柱只服务当前那个结论；
3. **窗口写在旁边**：`近 7 天` / `42 天均线` / `7 日变化` / `最近 7 天`
   必须跟着数值出现，同屏不允许两个同数不同义。

克制：恢复环**常态不用辉光**，只有分数 <50 或 >90（今天状态异常）才亮；
全局背景的渐进/双辉光仍在 `ui.CSS` 的 `body::before`（0.6.6 品牌体系），
面板只留一层很轻的渐进与顶沿高光，不再「卡里套卡」。出图页 body 保持
纯色（`trim_bg` 靠四边纯色裁 padding），本文件只服务 App 内页面，不改出图。

颜色一律 `var(--x, fallback)`：App 里复用 `ui.py` 的 :root，单独渲染时
自动落到同色值，不另立色板。
"""
from __future__ import annotations

import math
from html import escape as _e

# CSS 花括号很多：这里用普通字符串 + 占位符替换，绝不用 f-string 拼整段。
_BASE = """
/* ---- 首屏专用作用域：只影响今日 tab ------------------------------ */
.rc-page .page-head.rc-compact{padding:10px 0 7px;margin-bottom:2px}
.rc-page .page-head.rc-compact h1{font-size:20px;margin:4px 0 0}
.rc-page .page-head.rc-compact .meta{margin-top:6px}
.rc-screen{display:flex;flex-direction:column;gap:10px}

/* 四级层级：L1 26 / L2 19 / L3 11.5–12.5 / L4 11，窗口标签必须贴着数字 */
/* 面板标题：15px 粗体 + 3px 品牌竖条，和 app 其它页的 .sec-head 同一套语气。
   原来是 11px 字距 1.5px 的「小标」，在手机上比正文里的数字还小，
   层级是反的。 */
.rc-eyebrow{font-size:var(--fs-lead,15px);font-weight:600;letter-spacing:0;
  color:var(--ink,#E9F0F8);position:relative;padding-left:10px}
.rc-eyebrow::before{content:"";position:absolute;left:0;top:50%;width:3px;
  height:14px;margin-top:-7px;border-radius:2px;background:var(--brand)}
/* 三级区块标题（§3.7 区块分级）：灰字、不画品牌竖条。原来七个区块都挂
   15px 竖条区头，等于七个「重点」抢一屏、hero 被稀释。三级区（赛事 /
   最近活动 / 延伸阅读）降成 12px 灰标题，把竖条留给 hero 之下的二级数据区。
   类名用 lvl3 而不是 sec：ui.py 里已有 `.sec{margin-top:32px}` 给通用区块头
   用，复用 sec 会让这个 32px 上边距作用到三级标题上，标题上方凭空多一块留白。 */
.rc-eyebrow.lvl3{font-size:var(--fs-cap,12px);font-weight:600;letter-spacing:.4px;
  color:var(--ink-3,#7A8DA4);padding-left:0}
.rc-eyebrow.lvl3::before{display:none}
.rc-win{font-size:var(--fs-micro,11px);color:var(--ink-3,#7A8DA4);
  font-variant-numeric:tabular-nums;white-space:nowrap}
.rc-num{font-variant-numeric:tabular-nums;font-weight:600;
  color:var(--ink,#E8F0FB)}

/* 面板：平底色 + 发丝线 + 轻量浮影，和 app 其它卡片一致。 */
.rc-panel{position:relative;overflow:hidden;border-radius:var(--r-3,18px);padding:12px;
  background:var(--surface,#0E1624);
  border:1px solid var(--line,rgba(255,255,255,.075));
  box-shadow:var(--e1)}
.rc-hero-panel{border-color:var(--line-brand);box-shadow:var(--e2);
  background:
    radial-gradient(320px 180px at 88% -8%, var(--brand-soft), transparent 70%),
    var(--surface,#0E1624)}
.rc-panel>*{position:relative;z-index:1}
/* 横屏/宽屏的 hero 是栅格面板，发光要跟着面板外壳走，而不是被 overflow 裁掉 */
/* 最近一次活动富摘要：地图底图+完整轨迹、三格数据、2×2 时序曲线（Focus 槽） */
.fa-sub{margin-bottom:var(--sp-2,8px)}
.fa-map{position:relative;margin-top:var(--sp-3,12px);aspect-ratio:422/225;
  border-radius:var(--r-2,14px);overflow:hidden;
  border:1px solid var(--line,rgba(255,255,255,.075));
  background:linear-gradient(160deg,var(--surface-3,#1B2A43) 0%,var(--surface-2,#141F32) 70%)}
.fa-map--vec{background:radial-gradient(120% 120% at 18% 0%,var(--surface-3,#1B2A43) 0%,var(--surface-2,#141F32) 72%)}
.fa-mapbg{position:absolute;inset:0;background-repeat:no-repeat;background-color:#0C131D;
  opacity:.86;filter:brightness(.94) contrast(1.02) saturate(.82)}
.fa-mapveil{position:absolute;inset:0;pointer-events:none;
  background:radial-gradient(92% 82% at 50% 46%,rgba(7,11,18,.04) 0%,rgba(7,11,18,.46) 100%)}
.fa-map svg{position:absolute;inset:0;width:100%;height:100%;display:block}
.fa-src{position:absolute;right:8px;bottom:5px;font-size:11px;line-height:1.2;
  color:rgba(255,255,255,.62)}
.fa-stats{margin:var(--sp-3,12px) 0 0}
.fa-chs{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));
  gap:var(--sp-2,8px);margin-top:var(--sp-3,12px)}
.fa-ch{min-width:0;background:var(--surface-2,#141F32);
  border:1px solid var(--line,rgba(255,255,255,.075));
  border-radius:var(--r-1,10px);padding:var(--sp-2,8px) 10px 6px}
.fa-ch:last-child:nth-child(odd){grid-column:span 2}
.fa-chh{display:flex;justify-content:space-between;align-items:baseline;gap:6px}
.fa-chh span{font-size:11px;line-height:1.5;color:var(--ink-3,#8296AE);
  white-space:nowrap}
.fa-chh em{font-style:normal;font-size:12px;font-weight:600;line-height:1.5;
  color:var(--ink,#EDF3FA);font-variant-numeric:tabular-nums;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.fa-spark{display:block;width:100%;height:42px;margin-top:4px}
.fa-chf{display:flex;justify-content:space-between;gap:6px;margin-top:2px;
  font-size:11px;line-height:1.4;color:var(--ink-3,#8296AE);
  font-variant-numeric:tabular-nums;white-space:nowrap;overflow:hidden}
.fa-note{margin:var(--sp-2,8px) 2px 0;font-size:12px;line-height:1.6;
  color:var(--ink-3,#8296AE)}
@media(min-width:900px){.rc-screen .rc-hero-panel{overflow:visible}}
.rc-panel-hd{display:flex;align-items:baseline;justify-content:space-between;
  gap:8px;margin:0 0 8px}

/* 恢复 hero：一句结论 + 一句解释在左、环在右、三格分解在下、建议胶囊收尾。
   原来是「标题条 + 环 + 三条横条分解」，结论和标题分居两块，说的是同一件事。 */
.rc-hero{display:flex;gap:14px;align-items:center}
.rc-ring{flex:0 0 108px;width:108px;height:108px;display:block}
.rc-ring.alert{filter:drop-shadow(0 0 14px rgba(242,85,90,.55))}
.rc-hero-main{flex:1;min-width:0}
.rc-hero-t{display:flex;align-items:center;gap:8px;font-size:var(--fs-h2,20px);
  font-weight:600;letter-spacing:-.4px;color:var(--ink,#E9F0F8);line-height:1.3}
/* 估算标记：只用 Evidence 的「估」字，颜色沿用 warn，免得把估算当实测看。 */
.rc-est{flex:0 0 auto;padding:1px 5px;border-radius:6px;font-size:11px;font-weight:500;
  color:var(--warn,#F5A524);border:1px solid var(--warn,#F5A524);line-height:1.4}
/* 状态灯：绿=可以练 / 琥珀=降量 / 红=休息。9px 的小圆点，光晕很淡，
   只是让「结论」有个形状，不参与页面级辉光。 */
.rc-dot{flex:0 0 9px;width:9px;height:9px;border-radius:50%}
.rc-dot.ok{background:var(--ok,#3FD39A);box-shadow:0 0 9px rgba(63,211,154,.55)}
.rc-dot.warn{background:var(--warn,#F5A524);box-shadow:0 0 9px rgba(245,165,36,.5)}
.rc-dot.bad{background:var(--bad,#F2555A);box-shadow:0 0 9px rgba(242,85,90,.5)}
.rc-hero-p{margin:7px 0 0;font-size:var(--fs-body,14px);line-height:1.65;
  color:var(--ink-2,#A6B8CD)}
/* 三格分解：标签 + 数值一行，进度条压在下面对齐整列。
   原来是「名称 | 横条 | 数值」三列并排，横条被挤在中间只剩几像素，
   看不出比例，也没法和上面的大数字对齐。 */
.rc-parts{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;
  margin-top:11px;padding-top:10px;border-top:1px solid var(--line,rgba(255,255,255,.065))}
.rc-part{display:grid;grid-template-columns:minmax(0,1fr) auto;
  grid-template-areas:"n v" "b b";gap:5px 6px;align-items:center;min-width:0}
.rc-part .n{grid-area:n;font-size:var(--fs-micro,11px);color:var(--ink-3,#7A8DA4);
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.rc-part .b{grid-area:b;height:3px;border-radius:999px;background:var(--line-strong);
  overflow:hidden;min-width:0}
.rc-part .b i{display:block;height:100%;border-radius:999px;
  background:linear-gradient(90deg,var(--brand,#3B82F6),var(--brand-ink,#9CC6FF))}
.rc-part .v{grid-area:v;font-size:var(--fs-body,14px);font-weight:600;text-align:right;
  color:var(--ink,#E9F0F8);font-variant-numeric:tabular-nums}
/* 建议：引导词独立占一行作小标题，建议胶囊在下一行各自成块。
   原来「今日建议 + St24×2·爬楼梯 + 优先补觉」全挤一行，胶囊和文字
   混排，扫一眼分不清哪是引导、哪是可点的建议。 */
.rc-advice{display:block;margin-top:12px;padding-top:10px;
  border-top:1px solid var(--line,rgba(255,255,255,.065));
  font-size:var(--fs-micro,11px);color:var(--ink-2,#A6B8CD)}
.rc-advice b{display:block;color:var(--ink-3,#7A8DA4);font-weight:600;
  letter-spacing:.3px;margin-bottom:7px}
.rc-advice .pill{font-size:var(--fs-cap,12px);height:28px;padding:0 12px}
.rc-advice-list{display:flex;flex-wrap:wrap;gap:6px}

/* 负荷带 60：三个数并列，**不是三张卡** */
.rc-load{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));
  min-height:52px;padding:8px 10px;position:relative;overflow:hidden;
  border:1px solid var(--line2,var(--line));border-radius:var(--r-2,14px);
  background:var(--surface-2,var(--surface))}
.rc-load-hd{grid-column:1/-1;display:flex;align-items:baseline;
  justify-content:space-between;gap:8px;padding:0 2px 2px}
.rc-load .item{padding:0 12px;border-right:1px solid var(--line2,var(--line));
  min-width:0}
.rc-load-hd + .item,.rc-load .item:first-child{padding-left:2px}
.rc-load .item:nth-child(4),.rc-load .item:last-child{border-right:0}
.rc-load .k{font-size:11px;color:var(--muted,#7C8FA8)}
.rc-load .v{font-size:20px;margin-top:1px;line-height:1.25}
.rc-load .w{font-size:11px;color:var(--faint,#7689A2)}

/* 身体面板 172：2×2，每格 数值 17 + 变化 + 22 高 sparkline */
.rc-body{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
/* 今日营养一行：贴在身体面板底部。横屏（大于 900px）隐藏——那边有负荷图和
   计划，一行小字反而挤，且固定行高不许多出高度。 */
.rc-nutline{display:flex;gap:12px;flex-wrap:wrap;margin-top:8px;padding-top:7px;
  border-top:1px solid var(--line,rgba(255,255,255,.065));
  font-size:11px;color:var(--muted,#7C8FA8)}
.rc-nutline span{white-space:nowrap}
/* 「HRV 今天还没同步到 · 去体检 / 补最近 7 天」这一行整条都是入口，只有
   18px 高的文字链接等于没法点。铺满整行、抬到 40 高的触控目标（和按钮同级）。 */
.rc-nutline a{display:flex;align-items:center;flex:1 1 100%;min-height:40px;
  margin:2px 0 -6px;text-decoration:none}
.rc-nutline i{font-style:normal;color:var(--faint,#7689A2)}
/* 「补录小睡」这一行**整行就是一个链接**：套上面那条 `.rc-nutline a`
   （flex:1 1 100% + 40 高）会变成「一行说明 + 一个 40 高的链接」两块，
   白占 90px，设计语言里最忌这种空。压成一行 32 高的触控目标，右边给动作词。 */
.rc-nap{flex-wrap:nowrap;align-items:center;justify-content:space-between;
  min-height:32px;margin-top:6px;padding-top:4px;text-decoration:none;font-size:12px}
.rc-nap b{font-weight:600;color:var(--brand-ink);white-space:nowrap}
/* 身体数据 2×2：--surface-2 底、**无边框**。
   原来是「半透明底 + 1px 蓝边」套在大卡里，正是设计语言 §4.3 禁止的
   「卡里套卡」——两层描边叠在一起，边缘会显脏。 */
.rc-cell{border-radius:var(--r-2,14px);padding:7px 10px 6px;min-width:0;
  background:var(--surface-2,#111B29)}
.rc-cell .k{font-size:11px;color:var(--muted,#7C8FA8)}
.rc-cell .v{font-size:16px;margin-top:2px;line-height:1.25}
.rc-cell .v small{font-size:12px;font-weight:500;margin-left:3px;
  color:var(--muted,#7C8FA8)}
/* 刻意不写 nowrap/ellipsis：体重「7 日 -0.3 kg」被截成「较…」是噪音 */
.rc-cell .sub{font-size:11px;color:var(--faint,#7689A2);line-height:1.45;
  margin-top:2px}
.rc-cell .spark{display:block;height:20px;margin-top:2px}

/* 计划一条 72：只放「下一次」 */
.rc-plan{display:flex;align-items:center;gap:12px;min-height:60px}
.rc-plan .when{flex:0 0 58px;font-size:12px;color:var(--muted,#7C8FA8);
  line-height:1.4}
.rc-plan .when b{display:block;font-size:16px;color:var(--brand-ink,#8CC2FF);
  font-variant-numeric:tabular-nums}
.rc-plan .what{min-width:0;flex:1}
.rc-plan .t{font-size:16px;font-weight:600;line-height:1.35}
/* 标题 + 完成胶囊：胶囊靠右、不抢标题宽度；窄屏课名换行，不做省略号截断 */
.rc-plan .th{display:flex;align-items:center;gap:8px;min-width:0}
.rc-plan .th .t{min-width:0;white-space:normal;line-height:1.35}
.rc-plan .th .pill{flex:0 0 auto;height:22px;padding:0 8px;font-size:11px}
.rc-plan .d{font-size:12px;color:var(--muted,#7C8FA8);margin-top:2px;
  line-height:1.5}
.rc-plan .go{flex:0 0 auto;font-size:12px;color:var(--brand-ink,#8CC2FF);
  display:inline-flex;align-items:center;min-height:44px;padding:0 2px}

/* 最近 7 天 ≈300：一个大数 + 7 根柱 + 3 条样本 */
/* 赛事提醒：标题 + 副文在左，状态胶囊在右。
   原来是「橙色状态 + 日期 + 动作 + 赛事名」四段挤一行，先看到「预订过期
   7 天」才知道是哪场比赛，语序和真正关心的顺序是反的。 */
.rc-up{display:flex;align-items:center;gap:10px;padding:9px 2px;
  border-top:1px solid var(--line,rgba(255,255,255,.065))}
.rc-up:first-of-type,.rc-panel-hd + .rc-up{border-top:0}
.rc-up-t{flex:1;min-width:0}
.rc-up-t .tt{font-size:var(--fs-body,14px);font-weight:600;color:var(--ink,#E9F0F8);
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
/* 标题本身就是进赛事详情的入口：一屏「赛事提醒」里最该能点的是那场比赛。 */
a.rc-up-t{text-decoration:none;color:inherit}
a.rc-up-t .tt::after{content:" ›";color:var(--ink-3,#7A8DA4);font-weight:400}
.rc-up-t .ss{margin-top:2px;font-size:var(--fs-micro,11px);color:var(--ink-3,#7A8DA4);
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.rc-up-r{flex:none;display:flex;align-items:center;gap:2px}
/* 视觉上只是个 15px 的铃铛，但命中区必须 44×44（手指按不准），
   用负 margin 把多出来的高度吃掉，行高不受影响。 */
.rc-bell{background:none;border:0;width:44px;height:44px;padding:0;
  display:flex;align-items:center;justify-content:center;
  margin:-9px -6px -9px 0;font-size:15px;cursor:pointer;opacity:.5;line-height:1}
.rc-bell.on{opacity:1}
/* 图标从 emoji 换成线性 SVG 后，行盒不再由字体撑高，显式 block 免得基线偏移 */
.rc-bell svg{display:block}
/* 首页「延伸阅读」：内容一行、换行破折号接数据源，多条轮播 */
.rc-rd{margin-top:2px}
.rc-rd .rdi{display:none}
.rc-rd .rdi.on{display:block}
.rc-rd .rdt{margin:0;font-size:14px;line-height:1.6;color:var(--ink,#E8F0FB)}
.rc-rd .rds{margin:5px 0 0;font-size:12px;color:var(--faint,#7689A2)}
/* 可点击切换：只有 JS 确认有多条时才加 .multi，单条时不该出现手型光标，
   也不该顶着「轻点换一条」的提示却点了没反应。 */
.rc-rd-panel.multi{cursor:pointer;-webkit-user-select:none;user-select:none}
.rc-rd-panel.multi:active{opacity:.86}
.rc-rd-more{font-size:11px;color:var(--faint,#7689A2);opacity:.8;margin-left:auto}
.rc-week-hd{display:flex;align-items:flex-end;justify-content:space-between;gap:10px}
.rc-week-hd .big-num{font-size:24px;line-height:1.15}
.rc-week-hd .big-num small{font-size:12px;font-weight:500;margin-left:4px;
  color:var(--muted,#7C8FA8)}
.rc-week-hd .side{font-size:12px;color:var(--faint,#7689A2);text-align:right;
  line-height:1.6}
.rc-days{display:flex;gap:7px;align-items:flex-end;margin-top:10px;height:106px}
.rc-day{flex:1;min-width:32px;height:100%;min-height:44px;
  display:flex;flex-direction:column;justify-content:flex-end;align-items:center;
  gap:4px;text-decoration:none;color:var(--faint,#7689A2)}
.rc-day .bar{width:100%;max-width:44px;border-radius:6px 6px 3px 3px;
  background:#1B3352;min-height:0}
/* 零值只留一个基线点，绝不画 6px 假柱（沿用 history._month_bars 的修法） */
.rc-day.zero .bar{height:0!important}
.rc-day .dot{width:4px;height:4px;border-radius:50%;
  background:var(--faint,#7689A2);opacity:.6;margin-bottom:2px}
/* 只有今天那根是亮蓝：七根同色时看不出「哪天是今天」 */
.rc-day.on .bar{background:var(--brand,#3B82F6);
  box-shadow:0 0 16px -5px rgba(59,130,246,.9)}
.rc-day .lbl{font-size:11px;line-height:1.2}
.rc-day.on .lbl{color:var(--brand-ink,#8CC2FF)}
.rc-samples{margin-top:8px;border-top:1px solid var(--line2,var(--line))}
/* CTL/ATL 双线只在宽屏出现：竖屏首屏不占高度，大屏负荷面板才有图可读 */
.rc-load-chart{display:none}
/* 活动行：图标块 + 标题/摘要 + 右侧负荷。
   原来是一行文字里塞「名称 · 距离 · 配速 · 负荷」，一列读下来每个字都在
   变宽变窄；现在三列固定，眼睛只用横着扫一次。 */
.rc-sample{display:grid;grid-template-columns:34px minmax(0,1fr) auto;
  align-items:center;column-gap:10px;min-height:44px;padding:6px 0;
  border-bottom:1px solid var(--line2,var(--line));
  text-decoration:none;color:inherit}
.rc-sample:last-child{border-bottom:0}
.rc-sample .ico{width:34px;height:34px;border-radius:var(--r-1,10px);
  display:flex;align-items:center;justify-content:center;
  background:var(--surface-2,#111B29);color:var(--brand-ink,#9CC6FF)}
.rc-sample .m{min-width:0}
.rc-sample .t{font-size:var(--fs-body,14px);font-weight:600;min-width:0;
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--ink,#E9F0F8)}
.rc-sample .d{font-size:var(--fs-micro,11px);color:var(--ink-3,#7A8DA4);margin-top:2px;
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.rc-sample .r{font-size:var(--fs-micro,11px);color:var(--ink-3,#7A8DA4);
  white-space:nowrap;font-variant-numeric:tabular-nums;text-align:right}
/* 活动底纹：样式在 ui.CSS 的 .rb（历史页活动行共用），这里只说位置。
   行高只有 44px，所以底纹走右侧独立的一条、文字让出同样宽度，
   不做「字压线上」。有「负荷 76」那列时让开它——右对齐的小字压线最糊。 */
.rc-sample{position:relative}
.rc-sample .rb{right:12px}
.rc-sample.with-load .rb{right:56px}
.rc-sample.has-tr .m,.rc-sample.has-mu .m{padding-right:96px}

/* 宽屏铺开完全交给 @media，不再有横屏按钮：倾斜手机时系统已有
   旋转入口，再来一个 App 按钮既重复又会触发额外的系统旋转提示。 */
.rc-foot-line{margin-top:2px;font-size:11px;color:var(--faint,#7689A2);
  text-align:center;letter-spacing:.2px}
/* 备案：法规要求「可见 + 能点进官方查询」，压在页脚最下面一行，不抢内容。 */
.rc-beian{margin-top:6px;font-size:11px;color:var(--faint,#7689A2);
  text-align:center;line-height:1.7;word-break:break-all}
.rc-beian a{color:inherit;text-decoration:none;
  display:inline-flex;align-items:center;min-height:40px;
  border-bottom:1px solid var(--line-strong,var(--line))}
.rc-beian span{margin:0 6px}
/* 「关于」里那三条带标签：左对齐、行距松一点，读起来像一份清单 */
.rc-beian.labeled{text-align:left;line-height:1.5}
.rc-beian.labeled div{display:flex;align-items:center;gap:8px;min-height:40px}
.rc-beian.labeled a{border-bottom:0;text-decoration:underline;text-underline-offset:3px;
  text-decoration-color:var(--line-strong,var(--line))}
.rc-beian.labeled span{color:var(--faint,#7689A2);min-width:56px}
@media(max-width:380px){
  .rc-hero{gap:10px}
  .rc-ring{flex-basis:96px;width:96px;height:96px}
  .rc-parts{gap:8px}
  .rc-part .n{font-size:var(--fs-micro,11px)}
  .rc-load .item{padding:0 8px}
}
/* 320 档：负荷第一列标签最长，给它多一点宽；周活动的大数和右侧说明
   并排会挤到换行，窄屏改为上下两行。 */
@media(max-width:360px){
  .rc-load{grid-template-columns:1.12fr .94fr .94fr}
  .rc-week-hd{display:block}
  .rc-week-hd .side{margin-top:2px}
}
"""

# 大屏栅格：只由 @media 触发生成一份。{p} 前缀占位符保留是为了以后要加
# 别的限定时不用重写整段规则，但目前有且只有一处展开。
_BIG = """
{p}.rc-page{max-width:none;padding:0 16px 0}
{p}.rc-page .page-head{padding:8px 0 8px;margin-bottom:6px}
{p}.rc-page .page-head h1{font-size:20px;margin:3px 0 0}
{p}.rc-page .page-head .meta{margin-top:6px}
/* 1280×800 要把页脚也收进一屏：这里只压页脚留白，不动面板高度 */
{p}.rc-page .foot{margin-top:8px;padding-top:6px}
{p}.rc-screen{display:grid;grid-template-columns:repeat(12,minmax(0,1fr));
  grid-template-areas:
    "h h h h l l l l b b b b"
    "w w w w w w w w p p p p";
  grid-template-rows:minmax(258px,1fr) minmax(312px,1fr);
  gap:12px;height:calc(100vh - 160px);min-height:560px}
{p}.rc-hero-panel{grid-area:h}
{p}.rc-area-h{grid-area:h}
{p}.rc-load{grid-area:l}
{p}.rc-area-l{grid-area:l}
{p}.rc-body-panel{grid-area:b}
{p}.rc-area-b{grid-area:b}
/* 横屏隐藏今日营养行：body 面板在固定栅格里，多一行会把行高撑破 */
{p}.rc-nutline{display:none}
{p}.rc-week-panel{grid-area:w}
{p}.rc-area-w{grid-area:w}
{p}.rc-plan-panel{grid-area:p}
{p}.rc-area-p{grid-area:p}
/* 面板内部可滚，页面本身不滚；1280×800 无页面滚动、无面板截断 */
{p}.rc-panel{overflow:auto}
/* 负荷带在竖屏是一条裸带，大屏里补上面板外壳；三个数仍并列，只是
   CTL 是这块的唯一主数，另两个降为 L2。 */
{p}.rc-load{width:100%;align-items:start;align-content:center;overflow:auto;
  border:1px solid var(--line);border-radius:var(--r-3,18px);
  padding:10px 12px;
  background:var(--surface,#0E1624);box-shadow:var(--e1)}
{p}.rc-load .item{padding:0 10px}
{p}.rc-load-chart{display:block;grid-column:1/-1;margin-top:12px}
{p}.rc-load-chart svg{display:block;width:100%;height:96px}
{p}.rc-load-chart .lg{display:flex;gap:14px;font-size:11px;
  color:var(--faint,#7689A2);margin-top:4px}
{p}.rc-load-chart .lg i{display:inline-block;width:10px;height:2px;
  margin-right:5px;vertical-align:middle;border-radius:2px}
{p}.rc-week .rc-days{height:80px}
"""

# 手机横屏专用紧凑栅格（0.6.11）。
# 触发条件是「横屏 + 宽 ≥640 + 高 ≤520」，且刻意放在宽屏规则之后：
# 915×412 这类同时命中两条的设备也走这套，不会被 560px 下限撑爆；
# 1280×800 的平板/桌面高度超过 520，仍走上面那份 12 栅格。
# 竖屏不受影响。目标是一屏不滚：压页头页脚、缩恢复环、去掉双线图与样本，
# 五块数据都留在同屏。字号底线仍是 11px，不靠缩小文字硬塞。
_LAND = """
@media (orientation:landscape) and (min-width:640px) and (max-height:520px){
.rc-page{max-width:none;padding:0 10px 4px}
.rc-page .page-head.rc-compact{padding:2px 0 3px;margin-bottom:2px}
.rc-page .page-head.rc-compact .brandline{display:none}
.rc-page .page-head.rc-compact h1{font-size:15px;margin:0}
.rc-page .page-head.rc-compact .meta{margin-top:2px}
.rc-page .foot{margin-top:3px;padding-top:2px;line-height:1.4}
.rc-screen{display:grid;grid-template-columns:repeat(12,minmax(0,1fr));
  grid-template-areas:
    "h h h h l l l l p p p p"
    "w w w w w w b b b b b b";
  grid-template-rows:minmax(0,1fr) minmax(0,1fr);
  gap:8px;min-height:0;height:calc(100vh - 92px);
  height:calc(100dvh - 92px)}
.rc-hero-panel{grid-area:h}
.rc-area-h{grid-area:h}
.rc-load{grid-area:l}
.rc-area-l{grid-area:l}
.rc-plan-panel{grid-area:p}
.rc-area-p{grid-area:p}
.rc-week-panel{grid-area:w}
.rc-area-w{grid-area:w}
.rc-body-panel{grid-area:b}
.rc-area-b{grid-area:b}
.rc-panel{padding:6px 9px;border-radius:var(--r-2,14px);overflow:hidden;
  display:flex;flex-direction:column}
.rc-panel-hd{margin:0 0 4px}
.rc-hero{gap:8px}
.rc-ring{flex:0 0 68px;width:68px;height:68px}
.rc-parts{gap:6px 8px;margin-top:6px;padding-top:6px}
.rc-part{gap:3px 4px}
.rc-part .n,.rc-part .v{font-size:var(--fs-micro,11px)}
.rc-advice{display:none}
/* 横屏一屏放不下标题：负荷带那行文字收掉，只留三个数 */
.rc-load-hd{display:none}
/* 负荷带在窄横屏里改竖排三行、每行的窗口标签跟在数值后面，避免
   三列各 ~55px 时标签换行把面板撑破。 */
.rc-load{min-height:0;padding:2px 8px;align-content:center;overflow:hidden;
  grid-template-columns:1fr;grid-template-rows:repeat(3,auto);gap:2px;
  border-radius:var(--r-2,14px);
  background:var(--surface-2,#111B29)}
.rc-load .item{display:flex;align-items:baseline;gap:8px;padding:2px 0;
  border-right:0;border-bottom:1px solid var(--line2,var(--line))}
.rc-load .item:nth-child(4),.rc-load .item:last-child{border-bottom:0}
.rc-load .k,.rc-load .w{white-space:nowrap}
.rc-load .w{margin-left:auto}
.rc-load .v{font-size:15px}
.rc-load-chart{display:none}
/* 身体 2×2 在矮横屏里会纵向溢出，改成一行四格；变化说明在 ~90px 宽的
   格子里必然折行，横屏先收起，数值与单位保持完整。 */
.rc-body{flex:1;min-height:0;align-content:center;gap:5px;
  grid-template-columns:repeat(4,minmax(0,1fr))}
.rc-cell{padding:3px 6px;border-radius:var(--r-1,10px)}
.rc-cell .v{font-size:14px;margin-top:0}
.rc-cell .sub,.rc-cell .spark{display:none}
.rc-week-hd .side{display:none}
.rc-week{flex:1;min-height:0;display:flex;flex-direction:column}
.rc-week .rc-days{flex:1;min-height:0;height:auto;gap:5px;margin-top:4px}
.rc-day{min-width:24px}
/* 0 值日给一根浅底短柱，别再留一个没有任何说明的孤立小点。 */
.rc-day.zero .dot{display:none}
.rc-day.zero .bar{min-height:4px;background:var(--brand-soft,rgba(96,165,250,.22))}
.rc-week-hd .big-num{font-size:20px}
.rc-samples{display:none}
.rc-plan{flex:1;min-height:0;gap:8px}
.rc-plan .when{flex:0 0 46px}
.rc-plan .when b{font-size:14px}
.rc-plan .t{font-size:14px}
.rc-plan .go{min-height:40px}
.rc-foot-line{display:none}
}
/* 老小屏横过来只有 264~320px 高：页头页脚收掉，栅格吃 calc(100dvh - 30px)。
   0.6.12 曾为了「五块全塞一屏」把面板标题、日期、指标名全砍掉，结果真机
   640×264 复核发现 100px 的面板里只填了 36~61px，下半截大片空白、语义也丢了。
   这一版反过来：标题/日期/指标名按 11px 底线全部恢复，面板改 flex column
   让内容自己撑满，柱子和身体格跟着面板长高，0 值日不再留一个孤点。 */
@media (orientation:landscape) and (min-width:640px) and (max-height:340px){
.rc-page{padding:0 8px 2px}
.rc-page .page-head.rc-compact{padding:0;margin-bottom:0}
.rc-page .page-head.rc-compact h1{font-size:12px}
.rc-page .page-head.rc-compact .meta{display:none}
.rc-page .foot{display:none}
.rc-screen{grid-template-rows:minmax(0,1fr) minmax(0,1fr);gap:5px;
  height:calc(100vh - 30px);height:calc(100dvh - 30px)}
/* 内容 flex:1 后自动吃满面板高度，不再上半截满、下半截空。 */
.rc-panel{padding:3px 7px;display:flex;flex-direction:column}
.rc-panel-hd{display:flex;margin:0 0 3px;line-height:1.1;flex:none}
.rc-panel-hd .rc-win{display:none}
.rc-ring{flex:0 0 52px;width:52px;height:52px}
.rc-hero{flex:1;min-height:0;gap:10px;align-items:center}
.rc-parts{grid-template-columns:repeat(3,minmax(0,1fr));gap:4px;
  margin-top:0;padding-top:4px;align-content:center}
.rc-advice{display:none}
.rc-load{gap:0;padding:2px 6px;align-content:center}
.rc-load .item{padding:0;border-bottom:0}
.rc-load .v{font-size:14px}
.rc-load .k,.rc-load .w{font-size:11px}
/* 身体回到 2×2：每格约 150px 宽，指标名完整不截断，两行正好填满面板。 */
.rc-body{flex:1;min-height:0;gap:4px;
  grid-template-columns:repeat(2,minmax(0,1fr));
  grid-template-rows:repeat(2,minmax(0,1fr))}
.rc-cell{padding:2px 6px;display:flex;flex-direction:column;justify-content:center}
.rc-cell .k{font-size:11px;white-space:normal;overflow:visible;
  text-overflow:clip;line-height:1.15}
.rc-cell .v{font-size:14px;margin-top:1px}
/* 周柱撑满面板：days flex:1 让柱子跟着长高；日期标签回来；0 值日给浅底柱，
   不再留下一个没有任何说明的孤立小点。 */
.rc-week{flex:1;min-height:0;display:flex;flex-direction:column}
.rc-week .rc-days{flex:1;min-height:0;height:auto;gap:4px;margin-top:2px}
.rc-day{min-width:24px;gap:2px}
.rc-day .lbl{display:block;font-size:11px;line-height:1.1}
.rc-day.zero .dot{display:none}
.rc-day.zero .bar{min-height:4px;background:var(--brand-soft,rgba(96,165,250,.22))}
.rc-week-hd .big-num{font-size:15px}
.rc-week-hd .side{display:none}
/* 计划只有一行内容，垂直居中比贴着顶部更自然。 */
.rc-plan-panel{justify-content:center}
.rc-plan{flex:1;min-height:0;gap:8px}
.rc-plan .go{min-height:32px}
}
"""

# 临近块（赛事提醒 / 延伸阅读）只在竖屏出现。
# 横屏与宽屏的 `.rc-screen` 都是**命名区域**栅格，这两块没有 grid-area，
# 会被自动排进隐式列；那一列按 min-content 定宽，于是挤成十几像素一条、
# 字一格一行。`!important` 不是偷懒：短横屏那份断点（max-height:340）末尾
# 还有一条 `.rc-panel{display:flex}`，不加重要级就会被它按顺序捞回来，
# 640×300 实测就是这样。
_VIS = """
@media (orientation:landscape){
  .rc-up-panel,.rc-rd-panel,.rc-fold-up,.rc-fold-rd,.rc-fold-ab{display:none!important}
}
@media (min-width:900px){
  .rc-up-panel,.rc-rd-panel,.rc-fold-up,.rc-fold-rd,.rc-fold-ab{display:none!important}
}
"""

# 自定义首页布局。宽屏/横屏的 `.rc-screen` 是**命名区域**栅格（h/l/b/w/p），
# 区域名是按默认顺序写死的：用户换序或关掉某块后，那块区域仍会留一个空洞。
# 所以只要不是默认布局，就统一退回列布局，DOM 顺序即显示顺序；同时解除
# 赛事提醒/延伸阅读在横屏与宽屏下的隐藏（它们本来就没有 grid-area）。
# 放在最后：和宽屏规则同特异度时按顺序覆盖；带 !important 的那两条也用
# 更高特异度压回去。
_CUSTOM = """
.rc-screen.rc-custom{display:flex;flex-direction:column;gap:10px;
  height:auto;min-height:0}
.rc-screen.rc-custom .rc-panel{overflow:visible}
.rc-screen.rc-custom .rc-up-panel,
.rc-screen.rc-custom .rc-rd-panel{display:block!important}
/* 宽屏的自定义首页：单列铺满 1280 时，hero 和 sparkline 会被拉成一条
   很长的空带。这里在 ≥900 切两列、≥1200 切三列；手机仍是单列，
   不改阅读顺序。 */
@media(min-width:900px){
  /* 宽屏用多列瀑布流，而不是等高栅格：板块高度差很大（历史概览 500px、
     小组/评分卡 130px），等高栅格会在短卡下面留一大片空白。多列按 DOM
     顺序向下流，和手机上的阅读顺序一致；hero 单独跨全宽。
     不用 CSS grid 的 span：默认宽屏的 grid-area 名字绕不开，多列更省心。 */
  .rc-screen.rc-custom{display:block;column-count:2;column-gap:12px;
    height:auto;min-height:0}
  .rc-screen.rc-custom > .rc-panel,
  .rc-screen.rc-custom > section,
  .rc-screen.rc-custom > a,
  .rc-screen.rc-custom > .rc-fold{break-inside:avoid;margin:0 0 12px}
  .rc-screen.rc-custom > .rc-hero-panel,
  .rc-screen.rc-custom > .rc-mod-hero{column-span:all}
  .rc-screen.rc-custom .rc-up-panel,
  .rc-screen.rc-custom .rc-rd-panel,
  .rc-screen.rc-custom .rc-fold-up,
  .rc-screen.rc-custom .rc-fold-rd,
  .rc-screen.rc-custom .rc-fold-ab{display:flex!important}
}
@media(min-width:1200px){
  .rc-screen.rc-custom{column-count:3}
}
/* 远程模块懒加载占位：一个会呼吸的骨架，别让首页出现一块死白 */
.rc-lazy .sk{height:74px;border-radius:14px;
  background:linear-gradient(90deg,var(--surface-2) 25%,var(--surface-3) 50%,var(--surface-2) 75%);
  background-size:200% 100%;animation:rc-sk 1.2s linear infinite}
@keyframes rc-sk{from{background-position:200% 0}to{background-position:-200% 0}}
/* 自定义模块内部的层级：区块小标比首页一级标题低一档 */
.rc-g-sub{font-size:11px;color:var(--faint);letter-spacing:.06em;
  margin:12px 0 2px}
.rc-hist-chart{margin-top:8px}
.rc-hist-chart svg{max-width:100%;height:auto}
/* AI 卡片：不引 aiui 那一套样式，只保留同样的信息层级 */
.rc-ai-h{display:block;font-size:16px;line-height:1.4;color:var(--ink);
  margin:2px 0 4px}
.rc-ai-f{font-size:12px;color:var(--ink2);margin:0}
.rc-ai-ul{list-style:none;margin:10px 0 0;padding:0;display:flex;
  flex-direction:column;gap:7px}
.rc-ai-ul li{display:flex;gap:8px;font-size:12px;line-height:1.55;
  color:var(--ink2)}
.rc-ai-ul i{font-style:normal;font-weight:600;flex:0 0 14px}
.rc-ai-ul i.yes{color:var(--ok)}
.rc-ai-ul i.no{color:var(--bad)}
.rc-ai-warn{margin-top:10px;padding:9px 11px;border-radius:14px;
  background:var(--warn-soft);color:var(--warn);font-size:12px;
  line-height:1.55}
.rc-ai-note{font-size:14px;line-height:1.7;color:var(--ink2);
  margin:2px 0 6px}
.rc-ai-meta{font-size:11px;color:var(--faint);margin-top:8px}
/* 首页饮食记录：快捷食物是一排可点的大胶囊；选中才出现确认条 */
.rc-meal-chips{display:flex;flex-wrap:wrap;gap:8px;margin-top:10px}
.rc-meal-chip{display:inline-flex;align-items:center;gap:6px;min-height:44px;
  padding:6px 12px;border:1px solid var(--line);border-radius:999px;
  background:var(--surface-2);color:var(--ink2);font-size:12px;
  line-height:1.2;cursor:pointer}
.rc-meal-chip i{font-style:normal;font-size:11px;color:var(--faint)}
.rc-meal-chip:active{background:var(--brand-soft);border-color:var(--line-brand)}
.rc-meal-chip.on{background:var(--brand-soft);border-color:var(--line-brand);
  color:var(--ink)}
.rc-meal-chip.on i{color:var(--brand-ink)}
.rc-meal-bar{display:none;align-items:center;gap:8px;margin-top:10px}
.rc-meal-bar.on{display:flex}
.rc-meal-bar span{flex:1;min-width:0;font-size:12px;color:var(--ink2)}
.rc-meal-items{font-size:12px;line-height:1.6;color:var(--muted);
  margin-top:9px}
.rc-meal-actions{display:flex;align-items:center;gap:8px;flex-wrap:wrap;
  margin-top:8px}
.rc-meal-note{font-size:11px;color:var(--faint);margin-top:5px;min-height:15px}
/* 小睡 / 体重这类「一步动作」的通用快捷行 */
.rc-quickrow{display:flex;align-items:center;gap:8px;margin-top:10px}
.rc-quickrow-k{font-size:12px;color:var(--muted);flex:0 0 auto}
.rc-quickmsg{flex:1;min-width:0;font-size:12px;color:var(--muted)}
#rc-rest-go{margin-top:10px}
.rc-quickbtns{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.rc-quickbtn{min-height:44px;padding:5px 10px;border:1px solid var(--line);
  border-radius:10px;background:var(--surface-2);color:var(--ink2);
  font-size:12px;line-height:1;cursor:pointer}
.rc-quickbtn:active{background:var(--brand-soft);border-color:var(--line-brand)}
.rc-quickbtn.ghost{color:var(--muted);border-style:dashed}
.rc-quickinput{flex:1;min-width:0;height:44px;padding:0 12px;
  border:1px solid var(--line);border-radius:10px;background:var(--surface-2);
  color:var(--ink);font-size:14px;font-variant-numeric:tabular-nums}
.rc-quickinput:focus{outline:2px solid var(--line-brand);outline-offset:1px}
.rc-quicknote{font-size:11px;line-height:1.5;color:var(--muted);margin-top:7px}
"""


# 首页卡片的缩略/展开。没有 JS 时按钮不显示、卡片也不裁切，内容全在。
_FOLD = """
.rc-fold{display:flex;flex-direction:column;min-width:0;position:relative}
.rc-fold-clip{position:relative;min-width:0}
.rc-foldbtn{display:none}
.rc-js .rc-foldbtn{display:flex;align-items:center;justify-content:center;
  position:absolute;right:4px;bottom:0;width:40px;height:40px;padding:0;
  border:0;border-radius:10px;background:transparent;color:var(--ink-3);
  font-size:0;line-height:0;cursor:pointer;z-index:3}
.rc-js .rc-foldbtn:active{background:var(--brand-soft);color:var(--brand-ink)}
.rc-foldchev{width:8px;height:8px;border-right:1.5px solid currentColor;
  border-bottom:1.5px solid currentColor;transform:rotate(45deg) translateY(-1px);
  transition:transform .15s}
.rc-fold.rc-open .rc-foldchev{transform:rotate(-135deg) translateY(-1px)}
.rc-js .rc-fold-clip > .rc-panel,
.rc-js .rc-fold-clip > .rc-load,
.rc-js .rc-fold-clip > a{padding-bottom:34px}
/* 缩略态不再按固定高度裁切：直接收起解释、图表和列表，
   留下标题、关键数字和操作。卡片自然收在完整内容边界上，不会露出半行字。 */
.rc-js .rc-fold.rc-collapsed .rc-fold-clip{max-height:none;overflow:visible;
  border-radius:14px}
.rc-js .rc-fold.rc-collapsed .rc-fold-clip::after{content:none;display:none}
.rc-js .rc-fold.rc-collapsed[data-key=hero] .rc-parts,
.rc-js .rc-fold.rc-collapsed[data-key=hero] .rc-advice,
.rc-js .rc-fold.rc-collapsed[data-key=hero] .fold,
.rc-js .rc-fold.rc-collapsed[data-key=load] .rc-load-chart,
.rc-js .rc-fold.rc-collapsed[data-key=body] .rc-nutline,
.rc-js .rc-fold.rc-collapsed[data-key=week] .rc-samples,
.rc-js .rc-fold.rc-collapsed[data-key=hist_overview] .rc-hist-chart,
.rc-js .rc-fold.rc-collapsed[data-key=hist_overview] .pager,
.rc-js .rc-fold.rc-collapsed[data-key=hist_recent] .rc-recent > .row:nth-child(n+4),
.rc-js .rc-fold.rc-collapsed[data-key=hist_recent] .pager,
.rc-js .rc-fold.rc-collapsed[data-key=meal] .rc-meal-items,
.rc-js .rc-fold.rc-collapsed[data-key=meal] .rc-meal-note,
.rc-js .rc-fold.rc-collapsed[data-key=nap] .pager,
.rc-js .rc-fold.rc-collapsed[data-key=weight] .pager,
.rc-js .rc-fold.rc-collapsed[data-key=group] .rc-g-sub + .flat ~ *,
.rc-js .rc-fold.rc-collapsed[data-key=ai_today] .rc-ai-ul,
.rc-js .rc-fold.rc-collapsed[data-key=ai_today] .fold,
.rc-js .rc-fold.rc-collapsed[data-key=ai_today] .pager,
.rc-js .rc-fold.rc-collapsed[data-key=ai_coach] .pager{display:none}
@media(min-width:900px){
  .rc-js .rc-screen.rc-has-fold{grid-template-rows:auto;height:auto;
    min-height:0;align-items:start}
  /* 自动行高后内容自己撑开，不要再让卡片内部滚动：
     以前固定行高时留下的 overflow:auto 会变成一条多余滚动条/竖线。 */
  .rc-js .rc-screen.rc-has-fold .rc-panel,
  .rc-js .rc-screen.rc-has-fold .rc-load{overflow:visible}
  /* 宽屏缩略态把身体数据的小趋势线收起来：四个数值和基线说明仍在，
     卡高和负荷卡接近，避免一行里被最高卡撑出大块空白。展开后趋势线回来。 */
  .rc-js .rc-fold.rc-collapsed[data-key=body] .rc-cell .spark{display:none}
}
"""

_ABHOME = """
/* ---- 首页「能力评估」模块 ---- */
.rc-ab{display:flex;align-items:center;gap:8px;min-width:0}
.rc-ab-l{flex:1 1 auto;min-width:0}
.rc-ab-score{display:flex;align-items:baseline;gap:5px;flex-wrap:wrap}
.rc-ab-score b{font-size:32px;font-weight:600;line-height:1;letter-spacing:-1px;
  font-variant-numeric:tabular-nums;color:var(--ink)}
.rc-ab-score small{font-size:11px;color:var(--ink-3)}
.rc-ab-lvl{font-size:11px;font-weight:600;padding:3px 8px;border-radius:999px;
  border:1px solid var(--line);color:var(--ink-2);white-space:nowrap}
.rc-ab-lvl.l4,.rc-ab-lvl.l5{color:var(--ok);border-color:var(--ok)}
.rc-ab-lvl.l3{color:var(--brand-ink);border-color:var(--line-brand);background:var(--brand-soft)}
.rc-ab-lvl.l2{color:var(--warn);border-color:var(--warn)}
.rc-ab-lvl.l1{color:var(--bad);border-color:var(--bad)}
.rc-ab-tags{font-size:12px;color:var(--ink-2);margin-top:7px;line-height:1.55}
.rc-ab-tags b{color:var(--ink);font-weight:600}
.rc-ab-advice{font-size:12px;color:var(--ink-2);line-height:1.6;margin-top:5px}
.rc-ab-advice b{color:var(--brand-ink);font-weight:600}
.rc-ab-meta{font-size:11px;color:var(--ink-3);line-height:1.5;margin-top:5px}
.rc-ab .pager{margin-top:9px;display:flex;gap:8px;flex-wrap:wrap}
.rc-ab-r{flex:0 0 168px;max-width:48%;min-width:0}
.rc-ab-r svg{display:block;width:100%;height:auto;overflow:visible}
@media(max-width:360px){.rc-ab-r{flex-basis:150px}}
.rc-js .rc-fold.rc-collapsed[data-key=ability] .rc-ab-advice,
.rc-js .rc-fold.rc-collapsed[data-key=ability] .rc-ab-tags{display:none}
"""

SCREEN_CSS = (
    _BASE
    + "@media(min-width:900px){" + _BIG.replace("{p}", "") + "}\n"
    + _LAND
    + _VIS
    + _CUSTOM
    + _FOLD
    + _ABHOME
)

RING_R = 45
RING_C = 2 * math.pi * RING_R


def ring_svg(score, *, alert: bool = False) -> str:
    """恢复度环 108×108（r45 / 描边 9），渐变只在环上。

    `alert` 只在分数 <50 或 >90 时为 True：常态下辉光不亮，异常时才亮，
    辉光才有意义（文档第三节的刻意取舍）。SVG id 固定，保证同输入输出
    逐字节一致，出图/缓存/回归都不会因为随机 id 抖动。
    """
    try:
        pct = max(0.0, min(100.0, float(score)))
    except (TypeError, ValueError):
        pct = 0.0
    dash = RING_C * pct / 100.0
    txt = "—" if score is None else str(int(pct))
    cls = "rc-ring alert" if alert else "rc-ring"
    return (
        f'<svg class="{cls}" viewBox="0 0 108 108" width="108" height="108" '
        'xmlns="http://www.w3.org/2000/svg" role="img" '
        f'aria-label="恢复度 {txt} 分">'
        '<defs><linearGradient id="rc-ring" x1="0" y1="0" x2="1" y2="1">'
        '<stop offset="0" stop-color="var(--cyan)"/>'
        '<stop offset="1" stop-color="var(--brand)"/></linearGradient></defs>'
        '<circle cx="54" cy="54" r="45" fill="none" '
        'stroke="var(--line-strong,rgba(96,165,250,.14))" stroke-width="9"/>'
        f'<circle cx="54" cy="54" r="45" fill="none" stroke="url(#rc-ring)" '
        f'stroke-width="9" stroke-linecap="round" '
        f'stroke-dasharray="{dash:.2f} {RING_C:.2f}" '
        'transform="rotate(-90 54 54)"/>'
        f'<text x="54" y="59" text-anchor="middle" font-size="26" '
        f'font-weight="600" fill="var(--ink,#EDF3FA)">{txt}</text>'
        '<text x="54" y="75" text-anchor="middle" font-size="11" '
        'fill="var(--ink-3,#8296AE)">恢复度</text></svg>')


def part_rows(parts: list[dict], n: int = 3) -> str:
    """恢复度分解条：只要前 3 条，卡底那条「总进度」已删除。

    原来 2×2 四个分项 + 一条总进度，是同一个信息说两遍；现在环本身就是
    总进度，剩下三条只解释「这个分是怎么来的」。
    """
    out = []
    for p in (parts or [])[:n]:
        v = p.get("score")
        pct = max(0, min(100, int(v or 0)))
        out.append(
            '<div class="rc-part">'
            f'<span class="n">{_e(str(p.get("name") or ""))}</span>'
            f'<span class="b"><i style="width:{pct}%"></i></span>'
            f'<span class="v">{_e(str(v if v is not None else "—"))}</span>'
            '</div>')
    return "".join(out) or '<div class="rc-advice">还没有恢复度分解数据</div>'


def body_cell(label: str, value, unit: str, sub: str, spark: str) -> str:
    """身体面板一格：数值 17px + 变化 + 22px sparkline，说明不截断。"""
    if value in (None, "", "—"):
        v = '<div class="v">—</div>'
    else:
        u = f'<small>{_e(unit)}</small>' if unit else ""
        v = f'<div class="v">{_e(str(value))}{u}</div>'
    return (f'<div class="rc-cell"><div class="k">{_e(label)}</div>{v}'
            f'<div class="sub">{_e(sub)}</div>{spark}</div>')


def load_chart(ctl, atl, *, w: int = 360, h: int = 96) -> str:
    """大屏负荷面板的 CTL / ATL 双线，内联 SVG、无图表库、零请求。

    `path` 由 Python 拼字符串；两条线共用同一量程，才看得出「疲劳追上
    体能」的关系。窗口标签写进图例，不靠图本身猜。
    """
    a = [float(v) for v in (ctl or []) if isinstance(v, (int, float))]
    b = [float(v) for v in (atl or []) if isinstance(v, (int, float))]
    if len(a) < 3 and len(b) < 3:
        return '<div class="rc-win">训练记录不足，暂无法绘制负荷曲线</div>'
    vals = a + b
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or 1.0

    def poly(seq: list[float]) -> str:
        n = max(len(seq) - 1, 1)
        return " ".join(
            f"{4 + (w - 8) * i / n:.1f},"
            f"{h - 6 - (h - 14) * (v - lo) / span:.1f}"
            for i, v in enumerate(seq))

    return (
        f'<svg viewBox="0 0 {w} {h}" preserveAspectRatio="none" '
        'xmlns="http://www.w3.org/2000/svg" role="img" '
        'aria-label="CTL 与 ATL 负荷曲线">'
        f'<line x1="0" y1="{h - 6}" x2="{w}" y2="{h - 6}" '
        'stroke="var(--line,rgba(96,165,250,.16))" stroke-width="1"/>'
        f'<polyline points="{poly(a)}" fill="none" stroke="var(--brand)" '
        'stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>'
        f'<polyline points="{poly(b)}" fill="none" stroke="var(--cyan)" '
        'stroke-width="2" stroke-linejoin="round" stroke-linecap="round" '
        'opacity=".75"/>'
        '</svg><div class="lg">'
        '<span><i style="background:var(--brand,#5EA0FF)"></i>长期体能（42 天）</span>'
        '<span><i style="background:var(--brand-ink,#8CC2FF)"></i>近期疲劳（7 天）</span>'
        '</div>')


def week_bars(pairs: list[tuple[str, float]], hot: str,
              *, href: str = "/view?date={d}&from=today") -> str:
    """最近 7 天：每天一柱、当天高亮、点击进当天详情。

    柱宽 ≥32px、柱间 7px（CSS 里 `min-width:32px` / `gap:7px`），整根柱
    都是 ≥44px 的可点区域。零值只画一个基线点 —— 没跑的日子和跑了 0.4km
    的日子绝不能长得一样（沿用 `history._month_bars` 的修法）。
    """
    vals = [float(v or 0) for _d, v in (pairs or [])]
    top = max(vals) or 1.0
    out = []
    for d, v in (pairs or []):
        km = float(v or 0)
        zero = km <= 0
        h = 0 if zero else 6 + 88 * (km / top)
        cls = "rc-day zero" if zero else "rc-day"
        if str(d) == str(hot):
            cls += " on"
        link = _e(href.format(d=_e(str(d), quote=True)), quote=True)
        dot = '<span class="dot"></span>' if zero else ""
        lbl = str(d)[5:] or str(d)
        out.append(
            f'<a class="{cls}" href="{link}" data-nopush '
            f'aria-label="{_e(str(d))} {km:.1f} 公里">'
            f'{dot}<span class="bar" style="height:{h:.0f}px"></span>'
            f'<span class="lbl">{_e(lbl)}</span></a>')
    return "".join(out)


# ---------------------------------------------------------------- 焦点布局（S1）
# 首页焦点模式的页面级样式：只做三件事——三槽纵向排布、次卡两列、底部余量行。
# 与 classic 首页的 rc-* 组件共用（Focus 里直接复用 rc-hero-panel 等），
# 所以这里只补槽位容器与「为什么先看这块」那一行，不复制任何卡片样式。
# 宽屏 ≥900：12 栅格，Focus 占 7 列、两个次卡各占 5 列堆叠（板式固定，不自由拼贴）。
# ---------------------------------------------------------------- 焦点布局（S1）
# 首页焦点模式的页面级样式。**不新造卡片/按钮皮肤**，全部按 docs/设计语言.md
# 与 design.py 的 token 说话，免得这块「像另一个产品」：
#   * 一级 hero：复用 .rc-panel/.rc-hero-panel（--e2，一屏唯一发光点）
#   * 二级次卡：--surface + 1px --line + --r-2 小卡（12 内边距）
#   * 三级「还可以看看」：不是 5 张卡，是一张无框行表（44 高、发丝线分隔、
#     标签 12/600 --ink-3、值 14/600 --ink），右侧 › 用 --ink-3 不用品牌蓝
#   * 按钮：主按钮沿用 .btn 语义（44 高 / --r-1 / 14/600 / 品牌实色），次按钮
#     直接用 .btn.ghost.sm；不再自造「满宽蓝条 + 右侧小字」
#   * 字号只用 8 档、圆角只用 4 档（selftest 的 §7 白名单也扫这块 CSS）
#   * ≥900px：12 栅格 —— Focus 占 7 列、次卡 5 列；「还可以看看」两列铺满 12 列
# ---------------------------------------------------------------- 缩略图（次卡右上角）
# 三类小图供焦点首页的次卡用：54×22 的线 / 柱，和 22 的小环；都不写坐标轴与文字，
# 只做「形状」，数值仍由卡片正文给。依据 docs/设计语言.md §4.14：
# 一条序列用 --brand；面积同色 14% 且只给第一条；零值画基线不画 0 高柱（§4.9）。
def mini_spark(vals, *, w: int = 54, h: int = 22) -> str:
    """缩略趋势线。`vals` 是数值或 None 的列表；None 保留 x 位置（缺测不挤掉）。"""
    pts = [(i, float(v)) for i, v in enumerate(vals or [])
           if isinstance(v, (int, float))]
    if len(pts) < 2:
        return ""
    lo = min(v for _, v in pts)
    hi = max(v for _, v in pts)
    span = (hi - lo) or 1.0
    n = max(len(vals) - 1, 1)
    pad = 2.0

    def x(i: int) -> float:
        return pad + (w - 2 * pad) * i / n

    def y(v: float) -> float:
        return h - pad - (h - 2 * pad) * (v - lo) / span

    line = " ".join(f"{x(i):.1f},{y(v):.1f}" for i, v in pts)
    area = (f"{x(pts[0][0]):.1f},{h - pad:.1f} " + line
            + f" {x(pts[-1][0]):.1f},{h - pad:.1f}")
    return (f'<svg class="mini-spark" viewBox="0 0 {w} {h}" width="{w}" height="{h}" '
            'aria-hidden="true">'
            f'<polygon points="{area}" fill="var(--brand,#2563EB)" fill-opacity=".14"/>'
            f'<polyline points="{line}" fill="none" stroke="var(--brand,#2563EB)" '
            'stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>')


def mini_bars(vals, *, hot: int = -1, max_val: float | None = None,
              w: int = 54, h: int = 22) -> str:
    """缩略柱：周柱（近 7 天）与六维分。高亮项实色，其余 45%（§4.9 同色系）。"""
    nums = []
    for v in (vals or []):
        try:
            nums.append(float(v or 0))
        except (TypeError, ValueError):
            nums.append(0.0)
    if not nums:
        return ""
    top = float(max_val) if max_val else (max(nums) or 1.0)
    top = top or 1.0
    n = len(nums)
    gap = 3.0
    bw = max(2.0, (w - gap * (n - 1)) / n)
    base = h - 1.0
    out = []
    for i, v in enumerate(nums):
        bx = i * (bw + gap)
        hh = max(0.0, min(1.0, v / top)) * (h - 4.0)
        if hh < 1.0:
            out.append(
                f'<line x1="{bx:.1f}" y1="{base:.1f}" x2="{bx + bw:.1f}" y2="{base:.1f}" '
                'stroke="var(--line-strong,rgba(255,255,255,.15))" stroke-width="1.5" '
                'stroke-dasharray="2 2"/>')
            continue
        op = "1" if i == hot else ".45"
        out.append(
            f'<rect x="{bx:.1f}" y="{base - hh:.1f}" width="{bw:.1f}" height="{hh:.1f}" '
            f'rx="1" fill="var(--brand,#2563EB)" fill-opacity="{op}"/>')
    return (f'<svg class="mini-bars" viewBox="0 0 {w} {h}" width="{w}" height="{h}" '
            'aria-hidden="true">' + "".join(out) + "</svg>")


def mini_ring(score, *, size: int = 22) -> str:
    """缩略环：只有弧，不放数字；0–100 的值（恢复度 / 达成率）。"""
    try:
        pct = max(0.0, min(100.0, float(score)))
    except (TypeError, ValueError):
        return ""
    half = size / 2.0
    r = half - 2.0
    c = 2 * math.pi * r
    dash = c * pct / 100.0
    return (f'<svg class="mini-ring" viewBox="0 0 {size} {size}" width="{size}" '
            f'height="{size}" aria-hidden="true">'
            f'<circle cx="{half}" cy="{half}" r="{r:.2f}" fill="none" '
            'stroke="var(--line-strong,rgba(255,255,255,.15))" stroke-width="3"/>'
            f'<circle cx="{half}" cy="{half}" r="{r:.2f}" fill="none" '
            'stroke="var(--brand,#2563EB)" stroke-width="3" stroke-linecap="round" '
            f'stroke-dasharray="{dash:.2f} {c:.2f}" '
            f'transform="rotate(-90 {half} {half})"/></svg>')


FOCUS_CSS = """
.fh-root{display:flex;flex-direction:column;gap:var(--sp-3,12px)}
.fh-focus{display:flex;flex-direction:column;gap:0;min-width:0}
.fh-focus>.rc-panel{margin:0}
.fh-why{display:block;padding:var(--sp-2,8px) 2px 0;
  font-size:var(--fs-cap,12px);line-height:1.65;color:var(--ink-3,#8296AE)}
/* 操作是说明句子的一部分：接在文字后随段落换行（不右对齐、不单独占一行）。
   负的上下外边距让 40px 命中区不把行高撑开——看到的仍是普通文字行。 */
.fh-why .fh-acts,.fh-fb-acts{display:inline}
.fh-why .fh-acts form,.fh-fb-acts form{display:inline;margin:0}
.fh-tact{display:inline-flex;align-items:center;min-height:40px;
  margin:-12px 0;padding:0 2px;border:0;background:none;
  font-size:12px;font-weight:500;font-family:inherit;line-height:1.65;
  color:var(--ink-2,#A9BACE);cursor:pointer;
  text-decoration:underline;text-underline-offset:2px;
  text-decoration-color:rgba(130,150,174,.42);
  transition:color .14s,text-decoration-color .14s}
.fh-tact:active{color:var(--brand-ink,#9CC6FF)}
.fh-tact.fb-on{color:var(--brand-ink,#9CC6FF);font-weight:600;
  text-decoration-color:var(--brand,#2563EB)}
/* 结论反馈行：同一档三级文字，与上方说明行连成一段 */
.fh-fb{display:block;padding:2px 2px 0;
  font-size:var(--fs-cap,12px);line-height:1.65;color:var(--ink-3,#8296AE)}
.fh-fb-t{font-size:var(--fs-cap,12px);line-height:1.65;
  color:var(--ink-3,#8296AE)}
.fh-secs{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));
  gap:var(--sp-3,12px)}
.fh-sec{display:flex;flex-direction:column;gap:var(--sp-1,4px);min-width:0;
  background:var(--surface,#0E1624);
  border:1px solid var(--line,rgba(255,255,255,.075));
  border-radius:var(--r-2,14px);padding:var(--sp-3,12px);
  text-decoration:none;color:inherit;
  transition:background-color .16s,border-color .16s,transform .14s}
.fh-sec:active{border-color:var(--line-brand,rgba(77,163,255,.34));transform:scale(.99)}
.fh-sec-hd{display:flex;align-items:center;justify-content:space-between;
  gap:var(--sp-2,8px);min-height:22px}
.fh-sec .lab{font-size:var(--fs-cap,12px);line-height:1.65;min-width:0;
  color:var(--ink-3,#8296AE);overflow:hidden;text-overflow:ellipsis;
  white-space:nowrap}
/* 次卡右上角缩略图（22 高，宽 54）：有数据就画迷你图，没数据就是线性图标 */
.fh-viz{flex:0 0 auto;display:inline-flex;align-items:center;
  justify-content:flex-end;width:54px;height:22px;color:var(--ink-3,#8296AE)}
.fh-viz svg{display:block}
.fh-sec .big{font-size:var(--fs-title,16px);font-weight:600;line-height:1.4;
  color:var(--ink,#EDF3FA);font-variant-numeric:tabular-nums;
  overflow-wrap:anywhere}
.fh-sec .hint{flex:1;min-width:0;font-size:var(--fs-cap,12px);line-height:1.65;
  color:var(--ink-2,#AFC0D6);overflow-wrap:anywhere}
/* 底行：「看点」在左、「查看 ›」贴右，同一基线——不再各占一行在右下留死白 */
.fh-sec-ft{display:flex;align-items:baseline;justify-content:space-between;
  gap:var(--sp-2,8px);margin-top:auto;padding-top:var(--sp-1,4px)}
.fh-sec .go{flex:0 0 auto;font-size:var(--fs-cap,12px);line-height:1.65;
  color:var(--brand-ink,#9CC6FF);white-space:nowrap}
/* 三级：「还可以看看」行表 */
.fh-more{display:flex;flex-direction:column;min-width:0}
.fh-more-hd{font-size:var(--fs-cap,12px);font-weight:600;line-height:1.65;
  color:var(--ink-3,#8296AE);padding:var(--sp-1,4px) 2px var(--sp-2,8px)}
.fh-more-list{display:flex;flex-direction:column;
  border-top:1px solid var(--line,rgba(255,255,255,.075))}
.fh-row{display:flex;align-items:center;gap:var(--sp-2,8px);min-height:44px;
  padding:var(--sp-2,8px) 2px;text-decoration:none;color:inherit;
  border-bottom:1px solid var(--line,rgba(255,255,255,.075));
  transition:background-color .16s}
.fh-row:active{background:var(--surface-2,#111B29)}
/* 行首 18px 线性图标（§4.12）；三级区用 --ink-3，不抢 Focus 的主视觉 */
.fh-row .r-ic{flex:0 0 18px;display:inline-flex;align-items:center;
  justify-content:center;color:var(--ink-3,#8296AE)}
.fh-row .r-ic svg{display:block}
.fh-row .r-lab{flex:0 0 56px;font-size:var(--fs-cap,12px);font-weight:600;
  line-height:1.65;color:var(--ink-3,#8296AE);white-space:nowrap}
.fh-row .r-main{flex:1;min-width:0;display:flex;flex-wrap:wrap;
  align-items:baseline;gap:0 var(--sp-2,8px)}
.fh-row b{font-size:var(--fs-body,14px);font-weight:600;line-height:1.6;
  color:var(--ink,#EDF3FA);font-variant-numeric:tabular-nums}
.fh-row em{font-style:normal;font-size:var(--fs-cap,12px);line-height:1.65;
  color:var(--ink-3,#8296AE);overflow-wrap:anywhere}
.fh-row .r-go{flex:0 0 auto;font-size:var(--fs-cap,12px);line-height:1;
  color:var(--ink-3,#8296AE)}
.fh-deck{border-top:1px solid var(--line,rgba(255,255,255,.075));
  border-bottom:1px solid var(--line,rgba(255,255,255,.075));
  font-size:var(--fs-cap,12px);line-height:1.65;color:var(--ink-2,#AFC0D6)}
.fh-deck>summary{cursor:pointer;list-style:none;display:flex;align-items:center;
  justify-content:space-between;gap:var(--sp-2,8px);min-height:44px;padding:0 2px;
  color:var(--ink-3,#8296AE)}
.fh-deck>summary::-webkit-details-marker{display:none}
.fh-deck .fh-deck-n{flex:0 0 auto}
.fh-deck .fh-links{display:flex;flex-wrap:wrap;gap:0 var(--sp-4,16px);
  padding:0 2px}
.fh-deck .fh-links a{font-size:var(--fs-cap,12px);color:var(--ink-2,#AFC0D6);
  text-decoration:none;min-height:44px;display:inline-flex;align-items:center}
/* Focus 大卡（非 hero 的四种主题，仍是一张普通面板 + 一个主按钮） */
.fh-focus .rc-panel{padding:var(--sp-4,16px)}
.fh-focus .rc-focus-big{font-size:var(--fs-h2,20px);font-weight:600;line-height:1.3;
  letter-spacing:-.4px;margin:var(--sp-1,4px) 0;color:var(--ink,#EDF3FA);
  font-variant-numeric:tabular-nums}
.fh-focus .rc-focus-sub{margin:0 0 var(--sp-3,12px);font-size:var(--fs-body,14px);
  line-height:1.6;color:var(--ink-2,#AFC0D6)}
/* 三格数据：一张卡、格间 1px 发丝线（§4.4 strip），不是三张卡里套卡 */
.fh-stat{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));
  margin:var(--sp-3,12px) 0;background:var(--surface-2,#141F32);
  border:1px solid var(--line,rgba(255,255,255,.075));
  border-radius:var(--r-2,14px)}
.fh-stat>div{padding:var(--sp-3,12px);min-width:0}
.fh-stat>div+div{border-left:1px solid var(--line,rgba(255,255,255,.075))}
.fh-stat .k{font-size:var(--fs-micro,11px);line-height:1.6;
  color:var(--ink-3,#8296AE);white-space:nowrap}
.fh-stat .v{font-size:var(--fs-h2,20px);font-weight:600;line-height:1.3;
  margin-top:2px;color:var(--ink,#EDF3FA);font-variant-numeric:tabular-nums;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
/* 单位比数字小两档（§4.4）：否则 20px 的「109.3 km」在 390 三格里会折行 */
.fh-stat .v small{font-size:var(--fs-cap,12px);font-weight:400;
  color:var(--ink-3,#8296AE);margin-left:4px}
/* 主动作：一个真按钮（.btn 的语义：44 高 / --r-1 / 14 / 600 / 品牌实色） */
.fh-actions{display:flex;align-items:center;gap:var(--sp-3,12px);flex-wrap:wrap;
  margin-top:var(--sp-3,12px)}
.fh-cta{display:inline-flex;align-items:center;justify-content:center;
  min-height:44px;padding:0 18px;border-radius:var(--r-1,10px);
  background:var(--brand,#2563EB);color:var(--ink-inv,#F4F8FF);
  font-size:var(--fs-body,14px);font-weight:600;text-decoration:none;
  box-shadow:0 1px 0 rgba(255,255,255,.18) inset}
.fh-cta:active{opacity:.85}
.fh-cta-note{font-size:var(--fs-cap,12px);line-height:1.65;
  color:var(--ink-3,#8296AE)}
/* 首周三件事（引导设计 §3.3）：行内三张 44px 提示条，做完一件消失一件 */
.fw{display:flex;flex-direction:column;
  background:var(--surface,#0E1624);
  border:1px solid var(--line,rgba(255,255,255,.075));
  border-radius:var(--r-2,14px);overflow:hidden}
.fw-hd{padding:var(--sp-2,8px) var(--sp-3,12px);
  font-size:var(--fs-cap,12px);line-height:1.65;color:var(--ink-3,#8296AE)}
.fw-row{display:flex;align-items:center;gap:var(--sp-2,8px);
  min-height:44px;padding:0 var(--sp-3,12px);
  border-top:1px solid var(--line,rgba(255,255,255,.075));
  text-decoration:none;color:inherit}
.fw-n{flex:0 0 auto;width:18px;height:18px;border-radius:50%;
  display:inline-flex;align-items:center;justify-content:center;
  font-size:var(--fs-cap,12px);font-weight:600;color:var(--ink-3,#8296AE);
  border:1px solid var(--line-strong,rgba(255,255,255,.14))}
.fw-t{flex:0 0 auto;font-size:var(--fs-body,14px);font-weight:600;
  color:var(--ink,#EDF3FA)}
.fw-h{flex:1;min-width:0;font-size:var(--fs-cap,12px);color:var(--ink-3,#8296AE);
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.fw-go{flex:0 0 auto;color:var(--ink-3,#8296AE)}
/* 触发式主动洞察（P2 #13）：条件命中才画；每条带「为什么」与「以后别提醒」 */
.ins{display:flex;flex-direction:column;background:var(--surface,#0E1624);
  border:1px solid var(--line,rgba(255,255,255,.075));
  border-radius:var(--r-2,14px);overflow:hidden}
.ins-hd{padding:var(--sp-2,8px) var(--sp-3,12px);font-size:var(--fs-cap,12px);
  line-height:1.65;color:var(--ink-3,#8296AE)}
.ins-row{display:flex;align-items:flex-start;gap:var(--sp-2,8px);
  padding:var(--sp-2,8px) var(--sp-3,12px);
  border-top:1px solid var(--line,rgba(255,255,255,.075))}
.ins-dot{flex:0 0 auto;width:8px;height:8px;border-radius:50%;margin-top:6px;
  background:var(--brand,#2563EB)}
.ins-dot.warn{background:var(--warn,#D89A3C)}
.ins-main{flex:1;min-width:0;display:flex;flex-direction:column;gap:2px}
.ins-t{font-size:var(--fs-body,14px);font-weight:600;line-height:1.45;
  color:var(--ink,#EDF3FA)}
.ins-why{font-size:var(--fs-cap,12px);line-height:1.6;color:var(--ink-3,#8296AE)}
.ins-row form{flex:0 0 auto;margin:0}
@media(min-width:900px){
  .fh-root{display:grid;grid-template-columns:repeat(12,minmax(0,1fr));
    gap:var(--sp-3,12px);align-items:start}
  .fh-focus{grid-column:span 7}
  .fh-secs{grid-column:span 5;grid-template-columns:1fr;align-content:start}
  .fh-more{grid-column:span 12}
  .fh-more-list{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));
    column-gap:var(--sp-6,24px)}
  .fh-deck{grid-column:span 12}
  .fw{grid-column:span 12}
  .ins{grid-column:span 12}
}
"""

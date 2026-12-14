# -*- coding: utf-8 -*-
"""战术终端（arknights）皮肤的结构层。

`theme.py::_ARKNIGHTS_UI` 只做了「换色 + 切角 + 圆角清零」，页面骨架还是原来
那套（浅色 kicker + 大标题 + 竖线小标题 + 白底数字）。设计稿要的是另一套骨架：

    深墨顶带（含 4px 青线与右侧亮青刻度）→ 卡头「■ 全大写英文」→ 大数字
    → 卡内深墨数据带（右下被切角斜切）

所以这里放三样东西：
1. `band()`  —— 页头改成深墨顶带（服务端出，不用等 JS，避免首屏闪）
2. `CSS`     —— 顶带、卡头、数据带、图表块面化、开关、选中态
3. `JS`      —— 卡头中文→英文标签、区块编号（01/02…）、把负荷三列包成数据带

为什么卡头用 JS 换英文：`.rc-eyebrow` 的文字是 todayapi 给的中文口径
（"训练负荷"），在模板里换英文等于把文案搬进模板层；JS 只做展示层替换，
口径仍然唯一来源。JS 挂了也只是回落到中文，不会白屏。
"""
from __future__ import annotations

import datetime as _dt

# 卡头中文 → 英文标签（全大写 + 宽字距，是设计稿里“终端读数”的语气）。
# 没收录的保持中文，不要机翻：机翻出来的词比中文更糟。
LABELS = {
    "训练负荷": "TRAINING LOAD",
    "身体数据": "BODY DATA",
    "最近活动": "RECENT",
    "今日建议": "TODAY",
    "赛事提醒": "RACES",
    "延伸阅读": "READING",
    "最近训练": "RECENT TRAINING",
    "计划 · 下一次": "NEXT",
    "今日": "TODAY",
    "本周": "THIS WEEK",
    "概览": "OVERVIEW",
    "设置": "SETTINGS",
    "常用": "TOOLS",
    "数据与备份": "BACKUP",
    "本地数据": "LOCAL",
    "关于": "ABOUT",
    "训练小组": "SQUAD",
    "跑完提醒": "ALERTS",
}

CSS = """
/* ================= 深墨顶带 ================= */
/* 设计稿：132px（1080 画布）的深墨带，底部一道青线，右上 112px 亮青刻度段。
   手机上按 3 倍折算：46px 高、1.5px 青线、38px 刻度段。 */
.ak-head{padding:0!important;margin:0 -16px;border-bottom:0!important;position:relative}
.ak-band{position:relative;display:flex;align-items:center;justify-content:space-between;
  gap:10px;height:46px;padding:0 16px;background:#121A20}
.ak-band::after{content:"";position:absolute;left:0;right:0;bottom:0;height:1.5px;
  background:linear-gradient(to right,#1B8399 0%,#1B8399 72%,#4EC4D6 72%,#4EC4D6 100%)}
.ak-l{display:flex;align-items:center;gap:8px;min-width:0}
.ak-sq{flex:none;width:7px;height:7px;background:#4EC4D6;display:block}
.ak-k{font-size:9.5px;font-weight:600;letter-spacing:3px;color:#9FB3C0;
  white-space:nowrap;text-transform:uppercase}
.ak-dot{color:#3C4E5A;font-size:9.5px}
.ak-zh{font-size:14px;font-weight:600;letter-spacing:1px;color:#EAF2F6;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.ak-r{flex:none;display:flex;align-items:center;gap:12px;
  font-size:10.5px;letter-spacing:1.5px;color:#9FB3C0;
  font-variant-numeric:tabular-nums}
.ak-r .hact,.ak-r .top-act{position:static!important;right:auto!important;top:auto!important;
  background:none!important;border:0!important;
  color:#9FB3C0!important;padding:0!important;min-height:0!important;
  width:24px;height:24px;display:inline-flex;align-items:center;justify-content:center}
.ak-r .hact svg,.ak-r .top-act svg{width:17px;height:17px}
.ak-r-sp{width:1px;height:12px;background:#33454F;display:none}
.ak-back{display:inline-flex;align-items:center;gap:5px;color:#9FB3C0!important;
  font-size:10px;letter-spacing:2px;text-decoration:none;padding:0;margin:0}
.ak-back::before{content:"←";font-size:12px}
/* 页头信息胶囊：设计稿里没有胶囊，只有一行终端读数。这里降成微字标签，
   仍然留在页头（数值范围/同步时间是有用的），但不再是“药丸”。 */
.ak-meta{display:flex;flex-wrap:wrap;align-items:baseline;gap:12px;
  padding:9px 16px 0;background:transparent}
.ak-meta .chip{background:none!important;border:0!important;padding:0!important;
  min-height:0!important;font-size:9.5px!important;letter-spacing:2px;
  color:#5C6B77!important;clip-path:none!important}
.ak-meta .chip b{color:#101820!important;font-weight:600;letter-spacing:1px}

/* ================= 卡头：■ + 全大写英文 + 右侧窗口 ================= */
.rc-panel-hd{display:flex;align-items:center;justify-content:space-between;
  gap:8px;margin:0 0 10px}
.rc-eyebrow,.rc-eyebrow.lvl3{position:relative;padding-left:13px!important;
  font-size:9.5px!important;font-weight:600!important;letter-spacing:3px!important;
  color:#5A7080!important;text-transform:uppercase;line-height:1.4}
.rc-eyebrow::before{display:none!important}
.rc-eyebrow>.ak-sq{position:absolute;left:0;top:50%;margin-top:-3px;
  width:6px;height:6px;background:#1B8399}
.rc-win{font-size:9px!important;letter-spacing:1.6px;color:#8195A3!important}

/* 区块序号：01 / 02 …（微字、等宽、贴在中文标题前） */
/* 有了序号就不再要那根 4px 青竖线：一根线 + 一个号，两个“起始标记”互相打 */
.sec h2::before,.sec-head h2::before{display:none!important}
.sec-head h2{position:relative;padding-left:22px!important;letter-spacing:3px!important}
.sec-head h2>.ak-n{position:absolute;left:0;top:50%;margin-top:-7px;
  font-size:9.5px;font-weight:600;letter-spacing:1px;color:#8AA0AE;
  font-variant-numeric:tabular-nums}

/* 大数字：数据是主体，文字是注脚（设计稿 Display 152/1080 ≈ 50 CSS px） */
.rc-hero-t{font-size:18px!important;letter-spacing:0!important;line-height:1.4}
.rc-hero-p{font-size:12.5px!important;line-height:1.8!important;color:#5C6B77!important}
.rc-part .n,.rc-part .v{font-size:11px!important}
.rc-advice .pill,.pill.ghost{font-size:9.5px!important;letter-spacing:1.5px;
  padding:5px 9px!important}
.rc-week-hd .big-num{font-size:46px;line-height:1;letter-spacing:-1.5px;
  font-weight:600;color:#101820}
.rc-week-hd .big-num small{font-size:11px;letter-spacing:1.6px;font-weight:400;
  color:#5C6B77;margin-left:6px}
.rc-week-hd .side{font-size:9.5px;letter-spacing:1.6px;color:#5C6B77;line-height:1.9}

/* ================= 卡内深墨数据带 ================= */
/* 三列负荷 → 深墨块面：左右贴边、底边贴卡片底，右下角被卡片切角斜切。
   `.rc-load` 本身是 3 列 grid，作为子元素必须 grid-column:1/-1，否则只占一格
   （第一版就是这个 bug：数据带只占 1/3 宽，「7 天负荷」被截成「7 天…」）。 */
.ak-dstrip{grid-column:1/-1;display:grid;grid-template-columns:repeat(3,minmax(0,1fr));
  margin:8px -10px -8px;background:#121A20;
  border-top:1.5px solid #1B8399;position:relative}
.ak-dstrip>.item{padding:11px 12px 13px;border-right:1px solid rgba(255,255,255,.10);
  min-width:0}
.ak-dstrip>.item:first-child{padding-left:12px}
.ak-dstrip>.item:last-child{border-right:0}
.ak-dstrip .k{font-size:8.5px;letter-spacing:2px;color:#7E929E;white-space:nowrap;
  overflow:hidden;text-overflow:ellipsis}
.ak-dstrip .v{font-size:19px;font-weight:600;letter-spacing:-.3px;color:#EAF2F6;
  font-variant-numeric:tabular-nums;margin-top:2px}
.ak-dstrip .w{font-size:8px;letter-spacing:1.6px;color:#5F7280;margin-top:1px}

/* ================= 数据图形：块面化 ================= */
.rc-ring.alert{filter:none!important}
.rc-ring circle{filter:none!important}
/* 状态点：方舟只有一个强调色，绿/琥珀/红三色灯在这里降成深墨小方块，
   语义靠位置和图注，不靠色相；只有「该休息」保留一次警示红。 */
.rc-dot{width:8px!important;height:8px!important;border-radius:0!important;
  box-shadow:none!important;background:#101820!important}
.rc-dot.bad{background:#C0563F!important}
/* 环按设计稿“块面化”：去渐变、去圆头，单色钢青；环里的数字放大到主数字档 */
.rc-ring circle:last-of-type{stroke:#1B8399!important;stroke-linecap:butt!important}
/* 环的底槽原来是品牌蓝 14% 透明，落在纸面上发蓝；换成中性灰，环才是「钢青压在灰槽上」 */
.rc-ring circle:first-of-type{stroke:#DCE6F2!important;stroke-width:8!important}
.rc-ring text{fill:#101820!important;font-family:inherit}
.rc-ring text:first-of-type{font-size:40px!important;font-weight:600!important;
  letter-spacing:-1px}
.rc-ring text:last-of-type{font-size:9px!important;letter-spacing:2.5px!important;
  fill:#5C6B77!important}
.rc-days .bar{border-radius:0!important;background:#1B8399!important;box-shadow:none!important}
.rc-days .bar.zero{background:#AFE1EA!important}
.rc-spark,.spark{filter:none!important}
.spark path[fill]:not([fill="none"]){opacity:.14}
.rc-hero-panel,.rc-panel,.rc-load,.card{box-shadow:0 1px 2px rgba(16,34,52,.07)!important}

/* ================= 选中态：整块青底白字 ================= */
/* 历史页的分段控件是 `.seg > a`，选中项挂 `.ok`（不是 button.on）。 */
.seg a.ok,.seg button.on,.wseg button.on,.tabs button.on,.tsw .on{
  background:#1B8399!important;color:#FFFFFF!important;border-color:#1B8399!important}
.seg a,.seg button,.wseg button,.tabs button{border-radius:0!important;background:#FFFFFF;
  border:1px solid rgba(22,42,60,.18)!important;color:#4E6170!important;
  font-size:10px!important;letter-spacing:1.5px}
.seg,.wseg,.tabs{border-radius:0!important;background:transparent!important;
  border:0!important;gap:4px}
/* 绿色/琥珀色的“状态胶囊”在方舟里没有位置：统一到钢青描边 */
.chip.ok{background:rgba(27,131,153,.06)!important;border-color:rgba(27,131,153,.42)!important;
  color:#0E4E5C!important}

/* ================= 开关：方框轨道 + 方块滑块 ================= */
/* 原来是圆角轨道 + 圆形滑块，被全局 border-radius:0 打成两个方块（on 态滑块
   还取了纸面色）。这里按方舟语言重画：描边方框 + 实心方块，颜色只区分状态。 */
.row .sw{width:38px!important;height:24px!important;border-radius:0!important}
.row .sw::before{left:0!important;top:2px!important;width:38px!important;
  height:20px!important;box-sizing:border-box;border-radius:0!important;
  background:transparent!important;opacity:1!important;
  border:1.5px solid #9AAAB8!important}
.row .sw i{left:3px!important;top:5px!important;width:14px!important;height:14px!important;
  border-radius:0!important;background:#9AAAB8!important}
.row .sw.on::before{background:rgba(27,131,153,.10)!important;border-color:#1B8399!important}
.row .sw.on i{transform:translateX(18px)!important;background:#1B8399!important}

/* ================= 圆角漏网 ================= */
/* `.app *` 的清零覆盖不到 AI 页（它没有 .app 外壳），弹层与分段还留着 18px/16px。
   这里补到 body 级；圆形的头像/圆点由各自组件用 svg 或 border-radius:50% 再声明。 */
body .sheet .panel,body .sheet .panel *{border-radius:0!important}
body .sheet .panel{background:#E7EDF1!important}
body .sheet .panel-hd{background:#121A20;margin:-18px -16px 14px!important;
  padding:13px 16px!important;border-bottom:1.5px solid #4EC4D6}
body .sheet .panel-hd h2{font-size:11px!important;letter-spacing:3px!important;
  color:#EAF2F6!important;text-transform:uppercase;font-weight:600}
body .sheet .panel-x{background:none!important;border:1px solid #33454F!important;
  color:#9FB3C0!important;width:30px!important;height:30px!important;font-size:18px!important}

/* ================= 我的页：图标统一钢青、去掉图标方框 ================= */
.row .ic{background:none!important;border:0!important;color:#0E4E5C!important;
  font-size:17px!important}
.row[class*=tone] .ic,.row .ic[class]{color:#0E4E5C!important}
.act .ico,.tx .ico{color:#0E4E5C!important}

/* 卡片右下那个折叠箭头别压在切角上 */
.rc-foldbtn{right:4px!important;bottom:4px!important;width:22px!important;
  height:22px!important;opacity:.55}
"""

JS_TMPL = r"""
<script>(function(){
  var MAP=%s;
  function sq(){var i=document.createElement('i');i.className='ak-sq';return i;}
  // 1) 卡头：中文 → 全大写英文 + 前面一个小方块
  var heads=document.querySelectorAll('.rc-panel-hd .rc-eyebrow,.rc-load-hd .rc-eyebrow');
  for(var i=0;i<heads.length;i++){
    var h=heads[i], t=(h.textContent||'').trim();
    var en=MAP[t];
    if(en){h.textContent=en;}
    if(!h.querySelector('.ak-sq')){h.insertBefore(sq(),h.firstChild);}
  }
  // 2) 区块标题：01 / 02 …（编号是设计稿的“终端序号”）
  var secs=document.querySelectorAll('.sec-head h2');
  for(var j=0;j<secs.length;j++){
    var s=secs[j];
    if(s.querySelector('.ak-n')){continue;}
    var n=document.createElement('i');
    n.className='ak-n';
    n.textContent=('0'+(j+1)).slice(-2);
    s.insertBefore(n,s.firstChild);
  }
  // 3) 负荷三列 → 卡内深墨数据带（贴边 + 顶青线，右下被卡片切角斜切）
  var loads=document.querySelectorAll('.rc-load');
  for(var k=0;k<loads.length;k++){
    var box=loads[k];
    if(box.querySelector('.ak-dstrip')){continue;}
    var items=[], ch=box.children;
    for(var m=0;m<ch.length;m++){
      if(ch[m].className && (' '+ch[m].className+' ').indexOf(' item ')>-1){items.push(ch[m]);}
    }
    if(!items.length){continue;}
    var strip=document.createElement('div');
    strip.className='ak-dstrip';
    box.insertBefore(strip,items[0]);
    for(var q=0;q<items.length;q++){strip.appendChild(items[q]);}
  }
})();</script>
"""


def js() -> str:
    """注入页尾的装饰脚本（只在 arknights 下挂）。"""
    import json as _json

    return JS_TMPL % _json.dumps(LABELS, ensure_ascii=False)


def _week(d: _dt.date | None = None) -> str:
    d = d or _dt.date.today()
    return f"{d.month:02d}.{d.day:02d} / W{d.isocalendar()[1]}"


def band(kicker: str, title: str = "", back: tuple[str, str] | None = None,
         action: str = "", chips: str = "") -> str:
    """深墨顶带。左：■ 英文题注 · 中文页名；右：日期 / 周次。"""
    import html as _h

    k = (kicker or "").strip()
    if "·" in k:
        en, zh = [x.strip() for x in k.split("·", 1)]
    else:
        en, zh = k, ""
    if not zh:
        zh = title if title and len(title) <= 8 else ""
    left = ""
    if back:
        left += (f'<a class="ak-back" href="{_h.escape(back[1])}">'
                 f'{_h.escape(back[0])}</a>')
    left += '<i class="ak-sq"></i>'
    if en:
        left += f'<span class="ak-k">{_h.escape(en)}</span>'
    if zh and en:
        left += '<span class="ak-dot">·</span>'
    if zh:
        left += f'<span class="ak-zh">{_h.escape(zh)}</span>'
    meta = f'<div class="ak-meta">{chips}</div>' if chips else ""
    right = (f'<div class="ak-r">{action}<span class="ak-r-sp"></span>'
             f'<span class="ak-w">{_week()}</span></div>') if action else (
        f'<div class="ak-r"><span class="ak-w">{_week()}</span></div>')
    return (f'<header class="ak-head"><div class="ak-band">'
            f'<div class="ak-l">{left}</div>{right}</div>{meta}</header>')

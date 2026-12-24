# -*- coding: utf-8 -*-
"""AI 教练页面：一个自包含 HTML，通过同源 fetch 调 `/ai/*` 接口。

为什么是网页而不是原生页
------------------------
App 里 WebView 已经加载着 `http://127.0.0.1:<port>/`，同源就能 POST，
不用再过一遍 JS 桥；桌面端 `run.bat serve` 打开的也是同一页。
一套 UI 两端可用，改样式不用重新打包 APK。

三块内容对应三种真实使用场景
----------------------------
- **今日**：早上打开看「今天怎么练」，30 秒读完，不需要打字。
- **体重**：每周看一次趋势，判断减脂速率和训练负荷配不配。
- **对话**：有具体疑问时追问，模型带着今日简报回答。

设计约束：手机竖屏 375px 起可用；不引外部字体和脚本（离线可用）；
所有数字用 tabular-nums，避免跳动。
"""
from __future__ import annotations

from . import design as D
from . import i18n as I18N

import datetime as dt
import html as _h
import json

CSS = D.TOKENS + D.ALIASES + """
/* 教练页（2.1.12 按 `docs/设计语言.md` §4.11 重排）。
   类名统一 c- 前缀：这里的 hero 是「一句结论 + 一个动作」，和首页那张
   多格 hero 语义不同，混用会让两页互相牵连。 */
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
[hidden]{display:none!important}
body{margin:0;color:var(--ink);background:
  radial-gradient(760px 420px at 82% -6%, var(--brand-soft), transparent 62%),
  var(--bg);
  font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif;
  -webkit-font-smoothing:antialiased;line-height:1.6;font-size:var(--fs-body);
  padding-bottom:env(safe-area-inset-bottom)}
.wrap{max-width:720px;margin:0 auto;padding:20px 16px 32px}

/* ---- 页头：kicker → h1 → 导语 → 胶囊（§4.11 第一段） ---- */
.top{position:relative;margin-bottom:20px;padding-right:52px}
.kicker{font-size:11px;font-weight:600;letter-spacing:2px;color:var(--cyan)}
.top h1{margin:4px 0 0;font-size:24px;line-height:1.25;font-weight:600;letter-spacing:-.4px}
.lede{margin:6px 0 0;max-width:30em;font-size:14px;color:var(--ink-2)}
.chips{display:flex;gap:6px;flex-wrap:wrap;margin-top:12px}
.chip{font-size:11px;padding:4px 10px;border-radius:var(--r-pill);
  border:1px solid var(--line);background:var(--surface-2);color:var(--ink-2)}
.chip:empty{display:none}
.gear{position:absolute;right:0;top:0;width:44px;height:44px;border-radius:var(--r-2);
  border:1px solid var(--line);background:var(--surface-2);
  display:flex;align-items:center;justify-content:center;font-size:16px;
  color:var(--ink-2);cursor:pointer;transition:opacity .14s}
.gear:active{background:var(--brand-soft);border-color:var(--line-brand)}

/* ---- 段控：44 高，与全站 .seg 统一风格 ---- */
.tabs{display:flex;gap:4px;margin-bottom:20px}
.tabs button{flex:1;height:44px;border:1px solid var(--line);border-radius:var(--r-1);
  background:var(--surface);color:var(--ink-2);font:inherit;font-size:14px;
  font-weight:500;cursor:pointer;
  transition:opacity .14s,transform .14s,background-color .16s,border-color .16s,color .16s}
.tabs button:active{transform:scale(.98)}
.tabs button.on{background:var(--brand-soft);border-color:var(--line-brand);
  color:var(--ink);font-weight:600}

/* ---- 卡片 ---- */
.card{position:relative;overflow:hidden;background:var(--surface);border:1px solid var(--line);
  border-radius:var(--r-3);padding:16px;box-shadow:var(--e1)}
.card+.card{margin-top:12px}

/* ---- ① hero：本页唯一发光 ---- */
.c-hero{background:linear-gradient(180deg,var(--surface-2) 0%,var(--surface) 62%);
  box-shadow:var(--e2)}
.c-verdict{display:flex;align-items:center;gap:8px;font-size:20px;
  font-weight:600;line-height:1.3;letter-spacing:-.2px}
.c-dot{width:7px;height:7px;border-radius:50%;flex:none;background:var(--ink-3)}
.c-dot.ok{background:var(--ok);box-shadow:0 0 10px rgba(63,211,154,.5)}
.c-dot.warn{background:var(--warn);box-shadow:0 0 10px rgba(245,165,36,.45)}
.c-dot.bad{background:var(--bad);box-shadow:0 0 10px rgba(242,85,90,.45)}
.c-para{margin:6px 0 0;font-size:14px;line-height:1.65;color:var(--ink-2)}
.c-fold{margin-top:14px;border-top:1px solid var(--line);padding-top:8px}
.c-fold>summary{cursor:pointer;font-size:12px;color:var(--ink-3);list-style:none}
.c-fold>summary::-webkit-details-marker{display:none}
.c-fold>summary::after{content:" ›"}
.c-fold[open]>summary::after{content:" ⌄"}
.c-why{margin:8px 0 0;font-size:14px;line-height:1.75;color:var(--ink-2);
  white-space:pre-wrap}
.c-meta{display:flex;align-items:center;justify-content:space-between;gap:8px;
  margin-top:12px;font-size:11px;color:var(--ink-3);flex-wrap:wrap}

/* ---- ② 二级：16/600 + 3px 品牌竖条 ---- */
.c-sec{font-size:16px;font-weight:600;margin:0 0 10px;padding-left:9px;position:relative}
.c-sec::before{content:"";position:absolute;left:0;top:3px;bottom:3px;width:3px;
  border-radius:2px;background:var(--brand)}
/* ---- ③ 三级：12/600 灰字，不画竖条 ---- */
.c-lvl3{font-size:12px;font-weight:600;letter-spacing:1.2px;
  color:var(--ink-3);margin:0 0 8px}
.c-sub{font-size:12px;color:var(--ink-3);margin:14px 0 8px}

/* ---- 按钮 ---- */
.btn{border:1px solid var(--line-strong);background:var(--surface-2);color:var(--ink);
  border-radius:var(--r-1);padding:9px 14px;font-size:14px;font-weight:500;font-family:inherit;
  cursor:pointer;white-space:nowrap;
  transition:opacity .14s,transform .14s,background-color .16s,border-color .16s,color .16s}
.btn:active{opacity:.82;transform:scale(.98)}
.btn.primary{background:var(--brand);border-color:transparent;color:var(--ink-inv);
  font-weight:600;box-shadow:0 1px 0 rgba(255,255,255,.18) inset}
.btn.sm{padding:7px 12px;font-size:12px;min-height:44px}
.btn.wide{display:block;width:100%;text-align:center;margin-top:14px}
.btn:disabled{opacity:.5}

/* ---- 列表（做 / 不做） ---- */
ul.list{list-style:none;padding:0;margin:0;display:flex;flex-direction:column;gap:9px}
ul.list li{display:flex;gap:9px;font-size:14px;line-height:1.6;color:var(--ink-2)}
ul.list li .ic{flex:none;width:17px;height:17px;border-radius:50%;font-size:11px;
  display:flex;align-items:center;justify-content:center;margin-top:2px;font-weight:600}
.ic.yes{background:var(--brand-soft);color:var(--brand-ink)}
.ic.no{background:var(--surface-3);color:var(--ink-3)}
.ic.warn{background:var(--warn-soft);color:var(--warn)}
.focus{font-size:14px;color:var(--ink-2);margin-top:6px}
.c-warn{display:flex;gap:9px;background:var(--warn-soft);border-radius:10px;
  padding:10px 12px;font-size:14px;line-height:1.55;color:var(--warn);
  margin-top:12px}
.note{font-size:12px;color:var(--ink-3);margin-top:6px;line-height:1.65}

/* ---- 体重页：趋势与营养四格 ---- */
svg.spark{width:100%;height:96px;display:block;margin:2px 0 6px}
.kv{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin-top:10px}
.kv div{background:var(--surface-2);border-radius:var(--r-1);padding:9px 8px;
  text-align:center}
.kv .v{font-size:16px;font-weight:600;font-variant-numeric:tabular-nums}
.kv .k{font-size:11px;color:var(--ink-3);margin-top:2px}

/* ---- 骨架屏 / 错误 / 空态 ---- */
.skel{height:14px;border-radius:6px;background:linear-gradient(90deg,var(--surface-2) 25%,var(--surface-3) 37%,var(--surface-2) 63%);
  background-size:400% 100%;animation:sh 1.2s ease infinite;margin-bottom:9px}
@keyframes sh{0%{background-position:100% 50%}100%{background-position:0 50%}}
.empty{text-align:center;padding:22px 10px;color:var(--ink-3);font-size:14px;line-height:1.7}
.empty b{display:block;color:var(--ink);font-size:15px;font-weight:600;margin-bottom:6px}
.err{border-left:3px solid var(--bad);background:var(--bad-soft);border-radius:10px;
  padding:12px 14px;font-size:14px;color:var(--ink-2);line-height:1.65}
.err.info{border-left-color:var(--brand);background:var(--brand-soft)}
.err b{display:block;margin-bottom:4px;color:var(--ink)}
.det{margin-top:8px;font-size:12px;color:var(--ink-3)}
.det summary{cursor:pointer;min-height:32px;display:flex;align-items:center}
.quote{font-size:12px;color:var(--ink-3);background:var(--surface-2);border-radius:10px;
  padding:8px 10px;margin-top:8px;white-space:pre-wrap;max-height:160px;overflow:auto}

/* ---- 对话 ---- */
.chat{display:flex;flex-direction:column;gap:10px;min-height:40vh}
.msg{max-width:86%;padding:10px 13px;border-radius:14px;font-size:14px;
  line-height:1.65;white-space:pre-wrap;word-break:break-word;
  animation:rc-msg .18s ease-out both}
@keyframes rc-msg{from{opacity:0;transform:translateY(3px)}to{opacity:1;transform:none}}
.msg.u{align-self:flex-end;background:var(--brand);color:var(--ink-inv);
  border-bottom-right-radius:5px}
.msg.a{align-self:flex-start;background:var(--surface);border:1px solid var(--line);
  border-bottom-left-radius:5px}
.msg.a.think{color:var(--ink-3)}
.msg .tx{margin:0 0 5px}
.msg .tx:last-child{margin-bottom:0}
.msg .chrt{margin:9px 0 5px}
.msg .chrt .cap{font-size:12px;color:var(--ink-3);margin-bottom:3px}
.msg svg{width:100%;height:auto;display:block;overflow:visible}
.msg svg .ax{stroke:var(--line);stroke-width:1}
.msg svg .bar{fill:var(--brand,#5B9DFF)}
.msg svg .ln{fill:none;stroke:var(--brand,#5B9DFF);stroke-width:2;stroke-linejoin:round;
  stroke-linecap:round}
.msg svg .dot{fill:var(--brand,#5B9DFF)}
.msg svg text{fill:var(--ink-3);font-size:11px;font-family:inherit}
.msg.sys{align-self:center;max-width:92%;background:transparent;
  border:1px dashed var(--line);color:var(--ink-3);font-size:12px;
  padding:5px 10px;border-radius:10px}
.chat .more{align-self:center;margin:2px auto 4px;color:var(--ink-3);border-style:dashed}
.chat-ev{align-self:flex-start;max-width:86%;display:flex;flex-wrap:wrap;
  gap:6px;align-items:center;margin-top:-4px;padding:0 2px}
.chat-ev .eb{font-size:11px;color:var(--ink-3)}
.chat-ev .evc{font-size:11px;line-height:1.5;color:var(--ink-3);
  border:1px solid var(--line);border-radius:var(--r-pill);padding:2px 8px;
  background:var(--surface)}
.chat-lnk{align-self:flex-start;margin-top:2px;text-decoration:none}
.quick{display:flex;gap:7px;flex-wrap:wrap;margin-top:12px;justify-content:center}
.quick button{border:1px solid var(--line);background:var(--surface-2);
  border-radius:var(--r-pill);padding:7px 12px;font-size:12px;color:var(--ink-2);
  font-family:inherit;cursor:pointer;min-height:40px;display:inline-flex;
  align-items:center;transition:background-color .16s,border-color .16s,transform .14s}
.quick button:active{transform:scale(.97)}
.composer{position:sticky;bottom:0;background:linear-gradient(180deg,transparent 0%,var(--bg) 32%);
  padding:10px 0 calc(10px + env(safe-area-inset-bottom))}
.composer .row{display:flex;gap:8px;align-items:flex-end;background:var(--surface);
  border:1px solid var(--line);border-radius:14px;padding:7px 7px 7px 12px}
.composer textarea{flex:1;border:0;outline:0;resize:none;font-family:inherit;
  font-size:14px;line-height:1.5;max-height:110px;background:transparent;
  color:var(--ink);padding:6px 0}
.composer .send{width:36px;height:36px;border-radius:10px;border:0;
  background:var(--brand);color:var(--ink-inv);font-size:15px;font-weight:600;flex:0 0 auto;cursor:pointer}
.composer .send:disabled{background:var(--surface-3);color:var(--ink-3)}

/* ---- 设置抽屉 ---- */
.sheet{position:fixed;inset:0;background:rgba(3,6,11,.62);display:none;z-index:40}
.sheet.on{display:block}
.panel{position:absolute;left:0;right:0;bottom:0;max-height:88vh;overflow:auto;
  background:var(--bg);border-radius:18px 18px 0 0;
  padding:18px 16px calc(24px + env(safe-area-inset-bottom));animation:up .22s ease}
@keyframes up{from{transform:translateY(18px);opacity:.6}to{transform:none;opacity:1}}
/* 抽屉以前没有关闭控件：面板占 88vh，只剩顶部一条窄缝能点，用户会被卡在设置里。
   现在标题行右侧常驻一个 ×，点遮罩也仍然能关。 */
.panel-hd{display:flex;align-items:center;justify-content:space-between;gap:10px;
  margin:0 0 4px}
.panel-hd h2{margin:0}
.panel-x{flex:none;width:44px;height:44px;display:inline-flex;align-items:center;
  justify-content:center;font-size:20px;background:var(--surface-2);
  border:1px solid var(--line);color:var(--ink-2);
  border-radius:var(--r-1,10px);cursor:pointer;padding:0}
.panel h2{margin:0 0 4px;font-size:16px;font-weight:600}
.panel .hint{font-size:12px;color:var(--ink-3);line-height:1.6;margin-bottom:14px}
.seg{display:flex;gap:4px;background:var(--surface-2);border:1px solid var(--line);
  border-radius:var(--r-1);padding:4px;margin-bottom:14px}
.seg button{flex:1;border:0;background:transparent;padding:8px 0;border-radius:10px;
  font-size:14px;font-family:inherit;color:var(--ink-3);font-weight:500;cursor:pointer}
.seg button.on{background:var(--surface-3);color:var(--ink)}
label.f{display:block;font-size:12px;color:var(--ink-3);margin:12px 0 5px}
input.f,select.f,textarea.f{width:100%;border:1px solid var(--line);border-radius:10px;
  padding:10px 12px;font-size:14px;font-family:inherit;background:var(--surface);
  color:var(--ink);outline:0}
input.f:focus,select.f:focus{border-color:var(--line-brand)}
.row2{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.act{display:flex;gap:8px;margin-top:16px}
.act .btn{flex:1;text-align:center;padding:11px 0}
.bal{display:flex;align-items:baseline;gap:8px;background:var(--surface);
  border:1px solid var(--line);border-radius:var(--r-2);padding:12px 14px;margin-top:10px}
.bal .n{font-size:20px;font-weight:600;font-variant-numeric:tabular-nums}
.bal .u{font-size:12px;color:var(--ink-3)}
details.adv{margin-top:14px;border-top:1px dashed var(--line);padding-top:6px}
details.adv summary{cursor:pointer;color:var(--ink-3);font-size:12px;padding:4px 0}
details.adv[open] summary{margin-bottom:8px}
.step{display:inline-block;min-width:18px;height:18px;line-height:18px;text-align:center;
  border-radius:10px;background:var(--brand-soft);color:var(--brand-ink);
  font-size:11px;margin-right:6px}
.spin{display:inline-block;width:12px;height:12px;border:2px solid var(--ink-3,var(--line));
  border-top-color:var(--brand-ink);border-radius:50%;animation:sp .7s linear infinite;
  vertical-align:-1px}
@keyframes sp{to{transform:rotate(360deg)}}
/* ---- 卡片区头 / 饮食 / 建议（2.1.13：按 Ai 那版重排） ---- */
.card>header{display:flex;align-items:baseline;justify-content:space-between;
  gap:10px;margin-bottom:6px}
.eyebrow{font-size:12px;font-weight:600;letter-spacing:.8px;color:var(--ink-3)}
.dim{color:var(--ink-3)}
.small{font-size:12px}
.card .quick{justify-content:flex-start;margin-top:2px}
.quick button i{font-style:normal;font-size:11px;color:var(--ink-3);margin-left:6px;
  font-variant-numeric:tabular-nums}
/* 快捷食物：编辑入口 + 管理面板（2.1.15 去掉「手填名称+热量」那条——
   用户不知道一份面多少 kcal，填一个数只是假精确）。热量由模型估一次存下来。 */
.qeditrow{display:flex;justify-content:flex-end;margin:2px 0 0}
.qedit{border:0;background:none;color:var(--ink-3);font-size:12px;
  padding:8px 2px;min-height:40px;cursor:pointer}
.qpanel{margin-top:4px;padding-top:10px;border-top:1px solid var(--line)}
.qrow{display:flex;align-items:center;gap:10px;min-height:40px}
.qrow .qn{flex:1 1 auto;min-width:0;font-size:14px;color:var(--ink);
  overflow-wrap:anywhere}
.qrow .qk{font-size:12px;color:var(--ink-3);white-space:nowrap;
  font-variant-numeric:tabular-nums}
.qrow .qx{border:0;background:none;color:var(--ink-3);font-size:16px;line-height:1;
  width:40px;height:40px;display:inline-flex;align-items:center;
  justify-content:center;cursor:pointer}
.qadd{display:flex;gap:8px;margin-top:8px}
.qadd input{flex:1 1 auto;min-width:0;height:44px;padding:0 12px;border-radius:10px;
  border:1px solid var(--line);background:var(--surface-2);color:var(--ink);
  font:inherit;font-size:14px}
.quick button.on{background:var(--brand-soft);border-color:var(--line-brand);
  color:var(--brand-ink)}
/* 选中要多清楚？光靠描边不够——一颗 78 kcal 的鸡蛋和小米粥长得差不多。
   前面加个勾，误触也一眼看得出「这是选中，不是已记」。 */
.quick button.on::before{content:"✓";font-size:11px;margin-right:5px}
.mbar{display:flex;align-items:center;justify-content:space-between;gap:10px;
  margin-top:8px;padding:7px 9px 7px 11px;border-radius:10px;
  background:var(--surface-2);border:1px solid var(--line-brand)}
.mbarB{display:flex;gap:6px;flex:none}
.mfoot{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-top:10px}
/* 网页版的拍照/描述面板（App 里走原生桥，这块永远不展开）：
   一个「拍照 / 选图」+ 一行文字描述，收在一行里，窄屏自动折行。 */
.mshot{display:flex;flex-wrap:wrap;gap:8px;margin-top:8px}
.mshot input{flex:1 1 140px;min-width:0;height:40px;padding:0 12px;border-radius:10px;
  border:1px solid var(--line);background:var(--surface-2);color:var(--ink);
  font:inherit;font-size:14px}
.dhead{display:block;font-size:16px;font-weight:600;line-height:1.45;margin:2px 0 0}
.sk{border-radius:10px;background:linear-gradient(90deg,var(--surface-2) 25%,var(--surface-3) 37%,var(--surface-2) 63%);
  background-size:400% 100%;animation:sh 1.2s ease infinite}
.foot{text-align:center;font-size:11px;color:var(--ink-3);line-height:1.7;margin-top:24px}
@media (prefers-reduced-motion: reduce){
  *,*::before,*::after{transition-duration:0s!important;animation-duration:0s!important}
}
"""

BODY = """
<div class="wrap">
  <header class="top">
    <div class="kicker" id="kick">教练</div>
    <h1 id="h1">今天</h1>
    <div class="chips" id="chips"><span class="chip" id="sub">正在读取状态…</span></div>
    <div class="gear" id="gear" title="模型服务">⚙</div>
  </header>

  <div class="tabs" id="tabs">__TABS__</div>

  <div id="view"></div>
  <div class="foot" id="foot"></div>
</div>

<div class="sheet" id="sheet">
  <div class="panel">
    <div class="panel-hd"><h2>模型服务</h2>
      <button class="panel-x" id="sheetX" type="button" aria-label="关闭">×</button>
    </div>
    <div class="hint" id="setHint">填写自己的 API 密钥（如 DeepSeek），费用由对应服务商结算。</div>

    <div class="seg" id="aiSeg">
      <button data-on="1">开启 AI</button>
      <button data-on="0">关闭 AI</button>
    </div>
    <div class="note" id="aiSegNote">关闭后，AI 教练建议、看板点评和饮食照片识别会暂停，设置会保留。</div>

    <div class="seg" id="modeSeg" style="display:none">
      <button data-m="own">自配 API</button>
      <button data-m="platform">平台额度</button>
    </div>

    <div id="ownBox">
      <label class="f">模型服务商</label>
      <select class="f" id="provider"></select>
      <div class="note" id="provNote"></div>

      <label class="f">API 地址</label>
      <input class="f" id="baseUrl" placeholder="https://api.deepseek.com/v1" autocapitalize="off" spellcheck="false">
      <div class="note">留空即用上面预设的地址。</div>

      <label class="f">模型名称</label>
      <input class="f" id="model" placeholder="deepseek-chat" autocapitalize="off" spellcheck="false">

      <label class="f">Gemini 推理强度（思考模型）</label>
      <select class="f" id="reasoningEffort">
        <option value="">自动（Gemini 默认 high）</option>
        <option value="low">low · 快</option>
        <option value="medium">medium</option>
        <option value="high">high</option>
      </select>
      <div class="note">默认 high：gemini-4-hydrogen 会思考更久、更慢、更贵；App 会按强度提高 max_tokens，避免思考挤掉正文/JSON。需要更快可改 low / medium；其它服务商不使用此项。</div>

      <label class="f">API 密钥</label>
      <input class="f" id="apiKey" type="password" placeholder="sk-…" autocapitalize="off" spellcheck="false">
      <div class="note" id="keyNote">密钥保存在本机，用于连接你选择的服务。当前密钥：<span id="keyHint">无</span></div>

      <label class="f">代理地址（可选）</label>
      <input class="f" id="proxyUrl" placeholder="http://127.0.0.1:7890" autocapitalize="off" spellcheck="false">
      <div class="note">只给「自配 API」的模型请求走这个 HTTP 代理（Clash / FlClash 的混合端口）；本地 Ollama、平台额度、Garmin 同步不走；留空则直连或跟随系统 VPN。</div>

      <details class="adv">
        <summary>高级选项 · 鉴权方式（默认自动识别）</summary>
        <label class="f">鉴权方式</label>
        <select class="f" id="authStyle">
          <option value="">自动识别（推荐）</option>
          <option value="bearer">Authorization: Bearer</option>
          <option value="x-api-key">x-api-key</option>
          <option value="both">同时使用两种方式</option>
        </select>
        <div class="note" id="authNote">默认自动识别并记住可用的鉴权方式，一般无需手动修改。</div>
      </details>
    </div>

    <div id="platBox" style="display:none">
      <!-- 状态一：未登录，三步走完 -->
      <div id="platLogin">
        <div class="note" id="platService">官方服务已内置，无需填写地址。</div>

        <label class="f"><span class="step">1</span>手机号 / 邮箱</label>
        <div class="row2">
          <input class="f" id="phoneInput" type="text" placeholder="11 位手机号或邮箱" autocapitalize="off" autocorrect="off" spellcheck="false">
          <button class="btn" id="smsBtn">发送验证码</button>
        </div>

        <label class="f"><span class="step">2</span>验证码</label>
        <div class="row2">
          <input class="f" id="smsCode" inputmode="numeric" maxlength="6" placeholder="6 位数字" autocapitalize="off" spellcheck="false">
          <button class="btn primary" id="loginBtn">登录 / 注册</button>
        </div>
        <div class="note" id="smsNote">邮箱登录免费直达；未注册的账号自动注册并赠送试用额度，登录后就能直接问答，不用先充值。</div>
      </div>

      <!-- 状态二：已登录，账户面板 -->
      <div id="platAcct" style="display:none">
        <div class="bal" id="balBox" style="display:none">
          <span class="n" id="balNum">—</span><span class="u" id="balUnit">元</span>
        </div>
        <div class="note" id="acctNote">余额挂在账号上：卸载重装 / 换手机后登录同一账号即可找回。新用户赠送额度已到账，可直接问答。</div>

        <label class="f">选择充值金额</label>
        <div class="row2">
          <button class="btn" data-pay="5">¥ 5</button>
          <button class="btn" data-pay="10">¥ 10</button>
        </div>
        <div class="row2">
          <button class="btn" data-pay="20">¥ 20</button>
          <button class="btn" data-pay="50">¥ 50</button>
        </div>
        <div class="note" id="payNote">暂未开通在线支付时，可先使用兑换码充值。</div>

        <label class="f">使用兑换码</label>
        <div class="row2">
          <input class="f" id="codeInput" placeholder="RC-XXXX-XXXX" autocapitalize="characters" spellcheck="false">
          <button class="btn primary" id="redeemBtn">兑换</button>
        </div>
        <div class="note" id="redeemNote">每个兑换码仅限使用一次。</div>

        <div class="act">
          <button class="btn" id="balBtn">刷新余额</button>
          <button class="btn" id="logoutBtn">退出登录</button>
        </div>

      </div>

      <details class="adv">
        <summary>高级设置 · 自定义服务地址（默认无需修改）</summary>
        <div class="note"><label><input type="checkbox" id="platCustom" style="vertical-align:middle"> 使用自定义服务地址</label></div>
        <div id="platCustomBox" style="display:none">
          <input class="f" id="platBase" placeholder="https://你的域名" autocapitalize="off" spellcheck="false">
          <div class="note">支持粘贴带分享码的完整链接；取消勾选即恢复默认官方服务。</div>
        </div>
        <input class="f" id="platToken" type="password" placeholder="登录后自动获取，也可手动粘贴" autocapitalize="off" spellcheck="false">
        <div class="note">凭证仅代表本机登录状态，账户余额随账号保存。</div>
      </details>
    </div>

    <div class="act" id="chatAct">
      <button class="btn" id="clearChatBtn">清空对话历史</button>
    </div>
    <div class="note">对话记录仅保存在本机，清空后无法恢复；备份数据时会自动包含。</div>

    <div class="act" id="mainAct">
      <button class="btn" id="testBtn">测试连接</button>
      <button class="btn primary" id="saveBtn">保存</button>
    </div>
    <div class="note" id="setMsg"></div>
  </div>
</div>
"""

JS = r"""
const $ = s => document.querySelector(s);
const el = (t, c, h) => { const n = document.createElement(t); if (c) n.className = c; if (h != null) n.innerHTML = h; return n; };
const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));

// 回复里的图表标记：`[[chart:{"kind":"bar",...}]]`。
// 为什么让模型给 spec 而不给 SVG：那等于允许它往页面里写标签。这里只认
// kind/rows/title/unit 四个字段，数值自己算坐标，文字一律 esc。
const CH_SPEC = /\[\[chart:(\{[\s\S]*?\})\]\]/g;
function mdInline(s) {
  // 先转义再认 **粗体**：转义在前，标签一定是我们自己插的
  return esc(s).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>');
}
function fmtNum(v) {
  const n = Number(v);
  if (!isFinite(n)) return '';
  return Math.abs(n) >= 100 ? String(Math.round(n)) : String(Math.round(n * 10) / 10);
}
function svgChart(spec) {
  const rows = (spec && spec.rows || []).filter(r => r && isFinite(Number(r[1])));
  if (!rows.length) return '';
  const vals = rows.map(r => Number(r[1]));
  // 柱状图必须从 0 起（高度＝量），折线图要看的是波动，从数据的 min 起
  // ——心率 50~54 从 0 起画，那条线会被压在顶上一条缝里。
  const isLine = spec.kind === 'line';
  const min = isLine ? Math.min.apply(null, vals) : 0;
  let max = Math.max.apply(null, vals.concat([isLine ? min : 0]));
  if (max - min < 1e-9) max = min + 1;
  const span = (max - min) || 1;
  const W = 360, H = 178, L = 6, R = 6, T = 26, B = 32;
  const iw = W - L - R, ih = H - T - B, n = rows.length;
  const bw = iw / n;
  const y = v => T + ih - ((v - min) / span) * ih;
  const cap = (spec.title || '') + (spec.unit ? '（' + spec.unit + '）' : '');
  const o = ['<div class="chrt">'];
  if (cap) o.push('<div class="cap">' + esc(cap) + '</div>');
  o.push('<svg viewBox="0 0 ' + W + ' ' + H + '" role="img">');
  o.push('<line x1="' + L + '" y1="' + (T + ih) + '" x2="' + (W - R) + '" y2="' + (T + ih) + '" class="ax"/>');
  if (spec.kind === 'line') {
    const pad = ih * .12;      // 顶端留白：首尾数值要写在点上方
    const pts = rows.map((r, i) => [L + bw * (i + .5),
                                   T + pad + (1 - (Number(r[1]) - min) / span) * (ih - pad)]);
    o.push('<polyline points="' + pts.map(p => p[0].toFixed(1) + ',' + p[1].toFixed(1)).join(' ') + '" class="ln"/>');
    pts.forEach(p => o.push('<circle cx="' + p[0].toFixed(1) + '" cy="' + p[1].toFixed(1) + '" r="2.6" class="dot"/>'));
    // 只标首尾的数值：每个点都标在 360 宽里必然叠在一起
    [0, n - 1].forEach(i => {
      if (i < 0 || i >= n || n === 1) return;
      o.push('<text x="' + pts[i][0].toFixed(1) + '" y="' + (pts[i][1] - 6).toFixed(1) +
             '" text-anchor="middle">' + esc(fmtNum(vals[i])) + '</text>');
    });
  } else {
    rows.forEach((r, i) => {
      const v = Number(r[1]);
      const x = L + bw * i + bw * .22, w = Math.max(3, bw * .56);
      const yy = y(v), h = Math.max(2, y(min) - yy);
      o.push('<rect x="' + x.toFixed(1) + '" y="' + yy.toFixed(1) + '" width="' + w.toFixed(1) +
             '" height="' + h.toFixed(1) + '" rx="2.5" class="bar"/>');
      o.push('<text x="' + (x + w / 2).toFixed(1) + '" y="' + (yy - 4).toFixed(1) +
             '" text-anchor="middle">' + esc(fmtNum(v)) + '</text>');
    });
  }
  // 横轴标签：点多时隔一个显示，否则汉字会挤成一团
  rows.forEach((r, i) => {
    // 点多时隔一个显示，但**最后一个必须显示**——「最新到哪天」是这图最
    // 要紧的信息，跳掉它等于把结论藏了。
    if (n > 7 && i % 2 && i !== n - 1) return;
    o.push('<text x="' + (L + bw * (i + .5)).toFixed(1) + '" y="' + (H - 10) +
           '" text-anchor="middle">' + esc(String(r[0]).slice(0, 5)) + '</text>');
  });
  o.push('</svg></div>');
  return o.join('');
}
function renderRich(text) {
  const s = text == null ? '' : String(text);
  const out = [];
  const pushText = chunk => {
    chunk.split(/\n/).forEach(line => {
      if (line.trim()) out.push('<div class="tx">' + mdInline(line) + '</div>');
    });
  };
  let last = 0, m;
  CH_SPEC.lastIndex = 0;
  while ((m = CH_SPEC.exec(s))) {
    pushText(s.slice(last, m.index));
    let spec = null;
    try { spec = JSON.parse(m[1]); } catch (e) { spec = null; }
    if (spec) out.push(svgChart(spec));
    last = CH_SPEC.lastIndex;
  }
  pushText(s.slice(last));
  return out.join('');
}
/* 切显示状态一律走这里：某个节点哪天被删了，也只是少一处变化，
   不会抛 TypeError 把后面的整个抽屉打开流程打断。 */
const shown = (sel, on) => { const n = $(sel); if (n) n.style.display = on ? '' : 'none'; };

let STATE = { config: null, tab: 'today', busy: false };
let CHAT = [];              // {role, content}
const cache = {};           // 每个 tab 的渲染结果，切回来不用重新请求

async function api(action, body) {
  let r;
  try {
    r = await fetch('/ai/' + action, {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body || {})
    });
  } catch (e) {
    /* 旧版这里直接抛异常，按钮会永远停在「发送中…」且没有任何提示 */
    return {ok: false, kind: 'net',
            error: '暂时连接不上服务，请稍后重试或重启应用。', detail: String(e)};
  }
  let j;
  try { j = await r.json(); }
  catch (e) {
    const denied = r.status === 403;
    j = {ok: false, kind: denied ? 'auth' : 'error',
         error: denied ? '登录凭证已失效，请重新登录或更新到最新版本。'
                       : '服务响应异常（状态码 ' + r.status + '），请稍后重试。'};
  }
  if (!j.ok && !j.kind) j.kind = 'error';
  return j;
}

/* 错误要给出下一步动作，而不是只报一句红字 */
function errBox(j, retry) {
  const map = {
    off:    ['AI 教练已关闭', '开启后每天生成训练建议与解读。', 'gap'],
    config: ['尚未配置模型服务', '点击右上角设置图标，填写 API 密钥或启用平台额度。', 'gap'],
    auth:   ['密钥验证失败', '请检查 API 密钥是否完整，或重新登录后再试。', 'gap'],
    quota:  ['额度不足', '账户余额已用完，请充值或使用兑换码补充额度。', 'gap'],
    rate:   ['请求过于频繁', '请等待约 30 秒后重试。', 'retry'],
    net:    ['网络连接异常', '请检查网络连接后重试。', 'retry'],
    data:   ['暂无训练数据', '先同步一次设备数据后再试。', 'gap'],
    bug:    ['生成时遇到异常', '详情已记入「我的 → 诊断日志」。可点击重试，若持续出现可在反馈时附上日志。', 'retry'],
    upstream: ['模型服务暂时不可用', '可能是服务商临时波动，请稍后重试。', 'retry'],
    pay_off: ['暂未开通在线支付', '目前可先使用兑换码充值。', 'gap'],
    request: ['请求参数有误', '请检查模型名称是否正确，或切换其他模型重试。', 'retry']
  };
  const m = map[j.kind] || ['暂时无法完成', '', 'retry'];
  const d = el('div', j.kind === 'off' ? 'err info' : 'err');
  d.appendChild(el('b', null, esc(m[0])));
  // 后端错误文案和标题常常是同一句（如「还没配置模型服务」）：
  // 标题已经说了，再重复一行只会把错误卡撑高，不提供新信息。
  const errText = String(j.error || '');
  if (errText && errText !== m[0]) {
    d.appendChild(el('div', null, esc(errText)));
  }
  if (m[1]) d.appendChild(el('div', 'note', esc(m[1])));
  if (j.detail) {
    /* 原文（"TypeError: Failed to fetch" 之类）收进折叠块：排障要看，
       但默认摊在红卡里只会让人觉得这是个没做完的东西。 */
    const det = el('details', 'det');
    det.appendChild(el('summary', null, '技术细节'));
    det.appendChild(el('div', 'quote', esc(j.detail)));
    d.appendChild(det);
  }
  const bar = el('div', 'act');
  if (m[2] === 'retry' && retry) {
    const b = el('button', 'btn', '重试'); b.onclick = retry; bar.appendChild(b);
  }
  if (m[2] === 'gap') {
    const b = el('button', 'btn primary', '去设置'); b.onclick = openSheet; bar.appendChild(b);
  }
  d.appendChild(bar);
  return d;
}

function skeletons(n) {
  const f = document.createDocumentFragment();
  for (let i = 0; i < n; i++) f.appendChild(el('div', 'skel'));
  return f;
}

/* ---------------- 今日 ---------------- */
async function getJSON(url) {
  try {
    const r = await fetch(url, {cache: 'no-store'});
    let j = null;
    try { j = await r.json(); } catch (e) { j = null; }
    return j || {ok: false, error: 'HTTP ' + r.status};
  } catch (e) {
    return {ok: false, error: String((e && e.message) || e)};
  }
}

/* 页头跟着 tab 换。标题写「今天的事实」（今天的课 / 体重数值），不是功能名
   ——这一版最要紧的一条：第一眼看到的是今天，不是「AI 教练」。 */
function setHead(kick, h1, chips) {
  const k = $('#kick'), h = $('#h1'), box = $('#chips');
  if (k) k.textContent = kick || '教练';
  if (h) h.textContent = h1 || '今天';
  if (!box) return;
  box.querySelectorAll('.chip').forEach(n => { if (n.id !== 'sub') n.remove(); });
  (chips || []).forEach(t => {
    if (t) box.appendChild(el('span', 'chip', esc(t)));
  });
  // 模型那颗胶囊：页头没有事实胶囊时才露出来（对话页），
  // 今日/体重已经有恢复度、结论、变化量，再多一颗就把两行撑满了；
  // 而且模型名在建议卡右上角本来就有。
  const sub = $('#sub');
  if (sub) {
    const has = (chips || []).filter(Boolean).length > 0;
    sub.style.display = has ? 'none' : '';
    if (!has && sub.parentNode !== box) box.appendChild(sub);
  }
}

async function loadStatus() {
  if (STATE.today) return STATE.today;
  const d = await getJSON('/api/v1/today');
  STATE.today = (d && d.ok !== false) ? d : {};
  return STATE.today;
}

async function loadHome() {
  if (STATE.home) return STATE.home;
  const d = await getJSON('/api/v1/ai');
  STATE.home = (d && d.ok) ? d : {ok: false, enabled: false, quick: []};
  return STATE.home;
}

/* ① 今天吃了什么：**全部本地**，不等模型。
   快捷食物是「先选定、后记录」：点一下只是选中（可以连选几个），按「记下」才
   落盘——手滑点错一颗不会凭空多出一顿饭。手填那行本来就要按按钮，不在此列。 */
function buildMeal(home) {
  const card = el('div', 'card');
  const head = el('header');
  head.appendChild(el('span', 'eyebrow', '今天吃了什么'));
  const meta = el('span', 'dim small', '还没记');
  head.appendChild(meta);
  card.appendChild(head);

  let target = {};
  let cur = home.meal || {};
  const picked = new Map();

  /* 快捷食物一行：点一下只是选中（可以连选几颗），按「记下」才落盘——
     手滑点错一颗不会凭空多出一顿饭。 */
  const quick = el('div', 'quick');
  card.appendChild(quick);

  /* 编辑入口：手填「名称 + 热量」那条去掉了——用户并不知道半碗面多少 kcal，
     填个数字只是假精确。这里的做法是只写名字，热量由模型按常见份量估一次，
     存进 data/quick_foods.json，之后每次都是一次点击，不再联网。 */
  const editRow = el('div', 'qeditrow');
  const editBtn = el('button', 'qedit', '编辑快捷食物');
  editRow.appendChild(editBtn);
  card.appendChild(editRow);

  const panel = el('div', 'qpanel');
  panel.style.display = 'none';
  card.appendChild(panel);

  const listBox = el('div');
  panel.appendChild(listBox);
  const addRow = el('div', 'qadd');
  const iname = el('input');
  iname.placeholder = '添加常吃食物，如：半碗面'; iname.maxLength = 20;
  const addBtn = el('button', 'btn primary sm', '添加');
  addRow.appendChild(iname); addRow.appendChild(addBtn);
  panel.appendChild(addRow);
  const ptip = el('div', 'note', '系统会按常见份量自动估算一次热量并保存，之后轻点即可记录。');
  panel.appendChild(ptip);
  const pacts = el('div', 'mfoot');
  const resetBtn = el('button', 'btn sm', '恢复默认');
  const doneBtn = el('button', 'btn sm', '完成');
  pacts.appendChild(resetBtn); pacts.appendChild(doneBtn);
  panel.appendChild(pacts);

  /* 选中后才有确认条：看到「已选 2 项 · 445 kcal」再按「记下」，
     中间多一道，就是防手滑。 */
  const bar = el('div', 'mbar');
  bar.style.display = 'none';
  const sum = el('span', 'dim', '');
  const btns = el('div', 'mbarB');
  const cancel = el('button', 'btn sm', '取消');
  const go = el('button', 'btn primary sm', '记下');
  btns.appendChild(cancel); btns.appendChild(go);
  bar.appendChild(sum); bar.appendChild(btns);
  card.appendChild(bar);

  /* App 里点按钮弹原生三选一（拍照 / 相册 / 描述）；网页版没有原生桥，
     上传那一行**直接就在卡片上**，所以不再画这个按钮——设计语言 §4.11
     铁律 2：同一屏两个入口指向同一动作，只会让人犹豫点哪个。 */
  const hasGC = !!(window.GC && window.GC.action);
  const foot = el('div', 'mfoot');
  const footTxt = el('span', 'dim small', '');
  foot.appendChild(footTxt);
  let shot = null;
  if (hasGC) {
    shot = el('button', 'btn sm', '拍照 / 描述');
    foot.appendChild(shot);
  }
  card.appendChild(foot);

  const note = el('div', 'note', '');
  card.appendChild(note);

  /* 网页版没有原生桥（App 那边是 `GC.action('mealShot')` 弹原生三选一），
     照「力量」（体态评估）已经在网页上跑通的那条路办：藏一个 file 框，
     选完直接把字节 POST 给服务端，服务端再交给同一个
     `appapi.meal_estimate`。识别口径只有一份，两边结果不会不一样。 */
  const mpick = el('input');
  mpick.type = 'file'; mpick.accept = 'image/*';
  mpick.hidden = true;   // 不写 capture：吃完了再拍的多，得让系统弹出「相机 / 相册」
  card.appendChild(mpick);
  const mrow = el('div', 'mshot');
  /* 不能用 `hidden`：`.mshot{display:flex}` 是作者样式，会盖掉浏览器给
     `[hidden]` 的 display:none——那正是「按钮点了没反应、上传行早就摊在
     卡片上」的原因。要藏就写 display。 */
  if (hasGC) mrow.style.display = 'none';   // App 里由「拍照 / 描述」唤起原生菜单
  const mpicBtn = el('button', 'btn sm', '拍照 / 选图');
  const mtext = el('input');
  mtext.placeholder = '描述吃了什么，如：一碗牛肉面';
  mtext.maxLength = 120;
  const mestBtn = el('button', 'btn primary sm', '估算');
  mrow.appendChild(mpicBtn); mrow.appendChild(mtext); mrow.appendChild(mestBtn);
  card.appendChild(mrow);
  const mbusy = el('div', 'note', '');
  mbusy.hidden = true;
  card.appendChild(mbusy);

  /* 估完直接进「已选」那一条，和点快捷食物是同一条确认/落盘路径：
     网页上不再写第二套「保存」语义，按「记下」走的还是 `submit()`。 */
  function mealEst(blob, text) {
    mbusy.hidden = false;
    mbusy.textContent = blob ? '正在识别食物，约需 5–15 秒…' : '正在估算热量…';
    mpicBtn.disabled = true; mestBtn.disabled = true;
    const opt = {method: 'POST'};
    if (blob) {
      opt.body = blob;
      opt.headers = {'Content-Type': blob.type || 'image/jpeg'};
    } else {
      opt.body = '';
      opt.headers = {'Content-Type': 'application/octet-stream'};
    }
    const q = text ? ('?note=' + encodeURIComponent(text)) : '';
    return fetch('/__meal/est' + q, opt).then(r => r.json()).then(j => {
      mpicBtn.disabled = false; mestBtn.disabled = false;
      if (!j || !j.ok) {
        mbusy.textContent = (j && j.error) || '估算失败，请稍后重试';
        return;
      }
      const items = (j.items || []).filter(x => x && x.name);
      if (!items.length) {
        mbusy.textContent = '未能识别出食物，可补充份量后再试，例如「一碗牛肉面，两个鸡蛋」。';
        return;
      }
      picked.clear();
      quick.querySelectorAll('button').forEach(b => b.classList.remove('on'));
      let kcal = 0;
      items.forEach(it => {
        const kc = Number(it.kcal) || 0;
        kcal += kc;
        picked.set(it.name, {name: it.name, kcal: kc, protein_g: it.protein_g || 0});
      });
      syncBar();
      mbusy.textContent = '已识别 ' + items.length + ' 项 · 约 ' + Math.round(kcal) + ' kcal'
        + (j.note ? '（' + j.note + '）' : '') + '，确认后点击「记下」。';
    }).catch(e => {
      mpicBtn.disabled = false; mestBtn.disabled = false;
      mbusy.textContent = '识别失败：' + ((e && e.message) || '请稍后重试');
    });
  }

  function syncBar() {
    const n = picked.size;
    bar.style.display = n ? '' : 'none';
    if (!n) return;
    let k = 0;
    picked.forEach(it => { k += Number(it.kcal) || 0; });
    sum.textContent = '已选 ' + n + ' 项 · ' + Math.round(k) + ' kcal';
  }

  /* 重画那一行按钮。只露前 10 个：再多就成了一堵墙，编辑面板里有全部。
     新加的排在最前面，所以「加了却看不见」不会发生。 */
  function drawChips() {
    // 名单变了就清空选择：免得「选中的那颗刚被删掉」还留在待记录里
    picked.clear();
    quick.replaceChildren();
    const all = home.quick || [];
    if (!all.length) {
      quick.appendChild(el('span', 'dim small', '还没有快捷食物。'));
    }
    all.slice(0, 10).forEach(q => {
      const b = el('button', null, esc(q.name));
      b.appendChild(el('i', null, String(q.kcal)));
      b.onclick = () => {
        if (picked.has(q.name)) {
          picked.delete(q.name);
          b.classList.remove('on');
        } else {
          picked.set(q.name, {name: q.name, kcal: Number(q.kcal) || 0,
                              protein_g: q.protein_g || 0});
          b.classList.add('on');
        }
        syncBar();
      };
      quick.appendChild(b);
    });
    syncBar();
  }

  function drawPanel() {
    listBox.replaceChildren();
    const all = home.quick || [];
    if (!all.length) {
      listBox.appendChild(el('div', 'note', '列表是空的。上面加一个，或者点「恢复默认」。'));
      return;
    }
    all.forEach(q => {
      const row = el('div', 'qrow');
      row.appendChild(el('span', 'qn', esc(q.name)));
      row.appendChild(el('span', 'qk', (Number(q.kcal) || 0) + ' kcal'));
      const del = el('button', 'qx', '×');
      del.setAttribute('aria-label', '删除 ' + q.name);
      del.onclick = () => quickSend({action: 'remove', name: q.name});
      row.appendChild(del);
      listBox.appendChild(row);
    });
  }

  function apply(items) {
    home.quick = items || [];
    drawChips();
    drawPanel();
  }

  /* 增删都走这一个接口：action=add 时模型估热量（几秒），remove 是瞬时。
     失败把人话放进 tip，不要把「HTTP 500」糊给用户。 */
  function quickSend(body) {
    return fetch('/api/v1/ai/quick', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body)
    }).then(r => r.json()).then(j => {
      if (!j.ok) { ptip.textContent = j.error || '没成功'; return false; }
      apply(j.items || []);
      return true;
    }).catch(e => {
      ptip.textContent = '没成功：' + ((e && e.message) || e);
      return false;
    });
  }

  editBtn.onclick = () => {
    const open = panel.style.display !== 'none';
    panel.style.display = open ? 'none' : '';
    editBtn.textContent = open ? '编辑快捷食物' : '收起';
    if (!open) { drawPanel(); ptip.textContent = '系统会按常见份量自动估算一次热量并保存，之后轻点即可记录。'; }
  };
  doneBtn.onclick = () => {
    panel.style.display = 'none';
    editBtn.textContent = '编辑快捷食物';
  };
  let resetArm = 0;
  resetBtn.onclick = () => {
    if (Date.now() > resetArm) {
      resetArm = Date.now() + 4000;
      resetBtn.textContent = '再点一次确认恢复';
      ptip.textContent = '将恢复为默认的 8 项快捷食物，当前自定义列表会被覆盖。';
      setTimeout(() => { if (Date.now() > resetArm) resetBtn.textContent = '恢复默认'; }, 4200);
      return;
    }
    resetArm = 0;
    resetBtn.textContent = '恢复默认';
    quickSend({action: 'reset'});
  };

  function addFlow() {
    const name = (iname.value || '').trim();
    if (!name || addBtn.disabled) return;
    addBtn.disabled = true; addBtn.textContent = '估算中…';
    ptip.textContent = '正在估算热量…';
    quickSend({action: 'add', name: name}).then(ok => {
      addBtn.disabled = false; addBtn.textContent = '添加';
      if (!ok) return;
      iname.value = '';
      const a = (home.quick || [])[0] || {};
      ptip.textContent = '已添加：' + (a.name || name) + '（约 ' + (a.kcal || '') + ' kcal）';
    });
  }
  addBtn.onclick = addFlow;
  iname.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); addFlow(); } };

  cancel.onclick = () => {
    picked.clear();
    quick.querySelectorAll('button').forEach(b => b.classList.remove('on'));
    syncBar();
  };
  go.onclick = () => {
    const items = Array.from(picked.values());
    if (items.length) submit(items);
  };

  if (shot) shot.onclick = () => { if (window.GC && GC.action) GC.action('mealShot'); };
  mpicBtn.onclick = () => mpick.click();
  mpick.onchange = () => {
    const f = mpick.files && mpick.files[0];
    mpick.value = '';
    if (f) mealEst(f, (mtext.value || '').trim());
  };
  mestBtn.onclick = () => {
    const t = (mtext.value || '').trim();
    if (!t) { mbusy.hidden = false; mbusy.textContent = '先写一句吃了什么'; return; }
    mealEst(null, t);
  };
  mtext.onkeydown = e => {
    if (e.key === 'Enter') { e.preventDefault(); mestBtn.onclick(); }
  };

  function paint(meal) {
    cur = meal || {};
    const kcal = cur.kcal || 0;
    const left = target.kcal ? Math.max(0, target.kcal - kcal) : null;
    meta.textContent = (kcal ? kcal + ' kcal' : '还没记')
      + (left != null ? ' · 还能吃 ' + left : '');
    const its = cur.items || [];
    footTxt.textContent = its.length
      ? its.map(m => ((m.time ? m.time + ' ' : '') + (m.name || ''))).join('，')
      : '快捷食物点一下是选中，按「记下」才记录。';
  }

  function submit(items) {
    note.textContent = '记录中…';
    go.disabled = true;
    return fetch('/api/v1/ai/meal', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({items: items})
    }).then(r => r.json()).then(j => {
      go.disabled = false;
      if (!j.ok) { note.textContent = j.error || '没记上'; return false; }
      paint(j.meal || {});
      picked.clear();
      quick.querySelectorAll('button').forEach(b => b.classList.remove('on'));
      syncBar();
      note.textContent = '已记：' + items.map(x => x.name).join('、');
      if (home) home.meal = j.meal || home.meal;
      return true;
    }).catch(e => {
      go.disabled = false;
      note.textContent = '没记上：' + ((e && e.message) || e);
      return false;
    });
  }

  drawChips();
  paint(cur);

  return {
    card: card,
    /* 营养目标在那份「今日」数据里，它要算 30 天指标；晚到就晚补，
       不挡饮食这一块先出来。 */
    setTarget: today => {
      target = (today || {}).nutrition || {};
      paint(cur);
    }
  };
}

/* ② 今日建议：慢的只有这一张卡。失败也只坏这一张，饮食和页头照样在。
   建议本身缓存进 STATE.advice：切 tab 回来不再花钱重算一遍。 */
function buildAdvice(home) {
  const card = el('div', 'card');
  const head = el('header');
  head.appendChild(el('span', 'eyebrow', '今日建议'));
  const meta = el('span', 'dim small', '');
  head.appendChild(meta);
  card.appendChild(head);

  const body = el('div');
  card.appendChild(body);

  function paint(j) {
    body.replaceChildren();
    meta.textContent = [j.cached ? '已缓存' : '', j.model || '',
      j.elapsed ? j.elapsed + 's' : ''].filter(Boolean).join(' · ');
    if (j.headline) {
      body.appendChild(el('b', 'dhead', esc(j.headline)));
    } else if (!j.focus && !(j.dos || []).length) {
      body.appendChild(el('div', 'note', '暂未生成今日建议，可点击下方重新生成。'));
    }
    if (j.focus) body.appendChild(el('div', 'focus', esc(j.focus)));
    if ((j.dos || []).length) {
      const ul = el('ul', 'list');
      ul.style.marginTop = '9px';
      j.dos.forEach(t => {
        const li = el('li');
        li.appendChild(el('span', 'ic yes', '✓'));
        li.appendChild(el('span', null, esc(t)));
        ul.appendChild(li);
      });
      body.appendChild(ul);
    }
    if ((j.donts || []).length) {
      const ul = el('ul', 'list');
      ul.style.marginTop = '9px';
      j.donts.forEach(t => {
        const li = el('li');
        li.appendChild(el('span', 'ic no', '×'));
        li.appendChild(el('span', null, esc(t)));
        ul.appendChild(li);
      });
      body.appendChild(ul);
    }
    if (j.watch) {
      const w = el('div', 'c-warn');
      w.appendChild(el('span', null, '⚠'));
      w.appendChild(el('span', null, esc(j.watch)));
      body.appendChild(w);
    }
    if (j.why) {
      const d = el('details', 'det');
      d.appendChild(el('summary', null, '为什么这么安排'));
      d.appendChild(el('div', null, esc(j.why)));
      body.appendChild(d);
    }
    const bar = el('div');
    bar.style.marginTop = '10px';
    const b = el('button', 'btn sm', '重新生成');
    b.onclick = () => load(true);
    bar.appendChild(b);
    /* 这条建议有没有用：采纳 / 没用落到记忆层（kind='coach'），周复盘 / 周报卡 /
       年报按同一条链读；表过态就回显，仍可改主意。decision_id 由 /ai/daily 返回。 */
    if (j.decision_id) {
      const st = el('span', 'dim small',
        j.feedback === 'adopted' ? '已采纳'
          : (j.feedback === 'useless' ? '没用' : '这条建议：'));
      st.style.marginLeft = '10px';
      bar.appendChild(st);
      ['adopted', 'useless'].forEach(function (v) {
        if (j.feedback === v) return;
        const bt = el('button', 'btn sm', v === 'adopted' ? '采纳' : '没用');
        bt.style.marginLeft = '6px';
        bt.onclick = async function () {
          bt.disabled = true;
          const r = await api('feedback', {id: j.decision_id, verdict: v});
          if (!r.ok) { st.textContent = r.error || '没记上'; bt.disabled = false; return; }
          j.feedback = v;
          paint(j);
        };
        bar.appendChild(bt);
      });
    }
    body.appendChild(bar);
  }

  async function load(force) {
    if (!force && STATE.advice) { paint(STATE.advice); return; }
    body.replaceChildren();
    const s = el('div', 'sk', '');
    s.style.height = '110px';
    body.appendChild(s);
    const j = await api('daily', {force: !!force});
    if (!j.ok) {
      body.replaceChildren();
      meta.textContent = '';
      body.appendChild(errBox(j, () => load(true)));
      return;
    }
    STATE.advice = j;
    paint(j);
  }

  if (home && home.enabled === false) {
    body.appendChild(errBox({off: true, kind: 'off',
      error: 'AI 教练已关闭。打开后每天给你一句结论和几条具体安排。'}, openSheet));
  } else {
    load(false);
  }
  return card;
}

/* 训练解读：点一下就拿最近一次训练去问模型。
   **2026-11-29 之前这个按钮是空的**：`buildReview` 里写了
   `b.onclick = () => analyzeLast(b, res)`，但 `analyzeLast` 从来没定义过。
   点击抛 ReferenceError，界面上就是「按了没反应」——而且错误在 onclick 里，
   控制台不看根本发现不了。所以这里除了补实现，selftest 也加了「按钮引用的
   函数必须存在」的断言。 */
async function analyzeLast(btn, box) {
  if (btn.disabled) return;
  const label = btn.textContent;
  btn.disabled = true;
  btn.textContent = '分析中…';
  box.replaceChildren(el('div', 'sk', ''));
  const j = await api('activity', {});
  btn.disabled = false;
  btn.textContent = label;
  box.replaceChildren();
  if (!j.ok) {
    box.appendChild(errBox(j, () => analyzeLast(btn, box)));
    return;
  }
  const c = j.ctx || {};
  box.appendChild(el('span', 'dhead', esc(j.title || '训练解读')));
  const bits = [c.date, c.name,
                c.dist_km ? c.dist_km + ' km' : '',
                c.duration_min ? c.duration_min + ' 分钟' : ''].filter(Boolean);
  if (bits.length) box.appendChild(el('div', 'note', esc(bits.join(' · '))));
  if (j.summary) box.appendChild(el('p', 'focus', esc(j.summary)));
  const rows = [['good', '✓', 'ic yes'], ['improve', '↑', 'ic warn']];
  rows.forEach(([key, mark, cls]) => {
    const its = j[key] || [];
    if (!its.length) return;
    const ul = el('ul', 'list');
    ul.style.marginTop = '9px';
    its.forEach(t => {
      const li = el('li');
      li.appendChild(el('span', cls, mark));
      li.appendChild(el('span', null, esc(t)));
      ul.appendChild(li);
    });
    box.appendChild(ul);
  });
  if (j.next) {
    const w = el('div', 'c-warn');
    w.appendChild(el('span', null, '→'));
    w.appendChild(el('span', null, esc(j.next)));
    box.appendChild(w);
  }
  if (j.model) {
    box.appendChild(el('div', 'note',
      esc((j.model || '') + (j.elapsed ? ' · ' + j.elapsed + 's' : ''))));
  }
}

/* ③ 训练解读：按需，一行入口，不占一张卡的位置。 */
function buildReview(home) {
  const card = el('div', 'card');
  const head = el('header');
  head.appendChild(el('span', 'eyebrow', '训练解读'));
  card.appendChild(head);
  const res = el('div');
  const row = el('div', 'mfoot');
  row.appendChild(el('span', 'dim small', '想看看最近这次练得怎么样？'));
  const b = el('button', 'btn sm', '分析最近一次训练');
  b.disabled = !(home && home.enabled);
  b.onclick = () => analyzeLast(b, res);
  row.appendChild(b);
  card.appendChild(row);
  card.appendChild(res);
  return card;
}

async function viewToday(force) {
  const v = $('#view');
  const d = new Date();
  const kick = '教练 · ' + (d.getMonth() + 1) + '-' + d.getDate();
  setHead(kick, '今天', []);

  /* 饮食只依赖本地饮食记录（毫秒），先让它出来。页头那颗恢复度要算 30 天
     指标，慢好几百毫秒——不能让它挡在「随手记一口」前面。 */
  const home = await loadHome();
  const meal = buildMeal(home);
  const weightBlock = buildWeightBlock();   // 原「体重」段控：并进今日页
  const frag = document.createDocumentFragment();
  frag.appendChild(meal.card);
  frag.appendChild(buildAdvice(home));
  frag.appendChild(buildReview(home));
  frag.appendChild(weightBlock.card);
  v.replaceChildren(frag);

  loadStatus().then(today => {
    meal.setTarget(today);
    weightBlock.paint(today);
    const items = (((today || {}).plan || {}).today || {}).items || [];
    const course = items.map(x => x.name).filter(Boolean).join(' · ');
    const rd = (today || {}).readiness || {};
    setHead(kick, course || '今天',
            [rd.score != null ? '恢复度 ' + rd.score : '', rd.verdict || '']);
    if (STATE.jumpWeight) {
      STATE.jumpWeight = false;
      try { weightBlock.card.scrollIntoView({block: 'start'}); } catch (e) { /* 忽略 */ }
    }
  });
}


/* ---------------- 能力评估 ---------------- */
function bindAbility(root) {
  const score = root.querySelector('#abp-score');
  const lvl = root.querySelector('#abp-level');
  const note = root.querySelector('#abp-goal-note');
  root.querySelectorAll('[data-ab-goal]').forEach(b => {
    b.onclick = () => {
      root.querySelectorAll('[data-ab-goal]').forEach(x => x.classList.toggle('on', x === b));
      if (score) score.textContent = b.dataset.score || '—';
      if (note) note.textContent = b.dataset.note || '';
      if (lvl) {
        lvl.textContent = b.dataset.level || '—';
        lvl.className = 'abp-pill ' + (b.dataset.cls || '');
      }
    };
  });
}

async function viewAbility(force) {
  const v = $('#view');
  const seq = (cache.abilitySeq = (cache.abilitySeq || 0) + 1);
  if (cache.ability && !force) {
    if (cache.abilityHead) setHead(cache.abilityHead[0], cache.abilityHead[1], cache.abilityHead[2]);
    v.replaceChildren(cache.ability);
  } else {
    setHead('教练 · 评估', '能力画像', []);
    const sk = el('div', 'card', '');
    sk.appendChild(skeletons(5));
    v.replaceChildren(sk);
  }
  // 手机端活动详情只在点开活动时才抓，旧课大多没明细（5km 连续跑/分圈/
  // 比赛后段缺证据 → 分数偏乐观）。ability.missing>0 就自动调 ability_topup
  // 分批补，补到没缺口/补不动为止；最多 16 轮，切 tab 会取消（seq 变）。
  for (let round = 0; round < 16; round++) {
    if (seq !== cache.abilitySeq) return;
    const j = await api('ability', {});
    if (seq !== cache.abilitySeq) return;
    if (!j.ok) {
      const box = el('div');
      box.appendChild(errBox(j, () => viewAbility(true)));
      v.replaceChildren(box);
      return;
    }
    const head = ['教练 · 评估', '能力画像', [
      j.date ? '数据截至 ' + j.date : '',
      (j.score != null) ? '综合 ' + j.score + ' · ' + (j.level || '') : ''
    ].filter(Boolean)];
    setHead(head[0], head[1], head[2]);
    cache.abilityHead = head;
    const wrap = el('div');
    wrap.innerHTML = j.html || '';
    bindAbility(wrap);
    const missing = Number(j.missing || 0);
    let tip = null;
    if (missing > 0) {
      tip = el('div', 'abp-topup');
      tip.textContent = '历史活动明细补齐中：还差 ' + missing + ' 条…（补完后分数会更新）';
      wrap.insertBefore(tip, wrap.firstChild);
    }
    v.replaceChildren(wrap);
    cache.ability = wrap;
    if (missing <= 0) return;
    const tp = await api('ability_topup', {});
    if (seq !== cache.abilitySeq) return;
    if (!tp || !tp.ok || !(Number(tp.filled) > 0)) {
      const why = (tp && tp.error) ? '：' + tp.error : '';
      const left = Number((tp && tp.remaining) || missing);
      tip.textContent = '还有 ' + left + ' 条历史活动缺明细' + why +
        '（补齐后能力分更准；多为旧课没点开过，同步时也会自动补）';
      return;
    }
  }
}

/* 折线小图：体重块（以及别处按需）用；points 是 [{date, weight}]。 */
function spark(points, key) {
  const W = 320, H = 96, P = 8;
  if (!points || points.length < 2) return el('div', 'note', '至少有两次记录才能看到趋势。');
  const vs = points.map(p => p[key]);
  const min = Math.min(...vs), max = Math.max(...vs);
  const span = (max - min) || 1;
  const x = i => P + i * (W - 2 * P) / (points.length - 1);
  const y = v => H - P - (v - min) / span * (H - 2 * P);
  const d = points.map((p, i) => (i ? 'L' : 'M') + x(i).toFixed(1) + ' ' + y(p[key]).toFixed(1)).join(' ');
  const area = d + ' L' + x(points.length - 1).toFixed(1) + ' ' + (H - P) + ' L' + P + ' ' + (H - P) + ' Z';
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 ' + W + ' ' + H);
  svg.setAttribute('class', 'spark');
  svg.innerHTML =
    '<defs><linearGradient id="g1" x1="0" y1="0" x2="0" y2="1">' +
    '<stop offset="0%" stop-color="#17845F" stop-opacity=".22"/>' +
    '<stop offset="100%" stop-color="#17845F" stop-opacity="0"/></linearGradient></defs>' +
    '<path d="' + area + '" fill="url(#g1)"/>' +
    '<path d="' + d + '" fill="none" stroke="#17845F" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>' +
    '<circle cx="' + x(points.length - 1).toFixed(1) + '" cy="' + y(vs[vs.length - 1]).toFixed(1) +
    '" r="3.2" fill="#17845F"/>';
  return svg;
}

/* ---------------- 体重块（原「体重」段控，并入今日页） ----------------
   曲线来自 /api/v1/today 的 body.series（本地、不依赖模型），解读再异步补
   /ai/weight；没配模型只显示曲线，不显示错误框（曲线本身就有用）。 */
function buildWeightBlock() {
  const card = el('div', 'card');
  const head = el('header');
  head.appendChild(el('span', 'eyebrow', '体重'));
  const meta = el('span', 'dim small', '');
  head.appendChild(meta);
  card.appendChild(head);
  const body = el('div');
  card.appendChild(body);
  let filled = false;

  function paint(today) {
    const b = (today || {}).body || {};
    const ser = (b.series || []).map(p => ({date: p.date, weight: p.kg}));
    if (b.weight != null) {
      meta.textContent = Number(b.weight).toFixed(1) + ' kg'
        + (b.stale_days ? ' · 已 ' + b.stale_days + ' 天没称' : '');
    }
    if (filled) return;
    filled = true;
    if (ser.length >= 2) {
      body.appendChild(spark(ser, 'weight'));
      const foot = el('div', 'mfoot');
      foot.appendChild(el('span', 'dim small',
        (ser[0].date || '—') + ' → ' + (ser[ser.length - 1].date || '—')));
      foot.appendChild(el('span', 'dim small', ser.length + ' 次称重'));
      body.appendChild(foot);
    } else if (b.weight != null) {
      body.appendChild(el('div', 'note',
        '最近体重 ' + Number(b.weight).toFixed(1) + ' kg（至少两次记录才能画趋势）。'));
    } else {
      body.appendChild(el('div', 'note',
        '还没有体重记录。连接体重秤或导入 CSV 后这里会出现曲线。'));
    }
    /* 解读要模型：没开/没配就到此为止，不显示报错（曲线本身已经有用）。 */
    const c = STATE.config || {};
    if (c.ai_enabled === false || !c.configured) return;
    api('weight', {days: 60}).then(j => {
      if (!j.ok) return;
      const box = el('div');
      box.style.marginTop = '10px';
      box.appendChild(el('div', 'c-lvl3', esc(j.summary || '体重趋势')));
      (j.actions || []).forEach(t => box.appendChild(el('div', 'note', '✓ ' + esc(t))));
      (j.cautions || []).forEach(t => box.appendChild(el('div', 'note', '! ' + esc(t))));
      body.appendChild(box);
    });
  }
  return {card: card, paint: paint};
}


/* ---------------- 对话 ---------------- */
/* 快捷问 / 依据芯片名由服务端按语言注入（coachqa.suggestions / ev_label_map），
   不在这里写死——中英文两套 UI 共用一份，规则层改词这里自动跟上。 */
const QUICK = __QUICK__;

/* 历史只在服务端：每次进对话页都拉一遍，页面里的 CHAT 只是渲染缓存。
   以前 CHAT 是唯一存储，切一次 tab 回来就空了。 */
async function loadChatHistory(more) {
  try {
    const off = more ? (STATE.chatLoaded || 0) : 0;
    const j = await api('chat_history', {limit: 80, offset: off});
    if (!j.ok) return;
    const got = (j.messages || []).map(m => ({role: m.role, content: m.content,
      ts: m.ts, ev: (m.evidence && m.evidence.length) ? m.evidence : null,
      lk: m.link || null}));
    CHAT = more ? got.concat(CHAT) : got;
    STATE.chatLoaded = j.offset || CHAT.length;   // 已加载条数，下次翻更早从这继续
    STATE.chatMore = !!j.has_more;
    STATE.digest = j.digest || null;
    STATE.chatTotal = j.total || CHAT.length;
  } catch (e) { /* 拉不到就沿用内存里的，至少别白屏 */ }
}

/* 对话页是整页滚动（不是内层容器），进页面和发完消息都要落到最新一条。
   锚点用底部输入框而不是 body.scrollHeight：后者在布局还没算完时会滚过头，
   真机上表现为「一进来整屏空白」。 */
function chatToBottom() {
  requestAnimationFrame(() => {
    const box = document.querySelector('.composer');
    if (box) box.scrollIntoView({block: 'end'});
  });
}

/* 没配模型时的「对话」：不是去设置模型的死胡同，而是把今天的三条证据
   + 一个动作直接给出来（规则判断，本地就有，与首页同一份 todayapi.evidence）；
   配好模型才出现输入框。 */
const EV_NAME = __EV_NAME__;

/* 一条回答引用的证据：气泡下的小芯片。每颗 chip 的 data-ev / title 是
   Evidence 编号（ev:日期:键），点开溯源或做测试都能对回 todayapi.evidence。 */
function evRow(evs) {
  const wrap = el('div', 'chat-ev');
  wrap.appendChild(el('span', 'eb', '依据'));
  (evs || []).forEach(e => {
    if (!e || !e.key) return;
    const chip = el('span', 'evc', esc((EV_NAME[e.key] || e.key) + ' ' + evText(e)));
    chip.title = e.id || '';
    chip.dataset.ev = e.id || '';
    wrap.appendChild(chip);
  });
  return wrap;
}

function evText(ev) {
  if (!ev || ev.method === 'missing' || ev.value == null) return '—';
  const v = Number(ev.value);
  /* 小数位：<10 的保留两位（负荷比 1.18 不能显示成 1.2），更大的留一位（睡眠 7.03 h） */
  let t = isFinite(v)
    ? (Math.abs(v - Math.round(v)) < 1e-6 ? String(Math.round(v))
       : (Math.abs(v) < 10 ? String(Number(v.toFixed(2))) : v.toFixed(1)))
    : String(ev.value);
  if (ev.unit) t += ' ' + ev.unit;
  if (ev.method === 'estimated') t += '（估）';
  return t;
}

function renderChatLocal(today) {
  const frag = document.createDocumentFragment();
  const card = el('div', 'card');
  const head = el('header');
  head.appendChild(el('span', 'eyebrow', '今天的三条证据'));
  card.appendChild(head);
  const by = {};
  ((today || {}).evidence || []).forEach(e => { if (e && e.key) by[e.key] = e; });
  const want = ['readiness', 'sleep_score', 'sleep_total_h', 'hrv_night',
                'resting_hr', 'load_acwr'];
  const picked = want.filter(k => by[k] && by[k].method !== 'missing'
    && by[k].value != null).slice(0, 3);
  if (picked.length) {
    const ul = el('ul', 'list');
    ul.style.marginTop = '9px';
    picked.forEach(k => {
      const li = el('li');
      li.appendChild(el('span', 'ic yes', '•'));
      li.appendChild(el('span', null, esc((EV_NAME[k] || k) + ' ' + evText(by[k]))));
      ul.appendChild(li);
    });
    card.appendChild(ul);
  } else {
    card.appendChild(el('div', 'note', '今天的数值还没同步上来，同步后这里会列出三条依据。'));
  }
  const dec = (today || {}).decision || {};
  if (dec.action) {
    const a = el('div');
    a.style.marginTop = '10px';
    a.appendChild(el('div', 'c-lvl3', '今天的一个动作'));
    a.appendChild(el('div', 'focus', esc(dec.action)));
    card.appendChild(a);
  }
  frag.appendChild(card);
  return frag;
}

async function viewChat() {
  setHead('教练 · 对话', '问教练', []);
  STATE.chatLoaded = 0;          // 每次进页面都从最新一批重新拉，避免越翻越乱
  const c = STATE.config || {};
  /* 没配模型也照样能问：高频问题走本地规则问答（问 → 证据 → 动作），
     答不了的直说不确定，不再是一句死胡同。 */
  STATE.chatLocal = !!(c.ai_enabled === false || !c.configured);
  if (STATE.chatLocal) await loadStatus();   // 空态要画「今天的三条证据」
  await loadChatHistory(false);
  renderChat();
  chatToBottom();
}

function renderChat() {
  const v = $('#view');
  const frag = document.createDocumentFragment();
  const box = el('div', 'chat');
  if (!CHAT.length) {
    if (STATE.chatLocal) box.appendChild(renderChatLocal(STATE.today || {}));
    const e = el('div', 'empty');
    e.appendChild(el('b', null, STATE.chatLocal ? '直接问我' : '问点什么'));
    e.appendChild(el('div', null, STATE.chatLocal
      ? '没配模型也能问：按今天的证据回答，每个数字下面都挂着依据；配好模型可以自由追问。'
      : '可以问今天怎么练，或结合恢复度、睡眠和体重记录聊聊训练安排。'));
    const q = el('div', 'quick');
    QUICK.forEach(t => {
      const b = el('button', null, esc(t));
      b.onclick = () => send(t);
      q.appendChild(b);
    });
    e.appendChild(q);
    if (STATE.chatLocal) {
      const bar = el('div');
      bar.style.marginTop = '10px';
      const b = el('button', 'btn sm', '配置模型');
      b.onclick = openSheet;
      bar.appendChild(b);
      e.appendChild(bar);
    }
    box.appendChild(e);
  } else {
    if (STATE.chatMore) {
      const more = el('button', 'btn more',
        '加载更早（共 ' + (STATE.chatTotal || 0) + ' 条）');
      more.onclick = async () => { await loadChatHistory(true); renderChat(); };
      box.appendChild(more);
    }
    // 归档过的部分只留一行提示：原文还在服务端，要翻全文走导出，不在气泡里堆
    if (STATE.digest && STATE.digest.text) {
      box.appendChild(el('div', 'msg sys',
        '更早的 ' + (STATE.digest.upto || 0) + ' 条已收进摘要，后面的回答会带上它'));
    }
    CHAT.forEach(m => {
      box.appendChild(el('div', 'msg ' + (m.role === 'user' ? 'u' : 'a'), renderRich(m.content)));
      if (m.role !== 'user' && m.ev && m.ev.length) box.appendChild(evRow(m.ev));
      if (m.role !== 'user' && m.lk && m.lk.href) {
        const a = el('a', 'btn sm chat-lnk', esc(m.lk.label || '打开'));
        a.href = m.lk.href;
        box.appendChild(a);
      }
    });
  }
  frag.appendChild(box);

  const comp = el('div', 'composer');
  const row = el('div', 'row');
  const ta = el('textarea');
  ta.rows = 1; ta.placeholder = '问教练…';
  ta.oninput = () => { ta.style.height = 'auto'; ta.style.height = Math.min(110, ta.scrollHeight) + 'px'; };
  ta.onkeydown = e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(ta.value); } };
  const btn = el('button', 'send', '↑');
  btn.onclick = () => send(ta.value);
  row.appendChild(ta); row.appendChild(btn);
  comp.appendChild(row);
  frag.appendChild(comp);

  v.replaceChildren(frag);
  setTimeout(() => ta.focus(), 80);
}

async function send(text) {
  text = (text || '').trim();
  if (!text || STATE.busy) return;
  STATE.busy = true;
  CHAT.push({role: 'user', content: text});
  renderChat();
  const v = $('#view');
  const think = el('div', 'msg a think', '思考中…');
  v.querySelector('.chat').appendChild(think);

  // 只发这一句：历史存在服务端（data/ai_chat.json），切页面回来还接得上
  const j = await api('chat', {text: text});
  STATE.busy = false;
  if (!j.ok) {
    think.remove();
    CHAT.pop();                      // 没答上就把这句撤回去，避免历史里留个孤立提问
    const box = el('div');
    box.appendChild(errBox(j, () => send(text)));
    v.querySelector('.chat').appendChild(box);
    return;
  }
  CHAT.push({role: 'assistant', content: j.reply,
             ev: (j.evidence && j.evidence.length) ? j.evidence : null,
             lk: j.link || null});
  if (j.archived) await loadChatHistory();   // 刚归档过，摘要变了，顺手刷新
  renderChat();
  chatToBottom();
}

/* ---------------- 设置 ---------------- */
function openSheet() {
  /* 先把抽屉亮出来再填内容：填表万一出错，用户至少还能看到面板，
     错误信息落在 setMsg 里，而不是「点了没反应」。 */
  $('#sheet').classList.add('on');
  try {
    if (STATE.config) fillSheet(STATE.config);
  } catch (e) {
    const m = $('#setMsg');
    if (m) m.textContent = '设置界面加载异常：' + (e && e.message ? e.message : e);
    console.error('fillSheet failed', e);
  }
}
function closeSheet() {
  const s = $('#sheet');
  if (s) s.classList.remove('on');
  // 从 /ai#settings 进来的，关掉抽屉时把 hash 抹掉，刷新不会自动再弹
  if (location.hash === '#settings') history.replaceState(null, '', location.pathname);
}

/* 返回键先问页面：抽屉开着就关掉，返回 true 表示已消费。
   二级页与 tab 之间的回退交给原生统一处理，页面不自己判断层级，
   否则会和 WebView 历史栈叠成「返回在两个界面之间来回跳」。 */
window.__gcBack = function(){
  const s = $('#sheet');
  if (s && s.classList.contains('on')) { closeSheet(); return true; }
  return false;
};

function fillSheet(c) {
  /* 平台额度关着时（资质没办），只留自配 Key：不给一个点了必然报错的入口。
     `platform_quota` 由 public_config 下发，和服务端 AI_PROXY 是同一个决定。 */
  const quota = c.platform_quota !== false;
  shown('#modeSeg', quota);
  const mode = quota ? (c.mode || 'own') : 'own';
  document.querySelectorAll('#modeSeg button').forEach(b =>
    b.classList.toggle('on', b.dataset.m === mode));
  shown('#ownBox', mode === 'own');
  shown('#platBox', mode === 'platform');

  const sel = $('#provider');
  if (!sel.options.length) {
    (c.providers || []).forEach(p => {
      const o = document.createElement('option');
      o.value = p.id; o.textContent = p.label;
      sel.appendChild(o);
    });
  }
  sel.value = c.provider || 'deepseek';
  $('#baseUrl').value = c.base_url_custom ? c.base_url : '';
  $('#baseUrl').placeholder = c.base_url || '';
  $('#model').value = c.model_custom ? c.model : '';
  $('#model').placeholder = c.model || '';
  $('#reasoningEffort').value = c.reasoning_effort || '';
  $('#apiKey').value = '';
  $('#proxyUrl').value = c.proxy || '';
  $('#keyHint').textContent = c.api_key_hint || '无';
  $('#authStyle').value = c.auth_style || '';
  const _authLabel = {bearer: 'Authorization: Bearer', 'x-api-key': 'x-api-key', both: '同时使用两种验证方式'};
  $('#authNote').textContent = c.auth_style
    ? ('已固定使用 ' + (_authLabel[c.auth_style] || c.auth_style) + '（若连接失败可切换其他方式）')
    : ('自动识别（当前使用 ' + (_authLabel[c.auth_effective] || 'Bearer') + '）');
  /* 官方服务地址出厂内置，界面上不再让用户填；只有勾了「自定义」才显示输入框 */
  const auto = c.platform_auto !== false;
  const cb = $('#platCustom');
  if (cb) cb.checked = !auto;
  shown('#platCustomBox', !auto);
  $('#platBase').value = auto ? '' : (c.platform_base || '');
  const svc = $('#platService');
  if (svc) svc.textContent = auto
    ? (c.platform_source === 'server'
        ? '官方服务已内置并已连接，无需填写地址。'
        : '官方服务已内置，无需填写地址。')
    : ('自定义服务地址：' + (c.platform_base || '未填写'));
  $('#platToken').value = '';
  const logged = !!c.has_platform_token;
  shown('#platLogin', !logged);
  shown('#platAcct', logged);
  // 未登录时发码会自动存配置，测试/保存这排按钮只会添乱
  shown('#mainAct', !(mode === 'platform' && !logged));
  $('#setHint').textContent = c.mode === 'platform'
    ? (logged
        ? '平台额度：已登录，每次问答按用量扣费。'
        : '平台额度：服务地址已内置，邮箱 / 手机号登录即可。')
    : '填写密钥后，请求会直接发给你选择的模型服务商。';
  const aiOn = c.ai_enabled !== false;
  document.querySelectorAll('#aiSeg button').forEach(b =>
    b.classList.toggle('on', (b.dataset.on === '1') === aiOn));
  $('#aiSegNote').textContent = aiOn
    ? '关闭后，AI 教练建议、看板点评和饮食照片识别会暂停，设置会保留。'
    : 'AI 已关闭。再次开启时可以继续使用已保存的设置。';

  const p = (c.providers || []).find(x => x.id === sel.value);
  if (p) $('#provNote').textContent = p.note + (p.key_url ? ' · 申请地址 ' + p.key_url : '');

  if (mode === 'platform' && logged) loadBalance();
  else shown('#balBox', false);
}

async function loadBalance() {
  const j = await api('balance', {});
  const box = $('#balBox');
  box.style.display = '';
  if (!j.ok) {
    $('#balNum').textContent = '—';
    $('#balUnit').textContent = '获取失败';
    return;
  }
  $('#balNum').textContent = (j.balance == null ? '—' : Number(j.balance).toFixed(2));
  $('#balUnit').textContent = (j.currency || 'CNY') + (j.name ? ' · ' + j.name : '');
}

function collect() {
  const mode = (document.querySelector('#modeSeg button.on') || {}).dataset?.m || 'own';
  const custom = !!($('#platCustom') && $('#platCustom').checked);
  const p = {
    mode,
    provider: $('#provider').value,
    base_url: $('#baseUrl').value.trim(),
    model: $('#model').value.trim(),
    reasoning_effort: $('#reasoningEffort').value,
    proxy: $('#proxyUrl').value.trim(),
    auth_style: $('#authStyle').value,
    platform_auto: !custom
  };
  if (custom) p.platform_base = $('#platBase').value.trim();
  const k = $('#apiKey').value.trim();
  if (k) p.api_key = k;
  const t = $('#platToken').value.trim();
  if (t) p.platform_token = t;
  return p;
}

async function save() {
  const msg = $('#setMsg');
  msg.textContent = '保存中…';
  const j = await api('config.set', collect());
  if (!j.ok) { msg.textContent = j.error || '保存失败'; return; }
  STATE.config = j; cache.today = null; cache.weight = null;
  msg.textContent = '已保存';
  fillSheet(j);
  refreshSub();
  setTimeout(closeSheet, 400);
}

async function test() {
  const msg = $('#setMsg');
  msg.textContent = '正在调用模型…';
  await api('config.set', collect());       // 先存再测，否则测的是旧配置
  const j = await api('test', {});
  if (j.ok) {
    msg.textContent = '连接正常 · ' + j.model + ' · ' + j.elapsed + 's' +
      (j.reply ? ' → ' + j.reply : '');
    const c = await api('config.get', {});
    if (c.ok) { STATE.config = c; fillSheet(c); }
  } else {
    msg.textContent = (j.error || '连接失败') + (j.kind === 'auth' ? '（密钥无效）' : '');
  }
}

async function sendSms() {
  const msg = $('#setMsg'), note = $('#smsNote'), btn = $('#smsBtn');
  await api('config.set', collect());       // 先存配置（含平台模式/自定义开关），再发码
  note.textContent = '发送中…';
  const j = await api('sms', {account: $('#phoneInput').value.trim()});
  if (!j.ok) { note.textContent = j.error || '发送失败'; return; }
  if (j.dev_code) note.textContent = '【开发模式】验证码 ' + j.dev_code;
  else if (j.channel === 'email') note.textContent = '验证码已发到邮箱，5 分钟内有效（也看下垃圾邮件夹）';
  else note.textContent = '验证码已发送，5 分钟内有效';
  let left = 60;
  btn.disabled = true;
  const t = setInterval(() => {
    btn.textContent = left > 0 ? left + 's' : '重新发送';
    if (left-- <= 0) { clearInterval(t); btn.disabled = false; }
  }, 1000);
}

async function doLogin() {
  const msg = $('#setMsg');
  msg.textContent = '登录中…';
  const j = await api('auth', {account: $('#phoneInput').value.trim(),
                               code: $('#smsCode').value.trim(),
                               device_name: 'RunnerCoach'});
  if (!j.ok) { msg.textContent = j.error || '登录失败'; return; }
  msg.textContent = (j.created ? '注册成功，已赠送试用额度' : '欢迎回来') +
                    ' · ' + (j.phone_masked || '');
  $('#smsCode').value = '';
  const c = await api('config.get', {});
  if (c.ok) { STATE.config = c; fillSheet(c); }
  loadBalance();
}

async function doLogout() {
  const msg = $('#setMsg');
  const j = await api('logout', {});
  if (j.ok) {
    msg.textContent = '已退出登录（余额还在账号上，下次登录找回）';
    $('#platToken').value = '';
    const c = await api('config.get', {});
    if (c.ok) { STATE.config = c; fillSheet(c); }
    $('#balBox').style.display = 'none';
  } else msg.textContent = j.error || '操作失败';
}

async function doRedeem() {
  const code = $('#codeInput').value.trim();
  if (!code) return;
  const note = $('#redeemNote');
  note.textContent = '兑换中…';
  const j = await api('redeem', {code});
  if (!j.ok) { note.textContent = j.error || '兑换失败'; return; }
  note.textContent = '已加 ' + j.added + '，当前余额 ' + j.balance;
  $('#codeInput').value = '';
  loadBalance();
}

let PAY_TIMER = null;                    // 同一时间只轮询一个订单
async function pay(amount) {
  const note = $('#payNote');
  if (PAY_TIMER) { clearInterval(PAY_TIMER); PAY_TIMER = null; }
  note.textContent = '创建订单中…';
  const j = await api('order.create', {amount: Number(amount)});
  if (!j.ok) { note.textContent = j.error || '下单失败'; return; }
  if (j.channel === 'demo') {
    note.textContent = '【测试通道】订单 ' + j.order_id + ' 已创建，等待模拟到账…';
  } else {
    note.textContent = '订单 ' + j.order_id + ' 已创建（¥' + j.amount + '），请在微信中完成支付…';
    if (j.code_url) console.log('code_url:', j.code_url);   // 后续接扫码/APP支付时用
  }
  const oid = j.order_id, t0 = Date.now();
  PAY_TIMER = setInterval(async () => {
    const q = await api('order.query', {order_id: oid});
    if (q.ok && q.status === 'paid') {
      clearInterval(PAY_TIMER); PAY_TIMER = null;
      note.textContent = '支付成功，已到账 ¥' + q.amount + ' · 余额 ¥' + Number(q.balance).toFixed(2);
      loadBalance();
    } else if (q.ok && q.status === 'expired') {
      clearInterval(PAY_TIMER); PAY_TIMER = null;
      note.textContent = '订单已过期，请重新下单';
    } else if (Date.now() - t0 > 5 * 60 * 1000) {
      clearInterval(PAY_TIMER); PAY_TIMER = null;
      note.textContent = '等待超时。若已支付，稍后点「刷新余额」核对';
    } else {
      note.textContent = '等待支付完成…（订单 ' + oid + ' · ' + Math.round((Date.now() - t0) / 1000) + 's）';
    }
  }, 3000);
}

/* ---------------- 壳 ---------------- */
function refreshSub() {
  const c = STATE.config;
  const s = $('#sub');
  if (!c) { s.textContent = ''; return; }
  if (c.ai_enabled === false) { s.textContent = 'AI 已关闭 · 点击右上角设置开启'; return; }
  if (!c.configured) { s.textContent = '尚未配置模型服务 · 点击右上角设置'; return; }
  const mode = c.mode === 'platform' ? '平台额度' : '自配 API 密钥';
  s.textContent = [mode, c.model || '', c.provider_label || ''].filter(Boolean).join(' · ');
}

function switchTab(t) {
  /* 6 段控 → 3 段（今日 / 评估 / 对话）之后：体重块并入今日页；
     /ai#weight 这类旧链接落到今日页并滚到体重块；备赛在赛事页、力量在计划页，
     整页跳转都挪到那两处入口，不再占教练页的段控。 */
  if (t === 'weight') { STATE.jumpWeight = true; t = 'today'; }
  STATE.tab = t;
  cache.abilitySeq = (cache.abilitySeq || 0) + 1;   // 切走就取消上一页的懒补循环
  if (location.hash !== '#' + t) history.replaceState(null, '', '#' + t);
  document.querySelectorAll('#tabs button').forEach(b => b.classList.toggle('on', b.dataset.v === t));
  if (t === 'today') viewToday(false);
  if (t === 'ability') viewAbility(false);
  if (t === 'chat') viewChat();
}

document.querySelectorAll('#tabs button').forEach(b => b.onclick = () => switchTab(b.dataset.v));
$('#gear').onclick = openSheet;
$('#sheetX').onclick = closeSheet;
document.querySelectorAll('#aiSeg button').forEach(b => b.onclick = async () => {
  const on = b.dataset.on === '1';
  if ((STATE.config || {}).ai_enabled === on) return;
  const j = await api('config.set', {ai_enabled: on});
  if (!j.ok) { $('#setMsg').textContent = j.error || '保存失败'; return; }
  STATE.config = j;
  fillSheet(j);
  refreshSub();
  $('#setMsg').textContent = on ? 'AI 已开启' : 'AI 已关闭';
});
/* 清空历史不可逆，所以两步：第一下只换文案，4 秒内再点才真删。
   不用 confirm()——WebView 里有的机型根本不弹，点了像没反应。 */
let clearArm = 0;
const clearBtn = $('#clearChatBtn');
if (clearBtn) clearBtn.onclick = async () => {
  const msg = $('#setMsg');
  if (Date.now() > clearArm) {
    clearArm = Date.now() + 4000;
    clearBtn.textContent = '再点一次确认清空';
    clearBtn.style.color = 'var(--bad)';
    if (msg) msg.textContent = '清空后聊天记录不可恢复（导出包里的那份还在）';
    setTimeout(() => {
      if (Date.now() > clearArm) {
        clearBtn.textContent = '清空对话历史';
        clearBtn.style.color = '';
      }
    }, 4200);
    return;
  }
  clearArm = 0;
  clearBtn.textContent = '清空对话历史';
  clearBtn.style.color = '';
  const j = await api('chat_clear', {});
  CHAT = []; STATE.chatLoaded = 0; STATE.chatMore = false; STATE.digest = null;
  STATE.chatTotal = 0;
  if (msg) msg.textContent = j.ok ? '已清空对话历史' : ('清空失败：' + (j.error || '未知'));
  renderChat();
};
$('#sheet').onclick = e => { if (e.target.id === 'sheet') closeSheet(); };
document.querySelectorAll('#modeSeg button').forEach(b => b.onclick = () => {
  document.querySelectorAll('#modeSeg button').forEach(x => x.classList.remove('on'));
  b.classList.add('on');
  shown('#ownBox', b.dataset.m === 'own');
  shown('#platBox', b.dataset.m === 'platform');
  shown('#mainAct', !(b.dataset.m === 'platform' &&
                      STATE.config && !STATE.config.has_platform_token));
});
$('#provider').onchange = () => {
  const c = STATE.config;
  const p = ((c && c.providers) || []).find(x => x.id === $('#provider').value);
  if (p) {
    $('#provNote').textContent = p.note + (p.key_url ? ' · 申请地址 ' + p.key_url : '');
    $('#baseUrl').value = ''; $('#model').value = '';
    $('#baseUrl').placeholder = p.base_url || '';
    $('#model').placeholder = p.model || '';
  }
};
const platCustom = $('#platCustom');
if (platCustom) platCustom.onchange = () => shown('#platCustomBox', platCustom.checked);
$('#saveBtn').onclick = save;
$('#testBtn').onclick = test;
$('#smsBtn').onclick = sendSms;
$('#loginBtn').onclick = doLogin;
$('#logoutBtn').onclick = doLogout;
$('#balBtn').onclick = loadBalance;
$('#redeemBtn').onclick = doRedeem;
document.querySelectorAll('[data-pay]').forEach(b => b.onclick = () => pay(b.dataset.pay));

(async function boot() {
  const c = await api('config.get', {});
  if (c.ok) STATE.config = c;
  refreshSub();
  const h = (location.hash || '').replace('#', '');
  // 简洁模式下「对话 / 备赛 / 力量」的按钮根本不存在：按 DOM 判断，
  // 别用写死的白名单——否则 hash 指到被关掉的 tab 会白屏。
  const hasBtn = v => !!document.querySelector('#tabs button[data-v="' + v + '"]');
  // 旧链接 /ai#weight 仍可用：落到今日页并滚到体重块
  const start = hasBtn(h) ? h : (h === 'weight' ? 'weight' : 'today');
  switchTab(start);
  if (h === 'settings') setTimeout(openSheet, 200);
  // 首次没配好，直接引导到设置
  if (STATE.config && !STATE.config.configured && !h) setTimeout(openSheet, 700);
})();
"""


def render(state: dict | None = None) -> str:
    """出整页。`state` 预留：将来可以把首屏状态内联，省掉一次往返。"""
    today = dt.date.today().isoformat()
    title = "AI 教练 · RunnerCoach"
    from . import theme as _TH

    _theme_css = _TH.css()
    _theme_bg = _TH.meta_color()
    # 教练页 3 段控（2026-12-24 收口）：今日 / 评估 / 对话。
    # 体重并进今日页的「体重」块；备赛入口在赛事页（/event）；力量训练入口
    # 在计划页（/posture）——它们不再是教练页的段控（6 段控 → 3 段）。
    # 简洁模式只留「今日」：今日页里已经有饮食 / 建议 / 解读 / 体重。
    try:
        from . import appapi as _A

        _simple = _A.simple_mode()
    except Exception:
        _simple = False
    _tabs = [("today", "今日")]
    if not _simple:
        # 评估是本地计算，不依赖模型服务；简洁模式只留今日一个段控。
        _tabs += [("ability", "评估"), ("chat", "对话")]
    _tabs_html = "".join(
        f'<button data-v="{k}"{" class=\"on\"" if i == 0 else ""}>{v}</button>'
        for i, (k, v) in enumerate(_tabs))
    body = BODY.replace("__TABS__", _tabs_html)
    # 对话层的中英文文案：快捷问与依据芯片名从 coachqa 取（单源 + 跟着语言走）
    try:
        from . import coachqa as _CQ

        _js = JS.replace("__QUICK__", json.dumps(_CQ.suggestions(), ensure_ascii=False))
        _js = _js.replace("__EV_NAME__", json.dumps(_CQ.ev_label_map(), ensure_ascii=False))
    except Exception:          # noqa: BLE001 - 规则层坏了不影响整页
        _js = JS.replace("__QUICK__", "[]").replace("__EV_NAME__", "{}")
    # 装饰层：教练页是自包含模板，不走 ui.page()，这里单独注入。
    # 只有主题声明了 ART 才有内容，默认皮肤零开销。
    from . import ornament as _ORN
    from . import theme as _TH

    _orn = _ORN.layer(_TH.current(), "COACH")
    # 圣诞皮肤下加一只现成的 Lottie 圣诞老人（右下角，循环播放）。
    # 其他皮肤不进这个分支，页面大小零影响。
    _lt = ""
    if _TH.current() == "xmas":
        from . import lottie as _LT

        _lt = _LT.player(width=272, right=-48, bottom=-23)
    _orn_css = _ORN.CSS if _orn else ""
    # 评估 tab 的样式（.abp-* 作用域；颜色取主题变量），只在有这个 tab 时注入
    _ab_css = ""
    if any(k == "ability" for k, _ in _tabs):
        try:
            from . import ability as _ABV
            _ab_css = _ABV.CSS
        except Exception:      # noqa: BLE001 - 评估模块坏了不影响其它 tab
            _ab_css = ""
    return I18N.localize_html(f"""<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="{_theme_bg}">
<title>{_h.escape(title)}</title>
<style>{CSS}{_ab_css}{_theme_css}{_orn_css}</style>
</head><body>
{_orn}
{_lt}
{body}
<div style="display:none" id="boot">{_h.escape(json.dumps({"date": today}, ensure_ascii=False))}</div>
<script>{_js}</script>
{I18N.client_js()}
</body></html>""")

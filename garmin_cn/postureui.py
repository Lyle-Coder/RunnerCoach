# -*- coding: utf-8 -*-
"""体态评估页面（/posture）：选动作 → 拍照 → 判读 → 4 周力量方案。

2.1.12 起这一页从 SPA 搬回服务端渲染：全站只有一套页面（`ui.page` 外壳），
不再有「新版 / 旧版」两条界面。视觉照搬上一版（`web/src/pages/Posture.tsx`
+ 体态页那段 CSS），信息层级按 `docs/设计语言.md` §4.11：

    页头（kicker → h1 → 导语 → 胶囊）
    hero（唯一发光点）：结论 + 大数（几处代偿）+ 一个主操作
    二级：选一个动作（本页主工作区）／4 周力量方案
    三级：这次的判读明细、趋势、历史、免责

为什么是独立页面而不是弹层：这一步要拍照、要等模型、要读一份方案，是有
前后顺序的三件事。塞进弹层或对话流里，用户拍完就找不到结果了。

为什么照片走 `<input type=file>` 而不是 data-act 桥接：附件那套只能传进
赛事目录，体态评估要把字节交给 `posture.assess()` 再调模型，路径完全不同。
"""
from __future__ import annotations

import json

from . import posture as P
from . import postureart as ART

STATE = {"ok": "正常", "mild": "轻度", "clear": "明显", "unclear": "看不清"}
QUALITY = {"good": "照片清晰", "usable": "可用", "bad": "照片不合格"}

CSS = """
/* 体态页专用样式：类名统一 pt- 前缀，避免和 ui.CSS 的 .hero/.para/.dot
   撞车（那些是首页的，语义不同）。颜色全用 token，深浅色都不另写。 */
.pt-hero{background:linear-gradient(180deg,var(--surface-2) 0%,var(--surface) 62%);
  box-shadow:var(--e2,var(--glow))}
.pt-hero-row{display:flex;align-items:flex-start;gap:var(--sp-3,12px)}
.pt-hero-main{flex:1 1 auto;min-width:0}
.pt-verdict{display:flex;align-items:center;gap:7px;font-size:20px;
  font-weight:600;letter-spacing:-.2px;line-height:1.25}
.pt-dot{width:7px;height:7px;border-radius:50%;flex:0 0 auto;background:var(--ink-3)}
.pt-dot.ok{background:var(--ok);box-shadow:0 0 10px rgba(63,211,154,.5)}
.pt-dot.warn{background:var(--warn);box-shadow:0 0 10px rgba(245,165,36,.45)}
.pt-dot.bad{background:var(--bad);box-shadow:0 0 10px rgba(242,85,90,.45)}
.pt-para{margin:6px 0 10px;font-size:13px;line-height:1.65;color:var(--ink-2)}
.pt-hn{flex:none;display:flex;flex-direction:column;align-items:flex-end;min-width:56px}
.pt-hn b{font-size:32px;line-height:1;font-weight:650;font-variant-numeric:tabular-nums}
.pt-hn span{margin-top:4px;font-size:11px;color:var(--ink-3)}
.pt-btn-wide{display:block;width:100%;text-align:center;margin-top:14px}
.pt-sec-hd{display:flex;align-items:center;justify-content:space-between;
  gap:8px;margin-bottom:10px}
.pt-sec-hd .pt-eyebrow{font-size:12px;font-weight:600;letter-spacing:1.6px;
  color:var(--ink-3)}
.pt-sec-hd .pt-win{font-size:12px;color:var(--ink-3)}
.pt-pseg{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:4px;
  margin-bottom:6px}
.pt-pseg button{height:44px;display:flex;flex-direction:column;align-items:center;
  justify-content:center;gap:1px;padding:0 2px;border:1px solid transparent;
  border-radius:10px;background:var(--surface-2);color:var(--ink-3);font:inherit}
.pt-pseg button b{font-size:11px;font-weight:600;white-space:nowrap}
.pt-pseg button i{font-style:normal;font-size:11px;
  font-variant-numeric:tabular-nums;opacity:.8}
.pt-pseg button.on{background:var(--surface-3);border-color:var(--line-brand);
  color:var(--brand-ink)}
.pt-pmvs{margin-top:6px}
.pt-pmv+.pt-pmv{border-top:1px solid var(--line)}
.pt-pmv.on{margin:0 -16px;padding:0 16px;border-radius:14px;
  background:var(--surface-2)}
.pt-pmrow{width:100%;display:grid;grid-template-columns:minmax(0,1fr) auto;
  gap:1px 8px;padding:9px 0;border:0;background:none;color:inherit;font:inherit;
  text-align:left}
.pt-pmt{font-size:15px;font-weight:600}
.pt-pmstat{align-self:start;margin-top:3px;padding:2px 8px;
  border:1px solid var(--line);border-radius:999px;font-size:11px;
  color:var(--ink-3);white-space:nowrap}
.pt-pmstat.lv-ok{color:var(--ok);border-color:var(--ok-line)}
.pt-pmstat.lv-mild{color:var(--warn);border-color:var(--warn-line)}
.pt-pmstat.lv-clear{color:var(--bad);border-color:var(--bad-line)}
.pt-pms{grid-column:1/-1;overflow:hidden;font-size:11px;color:var(--ink-3);
  text-overflow:ellipsis;white-space:nowrap}
.pt-pmbody{padding:2px 0 14px}
.pt-pmline{display:flex;gap:8px;margin:8px 0 0;font-size:14px;line-height:1.6;
  color:var(--ink-2)}
.pt-pmline>b{flex:none;width:46px;padding-top:2px;font-size:11px;font-weight:500;
  color:var(--ink-3)}
.pt-partwrap{display:flex;align-items:center;gap:10px;padding:8px 10px;
  border-radius:14px;background:var(--surface-2);border:1px solid var(--line)}
.pt-partwrap .part{flex:none;width:132px;height:96px}
.pt-partwrap>span{font-size:11px;line-height:1.6;color:var(--ink-3)}
.pt-mini{margin-top:10px;border-top:1px solid var(--line);padding-top:8px}
.pt-mini>summary{cursor:pointer;font-size:12px;color:var(--ink-3);list-style:none}
.pt-mini>summary::-webkit-details-marker{display:none}
.pt-mini>summary::before{content:"＋ ";color:var(--brand-ink)}
.pt-mini[open]>summary::before{content:"− "}
.pt-chklist{list-style:none;margin:8px 0 0;padding:0}
.pt-chklist li{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:2px 8px;
  padding:7px 0;border-bottom:1px dashed var(--line)}
.pt-chklist li:last-child{border-bottom:0}
.pt-chklist b{font-size:14px;font-weight:600;color:var(--ink)}
.pt-chklist span,.pt-chklist .rep{font-size:12px;color:var(--ink-3);
  white-space:nowrap;font-variant-numeric:tabular-nums}
.pt-chklist em{grid-column:1/-1;font-style:normal;font-size:11px;line-height:1.55;
  color:var(--ink-3)}
.pt-chklist.solid li{border-bottom:1px solid var(--line)}
.pt-lv{white-space:nowrap}
.pt-lv.lv-ok{color:var(--ok)}
.pt-lv.lv-mild{color:var(--warn)}
.pt-lv.lv-clear{color:var(--bad)}
.pt-lv.lv-unclear{color:var(--ink-3)}
.pt-rcitem{border-bottom:1px solid var(--line);padding:8px 0}
.pt-rcitem:last-of-type{border-bottom:0}
.pt-rcitem>summary{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:2px 8px;
  cursor:pointer;list-style:none}
.pt-rcitem>summary::-webkit-details-marker{display:none}
.pt-rcitem b{font-size:15px;font-weight:600}
.pt-rcitem summary>span{font-size:12px;text-align:right}
.pt-rcitem summary>em{grid-column:1/-1;font-style:normal;font-size:11px;
  color:var(--ink-3)}
.pt-trrow{display:flex;align-items:center;gap:10px;padding:7px 0;
  border-bottom:1px solid var(--line)}
.pt-trrow:last-of-type{border-bottom:0}
.pt-trrow>span{flex:1;min-width:0;font-size:14px;overflow:hidden;
  text-overflow:ellipsis;white-space:nowrap}
.pt-trrow em{font-style:normal;font-size:11px;white-space:nowrap}
.pt-err{margin:10px 0 0;padding:10px 12px;border-radius:10px;font-size:12px;
  line-height:1.6;border-left:3px solid var(--bad);background:var(--bad-soft);
  color:var(--ink-2)}
"""

JS = """<script>
(function(){
  var $ = function(s){ return document.querySelector(s); };
  var $$ = function(s){ return Array.prototype.slice.call(document.querySelectorAll(s)); };
  var cur = '__TAB__';

  /* ---- 分组切换 ---- */
  function showTab(g){
    cur = g;
    $$('.pt-pseg button').forEach(function(b){ b.classList.toggle('on', b.dataset.g === g); });
    var cnt = 0;
    $$('.pt-pmv').forEach(function(el){
      var hide = el.dataset.group !== g;
      el.hidden = hide;
      if (!hide) cnt++;
    });
    var win = $('#moves .pt-win');
    if (win) win.textContent = cnt + ' 项';
  }
  $$('.pt-pseg button').forEach(function(b){
    b.addEventListener('click', function(){ showTab(b.dataset.g); });
  });

  /* ---- 展开某个动作 ---- */
  function reveal(id, scroll){
    var el = document.getElementById('mv-' + id);
    if (!el) return;
    showTab(el.dataset.group);
    $$('.pt-pmv').forEach(function(x){ x.classList.toggle('on', x === el); });
    var body = el.querySelector('.pt-pmbody');
    $$('.pt-pmbody').forEach(function(x){ if (x !== body) x.hidden = true; });
    if (body) body.hidden = false;
    if (scroll) setTimeout(function(){
      el.scrollIntoView({block: 'center', behavior: 'smooth'});
    }, 60);
  }
  $$('.pt-pmrow').forEach(function(btn){
    btn.addEventListener('click', function(){
      var el = btn.closest('.pt-pmv');
      var open = el.classList.contains('on');
      $$('.pt-pmv').forEach(function(x){ x.classList.remove('on'); });
      $$('.pt-pmbody').forEach(function(x){ x.hidden = true; });
      if (!open) reveal(btn.dataset.mv, false);
    });
  });

  /* ---- hero 的一个主操作 ---- */
  $$('[data-pt]').forEach(function(el){
    el.addEventListener('click', function(){
      var v = el.dataset.pt;
      if (v.indexOf('open:') === 0) return reveal(v.slice(5), true);
      if (v.indexOf('scroll:') === 0) {
        var t = document.getElementById(v.slice(7));
        if (t) t.scrollIntoView({block: 'start', behavior: 'smooth'});
        return;
      }
      if (v === 'settings') {
        if (window.GC && GC.action) GC.action('aiSettings');
        else location.href = '/me';
      }
    });
  });

  /* ---- 拍照 / 判读 ---- */
  var err = document.getElementById('pt-err');
  function fail(msg){
    if (!err) return;
    err.hidden = false;
    err.textContent = msg;
    err.scrollIntoView({block: 'center', behavior: 'smooth'});
  }
  $$('[data-pick]').forEach(function(btn){
    var id = btn.dataset.pick;
    var card = document.getElementById('mv-' + id);
    var inp = card && card.querySelector('input[type=file]');
    if (!inp) return;
    btn.addEventListener('click', function(){ inp.click(); });
    inp.addEventListener('change', function(){
      var f = inp.files && inp.files[0];
      inp.value = '';
      if (!f) return;
      if (err) { err.hidden = true; err.textContent = ''; }
      btn.disabled = true;
      var old = btn.textContent;
      btn.textContent = '判读中…';
      var note = card.querySelector('.pt-busy');
      if (note) note.hidden = false;
      fetch('/__posture/assess?move=' + encodeURIComponent(id), {
        method: 'POST', body: f,
        headers: {'Content-Type': f.type || 'image/jpeg'}
      }).then(function(r){ return r.json(); }).then(function(j){
        if (j && j.ok) { location.href = '/posture#mv-' + encodeURIComponent(id); return; }
        fail((j && j.error) || '判读失败');
        btn.disabled = false;
        btn.textContent = old;
        if (note) note.hidden = true;
      }).catch(function(e){
        fail('网络异常：' + e);
        btn.disabled = false;
        btn.textContent = old;
        if (note) note.hidden = true;
      });
    });
  });

  /* ---- 清空（两步确认，不用 confirm：WebView 里有的机型不弹） ---- */
  var clr = document.getElementById('ptClear');
  if (clr) {
    var arm = 0;
    clr.addEventListener('click', function(){
      if (Date.now() > arm) {
        arm = Date.now() + 4000;
        clr.textContent = '再点一次确认清空';
        setTimeout(function(){
          if (Date.now() > arm) clr.textContent = '清空全部记录';
        }, 4200);
        return;
      }
      fetch('/__posture/clear', {method: 'POST'}).then(function(){
        location.href = '/posture';
      }).catch(function(){ location.href = '/posture'; });
    });
  }

  /* ---- 从判读结果跳回来：展开那一项，别让人自己再找 ---- */
  var h = (location.hash || '').replace('#', '');
  if (h.indexOf('mv-') === 0) reveal(h.slice(3), true);
  else showTab(cur);
})();
</script>"""


def _esc(v) -> str:
    from .ui import esc

    return esc(v)


def _chip(t: str, tone: str = "") -> str:
    from .ui import chip

    return chip(t, tone)


def _spark(scores: list[int], w: int = 88, h: int = 22) -> str:
    """迷你折线：横轴是评估次序，纵轴 0/1/2（越上越好）。

    一条十几行的折线，为它引图表库不值；坐标直接算。
    """
    pad = 3
    n = len(scores)
    if n < 2:
        y = pad + (2 - (scores[0] if scores else 0)) * (h - 2 * pad) / 2
        return (f'<svg viewBox="0 0 {w} {h}" width="{w}" height="{h}" '
                f'aria-hidden="true"><circle cx="{w // 2}" cy="{y:.1f}" r="2.4" '
                f'fill="var(--brand-ink)"/></svg>')
    step = (w - 2 * pad) / (n - 1)
    xy = [(pad + i * step, pad + (2 - v) * (h - 2 * pad) / 2)
          for i, v in enumerate(scores)]
    poly = " ".join(f"{x:.1f},{y:.1f}" for x, y in xy)
    dots = "".join(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2" fill="var(--brand-ink)"/>'
                   for x, y in xy)
    return (f'<svg viewBox="0 0 {w} {h}" width="{w}" height="{h}" aria-hidden="true">'
            f'<polyline points="{poly}" fill="none" stroke="var(--brand-ink)" '
            f'stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"/>'
            f'{dots}</svg>')


def _hero(home: dict | None, blocked: bool, judged: int, weak: list,
          unjudged: dict | None, all_judged: bool) -> str:
    """本页唯一的结论与主操作。三段式：结论 / 依据 / 一个动作（§4.16）。"""
    if not home:
        headline, reason = "正在读取体态记录", "读的是本机的判读记录。"
    elif blocked:
        headline = "还差一步：配置模型" if home.get("enabled") else "AI 是关着的"
        reason = ("判读要用你自己的模型服务，填一个 API 密钥就能开始。"
                  if home.get("enabled")
                  else "在「我的 → AI 模型服务」里打开就能用。")
    elif judged == 0:
        headline = "先拍三个动作"
        reason = "一张照片只评一个动作。先拍下肢那三个，代偿最容易看出来。"
    elif weak:
        headline = f"优先练{weak[0]['label']}"
        more = ("还有" + "、".join(w["label"] for w in weak[1:]) + "。"
                if len(weak) > 1 else "")
        reason = more + "四周后重拍对比。"
    else:
        headline, reason = "这几张没发现明显代偿", "可以隔四周再拍同一组动作，看趋势有没有变化。"

    tone = "warn" if weak else ("ok" if judged else "")
    # 大数只在「有结论」时出现：没配模型、还没判读时摆一个「0」没有信息量。
    show_num = bool(home) and not blocked and judged > 0
    if blocked:
        cta, attr = "去设置模型", ' data-pt="settings"'
    elif all_judged:
        cta, attr = "看四周力量方案", ' data-pt="scroll:plan"'
    elif unjudged:
        cta, attr = f"拍下一个：{unjudged['name']}", f' data-pt="open:{unjudged["id"]}"'
    else:
        cta, attr = "去选动作", ' data-pt="scroll:moves"'

    num = (f'<div class="pt-hn"><b>{len(weak)}</b><span>处代偿</span></div>'
           if show_num else "")
    dis = "" if home else " disabled"
    return ('<section class="card pt-hero">'
            '<div class="pt-hero-row"><div class="pt-hero-main">'
            f'<div class="pt-verdict"><i class="pt-dot {tone}"></i>'
            f'{_esc(headline)}</div>'
            f'<p class="pt-para">{_esc(reason)}</p></div>{num}</div>'
            f'<button type="button" class="btn primary pt-btn-wide"{attr}{dis}>'
            f'{_esc(cta)}</button></section>')


def _moves(home: dict | None, done: dict, tab: str) -> str:
    moves = (home or {}).get("moves") or []
    groups = (home or {}).get("groups") or []
    have = {m["group"] for m in moves}
    groups = [g for g in groups if g["id"] in have]

    seg = "".join(
        f'<button type="button" data-g="{g["id"]}"'
        f'{" class=\"on\"" if g["id"] == tab else ""}>'
        f'<b>{_esc(g["label"])}</b><i>{sum(1 for m in moves if m["group"] == g["id"] and m["id"] in done)}'
        f'/{sum(1 for m in moves if m["group"] == g["id"])}</i></button>'
        for g in groups)

    rows = []
    for m in moves:
        r = done.get(m["id"])
        is_hidden = m["group"] != tab
        stat = (f'<span class="pt-pmstat lv-{r["brief"]["level"]}">'
                f'{STATE.get(r["brief"]["level"], "已评")}</span>'
                if r else '<span class="pt-pmstat">未评</span>')
        sub = _esc(r["brief"]["text"] if r else m.get("brief") or "")
        checks = "".join(
            f'<li><b>{_esc(c["label"])}</b><span>{_esc(c["see"])}</span>'
            f'<em>正常：{_esc(c["levels"]["ok"])}｜轻度：{_esc(c["levels"]["mild"])}'
            f'｜明显：{_esc(c["levels"]["clear"])}</em></li>'
            for c in m.get("checks") or [])
        rows.append(
            f'<div class="pt-pmv" '
            f'id="mv-{m["id"]}" data-group="{m["group"]}"{" hidden" if is_hidden else ""}>'
            f'<button type="button" class="pt-pmrow" data-mv="{m["id"]}">'
            f'<span class="pt-pmt">{_esc(m["name"])}</span>{stat}'
            f'<span class="pt-pms">{sub}</span></button>'
            '<div class="pt-pmbody" hidden>'
            + ART.art(m["id"], m.get("group"))
            + f'<p class="pt-pmline"><b>怎么做</b>{_esc(m.get("how"))}</p>'
            f'<p class="pt-pmline"><b>怎么拍</b>{_esc(m.get("shot"))}</p>'
            f'<details class="pt-mini"><summary>看什么（{len(m.get("checks") or [])} 项）'
            f'</summary><ul class="pt-chklist">{checks}</ul></details>'
            f'<button type="button" class="btn primary pt-btn-wide" data-pick="{m["id"]}">'
            f'{"重拍 / 换一张" if r else "拍照 / 选图"}</button>'
            '<p class="note pt-busy" hidden>正在看图，通常 5–15 秒。'
            '这张照片会发给你配置的模型服务。</p>'
            '<input type="file" accept="image/*" capture="environment" hidden>'
            '</div></div>')

    return ('<section class="card" id="moves">'
            '<div class="pt-sec-hd"><span class="pt-eyebrow">选一个动作</span>'
            f'<span class="pt-win">{len([m for m in moves if m["group"] == tab])} 项</span>'
            '</div>'
            f'<div class="pt-pseg">{seg}</div>'
            f'<div class="pt-pmvs">{"".join(rows)}</div>'
            '</section>')


def _plan(home: dict | None, judged: int) -> str:
    plan = (home or {}).get("plan") or {}
    if not plan:
        return ""
    if plan.get("empty"):
        if judged < 3:
            return ""
        tail = ("看不清的项补拍一张更清楚的会更准。"
                if plan.get("unclear") else "想覆盖更全就再拍两三个不同动作。")
        return ('<section class="card"><div class="pt-sec-hd">'
                '<span class="pt-eyebrow">4 周力量方案</span></div>'
                f'<p class="note">这几张里没发现需要专项补的代偿。可以隔四周再拍同一组'
                f'动作对比；{tail}</p></section>')

    weak = plan.get("weak") or []
    chips = "".join(_chip(w["label"], "warn") for w in weak)
    moves = "".join(
        f'<li><b>{_esc(m["name"])}</b><span class="rep">{m["sets"]} × {_esc(m["reps"])}</span>'
        f'<em>{_esc(m.get("why"))}｜{_esc(m.get("cue"))}</em></li>'
        for m in plan.get("moves") or [])
    weeks = "".join(
        f'<li><b>第 {w["wk"]} 周</b><span class="rep">{w["sets"]} × {_esc(w["reps"])}</span>'
        f'<em>{_esc(w.get("note"))}</em></li>'
        for w in plan.get("weeks") or [])
    return ('<section class="card" id="plan">'
            '<div class="pt-sec-hd"><span class="pt-eyebrow">4 周力量方案</span>'
            '<span class="pt-win">每周 2 次</span></div>'
            f'<div class="chips">{chips}</div>'
            f'<ul class="pt-chklist solid">{moves}</ul>'
            '<details class="pt-mini"><summary>四周怎么加量</summary>'
            f'<ul class="pt-chklist">{weeks}</ul></details>'
            '<p class="note">第 4 周重拍同样的动作做对比，趋势会记在下面。'
            '练的时候动作质量优先于重量。</p></section>')


def _detail(home: dict | None, label_of: dict, judged: int) -> str:
    if not judged:
        return ""
    cur = (home or {}).get("current") or []
    plan = (home or {}).get("plan") or {}
    unclear = plan.get("unclear")
    road = f"看不清 {unclear} 处" if unclear else "已全部看清"
    items = []
    for r in cur:
        checks = "".join(
            f'<li><b>{_esc(label_of.get(cid, cid))}</b>'
            f'<span class="pt-lv lv-{v.get("state", "")}">'
            f'{STATE.get(v.get("state", ""), v.get("state", ""))}</span>'
            f'<em>{_esc(v.get("evidence") or "—")}</em></li>'
            for cid, v in (r.get("checks") or {}).items())
        note = ""
        if r.get("observed"):
            note += f'<p class="note">模型看到：{_esc(r["observed"])}</p>'
        if r.get("via") == "states":
            note += '<p class="note">这张只拿回了状态，没有判读依据。</p>'
        items.append(
            f'<details class="pt-rcitem"><summary><b>{_esc(r["name"])}</b>'
            f'<span class="pt-lv lv-{r["brief"]["level"]}">'
            f'{_esc(r["brief"]["text"])}</span>'
            f'<em>看清 {_esc(r.get("coverage"))} · '
            f'{_esc(QUALITY.get(r.get("shot_quality", ""), r.get("shot_quality") or ""))}'
            f'</em></summary><ul class="pt-chklist">{checks}</ul>{note}</details>')
    return ('<section class="card"><div class="pt-sec-hd">'
            '<span class="pt-eyebrow">这次的判读</span>'
            f'<span class="pt-win">{judged} 项 · {road}</span></div>'
            + "".join(items) + '</section>')


def _trend(home: dict | None) -> str:
    tr = (home or {}).get("trend") or []
    if not tr:
        return ""
    rows = []
    for t in tr:
        pts = t.get("points") or []
        if not pts:
            continue
        first, last = pts[0].get("score", 0), pts[-1].get("score", 0)
        if last < first:
            tag, cls = "改善", "lv-ok"
        elif last > first:
            tag, cls = "变差", "lv-clear"
        else:
            tag, cls = "持平", "lv-unclear"
        rows.append(f'<div class="pt-trrow"><span>{_esc(t["label"])}</span>'
                    f'{_spark([p.get("score", 0) for p in pts])}'
                    f'<em class="pt-lv {cls}">{last}/2 · {tag}</em></div>')
    return ('<details class="card fold"><summary>四周复测的趋势'
            f'（{len(tr)} 项）</summary>' + "".join(rows) +
            '<p class="note">0 正常，1 轻度，2 明显。同一个动作隔四周再拍，看这条线。</p>'
            '</details>')


def _history(home: dict | None) -> str:
    hist = (home or {}).get("history") or []
    if not hist:
        return ""
    rows = "".join(
        f'<li><b>{_esc(h.get("name") or h.get("move") or "")}</b>'
        f'<span class="pt-lv lv-{(h.get("brief") or {}).get("level", "")}">'
        f'{_esc((h.get("brief") or {}).get("text") or "")}</span>'
        f'<em>{_esc(h.get("at") or "")}</em></li>'
        for h in hist)
    return ('<details class="card fold"><summary>历史记录'
            f'（最近 {len(hist)} 次）</summary>'
            f'<ul class="pt-chklist">{rows}</ul>'
            '<button class="btn sm" type="button" id="ptClear">清空全部记录</button>'
            '<p class="note">清空只删本机的判读记录（照片本来就没存）。'
            '清空后趋势线也会一起消失。</p></details>')


def summary_html(results: list[dict]) -> str:
    """兼容 `/__posture/plan`：把一批判读结果合成一份方案 HTML。

    页面现在是整体服务端渲染（判读完 reload），这个接口只为不打断旧调用方
    保留；它和页面用的是同一个 `_plan()`，不会出现两份口径。
    """
    if not results:
        return '<p class="note">还没有判读结果。上面选一个动作拍一张就行。</p>'
    out = _plan({"plan": P.plan(results)}, len(results))
    return out or '<p class="note">这些照片里没发现需要专项补的代偿。</p>'


def render(web: bool = False) -> str:
    from . import native as N
    from . import ui

    home: dict | None = None
    err = ""
    try:
        d = N.posture_home()
        home = d if d.get("ok") else None
        if not d.get("ok"):
            err = d.get("error") or "读不到体态记录"
    except Exception as e:      # noqa: BLE001 - 配置坏了也要能打开这页
        err = f"{type(e).__name__}: {e}"

    moves = (home or {}).get("moves") or []
    cur = (home or {}).get("current") or []
    done = {r["move"]: r for r in cur}
    label_of = {c["id"]: c["label"] for m in moves for c in m.get("checks") or []}
    plan = (home or {}).get("plan") or {}
    weak = plan.get("weak") or []
    total, judged = len(moves), len(cur)
    all_judged = total > 0 and judged >= total
    unjudged = next((m for m in moves if m["id"] not in done), None)
    blocked = bool(home) and (not home.get("enabled") or not home.get("configured"))
    tab = next((m["group"] for m in moves), "lower")

    # 隐私说明必须真的出现在页面上：`ui.page` 的页脚只留品牌行，不再渲染
    # 调用方的长句，原先只挂在 foot= 上等于没写（2026-12-25 核对）。
    _privacy = ("照片会先传到你自己的这台服务器，再发给你配置的模型服务商做"
                "判读；两边都不保存原图，只留评估结果。"
                if web else
                "照片会发给你自己配置的模型服务商做判读（不经过 RunnerCoach "
                "的服务器）。照片不会保存在本机，评估结果可在历史记录中查看。")
    _privacy_html = (f'<p class="note" style="padding:0 4px 8px">{_privacy}</p>')

    if home is None:
        body = ('<section class="card"><b>暂时无法读取体态评估数据</b>'
                '<p class="note">请先确认已完成模型服务配置，稍后重试。</p></section>')
        if err:
            body += f'<div class="pt-err">{_esc(err)}</div>'
    else:
        body = (_hero(home, blocked, judged, weak, unjudged, all_judged)
                + _moves(home, done, tab)
                + '<div class="pt-err" id="pt-err" hidden></div>'
                + _plan(home, judged)
                + _detail(home, label_of, judged)
                + _trend(home) + _history(home)
                + '<p class="note" style="padding:0 4px 8px">判读只能看「对齐关系」，'
                  '看不出疼不疼，也不给度数。有疼痛或旧伤请找医生或康复师；'
                  '这里的方案是通用的力量训练，不针对伤病。</p>'
                  + _privacy_html)

    chips = ("".join([_chip(f"已评 {judged}/{total}"),
                      _chip((home or {}).get("model") or "模型未设置"),
                      _chip("照片不保存" if web else "照片不存本机")])
             if home else _chip("服务器记录" if web else "本机记录"))
    js = JS.replace("__TAB__", tab) if home else ""
    return ui.page("教练 · 体态评估", "体态评估",
                   "拍一张照片，看一个动作的代偿。照片只用于这次判读。",
                   body + js, chips,
                   # 这句必须改：默认文案说「不上传任何第三方」，但判读要把照片
                   # 发给用户自己配的模型服务商。页面不能骗人。
                   # 网页版多一跳：照片先传到你自己的服务器，再从那里发出去
                   # ——照抄 App 那句「不经过服务器」就是假话。
                   foot=_privacy,
                   back=("AI 教练", "/app/ai" if web else "/ai"), css=CSS)

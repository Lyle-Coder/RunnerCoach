# -*- coding: utf-8 -*-
"""「我的跑者」页面：每个用户自己创造像素跑者形象。

- 上面一块舞台展示当前形象（72×86 像素图按 6× 最近邻放大，image-rendering:
  pixelated 保像素块，和年报里的小人完全同一套数据）。
- 下面 8 组选项（肤色 / 发色 / 背心 / 短裤 / 跑鞋 / 帽子 / 墨镜 / 号码布），
  点一下即保存：有 JS 时 `fetch` 提交并原地换图（不刷新、不跳回顶部）；
  没有 JS 时退化为普通表单 POST（303 回本页）。
- 保存位置 `HOME/data/runner.json`（`runnerart.save`），`yearart.runner()` 读它，
  所以年报封面 / 结尾屏 / 一图流会自动跟随，不用另点「应用」。
"""
from __future__ import annotations

from . import runnerart as RA

CSS = """
.rnr-stage{position:relative;margin-top:6px;padding:18px 16px 14px;
  border-radius:18px;border:1px solid var(--line);overflow:hidden;
  background:radial-gradient(120% 92% at 50% 0%,var(--surface-3,#1B2A43) 0%,var(--surface,#0E1624) 72%);
  display:flex;flex-direction:column;align-items:center}
.rnr-stage:before{content:"";position:absolute;inset:0;pointer-events:none;
  background:radial-gradient(58% 46% at 50% 64%,rgba(88,120,255,.22),transparent 72%)}
.rnr-pv{position:relative;z-index:1;display:flex;align-items:flex-end;
  justify-content:center;min-height:258px}
.rnr-pv img{display:block;image-rendering:pixelated;
  filter:drop-shadow(0 12px 18px rgba(0,0,0,.45))}
.rnr-floor{position:relative;z-index:1;width:72%;height:1px;margin-top:6px;
  background:linear-gradient(90deg,transparent,rgba(255,255,255,.22),transparent)}
.rnr-cap{position:relative;z-index:1;text-align:center;margin-top:10px}
.rnr-cap b{display:block;font-size:14px;font-weight:600;line-height:1.4;
  color:var(--ink,#EDF3FA)}
.rnr-cap span{display:block;margin-top:2px;font-size:11px;line-height:1.4;
  color:var(--ink-3,#8296AE)}
.rnr-msg{min-height:18px;margin:8px 2px 0;font-size:12px;line-height:1.5;
  color:var(--ink-3,#8296AE)}
.rnr-list{display:flex;flex-direction:column;gap:12px;margin-top:2px}
.rnr-grp{display:flex;flex-direction:column;gap:7px}
.rnr-gl{display:flex;align-items:center;gap:6px;font-size:12px;line-height:1.4;
  color:var(--ink-3,#8296AE)}
.rnr-gl em{font-style:normal;font-size:11px;color:var(--ink);font-weight:500;
  font-variant-numeric:tabular-nums}
.rnr-opts{display:flex;flex-wrap:wrap;gap:8px}
.rnr-opt{display:inline-flex;align-items:center;gap:6px;min-height:38px;
  padding:8px 12px;border-radius:999px;border:1px solid var(--line);
  background:var(--surface,#0E1624);color:var(--ink-2,#A6B8CD);
  font:inherit;font-size:12px;font-weight:500;line-height:1.2;cursor:pointer;
  -webkit-tap-highlight-color:transparent}
.rnr-opt:active{transform:scale(.97)}
.rnr-opt.on{border-color:var(--line-brand);background:var(--brand-soft);
  color:var(--ink,#EDF3FA);font-weight:600}
.rnr-opt i{display:block;width:12px;height:12px;border-radius:50%;flex:0 0 auto;
  border:1px solid rgba(255,255,255,.22);box-sizing:border-box}
.rnr-opt i.rnr-none{background:transparent;border-color:var(--line-strong);
  border-style:dashed}
.rnr-foot{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-top:4px}
.rnr-foot .btn{min-height:40px}
.rnr-tip{margin:10px 2px 0;font-size:12px;line-height:1.6;
  color:var(--ink-3,#8296AE)}
"""

_JS = """
<script>(function(){
var box=document.getElementById('rnr'); if(!box) return;
box.addEventListener('click',function(ev){
  var b=(ev.target&&ev.target.closest)?ev.target.closest('button[data-k]'):null;
  if(!b||!b.form) return;
  ev.preventDefault();
  var form=b.form;
  var body='key='+encodeURIComponent(b.dataset.k)+'&val='+encodeURIComponent(b.dataset.v);
  fetch(form.getAttribute('action'),{method:'POST',
    headers:{'Content-Type':'application/x-www-form-urlencoded','X-Requested-With':'fetch'},
    body:body}).then(function(r){return r.json();}).then(function(j){
      var m=document.getElementById('rnr-msg');
      if(!j||!j.ok){ if(m&&j&&j.error) m.textContent=j.error; return; }
      var im=document.getElementById('rnr-pv');
      if(im&&j.png) im.src='data:image/png;base64,'+j.png;
      form.querySelectorAll('button[data-k]').forEach(function(x){
        x.classList.toggle('on',x===b);
      });
      if(m) m.textContent='已保存，年报里的小人已经换好了';
  }).catch(function(){
    var h=document.createElement('input');h.type='hidden';h.name='val';h.value=b.dataset.v;
    form.appendChild(h);form.submit();
  });
});
})();</script>
"""


def _swatch(key: str, c: dict) -> str:
    """小圆点：主色 + 点缀色；「不戴」类选项给一个虚线空圈。

    体型 / 发型是文字选项（没有单色可点），不画圆点。
    """
    if key in ("gender", "style"):
        return ""
    cols: list[str] = []
    if key == "shoes":
        cols = [c["shoe"], c["sole"]]
    elif key == "cap" and c["id"] != "none":
        cols = [c["cap"]]
    elif key == "glasses" and c["id"] != "off":
        cols = [c["gl"]]
    elif key == "bib" and c["id"] == "on":
        cols = [c["bib"]]
    elif key in ("skin", "hair", "top", "shorts"):
        cols = [c.get({"skin": "skin", "hair": "hair", "top": "top",
                       "shorts": "shorts"}[key])]
    if not cols:
        return '<i class="rnr-none"></i>'
    return "".join(f'<i style="background:{x}"></i>' for x in cols)


def _chips(key: str, choices, cur_val: str) -> str:
    out = []
    for c in choices:
        on = c["id"] == cur_val
        out.append(
            f'<button type="submit" class="rnr-opt{" on" if on else ""}" '
            f'name="val" value="{ui_esc(c["id"])}" '
            f'data-k="{ui_esc(key)}" data-v="{ui_esc(c["id"])}" '
            f'aria-pressed="{"true" if on else "false"}">'
            f'{_swatch(key, c)}<span>{ui_esc(c["name"])}</span></button>')
    return "".join(out)


def ui_esc(s) -> str:
    from . import ui as U

    return U.esc(s)


def page(web: bool = False, msg: str = "") -> str:
    from . import ui as U

    spec = RA.current()
    action = "/app/runner" if web else "/__runner"
    cur_name = {key: {c["id"]: c["name"] for c in choices}[spec[key]]
                for key, _label, choices in RA.GROUPS}
    groups = []
    for key, label, choices in RA.GROUPS:
        groups.append(
            f'<form class="rnr-grp" method="post" action="{action}" data-g="{key}">'
            f'<input type="hidden" name="key" value="{key}">'
            f'<div class="rnr-gl">{ui_esc(label)}<em>{ui_esc(cur_name[key])}</em></div>'
            f'<div class="rnr-opts">{_chips(key, choices, spec[key])}</div></form>')
    pv = (f'<img id="rnr-pv" alt="我的跑者形象" width="216" height="258" '
          f'style="image-rendering:pixelated" '
          f'src="data:image/png;base64,{RA.png_b64(spec)}">')
    body = (
        '<div id="rnr">'
        '<section class="rnr-stage">'
        f'<div class="rnr-pv">{pv}</div>'
        '<div class="rnr-floor"></div>'
        '<div class="rnr-cap"><b>我的跑者</b>'
        '<span>年报封面 · 结尾屏 · 一图流 · 都换成这一身</span></div>'
        '</section>'
        f'<div class="rnr-msg" id="rnr-msg" aria-live="polite">{ui_esc(msg)}</div>'
        '<div class="rnr-list">' + "".join(groups) + '</div>'
        '<form class="rnr-foot" method="post" action="' + action + '">'
        '<input type="hidden" name="key" value="reset">'
        '<input type="hidden" name="val" value="1">'
        '<button class="btn" type="submit">恢复默认形象</button>'
        '<a class="btn" href="' + ("/app/me" if web else "/me") + '">回到我的</a>'
        '</form>'
        '<p class="rnr-tip">点一下就保存。改过的形象会出现在年报的封面、结尾屏和'
        '年度总成绩单一图流里。</p>'
        + _JS +
        '</div>')
    return U.page("RUNNER · 我的跑者", "我的跑者",
                  "挑一身自己的装备，年报里的小人就会跟着换装",
                  body, back=("返回我的", "/me"), css=CSS)

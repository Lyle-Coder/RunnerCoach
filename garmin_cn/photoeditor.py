# -*- coding: utf-8 -*-
"""照片海报编辑器页（本机 WebView 打开）：拖动/吸附、换组件、调样式、裁切。

页面只做布局与交互；数值/曲线 HTML 由服务端 `photocard.editor_payload`
注入（INNER），改脱敏档位时向 `/photo_share/widgets` 取同一份口径的新 HTML。
「完成」：先存布局 POST `/__photo_share/layout`，再调原生桥
`GC.action('photoPoster:<aid>:<privacy>')` 出图；桌面/浏览器里没有 GC 时
跳到 `/photo-share/export?aid=` 预览成图。
"""
from __future__ import annotations

import json

from . import photocard as PC


_CHROME_CSS = r"""
html,body{margin:0;height:100%;background:#05080D}
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif;color:#EDF3FA}
button{font:inherit;color:inherit;border:0;background:none;cursor:pointer}
a{color:inherit;text-decoration:none}
:root{
  --bg:#070B12;--surface:#0E1624;--surface-2:#141F32;--surface-3:#1B2A43;
  --ink:#EDF3FA;--ink2:#B9C7D9;--ink3:#8296AE;
  --line:rgba(255,255,255,.08);--line-strong:rgba(255,255,255,.16);
  --brand:#3B82F6;--brand-soft:rgba(59,130,246,.16);--warn:#FFC66B;
}
.app{width:100%;max-width:520px;margin:0 auto;min-height:100vh;background:var(--bg);
  display:flex;flex-direction:column;position:relative}
.topbar{display:flex;align-items:center;gap:8px;height:54px;padding:0 12px;
  border-bottom:1px solid var(--line);flex:0 0 auto}
.topbar .icon-btn{width:44px;height:44px;font-size:26px;line-height:1;color:var(--ink2);
  display:flex;align-items:center;justify-content:center;border-radius:12px}
.topbar .ttl{flex:1;min-width:0;display:flex;flex-direction:column;line-height:1.25}
.topbar .ttl b{font-size:15px;font-weight:600;letter-spacing:.01em}
.topbar .ttl span{font-size:11px;color:var(--ink3);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.topbar .ghost{height:36px;padding:0 10px;border-radius:10px;color:var(--ink3);font-size:14px}
.topbar .ghost:active{background:var(--surface-2)}
.topbar .primary{height:34px;padding:0 16px;border-radius:999px;background:var(--ink);
  color:#0A1018;font-size:13px;font-weight:600}
.work{flex:1;min-height:0;display:flex;flex-direction:column;padding:12px 14px 6px;justify-content:center}
.stagewrap{position:relative;width:100%;border-radius:14px;overflow:hidden;
  box-shadow:0 12px 40px rgba(0,0,0,.45);background:#0B1018;flex:0 0 auto}
.stage{position:absolute;left:0;top:0;width:1080px;height:1350px;transform-origin:top left;
  touch-action:none;user-select:none}
.w{cursor:grab;touch-action:none}
.w:active{cursor:grabbing}
.w.sel{outline:2px solid rgba(255,255,255,.92);outline-offset:12px;border-radius:4px;
  box-shadow:0 0 0 1px rgba(0,0,0,.35)}
.w.sel.style-glass{outline-offset:8px}
.w .txt.ph{opacity:.45}
.holo{position:absolute;inset:0;pointer-events:none;z-index:2}
.holo svg{display:block;width:1080px;height:1350px}
.holoCross{position:absolute;left:398px;top:861px;width:216px;height:216px;margin:-108px 0 0 -108px;
  border-radius:50%;border:2px dashed rgba(234,253,255,.92);z-index:4;display:none;pointer-events:none;
  box-shadow:0 0 0 1px rgba(0,0,0,.35),0 0 26px rgba(127,233,255,.45)}
body.holoMode.cropping .holoCross{display:block}
body.holoMode .cropgrid{display:none}
.holoCross::before,.holoCross::after{content:"";position:absolute;background:rgba(234,253,255,.9);pointer-events:none}
.holoCross::before{left:50%;top:-34px;bottom:-34px;width:2px;margin-left:-1px}
.holoCross::after{top:50%;left:-34px;right:-34px;height:2px;margin-top:-1px}
.holoCross b{position:absolute;left:50%;top:50%;width:10px;height:10px;margin:-5px 0 0 -5px;
  border-radius:50%;background:#FFD08A;box-shadow:0 0 12px rgba(255,208,138,.9)}
.hgrid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:7px 8px}
.hcell{display:flex;flex-direction:column;gap:1px;font-size:10.5px;color:var(--ink3);min-width:0}
.hcell .hrow{display:flex;align-items:center;justify-content:space-between;gap:4px}
.hcell .hrow span:first-child{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.hcell input[type=range]{width:100%;accent-color:#63e8ff;height:18px;margin:0}
.hcell .hv{color:var(--ink2);font-variant-numeric:tabular-nums;flex:0 0 auto}
.htogs{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}
.htog{display:inline-flex;align-items:center;gap:5px;font-size:11px;color:var(--ink2);
  border:1px solid var(--line);border-radius:999px;padding:4px 9px;background:var(--surface-2)}
.htog input{accent-color:#63e8ff;margin:0}
body.holoMode .app{padding-bottom:72px}
.cropgrid{position:absolute;inset:0;pointer-events:none;opacity:0;transition:opacity .15s;z-index:3}
body.cropping .cropgrid{opacity:1}
.cropgrid i{position:absolute;background:rgba(255,255,255,.42)}
.cropgrid i.v{top:0;bottom:0;width:1px}
.cropgrid i.h{left:0;right:0;height:1px}
body.cropping .widgets,body.cropping .scrim{opacity:.12}
body.cropping .stage{cursor:move}
.emptyPhoto{position:absolute;inset:0;z-index:5;display:flex;flex-direction:column;
  align-items:center;justify-content:center;gap:20px;background:
  radial-gradient(80% 60% at 50% 40%,rgba(59,130,246,.16),rgba(11,16,24,0) 70%),#0B1018}
.emptyPhoto b{font-size:52px;font-weight:600}
.emptyPhoto span{font-size:30px;color:rgba(237,243,250,.66)}
.emptyPhoto button{height:88px;padding:0 42px;border-radius:999px;background:#EDF3FA;
  color:#0A1018;font-size:34px;font-weight:600;margin-top:8px}
.ctxbar{flex:0 0 auto;min-height:0;overflow:hidden;transition:min-height .15s;border-top:1px solid transparent}
.ctxbar.on{min-height:52px;border-top-color:var(--line);margin-top:10px}
.ctxfix{display:flex;align-items:center;gap:8px;padding:8px 2px 0;flex-wrap:nowrap;overflow-x:auto}
.ctxfix .nm{font-size:13px;font-weight:600;margin-right:2px;white-space:nowrap}
.seg{display:inline-flex;background:var(--surface);border:1px solid var(--line);border-radius:10px;padding:2px;flex:0 0 auto}
.seg button{height:30px;min-width:32px;padding:0 8px;border-radius:8px;font-size:12px;color:var(--ink3)}
.seg button.on{background:var(--surface-3);color:var(--ink)}
.ctxfix .del{margin-left:auto;height:32px;padding:0 10px;border-radius:9px;
  color:#FF9D9D;font-size:12px;border:1px solid rgba(255,120,120,.25);flex:0 0 auto}
.tray{flex:0 0 auto;background:var(--surface);border-top:1px solid var(--line);margin-top:0}
.tabs{display:flex;height:46px;border-bottom:1px solid var(--line)}
.tabs button{flex:1;font-size:13px;color:var(--ink3);position:relative}
.tabs button.on{color:var(--ink);font-weight:600}
.tabs button.on::after{content:"";position:absolute;left:50%;bottom:0;width:22px;height:2px;
  margin-left:-11px;border-radius:2px;background:var(--ink)}
.panel{padding:12px 14px 14px;min-height:122px}
.prow{display:flex;align-items:center;gap:8px;margin-bottom:10px}
.prow:last-child{margin-bottom:0}
.plabel{font-size:12px;color:var(--ink3);width:48px;flex:0 0 auto;letter-spacing:.04em}
.chips{display:flex;flex-wrap:wrap;gap:8px;flex:1;min-width:0}
.chip{height:36px;padding:0 13px;border-radius:999px;border:1px solid var(--line);
  background:var(--surface-2);color:var(--ink2);font-size:12.5px;display:inline-flex;
  align-items:center;gap:6px;white-space:nowrap;transition:background .15s,border-color .15s,color .15s}
.chip.on{background:var(--brand-soft);border-color:rgba(96,165,250,.5);color:#EAF3FF}
.chip.on::before{content:"";width:6px;height:6px;border-radius:50%;background:#7DD3FC}
.chip.disabled{opacity:.38}
.chip:active{transform:scale(.97)}
.pillbtn{height:36px;padding:0 14px;border-radius:999px;border:1px solid var(--line-strong);
  background:var(--surface-2);color:var(--ink);font-size:12.5px;display:inline-flex;
  align-items:center;gap:6px;white-space:nowrap}
.pillbtn.on{background:#EAF3FF;color:#0A1018;border-color:#EAF3FF;font-weight:600}
.pillbtn:active{transform:scale(.97)}
.tplgrid{display:grid;grid-template-columns:1fr 1fr;gap:8px;max-height:212px;
  overflow-y:auto;-webkit-overflow-scrolling:touch;padding-bottom:2px;
  grid-auto-rows:max-content;align-content:start}
.tplgrid.hscroll{display:flex;overflow-x:auto;overflow-y:hidden;max-height:none;gap:8px;padding-bottom:4px;align-items:flex-start}
.tplgrid.hscroll .tplcard{flex:0 0 148px;min-height:56px}
.tplcard{text-align:left;border:1px solid var(--line);background:var(--surface-2);
  border-radius:12px;padding:7px 10px;display:flex;flex-direction:column;gap:2px;
  min-height:54px;transition:background .15s,border-color .15s}
.tplcard b{font-size:12.5px;font-weight:600;color:var(--ink2)}
.tplcard span{font-size:10.5px;color:var(--ink3);line-height:1.4}
.tplcard.on{border-color:rgba(96,165,250,.55);background:var(--brand-soft)}
.tplcard.on b{color:#EAF3FF}
.tplcard:active{transform:scale(.98)}
.tpltag{display:inline-block;margin-left:6px;padding:0 4px;border:1px solid rgba(96,165,250,.45);
  border-radius:4px;font-size:9.5px;font-weight:600;color:#9CC4FF;vertical-align:1px;letter-spacing:.02em}
.ghostlink.del-lk{color:#FF9D9D;margin-left:0}
.pnote{font-size:11px;color:var(--ink3);line-height:1.6;margin-top:8px}
.ghostlink{margin-left:auto;font-size:12px;color:var(--ink3);text-decoration:underline;
  text-underline-offset:3px;flex:0 0 auto;background:none}
.tin{flex:1;min-width:0;height:36px;border-radius:10px;border:1px solid var(--line);
  background:var(--surface-2);color:var(--ink);padding:0 10px;font-size:12.5px;outline:0}
.tin:focus{border-color:rgba(96,165,250,.5)}
.crophint{position:absolute;left:10px;right:10px;bottom:10px;z-index:6;
  display:none;align-items:center;gap:10px;
  background:rgba(8,12,18,.8);border:1px solid rgba(255,255,255,.16);
  -webkit-backdrop-filter:blur(16px);backdrop-filter:blur(16px);
  border-radius:14px;padding:8px 10px;font-size:12px;color:#fff}
body.cropping .crophint{display:flex}
.crophint input[type=range]{flex:1;accent-color:#fff;min-width:0;height:24px}
.crophint .cr{height:32px;padding:0 10px;border-radius:9px;
  border:1px solid rgba(255,255,255,.22);font-size:12px;color:#fff;white-space:nowrap}
.crophint .cr.hl{background:#EAF3FF;color:#0A1018;border-color:#EAF3FF;font-weight:600}
.crophint .cx{font-size:11px;opacity:.75;white-space:nowrap}
.guide{position:absolute;background:rgba(255,255,255,.8);display:none;pointer-events:none;z-index:4}
.guide.v{top:0;bottom:0;width:1px}
.guide.h{left:0;right:0;height:1px}
.toast{position:fixed;left:50%;bottom:84px;transform:translateX(-50%) translateY(10px);
  background:rgba(8,12,18,.92);border:1px solid var(--line-strong);color:#fff;
  font-size:12px;padding:9px 14px;border-radius:999px;opacity:0;pointer-events:none;
  transition:opacity .18s,transform .18s;z-index:60;max-width:86vw;text-align:center}
.toast.on{opacity:1;transform:translateX(-50%)}
.notice{font-size:11.5px;line-height:1.6;color:#F5C97A;background:rgba(245,201,122,.08);
  border:1px solid rgba(245,201,122,.22);border-radius:10px;padding:8px 10px;margin-bottom:10px}
"""

_JS = r"""
(function(){
  const P = __PAYLOAD__;
  const W = 1080, H = 1350, SAFE = 64;
  const $ = s => document.querySelector(s);
  const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
  const AID = P.aid;
  const DEFS = P.defs || {}, ORDER = P.order || Object.keys(DEFS);
  const INNER = Object.assign({}, P.inner || {});
  const AVAIL = Object.assign({}, P.avail || {});
  let state = JSON.parse(JSON.stringify(P.layout));
  let privacy = P.privacy || 'trim';
  let privacyNote = P.privacyNote || '';
  let tpl = P.template || '';
  let HOLO_HTML = P.holoHtml || '', holoRendered = '';
  let holoSeq = 0, holoTimer = null;
  function holoOn(){ return !!(state.holo && state.holo.on); }
  let renameOpen = false, delArm = false, delTimer = null;
  let sel = null, tab = holoOn() ? 'tpl' : ((state.photo && state.photo.file) ? 'num' : 'photo');
  let crop = false, scale = 1, busy = false;
  const undoStack = [];
  window.__gcBack = function(){
    if (crop) { setCrop(false); return true; }
    if (sel) { sel = null; renderAll(); return true; }
    return false;
  };

  function toast(msg){
    const t = $('#toast'); if (!t) return;
    t.textContent = msg; t.classList.add('on');
    clearTimeout(t._tm); t._tm = setTimeout(() => t.classList.remove('on'), 2200);
  }
  function snap(){ try { undoStack.push(JSON.stringify(state)); if (undoStack.length > 40) undoStack.shift(); } catch(e){} }
  function undo(){
    const s = undoStack.pop(); if (!s) return;
    state = JSON.parse(s); sel = null; tpl = ''; renderAll(); saveSoon();
    if (holoOn()) refreshHolo();
  }
  /* 改过组件排布/蒙版就不再算模板（文字与底图不算） */
  function dirtyTpl(){ tpl = ''; }

  /* ---------------- 保存（防抖；完成时 await） ---------------- */
  let saveTimer = null;
  function layoutBody(){
    const lay = { v: 1, canvas: '4x5',
      photo: state.photo, widgets: state.widgets, text: state.text };
    if (state.holo) lay.holo = state.holo;
    return { aid: AID, layout: lay };
  }
  async function saveLayout(){
    try {
      const r = await fetch('/__photo_share/layout', { method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(layoutBody()) });
      const j = await r.json();
      if (!j.ok) toast(j.error || '保存失败');
      return !!j.ok;
    } catch (e) { toast('保存失败：网络异常'); return false; }
  }
  function saveSoon(){
    clearTimeout(saveTimer);
    saveTimer = setTimeout(() => { saveTimer = null; saveLayout(); }, 500);
  }

  /* ---------------- 画布缩放 ---------------- */
  function fit(){
    const wrap = $('#stagewrap'); if (!wrap) return;
    const w = wrap.clientWidth || 400;
    scale = w / W;
    $('#stage').style.transform = 'scale(' + scale + ')';
    wrap.style.height = Math.round(H * scale) + 'px';
  }
  window.addEventListener('resize', fit);

  /* ---------------- 照片裁切（与 photocard.photo_geom 同一套公式） ---------------- */
  const img = $('#photo');
  let imgAR = (state.photo && state.photo.ar) || 1;
  function baseSize(){ const w0 = Math.max(W, H * imgAR); return {w0, h0: w0 / imgAR}; }
  function clampPhoto(){
    const p = state.photo, {w0, h0} = baseSize();
    const w = w0 * p.zoom, h = h0 * p.zoom;
    const minX = Math.min(.5, (W/2) / w), maxX = Math.max(.5, 1 - (W/2) / w);
    const minY = Math.min(.5, (H/2) / h), maxY = Math.max(.5, 1 - (H/2) / h);
    p.cx = Math.min(maxX, Math.max(minX, p.cx));
    p.cy = Math.min(maxY, Math.max(minY, p.cy));
  }
  function applyPhoto(){
    if (!state.photo || !state.photo.file) {
      img.style.display = 'none';
      const ep = $('#emptyPhoto'); if (ep) ep.style.display = 'flex';
      return;
    }
    const ep = $('#emptyPhoto'); if (ep) ep.style.display = 'none';
    img.style.display = 'block';
    clampPhoto();
    const p = state.photo, {w0, h0} = baseSize();
    const w = w0 * p.zoom, h = h0 * p.zoom;
    img.style.width = w + 'px'; img.style.height = h + 'px';
    img.style.left = (W/2 - p.cx * w) + 'px';
    img.style.top = (H/2 - p.cy * h) + 'px';
    const z = $('#zoom'); if (z) z.value = p.zoom;
  }
  img.addEventListener('load', () => {
    if (img.naturalWidth && img.naturalHeight) imgAR = img.naturalWidth / img.naturalHeight;
    applyPhoto();
  });
  img.addEventListener('error', () => { toast('底图打不开，换一张照片试试'); });

  /* ---------------- 组件渲染 ---------------- */
  function chartWidth(key, size){
    if (key === 'track') return {sm:200, md:270, lg:340}[size] || 270;
    if (key === 'hrzones') return {sm:280, md:360, lg:440}[size] || 360;
    return {sm:260, md:340, lg:420}[size] || 340;
  }
  function innerFor(key){
    const d = DEFS[key];
    if (d && d.editable) {
      const t = key === 'title' ? (state.text.title || '') : (state.text.caption || '');
      if (!t) {
        const ph = key === 'title' ? '活动名' : '写一句话…';
        return '<span class="txt ph" data-edit="' + key + '">' + esc(ph) + '</span>';
      }
      return '<span class="txt" data-edit="' + key + '">' + esc(t) + '</span>';
    }
    return INNER[key] || '';
  }
  function renderWidgets(){
    const host = $('#widgets'); if (!host) return;
    const hl = $('#holoLayer');
    if (hl) {
      if (holoOn()) {
        hl.style.display = 'block';
        if (holoRendered !== HOLO_HTML) { hl.innerHTML = HOLO_HTML; holoRendered = HOLO_HTML; }
      } else {
        hl.style.display = 'none';
        if (holoRendered) { hl.innerHTML = ''; holoRendered = ''; }
      }
    }
    host.innerHTML = '';
    if (holoOn()) return;
    ORDER.forEach(key => {
      const s = state.widgets[key], d = DEFS[key];
      if (!s || !s.on || !d) return;
      if (AVAIL[key] === false) return;
      const inner = innerFor(key);
      if (!inner) return;
      const el = document.createElement('div');
      el.dataset.key = key;
      const kindCls = {num:'w-num','chart':'w-chart',meta:'w-meta',title:'w-title',caption:'w-caption',brand:'w-brand'}[d.kind];
      const size = (d.sizes || ['md']).indexOf(s.size) >= 0 ? s.size : d.sizes[0];
      const style = (s.style === 'glass' && d.styleable) ? 'glass' : 'clean';
      el.className = 'w ' + kindCls + (key === 'weather' ? ' plain' : '') + ' c-' + key
        + ' size-' + size + ' style-' + style + (sel === key ? ' sel' : '');
      el.innerHTML = inner;
      el.style.left = (s.x * W) + 'px';
      el.style.top = (s.y * H) + 'px';
      if (d.kind === 'chart') el.style.width = chartWidth(key, size) + 'px';
      host.appendChild(el);
    });
  }

  /* ---------------- 选中工具条 ---------------- */
  function renderCtx(){
    const bar = $('#ctxbar'), fix = $('#ctxfix');
    if (!sel || crop || AVAIL[sel] === false || holoOn()) { bar.classList.remove('on'); fix.innerHTML = ''; return; }
    const d = DEFS[sel], s = state.widgets[sel];
    if (!d || !s || !s.on) { bar.classList.remove('on'); return; }
    bar.classList.add('on');
    let h = '<span class="nm">' + esc(d.name) + '</span>';
    const ss = d.sizes || [];
    if (ss.length > 1) {
      const lab = (d.kind === 'num') ? x => ({sm:'S', md:'M', lg:'L', xl:'XL'}[x] || x)
        : x => ({sm:'小', md:'中', lg:'大'}[x] || x);
      h += '<div class="seg">' + ss.map(x =>
        '<button data-size="' + x + '" class="' + (s.size === x ? 'on' : '') + '">' + lab(x) + '</button>').join('') + '</div>';
    }
    if (d.styleable) {
      h += '<div class="seg">'
        + '<button data-style="clean" class="' + (s.style !== 'glass' ? 'on' : '') + '">净字</button>'
        + '<button data-style="glass" class="' + (s.style === 'glass' ? 'on' : '') + '">玻璃</button></div>';
    }
    h += '<button class="del" data-del="1">移除</button>';
    fix.innerHTML = h;
    fix.querySelectorAll('[data-size]').forEach(b => b.onclick = () => {
      snap(); s.size = b.dataset.size; dirtyTpl(); renderAll(); saveSoon();
    });
    fix.querySelectorAll('[data-style]').forEach(b => b.onclick = () => {
      snap(); s.style = b.dataset.style; dirtyTpl(); renderAll(); saveSoon();
    });
    fix.querySelector('[data-del]').onclick = () => {
      snap(); s.on = false; sel = null; dirtyTpl(); renderAll(); saveSoon();
    };
  }

  /* ---------------- 底部面板 ---------------- */
  function renderPanel(){
    const panel = $('#panel'); if (!panel) return;
    if (tab === 'photo') {
      const holo = holoOn();
      const scrims = [['auto','自动'],['soft','柔光'],['dark','暗角'],['none','无']];
      const privs = [['none','完整轨迹'],['trim','裁首尾 200m'],['hide','隐藏轨迹']];
      panel.innerHTML =
        (P.notice ? '<div class="notice">' + esc(P.notice) + '</div>' : '')
        + '<div class="prow"><span class="plabel">底图</span>'
        + '<button class="pillbtn" id="pickPhoto">换一张照片</button>'
        + '<button class="pillbtn ' + (crop ? 'on' : '') + '" id="cropToggle">'
        + (crop ? (holo ? '完成校准' : '完成裁切') : (holo ? '校准表盘位置' : '裁切照片')) + '</button>'
        + (holo ? '' : '<button class="ghostlink" id="resetAll">复位</button>') + '</div>'
        + (holo ? '<div class="prow"><span class="pnote" style="margin:0">拖动照片 / 缩放，把手表表盘圆心对准十字准星，全息扇面会从表盘展开。</span></div>' : '')
        + (holo ? '' : '<div class="prow"><span class="plabel">蒙版</span><div class="chips">'
          + scrims.map(x => '<button class="chip ' + (state.photo.scrim === x[0] ? 'on' : '') + '" data-scrim="' + x[0] + '">' + x[1] + '</button>').join('')
          + '</div></div>')
        + '<div class="prow"><span class="plabel">轨迹</span><div class="chips">'
        + privs.map(x => '<button class="chip ' + (privacy === x[0] ? 'on' : '') + '" data-priv="' + x[0] + '">' + x[1] + '</button>').join('')
        + '</div></div>'
        + '<div class="pnote" id="privacyNote">' + esc(privacyNote || '分享前会按这里的选择处理轨迹与时间。') + '</div>'
        + '<div class="pnote">照片会先在本机缩到 2048px 并重编码，不带位置与 EXIF；导出时按轨迹档位处理。'
        + (holo ? '全息模板自带压暗与发光，不受蒙版影响。' : '') + '</div>';
      $('#pickPhoto').onclick = () => $('#filePick').click();
      $('#cropToggle').onclick = () => setCrop(!crop);
      const rs = $('#resetAll');
      if (rs) rs.onclick = async () => {
        snap();
        try {
          const r = await fetch('/photo_share/reset?aid=' + encodeURIComponent(AID) + '&privacy=' + encodeURIComponent(privacy));
          const j = await r.json();
          if (j.ok) {
            state = JSON.parse(JSON.stringify(j.layout));
            Object.assign(INNER, j.inner || {}); Object.assign(AVAIL, j.avail || {});
            privacyNote = j.privacyNote || ''; sel = null; tpl = j.template || '';
            HOLO_HTML = j.holoHtml || ''; holoRendered = '';
            setCrop(false);
            renderAll(); saveSoon(); toast('已恢复默认布局');
          } else toast(j.error || '复位失败');
        } catch(e) { toast('复位失败：网络异常'); }
      };
      panel.querySelectorAll('[data-scrim]').forEach(b => b.onclick = () => {
        snap(); state.photo.scrim = b.dataset.scrim; dirtyTpl(); renderAll(); saveSoon();
      });
      panel.querySelectorAll('[data-priv]').forEach(b => b.onclick = () => setPrivacy(b.dataset.priv));
      return;
    }
    if (tab === 'tpl') {
      const list = P.templates || [];
      const cur = list.find(t => t.id === tpl);
      const mine = !!(cur && cur.user);
      const cards = '<div class="tplgrid">'
        + list.map(t =>
            '<button class="tplcard ' + (tpl === t.id ? 'on' : '') + (t.user ? ' mine' : '')
            + '" data-tpl="' + esc(t.id) + '">'
            + '<b>' + esc(t.name) + (t.user ? '<span class="tpltag">我的</span>' : '') + '</b>'
            + '<span>' + esc(t.desc) + '</span></button>').join('')
        + '</div>';
      if (holoOn()) {
        const HP = state.holo || {};
        const rows = [['spread','扇面张角',60,130,1],['base','展开方向',20,80,1],
                      ['tilt','俯仰',0,62,1],['yaw','偏航',-35,35,1],
                      ['roll','滚转',-25,25,1],['radius','半径',440,700,4],
                      ['focal','透视强度',1100,3200,20],['alpha','全息亮度',0.5,1.25,0.01],
                      ['dim','底图压暗',0,0.65,0.01]];
        const fmtH = (k, v) => (k === 'alpha' || k === 'dim') ? (+v).toFixed(2) : String(Math.round(v));
        const hg = rows.map(r => {
          const v = HP[r[0]] == null ? r[2] : HP[r[0]];
          return '<div class="hcell"><div class="hrow"><span>' + r[1] + '</span>'
            + '<span class="hv" data-hv="' + r[0] + '">' + fmtH(r[0], v) + '</span></div>'
            + '<input type="range" data-holo="' + r[0] + '" min="' + r[2] + '" max="' + r[3]
            + '" step="' + r[4] + '" value="' + v + '"></div>';
        }).join('');
        const togs = [['scan','扫描线'],['particles','粒子'],['curve','数据图表'],['glow','发光']];
        const togHtml = togs.map(t =>
          '<label class="htog"><input type="checkbox" data-htog="' + t[0] + '"'
          + (HP[t[0]] !== false ? ' checked' : '') + '>' + t[1] + '</label>').join('');
        panel.innerHTML =
          (P.notice ? '<div class="notice">' + esc(P.notice) + '</div>' : '')
          + cards.replace('class="tplgrid"', 'class="tplgrid hscroll"')
          + '<div class="hgrid" style="margin-top:10px">' + hg + '</div>'
          + '<div class="htogs">' + togHtml + '</div>'
          + '<div class="prow" style="margin-top:10px">'
          + '<button class="pillbtn" id="holoCalib">校准表盘位置</button>'
          + '<button class="ghostlink" id="holoReset">恢复默认形态</button></div>'
          + '<div class="pnote">全息模板的区块随本次活动数据自动生成；滑杆与开关调形态/质感，'
          + '校准底图让表盘圆心对准准星。参数随当前活动草稿保存，切回其他模板即可继续自由排版。</div>';
        const hscroll = panel.querySelector('.tplgrid.hscroll');
        const onCard = hscroll && hscroll.querySelector('.tplcard.on');
        if (hscroll && onCard) {
          const l = onCard.getBoundingClientRect().left - hscroll.getBoundingClientRect().left;
          hscroll.scrollLeft = Math.max(0, hscroll.scrollLeft + l - 10);
        }
        panel.querySelectorAll('[data-tpl]').forEach(b => b.onclick = () => applyTpl(b.dataset.tpl));
        panel.querySelectorAll('[data-holo]').forEach(el => el.oninput = () => {
          const k = el.dataset.holo;
          if (!state.holo) return;
          state.holo[k] = parseFloat(el.value);
          const hv = el.parentNode.querySelector('.hv');
          if (hv) hv.textContent = fmtH(k, state.holo[k]);
          clearTimeout(holoTimer); holoTimer = setTimeout(refreshHolo, 120);
          saveSoon();
        });
        panel.querySelectorAll('[data-htog]').forEach(el => el.onchange = () => {
          const k = el.dataset.htog;
          if (!state.holo) return;
          state.holo[k] = !!el.checked;
          clearTimeout(holoTimer); holoTimer = setTimeout(refreshHolo, 100);
          saveSoon();
        });
        $('#holoCalib').onclick = () => { tab = 'photo'; setCrop(true); };
        $('#holoReset').onclick = resetHoloParams;
        return;
      }
      let mgr = '';
      if (mine) {
        mgr = '<div class="prow" style="margin-top:10px">'
          + '<span class="plabel">我的</span>'
          + (renameOpen
              ? '<input class="tin" id="tplRn" maxlength="12" value="' + esc(cur.name) + '" placeholder="模板名（12 字内）">'
                + '<button class="pillbtn on" id="tplRnOk">保存</button>'
                + '<button class="ghostlink" id="tplRnNo">取消</button>'
              : '<b class="tplnm" style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">'
                + esc(cur.name) + '</b>'
                + '<button class="ghostlink" id="tplRename">重命名</button>'
                + '<button class="ghostlink del-lk" id="tplDel">' + (delArm ? '再点一次删除' : '删除') + '</button>')
          + '</div>';
      }
      panel.innerHTML =
        (P.notice ? '<div class="notice">' + esc(P.notice) + '</div>' : '')
        + cards
        + mgr
        + '<div class="prow" style="margin-top:10px">'
        + '<span class="plabel">存为</span>'
        + '<input class="tin" id="tplName" maxlength="12" placeholder="模板名字（12 字内）">'
        + '<button class="pillbtn on" id="tplSave">存为模板</button></div>'
        + '<div class="prow" style="margin-top:8px">'
        + '<span class="pnote" style="margin-top:0;flex:1">模板只记组件排布与蒙版，不带照片和文字；'
        + '同名会覆盖更新，最多存 10 个。</span>'
        + '<button class="ghostlink" id="saveDefault">设为默认</button></div>';
      panel.querySelectorAll('[data-tpl]').forEach(b => b.onclick = () => applyTpl(b.dataset.tpl));
      $('#saveDefault').onclick = saveAsDefault;
      $('#tplSave').onclick = () => saveTpl();
      const nmIn = $('#tplName');
      if (nmIn) nmIn.onkeydown = ev => { if (ev.key === 'Enter') { ev.preventDefault(); saveTpl(); } };
      if (mine) {
        if (renameOpen) {
          const rn = $('#tplRn');
          if (rn) {
            rn.focus(); rn.select();
            rn.onkeydown = ev => {
              if (ev.key === 'Enter') { ev.preventDefault(); renameTpl(rn.value); }
              if (ev.key === 'Escape') { renameOpen = false; renderPanel(); }
            };
          }
          $('#tplRnOk').onclick = () => renameTpl(rn ? rn.value : '');
          $('#tplRnNo').onclick = () => { renameOpen = false; renderPanel(); };
        } else {
          $('#tplRename').onclick = () => { renameOpen = true; delArm = false; renderPanel(); };
          $('#tplDel').onclick = () => {
            if (!delArm) {
              delArm = true; renderPanel();
              clearTimeout(delTimer);
              delTimer = setTimeout(() => {
                delArm = false;
                if (tab === 'tpl' && !renameOpen) renderPanel();
              }, 3000);
            } else { clearTimeout(delTimer); deleteTpl(); }
          };
        }
      }
      return;
    }
    if (holoOn()) {
      panel.innerHTML = '<div class="pnote" style="margin-top:4px">全息投影模板的区块由数据自动生成，不支持单独增删组件；'
        + '在「模板」里可调形态或换回其他模板继续自由排版。</div>';
      return;
    }
    const keys = ORDER.filter(k => DEFS[k] && DEFS[k].group === tab);
    let extra = '';
    if (tab === 'text') {
      extra = '<div class="prow" style="margin-top:10px"><span class="plabel">活动名</span>'
        + '<input class="tin" id="edTitle" maxlength="40" value="' + esc(state.text.title || '') + '" placeholder="活动名（选填）"></div>'
        + '<div class="prow"><span class="plabel">一句话</span>'
        + '<input class="tin" id="edCaption" maxlength="40" value="' + esc(state.text.caption || '') + '" placeholder="写一句话（选填，40 字内）"></div>';
    }
    const hint = tab === 'num' ? '点一下加入画布；选中后可拖到任意位置，拖动会自动吸附中线与安全边。'
      : tab === 'chart' ? '曲线/轨迹来自同一次活动的原始时序；切换脱敏档位时自动重算轨迹。'
      : '文字组件可双击画布改写，也可在这里输入；品牌水印默认留在右下角。';
    panel.innerHTML = '<div class="prow"><span class="plabel">' + (tab==='num'?'数字':tab==='chart'?'图表':'文字') + '</span><div class="chips">'
      + keys.map(k => {
        const on = state.widgets[k] && state.widgets[k].on;
        const ok = AVAIL[k] !== false;
        return '<button class="chip ' + (on ? 'on' : '') + (ok ? '' : ' disabled') + '" data-key="' + k + '"' + (ok ? '' : ' disabled') + '>'
          + esc(DEFS[k].name) + '</button>';
      }).join('') + '</div></div>' + extra
      + '<div class="pnote">' + esc(hint) + '</div>';
    panel.querySelectorAll('[data-key]').forEach(b => b.onclick = () => {
      const k = b.dataset.key, w = state.widgets[k];
      if (!w || AVAIL[k] === false) return;
      snap(); dirtyTpl();
      if (w.on) { w.on = false; if (sel === k) sel = null; }
      else { w.on = true; sel = k; }
      renderAll(); saveSoon();
    });
    if (tab === 'text') {
      const ti = $('#edTitle'), cp = $('#edCaption');
      if (ti) ti.oninput = () => { state.text.title = ti.value.slice(0, 40); renderWidgets(); saveSoon(); };
      if (cp) cp.oninput = () => { state.text.caption = cp.value.slice(0, 40); renderWidgets(); saveSoon(); };
    }
  }
  function renderTabs(){
    document.querySelectorAll('#tabs button').forEach(b => b.classList.toggle('on', b.dataset.tab === tab));
  }
  function renderAll(){
    document.body.classList.toggle('holoMode', holoOn());
    renderWidgets(); renderCtx(); renderPanel(); renderTabs();
    const sc = $('#scrim'); if (sc) sc.className = 'scrim ' + (state.photo.scrim || 'auto');
    const cd = $('#cropDone'); if (cd) cd.textContent = holoOn() ? '完成校准' : '完成裁切';
    const cx = document.querySelector('.crophint .cx');
    if (cx) cx.textContent = holoOn() ? '拖动照片对准准星' : '拖动照片';
    applyPhoto();
  }

  /* ---------------- 拖动 + 吸附 ---------------- */
  let drag = null;
  function otherRects(except){
    const out = [];
    document.querySelectorAll('#widgets .w').forEach(el => {
      if (el.dataset.key === except) return;
      out.push({l:el.offsetLeft, t:el.offsetTop, r:el.offsetLeft + el.offsetWidth, b:el.offsetTop + el.offsetHeight});
    });
    return out;
  }
  function showGuide(axis, pos){
    const g = axis === 'v' ? $('#guideV') : $('#guideH');
    if (!g) return;
    if (axis === 'v') g.style.left = pos + 'px'; else g.style.top = pos + 'px';
    g.style.display = 'block';
  }
  function hideGuides(){
    ['#guideV', '#guideH'].forEach(s => { const g = $(s); if (g) g.style.display = 'none'; });
  }
  $('#widgets').addEventListener('pointerdown', e => {
    if (crop) return;
    const el = e.target.closest('.w');
    if (!el) { if (sel) { sel = null; renderAll(); } return; }
    if (e.target.isContentEditable) return;
    const key = el.dataset.key;
    if (sel !== key) { sel = key; renderWidgets(); renderCtx(); }
    if (e.detail >= 2) return;
    e.preventDefault(); e.stopPropagation();
    const s = state.widgets[key];
    const left = s.x * W, top = s.y * H;
    drag = {key, el, sx:e.clientX, sy:e.clientY, left, top,
            w:el.offsetWidth, h:el.offsetHeight, moved:false,
            others:otherRects(key), pushed:false};
    if (el.setPointerCapture) { try { el.setPointerCapture(e.pointerId); } catch(x){} }
  });
  window.addEventListener('pointermove', e => {
    if (!drag) return;
    const dx = (e.clientX - drag.sx) / scale, dy = (e.clientY - drag.sy) / scale;
    if (!drag.moved && Math.abs(dx) + Math.abs(dy) < 3) return;
    if (!drag.moved && !drag.pushed) { snap(); drag.pushed = true; }
    drag.moved = true;
    let nl = Math.min(W - 16, Math.max(-drag.w + 16, drag.left + dx));
    let nt = Math.min(H - 16, Math.max(-drag.h + 16, drag.top + dy));
    hideGuides();
    const TH = 14;
    const cx = nl + drag.w / 2, cy = nt + drag.h / 2;
    if (Math.abs(cx - W / 2) < TH) { nl = W / 2 - drag.w / 2; showGuide('v', W / 2); }
    if (Math.abs(cy - H / 2) < TH) { nt = H / 2 - drag.h / 2; showGuide('h', H / 2); }
    if (Math.abs(nl - SAFE) < TH) { nl = SAFE; showGuide('v', SAFE); }
    if (Math.abs(nt - SAFE) < TH) { nt = SAFE; showGuide('h', SAFE); }
    if (Math.abs(nl + drag.w - (W - SAFE)) < TH) { nl = W - SAFE - drag.w; showGuide('v', W - SAFE); }
    if (Math.abs(nt + drag.h - (H - SAFE)) < TH) { nt = H - SAFE - drag.h; showGuide('h', H - SAFE); }
    for (const o of drag.others) {
      if (Math.abs(nl - o.l) < TH) { nl = o.l; showGuide('v', o.l); }
      if (Math.abs(nl + drag.w - o.r) < TH) { nl = o.r - drag.w; showGuide('v', o.r); }
      if (Math.abs(nt - o.t) < TH) { nt = o.t; showGuide('h', o.t); }
      if (Math.abs(nt + drag.h - o.b) < TH) { nt = o.b - drag.h; showGuide('h', o.b); }
    }
    drag.el.style.left = nl + 'px';
    drag.el.style.top = nt + 'px';
    const s = state.widgets[drag.key];
    s.x = nl / W; s.y = nt / H;
  });
  window.addEventListener('pointerup', () => {
    if (!drag) return;
    const moved = drag.moved;
    hideGuides(); drag = null;
    if (moved) { dirtyTpl(); renderAll(); saveSoon(); }
  });
  window.addEventListener('pointercancel', () => {
    if (drag) { hideGuides(); drag = null; renderAll(); }
  });

  /* ---------------- 双击改字 ---------------- */
  $('#widgets').addEventListener('dblclick', e => {
    const sp = e.target.closest('[data-edit]');
    if (!sp) return;
    const key = sp.dataset.edit;
    sp.contentEditable = 'plaintext-only';
    sp.focus();
    const r = document.createRange(); r.selectNodeContents(sp);
    const sg = window.getSelection(); sg.removeAllRanges(); sg.addRange(r);
    const save = () => {
      sp.contentEditable = 'false';
      const t = (sp.textContent || '').trim().slice(0, 40);
      if (t !== state.text[key]) { snap(); state.text[key] = t; }
      renderAll(); saveSoon();
    };
    sp.onblur = save;
    sp.onkeydown = ev => {
      if (ev.key === 'Enter') { ev.preventDefault(); sp.blur(); }
      if (ev.key === 'Escape') { sp.onblur = null; sp.contentEditable = 'false'; renderAll(); }
    };
  });

  /* ---------------- 照片裁切交互 ---------------- */
  function setCrop(on){
    crop = !!on;
    document.body.classList.toggle('cropping', crop);
    if (on) {
      if (!state.photo.file) { toast('先选一张照片'); crop = false; document.body.classList.remove('cropping'); return; }
      if (state.photo.zoom < 1.04) { state.photo.zoom = 1.12; applyPhoto(); }
      sel = null; renderAll();
    } else { renderAll(); }
  }
  $('#cropDone').onclick = () => { setCrop(false); saveSoon(); };
  $('#cropReset').onclick = () => { snap(); state.photo.cx = .5; state.photo.cy = .5; state.photo.zoom = 1.12; applyPhoto(); };
  let zTimer = null;
  $('#zoom').oninput = e => {
    const z = parseFloat(e.target.value || '1');
    const p = state.photo; if (!p.file) return;
    if (!zTimer) snap();
    p.zoom = z; applyPhoto();
    clearTimeout(zTimer); zTimer = setTimeout(() => { zTimer = null; saveSoon(); }, 350);
  };
  let pdrag = null;
  $('#stage').addEventListener('pointerdown', e => {
    if (!crop || !state.photo.file) return;
    e.preventDefault();
    const p = state.photo, {w0, h0} = baseSize();
    pdrag = {sx:e.clientX, sy:e.clientY, cx:p.cx, cy:p.cy, w:w0 * p.zoom, h:h0 * p.zoom};
    if ($('#stage').setPointerCapture) { try { $('#stage').setPointerCapture(e.pointerId); } catch(x){} }
  });
  window.addEventListener('pointermove', e => {
    if (!pdrag) return;
    const dx = (e.clientX - pdrag.sx) / scale, dy = (e.clientY - pdrag.sy) / scale;
    const p = state.photo;
    p.cx = pdrag.cx - dx / pdrag.w;
    p.cy = pdrag.cy - dy / pdrag.h;
    applyPhoto();
  });
  window.addEventListener('pointerup', () => { if (pdrag) { pdrag = null; saveSoon(); } });
  $('#stage').addEventListener('wheel', e => {
    if (!crop || !state.photo.file) return;
    e.preventDefault();
    const p = state.photo;
    p.zoom = Math.min(2.6, Math.max(1, p.zoom + (e.deltaY < 0 ? .06 : -.06)));
    applyPhoto();
  }, {passive:false});

  /* ---------------- 照片上传（本机压到 2048、重编码去 EXIF） ---------------- */
  const filePick = $('#filePick');
  filePick.onchange = e => {
    const f = e.target.files && e.target.files[0];
    e.target.value = '';
    if (!f) return;
    const url = URL.createObjectURL(f);
    const tmp = new Image();
    tmp.onerror = () => { URL.revokeObjectURL(url); toast('这张照片解不开，换一张（HEIC 可先截屏）'); };
    tmp.onload = () => {
      try {
        const iw = tmp.naturalWidth, ih = tmp.naturalHeight;
        const k = Math.min(1, 2048 / Math.max(iw, ih));
        const cw = Math.max(1, Math.round(iw * k)), ch = Math.max(1, Math.round(ih * k));
        const cv = document.createElement('canvas');
        cv.width = cw; cv.height = ch;
        const ctx = cv.getContext('2d');
        ctx.fillStyle = '#000'; ctx.fillRect(0, 0, cw, ch);
        ctx.drawImage(tmp, 0, 0, cw, ch);
        URL.revokeObjectURL(url);
        toast('照片处理中…');
        cv.toBlob(async blob => {
          if (!blob) { toast('照片转码失败，换一张试试'); return; }
          try {
            const r = await fetch('/__photo_share/photo?aid=' + encodeURIComponent(AID)
              + '&w=' + cw + '&h=' + ch, { method: 'POST',
              headers: {'Content-Type': 'image/jpeg'}, body: blob });
            const j = await r.json();
            if (!j.ok) { toast(j.error || '照片上传失败'); return; }
            snap();
            const p = state.photo;
            p.file = j.file; p.ar = j.ar; p.cx = .5; p.cy = .5; p.zoom = 1.12;
            imgAR = j.ar;
            img.src = j.url;
            renderAll();
            saveSoon();
            toast('照片已换好');
          } catch (x) { toast('照片上传失败：网络异常'); }
        }, 'image/jpeg', 0.88);
      } catch (x) {
        URL.revokeObjectURL(url);
        toast('照片处理失败，换一张试试');
      }
    };
    tmp.src = url;
  };
  const epBtn = $('#emptyPick'); if (epBtn) epBtn.onclick = () => filePick.click();

  /* ---------------- 切脱敏档位：向服务端取同口径的组件 HTML ---------------- */
  async function setPrivacy(p){
    if (p === privacy) return;
    privacy = p;
    try {
      const r = await fetch('/photo_share/widgets?aid=' + encodeURIComponent(AID)
        + '&privacy=' + encodeURIComponent(privacy));
      const j = await r.json();
      if (j.ok) {
        Object.assign(INNER, j.inner || {});
        Object.keys(AVAIL).forEach(k => delete AVAIL[k]);
        Object.assign(AVAIL, j.avail || {});
        privacyNote = j.privacyNote || '';
        HOLO_HTML = j.holoHtml || ''; holoRendered = '';
      }
    } catch (e) { toast('切换脱敏档位失败'); }
    renderAll(); saveSoon();
  }

  /* ---------------- 全息模板：形态参数 / 刷新 SVG ---------------- */
  function holoQuery(){
    const h = state.holo || {};
    const ks = ['spread','base','tilt','yaw','roll','radius','focal','alpha','dim'];
    let q = ks.map(k => k + '=' + encodeURIComponent(h[k])).join('&');
    ['scan','particles','curve','glow'].forEach(k => { q += '&' + k + '=' + (h[k] ? 1 : 0); });
    return q;
  }
  async function refreshHolo(){
    if (!holoOn()) return;
    const seq = ++holoSeq;
    try {
      const r = await fetch('/photo_share/holo?aid=' + encodeURIComponent(AID)
        + '&privacy=' + encodeURIComponent(privacy) + '&' + holoQuery());
      const j = await r.json();
      if (seq === holoSeq && j.ok && j.holoHtml != null) {
        HOLO_HTML = j.holoHtml; renderWidgets();
      }
    } catch(e){}
  }
  function resetHoloParams(){
    if (!state.holo) return;
    state.holo = {on: true, spread: 100, base: 48, tilt: 32, yaw: 14, roll: -4,
      radius: 640, focal: 1700, alpha: 1, dim: .42,
      scan: true, particles: true, curve: true, glow: true};
    renderAll(); refreshHolo(); saveSoon(); toast('已恢复默认形态');
  }

  /* ---------------- 模板：只换排布+蒙版（服务端算好再回传，口径唯一） ---------------- */
  let tplBusy = false;
  async function applyTpl(id){
    if (!id || tplBusy) return;
    if (id === tpl) { toast('现在用的就是这套模板'); return; }
    tplBusy = true;
    try {
      const r = await fetch('/photo_share/template?aid=' + encodeURIComponent(AID)
        + '&id=' + encodeURIComponent(id) + '&privacy=' + encodeURIComponent(privacy));
      const j = await r.json();
      if (!j.ok) { toast(j.error || '套用模板失败'); return; }
      snap();
      state = JSON.parse(JSON.stringify(j.layout));
      Object.assign(INNER, j.inner || {});
      Object.keys(AVAIL).forEach(k => delete AVAIL[k]);
      Object.assign(AVAIL, j.avail || {});
      privacyNote = j.privacyNote || '';
      HOLO_HTML = j.holoHtml || ''; holoRendered = '';
      tpl = j.template || id;
      renameOpen = false; delArm = false;
      sel = null; setCrop(false);
      renderAll(); saveSoon();
      toast('已套用「' + (j.name || id) + '」');
    } catch(e) { toast('套用模板失败：网络异常'); }
    finally { tplBusy = false; }
  }
  async function saveAsDefault(){
    if (holoOn()) { toast('全息模板不设为默认排布'); return; }
    try {
      const r = await fetch('/__photo_share/default', { method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(layoutBody()) });
      const j = await r.json();
      toast(j.ok ? '已设为默认排布：以后新活动先用它' : (j.error || '保存失败'));
    } catch(e) { toast('保存失败：网络异常'); }
  }
  /* ---------------- 自定义模板：存 / 重命名 / 删除（本机 data/photo_share_templates.json） ---------------- */
  function setTemplates(list){ if (Array.isArray(list)) P.templates = list; }
  async function tplPost(path, body){
    try {
      const r = await fetch(path, { method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(body) });
      return await r.json();
    } catch(e) { return { ok: false, error: '网络异常' }; }
  }
  async function saveTpl(){
    if (holoOn()) { toast('全息投影模板不支持另存为自定义模板'); return; }
    const inp = $('#tplName');
    const nm = ((inp && inp.value) || '').trim();
    if (!nm) { toast('先给模板起个名字（12 字内）'); if (inp) inp.focus(); return; }
    const j = await tplPost('/__photo_share/template/save', {
      name: nm,
      layout: { v: 1, canvas: '4x5', photo: { scrim: state.photo.scrim }, widgets: state.widgets }
    });
    if (!j.ok) { toast(j.error || '保存模板失败'); return; }
    setTemplates(j.templates);
    tpl = j.id; renameOpen = false; delArm = false;
    renderAll();
    toast((j.updated ? '已更新自定义模板「' : '已存为自定义模板「') + j.name + '」');
  }
  async function renameTpl(name){
    const nm = String(name || '').trim();
    if (!nm) { toast('模板名不能为空'); return; }
    const j = await tplPost('/__photo_share/template/rename', { id: tpl, name: nm });
    if (!j.ok) { toast(j.error || '重命名失败'); return; }
    setTemplates(j.templates);
    renameOpen = false; renderAll();
    toast('已重命名为「' + j.name + '」');
  }
  async function deleteTpl(){
    const id = tpl; if (!id) return;
    const j = await tplPost('/__photo_share/template/delete', { id: id });
    if (!j.ok) { toast(j.error || '删除失败'); return; }
    setTemplates(j.templates);
    if (tpl === id) tpl = '';
    renameOpen = false; delArm = false; renderAll();
    toast('已删除模板（当前画布排布保留）');
  }

  /* ---------------- 顶部按钮 / 完成 ---------------- */
  $('#btnUndo').onclick = undo;
  $('#btnDone').onclick = async function(){
    if (busy) return; busy = true;
    clearTimeout(saveTimer); saveTimer = null;
    const ok = await saveLayout();
    if (!ok) { busy = false; return; }
    if (window.GC && GC.action) {
      GC.action('photoPoster:' + AID + ':' + privacy);
      toast('正在生成照片海报…');
      setTimeout(() => { busy = false; }, 2500);
    } else {
      location.href = '/photo-share/export?aid=' + encodeURIComponent(AID)
        + '&privacy=' + encodeURIComponent(privacy);
    }
  };
  document.querySelectorAll('#tabs button').forEach(b => b.onclick = () => {
    tab = b.dataset.tab;
    if (tab !== 'tpl') { renameOpen = false; delArm = false; clearTimeout(delTimer); }
    renderPanel(); renderTabs();
  });

  /* ---------------- 启动 ---------------- */
  if (state.photo && state.photo.file && P.photoUrl) {
    img.src = P.photoUrl;
    imgAR = state.photo.ar || imgAR;
  }
  renderAll();
  fit();
})();
"""

_HTML = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>照片海报</title>
<style>__CSS__</style></head>
<body>
<div class="app">
  <header class="topbar">
    <a class="icon-btn" href="__BACK__" aria-label="返回">‹</a>
    <div class="ttl"><b>照片海报</b><span>__SUBTITLE__</span></div>
    <button class="ghost" id="btnUndo" title="撤销">撤销</button>
    <button class="primary" id="btnDone">完成</button>
  </header>
  <main class="work">
    <div class="stagewrap" id="stagewrap">
      <div class="stage page" id="stage">
        <img class="photo" id="photo" alt="" draggable="false" style="display:none">
        <div class="scrim auto" id="scrim"></div>
        <div class="holo" id="holoLayer" style="display:none"></div>
        <div class="emptyPhoto" id="emptyPhoto">
          <b>选一张照片做底图</b>
          <span>从相册挑一张跑步时拍的照片</span>
          <button id="emptyPick">选择照片</button>
        </div>
        <div class="widgets" id="widgets"></div>
        <div class="cropgrid">
          <i class="v" style="left:33.333%"></i><i class="v" style="left:66.666%"></i>
          <i class="h" style="top:33.333%"></i><i class="h" style="top:66.666%"></i>
        </div>
        <div class="holoCross" id="holoCross"><b></b></div>
        <div class="guide v" id="guideV"></div>
        <div class="guide h" id="guideH"></div>
      </div>
      <div class="crophint">
        <span class="cx">拖动照片</span>
        <input type="range" id="zoom" min="1" max="2.6" step="0.01" value="1.12">
        <button class="cr" id="cropReset">居中</button>
        <button class="cr hl" id="cropDone">完成裁切</button>
      </div>
    </div>
    <div class="ctxbar" id="ctxbar"><div class="ctxfix" id="ctxfix"></div></div>
  </main>
  <footer class="tray">
    <div class="tabs" id="tabs">
      <button data-tab="photo">照片</button>
      <button data-tab="tpl">模板</button>
      <button data-tab="num">数字</button>
      <button data-tab="chart">图表</button>
      <button data-tab="text">文字</button>
    </div>
    <div class="panel" id="panel"></div>
  </footer>
</div>
<div class="toast" id="toast"></div>
<input type="file" id="filePick" accept="image/*" hidden>
<script>__JS__</script>
</body></html>"""


def _subtitle(row: dict, layout: dict) -> str:
    date = str(row.get("date") or "")[:10]
    name = str((layout.get("text") or {}).get("title") or row.get("name") or "").strip()
    km = (row.get("distance_m") or 0) / 1000.0
    bits = []
    if date:
        bits.append(date[5:] if len(date) >= 10 else date)
    if name:
        bits.append(name)
    if km >= 0.05:
        bits.append(f"{km:.2f} km")
    return " · ".join(bits) or "为这次活动做张照片海报"


def render(row: dict, detail: dict | None, layout: dict, *, aid: str,
           privacy: str = "trim", photo_url: str = "", back: str = "/history",
           home=None) -> str:
    """生成编辑器页 HTML。"""
    payload = PC.editor_payload(row, detail, layout, privacy=privacy,
                                photo_url=photo_url, home=home)
    payload["aid"] = str(aid)
    js = _JS.replace("__PAYLOAD__", json.dumps(payload, ensure_ascii=False,
                                               separators=(",", ":")))
    css = PC.CANVAS_CSS + _CHROME_CSS
    return (_HTML
            .replace("__CSS__", css)
            .replace("__BACK__", PC.esc(back))
            .replace("__SUBTITLE__", PC.esc(_subtitle(row, layout)))
            .replace("__JS__", js))

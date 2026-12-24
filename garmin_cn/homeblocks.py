# -*- coding: utf-8 -*-
"""首页可插拔模块的实际渲染。

`ui._home_html` 只负责按布局拼接；具体每一块长什么样放在这里。分两类：

* **本地模块**：历史概览 / 最近活动 / 常用工具，直接读本机库或拼按钮，
  进首页就有，不联网。
* **远程模块**：AI 今日建议 / 教练点评 / 训练小组。首页只放占位，
  页面加载后由 `/__block/<id>` 取片段；慢和失败都只影响这一块。

所有函数返回一个完整的 `<section class="rc-panel">`，方便前端直接
`outerHTML` 替换占位。远程模块只允许本机访问（serve._block 校验）。
"""
from __future__ import annotations

import datetime as dt
import time

from .ui import esc

# AI 建议/小组失败后短时间内别再重试：首页每次打开都触发一次远程请求，
# 服务不可用或模型报错时会变成「一开首页就卡一块 + 反复花钱」。只记进程内，
# 不落盘——重启 App 相当于允许再试一次。
_FAIL_AT: dict[str, float] = {}
_FAIL_HTML: dict[str, str] = {}
_FAIL_TTL = 600.0


def _fail_block(key: str, html: str) -> str:
    _FAIL_AT[key] = time.time()
    _FAIL_HTML[key] = html
    return html


def _recent_fail(key: str) -> str:
    if time.time() - _FAIL_AT.get(key, 0.0) < _FAIL_TTL:
        return _FAIL_HTML.get(key, "")
    return ""


def _clear_fail(key: str) -> None:
    _FAIL_AT.pop(key, None)
    _FAIL_HTML.pop(key, None)


def _panel(title: str, body: str, *, win: str = "", extra: str = "") -> str:
    win_html = f'<span class="rc-win">{esc(win)}</span>' if win else ""
    return ('<section class="rc-panel">'
            f'<div class="rc-panel-hd"><span class="rc-eyebrow">{esc(title)}</span>'
            f'{win_html}</div>{body}{extra}</section>')


def _prompt(text: str, href: str = "", label: str = "") -> str:
    """空态即入口：先说要什么，再给一个能点的去处。"""
    if not href:
        return f'<p class="note">{esc(text)}</p>'
    return (f'<p class="note">{esc(text)}</p>'
            f'<div class="pager"><a class="btn sm primary" href="{esc(href)}">'
            f'{esc(label or "去看看")}</a></div>')


# ---------------------------------------------------------------- 历史

def hist_overview() -> str:
    """历史概览：本月 / 本年 / 累计 + 近 12 个月柱状图。本地库，离线可用。"""
    from . import appapi as A
    from . import history as H

    try:
        stats = A.history_stats(None, None, "run") or {}
    except Exception:      # noqa: BLE001 - 首页不能因为一块可选内容变空
        return _panel("历史概览", _prompt("暂时无法读取历史统计，请稍后重试。",
                                          "/history", "打开历史"))
    total = stats.get("total") or {}
    if not stats.get("ok") or not int(total.get("count") or 0):
        return _panel("历史概览",
                      _prompt("还没有活动记录，先同步一次。", "/me", "去连接数据源"))
    cur_m = stats.get("month") or {}
    cur_y = stats.get("year") or {}
    months = stats.get("months") or []
    hero = (
        '<div class="ovrow">'
        f'<div class="ovc"><div class="v">{float(cur_m.get("km") or 0):.1f}'
        f'<small>km</small></div><div class="k">本月跑量</div></div>'
        f'<div class="ovc"><div class="v">{float(cur_y.get("km") or 0):.0f}'
        f'<small>km</small></div><div class="k">本年跑量</div></div>'
        f'<div class="ovc"><div class="v">{float(total.get("km") or 0):.0f}'
        f'<small>km</small></div><div class="k">累计跑量</div></div></div>'
        '<div class="tinyline">'
        f'本月 {int(cur_m.get("count") or 0)} 次 · '
        f'今年 {int(cur_y.get("count") or 0)} 次 · '
        f'共 {int(total.get("count") or 0)} 次 · '
        f'{float(total.get("dur_h") or 0):.0f} 小时</div>')
    chart = ""
    if months:
        chart = ('<div class="rc-hist-chart">'
                 + H._month_bars(
                     months,
                     hot=str(cur_m.get("key") or ""),
                     link="/history?mode=month&type=run&sel={key}")
                 + '</div>')
    more = ('<div class="pager"><a class="btn sm" href="/history">'
            '看全部历史 →</a></div>')
    return _panel("历史概览", hero + chart + more, win="跑步 · 近 12 个月")


def hist_recent() -> str:
    """最近 5 条活动，点开进活动图（和「历史」页同一条路）。"""
    from . import appapi as A
    from .ui import row

    try:
        r = A.activities(None, None, None, 5, 0) or {}
    except Exception:      # noqa: BLE001
        return _panel("最近 5 条活动", _prompt("暂时无法读取活动记录，请稍后重试。",
                                               "/history", "打开历史"))
    if not r.get("ok"):
        return _panel("最近 5 条活动", _prompt(str(r.get("error") or "读取失败"),
                                               "/history", "重试"))
    items = r.get("items") or []
    if not items:
        return _panel("最近 5 条活动",
                      _prompt("还没有活动记录，先同步一次。", "/me", "去连接数据源"))
    from . import icons as _IC

    rows = "".join(
        row(_IC.sport_ico(str(i.get("type") or i.get("kind") or "")),
            f"{i.get('date')} {i.get('start')} · {i.get('name')}",
            f"{i.get('dist', 0):.2f} km · {i.get('metric_text') or i.get('pace')}"
            f" · 时长 {i.get('dur')} · 心率 {i.get('hr') or '—'}",
            aid=str(i.get("id") or ""), tone="b")
        for i in items)
    more = '<div class="pager"><a class="btn sm" href="/history">看全部历史 →</a></div>'
    return _panel("最近 5 条活动", '<div class="rc-recent">' + rows + '</div>' + more,
                  win=f"最近 {len(items)} 条")


# ---------------------------------------------------------------- 工具

def tools() -> str:
    """常用工具的 2 列网格。

    刻意只放「从首页顺手做一下」的动作：出图、素材、底图、运动设置、
    导入高驰、诊断。导出/导入整包数据属于换手机时才做的事，留在「我的」。
    """
    from .ui import act, acts_grid

    tiles = acts_grid([
        act("⇪", "导出今日看板", "生成长图", action="export"),
        act("✂", "回放素材", "照片和视频", action="clips"),
        act("⌖", "地图底图", "查看或更换底图", action="amap"),
        act("⚙", "运动设置", "心率区间与骑行 FTP", href="/sports"),
        act("⇧", "导入到高驰", "预览训练课表", href="/training"),
        act("!", "诊断日志", "复制日志排查问题", action="diag"),
    ])
    return _panel("常用工具", tiles, win="快捷入口")


# ---------------------------------------------------------------- 饮食

# 首页版「今天吃了什么」：只做最常用的一步——点快捷食物、记下。
# 拍照/描述、编辑快捷食物仍然回 AI 教练页，避免在首页复制一整套表单。
_MEAL_JS = """<script>(function(){
  var root=document.getElementById('rc-meal');
  if(!root)return;
  var chips=root.querySelectorAll('.rc-meal-chip');
  var bar=document.getElementById('rc-meal-bar');
  var pick=document.getElementById('rc-meal-pick');
  var go=document.getElementById('rc-meal-go');
  var cancel=document.getElementById('rc-meal-cancel');
  var sum=document.getElementById('rc-meal-sum');
  var items=document.getElementById('rc-meal-items');
  var note=document.getElementById('rc-meal-note');
  var shot=document.getElementById('rc-meal-shot');
  var picked=new Map();
  function paint(){
    var n=picked.size, k=0;
    picked.forEach(function(x){k+=Number(x.kcal)||0;});
    bar.classList.toggle('on',n>0);
    pick.textContent=n?('已选 '+n+' 项 · '+Math.round(k)+' kcal'):'';
    go.disabled=!n;
  }
  function clear(){
    picked.clear();
    Array.prototype.forEach.call(chips,function(b){b.classList.remove('on');
      b.setAttribute('aria-pressed','false');});
    paint();
  }
  Array.prototype.forEach.call(chips,function(b){
    b.addEventListener('click',function(){
      var name=b.getAttribute('data-name')||'';
      if(picked.has(name))picked.delete(name);
      else picked.set(name,{name:name,
        kcal:Number(b.getAttribute('data-kcal'))||0,
        protein_g:Number(b.getAttribute('data-protein'))||0});
      var on=picked.has(name);
      b.classList.toggle('on',on);
      b.setAttribute('aria-pressed',on?'true':'false');
      paint();
    });
  });
  cancel.addEventListener('click',clear);
  function mealText(m){
    var k=Math.round(Number((m||{}).kcal)||0);
    var p=Math.round(Number((m||{}).protein_g)||0);
    if(!(m||{}).has&&!k)return '还没记';
    return k+' kcal'+(p?(' · 蛋白 '+p+' g'):'');
  }
  function itemsText(m){
    var its=(m||{}).items||[];
    if(!its.length)return '今天还没有记录，点选上方快捷食物或「拍照 / 描述」即可记下。';
    return its.slice(-4).map(function(x){
      return (x.time?x.time+' ':'')+(x.name||'')+(x.kcal?(' '+Math.round(x.kcal)+' kcal'):'');
    }).join('，')+(its.length>4?' …':'');
  }
  function reload(){
    fetch('/api/v1/ai',{credentials:'same-origin'})
      .then(function(r){return r.json();})
      .then(function(j){if(j&&j.ok&&j.meal){
        sum.textContent=mealText(j.meal);
        items.textContent=itemsText(j.meal);
      }}).catch(function(){});
  }
  if(shot)shot.addEventListener('click',function(){
    if(window.GC&&GC.action){GC.action('mealShot');
      setTimeout(reload,1200);setTimeout(reload,4000);setTimeout(reload,10000);
    }else{location.href='/ai#today';}
  });
  go.addEventListener('click',function(){
    if(!picked.size)return;
    go.disabled=true;note.textContent='记录中…';
    fetch('/api/v1/ai/meal',{
      method:'POST',credentials:'same-origin',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({items:Array.from(picked.values())})
    }).then(function(r){return r.json();})
      .then(function(j){
        if(!j||!j.ok)throw new Error((j&&j.error)||'记录失败');
        var m=j.meal||{};
        sum.textContent=mealText(m);
        items.textContent=itemsText(m);
        note.textContent='已记录';
        clear();
      })
      .catch(function(e){note.textContent='记录失败：'+(e.message||e);go.disabled=false;});
  });
  paint();
})();</script>"""


def meal() -> str:
    """首页饮食记录：快捷食物点选 + 记下。全部本地，不依赖 AI 是否配置。

    只读 `native.ai_home()`：和 AI 教练页同一份快捷食物、同一份今日合计；
    写回也走 `/api/v1/ai/meal`，不在首页另开一套存储。
    """
    from . import native as N

    try:
        home = N.ai_home()
    except Exception:      # noqa: BLE001 - 一块可选内容坏了不该拖垮首页
        home = {}
    quick = [q for q in (home.get("quick") or [])
             if isinstance(q, dict) and q.get("name")][:10]
    m = home.get("meal") or {}
    kcal = int(round(float(m.get("kcal") or 0)))
    protein = int(round(float(m.get("protein_g") or 0)))
    has = bool(m.get("has")) or kcal > 0
    summary = (f"{kcal} kcal" + (f" · 蛋白 {protein} g" if protein else "")
               if has else "还没记")
    chips = "".join(
        f'<button class="rc-meal-chip" type="button" aria-pressed="false" '
        f'data-name="{esc(q.get("name"))}" '
        f'data-kcal="{int(q.get("kcal") or 0)}" '
        f'data-protein="{float(q.get("protein_g") or 0):g}">'
        f'{esc(q.get("name"))}<i>{int(q.get("kcal") or 0)}</i></button>'
        for q in quick)
    if not chips:
        chips = ('<p class="note">还没有快捷食物。去 AI 教练加一个，'
                 '之后在这里一点就记。</p>')
    its = m.get("items") or []
    items_txt = ("，".join(
        (f'{x.get("time")} ' if x.get("time") else "")
        + str(x.get("name") or "")
        + (f' {int(round(float(x.get("kcal") or 0)))} kcal'
           if x.get("kcal") else "")
        for x in its[-4:]) + (" …" if len(its) > 4 else "")) if its else \
        "今天还没有记录，点选上方快捷食物或「拍照 / 描述」即可记下。"
    body = (
        '<div class="rc-meal-actions">'
        '<button class="btn sm" type="button" id="rc-meal-shot">'
        '拍照 / 描述</button> '
        '<a class="btn sm" href="/ai#today">编辑快捷食物 →</a></div>'
        '<div class="rc-meal-chips">' + chips + '</div>'
        '<div class="rc-meal-bar" id="rc-meal-bar">'
        '<span id="rc-meal-pick"></span>'
        '<button class="btn sm" type="button" id="rc-meal-cancel">取消</button>'
        '<button class="btn primary sm" type="button" id="rc-meal-go" disabled>'
        '记下</button></div>'
        f'<div class="rc-meal-items" id="rc-meal-items">{esc(items_txt)}</div>'
        '<div class="rc-meal-note" id="rc-meal-note"></div>')
    return (_panel("今天吃了什么", body, win=summary)
            .replace('class="rc-panel"', 'class="rc-panel" id="rc-meal"', 1)
            .replace('<span class="rc-win">',
                     '<span class="rc-win" id="rc-meal-sum">', 1)
            + _MEAL_JS)


# ---------------------------------------------------------------- 小睡 / 体重

_NAP_JS = """<script>(function(){
  var root=document.getElementById('rc-nap');
  if(!root)return;
  var win=document.getElementById('rc-nap-win');
  var note=document.getElementById('rc-nap-note');
  var del=root.querySelector('[data-del]');
  function paint(m){
    var n=Number((m||{}).minutes)||0;
    if(win)win.textContent=n?('今天 '+n+' 分'):'尚未记录';
    if(note)note.textContent=n?'已记录 '+n+' 分钟，点击撤销可恢复手表数据。':'点选时长即可记录。';
    if(del)del.hidden=!n;
    var line=document.querySelector('[data-key="body"] .rc-nap');
    if(line)line.innerHTML=(n?('今日小睡 '+n+' 分'):'午睡漏记了？')+'<b>补录 →</b>';
  }
  function send(minutes,delFlag){
    var body={date:root.getAttribute('data-date')};
    if(delFlag)body.del=true; else body.minutes=minutes;
    Array.prototype.forEach.call(root.querySelectorAll('button'),function(b){b.disabled=true;});
    fetch('/__nap/quick',{
      method:'POST',credentials:'same-origin',
      headers:{'Content-Type':'application/json'},body:JSON.stringify(body)
    }).then(function(r){return r.json();})
      .then(function(j){
        if(!j||!j.ok)throw new Error((j&&j.error)||'记录失败');
        paint(j);
      }).catch(function(e){if(note)note.textContent='记录失败：'+(e.message||e);})
      .then(function(){
        Array.prototype.forEach.call(root.querySelectorAll('button'),function(b){b.disabled=false;});
      });
  }
  Array.prototype.forEach.call(root.querySelectorAll('[data-min]'),function(b){
    b.addEventListener('click',function(){send(Number(b.getAttribute('data-min')));});
  });
  if(del)del.addEventListener('click',function(){send(0,true);});
})();</script>"""


def nap() -> str:
    """首页小睡补录：今天 15/30/60/90 分钟一键记，不跳 /nap 页。"""
    import datetime as dt

    from . import manual as MAN
    from .appapi import DB
    from .store import Store

    today = dt.date.today().isoformat()
    try:
        store = Store(DB)
        try:
            row = store.day(today) or {}
        finally:
            store.conn.close()
    except Exception:      # noqa: BLE001
        row = {}
    g = int(row.get("nap_min") or 0)
    man = MAN.nap_of(today)
    m = int(man.get("minutes") or 0)
    total = m or g
    bits = []
    if g:
        bits.append(f"佳明 {g} 分")
    if m:
        bits.append(f"手动 {m} 分")
    header = " · ".join(bits) or "尚未记录"
    note = ("若手表已有小睡记录，将以手表数据为准，不会重复计算。"
            if g else "点选时长即可记录。")
    body = (
        '<div class="rc-quickrow">'
        '<span class="rc-quickrow-k">今天</span>'
        '<div class="rc-quickbtns">'
        + "".join(f'<button type="button" class="rc-quickbtn" data-min="{v}">'
                  f'{v}′</button>' for v in (15, 30, 60, 90))
        + f'<button type="button" class="rc-quickbtn ghost" data-del="1"{"" if m else " hidden"}>撤销</button>'
        + '</div></div>'
        f'<div class="rc-quicknote" id="rc-nap-note">{esc(note)}</div>'
        '<div class="pager"><a class="btn sm" href="/nap">近 7 天 →</a></div>')
    return (_panel("小睡补录", body, win=header)
            .replace('class="rc-panel"', 'class="rc-panel" id="rc-nap"', 1)
            .replace('<span class="rc-win">',
                     '<span class="rc-win" id="rc-nap-win">', 1)
            .replace('<section class="rc-panel" id="rc-nap">',
                     f'<section class="rc-panel" id="rc-nap" data-date="{today}">', 1)
            + _NAP_JS)


_WEIGHT_JS = """<script>(function(){
  var root=document.getElementById('rc-weight');
  if(!root)return;
  var input=document.getElementById('rc-weight-input');
  var win=document.getElementById('rc-weight-win');
  var note=document.getElementById('rc-weight-note');
  var go=document.getElementById('rc-weight-go');
  go.addEventListener('click',function(){
    var kg=Number((input.value||'').replace(',','.'));
    if(!kg||kg<20||kg>300){note.textContent='体重请填 20–300 kg';return;}
    go.disabled=true;note.textContent='保存中…';
    fetch('/__weight/quick',{
      method:'POST',credentials:'same-origin',
      headers:{'Content-Type':'application/json'},body:JSON.stringify({kg:kg})
    }).then(function(r){return r.json();})
      .then(function(j){
        if(!j||!j.ok)throw new Error((j&&j.error)||'没存上');
        if(win)win.textContent=(j.weight_kg?Number(j.weight_kg).toFixed(2):'—')+' kg'
          +(j.body_fat_pct?(' · 体脂 '+Number(j.body_fat_pct).toFixed(1)+'%'):'');
        note.textContent='已保存 '+new Date().toTimeString().slice(0,5);
        // 身体面板就在同一页时一起更新，避免上面还挂着旧体重
        var cells=Array.prototype.slice.call(
          document.querySelectorAll('[data-key="body"] .rc-cell'));
        var wcell=cells.filter(function(c){
          return (c.querySelector('.k')||{}).textContent &&
            c.querySelector('.k').textContent.indexOf('体重')===0;
        })[0];
        if(wcell&&j.weight_kg){
          var v=wcell.querySelector('.v');
          if(v)v.innerHTML=Number(j.weight_kg).toFixed(2)+'<small>kg</small>';
        }
      }).catch(function(e){note.textContent='没存上：'+(e.message||e);})
      .then(function(){go.disabled=false;});
  });
})();</script>"""


def weight() -> str:
    """首页手动记体重：体脂秤没同步/没秤时的一条兜底。"""
    import datetime as dt

    from . import body as B
    from .appapi import DB
    from .store import Store

    latest = {}
    try:
        store = Store(DB)
        try:
            rows = B.selected_rows(store, days=60)
            latest = rows[-1] if rows else {}
        finally:
            store.conn.close()
    except Exception:      # noqa: BLE001
        latest = {}
    kg = latest.get("weight_kg")
    fat = latest.get("body_fat_pct")
    win = (f"{float(kg):.2f} kg" if kg else "还没记录")
    if kg and fat:
        win += f" · 体脂 {float(fat):.1f}%"
    val = f"{float(kg):.1f}" if kg else ""
    body = (
        '<div class="rc-quickrow">'
        f'<input id="rc-weight-input" class="rc-quickinput" type="number" '
        f'inputmode="decimal" step="0.1" min="20" max="300" '
        f'placeholder="体重 kg" value="{val}" aria-label="体重 kg">'
        '<button class="btn primary sm" type="button" id="rc-weight-go">保存</button>'
        '</div>'
        '<div class="rc-quicknote" id="rc-weight-note">'
        '同日若有体脂秤记录，将以手动填写为准；数据仅保存在本机。</div>'
        '<div class="pager"><a class="btn sm" href="/ai#weight">看体重趋势 →</a></div>')
    return (_panel("记体重", body, win=win)
            .replace('class="rc-panel"', 'class="rc-panel" id="rc-weight"', 1)
            .replace('<span class="rc-win">',
                     '<span class="rc-win" id="rc-weight-win">', 1)
            + _WEIGHT_JS)


# ---------------------------------------------------------------- 今日休息

_REST_JS = """<script>(function(){
  var root=document.getElementById('rc-rest');
  if(!root)return;
  var b=document.getElementById('rc-rest-go');
  var note=document.getElementById('rc-rest-note');
  var win=document.getElementById('rc-rest-win');
  b.addEventListener('click',function(){
    var rest=b.getAttribute('data-rest')==='1';
    b.disabled=true;note.textContent='保存中…';
    fetch('/__plan/quick',{
      method:'POST',credentials:'same-origin',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({rest:rest})
    }).then(function(r){return r.json();})
      .then(function(j){
        if(!j||!j.ok)throw new Error((j&&j.error)||'保存失败');
        var now=!!j.rest;
        b.setAttribute('data-rest',now?'0':'1');
        b.textContent=now?'恢复课表':'今天改休息';
        if(win)win.textContent='今天 · '+(now?'休息':(j.title||'训练'));
        note.textContent=now?'今天已改为休息（可随时恢复）':'已恢复原定课表';
        var plan=document.querySelector('[data-key="plan"] .rc-plan');
        if(plan){
          var t=plan.querySelector('.t');
          var d=plan.querySelector('.d');
          var pill=plan.querySelector('.pill');
          if(t)t.textContent=now?'休息':(j.title||'训练');
          if(d)d.textContent=now?'今天已手动改为休息':'已恢复原定课表';
          if(pill){pill.textContent=now?'休息':'';pill.hidden=!now;}
        }
      }).catch(function(e){note.textContent='保存失败：'+(e.message||e);})
      .then(function(){b.disabled=false;});
  });
})();</script>"""


def rest() -> str:
    """首页一键改休息/恢复课表：只写本地 plan_overrides，不跳计划页。"""
    import datetime as dt

    from . import appapi as A

    today = dt.date.today().isoformat()
    title = "休息"
    try:
        pl = A.plan(False, fetch_missing=False) or {}
        items = []
        for w in pl.get("week") or []:
            if str(w.get("date") or "") == today:
                items = [x for x in (w.get("items") or []) if not x.get("rest")]
                break
        if not items:
            tp = pl.get("today") or {}
            if str(tp.get("date") or "") == today:
                items = [x for x in (tp.get("items") or []) if not x.get("rest")]
        if items:
            title = str(items[0].get("name") or "训练")
    except Exception:      # noqa: BLE001
        pass
    is_rest = False
    try:
        ov = A.plan_overrides() or {}
        is_rest = any(x.get("date") == today and x.get("rest")
                      for x in (ov.get("items") or []))
    except Exception:      # noqa: BLE001
        pass
    if is_rest:
        title = "休息"
    body = (
        '<div class="rc-quickrow">'
        '<span class="rc-quickrow-k">今天</span>'
        '<span class="rc-quickmsg" id="rc-rest-note">'
        + ("今天已手动改为休息" if is_rest else "按原定课表执行")
        + '</span></div>'
        f'<button class="btn {"ghost" if is_rest else "primary"} sm" type="button" '
        f'id="rc-rest-go" data-rest="{0 if is_rest else 1}">'
        f'{"恢复课表" if is_rest else "今天改休息"}</button>')
    return (_panel("今日休息", body, win=f"今天 · {title}")
            .replace('class="rc-panel"', 'class="rc-panel" id="rc-rest"', 1)
            .replace('<span class="rc-win">',
                     '<span class="rc-win" id="rc-rest-win">', 1)
            + _REST_JS)


# ---------------------------------------------------------------- AI

def _ai_unavailable(j: dict) -> str:
    """AI 没配好时的空态：别只说「失败」，要说去哪配。"""
    kind = str(j.get("kind") or "")
    err = str(j.get("error") or "暂时拿不到建议")
    if kind in ("off", "config", "not_configured") or j.get("off"):
        return _prompt("AI 还没开启或没配置模型。", "/ai#settings", "去设置模型")
    return _prompt(err, "/ai", "打开 AI 教练")


def ai_today() -> str:
    """AI 今日建议。模型结果按「日期 + 数据指纹」缓存，同一天只真正生成一次。"""
    from . import aicoach

    hit = _recent_fail("ai_today")
    if hit:
        return hit
    try:
        j = aicoach.daily_advice()
    except Exception:      # noqa: BLE001 - 只坏这一张卡
        return _fail_block("ai_today", _panel(
            "AI 今日建议",
            _prompt("暂时无法生成今日建议，请稍后重试。", "/ai", "打开 AI 教练")))
    if not j.get("ok"):
        html = _panel("AI 今日建议", _ai_unavailable(j))
        # 「没开/没配」不节流：用户去设置一下回来就该能试；
        # 网络或模型错误才停 10 分钟，避免一开首页就重试。
        if str(j.get("kind") or "") in ("off", "config", "not_configured") \
                or j.get("off"):
            return html
        return _fail_block("ai_today", html)
    _clear_fail("ai_today")
    body = (f'<b class="rc-ai-h">{esc(j.get("headline") or "今日建议")}</b>')
    if j.get("focus"):
        body += f'<p class="rc-ai-f">{esc(j.get("focus"))}</p>'
    dos = j.get("dos") or []
    donts = j.get("donts") or []
    if dos or donts:
        body += '<ul class="rc-ai-ul">'
        body += "".join(f'<li><i class="yes">✓</i><span>{esc(x)}</span></li>'
                        for x in dos)
        body += "".join(f'<li><i class="no">×</i><span>{esc(x)}</span></li>'
                        for x in donts)
        body += '</ul>'
    if j.get("watch"):
        body += f'<div class="rc-ai-warn">⚠ {esc(j.get("watch"))}</div>'
    if j.get("why"):
        body += (f'<details class="fold"><summary>为什么这么安排'
                 f'<span class="fx">›</span></summary>'
                 f'<div class="foldbody"><p class="note">{esc(j.get("why"))}</p>'
                 '</div></details>')
    meta = ("今日已生成" if j.get("cached") else "刚刚生成")
    _m = str(j.get("model") or "")
    _meta_txt = f"{_m} · {meta}" if _m else meta
    body += (f'<div class="rc-ai-meta">{esc(_meta_txt)}</div>'
             '<div class="pager"><a class="btn sm" href="/ai#today">'
             '打开 AI 教练 →</a></div>')
    return _panel("AI 今日建议", body, win=str(j.get("date") or ""))


def ai_coach() -> str:
    """教练点评：只读缓存，不因为这块去调一次模型（那是按次计费的）。"""
    from . import aicoach

    try:
        hit = aicoach.cached_note()
    except Exception:      # noqa: BLE001
        hit = None
    if not hit or not hit.get("text"):
        return _panel("教练点评",
                      _prompt("今天还没有教练点评，前往教练页即可生成。",
                              "/ai#today", "去教练页"))
    body = (f'<p class="rc-ai-note">{esc(hit.get("text"))}</p>'
            f'<div class="rc-ai-meta">{esc(str(hit.get("model") or ""))}'
            f' · {esc(str(hit.get("at") or ""))}</div>'
            '<div class="pager"><a class="btn sm" href="/ai#today">'
            '打开 AI 教练 →</a></div>')
    return _panel("教练点评", body)


# ---------------------------------------------------------------- 能力评估

def ability() -> str:
    """能力评估（首页模块）：综合分 + 六维小雷达 + 最强/最弱 + 主攻第一句。

    数据走 `assess.cached()`（磁盘/内存缓存；首页/评估 tab/分享图共用同一份）。
    """
    import re

    from . import ability as ABV
    from . import assess as AS

    try:
        data = AS.cached()
    except Exception:          # noqa: BLE001 - 首页一块可选内容坏了不拖垮整页
        return _panel("能力评估", _prompt("暂时算不出能力评估，稍后再试。",
                                          "/ai#ability", "打开教练"))
    meta = data.get("meta") or {}
    prof = data.get("profile") or {}
    axes = data.get("axes") or {}
    sc = data.get("scores") or {}
    order = sorted(
        ABV.RADAR_ORDER,
        key=lambda k: ((axes.get(k) or {}).get("score")
                       if (axes.get(k) or {}).get("score") is not None else 999))
    if not order or all((axes.get(k) or {}).get("score") is None for k in order):
        return _panel("能力评估", _prompt("还没有足够的跑步记录来评估能力，先同步几次训练。",
                                          "/ai#ability", "打开教练"))
    weak_k = order[0]
    weak = axes.get(weak_k) or {}
    strong_k = max([k for k in ABV.RADAR_ORDER if sc.get(k) is not None],
                   key=lambda k: sc[k], default=None)
    strong = axes.get(strong_k) or {} if strong_k else {}
    weak_name = ABV.SHORT.get(weak_k, "—")
    strong_name = ABV.SHORT.get(strong_k, "—") if strong_k else "—"
    weak_full = weak.get("name") or weak_name
    weak_sc = weak.get("score")
    strong_sc = sc.get(strong_k) if strong_k else None
    advice = str(weak.get("next") or "").strip()
    # 去掉「主攻 8 周：」这类前缀，只留第一条动作
    if "：" in advice[:12]:
        advice = advice.split("：", 1)[1]
    advice = re.split(r"[；;。]", advice)[0].strip()
    if len(advice) > 36:
        advice = advice[:35] + "…"
    radar = ABV.radar_svg(axes, weak_k, home=True)
    date_txt = str(meta.get("date") or "")
    body = (
        '<div class="rc-ab">'
        '<div class="rc-ab-l">'
        '<div class="rc-ab-score">'
        f'<b>{_f0(prof.get("overall_road"))}</b><small>/100 · 路跑</small>'
        f'<span class="rc-ab-lvl {esc(prof.get("cls") or "")}">{esc(prof.get("level") or "—")}</span>'
        '</div>'
        '<div class="rc-ab-tags">'
        f'最强 <b>{esc(strong_name)} {_f0(strong_sc)}</b><br>'
        f'最弱 <b>{esc(weak_name)} {_f0(weak_sc)}</b></div>'
        + (f'<div class="rc-ab-advice">主攻 <b>{esc(weak_full)}</b>：{esc(advice)}</div>'
           if advice else '')
        + '<div class="rc-ab-meta">'
        f'近 {int(meta.get("window_days") or 90)} 天 {int(meta.get("n_runs_90") or 0)} 次 · '
        f'{_f1(meta.get("total_km_90"))} km · 数据截至 {esc(date_txt)}</div>'
        '<div class="pager"><a class="btn sm primary" href="/ai#ability">查看评估 →</a></div>'
        '</div>'
        f'<div class="rc-ab-r">{radar}</div>'
        '</div>'
    )
    return _panel("能力评估", body, win=f"截至 {date_txt} · 90 天")


def _f0(v) -> str:
    try:
        return "—" if v is None else str(int(round(float(v))))
    except (TypeError, ValueError):
        return "—"


def _f1(v) -> str:
    try:
        return "—" if v is None else f"{float(v):.1f}"
    except (TypeError, ValueError):
        return "—"


# ---------------------------------------------------------------- 小组

def _group_cards(items: list[dict]) -> str:
    """多组时的汇总卡：不猜「该看哪个组」，把每个组本周过得怎么样摆出来。"""
    cards = ""
    for g in items:
        role = {"owner": "组长", "admin": "管理员",
                "coach": "教练"}.get(g.get("role") or "", "成员")
        wk = g.get("week") or {}
        hon = g.get("honors") or {}
        n = int(g.get("member_count") or 0)
        km = float(wk.get("km") or 0)
        tot = float(hon.get("total_km") or 0)
        rk, tt = hon.get("rank"), int(hon.get("total") or 0)
        meta = (f"{n} 人 · 本周全组 {tot:g} km" if tot > 0
                else f"{n} 人 · 本周还没有里程")
        who = (f"第 {int(rk)} 名" if rk and tt > 1
               else ("本周成绩" if rk else "本周还没有记录"))
        cards += (
            f'<a class="gcard" href="/groups/{int(g.get("id") or 0)}">'
            '<div class="gc-h">'
            f'<span class="gc-n">{esc(g.get("name") or "小组")}</span>'
            f'<span class="pill ghost">{esc(role)}</span>'
            '<span class="chev">›</span></div>'
            f'<p class="gc-m">{esc(meta)}</p>'
            f'<div class="gc-me"><span class="rk">{esc(who)}</span>'
            f'<span class="km">{km:g}<i>km</i></span></div></a>')
    return cards


def group() -> str:
    """训练小组：单组看本周榜/赛事/动态，多组看汇总卡。

    只做只读渲染：首页不挂评论框、建赛事表单这些写操作——它们要页面令牌，
    而且用户本来就要进组页看上下文。远程调用失败只坏这一块。
    """
    from . import account as AC
    from . import group as G
    from .ui import row

    try:
        st = AC.state()
    except Exception:      # noqa: BLE001
        st = {}
    if not st.get("logged_in"):
        return _panel("训练小组",
                      _prompt("登录后可以看到小组本周榜、赛事和动态。",
                              "/account?from=groups", "去登录"))
    hit = _recent_fail("group")
    if hit:
        return hit
    try:
        r = G.groups()
    except Exception:      # noqa: BLE001
        return _fail_block("group", _panel(
            "训练小组", _prompt("暂时连不上小组服务，请稍后重试。",
                                "/groups", "重试")))
    if not r.get("ok"):
        if r.get("need_login"):
            return _panel("训练小组",
                          _prompt("登录已过期，重新登录一下。",
                                  "/account?from=groups", "去登录"))
        return _fail_block("group", _panel(
            "训练小组",
            _prompt(str(r.get("error") or "拉不到小组列表"), "/groups", "重试")))
    _clear_fail("group")
    items = r.get("groups") or []
    if not items:
        return _panel("训练小组",
                      _prompt("还没有加入小组。可以建一个，或用邀请码加入。",
                              "/groups", "去小组页"))
    if len(items) > 1:
        more = ('<div class="pager"><a class="btn sm" href="/groups?list=1">'
                '全部小组 →</a></div>')
        return _panel("训练小组", _group_cards(items) + more,
                      win=f"{len(items)} 个组")

    gid = int(items[0].get("id") or 0)
    today = dt.date.today().isoformat()
    try:
        h = G.home(gid, "week", today)
    except Exception:      # noqa: BLE001
        h = {}
    if not h.get("ok"):
        h = {}
    board = h.get("board") or {}
    chals = h.get("challenges") or {}
    if not board:
        try:
            board = G.board(gid, "week", today)
        except Exception:      # noqa: BLE001
            board = {}
    if not chals:
        try:
            chals = G.challenge_list(gid, today)
        except Exception:      # noqa: BLE001
            chals = {}

    # 本周榜（前 5 + 我自己）
    from .groupui import _rank_row, _chal_prog

    rows = board.get("rows") or []
    top = rows[:5]
    rank_html = "".join(_rank_row(i, x) for i, x in enumerate(top, 1))
    my_at = next((i for i, x in enumerate(rows, 1) if x.get("is_me")), 0)
    if my_at > 5:
        rank_html += ('<div class="rk-gap" aria-hidden="true">⋯</div>'
                      + _rank_row(my_at, rows[my_at - 1]))
    if not rank_html:
        rank_html = '<p class="note">本周还没有队友同步记录，打开应用即可自动更新。</p>'
    rank_block = ('<div class="rc-g-sub">本周榜</div>'
                  '<div class="flat">' + rank_html + '</div>')

    # 赛事（前 3）
    ch_html = ""
    for c in (chals.get("challenges") or [])[:3]:
        pct = float(c.get("pct") or 0)
        ch_html += (f'<a class="chal" href="/groups/{gid}/challenge/'
                    f'{int(c.get("id") or 0)}">'
                    f'<div class="t">{esc(c.get("title"))}'
                    '<span class="chev">›</span></div>'
                    f'<div class="m">{esc(_chal_prog(c))} · {pct:.0f}%</div>'
                    f'<div class="bar{" done" if pct >= 100 else ""}">'
                    f'<i style="width:{min(100, pct):.0f}%"></i></div></a>')
    if ch_html:
        rank_block += ('<div class="rc-g-sub">赛事</div>'
                       '<div class="flat">' + ch_html + '</div>')

    # 动态（前 3，只读摘要）
    try:
        fd = G.feed(gid, today)
    except Exception:      # noqa: BLE001
        fd = {}
    feed_rows = ""
    from . import icons as _ICF

    for a in (fd.get("rows") or [])[:3]:
        km = float(a.get("distance_m") or 0) / 1000.0
        dur = int(a.get("duration_s") or 0)
        bits = []
        if km > 0:
            bits.append(f"{km:.1f} km")
        if dur:
            bits.append(f"{dur // 60}:{dur % 60:02d}")
        feed_rows += row(_ICF.sport_ico(str(a.get("kind") or "")),
                         f'{a.get("alias") or "队友"} · '
                         f'{a.get("kind_name") or "运动"}',
                         f'{str(a.get("date") or "")[5:]} · ' + " · ".join(bits),
                         href=f"/groups/{gid}")
    if feed_rows:
        rank_block += ('<div class="rc-g-sub">大家的动态</div>'
                       '<div class="rc-recent">' + feed_rows + '</div>')

    more = (f'<div class="pager"><a class="btn sm" href="/groups/{gid}">'
            '进入小组 →</a></div>')
    return _panel("训练小组", rank_block + more,
                  win=f'{items[0].get("name") or "小组"}')

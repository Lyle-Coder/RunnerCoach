"""Local training preview and explicit COROS import, shared by desktop and Android."""
from __future__ import annotations

import datetime as dt
import threading

from . import ui

_AUTH_LOCK = threading.Lock()
_AUTH_STATE = {"running": False, "error": ""}


def start_auth():
    """Desktop only: browser login and loopback callback; never uploads a workout."""
    from . import appapi as A
    from .coros_mcp import login_local
    with _AUTH_LOCK:
        if _AUTH_STATE["running"]:
            return {"ok": True, "running": True}
        _AUTH_STATE.update(running=True, error="")
    def work():
        try:
            login_local(A.HOME, A._coros_region(), timeout=300, say=lambda *a: None)
        except Exception as e:
            with _AUTH_LOCK:
                _AUTH_STATE["error"] = str(e)
        finally:
            with _AUTH_LOCK:
                _AUTH_STATE["running"] = False
    threading.Thread(target=work, daemon=True).start()
    return {"ok": True, "running": True}


def auth_status():
    from . import appapi as A
    with _AUTH_LOCK:
        return {**A.coros_mcp_status(), **_AUTH_STATE}


SECTION_NAMES = {1: "热身", 2: "训练", 3: "恢复", 4: "放松"}


def step_rows(sections) -> list[dict]:
    """课次结构 → 可渲染的行。**文本只在这里算**，旧页与 SPA 都拿这份。

    以前这段格式化只存在于 HTML 拼接里（`_step`），搬进 SPA 时唯一的选择是抄
    一遍——「150–160 bpm」和「2:35–2:40 /km」这种写法一抄就会漂。
    """
    rows: list[dict] = []
    for s in sections or []:
        if s.get("intervalGroup"):
            rows.append({"kind": "group", "label": f"重复 {s.get('repeats')} 组",
                         "children": step_rows(s.get("sets") or [])})
            continue
        name = SECTION_NAMES.get(s.get("sectionType"), "训练")
        target = {1: lambda v: f"{v / 1000:g} km",
                  2: lambda v: f"{v / 60:g} 分钟",
                  3: lambda v: f"爬升 {v} m",
                  4: lambda v: "按手表计圈键结束"}.get(
                      s.get("targetType"), lambda v: "")(s.get("targetValue", 0))
        if "intensityType" not in s:
            intensity = "不设置强度提醒"
        else:
            a = s["intensityValueStart"]
            b = s["intensityValueEnd"]
            if s["intensityType"] == 2:
                intensity = f"{a // 60}:{a % 60:02d}–{b // 60}:{b % 60:02d} /km"
            else:
                intensity = f"{a}–{b} " + ("bpm" if s["intensityType"] == 1 else "W")
        rows.append({"kind": "step", "label": f"{name} · {target}",
                     "value": intensity})
    return rows


def _step_html(rows) -> str:
    """行 → 旧页的 HTML。只做排版，文本已经在 `step_rows` 里算好了。"""
    esc = ui.esc
    out = ""
    for r in rows or []:
        if r.get("kind") == "group":
            out += (f'<div class="card"><b>{esc(r.get("label"))}</b>'
                    + _step_html(r.get("children")) + '</div>')
        else:
            out += (f'<div class="kvline"><span>{esc(r.get("label"))}</span>'
                    f'<b>{esc(r.get("value"))}</b></div>')
    return out


def status_payload() -> dict:
    """授权卡片 + 表单限制：一次给全，页面不自己拼「能不能导入」。"""
    st = auth_status()
    today = dt.date.today()
    return {"ok": True,
            "authorized": bool(st.get("authorized")),
            "running": bool(st.get("running")),
            "error": str(st.get("error") or ""),
            "region": str(st.get("region_cn") or st.get("region") or ""),
            "can_refresh": bool(st.get("can_refresh")),
            "today": today.isoformat(),
            "max_date": (today + dt.timedelta(days=90)).isoformat()}


def preview_payload(source_date="", sport="auto", destination="calendar",
                    date="", no_intensity=False) -> dict:
    """预览：包一层 `coros_workout_preview`，把课次结构换成行。

    不创建、不安排任何远程课程——真正的写入只发生在 `submit`。
    """
    from . import appapi as A

    p = A.coros_workout_preview(source_date, sport, destination, date,
                                bool(no_intensity))
    if not p.get("ok"):
        return p
    return {"ok": True, "preview_id": str(p.get("preview_id") or ""),
            "date": str(p.get("date") or ""),
            "warnings": [str(w) for w in (p.get("warnings") or [])],
            "courses": [{"name": str(c.get("courseName") or ""),
                         "description": str(c.get("courseDescription") or ""),
                         "steps": step_rows(c.get("sections"))}
                        for c in (p.get("courses") or [])]}


def recent_payload() -> list[dict]:
    """最近的导入记录（只读）。`state_text` 也在这里定，页面不猜措辞。"""
    from . import appapi as A
    from .coros_mcp import CorosMcp
    from .coros_workout import recent_imports

    out = []
    for row in recent_imports(A.HOME, CorosMcp(A.HOME, A._coros_region())):
        out.append({"import_key": str(row.get("import_key") or ""),
                    "name": str(row.get("name") or "训练"),
                    "date": str(row.get("date") or ""),
                    "state": str(row.get("state") or ""),
                    "state_text": ("已核验" if row.get("state") == "verified"
                                   else "结果待核对（不会自动重发）")})
    return out


def render(qs=None, token="", web=False):
    """导入训练到高驰。`web=True` 是网页版：**页面结构一字不改**，只换三处
    做不到的东西——

    - 表单和脚本指向 `/app/training`（App 是 `/training` 与 `/__training/*`）；
    - 「授权高驰」不能起本机浏览器：回调固定 `127.0.0.1:53682`，服务器上点开
      也回不来。改成「生成链接 → 你在自己电脑上打开 → 把地址栏粘回来」；
    - 返回链接指向 `/app/plan`。

    预览本身完全离线（`local_session` + `build`），所以不授权也能用。
    """
    from . import appapi as A
    esc = ui.esc
    qs = qs or {}
    base = "/app/training" if web else "/training"
    def value(key, default=""):
        return str((qs.get(key) or [default])[0])
    today = dt.date.today().isoformat()
    source_date = value("source_date", today)
    date = value("date", source_date)
    sport = value("sport", "auto")
    destination = value("destination", "calendar")
    no_intensity = value("no_intensity") == "1"
    def options(items, selected):
        return ''.join(f'<option value="{k}"{" selected" if k == selected else ""}>{v}</option>' for k, v in items)
    form = (f'<form method="get" action="{base}" class="card" data-nopush>'
            '<input type="hidden" name="preview" value="1">'
            '<label>训练项目<select name="sport">' + options((("auto", "跟随运动设置"), ("run", "跑步"), ("bike", "骑行")), sport) + '</select></label>'
            f'<label>训练原定日期<input type="date" name="source_date" value="{esc(source_date)}" required></label>'
            '<label>导入位置<select name="destination">' + options((("calendar", "高驰训练日历"), ("library", "高驰训练库（不指定日期）")), destination) + '</select></label>'
            f'<label id="date-label">高驰日历中的训练日期<input type="date" name="date" value="{esc(date)}" min="{today}" max="{(dt.date.today() + dt.timedelta(days=90)).isoformat()}"></label>'
            '<label class="check"><input type="checkbox" name="no_intensity" value="1"' + (' checked' if no_intensity else '') + '>只保留时间、距离和说明，关闭强度提醒</label>'
            '<p class="note">今天的训练建议会参考恢复情况。选其他日期时，当天需要已有备赛课程。高驰里已有的课程会保留。</p>'
            '<button class="btn primary" type="submit">预览训练</button></form>')
    status = A.coros_mcp_status()
    authorized = bool(status.get("authorized"))
    history = ""
    if authorized:
        from .coros_workout import recent_imports
        from .coros_mcp import CorosMcp
        for row in recent_imports(A.HOME, CorosMcp(A.HOME, A._coros_region())):
            state = "已核验" if row["state"] == "verified" else "结果待核对（不会自动重发）"
            date_label = row["date"] or "训练库"
            history += (f'<div class="card"><b>{esc(row["name"])}</b><p class="note">{esc(date_label)} · {state}</p>'
                        + (f'<button class="btn recheck" data-import-key="{row["import_key"]}" type="button">核对这条记录</button>' if row["state"] != "verified" else '') + '</div>')
    pend = A.coros_mcp_pending_info() if web else {"pending": False}
    if web:
        # 网页版不能起本机浏览器：高驰把回调钉死在 `http://127.0.0.1:53682/callback`，
        # 在服务器上点开授权页，同意之后浏览器会去连**用户自己那台机器**的
        # 53682，服务器永远收不到 code。所以走「生成链接 → 自己打开 → 粘回来」，
        # 中间态（PKCE verifier / state）落在 data/coros_pending.json 里跨请求带着。
        if authorized:
            auth = ('<div class="card"><b>高驰官方授权</b><p class="note">高驰已连接。'
                    '导入后，打开高驰 App 把课程同步到设备。</p>'
                    '<form method="post" action="/app/training/auth">'
                    '<button class="btn" type="submit">重新授权</button></form></div>')
        elif not pend.get("pending"):
            auth = ('<div class="card"><b>高驰官方授权</b><p class="note">可以先预览，'
                    '导入时需要连接高驰账号。点下面的按钮生成一条授权链接，'
                    '<b>在你自己的电脑或手机浏览器里</b>打开它完成授权。</p>'
                    '<form method="post" action="/app/training/auth">'
                    '<button class="btn primary" type="submit">生成授权链接</button>'
                    '</form></div>')
        else:
            _url = str(pend.get("url") or "")
            auth = ('<div class="card"><b>高驰官方授权</b>'
                    '<p class="note">在你自己设备的浏览器里打开这条链接并同意授权：</p>'
                    f'<p style="overflow-wrap:anywhere"><a href="{esc(_url)}" target="_blank" '
                    f'rel="noopener noreferrer">{esc(_url)}</a></p>'
                    '<p class="note">同意后浏览器会跳到 '
                    '<code>http://127.0.0.1:53682/callback?code=…</code>，'
                    '那个页面打不开是正常的（那台机器上没有服务）。'
                    '把地址栏里那一整条复制过来，粘在下面。</p>'
                    '<form method="post" action="/app/training/finish" class="card-inline">'
                    '<label>回调地址<input type="text" name="callback" required '
                    'placeholder="http://127.0.0.1:53682/callback?code=…&amp;state=…"></label>'
                    '<div class="webrow"><button class="btn primary" type="submit">'
                    '完成授权</button></div></form>'
                    '<p class="note">链接 15 分钟内有效；过期就刷新这一页重新生成。</p></div>')
    else:
        auth = ('<div class="card"><b>高驰官方授权</b><p class="note">' +
                ('高驰已连接。导入后，打开高驰 App 把课程同步到设备。' if authorized else '可以先预览，导入时再连接高驰账号。') +
                '</p><button class="btn" id="coros-auth" type="button">' + ('重新授权' if authorized else '授权高驰') + '</button></div>')
    preview, content, preview_id = {}, "", ""
    if value("preview") == "1":
        preview = A.coros_workout_preview(source_date, sport, destination, date, no_intensity)
        if not preview.get("ok"):
            content = '<div class="card"><p role="alert">' + esc(preview.get("error")) + '</p></div>'
        else:
            preview_id = preview["preview_id"]
            for course in preview["courses"]:
                content += ('<div class="card"><h3>' + esc(course["courseName"]) + '</h3>' +
                            _step_html(step_rows(course["sections"])) +
                            '<p class="note" style="white-space:pre-wrap">' + esc(course["courseDescription"]) + '</p></div>')
            content += ''.join('<div class="card note">' + esc(w) + '</div>' for w in preview["warnings"])
            content += ('<div class="card"><b>' + esc('安排到 ' + preview["date"] if destination == "calendar" else '仅存入高驰训练库') +
                        '</b><p class="note">确认课程和日期后再导入。如果同一天已有训练，记得一起算进当天的训练量。</p>'
                        '<div class="pager"><button class="btn primary" id="coros-submit" type="button"' + ('' if authorized else ' disabled') +
                        '>导入高驰</button><button class="btn" id="coros-check" type="button">检查导入结果</button></div></div>')
    style = '<style>.training form label{display:block;margin:12px 0}.training input:not([type=checkbox]),.training select{display:block;box-sizing:border-box;width:100%;padding:10px;margin-top:6px;background:var(--bg);color:var(--ink);border:1px solid var(--line);border-radius:8px}.training .check{display:flex;gap:10px;align-items:start}.training .kvline{gap:12px;flex-wrap:wrap}.training .card{overflow-wrap:anywhere}.training button:disabled{opacity:.45}</style>'
    # Values are escaped into data attributes, never interpolated into JavaScript.
    # `__BASE__` 是 App 的 `/training` / 网页的 `/app/training`：两边的页面代码
    # 一字不差，只有这几个地址不同（下面 replace 一次）。
    script = '''<script>(function(){
var root=document.getElementById('training'), msg=document.getElementById('training-result');
var base='__BASE__';
function show(s){msg.textContent=s;}
function post(path,data){data=data||{};data.token=root.dataset.token;
return fetch(base+'/'+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)}).then(function(r){return r.json();});}
var auth=document.getElementById('coros-auth');
if(auth)auth.onclick=function(){
if(window.GC&&GC.action){GC.action('corosTrainingAuth');return;}
auth.disabled=true;show('正在打开高驰官方授权页…');
post('auth').then(function(r){if(!r.ok)throw Error(r.error||'无法打开授权页');
var timer=setInterval(function(){fetch(base+'/status').then(function(x){return x.json();}).then(function(s){
if(!s.running){clearInterval(timer);auth.disabled=false;if(s.error){show(s.error);}else if(s.authorized){location.reload();}}});},2000);
}).catch(function(e){auth.disabled=false;show(e.message);});};
function send(check){var b=document.getElementById('coros-submit'),c=document.getElementById('coros-check');
if(!root.dataset.preview){show('请先预览训练');return;}
b.disabled=true;c.disabled=true;show(check?'正在核对高驰账户…':'正在导入，请稍候…');
post(check?'check':'submit',{preview_id:root.dataset.preview}).then(function(r){
var lines=[r.message||r.error||'操作结束'];(r.items||[]).forEach(function(i){lines.push((i.name||'训练')+'：'+(i.ok?(i.duplicate?'已导入，未重复创建':'已核验'):i.error));});
show(lines.join('\\n'));if(!r.ok&&!r.uncertain)b.disabled=false;c.disabled=false;
}).catch(function(){show('连接断了，暂时不知道是否已导入。请先点「检查导入结果」，再决定要不要重试。');c.disabled=false;});}
var b=document.getElementById('coros-submit'),c=document.getElementById('coros-check');
if(b)b.onclick=function(){send(false);};if(c)c.onclick=function(){send(true);};
document.querySelectorAll('.recheck').forEach(function(button){button.onclick=function(){
button.disabled=true;show('正在核对导入记录…');post('recheck',{import_key:button.dataset.importKey}).then(function(r){
show(r.message||r.error||'核对完成');button.disabled=false;if(r.ok){button.parentNode.querySelector('.note').textContent='已核验，可在高驰 App 同步到设备';button.hidden=true;}
}).catch(function(){button.disabled=false;show('暂时查不到导入结果，请稍后再检查。');});};});
var dest=document.querySelector('[name=destination]');function toggle(){var input=document.querySelector('[name=date]');input.disabled=dest.value==='library';document.getElementById('date-label').hidden=input.disabled;}dest.onchange=toggle;toggle();
})();</script>'''.replace("__BASE__", base)
    body = (style + f'<div class="training" id="training" data-token="{esc(token)}" data-preview="{esc(preview_id)}">' +
            ui.sec("选择本地训练", form) + ui.sec("连接高驰", auth) +
            (ui.sec("导入预览", content) if content else '') +
            (ui.sec("最近导入", history) if history else '') +
            '<div class="card" id="training-result" role="status" aria-live="polite" style="white-space:pre-wrap">预览后点击「导入高驰」才会提交。</div></div>' + script)
    return ui.page("TRAINING · 高驰", "导入跑步与骑行训练", "从本机课表选择训练，预览后导入高驰", body,
                   foot="仅在点击导入后，将所选训练发送至高驰账户。设备同步由高驰 App 完成。",
                   back=("返回训练计划", "/app/plan" if web else "/plan"))

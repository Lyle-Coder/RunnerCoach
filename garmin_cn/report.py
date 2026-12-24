"""每日看板：生成单文件 HTML（无外部依赖，可直接双击打开）。"""
from __future__ import annotations

import datetime as dt
import html as _html
import math
from pathlib import Path

from . import brand as BR
from . import artbase as _ARB
from . import i18n as I18N
from .coach import brief
from .metrics import baseline, num

TYPE_CN = {
    "running": "跑步", "trail_running": "越野跑", "treadmill_running": "跑步机",
    "cycling": "骑行", "road_biking": "公路骑行", "mountain_biking": "山地骑行",
    "swimming": "游泳", "lap_swimming": "泳池", "open_water_swimming": "公开水域",
    "walking": "步行", "hiking": "徒步", "strength_training": "力量",
    "indoor_cardio": "室内有氧", "indoor_cycling": "动感单车", "yoga": "瑜伽",
    "elliptical": "椭圆机", "rowing": "划船", "other": "其他",
}
WEEK_CN = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

CSS = """
:root{
  color-scheme:dark;
  --bg:#070B12; --card:#0F1622; --surface:#0F1622; --surface-2:#141F32;
  --line:rgba(96,165,250,.16); --line-2:rgba(96,165,250,.09);
  --line-brand:rgba(77,163,255,.34);
  --ink:#E8F0FB; --ink-2:#B7C7DD; --muted:#7C8FA8; --faint:#5C6C82; --ink-3:#7C8FA8;
  --green:#34D399; --green-soft:rgba(52,211,153,.14);
  --amber:#F5C26B; --amber-soft:rgba(245,194,107,.14);
  --red:#F87171; --red-soft:rgba(248,113,113,.14);
  --blue:#4DA3FF; --blue-soft:rgba(77,163,255,.14);
  --brand:#4DA3FF; --brand-soft:rgba(77,163,255,.14); --brand-ink:#8CC2FF;
  --cyan:#22D3EE;
  --native-top:#070B12; --native-bottom:#0F1622;
  --native-status:#070B12; --native-nav:#0F1622; --native-accent:#8CC2FF;
}
*{box-sizing:border-box}
/* 背景的两层径向渐变是整页「科技感」的底色：右上蓝、左上青。
   放到固定伪元素而不是 background-attachment:fixed —— 后者会让 WebView
   每次滚动重绘整面背景，中低端机上就是「滚动发涩、下拉闪一下」。 */
body{margin:0;color:var(--ink);background:var(--bg);
  font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif;
  -webkit-font-smoothing:antialiased;line-height:1.6;font-size:14px}
body::before{content:"";position:fixed;inset:0;z-index:-1;pointer-events:none;
  background:radial-gradient(900px 520px at 88% -8%,rgba(59,130,246,.22),transparent 60%),
    radial-gradient(760px 480px at 0% 0%,rgba(34,211,238,.12),transparent 62%)}
.wrap{max-width:1120px;margin:0 auto;padding:28px 20px 56px}
/* 页头只有标题 + 一个动作。以前这里是两个胶囊并排，390 宽下
   「AI 教练」和「数据源 · 上次同步」加起来 402px，必然折成第二行还横向溢出；
   现在数据源退成一行说明文字，动作始终在右上角，窄屏也只有一排。 */
.top{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;
  margin-bottom:18px}
.top-main{min-width:0;flex:1 1 auto}
.top h1{margin:0;font-size:22px;font-weight:600;letter-spacing:.2px}
.top .sub{color:var(--muted);font-size:12.5px;margin-top:4px;
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.top .src{display:flex;align-items:center;gap:6px;margin-top:6px;
  font-size:11.5px;color:var(--faint);min-width:0}
.top .src span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.top-act{flex:0 0 auto;display:inline-flex;align-items:center;justify-content:center;
  gap:5px;min-height:40px;padding:0 14px;border-radius:999px;white-space:nowrap;
  font-size:12.5px;font-weight:600;color:var(--blue);text-decoration:none;
  background:var(--blue-soft);border:1px solid var(--line-brand)}
.top-act:active{background:rgba(77,163,255,.24)}
.dot{width:6px;height:6px;border-radius:50%;background:var(--green);flex:0 0 auto}
.card{background:linear-gradient(180deg,#121B2A,#0F1622);
  border:1px solid var(--line);border-radius:16px;padding:18px;
  box-shadow:inset 0 1px 0 rgba(255,255,255,.04),0 16px 40px -28px rgba(0,0,0,.9)}
.hero{display:grid;grid-template-columns:1.05fr 1.15fr .95fr;gap:14px;margin-bottom:14px}
.metrics{display:grid;grid-template-columns:repeat(6,1fr);gap:14px;margin-bottom:14px}
.two{display:grid;grid-template-columns:1.45fr 1fr;gap:14px;margin-bottom:14px}
h2.sec{font-size:12px;font-weight:600;color:var(--muted);letter-spacing:1.2px;
  margin:26px 0 10px;display:flex;align-items:center;gap:8px}
/* 区块标题右侧的动作（教练点评 → AI 教练）：靠右、可点、别把标题撑成两行 */
h2.sec .sec-act{margin-left:auto;display:inline-flex;align-items:center;
  min-height:36px;font-size:11.5px;font-weight:500;letter-spacing:0;
  color:var(--blue);text-decoration:none;white-space:nowrap}
h2.sec:before{content:"";width:3px;height:12px;border-radius:2px;flex:0 0 auto;
  background:linear-gradient(180deg,var(--blue),var(--cyan));
  box-shadow:0 0 9px rgba(59,130,246,.85)}
.card h3{margin:0 0 12px;font-size:12.5px;font-weight:600;color:var(--muted);letter-spacing:.8px}
.ring-wrap{display:flex;align-items:center;gap:16px}
.ring-num{font-size:32px;font-weight:600;line-height:1;font-variant-numeric:tabular-nums}
.ring-lv{font-size:12.5px;margin-top:5px}
.parts{margin-top:14px;display:flex;flex-direction:column;gap:7px}
.part{display:grid;grid-template-columns:64px 1fr 46px;align-items:center;gap:8px;font-size:12px;color:var(--ink-2)}
.bar{height:5px;border-radius:3px;background:rgba(9,14,22,.9);overflow:hidden}
.bar i{display:block;height:100%;border-radius:3px;
  background:linear-gradient(90deg,#1D5FC4,var(--cyan))}
.part span:last-child{text-align:right;color:var(--muted);font-variant-numeric:tabular-nums}
.sess-type{font-size:21px;font-weight:600;letter-spacing:.2px;margin-bottom:2px}
.sess-meta{display:flex;gap:8px;margin:10px 0 10px;flex-wrap:wrap}
.chip{font-size:12px;padding:3px 9px;border-radius:999px;background:var(--green-soft);color:#6EE7B7}
.chip.gray{background:var(--line-2);color:var(--ink-2)}
.sess-why{font-size:13px;color:var(--ink-2);line-height:1.65}
.flags{list-style:none;padding:0;margin:0;display:flex;flex-direction:column;gap:9px}
.flags li{display:flex;gap:9px;font-size:13px;line-height:1.55;color:var(--ink-2)}
.fdot{width:7px;height:7px;border-radius:50%;margin-top:7px;flex:0 0 auto}
.f-alert{background:var(--red)} .f-warn{background:var(--amber)} .f-ok{background:var(--green)}
.m-val{font-size:24px;font-weight:600;font-variant-numeric:tabular-nums;line-height:1.1;margin-top:2px}
.m-val small{font-size:12px;font-weight:400;color:var(--muted);margin-left:2px}
.m-delta{font-size:11.5px;color:var(--muted);margin-top:3px;font-variant-numeric:tabular-nums}
.m-delta b{font-weight:600}
.up{color:var(--green)} .down{color:var(--red)} .flat{color:var(--muted)}
.m-spark{margin-top:10px;height:34px}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th{text-align:left;font-weight:500;color:var(--muted);font-size:11.5px;padding:0 8px 8px;border-bottom:1px solid var(--line)}
td{padding:9px 8px;border-bottom:1px solid var(--line-2);color:var(--ink-2);font-variant-numeric:tabular-nums}
tr:last-child td{border-bottom:none}
td.name{color:var(--ink);max-width:220px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
/* 活动表 8 列，窄屏放不下：外层容器负责横向滚动，页面本身永不横向偏移。
   之前长活动名会把后面的列推出表格、整页跟着歪——根因是溢出发生在
   body 层；现在溢出被锁在 .tbl-scroll 里。 */
.tbl-scroll{overflow-x:auto;-webkit-overflow-scrolling:touch}
.tbl-scroll table{min-width:620px}
.tag{display:inline-block;font-size:11px;padding:1px 7px;border-radius:5px;
  background:var(--blue-soft);color:var(--blue)}
.note{font-size:13.5px;line-height:1.8;color:var(--ink-2);white-space:pre-wrap}
.note-meta{font-size:11.5px;color:var(--faint);margin-top:12px}
.note-act{display:inline-flex;align-items:center;min-height:40px;margin-top:4px;
  font-size:12.5px;color:var(--blue);text-decoration:none}
.placeholder.live{border-style:solid;border-color:var(--line-brand)}
.placeholder.live b{color:var(--blue)}
.empty{color:var(--faint);font-size:13px}
.placeholder{border:1px dashed var(--line-brand);border-radius:12px;padding:22px;
  text-align:center;background:rgba(9,14,22,.55)}
.placeholder b{display:block;font-size:13px;font-weight:500;color:var(--ink-2);margin-bottom:4px}
.placeholder span{font-size:12.5px;color:var(--faint)}
.legend{display:flex;gap:14px;flex-wrap:wrap;font-size:11.5px;color:var(--muted);margin-top:12px}
.legend i{display:inline-block;width:8px;height:8px;border-radius:2px;margin-right:5px;vertical-align:middle}
.body-grid{display:grid;grid-template-columns:1fr 1.45fr 1fr;gap:14px;margin-bottom:14px}
.bnum{font-size:36px;font-weight:600;line-height:1.05;font-variant-numeric:tabular-nums}
.bnum small{font-size:13px;font-weight:400;color:var(--muted);margin-left:4px}
.bdelta{font-size:11.5px;color:var(--muted);margin-top:8px;line-height:1.75;font-variant-numeric:tabular-nums}
.bdelta b{font-weight:600}
.bgrid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:9px}
/* n3=三格营养素。必须走类而不是内联样式：内联 style 的优先级高于媒体查询，
   窄屏换列的规则会被覆盖；再配 minmax(0,1fr)+bcell min-width:0，
   nowrap 文字才会省略号收尾而不是把格子（连带整页）撑出屏幕。 */
.bgrid.n3{grid-template-columns:repeat(3,minmax(0,1fr))}
.bcell{background:rgba(9,14,22,.55);border:1px solid var(--line-2);
  border-radius:10px;padding:8px 10px;min-width:0}
.bcell b{display:block;font-size:16.5px;font-weight:600;font-variant-numeric:tabular-nums;line-height:1.3}
.bcell b small{font-size:11px;font-weight:400;color:var(--muted);margin-left:2px}
.bcell span{font-size:11px;color:var(--muted);display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
html[lang="en"] .bcell span{white-space:normal;overflow:visible;text-overflow:clip;line-height:1.35}
.bnote{font-size:11.5px;color:var(--faint);line-height:1.75;margin-top:10px}
.nbar{display:flex;height:10px;border-radius:5px;overflow:hidden;margin:4px 0 12px;background:var(--line-2)}
.nbar i{display:block;height:100%}
.nlist{list-style:none;padding:0;margin:0;display:flex;flex-direction:column;gap:8px}
.nlist li{font-size:12px;line-height:1.65;color:var(--ink-2);padding-left:15px;position:relative}
.nlist li:before{content:"";position:absolute;left:0;top:7px;width:5px;height:5px;
  border-radius:50%;background:var(--green);flex:0 0 auto}
.nlist li.warn:before{background:var(--amber)}
.nlist li.alert:before{background:var(--red)}
.kv{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin-top:14px}
.kv div{background:rgba(9,14,22,.55);border:1px solid var(--line-2);
  border-radius:10px;padding:10px 12px;min-width:0}
.kv b{display:block;font-size:16px;font-weight:600;font-variant-numeric:tabular-nums}
.kv span{font-size:11.5px;color:var(--muted)}
.foot{margin-top:26px;font-size:11.5px;color:var(--faint);line-height:1.9;border-top:1px solid var(--line);padding-top:14px;text-align:center}
.foot .rc-foot{margin-right:0;gap:6px;justify-content:center}
.foot .rc-foot .copy{color:var(--faint);font-weight:400}
.calc-link{appearance:none;border:0;background:none;padding:10px 0;min-height:44px;
  font:inherit;font-size:12.5px;color:var(--blue);cursor:pointer;text-decoration:none}
.calc-link:active{opacity:.65}
.calc-dlg{width:min(560px,calc(100vw - 28px));max-height:82vh;overflow:auto;margin:auto;
  padding:0;color:var(--ink);background:var(--card);border:1px solid var(--line-brand);
  border-radius:16px;box-shadow:0 28px 80px -24px rgba(0,0,0,.9)}
.calc-dlg::backdrop{background:rgba(3,7,14,.74);backdrop-filter:blur(3px)}
.calc-hd{position:sticky;top:0;z-index:1;display:flex;align-items:center;gap:12px;
  padding:14px 16px;background:var(--card);border-bottom:1px solid var(--line)}
.calc-hd h3{margin:0;font-size:16px;color:var(--ink);flex:1}
.calc-x{appearance:none;border:1px solid var(--line);border-radius:999px;background:none;
  color:var(--ink-2);font:inherit;font-size:12px;padding:0 12px;min-height:34px;cursor:pointer}
.calc-x:focus-visible{outline:none;border-color:var(--blue)}
.calc-body{padding:14px 16px 18px;font-size:13px;line-height:1.75;color:var(--ink-2)}
.calc-body h4{margin:14px 0 4px;font-size:13px;color:var(--ink)}
.calc-body h4:first-child{margin-top:0}
.calc-body p{margin:0 0 8px}
@media(max-width:960px){
  .hero{grid-template-columns:1fr}
  .two{grid-template-columns:1fr}
  .body-grid{grid-template-columns:1fr}
  .metrics{grid-template-columns:repeat(3,1fr)}
}
@media(max-width:560px){
  .wrap{padding:18px 14px 40px}
  .card{padding:14px;border-radius:14px}
  .hero,.two{gap:10px;margin-bottom:10px}
  .metrics{grid-template-columns:repeat(2,1fr);gap:10px;margin-bottom:10px}
  .bgrid{grid-template-columns:repeat(2,minmax(0,1fr))}
  .bgrid.n3{grid-template-columns:repeat(2,minmax(0,1fr))}
  .kv{grid-template-columns:repeat(2,1fr);gap:10px}
  .top h1{font-size:19px}
  .m-val{font-size:21px}
  .ring-num{font-size:28px}
  /* 窄屏让活动名换成两行而不是硬撑宽度：多数日子不再需要横向滚动 */
  td.name{max-width:150px;white-space:normal;word-break:break-word;line-height:1.45}
}
""" + BR.BRAND_CSS + """
/* 完整看板也用同一枚品牌角标；页头与页脚各一处，不压正文。 */
.top .brandline{margin-bottom:4px}
.top .brandline h1{margin:0}
.foot .rc-foot{color:var(--blue);font-weight:600}
.foot .rc-foot .rc-badge{width:18px;height:18px}
"""
CSS = _ARB.wrap(CSS)

# 「教练点评」的异步补全脚本。看板是服务端渲染的静态页，配好模型后
# 点评要现写（一次几秒），所以先给占位、再由页面轮询 /ai/note 把文字换进来。
# 用 textContent 写入，不拼 HTML —— 模型输出里带尖括号也不会变成标签。
NOTE_POLL_JS = """
<script>
(function(){
  var box = document.getElementById('note-live');
  if (!box || !window.fetch) return;
  var date = box.getAttribute('data-date') || '', n = 0, dead = false;
  function fail(msg){
    if (dead) return;
    dead = true;
    box.className = 'placeholder';
    box.innerHTML = '';
    var b = document.createElement('b');
    b.textContent = '这次没能自动生成';
    var s = document.createElement('span');
    s.textContent = msg;
    var a = document.createElement('a');
    a.className = 'note-act'; a.href = '/ai'; a.textContent = '打开 AI 教练 →';
    box.appendChild(b); box.appendChild(s); box.appendChild(a);
  }
  function paint(j){
    dead = true;
    var t = document.createElement('div');
    t.className = 'note'; t.textContent = j.text;
    var m = document.createElement('div');
    m.className = 'note-meta';
    m.textContent = ['AI 教练', j.at, j.model, '按今日数据自动生成']
      .filter(function(x){ return !!x; }).join(' · ');
    box.className = '';
    box.innerHTML = '';
    box.appendChild(t); box.appendChild(m);
  }
  function tick(){
    if (dead) return;
    if (n++ > 24) return fail('等了 60 秒还没结果，检查网络或模型额度。');
    fetch('/ai/note', {method: 'POST', cache: 'no-store',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({date: date})})
      .then(function(r){ return r.json(); })
      .then(function(j){
        if (!j || !j.ok) {
          if (j && j.error) return fail(j.error);
          return setTimeout(tick, 2500);
        }
        if (j.ready && j.text) return paint(j);
        if (!j.configured) return fail('还没配置模型服务。');
        setTimeout(tick, 2500);
      })
      .catch(function(){ fail('自动生成要在 App 或本地服务里才可用。'); });
  }
  setTimeout(tick, 600);
})();
</script>
"""


def esc(s) -> str:
    return _html.escape("" if s is None else str(s))


def fmt(v, unit="", d=0) -> str:
    if v is None:
        return "—"
    try:
        v = float(v)
    except (TypeError, ValueError):
        return "—"
    return f"{v:,.{d}f}{unit}"


def source_badge(store, sync_at: str | None = None) -> tuple[str, str]:
    """徽标文案 (数据源, 上次同步时间)，按库里实际同步过的来源标注。

    双源都同步过就并排写两个；只接了高驰就别再写 Garmin 国区——
    那是 0.3.0 之前写死的文案，真机会误导人。
    """
    if store.get_meta("demo"):
        # demo 库：如实标注，别让演示截图看起来像真实账号数据
        return "DEMO 仿真数据", sync_at or store.get_meta("last_sync") or "未同步"
    g = store.get_meta("last_sync")
    c = store.get_meta("last_sync_coros")
    names = []
    if g:
        names.append("Garmin 国区")
    if c:
        names.append("COROS 高驰")
    label = " + ".join(names) if names else "未连接数据源"
    ts = sync_at or max([x for x in (g, c) if x], default=None) or "尚未同步"
    return label, ts


def source_foot(store) -> str:
    """页脚「数据来源」行：同样按实际数据源列。"""
    g = store.get_meta("last_sync")
    c = store.get_meta("last_sync_coros")
    names = []
    if g:
        names.append("Garmin Connect 国区（connect.garmin.cn /gc-api）")
    if c:
        names.append("COROS 训练平台（Training Hub Web API）")
    return "；".join(names) if names else "本地库"


def spark(points: list[tuple[str, float]], color="#34D399", w=150, h=34) -> str:
    if len(points) < 2:
        return f'<svg viewBox="0 0 {w} {h}" width="100%" height="{h}"></svg>'
    vals = [p[1] for p in points]
    lo, hi = min(vals), max(vals)
    rng = (hi - lo) or 1
    pad = 3
    n = len(points)
    xy = []
    for i, v in enumerate(vals):
        x = pad + i * (w - pad * 2) / (n - 1)
        y = h - pad - (v - lo) / rng * (h - pad * 2)
        xy.append((x, y))
    line = "M " + " L ".join(f"{x:.1f} {y:.1f}" for x, y in xy)
    area = line + f" L {xy[-1][0]:.1f} {h} L {xy[0][0]:.1f} {h} Z"
    return (
        f'<svg viewBox="0 0 {w} {h}" width="100%" height="{h}" preserveAspectRatio="none">'
        f'<path d="{area}" fill="{color}" opacity="0.10"/>'
        f'<path d="{line}" fill="none" stroke="{color}" stroke-width="1.6" stroke-linejoin="round"/>'
        f'<circle cx="{xy[-1][0]:.1f}" cy="{xy[-1][1]:.1f}" r="2.4" fill="{color}"/>'
        "</svg>"
    )


def donut(score, color, size=104, stroke=9) -> str:
    r = (size - stroke) / 2
    c = 2 * math.pi * r
    pct = 0 if score is None else max(0, min(100, score)) / 100
    return (
        f'<svg width="{size}" height="{size}" viewBox="0 0 {size} {size}">'
        f'<circle cx="{size/2}" cy="{size/2}" r="{r}" fill="none" stroke="#243246" stroke-width="{stroke}"/>'
        f'<circle cx="{size/2}" cy="{size/2}" r="{r}" fill="none" stroke="{color}" stroke-width="{stroke}"'
        f' stroke-linecap="round" stroke-dasharray="{c*pct:.1f} {c:.1f}"'
        f' transform="rotate(-90 {size/2} {size/2})"/>'
        "</svg>"
    )


def load_chart(dates, loads, ctl, atl, w=620, h=150) -> str:
    if not loads:
        return '<p class="empty">暂无负荷数据</p>'
    n = len(loads)
    pad_l, pad_b = 8, 22
    hi = max(max(loads), max(ctl) if ctl else 0) or 1
    bw = (w - pad_l * 2) / n
    bars = []
    for i, v in enumerate(loads):
        bh = (v / hi) * (h - pad_b - 6) if hi else 0
        x = pad_l + i * bw
        color = "#34D399" if v > 0 else "#243246"
        bars.append(
            f'<rect x="{x+bw*0.18:.1f}" y="{h-pad_b-bh:.1f}" width="{bw*0.64:.1f}" height="{max(bh,0):.1f}"'
            f' rx="2" fill="{color}" opacity="{0.85 if v>0 else 1}"/>'
        )

    def poly(series, color):
        if not series or len(series) < 2:
            return ""
        pts = []
        for i, v in enumerate(series):
            x = pad_l + i * bw + bw / 2
            y = h - pad_b - (v / hi) * (h - pad_b - 6)
            pts.append(f"{x:.1f} {y:.1f}")
        return f'<polyline points="{" ".join(pts)}" fill="none" stroke="{color}" stroke-width="1.5" opacity="0.9"/>'

    labels = []
    step = max(1, n // 6)
    for i in range(0, n, step):
        x = pad_l + i * bw + bw / 2
        labels.append(
            f'<text x="{x:.1f}" y="{h-6}" font-size="10" fill="#6E7F97" text-anchor="middle">{dates[i][5:]}</text>'
        )
    return (
        f'<svg viewBox="0 0 {w} {h}" width="100%" height="{h}">'
        + "".join(bars) + poly(ctl, "#4DA3FF") + poly(atl, "#F5C26B")
        + "".join(labels) + "</svg>"
    )


def sleep_bar(deep, light, rem, awake, w=360, h=26) -> str:
    segs = [(deep, "#2F6FD0"), (light, "#4C8EE8"), (rem, "#7FC4FF"), (awake, "#55677F")]
    total = sum(v for v, _ in segs if v)
    if not total:
        return '<p class="empty">昨晚没有睡眠记录</p>'
    x = 0
    parts = []
    for v, color in segs:
        if not v:
            continue
        wd = v / total * w
        parts.append(f'<rect x="{x:.1f}" y="0" width="{max(wd-1.5,1):.1f}" height="{h}" rx="4" fill="{color}"/>')
        x += wd
    return f'<svg viewBox="0 0 {w} {h}" width="100%" height="{h}">' + "".join(parts) + "</svg>"


def metric_card(label, value, unit, delta, delta_good, points, color, extra="", delta_unit=""):
    cls = "flat"
    arrow = ""
    if delta is not None:
        if abs(delta) < 0.05:
            cls = "flat"
        elif delta > 0:
            cls, arrow = ("up", "▲") if delta_good == "up" else ("down", "▲")
        else:
            cls, arrow = ("up", "▼") if delta_good == "down" else ("down", "▼")
    dhtml = ""
    if delta is not None:
        dhtml = f'<div class="m-delta">较 7 天 <b class="{cls}">{arrow} {abs(delta):g}{delta_unit}</b></div>'
    elif extra:
        dhtml = f'<div class="m-delta">{extra}</div>'
    return (
        f'<div class="card"><h3>{label}</h3>'
        f'<div class="m-val">{value}<small>{unit}</small></div>{dhtml}'
        f'<div class="m-spark">{spark(points, color)}</div></div>'
    )



def _chg(v, unit="", good_down=True, digits=2) -> str:
    """体成分变化：只有「好/坏」明确的才上色，体重绝对值本身不下判断。"""
    if v is None:
        return '<span style="color:var(--faint)">样本不足</span>'
    if abs(v) < 10 ** (-digits) / 2:
        return '<b style="color:var(--muted)">持平</b>'
    good = (v < 0) if good_down else (v > 0)
    color = "var(--green)" if good else "var(--red)"
    arrow = "▼" if v < 0 else "▲"
    return f'<b style="color:{color}">{arrow} {abs(v):.{digits}f}{unit}</b>'


def body_block(bd: dict) -> str:
    """身体成分：体重趋势 + 各项体成分 + 与负荷的联合结论。

    小米秤给的是 BIA 估算，绝对误差大但同一个人同一时段的**相对变化**可用，
    所以这里一律并列「最新值」和「变化量」，并且把跨度写出来，避免误读。
    """
    if not bd or not bd.get("latest"):
        return ""
    stale = bd.get("stale_days")
    when = esc(bd.get("latest_date") or "")
    when_txt = f"{when[5:]} 称重" + (f" · {stale} 天前" if stale else " · 今天")

    d7 = bd.get("delta_w")
    d4w = bd.get("delta_4w")
    pct = bd.get("delta_pct_w")
    pct_html = f'<span style="color:var(--faint)">（{pct:+.1f}%）</span>' if pct is not None else ""
    d7_html = (f'7 天均值 {_chg(d7, " kg")}{pct_html}' if d7 is not None
               else '<span style="color:var(--faint)">7 天对比样本不足</span>')
    d4w_html = ""
    if d4w is not None:
        days = bd.get("delta_4w_days") or 28
        label = "较 4 周前" if days <= 32 else f"较 {days} 天前"
        d4w_html = f'<br>{label} {_chg(d4w, " kg")}'

    def cell(label, value, unit="", sub="", digits=1):
        v = "—" if value is None else f"{value:.{digits}f}"
        return (f'<div class="bcell"><b>{v}<small>{unit}</small></b>'
                f'<span>{label}{(" · " + sub) if sub else ""}</span></div>')

    fat_d = bd.get("fat_delta")
    fat_sub = (f'{bd.get("fat_delta_span")} 天 {fat_d:+.1f} pt' if fat_d is not None else "变化样本不足")
    mus_d = bd.get("muscle_delta")
    mus_sub = (f'{bd.get("muscle_delta_span")} 天 {mus_d:+.1f} kg' if mus_d is not None else "变化样本不足")
    wat_d = bd.get("water_delta")
    wat_sub = (f'{bd.get("water_delta_span")} 天 {wat_d:+.1f}%' if wat_d is not None else "")

    cells = "".join([
        cell("体脂率", bd.get("body_fat"), "%", fat_sub),
        cell("脂肪量", bd.get("fat_mass"), "kg", "体重×体脂率"),
        cell("肌肉量", bd.get("muscle"), "kg", mus_sub),
        cell("瘦体重", bd.get("lean_mass"), "kg", "体重−脂肪"),
        cell("水分率", bd.get("water"), "%", wat_sub),
        cell("内脏脂肪", bd.get("visceral"), "级", "≤9 正常" if bd.get("visceral") else "", 0),
        cell("基础代谢", bd.get("bmr"), "kcal", "静息消耗", 0),
        cell("BMI", bd.get("bmi"), "", "来源设备估算", 1),
    ])

    lv = bd.get("level") or "none"
    vcolor = {"good": "var(--green)", "watch": "var(--amber)",
              "warn": "var(--red)"}.get(lv, "var(--ink-2)")
    score = bd.get("score")
    score_html = (f'<div class="bnote" style="margin-top:0">体成分评分 '
                  f'<b style="color:var(--ink)">{score:.0f}</b> / 100（秤自评，仅作参考）</div>'
                  if score else "")

    return f"""
<h2 class="sec">身体成分</h2>
<div class="body-grid">
  <div class="card">
    <h3>体重</h3>
    <div class="bnum">{bd['latest']:.1f}<small>kg</small></div>
    <div class="bdelta">{d7_html}{d4w_html}<br>
      <span style="color:var(--faint)">{when_txt} · 共 {bd.get('count', 0)} 次称重 · {esc(bd.get('source_label') or '体重记录')}</span></div>
    <div class="m-spark" style="margin-top:12px">{spark(bd.get('series') or [], "#F0A97A", h=46)}</div>
  </div>

  <div class="card">
    <h3>体成分明细</h3>
    <div class="bgrid">{cells}</div>
    <div class="bnote">体脂 / 肌肉 / 水分取同一天多次称重的均值；变化量跨度不足 10 天不显示。
      生物电阻抗（BIA）绝对误差 ±3~5 个百分点，看趋势比看单次数值可靠。</div>
  </div>

  <div class="card">
    <h3>体重与训练负荷</h3>
    <div class="sess-why" style="color:{vcolor};font-weight:500">{esc(bd.get('verdict') or '数据不足')}</div>
    {score_html}
    <div class="bnote">同一台秤、晨起空腹、排空后称最可比；训练后立刻称会因脱水低 0.5~1.5 kg。</div>
  </div>
</div>"""


def nutrition_block(nt: dict) -> str:
    """今日营养：目标热量 + 三大营养素 + 2~4 条可执行建议。

    数字全部来自 nutrition.targets()，这里只负责排版——口径的唯一来源是那个模块，
    免得「看板上 1900、教练上下文里 2100」这种自相矛盾。
    """
    if not nt or not nt.get("ok"):
        return ""
    from .nutrition import pct_split

    pp, cp, fp = pct_split(nt)
    bar = (f'<div class="nbar">'
           f'<i style="width:{pp}%;background:#4DA3FF"></i>'
           f'<i style="width:{cp}%;background:#F5C26B"></i>'
           f'<i style="width:{fp}%;background:#F0A97A"></i></div>')

    def cell(label, grams, kcal, pct, color):
        return (f'<div class="bcell"><b>{grams}<small>g</small></b>'
                f'<span style="color:{color}">{label} {pct}% · {kcal} kcal</span></div>')

    cells = (cell("蛋白", nt["protein_g"], nt["protein_kcal"], pp, "#4DA3FF")
             + cell("碳水", nt["carb_g"], nt["carb_kcal"], cp, "#F5C26B")
             + cell("脂肪", nt["fat_g"], nt["fat_kcal"], fp, "#F0A97A"))

    gap = nt["gap"]
    gap_txt = (f"缺口 {gap} kcal" if gap > 0 else
               (f"盈余 {abs(gap)} kcal" if gap < 0 else "热量平衡"))
    burn_note = "估算（日消耗记录不足）" if nt.get("estimated") else f"近 {nt['burn_days']} 天日均"
    today_txt = (f" · 今日已消耗 {nt['burn_today']:.0f}" if nt.get("burn_today") else "")

    rate = nt.get("rate")
    cls = {"fast": "warn", "slow": "warn", "noise": "", "ok": "", "unknown": ""}.get(rate, "")
    items = ""
    for i, a in enumerate(nt.get("advice") or []):
        k = cls if i == 0 else ""
        items += f'<li class="{k}">{esc(a)}</li>'

    eat = nt.get("intake") or {}
    eat_txt = ""
    if eat.get("ok"):
        left = nt.get("left_kcal") or 0
        eat_txt = (f'<br><span style="color:#34D399">已吃 {eat["kcal"]} kcal（{len(eat.get("items") or [])} 餐）· '
                   + (f'还可吃 {left} kcal' if left > 0 else f'已超 {abs(left)} kcal') + '</span>')

    return f"""
<h2 class="sec">今日营养</h2>
<div class="body-grid">
  <div class="card">
    <h3>目标摄入 · {esc(nt['goal_label'])}</h3>
    <div class="bnum">{nt['target_kcal']}<small>kcal</small></div>
    <div class="bdelta">消耗基线 {nt['burn_base']} kcal（{esc(burn_note)}）<br>
      {gap_txt}{today_txt}{eat_txt}<br>
      <span style="color:var(--faint)">BMR {nt['bmr'] or '—'} kcal
      {'· 已按下限抬回' if nt.get('floor_hit') else '· 目标高于 BMR'}</span></div>
  </div>

  <div class="card">
    <h3>三大营养素</h3>
    {bar}
    <div class="bgrid n3">{cells}</div>
    <div class="bnote">碳水 {nt['carb_factor']} g/kg（{esc(nt['carb_reason'])}）；
      蛋白 {nt['protein_g'] / nt['weight']:.1f} g/kg；脂肪下限按 0.6 g/kg 与总热量 22% 取大。</div>
  </div>

  <div class="card">
    <h3>今天怎么吃</h3>
    <ul class="nlist">{items}</ul>
    <div class="bnote">只做静态估算，不记录每一餐：目标值按近几天消耗与体重趋势给，
      体重连掉两周再回来调。</div>
  </div>
</div>"""


def plan_card(plan: dict) -> str:
    """佳明教练计划卡片：本周七天课表 + 今日安排。"""
    from .plan import item_line

    if not plan or not plan.get("available"):
        return ""
    ph = plan.get("phase") or {}
    head = (f'<span class="chip">{esc(plan.get("name") or "训练计划")}</span>'
            f'<span class="chip gray" style="font-size:11px">{esc(plan.get("level") or "—")}</span>'
            f'<span class="chip gray" style="font-size:11px">{plan.get("weeks") or "—"} 周</span>'
            f'<span class="chip gray" style="font-size:11px">每周约 {plan.get("per_week") or "—"} 次</span>')
    if ph.get("label"):
        head += f'<span class="chip gray" style="font-size:11px">{esc(ph["label"])} · {esc(ph.get("end") or "")} 前</span>'

    rows = []
    today = (plan.get("today") or {}).get("date")
    for d in plan.get("week") or []:
        is_today = d["date"] == today
        mark = ' style="background:rgba(59,130,246,.14)"' if is_today else ""
        label = "今天" if is_today else d["dow"]
        if d["rest"]:
            body = '<span style="color:#7C8FA8">休息</span>'
        else:
            body = "；".join(esc(item_line(x)) for x in d["items"])
        rows.append(
            f'<tr{mark}><td style="white-space:nowrap;color:#93A6BF">{esc(d["date"][5:])}'
            f'<span style="margin-left:6px;color:#6E7F97">{esc(label)}</span></td>'
            f'<td>{body}</td></tr>'
        )

    t = plan.get("today") or {}
    if t.get("rest"):
        today_txt = "教练今天没安排训练，是休息日。"
        if plan.get("next_date"):
            today_txt += f'下一次：{esc(plan["next_date"][5:])} ' + "；".join(
                esc(item_line(x)) for x in plan.get("next_items") or [])
    else:
        today_txt = "教练安排：" + "；".join(esc(item_line(x)) for x in t.get("items") or [])

    return (
        '<div class="card">'
        f'<div class="sess-meta" style="margin-bottom:14px">{head}</div>'
        '<table class="acts" style="margin-top:0">'
        + "".join(rows)
        + "</table>"
        '<p class="sess-why" style="margin-top:14px;font-size:12.5px">'
        f'<b style="font-weight:500">今日</b> · {today_txt}</p>'
        '<p style="font-size:11.5px;color:#6E7F97;margin:8px 0 0">'
        "上方的「今日训练建议」参考了你的恢复度。若和佳明教练的课表有冲突，建议选强度或训练量更低的安排。</p>"
        "</div>"
    )


def race_card(d: dt.date) -> str:
    """105K 备赛课表卡片：与执行卡 / 逐日课表同源，优先级高于佳明教练计划。"""
    from . import raceplan

    if not raceplan.available():
        return ""
    info = raceplan.day_info(d)
    if not info:
        return ""
    rows = []
    for r in raceplan.week_rows(d):
        is_today = r["date"] == d.isoformat()
        mark = ' style="background:rgba(59,130,246,.14)"' if is_today else ""
        label = "今天" if is_today else r["dow"]
        if r["kind"] == "rest":
            body = '<span style="color:#7C8FA8">休</span>'
        else:
            body = esc(r["main"]) + (f' · {esc(r["sub"])}' if r["sub"] else "")
        rows.append(
            f'<tr{mark}><td style="white-space:nowrap;color:#93A6BF">{esc(r["date"][5:])}'
            f'<span style="margin-left:6px;color:#6E7F97">{esc(label)}</span></td>'
            f'<td>{body}</td></tr>'
        )
    # 赛事页入口：倒计时 + 最紧 CP 的门票，点进 /event 看完整余量表与路线
    ev_chip = ""
    try:
        from . import event as _ev
        _cd = _ev.countdown(today=d)
        _tight = _cd["tightest"]
        if _tight:
            _tm = int(_tight["margin_s"])
            _t = (f'{_tm // 3600}h{_tm % 3600 // 60:02d}m' if abs(_tm) >= 3600
                  else f'{_tm // 60}m')
            _tail = f'CP{_tight["idx"]} 余量 {_t}'
        else:                      # 没有 CP 表：只报倒计时，不编余量
            _tail = f'{_cd["dist"]:.0f} km / +{_cd["ascent"]:,}'
        ev_chip = (f'<a class="chip" href="/event?slug={_cd["slug"]}" '
                   f'style="text-decoration:none">'
                   f'🏔 {_cd["days"]} 天 · {_tail} →</a>')
    except Exception:
        ev_chip = ""
    head = (f'<span class="chip">105K 备赛 · W{info["week"]} {esc(info["phase"])}期</span>'
            f'<span class="chip gray" style="font-size:11px">本周 {info["week_km"]} km / +{info["week_vert"]:,} m</span>'
            + ev_chip)
    today_txt = (f'{info["abbr"]}' + (f' · {info["sub"]}' if info["sub"] else "")
                 + (f' · {info["tip"]}' if info["tip"] else ""))
    return (
        '<div class="card">'
        f'<div class="sess-meta" style="margin-bottom:14px">{head}</div>'
        '<table class="acts" style="margin-top:0">'
        + "".join(rows)
        + "</table>"
        f'<p class="sess-why" style="margin-top:14px;font-size:12.5px">'
        f'<b style="font-weight:500">今日</b> · {esc(today_txt)}</p>'
        '<p style="font-size:11.5px;color:#6E7F97;margin:8px 0 0">'
        "与下方佳明教练课表冲突时，以这一栏为准（数据与执行卡 plan-105k-card 同源）。</p>"
        "</div>"
    )


IMP_CSS = """
/* ---------- 今日训练 → 能力画像（impact；颜色全取主题变量） ---------- */
.imp{margin-bottom:14px}
.imp-top{display:flex;align-items:flex-start;justify-content:space-between;gap:12px;flex-wrap:wrap}
.imp-course{min-width:0}
.imp-course b{font-size:21px;font-weight:600;letter-spacing:.2px;color:var(--ink)}
.imp-kind{display:inline-block;margin-left:8px;vertical-align:2px;font-size:11px;font-weight:600;
  padding:3px 9px;border-radius:999px;background:var(--blue-soft);color:var(--brand-ink);
  border:1px solid var(--line-brand)}
.imp-sub{margin-top:5px;font-size:12px;color:var(--muted)}
.imp-flag{flex:none;display:flex;align-items:baseline;gap:6px;padding:7px 12px;border-radius:12px;
  background:rgba(34,211,238,.08);border:1px solid rgba(34,211,238,.3);font-size:11.5px;
  color:var(--muted);white-space:nowrap}
.imp-flag b{font-size:15px;font-weight:600;color:var(--cyan)}
.imp-flag em{font-style:normal;font-size:11px;color:var(--muted)}
.imp-main{display:grid;grid-template-columns:338px minmax(0,1fr);gap:12px;margin-top:14px;align-items:stretch}
/* 六维雷达：当前能力形状 + 本次指向 / P0 短板；颜色全取主题变量 */
.imp-radar{border:1px solid var(--line-2);border-radius:12px;padding:10px 8px 8px;
  background:var(--surface-2);min-width:0;display:flex;flex-direction:column;justify-content:space-between}
.imp-rh{display:flex;align-items:baseline;justify-content:space-between;gap:8px;padding:0 5px;
  font-size:11.5px;color:var(--muted);font-weight:600;letter-spacing:.3px}
.imp-rh em{font-style:normal;font-size:11px;font-weight:400;color:var(--faint);letter-spacing:0}
.imp-rsvg{display:block;width:100%;max-width:324px;height:auto;margin:2px auto 0;overflow:visible}
.imp-ring{fill:none;stroke:var(--line);stroke-width:1}
.imp-fair{fill:none;stroke:var(--brand);stroke-opacity:.48;stroke-width:1.2;stroke-dasharray:4 4}
.imp-spoke{stroke:var(--line);stroke-width:1}
.imp-shape{fill:var(--brand);fill-opacity:.15;stroke:var(--brand);stroke-width:2;stroke-linejoin:round}
.imp-pt{fill:var(--brand);stroke:var(--surface-2);stroke-width:1.6}
.imp-halo{fill:none;stroke-width:1.2}
.imp-halo.tgt{stroke:var(--brand);stroke-opacity:.5}
.imp-halo.weak{fill:var(--red);fill-opacity:.16;stroke:var(--red);stroke-opacity:.45}
.imp-lb{font-size:12px;fill:var(--muted)}
.imp-lb-v{font-size:15px;font-weight:700;fill:var(--ink);font-variant-numeric:tabular-nums}
.imp-lb.tgt .imp-lb-n{fill:var(--brand-ink);font-weight:600}
.imp-lb.tgt .imp-lb-v{fill:var(--brand-ink)}
.imp-lb.weak .imp-lb-n{fill:var(--red);font-weight:600}
.imp-lb.weak .imp-lb-v{fill:var(--red)}
.imp-pt.tgt{fill:var(--brand)}
.imp-pt.weak{fill:var(--red)}
.imp-rl{display:flex;align-items:center;flex-wrap:wrap;gap:4px 12px;padding:2px 5px 0;
  font-size:11px;color:var(--muted)}
.imp-rl span{display:inline-flex;align-items:center;gap:5px}
.imp-rl i{display:inline-block;width:8px;height:8px;border-radius:50%;flex:none}
.imp-rl i.t{background:var(--brand)}
.imp-rl i.p{background:var(--red)}
.imp-cols{display:grid;grid-template-columns:1fr;gap:8px;min-width:0}
.imp-col{border:1px solid var(--line-2);border-radius:12px;padding:12px;background:var(--surface-2);min-width:0}
.imp-col h4{margin:0 0 6px;font-size:11.5px;font-weight:600;color:var(--muted);letter-spacing:.5px;
  display:flex;align-items:center;gap:6px}
.imp-n{display:inline-flex;width:16px;height:16px;border-radius:50%;background:var(--line-2);
  color:var(--ink-2);font-size:11px;font-style:normal;align-items:center;justify-content:center;flex:none}
.imp-big{font-size:19px;font-weight:600;line-height:1.25;color:var(--ink);font-variant-numeric:tabular-nums}
.imp-big small{font-size:11.5px;font-weight:400;color:var(--muted);margin-left:2px}
.imp-big s{text-decoration:none;color:var(--muted);font-weight:500}
.imp-big b{font-weight:600}
.imp-big b.down{color:var(--red)}
.imp-big b.up{color:var(--green)}
.imp-big b.ok{color:var(--cyan)}
.imp-col p{margin:5px 0 0;font-size:12px;line-height:1.65;color:var(--ink-2)}
.imp-note{margin:12px 0 0;padding-top:11px;border-top:1px dashed var(--line-2);
  font-size:12.5px;line-height:1.65;color:var(--ink-2)}
@media(max-width:720px){
  .imp-main{grid-template-columns:1fr}
  .imp-rsvg{max-width:330px}
  .imp-cols{grid-template-columns:1fr}
  .imp-col{padding:10px 12px}
}
@media(max-width:380px){
  .imp-rsvg{max-width:100%}
  .imp-rh em{display:none}
}
"""


_IMP_SHORT = {"aerobic": "有氧", "speed": "速度", "climb": "爬升",
              "endurance": "耐力", "late": "后程", "recovery": "恢复"}
_IMP_ORDER = ["aerobic", "speed", "climb", "endurance", "late", "recovery"]


def _imp_radar(axes: dict, target: str | None = None, p0: str | None = None) -> str:
    """六维能力雷达（inline SVG，只读）：当前 90 天形状 + 本次指向 / P0 短板。

    颜色全走 CSS 主题变量（.imp-* 类在 IMP_CSS），浅色 / 方舟皮肤自动跟随；
    这里只出几何，不写死颜色。
    """
    import math
    cx, cy, R = 170.0, 130.0, 96.0
    n = len(_IMP_ORDER)

    def pt(i: int, r: float) -> tuple[float, float]:
        a = -math.pi / 2 + i * 2 * math.pi / n
        return cx + r * math.cos(a), cy + r * math.sin(a)

    def ring(r: float) -> str:
        return " ".join(f"{x:.1f},{y:.1f}" for x, y in (pt(i, r) for i in range(n)))

    vals: list[float] = []
    pts: list[tuple[float, float]] = []
    for i, k in enumerate(_IMP_ORDER):
        try:
            v = max(0.0, min(100.0, float(axes.get(k))))
        except (TypeError, ValueError):
            v = 0.0
        vals.append(v)
        pts.append(pt(i, R * v / 100.0))

    out = ['<svg class="imp-rsvg" viewBox="0 0 340 256" role="img" '
           'aria-label="六维能力雷达">']
    for f in (0.2, 0.4, 0.6, 0.8, 1.0):
        if abs(f - 0.6) < 1e-9:
            out.append(f'<polygon class="imp-fair" points="{ring(R * f)}"/>')
        else:
            out.append(f'<polygon class="imp-ring" points="{ring(R * f)}"/>')
    for i in range(n):
        x, y = pt(i, R)
        out.append(f'<line class="imp-spoke" x1="{cx:.0f}" y1="{cy:.0f}" '
                   f'x2="{x:.1f}" y2="{y:.1f}"/>')
    out.append('<polygon class="imp-shape" points="'
               + " ".join(f"{x:.1f},{y:.1f}" for x, y in pts) + '"/>')
    for i, k in enumerate(_IMP_ORDER):
        x, y = pts[i]
        is_t, is_p = (k == target), (k == p0)
        if is_t or is_p:
            cl = "imp-halo weak" if (is_p and not is_t) else "imp-halo tgt"
            out.append(f'<circle class="{cl}" cx="{x:.1f}" cy="{y:.1f}" r="8.5"/>')
        cl = "imp-pt" + (" tgt" if is_t else "") + (" weak" if is_p else "")
        r = 4.4 if (is_t or is_p) else 3.3
        out.append(f'<circle class="{cl}" cx="{x:.1f}" cy="{y:.1f}" r="{r}"/>')

    anchors = ["middle", "start", "start", "middle", "end", "end"]
    lx = [cx, cx + R * 0.866 + 11, cx + R * 0.866 + 11, cx,
          cx - R * 0.866 - 11, cx - R * 0.866 - 11]
    ly = [cy - R - 12, cy - R * 0.5 + 4.5, cy + R * 0.5 + 4.5, cy + R + 22,
          cy + R * 0.5 + 4.5, cy - R * 0.5 + 4.5]
    for i, k in enumerate(_IMP_ORDER):
        cl = "imp-lb" + (" tgt" if k == target else "") + (" weak" if k == p0 else "")
        out.append(
            f'<text class="{cl}" x="{lx[i]:.1f}" y="{ly[i]:.1f}" '
            f'text-anchor="{anchors[i]}">'
            f'<tspan class="imp-lb-n">{_IMP_SHORT[k]}</tspan>'
            f'<tspan class="imp-lb-v" dx="4">{int(round(vals[i]))}</tspan></text>'
        )
    out.append("</svg>")
    return "".join(out)


def _impact_html(imp: dict) -> str:
    """今日训练 → 能力画像影响卡（assess.impact 的确定性输出，只读渲染）。"""
    if not imp or not imp.get("ok") or not imp.get("has_training"):
        return ""
    axes = imp.get("axes") or {}
    tgt = (imp.get("targets") or [None])[0]
    p0 = imp.get("p0") or ""
    ev = imp.get("evidence") or []
    stt = imp.get("state") or {}
    sc = imp.get("score") or {}
    main = imp.get("main") or {}
    short = _IMP_SHORT
    radar = _imp_radar(axes, tgt, p0 or None)
    leg = []
    if tgt and p0 and tgt == p0:
        leg.append(f'<span><i class="t"></i>本次指向 = P0 短板 {esc(short.get(tgt, tgt))}</span>')
    else:
        if tgt:
            leg.append(f'<span><i class="t"></i>本次指向 {esc(short.get(tgt, tgt))}</span>')
        if p0:
            leg.append(f'<span><i class="p"></i>P0 短板 {esc(short.get(p0, p0))}</span>')
    if not leg:
        leg.append('<span>当前六维 · 90 天滚动</span>')
    legend = "".join(leg)

    def _sg(x, d=1):
        try:
            return (f"{float(x):+.{d}f}").replace("-", "−")
        except (TypeError, ValueError):
            return "—"

    # ① 状态（含今日 vs 今日置 0）
    if stt.get("available") and stt.get("tsb_before") is not None:
        tcls = "down" if (stt.get("tsb_delta") or 0) < 0 else "up"
        st_big = (f'TSB <s>{_sg(stt.get("tsb_before"))}</s> → '
                  f'<b class="{tcls}">{_sg(stt.get("tsb"))}</b>')
        st_note = (f'今日 TRIMP {stt.get("trimp")} → ATL {_sg(stt.get("atl_before"))} → {_sg(stt.get("atl"))}'
                   f'（{_sg(stt.get("atl_delta"))}）'
                   f'<br>CTL {_sg(stt.get("ctl_delta"))} · ACWR {stt.get("acwr_before")} → {stt.get("acwr")}'
                   f' · {esc(stt.get("acwr_state") or "")}')
    elif stt.get("available") and stt.get("tsb") is not None:
        st_big = f'TSB <b>{_sg(stt.get("tsb"))}</b>'
        st_note = f'ACWR {stt.get("acwr")} · {esc(stt.get("acwr_state") or "")}'
    else:
        st_big, st_note = "—", "今日状态序列不可用"

    # ② 证据
    ev_big, ev_p = "—", "无关键证据"
    if ev:
        e0 = ev[0]
        ev_big = esc(e0.get("value", "—"))
        parts = [esc(e0.get("label", "")), esc(e0.get("note", ""))]
        ev_p = " · ".join(x for x in parts if x)
        if len(ev) > 1:
            e1 = ev[1]
            ev_p += f'<br>{esc(e1.get("label", ""))}：{esc(e1.get("value", ""))} · {esc(e1.get("note", ""))}'

    sc_big = esc(sc.get("big") or "今日 ±0")
    sc_note = esc(sc.get("note") or "")
    sc_next = esc(sc.get("next") or "")
    p0_txt = esc(imp.get("p0_txt") or "")
    p0_line = f'<br>{p0_txt}' if p0_txt else ""

    if tgt and axes.get(tgt) is not None:
        flag = (f'<div class="imp-flag"><span>主指向</span>'
                f'<b>{short.get(tgt, tgt)} {int(round(float(axes[tgt])))}</b></div>')
    else:
        flag = '<div class="imp-flag"><span>主指向</span><b>—</b><em>辅助活动</em></div>'

    sub = (f'今日 {imp.get("n_acts", 0)} 次活动 · {float(imp.get("km") or 0):.1f} km · '
           f'{int(imp.get("min") or 0)} 分钟 · 设备负荷 {float(imp.get("load") or 0):.0f}')
    return (
        '<h2 class="sec">今日训练 → 能力画像</h2>'
        '<div class="card imp">'
        f'<div class="imp-top"><div class="imp-course"><b>{esc(main.get("short") or "")}</b>'
        f'<span class="imp-kind">{esc(main.get("kind_label") or "")}</span>'
        f'<div class="imp-sub">{esc(sub)} · 主课 {float(main.get("km") or 0):.1f} km / '
        f'{int(main.get("min") or 0)} 分钟</div></div>{flag}</div>'
        '<div class="imp-main">'
        '<div class="imp-radar">'
        '<div class="imp-rh"><span>当前六维能力</span><em>90 天滚动 · 虚线 60 良好线</em></div>'
        f'{radar}'
        f'<div class="imp-rl">{legend}</div>'
        '</div>'
        '<div class="imp-cols">'
        f'<div class="imp-col"><h4><i class="imp-n">1</i>今日状态影响</h4>'
        f'<div class="imp-big">{st_big}</div><p>{st_note}</p></div>'
        f'<div class="imp-col"><h4><i class="imp-n">2</i>证据 · 主指向 {esc(short.get(tgt, "—"))}</h4>'
        f'<div class="imp-big">{ev_big}</div><p>{ev_p}</p></div>'
        f'<div class="imp-col"><h4><i class="imp-n">3</i>能力分</h4>'
        f'<div class="imp-big">{sc_big}</div>'
        f'<p>{sc_note}{("；" + sc_next) if sc_next else ""}{p0_line}</p></div>'
        '</div>'
        '</div>'
        f'<p class="imp-note">{esc(imp.get("headline") or "")}</p>'
        '</div>'
    )


def render(res: dict, store, out_path: Path, sync_at: str | None = None) -> Path:
    from .plan import attach

    attach(res)  # 挂上本地计划快照；没有就静默跳过这一栏
    d = dt.date.fromisoformat(res["date"])
    t = res["today"]
    r = res["readiness"]
    L = res["load"]
    sl = res["sleep"]
    b = brief(res)
    _pc = plan_card(res.get("plan"))
    from .sports import preferred
    _rc = race_card(d) if preferred(res) == "run" else ""
    race_sec = ('<h2 class="sec">105K 备赛 · 本周课表</h2>' + _rc) if _rc else ""
    if _rc:
        plan_sec = ('<h2 class="sec">RunnerCoach 教练 · 本周课表（参考）</h2>' + _pc) if _pc else ""
    else:
        plan_sec = ('<h2 class="sec">RunnerCoach 教练 · 本周课表</h2>' + _pc) if _pc else ""

    tot_sleep = sum(num(sl.get(k), 0) or 0 for k in ("deep_min", "light_min", "rem_min", "awake_min"))
    if tot_sleep:
        sleep_ratio = (
            f"深睡占比 {(sl['deep_min'] or 0) / tot_sleep * 100:.1f}% · "
            f"REM 占比 {(sl['rem_min'] or 0) / tot_sleep * 100:.1f}% · "
            f"睡眠效率 {(1 - (sl['awake_min'] or 0) / tot_sleep) * 100:.0f}%"
        )
    else:
        sleep_ratio = ""

    hist = res["history"]
    dates = [x["date"] for x in hist]
    loads = [L["loads"].get(x, 0) for x in dates]
    ctl = L["ctl_series"][-len(dates):] if L["ctl_series"] else []
    atl = L["atl_series"][-len(dates):] if L["atl_series"] else []
    if L.get("series_dates"):
        ctl_map = dict(zip(L["series_dates"], L["ctl_series"]))
        atl_map = dict(zip(L["series_dates"], L["atl_series"]))
        ctl = [ctl_map.get(day, 0) for day in dates]
        atl = [atl_map.get(day, 0) for day in dates]

    tr = res["trends"]
    # 手动补录小睡后给的是估算分：标「估」，别和设备原始评分混为一谈
    _sleep_sc = (sl.get("score_est") if sl.get("score_est") is not None
                 else sl.get("score"))
    _sleep_tag = "估" if sl.get("score_est") is not None else "评"
    sleep_label = ("睡眠" + (f" · {_sleep_tag} {fmt(_sleep_sc)}"
                             if _sleep_sc is not None else ""))
    # 指标卡按数据可用性出：佳明六件套（睡眠/HRV/静息心率/电量/压力/步数）
    # 有数据就保持原样；高驰没有的（睡眠分期、电量、压力、步数）自动让位给
    # 高驰真有的指标（VO2max/今日负荷/HRV 基线/今日距离），不留「—」空卡。
    has_sleep = sl["total_min"] is not None or any(
        x.get("sleep_total_min") is not None for x in hist)
    today_load = L["loads"].get(res["date"])
    cand = []          # (有数据?, metric_card 结果)

    def _cand(ok, *a, **k):
        cand.append((ok, metric_card(*a, **k) if ok else None))

    _cand(has_sleep, sleep_label,
          fmt(sl["total_min"] / 60, d=1) if sl["total_min"] is not None else "—",
          "小时", tr["sleep"]["delta"], "up",
          res["series"]["sleep_h"], "#4DA3FF", delta_unit=" 分")
    _cand(t.get("hrv_night") is not None,
          "HRV", fmt(t.get("hrv_night")), "ms", tr["hrv"]["delta"], "up",
          res["series"]["hrv"], "#34D399")
    _cand(t.get("resting_hr") is not None,
          "静息心率", fmt(t.get("resting_hr")), "bpm", tr["rhr"]["delta"], "down",
          res["series"]["rhr"], "#F87171")
    _cand(t.get("bb_high") is not None,
          "身体电量", fmt(t.get("bb_high")), "", tr["bb"]["delta"], "up",
          res["series"]["bb"], "#A78BFA")
    _cand(t.get("avg_stress") is not None,
          "压力", fmt(t.get("avg_stress")), "", tr["stress"]["delta"], "down",
          [(x["date"], num(x.get("avg_stress")) or 0) for x in hist
           if num(x.get("avg_stress")) is not None],
          "#F5C26B")
    _cand(t.get("steps") is not None,
          "步数", fmt(t.get("steps")), "", None, "up",
          res["series"]["steps"], "#93A6BF",
          extra=f"目标 {fmt(t.get('step_goal'))}")
    _cand(t.get("vo2max") is not None,
          "VO2max · 未分项", fmt(t.get("vo2max"), d=1), "", tr["vo2max"]["delta"], "up",
          res["series"]["vo2"], "#4ADE80")
    _cand(today_load is not None,
          "今日负荷", fmt(today_load), "", None, "up",
          [(x, L["loads"].get(x) or 0) for x in dates], "#F59E6B")
    _cand(t.get("hrv_weekly") is not None,
          "HRV 基线", fmt(t.get("hrv_weekly")), "ms", None, "up",
          res["series"]["hrv_base"], "#93B4E0")
    _cand(t.get("distance_m") is not None,
          "今日距离", fmt((num(t.get("distance_m")) or 0) / 1000, d=1), "km",
          None, "up", res["series"]["dist_km"], "#22D3EE")
    cards = [c for ok, c in cand if ok][:6]

    # 体重 / 体成分单独成一块（见 body_block）：塞进 6 列指标格里放不下 8 个字段
    bd = res.get("body") or {}
    body_sec = body_block(bd)
    nutri_sec = nutrition_block(res.get("nutrition") or {})

    rhr_base = baseline(hist, "resting_hr")
    hrv_base = baseline(hist, "hrv_night")
    sl_base = baseline(hist, "sleep_total_min")

    def _cmp(cur, base, unit="", invert=False, digits=0):
        if cur is None or base is None:
            return "—", "基线样本不足"
        d = cur - base
        if abs(d) < 0.5:
            return '<b style="color:#7C8FA8">持平</b>', "较 28 天基线"
        sign = "+" if d >= 0 else "−"
        good = (d <= 0) if invert else (d >= 0)
        color = "#34D399" if good else "#F87171"
        return f'<b style="color:{color}">{sign}{abs(d):.{digits}f}{unit}</b>', "较 28 天基线"

    hrv_v, hrv_l = _cmp(num(t.get("hrv_night")), hrv_base, "")
    rhr_v, rhr_l = _cmp(num(t.get("resting_hr")), rhr_base, "", invert=True)
    slp_v, slp_l = _cmp(num(t.get("sleep_total_min")), sl_base, "分", digits=0)
    base_rows = (
        f'<div class="kv" style="margin-top:16px">'
        f'<div><span>HRV</span>{hrv_v}<span style="font-size:11px">{hrv_l}</span></div>'
        f'<div><span>静息心率</span>{rhr_v}<span style="font-size:11px">{rhr_l}</span></div>'
        f'<div><span>睡眠</span>{slp_v}<span style="font-size:11px">{slp_l}</span></div>'
        f"</div>"
    )

    part_html = "".join(
        f'<div class="part"><span>{esc(p["name"])}</span>'
        f'<div class="bar"><i style="width:{p["score"]}%;background:{r["color"]}"></i></div>'
        f'<span>{p["score"]}</span></div>'
        for p in r["parts"]
    )

    flags_html = "".join(
        f'<li><i class="fdot f-{f["level"]}"></i><span>{esc(f["text"])}</span></li>'
        for f in res["flags"]
    )

    sess = b["session"]
    # 点评优先级：人工写的 > AI 已生成（缓存）> AI 正在写（轮询）> 还没配模型
    day = d.isoformat()
    try:
        note = store.note_for(day)
    except Exception:
        note = None
    ai = None
    # 只有近 7 天自动生成：翻旧日历时每打开一天就发一次请求，既费钱也慢。
    # 更早的日期只认缓存，没缓存就空着。
    auto = (dt.date.today() - d).days <= 6
    if not note:
        try:
            from . import aicoach

            # wait=0：页面不等模型。命中缓存立刻用，没命中就丢后台，
            # 下面那段脚本轮询 /ai/note 把结果填进来。
            ai = aicoach.coach_note(day) if auto else aicoach.cached_note(day)
        except Exception:
            ai = None

    if note:
        note_html = (f'<div class="note">{esc(note["text"])}</div>'
                     f'<div class="note-meta">由 {esc(note["source"])} 生成 · '
                     f'{esc(note["created_at"])}</div>')
    elif ai and ai.get("ready"):
        meta = " · ".join(x for x in ("AI 教练", ai.get("at") or "",
                                      ai.get("model") or "") if x)
        note_html = (f'<div class="note">{esc(ai["text"])}</div>'
                     f'<div class="note-meta">{esc(meta)} · 按今日数据自动生成</div>')
    elif ai and ai.get("configured"):
        note_html = (
            f'<div class="placeholder live" id="note-live" data-date="{esc(day)}">'
            '<b>AI 教练正在写这天的点评</b>'
            '<span>首次生成约 10 秒，写好会直接出现在这里，不用刷新。</span>'
            '<a class="note-act" href="/ai">也可以去 AI 教练看 →</a></div>'
            + NOTE_POLL_JS)
    else:
        # 没配模型时别假装能自动生成：说清「配了才有」。
        hint = ("在 AI 教练里配好模型后，这里每天会按当天数据自动补一段。"
                if auto else "历史日期不自动生成点评，只有当天写好的会留在这里。")
        note_html = ('<div class="placeholder"><b>还没有教练点评</b>'
                     f'<span>{hint}</span>'
                     '<a class="note-act" href="/ai">打开 AI 教练 →</a></div>')

    rows = []
    for a in res["activities"][:10]:
        dur = (num(a.get("duration_s")) or 0) / 60
        dist = (num(a.get("distance_m")) or 0) / 1000
        pace = num(a.get("pace_s_km"))
        from .sports import metric_text
        pace_s = metric_text(a)
        # data-aid 给 App 的 WebView 用：点这一行就能出该活动的图。
        # 桌面/静态页面里它只是个无害的自定义属性，不绑事件。
        aid = a.get("activity_id")
        attr = f' data-aid="{esc(str(aid))}"' if aid else ""
        rows.append(
            f"<tr{attr}>"
            f'<td>{esc((a.get("date") or "")[5:])}</td>'
            f'<td><span class="tag">{esc(TYPE_CN.get(a.get("type"), a.get("type") or "—"))}</span></td>'
            f'<td class="name">{esc(a.get("name") or "—")}</td>'
            f'<td>{dur:.0f} 分</td>'
            f'<td>{dist:.2f} km</td>'
            f'<td>{pace_s}</td>'
            f'<td>{fmt(a.get("avg_hr"))}</td>'
            f'<td>{fmt(a.get("load"))}</td>'
            "</tr>"
        )
    table = (
        '<div class="tbl-scroll">'
        "<table><thead><tr><th>日期</th><th>类型</th><th>名称</th><th>时长</th>"
        "<th>距离</th><th>配速 / 均速</th><th>平均心率</th><th>负荷</th></tr></thead><tbody>"
        + ("".join(rows) or '<tr><td colspan="8" class="empty">近 5 周没有活动记录</td></tr>')
        + "</tbody></table></div>"
    )

    acwr_color = "#34D399"
    if L["acwr"] and L["acwr"] > 1.4:
        acwr_color = "#F87171"
    elif L["acwr"] and L["acwr"] < 0.8:
        acwr_color = "#F5C26B"

    # 睡眠债口径注脚：有小睡抵扣时提示一句，免得数字对不上手机上的缺口
    nap_note = ""
    if (sl.get("debt") or {}).get("nap_min"):
        nap_note = "（含小睡）"

    src_label, src_ts = source_badge(store, sync_at)

    # 训练负荷区右侧卡片：有睡眠数据（佳明）出睡眠结构；纯高驰没有睡眠分期，
    # 换成体能面板，别拿「昨晚没有睡眠记录」糊弄人。
    if has_sleep:
        right_panel = f"""<div class="card">
    <h3>昨晚睡眠结构</h3>
    {sleep_bar(sl['deep_min'], sl['light_min'], sl['rem_min'], sl['awake_min'])}
    <div class="legend">
      <span><i style="background:#2F6FD0"></i>深睡 {fmt(sl['deep_min'])} 分</span>
      <span><i style="background:#4C8EE8"></i>浅睡 {fmt(sl['light_min'])} 分</span>
      <span><i style="background:#7FC4FF"></i>REM {fmt(sl['rem_min'])} 分</span>
      <span><i style="background:#55677F"></i>清醒 {fmt(sl['awake_min'])} 分</span>
    </div>
    <div class="kv" style="grid-template-columns:1fr 1fr 1fr">
      <div><b>{fmt(sl['total_h'], ' h', 1)}</b><span>总睡眠</span></div>
      <div><b>{fmt(sl['debt_h'], ' h', 1)}</b><span>近 7 天睡眠债{nap_note}</span></div>
      <div><b>{fmt(sl['nap_min'])} 分</b><span>昨日小睡</span></div>
    </div>
    <p class="sess-why" style="margin-top:12px;font-size:12.5px">
      {esc((sl['start'] or '—')[11:])} 入睡 · {esc((sl['end'] or '—')[11:])} 起床
      {('· 睡眠' + ('估 ' if sl.get('score_est') is not None else '评分 ')
        + fmt(_sleep_sc)) if _sleep_sc is not None else ''}
      {f"· 佳明动态需求 {fmt(round(sl['debt']['need_avg_min'] / 60, 1), ' h', 1)}/晚" if (sl.get('debt') or {}).get('need_avg_min') else ''}
    </p>
    <p class="m-delta" style="margin-top:6px">{sleep_ratio}</p>
  </div>"""
    else:
        vo_v, vo_l = _cmp(num(t.get("vo2max")), baseline(hist, "vo2max"), "", digits=1)
        right_panel = f"""<div class="card">
    <h3>体能与恢复</h3>
    <div class="ring-wrap" style="align-items:center">
      <div>
        <div class="ring-num" style="color:#4ADE80">{fmt(t.get('vo2max'), d=1)}</div>
        <div class="m-delta">VO2max · 最大摄氧量</div>
      </div>
    </div>
    <div class="kv" style="grid-template-columns:1fr 1fr 1fr">
      <div><b>{fmt(t.get('hrv_weekly'), ' ms')}</b><span>HRV 基线</span></div>
      <div><b>{fmt(t.get('resting_hr'), ' bpm')}</b><span>静息心率</span></div>
      <div><b>{fmt(today_load)}</b><span>今日负荷</span></div>
    </div>
    <p class="sess-why" style="margin-top:12px;font-size:12.5px">
      {vo_v}<span style="font-size:11px"> {vo_l}</span> ·
      当前 HRV {fmt(t.get('hrv_night'), ' ms')}，基线 {fmt(t.get('hrv_weekly'), ' ms')}。
    </p>
    <p class="m-delta" style="margin-top:6px">当前数据源未提供睡眠分期，此栏显示体能指标</p>
  </div>"""

    # 秒对读者没用，截到分钟；「尚未同步」这类文案原样保留
    src_line = esc(src_label)
    if src_ts:
        src_line += " · 同步于 " + esc(str(src_ts)[:16])

    _src = "；".join(I18N.t(x) for x in source_foot(store).split("；"))
    _period = ". " if I18N.is_en() else "。"
    calc_modal = f"""
<dialog id="calcDlg" class="calc-dlg" aria-labelledby="calcTitle">
  <div class="calc-hd"><h3 id="calcTitle">这些数据是如何计算的？</h3>
    <button class="calc-x" type="button"
      onclick="document.getElementById('calcDlg').close()">关闭</button></div>
  <div class="calc-body">
    <h4>恢复度</h4>
    <p>恢复度 = 睡眠 35% + HRV 30% + 静息心率 20% + 身体电量 15%。睡眠与身体电量直接用 Garmin 原始 0–100 分；</p>
    <p>HRV 与静息心率以 28 天中位数为基线，持平或更好记满分，HRV 每低 30% 扣满、静息心率每高 6 bpm 扣满。</p>
    <h4>训练负荷</h4>
    <p>训练负荷比（ACWR）用最近 7 天的负荷除以最近 28 天的平均每周负荷。</p>
    <p>长期负荷（CTL）和短期负荷（ATL）分别取 42 天和 7 天的指数移动平均，两者的差值是训练状态（TSB）。</p>
    <h4>综合训练负荷</h4>
    <p>综合训练负荷采用心率负荷（TRIMP），只统计有心率数据的活动。设备负荷和骑行训练压力分数（TSS）各自单独展示。</p>
    <h4>数据来源</h4>
    <p>{I18N.t("数据来源：")}{esc(_src)}{_period}{I18N.t("本页为本地生成，不上传任何数据。")}</p>
  </div>
</dialog>"""

    # 页面抬头的品牌徽标：CSS 改不到内联 SVG 的内部色（它自带深蓝 tile 底），
    # arknights 下直接换成和界面 kicker 一致的青方块。
    try:
        from . import theme as _THR
        _brand_mark = ('<i class="ark-mark"></i>' if _THR.current() == "arknights"
                       else BR.badge_html(24))
    except Exception:
        _brand_mark = BR.badge_html(24)

    # 今日训练 → 能力画像（assess.impact；无训练返回空串，不占版面）
    try:
        from . import assess as _AS
        imp_html = _impact_html(_AS.impact(store.path, day, res))
    except Exception:
        imp_html = ""

    html_doc = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>RunnerCoach 每日看板 · {esc(d)}</title>
<style>{CSS}{IMP_CSS}</style></head><body><div class="wrap">

<div class="top">
  <div class="top-main">
    <div class="brandline">{_brand_mark}<h1>每日看板</h1></div>
    <div class="sub">{esc(d)} {WEEK_CN[d.weekday()]} · 睡眠/恢复/负荷综合分析</div>
    <div class="src"><i class="dot"></i><span>{src_line}</span></div>
  </div>
  <a class="top-act" href="/ai"><span aria-hidden="true">✦</span>AI 教练</a>
</div>

<div class="hero">
  <div class="card">
    <h3>恢复度</h3>
    <div class="ring-wrap">
      <div style="position:relative">{donut(r['score'], r['color'])}</div>
      <div>
        <div class="ring-num" style="color:{r['color']}">{r['score'] if r['score'] is not None else '—'}</div>
        <div class="ring-lv" style="color:{r['color']}">{esc(r['level'])}</div>
        <div class="m-delta" style="margin-top:6px">综合{esc(' / '.join(p['name'] for p in r['parts']) or '可用指标')}</div>
      </div>
    </div>
    <div class="parts">{part_html}</div>
  </div>

  <div class="card">
    <h3>今日训练建议</h3>
    <div class="sess-type">{esc(sess['type'])}</div>
    <div class="sess-meta">
      <span class="chip">{esc(sess['duration'])}</span>
      <span class="chip gray">{esc(sess['intensity'])}</span>
    </div>
    <div class="sess-why">{esc(sess['why'])}</div>
    <div class="sess-meta" style="margin-top:16px;margin-bottom:0">
      <span class="chip gray" style="font-size:11px">恢复度 {r['score'] if r['score'] is not None else '—'}</span>
      <span class="chip gray" style="font-size:11px">ACWR {L['acwr'] or '—'}</span>
      <span class="chip gray" style="font-size:11px">睡眠债 {fmt(sl['debt_h'], ' h', 1)}</span>
      <span class="chip gray" style="font-size:11px">TSB {L['tsb']}</span>
    </div>
  </div>

  <div class="card">
    <h3>关键提示</h3>
    <ul class="flags">{flags_html}</ul>
    {base_rows}
  </div>
</div>

<div class="metrics">{''.join(cards)}</div>

{body_sec}
{nutri_sec}
{race_sec}
{plan_sec}
<h2 class="sec">训练负荷</h2>
<div class="two">
  <div class="card">
    <h3>近 {len(dates)} 天负荷</h3>
    {load_chart(dates, loads, ctl, atl)}
    <div class="legend">
      <span><i style="background:#34D399"></i>每日负荷</span>
      <span><i style="background:#4DA3FF"></i>长期负荷（CTL）</span>
      <span><i style="background:#F5C26B"></i>短期负荷（ATL）</span>
    </div>
    <div class="kv">
      <div><b style="color:{acwr_color}">{L['acwr'] if L['acwr'] else '—'}</b><span>ACWR · {esc(L['acwr_state'])}</span></div>
      <div><b>{L['ctl']}</b><span>长期负荷</span></div>
      <div><b>{L['tsb']}</b><span>训练状态</span></div>
    </div>
  </div>

  {right_panel}
</div>

{imp_html}

<h2 class="sec">教练点评<a class="sec-act" href="/ai">AI 教练 →</a></h2>
<div class="card">{note_html}</div>

<h2 class="sec">最近活动</h2>
<div class="card">{table}</div>

<div class="foot">
  <button class="calc-link" type="button" aria-haspopup="dialog"
    onclick="document.getElementById('calcDlg').showModal()">这些数据是如何计算的？</button>
  <div class="rc-foot">{BR.badge_html(18)}<span>RunnerCoach</span><span class="copy">All rights reserved</span></div>
</div>
{calc_modal}
</div></body></html>"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(I18N.localize_html(html_doc), encoding="utf-8")
    return out_path

# -*- coding: utf-8 -*-
"""网页版的小组：名次、六件衫、足迹、Bingo、赛事、动态。

为什么单独一个模块
------------------
`web.py` 里有登录和「我的小组」列表，那部分只有一百多行。组里的东西信息量
大得多（核心卡 / 榜单 / 赛事 / 三个玩法格 / 动态 / 五个二级页），塞在一起
会到一千行，改一条文案要滚很久。这里只管组，`web.py` 只管壳。

四条规矩
--------
1. **只读**。建赛事、审核、改设置、开关共享都在 App 里。网页这一侧没有
   任何写操作，也就没有 CSRF 面。
2. **二级页一定有返回**：标题上方一条 `‹ 小组`，和 App 的逐级上退对齐
   （`docs/交互树.md` §3）。
3. **榜单第一屏可见**：核心卡下面紧跟本周榜，探索格和动态排后面。
4. **不自己算排名**。全部走 `groups.api_*`，网页和 App 必须是同一份数字。
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import os
import sys
from pathlib import Path

import groups as G
import manage as M

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
try:
    # 格子几何（500 m 网格）和客户端共用一份：自己再写一遍 CELL_M，
    # 两边的「格」迟早会对不上。
    from garmin_cn import explore as EX
except Exception:      # noqa: BLE001 - 没带上 garmin_cn 时足迹页降级成统计
    EX = None

try:
    import expedition as X
except Exception:      # noqa: BLE001 - 远征没部署时其它页照样能开
    X = None

MAP_W, MAP_H = 660, 420
# 足迹默认回看多少周。和 `groups.MAP_WEEKS` / `groupui.MAP_WEEKS_DEFAULT`
# 三处必须一致：服务端夹范围、两端页面默认值都读这个口径。
MAP_WEEKS = 12
SHARED_COLOR = "#F4F7FC"
OWNER_SHARE = 0.65

CSS = """
/* 组页正文仍在用这几套语义化 class（.rk / .seg / .glist / .g3 / .post），
   外壳已经统一成 ui.page 那套（见 web.py::_page）。这里只补 ui 里没有的：
   - `.sec h2` → App 的 `.sec .lab` 观感（小一号、加字距、上面留白）
   - `.g3` 三格网格、`.rk` 榜单行、`.seg` 分段切换
   注意：不要再往这里塞颜色/字体的“重定义”，那是 ui.CSS 的事；
   一旦这里盖住 ui.CSS，两套壳又会分叉。 */
.sec{margin-top:18px}
.sec>h2{font-size:13px;font-weight:700;letter-spacing:.04em;color:var(--ink-2,#AFBDCD);
  margin:0 0 8px;padding:0}
.sec>.card,.sec>.g3{margin-top:0}
.g3{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}
.g3 a{display:block;padding:12px 10px;border-radius:14px;text-decoration:none;
  color:inherit;background:var(--card,#121E2C);border:1px solid var(--line,#23364A)}
.back{display:inline-flex;align-items:center;gap:4px;color:var(--dim);
  font-size:13px;text-decoration:none;margin-bottom:6px;padding:4px 0}
.back:hover{color:var(--fg)}
.mecard{background:linear-gradient(180deg,#1b2433,#161a21);border:1px solid var(--line);
  border-radius:16px;padding:16px;margin-top:12px}
.metop{display:flex;align-items:flex-end;gap:14px}
.metop .rk1{line-height:1;min-width:0}
.metop .rk1 b{font-size:42px;font-variant-numeric:tabular-nums;color:#e8b06a}
.metop .rk1 span{display:block;color:var(--dim);font-size:12px;margin-top:4px}
.metop .nums{display:flex;gap:16px;margin-left:auto;text-align:right}
.metop .nums b{display:block;font-size:19px;font-variant-numeric:tabular-nums}
.metop .nums span{display:block;color:var(--dim);font-size:12px}
.mefoot{display:flex;flex-wrap:wrap;gap:8px;margin-top:14px;align-items:center}
/* `.pill` / `.sub` 原来只在 `manage.py`（管理后台）里有定义，组页借了同名类却
   没有样式：胶囊没底、行内「查看全部」也没有留白——版式体检一量就是 19px 高，
   手指点不中。用户页不引管理后台的样式表，这里各写一份自己的。 */
.pill{display:inline-flex;align-items:center;gap:4px;min-height:28px;padding:2px 9px;
  border-radius:999px;background:#222834;font-size:12px;color:var(--dim);
  white-space:nowrap}
.pill.a{min-height:40px;padding:0 12px;color:#9fd0ff;text-decoration:none}
.pill.a.on{background:rgba(78,161,255,.18);border:1px solid rgba(78,161,255,.55);
  color:#cfe6ff}
.sub{color:var(--dim);font-size:13px;margin:10px 0 0}
.sub a{display:inline-flex;align-items:center;min-height:40px}
.mefoot .pill.a{color:#9fd0ff;text-decoration:none}
.bar{height:6px;border-radius:99px;background:#232a35;overflow:hidden;margin-top:7px}
.bar i{display:block;height:100%;background:var(--brand);border-radius:99px}
.bar i.ok{background:var(--ok)}
.sd{display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--c);
  margin-left:5px;vertical-align:middle}
.sd.dots{background:radial-gradient(circle,#fafcff 34%,#d9534f 36%)}
.g3{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-top:12px}
.g3 a{display:block;background:var(--card);border:1px solid var(--line);border-radius:14px;
  padding:12px;text-decoration:none;color:inherit;min-height:88px}
.g3 a:hover{border-color:#33404f}
.g3 b{display:block;font-size:15px;margin-bottom:6px}
.g3 .v{font-size:18px;font-variant-numeric:tabular-nums;color:#cfe6ff}
.g3 .s{display:block;color:var(--dim);font-size:12px;margin-top:4px;line-height:1.4}
.sec{margin-top:22px}
.sec h2{margin:0 0 8px}
.chal{padding:12px 0;border-bottom:1px solid var(--line)}
.chal:last-child{border-bottom:0;padding-bottom:0}
.chal .t{display:flex;align-items:baseline;gap:8px}
.chal .t b{flex:1 1 auto;min-width:0;overflow-wrap:anywhere}
.bg{display:grid;grid-template-columns:repeat(5,1fr);gap:6px;margin-top:12px}
.bg div{aspect-ratio:1;border-radius:10px;background:#1b2029;border:1px solid var(--line);
  display:flex;align-items:center;justify-content:center;text-align:center;
  font-size:11px;line-height:1.25;padding:3px;color:var(--dim);overflow-wrap:anywhere}
.bg div.on{background:rgba(78,161,255,.18);border-color:rgba(78,161,255,.55);
  color:#cfe6ff;font-weight:600}
/* 足迹图：底图是**普通 <img> 叠在下面**，不是 SVG 里的 <image>，也不是
   svg 元素自己的 CSS 背景。三个理由：一是部分内核（手机 WebView、老
   Safari）根本不加载 SVG <image>，二是 svg 上的 background 会和
   preserveAspectRatio 的留白对不上（格子居中留白、底图铺满），三是手机
   浏览器的省流代理会把 `src="/app/basemap/…"` 这种子资源拦成破图——
   所以图片来源优先用 data URI 内联（见 `_png_src`），彻底不要第二个请求。
   压暗层 .62 和 App 那边 `#0A14249E` 是同一个值，两端不许各调各的。 */
.gwrap{position:relative;border-radius:12px;overflow:hidden;
  background:#0E1621;line-height:0}
.gwrap img.gbm{position:absolute;left:0;top:0;width:100%;height:100%;
  max-width:none}
.gwrap i.gveil{position:absolute;left:0;top:0;right:0;bottom:0;
  background:rgba(10,20,36,.62)}
.gmap{position:relative;z-index:1;width:100%;height:auto;display:block}
.jerseys{display:inline-flex;align-items:center;gap:4px;margin-right:2px}
/* 衫：拿到的是实色，没拿到的是空心虚线。圆点衫必须有波点——
   它和白衫的色号都是白，纯色画出来是两件一样的衣服（App 那边同理）。 */
.jersey{width:16px;height:16px;border-radius:5px;display:inline-block;
  border:1px dashed rgba(255,255,255,.28);background:transparent}
.jersey.on{background:var(--c);border:1px solid var(--c)}
.jersey.on.dots{background:radial-gradient(circle,#fafcff 34%,var(--c) 36%);
  border-color:var(--c)}
.shard-h{display:flex;align-items:baseline;gap:8px;margin:16px 0 8px;
  font-size:13px;color:var(--fg,#E9F0F8);font-weight:600}
.shard-h i{margin-left:auto;font-style:normal;font-weight:400;font-size:12px;
  color:var(--dim)}
.shard-h:first-of-type{margin-top:6px}
.lgs{display:flex;flex-wrap:wrap;gap:10px 14px;margin-top:12px}
.lgi{display:inline-flex;align-items:center;gap:6px;font-size:13px;color:var(--dim)}
.lgi i{width:10px;height:10px;border-radius:3px;display:inline-block}
.lgi b{color:var(--fg);font-weight:600;font-variant-numeric:tabular-nums}
.sh{display:flex;align-items:flex-start;gap:10px;padding:14px 0;border-bottom:1px solid var(--line)}
.sh:last-child{border-bottom:0}
.sh .dot{width:14px;height:14px;border-radius:50%;flex:0 0 auto;margin-top:5px}
.sh .dot.dots{background:radial-gradient(circle,#fafcff 34%,#d9534f 36%)}
.sh .h{flex:1 1 auto;min-width:0}
.sh .h b{font-size:15px}
.sh .h span{display:block;color:var(--dim);font-size:12px;line-height:1.45}
.sh .win{text-align:right;font-size:13px;min-width:0}
details.rank{margin:6px 0 0}
details.rank summary{color:var(--dim);font-size:12px;cursor:pointer;list-style:none}
details.rank summary::-webkit-details-marker{display:none}
details.rank .in{padding:4px 0 0}
/* 动态行。**不能叫 `.fd`**：`ui.CSS` 里 `.fd` 是活动卡上那颗 8px 的圆点
   （`.fd{width:8px;height:8px;border-radius:50%}`），两套样式同页加载时它会把
   整行的高度压成 8px、内容溢出，四行叠在一起——2026-11-27 用户报的「严重的
   显示问题」就是这个。跨样式表的类名一律带页面前缀，别再用两个字母的短名。 */
.fdrow{padding:11px 0;border-bottom:1px solid var(--line)}
.fdrow:last-child{border-bottom:0}
.fdrow .a{display:flex;gap:8px;align-items:baseline}
.fdrow .a b{font-size:14px}
.fdrow .a .v{margin-left:auto;font-variant-numeric:tabular-nums;font-size:14px}
.fdrow .c{color:var(--dim);font-size:13px;margin-top:4px;overflow-wrap:anywhere}
.fdrow .c i{color:#9fd0ff;font-style:normal}
.kv{display:flex;gap:10px;padding:7px 0;font-size:14px}
.kv .k{color:var(--dim);flex:0 0 auto}
.kv .v{flex:1 1 auto;min-width:0;text-align:right;overflow-wrap:anywhere}
"""


# ---------------------------------------------------------------- 小工具
def _W():
    import web as W

    return W


def _e(v) -> str:
    return M._e(v)


def _page(title, body, me, back=None, msg=""):
    return _W()._page(title, body, me, msg, css=CSS, back=back)


def _km(m) -> str:
    try:
        return f"{float(m or 0) / 1000:.1f}"
    except (TypeError, ValueError):
        return "0.0"


def _pace(distance_m, duration_s) -> str:
    try:
        d, t = float(distance_m or 0), float(duration_s or 0)
    except (TypeError, ValueError):
        return ""
    if d < 100 or t <= 0:
        return ""
    sec = t / (d / 1000.0)
    if sec <= 0 or sec > 3600:
        return ""
    return f"{int(sec // 60)}'{int(sec % 60):02d}\""


def _rel_day(d: str, today: str) -> str:
    try:
        dd = dt.date.fromisoformat(str(d)[:10])
        t0 = dt.date.fromisoformat(str(today)[:10])
    except ValueError:
        return str(d or "")
    n = (t0 - dd).days
    if n == 0:
        return "今天"
    if n == 1:
        return "昨天"
    if 0 < n < 7:
        return f"{n} 天前"
    return f"{dd.month}/{dd.day}"


def _pace_str(sec_per_km) -> str:
    """秒/公里 → 5'30"。赛事里的配速是目标值，和轨迹算出来的不是一回事。"""
    try:
        v = int(round(float(sec_per_km or 0)))
    except (TypeError, ValueError):
        return "—"
    return f"{v // 60}'{v % 60:02d}\"" if v > 0 else "—"


def _chal_pair(c: dict) -> str:
    """赛事的「当前 / 目标」。五种类型各说各的单位，不能一律当 km。

    服务端给的是**米**，页面上直接印出来会变成「69000/10000 km」——
    线上这种数字一眼就会被当成 bug。
    """
    kind = str(c.get("kind") or "distance")
    try:
        cur = float(c.get("current") or 0)
        tgt = float(c.get("target") or 0)
    except (TypeError, ValueError):
        return "—"
    if kind == "distance":
        return f"{cur / 1000:.1f} / {tgt / 1000:.1f} km"
    if kind == "acts":
        return f"{cur:.0f} / {tgt:.0f} 次"
    if kind == "elevation":
        return f"{cur:.0f} / {tgt:.0f} m 爬升"
    if kind == "explore":
        return f"{cur:.0f} / {tgt:.0f} 格新地方"
    if kind == "speed":
        return f"{_pace_str(cur)} / 目标 {_pace_str(tgt)}"
    return f"{cur:.0f} / {tgt:.0f}"


def _bar(pct, ok: bool = False) -> str:
    try:
        p = max(0.0, min(100.0, float(pct or 0)))
    except (TypeError, ValueError):
        p = 0.0
    cls = " class=ok" if ok else ""
    return f'<div class="bar"><i{cls} style="width:{p:.0f}%"></i></div>'


def _fail(me, gid, err, title="小组"):
    msg = str(getattr(err, "message", err) or "打不开这个小组")
    body = ('<div class="card"><p class="sub" style="margin:0">' + _e(msg) + "</p></div>"
            '<p class="sub"><a href="/w?list=1">← 我的小组</a></p>')
    return _page(title, body, me, back=("我的小组", "/w?list=1"))


# ---------------------------------------------------------------- 片段
def _rank_rows(rows, by: str = "dist", shirts=None) -> str:
    """榜单行。`shirts` 是 uid → 衫列表，用来在名字后面点几个小色点。"""
    if not rows:
        return '<p class="sub" style="margin:0">这段时间还没有人上报。</p>'
    shirts = shirts or {}
    out = []
    for i, x in enumerate(rows, 1):
        val = x.get("comp_m") if by == "comp" else x.get("distance_m")
        note = ""
        if by == "comp":
            ride = float(x.get("ride_m") or 0) / 1000.0
            if ride > 0:
                note = (f'<span class="sub">跑 {_km(x.get("distance_m"))}'
                        f' · 骑 {ride:g}</span> ')
        dots = ""
        for s in shirts.get(int(x.get("user_id") or 0)) or []:
            cls = "sd dots" if s.get("id") == "polka" else "sd"
            dots += f'<i class="{cls}" style="--c:{_e(s.get("color"))}"></i>'
        expl = int(x.get("explorer") or 0)
        badge = f'<span class="sub"> 新 {expl} 格</span>' if expl >= 8 else ""
        cls = "rk me" if x.get("is_me") else "rk"
        out.append(f'<div class="{cls}"><span class=no>{i}</span>'
                   f'<span class="nm">{_e(x.get("alias"))}{dots} {note}{badge}</span>'
                   f'<span class="km">{_km(val)} km</span></div>')
    return "".join(out)


def _week_rows(week: dict, rows: list, uid: int) -> str:
    """本周玩法（只读）：周期 / 目标 / 结对 / 预言。

    App 那一块还能改目标、改预言；网页这一侧只读，但**信息不能缺**——
    缺了整块，同一周两端口径就对不上（用户会以为网页版坏了）。
    文案照抄 App 的 `groupui`：说「谁多背多少」，不把两个数斜杠拼在一起。
    """
    if not week.get("ok"):
        return ""
    out: list[str] = []

    def row(k: str, v: str) -> None:
        out.append(f'<div class="kv"><span class="k">{k}</span>'
                   f'<span class="v">{v}</span></div>')

    fr, to = str(week.get("from") or "")[5:], str(week.get("to") or "")[5:]
    if fr and to:
        row("周期", f'{_e(fr)} – {_e(to)} · 周日 24:00 截止')

    goal = week.get("goal") or {}
    mine = next((x for x in rows if x.get("is_me")), None)
    done_km = float((mine or {}).get("distance_m") or 0) / 1000.0
    gkm = goal.get("km")
    if gkm:
        gkm = float(gkm)
        hit = done_km >= gkm
        row("目标", f'已跑 {done_km:.1f} / {gkm:g} km · '
                   + ("已达成" if hit else f"{done_km / gkm * 100:.0f}%"))
    elif goal.get("suggest"):
        row("目标", f'还没定 · 建议 {float(goal["suggest"]):g} km（近 4 周周均 × 0.8）')

    pair = next((p for p in (week.get("pairs") or [])
                 if uid in (p["small"]["user_id"], p["big"]["user_id"])), None)
    if pair:
        other = (pair["big"] if pair["small"]["user_id"] == uid else pair["small"])
        me_side = (pair["small"] if pair["small"]["user_id"] == uid else pair["big"])
        res = {"double": "双人徽章", "upset": "逆袭", "big_only": "让分达成",
               "split": "一人达成", "none": "都还差一点"}.get(pair.get("result") or "", "")
        hc = float(pair.get("handicap_km") or 0) or max(
            0.0, float(pair["big"]["target"]) - float(pair["big"]["km"]))
        if pair.get("even"):
            txt = (f'{_e(other["alias"])} · 目标差不多，不打让分 · '
                   f'各跑 {float(me_side["target"]):g} km')
        else:
            txt = (f'{_e(other["alias"])} · 我 {float(me_side["target"]):g} km · '
                   f'他 {float(other["target"]):g} km（多背 {hc:g} km）')
        row("结对", txt + (f' · {res}' if res else ""))

    pred = (week.get("predict") or {}).get("mine")
    if pred:
        prow = next((r for r in (week.get("predict") or {}).get("rows") or []
                     if r.get("user_id") == uid), {})
        tail = {"hit": "猜中", "wrong": "被打脸", "pending": "周结束后结算",
                "unknown": "还没结算"}.get(str(prow.get("result") or ""), "")
        if prow.get("target_alias"):
            row("预言", f'猜 {_e(prow["target_alias"])} 这周完不成'
                       + (f' · {tail}' if tail else ""))

    if not out:
        return ""
    return ('<div class="sec"><h2>本周玩法</h2><div class="card">'
            + "".join(out) + "</div></div>")


def _challenge_rows(chs, gid: int) -> str:
    if not chs:
        return ('<p class="sub" style="margin:0">这周没有赛事。建赛事要进 App 的小组页，'
                "网页这一侧只能看。</p>")
    out = ""
    for c in chs:
        pct = float(c.get("pct") or 0)
        out += (f'<a class="chal" style="display:block;text-decoration:none;color:inherit"'
                f' href="/w/g/{gid}/challenge/{int(c["id"])}">'
                f'<div class="t"><b>{_e(c.get("title"))}</b>'
                f'<span class="sub">{_e(_chal_pair(c))} · {pct:.0f}%</span></div>'
                + _bar(pct, pct >= 100)
                + f'<div class="sub" style="margin-top:6px">到 {_e(c.get("to"))} 结束</div>'
                "</a>")
    return out


# ---------------------------------------------------------------- 组主页
def group(me, gid: int, msg: str = "", qs: dict | None = None):
    today = dt.date.today().isoformat()
    q = {"today": [today]}
    try:
        home = G.api_home(me, gid, q)
    except Exception as e:      # noqa: BLE001
        return _fail(me, gid, e)

    detail = home.get("detail") or {}
    if not detail.get("ok"):
        return _fail(me, gid, detail.get("error") or "看不到这个小组")
    g = detail.get("group") or {}
    board = home.get("board") or {}
    rows = board.get("rows") or []
    season = home.get("season") or {}
    week = home.get("week") or {}
    people = season.get("people") or []
    mine = season.get("me") or {}

    # 我的名次：优先用赛季口径（含称号和衫），关掉共享的人退回到榜单行
    rank = int(mine.get("rank") or 0)
    km = float(mine.get("km") or 0)
    score = mine.get("score")
    title_txt = mine.get("title") or ""
    my_shirts = mine.get("shirts") or []
    if not rank:
        row = next((x for x in rows if x.get("is_me")), None)
        if row:
            rank = next((i for i, x in enumerate(rows, 1) if x.get("is_me")), 0)
            km = float(row.get("distance_m") or 0) / 1000.0

    total_people = len(people) or int((board.get("summary") or {}).get("shown") or 0)
    total_km = float((board.get("summary") or {}).get("total_distance_m") or 0) / 1000.0

    if rank:
        core = (f'<div class="mecard"><div class="metop">'
                f'<div class="rk1"><b>{rank}</b>'
                f'<span>本周第 {rank} 名 · 共 {total_people} 人</span></div>'
                f'<div class="nums"><div><b>{km:.1f}</b><span>公里</span></div>'
                + (f'<div><b>{float(score):.0f}</b><span>综合分</span></div>'
                   if score is not None else "")
                + "</div></div>")
        foot = ""
        if title_txt:
            foot += f'<span class="pill">{_e(title_txt)}</span>'
        # 六件衫的**图形**徽章：App 的名次卡上是 6 枚小衫，网页原来只有一行
        # 「荣誉 2/6 ›」的文字入口，同一页看起来像两套产品。这里按 App 的
        # 视觉语言补上——拿到的是实色，没拿到的是空心虚线。
        _all_shirts = season.get("shirts") or []
        _mine_ids = {str(x.get("id") or "") for x in my_shirts}
        if _all_shirts:
            _bs = ""
            for _sh in _all_shirts:
                _sid = str(_sh.get("id") or "")
                _col = str(_sh.get("color") or "#8FA4BF")
                _on = " on" if _sid in _mine_ids else ""
                _cls = " dots" if str(_sh.get("pattern") or "") == "dots" else ""
                _bs += (f'<i class="jersey{_on}{_cls}" style="--c:{_e(_col)}" '
                        f'title="{_e(_sh.get("name") or "")}"></i>')
            foot += f'<span class="jerseys">{_bs}</span>'
        foot += (f'<a class="pill a" href="/w/g/{gid}/shirts">荣誉 '
                 f'{len(my_shirts)}/6 ›</a>')
        if foot:
            core += f'<div class="mefoot">{foot}</div>'
        core += "</div>"
    else:
        core = ('<div class="mecard"><p class="sub" style="margin:0">'
                "本周还没有你的记录。共享打开、App 同步过之后，这里就有名次和分数了。"
                "</p></div>")

    # 衫的归属：赛季口径里的人 → 他们穿的衫
    shirts_of = {int(p.get("user_id") or 0): (p.get("shirts") or []) for p in people}
    # 榜单行是本周里程，衫按同一周结算，这里直接用榜单顺序
    _rows = rows[:10]
    board_html = ('<div class="sec"><h2>本周榜</h2><div class="card">'
                  + _rank_rows(_rows, "dist", shirts_of)
                  + "</div>")
    # 榜单尾巴。App 这两件事分别是「全组里程一枚 chip」和「一个整宽按钮」，
    # 网页版原来是两行裸 <p class="sub">，看着像漏了样式。
    if total_km > 0:
        board_html += (f'<p class="mefoot"><span class="chip">全组 '
                       f'{total_km:.0f} km 本周</span></p>')
    more = ""
    if len(rows) > 10:
        more = ('<div class="pager"><a class="btn sm full" '
                f'href="/w/g/{gid}/board">完整榜单 · 共 {len(rows)} 人 →</a></div>')
    else:
        more = (f'<p class="sub"><a href="/w/g/{gid}/board">换个周期看 ›</a></p>')
    board_html += more
    board_html += "</div>"

    # 赛事
    chs = ((home.get("challenges") or {}).get("challenges")) or []
    live = [c for c in chs if c.get("status") == "running"][:3]
    chal_html = ('<div class="sec"><h2>赛事</h2><div class="card">'
                 + _challenge_rows(live, gid) + "</div></div>")

    # 探索三格
    try:
        mp = G.api_map(me, gid, q) or {}
    except Exception:      # noqa: BLE001 - 地图拉不到不该让整页打不开
        mp = {}
    mp_people = mp.get("people") or []
    mp_cells = int(mp.get("cells") or 0)
    bingo = week.get("bingo") or {}
    b_done = int(bingo.get("done") or 0)
    b_total = int(bingo.get("total") or 25)
    b_lines = int(bingo.get("lines") or 0)

    exp_tile = ""
    if X is not None:
        try:
            st = X.api_state(me, gid, q) or {}
            mine_x = (st or {}).get("mine") or {}
            sea = (st or {}).get("season") or {}
            act = sea.get("act_no") or sea.get("act") or ""
            pos = mine_x.get("pos")
            bits = []
            if act:
                bits.append(f"第 {act} 幕")
            if pos is not None:
                bits.append(f"位置 {pos}")
            exp_tile = (f'<a href="/w/g/{gid}/exp"><b>远征</b>'
                        f'<span class="v">{_e(" · ".join(str(x) for x in bits) or "行进中")}</span>'
                        '<span class="s">全组一起往终点走 ›</span></a>')
        except Exception:      # noqa: BLE001
            exp_tile = ""
    if not exp_tile:
        exp_tile = ('<a href="/w/g/{gid}"><b>远征</b><span class="v">—</span>'
                    '<span class="s">在 App 里看</span></a>').replace("{gid}", str(gid))

    explore = ('<div class="sec"><h2>探索</h2><div class="g3">'
               f'<a href="/w/g/{gid}/bingo"><b>Bingo</b>'
               f'<span class="v">{b_done}/{b_total}</span>'
               f'<span class="s">{b_lines} 条线</span></a>'
               f'<a href="/w/g/{gid}/map"><b>足迹</b>'
               f'<span class="v">{len(mp_people)} 人</span>'
               f'<span class="s">{mp_cells} 个格子</span></a>'
               + exp_tile + "</div></div>")

    # 动态（只读）
    try:
        fd = G.api_feed(me, gid, q) or {}
    except Exception:      # noqa: BLE001
        fd = {}
    frows = (fd.get("rows") or [])[:4]
    feed = ""
    if frows:
        items = ""
        for a in frows:
            pace = _pace(a.get("distance_m"), a.get("duration_s"))
            items += (f'<div class="fdrow"><div class="a"><b>{_e(a.get("alias"))}</b>'
                      f'<span class="sub">{_e(a.get("kind_name"))} · '
                      f'{_rel_day(a.get("date"), today)}</span>'
                      f'<span class="v">{_km(a.get("distance_m"))} km'
                      + (f' · {pace}' if pace else "") + "</span></div>")
            cm = a.get("recent") or []
            if cm:
                items += '<div class="c">' + "　".join(
                    f'<i>{_e(c.get("alias"))}</i> {_e(c.get("text"))}' for c in cm[-2:]
                ) + "</div>"
            items += "</div>"
        feed = ('<div class="sec"><h2>大家的动态</h2><div class="card">' + items + "</div>"
                f'<p class="sub"><a href="/w/g/{gid}/feed">看全部动态 ›</a></p></div>')

    # 本周玩法：App 是「名次 → 玩法 → 榜单」，网页原来只有一枚目标 chip，
    # 同一个页面少了一整块。这里补成只读的四行（周期/目标/结对/预言），
    # 顺序与 App 一致，榜单因此还在第一屏。
    week_block = _week_rows(week, rows, int(me["user_id"]))
    body = (_W()._msg_box(msg) if msg else "") + core + week_block + board_html \
        + chal_html + explore + feed
    body += ('<p class="sub" style="margin-top:18px">榜上的数字来自每天的总里程、时长和爬升，'
             "没有轨迹、配速和心率。关掉共享的人不出现在榜上。"
             "建赛事、改设置、开关共享在 App 的小组页里。</p>"
             # 单组用户从底部 tab 进来会被 /w 直接送进这个组，页内不给一个
             # 「回列表」的入口就再也到不了「加入别的组」——2026-11-28。
             f'<p class="sub"><a href="/w?list=1">我的小组 · 加入或创建别的组 ›</a></p>')
    return _page(str(g.get("name") or "小组"), body, me, back=("我的小组", "/w?list=1"))


# ---------------------------------------------------------------- 六件衫
def shirts(me, gid: int, msg: str = ""):
    today = dt.date.today().isoformat()
    try:
        st = G.api_season(me, gid, {"today": [today]})
    except Exception as e:      # noqa: BLE001
        return _fail(me, gid, e, "荣誉衫")
    if not st.get("ok"):
        return _fail(me, gid, st.get("error") or "看不到", "荣誉衫")

    mine = st.get("me") or {}
    my_ids = {s.get("id") for s in (mine.get("shirts") or [])}
    shirts = st.get("shirts") or []
    explore = st.get("explore") or {}
    weights = st.get("weights") or {}
    titles = st.get("titles") or []

    name_of = {s.get("id"): s.get("name") for s in shirts}
    mine_pills = "".join(f'<span class="pill">{_e(name_of.get(i) or i)}</span>'
                         for i in ("yellow", "green", "polka", "white", "red", "blue")
                         if i in my_ids)
    head = ('<div class="mecard"><div class="metop">'
            f'<div class="rk1"><b>{len(my_ids)}</b><span>本周我的衫 · 共 6 件</span></div>'
            f'<div class="nums"><div><b>{int(mine.get("rank") or 0) or "—"}</b>'
            '<span>本周名次</span></div>'
            f'<div><b>{float(mine.get("score") or 0):.0f}</b><span>综合分</span></div>'
            "</div></div>"
            + (f'<div class="mefoot">{mine_pills}</div>' if mine_pills
               else '<p class="sub" style="margin:12px 0 0">这周还没穿上任何一件，'
                    "下面每一件都写着在比什么。</p>")
            + "</div>")

    # 六件衫：每件一行（得主 + 前 5 + 全量折叠）
    rows_html = ""
    for s in shirts:
        winners = s.get("winners") or []
        rank = s.get("rank") or []
        top = rank[:5]
        win = "、".join(_e(w.get("alias")) for w in winners) or "本周空缺"
        lst = "".join(
            f'<div class="kv"><span class="k">{i}</span>'
            f'<span class="v">{_e(x.get("alias"))} · {_e(x.get("text"))}</span></div>'
            for i, x in enumerate(top, 1))
        rest = rank[5:]
        more = ""
        if rest:
            more = ('<details class="rank"><summary>看完整榜（' + str(len(rank)) + ' 人）</summary>'
                    '<div class="in">'
                    + "".join(
                        f'<div class="kv"><span class="k">{i}</span>'
                        f'<span class="v">{_e(x.get("alias"))} · {_e(x.get("text"))}</span></div>'
                        for i, x in enumerate(rest, 6))
                    + "</div></details>")
        rows_html += (f'<div class="sh"><span class="dot'
                      + (" dots" if s.get("id") == "polka" else "")
                      + f'" style="background:{_e(s.get("color"))}"></span>'
                      f'<div class="h"><b>{_e(s.get("name"))} · {_e(s.get("title"))}</b>'
                      f'<span>{_e(s.get("hint"))}</span>'
                      f'<span>得主：{win}</span>{lst}{more}</div></div>')

    badges = explore.get("badges") or []
    min_cells = int(explore.get("min_cells") or 0)
    badge_html = ('<div class="card">'
                  + ("".join(
                      f'<div class="kv"><span class="k">{_e(b.get("alias"))}</span>'
                      f'<span class="v">新 {int(b.get("cells") or 0)} 格</span></div>'
                      for b in badges) or
                     '<p class="sub" style="margin:0">本周还没有人拿到探索徽章。</p>')
                  + f'<p class="sub" style="margin:8px 0 0">一周里新跑过 '
                  f"{min_cells} 个以上的 500 米格子就有。这个数只在本机算，"
                  "服务端只收到一个整数。</p></div>")

    pts = []
    if weights:
        pts.append(f'里程 {weights.get("km")} 分')
        pts.append(f'出勤 {weights.get("days")} 分')
        pts.append(f'爬升 {weights.get("elev")} 分')
        pts.append(f'进步 {weights.get("progress")} 分')
        pts.append(f'连续 {weights.get("streak")} 分')
        if weights.get("bonus"):
            pts.append(f'让分/预言加分上限 {weights.get("bonus")} 分')
    w_html = ('<div class="card"><p class="sub" style="margin:0">满分 100：'
              + "、".join(_e(x) for x in pts)
              + "。综合分只用来排名，六件衫按各自那一项单独比。</p></div>")

    t_html = ""
    if titles:
        t_html = ('<div class="card">'
                  + "".join(
                      f'<div class="kv"><span class="k">{_e(t.get("name"))}</span>'
                      f'<span class="v">{_e(t.get("hint"))}</span></div>'
                      for t in titles if isinstance(t, dict))
                  + "</div>")

    body = (head
            + '<div class="sec"><h2>六件衫</h2><div class="card">' + rows_html + "</div>"
            + '<p class="sub">一周一结算，周一归零；里程一样时，跑的天数多的在前。'
              "骑行不算。</p></div>"
            + '<div class="sec"><h2>探索徽章</h2>' + badge_html + "</div>"
            + '<div class="sec"><h2>综合分</h2>' + w_html + "</div>"
            + ('<div class="sec"><h2>称号</h2>' + t_html + "</div>" if t_html else ""))
    return _page("六件衫", body, me, back=("小组", f"/w/g/{gid}"))


# ---------------------------------------------------------------- Bingo
def bingo(me, gid: int, msg: str = ""):
    today = dt.date.today().isoformat()
    try:
        card = G.api_bingo(me, gid, {"today": [today]})
    except Exception as e:      # noqa: BLE001
        return _fail(me, gid, e, "Bingo")
    if not card.get("ok"):
        return _fail(me, gid, card.get("error") or "打不开", "Bingo")

    cells = card.get("cells") or []
    done = int(card.get("done") or 0)
    total = int(card.get("total") or len(cells) or 25)
    lines = int(card.get("line_count") or 0)

    grid = "".join(
        f'<div class="{"on" if c.get("done") else ""}">{_e(c.get("text"))}</div>'
        for c in cells)

    body = ('<div class="mecard"><div class="metop">'
            f'<div class="rk1"><b>{done}</b><span>已点亮 · 共 {total} 格</span></div>'
            f'<div class="nums"><div><b>{lines}</b><span>连线</span></div></div>'
            "</div></div>"
            '<div class="card"><div class="bg">' + grid + "</div></div>"
            '<p class="sub">一行、一列或一条对角线全亮算一条线。中心格开卡即得。'
            "卡由这一周的数据判定，周一到周日，下周换一张。"
            "Bingo 只发荣誉，不进综合分。</p>")
    return _page("Bingo", body, me, back=("小组", f"/w/g/{gid}"))


# ---------------------------------------------------------------- 足迹
def _cells_meters(people) -> dict:
    """每格 → (代表者 uid, 占比, 该格总里程)。和客户端 _cell_owners 同一套口径。"""
    per: dict[str, dict[int, float]] = {}
    for p in people:
        u = p.get("user_id")
        mm = p.get("meters") or {}
        for c in p.get("cells") or []:
            try:
                m = float(mm.get(c, 0) or 0)
            except (TypeError, ValueError):
                m = 0.0
            per.setdefault(c, {})[u] = m
    out = {}
    for c, d in per.items():
        tot = sum(d.values())
        best_u, best_m = max(d.items(), key=lambda x: x[1])
        share = (best_m / tot) if tot > 0 else (1.0 / len(d))
        out[c] = (best_u, share, tot)
    return out


def _op_of(hits: float, total: int = 1) -> float:
    """该格在窗口里被跑过几周 → 不透明度。和客户端 `groupui._op_of` 同一套档位。

    累积之后不能按里程分档：同一个格子每跑一次加一次里程，常跑路口能到
    单次长距离的十倍，几乎所有格子都会顶到最实，深浅就没了区分度。
    """
    if hits <= 0:
        return 0.30
    r = hits / max(1, total)
    if r >= 0.60:
        return 0.80
    if r >= 0.30:
        return 0.62
    if r >= 0.15:
        return 0.46
    return 0.30


def _op_meters(meters: float) -> float:
    """老口径：单周里程 → 不透明度（服务端没发 hits 时用）。"""
    if meters <= 0:
        return 0.52
    if meters < 800:
        return 0.30
    if meters < 2000:
        return 0.52
    return 0.78


def _user_basemap(uid: int, people, w: int, h: int):
    """用**这个用户自己配的**高德 Key 要一张底图；没有 Key 就返回 None。

    `basemap.key()` 先看环境变量，所以这里临时把用户的 Key 塞进 `AMAP_KEY`，
    调完立刻还原——服务进程是多用户的，环境变量不能留。
    缓存落在服务自己的 `data/basemaps`（按取景哈希命名），不用每刷一次打一次
    高德的量。
    """
    if EX is None or not people:
        return None
    try:
        import webapp as WA

        key = WA._amap_key(int(uid))
        if not key:
            return None
        from garmin_cn import basemap as BM

        pts = []
        cells = []
        for p in people:
            for c in p.get("cells") or []:
                cells.append(c)
                pts.extend([[la, lo] for la, lo in EX.cell_corners(c)])
        if not pts:
            return None
        ident = "gweb%d-%s" % (int(uid), hashlib.md5(
            ",".join(sorted(set(cells))).encode()).hexdigest()[:10])
        old = os.environ.get("AMAP_KEY")
        os.environ["AMAP_KEY"] = key
        try:
            return BM.ensure(pts, w, h, ident=ident)
        finally:
            if old is None:
                os.environ.pop("AMAP_KEY", None)
            else:
                os.environ["AMAP_KEY"] = old
    except Exception:      # noqa: BLE001 - 底图失败就退回纯格子，别让整页打不开
        return None


SHARD_H = 260


def _shard_cards(uid: int, shards, people, weeks: int) -> str:
    """一片一张小地图 + 自己的图例。

    为什么必须分片：取景是按**全部格子**的外框算的。西安 + 北京各跑一周，
    一张图要装下 900 km，500 m 的格子掉到亚像素，什么都看不出来。分片之后
    每片自己的外框、自己的底图，格子才画得出来。

    片名优先用底图 meta 里的 `region`（`basemap.ensure` 取景时顺手逆地理
    编码过的），没有就写「片区 N」——不再多打一次高德接口。
    """
    out = ""
    for i, sh in enumerate(shards, 1):
        sset = set(sh)
        sub = [dict(p, cells=[c for c in (p.get("cells") or []) if c in sset])
               for p in people]
        sub = [p for p in sub if p["cells"]]
        if not sub:
            continue
        bm = _user_basemap(uid, sub, MAP_W, SHARD_H)
        svg = _map_html(sub, bm, weeks=weeks, h=SHARD_H)
        if not svg:
            continue
        legend = ""
        for p in sub:
            mm = p.get("meters") or {}
            # **只算这一片**：`p["cells"]` 上面已经按 shard 过滤过，而 `meters`
            # 是全场米数。直接 `sum(mm.values())` 会让每片都写同一个总里程——
            # 西安 254.9km、安康也 254.9km（2026-11-28 用户报的就是这个）。
            try:
                km = sum(float(mm.get(c) or 0) for c in p["cells"]) / 1000.0
            except (TypeError, ValueError):
                km = 0.0
            val = f"{km:.1f}km" if km > 0.05 else f'{len(p["cells"])} 格'
            legend += (f'<span class="lgi"><i style="background:{_e(p.get("color"))}"></i>'
                       f'{_e(p.get("alias"))}<b>{val}</b></span>')
        _sh2 = sum(1 for _, sh_, _ in _cells_meters(sub).values() if sh_ < OWNER_SHARE)
        if _sh2:
            legend += (f'<span class="lgi"><i style="background:{SHARED_COLOR}"></i>'
                       f'共同<b>{_sh2}</b></span>')
        name = str(((bm or {}).get("meta") or {}).get("region") or "") or f"片区 {i}"
        # 片名去掉省名，只留「西安」这种能一眼定位的
        name = name.split("·")[-1] if "·" in name else name
        n = sum(len(p["cells"]) for p in sub)
        out += (f'<div class="shard-h"><span>{_e(name)}</span><i>{n} 格</i></div>'
                f'<div class="card">{svg}<div class="lgs">{legend}</div></div>')
    return out


def _fit(pts, bm, h=MAP_H):
    """底图和格子**共用一套**变换，返回 (iw, ih, s, tx, ty, xy)。

    两边各算一遍是「路网在左、脚印在右」的来源，所以这里只算一次。
    """
    la0 = min(p[0] for p in pts)
    la1 = max(p[0] for p in pts)
    lo0 = min(p[1] for p in pts)
    lo1 = max(p[1] for p in pts)
    meta = (bm or {}).get("meta") or {}
    if bm and meta:
        try:
            from garmin_cn import basemap as BM

            iw, ih = int(meta.get("w") or MAP_W), int(meta.get("h") or h)
            s = float(meta.get("s") or min(MAP_W / max(iw, 1), h / max(ih, 1)))
            pxs = [BM.to_px(lat, lon, meta) for lat, lon in pts]
            cx = (min(x for x, _ in pxs) + max(x for x, _ in pxs)) / 2
            cy = (min(y for _, y in pxs) + max(y for _, y in pxs)) / 2
            tx = min(0.0, max(MAP_W - iw * s, MAP_W / 2 - cx * s))
            ty = min(0.0, max(h - ih * s, h / 2 - cy * s))

            def xy(lat, lon):
                x, y = BM.to_px(lat, lon, meta)
                return x * s + tx, y * s + ty

            return iw, ih, s, tx, ty, xy
        except Exception:      # noqa: BLE001 - meta 坏了就当没底图
            pass
    import math

    mid = (la0 + la1) / 2.0
    kx = max(0.05, math.cos(math.radians(mid)))
    span_x = max((lo1 - lo0) * kx, 1e-6)
    span_y = max(la1 - la0, 1e-6)
    s = min((MAP_W - 28) / span_x, (h - 28) / span_y)
    ox = (MAP_W - span_x * s) / 2.0
    oy = (h - span_y * s) / 2.0

    def xy(lat, lon):
        return ox + (lon - lo0) * kx * s, oy + (la1 - lat) * s

    return 0, 0, s, 0.0, 0.0, xy


def _map_svg(people, bm=None, weeks: int = 1, h: int = MAP_H, geom=None) -> str:
    """只画格子（透明底）。底图由 `_map_html` 用 <img> 铺在下面。"""
    if EX is None:
        return ""
    owners = _cells_meters(people)
    if not owners:
        return ""
    color_of = {p.get("user_id"): p.get("color") for p in people}
    mine_uid = next((p.get("user_id") for p in people if p.get("is_me")), None)

    corners = {c: EX.cell_corners(c) for c in owners}
    pts = [p for cs in corners.values() for p in cs]
    _iw, _ih, _s, _tx, _ty, xy = geom or _fit(pts, bm, h)

    hits_of: dict[str, int] = {}
    for p in people:
        for c, hv in (p.get("hits") or {}).items():
            try:
                hv = int(hv or 0)
            except (TypeError, ValueError):
                hv = 0
            if hv > hits_of.get(c, 0):
                hits_of[c] = hv

    buckets: dict[tuple, list[str]] = {}
    for c, (u, share, tot) in owners.items():
        # 深浅按「跑过几周」（累积之后按里程分档会全部顶到最实），
        # 老服务端不发 hits 时退回单周里程口径。和客户端同一份判断。
        op = _op_of(hits_of[c], weeks) if c in hits_of else _op_meters(tot)
        key = (u if share >= OWNER_SHARE else None, round(op, 2))
        buckets.setdefault(key, []).append(c)

    order = sorted(buckets.items(),
                   key=lambda kv: (kv[0][0] is None, 0 if kv[0][0] == mine_uid else 1))
    # 格子的最小可见尺寸：1 格跑 5 km 也才 500 m 见方，取景拉到城市级时
    # 只有一两像素，加描边才看得出「这是一条带」。
    paths = ""
    for (u, op), cs in order:
        col = SHARED_COLOR if u is None else str(color_of.get(u) or SHARED_COLOR)
        d = ""
        for c in cs:
            quad = [xy(lat, lon) for lat, lon in corners[c]]
            d += "M " + " L ".join(f"{x:.1f},{y:.1f}" for x, y in quad) + " Z "
        paths += (f'<path d="{d}" fill="{_e(col)}" fill-opacity="{op:g}"'
                  f' stroke="{_e(col)}" stroke-opacity="1" stroke-width=".7"'
                  ' stroke-linejoin="round"/>')

    credit = (f'<text x="{MAP_W - 8}" y="{h - 7}" text-anchor="end" '
              'font-size="11" fill="#8A98A8">高德地图</text>' if bm else "")
    # preserveAspectRatio="none"：画幅比例和容器比例**永远一样**，格子就不会
    # 因为引擎把 svg 高度算错（height:auto 在老内核上会退成 150px）而和底图错位。
    return (f'<svg class="gmap" viewBox="0 0 {MAP_W} {h}" '
            'preserveAspectRatio="none" xmlns="http://www.w3.org/2000/svg" '
            'role="img" aria-label="组内足迹格子">'
            f'<defs><clipPath id="gm"><rect x="0" y="0" width="{MAP_W}" '
            f'height="{h}" rx="12"/></clipPath></defs>'
            f'<g clip-path="url(#gm)">{paths}{credit}</g></svg>')


_INLINE_MAX = 220_000          # 单张超过这么多字节就不内联（base64 还要胀 1/3）
_SRC_CACHE: dict = {}


def _png_src(p) -> str:
    """底图的 src：**能内联就内联成 data URI**，别让浏览器再发一个请求。

    2026-11-27 第四次返工。这一轮把证据摆全了：

    - 页面 HTML 是对的，`<img class="gbm" src="/app/basemap/gweb1-…-660x260.png">`；
    - 那张图单独取是 200 / image/png / 140885 字节（`curl` 直连 8443 验过）；
    - 但用户手机打开页面时，服务端日志里**一条 /basemap/ 请求都没有**，
      页面上只有一个破图图标，格子和「高德地图」水印照常显示。

    主文档能过、子资源一个都没到源站。这不是我们的代码：手机浏览器的
    「省流 / 云加速」（QQ、UC、小米、百度都带）会把子资源丢给自己的代理，
    代理连不上自签证书的源站就画破图；有些 WebView 干脆关了网络图片。
    所以别再指望「再发一个请求」这条路，把它写进页面里。

    代价是页面变大：140 KB 的 PNG 变成 188 KB 的 base64。足迹页一次也就
    一两片，可接受；超过 `_INLINE_MAX` 的退回 `/basemap/<名字>`（正常浏览器照旧）。
    """
    try:
        path = Path(p)
        st = path.stat()
    except Exception:      # noqa: BLE001 - 没底图就走调用方的兜底
        return ""
    key = (str(path), int(st.st_mtime), int(st.st_size))
    hit = _SRC_CACHE.get(key)
    if hit:
        return hit
    fallback = "/basemap/" + _e(path.name)
    val = fallback
    if st.st_size <= _INLINE_MAX:
        try:
            val = ("data:image/png;base64,"
                   + base64.b64encode(path.read_bytes()).decode("ascii"))
        except Exception:      # noqa: BLE001
            val = fallback
    if len(_SRC_CACHE) > 24:
        _SRC_CACHE.clear()
    _SRC_CACHE[key] = val
    return val


def _map_html(people, bm=None, weeks: int = 1, h: int = MAP_H) -> str:
    """格子 + 底图。底图是**一张普通 <img>**，位置用百分比钉在容器上。

    2026-11-27 三次踩坑，结论写在这里，别再改回去：
      1. SVG `<image>` —— 手机 WebView 不加载，服务端日志里一条 /basemap/
         请求都没有，页面只剩格子和一片深色。
      2. svg 元素自身的 CSS `background-image` —— 桌面能看，但 svg 有
         `preserveAspectRatio` 居中留白时，背景铺满整框、格子居中，两边
         对不上；老内核的多重背景 + 百分比背景定位也不稳。
      3. 现在：容器 `position:relative`，`<img>` 绝对定位在 in-flow 之外，
         svg 正常撑开容器高度。`left/top/width/height` 全用百分比，
         容器缩放时底图自动跟随，永远和格子同一个变换。
      4. 图片来源优先 **data URI**（见 `_png_src`）：手机浏览器的省流代理
         会把子资源拦成破图，页面里的图它拦不着。
    """
    if EX is None:
        return ""
    owners = _cells_meters(people)
    if not owners:
        return ""
    corners = {c: EX.cell_corners(c) for c in owners}
    pts = [p for cs in corners.values() for p in cs]
    geom = _fit(pts, bm, h)
    svg = _map_svg(people, bm, weeks=weeks, h=h, geom=geom)
    if not svg:
        return ""
    iw, ih, s, tx, ty, _xy = geom
    img = veil = ""
    if iw and ih and bm:
        try:
            _n = _e((bm.get("png")).name)
        except Exception:      # noqa: BLE001
            _n = ""
        if _n:
            _src = _png_src(bm.get("png")) or ("/basemap/" + _n)
            img = (f'<img class="gbm" alt="" src="{_src}"'
                   f' style="left:{tx / MAP_W * 100:.3f}%;'
                   f'top:{ty / h * 100:.3f}%;'
                   f'width:{iw * s / MAP_W * 100:.3f}%;'
                   f'height:{ih * s / h * 100:.3f}%">')
            veil = '<i class="gveil"></i>'
    return f'<div class="gwrap">{img}{veil}{svg}</div>'


def map_page(me, gid: int, msg: str = "", query: dict | None = None):
    today = dt.date.today().isoformat()
    q = {"today": [today]}
    try:
        weeks = int(((query or {}).get("w") or [MAP_WEEKS])[0])
    except (TypeError, ValueError):
        weeks = MAP_WEEKS
    q["weeks"] = [str(weeks)]
    try:
        mp = G.api_map(me, gid, q)
    except Exception as e:      # noqa: BLE001
        return _fail(me, gid, e, "足迹")
    if not mp.get("ok"):
        return _fail(me, gid, mp.get("error") or "打不开", "足迹")

    people = mp.get("people") or []
    st = mp.get("me") or {}
    on = bool(st.get("map_share"))
    shared = sum(1 for _, sh, _ in _cells_meters(people).values() if sh < OWNER_SHARE)
    weeks = int(mp.get("weeks") or weeks)
    hit_weeks = int(mp.get("hit_weeks") or 1)
    span = {4: "近 4 周", 12: "近 12 周", 52: "近 1 年"}.get(weeks, f"近 {weeks} 周")

    legend = ""
    for p in people:
        mm = p.get("meters") or {}
        try:
            km = sum(float(v or 0) for v in mm.values()) / 1000.0
        except (TypeError, ValueError):
            km = 0.0
        val = f"{km:.1f}km" if km > 0.05 else f'{len(p.get("cells") or [])} 格'
        legend += (f'<span class="lgi"><i style="background:{_e(p.get("color"))}"></i>'
                   f'{_e(p.get("alias"))}<b>{val}</b></span>')
    if shared:
        legend += f'<span class="lgi"><i style="background:{SHARED_COLOR}"></i>共同<b>{shared}</b></span>'
    # 开着共享但没有格子的人：不说清的话「我明明开了，图上没有我」只能靠猜
    silent = int(mp.get("silent") or 0)
    if silent:
        legend += (f'<span class="lgi"><i style="background:{SHARED_COLOR};opacity:.35">'
                   f'</i>暂无轨迹<b>{silent}</b></span>')

    # 跨地域要分片。攒够几周之后，一个人的格子常常横跨几百公里（出差、回老家），
    # 塞进一张图时取景要装下整片区域，500 m 的格子只剩零点几个像素——看着就是
    # 「一张谁也看不清的地图」。App 那边早就是一片一张图（`groupui._shards_html`），
    # 网页版以前没有，2026-11-27 用户报的就是这个。
    _cells = [c for p in people for c in p.get("cells") or []]
    _shards = EX.cluster_cells(_cells) if (EX is not None and _cells) else []
    if len(_shards) > 1:
        # 分片时每片自带卡片和图例，这里不能再套一层全局图例——
        # 套了会在最下面多出一条「对不上任何一张图」的图例。
        card = _shard_cards(int(me["user_id"]), _shards, people, hit_weeks)
    else:
        svg = _map_html(people, _user_basemap(int(me["user_id"]), people, MAP_W, MAP_H),
                        weeks=hit_weeks)
        if svg:
            card = f'<div class="card">{svg}<div class="lgs">{legend}</div></div>'
        else:
            card = ('<div class="card"><p class="sub" style="margin:0">'
                    f"{span}还没有人共享足迹。在 App 的足迹页打开开关，跑过的 500 米"
                    "格子就会出现在这里。</p></div>")

    # 范围切换：攒起来之后「看多久」是必须说清的一件事
    rng = '<div class="mefoot" style="margin:0 0 12px">'
    for w in (4, 12, 52):
        label = {4: "近 4 周", 12: "近 12 周", 52: "近 1 年"}[w]
        cls = "pill a on" if w == weeks else "pill a"
        rng += f'<a class="{cls}" href="/w/g/{gid}/map?w={w}">{label}</a>'
    rng += "</div>"

    _all = sum(len(p.get("cells") or []) for p in people)
    state = (f'<div class="kv"><span class="k">我的共享</span>'
             f'<span class="v">{"已开启" if on else "已关闭"} · 我的格子 '
             f'{int(st.get("cells") or 0)} 格 · 全组 {_all} 格</span></div>')
    body = (f'<div class="card">{state}'
            '<p class="sub" style="margin:8px 0 0">开关在 App 的足迹页；网页这一侧只能看。'
            "</p></div>" + rng + card
            + '<p class="sub">每格的颜色归跑过这格最多的那个人，颜色越深说明这段时间'
              "里跑过的周数越多；两个人跑量接近的格子显示为白色。"
              "地图上只有 500 米见方的格子和格内里程，没有轨迹线、没有配速、没有心率。"
              "底图用你自己在「我的 → 地图底图」里配的高德 Key 取；没配 Key 或者"
              "高德不通时只画格子，形状和相对位置仍然是准的。"
              "关掉共享的那一刻，服务端会把这些格子删掉。</p>")
    return _page("足迹", body, me, back=("小组", f"/w/g/{gid}"))


# ---------------------------------------------------------------- 赛事
def challenge(me, gid: int, cid: int, msg: str = ""):
    today = dt.date.today().isoformat()
    try:
        r = G.api_challenge_get(me, gid, cid, {"today": [today]})
    except Exception as e:      # noqa: BLE001
        return _fail(me, gid, e, "赛事")
    if not r.get("ok"):
        return _fail(me, gid, r.get("error") or "打不开", "赛事")
    c = r.get("challenge") or {}
    rows = r.get("rows") or []
    pct = float(c.get("pct") or 0)
    status = {"running": "进行中", "ended": "已结束", "closed": "已结束"}.get(
        str(c.get("status")), "")

    body = ('<div class="mecard"><div class="metop">'
            f'<div class="rk1"><b>{pct:.0f}%</b>'
            f'<span>全组 {_e(_chal_pair(c))}</span></div>'
            f'<div class="nums"><div><b style="font-size:15px">{_e(status)}</b>'
            f'<span>{_e(c.get("from"))} – {_e(c.get("to"))}</span></div></div>'
            "</div>" + _bar(pct, pct >= 100) + "</div>")

    if rows:
        lst = ""
        for x in rows:
            p = float(x.get("pct") or 0)
            tag = f'<span class="sub">· {_e(x.get("done_at"))} 达成</span>' if x.get("done_at") else ""
            cur = _chal_pair({"kind": c.get("kind"), "current": x.get("current"),
                              "target": c.get("target")})
            lst += (f'<div class="chal"><div class="t">'
                    f'<b>{_e(x.get("alias"))} {tag}</b>'
                    f'<span class="sub">{_e(cur)} · {p:.0f}%</span></div>'
                    + _bar(p, p >= 100) + "</div>")
        card = f'<div class="card">{lst}</div>'
    else:
        card = ('<div class="card"><p class="sub" style="margin:0">'
                "还没有人上报，等这周的数据同步过来。</p></div>")

    body += card + '<p class="sub">进度按每天的总里程、时长、爬升或新踩格数累加，'
    body += "关掉共享的人不计入全组进度。</p>"
    return _page(str(c.get("title") or "赛事"), body, me, back=("小组", f"/w/g/{gid}"))


# ---------------------------------------------------------------- 动态
def feed(me, gid: int, msg: str = ""):
    today = dt.date.today().isoformat()
    try:
        r = G.api_feed(me, gid, {"today": [today]})
    except Exception as e:      # noqa: BLE001
        return _fail(me, gid, e, "动态")
    if not r.get("ok"):
        return _fail(me, gid, r.get("error") or "打不开", "动态")

    rows = (r.get("rows") or [])[:20]
    if not rows:
        body = ('<div class="card"><p class="sub" style="margin:0">'
                "组里还没有动态。App 同步之后，每天跑完就会有一条。</p></div>")
        return _page("大家的动态", body, me, back=("小组", f"/w/g/{gid}"))

    items = ""
    for a in rows:
        pace = _pace(a.get("distance_m"), a.get("duration_s"))
        bits = [f'{_km(a.get("distance_m"))} km']
        if pace:
            bits.append(pace)
        if int(a.get("elevation_m") or 0) >= 20:
            bits.append(f'爬升 {int(a.get("elevation_m"))} m')
        items += (f'<div class="fdrow"><div class="a"><b>{_e(a.get("alias"))}</b>'
                  f'<span class="sub">{_e(a.get("kind_name"))} · '
                  f'{_rel_day(a.get("date"), today)}</span>'
                  f'<span class="v">{" · ".join(bits)}</span></div>')
        cm = a.get("recent") or []
        if cm:
            items += '<div class="c">' + "　".join(
                f'<i>{_e(c.get("alias"))}</i> {_e(c.get("text"))}' for c in cm) + "</div>"
        if int(a.get("comments") or 0) > len(cm):
            items += f'<div class="c">还有 {int(a.get("comments")) - len(cm)} 条评论</div>'
        items += "</div>"

    body = ('<div class="card">' + items + "</div>"
            '<p class="sub">最近 20 条。评论和表情在 App 里发，网页这一侧只能看。</p>')
    return _page("大家的动态", body, me, back=("小组", f"/w/g/{gid}"))


# ---------------------------------------------------------------- 完整榜单
def board(me, gid: int, query: dict):
    today = dt.date.today().isoformat()
    rng = "month" if (query.get("range") or [""])[0] == "month" else "week"
    by = "comp" if (rng == "month" and (query.get("by") or [""])[0] == "comp") else "dist"
    try:
        b = G.api_board(me, gid, {"range": [rng], "by": [by], "today": [today]})
    except Exception as e:      # noqa: BLE001
        return _fail(me, gid, e, "完整榜单")
    if not b.get("ok"):
        return _fail(me, gid, b.get("error") or "打不开", "完整榜单")

    rows = b.get("rows") or []
    sm = b.get("summary") or {}
    tot = float((sm.get("total_comp_m") if by == "comp"
                 else sm.get("total_distance_m")) or 0) / 1000.0
    span = ("本周" if rng == "week" else "本月") + " " + \
           f'{str(b.get("from") or "")[5:]} – {str(b.get("to") or "")[5:]}'

    if by == "comp":
        note = ("综合距离 = 跑步 + 骑行 ÷ 4。这个折算只在综合榜用："
                "衫、徽章、赛季积分仍按跑步算。")
    elif rng == "month":
        note = "月榜只排里程。衫和探索徽章按周结算，不在这一页。"
    else:
        note = "按里程排；里程一样时，跑的天数多的在前。"

    # 衫的点只对周榜有意义：月榜不结算衫
    shirts_of = {}
    if rng == "week":
        try:
            st = G.api_season(me, gid, {"today": [today]})
            shirts_of = {int(p.get("user_id") or 0): (p.get("shirts") or [])
                         for p in (st.get("people") or [])}
        except Exception:      # noqa: BLE001
            shirts_of = {}

    nav = (f'<div class="seg">'
           f'<a href="/w/g/{gid}/board"' + (" class=ok" if rng == "week" else "") + ">本周</a>"
           f'<a href="/w/g/{gid}/board?range=month"'
           + (" class=ok" if rng == "month" and by == "dist" else "") + ">本月</a>"
           + (f'<a href="/w/g/{gid}/board?range=month&by=comp"'
              + (" class=ok" if by == "comp" else "") + ">综合</a>"
              if rng == "month" else "")
           + "</div>")

    mine = next((i for i, x in enumerate(rows, 1) if x.get("is_me")), 0)
    me_line = (f'<p class="sub">我第 <b>{mine}</b> 名 · {len(rows)} 人 · '
               f"全组 {tot:g} km</p>" if mine else "")

    body = (nav + f'<p class="sub">{_e(span)}</p>' + me_line
            + '<div class="card">' + _rank_rows(rows, by, shirts_of) + "</div>"
            + f'<p class="sub">{_e(note)}</p>')
    return _page("完整榜单", body, me, back=("小组", f"/w/g/{gid}"))


# ---------------------------------------------------------------- 路由
def handle(me, gid: int, rest: list[str], query: dict):
    """`/w/g/{gid}/{...}` 之后的路径。返回 (code, body, ctype, headers)。"""
    html = "text/html; charset=utf-8"
    # `?msg=` 用在加入/创建小组跳回来之后：进了组也要看到那句结果，
    # 否则点完没反馈，像没生效。
    msg = (query.get("msg") or [""])[0]
    if not rest:
        return (200, group(me, gid, msg, query), html, {})
    head = rest[0]
    if head == "board" and len(rest) == 1:
        return (200, board(me, gid, query), html, {})
    if head == "shirts" and len(rest) == 1:
        return (200, shirts(me, gid), html, {})
    if head == "bingo" and len(rest) == 1:
        return (200, bingo(me, gid), html, {})
    if head == "map" and len(rest) == 1:
        return (200, map_page(me, gid, "", query), html, {})
    if head == "feed" and len(rest) == 1:
        return (200, feed(me, gid), html, {})
    if head == "challenge" and len(rest) == 2 and rest[1].isdigit():
        return (200, challenge(me, gid, int(rest[1])), html, {})
    if head == "exp" and len(rest) == 1:
        return (200, _expedition(me, gid, (query.get("msg") or [""])[0]), html, {})
    return (404, ("<h3>404</h3><p><a href='/w/g/%d'>回到小组</a></p>" % gid).encode(),
            html, {})


def _expedition(me, gid: int, msg: str = ""):
    """远征主页：**直接复用 App 那一页**（`runsui.run_page`）。

    以前这里只摆了三行摘要（当前幕 / 位置 / 补给）——同一个功能两端
    「长得完全不一样」，用户当然觉得网页版是残的。远征页除了日历/推送
    这类原生能力，其余全是服务端渲染的 SVG + 表单，没有理由不复用。

    写入（选岔路、选事件、交试炼、救援、定周目标、营地升级）走
    `/app/run/*`：网页这边是 Cookie 鉴权，直接调 `expedition.api_*`，
    不需要 App 的页面令牌。
    """
    from garmin_cn import runsui as RS

    if X is None:
        return _fail(me, gid, "服务端没装远征模块", "远征")
    today = dt.date.today().isoformat()
    try:
        st = X.api_state(me, gid, {"today": [today]}) or {}
    except Exception as e:      # noqa: BLE001
        return _fail(me, gid, e, "远征")
    if not st.get("ok"):
        return _fail(me, gid, st.get("error") or "远征还没开始", "远征")
    # 外壳必须用 `webapp._shell`（`web._page` 只是把它包了一层）：
    # 底栏、静态资源改写、`/groups→/w/g` 的链接重写都在那一层。
    import webapp as WA

    html = RS.run_page("", msg, st, gid)
    return WA._shell(html, "/w").encode("utf-8")

"""UI 体检：字号、触控目标、横向溢出、禁用文案。

这些指标肉眼看不出来，但直接决定「费不费眼、点不点得中」。以前只能靠截图
对比，人眼判断；现在每次改完样式跑一遍，数字会说话。

    python tools/audit_ui.py                  # 五个页面 × 360/390/430 三档
    python tools/audit_ui.py --width 360 430  # 指定宽度
    python tools/audit_ui.py --web            # 量网页版（同一把尺子）
    python tools/audit_ui.py --json           # 给 CI / selftest 用

为什么网页版要单独量
--------------------
两边**共用** `garmin_cn/*ui.py` 的页面，但外壳不同：App 是 WebView 满屏，
网页版多一条顶部导航。窄屏最容易出事的地方（三列数字卡、附件行、表单按钮
并排）恰好在共用部分，所以「App 三维达标」不能推出「网页版也达标」。
`--web` 走 `server/web_render.py` 子进程渲染——和线上是**同一条**路径，
不是在本进程里 `ui.home_page(web=True)`（那会读到本机真实数据，也绕过了
子进程隔离）。

**两端都跑同一份夹具**（`tools/fixtures/pagehome`）：体检比的是「同一个页面
在两个外壳下量出来一不一样」，数据不同就没得比——之前 App 侧读本机真实库、
网页侧读夹具，「今日」页一边有三格缺失提示条、另一边没有，报出来的差异全是
数据差异。夹具也让结果可回归（能进 gate），真实库里页面天天变。
要看自己真机数据的版式：`--real`。

只读：渲染到临时文件，用无头浏览器量完就删，不碰 data/ 与 output/。

为什么开 iframe：Chrome headless 的最小布局宽度是 500 px，直接
`--window-size=390` 时浏览器仍按 500 排版，截图只截左半边（README 截图被裁
就是这个原因）。外面套一层固定宽度的 iframe，才能量到真实的 390。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# 页面里不该出现的东西：开发信息、内部黑话、原始异常
BANNED = ("未标注强度", "TypeError", "出图缩放", "W2 周", "None", "Traceback")

# 视口宽度。360 是仍然在用的老机型，390 是主流，430 是大屏。
WIDTHS = (360, 390, 430)

# 网页版页面：(页名, `web_render.py` 的 kind, 查询串)。页名与 App 侧**同名**，
# 这样两端的报告能逐行对着看。只列网页端真的有的页：`/files` 不做（产物在
# 手机上），`/run` 只在手机；小组二级页由 `webgroup.py` 渲染，另一条链路。
# 查询串要和 App 侧渲染时一致 —— history 默认是 list，App 侧量的是 month，
# 不一致就会把「内容不同」报成「网页多 3 个矮可点」。
WEB_PAGES = [
    ("home", "today", None),
    ("history", "history", {"mode": ["month"]}),
    ("plan", "plan", None),
    ("me", "me-web", None),
    ("ai", "ai-page", None),
    ("posture", "posture", None),
    ("event", "event", None),
    ("training", "training", None),
    ("sports", "sports", None),
    ("garmin-api", "garmin-api", None),
    ("account", "account", None),
    ("privacy", "privacy", None),
]

FIXTURE = ROOT / "tools" / "fixtures" / "pagehome"

MEASURE = """
<script>
function audit() {
  var f = document.querySelector('iframe');
  if (!f || !f.contentDocument) return;
  var d = f.contentDocument, w = f.contentWindow;
  var de = d.documentElement;
  var out = {
    overflow: Math.max(0, de.scrollWidth - de.clientWidth),
    tiny: [],          // <11px 的文本
    clickable: [],     // 可点元素高度 <40
    clipped: [],       // 被 nowrap/ellipsis 截掉的关键数值
    truncated: [],       // 其它被 ellipsis/nowrap 截掉的可见文案
    banned: []
  };
  // 字号：走文本节点，避免量到空容器
  var tw = d.createTreeWalker(d.body, NodeFilter.SHOW_TEXT, null);
  var seen = {};
  while (tw.nextNode()) {
    var txt = (tw.currentNode.nodeValue || '').trim();
    if (!txt) continue;
    var el = tw.currentNode.parentElement;
    if (!el) continue;
    var cs = w.getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden') continue;
    var fs = parseFloat(cs.fontSize) || 0;
    if (fs > 0 && fs < 11) {
      var k = fs.toFixed(1) + '|' + txt.slice(0, 18);
      if (!seen[k]) { seen[k] = 1; out.tiny.push({px: fs, text: txt.slice(0, 24)}); }
    }
  }
  // 可点元素：链接/按钮/带 data-act 的容器/表单控件
  // 复选框/单选的命中区是它外面那个 44px 的 label，不按控件本身量
  var sel = 'a[href],button,[data-act],[onclick],input:not([type=checkbox]):not([type=radio]),select,label.row.pick';
  var nodes = d.querySelectorAll(sel);
  for (var i = 0; i < nodes.length; i++) {
    var e = nodes[i];
    var r = e.getBoundingClientRect();
    var cs2 = w.getComputedStyle(e);
    if (r.width <= 0 || r.height <= 0) continue;
    if (cs2.display === 'none' || cs2.visibility === 'hidden') continue;
    if (r.height < 40) {
      out.clickable.push({
        h: Math.round(r.height), w: Math.round(r.width),
        text: (e.innerText || e.getAttribute('aria-label') || e.className || '')
              .trim().slice(0, 20)
      });
    }
  }
  // 关键数值被截断：.val / .vital .k 里有 scrollWidth 超出的，
  // 说明字太大或单位没拆开（「13.5 km」挤不进三列卡就是这个）
  var vals = d.querySelectorAll('.val');
  for (var vi = 0; vi < vals.length; vi++) {
    var ve = vals[vi];
    if (ve.scrollWidth > ve.clientWidth + 1) {
      out.clipped.push((ve.innerText || '').trim().slice(0, 16));
    }
  }
  // 非关键数值的截断：英文文案变长后最容易在固定高卡片里被 …
  // 只看真的带 ellipsis / nowrap + overflow 的元素，滚动容器不算。
  var all = d.querySelectorAll('*');
  for (var ai = 0; ai < all.length; ai++) {
    var ae = all[ai];
    if (!ae.clientWidth || ae.scrollWidth <= ae.clientWidth + 1) continue;
    var acs = w.getComputedStyle(ae);
    if (acs.textOverflow !== 'ellipsis' && acs.whiteSpace !== 'nowrap') continue;
    if (acs.overflow === 'visible' && acs.overflowX === 'visible') continue;
    var at = (ae.innerText || '').trim().replace(/\\s+/g, ' ');
    if (at) out.truncated.push({text: at.slice(0, 28), cls: ae.className || ae.tagName});
  }
  var body = (d.body.innerText || '');
  var bannedList = %s;
  for (var j = 0; j < bannedList.length; j++) {
    if (body.indexOf(bannedList[j].slice(0, 2)) >= 0 && body.indexOf(bannedList[j]) >= 0) {
      out.banned.push(bannedList[j]);
    }
  }
  document.body.setAttribute('data-audit', JSON.stringify(out));
}
window.addEventListener('load', function () { setTimeout(audit, 500); });
</script>
"""


def find_browser() -> str | None:
    """Chrome / Edge 都行，先看环境变量再看常见安装路径。"""
    env = os.environ.get("RUNNERCOACH_BROWSER")
    if env and Path(env).is_file():
        return env
    cands = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
    ]
    for c in cands:
        if Path(c).is_file():
            return c
    for name in ("google-chrome", "chromium", "chromium-browser", "chrome"):
        p = shutil.which(name)
        if p:
            return p
    return None


def render_pages(tmp: Path) -> dict[str, Path]:
    """把页面渲染成静态 HTML（只读本地库，不联网）。

    页面清单与网页版（`WEB_PAGES`）**一一对应**：以前只量今日/历史/计划/我的/
    教练五页，赛事、力量、运动设置、账号这些「表单 + 多列数字」的重灾区一直
    没被量过，于是网页版量出来的问题分不清是「两端都有」还是「网页外壳导致」。
    """
    from garmin_cn import groupui, ui

    out = {}
    out["home"] = tmp / "home.html"
    out["home"].write_text(ui.home_page(), encoding="utf-8")
    out["history"] = tmp / "history.html"
    out["history"].write_text(_history(), encoding="utf-8")
    out["plan"] = tmp / "plan.html"
    out["plan"].write_text(ui.plan_page({}), encoding="utf-8")
    out["me"] = tmp / "me.html"
    out["me"].write_text(ui.me_page(), encoding="utf-8")
    out["ai"] = tmp / "ai.html"
    out["ai"].write_text(_ai_page(), encoding="utf-8")
    out.update(_detail_pages(tmp))
    out.update(_group_pages(tmp))
    return out


def _detail_pages(tmp: Path) -> dict[str, Path]:
    """二级页：力量 / 赛事 / 训练 / 运动设置 / 佳明 API / 账号 / 隐私。

    与网页版同一批（`WEB_PAGES` 去掉 home/history/plan/me/ai）。某一个渲染
    失败只跳过它自己——体检脚本本身不能因为夹具有缺口就整轮不出结果。
    """
    from garmin_cn import (eventui, garminapiui, groupui, postureui,
                           trainingui, ui)

    defs = {
        "posture": lambda: postureui.render(),
        "event": lambda: eventui.render_page({}),
        "training": lambda: trainingui.render({}, ""),
        "sports": lambda: ui.sports_page("", ""),
        "garmin-api": lambda: garminapiui.render({}),
        "account": lambda: groupui.account_page("", from_="me"),
        "privacy": lambda: ui.privacy_page(),
    }
    out: dict[str, Path] = {}
    for name, fn in defs.items():
        p = tmp / f"{name}.html"
        try:
            p.write_text(fn(), encoding="utf-8")
        except Exception as e:                      # noqa: BLE001
            print(f"× {name} 渲染失败：{type(e).__name__}: {e}")
            p.write_text("<html><body>渲染失败</body></html>", encoding="utf-8")
        out[name] = p
    return out


# 教练页（饮食卡）一直不在体检范围里，而它是「快捷食物一行 + 编辑面板」这种
# 最容易挤爆的版式。这一页的 JS 从 `/api/v1/ai` 取数，file:// 下必失败，
# 于是只能量到空状态——所以给一份桩：九颗长短不一的快捷食物 + 已记两餐，
# 并自动点开编辑面板，一次把两处都量了。
_AI_STUB = """<script>
(function(){
  var HOME = {ok:true, enabled:true, configured:true, model:"stub",
    quick:[{name:"米饭 一碗",kcal:230},{name:"鸡蛋 一个",kcal:78},
           {name:"牛奶 250ml",kcal:135},{name:"鸡胸肉 100g",kcal:165},
           {name:"蛋白粉 一勺",kcal:120},{name:"香蕉 一根",kcal:105},
           {name:"酸奶 一盒",kcal:110},{name:"全麦面包 两片",kcal:160},
           {name:"楼下那家拌粉 一大碗",kcal:520}],
    meal:{kcal:1250, items:[{time:"08:10", name:"米饭 一碗"},
                            {time:"12:30", name:"鸡胸肉 100g"}]}};
  var TODAY = {ok:true, nutrition:{kcal:2400, protein_g:150}};
  window.fetch = function(u){
    var k = String(u);
    var d = k.indexOf("/meal") >= 0 ? {ok:true, meal:HOME.meal}
          : (k.indexOf("/today") >= 0 ? TODAY : HOME);
    return Promise.resolve({json:function(){return Promise.resolve(d);}});
  };
  window.addEventListener("load", function(){
    setTimeout(function(){
      var b = document.querySelector(".qedit");
      if (b) b.click();
    }, 250);
  });
})();
</script>"""


def _ai_page() -> str:
    """教练页 + 桩数据（见 `_AI_STUB`），并把编辑面板点开。"""
    from garmin_cn import aiui

    html = aiui.render()
    i = html.find("<script>")
    return html if i < 0 else html[:i] + _AI_STUB + html[i:]


def _group_pages(tmp: Path) -> dict[str, Path]:
    """小组四页：列表 / 详情 / 本周荣誉 / 设置。

    这四个页面一直在体检范围外，所以「小组」是全站唯一没被自动量过的地方。
    夹具直接借 `tools/preview_groupui.py` 的那一套（它本来就为截图准备过），
    只把联网的 group 函数换掉；页面按真实宽度渲染，不套 420px 的预览包装。
    """
    from garmin_cn import group as G
    from garmin_cn import groupui as GU

    try:
        import preview_groupui as P
    except Exception:      # noqa: BLE001 - 没有夹具就跳过，别让整次体检失败
        return {}

    saved = {k: getattr(G, k, None) for k in
             ("home", "detail", "board", "season", "week", "challenge_list",
              "feed", "run_state", "groups")}
    detail = P.DETAIL
    season = P.SEASON
    # 列表页要显「多组」的样子：拿同一份夹具复制成 3 个组，名字区分开
    glist = []
    for i, (nm, role) in enumerate((("周末拉练队", "owner"), ("公司跑团", "member"),
                                    ("小区夜跑", "member"))):
        glist.append({"id": i + 1, "name": nm, "role": role, "member_count": 4,
                      "week": {"rank": i + 1, "total": 4, "km": 38.1 - i * 6}})

    out: dict[str, Path] = {}
    try:
        G.home = lambda gid, rng="week", today=None: {
            "ok": True, "detail": detail, "board": P.BOARD,
            "challenges": P.CHALLENGES, "season": season, "week": P.WEEK}
        G.detail = lambda gid: detail
        G.board = lambda gid, rng="week", today=None, by="dist": P.BOARD
        G.season = lambda gid, today=None: season
        G.week = lambda gid, today=None: P.WEEK
        G.challenge_list = lambda gid, today=None: P.CHALLENGES
        G.challenge_get = lambda gid, cid, today=None: {
            "ok": True, "hidden": 1,
            "challenge": P.CHALLENGES["challenges"][0],
            "rows": [{"alias": "阿狗", "is_me": False, "current": 42100,
                      "pct": 100.0, "done_at": "2026-11-18"},
                     {"alias": "老李", "is_me": True, "current": 38100,
                      "pct": 91.0, "done_at": None},
                     {"alias": "小赵", "is_me": False, "current": 13000,
                      "pct": 31.0, "done_at": None}]}
        G.feed = lambda gid, today=None, act=None: P.FEED
        G.run_state = lambda gid, today=None: {}
        G.groups = lambda: {"ok": True, "groups": glist}

        pages = {
            "小组列表": GU.groups_page("TOK", force_list=True),
            "小组详情": GU.group_page("TOK", 1),
            "完整榜单": GU.board_page("TOK", 1),
            "赛事详情": GU.challenge_page("TOK", 1, 1),
            "本周荣誉": GU.shirts_page("TOK", 1),
            "小组设置": GU.settings_page("TOK", 1),
        }
    finally:
        for k, v in saved.items():
            if v is not None:
                setattr(G, k, v)

    content = (ROOT / "garmin_cn" / "content").as_uri()
    for name, html in pages.items():
        html = html.replace('"/content/', '"' + content + "/")
        p2 = tmp / f"group-{len(out)}.html"
        p2.write_text(html, encoding="utf-8")
        out[name] = p2
    return out


def _web_group_pages(tmp: Path) -> dict[str, Path]:
    """网页小组页（`webgroup`）：两端唯二「各写一套」的地方。

    App 是 `groupui`、网页是 `webgroup`，同一件信息两种排版——正是最容易
    「只改一边」的区域，所以必须单独量。这里量 7 页：组页 / 榜单 / 六件衫 /
    Bingo / 足迹 / 动态 / 赛事。数据借 `preview_groupui` 的夹具，把
    `groups.api_*` 换成固定返回，**不起真库也不碰真实数据**（`GROUPS_DB`
    在 main 里已指到临时目录）。
    """
    try:
        import groups as G
        import preview_groupui as P
        import webgroup as WG
    except Exception as e:                      # noqa: BLE001
        print(f"× 网页小组页跳过：{type(e).__name__}: {e}")
        return {}

    keys = ("api_home", "api_board", "api_season", "api_feed", "api_map",
            "api_bingo", "api_challenge_get")
    saved = {k: getattr(G, k, None) for k in keys}
    me = {"user_id": 1, "nickname": "老李", "email": "a@b.c"}
    try:
        G.api_board = lambda m, gid, q=None, **k: P.BOARD
        G.api_season = lambda m, gid, q=None, **k: P.SEASON
        G.api_home = lambda m, gid, q=None, **k: {
            "ok": True, "detail": P.DETAIL, "board": P.BOARD,
            "season": P.SEASON, "week": P.WEEK, "challenges": P.CHALLENGES}
        G.api_feed = lambda m, gid, q=None, **k: P.FEED
        G.api_map = lambda m, gid, q=None, **k: {"ok": True, "cells": [], "mine": 0}
        G.api_bingo = lambda m, gid, q=None, **k: {"ok": True, "cards": [], "rows": []}
        G.api_challenge_get = lambda m, gid, cid, q=None, **k: {
            "ok": True, "hidden": 1,
            "challenge": P.CHALLENGES["challenges"][0],
            "rows": [{"alias": "阿狗", "is_me": False, "current": 42100,
                      "pct": 100.0, "done_at": "2026-11-18"},
                     {"alias": "老李", "is_me": True, "current": 38100,
                      "pct": 91.0, "done_at": None}]}
        pages = {
            "网页小组": WG.group(me, 1),
            "网页榜单": WG.board(me, 1, {}),
            "网页六件衫": WG.shirts(me, 1),
            "网页Bingo": WG.bingo(me, 1),
            "网页足迹": WG.map_page(me, 1),
            "网页动态": WG.feed(me, 1),
            "网页赛事": WG.challenge(me, 1, 1),
        }
    except Exception as e:                      # noqa: BLE001
        print(f"× 网页小组页渲染失败：{type(e).__name__}: {e}")
        return {}
    finally:
        for k, v in saved.items():
            if v is not None:
                setattr(G, k, v)

    content = (ROOT / "garmin_cn" / "content").as_uri()
    out: dict[str, Path] = {}
    for name, html in pages.items():
        s = html.decode("utf-8", "replace") if isinstance(html, bytes) else html
        s = s.replace('"/content/', '"' + content + "/")
        p2 = tmp / f"wgroup-{len(out)}.html"
        p2.write_text(s, encoding="utf-8")
        out[name] = p2
    return out


def _web_render(kind: str, qs: dict | None = None) -> str:
    """跑一次网页渲染子进程。

    和线上同一个入口（`server/web_render.py` + `GARMIN_HOME` 指向该用户），
    不是在本进程里调 `ui.home_page(web=True)`——这条路径上的差异（父进程注入、
    `_AUTO_SYNC_JS` 剔除、静态资源前缀）正是网页版独有的一段。
    """
    env = dict(os.environ)
    env["GARMIN_HOME"] = str(FIXTURE)
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT), str(ROOT / "server")])
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    p = subprocess.run(
        [sys.executable, str(ROOT / "server" / "web_render.py"),
         kind, json.dumps(qs or {}, ensure_ascii=False)],
        env=env, cwd=str(ROOT / "server"), capture_output=True, timeout=180)
    out = p.stdout.decode("utf-8", "replace")     # 显式解 UTF-8：Windows 默认不是
    if p.returncode != 0 or not out.strip():
        err = p.stderr.decode("utf-8", "replace").strip().splitlines()
        raise RuntimeError(f"{kind}: {err[-1] if err else p.returncode}")
    return out


def web_pages(tmp: Path) -> dict[str, Path]:
    """网页版页面 → 临时 HTML。页名与 App 侧同名，报表里能逐行对照。"""
    out: dict[str, Path] = {}
    for name, kind, qs in WEB_PAGES:
        try:
            html = _web_render(kind, qs)
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
            print(f"× {name} 渲染失败：{e}")
            out[name] = tmp / f"web-{kind}-fail.html"
            out[name].write_text("<html><body>渲染失败</body></html>", encoding="utf-8")
            continue
        if kind == "ai-page":
            # 教练页的数据靠 fetch 拿，file:// 下必失败 → 只能量到空状态。
            # 和 App 侧用同一个桩（九颗快捷食物 + 已记两餐 + 打开编辑面板）。
            i = html.find("<script>")
            if i >= 0:
                html = html[:i] + _AI_STUB + html[i:]
        p = tmp / f"web-{kind}.html"
        p.write_text(html, encoding="utf-8")
        out[name] = p
    out.update(_web_group_pages(tmp))
    return out


def _history() -> str:
    """历史页按月视图：既覆盖列表也覆盖柱状图。"""
    from garmin_cn import history

    try:
        return history.history_page({"mode": ["month"]})
    except Exception:
        return "<html><body>history 渲染失败</body></html>"


def measure(browser: str, page: Path, width: int, tmp: Path,
            shot: bool = True) -> dict:
    wrap = tmp / f"wrap-{page.stem}-{width}.html"
    wrap.write_text(
        "<!doctype html><meta charset='utf-8'>"
        "<style>html,body{margin:0;background:#070B12;overflow:hidden}"
        f"iframe{{width:{width}px;height:900px;border:0;display:block}}"
        f"</style><iframe src='{page.resolve().as_uri()}'></iframe>"
        + (MEASURE % json.dumps(list(BANNED), ensure_ascii=False)),
        encoding="utf-8",
    )
    png = tmp / f"shot-{page.stem}-{width}.png"
    try:
        r = None
        if shot:                       # 网页版三档 × 12 页，截图纯属浪费
            r = subprocess.run(
                [browser, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                 "--allow-file-access-from-files",
                 f"--window-size={max(width, 520)},900",
                 "--virtual-time-budget=2500",
                 f"--screenshot={png}",
                 wrap.resolve().as_uri()],
                capture_output=True, timeout=90,
            )
        dom = subprocess.run(
            [browser, "--headless=new", "--disable-gpu", "--allow-file-access-from-files",
             f"--window-size={max(width, 520)},900",
             "--virtual-time-budget=2500",
             "--dump-dom", wrap.resolve().as_uri()],
            capture_output=True, timeout=90,
        ).stdout.decode("utf-8", "replace")
    except (subprocess.TimeoutExpired, OSError) as e:
        return {"error": f"{type(e).__name__}: {e}"}
    if r is not None and r.returncode != 0 and not png.is_file():
        err = r.stderr.decode("utf-8", "replace")[:200]
        return {"error": f"浏览器退出码 {r.returncode}：{err}"}
    import re

    m = re.search(r'data-audit="([^"]*)"', dom)
    if not m:
        return {"error": "页面没有回报测量结果（脚本未执行完）"}
    raw = m.group(1).replace("&quot;", '"').replace("&amp;", "&")
    try:
        return json.loads(raw)
    except ValueError:
        return {"error": "测量结果不是合法 JSON"}


def contrast(fg: str, bg: str) -> float:
    """WCAG 相对对比度。fg/bg 是 #RRGGBB。"""
    def lum(h: str) -> float:
        h = h.lstrip("#")
        c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]

    a, b = lum(fg), lum(bg)
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


def token_colors() -> dict[str, str]:
    """从 ui.py 的 CSS 里抠出 :root 令牌，用来算对比度（不重复写色值）。"""
    import re

    from garmin_cn import ui

    out = {}
    m = re.search(r":root\{(.+?)\}", ui.CSS, re.S)
    if not m:
        return out
    for k, v in re.findall(r"--([a-z0-9-]+)\s*:\s*(#[0-9A-Fa-f]{6})", m.group(1)):
        out[k] = v
    return out


def _issues(r: dict) -> int:
    """一档宽度下的不达标项数（0 才算过）。"""
    if r.get("error"):
        return 1
    return (min(1, r["overflow"]) + len(r["tiny"]) + len(r["clickable"])
            + len(r.get("clipped") or []) + len(r["banned"]))


def main() -> int:
    ap = argparse.ArgumentParser(description="UI 体检（字号/触控/溢出/文案）")
    ap.add_argument("--width", type=int, nargs="*", default=list(WIDTHS))
    ap.add_argument("--web", action="store_true",
                    help="量网页版（走 server/web_render.py，用假库数据）")
    ap.add_argument("--both", action="store_true",
                    help="两端都量，附对照表（差异 = 外壳不一致的线索）")
    ap.add_argument("--shots", action="store_true",
                    help="网页版也存截图（默认只量不拍，省一半时间）")
    ap.add_argument("--real", action="store_true",
                    help="用本机真实数据（默认用假库，两端才可比）")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args()

    # 必须在任何 `from garmin_cn import …` 之前设好：HOME 是模块级常量。
    if not args.real:
        os.environ["GARMIN_HOME"] = str(FIXTURE)

    # 网页小组页要 import `server/groups.py`。库指到临时目录：体检不该碰真实
    # 小组数据，也不该因为真库里有几百条记录而变慢（页面数据本来就是桩）。
    _dbdir = Path(tempfile.mkdtemp(prefix="rc-audit-db-"))
    os.environ["GROUPS_DB"] = str(_dbdir / "groups.db")
    os.environ["DB_PATH"] = str(_dbdir / "app.db")
    if str(ROOT / "server") not in sys.path:
        sys.path.insert(0, str(ROOT / "server"))

    browser = find_browser()
    if not browser:
        print("× 没找到 Chrome / Edge，先装一个或设 RUNNERCOACH_BROWSER=<路径>")
        return 2

    sides = ["app", "web"] if args.both else (["web"] if args.web else ["app"])
    tmp = Path(tempfile.mkdtemp(prefix="rc-audit-"))
    report: dict = {"browser": browser, "widths": args.width, "report": {}}
    try:
        for side in sides:
            pages = web_pages(tmp) if side == "web" else render_pages(tmp)
            got: dict = {}
            # 截图只在 App 侧（网页版三档 × 12 页，拍图纯属浪费）；要图加 --shots
            shot = side == "app" or args.shots
            for name, path in pages.items():
                got[name] = {w: measure(browser, path, w, tmp, shot=shot)
                             for w in args.width}
            report["report"][side] = got
        cols = token_colors()
        if "faint" in cols and "surface" in cols:
            report["contrast"] = {
                "faint_on_surface": round(contrast(cols["faint"], cols["surface"]), 2),
                "muted_on_surface": round(contrast(cols["muted"], cols["surface"]), 2),
                "ink_on_surface": round(contrast(cols["ink"], cols["surface"]), 2),
            }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(_dbdir, ignore_errors=True)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    print(f"浏览器  {Path(browser).name}"
          f"    宽度 {' / '.join(str(w) for w in args.width)}")
    head = f"{'页面':12}{'宽':>5}  {'溢出':>4}  {'<11px':>6}  {'矮可点':>6}  {'截断':>4}  禁用词"
    bad = 0
    for side in sides:
        print(f"\n{'手机端（WebView 满屏）' if side == 'app' else '网页端（/app 外壳 + 底部导航）'}")
        print(head)
        for name, by_w in report["report"][side].items():
            for w, r in by_w.items():
                if r.get("error"):
                    print(f"{name:12}{w:>5}  × {r['error']}")
                    bad += 1
                    continue
                tiny, small_click = len(r["tiny"]), len(r["clickable"])
                clipped = len(r.get("clipped") or [])
                print(f"{name:12}{w:>5}  {r['overflow']:>4}  {tiny:>6}  {small_click:>6}"
                      f"  {clipped:>4}  {'、'.join(r['banned']) if r['banned'] else '—'}")
                if _issues(r):
                    bad += 1

    if report.get("contrast"):
        c = report["contrast"]
        print(f"\n对比度  faint {c['faint_on_surface']}:1 · muted {c['muted_on_surface']}:1"
              f" · ink {c['ink_on_surface']}:1（AA 要求 4.5:1）")

    # 明细：只列第一档宽度，避免刷屏
    for side in sides:
        for name, by_w in report["report"][side].items():
            r = by_w.get(args.width[0]) or {}
            if r.get("error"):
                continue
            tag = "" if len(sides) == 1 else ("·手机 " if side == "app" else "·网页 ")
            if r.get("tiny"):
                sample = " / ".join(f"{t['px']:.1f}px「{t['text']}」" for t in r["tiny"][:4])
                print(f"\n{tag}{name} <11px 示例：{sample}（共 {len(r['tiny'])} 处）")
            if r.get("clipped"):
                print(f"{tag}{name} 数值被截：{'、'.join(r['clipped'])}")
            if r.get("clickable"):
                sample = " / ".join(f"{t['h']}×{t['w']}「{t['text']}」"
                                    for t in r["clickable"][:4])
                print(f"{tag}{name} 矮可点示例：{sample}（共 {len(r['clickable'])} 处）")

    # 两端对照：只列「不达标项数不同」的页——同源页面共用模板，数字不同就说明
    # 差异来自外壳（底部导航/头部/宽度计算），不是模板。
    if len(sides) > 1:
        ap_, wp_ = report["report"]["app"], report["report"]["web"]
        rows = []
        for name in ap_:
            if name not in wp_:
                continue
            for w in args.width:
                a, b = _issues(ap_[name][w]), _issues(wp_[name][w])
                if a != b:
                    rows.append(f"  {name:12}{w:>5}  手机 {a}  网页 {b}")
        if rows:
            print("\n两端不一致（只有这几个页面数字不同）：")
            print("\n".join(rows))
        else:
            print("\n√ 两端各页不达标项数一致")

    print(f"\n{'√ 全部达标' if bad == 0 else f'× {bad} 项不达标'}")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

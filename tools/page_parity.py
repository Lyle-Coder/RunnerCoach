# -*- coding: utf-8 -*-
"""跨端一致性：同一页面在 App 与网页版之间**差异不许悄悄变大**。

为什么需要这个
--------------
`page_golden.py` 守的是「单端输出不许变」（重构保护）。但它管不到另一种
事故：**只改了一边**。比如给 App 的「今日」加了一张卡，网页版没跟上——
两边各自跑 page_golden 都还是绿的，用户却在两个端看到不同东西。

所以这里不比对「两端必须一样」，而是比对**两端的结构差异**：

- 同源页面（今日 / 计划 / 历史）：差异应为空，稳定。
- 有 `web=True` 分支的页面（我的 / 赛事 / 力量 / 训练）：差异是一份固定的
  清单（网页去掉了本机动作、多了几个 /app 链接），**清单变了就报**。
- 两端一起改、差异不变 → 通过。这正是「同步更新两边」想要的效果。

跟 page_golden 的分工
--------------------
    page_golden  --full  →  单端输出逐字节不许变（拆代码时用）
    page_parity          →  两端**差异**不许变（加功能时用）

两者互补，缺一不可。

用法
----
    python tools/page_parity.py --save      # 改完并**两边同步**之后
    python tools/page_parity.py --check     # 只改了一边 → 会红

数据用仓库里的假库（`tools/fixtures/pagehome`），没有个人数据。
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import subprocess
import sys
import threading
from functools import partial
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

# 假库必须在 import garmin_cn 之前设好：HOME 是模块级常量。
FIXTURE = ROOT / "tools" / "fixtures" / "pagehome"
os.environ.setdefault("GARMIN_HOME", str(FIXTURE))

from garmin_cn import serve as S            # noqa: E402
from page_golden import Skeleton             # noqa: E402

BASELINE = ROOT / "tools" / "fixtures" / "page_parity.json"
REPORT = ROOT / "tools" / "fixtures" / "page_parity.md"

# (页面名, App 路径, 网页 render kind)
# 只列**两端都有**的页面。账号页（`/account`）没有 App 侧的免登录入口，
# 不在这里；`/files` 网页端不做（产物在手机上）。
# `/event-doc`（附件预览）两端都有，但它需要真实附件文件，夹具里没有 ——
# 用 `test_web` 的三条断言（页面存在 / 不用 openUrl: / 地址在 /app 下）守，
# 别为了凑页数往夹具里塞二进制。
PAGES = [
    ("home",     "/",                  "today"),
    # `d=` 两端都要钉同一天：App 路径带 2026-11-26，网页这边以前不传，
    # 于是它按「今天」渲染——周一和周日跑出来的 `待完成/未完成` 就不一样，
    # 基线每个周界红一次（2026-11-29 就红了）。日期必须两边一起钉。
    ("plan",     "/plan?d=2026-11-26", "plan", {"d": ["2026-11-26"]}),
    ("history",  "/history",           "history"),
    ("me",       "/me",                "me-web"),
    ("privacy",  "/privacy",           "privacy"),
    ("posture",  "/posture",           "posture"),
    ("event",    "/event",             "event"),
    ("ai",       "/ai",                "ai-page"),
    ("training", "/training",          "training"),
]


def skeleton(html: str) -> list[str]:
    """结构骨架：标签 + class + id。和 page_golden 同一把尺子。"""
    sk = Skeleton()
    sk.feed(html)
    return sk.text().split("\n")


def emit_diff(a: list[str], b: list[str]) -> list[str]:
    """两端骨架的差异：**只留内容行，丢掉 `@@` 行号**。

    行号必须丢：App 侧多一个节点，后面所有 `@@` 都会 +1，报出来的「新差异」
    全是行号噪音，真正多出来的那一行反而被淹没。位置大挪动时内容序列也会变
    （difflib 会给出成对的 -/+），该抓的还是抓得到。
    """
    out = [ln for ln in difflib.unified_diff(a, b, lineterm="", n=0)
           if not ln.startswith(("---", "+++", "@@"))]
    return out


def app_html(port: int, path: str) -> str:
    c = HTTPConnection("127.0.0.1", port, timeout=60)
    c.request("GET", path, headers={"Accept-Encoding": "identity"})
    r = c.getresponse()
    body = r.read().decode("utf-8", "replace")
    c.close()
    if r.status != 200:
        raise SystemExit(f"× App {path} 返回 {r.status}")
    return body


def web_html(kind: str, qs: dict | None = None) -> str:
    """跑一次渲染子进程。

    **不走 `_webify`**：壳层会把 `href="/plan"` 改写成 `/app/plan`，那是地址
    差异不是结构差异。骨架本来就跳过属性值，但少一层改写少一个怀疑对象。
    """
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT), str(ROOT / "server")])
    env["PYTHONUNBUFFERED"] = "1"
    p = subprocess.run([sys.executable, str(ROOT / "server" / "web_render.py"),
                        kind, json.dumps(qs or {}, ensure_ascii=False)],
                       env=env, cwd=str(ROOT / "server"),
                       capture_output=True, text=True, timeout=120)
    if p.returncode != 0 or not p.stdout.strip():
        err = (p.stderr or "").strip().splitlines()
        raise SystemExit(f"× 网页 {kind} 渲染失败：{err[-1] if err else p.returncode}")
    return p.stdout


def collect() -> dict[str, dict]:
    srv = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        partial(S._Handler, directory=str(ROOT / "output")))
    srv.token = ""                              # type: ignore[attr-defined]
    srv.daemon_threads = True
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    got: dict[str, dict] = {}
    try:
        for page_def in PAGES:
            name, apath, kind = page_def[0], page_def[1], page_def[2]
            qs = page_def[3] if len(page_def) > 3 else None
            a = skeleton(app_html(port, apath))
            w = skeleton(web_html(kind, qs))
            got[name] = {"app": len(a), "web": len(w),
                         "diff": emit_diff(a, w)}
    finally:
        srv.shutdown()
    return got


def render_report(data: dict[str, dict]) -> str:
    """人类可读的差异清单：审阅「这些差异是不是有意的」。"""
    lines = ["# App ↔ 网页版 结构差异（自动生成，勿手改）", "",
             "由 `python tools/page_parity.py --save` 生成。",
             "`diff = 0` 表示两端结构完全一致；不为 0 的是网页版**有意**的差异",
             "（去掉本机动作、换成 /app 链接），改动时要求两边同步更新。", "",
             "| 页面 | App 节点 | 网页节点 | 差异行 |", "|---|---|---|---|"]
    for _row in PAGES:
        name = _row[0]
        v = data[name]
        lines.append(f"| {name} | {v['app']} | {v['web']} | {len(v['diff'])} |")
    lines.append("")
    for _row in PAGES:
        name = _row[0]
        v = data[name]
        if not v["diff"]:
            continue
        lines += [f"## {name}", "", "```diff"]
        lines += v["diff"][:80]
        if len(v["diff"]) > 80:
            lines.append(f"... 另有 {len(v['diff']) - 80} 行")
        lines += ["```", ""]
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description="App 与网页版的页面结构差异")
    ap.add_argument("--save", action="store_true", help="存成新基线")
    ap.add_argument("--check", action="store_true", help="与基线比对")
    a = ap.parse_args()
    if not (a.save or a.check):
        print("用法：--save 存基线 / --check 比对")
        return 2

    got = collect()

    if a.save:
        BASELINE.parent.mkdir(parents=True, exist_ok=True)
        BASELINE.write_text(json.dumps(got, ensure_ascii=False, indent=1,
                                       sort_keys=True), encoding="utf-8",
                            newline="\n")
        REPORT.write_text(render_report(got), encoding="utf-8", newline="\n")
        print(f"√ 已存基线：{BASELINE.relative_to(ROOT)}")
        print(f"√ 差异清单：{REPORT.relative_to(ROOT)}")
        for _row in PAGES:
            name = _row[0]
            v = got[name]
            mark = "一致" if not v["diff"] else f"差 {len(v['diff'])} 行"
            print(f"  {name:<10} app {v['app']:>4} / web {v['web']:>4} 个节点  {mark}")
        return 0

    try:
        old = json.loads(BASELINE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print(f"× 没有基线：{BASELINE.relative_to(ROOT)}（先跑 --save）")
        return 2

    bad = 0
    for _row in PAGES:
        name = _row[0]
        if name not in old:
            print(f"× {name} 不在基线里（新页面要先 --save）")
            bad += 1
            continue
        o, n = old[name], got[name]
        if o["diff"] == n["diff"]:
            continue
        bad += 1
        print(f"× {name}：两端差异变了"
              f"（{len(o['diff'])} 行 → {len(n['diff'])} 行，"
              f"节点 app {o['app']}→{n['app']} / web {o['web']}→{n['web']}）")
        shown = 0
        for line in difflib.unified_diff(o["diff"], n["diff"],
                                         "基线", "现在", lineterm="", n=0):
            if line.startswith(("---", "+++")):
                continue
            print(f"    {line}")
            shown += 1
            if shown >= 12:
                print("    …（还有更多，看 tools/fixtures/page_parity.md）")
                break

    if bad:
        print(f"\n{bad} 页的两端差异与基线不一致。")
        print("**只改了一边**是最常见的原因：把改动同步到另一个端，")
        print("或者确认它本来就只该影响一端，再跑 --save。")
        return 1
    print(f"√ 两端差异与基线一致：{len(PAGES)} 页")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

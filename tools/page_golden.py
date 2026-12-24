# -*- coding: utf-8 -*-
"""旧页面的「结构快照」：证明重构没有改变设计。

为什么不是像素对比
------------------
像素对比要固定字体、固定设备、固定数据，跑一次几十秒，改一行文案就红，
最后没人跑。这里只比对**结构骨架**：标签 + class + id，跳过样式、脚本和
SVG 内部路径，也跳过所有文字内容与数字——所以换一份数据也照样通过，
它守的是「页面还是那些块、class 还是那些 class」，也就是设计语言。

用法
----
    python tools/page_golden.py --save      # 改动前存基线（改动后再存 = 新基线）
    python tools/page_golden.py --check     # 改动后比对，只报第一处差异

**拆代码时用 `--full`**：结构快照只比标签骨架，文字和数字变了它不会说话。
纯重构（抽数据包、挪函数）要求输出**逐字节一致**，就用

    python tools/page_golden.py --full --save    # 重构前
    python tools/page_golden.py --full --check   # 重构后，一字不差才过

它把整页 HTML 存进 `tools/fixtures/page_full/`（数据是假库，无个人数据）。
唯一归一化的是「延伸阅读」那张卡——它内部有 random.shuffle，是产品行为。

约定：像「忘记跑 --check」这种事故，selftest 里有一条断言兜底
（`garmin_cn/selftest.py` 检查基线文件与页面里关键 class 的对应关系）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import threading
from html.parser import HTMLParser
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# 用仓库里那份「结构固定」的假库（只有 schema + 30 天日汇总，没有个人数据）。
# 必须在 import garmin_cn 之前设好：HOME 是模块级常量。
FIXTURE = ROOT / "tools" / "fixtures" / "pagehome"
if "--home" in sys.argv:
    os.environ["GARMIN_HOME"] = sys.argv[sys.argv.index("--home") + 1]
else:
    os.environ.setdefault("GARMIN_HOME", str(FIXTURE))

from garmin_cn import serve as S  # noqa: E402

BASELINE = ROOT / "tools" / "fixtures" / "page_sig.json"

# `--full` 的整页基线：一页一个文件，肉眼可 diff。
FULL_DIR = ROOT / "tools" / "fixtures" / "page_full"
SLUGS = {"/": "home", "/plan?d=2026-11-26": "plan", "/history": "history",
         "/me": "me", "/privacy": "privacy", "/posture": "posture"}

# 「延伸阅读」每 6 秒换一条，内部 random.shuffle——这是产品行为，不是抖动。
# 比对整页时把它抹成一个占位符，其余部分必须逐字节相同。
_RD_CARD = re.compile(r'<section class="rc-panel rc-rd-panel".*?</section>', re.S)
# 「课表快照过期」的横幅里有**当天日期**（不是「今天」就是「哪天」），
# 隔一天再比对就会变——那是数据在变，不是页面结构在变。抹成占位符，
# 横幅**存在与否**仍然被结构比对盯着（抹掉后剩一个 <STALE/> 节点）。
_STALE = re.compile(
    r'<div class="webbanner warn">课表快照是.*?</div>'
    r'\s*<div class="pager">.*?</div>', re.S)


def normalize(html: str) -> str:
    return _STALE.sub("<STALE/>", _RD_CARD.sub("<RD/>", html))

# 只比对这几页：它们是日常主力，也覆盖了四种页面形态（首屏大屏 / 列表 /
# 表单 / 设置）。新增页面时在这里加一行，同时 `--save` 一次。
# `/plan?d=` 把「今天」钉在固定日期：计划页的结构会跟着当天日期变
# （「今天」那一行多一个 today class、胶囊换个色），不钉死的话每天都要 --save。
PAGES = ["/", "/plan?d=2026-11-26", "/history", "/me", "/privacy", "/posture"]

# `--check` 时额外确认这几句还在：结构没变但文案被换掉时也要有人看一眼。
ANCHORS = {
    # 2026-12-24 起首页默认是焦点布局（fh-root / 为什么先看这块）；经典页要显式
    # 传 mode=classic 才出现，所以锚点跟着默认首页走。
    "/": ["fh-root", "为什么先看这块"],
    "/plan": ["今天练什么"],
    "/history": ["历史数据"],
    "/me": ["数据与设置"],
    "/posture": ["体态评估", "pt-hero"],
}

SKIP_TAGS = {"script", "style", "svg", "path", "defs", "lineargradient",
             "stop", "circle", "rect", "polyline", "g", "filter"}


class Skeleton(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in SKIP_TAGS:
            self.skip += 1
            return
        if self.skip:
            return
        d = dict(attrs)
        cls = " ".join(sorted((d.get("class") or "").split()))
        ident = d.get("id") or ""
        tok = tag
        if cls:
            tok += "." + cls.replace(" ", ".")
        if ident:
            tok += "#" + ident
        self.parts.append(tok)

    def handle_endtag(self, tag):
        if tag in SKIP_TAGS:
            self.skip = max(0, self.skip - 1)

    def text(self) -> str:
        return "\n".join(self.parts)


def fetch(port: int, path: str) -> str:
    c = HTTPConnection("127.0.0.1", port, timeout=30)
    c.request("GET", path, headers={"Accept-Encoding": "identity"})
    r = c.getresponse()
    body = r.read().decode("utf-8", "replace")
    c.close()
    if r.status != 200:
        raise SystemExit(f"× {path} 返回 {r.status}")
    return body


def signature(html: str) -> tuple[str, str]:
    sk = Skeleton()
    sk.feed(html)
    t = sk.text()
    return hashlib.sha1(t.encode("utf-8")).hexdigest(), t


def check_full(bodies: dict[str, str]) -> int:
    """整页逐字节比对。纯重构（抽数据包、挪函数）必须过这一关。"""
    if not FULL_DIR.is_dir():
        print(f"× 没有整页基线：{FULL_DIR.relative_to(ROOT)}（先跑 --full --save）")
        return 2
    bad = 0
    for p, html in bodies.items():
        f = FULL_DIR / (SLUGS[p] + ".html")
        if not f.exists():
            print(f"× {p} 没有整页基线（新页面要先 --full --save）")
            bad += 1
            continue
        old, new = f.read_text(encoding="utf-8"), normalize(html)
        if old == new:
            continue
        i = 0
        while i < min(len(old), len(new)) and old[i] == new[i]:
            i += 1
        bad += 1
        print(f"× {p} 输出变了（首处差异 @{i}，基线 {len(old)} → 现在 {len(new)} 字节）")
        print(f"   基线: {old[max(0, i - 70):i + 120]!r}")
        print(f"   现在: {new[max(0, i - 70):i + 120]!r}")
    if bad:
        print(f"\n{bad} 页与整页基线不一致。纯重构不该改输出；"
              "确认这次改动**本来就要**改页面，再跑 --full --save。")
        return 1
    print(f"√ 整页与基线逐字节一致：{len(bodies)} 页")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="旧页面结构快照")
    ap.add_argument("--home", default="", help="数据目录（默认仓库里的假库）")
    ap.add_argument("--save", action="store_true", help="存成新基线")
    ap.add_argument("--check", action="store_true", help="与基线比对")
    ap.add_argument("--full", action="store_true",
                    help="同时比对整页 HTML（拆代码时用，要求一字不差）")
    a = ap.parse_args()
    if not (a.save or a.check):
        print("用法：--save 存基线 / --check 比对")
        return 2

    srv = ThreadingHTTPServer(
        ("127.0.0.1", 0), __import__("functools").partial(
            S._Handler, directory=str(ROOT / "output")))
    srv.token = ""                                  # type: ignore[attr-defined]
    srv.daemon_threads = True
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    got: dict[str, dict] = {}
    bodies: dict[str, str] = {}
    for p in PAGES:
        html = fetch(port, p)
        bodies[p] = html
        sig, skeleton = signature(html)
        got[p] = {"sig": sig, "nodes": skeleton.count("\n") + 1}
        for want in ANCHORS.get(p, []):
            if want not in html:
                print(f"× {p} 里找不到锚点「{want}」")
                return 1

    if a.save:
        BASELINE.parent.mkdir(parents=True, exist_ok=True)
        BASELINE.write_text(json.dumps(got, ensure_ascii=False, indent=1,
                                       sort_keys=True), encoding="utf-8",
                            newline="\n")
        print(f"√ 已存基线：{BASELINE.relative_to(ROOT)}")
        for p, v in got.items():
            print(f"  {p:<16} {v['sig'][:12]}  {v['nodes']} 个节点")
        if a.full:
            FULL_DIR.mkdir(parents=True, exist_ok=True)
            for p, html in bodies.items():
                (FULL_DIR / (SLUGS[p] + ".html")).write_text(
                    normalize(html), encoding="utf-8", newline="\n")
            print(f"√ 整页基线：{FULL_DIR.relative_to(ROOT)}（{len(bodies)} 页）")
        return 0

    try:
        old = json.loads(BASELINE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print(f"× 没有基线：{BASELINE.relative_to(ROOT)}（先跑 --save）")
        return 2
    bad = 0
    for p in PAGES:
        if p not in old:
            print(f"× {p} 不在基线里（新加的页面要先 --save）")
            bad += 1
            continue
        if old[p]["sig"] != got[p]["sig"]:
            bad += 1
            print(f"× {p} 结构变了：基线 {old[p]['sig'][:12]} → 现在 "
                  f"{got[p]['sig'][:12]}")
    if bad:
        print(f"\n{bad} 页与基线不一致。若这次改动**本来就要**改页面，"
              "确认无误后跑 --save 更新基线。")
        return 1
    print(f"√ 结构与基线一致：{len(PAGES)} 页")
    if a.full:
        return check_full(bodies)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

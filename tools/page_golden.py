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

约定：像「忘记跑 --check」这种事故，selftest 里有一条断言兜底
（`garmin_cn/selftest.py` 检查基线文件与页面里关键 class 的对应关系）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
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

# 只比对这几页：它们是日常主力，也覆盖了四种页面形态（首屏大屏 / 列表 /
# 表单 / 设置）。新增页面时在这里加一行，同时 `--save` 一次。
PAGES = ["/", "/plan", "/history", "/me?legacy=1", "/privacy"]

# `--check` 时额外确认这几句还在：结构没变但文案被换掉时也要有人看一眼。
ANCHORS = {
    "/": ["今天该怎么练", "rc-hero"],
    "/plan": ["今天练什么"],
    "/history": ["历史数据"],
    "/me?legacy=1": ["数据与设置"],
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


def main() -> int:
    ap = argparse.ArgumentParser(description="旧页面结构快照")
    ap.add_argument("--home", default="", help="数据目录（默认仓库里的假库）")
    ap.add_argument("--save", action="store_true", help="存成新基线")
    ap.add_argument("--check", action="store_true", help="与基线比对")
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
                                       sort_keys=True), encoding="utf-8")
        print(f"√ 已存基线：{BASELINE.relative_to(ROOT)}")
        for p, v in got.items():
            print(f"  {p:<16} {v['sig'][:12]}  {v['nodes']} 个节点")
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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

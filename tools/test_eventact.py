# -*- coding: utf-8 -*-
"""赛事写动作的端到端冒烟：起一个真的 Handler，POST 表单，看 303 和落盘。

    python tools/test_eventact.py

覆盖：新建 → 设目标 → 补给 → 改 CP → 行程 → 装备 → 赛中打点 → 删除。
不联网（`trip` 里那条地理编码失败也只是少个坐标）。
"""
from __future__ import annotations

import http.client
import json
import os
import urllib.parse
import sys
import tempfile
import threading
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="rc-event-"))
os.environ["GARMIN_HOME"] = str(TMP)
sys.path.insert(0, str(ROOT))

from garmin_cn import serve as S  # noqa: E402

PORT = 0
ok = fail = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok, fail
    if cond:
        ok += 1
        print(f"  [ok] {name}")
    else:
        fail += 1
        print(f"  [x]  {name}  {extra}")


def post(path: str, form: dict) -> tuple[int, str, str]:
    body = "&".join(f"{k}={v}" for k, v in form.items())
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=20)
    c.request("POST", path, body=body.encode(),
              headers={"Content-Type": "application/x-www-form-urlencoded"})
    r = c.getresponse()
    txt = r.read().decode("utf-8", "ignore")
    # Location 里的中文是百分号编码的，断言前先解开
    loc = urllib.parse.unquote(r.getheader("Location") or "")
    c.close()
    return r.status, loc, txt


def main() -> int:
    global PORT
    srv = ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(S._Handler, directory=str(TMP / "output")))
    srv.daemon_threads = True
    PORT = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    print("1. 新建赛事")
    st, loc, txt = post("/__event/new", {
        "name": "秦岭测试", "date": "2027-03-20", "distance_km": "43",
        "ascent_m": "1800", "start_time": "06:00", "priority": "A",
        "kind": "trail"})
    check("新建 303 回赛事页", st == 303 and "/event" in loc, f"{st} {loc}")
    check("回跳带 slug", "slug=" in loc, loc)
    slug = loc.split("slug=")[1].split("&")[0]
    check("提示是「已建好」", "ok=" in loc and "已建好" in loc, loc.split("?", 1)[-1][:80])

    print("\n2. 目标 / 补给 / CP 表")
    st, loc, _ = post("/__event/target", {"slug": slug, "goal_hh": "7",
                                          "goal_mm": "30", "start_time": "06:00"})
    check("目标 303", st == 303 and "err=" not in loc, f"{st} {loc}")
    st, loc, _ = post("/__event/fuel", {"slug": slug, "carb_g_h": "60",
                                        "fluid_ml_h": "500"})
    check("补给 303 且落在 fuel 锚点", st == 303 and "at=fuel" in loc, loc)
    st, loc, _ = post("/__event/course", {"slug": slug, "km_1": "10",
                                          "cut_1": "11:30"})
    check("CP 表 303", st == 303 and "err=" not in loc, f"{st} {loc}")

    print("\n3. 行程 / 装备")
    st, loc, _ = post("/__event/trip", {"slug": slug, "act": "add",
                                        "kind": "stay", "at": "2027-03-19",
                                        "label": "酒店", "place": "西安市"})
    check("加行程 303", st == 303 and "at=trip" in loc, loc)
    st, loc, _ = post("/__event/trip", {"slug": slug, "act": "book",
                                        "kind": "stay"})
    check("标已订 303", st == 303 and "err=" not in loc, loc)
    st, loc, _ = post("/__event/gear", {"slug": slug, "idx": "0", "done": "1"})
    check("勾装备 303 且报进度", st == 303 and "at=gear" in loc
          and "装备" in loc, loc)

    print("\n4. 赛中打点")
    st, loc, _ = post("/__event/race", {"slug": slug, "act": "start"})
    check("开始 303", st == 303 and "at=race" in loc, loc)
    st, loc, _ = post("/__event/race", {"slug": slug, "act": "pass", "idx": "1"})
    check("到达 303", st == 303, loc)

    print("\n5. 提醒开关（回首页）")
    st, loc, _ = post("/__event/remind", {"slug": slug, "on": "1",
                                          "at": "2027-03-20T05:00", "label": "开局"})
    check("提醒 303 回 /", st == 303 and loc.rstrip("/") == "", f"{st} {loc}")

    print("\n6. 删除")
    st, loc, _ = post("/__event/delete", {"slug": slug})
    check("删除 303", st == 303, loc)
    check("提示已删除", "已删除" in loc, loc)
    check("目录真的没了", not (TMP / "data" / "events" / slug).exists()
          or not list((TMP / "data" / "events" / slug).glob("event.json")),
          str(TMP / "data" / "events" / slug))

    print("\n7. 坏输入")
    st, _, _ = post("/__event/new", {})
    check("空表单不 500", st in (303, 400), f"{st}")
    st, loc, _ = post("/__event/target", {"slug": "nope", "goal_hh": "1"})
    check("不存在的赛事给人话", st in (303, 400), f"{st} {loc}")

    print(f"\n通过 {ok} 项，失败 {fail} 项")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

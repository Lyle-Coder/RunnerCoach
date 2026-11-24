# -*- coding: utf-8 -*-
"""App 内嵌服务的端到端测试：`garmin_cn/serve.py` 的 `/next` 与 `/api/v1/*`。

    python tools/test_native.py

为什么单独一个文件
------------------
`server/test_web.py` 测的是**云端**（`server/app.py`）。App 里那台本地服务是另一
套实现，以前完全没有测试——所以「内嵌 SPA 打不开」这种事只能靠装到手机上发现。
这里用同一个 `_Handler` 起一个临时端口，把「页面能开、接口有数据、旧路由会跳」
这三件事钉住。

只读：`/api/v1/me`、`/api/v1/today`、`/api/v1/sync` 都不写库。写入路径见
`server/test_sync.py`（协议层）与 selftest（本地库）。
"""
from __future__ import annotations

import http.client
import json
import sys
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from garmin_cn import serve as S          # noqa: E402
from garmin_cn import __version__ as VER  # noqa: E402

ok = fail = 0
PORT = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok, fail
    if cond:
        ok += 1
        print(f"  [ok] {name}")
    else:
        fail += 1
        print(f"  [x]  {name}  {extra}")


def req(method: str, path: str):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=30)
    c.request(method, path)
    r = c.getresponse()
    body = r.read()
    hdrs = {k.lower(): v for k, v in r.getheaders()}
    c.close()
    text = body.decode("utf-8", "replace")
    try:
        js = json.loads(text)
    except ValueError:
        js = {}
    return r.status, js, text, hdrs


def post(path: str, payload: dict):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=30)
    c.request("POST", path, body=body,
              headers={"Content-Type": "application/json",
                       "Content-Length": str(len(body))})
    r = c.getresponse()
    text = r.read().decode("utf-8", "replace")
    c.close()
    try:
        js = json.loads(text)
    except ValueError:
        js = {}
    return r.status, js, text


def main() -> int:
    global PORT
    srv = ThreadingHTTPServer(("127.0.0.1", 0),
                              partial(S._Handler, directory=str(ROOT)))
    srv.token = ""
    srv.daemon_threads = True
    PORT = srv.server_address[1]
    import threading

    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"本地服务 127.0.0.1:{PORT}")

    print("\n1. 内嵌 SPA")
    st, _, txt, _ = req("GET", "/next/me")
    check("/next/me 200", st == 200, str(st))
    check("注入的运行时配置指向 /next/me",
          '"me":"/next/me"' in txt, txt[:120])
    check("脚本用的是 /next 前缀（否则资产全 404）",
          "/next/assets/" in txt, txt[:200])

    st, _, txt, _ = req("GET", "/next/nope/deep")
    check("深链接回 index（前端路由自己画）", st == 200 and "/next/assets/" in txt,
          str(st))

    st, _, txt, _ = req("GET", "/next/day/2026-11-22")
    check("二级页深链接能开（刷新/分享链接都靠它）",
          st == 200 and "/next/assets/" in txt, str(st))
    check("二级页也拿到运行时配置（否则底部导航会指错）",
          "RC_NATIVE" in txt, txt[:120])

    st, js, _, _ = req("GET", "/api/v1/me")
    check("我的页状态 200", st == 200 and js.get("ok"), str(js)[:160])
    check("版本号与代码一致", js.get("version") == VER, str(js.get("version")))
    for k in ("coverage", "sources", "body", "ai", "simple", "map", "clips"):
        check(f"有 {k}", k in js, str(js)[:160])
    check("数据源五个都在",
          all(k in (js.get("sources") or {})
              for k in ("garmin", "coros", "keep", "mi", "hw")),
          str(js.get("sources"))[:200])
    check("覆盖范围是数字",
          isinstance((js.get("coverage") or {}).get("days"), int),
          str(js.get("coverage")))

    print("\n2. 旧路由跳新版")
    st, _, _, hdrs = req("GET", "/me")
    check("/me 303 到 /next/me",
          st == 303 and hdrs.get("location") == "/next/me",
          f"{st} {hdrs.get('location')}")
    st, _, txt, _ = req("GET", "/me?legacy=1")
    check("?legacy=1 还能打开旧页面（回退通道）",
          st == 200 and "试用新版界面" in txt, str(st))

    print("\n3. 本地接口")
    st, js, _, _ = req("GET", "/api/v1/today")
    check("今日 200", st == 200 and js.get("ok") is True, str(js)[:160])
    check("今日有恢复度与负荷", "readiness" in js and "load" in js, str(js)[:120])

    st, js, _, _ = req("GET", "/api/v1/sync?cursor=0&window=7")
    check("同步 200 且标明 native",
          st == 200 and js.get("ok") and js.get("native") is True,
          str(js)[:160])
    check("同步给了窗口与计划",
          "window" in js and "plan" in js, str(js)[:160])

    st, js, _, _ = req("GET", "/api/v1/ui")
    check("界面包接口在（没有包时回空样式）",
          st == 200 and js.get("ok") and js.get("css") == "", str(js)[:160])

    st, js, _, _ = req("GET", "/api/v1/groups")
    check("本机没有小组：明确 501（不假装空榜单）",
          st == 501 and js.get("hint") == "/groups", str(js)[:160])

    st, js, _, _ = req("GET", "/api/v1/nope")
    check("未知接口 404", st == 404 and js.get("error") == "not_found", str(st))

    print("\n4. 计划校验（编辑页保存前问一句，不写库）")
    st, js, _ = post("/api/v1/plan/check",
                     {"date": "2026-11-24",
                      "items": [{"name": "慢跑", "km": 3, "kind": "easy"}]})
    check("合法的天 200 且回规整后的 items",
          st == 200 and js.get("ok") is True
          and (js.get("day", {}).get("items") or [{}])[0].get("km") == 3,
          f"{st} {str(js)[:160]}")
    st, js, _ = post("/api/v1/plan/check",
                     {"date": "2026-11-24",
                      "items": [{"name": "太远", "km": 101}]})
    check("超上限 400 并回人话", st == 400 and "上限" in str(js.get("error")),
          f"{st} {str(js)[:160]}")
    st, js, _ = post("/api/v1/plan/check", {"date": "2026-13-01", "items": []})
    check("非法日期 400", st == 400 and js.get("ok") is False, str(js)[:160])
    st, js, _ = post("/api/v1/anything", {})
    check("其它写接口仍是 404", st == 404, str(st))

    print(f"\n通过 {ok} 项，失败 {fail} 项")
    return 0 if not fail else 1


if __name__ == "__main__":
    raise SystemExit(main())

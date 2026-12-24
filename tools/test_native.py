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
import time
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

    print("\n1. 只有一套界面（SPA 已下线）")
    st, _, _, hdrs = req("GET", "/next")
    check("/next 不再存在（302 回首页）",
          st == 302 and hdrs.get("location") == "/",
          f"{st} {hdrs.get('location')}")
    st, _, txt, _ = req("GET", "/me")
    check("/me 直接出旧页（不再 303 到新版）",
          st == 200 and "数据与设置" in txt, str(st))
    st, _, txt, _ = req("GET", "/garmin-api")
    check("佳明官方 API 配置页能打开",
          st == 200 and "个人 API" in txt and "login:garmin" in txt, str(st))
    st, _, txt, _ = req("GET", "/me")
    check("「我的」里佳明那行指向配置页",
          'href="/garmin-api"' in txt, str(st))
    st, _, txt, _ = req("GET", "/posture")
    check("/posture 是服务端渲染那一页",
          st == 200 and "体态评估" in txt, str(st))
    st, _, txt, _ = req("GET", "/event")
    check("/event 回旧版备赛页（不再 303 到新版）",
          st == 200 and "rc-eyebrow" in txt, str(st))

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
    # 2.1.0 起本机也转发组数据（用账号令牌问云端），未登录时说「先登录」，
    # 不再是 501——那条 501 会让 SPA 组页永远打不开。
    # hint 指向网页版「我的」（`/next/account` 早已下线）
    check("本机组列表：未登录时说「先登录」（不再 501）",
          st == 200 and js.get("need_login") is True
          and js.get("hint") == "/app/me", str(js)[:160])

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

    print("\n5. 运动设置（读、校验、不落盘）")
    st, js, _, _ = req("GET", "/api/v1/sports")
    vals = js.get("values") or {}
    check("读到设置 200", st == 200 and js.get("ok") is True, str(js)[:160])
    # 键必须是扁平的：嵌套一层就意味着页面和 save_settings 之间多一个翻译层
    check("键是扁平的（run_max_hr / bike_ftp_w）",
          "run_max_hr" in vals and "bike_ftp_w" in vals, str(list(vals))[:200])
    check("文案与骑行模板一起下发",
          bool(vals.get("note")) and bool(vals.get("workouts")), str(vals)[:160])
    before = dict(vals)
    st, js2, _ = post("/api/v1/sports", {"values": {
        "preferred_sport": "run", "run_max_hr": "150", "run_lthr": "170"}})
    check("阈值心率 ≥ 最大心率被拒（400 + 人话）",
          st == 400 and "小于" in str(js2.get("error")), f"{st} {str(js2)[:160]}")
    st, jsb, _ = post("/api/v1/sports", {"foo": 1})
    check("形状不对时明确报错（不会把配置清空）",
          st == 400 and "没收到" in str(jsb.get("error")), f"{st} {str(jsb)[:120]}")
    st, js3, _, _ = req("GET", "/api/v1/sports")
    check("被拒之后配置没被改动",
          (js3.get("values") or {}) == before, str((js3.get("values") or {}))[:160])

    # 真正写盘放到临时 GARMIN_HOME 里：这是用户自己的 config.json，不能拿测试去改
    print("\n6. 运动设置：临时目录里存一次（子进程，和云端同一条路）")
    import os
    import subprocess
    import tempfile

    tmp = Path(tempfile.mkdtemp(prefix="rc-sports-"))
    env = os.environ.copy()
    env["GARMIN_HOME"] = str(tmp)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + str(ROOT / "server")

    def worker(kind: str, payload: dict) -> dict:
        r = subprocess.run(
            [sys.executable, str(ROOT / "server" / "api_worker.py"), kind,
             json.dumps(payload, ensure_ascii=False)],
            env=env, cwd=str(ROOT / "server"), capture_output=True,
            text=True, timeout=60)
        try:
            return json.loads((r.stdout or "").strip().splitlines()[-1])
        except (ValueError, IndexError):
            return {}

    saved = worker("sports_save", {"values": {
        "preferred_sport": "bike", "bike_max_hr": "182", "bike_lthr": "160",
        "bike_ftp_w": "268", "bike_workout": "intervals",
        "bike_hr_zone_names": "热身,轻松,有氧,阈值,极限"}})
    check("子进程能存（走 save_settings）",
          saved.get("ok") is True and (saved.get("values") or {})
          .get("bike_ftp_w") == 268, str(saved)[:200])
    back = worker("sports_get", {})
    bv = back.get("values") or {}
    check("再读回来是刚存的那份",
          bv.get("preferred_sport") == "bike" and bv.get("bike_workout") == "intervals"
          and bv.get("bike_hr_zone_names") == "热身,轻松,有氧,阈值,极限", str(bv)[:200])
    bad = worker("sports_save", {"values": {"preferred_sport": "swim"}})
    check("非法偏好被拒", bad.get("ok") is False and "跑步" in str(bad.get("error")),
          str(bad)[:160])

    print("\n7. 导出产物（列 / 删 / 挡住路径穿越）")
    # 用临时目录单独起一台服务：列产物这件事必须能放进真实文件里验，
    # 而且绝不能拿用户的 output 做删除测试。
    import tempfile

    tmp = Path(tempfile.mkdtemp(prefix="rc-files-"))
    (tmp / "card-2026-11-24.png").write_bytes(b"x" * 2048)
    (tmp / "act-2026-11-24-123.html").write_text("<html>a</html>", "utf-8")
    (tmp / "_before-1118.png").write_bytes(b"x")      # 内部产物：不列
    (tmp / "notes.txt").write_text("keep", "utf-8")   # json/csv/txt：不列
    srv2 = ThreadingHTTPServer(("127.0.0.1", 0),
                               partial(S._Handler, directory=str(tmp)))
    srv2.token = ""
    srv2.daemon_threads = True
    threading.Thread(target=srv2.serve_forever, daemon=True).start()
    keep = PORT
    PORT = srv2.server_address[1]
    try:
        st, js, _, _ = req("GET", "/api/v1/files")
        names = [x.get("name") for x in (js.get("items") or [])]
        check("列出产物 200", st == 200 and js.get("ok") is True, str(js)[:160])
        check("只列 html/png/mp4（内部 _ 文件与 txt 不列）",
              sorted(names) == ["act-2026-11-24-123.html", "card-2026-11-24.png"],
              str(names))
        one = (js.get("items") or [{}])[0]
        check("标题/大小/时间都算好了",
              bool(one.get("title")) and bool(one.get("size_text"))
              and bool(one.get("at")), str(one)[:160])
        st, js2, _ = post("/api/v1/files/delete",
                          {"names": ["card-2026-11-24.png", "../escape.png",
                                     "_before-1118.png"]})
        check("删掉一个、跳过两个越界/内部的",
              st == 200 and js2.get("removed") == ["card-2026-11-24.png"]
              and len(js2.get("skipped") or []) == 2, str(js2)[:200])
        check("文件真的没了", not (tmp / "card-2026-11-24.png").exists())
        check("越界与内部文件都还在",
              (tmp / "_before-1118.png").exists()
              and (tmp / "notes.txt").exists())
        st, js3, _ = post("/api/v1/files/delete", {"names": []})
        check("空列表被拒", st == 400 and js3.get("ok") is False, str(js3)[:120])
    finally:
        PORT = keep
        srv2.shutdown()

    print("\n8. 隐私说明（正文只有一份）")
    st, js, _, _ = req("GET", "/api/v1/privacy")
    check("隐私正文 200", st == 200 and js.get("ok") is True, str(js)[:160])
    titles = [s.get("title") for s in (js.get("sections") or [])]
    check("五段都在", len(titles) == 5 and "什么时候会联网" in titles, str(titles))
    check("正文带粗体标记与换行",
          any("**" in (s.get("text") or "") for s in js.get("sections") or [])
          and any("\n" in (s.get("text") or "")
                  for s in js.get("sections") or []), str(titles))
    # 旧页与接口必须同源：旧页里也得有同一句话
    from garmin_cn import ui as _UI

    check("旧 /privacy 页用的是同一份正文",
          "GPS 轨迹" in _UI.privacy_page(), "旧页缺关键句")

    print("\n9. 高驰课表导入（只预览 / 不写远端）")
    st, js, _, _ = req("GET", "/api/v1/training")
    check("授权状态 200", st == 200 and js.get("ok") is True, str(js)[:160])
    check("带上了表单限制（today / max_date = +90 天）",
          bool(js.get("today")) and bool(js.get("max_date"))
          and js["max_date"] > js["today"], f"{js.get('today')}~{js.get('max_date')}")
    check("带上了最近导入（没授权就是空表）",
          isinstance(js.get("recent"), list), str(js)[:160])

    # 远期日期由服务端挡住（不联网、不写远端，纯校验），可以稳定断言
    st, js2, _ = post("/api/v1/training/preview",
                      {"source_date": js.get("today"),
                       "sport": "auto", "destination": "calendar",
                       "date": "2030-01-01", "no_intensity": False})
    check("超出 90 天被拒（人话原因）",
          st == 400 and "90 天" in str(js2.get("error")), f"{st} {str(js2)[:160]}")

    st, js3, _ = post("/api/v1/training/preview",
                      {"source_date": js.get("today"), "sport": "auto",
                       "destination": "calendar", "date": js.get("today"),
                       "no_intensity": False})
    data = js3.get("data") or {}
    if js3.get("ok") and data.get("courses"):
        c0 = data["courses"][0]
        check("预览给了课名与步骤",
              bool(c0.get("name")) and isinstance(c0.get("steps"), list)
              and bool(c0["steps"]), str(c0)[:200])
        check("步骤文案在服务端算好（带 · 与单位）",
              "·" in str(c0["steps"][0].get("label")),
              str(c0["steps"][0])[:120])
    else:
        # 这台机器今天没有可导入的训练也是合法结果，但不能是「没原因的失败」
        check("没有本地训练时给出人话原因", bool(js3.get("error")),
              str(js3)[:200])

    st, js4, _ = post("/api/v1/training/submit", {"preview_id": "nope"})
    check("拿过期编号提交不会崩（结果里说明）",
          st == 200 and (js4.get("data") or {}).get("ok") is False
          and bool((js4.get("data") or {}).get("error")), str(js4)[:200])
    st, js5, _ = post("/api/v1/training/nonsense", {})
    check("不支持的训练操作 400", st == 400 and "不支持" in str(js5.get("error")),
          str(js5)[:160])

    print("\n10. 教练页（本地秒回的部分）")
    st, js, _, _ = req("GET", "/api/v1/ai")
    check("教练页状态 200", st == 200 and js.get("ok") is True, str(js)[:160])
    check("带了开关、模型名与快捷食物",
          isinstance(js.get("enabled"), bool) and "model" in js
          and len(js.get("quick") or []) >= 4, str(js)[:200])
    check("快捷食物是「名字 + 热量」",
          all({"name", "kcal"} <= set(q) for q in js.get("quick") or []),
          str((js.get("quick") or [{}])[0])[:120])
    check("带上了今日饮食合计", "meal" in js and "kcal" in (js.get("meal") or {}),
          str(js.get("meal"))[:160])

    # 这条接口绝不能被模型拖慢：它只读本地
    t0 = time.time()
    req("GET", "/api/v1/ai")
    check("首屏接口是本地速度（<1.5s）", time.time() - t0 < 1.5,
          f"{time.time() - t0:.2f}s")

    st, jb, _ = post("/api/v1/ai/meal", {"name": "米饭", "kcal": "0"})
    check("热量为 0 被拒（人话）", st == 400 and "热量" in str(jb.get("error")),
          f"{st} {str(jb)[:160]}")
    st, jb2, _ = post("/api/v1/ai/meal", {"name": "", "kcal": "200"})
    check("没写名字被拒", st == 400 and "吃了什么" in str(jb2.get("error")),
          str(jb2)[:120])
    st, jb3, _ = post("/api/v1/ai/nonsense", {})
    check("不支持的 AI 操作 400", st == 400 and "不支持" in str(jb3.get("error")),
          str(jb3)[:120])

    # 真正写饮食放临时 GARMIN_HOME：这是用户自己的 meals.json，测试不能碰
    print("\n11. 教练页：手记一条（临时目录，不调模型）")
    tmp2 = Path(tempfile.mkdtemp(prefix="rc-ai-"))
    env2 = os.environ.copy()
    env2["GARMIN_HOME"] = str(tmp2)
    env2["PYTHONPATH"] = str(ROOT)
    code = (
        "import json,sys;"
        "from garmin_cn import native as N;"
        "a=N.ai_meal_add({'name':'两个鸡蛋','kcal':156,'protein_g':12.6});"
        "b=N.ai_meal_add({'name':'x','kcal':0});"
        "c=N.ai_meal_add({'items':[{'name':'米饭','kcal':230},"
        "{'name':'鸡蛋','kcal':78},{'name':'','kcal':50}]});"
        "print(json.dumps({'a':a,'b':b,'c':c},ensure_ascii=False))"
    )
    r = subprocess.run([sys.executable, "-c", code], env=env2, cwd=str(ROOT),
                       capture_output=True, text=True, timeout=60)
    try:
        got = json.loads((r.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        got = {}
    a = got.get("a") or {}
    check("记一条不调模型也能落盘（立即回合计）",
          a.get("ok") is True and (a.get("meal") or {}).get("kcal") == 156,
          str(a)[:200])
    check("合计里带上刚记的那条",
          any(x.get("name") == "两个鸡蛋"
              for x in (a.get("meal") or {}).get("items") or []),
          str(a.get("meal"))[:200])
    check("坏数据被拒且不写盘", (got.get("b") or {}).get("ok") is False,
          str(got.get("b"))[:120])
    # 「先选定、后记录」是一次写多条：非法的那条跳过，合法的照记
    c = got.get("c") or {}
    check("批量记：一次落盘两条，空条目被跳过",
          c.get("ok") is True and c.get("count") == 2
          and (c.get("meal") or {}).get("kcal") == 156 + 230 + 78,
          str(c)[:200])

    print("\n12. 教练对话（历史在服务端）")
    st, js, _, _ = req("GET", "/api/v1/ai/chat?offset=0&limit=5")
    check("对话历史 200", st == 200 and js.get("ok") is True, str(js)[:160])
    check("每条消息有 role 与 content",
          all({"role", "content"} <= set(m) for m in (js.get("messages") or [])),
          str((js.get("messages") or [{}])[0])[:120])
    check("带分页字段与总数",
          isinstance(js.get("total"), int) and "has_more" in js
          and isinstance(js.get("offset"), int), str(js)[:160])
    check("空对话时有引导问题（服务端下发）",
          isinstance(js.get("hints"), list), str(js.get("hints"))[:120])
    st, jc, _, _ = req("GET", "/api/v1/ai/chat?offset=0&limit=9999")
    check("limit 被服务端夹住", st == 200
          and len(jc.get("messages") or []) <= 500, str(st))
    st, jd, _ = post("/api/v1/ai/chat", {"text": "   "})
    check("空问题被拒（不发模型）", st == 400 and "没有要问" in str(jd.get("error")),
          f"{st} {str(jd)[:120]}")
    st, je, _ = post("/api/v1/ai/chat", {"text": "x" * 2001})
    check("超长问题被拒", st == 400 and "2000" in str(je.get("error")),
          str(je)[:120])

    print("\n13. 体重页（本地序列，不调模型）")
    t0 = time.time()
    st, js, _, _ = req("GET", "/api/v1/ai/weight?days=60")
    dt_ms = time.time() - t0
    check("体重序列 200", st == 200 and js.get("ok") is True, str(js)[:160])
    check("是本地速度（<1.5s）", dt_ms < 1.5, f"{dt_ms:.2f}s")
    if js.get("ok"):
        pts = js.get("points") or []
        check("有折线点且按日期升序",
              len(pts) >= 2 and pts[0]["date"] <= pts[-1]["date"],
              f"{len(pts)} 点")
        check("带最新值、变化与「几天没称」",
              "latest" in js and "delta_per_week" in js
              and isinstance(js.get("stale_days"), int), str(js)[:200])
        check("不把中间结果漏出去（_res/_nutrition）",
              not any(k.startswith("_") for k in js), str(list(js))[:160])
        check("带吃法目标", "target" in js, str(js.get("target"))[:120])
    else:
        check("没有记录时给的是人话", bool(js.get("error")), str(js)[:160])

    print("\n14. 体态评估（动作表 / 判读入口 / 判读的文本兜底）")
    st, js, _, _ = req("GET", "/api/v1/posture")
    moves = js.get("moves") or []
    groups = js.get("groups") or []
    check("体态页 200", st == 200 and js.get("ok") is True, str(js)[:160])
    check("动作 ≥ 10 个且都分了组",
          len(moves) >= 10 and all(m.get("group") for m in moves), str(len(moves)))
    check("分组 ≥ 4 且都有中文名",
          len(groups) >= 4 and all(g.get("label") for g in groups),
          str(groups)[:120])
    # 每个观察点都要有三档判据：这是「识别忽轻忽重」的直接对策
    bad_lv = [c.get("id") for m in moves for c in (m.get("checks") or [])
              if set((c.get("levels") or {})) != {"ok", "mild", "clear"}]
    check("每个观察点都有 ok/mild/clear 三档判据", not bad_lv, str(bad_lv)[:160])
    check("动作卡片带一句话要点（不是三段说明）",
          all(m.get("brief") and len(m["brief"]) <= 40 for m in moves),
          str([m.get("brief") for m in moves][:2]))
    check("返回已评 / 方案 / 趋势 / 历史",
          all(k in js for k in ("current", "plan", "trend", "history")),
          str(list(js))[:160])

    t0 = time.time()
    req("GET", "/api/v1/posture")
    check("首屏是本地速度（<1.5s）", time.time() - t0 < 1.5, f"{time.time() - t0:.2f}s")

    st, jb, _ = post("/api/v1/posture/assess", {"move": "nope", "image": ""})
    check("未知动作 400", st == 400 and "未知动作" in str(jb.get("error")),
          f"{st} {str(jb)[:120]}")
    st, jb2, _ = post("/api/v1/posture/assess", {"move": "plank", "image": ""})
    check("没照片 400", st == 400 and "没收到照片" in str(jb2.get("error")),
          str(jb2)[:120])
    st, jb3, _ = post("/api/v1/posture/assess",
                      {"move": "plank", "image": "这不是 base64"})
    check("坏 base64 被拒（不会拿它去调模型）",
          st == 400 and "base64" in str(jb3.get("error")), str(jb3)[:120])
    st, jb4, _ = post("/api/v1/posture/nonsense", {})
    check("未知操作 400", st == 400 and "不支持" in str(jb4.get("error")),
          str(jb4)[:120])

    # 纯函数：文本兜底与状态折算（这次「老是没结果」的核心对策）
    from garmin_cn import posture as _P

    raw = _P._parse_lines("我的判断：\nknee_valgus: clear 膝盖越过内侧\n"
                          "heel_lift = mild\n其他看不出", "ohs_front")
    norm = _P.normalize(raw or {}, "ohs_front")
    check("文本兜底能抠出观察点",
          norm["checks"]["knee_valgus"]["state"] == "clear"
          and norm["checks"]["heel_lift"]["state"] == "mild",
          str(norm["checks"])[:160])
    check("抠不出来时不冒充结果", _P._parse_lines("照片太黑了", "ohs_front") is None)
    cnlab = _P._parse_lines("膝内扣：明显，足弓塌陷轻度", "ohs_front")
    check("中文标签也能抠（模型常这么答）",
          (cnlab or {}).get("checks", {}).get("knee_valgus", {}).get("state") == "明显",
          str(cnlab)[:160])
    check("coverage 只数真判出来的",
          norm["coverage"] == "2/4", norm["coverage"])
    cn = _P.normalize({"checks": {"knee_valgus": {"state": "明显"}}}, "ohs_front")
    check("中文状态被折算成 clear", cn["checks"]["knee_valgus"]["state"] == "clear",
          str(cn["checks"])[:120])
    junk = _P.normalize({"checks": {"fake_one": {"state": "ok"}}}, "ohs_front")
    check("模型编出来的观察点被丢掉并记账",
          junk["extra_ignored"] == ["fake_one"], str(junk["extra_ignored"]))

    print("\n15. 体态记录：清空只删本机文件（临时目录）")
    tmp3 = Path(tempfile.mkdtemp(prefix="rc-posture-"))
    env3 = os.environ.copy()
    env3["GARMIN_HOME"] = str(tmp3)
    env3["PYTHONPATH"] = str(ROOT)
    code3 = (
        "import json;"
        "from garmin_cn import posturestore as PS, native as N;"
        "PS.save_result('plank', {'move':'plank','name':'平板支撑 · 侧面',"
        "'checks':{'hip_sag':{'state':'mild','evidence':'髋略沉'}},"
        "'shot_quality':'good','coverage':'1/3'});"
        "a=N.posture_home();"
        "b=N.posture_clear();"
        "c=PS.current();"
        "print(json.dumps({'n':len(a['current']),'brief':a['current'][0]['brief'],"
        "'b':b,'after':len(c)},ensure_ascii=False))"
    )
    r = subprocess.run([sys.executable, "-c", code3], env=env3, cwd=str(ROOT),
                       capture_output=True, text=True, timeout=60)
    try:
        got = json.loads((r.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        got = {}
    check("存一条之后首页能读到（带结论文案）",
          got.get("n") == 1 and (got.get("brief") or {}).get("text"),
          str(got)[:200])
    check("清空后记录真的没了",
          (got.get("b") or {}).get("ok") is True and got.get("after") == 0,
          str(got)[:160])

    print("\n16. 账号（只读状态 + 参数校验；不改本机令牌）")
    st, js, _, _ = req("GET", "/api/v1/account")
    check("账号状态 200", st == 200 and js.get("ok") is True, str(js)[:160])
    check("带登录态 / 昵称 / 服务器地址",
          all(k in js for k in ("logged_in", "nickname", "configured", "label")),
          str(list(js))[:160])
    check("不把令牌本身交出去（只有 hint）",
          "token" not in js and "account_token" not in js, str(list(js))[:160])

    st, jb, _ = post("/api/v1/account/send", {"account": ""})
    check("空账号发码被拒（说人话）",
          st == 400 and "手机号或邮箱" in str(jb.get("error")), str(jb)[:120])
    st, jb2, _ = post("/api/v1/account/delete", {})
    check("注销没确认被拒", st == 400 and "确认" in str(jb2.get("error")),
          str(jb2)[:120])
    st, jb3, _ = post("/api/v1/account/nope", {})
    check("未知账号操作 400", st == 400 and "不支持" in str(jb3.get("error")),
          str(jb3)[:120])

    print("\n17. 账号：退出登录只清本机令牌（临时目录）")
    tmp4 = Path(tempfile.mkdtemp(prefix="rc-account-"))
    env4 = os.environ.copy()
    env4["GARMIN_HOME"] = str(tmp4)
    env4["PYTHONPATH"] = str(ROOT)
    code4 = (
        "import json;"
        "from garmin_cn import account as AC, native as N;"
        "AC._save(account_token='tok-1234567890', account_label='a@b.c');"
        "a=N.account_home();"
        "b=N.account_action('logout', {});"
        "c=N.account_home();"
        "print(json.dumps({'before':a['logged_in'],'label':a['label'],"
        "'act':b,'after':c['logged_in'],'label2':c['label']},ensure_ascii=False))"
    )
    r = subprocess.run([sys.executable, "-c", code4], env=env4, cwd=str(ROOT),
                       capture_output=True, text=True, timeout=60)
    try:
        got = json.loads((r.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        got = {}
    check("登录态与账号显示从本机配置读出来",
          got.get("before") is True and got.get("label") == "a@b.c", str(got)[:200])
    check("退出后登录态与账号名一起清掉",
          (got.get("act") or {}).get("ok") is True
          and got.get("after") is False and got.get("label2") == "", str(got)[:200])

    print("\n18. 备赛（列表 / 概览 / 余量 / 补给）")
    st, js, _, _ = req("GET", "/api/v1/event")
    check("备赛页 200", st == 200 and js.get("ok") is True, str(js)[:160])
    check("带 today 与赛事列表", "today" in js and isinstance(js.get("events"), list),
          str(list(js))[:160])
    if js.get("event"):
        ev = js["event"]
        check("概览字段齐（日期/起跑/目标/CP 数）",
              all(k in ev for k in ("date", "start_time", "goal_text", "cps",
                                    "cutoffs", "has_course")), str(list(ev))[:200])
        check("余量行有等级与文案",
              all({"level", "margin_text", "km"} <= set(r) for r in (js.get("rows") or [])),
              str((js.get("rows") or [{}])[0])[:200])
        check("补给带合计与参数（页面不自己算）",
              isinstance((js.get("fuel") or {}).get("totals"), dict)
              and "carb_g_h" in ((js.get("fuel") or {}).get("cfg") or {}),
              str((js.get("fuel") or {})).__len__())

    st, jb, _ = post("/api/v1/event/goal", {"slug": "__nope__", "goal_h": 5})
    check("未知赛事的改目标被拒（不 500）",
          st == 400 and "没有这个赛事" in str(jb.get("error")), str(jb)[:120])
    st, jb2, _ = post("/api/v1/event/goal", {"slug": "__nope__", "goal_h": "abc"})
    check("目标不是数字时说清怎么填",
          st == 400 and "小时数" in str(jb2.get("error")), str(jb2)[:120])
    st, jb3, _ = post("/api/v1/event/nope", {})
    check("未知赛事操作 400", st == 400 and "不支持" in str(jb3.get("error")),
          str(jb3)[:120])
    st, jb4, _ = post("/api/v1/event/gear", {"slug": "__nope__", "idx": 0})
    check("未知赛事勾装备被拒（不 500）",
          st == 400 and "没有这个赛事" in str(jb4.get("error")), str(jb4)[:120])
    st, jb5, _ = post("/api/v1/event/booking",
                      {"slug": "__nope__", "kind": "flight"})
    check("未知赛事标预订被拒（不 500）",
          st == 400 and "没有这个赛事" in str(jb5.get("error")), str(jb5)[:120])
    check("未知赛事操作 400", st == 400 and "不支持" in str(jb3.get("error")),
          str(jb3)[:120])

    print("\n19. 备赛：临时赛事里算余量 / 改目标（临时目录）")
    tmp5 = Path(tempfile.mkdtemp(prefix="rc-event-"))
    evdir = tmp5 / "data" / "events" / "demo-42k"
    evdir.mkdir(parents=True)
    (evdir / "event.json").write_text(json.dumps({
        # 日期用「今天 + 40 天」：写死某个日期时，过了比赛日 bookings() 会
        # 按「赛后不再催预订」返回空，用例就随日历变红（2026-12-25 踩过）。
        "name": "测试 42K", "short": "测试 42K",
        "date": (__import__("datetime").date.today()
                 + __import__("datetime").timedelta(days=40)).isoformat(),
        "start_time": "06:00", "distance_km": 42.0, "ascent_m": 800,
        "goal_s": 4 * 3600, "status": "confirmed"}, ensure_ascii=False),
        encoding="utf-8")
    # 第二行故意写坏的关门（"12:xx"）：容忍成「没有关门」，不能让整页打不开
    (evdir / "course.json").write_text(json.dumps({"segments": [
        {"idx": 1, "name": "CP1", "km": 10.5, "dplus": 120, "cutoff": "08:30"},
        {"idx": 2, "name": "CP2", "km": 21.1, "dplus": 300, "cutoff": "12:xx"},
        {"idx": 3, "name": "终点", "km": 42.195, "dplus": 380, "finish": True,
         "cutoff": "16:00"}]}, ensure_ascii=False), encoding="utf-8")
    env5 = os.environ.copy()
    env5["GARMIN_HOME"] = str(tmp5)
    env5["PYTHONPATH"] = str(ROOT)
    code5 = (
        "import json;"
        "from garmin_cn import native as N;"
        "a=N.event_home('demo-42k');"
        "b=N.event_action('goal', {'slug':'demo-42k','goal_h':99});"
        "c=N.event_action('goal', {'slug':'demo-42k','goal_h':3.5});"
        "d=N.event_home('demo-42k');"
        "e=N.event_action('status', {'slug':'demo-42k','status':'done'});"
        "f=N.event_action('gear', {'slug':'demo-42k','idx':0,'done':True});"
        "g=N.event_home('demo-42k');"
        "h=N.event_action('gear', {'slug':'demo-42k','idx':999,'done':True});"
        "i=N.event_action('booking', {'slug':'demo-42k','kind':'flight','done':True});"
        "k=N.event_home('demo-42k');"
        "print(json.dumps({'n':len(a['events']),'cps':a['event']['cps'],"
        "'cut':a['event']['cutoffs'],'rows':[(r['name'],r['level'],r['margin_text'])"
        " for r in a['rows']],'hours':a['fuel']['totals'].get('hours'),"
        "'bad':b,'goal':c,'after':d['event']['goal_text'],'st':e,"
        "'gear':f,'gearn':g['gear']['done'],'gearbad':h,"
        "'book':i,'booked':[x['booked'] for x in k['bookings'] if x['kind']=='flight']"
        "},ensure_ascii=False))"
    )
    r = subprocess.run([sys.executable, "-c", code5], env=env5, cwd=str(ROOT),
                       capture_output=True, text=True, timeout=60)
    try:
        got = json.loads((r.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        got = {}
    check("临时赛事被列出来", got.get("n") == 1, str(got)[:160])
    check("有 CP 表 → CP 数与任关门数分开算",
          got.get("cps") == 3 and got.get("cut") == 2, str(got.get("cut"))[:80])
    rows = got.get("rows") or []
    check("坏格式的那一行降级成「没有关门」，其余照算",
          len(rows) == 3 and rows[1][2] == "—" and rows[0][2] != "—",
          str(rows)[:200])
    check("余量给出正数（目标比关门早）",
          all(r[1] in ("ok", "warn") for r in rows if r[2] != "—"),
          str(rows)[:160])
    check("补给按目标成绩算出来了", (got.get("hours") or 0) > 0,
          str(got.get("hours")))
    check("离谱目标被拒（不是静默写入）",
          (got.get("bad") or {}).get("ok") is False
          and "之间" in str((got.get("bad") or {}).get("error")),
          str(got.get("bad"))[:160])
    check("正常目标改成功并落盘",
          (got.get("goal") or {}).get("ok") is True
          and got.get("after") == "3:30:00", str(got.get("after")))
    check("勾装备成功且合计跟着变",
          (got.get("gear") or {}).get("ok") is True and (got.get("gearn") or 0) >= 1,
          str(got.get("gear"))[:120])
    check("勾不存在的第几项被拒",
          (got.get("gearbad") or {}).get("ok") is False
          and "没有这一项" in str((got.get("gearbad") or {}).get("error")),
          str(got.get("gearbad"))[:120])
    check("标「已订」之后那一类变成已订",
          (got.get("book") or {}).get("ok") is True
          and got.get("booked") == [True], str(got.get("booked")))
    check("赛事状态能改（已完赛）",
          (got.get("st") or {}).get("data", {}).get("status_cn") == "已完赛",
          str(got.get("st"))[:120])

    print("\n20. 备赛：资料增删与附件上传（临时目录）")
    # 先塞一条坏条目：docs.json 里没有 title 的那条会被 docs() 跳过，
    # 于是「列表第几个」和「磁盘第几个」就对不上——这正是要验的
    (evdir / "docs.json").write_text(json.dumps(
        {"items": [{"kind": "rule"}]}, ensure_ascii=False), encoding="utf-8")
    code6 = (
        "import base64, json;"
        "from garmin_cn import native as N;"
        "a=N.event_action('doc', {'slug':'demo-42k','act':'add','kind':'rule',"
        "'title':'关门与罚则','body':'CP1 2h','url':''});"
        "b=N.event_action('doc', {'slug':'demo-42k','act':'add','kind':'logistics',"
        "'title':'领物','body':'','url':'https://example.com'});"
        "c=N.event_action('doc', {'slug':'demo-42k','act':'edit','idx':1,"
        "'title':'关门（改）','body':'改过','url':''});"
        "e=N.event_action('attach', {'slug':'demo-42k','name':'规程.txt',"
        "'data':base64.b64encode(b'hello').decode()});"
        "f=N.event_action('attach', {'slug':'demo-42k','name':'bad.exe','data':'aGk='});"
        "g=N.event_action('event_dummy', {});"
        "print(json.dumps({'a':a['data']['items'],'b':b['data']['items'],"
        "'c':c['data']['items'],'e':e,'f':f,'g':g},ensure_ascii=False))"
    )
    r = subprocess.run([sys.executable, "-c", code6], env=env5, cwd=str(ROOT),
                       capture_output=True, text=True, timeout=60)
    try:
        got6 = json.loads((r.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        got6 = {}
    ai = got6.get("a") or []
    bi = got6.get("b") or []
    ci = got6.get("c") or []
    check("加资料成功，且下标跳过了坏条目（idx=1 不是 0）",
          len(ai) == 1 and ai[0].get("idx") == 1 and ai[0].get("title") == "关门与罚则",
          str(ai)[:200])
    check("第二条按顺序拿到 idx=2",
          len(bi) == 2 and bi[1].get("idx") == 2, str([x.get("idx") for x in bi]))
    check("按 idx 改的是那一条（不是列表第几个）",
          len(ci) == 2 and ci[0].get("title") == "关门（改）",
          str([x.get("title") for x in ci]))
    e = got6.get("e") or {}
    check("附件按 base64 存进来（带大小）",
          e.get("ok") is True
          and (e.get("data", {}).get("file") or {}).get("name") == "规程.txt"
          and (e.get("data", {}).get("file") or {}).get("size_text") == "5 B",
          str(e)[:200])
    check("不支持的类型被拒（.exe 不进目录）",
          (got6.get("f") or {}).get("ok") is False
          and "不支持" in str((got6.get("f") or {}).get("error")),
          str(got6.get("f"))[:120])

    print("\n21. 备赛：赛道轨迹（GPX 导入 / 换一条 / 清空，临时目录）")
    # 一条 1 km 的折线：20 个点，每点约 50 m，跨 0.01 度纬度
    gpx_pts = "".join(
        '<trkpt lat="%.5f" lon="103.90000"><ele>%d</ele></trkpt>'
        % (31.20000 + i * 0.00048, 900 + i * 5) for i in range(20))
    gpx_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1">'
        '<trk><trkseg>' + gpx_pts + '</trkseg></trk></gpx>')
    import base64 as _b64

    code7 = (
        "import base64, json;"
        "from garmin_cn import native as N, event as E, eventui as U;"
        "a=N.track_home('demo-42k');"
        "b=N.event_action('gpx', {'slug':'demo-42k','name':'官方.gpx',"
        "'data':base64.b64encode(b'''%s''').decode()});"
        "c=N.track_home('demo-42k');"
        # 旧页的俯视图和接口共用同一套几何：这里顺带钉住它没被改坏
        "m=U._course_map('demo-42k', E._read('demo-42k','track_stats.json'));"
        "d=N.event_action('gpx', {'slug':'demo-42k','name':'坏.gpx',"
        "'data':base64.b64encode(b'hello').decode()});"
        "e=N.event_action('gpx', {'slug':'demo-42k','name':'空.gpx','data':''});"
        "f=N.event_action('gpx_del', {'slug':'demo-42k'});"
        "g=N.track_home('demo-42k');"
        "h=N.event_action('gpx_del', {'slug':'demo-42k'});"
        "print(json.dumps({'a':a,'b':b,'c':{k:v for k,v in c.items() if k!='profile'},"
        "'d':d,'e':e,'f':f,'g':g,'h':h,'prof':len(c.get('profile') or []),"
        "'oldsvg':'<svg' in m,"
        "'pin0':(c.get('map') or {}).get('pins') and (c['map']['pins'] or [{}])[0]},"
        "ensure_ascii=False))" % gpx_xml.replace("'", "\\'")
    )
    r = subprocess.run([sys.executable, "-c", code7], env=env5, cwd=str(ROOT),
                       capture_output=True, text=True, timeout=90)
    try:
        got7 = json.loads((r.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        got7 = {}
    a, b, c = got7.get("a") or {}, got7.get("b") or {}, got7.get("c") or {}
    check("没导入时先说没有（不报错）",
          a.get("has") is False and a.get("ok") is True, str(a)[:120])
    check("导入 GPX 成功并算出里程",
          b.get("ok") is True and 0.5 < float((b.get("data") or {}).get("km") or 0) < 1.5,
          str((b.get("data") or {}).get("km")))
    check("轨迹载荷带俯视图折线与坡度刻度",
          c.get("has") is True
          and str((c.get("map") or {}).get("path") or "").startswith("M ")
          and c.get("tick_km") in (5, 10, 20), str(c.get("tick_km")))
    check("剖面点数随里程密度给出", (got7.get("prof") or 0) >= 2,
          str(got7.get("prof")))
    check("起终点标在图上", len((c.get("map") or {}).get("pins") or []) >= 2,
          str(((c.get("map") or {}).get("pins") or [])[:1]))
    check("旧页俯视图还能画出来（同一套几何没被改坏）",
          got7.get("oldsvg") is True, str(got7.get("oldsvg")))
    pin0 = got7.get("pin0") or {}
    check("起点带导航动作（App 里直接拉起高德）",
          str(pin0.get("nav_act") or "").startswith("amapNav:"),
          str(pin0.get("nav_act"))[:80])
    # 点在图上仍用 WGS（要跟轨迹对齐），但导航链接里必须是 GCJ
    nav7 = str(pin0.get("nav_url") or "")
    try:
        nav_lon = float(nav7.split("to=")[1].split(",")[0])
    except (IndexError, ValueError):
        nav_lon = 0.0
    check("导航链接里的坐标转成了 GCJ（直接塞 WGS 会偏 400 m）",
          nav7.startswith("https://uri.amap.com/navigation?")
          and abs(nav_lon - 103.9) > 0.0005,
          "%s / %s" % (nav_lon, nav7[:60]))
    check("文件里没有 <gpx> 就拒（说清原因）",
          (got7.get("d") or {}).get("ok") is False
          and "GPX" in str((got7.get("d") or {}).get("error")),
          str(got7.get("d"))[:120])
    check("空文件被拒", (got7.get("e") or {}).get("ok") is False,
          str(got7.get("e"))[:120])
    check("清空轨迹成功", (got7.get("f") or {}).get("ok") is True,
          str(got7.get("f"))[:120])
    check("清空后回到未导入（GPX 和统计一起删）",
          (got7.get("g") or {}).get("has") is False, str(got7.get("g"))[:120])
    check("重复清空说「还没有导入轨迹」",
          (got7.get("h") or {}).get("ok") is False
          and "没有导入" in str((got7.get("h") or {}).get("error")),
          str(got7.get("h"))[:120])

    st, jt, _, _ = req("GET", "/api/v1/event/track")
    check("轨迹接口 200 且带 has", st == 200 and jt.get("ok") is True
          and "has" in jt, str(jt)[:160])
    st, jt2, _ = post("/api/v1/event/gpx",
                      {"slug": "", "name": "x.gpx", "data": _b64.b64encode(b"hi").decode()})
    check("接口层也挡不是 GPX 的文件",
          st == 400 and "GPX" in str(jt2.get("error")), str(jt2)[:120])

    print("\n22. 备赛：检查点表编辑（改里程/关门、加点、删点、粘贴导入）")
    code8 = (
        "import json;"
        "from garmin_cn import native as N, event as E;"
        "a=N.event_home('demo-42k');"
        # 1) 改一格：CP1 10.5 → 11.2，关门清空
        "b=N.event_action('cp', {'slug':'demo-42k','act':'save','rows':["
        "{'idx':1,'km':11.2,'cutoff':''}]});"
        "c=N.event_home('demo-42k');"
        # 2) 改成倒序：必须拒绝，且一个字节都不写
        "d=N.event_action('cp', {'slug':'demo-42k','act':'save','rows':["
        "{'idx':2,'km':5.0,'cutoff':'11:00'}]});"
        "e=N.event_home('demo-42k');"
        # 3) 加一个点（15.5 km）→ 编号按里程重排
        "f=N.event_action('cp', {'slug':'demo-42k','act':'add',"
        "'name':'水源','km':15.5,'cutoff':'09:10'});"
        "g=N.event_home('demo-42k');"
        "h=N.event_action('cp', {'slug':'demo-42k','act':'add',"
        "'name':'越界','km':99});"
        # 4) 删掉刚加的那个（现在它是 CP2）
        "i=N.event_action('cp', {'slug':'demo-42k','act':'del','idx':2});"
        "j=N.event_home('demo-42k');"
        "k=N.event_action('cp', {'slug':'demo-42k','act':'del','idx':3});"
        # 5) 起跑之后不许增删
        "E.set_race('demo-42k','start');"
        "l=N.event_action('cp', {'slug':'demo-42k','act':'add',"
        "'name':'赛后','km':18});"
        "m=N.event_action('cp', {'slug':'demo-42k','act':'save','rows':["
        "{'idx':1,'km':12.0,'cutoff':'08:40'}]});"
        "E.set_race('demo-42k','reset');"
        # 6) 粘贴规程文字（整表替换，走 ingest 校验）
        "n=N.event_action('cp', {'slug':'demo-42k','act':'text','text':"
        "'CP1 仙山雅宿 10.9km 关门 08:05\\nCP2 冰川瀑布 22.3km 关门 10:10\\n"
        "CP3 终点 42.2km 关门 16:00\\n总里程 42.2km'});"
        "o=N.event_home('demo-42k');"
        "p=N.event_action('cp', {'slug':'demo-42k','act':'text','text':'今天天气不错'});"
        "print(json.dumps({"
        "'course':a['course'],'save':b,'rows1':[(r['idx'],r['km'],r['cutoff_in'])"
        " for r in c['rows']],"
        "'bad':d,'rows2':[(r['idx'],r['km']) for r in e['rows']],"
        "'add':f,'rows3':[(r['idx'],r['name'],r['km'],r['cutoff_in']) for r in g['rows']],"
        "'addbad':h,'del':i,'rows4':[(r['idx'],r['name']) for r in j['rows']],"
        "'delfin':k,'locked':l,'race_save':m,"
        "'text':n,'rows5':[(r['idx'],r['name'],r['km']) for r in o['rows']],"
        "'textbad':p},ensure_ascii=False))"
    )
    r = subprocess.run([sys.executable, "-c", code8], env=env5, cwd=str(ROOT),
                       capture_output=True, text=True, timeout=90)
    try:
        got8 = json.loads((r.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        got8 = {}
    co = got8.get("course") or {}
    check("检查点表带来源与可编辑标记",
          bool((co.get("provenance") or {}).get("source"))
          and "can_edit_structure" in co and co.get("points") == 3,
          str(co)[:220])
    check("校验问题原话交给页面（坏关门被标出来）",
          any("12:xx" in (i.get("msg") or "") for i in (co.get("issues") or [])),
          str(co.get("issues"))[:200])
    check("改里程成功，余量跟着重算",
          (got8.get("save") or {}).get("ok") is True
          and [x[1:] for x in got8.get("rows1") or []][0] == [11.2, ""],
          str(got8.get("rows1"))[:160])
    check("倒序的里程被拒（不是静默写进去）",
          (got8.get("bad") or {}).get("ok") is False
          and "没有比前一个点大" in str((got8.get("bad") or {}).get("error")),
          str(got8.get("bad"))[:160])
    check("被拒之后磁盘上还是原值",
          [x[1] for x in got8.get("rows2") or []][1] == 21.1,
          str(got8.get("rows2"))[:160])
    rows3 = got8.get("rows3") or []
    check("加一个点后按里程重排编号",
          len(rows3) == 4 and rows3[1][1] == "水源" and rows3[2][1] == "CP2",
          str(rows3)[:200])
    check("新点的关门生效",
          rows3[1][2] == 15.5 and rows3[1][3] == "09:10", str(rows3[:2])[:160])
    check("超出身位里程的点被拒",
          (got8.get("addbad") or {}).get("ok") is False
          and "超出赛道范围" in str((got8.get("addbad") or {}).get("error")),
          str(got8.get("addbad"))[:120])
    check("删点成功", (got8.get("del") or {}).get("ok") is True,
          str(got8.get("del"))[:120])
    check("删完编号接上（CP2 就是原来的 CP3）",
          [x[1] for x in (got8.get("rows4") or [])]
          == ["CP1", "CP2", "终点"], str(got8.get("rows4"))[:160])
    check("终点不能删",
          (got8.get("delfin") or {}).get("ok") is False
          and "终点不能删" in str((got8.get("delfin") or {}).get("error")),
          str(got8.get("delfin"))[:120])
    check("起跑之后不许增删（编号会挪）",
          (got8.get("locked") or {}).get("ok") is False
          and "已经开始" in str((got8.get("locked") or {}).get("error")),
          str(got8.get("locked"))[:160])
    check("起跑之后仍能改里程与关门（不挪编号）",
          (got8.get("race_save") or {}).get("ok") is True,
          str(got8.get("race_save"))[:120])
    check("粘贴规程文字导入三个点",
          (got8.get("text") or {}).get("ok") is True
          and len(got8.get("rows5") or []) == 3
          and (got8.get("rows5") or [{}])[0][2] == 10.9,
          str(got8.get("rows5"))[:200])
    check("认不出的文字不写盘",
          (got8.get("textbad") or {}).get("ok") is False
          and "没认出" in str((got8.get("textbad") or {}).get("error")),
          str(got8.get("textbad"))[:120])

    st, jc, _ = post("/api/v1/event/cp",
                     {"slug": "__nope__", "act": "save", "rows": []})
    check("接口层：未知赛事改检查点被拒（不 500）",
          st == 400 and "没有这个赛事" in str(jc.get("error")), str(jc)[:120])

    print("\n23. 备赛：赛中打点与补给假设（临时目录）")
    code9 = (
        "import json;"
        "from garmin_cn import native as N;"
        "a=N.event_home('demo-42k');"
        # 赛前 25 天：卡不显示，但状态机照样能用（页面只是不给入口）
        "b=N.event_action('race', {'slug':'demo-42k','act':'pass','idx':1});"
        "c=N.event_action('race', {'slug':'demo-42k','act':'start'});"
        "d=N.event_action('race', {'slug':'demo-42k','act':'pass','idx':1});"
        "e=N.event_action('race', {'slug':'demo-42k','act':'pass','idx':2});"
        "f=N.event_action('race', {'slug':'demo-42k','act':'unpass','idx':2});"
        "g=N.event_action('race', {'slug':'demo-42k','act':'finish'});"
        "h=N.event_action('race', {'slug':'demo-42k','act':'reset'});"
        "i=N._race_payload('demo-42k', 3);"
        # 补给假设：改两项、越界一项、空提交
        "j=N.event_action('fuel', {'slug':'demo-42k','carb_g_h':90,"
        "'fluid_ml_h':600});"
        "k=N.event_home('demo-42k');"
        "l=N.event_action('fuel', {'slug':'demo-42k','carb_g_h':500});"
        "m=N.event_action('fuel', {'slug':'demo-42k'});"
        "print(json.dumps({'a':{k2:v for k2,v in a.items() if k2 in ('race','fuel')},"
        "'b':b,'c':c['data'],'d':d['data'],'e':e['data'],'f':f['data'],"
        "'g':g['data'],'h':h['data'],'i':{'visible':i['visible'],'total':i['total']},"
        "'j':j,'k':k['fuel']['cfg'],'l':l,'m':m},ensure_ascii=False))"
    )
    r = subprocess.run([sys.executable, "-c", code9], env=env5, cwd=str(ROOT),
                       capture_output=True, text=True, timeout=90)
    try:
        got9 = json.loads((r.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        got9 = {}
    a9 = got9.get("a") or {}
    check("备赛页带赛况与服务端允许范围",
          "race" in a9 and (a9.get("race") or {}).get("state") == "pre"
          and (a9.get("fuel") or {}).get("edit", {}).get("limits"),
          str(a9)[:200])
    check("还没开始就记到达被拒（说人话）",
          (got9.get("b") or {}).get("ok") is False
          and "还没开始" in str((got9.get("b") or {}).get("error")),
          str(got9.get("b"))[:120])
    c9 = got9.get("c") or {}
    check("开始比赛后状态变 racing 且给出已用时",
          c9.get("state") == "racing" and "elapsed_text" in c9 and c9.get("total") == 3,
          str(c9)[:200])
    d9 = got9.get("d") or {}
    row1 = next((x for x in (d9.get("rows") or []) if x.get("idx") == 1), {})
    check("记到达后那一行标成已过并带上实际时间",
          row1.get("done") is True and row1.get("actual"), str(row1)[:200])
    check("已过 1/3，且预测列有值",
          d9.get("passed") == 1
          and all(x.get("projected") for x in (d9.get("rows") or [])),
          str(d9.get("passed")))
    check("落后/领先按相对用时算（不会因为跨年变成几千小时）",
          abs(int(d9.get("delay_s") or 0)) < 24 * 3600, str(d9.get("delay_s")))
    e9 = got9.get("e") or {}
    f9 = got9.get("f") or {}
    check("撤销后那个点回到未过", f9.get("passed") == 1
          and next((x for x in (f9.get("rows") or []) if x.get("idx") == 2),
                   {}).get("done") is False, str(f9.get("passed")))
    g9 = got9.get("g") or {}
    check("记完赛给出总用时", g9.get("state") == "finished"
          and bool(g9.get("total_text")), str(g9)[:160])
    h9 = got9.get("h") or {}
    check("重置回到赛前", h9.get("state") == "pre" and h9.get("passed") == 0,
          str(h9)[:160])
    check("赛前 3 天以内才显示这张卡",
          (got9.get("i") or {}).get("visible") is True,
          str(got9.get("i")))
    check("改补给假设成功，合计随之重算",
          (got9.get("j") or {}).get("ok") is True
          and (got9.get("k") or {}).get("carb_g_h") == 90
          and (got9.get("k") or {}).get("fluid_ml_h") == 600,
          str(got9.get("k"))[:200])
    check("超出范围被拒（报出上下限）",
          (got9.get("l") or {}).get("ok") is False
          and "之间" in str((got9.get("l") or {}).get("error")),
          str(got9.get("l"))[:120])
    check("什么都没填时被拒（不是静默成功）",
          (got9.get("m") or {}).get("ok") is False
          and "没有要保存" in str((got9.get("m") or {}).get("error")),
          str(got9.get("m"))[:120])

    st, jr, _ = post("/api/v1/event/race",
                     {"slug": "__nope__", "act": "start"})
    check("接口层：未知赛事开始比赛被拒（不 500）",
          st == 400 and "没有这个赛事" in str(jr.get("error")), str(jr)[:120])
    st, jf, _ = post("/api/v1/event/fuel", {"slug": "__nope__", "carb_g_h": 80})
    check("接口层：未知赛事改补给被拒（不 500）",
          st == 400 and "没有这个赛事" in str(jf.get("error")), str(jf)[:120])

    print("\n24. 备赛：行程增删与装备清单增删（临时目录）")
    code10 = (
        "import json;"
        "from garmin_cn import native as N;"
        "a=N.event_action('trip', {'slug':'demo-42k','act':'add','kind':'stay',"
        "'at':'2026-12-19 15:00','label':'入住 都江堰锦江之星','place':''});"
        "b=N.event_home('demo-42k');"
        "c=N.event_action('trip', {'slug':'demo-42k','act':'geo','idx':0,'place':''});"
        "d=N.event_action('trip', {'slug':'demo-42k','act':'del','idx':0});"
        "e=N.event_home('demo-42k');"
        # 时间认不出来 / 名字空：都要报错，不能猜一个日期存进去
        "f=N.event_action('trip', {'slug':'demo-42k','act':'add','kind':'flight',"
        "'at':'下周三','label':'x'});"
        "g=N.event_action('trip', {'slug':'demo-42k','act':'add','kind':'flight',"
        "'at':'2026-12-19 08:00','label':''});"
        # 装备：加一条、勾一条、删一条、删不存在的、加空的
        "h=N.event_action('gear_add', {'slug':'demo-42k','text':'备用电池 2 组'});"
        "i=N.event_home('demo-42k');"
        "k=N.event_action('gear_del', {'slug':'demo-42k','idx':999});"
        "m=N.event_action('gear_add', {'slug':'demo-42k','text':'   '});"
        "print(json.dumps({'a':a,'trips':b['trips'],'c':c,'d':d,"
        "'n2':len(e['trips']),'f':f,'g':g,'h':h,'gear':i['gear'],"
        "'k':k,'m':m},ensure_ascii=False))"
    )
    r = subprocess.run([sys.executable, "-c", code10], env=env5, cwd=str(ROOT),
                       capture_output=True, text=True, timeout=90)
    try:
        got10 = json.loads((r.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        got10 = {}
    a10 = got10.get("a") or {}
    tr = got10.get("trips") or []
    check("加一条行程成功", a10.get("ok") is True
          and len(tr) == 1 and tr[0].get("label") == "入住 都江堰锦江之星",
          str(tr)[:200])
    check("行程带上可删的下标（手填的才有）",
          tr and tr[0].get("idx") == 0 and tr[0].get("manual") is True,
          str(tr[:1])[:160])
    check("填了住宿 → 那一类预订自动视为已订",
          a10.get("ok") is True
          and "不用再催" in str((a10.get("data") or {}).get("msg")),
          str((a10.get("data") or {}).get("msg"))[:120])
    c10 = got10.get("c") or {}
    check("补地址没认出来也照常返回（不报错、不丢行程）",
          c10.get("ok") is True and "没定位到" in str(c10.get("data", {}).get("msg")),
          str(c10.get("data"))[:120])
    check("删一条行程成功", (got10.get("d") or {}).get("ok") is True
          and got10.get("n2") == 0, str(got10.get("n2")))
    check("认不出的时间被拒（不替人猜日期）",
          (got10.get("f") or {}).get("ok") is False
          and "时间" in str((got10.get("f") or {}).get("error")),
          str(got10.get("f"))[:120])
    check("行程不写名字被拒",
          (got10.get("g") or {}).get("ok") is False
          and "写一句" in str((got10.get("g") or {}).get("error")),
          str(got10.get("g"))[:120])
    h10 = got10.get("h") or {}
    gear = got10.get("gear") or {}
    items = gear.get("items") or []
    check("加一条装备成功，落在清单末尾",
          h10.get("ok") is True and items
          and items[-1].get("text") == "备用电池 2 组", str(items[-1:])[:160])
    # 第 19 节勾过第 1 项，所以 done 是 1；这里只看总数有没有跟着加
    check("装备合计跟着变", gear.get("total") == len(items)
          and gear.get("total") == 12,
          "%s/%s" % (gear.get("done"), gear.get("total")))
    check("删不存在的装备项被拒（说人话）",
          (got10.get("k") or {}).get("ok") is False
          and "没有这一项" in str((got10.get("k") or {}).get("error")),
          str(got10.get("k"))[:120])
    check("空装备名被拒",
          (got10.get("m") or {}).get("ok") is False
          and "写一下" in str((got10.get("m") or {}).get("error")),
          str(got10.get("m"))[:120])

    st, jt3, _ = post("/api/v1/event/trip",
                      {"slug": "__nope__", "act": "add", "kind": "stay",
                       "at": "2026-12-19 15:00", "label": "x"})
    check("接口层：未知赛事加行程被拒（不 500）",
          st == 400 and "没有这个赛事" in str(jt3.get("error")), str(jt3)[:120])

    print("\n25. 备赛：新建赛事 / 赛事设置 / 删除（临时目录）")
    code11 = (
        "import json, os;"
        "from garmin_cn import native as N;"
        "a=N.event_action('new', {'name':'测试 100K','date':'2027-05-01',"
        "'distance_km':100,'ascent_m':4000,'start_time':'05:00','priority':'A',"
        "'kind':'trail'});"
        "b=N.event_action('new', {'name':'同日第二场','date':'2027/5/1',"
        "'distance_km':50});"
        "c=N.event_action('new', {'name':'','date':'2027-05-02','distance_km':10});"
        "d=N.event_action('new', {'name':'x','date':'x','distance_km':10});"
        "e=N.event_action('new', {'name':'x','date':'2027-05-02','distance_km':0});"
        "f=N.event_action('meta', {'slug':'demo-42k','status':'registered',"
        "'start_time':'5:30'});"
        "g=N.event_home('demo-42k');"
        "h=N.event_action('meta', {'slug':'demo-42k','start_time':'25:99'});"
        "i=N.event_action('meta', {'slug':'demo-42k'});"
        "j=N.event_action('delete', {'slug':'demo-42k'});"
        "k=N.event_action('delete', {'slug':'demo-42k','confirm':'demo-42k'});"
        "ev_dir=os.path.join(os.environ['GARMIN_HOME'],'data','events');"
        "s1=(a.get('data') or {}).get('slug') or '';"
        "print(json.dumps({'a':a,'b':b,'c':c,'d':d,'e':e,'f':f,'g':g['event'],"
        "'h':h,'i':i,'j':j,'k':k,"
        "'mk':bool(s1) and os.path.isfile(os.path.join(ev_dir,s1,'event.json')),"
        "'gear':bool(s1) and os.path.isfile(os.path.join(ev_dir,s1,'gear.md')),"
        "'gone':not os.path.isdir(os.path.join(ev_dir,'demo-42k'))},"
        "ensure_ascii=False))"
    )
    r = subprocess.run([sys.executable, "-c", code11], env=env5, cwd=str(ROOT),
                       capture_output=True, text=True, timeout=90)
    try:
        got11 = json.loads((r.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        got11 = {}
    a11 = got11.get("a") or {}
    s1 = (a11.get("data") or {}).get("slug") or ""
    check("新建赛事成功，slug 由日期生成",
          a11.get("ok") is True and s1 == "race-2027-05-01", s1)
    check("建完就有 event.json 与 gear.md",
          got11.get("mk") is True and got11.get("gear") is True,
          "%s/%s" % (got11.get("mk"), got11.get("gear")))
    check("同一天再建自动加后缀（不覆盖上一场）",
          ((got11.get("b") or {}).get("data") or {}).get("slug")
          == "race-2027-05-01-2",
          str((got11.get("b") or {}).get("data")))
    check("没名字被拒", (got11.get("c") or {}).get("ok") is False
          and "赛事名" in str((got11.get("c") or {}).get("error")),
          str(got11.get("c"))[:120])
    check("日期看不懂被拒（不猜一个日期）",
          (got11.get("d") or {}).get("ok") is False
          and "日期" in str((got11.get("d") or {}).get("error")),
          str(got11.get("d"))[:120])
    check("距离 0 被拒",
          (got11.get("e") or {}).get("ok") is False
          and "1–400" in str((got11.get("e") or {}).get("error")),
          str(got11.get("e"))[:120])
    f11 = got11.get("f") or {}
    g11 = got11.get("g") or {}
    check("改了状态与起跑时间，两样都落盘",
          f11.get("ok") is True and g11.get("status") == "registered"
          and g11.get("start_time") == "05:30",
          "%s %s" % (g11.get("status"), g11.get("start_time")))
    check("起跑时间格式不对被拒",
          (got11.get("h") or {}).get("ok") is False
          and "HH:MM" in str((got11.get("h") or {}).get("error")),
          str(got11.get("h"))[:120])
    check("什么都没填时被拒（不是静默成功）",
          (got11.get("i") or {}).get("ok") is False
          and "没有要改" in str((got11.get("i") or {}).get("error")),
          str(got11.get("i"))[:120])
    check("删除没有确认位被拒（不整场抹掉）",
          (got11.get("j") or {}).get("ok") is False
          and "二次确认" in str((got11.get("j") or {}).get("error")),
          str(got11.get("j"))[:120])
    check("确认后整场删掉（目录不在了）",
          (got11.get("k") or {}).get("ok") is True and got11.get("gone") is True,
          str(got11.get("k"))[:120])

    st, jn, _ = post("/api/v1/event/new",
                     {"name": "", "date": "2027-05-01", "distance_km": 10})
    check("接口层：新建缺名字被拒（不 500）",
          st == 400 and "赛事名" in str(jn.get("error")), str(jn)[:120])
    st, jm, _ = post("/api/v1/event/meta", {"slug": "__nope__", "status": "done"})
    check("接口层：未知赛事改设置被拒（不 500）",
          st == 400 and "没有这个赛事" in str(jm.get("error")), str(jm)[:120])

    print("\n26. 备赛：沿用上一届 / 截图识别（临时目录）")
    tmp7 = Path(tempfile.mkdtemp(prefix="rc-prev-"))
    src7 = tmp7 / "data" / "events" / "src-100k"
    dst7 = tmp7 / "data" / "events" / "dst-50k"
    empty7 = tmp7 / "data" / "events" / "empty-50k"
    for d in (src7, dst7, empty7):
        d.mkdir(parents=True)
    (src7 / "event.json").write_text(json.dumps({
        "slug": "src-100k", "name": "上一届 100K", "short": "上一届",
        "date": "2026-04-01", "start_time": "05:00", "distance_km": 100.0,
        "ascent_m": 5000, "duration_h": 28, "goal_s": 22 * 3600,
        "status": "done"}, ensure_ascii=False), encoding="utf-8")
    (src7 / "course.json").write_text(json.dumps({"distance_km": 100.0, "segments": [
        {"idx": 1, "name": "CP1", "km": 20.0, "dplus": 800, "cutoff": "08:30"},
        {"idx": 2, "name": "CP2", "km": 55.0, "dplus": 2000, "cutoff": "15:00"},
        {"idx": 3, "name": "终点", "km": 100.0, "dplus": 2200, "finish": True,
         "cutoff": "09:00"}]}, ensure_ascii=False), encoding="utf-8")
    (dst7 / "event.json").write_text(json.dumps({
        "slug": "dst-50k", "name": "今年 50K", "short": "今年",
        "date": "2027-04-01", "start_time": "06:00", "distance_km": 50.0,
        "ascent_m": 2000, "goal_s": 8 * 3600, "status": "confirmed"},
        ensure_ascii=False), encoding="utf-8")
    (empty7 / "event.json").write_text(json.dumps({
        "slug": "empty-50k", "name": "没表的 50K", "short": "没表",
        "date": "2027-05-01", "start_time": "06:00", "distance_km": 50.0,
        "ascent_m": 1000, "goal_s": 8 * 3600, "status": "confirmed"},
        ensure_ascii=False), encoding="utf-8")
    env7 = os.environ.copy()
    env7["GARMIN_HOME"] = str(tmp7)
    env7["PYTHONPATH"] = str(ROOT)
    code12 = (
        "import base64, json;"
        "from garmin_cn import native as N;"
        "a=N.event_action('cp', {'slug':'dst-50k','act':'prev','from':''});"
        "b=N.event_action('cp', {'slug':'dst-50k','act':'prev','from':'empty-50k'});"
        "c=N.event_action('cp', {'slug':'dst-50k','act':'prev','from':'src-100k'});"
        "d=N.event_home('dst-50k');"
        "e=N.event_action('cp', {'slug':'dst-50k','act':'prev','from':'__nope__'});"
        # 没配模型时截图识别要说「去配置」，不是「识别失败」
        "f=N.event_action('cp_ocr', {'slug':'dst-50k','image':"
        "base64.b64encode(b'x').decode(),'mime':'image/jpeg'});"
        "g=N.event_action('cp_ocr', {'slug':'dst-50k','image':''});"
        "print(json.dumps({'a':a,'b':b,'c':c,"
        "'rows':[(r['idx'],r['name'],r['km']) for r in d['rows']],"
        "'prov':d['course']['provenance'],'dist':d['event']['distance_km'],"
        "'start':d['event']['start_time'],'e':e,'f':f,'g':g},ensure_ascii=False))"
    )
    r = subprocess.run([sys.executable, "-c", code12], env=env7, cwd=str(ROOT),
                       capture_output=True, text=True, timeout=90)
    try:
        got12 = json.loads((r.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        got12 = {}
    check("沿用没选来源被拒", (got12.get("a") or {}).get("ok") is False
          and "先选" in str((got12.get("a") or {}).get("error")),
          str(got12.get("a"))[:120])
    check("来源没有检查点表时说清楚（不是空写入）",
          (got12.get("b") or {}).get("ok") is False
          and "没得沿用" in str((got12.get("b") or {}).get("error")),
          str(got12.get("b"))[:120])
    check("沿用成功，三段都进来了",
          (got12.get("c") or {}).get("ok") is True
          and len(got12.get("rows") or []) == 3,
          str(got12.get("c"))[:160])
    prov12 = got12.get("prov") or {}
    check("沿用会在档案里标出来源（不是假装官方数据）",
          "沿用" in str(prov12.get("source")), str(prov12)[:160])
    check("沿用时把距离与起跑时间一起带过来（不然关门钟点是错的）",
          got12.get("dist") == 100.0 and got12.get("start") == "05:00",
          "%s / %s" % (got12.get("dist"), got12.get("start")))
    check("沿用不存在的赛事被拒",
          (got12.get("e") or {}).get("ok") is False
          and "没有这个赛事" in str((got12.get("e") or {}).get("error")),
          str(got12.get("e"))[:120])
    f12 = got12.get("f") or {}
    check("没配模型时截图识别指去设置（kind=config）",
          f12.get("ok") is False and f12.get("kind") == "config"
          and "配置模型" in str(f12.get("error")), str(f12)[:160])
    check("没图时直接拒",
          (got12.get("g") or {}).get("ok") is False
          and "没收到图片" in str((got12.get("g") or {}).get("error")),
          str(got12.get("g"))[:120])

    print("\n27. 小组：本机接口（组数据在云端，本机转发）")
    st, jg, _, _ = req("GET", "/api/v1/groups")
    check("组列表不再回 501，而是说「先登录」",
          st == 200 and jg.get("ok") is False
          and jg.get("need_login") is True
          and "登录" in str(jg.get("error")), str(jg)[:160])
    st, jb, _, _ = req("GET", "/api/v1/group/3/board?range=week")
    check("榜单同样是「先登录」，不是 501",
          st == 200 and jb.get("need_login") is True, str(jb)[:160])
    st, jl, _, _ = req("GET", "/api/v1/live?gid=3")
    check("实时接口明说「没有实时、改定时刷新」（不然 EventSource 每 3 秒重连）",
          st == 200 and jl.get("poll") is True, str(jl)[:160])
    st, jbad, _, _ = req("GET", "/api/v1/group/abc/board")
    check("组号不是数字时回 400",
          st == 400 and "组号" in str(jbad.get("error")), str(jbad)[:120])

    print("\n28. 教练：模型设置接口（只读）")
    st, jc, _, _ = req("GET", "/api/v1/ai/config")
    check("模型配置能读（key 只回显前 4 位）",
          st == 200 and jc.get("ok") is True
          and isinstance(jc.get("providers"), list) and jc.get("providers")
          and "api_key" not in jc, str(jc)[:160])
    check("配置页要的字段都在",
          all(k in jc for k in ("mode", "provider", "model", "has_key",
                                "ai_enabled", "configured", "temperature",
                                "platform_quota")), str(sorted(jc))[:200])
    check("密钥只给提示不给明文",
          (not jc.get("has_key")) or ("…" in str(jc.get("api_key_hint"))),
          str(jc.get("api_key_hint"))[:60])

    print(f"\n通过 {ok} 项，失败 {fail} 项")
    return 0 if not fail else 1


if __name__ == "__main__":
    raise SystemExit(main())

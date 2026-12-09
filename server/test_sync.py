# -*- coding: utf-8 -*-
"""同步层测试：合并语义、冲突、幂等、游标。

    python server/test_sync.py

不联网、不起服务：直接调 `server/api/sync.py`，用临时 GARMIN_HOME 隔离。
HTTP 那一层（鉴权 / 路由 / 子进程）在 `test_web.py` 里测。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="rc-sync-test-"))
os.environ["GARMIN_HOME"] = str(TMP)
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "server"))

from api import sync as SY  # noqa: E402
from garmin_cn import appapi as A  # noqa: E402
from garmin_cn import store as ST  # noqa: E402

ok = fail = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok, fail
    if cond:
        ok += 1
        print(f"  [ok] {name}")
    else:
        fail += 1
        print(f"  [x]  {name}  {extra}")


def main() -> int:
    store = ST.Store(A.DB)
    home = Path(A.HOME)
    day = "2026-11-24"

    def pull(cursor: int = 0, window: int = 35) -> dict:
        return SY.pull(store, home, cursor, window, plan=A.plan(False))

    def push(ops: list, cursor: int = 0) -> dict:
        return SY.push(store, home, ops, cursor)

    print("\n1. 初始拉取")
    p0 = pull()
    check("游标从 0 开始", p0["cursor"] == 0, str(p0["cursor"]))
    check("窗口是 35 天", p0["window"]["days"] == 35, str(p0["window"]))
    check("没有数据时不报错", p0["ok"] and p0["days"] == [] and p0["notes"] == [])
    check("计划字段齐全", {"week", "overrides", "available"} <= set(p0["plan"]))
    check("窗口可以夹紧", pull(0, 1)["window"]["days"] == SY.WINDOW_MIN
          and pull(0, 999)["window"]["days"] == SY.WINDOW_MAX)

    print("\n2. 写笔记（LWW + 服务端发号）")
    r1 = push([{"id": "op-1", "kind": "note", "key": day,
                "payload": {"text": "今天轻松跑"}, "base_rev": 0}])
    check("第一次写成功", r1["applied"] and r1["applied"][0]["rev"] == 1, str(r1))
    check("游标前进", r1["cursor"] == 1, str(r1["cursor"]))
    p1 = pull(0)
    check("拉回来能看到", p1["notes"] and p1["notes"][0]["text"] == "今天轻松跑",
          str(p1["notes"]))
    check("笔记带 rev", p1["notes"][0]["rev"] == 1, str(p1["notes"]))

    print("\n3. 幂等：同一条重发不算冲突")
    r1b = push([{"id": "op-1", "kind": "note", "key": day,
                 "payload": {"text": "今天轻松跑"}, "base_rev": 0}])
    check("重发直接回 ok", r1b["applied"] and r1b["applied"][0].get("dup") is True,
          str(r1b))
    check("重发不涨游标", r1b["cursor"] == 1, str(r1b["cursor"]))

    print("\n4. 冲突：旧 base_rev 不覆盖")
    r2 = push([{"id": "op-2", "kind": "note", "key": day,
                "payload": {"text": "旧设备改的"}, "base_rev": 0}])
    check("判为冲突", len(r2["conflicts"]) == 1, str(r2))
    cf = r2["conflicts"][0] if r2["conflicts"] else {}
    check("冲突带服务端文本", cf.get("text") == "今天轻松跑", str(cf))
    check("冲突带服务端 rev", cf.get("rev") == 1, str(cf))
    check("冲突不写盘", pull(0)["notes"][0]["text"] == "今天轻松跑")

    print("\n5. 正确 base_rev 才能覆盖")
    r3 = push([{"id": "op-3", "kind": "note", "key": day,
                "payload": {"text": "改过了"}, "base_rev": 1}])
    check("按 rev 写入", r3["applied"] and r3["applied"][0]["rev"] == 2, str(r3))
    check("内容是新的", pull(0)["notes"][0]["text"] == "改过了")

    print("\n6. 游标只回新增")
    check("cursor=1 时拿到 rev2 的那条", len(pull(1)["notes"]) == 1,
          str(pull(1)["notes"]))
    check("cursor=2 时没有新笔记", pull(2)["notes"] == [], str(pull(2)["notes"]))

    print("\n7. 删除留墓碑")
    r4 = push([{"id": "op-4", "kind": "note", "key": day,
                "payload": {"deleted": True}, "base_rev": 2}])
    check("删除成功", r4["applied"], str(r4))
    p4 = pull(2)
    check("删除出现在 deleted_notes",
          [x["date"] for x in p4["deleted_notes"]] == [day], str(p4["deleted_notes"]))
    check("删除后不再返回正文", p4["notes"] == [], str(p4["notes"]))

    print("\n8. 计划：整条替换 / 撤销")
    r5 = push([{"id": "pl-1", "kind": "plan", "key": "2026-11-25",
                "payload": {"rest": True, "note": "腿不舒服"}, "base_rev": 0}])
    check("计划改休息", r5["applied"], str(r5))
    ov = pull(0)["plan"]["overrides"]
    got = next((x for x in ov if x["date"] == "2026-11-25"), {})
    check("overrides 里能看到", got.get("rest") is True, str(ov))
    check("overrides 带 rev", got.get("rev") == r5["applied"][0]["rev"], str(got))
    check("备注也存下来", got.get("note") == "腿不舒服", str(got))

    r6 = push([{"id": "pl-2", "kind": "plan", "key": "2026-11-25",
                "payload": {"items": [{"name": "轻松跑", "km": 5}]},
                "base_rev": 0}])
    check("旧 base_rev 改计划也判冲突", len(r6["conflicts"]) == 1, str(r6))
    check("冲突回的是服务端那份",
          r6["conflicts"][0].get("rest") is True, str(r6["conflicts"]))

    r7 = push([{"id": "pl-3", "kind": "plan", "key": "2026-11-25",
                "payload": {"deleted": True},
                "base_rev": r5["applied"][0]["rev"]}])
    check("撤销回数据源", r7["applied"], str(r7))
    check("撤销后 overrides 里没有它",
          not any(x["date"] == "2026-11-25" for x in pull(0)["plan"]["overrides"]))

    print("\n9. 校验")
    bad = push([{"id": "bad-1", "kind": "note", "key": "2026-13-99",
                 "payload": {"text": "x"}, "base_rev": 0}])
    check("非法日期被拒", bad["errors"] and not bad["applied"], str(bad))
    bad2 = push([{"id": "bad-2", "kind": "sleep", "key": day,
                  "payload": {}, "base_rev": 0}])
    check("未知类型被拒", bad2["errors"], str(bad2))
    # 用一个没被改过的日期：上面那天已经被删过，rev 不是 0，会先判冲突
    bad3 = push([{"id": "bad-3", "kind": "note", "key": "2026-11-26",
                  "payload": {"text": "   "}, "base_rev": 0}])
    check("空笔记被拒", bad3["errors"], str(bad3))
    bad4 = push([{"id": f"many-{i}", "kind": "note", "key": day,
                  "payload": {"text": "x"}, "base_rev": 0}
                 for i in range(SY.MAX_OPS + 1)])
    check("一次最多 50 条", bad4.get("ok") is False, str(bad4)[:120])

    print("\n10. 子进程入口（HTTP 层走的就是它）")
    env = os.environ.copy()
    env["GARMIN_HOME"] = str(home)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + str(ROOT / "server")
    p = subprocess.run(
        [sys.executable, str(ROOT / "server" / "api_worker.py"), "sync_pull",
         json.dumps({"cursor": 0, "window": 7})],
        env=env, cwd=str(ROOT / "server"), capture_output=True, text=True,
        timeout=60)
    out = {}
    try:
        out = json.loads((p.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        out = {}
    check("子进程能跑", p.returncode == 0 and out.get("ok") is True,
          (p.stderr or "")[-200:])
    check("子进程回了窗口与计划",
          out.get("window", {}).get("days") == 7 and "plan" in out, str(out)[:160])

    print("\n11. 课次字段过 wire 不丢（kind / detail）")
    # 这一条守的是一个真事故：客户端只改了个备注，把 items 原样发回来，结果
    # `kind` 不在 wire 上 → 服务端 `clean_item` 用默认值 → 间歇变轻松跑。
    r8 = push([{"id": "pl-4", "kind": "plan", "key": "2026-11-27",
                "payload": {"rest": False, "note": "",
                            "items": [{"name": "400 米间歇", "km": 8,
                                       "minutes": 50, "kind": "interval",
                                       "detail": "10×400m", "sport": "跑步",
                                       "sport_key": "running"}]},
                "base_rev": 0}])
    check("写进一条间歇", bool(r8["applied"]), str(r8))
    ov8 = next((x for x in pull(0)["plan"]["overrides"]
                if x["date"] == "2026-11-27"), {})
    it8 = (ov8.get("items") or [{}])[0]
    check("kind 没被洗成默认值", it8.get("kind") == "interval", str(it8))
    check("说明也过 wire", it8.get("detail") == "10×400m", str(it8))
    from garmin_cn import planedit as PE  # noqa: E402

    check("发出去的字段就是 clean_item 的白名单",
          set(it8) == set(PE.ITEM_KEYS), str(sorted(it8)))
    r9 = push([{"id": "pl-5", "kind": "plan", "key": "2026-11-27",
                "payload": {"items": [it8], "note": "加个备注"},
                "base_rev": ov8.get("rev")}])
    ov9 = next((x for x in pull(0)["plan"]["overrides"]
                if x["date"] == "2026-11-27"), {})
    check("原样回传后仍是间歇",
          (ov9.get("items") or [{}])[0].get("kind") == "interval", str(ov9))
    check("备注写进去了", ov9.get("note") == "加个备注", str(ov9))

    print("\n12. 只校验不落盘（plan/check）")
    good = PE.check_day("2026-11-28", [{"name": "轻松跑", "km": 5}])
    check("合法的天通过", good["items"][0]["kind"] == "easy"
          and good["rest"] is False, str(good))
    try:
        PE.check_day("2026-11-28", [{"name": "太远了", "km": 101}])
        err = ""
    except ValueError as e:
        err = str(e)
    check("超上限被拒且给了人话", "上限" in err, err)
    check("校验没写盘",
          not any(x["date"] == "2026-11-28"
                  for x in pull(0)["plan"]["overrides"]))
    env2 = os.environ.copy()
    env2["GARMIN_HOME"] = str(home)
    env2["PYTHONPATH"] = str(ROOT) + os.pathsep + str(ROOT / "server")
    pw = subprocess.run(
        [sys.executable, str(ROOT / "server" / "api_worker.py"), "plan_check",
         json.dumps({"date": "2026-11-29",
                     "items": [{"name": "慢跑", "km": 3}]},
                    ensure_ascii=False)],
        env=env2, cwd=str(ROOT / "server"), capture_output=True, text=True,
        timeout=60)
    try:
        outw = json.loads((pw.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        outw = {}
    check("子进程也能校验",
          outw.get("ok") is True and (outw.get("day", {}).get("items") or [{}])[0]
          .get("km") == 3, str(outw)[:200])

    try:
        store.conn.close()
    except Exception:      # noqa: BLE001
        pass
    print(f"\n通过 {ok} 项，失败 {fail} 项")
    return 1 if fail else 0


if __name__ == "__main__":
    raise SystemExit(main())

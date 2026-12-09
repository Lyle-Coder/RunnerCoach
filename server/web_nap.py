# -*- coding: utf-8 -*-
"""网页版「补录小睡」的写盘子进程。

为什么不能直接在主进程里 import `manual`：`manual.HOME` 是模块级常量，
父进程是多用户的、那份指向服务器自己的目录。直接调就是「拿错人的文件去写」，
而且不报错——用户补了半天，睡眠债一点没变。
和 `web_key.py` / `web_plan.py` 一样：一次操作起一个短命进程，`GARMIN_HOME`
由 webapp 传进来。

输入（stdin JSON）：{"date": "2026-11-30", "minutes": 60} 或 {"date": ..., "del": "1"}
输出（stdout 最后一行 JSON）：{"ok": true, "date": ..., "minutes": 60, "items": [...]}
"""
from __future__ import annotations

import json
import sys


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    date = str(payload.get("date") or "").strip()
    if not date:
        print(json.dumps({"ok": False, "error": "缺少日期"}))
        return 2
    from garmin_cn import manual as M

    try:
        if str(payload.get("del") or "") == "1":
            M.del_nap(date)
        else:
            minutes = float(payload.get("minutes") or 0)
            if not 0 < minutes <= 600:
                print(json.dumps({"ok": False, "error": "时长不合理"}))
                return 2
            M.add_nap(date, minutes, payload.get("time") or None)
    except Exception as e:      # noqa: BLE001 - 一行 JSON 报回去就够了
        print(json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}"},
                         ensure_ascii=False))
        return 1
    got = M.nap_of(date)
    print(json.dumps({"ok": True, "date": date, **got}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

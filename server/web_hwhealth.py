# -*- coding: utf-8 -*-
"""网页版华为 Health Kit 子进程：一次只服务一个用户。

`GARMIN_HOME` 指到该用户目录；stdin 一行 JSON，stdout 一行 JSON。
父进程（webapp.py）不要在自身进程里 import appapi——多用户会串目录。

    echo '{"action":"status"}' | GARMIN_HOME=/opt/.../users/1 python3 web_hwhealth.py
"""
from __future__ import annotations

import json
import sys


def main() -> int:
    try:
        req = json.load(sys.stdin)
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"ok": False,
                          "error": f"bad request: {type(e).__name__}"},
                         ensure_ascii=False))
        return 2
    act = str(req.get("action") or "status")
    try:
        from garmin_cn import appapi as A

        if act == "start":
            out = A.hwhealth_login_start()
        elif act == "finish":
            out = A.hwhealth_login_finish(str(req.get("callback") or ""))
        elif act == "sync":
            out = A.hwhealth_sync(days=int(req.get("days") or 30))
        elif act == "logout":
            out = A.hwhealth_logout()
        else:
            out = A.hwhealth_status()
    except Exception as e:  # noqa: BLE001 - 任何异常都要变成 JSON
        out = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    if not isinstance(out, dict):
        out = {"ok": False, "error": "unexpected result"}
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())

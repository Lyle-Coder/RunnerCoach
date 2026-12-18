#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""网页版对比组写操作子进程：stdin JSON {"act": ..., "values": {k: [v]}} → stdout JSON。

按 GARMIN_HOME（父进程设成该用户目录）读写 data/compare_groups.json；业务口径与
App 本地内置服务的 `garmin_cn.compareact.handle` 完全同一份。
"""
from __future__ import annotations

import json
import sys


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        payload = {}
    try:
        from garmin_cn import compareact as CA

        out = CA.handle(str(payload.get("act") or ""), payload.get("values") or {})
    except Exception as e:      # noqa: BLE001
        out = {"ok": False, "back": "/history?mode=compare",
               "msg": f"{type(e).__name__}: {e}"}
    sys.stdout.write(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

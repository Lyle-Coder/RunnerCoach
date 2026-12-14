# -*- coding: utf-8 -*-
"""共享路网数据放在哪。

**一张图服务所有用户**，所以它不在 `users/<id>/data` 下面，而在服务端根目录的
`data/routes/`（`HOME=/opt/runnercoach/users/1` → `/opt/runnercoach/data/routes`）。

三级回落，顺序不能换：
1. `RC_ROUTE_DIR`：部署时显式指定（测试、迁移都用它）；
2. `GARMIN_HOME` 的上一级：网页渲染子进程只有这一个线索；
3. 仓库根 `data/routes`：本地开发、原型脚本。

目录不存在时**不主动创建**：读接口应该如实说「没有路网」，而不是先造一个空目录
让人以为路网在。写接口（导出 GPX）自己 mkdir。
"""
from __future__ import annotations

import os
from pathlib import Path


def routes_dir() -> Path:
    env = (os.environ.get("RC_ROUTE_DIR") or "").strip()
    if env:
        return Path(env).expanduser()
    home = (os.environ.get("GARMIN_HOME") or "").strip()
    if home:
        p = Path(home).expanduser().resolve()
        if len(p.parents) >= 2:
            return p.parents[1] / "data" / "routes"
    return Path(__file__).resolve().parents[2] / "data" / "routes"

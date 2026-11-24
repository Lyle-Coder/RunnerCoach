# -*- coding: utf-8 -*-
"""云端的 SPA 静态托管：`/next/*` → `server/web/spa/`。

实现已经搬到 `garmin_cn/spaserve.py`——App 里内嵌的 SPA 用的是同一套逻辑，
只是根目录不同（那边是 `garmin_cn/spaweb/`）。这里只定根目录。

构建产物不进仓库：`cd web && npm run build` 会把 dist 直接写到这里。
没有构建产物时给出人话，而不是 404——服务端重启后忘记构建是最常见的一种
「页面打不开」。
"""
from __future__ import annotations

from pathlib import Path

from garmin_cn import spaserve

SPA_DIR = Path(__file__).resolve().parent / "web" / "spa"


def handle(handler) -> None:
    """`/next` 与 `/next/...`。"""
    spaserve.serve(handler, SPA_DIR)

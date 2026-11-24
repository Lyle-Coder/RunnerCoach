# -*- coding: utf-8 -*-
"""服务端侧的界面覆盖样式（只读）。

App 里的同一层在 `garmin_cn/uipack.py`：那边要从服务器下载 zip 再落盘，这边
只是「把发布工具推上来的 override.css 读出来」。格式与校验规则共用同一份
（`uipack._check`），所以两边不会出现「服务器发的样式本地装得上、浏览器里
却生效不了」。

目录取 `app.UIPACK_DIR`，不在本文件里再写一遍默认值——否则改一处漏一处。
"""
from __future__ import annotations

import json
from pathlib import Path


def _dir() -> Path:
    from app import UIPACK_DIR

    return Path(UIPACK_DIR)


def version() -> str:
    try:
        meta = json.loads((_dir() / "latest.json").read_text(encoding="utf-8"))
        return str(meta.get("version") or "")
    except (OSError, ValueError):
        return ""


def css() -> str:
    p = _dir() / "override.css"
    try:
        raw = p.read_text(encoding="utf-8")
    except OSError:
        return ""
    try:
        from garmin_cn import uipack

        return uipack._check(raw)
    except Exception:      # noqa: BLE001 - 不合规就当没有，别把坏样式发出去
        return ""

# -*- coding: utf-8 -*-
"""兼容垫片：实现已搬到 `garmin_cn.syncapi`。

App 里内嵌的 SPA 用的是同一套协议（那台服务器就在手机里），所以实现必须
只有一份。这个文件只做转发，`from api import sync` 的老写法一行不用改。
"""
from __future__ import annotations

from garmin_cn import syncapi as _impl

WINDOW_DEFAULT = _impl.WINDOW_DEFAULT
WINDOW_MIN = _impl.WINDOW_MIN
WINDOW_MAX = _impl.WINDOW_MAX
MAX_OPS = _impl.MAX_OPS
MAX_TEXT = _impl.MAX_TEXT
pull = _impl.pull
push = _impl.push

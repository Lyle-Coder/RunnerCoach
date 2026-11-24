# -*- coding: utf-8 -*-
"""兼容垫片：实现已搬到 `kernel.easteregg`。

保留这个模块名，是为了让全仓库上百处 `from . import easteregg` 不用改一行；
迁移期两边同时存在，M6 收尾时删掉垫片、直接把 import 指到内核。

只做转发，不写任何逻辑——否则又会出现「同一件事两份实现」。
"""
from __future__ import annotations

from kernel import easteregg as _impl

# 连私有函数一起转发：自检里会直接调 _split / _seg 这些内部函数验证细节。
globals().update({k: v for k, v in vars(_impl).items() if not k.startswith("__")})

del _impl

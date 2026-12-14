# -*- coding: utf-8 -*-
"""路线规划：共享路网 + 闭环 / 折返选择 + DEM 校正 + GPX 出口。

分层
----
    graph.py    数据结构（节点／边／序列化）
    planner.py  最短路与闭环搜索（Dijkstra 骨架 + 删边双路径）
    shape.py    形态选择（单环 > 单折返 > 多段折返）与路线组装
    dem.py      DEM 采样（SRTM，公有领域）
    export.py   DEM 校正 / CP 航点 / GPX
    service.py  一次请求的编排（服务端常驻进程用）

线上入口只有两个：`service.plan()` 和 `service.status()`。
其余模块是它们的零件，单独调用只用于脚本和自测。
"""
from __future__ import annotations

from .paths import routes_dir
from .service import import_gpx, network, plan, status

__all__ = ["plan", "status", "import_gpx", "network", "routes_dir"]

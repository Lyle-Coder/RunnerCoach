# -*- coding: utf-8 -*-
"""运动类型分类常量。

从 `garmin_cn/sports.py` 提出来：它是纯数据，但被内核和上层同时需要。
放在内核里，上层 import 它，依赖方向就只有一个（上层 → 内核）。
"""
from __future__ import annotations

RUN_TYPES = frozenset(("running", "trail_running", "treadmill_running", "track_running",
                       "virtual_run", "indoor_running", "obstacle_run", "ultra_run"))
BIKE_TYPES = frozenset(("cycling", "road_biking", "mountain_biking", "gravel_cycling",
                        "indoor_cycling", "virtual_ride", "e_bike_fitness"))
SWIM_TYPES = frozenset(("swimming", "lap_swimming", "open_water_swimming"))

__all__ = ["RUN_TYPES", "BIKE_TYPES", "SWIM_TYPES"]

# -*- coding: utf-8 -*-
"""路线页的本地偏好：「家」到底在哪。

为什么不能沿用路网里的 `home`
-----------------------------
`network.json` 里的 `home` 是**引导路网那个人**的家（建图时写进 meta 的）。
共享路网给所有人用，别人的「家」自然不该是那个点——不显式存一份，输入框里
那个「家」就是个魔法字符串，用户不知道它落在哪。

存法：`HOME/data/route_home.json`，就两个数 `{"lat":..,"lon":..}`。
不放进 config.json（那是模型/账号配置，一个是「这台机器连谁」，一个是
「我从哪出发」，生命周期不同）。
"""
from __future__ import annotations

import json
import os
from pathlib import Path


def _home() -> Path:
    """和 `appapi.HOME` 同一套规则：环境变量优先，否则包目录的上一级。"""
    env = (os.environ.get("GARMIN_HOME") or "").strip()
    return Path(env).expanduser() if env else Path(__file__).resolve().parents[2]


def _file() -> Path:
    return _home() / "data" / "route_home.json"


def home_point() -> tuple[float, float] | None:
    """读「家」。没有 / 坏了都返回 None，页面据此显示「未设置」。"""
    try:
        d = json.loads(_file().read_text(encoding="utf-8"))
        lat, lon = float(d["lat"]), float(d["lon"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
        return None
    return lat, lon


def set_home(lat: float, lon: float) -> bool:
    try:
        f = _file()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"lat": round(lat, 6), "lon": round(lon, 6)},
                                ensure_ascii=False), encoding="utf-8")
        return True
    except OSError:
        return False


def parse_point(raw: str) -> tuple[float, float] | None:
    """`34.13,108.83` → (34.13, 108.83)。其它写法一律 None。"""
    try:
        lat, lon = (float(x) for x in str(raw or "").split(",", 1))
    except (ValueError, TypeError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
        return None
    return lat, lon

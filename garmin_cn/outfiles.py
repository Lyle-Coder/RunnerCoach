# -*- coding: utf-8 -*-
"""产物清单：`output/` 里的 HTML / PNG / MP4。

为什么单独一个模块
------------------
「列出产物」「删掉产物」原来只有旧 `/files` 页和 `/__files/delete` 两个入口，
规则散在 serve.py 里（`LIST_EXT` / `_title` / 删除时挡 `..`）。搬进 SPA 之后
入口变成三个：旧页、SPA 的 `/next/files`、接口 `/api/v1/files`。规则写两份的
结局是「网页能删、App 删不掉」这种不对称，所以全部收到这里。

纯函数：只吃 root，不读环境变量、不碰网络，selftest 用临时目录就能验。
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

# 手机上值得点开的；json/csv 只服务不列（那是给调试用的）
LIST_EXT = {".html", ".htm", ".png", ".mp4"}

# 一次最多列 / 删多少条：产物目录是用户自己的，但界面只画前 60 条
LIST_LIMIT = 60
DELETE_LIMIT = 200


def size_text(n: int) -> str:
    if n >= 1024 * 1024:
        return f"{n / 1024 / 1024:.1f} MB"
    return f"{max(1, n // 1024)} KB"


def title_of(name: str) -> tuple[str, str, str]:
    """文件名 → (标题, 组, 类型)。同一天既有 PNG 又有 HTML 时靠标题区分用途。"""
    stem, _, ext = name.rpartition(".")
    ext = "." + ext.lower()
    kind = "网页" if ext in (".html", ".htm") else ("视频" if ext == ".mp4" else "图片")

    if name == "latest.html":
        return "今天的看板", "今日", kind
    if stem == "demo":
        return "演示看板（仿真数据）", "今日", kind
    if stem == "card":
        return "最新每日看板", "今日", kind
    if stem == "act":
        return "最新活动图", "今日", kind
    if stem.startswith("dashboard-"):
        return f"看板 {stem[10:]}", "看板", kind
    if stem.startswith("card-"):
        tail = "" if ext == ".png" else " · 网页"
        return f"每日看板 {stem[5:]}{tail}", "图", kind
    if stem.startswith("act-"):
        day = stem[4:].rsplit("-", 1)[0]
        label = "活动图" if ext == ".png" else "活动详情"
        return f"{label} {day}", "活动", kind
    if stem.startswith("motion-"):
        label = "回放视频" if ext == ".mp4" else "轨迹回放"
        return f"{label} {stem[7:]}", "活动", kind
    if stem.startswith("plan-"):
        return f"105K 计划 {stem[5:]}", "计划", kind
    return name, "其它", kind


def _visible(p: Path) -> bool:
    """能不能列出来。`_*` 是内部中间产物（`_before-*.png` 之类），不给用户看。"""
    try:
        return (p.is_file() and not p.name.startswith("_")
                and p.suffix.lower() in LIST_EXT and p.stat().st_size > 0)
    except OSError:
        return False


def list_files(root, limit: int = LIST_LIMIT) -> list[dict]:
    """按修改时间倒序（最新在前），只列 `_visible` 通过的。"""
    base = Path(root)
    if not base.is_dir():
        return []
    rows = [p for p in base.iterdir() if _visible(p)]
    rows.sort(key=lambda p: -p.stat().st_mtime)
    out = []
    for p in rows[:max(1, int(limit))]:
        try:
            st = p.stat()
        except OSError:
            continue
        title, group, kind = title_of(p.name)
        out.append({
            "name": p.name,
            "title": title,
            "group": group,
            "kind": kind,
            "size": int(st.st_size),
            "size_text": size_text(st.st_size),
            "mtime": int(st.st_mtime),
            "at": dt.datetime.fromtimestamp(st.st_mtime).strftime("%m-%d %H:%M"),
        })
    return out


def delete_files(root, names) -> dict:
    """删掉给定的产物。返回删掉的、跳过的、腾出的字节数。

    只认 `root` 下的**直接子文件**、扩展名在白名单里：`..`、子目录、`_` 开头的
    内部文件一律跳过。这个判断和列出来用的是同一套（`_visible`），所以「列表里
    能点的东西」和「删得掉的东西」永远是同一批。
    """
    base = Path(root).resolve()
    removed: list[str] = []
    skipped: list[str] = []
    freed = 0
    if not isinstance(names, list) or not names:
        raise ValueError("names 必须是非空数组")
    for raw in names[:DELETE_LIMIT]:
        name = str(raw or "")
        if not name or name.startswith("_") or "/" in name or "\\" in name \
                or ".." in name:
            skipped.append(name)
            continue
        p = (base / name).resolve()
        if p.parent != base or not _visible(p):
            skipped.append(name)
            continue
        try:
            freed += p.stat().st_size
            p.unlink()
            removed.append(name)
        except OSError:
            skipped.append(name)
    return {"ok": True, "removed": removed, "skipped": skipped, "freed": freed}

# -*- coding: utf-8 -*-
"""网页上传素材的保留期：默认 **8 小时**，到期自动删。

为什么单独定一条规矩
--------------------
网页版回放要插照片/视频，素材只能先传到服务器（手机端是原生拷进 App 自己的
`data/media/`，不经过网络）。这些上传副本基本是「用完一次就不再用」——
同一次活动的回放做完，素材就只剩占地方的作用。

所以策略是**只给网页上传的素材定期限**：

| 素材来源 | 保留期 | 谁删 |
|---|---|---|
| 网页上传（`clips_upload` 落盘的） | 8 小时 | 这里自动删 |
| App 相册导入（原生拷进手机本地 `data/media/`） | 永久 | 只有用户自己删 |

两者在 `clips.json` 里长一样（同一套登记逻辑），靠登记时打的 `web` 标记区分。
**没有这个标记的一律不动**——那是用户自己导进来的东西，删了不可恢复。

时间从哪来
----------
登记时写 `web_ts`（epoch 秒）。老记录没有就退到 `added_at`（
`%Y-%m-%d %H:%M:%S`，本地时间）。两个都没有的当作「不知道多大年纪」，
留着不删：宁可多占一点，也不要因为读不到时间就把用户的素材误删。

谁在什么时候调
--------------
1. **懒清理**：每次打开素材库 / 上传 / 删除都过一遍（`api_worker` → `purge`）。
   这是主路径，用户看得到的那一秒就已经清完了。
2. **定时兜底**：`tick.py` 每 10 分钟扫一遍所有用户（`sweep`）。只覆盖
   「传完就再也不来」的账号，代价是几十个小 JSON 的读——实测不到 5 ms。

删除范围
--------
只动 `data/media/` 这一层下的文件（且不是别的记录还在引用的），外加
`data/motion_cache/<同名>-*.mp4` 这种派生缓存。**不碰** `data/garmin.db`、
`output/`、`config.json`。

另外顺带清一下 `tmp/upload-*.bin`：那是上传中的半成品，正常会被子进程搬走，
但断线/报错/重复上传的路径都可能留一份，一次最多 160 MB，留几份就够占一截盘。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import time
from pathlib import Path

# 保留小时数。给运维留个调的口子（`RC_WEB_MEDIA_HOURS=24`），默认 8。
HOURS = float(os.environ.get("RC_WEB_MEDIA_HOURS") or 8)

# 上传中途落在 `tmp/upload-*.bin` 的半成品：正常路径会被子进程搬走/删掉，
# 但浏览器断线、子进程报错、重复上传的兜底路径都可能留下它。2 小时足够
# 覆盖一次慢速大文件上传，再久就是垃圾。
TMP_HOURS = float(os.environ.get("RC_UPLOAD_TMP_HOURS") or 2)

_TIME_FMT = "%Y-%m-%d %H:%M:%S"


def _clips_path(home: Path) -> Path:
    return Path(home) / "data" / "clips.json"


def _read(path: Path) -> list[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    items = data.get("items") if isinstance(data, dict) else data
    return [x for x in (items or []) if isinstance(x, dict)]


def _write(path: Path, items: list[dict]) -> None:
    """原子替换：先写 `.tmp` 再 `os.replace`，中途崩了不会留下半个 JSON。"""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"items": items}, ensure_ascii=False, indent=1) + "\n",
                   encoding="utf-8")
    os.replace(tmp, path)


def _stamp(item: dict) -> float:
    """登记时间（epoch 秒）。读不到就 0 = 「不知道多大年纪」。"""
    try:
        ts = float(item.get("web_ts") or 0)
    except (TypeError, ValueError):
        ts = 0.0
    if ts >= 86400:
        return ts
    raw = str(item.get("added_at") or "").strip()
    try:
        return dt.datetime.strptime(raw, _TIME_FMT).timestamp()
    except ValueError:
        return 0.0


def _under(home: Path, raw) -> Path | None:
    """记录里的路径 → 「可以删的绝对路径」，不在 `data/media/` 下就返回 None。

    只认 `data/media/` 的直接子文件：素材是平铺存放的，允许删子目录等于
    给路径穿越开口子（`path` 字段来自用户可改的 JSON）。
    """
    text = str(raw or "").strip()
    if not text:
        return None
    p = Path(text)
    if not p.is_absolute():
        p = Path(home) / p
    try:
        p = p.resolve()
        media = (Path(home) / "data" / "media").resolve()
    except OSError:
        return None
    if p.parent != media or not p.is_file():
        return None
    return p


def _cache_files(home: Path, stem: str) -> list[Path]:
    """这段素材派生出来的回放缓存（`<stem>-<key>.mp4` / `<stem>-live-<key>.mp4`）。"""
    cache = Path(home) / "data" / "motion_cache"
    if not stem or not cache.is_dir():
        return []
    try:
        return [p for p in cache.iterdir()
                if p.is_file() and p.name.startswith(stem + "-")]
    except OSError:
        return []


def sweep_tmp(home: Path, *, hours: float | None = None, now: float | None = None,
              apply: bool = True) -> dict:
    """清 `tmp/upload-*.bin` 里没人认领的半成品上传。

    一次最多 160 MB，留几份就够占一截盘。只认 `upload-*.bin` 这个形状，
    `tmp/` 里别的东西（解压目录、导出中间件）一概不碰。
    """
    home = Path(home)
    tmpdir = home / "tmp"
    limit = (TMP_HOURS if hours is None else float(hours)) * 3600
    now = time.time() if now is None else float(now)
    out = {"removed": 0, "freed": 0}
    if not tmpdir.is_dir():
        return out
    try:
        files = list(tmpdir.glob("upload-*.bin"))
    except OSError:
        return out
    for p in files:
        try:
            st = p.stat()
        except OSError:
            continue
        if now - st.st_mtime <= limit:
            continue
        if apply:
            try:
                p.unlink()
            except OSError:
                continue
        out["removed"] += 1
        out["freed"] += st.st_size
    return out


def purge(home: Path, *, hours: float | None = None, now: float | None = None,
          apply: bool = True) -> dict:
    """删掉这个账号里**网页上传且超期**的素材（顺带清残留的上传半成品）。

    返回 `{ok, removed, freed, kept, hours, names}`：
    `removed` 是记录条数，`freed` 是字节数（`apply=False` 时是「预计」）。
    """
    home = Path(home)
    limit = (HOURS if hours is None else float(hours)) * 3600
    now = time.time() if now is None else float(now)
    r = _purge_clips(home, limit, now, apply)
    t = sweep_tmp(home, now=now, apply=apply)
    if t["removed"]:
        r["tmp_removed"] = t["removed"]
        r["freed"] += t["freed"]
    return r


def _purge_clips(home: Path, limit: float, now: float, apply: bool) -> dict:
    path = _clips_path(home)
    empty = {"ok": True, "removed": 0, "freed": 0, "kept": 0,
             "hours": round(limit / 3600, 2), "names": []}
    if not path.is_file():
        return empty
    items = _read(path)
    if not items:
        return empty

    keep: list[dict] = []
    drop: list[dict] = []
    for it in items:
        born = _stamp(it)
        # `web` 标记是关键：没有它的记录是 App 本地导入的，永远不删。
        if it.get("web") and born and now - born > limit:
            drop.append(it)
        else:
            keep.append(it)
    if not drop:
        return {**empty, "kept": len(items)}

    # 还在用的文件先挑出来：同一条素材可能既在 path 又在 src，
    # 也可能被另一条记录引用（重复上传、剪辑前后各一条）。
    alive: set[Path] = set()
    for it in keep:
        for key in ("path", "src"):
            p = _under(home, it.get(key))
            if p is not None:
                alive.add(p)

    freed = 0
    names: list[str] = []
    for it in drop:
        for key in ("path", "src"):
            p = _under(home, it.get(key))
            if p is None or p in alive:
                continue
            try:
                size = p.stat().st_size
            except OSError:
                continue
            if not apply:
                freed += size
                names.append(p.name)
                continue
            try:
                p.unlink()
            except OSError:
                continue
            freed += size
            names.append(p.name)
        for c in _cache_files(home, Path(str(it.get("path") or "")).stem):
            try:
                freed += c.stat().st_size
                if apply:
                    c.unlink()
            except OSError:
                continue

    if apply:
        _write(path, keep)
    return {"ok": True, "removed": len(drop), "freed": freed, "kept": len(keep),
            "hours": round(limit / 3600, 2), "names": names}


def sweep(users_dir: Path, *, hours: float | None = None,
          apply: bool = True) -> dict:
    """对 `users/` 下所有账号跑一遍 `purge`。给 `tick.py` 定时兜底用。

    单个账号坏了不影响其它账号——网页版一个用户的坏 JSON 不该拖住全站清理。
    """
    root = Path(users_dir)
    out = {"ok": True, "homes": 0, "removed": 0, "freed": 0, "hours": 0.0}
    if not root.is_dir():
        return out
    for home in sorted(root.iterdir()):
        if not _clips_path(home).is_file():
            continue
        out["homes"] += 1
        try:
            r = purge(home, hours=hours, apply=apply)
        except Exception:        # noqa: BLE001 - 一个账号坏了不拖累别人
            continue
        out["removed"] += r.get("removed") or 0
        out["freed"] += r.get("freed") or 0
        out["hours"] = r.get("hours") or out["hours"]
    return out


if __name__ == "__main__":       # 手工排查：python3 mediaclean.py <users 目录> [--apply]
    import sys

    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    root = Path(args[0]) if args else Path(os.environ.get("RC_WEB_USERS") or "users")
    r = sweep(root, apply="--apply" in sys.argv)
    print(json.dumps({**r, "freed_mb": round((r.get("freed") or 0) / 1048576, 2)},
                     ensure_ascii=False, indent=1))

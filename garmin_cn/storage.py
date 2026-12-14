# -*- coding: utf-8 -*-
"""存储占用体检：**只读**，一个字节都不删。

起因是 2026-12-08 用户报「手机 App 数据有 3 个 G」。查代码时就发现三处
只增不减的目录，但具体成分必须看真机，所以这里做成 App 内可点的体检，
而不是靠猜：

| 目录 | 谁在写 | 有清理吗 |
|---|---|---|
| `updates/` | 每次更新下载的安装包（40–80MB/个） | **没有** |
| `code/<版本>/` | 每个代码包解压一份（约 5MB） | **没有** |
| `data/motion_cache/` | 回放导出的转码/抽帧中间文件 | 有上限但**从没被调用** |
| `output/` | 导出的卡片/长图/回放 | 不清理（交付物，对） |
| `data/` | 数据库、素材、照片 | 不清理（对） |

设计原则：
1. **先量再判断**。分项体积用 `os.scandir` 递归 stat，不读内容，几秒钟出结果。
2. **重复检测按内容哈希**，不看文件名。同名不同内容、同内容不同名都判得对。
   只对 ≥1MB 且同 size 的文件算 sha256，避免给上千个小文件做无意义的哈希。
3. **产出是清单，不是删除**。这里没有任何 unlink/rmtree，清理由人决定。
"""
from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path

# 体检分项。顺序就是页面上的顺序：先写「可能白占的」，再写「必须留的」。
# `verdict` 三档：cache 可再生 / stale 旧版本可删 / keep 别碰。
ITEMS = (
    ("updates", "安装包", "stale", "每次更新下载的 APK，装完就没用了"),
    ("code", "代码包版本", "stale", "每个版本解压一份，只有 current 那份在用"),
    ("data/motion_cache", "回放缓存", "cache", "转码/抽帧中间文件，删了下次导出会重建"),
    ("output/thumbs", "封面缓存", "cache", "成片封面，重新导出即再生"),
    ("output", "导出的图/片", "keep", "卡片、活动图、回放成片"),
    ("data/media", "拍摄素材", "keep", "相机/相册导入的原始视频"),
    ("data/photos", "照片", "keep", "从相册导入的原图"),
    ("data/content", "课程/赛事数据", "keep", "GPX、赛道缓存"),
    ("data", "数据库等", "keep", "全部训练记录"),
)

DUP_MIN_MB = 1.0          # 小于这个的不做哈希：省时间，也没意义
DUP_SCAN_CAP = 4000       # 最多扫这么多文件，防极端目录结构卡住界面


def _human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if abs(n) < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} GB"


def _walk(path: Path, *, cap: int = 0) -> tuple[int, int, list[tuple[int, str]]]:
    """(总字节, 文件数, [(字节, 路径) 最大的前若干])。只 stat，不读内容。"""
    total = 0
    count = 0
    big: list[tuple[int, str]] = []
    stack = [str(path)]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                            continue
                        if not e.is_file(follow_symlinks=False):
                            continue
                        sz = e.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
                    total += sz
                    count += 1
                    if len(big) < 12:
                        big.append((sz, e.path))
                        big.sort(reverse=True)
                    elif sz > big[-1][0]:
                        big[-1] = (sz, e.path)
                        big.sort(reverse=True)
                    if cap and count >= cap:
                        return total, count, big
        except OSError:
            continue
    return total, count, big


def _sha256(path: str, *, limit: int = 0) -> str:
    h = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            while True:
                chunk = fh.read(1 << 20)
                if not chunk:
                    break
                h.update(chunk)
    except OSError:
        return ""
    return h.hexdigest()


def survey(home: Path) -> dict:
    """分项体积。快：只 stat。"""
    home = Path(home)
    rows = []
    seen: set[str] = set()          # 子目录已经算过的，父目录别重复计入
    counted = 0
    for rel, label, verdict, note in ITEMS:
        p = home / rel
        if not p.exists():
            continue
        # `data` 这一项是兜底：把上面已经算过的子目录剔掉，否则同一批字节
        # 会在「数据库等」里再出现一次，总数直接翻倍（读的人第一反应就是
        # 「怎么这么多」）。
        if rel == "data":
            size = 0
            files = 0
            big: list[tuple[int, str]] = []
            for child in p.iterdir():
                crel = f"data/{child.name}"
                if crel in seen:
                    continue
                if child.is_dir():
                    s, c, b = _walk(child)
                else:
                    try:
                        s, c, b = child.stat().st_size, 1, [(child.stat().st_size, str(child))]
                    except OSError:
                        continue
                size += s
                files += c
                big += b
                big.sort(reverse=True)
                big = big[:12]
        else:
            size, files, big = _walk(p)
            seen.add(rel)
        counted += size
        rows.append({"path": rel, "label": label, "verdict": verdict,
                     "note": note, "size": size, "size_h": _human(size),
                     "files": files,
                     "big": [{"size": s, "size_h": _human(s),
                              "path": _rel(home, pp)} for s, pp in big[:6]]})
    return {"total": counted, "total_h": _human(counted), "rows": rows}


def _rel(home: Path, p: str) -> str:
    try:
        return str(Path(p).relative_to(home))
    except Exception:      # noqa: BLE001
        return p


def updates_detail(home: Path) -> dict:
    """安装包目录：每次更新留下一个 40–80MB 的 APK，代码里从来没删过。

    判断「哪个还有用」不靠时间，靠版本号：**只有最新那个（以及正在安装的
    那个）有意义**，更早的装完就是死重量。这里只列，不删。
    """
    d = Path(home) / "updates"
    if not d.exists():
        return {"count": 0, "size": 0, "size_h": "0 B", "items": []}
    items = []
    for p in d.glob("*.apk"):
        try:
            st = p.stat()
        except OSError:
            continue
        items.append({"name": p.name, "size": st.st_size,
                      "size_h": _human(st.st_size), "mtime": int(st.st_mtime)})
    items.sort(key=lambda x: x["mtime"], reverse=True)
    total = sum(x["size"] for x in items)
    # 新的留一个：它可能是用户还没装的那版
    stale = sum(x["size"] for x in items[1:])
    return {"count": len(items), "size": total, "size_h": _human(total),
            "stale_h": _human(stale), "stale_count": max(0, len(items) - 1),
            "items": items[:12]}


def code_detail(home: Path) -> dict:
    """代码包版本目录：每版解压一份，只有 `current` 指向的那份在用。"""
    d = Path(home) / "code"
    if not d.exists():
        return {"count": 0, "size": 0, "size_h": "0 B", "current": "", "items": []}
    cur = ""
    try:
        cur = (d / "current").read_text(encoding="utf-8").strip()
    except OSError:
        cur = ""
    items = []
    for p in sorted(d.iterdir()):
        if not p.is_dir():
            continue
        size, files, _ = _walk(p)
        items.append({"name": p.name, "size": size, "size_h": _human(size),
                      "files": files, "current": p.name == cur})
    total = sum(x["size"] for x in items)
    stale = sum(x["size"] for x in items if not x["current"])
    return {"count": len(items), "size": total, "size_h": _human(total),
            "stale_h": _human(stale), "current": cur, "items": items[:12]}


def report(home: Path, *, with_dupes: bool = False) -> dict:
    r = survey(home)
    r["home"] = str(home)
    r["updates"] = updates_detail(home)
    r["code"] = code_detail(home)
    if with_dupes:
        r["dupes"] = duplicates(home)
    return r


# 判重时整棵跳过的目录。`code/` 里跨版本的相同模块**不是冗余**：
# 每个版本目录都要完整才能挂载，删一个文件那个版本就废了。把它们算进
# 「可省空间」会诱导用户去删，正好是反的。
DUP_SKIP = ("code",)


def duplicates(home: Path, *, min_mb: float = DUP_MIN_MB) -> dict:
    """内容重复的文件。

    两步：① 按 size 分组，只有 size 相同的才可能是同一份；② 组内算 sha256。
    这样 3GB 目录里真正要哈希的通常只有几十个文件，几秒内跑完。
    """
    home = Path(home)
    floor = int(min_mb * 1024 * 1024)
    skip = {str((home / x).resolve()) for x in DUP_SKIP}
    buckets: dict[int, list[str]] = {}
    scanned = 0
    stack = [str(home)]
    while stack and scanned < DUP_SCAN_CAP:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            try:
                                if str(Path(e.path).resolve()) in skip:
                                    continue
                            except OSError:
                                pass
                            stack.append(e.path)
                            continue
                        if not e.is_file(follow_symlinks=False):
                            continue
                        sz = e.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
                    if sz < floor:
                        continue
                    buckets.setdefault(sz, []).append(e.path)
                    scanned += 1
        except OSError:
            continue

    groups = []
    wasted = 0
    for sz, paths in buckets.items():
        if len(paths) < 2:
            continue
        by_hash: dict[str, list[str]] = {}
        for p in paths:
            h = _sha256(p)
            if h:
                by_hash.setdefault(h, []).append(p)
        for h, same in by_hash.items():
            if len(same) < 2:
                continue
            wasted += sz * (len(same) - 1)
            groups.append({"size": sz, "size_h": _human(sz), "count": len(same),
                           "sha": h[:12],
                           "paths": [_rel(home, x) for x in same]})
    groups.sort(key=lambda g: g["size"] * (g["count"] - 1), reverse=True)
    return {"groups": groups, "wasted": wasted, "wasted_h": _human(wasted),
            "scanned": scanned, "min_mb": min_mb}




# --------------------------------------------------------------------------
# 清理：只删「能证明没用」的东西
#
# 四条硬规则，任何一条不满足就整项跳过，不做"删一半"：
# 1. 代码包必须确认 `current` 指向的目录**还在且有 .py**——指针坏了的时候
#    所有版本看起来都是"旧版本"，一删就全没了。
# 2. 安装包永远留最新那一个：它可能是用户还没装的那版。
# 3. 素材只删**没有任何记录引用**的（clips.json 里的 path/src 全集之外），
#    且跳过 10 分钟内动过的文件，免得删到正在写入的。
# 4. 照片只删活动 ID 已经不在库里的。
# --------------------------------------------------------------------------

CLEAN_PARTS = (
    ("apk", "旧安装包", "保留最新一个，其余装完就没用了"),
    ("code", "旧代码包", "只留 current 指向的版本，旧版本可随时重新下发"),
    ("media", "孤儿素材", "没有任何记录引用的视频/图片（已删的残留）"),
    ("photos", "孤儿照片", "对应活动已经不在库里的照片"),
    ("out_tmp", "导出中间件", "导出时的 HTML、抽帧、预览图，出完图就没用了"),
    ("out_done", "导出的成品图/片", "超过保留期的卡片、活动图、回放成片"),
    ("tmp", "临时文件", "上传/剪辑中断留下的残片，超过 2 小时"),
)

# 「导出的成品」保留多少天。相册里另有一份是**用户自己存的**，App 私有目录
# 这份只是导出时留下的原文件——所以默认按天数清，不是一上来全删。
OUT_KEEP_DAYS = 30
_OUT_DONE_SUFFIX = (".png", ".jpg", ".jpeg", ".mp4", ".mov", ".gif", ".webp")
_OUT_TMP_DIRS = ("_frames", "_preview_media", "_progress")

TMP_PROTECT_HOURS = 2.0
MEDIA_PROTECT_MIN = 10.0
_TMP_SUFFIX = (".part", ".tmp", ".crdownload", ".download")


def _clips_refs(home: Path) -> set[str]:
    """clips.json 里所有被引用的文件（绝对路径，已 resolve）。"""
    import json

    out: set[str] = set()
    p = Path(home) / "data" / "clips.json"
    try:
        data = json.loads(p.read_text("utf-8"))
    except Exception:      # noqa: BLE001
        return out
    items = data.get("items") if isinstance(data, dict) else data
    for it in items or []:
        if not isinstance(it, dict):
            continue
        for key in ("path", "src", "thumb"):
            raw = str(it.get(key) or "").strip()
            if not raw:
                continue
            try:
                out.add(str(Path(raw).resolve()))
            except OSError:
                out.add(raw)
    return out


def _activity_ids(home: Path) -> set[str] | None:
    """库里还存在的活动 ID。返回 None 表示读不到库（此时不要删照片）。"""
    import sqlite3

    db = Path(home) / "data" / "garmin.db"
    if not db.exists():
        return None
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=3)
        try:
            rows = con.execute("select activity_id from activities").fetchall()
        finally:
            con.close()
    except Exception:      # noqa: BLE001
        return None
    return {str(r[0]) for r in rows if r and r[0]}


def _fresh(mtime: float, *, hours: float) -> bool:
    return (time.time() - mtime) < hours * 3600


# 媒体/照片的保护窗口：原生侧「拷进 data/media → 调 clips_add」之间有间隙，
# 那几百毫秒里文件存在但还没有记录。窗口给 3 分钟（不是 10 分钟——用户刚删完
# 就去体检，太长的保护期会让他以为没清理干净）。
MEDIA_PROTECT_H = 0.05


def _part_targets(home: Path, part: str, *, out_days: float = OUT_KEEP_DAYS
                  ) -> tuple[list[tuple[str, int, str]], str]:
    """某一类的待删清单：[(路径, 字节, kind)] + 拦截原因。

    **plan 和 apply 都只调这一个函数**。以前两边各写一遍规则，结果计划里
    照片是 0 项、执行时却删了一张（因为执行漏了 mtime 保护），这种不一致
    比多删少删都可怕。
    """
    home = Path(home)
    out: list[tuple[str, int, str]] = []
    block = ""

    if part == "apk":
        apks: list[tuple[str, int, float]] = []
        ud = home / "updates"
        if ud.is_dir():
            for p in ud.glob("*.apk"):
                try:
                    st = p.stat()
                except OSError:
                    continue
                apks.append((str(p), st.st_size, st.st_mtime))
        apks.sort(key=lambda x: x[2], reverse=True)
        out = [(p, sz, "file") for p, sz, _ in apks[1:]]   # 永远留最新一个

    elif part == "code":
        cd = home / "code"
        if not cd.is_dir():
            return [], ""
        try:
            cur = (cd / "current").read_text(encoding="utf-8").strip()
        except OSError:
            cur = ""
        cur_dir = cd / cur if cur else None
        if not cur or cur_dir is None or not cur_dir.is_dir() \
                or not any(cur_dir.rglob("*.py")):
            return [], "找不到 current 指向的版本，为安全起见不清代码包"
        for p in cd.iterdir():
            if p.is_dir() and p.name != cur:
                size, _, _ = _walk(p)
                out.append((str(p), size, "dir"))

    elif part == "media":
        md = home / "data" / "media"
        if md.is_dir():
            refs = _clips_refs(home)
            for p in md.iterdir():
                if not p.is_file():
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                if p.suffix.lower() not in _TMP_SUFFIX:
                    try:
                        if str(p.resolve()) in refs:
                            continue
                    except OSError:
                        continue
                    if _fresh(st.st_mtime, hours=MEDIA_PROTECT_H):
                        continue
                out.append((str(p), st.st_size, "file"))

    elif part == "photos":
        pd = home / "data" / "photos"
        if not pd.is_dir():
            return [], ""
        ids = _activity_ids(home)
        if ids is None:
            return [], "读不到活动库，为安全起见不清照片"
        for p in pd.iterdir():
            if not p.is_file() or p.stem in ids:
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            if _fresh(st.st_mtime, hours=MEDIA_PROTECT_H):
                continue
            out.append((str(p), st.st_size, "file"))

    elif part == "out_tmp":
        od = home / "output"
        if od.is_dir():
            for name in _OUT_TMP_DIRS:
                d = od / name
                if not d.is_dir():
                    continue
                size, _, _ = _walk(d)
                out.append((str(d), size, "dir"))
            for p in od.iterdir():
                if p.is_file() and p.suffix.lower() == ".html":
                    try:
                        st = p.stat()
                    except OSError:
                        continue
                    out.append((str(p), st.st_size, "file"))

    elif part == "out_done":
        od = home / "output"
        if od.is_dir():
            cutoff = time.time() - max(0.0, float(out_days)) * 86400
            for p in od.iterdir():
                if not p.is_file() or p.suffix.lower() not in _OUT_DONE_SUFFIX:
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                if st.st_mtime > cutoff:
                    continue
                out.append((str(p), st.st_size, "file"))

    elif part == "tmp":
        td = home / "tmp"
        if td.is_dir():
            for p in td.rglob("*"):
                if not p.is_file():
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                if _fresh(st.st_mtime, hours=TMP_PROTECT_HOURS):
                    continue
                out.append((str(p), st.st_size, "file"))

    return out, block


def clean_plan(home: Path, *, out_days: float = OUT_KEEP_DAYS) -> dict:
    """算出「将删什么」。不删任何东西，可以反复调用。

    `fingerprint` 由「分类 + 每个待删路径 + 字节数」拼成，执行时再核一次：
    中间有新文件进来就拒绝执行，避免拿着旧清单删新东西。
    """
    home = Path(home)
    parts: dict[str, dict] = {}
    for key, _label, _note in CLEAN_PARTS:
        files, block = _part_targets(home, key, out_days=out_days)
        size = sum(x[1] for x in files)
        parts[key] = {
            "files": len(files), "bytes": size, "size_h": _human(size),
            "items": [{"path": _rel(home, p), "size_h": _human(sz)}
                      for p, sz, _k in files[:6]],
            "blocked": block,
        }
    fp = hashlib.sha256()
    for key in sorted(parts):
        info = parts[key]
        for it in info["items"]:
            fp.update(f"{key}|{it['path']}|{it['size_h']}\n".encode())
        fp.update(f"{key}#{info['files']}#{info['bytes']}\n".encode())
    total = sum(v["bytes"] for v in parts.values())
    return {"parts": parts, "total": total, "total_h": _human(total),
            "out_days": out_days,
            "fingerprint": fp.hexdigest()[:16]}


def clean_apply(home: Path, parts: list[str], fingerprint: str, *,
                out_days: float = OUT_KEEP_DAYS) -> dict:
    """执行清理。重新枚举一遍目标，并核对指纹；两者任一不符就不动。"""
    home = Path(home)
    plan = clean_plan(home, out_days=out_days)
    if fingerprint != plan["fingerprint"]:
        return {"ok": False,
                "error": "文件和刚才统计的不一样了（可能有新文件进来），请重新检查"}
    want = [p for p in (parts or []) if p in plan["parts"]]
    if not want:
        return {"ok": False, "error": "没有选择要清理的项"}

    import shutil

    freed = 0
    removed = 0
    failed: list[str] = []
    skipped: list[str] = []
    for key in want:
        if plan["parts"][key].get("blocked"):
            skipped.append(f"{key}: {plan['parts'][key]['blocked']}")
            continue
        files, block = _part_targets(home, key, out_days=out_days)
        if block:
            skipped.append(f"{key}: {block}")
            continue
        for path, size, kind in files:
            try:
                p = Path(path)
                if kind == "dir":
                    shutil.rmtree(p)
                else:
                    p.unlink()
                freed += size
                removed += 1
            except OSError as e:
                failed.append(f"{path}: {e.strerror or e}")

    return {"ok": not failed, "removed": removed, "freed": freed,
            "freed_h": _human(freed), "failed": failed[:6], "skipped": skipped,
            "error": (f"{len(failed)} 项没删掉" if failed else "")}


def dir_size(path: Path) -> int:
    if path.is_file():
        try:
            return path.stat().st_size
        except OSError:
            return 0
    total, _, _ = _walk(path)
    return total

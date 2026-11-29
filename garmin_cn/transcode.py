"""把上传的视频统一转成 1080p H.264 + faststart。

为什么必须转
------------
手机拍的是 4K **HEVC**：用户 2026-11-29 传的那条是 74 MB / 37 秒，而且
`moov` 在文件末尾。这带来两个硬问题：

1. **浏览器要下完整个文件才出第一帧**（moov 在尾部，播放器得先拿到索引）；
2. 部分安卓内核（夸克、微信 X5）**解不了 HEVC**。

两者在界面上是同一个表现——「导入了视频，但什么也看不到」。转成 H.264 +
faststart 之后是 20 MB 左右、秒开、全网可播。

为什么放后台
------------
2 核机器上把 4K HEVC 转 1080p 要 **2 分钟以上**（瓶颈是解 4K），上传接口
等不起。所以：上传立刻返回，线程池里转，转完 `os.replace` 原地替换。

安全约定
--------
* 先写 `<name>.tc.mp4`，成功才 replace —— 失败时原文件一字不动；
* 同时只跑一个（`_SEM`），两个人在传也不会把 CPU 吃干；
* 转完更新 `clips.json` 的 `dur/w/h` 和 `tc` 标记，页面据此显示「转码中/已就绪」。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from pathlib import Path

#: 转码参数。`veryfast` + crf24 + maxrate4M：37 秒 4K 出来约 18–22 MB，
#: 画质对「被 HUD 压暗的竖屏视频」足够；再往上加只会让用户多等。
VF = "scale='min(1080,iw)':-2"
ARGS = [
    "-c:v", "libx264", "-preset", "veryfast", "-crf", "24",
    "-maxrate", "4M", "-bufsize", "8M",
    "-profile:v", "high", "-level", "4.1", "-pix_fmt", "yuv420p",
    "-c:a", "aac", "-b:a", "128k",
    "-movflags", "+faststart",
]

#: 只有超过这个体积或者编码/封装不对才转。小文件转码纯属浪费时间。
MIN_BYTES = 8 * 1024 * 1024
SEM = threading.Semaphore(1)
_BUSY: set[str] = set()
_LOCK = threading.Lock()


def available() -> bool:
    return shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def _probe(path: Path) -> dict:
    """codec / 宽高 / moov 是否在前。探测失败返回空 dict（按「需要转」处理）。"""
    path = Path(path)
    out: dict = {}
    try:
        p = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=codec_name,width,height",
             "-of", "json", str(path)],
            capture_output=True, text=True, timeout=20)
        js = json.loads(p.stdout or "{}")
        st = (js.get("streams") or [{}])[0]
        out["codec"] = str(st.get("codec_name") or "")
        out["w"] = int(st.get("width") or 0)
        out["h"] = int(st.get("height") or 0)
    except Exception:      # noqa: BLE001 - 探测失败就当没有
        return {}
    try:
        head = path.open("rb").read(4096)
        out["moov_front"] = b"moov" in head
    except OSError:
        out["moov_front"] = False
    return out


def needs(path: Path) -> bool:
    """要不要转。`h264` + moov 在前 + 不太大，三条都满足就跳过。"""
    path = Path(path)          # 调用方常常传字符串（clips 里的 path 字段）
    if not path.is_file():
        return False
    try:
        if path.stat().st_size < MIN_BYTES:
            info = _probe(path)
            return bool(info) and (info.get("codec") != "h264"
                                   or not info.get("moov_front"))
    except OSError:
        return False
    info = _probe(path)
    if not info:
        return True
    if info.get("codec") != "h264":
        return True
    if not info.get("moov_front"):
        return True
    return path.stat().st_size > 40 * 1024 * 1024


def _mark(path: Path, state: str, **extra) -> None:
    """把状态写回 clips.json（按 path 匹配）。失败不影响转码本身。"""
    try:
        from . import appapi

        items = appapi._clips_read()
        hit = False
        for it in items:
            if str(it.get("path") or "") == str(path):
                it["tc"] = state
                it.update({k: v for k, v in extra.items() if v})
                hit = True
        if hit:
            appapi._clips_write(items)
    except Exception:      # noqa: BLE001
        pass


def run(path: Path, timeout: int = 900) -> dict:
    """同步转码（调用方负责放后台线程）。返回 {ok, bytes, error}。"""
    path = Path(path)
    if not available():
        return {"ok": False, "error": "服务器没有 ffmpeg"}
    tmp = path.with_suffix(path.suffix + ".tc.mp4")
    try:
        p = subprocess.run(
            ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
             "-i", str(path), "-vf", VF] + ARGS + [str(tmp)],
            capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        tmp.unlink(missing_ok=True)
        return {"ok": False, "error": "转码超时"}
    except Exception as e:     # noqa: BLE001
        tmp.unlink(missing_ok=True)
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    if p.returncode != 0 or not tmp.is_file() or tmp.stat().st_size < 1024:
        tmp.unlink(missing_ok=True)
        err = (p.stderr or "").strip().splitlines()
        return {"ok": False, "error": (err[-1] if err else "输出为空")[:200]}
    try:
        os.replace(tmp, path)                 # 同目录原子替换
    except OSError as e:
        tmp.unlink(missing_ok=True)
        return {"ok": False, "error": f"替换失败：{e}"}
    info = _probe(path)
    return {"ok": True, "bytes": path.stat().st_size,
            "w": info.get("w"), "h": info.get("h")}


def submit(path: Path) -> bool:
    """起后台线程转。同一个 path 重复提交会被忽略。返回是否真的排上了。"""
    path = Path(path)
    with _LOCK:
        key = str(path)
        if key in _BUSY:
            return False
        _BUSY.add(key)

    def _job() -> None:
        try:
            with SEM:                     # 同时只转一个
                _mark(path, "doing")
                r = run(path)
                if r.get("ok"):
                    _mark(path, "done", w=r.get("w"), h=r.get("h"))
                else:
                    _mark(path, "fail", tc_err=str(r.get("error") or "")[:120])
        finally:
            with _LOCK:
                _BUSY.discard(key)

    threading.Thread(target=_job, name="tc-" + path.name, daemon=True).start()
    return True


def status(path: Path) -> str:
    """页面用：`doing` / `done` / `fail` / `""`（没登记过状态）。"""
    path = Path(path)
    for it in _read():
        if str(it.get("path") or "") == str(path):
            return str(it.get("tc") or "")
    return ""


def _read() -> list[dict]:
    try:
        from . import appapi

        return appapi._clips_read()
    except Exception:      # noqa: BLE001
        return []

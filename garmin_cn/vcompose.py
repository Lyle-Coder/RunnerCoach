# -*- coding: utf-8 -*-
"""把「透明面板帧 + 原始视频」在服务端合成一条成片。

为什么不让浏览器直接出片
------------------------
浏览器里要拿到「第 t 秒的视频帧」，只能 `video.currentTime = t` 再
`drawImage`。这条路上有两个绕不开的坑（2026-11-30 用户连报三次画面卡顿）：

1. `seeked` 只代表定位完成，新一帧**还没被贴进 canvas**；
2. 视频元素只要不是"正常可见地在播"，部分内核干脆不上传视频纹理。

结果是 HUD 一帧一个样、视频区域却隔几百毫秒才换一次 —— 面板帧率正常、
画面卡顿。反过来，把**视频轨原封不动**交给 ffmpeg，把面板当成一层带 alpha
的图片序列叠上去，画面就一定是原片的帧率。

协议（面板帧怎么传）
--------------------
浏览器一帧一张 **WebP（带 alpha）**，按下面的小容器拼成一个请求体：

    [u32 LE 帧数][u32 LE 长度0][bytes0][u32 LE 长度1][bytes1] ...

不用 multipart：标准库没有解析器；不用 zip：浏览器侧要额外实现压缩。
WebP 本身带 alpha，比 PNG 小 3–8 倍（HUD 只有文字和线条，1080×1920 一帧
约 15–30 KB）。
"""
from __future__ import annotations

import json
import shutil
import struct
import subprocess
from pathlib import Path

#: 一帧下限/上限、总帧数上限、请求体上限——都是防呆，不是性能配置。
MIN_FRAME = 64
MAX_FRAME = 4 * 1024 * 1024
MAX_FRAMES = 6000            # 25fps 下 4 分钟
MAX_TOTAL = 300 * 1024 * 1024


def available() -> bool:
    return shutil.which("ffmpeg") is not None


def unpack(blob: Path, out_dir: Path) -> int:
    """把拼好的面板帧拆成 `00001.webp`、`00002.webp`…，返回帧数。

    任何一帧对不上就整包拒收（不写半套素材去喂 ffmpeg）：
    半套素材的表现是「成片比原片短」，比报错更难查。
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    data = Path(blob).read_bytes()
    if len(data) < 8:
        raise ValueError("面板数据太短")
    if len(data) > MAX_TOTAL:
        raise ValueError("面板数据过大")
    n, = struct.unpack_from("<I", data, 0)
    if not 1 <= n <= MAX_FRAMES:
        raise ValueError(f"帧数不合理：{n}")
    off = 4
    for i in range(n):
        if off + 4 > len(data):
            raise ValueError(f"第 {i + 1} 帧长度缺失")
        ln, = struct.unpack_from("<I", data, off)
        off += 4
        if not MIN_FRAME <= ln <= MAX_FRAME:
            raise ValueError(f"第 {i + 1} 帧长度不合理：{ln}")
        if off + ln > len(data):
            raise ValueError(f"第 {i + 1} 帧被截断")
        frame = data[off:off + ln]
        off += ln
        if frame[:4] != b"RIFF" or frame[8:12] != b"WEBP":
            raise ValueError(f"第 {i + 1} 帧不是 WebP")
        (out_dir / f"{i + 1:05d}.webp").write_bytes(frame)
    if off != len(data):
        raise ValueError("面板数据尾部有多余字节")
    return n


def _filters(w: int, h: int, landscape: bool) -> str:
    """视频铺进 w×h 画布的方式，和页面上 `drawVideo()` 保持一致。

    竖屏：cover 裁满；横屏：模糊放大铺底 + 完整画面 contain 居中。
    """
    cover = (f"scale={w}:{h}:force_original_aspect_ratio=increase,"
             f"crop={w}:{h},setsar=1")
    if not landscape:
        return f"[0:v]{cover}[base]"
    return (f"[0:v]split=2[bg][fg];"
            f"[bg]{cover},gblur=sigma=26,eq=brightness=-0.10[bg2];"
            f"[fg]scale={w}:{h}:force_original_aspect_ratio=decrease,setsar=1[fg2];"
            f"[bg2][fg2]overlay=(W-w)/2:(H-h)/2,format=yuv420p[base]")


def build_cmd(ffmpeg: str, video: Path, frames_pat: str, fps: float,
              out: Path, w: int = 1080, h: int = 1920,
              landscape: bool = False) -> list[str]:
    """拼 ffmpeg 命令。

    `-framerate` 给面板序列，输出帧率跟着**原始视频**走（overlay 以第一路
    为准），所以成片的帧率和原片一模一样——这正是用户要的"不卡"。

    不能加 `-shortest`：带上音轨复制时它会把输出砍到「29 帧」（实测 3 秒的
    片子只剩 1.16 秒），而 overlay 本来就会在面板帧用完后保持最后一帧
    （`eof_action=repeat`），时长自然跟着视频走。
    """
    fc = (_filters(w, h, landscape)
          + ";[base][1:v]overlay=0:0:format=auto,format=yuv420p[v]")
    return [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(video),
        "-framerate", ("%g" % float(fps)), "-i", frames_pat,
        "-filter_complex", fc,
        "-map", "[v]", "-map", "0:a?",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-maxrate", "8M", "-bufsize", "16M", "-pix_fmt", "yuv420p",
        "-c:a", "copy",
        "-movflags", "+faststart",
        str(out),
    ]


def compose(video: Path, frames_dir: Path, fps: float, out: Path,
            w: int = 1080, h: int = 1920, landscape: bool = False,
            timeout: int = 240) -> dict:
    """合成。返回 `{ok, bytes, error}`，不抛（调用方是 HTTP 处理器）。"""
    if not available():
        return {"ok": False, "error": "服务器没有 ffmpeg"}
    exe = shutil.which("ffmpeg") or "ffmpeg"
    pat = str(Path(frames_dir) / "%05d.webp")
    cmd = build_cmd(exe, video, pat, fps, out, w, h, landscape)
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        out.unlink(missing_ok=True)
        return {"ok": False, "error": "合成超时"}
    except Exception as e:        # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    if p.returncode != 0 or not out.is_file() or out.stat().st_size < 1024:
        err = (p.stderr or "").strip().splitlines()
        return {"ok": False, "error": (err[-1] if err else "输出为空")[:200]}
    return {"ok": True, "bytes": out.stat().st_size}


def probe_size(video: Path) -> tuple[int, int]:
    """读原视频的显示宽高（考虑旋转），页面据此决定面板画布比例。"""
    exe = shutil.which("ffprobe") or "ffprobe"
    try:
        p = subprocess.run(
            [exe, "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height:stream_side_data=rotation",
             "-of", "json", str(video)],
            capture_output=True, text=True, timeout=20)
        st = (json.loads(p.stdout or "{}").get("streams") or [{}])[0]
        w, h = int(st.get("width") or 0), int(st.get("height") or 0)
        for sd in st.get("side_data_list") or []:
            if abs(int(sd.get("rotation") or 0)) % 180 == 90:
                w, h = h, w
        return w, h
    except Exception:      # noqa: BLE001
        return 0, 0

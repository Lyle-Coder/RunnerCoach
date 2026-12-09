# -*- coding: utf-8 -*-
"""把「透明面板 + 原始视频」在服务端合成一条成片。

为什么不让浏览器直接出片
------------------------
浏览器里要拿到「第 t 秒的视频帧」，只能 `video.currentTime = t` 再
`drawImage`。这条路上有两个绕不开的坑（2026-11-30 用户连报三次画面卡顿）：

1. `seeked` 只代表定位完成，新一帧**还没被贴进 canvas**；
2. 视频元素只要不是"正常可见地在播"，部分内核干脆不上传视频纹理。

结果是 HUD 一帧一个样、视频区域却隔几百毫秒才换一次 —— 面板帧率正常、
画面卡顿。反过来，把**视频轨原封不动**交给 ffmpeg，把面板当成一层叠上去，
画面就一定是原片的帧率。

面板怎么传（两条 H.264 轨，而不是图片序列）
------------------------------------------
H.264 没有 alpha；而带 alpha 的 WebP **编码太慢**：1080×1920 实测约
190ms/帧，一段 40 秒的片子光编码就要三分钟（这正是"面板绘制很慢"的真凶，
画一帧只要 1–2ms）。所以拆成两条普通视频：

* `color.mp4`：面板画在**纯黑**上（等价于已经乘过 alpha 的颜色）；
* `mask.mp4` ：同一张面板压成灰度当遮罩（透明处黑、不透明处白）。

服务端 `alphamerge` 拿 mask 的亮度当 alpha，`unpremultiply` 还原成直通
alpha，再 `overlay` —— 逐像素等价于浏览器里的 alpha 混合，连半透明的压暗层
都对。两条轨都由浏览器**硬件 H.264 编码器**出，40 秒的片子 2–4MB。

协议
----
请求体是两段 mp4 直接拼：`[u32 lenColor][color][u32 lenMask][mask]`。
"""
from __future__ import annotations

import json
import shutil
import struct
import subprocess
from pathlib import Path

#: 每段 60MB、总量 120MB。面板只有文字和线条，正常几百 KB 到几 MB。
MAX_TRACK = 60 * 1024 * 1024
MAX_TOTAL = 120 * 1024 * 1024


def available() -> bool:
    return shutil.which("ffmpeg") is not None


def split_tracks(blob: Path, color_out: Path, mask_out: Path) -> tuple[int, int]:
    """拆出两条面板轨，返回各自字节数。

    只认 `ftyp` 开头——不是防坏人，是防**半截上传**：把一条半成品喂给 ffmpeg，
    出来的是「比原片短一截」的成片，比直接报错更难查。
    """
    data = Path(blob).read_bytes()
    if len(data) > MAX_TOTAL:
        raise ValueError("面板数据过大")
    outs = []
    off = 0
    for dst in (color_out, mask_out):
        if off + 4 > len(data):
            raise ValueError("面板数据缺少轨道长度")
        ln, = struct.unpack_from("<I", data, off)
        off += 4
        if not 1024 <= ln <= MAX_TRACK:
            raise ValueError(f"轨道长度不合理：{ln}")
        if off + ln > len(data):
            raise ValueError("轨道数据被截断")
        seg = data[off:off + ln]
        off += ln
        if seg[4:8] != b"ftyp":
            raise ValueError("轨道不是 mp4")
        Path(dst).write_bytes(seg)
        outs.append(len(seg))
    if off != len(data):
        raise ValueError("面板数据尾部有多余字节")
    return outs[0], outs[1]


def _base_chain(w: int, h: int, letterbox: bool) -> str:
    """视频铺进 w×h 画布的方式，和页面 / 原生编码器是同一条判断。

    画布方向已经跟着素材走（横拍→1920x1080，竖拍→1080x1920），**同向就 cover
    铺满**；只有素材比例和画布差得多（4:3、2.35:1 这类）才留边——那点差别下
    cover 会裁掉一大块，不如「虚化铺底 + 完整画面居中」。
    """
    cover = (f"scale={w}:{h}:force_original_aspect_ratio=increase,"
             f"crop={w}:{h},setsar=1")
    if not letterbox:
        return f"[0:v]{cover}[base]"
    return (f"[0:v]split=2[bg][fg];"
            f"[bg]{cover},gblur=sigma=26,eq=brightness=-0.10[bg2];"
            f"[fg]scale={w}:{h}:force_original_aspect_ratio=decrease,setsar=1[fg2];"
            f"[bg2][fg2]overlay=(W-w)/2:(H-h)/2,format=yuv420p[base]")


def build_cmd(ffmpeg: str, video: Path, color: Path, mask: Path, out: Path,
              w: int = 1080, h: int = 1920, letterbox: bool = False) -> list[str]:
    """拼 ffmpeg 命令。

    输出帧率跟着**原始视频**走（overlay 以第一路为准），所以成片帧率和原片
    一模一样——这正是用户要的"不卡"。

    不能加 `-shortest`：带音轨复制时它会把输出砍短（实测 3 秒的片子只剩
    29 帧），而 overlay 本来就会在面板用完后保持最后一帧（`eof_action=repeat`）。
    """
    fc = (_base_chain(w, h, letterbox)
          + ";[2:v]format=gray[mask];"
          + "[1:v][mask]alphamerge,unpremultiply=inplace=1[panel];"
          + "[base][panel]overlay=0:0:format=auto,format=yuv420p[v]")
    return [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(video),
        "-i", str(color),
        "-i", str(mask),
        "-filter_complex", fc,
        "-map", "[v]", "-map", "0:a?",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-maxrate", "8M", "-bufsize", "16M", "-pix_fmt", "yuv420p",
        "-c:a", "copy",
        "-movflags", "+faststart",
        str(out),
    ]


def compose(video: Path, color: Path, mask: Path, out: Path,
            w: int = 1080, h: int = 1920, letterbox: bool = False,
            timeout: int = 240) -> dict:
    """合成。返回 `{ok, bytes, error}`，不抛（调用方是 HTTP 处理器）。"""
    if not available():
        return {"ok": False, "error": "服务器没有 ffmpeg"}
    exe = shutil.which("ffmpeg") or "ffmpeg"
    cmd = build_cmd(exe, video, color, mask, out, w, h, letterbox)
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

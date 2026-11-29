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
import sys
import threading
import time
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


def submit(path: Path, detach: bool = False, home: Path | str = "") -> bool:
    """起后台任务转。同一个 path 重复提交会被忽略。返回是否真的排上了。

    `detach=True` 用于**网页上传**这条路：那里 `clips_upload` 是跑在
    `api_worker.py` 这个短命子进程里的，函数一 return 进程就退，守护线程
    跟着一起死——表现是「上传成功、转码永远没开始」（2026-11-29 用户报
    「看不到任何内容」，两个 4K HEVC 素材停在 60 MB、clips.json 里连
    `tc: doing` 都没写上）。所以改成**另起一个脱离会话的进程**去转，
    父进程退不退都不影响。
    """
    path = Path(path)
    with _LOCK:
        key = str(path)
        if key in _BUSY:
            return False
        _BUSY.add(key)
    # 先同步写一次状态：等到子线程里再写，短命进程可能已经退出了。
    # 页面据此显示「转码中」，而不是一条黑屏 + 一句「还没解出画面」。
    # `home` 有值时**不能在这里写**：调用方（网页主进程）的 `GARMIN_HOME`
    # 不是这个用户的，`appapi.CLIPS` 在 import 时就定死了——在这里写会
    # 静默写到别人的目录（子进程一开始会自己写一次，够用）。
    if not home:
        _mark(path, "doing")
    if detach and _can_detach():
        try:
            env = os.environ.copy()
            env.setdefault("PYTHONPATH", str(ROOT))
            env["PYTHONUNBUFFERED"] = "1"
            # `GARMIN_HOME` 决定 clips.json 在哪：调用方（网页主进程）的环境里
            # 没有它，不显式传进去的话子进程会写到服务器自己的默认目录，
            # 转完的文件对不上任何一个用户。
            if home:
                env["GARMIN_HOME"] = str(home)
            log = path.parent / (path.name + ".tc.log")
            fh = log.open("ab")                  # 子进程的输出留档，失败能查
            try:
                subprocess.Popen(
                    [sys.executable, "-c",
                     "import sys;sys.exit(__import__('garmin_cn.transcode',"
                     "fromlist=['x']).worker_main())", str(path)],
                    cwd=str(ROOT), env=env, stdin=subprocess.DEVNULL,
                    stdout=fh, stderr=fh, start_new_session=True,
                    close_fds=True)
            finally:
                fh.close()                       # 句柄给子进程了，父进程可以关
            return True
        except Exception:      # noqa: BLE001 - 起不来就退回线程，别丢任务
            pass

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


# --------------------------------------------------------------------------
# 脱离会话的转码进程（服务器）
# --------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent.parent
#: 同一个数据目录里同时只跑一个 ffmpeg（2 核机器，两个 4K 解码会把整机拖死）。
LOCK_NAME = ".tc.lock"


def _can_detach() -> bool:
    """这台机器能不能「另起进程」干活。

    安卓（Chaquopy）里 `sys.executable` 不是一个真能 exec 的二进制，fork
    出来的解释器也不可靠，所以那边一律走线程——App 的进程本来就不短命。
    """
    if os.environ.get("RC_TC_THREAD"):        # 调试/兜底开关
        return False
    if os.name != "posix":                    # Windows 开发机：没有 flock
        return False
    if hasattr(sys, "getandroidapilevel"):
        return False
    if "ANDROID_ROOT" in os.environ or "ANDROID_DATA" in os.environ:
        return False
    exe = sys.executable or ""
    return bool(exe) and os.path.isfile(exe)


class _xlock:
    """跨进程串行化（`flock`）。拿不到就等着——排队比并行安全。

    进程被 kill 时内核会自动释放 flock，不会留下「永远锁住」的锁文件，
    这也是没用 PID 文件的原因。
    """

    def __init__(self, media_dir: Path, timeout: float = 1800.0):
        self.path = Path(media_dir) / LOCK_NAME
        self.timeout = timeout
        self.fh = None

    def __enter__(self) -> "_xlock":
        try:
            import fcntl                      # 只有 POSIX 有；Windows 开发机走线程
        except ImportError:
            return self
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.fh = self.path.open("a+")
        except OSError:
            return self
        end = time.time() + self.timeout
        while True:
            try:
                fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except OSError:
                if time.time() >= end:
                    return self           # 等超了也照跑：宁可慢，别不转
                time.sleep(1.5)

    def __exit__(self, *exc) -> None:
        if self.fh is not None:
            try:
                self.fh.close()           # 关句柄即释放 flock
            except OSError:
                pass


def sweep_stale(media_dir: Path, hours: float = 2.0) -> int:
    """清掉转码被中途打断留下的半成品（`.tc.mp4`），返回删了几个。

    进程被 kill（重启服务、OOM）时 `run()` 里的清理跑不到，半成品会一直
    躺在 `data/media/` 里。留着不会出错（不会被登记），但白占几百 MB。
    """
    n = 0
    try:
        for fp in Path(media_dir).glob("*.tc.mp4"):
            try:
                if time.time() - fp.stat().st_mtime > hours * 3600:
                    fp.unlink()
                    n += 1
            except OSError:
                pass
    except OSError:
        pass
    return n


def worker_main(argv: list[str] | None = None) -> int:
    """脱离会话的转码进程入口：`python -c "...worker_main()" <视频路径>`。"""
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        return 2
    path = Path(args[0])
    if not path.is_file():
        return 2
    sweep_stale(path.parent)
    _mark(path, "doing")          # 排队等锁的时候也先挂上「转码中」
    with _xlock(path.parent):
        r = run(path)
    if r.get("ok"):
        _mark(path, "done", w=r.get("w"), h=r.get("h"))
        # 转成功了就把日志删掉：`data/media/` 里只该有素材本身
        try:
            (path.parent / (path.name + ".tc.log")).unlink(missing_ok=True)
        except OSError:
            pass
    else:
        _mark(path, "fail", tc_err=str(r.get("error") or "")[:120])
    return 0 if r.get("ok") else 1


def sweep_all(users_root: Path) -> int:
    """把「还没转完」的视频都补上，返回排了几个。

    服务重启会把在转的 ffmpeg 一起干掉（systemd 默认杀整个 cgroup），
    素材就永远停在 `tc: doing`。启动时扫一遍比让用户自己发现更好：
    `fail` 不重排（那是真转不了，重试只是烧 CPU），`done` 跳过。
    """
    n = 0
    if not available():
        return 0
    for cf in sorted(Path(users_root).glob("*/data/clips.json")):
        try:
            items = json.loads(cf.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(items, dict):
            items = items.get("items") or []
        for it in items:
            if str(it.get("kind") or "") != "video":
                continue
            if str(it.get("tc") or "") in ("done", "fail"):
                continue
            p = Path(str(it.get("path") or ""))
            if p.is_file() and needs(p) and submit(
                    p, detach=True, home=cf.parent.parent):
                n += 1
    return n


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

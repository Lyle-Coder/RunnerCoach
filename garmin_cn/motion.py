"""动态轨迹回放：竖版 1080×1920，可播放、可拖、可逐帧导出。

为什么是网页而不是直接出视频
----------------------------
成片要逐帧渲染：1080×1920 一帧在 Python 里用 `pngutil` 画（纯标准库）得几十
毫秒到上百毫秒，1350 帧就是十几分钟，而且之后改一版颜色要重画一遍。放到浏览器
里用 canvas 画，同样的画面 60fps，改样式即时可见；要 MP4 时用同一套 `seek()`
逐帧截图再合，两套出口一套代码。

底图为什么只取一张
------------------
`basemap` 走的是高德**静态图**（Web 服务 Key，5000 次/日）。逐帧取图不可能，
所以整体只取一张全览图，用 canvas 缩放做「镜头推近」。静态图 size 上限 1024。
以前按 540×960 请求、`scale=2` 拿回 1080×1920，正好等于画布尺寸；为了把轨迹
凑到画幅 66% 只能把底图整体放大（k 最高 1.5），放大 37% 后路名又大又糊。
2027-01-02 改按 576×1024 请求 → 位图 1152×2048，比画布四边多一圈（水平 72 px、
垂直 128 px）：底图不必再放大就盖满画布，`_view_fit` 的放大上限降到 1.10。

坐标
----
轨迹是 WGS-84，底图是 GCJ-02，投影全部交给 `basemap.to_px()`（内部纠偏），
这里只把 BASE 像素乘 2 变成**底图位图像素**（1152×2048）。**不要在 JS 里重算
投影**，否则两套实现迟早错开。
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import subprocess
from pathlib import Path

from . import basemap, clip as clip_mod, photo as photo_mod, route as route_mod
from .metrics import num

W, H = 1080, 1920

# `data/` 下能通过 http 放行的子目录（与 serve._data 的白名单保持一致）
_WEB_RE = re.compile(r"(basemaps|media|motion_cache|thumbs)/"
                     r"[A-Za-z0-9._-]+\.(png|jpg|jpeg|mp4|mov|m4v)")


def _web_url(path: str) -> str:
    """本机绝对路径 → 同源 URL；不在 `data/` 下就原样返回。

    桌面用 file:// 打开播放器，绝对路径能直接加载；但 App 里页面是
    `http://127.0.0.1:port/xxx.html`，绝对路径会被当成 URL 路径——
    真机上 `base` 是 `/data/user/0/<包名>/files/data/basemaps/x.png`，
    服务端白名单只认 `/data/basemaps/...`，于是 404，底图加载不出来，
    页面 `ready` 永远是 false，导出直接静默返回（表现为一直 0 帧）。
    """
    if not path:
        return path
    try:
        rel = Path(str(path)).resolve().relative_to(
            (basemap.ROOT / "data").resolve()).as_posix()
    except (ValueError, OSError):
        return path
    return "/data/" + rel if _WEB_RE.fullmatch(rel) else path
# 静态图按 576×1024 请求 + scale=2 → 位图 1152×2048，比画布 1080×1920 四边
# 各多一圈余量。坐标系统一为「位图像素」：to_px() 返回 BASE 坐标（576×1024），
# ×2 就是位图像素；`bakeBase` 把整张位图画进 [dx, dx+1152*k]×[dy, dy+2048*k]。
BASE_W, BASE_H = 576, 1024
PAD = 44                 # 取景内边距（BASE 坐标系，仍按旧 540×960 口径）
FIT_W, FIT_H = 452, 872  # `_fit_zoom` 适配上限（BASE）= 画布口径 904×1744
MOTION_REV = 4           # rev4：zoom=17 底图改 scale=1（修 scale=2 被封顶 zoom16 的 2× 错位）
# 同 brief：数据目录跟 GARMIN_HOME，不用 __file__（代码包会让它偏到下载目录）
ROOT = (Path(os.environ["GARMIN_HOME"]).expanduser()
        if os.environ.get("GARMIN_HOME") else Path(__file__).resolve().parent.parent)
ACCENT = "#34D399"       # 与一图流同一支绿
INK = "#0B0F14"

# 单张照片在成片里停留的秒数（对 45 秒成片来说约 3 秒 × 张数）
PHOTO_HOLD = 3.0


# ------------------------------------------------------------------ 取景 / 底图
def _fit_zoom(track: list[list[float]]) -> int:
    """选一个能把整条轨迹装进画幅的最大 zoom（整数档）。

    适配上限是固定的 452×872 BASE（= 904×1744 位图像素），不跟着请求尺寸
    变大：zoom 只决定路的密度，轨迹在画布上占多大由 `_view_fit` 定。
    """
    aw, ah = FIT_W, FIT_H
    for z in range(basemap.MAX_ZOOM, 3, -1):
        bw, bh = basemap._span(track, z)
        if bw <= aw and bh <= ah:
            return z
    return 4


def meta_of(track: list[list[float]]) -> dict:
    """固定取景：中心取外框中心，zoom 由 `_fit_zoom` 定，不做 s<1 的回缩。

    不用 `basemap.fit()` 是因为它为了让轨迹撑满画幅会「深一档再缩回」，回缩后
    请求尺寸 w/s 会超过静态图 1024 的上限，9:16 尤其明显（960/0.8=1200）。
    这里宁可留白，也不要请求失败。
    """
    pts = basemap._gcj(track)
    lons = [p[0] for p in pts]
    lats = [p[1] for p in pts]
    return {
        "fit": "motion", "rev": MOTION_REV,
        "center": [round((min(lons) + max(lons)) / 2, 6),
                   round((min(lats) + max(lats)) / 2, 6)],
        "zoom": _fit_zoom(track), "w": BASE_W, "h": BASE_H, "s": 1.0,
        "frame": [W, H], "pad": PAD,
    }


def _fit_key(meta: dict, npts: int) -> str:
    """取景指纹：换成别的隐私档位 / 轨迹更新 / 取景算法改版，都必须换底图。

    以前缓存文件名只有 `motion-<activity_id>.png`，而 App 默认档位是
    `trim`（首尾各裁 200 m）。同一条活动先用「不脱敏」生成过一次，缓存的
    就是**完整轨迹**的 zoom；之后用默认档生成，轨迹被裁短了，却仍拿那张
    底图和它的 meta 来投影 —— 轨迹缩在画面一角，看起来就是「底图缩放错了」。
    两种档位的取景中心、zoom 都不同，把它们编进文件名就再也不会串。
    """
    raw = (f"rev{meta['rev']}|{meta['center'][0]:.6f},{meta['center'][1]:.6f}"
           f"|z{meta['zoom']}|{meta['w']}x{meta['h']}|pad{meta['pad']}"
           f"|frame{meta['frame'][0]}x{meta['frame'][1]}|n{npts}")
    return hashlib.sha1(raw.encode("ascii")).hexdigest()[:10]


def ensure_basemap(track: list[list[float]], ident: str) -> dict | None:
    """取底图（带缓存）。没有 Key 或接口失败返回 None，调用方回落到纯色底。

    缓存必须跟着**这次的取景**走：命中时逐个核对 center / zoom / 画幅，
    旧版本留下的 `motion-<id>.png` 因为文件名不带指纹，自然不再被读取。
    """
    if len(track) < 2:
        return None
    # GARMIN_MAP=0：与活动图/看板同一个开关，demo 出图与 README 截图靠它
    # 保证「一条地图请求都不发」——底图是真实地图图块，不该出现在演示素材里。
    if os.environ.get("GARMIN_MAP", "1") == "0":
        return None
    meta = meta_of(track)
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", str(ident))[:48]
    cache = basemap.CACHE / f"motion-{safe_id}-{_fit_key(meta, len(track))}.png"
    meta_f = cache.with_name(cache.stem + ".json")
    if cache.exists() and cache.stat().st_size > 1024 and meta_f.exists():
        try:
            old = json.loads(meta_f.read_text("utf-8"))
            same = (old.get("fit") == "motion" and old.get("rev") == MOTION_REV
                    and old.get("frame") == meta["frame"]
                    and old.get("center") == meta["center"]
                    and old.get("zoom") == meta["zoom"]
                    and old.get("w") == meta["w"] and old.get("h") == meta["h"]
                    and old.get("pad") == meta["pad"])
            if same:
                return {"png": cache, "meta": old}
        except (OSError, ValueError):
            pass
    k = basemap.key()
    if not k:
        return None
    meta["region"] = basemap.regeo(meta["center"][1], meta["center"][0])
    import urllib.request

    url = basemap.static_url(meta, k)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=25) as resp:
            data = resp.read()
    except Exception:
        return None
    if not data.startswith(b"\x89PNG"):
        return None
    basemap.CACHE.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(data)
    meta_f.write_text(json.dumps(meta, ensure_ascii=False, indent=1) + "\n", "utf-8")
    return {"png": cache, "meta": meta}


# ------------------------------------------------------------------ 缩略图
def _shoot(html: Path, png: Path, w: int, h: int) -> Path | None:
    """调浏览器截一张精确尺寸的 PNG（视口比 window-size 少 95px，裁掉）。"""
    from .card import _find_browser

    browser = _find_browser()
    if not browser:
        return None
    png.parent.mkdir(parents=True, exist_ok=True)
    if png.exists():
        png.unlink()
    subprocess.run([
        browser, "--headless=new", "--disable-gpu", "--hide-scrollbars",
        "--force-device-scale-factor=1", "--allow-file-access-from-files",
        f"--window-size={w},{h + 95}", f"--screenshot={png}",
        html.resolve().as_uri(),
    ], capture_output=True, timeout=90)
    if not png.exists():
        return None
    try:
        from .pngutil import crop_height

        crop_height(png, h)
    except Exception:
        pass
    return png


def visible_size(ph: dict, max_w: int = 1200) -> tuple[int, int]:
    """照片的「视觉」尺寸：Orientation 5~8 是 90° 旋转，宽高要对调。"""
    w = num(ph.get("w")) or 1200
    h = num(ph.get("h")) or 900
    o = int(ph.get("orientation") or 1)
    if o in (5, 6, 7, 8):
        w, h = h, w
    k = min(max_w / w, 1.0)
    return max(int(w * k), 1), max(int(h * k), 1)


def make_thumb(src: Path, dst: Path, ph: dict, max_w: int = 1200) -> Path | None:
    """把 4 MB / 4096px 的原图缩成播放用的缩略图。

    不缩的话每次截图都要重新解一张 4096×2304 的 JPEG——逐帧导出时这是
    主要耗时，且 10 张常驻内存要几百 MB。
    """
    if dst.exists() and dst.stat().st_size > 1024:
        return dst
    dst.parent.mkdir(parents=True, exist_ok=True)
    w, h = visible_size(ph, max_w)
    tmp = dst.with_suffix(".html")
    tmp.write_text(
        '<!doctype html><meta charset="utf-8">'
        '<style>html,body{margin:0;padding:0;background:#000;overflow:hidden}'
        f'img{{width:{w}px;height:{h}px;object-fit:cover;display:block}}</style>'
        f'<img src="{Path(src).resolve().as_uri()}">', encoding="utf-8")
    got = _shoot(tmp, dst, w, h)
    try:
        tmp.unlink()
    except OSError:
        pass
    return got


# ------------------------------------------------------------------ 数据打包
CLIP_LEAD = 0.0         # 素材延迟起播的秒数：0 = 卡片一出现就播
                        # 原来是 0.15（怕"贴脸突然有声"），但那会让停留必须多留 0.15s
                        # 收尾，总时长就对不上「30s + 素材总长」的要求了。
RAMP = 0.70             # 每处素材「停住」前后各 0.7s 加减速（播放秒）
# 纯照片点的停留：单张最多 2.8s；一簇多张时每张 1.2s（上限 6s）。
PHOTO_HOLD_MAX = 2.8
PER_SHOT_S = 1.2
PHOTO_HOLD_MAX_CAP = 6.0
# 上限只是防呆，不是裁剪。素材要「完整插入」：视频按自身时长整段播完，
# 所以这里的上限必须 ≥ clip.py 的 MAX_VIDEO_SEC，否则长视频会被截断播放
# （页面时长标签写的是原时长，实际只播了前面一段，两边对不上）。
HOLD_MIN, HOLD_MAX = 0.6, 3600.0

# 素材与活动时间窗的容差（秒）。
# 口径不是「严格落在活动时段内」，而是「必须是**同一次活动附近**的素材」：
# 差几小时的素材照旧保留（贴到最近一端，用户加的东西不许凭空消失），
# 但差好几天的——上一次跑步/上一次比赛加的视频还留在素材库里——
# 必须剔除，否则会被贴到这次活动两端，看着像放错了片子。
CLIP_TOL_PRE_S = 24 * 3600.0    # 活动开始前 24 小时
CLIP_TOL_POST_S = 24 * 3600.0   # 活动结束后 24 小时
# 时间落在活动前后这个范围内才算「同一次活动、只是拍早/拍晚了几分钟」，
# 超出就说明它记的是下载/转发时间，不能贴到端点（见 `_mark_vague_times`）。
CLIP_VAGUE_S = 2 * 3600.0
# 与 `photo.match` 的默认窗口一致：只有落进这个窗口的时区偏移才算「救得回来」。
# 两者口径必须相同，否则这里判「能救」、那边判「救不了」，素材就被贴到端点堆着了。
CLIP_TZ_PRE_S, CLIP_TZ_POST_S = 300.0, 900.0


def _timeline_total(play: float, photos: list[dict]) -> float:
    """页面时间轴的真实总时长，算法必须与 JS 里的 `TL` / `holdsSum` 逐字一致。

    总时长 = 巡航预算 + 素材停留。素材停留是**额外叠加**的，不挤占 `play`：
    30 秒巡航 + 视频素材总长 + 3 秒 × 图片素材数。

    App 靠这个数算要渲染多少帧，算小了片子尾巴会被截掉（素材越多截得越狠）。
    """
    holds = 0.0
    plain = []
    for ph in photos:
        clip = ph.get("clip")
        if clip:
            holds += max(HOLD_MIN, min(HOLD_MAX, float(clip.get("dur") or 0)))
        else:
            plain.append(ph)
    if plain:
        base = min(PHOTO_HOLD_MAX, max(1.0, play * 0.40 / len(plain)))
        for ph in plain:
            # 一簇里有多张照片时按张数给停留，否则 10 张挤在 2.8 秒里一闪而过
            holds += max(base, min(PHOTO_HOLD_MAX_CAP,
                                   PER_SHOT_S * max(1, len(ph.get("shots") or []))))
    # 加减速本身也占播放时间。素材多到「光加减速就超过 play」时，巡航被压成 0，
    # 总长以加减速兜底 —— 对应页面里那条 build(8000) 的退化分支。
    return max(play, 2 * RAMP * len(photos)) + holds


_CLIP_STAMP_RE = re.compile(
    r"(\d{4})[-_]?(\d{2})[-_]?(\d{2})[T _-]?(\d{2})[-_:.]?(\d{2})")


def _clip_order_key(c: dict) -> tuple:
    """素材排序键：优先文件名里的日期（`VID_20261103_180036`），其次文件时间。

    相机/相册导出的名字里基本都带拍摄时刻，转发或剪辑过的没有，就退回文件
    修改时间，都没有则保持原顺序（键相同，排序稳定）。
    """
    name = str(c.get("name") or Path(str(c.get("path") or "")).name)
    m = _CLIP_STAMP_RE.search(name)
    if m:
        return (0, "".join(m.groups()))
    p = Path(str(c.get("path") or ""))
    try:
        return (1, "%013d" % int(p.stat().st_mtime))
    except OSError:
        return (2, "0")


# 拍摄时间映射：素材像「赛前、赛中、赛后」那样跨了几个小时，而活动本身只有
# 一小时——真实时间→活动时间轴必须压缩，否则只有两条烂路可走：贴到端点
# （一多就全堆在终点连播）或置空均布（位置和顺序都变成估的）。
# 映射后两端各留 CLIP_FIT_EDGE，别和起终点的标注挤在一起。
CLIP_FIT_EDGE = 0.02


def _fit_clip_times(clips: list[dict], t0_ms: int, act_dur: float,
                    pre_s: float, post_s: float) -> int:
    """把**落在活动窗口外**的拍摄时间按比例收进活动时间轴，返回改了几张。

    窗口内的素材一张都不动——真实时间最准，跟着 GPS/轨迹走就是对的。
    只有窗外那部分（赛前很久、赛后很久）需要处理，否则它们会被
    `clamp_ends` 全贴到端点，一堆照片就全堆在起点/终点。

    映射是**分段**的：
    * 赛前段 `[lo, -pre_s]`   → `[0, a]`
    * 窗口段 `[-pre_s, dur+post_s]` → `[a, b]`（保持原有相对位置）
    * 赛后段 `[dur+post_s, hi]` → `[b, dur]`
    这样活动内的照片位置不变，窗外的按时间顺序在两端的小区间里排开。
    """
    timed = [c for c in clips if c.get("t_utc")]
    if not timed or not t0_ms or act_dur <= 0:
        return 0

    def _rel(c: dict) -> float:
        return (float(c["t_utc"]) - float(t0_ms)) / 1000.0

    # 先做整时区归一：视频的 creation_time 常把本地时间当 UTC 写，差 8/9 小时。
    # **只对视频**做：照片的 EXIF / 相册日期本身就是准确的本地时间，硬套
    # 「+8 小时能落进窗口」会把「早上 10:05」改成「18:05」，反而把顺序弄反
    # （10:05 的照片排到 17:20 后面）。照片一律只走后面的分段映射。
    for c in timed:
        if (c.get("kind") or "").lower() != "video":
            continue
        rel = _rel(c)
        if -pre_s <= rel <= act_dur + post_s:
            continue
        for h in (8, -8, 9, -9):
            if -pre_s <= rel - h * 3600 <= act_dur + post_s:
                c["t_utc"] = int(float(c["t_utc"]) - h * 3600 * 1000)
                break

    lo_in, hi_in = -pre_s, act_dur + post_s
    rels = [_rel(c) for c in timed]
    if all(0 <= r <= act_dur for r in rels):
        return 0                      # 全在活动时段内，保持真实时间
    lo, hi = min(rels), max(rels)

    def _map(rel: float) -> float:
        # 活动时段内**原样保留**：活动期间拍的照片，真实时间就是最准的锚点，
        # 一点都不许挪；只有两端（赛前很久 / 赛后很久，以及前后容差里的
        # 几分钟）压到端点附近的小区间里。
        if 0 <= rel <= act_dur:
            return rel
        if rel < 0:
            room = min(pre_s, act_dur * CLIP_FIT_EDGE)
            if lo >= 0:
                return 1.0
            # 至少留 1 秒：贴在 0 秒会让光点从轨道中间跳回起点
            return max(1.0, room * (rel - lo) / (0 - lo))
        # 赛后：`[dur, hi]` → `[dur - room, dur]`（终点附近，按先后排开）
        room = min(post_s, act_dur * CLIP_FIT_EDGE)
        if hi <= act_dur:
            return act_dur
        return (act_dur - room) + room * (rel - act_dur) / (hi - act_dur)

    changed = 0
    for c in timed:
        rel = _rel(c)
        if 0 <= rel <= act_dur:
            continue                  # 活动时段内一张都不动
        c["t_utc"] = int(float(t0_ms) + _map(rel) * 1000)
        c["approx"] = True
        c["t_fit"] = True
        changed += 1
    return changed


def _mark_vague_times(clips: list[dict], t0_ms: int, act_dur: float) -> None:
    """把「时间不像拍摄时间」的素材的 `t_utc` 清掉，交给 `_spread_clips` 铺开。

    判断标准：离活动前后超过 `CLIP_VAGUE_S`（2 小时），且整时区偏移（±8/±9h）
    也救不回来。这种多半是下载/转发/剪辑时被重写成「当天几点几分」的时间，
    不是拍摄时刻。留着它会被 `clamp_ends` 硬贴到起点或终点——几段全堆在 0 秒，
    光点就会从轨道中间跳回起点，看着像路径「跑出去又回来」。
    """
    for c in clips:
        t_utc = c.get("t_utc")
        if not t_utc:
            continue
        rel = (float(t_utc) - float(t0_ms)) / 1000.0
        if -CLIP_VAGUE_S <= rel <= act_dur + CLIP_VAGUE_S:
            continue
        if any(-CLIP_TZ_PRE_S <= rel - h * 3600 <= act_dur + CLIP_TZ_POST_S
               for h in (8, -8, 9, -9)):
            continue                  # 差一个时区，photo.match 里会修正
        c["t_utc"] = None
        c["approx"] = True


def _spread_clips(clips: list[dict], rt: dict) -> list[dict]:
    """给没有拍摄时间的素材补一个位置，均匀铺在活动区间里。

    用户从相册随手加一段素材，文件里往往既没有可信时间也没有 GPS
    （转发来的图、截屏、剪辑过的视频，元数据都被剥掉了）。
    `photo.match` 会以「没有拍摄时间」把它们全部丢掉，表现就是
    「加了素材，回放里却什么都没有」。这里按数量均匀铺开，
    宁可位置不准，也别让人以为功能坏了。

    **铺设前必须先排序**：批量选视频时相册返回的是倒序（最新在前），
    直接按列表顺序铺会把后发生的铺到先发生的之前，回放里就成了
    「明明后拍，却先出现」。
    """
    if not clips or not rt.get("n"):
        return clips
    t0 = rt.get("t0")
    span = float((rt.get("t") or [0])[-1] or 0)
    if not t0 or span <= 0:
        return clips
    miss = [c for c in clips if c.get("t_utc") is None]
    if not miss:
        return clips
    miss.sort(key=_clip_order_key)
    # 按文件名里的时刻排完序后**均布全程**。
    # 不要只排在「最后一个可信素材之后」：那会让所有没时间的照片全压在终点，
    # 一多就在片尾连播，看着像「照片都堆在终点」。均布至少让它们分散在整段
    # 活动里，位置仍标注为近似。
    n = len(miss)
    for i, c in enumerate(miss):
        c["t_utc"] = int(t0 + span * 1000.0 * (i + 1) / (n + 1))
        c["approx"] = True
    return clips


def _pos_of(rt: dict, pts: list, g: dict) -> tuple[float, float]:
    """素材点在画布上的坐标。

    优先用 `photo.match` 吸附到的**轨迹点下标**（`g["i"]`）——那是「拍摄时刻
    附近 + GPS」共同定出来的位置；没有下标才退回按 t 插值。以前这里一律按
    t 插值，等于把吸附结果又丢掉：照片标注在「时间对应的位置」，和实际拍摄
    处差几十米甚至另一圈，弹出时机也和标注点对不上。
    """
    i = g.get("i")
    if isinstance(i, int) and 0 <= i < len(pts):
        return pts[i]
    return _xy_at(rt, pts, g["t"])


def _forward_only(rt: dict, pts: list, photos: list[dict]) -> int:
    """让素材沿轨迹**只前进不后退**，返回修正了几个点。

    锚点时间可能来自不可信来源（时区差、下载时间、文件名兜底），排序后
    仍可能落回更早的里程上；播放时就是「先冲出去、再退回来」。累计里程
    只增不减，回退一定是锚点错了：把时间推到上一个点之后、按新时间重取位置。
    """
    t = rt.get("t") or []
    d = rt.get("d") or []
    if not t or not d or len(pts) != len(t):
        return 0
    import bisect

    fixed = 0
    prev_t, prev_d = -1.0, -1.0
    for p in photos:
        if p["d"] < prev_d - 1.0:
            nt = min(max(prev_t + 1.0, p["t"]), float(t[-1]))
            i = min(max(bisect.bisect_left(t, nt), 0), len(t) - 1)
            p["t"] = round(nt, 1)
            p["d"] = round(float(d[i]), 1)
            p["i"] = i
            x, y = _pos_of(rt, pts, p)
            p["x"], p["y"] = round(x, 1), round(y, 1)
            fixed += 1
        prev_t, prev_d = p["t"], p["d"]
    return fixed


def build_payload(row: dict, detail: dict, photos: list[dict] | None = None,
                  *, clips: list[dict] | None = None, thumb_dir: Path | None = None,
                  clip_cache: Path | None = None, duration: float = 45.0,
                  region: str = "", web: bool = False) -> dict:
    """把活动行 + 明细 + 照片/视频整理成播放器要的一份 JSON。

    `web=True` 时把本机绝对路径换成 `/data/...` 同源 URL——App 里的播放器
    走 http，绝对路径加载不出来（见 `_web_url`）。桌面 file:// 场景保持原样。
    """
    rt = detail.get("route") or {}
    if not rt.get("n"):
        raise ValueError("这次活动没有轨迹数据（室内跑 / 无 GPS / 未重抓明细）")
    track = detail.get("track") or [[la, lo] for la, lo in zip(rt["lat"], rt["lon"])]
    bm = ensure_basemap(track, str(row.get("activity_id")))

    if bm:
        meta = bm["meta"]
        # to_px 返回 BASE 坐标系（576×1024），×2 得到静态图位图像素
        # （1152×2048）——与 JS `bakeBase` 里底图位图同一个坐标系
        pts = [(basemap.to_px(la, lo, meta)[0] * 2,
                basemap.to_px(la, lo, meta)[1] * 2)
               for la, lo in zip(rt["lat"], rt["lon"])]
        gps = True
        # 同一组变换也会在 JS 的 bakeBase 里作用到底图位图上，两者必须同源，
        # 否则轨迹就会和路网错开。无底图时 _project 已排好版，不要动。
        view = _view_fit(pts)
        pts = [(x * view["k"] + view["dx"], y * view["k"] + view["dy"])
               for x, y in pts]
    else:
        # 没底图：自己投影到画布，留出上下给文字
        pts = _project(rt, W, H)
        gps = False
        view = {"k": 1.0, "dx": 0.0, "dy": 0.0, "ratio": [0.0, 0.0]}

    out_photos = []
    if photos:
        # 旧的照片入口走同一套时间映射，别让它成为「堆在终点」的漏网之路
        _ts = rt.get("t") or []
        if rt.get("t0") and _ts:
            _fit_clip_times(photos, rt["t0"], float(_ts[-1]),
                            CLIP_TZ_PRE_S, CLIP_TZ_POST_S)
        got = photo_mod.match(photos, rt, t0_ms=rt.get("t0"))
        for g in got["points"]:
            x, y = _pos_of(rt, pts, g)
            shots = []
            for sh in g["shots"]:
                src = Path(sh["path"])
                thumb = None
                if thumb_dir is not None:
                    # 文件名带上**完整路径的指纹**：只用 stem 时，不同目录的
                    # 同名照片（如 IMG_20261114_095054）会落到同一个 png，
                    # 后一张把前一张盖掉 —— 表现就是「同一处两张图内容一样」。
                    _tag = hashlib.md5(
                        str(src.resolve()).encode("utf-8")).hexdigest()[:10]
                    dst = thumb_dir / (src.stem + "-" + _tag + ".png")
                    thumb = make_thumb(src, dst, sh)
                # 存**文件路径**而不是 file:// URI：导出 MP4 时页面从本地
                # HTTP 服务加载同一批文件，URI 形式会让 canvas 被污染，
                # 浏览器就拒绝 toBlob
                shots.append({
                    "src": str((thumb or src).resolve()),
                    "w": visible_size(sh)[0], "h": visible_size(sh)[1],
                    "name": sh["name"], "gap": sh["gap_m"],
                    "when": sh.get("when") or "",
                    "hole_s": int(sh.get("hole_s") or 0),
                    "approx": bool(sh.get("approx")),
                })
            out_photos.append({"t": round(g["t"], 1), "x": round(x, 1),
                               "y": round(y, 1), "d": round(g["d"], 1),
                               "shots": shots})
        loose = got["loose"]
    else:
        out_photos, loose = [], []

    # ---- 素材片段（视频 / 图片）：同一套吸附规则，挂到已有的照片点上；
    # 挂不上就自己成一个点
    out_clips = 0
    if clips:
        # 先按**活动时间附近**剔除明显不属于这次活动的素材。
        # 素材库是全局的：上一次跑步/上一次比赛加的视频还留在里面，
        # 不先筛掉的话 clamp_ends 会把它们强行贴到这次活动的两端塞进成片——
        # 表现是「上次比赛（11-03）的视频混进了这次（11-08）的回放」。
        # 容差 24 小时：差几小时的照旧保留（用户加的素材不许凭空消失），
        # 差好几天的才剔除。读不到拍摄时间的素材一律保留（无法判定归属）。
        t0_ms = rt.get("t0")
        ts = rt.get("t") or []
        act_dur = float(ts[-1]) if ts else 0.0
        if t0_ms and act_dur:
            keep = []
            for c in clips:
                t_utc = c.get("t_utc")
                if not t_utc:
                    keep.append(c)
                    continue
                rel = (float(t_utc) - float(t0_ms)) / 1000.0
                if -CLIP_TOL_PRE_S <= rel <= act_dur + CLIP_TOL_POST_S:
                    keep.append(c)
            clips = keep
            # 有素材落在吸附窗口外时，把真实拍摄时间整批压进活动时间轴：
            # 直接留给 photo.match 只会被 clamp 到端点，一多就全堆在终点。
            _fit_clip_times(clips, t0_ms, act_dur,
                            CLIP_TZ_PRE_S, CLIP_TZ_POST_S)
            _mark_vague_times(clips, t0_ms, act_dur)
        clips = _spread_clips(clips, rt)
        # 视频和图片分开吸附：
        #   · 视频同地点**不合并**（同路口前后两段都要完整播），cluster_m=0；
        #   · 图片按地点聚成一簇，cluster_m=25 —— 同一处十几张照片各占一个
        #     停留点，会把时间轴拉得很长，而且很容易全挤在末尾连播。
        vids = [c for c in clips if (c.get("kind") or "").lower() != "image"]
        imgs = [c for c in clips if (c.get("kind") or "").lower() == "image"]
        sets = []
        for part, cluster in ((vids, 0.0), (imgs, 25.0)):
            if not part:
                continue
            sets.append(photo_mod.match(
                part, rt, t0_ms=rt.get("t0"),
                pre_s=CLIP_TZ_PRE_S, post_s=CLIP_TZ_POST_S,
                cluster_m=cluster, clamp_ends=True,
                # `rotate` 必须显式透传：photo.match 会重建 item，
                # 不在白名单里的字段一律丢。漏掉它的话，页面拿到的
                # clip.rotate 永远是 0 —— 表现就是「不管怎么旋转，
                # 插进回放里始终是同一个方向」。
                keep=("dur", "codec", "bytes", "kind", "rotate")))
        for cgp in sets:
            loose.extend(cgp["loose"])
        for cgp in sets:
            for g in cgp["points"]:
                spots = [x for x in g["shots"] if x]
                if not spots:
                    continue
                # 一整簇都是图片：放进同一个点的 shots，页面按停留进度轮播。
                # 这样「同一时段拍的十几张」只占一个停留窗口，不会把时间轴
                # 撑成几十段，也不会在片尾一段接一段地念照片。
                if all((x.get("kind") or "").lower() == "image" for x in spots):
                    shots = []
                    _seen_src = set()
                    for x in spots:
                        src = Path(str(x["path"]))
                        # 同一个文件在同一簇里出现两次（登记重复）只留一张：
                        # 否则并排两格画出来一模一样，角标数字还虚高。
                        _sk = str(src.resolve()).lower()
                        if _sk in _seen_src:
                            continue
                        _seen_src.add(_sk)
                        thumb = None
                        if thumb_dir is not None:
                            # 文件名必须带**路径指纹**——这条分支原来只有
                            # `c_文件名.png`，同名不同目录的照片会落到同一个
                            # png，后一张盖掉前一张，看着就是「两格一样的图」。
                            _tag = hashlib.md5(
                                str(src.resolve()).encode("utf-8")).hexdigest()[:10]
                            name = "c_" + src.stem + "-" + _tag + ".png"
                            thumb = make_thumb(src, thumb_dir / name, x)
                        shots.append({
                            "src": str((thumb or src).resolve()),
                            "w": visible_size(x)[0], "h": visible_size(x)[1],
                            "name": x["name"], "gap": x["gap_m"],
                            "when": x.get("when") or "",
                            "hole_s": int(x.get("hole_s") or 0),
                            "approx": bool(x.get("approx")),
                        })
                    x_, y_ = _pos_of(rt, pts, g)
                    out_photos.append({"t": round(g["t"], 1), "x": round(x_, 1),
                                       "y": round(y_, 1), "d": round(g["d"], 1),
                                       "shots": shots})
                    continue
                # 视频：一段点位上可能有多段，取最长的那段（短的通常是误触）
                pick = max(spots, key=lambda x: x.get("dur") or 0)
                if not pick.get("dur"):
                    continue
                src = clip_mod.ensure_playable(
                    pick, clip_cache or (ROOT / "data" / "motion_cache"))
                # 尺寸以「真正送进浏览器的那个文件」为准：转码时 ffmpeg 已经把旋转
                # 烘进像素、矩阵归一了，拿它的 tkhd 才是画面真实朝向。
                real = clip_mod.probe(Path(src))
                disp = False
                if real.get("w") and real.get("h"):
                    vw, vh = real["w"], real["h"]
                    # probe 的 w/h 已经是**显示尺寸**（tkhd 带 90°/270° 矩阵时它
                    # 按矩阵对调过）。页面拿到这个标记就不要再按 rotate 转一次 ——
                    # 转码后的文件矩阵已归一，浏览器解码出来本来就是正的。
                    disp = True
                    k = min(1200 / max(vw, vh), 1.0)
                    vw, vh = max(int(vw * k), 1), max(int(vh * k), 1)
                else:
                    vw, vh = visible_size(pick)
                x_, y_ = _pos_of(rt, pts, g)
                item = {
                    "src": str(Path(src).resolve()),
                    # 同源 URL 只给页面看；混原声时原生编解码器要的是磁盘路径。
                    "local": str(Path(src).resolve()),
                    "kind": "video",
                    "w": vw, "h": vh,
                    # w/h 是否「已经摆正」（显示尺寸）：true 时页面不能再转
                    "disp": disp,
                    "dur": round(float(pick["dur"]), 2), "name": pick["name"],
                    "gap": pick["gap_m"], "approx": bool(pick.get("approx")),
                    "lead": CLIP_LEAD,
                    # 显示旋转（0/90/180/270）
                    "rotate": int(pick.get("rotate") or 0) % 360,
                }
                # 素材下标：App 端原生抽帧按这个下标建目录 c<ci>/，
                # 页面再用 `_clips.json` 里的同一下标取图。只数视频。
                item["ci"] = out_clips
                # 已有同点照片 → 合并（视频优先，照片当封面/备用）
                host = None
                for p0 in out_photos:
                    if host is None and "clip" not in p0 and abs(p0["t"] - g["t"]) <= 4.0 \
                            and abs(p0["d"] - g["d"]) <= 40:
                        host = p0
                if host is not None:
                    host.pop("shots", None)      # 视频优先，不再并排照片
                    host["clip"] = item
                else:
                    out_photos.append({"t": round(g["t"], 1), "x": round(x_, 1),
                                       "y": round(y_, 1), "d": round(g["d"], 1),
                                       "shots": [], "clip": item})
                out_clips += 1
        out_photos.sort(key=lambda p: p["t"])
    # 排序只保证时间递增，但时间本身可能是错的：位置回退会让光点「跑出去又回来」。
    # 这里统一沿轨迹钳一次，照片和视频都适用（轨迹没有素材时是空转）。
    _forward_only(rt, pts, out_photos)

    s = route_mod.summary(rt)
    started = (row.get("start_ts") or "")[5:16]
    from .sports import family
    pl = {
        "sport": row.get("type") or "running",
        "is_bike": family(row.get("type")) == "bike",
        "w": W, "h": H,
        "title": row.get("name") or "跑步",
        "sub": " · ".join(x for x in [started,
                                      (bm or {}).get("meta", {}).get("region") or region] if x),
        "base": str(bm["png"].resolve()) if bm else "", "gps": gps,
        "view": view,
        "root": str(ROOT),
        "t": rt["t"], "x": [round(p[0], 1) for p in pts],
        "y": [round(p[1], 1) for p in pts],
        "d": rt["d"], "hr": rt["hr"], "seg": rt["seg"],
        "hs": rt.get("hs"), "ds": rt.get("ds"),
        "dur": int(s["duration_s"]), "dist": round(s["distance_m"], 1),
        "hr_avg": s.get("hr_avg"), "hr_max": s.get("hr_max"),
        "play": float(duration),
        # 真实总时长（见 `_timeline_total`）。App 按它算渲染帧数。
        "total": round(_timeline_total(float(duration), out_photos), 3),
        "spread": sum(1 for p in out_photos
                      if p.get("clip") and p["clip"].get("approx")),
        "photos": out_photos, "clips": out_clips, "loose": loose,
        "accent": ACCENT,
    }
    if web:
        pl["base"] = _web_url(pl["base"])
        # 同 actcard：底图名不变而内容会变，必须靠 URL 版本号才能真正回源，
        # 否则浏览器一直用缓存里那张（可能是坏的）图。
        try:
            _ver = int(bm["png"].stat().st_mtime) if bm else 0
        except OSError:
            _ver = 0
        if _ver and pl["base"]:
            pl["base"] += ("&" if "?" in pl["base"] else "?") + f"v={_ver}"
        for p in pl["photos"]:
            for sh in p.get("shots") or []:
                sh["src"] = _web_url(sh["src"])
            if p.get("clip"):
                p["clip"]["src"] = _web_url(p["clip"]["src"])
    return pl


# 视口自适应：高德静态图的 zoom 只能是整数，粒度是 2 倍。
# `_fit_zoom` 选「刚好装得下整条轨迹」的那一档，轨迹外框落在上限的 50%~100%。
# 这里把底图位图和轨迹用**同一组**仿射变换做平移+微缩放并居中，地理对齐不变。
#
# 2027-01-02：底图改 576×1024@2（位图 1152×2048，比画布多一圈余量）：k=1 就
# 盖满还能平移（dx∈[-72,0]、dy∈[-128,0]）。放大上限定 1.30：先按 66%/70% 的
# 目标占比算 k，够不到就停在 1.30（只放大 30%，别像以前 1.5 那样把 zoom16
# 拉大发糊）；曾把上限压到 1.10，轨迹只剩画幅一半、字也偏小，用户报「缩放
# 比较小」，所以不再压那么狠。
VIEW_W, VIEW_H = 0.66, 0.70     # 轨迹外框的「理想」占画布比例（只作 k 的期望值）
VIEW_CY = 0.53                  # 目标中心略低于正中，给顶部 HUD 让位
VIEW_K_MIN, VIEW_K_MAX = 1.00, 1.30
BASE_PW, BASE_PH = BASE_W * 2, BASE_H * 2   # 底图位图坐标系尺寸（1152×2048）


def _view_fit(pts: list[tuple[float, float]]) -> dict:
    """算 (k, dx, dy)：`(x,y) -> (x*k+dx, y*k+dy)`，底图位图与轨迹一起用。

    `pts` 是**位图像素**坐标（`to_px()×2`，画幅 1152×2048），底图解码出来也是
    1152×2048。底图铺满的条件：位图 [0,BW]×[0,BH] 映射到
    [dx, dx+BW*k]×[dy, dy+BH*k] 必须盖住 [0,W]×[0,H]，所以
    dx∈[W-BW*k, 0]、dy∈[H-BH*k, 0]。k>=1 时区间非空（最小 0.9375 也够），
    留着 72/128 px 的平移余量，不必再靠放大底图来凑构图。
    `_fit_zoom` 保证了位图外框最多 904×1744，k<=1.30 时轨迹也不会被裁出画布。
    """
    if len(pts) < 2:
        return {"k": 1.0, "dx": 0.0, "dy": 0.0, "ratio": [0.0, 0.0]}
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    bw, bh = max(x1 - x0, 1.0), max(y1 - y0, 1.0)
    k = min(W * VIEW_W / bw, H * VIEW_H / bh)
    k = max(VIEW_K_MIN, min(VIEW_K_MAX, k))
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    tx, ty = W / 2, H * VIEW_CY
    dx = max(W - BASE_PW * k, min(0.0, tx - cx * k))
    dy = max(H - BASE_PH * k, min(0.0, ty - cy * k))
    return {"k": round(k, 4),
            "dx": round(dx, 1), "dy": round(dy, 1),
            "ratio": [round(bw / W, 3), round(bh / H, 3)]}


def _project(rt: dict, w: int, h: int) -> list[tuple[float, float]]:
    """无底图时把经纬度等距投影到画布（等比、居中、留边）。"""
    lats, lons = rt["lat"], rt["lon"]
    if not lats:
        return []
    lat0 = sum(lats) / len(lats)
    kx = 111320.0 * math.cos(math.radians(lat0))
    xs = [(lo - lons[0]) * kx for lo in lons]
    ys = [(la - lats[0]) * 110540.0 for la in lats]
    minx, maxx = min(xs), max(xs)
    miny, maxy = min(ys), max(ys)
    spx, spy = (maxx - minx) or 1.0, (maxy - miny) or 1.0
    pad_x, pad_top, pad_bot = 90, 520, 360
    sc = min((w - 2 * pad_x) / spx, (h - pad_top - pad_bot) / spy)
    ox = (w - spx * sc) / 2
    oy = pad_top + (h - pad_top - pad_bot - spy * sc) / 2
    return [(ox + (x - minx) * sc, oy + (maxy - y) * sc) for x, y in zip(xs, ys)]


def _xy_at(rt: dict, pts: list[tuple[float, float]], sec: float) -> tuple[float, float]:
    """按时间在相邻采样点间插值取画布坐标（照片标记要落在线上）。"""
    t = rt.get("t") or []
    if not t or not pts:
        return (0.0, 0.0)
    import bisect

    i = min(max(bisect.bisect_left(t, sec), 1), len(t) - 1)
    j = i - 1
    span = (t[i] - t[j]) or 1
    wgt = min(max((sec - t[j]) / span, 0.0), 1.0)
    return (pts[j][0] + (pts[i][0] - pts[j][0]) * wgt,
            pts[j][1] + (pts[i][1] - pts[j][1]) * wgt)


# ------------------------------------------------------------------ HTML
def build_html(payload: dict, web: bool = False) -> str:
    html = (_HTML
            .replace("__DATA__", json.dumps(payload, ensure_ascii=False,
                                            separators=(",", ":")))
            .replace("__W__", str(W)).replace("__H__", str(H))
            .replace("__BW__", str(BASE_PW)).replace("__BH__", str(BASE_PH))
            .replace("__ACCENT__", payload.get("accent") or ACCENT))
    # 网页版要一层外壳：视口自适应 + 底部按钮 + 浏览器端编码。
    # **只能网页版加**：App 里这页由原生全屏 WebView 承载，多出来的按钮会
    # 压住画面，而且 App 走的是 `/__frame` 那条路（原生 MediaCodec 编码），
    # 两套导出同时存在会各写一份文件。
    return web_player(html) if web else html


# 网页版外壳：canvas 是 1080×1920 的固定像素，这里只缩放显示，
# 编码拿的仍是 canvas 自身分辨率（CSS 尺寸不影响 `new VideoFrame(cv)`）。
_WEB_CSS = """
html,body{width:100%!important;height:100%!important;overflow:hidden;background:#07090D}
/* 底部给那排按钮留出真位置：canvas 是 flex 居中的，不留 padding 的话
   画布下半截会被 #rcbar 压住（以前整页缩小 0.34 倍，看不出来）。 */
body{display:flex;align-items:center;justify-content:center;
  padding-bottom:calc(76px + env(safe-area-inset-bottom));box-sizing:border-box}
#c{max-width:100vw;max-height:calc(100vh - 76px);max-height:calc(100dvh - 76px);
  width:auto;height:auto;display:block}
#rcbar{position:fixed;left:0;right:0;bottom:0;z-index:9;display:flex;align-items:center;
  justify-content:space-between;gap:10px;padding:12px 14px calc(12px + env(safe-area-inset-bottom))}
#rcbar a,#rcbar button{display:inline-flex;align-items:center;gap:6px;padding:9px 14px;
  border-radius:999px;background:rgba(10,16,26,.86);border:1px solid rgba(255,255,255,.18);
  color:#E9F0F8;font:13px/1 -apple-system,"PingFang SC",system-ui,sans-serif;
  text-decoration:none;cursor:pointer;-webkit-backdrop-filter:blur(6px);backdrop-filter:blur(6px)}
#rcbar .r{display:flex;align-items:center;gap:8px}
#rcbar button{background:rgba(78,161,255,.9);border-color:rgba(78,161,255,.9);
  color:#06121F;font-weight:600}
#rcbar button[disabled]{opacity:.6;cursor:default}
#rcfail{position:fixed;inset:0;z-index:20;display:flex;align-items:center;
  justify-content:center;text-align:center;padding:0 28px;background:rgba(7,9,13,.96);
  color:#E9F0F8;font:14px/1.8 -apple-system,"PingFang SC",system-ui,sans-serif}
#rcfail b{display:block;margin-bottom:8px;font-size:15px}
#rcmsg{position:fixed;left:12px;right:12px;z-index:9;display:none;
  bottom:calc(80px + env(safe-area-inset-bottom));
  padding:10px 12px;border-radius:12px;background:rgba(10,16,26,.94);
  border:1px solid rgba(96,165,250,.34);color:#E9F0F8;
  font:12px/1.5 -apple-system,system-ui,sans-serif}
"""

_WEB_BAR = r"""<div id="rcmsg"></div>
<div id="rcbar"><a id="rcback" href="__BACK__">&lsaquo; 返回</a>
<span class="r">__CLIPS__<button id="rcvideo" type="button">存视频</button></span></div>
<script>
/* 网页版导出：**编码在用户浏览器里做**，服务器一个字节都不算。
   和 App 那条路的差别只有「谁在编码」——App 交给原生 MediaCodec
   （页面逐帧 POST 到 /__frame），这里交给浏览器自带的 VideoEncoder。
   渲染仍然是同一份 drawFrame，所以成片的每一帧和屏幕上看的一模一样。

   canvas 固定 1080×1920 物理像素，CSS 的缩放不影响出片分辨率。 */
(function () {
  var btn = document.getElementById('rcvideo');
  var msg = document.getElementById('rcmsg');
  var busy = false;
  function say(t) { msg.textContent = t; msg.style.display = 'block'; }

  btn.addEventListener('click', function () {
    if (busy) return;
    busy = true; btn.disabled = true;
    msg.style.display = 'none';
    encode().catch(function (e) {
      say('导出失败：' + ((e && e.message) || e));
    }).then(function () {
      busy = false; btn.disabled = false; btn.textContent = '存视频';
    });
  });

  async function encode() {
    var M = window.__motion;
    if (!M || !M.ready) {
      say('底图还没取到：先去「我的 → 高德 Key」配一个，再回来导出');
      return;
    }
    if (typeof VideoEncoder === 'undefined') {
      say('这个浏览器不支持视频编码，换最新版 Chrome / Safari，或在 App 里导出');
      return;
    }
    // muxer 是按需加载的（69KB）：只有真要出片时才下载，平时打开这页不受影响。
    var mod;
    try { mod = await import('/app/static/mp4-muxer.mjs'); }
    catch (e) { say('编码组件没加载成功，检查网络后重试'); return; }

    // 一帧 1080×1920 约 8MB 未压缩，码率按 1080p30 的 .07 比特/像素给。
    // 再高对轨迹/文字没有可见收益，只会让文件大到微信传不动。
    var fps = 30, bps = 4500000;
    var codec = null, cands = ['avc1.640028', 'avc1.4D0028', 'avc1.42E01E'];
    for (var i = 0; i < cands.length && !codec; i++) {
      try {
        var r = await VideoEncoder.isConfigSupported(
          { codec: cands[i], width: W, height: H, bitrate: bps, framerate: fps });
        if (r && r.supported) codec = cands[i];
      } catch (e) { /* 这个档不支持，试下一个 */ }
    }
    if (!codec) { say('这个设备没有可用的 H.264 编码器'); return; }

    var total = Math.max(1, Math.round(M.duration * fps));
    pause();
    exportMode = true;                       // 关过渡、按帧算透明度
    try { ctx.imageSmoothingQuality = 'high'; } catch (e) {}

    var target = new mod.ArrayBufferTarget();
    var muxer = new mod.Muxer({
      target: target, fastStart: 'in-memory',
      video: { codec: 'avc', width: W, height: H, frameRate: fps }
    });
    var bad = null;
    var enc = new VideoEncoder({
      output: function (c, meta) {
        try { muxer.addVideoChunk(c, meta); } catch (e) { bad = bad || e; }
      },
      error: function (e) { bad = bad || e; }
    });
    enc.configure({ codec: codec, width: W, height: H, bitrate: bps, framerate: fps });

    var step = 1 / fps;
    for (var k = 0; k < total && !bad; k++) {
      await seekTo(k * step);
      var fr = new VideoFrame(cv, {
        timestamp: Math.round(k * 1e6 / fps),
        duration: Math.round(1e6 / fps)
      });
      // 每 2 秒一个关键帧：微信里拖进度条不用等，文件也不会因此变大多少
      enc.encode(fr, { keyFrame: k % (fps * 2) === 0 });
      fr.close();                            // 不 close 就是漏 GPU 内存
      var t0 = 0;
      while (enc.encodeQueueSize > 6 && !bad) {
        if (!t0) t0 = Date.now();
        if (Date.now() - t0 > 8000) { bad = new Error('编码器卡住了'); break; }
        await new Promise(function (r) { setTimeout(r, 10); });
      }
      if ((k & 7) === 0) btn.textContent = '编码中 ' + Math.round((k + 1) * 100 / total) + '%';
    }
    try { await enc.flush(); } catch (e) { bad = bad || e; }
    try { enc.close(); } catch (e) {}
    if (bad) { say('编码失败：' + ((bad && bad.message) || bad)); return; }

    muxer.finalize();
    var blob = new Blob([target.buffer], { type: 'video/mp4' });
    var name = String(D.title || 'runnercoach')
      .replace(/[\\/:*?"<>|\s]+/g, '-').slice(0, 40) || 'runnercoach';
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href = url; a.download = name + '.mp4';
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 120000);
    say('已生成 ' + (blob.size / 1048576).toFixed(1) + ' MB，在浏览器下载里');
  }
})();
/* 真机自检：素材/底图不出来时，服务端日志里往往什么都没有——浏览器压根没发
   请求，或者请求挂在了中间层。页面自己知道的多得多（画布有没有尺寸、图有没有
   到位、JS 有没有报错），回传一次比来回猜快得多。只在网页版外壳里跑，
   App 那条收帧路径不受影响。 */
(function () {
  function snap() {
    var c = document.getElementById('c');
    var r = c ? c.getBoundingClientRect() : null;
    var M = window.__motion || {};
    var bm = (M.diag && M.diag.baseSize) || [0, 0];
    return {
      kind: 'replay',
      ua: (navigator.userAgent || '').slice(0, 190),
      vw: innerWidth, vh: innerHeight, dpr: window.devicePixelRatio || 1,
      cw: r ? Math.round(r.width) : -1,
      ch: r ? Math.round(r.height) : -1,
      painted: !!window.__paintedFlag,
      ready: !!M.ready,
      baseSize: bm,
      // 底下这几项是给「底图到底卡在哪一步」用的（2026-11-28 第六次）：
      // cibm = 有没有 createImageBitmap；ld = load() 的取图账本
      // （哪种方式成功/失败、最后一次的 status 与字节数）。
      cibm: (typeof createImageBitmap === 'function'),
      ld: window.__ldstat || null,
      vis: M.diag && M.diag.vis,
      missing: M.diag && M.diag.missing,
      missingOne: (M.diag && M.diag.missingOne) || [],
      errs: (window.__errs || []).slice(0, 3)
    };
  }
  setTimeout(function () {
    try {
      fetch('/app/diag', { method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(snap()) });
    } catch (e) { /* 上报失败不影响播放 */ }
  }, 4200);

  // 6 秒还没画出第一帧，说明画布压根没建起来（内存不够时 getContext('2d')
  // 会返回 null，整个播放器脚本在第一步就断了）。这时页面只剩一层底色，
  // 用户看到的就是「纯黑，什么都没了」——必须给一句话，别让人以为数据丢了。
  // 6 秒还没有第一帧：说一句实话，别让用户对着空屏猜。
  // 措辞不猜原因（以前写「内存不足」，其实多数是资源慢或内核问题）。
  var _failTimer = setInterval(function () {
    if (window.__paintedFlag) {
      var d = document.getElementById('rcfail');
      if (d) d.remove();       // 后来画出来了就撤掉，别一直挡着
      clearInterval(_failTimer);
      return;
    }
    if (document.getElementById('rcfail')) return;
    var el = document.createElement('div');
    el.id = 'rcfail';
    el.innerHTML = '<div><b>画面还在准备</b>'
      + '底图/素材加载比较慢。<br>稍等，或换 Chrome / Safari、'
      + '在 App 里看回放。</div>';
    document.body.appendChild(el);
  }, 6000);
})();
</script>"""


def web_player(html: str, back: str = "/app",
               data_prefix: str = "/app/data/", clips: str = "") -> str:
    """裸播放器 → 网页版可用的整页（自适应 + 返回 + 存视频）。

    `back` 是左下角「返回」的目标，由调用方按来路给（活动图页 → 回活动图）。
    `data_prefix` 换掉素材地址：`web=True` 生成的 `payload` 里是 App 本机服务
    的 `/data/...`，网页版这一组文件在 `/app/data/` 下（同一个目录，同一份
    白名单）。底图也在这里面（`/data/basemaps/...`，和组页的 `/basemap/`
    不是一条路径，别混）。
    `clips` 是「＋ 素材」的地址（`/app/clips?next=…`），空串就不出这个按钮
    ——分享页、只读场景没有上传入口，少一个按不动的按钮。

    **不改 `_HTML` 里的任何一行**：外壳是独立 `<style>` / `<script>`，
    这样 App 那条收帧路径的行为不会被网页版改动牵连。
    """
    if data_prefix and data_prefix != "/data/":
        html = (html.replace('"/data/', '"' + data_prefix)
                .replace("'/data/", "'" + data_prefix))
    # 底图**不内联**：内联成 292 KB 的 data URI 在这个内核上同样不解码，
    # 页面还白白胀 4 倍。改成 `load()` 走 fetch+createImageBitmap（见那段注释）。
    # 错误钩子必须挂在播放器脚本**之前**：它记的是"页面自己没说出口的失败"，
    # 挂晚了就漏掉 boot 阶段的异常。
    hook = ("<script>window.__errs=[];"
            "window.addEventListener('error',function(e){"
            "window.__errs.push((e.message||'err')+'@'+(e.lineno||0));});"
            "window.addEventListener('unhandledrejection',function(e){"
            "window.__errs.push('rej:'+((e.reason&&e.reason.message)||e.reason));});"
            "</script>")
    # **必须补 viewport meta**（2026-11-28）。页面模板是给 App 的 WebView 写的，
    # 里面没有 `<meta name="viewport">`：手机上默认按 980 CSS px 的布局视口排版，
    # 再把整页缩到屏幕宽（980 → 332，缩 0.34 倍）。canvas 是位图，缩了照样清楚；
    # 可 `#rcbar` 那排按钮是 DOM，跟着缩到 1/3 —— 用户看到的就是「按钮特别小」。
    # 活动图页（`_ACT_WRAPPER`）一直有这个 meta，所以两页摆在一起差得明显。
    # 只在网页版外壳里补：App 那条路没有 DOM 覆盖层，改了反而可能动 canvas 尺寸。
    head = ('<meta name="viewport" content="width=device-width,initial-scale=1,'
            'viewport-fit=cover">' + hook + "<style>" + _WEB_CSS + "</style>")
    html = html.replace("</head>", head + "</head>", 1)
    bar = _WEB_BAR.replace("__BACK__", back).replace(
        "__CLIPS__",
        (f'<a id="rcclips" href="{clips}">＋ 素材</a>' if clips else ""))
    if "</body>" in html:
        return html.replace("</body>", bar + "</body>", 1)
    return html + bar


_HTML = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>轨迹回放</title>
<style>
*{margin:0;padding:0}
html,body{width:__W__px;height:__H__px;overflow:hidden;background:#080B10}
canvas{display:block}
</style></head><body>
<canvas id="c" width="__W__" height="__H__"></canvas>
<script>
/* 全部画在 canvas 里，没有 DOM 层。
   起因：`canvas.toBlob()` 只能拿到 canvas 自己，DOM 上的角标、进度条、照片卡
   在导出的视频里会整块消失。要么两套渲染逻辑（迟早走形），要么统一到 canvas。
   选后者：播放器和 MP4 是同一份像素。 */
const D = __DATA__;
const cv = document.getElementById('c'), ctx = cv.getContext('2d');
const W = D.w, H = D.h, N = D.t.length;
// 底图位图坐标系（= 请求 size 576×1024 × scale2 = 1152×2048），比画布多一圈余量
const BW = __BW__, BH = __BH__;
const px = D.x, py = D.y, T = D.t, DIST = D.d, HR = D.hr;
const ACCENT = D.accent || '__ACCENT__';
const F = '"Microsoft YaHei UI","PingFang SC","Segoe UI",system-ui,sans-serif';

const QS = new URLSearchParams(location.search);
// 2026-11-28（第八次）：这里以前叫 `HTTP`，值是 `protocol === 'http:'` ——
// 那是给 App 本机服务写的。可网页版是 **https**，于是 `?r=` 破缓存和
// 「fetch 取图」这两条路在网页版上从未生效，一直走 `<img>`（正是被省流代理
// 掐掉的那条）。改成「页面是不是从服务端来的」，两个都算。
const ONLINE = /^https?:$/.test(location.protocol);
const IMG = new Map();
// 取图账本：**一开始就建**。`ld:null` 只该表示「这页的代码里没有它」，
// 不该表示「没调用过」——2026-11-28 就是靠这个分清「fetch 那条路压根没跑」
// （https 被当成 file:// 的老 bug）。自检回传里带上它。
window.__ldstat = { ok: 0, f: 0, st: 0, n: 0, m: '', e: '' };

// 图片像素尺寸：`<img>` 用 naturalWidth，ImageBitmap 用 width。
// `load()` 现在可能返回两种东西（见 loadBlob），每处都写两遍迟早漏。
function iwOf(im) { return im ? (im.width || im.naturalWidth || 0) : 0; }
function ihOf(im) { return im ? (im.height || im.naturalHeight || 0) : 0; }

// 页面由本地 HTTP 服务提供时走相对路径；本地双击打开走 file://
// （payload 里存的是绝对文件路径，不是 URI——URI 会让导出时画布被污染）
function toURL(p) {
  if (!p) return '';
  if (/^(https?|file|data):/i.test(p)) return p;
  const n = p.replace(/\\/g, '/');
  // 已经是同源绝对路径（App 里后端会直接把 `data/` 下的资源改写成
  // `/data/xxx.png`）。这里若再补一个 `/` 就变成 `//data/xxx.png`——
  // 双斜杠是协议相对 URL，浏览器会去找名为 data 的主机，请求压根到不了
  // 本机服务，底图永远加载不出来。
  if (n.startsWith('/')) return n;
  if (!ONLINE) return 'file:///' + n;   // 本地双击打开（file://）才拼 file 路径
  const root = (D.root || '').replace(/\\/g, '/');
  return '/' + (n.toLowerCase().startsWith(root.toLowerCase()) ? n.slice(root.length + 1) : n);
}
// onload 只说明「字节收齐了」，**不代表能解码**：缓存里存着一份截断的图时，
// onload 照样触发，真正失败要到 drawImage 才知道（而且是静默跳过）。
// `decode()` 明确 reject = 图坏了 → 必须重试；一直不返回 = 只是慢，图能用。
async function decodeOk(im, ms = 3000) {
  if (!im.decode) return true;
  let timer;
  const guard = new Promise(res => { timer = setTimeout(() => res(true), ms); });
  try {
    return await Promise.race([im.decode().then(() => true).catch(() => false), guard]);
  } finally { clearTimeout(timer); }
}

// 2026-11-28 第六次：底图在夸克（X5）里「请求到了、200、字节也对，但永远
// 不解码」——`<img>` 既不来 onload 也不来 onerror；把同一张图画成 292 KB 的
// data URI 内联进页面，一样不解码（188 KB 的足迹底图内联是好的，所以这不是
// 「data URI 不支持」，而是**太大的图/太长的 URL 被那条链路掐掉**）。
// 于是两头都换掉：
//   ① `fetch()` 取字节——省流代理只截图片子资源，普通 XHR 一直是通的
//      （同一台手机上 `/app/sync/status`、`/app/diag` 从来没失败过）；
//   ② `createImageBitmap()` 解码——完全不经过 `<img>` 解码器。
// 两个都不行才退回原来的 `<img>` 重试（老内核 / file:// 预览走那条）。
async function loadBlob(src, ms = 8000) {
  // 取图账本：自检回传里带上它，一次就能看出是「没取到字节」还是
  // 「取到了解不出来」（两种病，改法完全不同）。
  const st = window.__ldstat || (window.__ldstat =
    { ok: 0, f: 0, st: 0, n: 0, m: '', e: '' });
  let timer = null;
  try {
    const opt = { cache: 'no-store' };
    if (typeof AbortController === 'function') {
      const ac = new AbortController();
      opt.signal = ac.signal;
      timer = setTimeout(() => { try { ac.abort(); } catch (e) {} }, ms);
    }
    const r = await fetch(toURL(src), opt);
    if (timer) { clearTimeout(timer); timer = null; }
    st.st = r ? r.status : -1;
    if (!r || !r.ok) { st.f++; st.e = 'http' + (r ? r.status : '-'); return null; }
    const b = await r.blob();
    st.n = b ? b.size : 0;
    if (!b || !b.size) { st.f++; st.e = 'empty'; return null; }
    if (typeof createImageBitmap === 'function') {
      try {
        const bm = await createImageBitmap(b);
        if (bm && bm.width) { bm.__bytes = b.size; st.m = 'bitmap'; st.ok++; return bm; }
      } catch (e) {
        st.e = 'cibm:' + ((e && e.name) || 'err');   // 换 <img> 再试一次
      }
    }
    const url = URL.createObjectURL(b);
    const im = new Image();
    const hit = await new Promise(res => {
      let done = false;
      const fin = v => { if (!done) { done = true; res(v); } };
      im.onload = () => fin(true);
      im.onerror = () => fin(false);
      setTimeout(() => fin(false), 6000);
      im.src = url;
    });
    if (!hit || !(await decodeOk(im))) {
      try { URL.revokeObjectURL(url); } catch (e) { /* ignore */ }
      st.f++; st.e = st.e || 'blobimg';
      return null;
    }
    im.__bytes = b.size;
    st.m = 'blobimg'; st.ok++;
    return im;
  } catch (e) {
    if (timer) clearTimeout(timer);
    st.f++; st.e = 'fetch:' + ((e && e.name) || 'err');
    return null;
  }
}

async function load(src, tries = 3, ms = 6000) {
  if (!src) return null;
  // 先走 fetch+Blob；只有 http(s) 页面才有 fetch，file:// 双击预览直接跳过
  if (ONLINE && typeof fetch === 'function') {
    const im = await loadBlob(src, ms);
    if (im) return im;
  }
  // 六路并发向本地服务要同一批大图时，偶尔会有一次请求直接失败（不是慢，是断）。
  // 不重试的后果很隐蔽：这一路的所有帧都少了底图，但帧数齐全，导出不会报错。
  let last = null;
  for (let t = 0; t < tries; t++) {
    const im = new Image();
    // **每个请求都带超时**：中间层把连接挂住时（响应头到了、body 不结束），
    // 既不来 onload 也不来 onerror，只 await 就永远不返回 → boot 卡死 →
    // 整页只剩一层底色，用户看到的就是「黑屏」。宁可判失败重试，不能干等。
    const hit = await new Promise(res => {
      let done = false;
      const fin = v => { if (!done) { done = true; res(v); } };
      // 先绑事件再赋 src：命中缓存的图会同步触发 onload，反过来写会漏掉
      im.onload = () => fin(true);
      im.onerror = () => fin(false);
      setTimeout(() => fin(false), ms);
      // `?r=` 也是**破缓存**的关键：坏图常常是缓存里那份，同一个 URL 再要一次
      // 还是它，只有换 query 才会真的回源。
      im.src = toURL(src) + (ONLINE && t ? '?r=' + t : '');   // file:// 加 query 会找不到文件
    });
    if (hit) {
      if (await decodeOk(im)) return im;
      last = im;                 // 记着：万一后面几轮都坏，拿它兜底
    }
    await new Promise(r => setTimeout(r, 120));
  }
  return last;
}

function rr(x, y, w, h, r) {
  ctx.beginPath();
  if (ctx.roundRect) ctx.roundRect(x, y, w, h, r);
  else ctx.rect(x, y, w, h);
}
function fmtPace(s) {
  if (!s || !isFinite(s)) return '—';
  let m = Math.floor(s / 60), q = Math.round(s - m * 60);
  if (q === 60) { m++; q = 0; }
  return m + "'" + String(q).padStart(2, '0') + '"';
}
function fmtClock(s) {
  s = Math.max(0, Math.round(s));
  const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), q = s % 60;
  return (h ? h + ':' + String(m).padStart(2, '0') : m) + ':' + String(q).padStart(2, '0');
}
function idxAt(rt) {
  let lo = 0, hi = N - 1;
  while (lo < hi) { const m = (lo + hi) >> 1; if (T[m] < rt) lo = m + 1; else hi = m; }
  return lo;
}

// ---- 配速：先按「轨迹秒」把累计距离重采样成均匀表，再算窗口平均
// 千万别直接在 T 上取索引差算窗口时间：回放的 T 是 _synth_route 按里程
// 现场合成的 —— 420 个点覆盖 5312 秒（平均 12.6 秒才一个点），还带着几十处
// 重复时间戳。原来取索引两端的时间戳相减当窗口时间，窗口里经常 ia === ib，
// dt = 0 → paceAt 返回 null → fmtPace 画 '—'；下一帧 ib 挪一格又正常。
// 实测一条真实活动 720 帧里 180 帧是 '—'、交替 207 次，就是角标一直在闪。
// 现在窗口时间用 rt 本身的差值（恒成立），距离用重采样表插值（单调、连续），
// 再加轻度平滑与上一有效值兜底，静止/无数据也只是保持不变，绝不闪空值。
const PACE_DT = 2;                       // 重采样步长（轨迹秒）
const PACE_WIN = 15;                     // 平均配速窗口（轨迹秒）
const PACE_N = Math.max(2, Math.ceil(D.dur / PACE_DT) + 1);
const PACE_D = new Float64Array(PACE_N);
(function buildPaceTable() {
  let k = 0;
  for (let i = 0; i < PACE_N; i++) {
    const t = i * PACE_DT;
    while (k + 1 < N && T[k + 1] <= t) k++;
    let v;
    if (k + 1 >= N) v = DIST[N - 1];
    else if (T[k + 1] <= T[k]) v = DIST[k + 1];      // 重复时间戳：直接取后一点
    else {
      const f = Math.min(1, Math.max(0, (t - T[k]) / (T[k + 1] - T[k])));
      v = DIST[k] + (DIST[k + 1] - DIST[k]) * f;
    }
    PACE_D[i] = v;
  }
})();
function paceDist(t) {
  const x = Math.min(Math.max(t / PACE_DT, 0), PACE_N - 1);
  const i = Math.floor(x), f = x - i;
  const j = Math.min(i + 1, PACE_N - 1);
  return PACE_D[i] + (PACE_D[j] - PACE_D[i]) * f;
}
// 起点第一帧还没攒够窗口：拿全段平均配速起步，别一上来先闪一下 '—'
let lastPace = (D.dur > 0 && DIST[N - 1] > 0)
  ? D.dur / DIST[N - 1] * 1000 : 300;
function paceAt(rt) {
  const b = Math.min(Math.max(rt, 0), D.dur);
  const a = Math.max(b - PACE_WIN, 0);
  const dt = b - a;
  // 距离优先用 5 秒网格（`D.ds`，1 Hz 累计里程压出来的）；`T/DIST` 是
  // _synth_route 从抽稀序列合成的时间轴，重复时间戳的分组边界在重采样表里
  // 会跳出一截「幽灵距离」，15 秒窗口正好跨过去就显示 1'31"/km 这种假快
  // （2027-01-02 用户报「视频速度漂移很严重」）。老数据没 ds 再退回插值表。
  const dd = (D.ds && D.ds.v && D.ds.v.length)
    ? distAtT(b) - distAtT(a)
    : paceDist(b) - paceDist(a);
  if (dt > 0 && dd > 1) {
    const p = dt / dd * 1000;                        // s/km
    // 骑行允许超过 60 km/h；跑步仍保持原来的漂移门槛。
    if (isFinite(p) && p > (D.is_bike ? 20 : 60) && p < 2400) {
      lastPace = lastPace == null ? p : lastPace + (p - lastPace) * 0.30;
    }
  }
  return lastPace;
}
// 走势图专用：窗口原始配速，**不碰 lastPace**。paceAt 是给当前数字用的
// 平滑值，若在折线里一帧调用 40 次会把平滑状态带跑，主数字会慢慢漂。
// 曲线用 90 秒窗口（主数字 15 秒）：5 秒取一个点，窗口越短 GPS 抖动越
// 直接暴露成一个尖峰（30 秒的孤立加速在 30 分钟图上就是一根针）；
// 90 秒能把这种针压成一个小包，又不至于把配速段抹平。
const PACE_RAW_WIN = 90;
// 距离优先走 5 秒网格（`D.ds`，和心率同一套）：轨迹点是抽稀过的，
// 4 小时的 35 km 活动只剩 61 个点、间隔中位 148 秒，用它算配速就是台阶。
function distAtT(t) {
  const g = D.ds;
  if (!g || !g.v || !g.v.length) return paceDist(t);
  const x = Math.max(0, Math.min(t / g.step, g.v.length - 1));
  const i = Math.floor(x), f = x - i;
  const a = g.v[i], b2 = g.v[Math.min(i + 1, g.v.length - 1)];
  if (a == null && b2 == null) return paceDist(t);
  if (a == null) return b2;
  if (b2 == null) return a;
  return a + (b2 - a) * f;
}
function paceRaw(t) {
  const b = Math.min(Math.max(t, 0), D.dur);
  const a = Math.max(b - PACE_RAW_WIN, 0);
  const dt = b - a, dd = distAtT(b) - distAtT(a);
  // 几乎没动（等灯 / 暂停）时 dt/dd 会算出几十分钟一公里，画出来就是
  // 一根戳破天际的尖峰。宁可不画，让曲线在这里断开。
  if (dt <= 0 || dd < 2) return null;
  const p = dt / dd * 1000;
  if (!isFinite(p) || p <= 0 || p > 1500) return null;
  return p;
}

// ---- 左上角迷你走势图（配速/心率）：最近 30 分钟，随播放头滚动。
// 按**时间**而不是距离开窗：2km 的窗口在 5 分配速下只有 10 分钟，图线一秒一换，
// 看不出趋势；30 分钟能看到一次完整的「起跑—巡航—后段掉速」。
// 不足 30 分钟时从 0 开始累积，跑得越久窗口越长，到 30 分钟后开始滑动。
// 数据都从 T/DIST/HR 现值插值得来，不另存一份历史：seek 到任意秒都能立刻
// 反算窗口，导出逐帧渲染也不会因为「状态没走到」而画错。
const SPARK_WIN = 1800;                 // 窗口 30min
// 窗口内**每个采样点都画**：以前固定 60 点（30 秒一格），心率一波动就变成
// 折线锯齿，看着像「突然跳一下」。心率网格是 5 秒一格，30 分钟正好 360 点，
// 250 px 宽的图上一像素不到 1.5 个点，既连续又不糊。
const SPARK_STEP = 5;
const KM_MARKS = (() => {
  const out = [];
  for (let km = 1; km * 1000 <= DIST[N - 1]; km++) {
    let k = 0;
    while (k + 1 < N && DIST[k + 1] < km * 1000) k++;
    if (k < N - 1) out.push([km, k]);
  }
  return out;
})();
function hrAtT(t) {
  // 优先用 5 秒网格的 1 Hz 心率序列（`D.hs`）：轨迹点被 GPS 抽稀成 9 秒一个，
  // 直接在上面取值会让曲线只剩十几个点、还要跨过取不到心率的空洞。
  // 网格是瞬时的（每格一个采样值），不做平滑——HUD 要的是真实心率，不是趋势。
  const g = D.hs;
  if (g && g.v && g.v.length) {
    const x = Math.max(0, t / g.step);
    const i = Math.floor(x), f = x - i;
    const a = g.v[i], b2 = g.v[Math.min(i + 1, g.v.length - 1)];
    if (a == null && b2 == null) return null;
    if (a == null) return b2;
    if (b2 == null) return a;
    return a + (b2 - a) * f;
  }
  let k = 0;
  while (k + 1 < N && T[k + 1] <= t) k++;
  const a = HR[k], b2 = HR[Math.min(k + 1, N - 1)];
  if (a == null) return b2 == null ? null : b2;
  if (b2 == null) return a;
  if (T[k + 1] <= T[k]) return b2;
  const f = Math.min(1, Math.max(0, (t - T[k]) / (T[k + 1] - T[k])));
  return a + (b2 - a) * f;
}
// 画一条迷你折线：t0..t1 之间每 SPARK_STEP 秒取一个点，fn 返回数值。
// 取不到值的地方留 null 并把线断开——以前是直接跳过这个点再均匀摊开，
// 时间轴会跟着缩，断档（信号丢失几分钟）看着就像心率凭空跳过去。
function drawSpark(x, y, w, h, t0, t1, fn, color, med, minSpan) {
  const n = Math.max(2, Math.round((t1 - t0) / SPARK_STEP) + 1);
  const vals = [];
  for (let i = 0; i < n; i++) {
    const t = t0 + (t1 - t0) * i / (n - 1);
    const v = fn(t);
    vals.push(v != null && isFinite(v) ? v : null);
  }
  // 配速曲线过 11 点中值（55 秒）：GPS 在楼间抖一下就是一个单点尖峰，
  // 中值只吃掉孤立点，台阶（真的加速/减速）留着。心率不滤，要的是瞬时。
  if (med) {
    const src = vals.slice();
    for (let i = 0; i < n; i++) {
      const win = [];
      for (let j = i - med; j <= i + med; j++) {
        if (j >= 0 && j < n && src[j] != null) win.push(src[j]);
      }
      if (win.length) { win.sort((a, b) => a - b); vals[i] = win[win.length >> 1]; }
    }
  }
  // y 轴取 5%–95% 分位，不取极值：跑完停下那几秒的配速会飙到 20 分/公里，
  // 一个点就能把整条曲线压成一条贴着底的直线（心率同理，起跑第一秒也偏低）。
  const finite = [];
  for (const v of vals) if (v != null) finite.push(v);
  if (finite.length < 2) return;
  finite.sort((a, b) => a - b);
  const pick = (p) => finite[Math.min(finite.length - 1,
    Math.max(0, Math.round(p * (finite.length - 1))))];
  let mn = pick(0.05), mx = pick(0.95);
  // 窗口内几乎不变时（心率 135–149 这种），自适应 y 轴会把 1–2 bpm 的抖动
  // 放大成满幅锯齿，250 px 宽 360 个点挤在一起就像一串珠子。给一个最小跨度，
  // 让小幅波动只占画布一部分，看起来才是一条线。
  const span = Math.max(mx - mn, minSpan || 1);
  const mid = (mx + mn) / 2;
  mn = mid - span / 2; mx = mid + span / 2;
  const pad = span * 0.08; mn -= pad; mx += pad;
  ctx.strokeStyle = 'rgba(255,255,255,.07)'; ctx.lineWidth = 1;
  ctx.beginPath(); ctx.moveTo(x, y + h - .5); ctx.lineTo(x + w, y + h - .5); ctx.stroke();
  ctx.beginPath();
  let started = false, lastX = x, lastY = y + h / 2, any = false;
  for (let i = 0; i < n; i++) {
    const v = vals[i];
    if (v == null) { started = false; continue; }
    const px2 = x + w * i / (n - 1);
    const cv = Math.min(mx, Math.max(mn, v));      // 超出的贴边，不撑坏比例
    const py2 = y + h - (cv - mn) / (mx - mn) * h;
    if (!started) { ctx.moveTo(px2, py2); started = true; }
    else ctx.lineTo(px2, py2);
    lastX = px2; lastY = py2; any = true;
  }
  if (!any) return;
  ctx.lineWidth = 2.4; ctx.lineJoin = 'round'; ctx.lineCap = 'round';
  ctx.strokeStyle = color; ctx.globalAlpha = .28; ctx.lineWidth = 7; ctx.stroke();
  ctx.globalAlpha = 1; ctx.lineWidth = 2.4; ctx.stroke();
  ctx.beginPath(); ctx.arc(lastX, lastY, 5.5, 0, 7);
  ctx.fillStyle = '#fff'; ctx.fill();
  ctx.beginPath(); ctx.arc(lastX, lastY, 11, 0, 7);
  ctx.globalAlpha = .22; ctx.fillStyle = color; ctx.fill(); ctx.globalAlpha = 1;
}

// ---- 时间轴：给「速度」设计曲线，再积分成位置
// 原来是位置折线（KEYS），速度在进出照片处从 1x 硬切到 0.0125x——位置连着，
// 但速度不连续，看起来就是「猛刹一脚、再猛窜出去」。现在改成速度剖面：
// 匀速 → 半余弦减速 0.7s → 完全静止 hold 秒 → 半余弦加速 0.7s，
// 归一化后保证「巡航 + 加减速」正好等于 D.play、终点正好落在 D.dur；
// 素材停留是额外叠加的，见下面 holdsSum。
const RAMP = 0.70;                  // 加减速时长（播放秒）
const PWIN = [];                    // 每处照片的播放时间窗口 {a: 停住开始, b: 停住结束}
const TL = (function () {
  const ps = (D.photos || []).slice().sort((a, b) => a.t - b.t);
// 调试用：暴露排好序的照片点，出问题时能直接问「第 i 张在第几秒」
window.__ps = ps;
// 调试：每张照片「弹出时刻对应的轨迹时间」应与它自己的 t 一致，
// 差得多就说明进度和标点没对齐
window.__probe = () => ps.map(p => ({t: Math.round(p.t),
  a: +((p._a || 0)).toFixed(2), at: Math.round(routeAt(p._a || 0))}));
// 已经展示完的照片：窗口过去后缩成小图钉在轨迹旁，整条路线看下来像照片地图。
// 必须挂 window：drawFrame 在另一个作用域里，直接引用这里声明的 const 会
// 报 "ps is not defined"，整帧（车头、卡片）都画不出来。
window.__shown = [];
  const n = ps.length;
  // 素材停留**叠加**在巡航时长之上，不挤占轨迹节奏：
  //   视频按自身时长整段播完，图片/照片按固定停留。
  // 于是总时长 = D.play（轨迹巡航 + 加减速）+ 所有停留，
  // 也就是「30s + 视频素材总时长 + 3s × 图片素材数」。早期版本把停留塞进
  // D.play 里，素材一多轨迹就被压成几秒飞完全程，看起来像"时长算错了"。
  for (const ph of ps) {
    if (ph.clip) {
      const d = ph.clip.dur || 0;
      // 上限与 Python 侧 HOLD_MAX 保持一致（3600s），只防呆不裁剪：
      // 视频按自身时长整段播完，标签写多久就播多久。
      ph._hold = Math.max(0.6, Math.min(3600, d));
    }
  }
  // 纯照片点（没挂素材）仍按预算平分，同样叠加在 D.play 之上
  const plain = ps.filter(x => !x.clip);
  const clipHold = ps.reduce((a, ph) => a + (ph.clip ? ph._hold : 0), 0);
  const rest = D.play * 0.40;
  const baseHold = plain.length ? Math.min(2.8, Math.max(1.0, rest / plain.length)) : 0;
  // 一簇多张照片时按张数给停留，否则 10 张挤在 2.8 秒里会被一闪而过
  for (const x of plain) {
    x._hold = Math.max(baseHold, Math.min(6.0, 1.2 * Math.max(1, (x.shots || []).length)));
  }
  let holdsSum = clipHold;
  for (const x of plain) holdsSum += x._hold;

  // 给定 k（轨迹秒/播放秒），排出整条时间轴；总时长随 k 单调递减，二分求 k
  function build(k) {
    const segs = [], win = [];
    let p = 0, r = 0;
    const step = k * RAMP / 2;      // 半余弦段走的距离：平均速度 k/2
    // 先算好每张的落点：加速段必须知道「下一张在哪」，否则会冲过头
    const tlist = ps.map(ph => Math.min(Math.max(ph.t, 0), D.dur));
    for (let idx = 0; idx < ps.length; idx++) {
      const ph = ps[idx];
      // 素材时间必须落在轨迹内；而且**每一段的里程只能往前走**。
      // 两张素材间隔小于 step（=k*0.35）时，减速段原来会从「上一段加速后的
      // 位置」退回到「照片时间的位置」，回放里就是轨迹冲出去又折返回来
      // （只有加了照片才出现，因为视频之间通常隔得够远）。
      const phT = tlist[idx];
      const nextT = idx + 1 < ps.length ? tlist[idx + 1] : D.dur;
      const cruiseTo = Math.max(r, phT - step);
      const cruiseDur = (cruiseTo - r) / k;
      if (cruiseDur > 1e-6) segs.push({ p0: p, p1: p + cruiseDur, r0: r, r1: cruiseTo, e: 0 });
      p += cruiseDur; r = cruiseTo;
      const decelTo = Math.max(r, phT);              // 不倒退
      segs.push({ p0: p, p1: p + RAMP, r0: r, r1: decelTo, e: -1 });   // 减速
      p += RAMP; r = decelTo;
      ph._a = p; ph._b = p + ph._hold;      // 轮播用：窗口起止
      win.push({ ph, a: p, b: p + ph._hold });
      segs.push({ p0: p, p1: p + ph._hold, r0: r, r1: r, e: 0 });   // 停住
      p += ph._hold;
      // 加速段绝不能越过**下一张**的位置：照片密集时（间隔 < step）原来会
      // 冲过去，下一张只能停在「已经超过自己」的地方，表现就是进度早就过了
      // 标点、卡片才弹出来，小图也被钉在路过之后的位置。
      const accelTo = Math.min(r + step, nextT, D.dur);
      segs.push({ p0: p, p1: p + RAMP, r0: r, r1: accelTo, e: 1 });  // 加速
      p += RAMP; r = accelTo;
    }
    if (r < D.dur) segs.push({ p0: p, p1: p + (D.dur - r) / k, r0: r, r1: D.dur, e: 0 });
    p = segs.length ? segs[segs.length - 1].p1 : 0;
    return { segs, win, total: p };
  }

  let lo = 0.5, hi = 8000, best = build(10);
  for (let i = 0; i < 48; i++) {
    const mid = (lo + hi) / 2, t = build(mid);
    // 只把「巡航 + 加减速」压进 D.play；停留是额外加的
    if (t.total - holdsSum > D.play) lo = mid; else { hi = mid; best = t; }
  }
  // 极端情况：素材多到「光加减速就超过巡航预算」，二分无解（best 还停在
  // 初始的 build(10)，会把片子拉成几十秒的慢动作）。退化成轨迹瞬间走完，
  // 至少每条素材都完整放到。
  if (best.total - holdsSum > D.play + 0.05) best = build(8000);
  for (const w of best.win) PWIN.push(Object.assign({}, w.ph, { a: w.a, b: w.b }));
  return best;
})();

// 整条片子的真实总时长：巡航预算 + 所有素材停留
// 时间轴极端情况下（素材时间全挤在一起 / 时长为 0）可能算出 NaN/0，
// 那样 playT < TOTAL 永远为假，播放第一帧就停——表现就是「只有搓进度条才动」。
const TOTAL = (Number.isFinite(TL.total) && TL.total > 0) ? TL.total : Math.max(1, D.play);

function routeAt(p) {
  if (p <= 0) return 0;
  if (p >= TOTAL) return D.dur;
  const segs = TL.segs;
  let lo = 0, hi = segs.length - 1;
  while (lo < hi) {                    // 找 p 落在哪一段
    const m = (lo + hi) >> 1;
    if (p > segs[m].p1) lo = m + 1; else hi = m;
  }
  const g = segs[lo];
  const span = g.p1 - g.p0;
  if (!(span > 1e-9)) return g.r1;
  let u = (p - g.p0) / span;
  u = u < 0 ? 0 : u > 1 ? 1 : u;
  if (g.e === 0) return g.r0 + (g.r1 - g.r0) * u;
  // 半余弦：起点速度 = 2x 平均、终点 = 0（减速），反之即加速
  const f = g.e < 0 ? u + Math.sin(Math.PI * u) / Math.PI
                    : u - Math.sin(Math.PI * u) / Math.PI;
  return g.r0 + (g.r1 - g.r0) * f;
}

// 车头位置：在 i-1 与 i 之间按时间插值。直接用 px[i] 是 1 Hz 采样，
// 屏幕上每点差 1.8 px，慢速段会变成「每 2.5 秒跳一下」的台阶。
function headAt(rt) {
  const i = idxAt(rt);
  if (i <= 0) return { i: 0, j: 0, f: 0, x: px[0], y: py[0] };
  const a = T[i - 1], b2 = T[i];
  let f = b2 > a ? (rt - a) / (b2 - a) : 1;
  f = f < 0 ? 0 : f > 1 ? 1 : f;
  return { i: i, j: i - 1, f: f,
           x: px[i - 1] + (px[i] - px[i - 1]) * f,
           y: py[i - 1] + (py[i] - py[i - 1]) * f };
}

// ---- 路径（分段：GPS 丢失处不连直线）
function pathOf(from, to) {
  const p = new Path2D();
  let started = false;
  for (let i = from; i < to; i++) {
    if (i > from && D.seg[i] !== D.seg[i - 1]) started = false;
    if (!started) { p.moveTo(px[i], py[i]); started = true; }
    else p.lineTo(px[i], py[i]);
  }
  return p;
}
// doneIdx 从 -1 起步：空 Path2D 的第一次 lineTo 会退化成 moveTo，
// 所以循环必须从 k=0 把 px[0] 也喂进去，绿线才会从起点画起。
// 原来以 0 起步时第一次喂的是 px[1]，px[0]→px[1] 那一段（trim 后约 60 m）
// 就一直是白的 —— 表现为起点绿圆点与绿线之间脱开一截。
let restPath = null, donePath = new Path2D(), doneIdx = -1;

// ---- 底图
// 压暗在开机时烘焙进一张离屏画布：每帧对 1080×1920 做一次 filter 是纯浪费，
// 而且滤镜+缩放在同一帧里叠着做，交互播放会掉帧。
let baseBaked = null;
/* 没有高德 Key 时（或显式 GARMIN_MAP=0）的底板。
   以前这里是纯色 #0E131A：轨迹一条细线浮在纯黑上，整个卡片看着像没加载出来。
   现在烘焙一层冷色径向渐变 + 细网格，既压得住轨迹，也让「无底图」看起来是
   设计而不是故障 —— 没配 Key 的用户是多数，这个观感值这点开销。 */
function bakeGrid() {
  const c = document.createElement('canvas');
  c.width = W; c.height = H;
  const g = c.getContext('2d');
  const grd = g.createRadialGradient(W / 2, H * 0.42, 0, W / 2, H * 0.42, W * 0.78);
  grd.addColorStop(0, '#122033');
  grd.addColorStop(0.55, '#0C1420');
  grd.addColorStop(1, '#070A10');
  g.fillStyle = grd; g.fillRect(0, 0, W, H);
  g.strokeStyle = 'rgba(96,165,250,.085)'; g.lineWidth = 1;
  for (let x = 0; x < W; x += 64) {
    g.beginPath(); g.moveTo(x + .5, 0); g.lineTo(x + .5, H); g.stroke();
  }
  for (let y = 0; y < H; y += 64) {
    g.beginPath(); g.moveTo(0, y + .5); g.lineTo(W, y + .5); g.stroke();
  }
  baseBaked = c;
}
function bakeBase() {
  const im = IMG.get(D.base);
  if (!im) { bakeGrid(); return; }
  const V = D.view || {k: 1, dx: 0, dy: 0};
  const c = document.createElement('canvas');
  c.width = W; c.height = H;
  const g = c.getContext('2d');
  // 底图位图 1152×2048 比画布大一圈：k>=1 且 (dx,dy) 已夹进合法区间就能盖满
  // 画布（v46 起）；这层底色只作安全网：底图解码失败 / 尺寸异常时才露出来。
  g.fillStyle = '#0E131A'; g.fillRect(0, 0, W, H);
  // 高德静态图是浅底，压在深色看板上会抢主体，压暗到「看得到路名」就够。
  // 9 参 drawImage：源是全图，目标画幅按**位图坐标系** BW×BH 乘 k，再平移
  // (dx,dy)。Python 侧的轨迹点（to_px×2）已用同一组 (k,dx,dy) 变换过，
  // 两者必须严格同源，否则路网和轨迹会错开。
  g.filter = 'brightness(.60) saturate(.72) contrast(1.04)';
  const nw = iwOf(im) || W, nh = ihOf(im) || H;
  g.drawImage(im, 0, 0, nw, nh, V.dx, V.dy, BW * V.k, BH * V.k);
  g.filter = 'none';
  g.fillStyle = 'rgba(9,13,19,.30)';
  g.fillRect(0, 0, W, H);
  baseBaked = c;
}

function drawMap(scale, cx, cy) {
  ctx.save();
  if (scale !== 1) {
    ctx.translate(W / 2, H / 2); ctx.scale(scale, scale); ctx.translate(-cx, -cy);
  }
  if (!baseBaked) bakeGrid();
  if (baseBaked) {
    ctx.imageSmoothingQuality = 'high';
    ctx.drawImage(baseBaked, 0, 0);
    ctx.imageSmoothingQuality = 'low';
  } else {
    ctx.fillStyle = '#0E131A'; ctx.fillRect(0, 0, W, H);
  }
  ctx.restore();
}

function drawTrack(rt, hd) {
  const i = hd.i;
  if (!restPath) restPath = pathOf(0, N);
  ctx.lineCap = 'round'; ctx.lineJoin = 'round';
  ctx.strokeStyle = 'rgba(6,10,14,.55)'; ctx.lineWidth = 10; ctx.stroke(restPath);
  ctx.strokeStyle = 'rgba(255,255,255,.42)'; ctx.lineWidth = 6; ctx.stroke(restPath);

  // donePath 只走到 i-1：i-1 与车头之间那半个点由车头圆点盖住。
  // doneIdx 初值 -1 让循环从 k=0 起，空路径首个 lineTo 会落到 px[0]，
  // 起点那一段才不会漏（见 doneIdx 声明处的说明）。
  const last = Math.max(i - 1, 0);
  if (last < doneIdx) { donePath = pathOf(0, last + 1); doneIdx = last; }
  for (let k = doneIdx + 1; k <= last; k++) donePath.lineTo(px[k], py[k]);
  if (last > doneIdx) doneIdx = last;
  // 阴影模糊很贵（2856 点 × 26px 模糊），用两层递减 alpha 的描边代替，远看一样
  ctx.strokeStyle = 'rgba(52,211,153,.22)'; ctx.lineWidth = 22; ctx.stroke(donePath);
  ctx.strokeStyle = 'rgba(52,211,153,.30)'; ctx.lineWidth = 15; ctx.stroke(donePath);
  ctx.strokeStyle = ACCENT; ctx.lineWidth = 10; ctx.stroke(donePath);
  ctx.beginPath(); ctx.moveTo(px[last], py[last]); ctx.lineTo(hd.x, hd.y);
  ctx.lineWidth = 10; ctx.stroke();

  // 起点 / 终点：与活动图（actcard._pins）同款——绿圆起、红方终，深色描边；
  // 起终点几乎重合（绕圈）时并成一套：红方块罩在外面、绿点嵌在中心。
  ctx.lineWidth = 3; ctx.strokeStyle = '#0F1319';
  const sx0 = px[0], sy0 = py[0], ex0 = px[N - 1], ey0 = py[N - 1];
  if (Math.hypot(ex0 - sx0, ey0 - sy0) < 26) {
    const hf0 = 13;
    ctx.fillStyle = '#E05555';
    ctx.beginPath();
    if (ctx.roundRect) ctx.roundRect(ex0 - hf0, ey0 - hf0, hf0 * 2, hf0 * 2, 3);
    else ctx.rect(ex0 - hf0, ey0 - hf0, hf0 * 2, hf0 * 2);
    ctx.fill(); ctx.stroke();
    ctx.beginPath(); ctx.arc(ex0, ey0, 7, 0, 7);
    ctx.fillStyle = '#2FBF8F'; ctx.fill();
    ctx.lineWidth = 1.5; ctx.stroke();
  } else {
    ctx.beginPath(); ctx.arc(sx0, sy0, 11, 0, 7);
    ctx.fillStyle = '#2FBF8F'; ctx.fill(); ctx.stroke();
    const hf0 = 11;
    ctx.beginPath();
    if (ctx.roundRect) ctx.roundRect(ex0 - hf0, ey0 - hf0, hf0 * 2, hf0 * 2, 2.5);
    else ctx.rect(ex0 - hf0, ey0 - hf0, hf0 * 2, hf0 * 2);
    ctx.fillStyle = '#E05555'; ctx.fill(); ctx.stroke();
  }

  // 每公里打点：只在经过后显示，不提前标注。KM_MARKS 在载入时算好，
  // 逐帧只查表；T[k] 是该公里点的时间，用 T[k] <= rt 判断，seek 到任意秒
  // 都能立刻得出该显示哪些点。黑圆点 + 白数字居中，圆半径按数字宽度自适应
  // （两位数 10/11 也放得下），一圈细白描边让黑点从绿线/底图上浮出来。
  // 贴着轨迹铺：**不左右平移、不跳过**。相邻公里挨得近就让它重叠 —— 号码
  // 一个都不能少，重叠远比漏号可接受（之前按 40px 圆心距做避让，实际每公里
  // 只有 15~20px，看着并不重叠也被判成碰撞，于是成片漏号）。
  // 唯一要处理的例外：两个公里落到同一个采样点时（采样比 1km 还稀），沿
  // **轨迹切线**错开半格，否则后画的会把前一个整块盖掉。
  // 升序遍历：大数字后画，自然压在小数字上面（用户要求「大的在上」）。
  const usedK = new Map();
  for (const [km, k] of KM_MARKS) {
    if (T[k] > rt) continue;   // 还没跑到：不画，不提前透露后面的公里点
    const label = String(km);
    ctx.font = '700 26px ' + F;
    const rad = Math.max(19, ctx.measureText(label).width / 2 + 9);
    const i0 = Math.max(0, k - 1), i1 = Math.min(N - 1, k + 1);
    const tx = px[i1] - px[i0], ty = py[i1] - py[i0];
    const tlen = Math.sqrt(tx * tx + ty * ty) || 1;
    const cnt = usedK.get(k) || 0;
    usedK.set(k, cnt + 1);
    // 同一采样点撞车时**往前走**：往后退会让 6 画到 5 的前面（用户看到的
    // 「5 出现在 6 后面」就是这个）。方向必须和行进方向一致。
    const ahead = cnt * rad * 0.95;
    const lx = px[k] + tx / tlen * ahead;
    const ly = py[k] + ty / tlen * ahead;
    ctx.beginPath(); ctx.arc(lx, ly, rad, 0, 7);
    ctx.fillStyle = '#0F1319'; ctx.fill();
    ctx.lineWidth = 2; ctx.strokeStyle = 'rgba(255,255,255,.88)'; ctx.stroke();
    ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
    ctx.fillStyle = '#fff';
    ctx.fillText(label, lx, ly + 1);
    ctx.textAlign = 'left'; ctx.textBaseline = 'alphabetic';
  }

  // 照片点
  for (const p of (D.photos || [])) {
    const done = rt >= p.t;
    ctx.beginPath(); ctx.arc(p.x, p.y, done ? 15 : 11, 0, 7);
    ctx.fillStyle = done ? '#fff' : 'rgba(255,255,255,.6)'; ctx.fill();
    ctx.lineWidth = 5; ctx.strokeStyle = ACCENT; ctx.stroke();
  }

  // 展示过的照片缩成小图留在轨迹旁：走完一处就在那儿钉一张，
  // 越早的越淡（不抢当前画面），整条路线看下来就是「照片地图」。
  try {
  const SHOWN = window.__shown || [];
  const PLACED = window.__placed || (window.__placed = []);
  const MW = 84, MH = 84;
  // 照片密集时小图会叠在一起：沿标记点四周 12 个方向、由近到远找空位，
  // 全被占了就选重叠面积最小的那个。位置**只算一次**（存在 p._mx/_my），
  // 之后每帧不再动，否则画面会抖。
  const DIRS = [[1, 0], [-1, 0], [0, -1], [0, 1], [1, -0.6], [1, 0.6],
                [-1, -0.6], [-1, 0.6], [0.6, -1], [0.6, 1], [-0.6, -1], [-0.6, 1]];
  const overlap = r => {
    let sum = 0;
    for (const q of PLACED) {
      const ox = Math.min(r.x + r.w, q.x + q.w) - Math.max(r.x, q.x);
      const oy = Math.min(r.y + r.h, q.y + q.h) - Math.max(r.y, q.y);
      if (ox > 0 && oy > 0) sum += ox * oy;
    }
    return sum;
  };
  for (const p of (window.__ps || [])) {
    if (p._done || !p._b || playT <= p._b + 0.05) continue;
    p._done = true;
    SHOWN.push(p);
    if (!isFinite(p.x) || !isFinite(p.y)) continue;
    // 一簇几张就并排几张（最多 2 张，其余用角标 +N）：以前只画 shots[0]，
    // 同一地点拍的其余照片永远看不到。
    const ns = (p.shots || []).length;
    const cells = Math.min(Math.max(ns, 1), 2);
    const mw = cells > 1 ? MW * 2 + 6 : MW;
    let best = null, bestOv = Infinity;
    // 最多只推到 80px：再远看起来就跟标记点没关系了，宁可轻微重叠
    for (const d of [24, 38, 52, 66, 80]) {
      for (const [ux, uy] of DIRS) {
        let x = p.x + ux * (d + mw / 2) - mw / 2;
        let y = p.y + uy * (d + MH / 2) - MH / 2;
        x = Math.max(16, Math.min(W - 16 - mw, x));
        y = Math.max(140, Math.min(H - 170 - MH, y));
        const r = { x, y, w: mw, h: MH };
        const ov = overlap(r);
        if (ov === 0) { best = r; bestOv = 0; break; }
        if (ov < bestOv) { bestOv = ov; best = r; }
      }
      if (bestOv === 0) break;
    }
    if (best) { p._mx = best.x; p._my = best.y; PLACED.push(best); }
  }
  for (let k = 0; k < SHOWN.length; k++) {
    const p = SHOWN[k];
    if (p._mx == null) continue;
    const all = p.shots || [];
    const ns = all.length;
    const cells = Math.min(Math.max(ns, 1), 2);
    const w = MW, h = MH;
    // 统一不透明：这些都是路线上真实拍过的点，地位相同，不该按早晚分等级。
    ctx.save();
    ctx.globalAlpha = 0.94;
    for (let j = 0; j < cells; j++) {
      const s0 = all[j];
      const im = s0 && IMG.get(s0.src);
      if (!im) continue;
      const x = p._mx + j * (w + 6), y = p._my;
      rr(x - 3, y - 3, w + 6, h + 6, 13);
      ctx.fillStyle = 'rgba(255,255,255,.94)'; ctx.fill();
      ctx.save();
      rr(x, y, w, h, 10); ctx.clip();
      const iw = iwOf(im) || w, ih = ihOf(im) || h;
      const sc0 = Math.max(w / iw, h / ih);
      ctx.drawImage(im, x + (w - iw * sc0) / 2, y + (h - ih * sc0) / 2,
                    iw * sc0, ih * sc0);
      ctx.restore();
    }
    // 超过 2 张时右下角标 +N，告诉用户这一处还有几张（卡片里会逐张轮播）
    if (ns > 2) {
      const bx = p._mx + cells * (w + 6) - 8, by = p._my + h - 6;
      ctx.beginPath(); ctx.arc(bx, by, 18, 0, 7);
      ctx.fillStyle = 'rgba(8,12,18,.82)'; ctx.fill();
      ctx.lineWidth = 2; ctx.strokeStyle = 'rgba(255,255,255,.85)'; ctx.stroke();
      ctx.fillStyle = '#fff';
      ctx.font = '700 17px ' + F;
      ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      ctx.fillText('+' + (ns - 2), bx, by);
      ctx.textAlign = 'left'; ctx.textBaseline = 'alphabetic';
    }
    ctx.restore();
  }
  } catch (e) { console.warn('缩略图绘制失败', e); window.__miniErr = String(e && e.message || e); }

  // 车头（插值位置，不是离散轨迹点）
  ctx.beginPath(); ctx.arc(hd.x, hd.y, 26, 0, 7);
  ctx.fillStyle = 'rgba(52,211,153,.16)'; ctx.fill();
  ctx.beginPath(); ctx.arc(hd.x, hd.y, 21, 0, 7); ctx.fillStyle = '#fff'; ctx.fill();
  ctx.beginPath(); ctx.arc(hd.x, hd.y, 11, 0, 7); ctx.fillStyle = ACCENT; ctx.fill();
  return i;
}

function drawShades() {
  let g = ctx.createLinearGradient(0, 0, 0, 520);
  g.addColorStop(0, 'rgba(6,9,13,.93)');
  g.addColorStop(.45, 'rgba(6,9,13,.72)');
  g.addColorStop(1, 'rgba(6,9,13,0)');
  ctx.fillStyle = g; ctx.fillRect(0, 0, W, 520);
  g = ctx.createLinearGradient(0, H - 430, 0, H);
  g.addColorStop(0, 'rgba(6,9,13,0)');
  g.addColorStop(.55, 'rgba(6,9,13,.72)');
  g.addColorStop(1, 'rgba(6,9,13,.95)');
  ctx.fillStyle = g; ctx.fillRect(0, H - 430, W, 430);
}

// ---- 左上角数据卡
function drawHud(hd, rt) {
  const i = hd.i, j = hd.j, f = hd.f;
  ctx.textBaseline = 'alphabetic'; ctx.textAlign = 'left';
  ctx.letterSpacing = '4px';
  ctx.font = '600 22px ' + F; ctx.fillStyle = '#7C8A99';
  ctx.fillText('轨迹回放', 52, 100);
  ctx.letterSpacing = '0px';

  ctx.shadowColor = 'rgba(0,0,0,.6)'; ctx.shadowBlur = 18;
  ctx.font = '700 44px ' + F; ctx.fillStyle = '#EEF3F8';
  ctx.fillText(D.title, 52, 156);
  ctx.font = '400 21px ' + F; ctx.fillStyle = '#8C99A8';
  ctx.fillText(D.sub, 52, 194);
  ctx.shadowBlur = 0; ctx.shadowColor = 'transparent';

  // 面板
  ctx.save();
  ctx.shadowColor = 'rgba(0,0,0,.45)'; ctx.shadowBlur = 50; ctx.shadowOffsetY = 18;
  rr(52, 220, 506, 238, 26);
  ctx.fillStyle = 'rgba(16,21,28,.76)'; ctx.fill();
  ctx.restore();
  rr(52, 220, 506, 238, 26);
  ctx.strokeStyle = 'rgba(255,255,255,.08)'; ctx.lineWidth = 1.5; ctx.stroke();

  // 当前里程/配速/心率都插值：1 Hz 采样直接取值会一秒一跳
  const curD = DIST[j] + (DIST[i] - DIST[j]) * f;
  const kmv = (curD / 1000).toFixed(2);
  const pace = paceAt(rt);
  const paceV = D.is_bike ? (pace ? (3600 / pace).toFixed(1) : '—') : fmtPace(pace);
  const paceU = D.is_bike ? 'km/h' : '/km';
  const hrV = hrAtT(rt);
  const hrS = hrV == null ? '—' : String(Math.round(hrV));
  // 窗口按时间倒推 30 分钟：不足则从 0 累积，超过后随播放头滑动
  const t0 = Math.max(0, rt - SPARK_WIN);

  // 配速（主数字）+ 最近 30 分钟走势
  ctx.font = '400 18px ' + F; ctx.fillStyle = '#788696';
  ctx.fillText(D.is_bike ? '速度' : '配速', 78, 268);
  ctx.font = '700 46px ' + F; ctx.fillStyle = '#E9EFF6';
  ctx.fillText(paceV, 78, 322);
  const paceW = ctx.measureText(paceV).width;   // 必须在 46px 下量，切小字再量会压到数字上
  ctx.font = '600 20px ' + F; ctx.fillStyle = '#8494A3';
  ctx.fillText(paceU, 78 + paceW + 8, 322);
  drawSpark(286, 252, 250, 74, t0, rt,
    (t) => { const p = paceRaw(t); return D.is_bike ? (p ? 3600 / p : null) : p; },
    '#E9EFF6', 5, 60);

  // 心率（同窗口）+ 走势
  ctx.font = '400 18px ' + F; ctx.fillStyle = '#788696';
  ctx.fillText('心率', 78, 372);
  ctx.font = '700 42px ' + F; ctx.fillStyle = '#FF7A6B';
  ctx.fillText(hrS, 78, 420);
  const hrW = ctx.measureText(hrS).width;
  ctx.font = '600 20px ' + F; ctx.fillStyle = '#8494A3';
  ctx.fillText('bpm', 78 + hrW + 8, 420);
  drawSpark(286, 352, 250, 68, t0, rt, hrAtT, '#FF7A6B', 0, 30);

  // 距离 · 用时同一行（原来里程是大字、用时在三格里，读起来是三件事）
  ctx.font = '700 27px ' + F; ctx.fillStyle = '#B6C3D0';
  ctx.fillText(kmv + ' km  ·  ' + fmtClock(rt), 78, 450);
}

// ---- 底部进度
function drawFoot(rt) {
  const x0 = 52, x1 = W - 52, y = 1806;
  ctx.textAlign = 'right'; ctx.font = '400 14px ' + F; ctx.fillStyle = '#4E5A68';
  ctx.fillText('地图数据 © 高德地图', x1, 1778);
  if (VIDS.size && !audioOn && QS.get('export') !== '1') {
    ctx.font = '400 16px ' + F; ctx.fillStyle = 'rgba(255,255,255,.38)';
    ctx.fillText('点击画面开启原声（浏览器默认静音自动播放）', x1, 1746);
  }
  ctx.textAlign = 'left';

  rr(x0, y, x1 - x0, 8, 4); ctx.fillStyle = 'rgba(255,255,255,.16)'; ctx.fill();
  const pct = Math.max(0, Math.min(1, rt / Math.max(D.dur, 1)));
  const wx = (x1 - x0) * pct;
  if (wx > 2) {
    const g = ctx.createLinearGradient(x0, 0, x0 + wx, 0);
    g.addColorStop(0, 'rgba(52,211,153,.55)'); g.addColorStop(1, ACCENT);
    rr(x0, y, wx, 8, 4); ctx.fillStyle = g; ctx.fill();
  }
  const hx = x0 + wx;
  ctx.beginPath(); ctx.arc(hx, y + 4, 11, 0, 7); ctx.fillStyle = '#fff';
  ctx.shadowColor = 'rgba(52,211,153,.85)'; ctx.shadowBlur = 26; ctx.fill();
  ctx.shadowBlur = 0;

  ctx.font = '400 19px ' + F; ctx.fillStyle = '#7E8C9B';
  ctx.fillText('起点', x0, 1852);
  ctx.textAlign = 'right'; ctx.fillText('终点', x1, 1852);
  ctx.textAlign = 'center';
  ctx.fillText((D.dist / 1000).toFixed(2) + ' km · ' + fmtClock(D.dur), (x0 + x1) / 2, 1852);
  ctx.textAlign = 'left';
}

// ---- 照片卡 / 实况卡
// 视频用 <video> + drawImage 直接上画布：实测 1080×1920 逐帧 seek 2.6 ms，
// 比"先抽成帧序列"省得多（抽帧 389 KB/帧，2 秒就 23 MB），也不用担心解码内存。
const VIDS = new Map();
function ensureVideo(src) {
  if (!src) return null;
  let v = VIDS.get(src);
  if (v) return v;
  v = document.createElement('video');
  v.src = toURL(src);
  v.muted = true;                 // 自动播放得先静音，用户点了再开声音
  v.playsInline = true; v.preload = 'auto';
  VIDS.set(src, v);
  return v;
}

// 真机 WebView 里 `seeked` 只代表定位完成，不代表这一帧已经解码好；
// 直接 drawImage(video) 会画出黑帧，成片里就是「视频卡片黑屏频闪」。
// 每帧先用 24×24 小画布探一下平均亮度，只有确实有画面才更新缓存；
// 黑帧一律复用上一张有效画面 —— 最坏是短暂停住，绝不会闪黑。
const VLAST = new Map();          // src -> {c, w, h}
// 导出时的视频抽帧状态：VSTEP 是「当前落在哪一格」，VDONE 是「这一格
// 已经抓过画面」。播放模式不走 syncVideo，两个 Map 都是空的，于是
// videoFrame 每帧正常抓新画面，不受影响。
const CLIP_FPS = 12;              // 卡片画面每秒更新 12 次（成片仍 24fps）
// 8fps 时卡片动起来明显一顿一顿（用户反馈「卡顿感」），成片是 24fps、
// 只是卡片画面被按住 3 帧。改成 12fps：每格少 2 帧的间隔，肉眼顺很多；
// 分辨率让到 720px 换回体积——12/8 × (720/840)² ≈ 1.10，字节几乎没有变多。
const VSTEP = new Map();          // src -> 抽帧格号
const VDONE = new Map();          // src -> 已完成抓帧的格号
const WAITED = new Set();         // src -> 已经等过「视频就绪」，别每帧等
const VPROBE = document.createElement('canvas');
VPROBE.width = 24; VPROBE.height = 24;
const vpctx = VPROBE.getContext('2d', {willReadFrequently: true});

// ---- 导出期「按段预抽帧」----------------------------------------------
// 旧路径每遇一个新抽帧格就 v.currentTime = want，等 seeked / 120ms，然后
// 从 <video> 里 drawImage 两次（24×24 亮度探测 + 卡片整帧重绘）。后两步在
// Android WebView 上是**同步等解码器**：随机 seek 后要从最近关键帧解几十
// 帧，几百毫秒一格很常见，6 秒素材就能拖到几分钟。更糟的是 seek 期间
// readyState 会短暂掉到 1，旧版 WAITED 记过一次就不再等、也不推进 VSTEP，
// 画面会永久停在某一帧（音轨是原生独立解码的，所以照常播）——这就是真机
// 上「画面中间暂停、声音正常」。
// 现在改成：进入某段素材时一次性**顺序**把整段抽成小画布数组，渲染循环
// 只读缓存位图，零 seek、零解码等待。按段缓存、切段释放，内存有硬上限。
const VPRE = { src: null, fps: CLIP_FPS, frames: [], w: 0, h: 0, lit: 0,
               native: false, base: '', n: 0, dead: new Set() };
const VPFAIL = new Set();      // 预抽失败的素材回退到逐格 seek
let exportMode = false;
let VREL = 0;                  // 当前帧在素材内的相对秒数（缓存索引用）
const PRE_MAX = 72;            // PC 端兜底上限（App 端走原生抽帧，不进这里）
const PRE_SEEK_MS = 150;       // 兜底单格 seek 上限；PC Chrome 上几十毫秒就到位
const PRE_LONG = 840;          // 预抽画布长边 = 卡片显示上限，1:1 不放大
// 原生帧的滑动窗口：只保留「前方 2 秒 + 身后 0.5 秒」的已解码帧。
// 长素材按时长抽足 12fps（30 秒 360 帧、60 秒 720 帧），全量 decode 要
// 400~800MB，必须按播放位置惰性解码、释放身后的旧帧，内存恒定在 ~34MB。
const CLIP_WIN_AHEAD = 24;
const CLIP_WIN_KEEP = 6;

// 原生抽好的素材帧（v48）：App 在起 WebView 之前就用 MediaMetadataRetriever
// 把每段视频按 12fps 抽成缩略 JPEG，页面只读 <img>。
// `CIMG.get(ci)` = {base, n, fps, w, h}（只存元数据，帧见 ensureClipWindow）；
// `CIREADY` 表示 `_clips.json` 读到了。一旦 CIREADY，凡是没有帧（n === 0）
// 的素材一律静态封面 —— 绝不再在 WebView 里 `drawImage(<video>)`：那一步
// 会**同步**等解码器出帧，主线程被占住时 setTimeout 兜底也跑不了，真机上
// 能把一段 6 秒素材拖到 5 分钟以上，最后被编码线程判死（「第 N 帧没送到」）。
const CIMG = new Map();
let CIREADY = false;
async function loadClipImages(run) {
  if (!run) return;
  try {
    const r = await fetch('_frames/' + run + '/_clips.json', {cache: 'no-store'});
    if (!r.ok) return;
    const obj = await r.json();
    for (const k in obj) {
      const it = obj[k] || {};
      const n = it.n | 0;
      CIMG.set(+k, {n: n, fps: it.fps || CLIP_FPS, w: it.w | 0, h: it.h | 0,
                    base: '_frames/' + run + '/c' + k + '/'});
    }
    CIREADY = true;
  } catch (e) { /* 没有原生帧（PC 端 / 老服务）就走页面预抽兜底 */ }
}

// 原生帧滑动窗口：把 [idx-身后, idx+前方] 的帧解码好，释放窗口外的旧帧。
// 导出按时间单调前进，每次只新增 0~2 帧 decode；切段时 preloadClip 清空
// VPRE.frames 释放整组。以前 loadClipImages 一次性 decode 全部素材的全部帧
// （96 帧≈107MB/段，长素材按 12fps 抽 360 帧≈400MB/段）会直接 OOM。
async function ensureClipWindow(clip, rel) {
  if (!VPRE.native || !clip || VPRE.src !== clip.src) return;
  const idx = Math.max(0, Math.min(VPRE.n - 1,
    Math.floor(Math.max(0, rel) * VPRE.fps)));
  const lo = Math.max(0, idx - CLIP_WIN_KEEP);
  const hi = Math.min(VPRE.n - 1, idx + CLIP_WIN_AHEAD);
  for (let j = 0; j < lo; j++) {
    if (VPRE.frames[j]) VPRE.frames[j] = null;
  }
  const jobs = [];
  for (let j = lo; j <= hi; j++) {
    if (VPRE.frames[j] || VPRE.dead.has(j)) continue;
    const im = new Image();
    im.src = VPRE.base + j + '.jpg';
    VPRE.frames[j] = im;
    jobs.push({j: j, im: im});
  }
  if (!jobs.length) return;
  await Promise.all(jobs.map(function (x) {
    return x.im.decode ? x.im.decode().catch(() => null) : Promise.resolve();
  }));
  // 坏图（404/解码失败）拨掉并记住，不重复重试；videoFrame 会退回上一帧
  for (let k = 0; k < jobs.length; k++) {
    const x = jobs[k];
    if (!x.im.naturalWidth) {
      VPRE.dead.add(x.j);
      if (VPRE.frames[x.j] === x.im) VPRE.frames[x.j] = null;
    }
  }
}

// 这一段素材**真正的画面比例**：以解码出来的帧为准。
//
// 为什么要这样：`clip.w/h/rotate` 是**登记值**（导入时按容器元数据记的），转码、
// 丢掉 orientation hint、或者登记那一刻判断错了，都会和实际帧对不上。拿登记值
// 去定卡片的框，横屏素材就会被塞进竖格子 —— 成片里就是「人被拉长、字幕变瘦」。
// 而 `<video>` 的 videoWidth/Height 是**已经应用过旋转矩阵**的显示尺寸，
// 原生预抽帧（VPRE）也已经把旋转烘进像素，两者都直接可用、都不需要再转。
//
// 返回 [宽, 高, 是否已摆正]：第三项为 true 时，调用方**不能再转一次**。
function clipFrame(c) {
  // ① 后端已经用 probe 读过**真正送进浏览器的那个文件**：w/h 就是显示尺寸，
  //    直接信它（不按 rotate 再转）——最稳，且不会随视频加载时机抖动。
  if (c.disp && c.w && c.h) return [c.w, c.h, true];
  // ② 老数据没有 disp 标记：退到运行时。`videoWidth/Height` 已应用旋转矩阵，
  //    原生预抽帧（VPRE）也把旋转烘进像素了，两者都是「已摆正」。
  const v = VIDS.get(c.src);
  if (v && v.videoWidth && v.videoHeight) return [v.videoWidth, v.videoHeight, true];
  if (VPRE.src === c.src && VPRE.w && VPRE.h) return [VPRE.w, VPRE.h, true];
  const rot = (((c.rotate || 0) % 360) + 360) % 360;
  const swp = (rot === 90 || rot === 270);
  const cw = c.w || 1080, ch = c.h || 1920;
  return [swp ? ch : cw, swp ? cw : ch, false];
}

function preSize(clip) {
  const [cw0, ch0] = clipFrame(clip);
  const k = Math.min(840 / cw0, 780 / ch0, 1.5);
  const cw = Math.max(1, Math.round(cw0 * k)), ch = Math.max(1, Math.round(ch0 * k));
  const s = Math.min(1, PRE_LONG / Math.max(cw, ch));
  return [Math.max(1, Math.round(cw * s)), Math.max(1, Math.round(ch * s))];
}
function preCanvas(w, h) {
  const c = document.createElement('canvas'); c.width = w; c.height = h;
  return c;
}
// 顺序 seek：严格等 seeked（带上限），超时也继续——顺序推进不会像随机
// seek 那样把解码器来回拽，而且整段只做一次，不占渲染循环的关键路径。
function seekExact(v, t, ms) {
  return new Promise(res => {
    if (Math.abs(v.currentTime - t) <= 0.001 && !v.seeking) return res();
    let hit = false, tm = null;
    const done = () => {
      if (hit) return;
      hit = true;
      if (tm) clearTimeout(tm);
      v.removeEventListener('seeked', done);
      res();
    };
    tm = setTimeout(done, ms || PRE_SEEK_MS);
    v.addEventListener('seeked', done, { once: true });
    try { v.currentTime = t; } catch (e) { done(); }
  });
}
function probeLit(v) {
  try {
    if (v.readyState < 2) return false;
    vpctx.drawImage(v, 0, 0, 24, 24);
    const d = vpctx.getImageData(0, 0, 24, 24).data;
    let sum = 0;
    for (let i = 0; i < d.length; i += 4) sum += d[i] + d[i + 1] + d[i + 2];
    return sum > 24 * 24 * 3 * 8;
  } catch (e) { return false; }
}
// 黑帧复用上一格画面，首格黑则用首帧缩略图，保证任何时刻都有确定帧：
// 既不会中途冻结，也不会闪黑。每格是独立画布，不是共用一张。
async function preloadClip(clip) {
  VPRE.src = clip.src; VPRE.frames = []; VPRE.lit = 0; VREL = 0;
  VPRE.native = false; VPRE.base = ''; VPRE.n = 0;
  VPRE.dead = new Set();
  const ci = (clip.ci == null) ? -1 : +clip.ci;
  // 原生已经抽好：只挂元数据 + 解码开头窗口，零 seek。
  // 全套帧不再一次性 decode（长素材 360 帧≈400MB），后面的帧在导出循环里
  // 由 ensureClipWindow 随播放位置滑动解码 / 释放。
  if (exportMode && CIMG.has(ci)) {
    const c = CIMG.get(ci);
    if (!c.n) { VPFAIL.add(clip.src); return; }
    VPRE.frames = new Array(c.n); VPRE.fps = c.fps; VPRE.lit = c.n;
    VPRE.w = c.w; VPRE.h = c.h;
    VPRE.native = true; VPRE.base = c.base; VPRE.n = c.n;
    await ensureClipWindow(clip, 0);
    return;
  }
  // 清单读到了却没有这一段（含 n=0）：静态封面，别回 WebView 里抽
  if (exportMode && CIREADY) { VPFAIL.add(clip.src); return; }
  const v = VIDS.get(clip.src);
  if (!v) { VPFAIL.add(clip.src); return; }
  if (v.readyState < 2) await waitReady(v, 2500);
  if (v.readyState < 2) { VPFAIL.add(clip.src); return; }
  const [w, h] = preSize(clip);
  const dur = Math.max(0.1, clip.dur || 1);
  const n = Math.max(1, Math.min(PRE_MAX, Math.ceil(dur * CLIP_FPS)));
  VPRE.w = w; VPRE.h = h; VPRE.fps = n / dur;
  const scratch = preCanvas(w, h);
  const g = scratch.getContext('2d');
  let prev = null;
  for (let i = 0; i < n; i++) {
    await seekExact(v, Math.min(i / VPRE.fps, Math.max(0, dur - 0.02)), PRE_SEEK_MS);
    const lit = probeLit(v);
    if (lit) { g.drawImage(v, 0, 0, w, h); VPRE.lit++; }
    const f = preCanvas(w, h);
    const fg = f.getContext('2d');
    if (lit || prev) fg.drawImage(lit ? scratch : prev, 0, 0);
    else {
      const first = VFIRST.get(clip.src);
      if (first) fg.drawImage(first.c, 0, 0, w, h);
      else { fg.fillStyle = '#141A22'; fg.fillRect(0, 0, w, h); }
    }
    VPRE.frames.push(f);
    prev = f;
  }
  if (!v.paused) v.pause();
  const info = { name: clip.name, n: n, lit: VPRE.lit,
                 fps: +VPRE.fps.toFixed(2), w: w, h: h };
  window.__motion.preload = info;
  // 回传诊断：真机 Logcat 能看到每段抽了多少格、多少格真有画面。
  // 带上原 diag 一起写，别把底图/视口信息覆盖掉。
  try {
    await fetch('/__diag?run=' + (QS.get('run') || ''), {
      method: 'POST',
      body: JSON.stringify(Object.assign({}, window.__motion.diag, {preload: info}))
    });
  } catch (e) { /* 上报失败不影响导出 */ }
}

// 首帧兜底：视频元素 loadeddata 之后先抓一帧存住。
// 导出时是多路 Chrome 并行渲染，每路进程各自维护 VLAST——某一路的
// 视频元素还没解出当前帧时，VLAST 里是空的，videoFrame 返回 null，
// 卡片就画成空框（成片里表现为「某几处视频黑屏」）。
// 首帧兜底保证任何时刻都有画面可画，最差也只是画面停在开头那一帧。
const VFIRST = new Map();         // src -> {c, w, h}
// 只存卡片大小的缩略图：按 v.videoWidth/Height 存原分辨率的话，11 段
// 1080p/4K 素材就是几百 MB RGBA 常驻 WebView，导出全程在 GC。兜底帧在
// videoFrame 里本来也会按目标尺寸重画一遍，存小图不损失任何画质。
function grabFirst(v, src) {
  try {
    const iw = v.videoWidth || 1080, ih = v.videoHeight || 1920;
    const k = Math.min(840 / iw, 780 / ih, 1);
    const w = Math.max(1, Math.round(iw * k));
    const h = Math.max(1, Math.round(ih * k));
    const c = document.createElement('canvas');
    c.width = w; c.height = h;
    c.getContext('2d').drawImage(v, 0, 0, w, h);
    if (!VFIRST.has(src)) VFIRST.set(src, {c: c, w: w, h: h});
  } catch (e) { /* 首帧抓不到就等后面的兜底 */ }
}

// 没有新画面可抓时统一走这里：上一张有效画面 → 首帧缩略图 → 空框。
// 首帧按目标尺寸重画一遍并且就地缓存，别每帧新建画布。
function fallbackFrame(src, w, h) {
  const rec = VLAST.get(src);
  if (rec) return rec.c;
  const first = VFIRST.get(src);
  if (first) {
    if (first.w !== w || first.h !== h) {
      const c = document.createElement('canvas');
      c.width = w; c.height = h;
      c.getContext('2d').drawImage(first.c, 0, 0, w, h);
      first.c = c; first.w = w; first.h = h;
    }
    return first.c;
  }
  return null;
}
// 导出期是否走原生预抽帧。预抽帧**已经把显示旋转烘进像素**（MotionClips.extract
// 里转的），所以画它的时候不能再转一次 —— 以前两条路径都调 drawRotated，
// 90° 被转成 180°，成片里看着就是「旋转没生效」。播放模式用 <video>，那才需要转。
function usesPre(src) {
  return !!(exportMode && VPRE.src === src && VPRE.frames.length && !VPFAIL.has(src));
}

function videoFrame(src, v, w, h, rot) {
  // w/h 是**旋转后**的外接框。播放回退路径要按原始方向出图，
  // 再由 drawRotated 转过去；直接画进 w×h 会把画面拉变形。
  const swp = (rot === 90 || rot === 270);
  const fw = swp ? h : w;
  const fh = swp ? w : h;
  // 原生抽帧失败 / 没有这一段：静态封面。绝不再碰 <video>。
  if (exportMode && VPFAIL.has(src)) return fallbackFrame(src, fw, fh);
  // 导出期预抽帧就绪：按素材内相对时间直接取缓存位图，完全不碰 <video>。
  // 这是整条流水线提速的关键——渲染循环里不再有解码等待，也不再有
  // 「seek 没到位却抓到旧帧」这种让画面停住的机会。
  if (exportMode && VPRE.src === src && VPRE.frames.length && !VPFAIL.has(src)) {
    const n = VPRE.frames.length;
    const i = Math.max(0, Math.min(n - 1,
      Math.floor(Math.max(0, VREL) * VPRE.fps)));
    let im = VPRE.frames[i];
    if (!im) {
      // 窗口帧还在 decode（极端情况）：退回身后最近的已解码帧，不画空框
      for (let j = i - 1; j >= 0 && j >= i - 12; j--) {
        if (VPRE.frames[j]) { im = VPRE.frames[j]; break; }
      }
    }
    if (im) return im;
    return fallbackFrame(src, fw, fh);
  }
  // 回退路径（播放模式 / 预抽失败）：同一抽帧格里不再探测亮度、不再把
  // 视频帧重画到 w×h 离屏画布。
  const step = VSTEP.get(src);
  if (step != null && VDONE.get(src) === step) return fallbackFrame(src, w, h);
  let lit = false;
  try {
    // readyState < 2 时 drawImage 会抛，或画出一张空图——两种都当「没画面」
    if (v.readyState >= 2) {
      vpctx.drawImage(v, 0, 0, 24, 24);
      const d = vpctx.getImageData(0, 0, 24, 24).data;
      let sum = 0;
      for (let i = 0; i < d.length; i += 4) sum += d[i] + d[i + 1] + d[i + 2];
      lit = sum > 24 * 24 * 3 * 8;   // 平均亮度 > 8/255 才算有画面
    }
  } catch (e) { lit = false; }
  VDONE.set(src, step == null ? -1 : step);
  if (lit) {
    let rec = VLAST.get(src);
    if (!rec || rec.w !== fw || rec.h !== fh) {
      const c = document.createElement('canvas');
      c.width = fw; c.height = fh;
      rec = {c: c, w: fw, h: fh};
      VLAST.set(src, rec);
    }
    // cover：保持视频原始比例铺满，别把横屏拉成竖的
    const g2 = rec.c.getContext('2d');
    const vw = v.videoWidth || fw, vh = v.videoHeight || fh;
    const k2 = Math.max(fw / vw, fh / vh);
    g2.clearRect(0, 0, fw, fh);
    g2.drawImage(v, (fw - vw * k2) / 2, (fh - vh * k2) / 2, vw * k2, vh * k2);
    return rec.c;
  }
  return fallbackFrame(src, fw, fh);   // 黑帧沿用上一张有效画面
}

function popLayout(p, picked) {
  if (p.clip) {
    const c = p.clip;
    // 卡片框按**解码出来的画面比例**定（见 clipFrame）：登记值只作兜底。
    // 以前用 c.w/h 再按 rotate 对调一次 —— 转码后的文件已经是显示尺寸了，
    // 那一步等于把横屏又转回竖的，横屏素材就被压成竖卡片（用户报的那个）。
    const f = clipFrame(c);
    const iw = f[0], ih = f[1];
    const k = Math.min(840 / iw, 780 / ih, 1.5);
    return { cells: [[Math.round(iw * k), Math.round(ih * k)]], crop: false,
             rot: f[2] ? 0 : ((((c.rotate || 0) % 360) + 360) % 360) };
  }
  const shots = ((picked || p.shots) || []).slice(0, 2);
  // 单张等比完整显示（裁掉内容最可惜）；两张统一成同样大小的格子 + 中心裁切，
  // 尺寸不一致的两张并排会像贴歪的照片墙。
  if (shots.length <= 1) {
    const s0 = shots[0] || { w: 1200, h: 900 };
    const iw = s0.w || 1200, ih = s0.h || 900;
    const k = Math.min(840 / iw, 760 / ih, 1.5);
    return { cells: [[Math.round(iw * k), Math.round(ih * k)]], crop: false };
  }
  const w = 404, allLand = shots.every(s => s.w > s.h), allPort = shots.every(s => s.h >= s.w);
  const h = allLand ? Math.round(w * 0.67) : (allPort ? Math.round(w * 1.38) : w);
  return { cells: [[w, h], [w, h]], crop: true };
}

// 每张照片按「格子的尺寸 + 裁切方式」预渲染成一块小画布，之后每帧只做一次拷贝。
// 不这么做的话，每帧都要把 3 MB 的原图缩放着画一遍：慢，而且多开浏览器时
// Chrome 会把解码数据回收掉，drawImage 静默跳过——成片里就会少一张。
const CELL = new Map();
function cellOf(s, im, w, h, crop) {
  const key = s.src + '|' + w + 'x' + h + (crop ? '|c' : '');
  let cv2 = CELL.get(key);
  if (cv2) return cv2;
  cv2 = document.createElement('canvas');
  cv2.width = w; cv2.height = h;
  const c2 = cv2.getContext('2d');
  const nw = iwOf(im) || s.w, nh = ihOf(im) || s.h;
  if (crop) {
    const k = Math.max(w / nw, h / nh), sw = w / k, sh = h / k;
    c2.drawImage(im, (nw - sw) / 2, (nh - sh) / 2, sw, sh, 0, 0, w, h);
  } else {
    c2.drawImage(im, 0, 0, w, h);
  }
  CELL.set(key, cv2);
  return cv2;
}

function drawCell(im, s, x, y, w, h, crop) {
  if (!im) return;
  ctx.drawImage(cellOf(s, im, w, h, crop), x, y);
}

// 按素材的显示旋转把一帧画进 (x,y,w,h)。w/h 已经是**旋转后**的外接框，
// 所以 90/270 时要画一个 (h,w) 的矩形才能正好填满；不旋转时零开销。
// 把一张位图按 cover 铺进 (x,y,w,h)：比例不一致就裁边，**绝不拉伸**。
// 回放卡片里所有「把某个已有画面放进一个框」的地方都走它 —— 拉长一次，
// 人脸上就是「这视频被压扁了」，而裁掉一点边几乎没人会注意。
function coverInto(im, x, y, w, h) {
  const iw = im.width || w, ih = im.height || h;
  if (!iw || !ih) return;
  const k = Math.max(w / iw, h / ih);
  ctx.drawImage(im, x + (w - iw * k) / 2, y + (h - ih * k) / 2, iw * k, ih * k);
}

function drawRotated(im, clip, x, y, w, h) {
  const rot = (((clip && clip.rotate) || 0) % 360 + 360) % 360;
  if (!rot) { coverInto(im, x, y, w, h); return; }
  ctx.save();
  ctx.translate(x + w / 2, y + h / 2);
  ctx.rotate(rot * Math.PI / 180);
  const dw = (rot === 90 || rot === 270) ? h : w;
  const dh = (rot === 90 || rot === 270) ? w : h;
  ctx.drawImage(im, -dw / 2, -dh / 2, dw, dh);
  ctx.restore();
}

function drawPop(p, e) {
  const isClip = !!(p.clip);
  let shots = [];
  if (!isClip) {
    const all = p.shots || [];
    if (all.length > 2 && p._b > p._a) {
      // 同一处拍了一堆：整个停留窗口按张数等分，逐张轮播，
      // 不再「只显示前两张、其余的看不见」。
      const n = all.length;
      const k = Math.min(n - 1, Math.max(0,
        Math.floor((playT - p._a) / Math.max(1e-3, p._b - p._a) * n)));
      shots = [all[k]];
    } else {
      shots = all.slice(0, 2);
    }
  }
  const lay = popLayout(p, shots);
  const gap = 10, pad = 16, capH = 88;
  const iw = lay.cells.reduce((a, c) => a + c[0], 0) + gap * (lay.cells.length - 1);
  const ih = Math.max(...lay.cells.map(c => c[1]));
  const pw = iw + pad * 2, ph = ih + pad * 2 + capH;
  // 卡片跟着**标记点**走，不再永远钉在画面中央：
  // 标记点偏上就把卡片放下面，偏下就放上面，中间拉一条引线连过去。
  // 以前卡片位置和标记点完全无关，看起来就是「照片跟地图上的点没关系」。
  const mkx = Math.max(40, Math.min(W - 40, p.x));
  const mky = Math.max(160, Math.min(H - 200, p.y));
  const cx = W / 2;
  const room = ph / 2 + 90;                 // 卡片与标记点之间留的间距
  let cy = (mky < H * 0.46)
    ? Math.min(mky + room, H - 240 - ph / 2) // 标记点在上半屏 → 卡片在下
    : Math.max(mky - room, 200 + ph / 2);    // 标记点在下半屏 → 卡片在上
  cy = Math.max(200 + ph / 2, Math.min(H - 240 - ph / 2, cy));
  const left = cx - pw / 2, top = cy - ph / 2;
  const sc = 0.90 + 0.10 * e;

  // 引线先画：从卡片朝向标记点的那条边连到标记点，卡片底板会自然压住起点
  ctx.save();
  ctx.globalAlpha = e * 0.85;
  ctx.strokeStyle = 'rgba(255,255,255,.55)';
  ctx.lineWidth = 3;
  ctx.beginPath();
  ctx.moveTo(Math.max(left + 46, Math.min(left + pw - 46, mkx)),
             mky < cy ? top : top + ph);
  ctx.lineTo(mkx, mky);
  ctx.stroke();
  ctx.beginPath(); ctx.arc(mkx, mky, 9, 0, 7);
  ctx.fillStyle = '#fff'; ctx.fill();
  ctx.lineWidth = 4; ctx.strokeStyle = ACCENT; ctx.stroke();
  ctx.restore();

  ctx.save();
  ctx.globalAlpha = e;
  ctx.translate(cx, cy); ctx.scale(sc, sc); ctx.translate(-cx, -cy);

  // 底板：说明文字得落在深色上，直接压亮色底图根本看不清
  ctx.save();
  ctx.shadowColor = 'rgba(0,0,0,.8)'; ctx.shadowBlur = 70; ctx.shadowOffsetY = 26;
  rr(left, top, pw, ph, 30); ctx.fillStyle = 'rgba(13,18,24,.97)'; ctx.fill();
  ctx.restore();

  ctx.save();
  rr(left, top, pw, ph, 30); ctx.clip();
  if (isClip) {
    const [w, h] = lay.cells[0];
    if (p.clip.kind === 'image') {
      // 图片素材：按原始方向 cover 到「旋转前」的框，再整体转过去。
      // 以前直接画进旋转后的 w×h，图片会变形且转了看不出。
      const im = IMG.get(p.clip.src);
      const rotI = ((p.clip.rotate || 0) % 360 + 360) % 360;
      const swp = (rotI === 90 || rotI === 270);
      if (im) {
        const fw = swp ? h : w, fh = swp ? w : h;
        drawRotated(cellOf(p.clip, im, fw, fh, true), p.clip,
                    left + pad, top + pad, w, h);
      } else { ctx.fillStyle = '#141A22'; ctx.fillRect(left + pad, top + pad, w, h); }
    } else {
      const v = VIDS.get(p.clip.src);
      // readyState < 2 也不直接画空框：videoFrame 还有首帧兜底，
      // 画出来总比空框好（空框在成片里就是一处黑屏）。
      // 旋转只认 popLayout 算出来的 `lay.rot`：帧已经摆正时它是 0，
      // 再按登记值转一次就会把画面转 90°（或者转完再拉进框里变形）。
      const rotV = lay.rot || 0;
      const frame = v ? videoFrame(p.clip.src, v, w, h, rotV) : null;
      if (frame) {
        // 预抽帧已按显示旋转摆正，直接铺满；播放模式的 <video> 才需要转
        if (usesPre(p.clip.src)) {
          // cover 而不是拉伸：帧的尺寸和框对不上时宁可裁一点，也不能把人拉长
          coverInto(frame, left + pad, top + pad, w, h);
        } else {
          drawRotated(frame, { rotate: rotV }, left + pad, top + pad, w, h);
        }
      } else { ctx.fillStyle = '#141A22'; ctx.fillRect(left + pad, top + pad, w, h); }
    }
  } else {
    let x = left + pad;
    for (let k = 0; k < shots.length; k++) {
      const [w, h] = lay.cells[k];
      drawCell(IMG.get(shots[k].src), shots[k], x, top + pad, w, h, lay.crop);
      x += w + gap;
    }
  }
  ctx.restore();

  rr(left, top, pw, ph, 30);
  ctx.strokeStyle = 'rgba(255,255,255,.14)'; ctx.lineWidth = 1.5; ctx.stroke();

  // 说明文字贴在底板下沿；右侧里程是后画的右对齐文本——先量出它的左缘，
  // 说明文字超宽就截断加省略号，再拿裁剪兜底，保证永不叠字
  const ty = top + ph - 32;
  const name = isClip ? p.clip.name : ((shots[0] && shots[0].name) || '');
  const more = !isClip && (p.shots || []).length > 2 ? '  +' + (p.shots.length - 2) : '';
  ctx.font = '700 28px ' + F;
  const kmTxt = (p.d / 1000).toFixed(2) + ' km';
  const kmLeft = left + pw - pad - 2 - ctx.measureText(kmTxt).width;
  ctx.font = '400 21px ' + F;
  ctx.textAlign = 'left';
  const capX = left + pad + (isClip ? 20 : 2);
  const capW = kmLeft - capX - 10;
  const clipTag = isClip
    ? (p.clip.kind === 'image' ? '图片' : (p.clip.dur || 0).toFixed(1) + 's')
    : '';
  // 照片额外标出**拍摄时刻**：卡片上「几点拍的 + 落在多少公里」并排，
  // 位置对不对一眼就能对出来，不用再猜文件名。
  const whenTxt = (!isClip && shots[0] && shots[0].when) ? '  ' + shots[0].when : '';
  let capTxt = isClip ? name + '  ' + clipTag : name + whenTxt + more;
  if (ctx.measureText(capTxt).width > capW) {
    while (capTxt.length > 1 && ctx.measureText(capTxt + '…').width > capW) capTxt = capTxt.slice(0, -1);
    capTxt += '…';
  }
  ctx.save();
  ctx.beginPath();
  ctx.rect(left + pad, ty - 30, capX + capW - (left + pad), 42);
  ctx.clip();
  if (isClip && p.clip.kind !== 'image') {   // 小三角标一下这是会动的
    ctx.fillStyle = ACCENT;
    ctx.beginPath();
    ctx.moveTo(left + pad + 2, ty - 16);
    ctx.lineTo(left + pad + 14, ty - 10);
    ctx.lineTo(left + pad + 2, ty - 4);
    ctx.closePath(); ctx.fill();
  }
  ctx.fillStyle = isClip ? '#A9B7C6' : '#8D9AA8';
  ctx.fillText(capTxt, capX, ty);
  ctx.restore();
  ctx.textAlign = 'right'; ctx.font = '700 28px ' + F; ctx.fillStyle = '#E6EDF5';
  ctx.fillText(kmTxt, left + pw - pad - 2, ty);

  const approx = isClip ? !!p.clip.approx : !!(shots[0] && shots[0].approx);
  const gapM = isClip ? p.clip.gap : (shots[0] ? shots[0].gap : 0);
  const holeS = isClip ? 0 : (shots[0] ? (shots[0].hole_s || 0) : 0);
  if (holeS > 0) {
    ctx.textAlign = 'center'; ctx.font = '400 18px ' + F; ctx.fillStyle = '#8B98A7';
    ctx.fillText('拍摄时刻落在轨迹缺口内（暂停/丢星），位置为估算', cx, top - 26);
  } else if (approx) {
    ctx.textAlign = 'center'; ctx.font = '400 18px ' + F; ctx.fillStyle = '#7E8C9B';
    ctx.fillText('文件里没有坐标，按拍摄时间定位', cx, top - 26);
  } else if (gapM > 40) {
    ctx.textAlign = 'center'; ctx.font = '400 18px ' + F; ctx.fillStyle = '#8B98A7';
    ctx.fillText('定位偏离轨迹 ' + Math.round(gapM) + ' m，已吸附到最近点', cx, top - 26);
  }
  ctx.restore();
  ctx.textAlign = 'left';
}

// 导出走"精确 seek"，播放走"让视频自己跑"——每帧都 seek 的话播放会卡成幻灯
let videoDriven = false;
let lastClipSrc = null;

// 等视频能出画面（readyState >= 2）。
// 以前 readyState < 2 就直接返回，结果是：不 seek → 画不出帧 → 下一帧继续
// 这么等，循环往复到 60 秒超时。表现就是「某一段帧一直渲不出来」，
// 而页面诊断里 vidOk 还是 true（就绪检查是在 boot 时做的，早就过了）。
function waitReady(v, ms) {
  if (!v || v.readyState >= 2) return Promise.resolve();
  return new Promise(res => {
    let hit = false;
    const done = () => { if (!hit) { hit = true; res(); } };
    v.addEventListener('loadeddata', done, { once: true });
    v.addEventListener('canplay', done, { once: true });
    v.addEventListener('error', done, { once: true });
    setTimeout(done, ms || 4000);
    try { if (v.networkState === 3) v.load(); } catch (e) { done(); }
  });
}

async function syncVideo(p) {
  for (const [src, v] of VIDS) {
    if (!p || !p.clip || p.clip.src !== src) { if (!v.paused) v.pause(); }
  }
  if (!p || !p.clip) return;
  const src = p.clip.src;
  const v = VIDS.get(src);
  if (!v) return;
  const rel = playT - p.a - (p.clip.lead || 0);
  VREL = Math.max(0, rel);
  // 导出期预抽帧就绪：只记相对时间，绝不再 seek / drawImage(video)。
  // 随机 seek 是整条流水线最贵的一步（长 GOP 要从最近关键帧解码几十帧），
  // 旧版 `0.04` 的省 seek 阈值在 24fps 下（帧间隔 0.0417s）永远不命中，
  // 等于每帧都 seek 一次；现在整段只在 preloadClip 里顺序抽一次。
  if (exportMode && VPRE.src === src && VPRE.frames.length && !VPFAIL.has(src)) {
    VSTEP.set(src, Math.floor(VREL * VPRE.fps));
    return;
  }
  if (exportMode && VPFAIL.has(src)) return;   // 静态封面，一次 seek 都不做
  const step = Math.floor(VREL * CLIP_FPS);
  if (VSTEP.get(src) === step) return;
  // 视频还没解出画面：每次都短等一次，绝不能「等过一次就永远不等」。
  // seek 期间 readyState 会短暂掉到 1，旧版 WAITED 一旦记过就直接 return，
  // VSTEP 再也不推进，成片里视频画面永久冻结（音轨独立解码所以照常）。
  if (v.readyState < 2) {
    const first = !WAITED.has(src);
    WAITED.add(src);
    await waitReady(v, first ? 1500 : 250);
    if (v.readyState < 2) return;   // 用兜底帧顶住，下一帧再试
  }
  const want = Math.max(0, Math.min(step / CLIP_FPS, (p.clip.dur || 1) - 0.02));
  if (Math.abs(v.currentTime - want) > 0.02) {
    await new Promise(res => {
      let tm = null;
      const done = () => {
        if (tm) { clearTimeout(tm); tm = null; }
        v.removeEventListener('seeked', done);   // 超时后别把 once 监听堆在元素上
        res();
      };
      tm = setTimeout(done, 120);
      v.addEventListener('seeked', done, { once: true });
      try { v.currentTime = want; } catch (err) { done(); }
    });
  }
  // VSTEP 必须等 seek 走完才推进：早设的话 120ms 超时会被当成「这一格已
  // 处理」，videoFrame 抓到 seek 未完成的旧帧也当成新画面缓存下来。
  VSTEP.set(src, step);
}

function driveVideo(p) {
  for (const [src, v] of VIDS) {
    const on = p && p.clip && p.clip.src === src;
    if (!on) { if (!v.paused) v.pause(); continue; }
    const rel = playT - p.a - (p.clip.lead || 0);
    if (rel < 0 || rel >= (p.clip.dur || 1)) {
      if (!v.paused) v.pause();
      if (rel < 0 && v.currentTime > 0.05) v.currentTime = 0;
    } else if (v.paused) {
      v.play().catch(() => {});
    }
  }
}

const ZOOM = 0.12;                 // 镜头最多推近 12%：再多静态图就糊了
const FADE_IN = 0.22, FADE_OUT = 0.18;
const smooth = u => u <= 0 ? 0 : u >= 1 ? 1 : u * u * (3 - 2 * u);

// 镜头只由「播放时间」决定：
//   [a-RAMP, a] 推近   [a, b] 完全静止（这一整段画面逐像素相同）   [b, b+RAMP] 退回
// 锚点固定在照片点，不做平移——锚点在动的话，缩放和位移会同时发生，眼睛跟不住。
function camAt(p) {
  let e = 0, w0 = null;
  for (const w of PWIN) {
    if (p < w.a - RAMP || p > w.b + RAMP) continue;
    if (p <= w.a) e = smooth((p - (w.a - RAMP)) / RAMP);
    else if (p >= w.b) e = smooth(1 - (p - w.b) / RAMP);
    else e = 1;
    w0 = w;
    break;
  }
  const scale = 1 + ZOOM * e;
  let cx = W / 2, cy = H / 2;
  if (w0) { cx = w0.x; cy = w0.y; }
  const mx = W * (1 - 1 / scale) / 2, my = H * (1 - 1 / scale) / 2;
  cx = Math.min(Math.max(cx, W / 2 - mx), W / 2 + mx);
  cy = Math.min(Math.max(cy, H / 2 - my), H / 2 + my);
  return { scale, cx, cy };
}

function popAt(p) {
  let k = 0, w0 = null;
  for (const w of PWIN) {
    if (p < w.a || p > w.b) continue;
    k = Math.min(1, (p - w.a) / FADE_IN, (w.b - p) / FADE_OUT);
    w0 = w;
    break;
  }
  return { k: Math.max(0, Math.min(1, k)), w: w0 };
}

function drawFrame(playT) {
  const rt = routeAt(playT);
  const hd = headAt(rt);
  const cam = camAt(playT);

  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.clearRect(0, 0, W, H);
  drawMap(cam.scale, cam.cx, cam.cy);

  ctx.save();
  if (cam.scale !== 1) {
    ctx.translate(W / 2, H / 2); ctx.scale(cam.scale, cam.scale);
    ctx.translate(-cam.cx, -cam.cy);
  }
  drawTrack(rt, hd);
  ctx.restore();

  drawShades();
  drawHud(hd, rt);
  drawFoot(rt);
  const pop = popAt(playT);
  // 换素材窗口（或退出窗口）时丢掉上一张缓存画面，否则新窗口第一帧
  // 若是黑的，会闪一下上一段素材的末帧。播放与导出都会走这里。
  const curClip = (pop.w && pop.w.clip) ? pop.w.clip.src : null;
  if (curClip !== lastClipSrc) {
    VLAST.clear(); VSTEP.clear(); VDONE.clear();
    lastClipSrc = curClip;
  }
  if (videoDriven) driveVideo(pop.w);
  if (pop.w && pop.k > 0) drawPop(pop.w, smooth(pop.k));
}

// ---- 播放
let playT = 0, last = 0, playing = true, raf = null;
function loop(ts) {
  if (!last) last = ts;
  playT += (ts - last) / 1000; last = ts;
  if (playT >= TOTAL) playT = TOTAL;
  // 单帧画失败不能把 rAF 链断掉：断掉之后画面就定住，只能靠拖进度条推进
  try { drawFrame(playT); } catch (e) { console.error('draw frame', e); }
  if (playT < TOTAL) raf = requestAnimationFrame(loop);
  else playing = false;
}
function play() {
  playing = true; last = 0; videoDriven = true;
  if (raf) cancelAnimationFrame(raf);
  raf = requestAnimationFrame(loop);
}
function pause() {
  playing = false; videoDriven = false;
  if (raf) cancelAnimationFrame(raf);
  for (const v of VIDS.values()) if (!v.paused) v.pause();
}
// 导出的每一帧都要求"画面停在某个确定时刻"，所以这里要等视频 seek 到位再画
async function seekTo(t) {
  pause();
  playT = Math.max(0, Math.min(t, TOTAL));
  if (exportMode) {
    // 导出期视频走**预抽帧**：`syncVideo` 只记一个下标就返回，不会再 seek。
    // 这里不能再套 `setTimeout` 超时——离屏页面被节流时定时器会被拉长到
    // 几十秒，那一下就把整条逐帧循环拖住（表现为「卡在某一帧，搓屏幕才动」）。
    try { await syncVideo(popAt(playT).w); } catch (e) { /* 用兜底帧 */ }
  } else {
    // 预览/手动定位：视频 seek 偶尔不回调（解码器忙 / 文件被删 / 这一帧
    // 没有素材窗口），无限等下去界面就卡死。等 800ms 就画当前能画的。
    await Promise.race([
      syncVideo(popAt(playT).w).catch(() => {}),
      new Promise(r => setTimeout(r, 800)),
    ]);
  }
  try { drawFrame(playT); } catch (e) { console.error('draw frame', e); }
  return playT;
}

// ---- 导出：页面自己逐帧渲染 + JPEG 编码，POST 回本地服务写盘。
// 质量 0.82：0.94 时 1080×1920 单帧约 455KB，手机端 480 帧要占 200MB+；
// 0.82 约 180KB，肉眼几乎无差，编码器还会再压一道。
// 比「每帧起一个 Chrome 截图」快一个数量级（后者约 1.8 秒/帧）。
async function runExport() {
  const total = parseInt(QS.get('total') || '0', 10);
  const fps = parseFloat(QS.get('fps') || '30');
  const from = parseInt(QS.get('from') || '0', 10);
  pause();
  const run = QS.get('run') || '';
  // 每段视频在播放时间轴上到底从第几秒开始，由这里算完回传——
  // 音频混流要用它，省得 Python 再照抄一份二分算法
  try {
    const rows = PWIN.map(w => ({
      t: w.t, a: +w.a.toFixed(3), b: +w.b.toFixed(3),
      // 图片素材没有音轨，dur 必须给 0，否则 ffmpeg 会去一个 jpg 里抽音频
      dur: (w.clip && w.clip.kind !== 'image') ? w.clip.dur : 0,
      lead: w.clip ? (w.clip.lead || 0) : 0,
      src: (w.clip && w.clip.kind !== 'image') ? w.clip.src : '',
      // 磁盘绝对路径：桌面 ffmpeg 与手机 MediaCodec 都从它读原声。
      // src 在 App 里是 /data/... 的同源 URL，只能给 WebView，不能拿去解码。
      file: (w.clip && w.clip.kind !== 'image') ? (w.clip.local || w.clip.src) : '',
    }));
    await fetch('/__timeline?run=' + run, { method: 'POST', body: JSON.stringify(rows) });
  } catch (e) { /* 没有视频就不用报 */ }
  // 导出期启用「按段预抽帧」：进入某段素材时一次性顺序抽完，之后渲染
  // 循环只读缓存位图，不再逐格 seek。切出窗口立刻释放，内存有上限。
  // 时间轴是单调递增的，所以每段只会抽一次；预抽失败的素材加入 VPFAIL，
  // 自动回退到旧的逐格 seek 路径，不会把导出卡死。
  exportMode = true;
  // 导出期时间充裕：统一高质量插值，缩小时不会出现锯齿/糊边
  try { ctx.imageSmoothingQuality = 'high'; } catch (e) {}
  // 原生抽好的素材帧（App 在起 WebView 前就备好了）；PC 端没有这个文件，
  // 会回落到下面的逐段预抽。
  await loadClipImages(run);
  // ------- 取帧 / 上传：**不用任何异步回调，也就不会卡住** -------
  // 导出在离屏 WebView 里跑。页面一旦被判成不可见，浏览器会节流定时器、
  // 降频合成：`toBlob` 的回调可能迟迟不来，`setTimeout` 也被拉长到几十秒。
  // 原来的写法是裸 `await toBlob`，只要它不回调，整个导出就永久停在那一帧
  // —— 用户看到的就是「不搓屏幕进度条就不动」。
  // `toDataURL` 是同步编码，不依赖合成回调也不会被定时器节流，慢一点但一定
  // 拿得到；每帧多几十毫秒，换来的是绝不卡死。
  function grabJpeg() {
    try {
      const s = cv.toDataURL('image/jpeg', 0.82);
      const m = /^data:image\/jpeg;base64,(.*)$/.exec(s);
      if (!m) return null;
      const bin = atob(m[1]);
      const u8 = new Uint8Array(bin.length);
      for (let k = 0; k < bin.length; k++) u8[k] = bin.charCodeAt(k);
      return new Blob([u8], { type: 'image/jpeg' });
    } catch (e) {
      console.warn('取帧失败', e);
      return null;
    }
  }

  async function postFrame(i, blob) {
    if (!blob) return false;
    for (let k = 0; k < 3; k++) {
      const ac = new AbortController();
      const to = setTimeout(() => ac.abort(), 8000);
      try {
        const r = await fetch('/__frame?i=' + i + '&run=' + run,
                              { method: 'POST', body: blob, signal: ac.signal });
        clearTimeout(to);
        if (r && r.ok) return true;
      } catch (e) {
        clearTimeout(to);
      }
      await new Promise(r => setTimeout(r, 120));
    }
    return false;
  }

  let badRun = 0;
  for (let i = from; i < total; i++) {
    const t = i / fps;
    const w = popAt(t).w;
    const clip = (w && w.clip && w.clip.kind !== 'image') ? w.clip : null;
    const src = clip ? clip.src : null;
    if (src && src !== VPRE.src && !VPFAIL.has(src)) await preloadClip(clip);
    if (!src && VPRE.frames.length) {
      VPRE.frames = []; VPRE.src = null; VPRE.native = false; VPRE.n = 0;
      VPRE.dead = new Set();
    }
    // 长素材帧数按时长抽足 12fps（不再钉死 96）：画之前先把这个时间点
    // 需要的窗口帧 decode 好、释放身后的旧帧；否则这一帧取不到图会闪黑。
    if (clip && VPRE.native && VPRE.src === src) {
      await ensureClipWindow(clip, Math.max(0, t - w.a - (clip.lead || 0)));
    }
    await seekTo(t);
    const ok = await postFrame(i, grabJpeg());
    // 连续失败说明不是偶发（页面被判隐藏 / 服务断了），记一笔并让原生知道，
    // 别在这儿无限重试把整次导出拖死。
    badRun = ok ? 0 : badRun + 1;
    if (badRun >= 40) {
      console.error('导出连续 ' + badRun + ' 帧上传失败，放弃');
      try {
        await fetch('/__diag?run=' + run, {
          method: 'POST',
          body: JSON.stringify({ error: 'frame upload failed at ' + i })
        });
      } catch (e) { /* ignore */ }
      break;
    }
  }
  // 必须是 POST：服务端只在 do_POST 里写完成标记，GET 会 404，
  // 调用方就会一直等 done 而等不到
  await fetch('/__done?from=' + from + '&run=' + run, { method: 'POST' });
}

window.__motion = {
  duration: TOTAL, seek: seekTo, play: play, pause: pause,
  frames: N, ready: false,
};

// 第一帧只画一次：boot 正常走完会调，看门狗兜底也会调。
let __painted = false;
function firstPaint() {
  if (__painted) return;
  __painted = true;
  window.__paintedFlag = true;
  drawFrame(0);
}

(async function boot() {
  // 先铺一层底色：底图要等加载+解码，这期间画布是透明的，截图/录屏会闪一下黑
  ctx.fillStyle = '#0E131A'; ctx.fillRect(0, 0, W, H);

  const need = [], clips = [];
  if (D.base) need.push(D.base);
  for (const p of (D.photos || [])) {
    for (const s of (p.shots || [])) need.push(s.src);
    if (p.clip) {
      // 图片素材进图片队列，视频才进 <video>；两条加载路径不能混
      if (p.clip.kind === 'image') need.push(p.clip.src);
      else clips.push(p.clip);
    }
  }

  // **先把第一帧立起来，不等任何资源**。
  // 以前是「资源全到齐才画第一帧」：底图一慢（7 秒超时 ×3 轮）页面就是纯黑，
  // 用户以为活动数据丢了，反复刷新也没用（2026-11-28 报了三次）。
  // 轨迹和卡片本身就有信息量，底图只是好看——顺序反过来才对。
  bakeBase();
  firstPaint();

  // **立刻开播，不等任何资源**。
  // 2026-11-28（第六次）：用户报「视频卡在第一帧不动」。根因不在播放器——
  // 底图在夸克这类浏览器里被省流代理拦成破图，`load()` 三轮各 6 秒，
  // 整个 boot 就卡在下面那个循环上，末尾的 play() 永远轮不到，画面停在
  // 已经画好的第 0 帧。底图和素材只是「好看」，不该拿它当开播的前提；
  // 底图后到就后到，`bakeBase()` 补上之后下一帧自然带上。
  const interactive = !exportMode && QS.get('export') !== '1' && !QS.has('t');
  if (interactive) { try { play(); } catch (e) {} }

  for (let round = 0; round < 3; round++) {
    const todo = need.filter(u => !IMG.has(u));
    if (!todo.length) break;
    await Promise.all(todo.map(u => load(u).then(im => im && IMG.set(u, im))));
  }
  // 视频走 <video>，不能混在图片队列里：只等到能出画面（loadeddata）为止
  await Promise.all(clips.map(c => new Promise(res => {
    const v = ensureVideo(c.src);
    if (!v) return res();
    // loadeddata 一到就抓首帧存住：多路并行渲染时，某一路进程可能还没
    // 解出当前帧，没有首帧兜底那几处卡片就会画成空框（成片里是黑屏）。
    v.addEventListener('loadeddata', () => grabFirst(v, c.src), { once: true });
    v.addEventListener('canplay', () => grabFirst(v, c.src), { once: true });
    if (v.readyState >= 2) { grabFirst(v, c.src); return res(); }
    let hit = false;
    const done = () => { if (!hit) { hit = true; res(); } };
    v.addEventListener('loadeddata', done, { once: true });
    v.addEventListener('error', done, { once: true });
    setTimeout(done, 6000);
    try { v.load(); } catch (e) { done(); }
  })));
  bakeBase();

  const missing = need.filter(u => !IMG.has(u));
  const vidOk = clips.every(c => {
    const v = VIDS.get(c.src);
    return v && v.readyState >= 2;
  });
  if (missing.length) console.warn('资源没加载全：' + missing.join(', '));
  if (clips.length && !vidOk) console.warn('视频没能解码：' + clips.map(c => c.name).join(', '));

  // 只有底图是硬条件：缺了它整段都是黑画面，而帧数照样齐，导出端发现不了。
  // 照片/视频缺了只是那几处难看，不能因此整段不出片——之前把三者绑在一起，
  // 手机上底图 404 就表现为「一直 0 帧，页面也不报错」。
  window.__motion.ready = !!baseBaked;
  const bim = IMG.get(D.base);
  window.__motion.diag = {
    base: !!baseBaked, missing: missing.length, missingOne: missing.slice(0, 3),
    clips: clips.length, vidOk: vidOk,
    // 导出卡住时先看这个：`hidden` 说明页面被判不可见，定时器会被节流，
    // 逐帧循环就会停住 —— 这是「不搓屏幕不继续」的根因
    vis: (typeof document !== 'undefined' ? document.visibilityState : ''),
    // 真机上「底图缩放错」时靠这两个数定位：view 是本次的视口变换，
    // baseSize 是 WebView 实际解码出来的底图像素尺寸。
    view: D.view || null,
    baseSize: [iwOf(bim), ihOf(bim)],
    names: clips.filter(c => {
      const v = VIDS.get(c.src); return !v || v.readyState < 2;
    }).map(c => c.name).slice(0, 3),
  };
  // 资源到了，把底图补上并重画当前帧。播放中也补一帧：底图后到时
  // 「轨迹已经在动、地图还没来」是很正常的过渡，补上这一帧就不必等下一帧
  // （暂停着的时候更是只能靠这里重画）。
  if (baseBaked) { try { drawFrame(playT); } catch (e) {} }

  if (QS.get('export') === '1') {
    // 先把诊断回传：出了问题时原生能说清是底图、照片还是视频，
    // 而不是让用户对着转圈猜。
    try {
      await fetch('/__diag?run=' + (QS.get('run') || ''), {
        method: 'POST', body: JSON.stringify(window.__motion.diag) });
    } catch (e) { /* 上报失败不影响导出 */ }
    if (!window.__motion.ready) return;
    runExport(); return;
  }
  if (QS.has('t')) { await seekTo(parseFloat(QS.get('t')) || 0); return; }
  // 交互播放上面已经起过了（`interactive`）；走到这里的只剩「资源加载期间
  // 被用户手动停过」这种情况，那就别抢用户的操作。
  if (!playing) play();
})();

// 看门狗：9 秒还没画出第一帧，就强制画一帧。
// 触发它说明资源卡了（上面的超时已经尽量兜住），但**绝不能因为一张图让整页黑着**——
// 底图缺了还有轨迹，轨迹缺了还有卡片，总比纯黑没线索好。
setTimeout(function () {
  if (__painted) return;
  try { bakeBase(); } catch (e) { /* 底图没到就算了 */ }
  try { firstPaint(); } catch (e) { /* 画不出来也不能抛 */ }
}, 9000);

// 浏览器默认禁止带声音的自动播放：点一下画面即可开原声
let audioOn = false;
window.addEventListener('pointerdown', () => {
  audioOn = true;
  for (const v of VIDS.values()) v.muted = false;
}, { once: true });

window.addEventListener('keydown', e => {
  if (e.code === 'Space') { playing ? pause() : play(); e.preventDefault(); }
  if (e.code === 'ArrowRight') seekTo(playT + 2);
  if (e.code === 'ArrowLeft') seekTo(playT - 2);
});
</script></body></html>
"""


# ------------------------------------------------------------------ 对外入口
def render(row: dict, detail: dict, photos: list[dict] | None,
           out_html: Path, *, duration: float = 45.0,
           thumb_dir: Path | None = None, clips: list[dict] | None = None,
           clip_cache: Path | None = None, web: bool = False,
           payload_out: dict | None = None) -> Path:
    """生成播放器 HTML。返回路径（同目录另存一份 payload 便于排查）。

    `payload_out`：传一个 dict 进来，就把这次实际用的 payload 填进去。
    调用方要拿 `total`（真实总时长）算帧数时用得上，比再从 HTML 里正则抠可靠。
    """
    out_html = Path(out_html)
    out_html.parent.mkdir(parents=True, exist_ok=True)
    payload = build_payload(row, detail, photos, clips=clips, thumb_dir=thumb_dir,
                            clip_cache=clip_cache, duration=duration, web=web)
    if payload_out is not None:
        payload_out.update(payload)
    out_html.write_text(build_html(payload), encoding="utf-8")
    meta = {k: payload[k] for k in ("title", "sub", "dur", "dist", "play", "total")}
    meta["photos"] = [{"t": p["t"], "d": p["d"],
                       "n": len(p.get("shots") or []),
                       "clip": (p.get("clip") or {}).get("name")}
                      for p in payload["photos"]]
    # 音频混流要用：每段视频的源文件与自身时长（具体在播放时间轴的哪个
    # 位置开始播，由页面算完时间轴后回传，免得两边各写一份二分算法）
    meta["clip_src"] = [p["clip"] for p in payload["photos"] if p.get("clip")]
    meta["loose"] = payload["loose"]
    out_html.with_suffix(".json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return out_html


def open_in_browser(path: Path) -> None:
    from .sysopen import open_any

    open_any(Path(path).resolve())

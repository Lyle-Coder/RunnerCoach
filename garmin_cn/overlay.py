"""视频数据面板：以用户自拍的视频为主画面，叠整场路线的进度与实时数据。

和 `motion.py`（轨迹回放）的分工
------------------------------
回放页是「轨迹动画 + 素材小卡片」，主角是轨迹；这一页反过来——**视频铺满**，
数据是覆盖层。所以不复用 `drawFrame`：那套坐标是为「底图 + 轨迹 + 卡片」排的，
硬套过来会在横屏/裁切上到处打补丁。

但编码那条路完全一样：浏览器 WebCodecs 逐帧编码，服务器一个字节都不算。

进度条为什么是四层
------------------
用户的一次活动可能 5 小时，视频只有中间 10 分钟。只画「视频自身 0→100%」会让人
把 47% 读成「视频播了一半」。所以：

    整场轨迹（浅灰细线） + 本段覆盖区间（暗绿粗带） + 已播放（亮绿） + 播放头（白点）
    再压一条整场线性尺：绿块=本段区间，白竖线=播放头

10 分钟的片段在 45 km 轨迹上只占 4%，光看轨迹就是一个小点，尺子是必需的。

时间对齐
--------
`t_act = (clip.t_utc - start_ts) + t_video + offset`

`offset` 给用户调：手机和手表的时钟可能差几十秒，差一点整条 HUD 就全错位，
而且错得很隐蔽。页面上有个 ±120 秒的滑块，让人对着「抬手看表」那一帧对齐。
"""
from __future__ import annotations

import datetime as dt
import json
import math
from pathlib import Path

from .store import Store

W, H = 1080, 1920
PAD = 62
CARD_W, CARD_H = 280, 280          # 右下角方形迷你地图（正北朝上）
ACCENT = "#34D399"
SEG_DARK = "#1E8C63"               # 本段覆盖：暗绿，和「已播放」的亮绿分开

#: 天气英文 → 中文。Garmin 的 `weatherTypeDTO.desc` 是这几个固定词。
_WX = {"Clear": "晴", "Sunny": "晴", "Partly Cloudy": "多云", "Cloudy": "多云",
       "Mostly Cloudy": "多云", "Overcast": "阴", "Rain": "雨", "Light Rain": "小雨",
       "Heavy Rain": "大雨", "Snow": "雪", "Light Snow": "小雪", "Fog": "雾",
       "Mist": "薄雾", "Windy": "大风", "Thunderstorm": "雷雨"}


def _f(v, d=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def _utc_sec(v) -> float:
    """素材的 `t_utc` 是**毫秒**（`clips.json` 里 13 位），这里统一成秒。

    2026-11-29 踩的：直接当秒减 `route.t0/1000`，差 1000 倍，永远落到
    「不在本次活动内」，于是默默退回居中估算 —— 表现就是「轴没按拍摄时间插」。
    """
    x = _f(v)
    return x / 1000.0 if x > 1e11 else x


def _secs(hhmmss: str) -> int:
    try:
        h, m, s = (int(x) for x in hhmmss.split(":"))
        return h * 3600 + m * 60 + s
    except (ValueError, AttributeError):
        return 0


def _hhmmss(t: float) -> str:
    t = int(t) % 86400
    return f"{t // 3600:02d}:{t % 3600 // 60:02d}:{t % 60:02d}"


def project(track: list[list[float]], bw: float, bh: float) -> list[list[float]]:
    """经纬度 → bw×bh 的框：**正北朝上**、等比 contain、居中。

    以前按主轴旋转（还会镜像一次，把终点推到右边），进度看起来确实更「横」，
    但形状和真实地图对不上 —— 用户直接说「轨迹的方向和实际方向有差异」。
    地图上的路线本来就该是罗盘方向，宁可线细一点，也不能歪。
    """
    if not track:
        return []
    lat0 = sum(p[0] for p in track) / len(track)
    k = math.cos(math.radians(lat0))          # 经度按纬度收缩，形状才不变形
    xs = [p[1] * k for p in track]
    ys = [-p[0] for p in track]               # 屏幕 y 向下，北在上
    minx, maxx = min(xs), max(xs)
    miny, maxy = min(ys), max(ys)
    s = min(bw / max(1e-9, maxx - minx), bh / max(1e-9, maxy - miny))
    ox = (bw - (maxx - minx) * s) / 2
    oy = (bh - (maxy - miny) * s) / 2
    return [[round((x - minx) * s + ox, 1), round((y - miny) * s + oy, 1)]
            for x, y in zip(xs, ys)]


def _cad_1hz(rt: dict, points: list, n: int) -> list:
    """把 `series.points` 的步频（约 35 秒一个点）插值成与 route 等长的数组。

    为什么不直接用 series 的点：HUD 上数字会「僵」在上一段（画面里人已经加速，
    步频还停着）。也不要求 1Hz 原始列：老活动没有，重新抓明细代价太大。
    步频本身是慢变量，插值后肉眼看不出差别。
    """
    if not points or not n:
        return [None] * n
    cand = [(p["t"], p["cad"]) for p in points if p.get("cad")]
    if not cand:
        return [None] * n
    cand.sort()
    t0 = _f(rt.get("t0"), 0.0) / 1000.0
    ts = [c[0] for c in cand]
    vs = [c[1] for c in cand]
    out: list = [None] * n
    j = 0
    for i in range(n):
        ep = t0 + rt["t"][i]
        while j + 1 < len(ts) and ts[j + 1] <= ep:
            j += 1
        a = max(0, min(j, len(ts) - 1))
        b = min(a + 1, len(ts) - 1)
        if ts[b] == ts[a]:
            back = abs(ts[a] - ep)
            out[i] = round(vs[a]) if back <= 180 else None
            continue
        f = max(0.0, min(1.0, (ep - ts[a]) / (ts[b] - ts[a])))
        out[i] = round(vs[a] + (vs[b] - vs[a]) * f)
    return out


def _mtime(path) -> int:
    try:
        from pathlib import Path as _P

        return int(_P(str(path)).stat().st_mtime)
    except OSError:
        return 0


def _pick_clip(clips: list[dict], want: str = "") -> dict | None:
    """选一段视频。给了 id 就用它，否则挑「有拍摄时间、文件还在」的第一段。

    自动挑时跳过两类：`hud`（面板成片，再叠一次就是双重 HUD）和
    `replaced_by`（已经被面板版顶替的原片，回放里也跳过它）。
    显式 `want` 不受限制 —— 用户就是想在面板页看那条记录。
    """
    vids = [c for c in clips
            if (c.get("kind") or "").lower() != "image" and c.get("exists")]
    if not vids:
        return None
    if want:
        for c in vids:
            if str(c.get("id") or "") == want:
                return c
        return None
    pool = [c for c in vids if not c.get("hud") and not c.get("replaced_by")]
    with_t = [c for c in pool if c.get("t_utc")]
    return (with_t or pool or vids)[0]


def _wx_ok(wx) -> bool:
    """天气「有没有用」只看温度（口径在 `weather.ok`，这里留个别名少改调用点）。"""
    from .weather import ok as _ok

    return _ok(wx)


def _backfill_weather(store, aid: str, detail: dict) -> None:
    """缓存里没有天气就现补一次并写回（实现在 `weather.ensure`）。

    两种情况下缓存是空的：`activity.fetch_api()`（官方 API key 通道）根本不取
    天气；SSO 通道取的那一次票过期/断网，`try/except` 把 None 吞了、永久缓存。
    天气缺了 HUD 右上角就整块消失，所以出图前补一次：成功写回，失败下次再试。
    """
    from . import weather as WX

    WX.ensure(aid, detail, save=lambda: store.save_detail(aid, dict(detail)))


def load(aid: str, repair: bool = True) -> tuple[dict, dict] | None:
    """读一份活动 + 明细。没有轨迹（室内跑/无 GPS）返回 None——这一页没法定位。"""
    from .appapi import DB      # 延迟 import：appapi 也会用到本模块的常量
    store = Store(DB)
    try:
        row = store.conn.execute(
            "SELECT * FROM activities WHERE activity_id=?", (aid,)).fetchone()
        if not row:
            return None
        row = dict(row)
        d = store.conn.execute(
            "SELECT payload FROM activity_detail WHERE activity_id=?", (aid,)
        ).fetchone()
        detail = json.loads(d["payload"]) if d else {}
        if repair and detail and not _wx_ok(detail.get("weather")):
            _backfill_weather(store, aid, detail)
    finally:
        store.conn.close()
    if not (detail.get("route") or {}).get("n"):
        return None
    return row, detail


def build(aid: str, clip_id: str = "", web: bool = True,
          clip_dur: float = 0.0) -> dict | None:
    """整理成页面要用的一份 JSON。"""
    got = load(aid)
    if not got:
        return None
    row, detail = got
    rt = detail["route"]
    n = int(rt["n"])
    # 必须用 route 的逐点经纬度（和 `t` 等长）：
    # `detail.track` 是抽稀过的（这次 1684 点只剩 72 点），拿它当 D.track[i]
    # 用，i 超过 71 就是 undefined，进度条上的播放头会凭空消失。
    track = [[la, lo] for la, lo in zip(rt["lat"], rt["lon"])]
    cad = _cad_1hz(rt, (detail.get("series") or {}).get("points") or [], n)

    from . import appapi

    clips = []
    try:
        clips = (appapi.clips_list() or {}).get("items") or []
    except Exception:      # noqa: BLE001 - 素材库读不到不该让整页挂掉
        clips = []
    clip = _pick_clip(clips, clip_id)

    start_ts = str(row.get("start_ts") or "")
    t_start = _secs(start_ts.split(" ")[-1]) if start_ts else 0
    dur = _f(row.get("duration_s"))          # 活动表计时时长（成绩口径）
    total = _f(row.get("distance_m"))
    # 轨迹时间轴的终点：`route.t` 是 GPS elapsed 秒，可能比活动计时长出一截
    # （2026 福州马拉松：计时 10645 s = 2:57:25，polyline 时间轴到 10705 s；
    # 42.57 km 在 10705 s 处，计时结束那一刻只有 42.3 km）。HUD 的取样、进度、
    # 「用时 / 总长」必须统一按**轨迹轴**走，否则终点画面距离永远差几百米
    # （用户报「全马终点距离才 41.88 km」）。
    track_end = _f((rt.get("t") or [0])[-1]) if rt.get("t") else 0.0
    if track_end <= 0 or track_end < dur:
        track_end = dur
    track_dur = track_end

    # 视频在整场里的区间（秒）。没有拍摄时间就摆在正中，页面会标「位置为估算」。
    approx = False
    seg_why = ""
    seg_gap = 0.0
    # 起点必须用 `route.t0`（UTC 毫秒）。`start_ts` 存的是**本地时间**字符串，
    # 按 UTC 解析会差出 8 小时 —— 视频区间直接跑到活动外面去（2026-11-29 踩的）。
    base = _f(rt.get("t0"), 0.0) / 1000.0
    c_dur = _f(clip_dur) or _f((clip or {}).get("dur")) or 60.0
    # 活动前后多久算「同一次活动的素材」。起跑前热身、冲线后几十秒拍合影都很常见；
    # 以前只给 ±30 秒，2026 福州马拉松那段视频在活动结束 32 秒后开拍（10:28:31
    # 完赛、10:29:03 拍摄），就被判成「不在活动时段内」并丢到整场正中间
    # （HUD 停在 86:42）。容差内的贴到轨迹头/尾（位置就是起点/完赛，不再标
    # 「估算」），超出容差的才算「不是这次活动的素材」。
    SEG_EDGE_TOL = 300.0
    if clip and clip.get("t_utc") and base > 0:
        t_a = _utc_sec(clip["t_utc"]) - base
        if t_a < -SEG_EDGE_TOL or t_a > track_end + SEG_EDGE_TOL:
            # 不在本次活动时段内：如实说差多少，别默默居中让人以为对上了
            seg_gap = t_a - min(max(t_a, 0.0), track_end)
            seg_why = "before" if t_a < 0 else "after"
            t_a, approx = track_end / 2 - 120, True
        elif t_a < 0:
            # 起跑前热身：贴到起点
            seg_gap = -t_a
            t_a = 0.0
        elif t_a > dur:
            # 已过活动计时终点（完赛后才拍的）：贴到**轨迹终点**，HUD 停在
            # 完赛数据（用时 = 总长、距离 = 手表总里程）。若比轨迹终点还晚，
            # 差值留给校准框提示（「与活动相差约 N 秒」），不标「位置是估算」。
            seg_gap = max(0.0, t_a - track_end)
            t_a = track_end
        elif t_a > track_end:
            t_a = track_end
    else:
        seg_why = "no_time"
        t_a, approx = track_end / 2 - 120, True

    # ---- 画布方向跟着**素材**走 ------------------------------------------
    # 横拍（1920×1080）出 1920×1080 横版成片，竖拍出 1080×1920：画面铺满、
    # 不留糊边，HUD 按横/竖两套版式重排。以前一律塞进 1080×1920，横屏素材
    # 只能缩成中间一条（约 31% 面积），上下全是放大虚化的自己。
    # 旋转 90/270 的素材，容器记的宽高是反的，得先换回来再判方向。
    _cw, _chh = int(_f((clip or {}).get("w"))), int(_f((clip or {}).get("h")))
    _rot = int(_f((clip or {}).get("rotate"))) % 360
    if _rot in (90, 270):
        _cw, _chh = _chh, _cw
    land = bool(_cw and _chh and _cw > _chh)
    canvas_w, canvas_h = (1920, 1080) if land else (1080, 1920)
    map_px = 300 if land else 280

    # 距离口径校准：轨迹序列末端的里程可能跟活动总里程对不上（2026 福州
    # 马拉松：手机缓存的 route 末端只有 41.38 km，活动总里程 42.57 km ——
    # Garmin 1Hz 累计里程在停表前就停了，polyline 抽稀后的几何累计更短）。
    # HUD / 校准框的「距离」必须以活动总里程为准，按比例把整条 d 序列校准；
    # 配速由 d 的差分算，跟着一起回到手表口径。
    d_seq = list(rt.get("d") or [])
    if d_seq and total > 0 and d_seq[-1] > 0:
        _dk = total / d_seq[-1]
        if abs(_dk - 1.0) > 0.005:
            d_seq = [round(float(x) * _dk, 1) for x in d_seq]

    wx = detail.get("weather") or {}
    return {
        "aid": aid, "w": canvas_w, "h": canvas_h,
        "land": land, "map": map_px,
        "title": row.get("name") or "跑步",
        "date": str(row.get("date") or ""),
        "start": start_ts,
        "dateLabel": _date_label(str(row.get("date") or ""), t_start),
        "dur": round(track_dur, 1), "dist": round(total, 1),
        "t": rt["t"], "d": d_seq, "hr": rt["hr"], "v": rt["v"], "cad": cad,
        # 心率区间判定用（Z1–Z5）。为 0 时 HUD 不上区间色，不猜。
        "hrmax": _hrmax(),
        "track": project(track, map_px, map_px),
        "segA": round(t_a, 1), "segDur": round(c_dur, 2), "approx": approx,
        "segWhy": seg_why, "segGap": round(seg_gap, 0),
        "weather": {
            "temp": wx.get("temp_c"), "feels": wx.get("feels_c"),
            "text": _WX.get(str(wx.get("text") or ""), str(wx.get("text") or "")),
            "hum": wx.get("humidity"), "wind": wx.get("wind_speed"),
        } if wx else None,
        "clip": ({
            "id": clip.get("id"), "name": clip.get("name"),
            # 盘上的真实文件名：网页上传会加摘要后缀，`name` 只是原始名
            "file": str(clip.get("path") or "").replace("\\", "/").rsplit("/", 1)[-1]
                    or str(clip.get("name") or ""),
            "src": str(clip.get("src_web") or ""),
            "t_utc": clip.get("t_utc"), "dur": _f(clip.get("dur")),
            "w": int(_f(clip.get("w"))), "h": int(_f(clip.get("h"))),
            # 用户自己点的旋转（素材页「旋转 90°」累计值）。无损剪辑不转码，
            # 方向只能由消费端兑现；这里必须透传——以前漏了这个字段，App 面板
            # 出片拿到的 clip.rotate 恒为 0，旋转过的素材视频帧还是按原始方向
            # 抽，成片方向被「还原」回未旋转前（2026-12-28 用户反馈）。
            "rotate": _rot,
            # 转码状态 + 文件 mtime：转完是**原地替换**，同 URL 会被浏览器
            # 缓存一小时（`private, max-age=3600`），不带版本号就还是旧的 74MB 那份。
            "tc": str(clip.get("tc") or ""),
            "tcErr": str(clip.get("tc_err") or ""),
            "ver": _mtime(clip.get("path")),
        } if clip else None),
        "clips": [{"id": c.get("id"), "name": c.get("name"),
                   "dur": round(_f(c.get("dur")), 1),
                   "t_utc": c.get("t_utc")}
                  for c in clips if (c.get("kind") or "").lower() != "image"
                  and c.get("exists")],
    }


def _hrmax() -> int:
    """最大心率（用户配置的跑项生理参数）。拿不到返回 0 —— HUD 就不上区间色，
    心率用中性色而不是写死一个「红」。"""
    try:
        from . import sports
        v = _f((sports.profile("run") or {}).get("max_hr"))
        return int(v) if v > 80 else 0
    except Exception:      # noqa: BLE001 - 读配置失败不该让整页挂掉
        return 0


def _date_label(date: str, t_start: int) -> str:
    try:
        d = dt.date.fromisoformat(date)
    except ValueError:
        return date
    wd = "一二三四五六日"[d.weekday()]
    return f"{d.month}月{d.day}日 {wd} · {_hhmmss(t_start)[:5]} 出发"


_CSS = """
*{margin:0;padding:0;box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{height:100%;background:#05090F;color:#E9F0F7;overflow:hidden;
  font-family:"Microsoft YaHei UI","PingFang SC","Segoe UI",system-ui,sans-serif}
/* z-index 必须比 #v 高：position:fixed 会各自形成层叠上下文，
   只在 canvas 上写 z-index 是盖不住视频的（HUD 会整层消失）。 */
#stage{position:fixed;inset:0;display:flex;align-items:center;
  justify-content:center;overflow:hidden;z-index:1}
/* canvas 是替换元素，固有宽度 1080 会被 flex 的 `min-width:auto` 当成最小尺寸，
   于是不管 width 设多少都会被顶回 1080 → 右边整块被切（HUD 的 ℃ 和 % 都在外面）。 */
#cv{display:block;background:transparent;min-width:0;min-height:0;
  max-width:100%;max-height:100%;flex:0 0 auto;pointer-events:none}
#v{position:fixed;left:0;top:0;width:100%;height:100%;object-fit:cover;
  background:#0A1424;z-index:0;pointer-events:none}
#top{position:fixed;left:0;right:0;top:0;display:flex;align-items:center;gap:10px;
  padding:10px 14px;background:linear-gradient(180deg,rgba(5,9,15,.9),rgba(5,9,15,0));
  font-size:14px;z-index:3;pointer-events:none}
#top a{pointer-events:auto;color:#9FB0C2;text-decoration:none;font-size:15px;
  padding:6px 10px;border-radius:10px;background:rgba(255,255,255,.07)}
#top b{font-weight:600;font-size:15px;color:#EAF1F8;overflow:hidden;
  text-overflow:ellipsis;white-space:nowrap}
#bar{position:fixed;left:0;right:0;bottom:0;z-index:4;
  padding:9px 12px calc(9px + env(safe-area-inset-bottom));
  background:rgba(8,14,22,.95);border-top:1px solid rgba(255,255,255,.09);
  display:grid;gap:8px}
.row{display:flex;align-items:center;gap:12px}
.btn{border:1px solid rgba(255,255,255,.14);background:rgba(255,255,255,.07);
  color:#EAF1F8;font:600 14px/1 inherit;padding:10px 14px;border-radius:12px;
  cursor:pointer;white-space:nowrap}
.btn.pri{background:#34D399;border-color:#34D399;color:#04211A}
.btn:disabled{opacity:.5}
.t{font-size:12px;color:#8FA1B2;font-variant-numeric:tabular-nums;
  white-space:nowrap}
input[type=range]{-webkit-appearance:none;appearance:none;flex:1;height:22px;
  background:transparent}
input[type=range]::-webkit-slider-runnable-track{height:4px;border-radius:2px;
  background:rgba(255,255,255,.16)}
input[type=range]::-webkit-slider-thumb{-webkit-appearance:none;width:18px;
  height:18px;border-radius:50%;background:#fff;margin-top:-7px;
  box-shadow:0 0 10px rgba(52,211,153,.8)}
input[type=range]#off::-webkit-slider-thumb{background:#34D399}
/* 提示行允许折行：报错信息（「素材下载失败：HTTP 404」这类）被省略号截掉，
   用户截给我的图里就只剩「素材下载失败…」，等于还是猜。 */
#hint{font-size:11px;color:#77889A;line-height:1.5;white-space:normal;
  word-break:break-all}
#msg{font-size:12px;color:#8EE7C4}
#msg.err{color:#FF8B7A}
#pick{background:rgba(255,255,255,.07);color:#EAF1F8;border-radius:10px;
  border:1px solid rgba(255,255,255,.14);padding:9px 10px;font:500 13px inherit;
  max-width:52vw}
"""


def render(aid: str, clip_id: str = "", back: str = "/app", web: bool = True,
           export: bool = False, total: int = 0, fps: int = 30,
           frames_url: str = "", offset: float = 0.0) -> str:
    """整页 HTML。数据在这里算完内联，页面不再请求任何接口。

    `export=True` 是**App 出片模式**：页面不播视频，而是逐帧读原生抽好的
    `frames_url`（`.../00001.jpg` 序列）、叠上 HUD、把整幅 JPEG POST 给
    `/__frame`，由原生编码器出片。视频帧由原生解码器抽，浏览器一个字节都
    不经手 —— 这是绕开「seek 之后 drawImage 还是上一帧」的唯一可靠办法。
    """
    data = build(aid, clip_id, web=web)
    if data is None:
        return ("<!doctype html><meta charset=utf-8><body style='background:#05090F;"
                "color:#E9F0F7;font:16px sans-serif;padding:40px'>"
                "<p>这次活动没有轨迹数据（室内跑 / 未抓明细 / 无 GPS），"
                "画不出路线进度。</p><p><a href='" + back +
                "' style='color:#34D399'>返回</a></p>")
    clip = data.get("clip")
    if clip and web:
        # 素材是 App 里登记的本机路径，网页版换成同源地址（`/app/data/` 由
        # `webapp._app_data` 提供，带登录校验）。
        #
        # **必须用盘上的文件名，不是 `name`。** 网页上传的素材在落盘时会加
        # 摘要后缀（`20973.mp4` → `20973-2eb38c5c80.mp4`），`name` 保留的是
        # 原始文件名；拿 `name` 拼地址就是稳定 404 —— 2026-11-29 用户三次报
        # 「看不到任何内容」，服务端日志里全是 `404 /app/data/media/20973.mp4`。
        fn = str(clip.get("file") or "") or str(clip.get("name") or "")
        ver = int(clip.get("ver") or 0)
        clip["src"] = ("/app/data/media/" + fn
                       + ("?v=" + str(ver) if ver else ""))
    js = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    rows = "".join(
        f'<option value="{c["id"]}"{" selected" if clip and c["id"] == clip.get("id") else ""}>'
        f'{c["name"]} · {c["dur"]:.0f}s</option>' for c in data.get("clips") or [])
    pick = (f'<select id="pick">{rows}</select>' if len(data.get("clips") or []) > 1
            else "")
    return _HTML.replace("__DATA__", js).replace("__BACK__", back) \
                .replace("__PICK__", pick) \
                .replace("__EXP__", "1" if export else "0") \
                .replace("__TOTAL__", str(max(0, int(total)))) \
                .replace("__EXFPS__", str(max(1, int(fps)))) \
                .replace("__FRAMES_JSON__",
                         json.dumps(frames_url or "", ensure_ascii=False)) \
                .replace("__OFFSET__", "%.1f" % float(offset or 0.0)) \
                .replace("__TITLE__", str(data.get("title") or "视频面板"))


_HTML = r"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>__TITLE__ · 视频面板</title><style>__CSS__</style></head><body>
<div id="top"><a href="__BACK__">‹ 返回</a><b>__TITLE__</b></div>
<div id="stage"><canvas id="cv"></canvas></div>
<div id="bar">
  <div class="row">
    <button class="btn pri" id="play" type="button">播放</button>
    <span class="t" id="clock">0:00 / 0:00</span>
    <input id="scrub" type="range" min="0" max="1000" value="0">
    <button class="btn" id="export" type="button">存视频</button>
  </div>
  <div class="row">
    <span class="t">对齐</span>
    <input id="off" type="range" min="-120" max="120" step="0.5" value="0">
    <span class="t" id="offv">+0s</span>
    __PICK__
  </div>
  <div id="hint">停在「抬手看表」那一帧，拖滑块让心率与表上一致 · <span id="msg"></span></div>
</div>
<!-- 视频源要**真的是有布局的**：`display:none` 在部分安卓内核（夸克 / X5）
     会被判定成「不可见」而暂停取帧——元数据拿到了（时长、宽高都对），
     但 `loadeddata` 永远不触发，页面只剩一句「视频加载中」。
     缩到 2px、透明度压到 0.01 放在屏幕外，既看不见又照常解码。 -->
<!-- 预览用**真视频元素**：安卓 WebView 里 drawImage(<video>) 可能整帧全黑
     （canvas 是重绘的，视频纹理没上传），而 <video> 自己由合成器绘制，一定有画面。
     HUD 画在它上面那张透明 canvas 里，两层用同一个矩形对齐。 -->
<video id="v" playsinline muted preload="auto"></video>
<script>
(function () {
  var D = __DATA__;
  // ---- App 出片模式 ---------------------------------------------------
  // EXP=1 时页面不放视频：原生已经把这段素材抽成 <frames>/<i>.jpg 序列，
  // 逐帧贴图 + 画 HUD，再把整幅 JPEG POST 给 /__frame 交给原生编码。
  // 这是唯一"视频帧一定对得上"的路子（浏览器里 seek+drawImage 拿不到新帧）。
  var EXP = __EXP__ === 1;
  // 帧数/帧率以**原生传进来的 query** 为准：素材实际抽到的帧数可能和页面
  // 渲染时写死的差几帧（片尾那一点），两边对不上就会一直等不到齐。
  var Q = null;
  try { Q = new URLSearchParams(location.search); } catch (e) {}
  function qint(k, d) {
    var v = Q ? parseInt(Q.get(k) || '', 10) : NaN;
    return isNaN(v) ? d : v;
  }
  var TOTAL = qint('total', __TOTAL__ || 0);
  var EXFPS = qint('fps', __EXFPS__ || 30);
  var FRAMES = __FRAMES_JSON__;
  var CUR_IMG = null;
  // 画布固有像素尺寸跟方向走（横 1920x1080 / 竖 1080x1920）。模板里写死
  // width/height 会让横版的所有绘制坐标跑出画布，整页只剩左上角一块。
  var W = D.w, H = D.h;
  var FONT = '"Microsoft YaHei UI","PingFang SC","Segoe UI",system-ui,sans-serif';
  // 设计语言 token（`garmin_cn/design.py`）：HUD 里不写第二套绿、第二套红
  var INK = '#E9F0F8', INK2 = '#A6B8CD', INK3 = '#7A8DA4';
  var OK = '#3FD39A', BRAND = '#3B82F6', CYAN = '#22D3EE', VIOLET = '#A78BFA';
  var WARN = '#F5A524', BAD = '#F2555A';
  var ACCENT = OK;
  var cv = document.getElementById('cv'), ctx = cv.getContext('2d');
  // 必须在拿到 cv 之后再设（写在上面对 W/H 那行是 ReferenceError，整页脚本会挂）
  cv.width = W; cv.height = H;
  var v = document.getElementById('v');
  var btnPlay = document.getElementById('play');
  var scrub = document.getElementById('scrub');
  var offEl = document.getElementById('off'), offv = document.getElementById('offv');
  var msg = document.getElementById('msg');
  var btnExp = document.getElementById('export');
  var clockEl = document.getElementById('clock');

  // 版式：**一套绘制代码 + 两组常量**。画布方向跟素材走（见 Python `build()`
  // 的 canvas_w/canvas_h），横版按 1920 宽设计、竖版按 1080 宽设计。
  // 集中在这里是为了不再出现"改了横版忘了竖版"——以前 JS 和 Python 各写一套
  // 坐标，第一次 fillText 就 ReferenceError 过一次。
  var LY = (W > H) ? {
    pad: 72, map: 320, mapY: 630,
    clockY: 112, clockS: 44, dateY: 150, dateS: 19, warnY: 184,
    wxY: 108, wxS: 36, wxSubY: 146, wxSubS: 18,
    paceLabY: 646, labS: 20, iconS: 19,
    paceY: 730, paceS: 84, unitS: 22,
    cellLabY: 800, cellValY: 848, valS: 40, cellW: 216,
    distY: 936, distS: 38, distUnitS: 19,
    barY: 1006, barH: 4, pctS: 19, barW: 82,
    shadeH: 230, shadeFrom: .58
  } : {
    pad: 56, map: 300, mapY: 1444,
    clockY: 118, clockS: 46, dateY: 158, dateS: 19, warnY: 194,
    wxY: 116, wxS: 40, wxSubY: 156, wxSubS: 19,
    paceLabY: 1466, labS: 21, iconS: 20,
    paceY: 1556, paceS: 92, unitS: 22,
    cellLabY: 1632, cellValY: 1684, valS: 44, cellW: 220,
    distY: 1774, distS: 42, distUnitS: 20,
    barY: 1834, barH: 4, pctS: 20, barW: 86,
    shadeH: 320, shadeFrom: .70
  };
  var PAD = LY.pad, CARD_W = LY.map, CARD_H = LY.map;
  var stageEl = document.getElementById('stage');
  var topEl = document.getElementById('top'), barEl = document.getElementById('bar');
  // 画布用 CSS 尺寸精确适配：9:16 的固有比例 + 顶栏/底栏各让一块，
  // 交给 `max-width/max-height` 会在 flex 容器里被 `min-width:auto` 顶开。
  function fit() {
    var topH = topEl.offsetHeight || 44;
    var barH = barEl.offsetHeight || 132;
    var availW = window.innerWidth - 10;
    var availH = window.innerHeight - topH - barH - 14;
    var sc = Math.min(availW / W, availH / H);
    var cw = Math.floor(W * sc), chh = Math.floor(H * sc);
    var left = Math.floor((window.innerWidth - cw) / 2);
    var top = topH + Math.floor((availH - chh) / 2) + 4;
    // 视频层和 HUD 层必须**同一个矩形**，否则文字和画面会错位
    [[cv, 2], [v, 0]].forEach(function (pair) {
      var el = pair[0];
      el.style.position = 'fixed';
      el.style.left = left + 'px';
      el.style.top = top + 'px';
      el.style.width = cw + 'px';
      el.style.height = chh + 'px';
      el.style.zIndex = String(pair[1]);
    });
    cv.style.pointerEvents = 'none';
    stageEl.style.paddingTop = topH + 'px';
    stageEl.style.paddingBottom = barH + 'px';
  }
  window.addEventListener('resize', fit);
  window.addEventListener('orientationchange', fit);
  fit();
  setTimeout(fit, 60);

  // 校准偏移（秒）：网页上是「对齐」滑块，App 出片时由「时间轴校准」框传进来
  // （`__OFFSET__`）。手机和手表的钟常差几十秒，差一点整条 HUD 就全错位。
  var OFFSET = __OFFSET__;
  try {
    offEl.value = String(OFFSET);
    offv.textContent = (OFFSET > 0 ? '+' : '') + OFFSET.toFixed(1) + 's';
  } catch (e) {}
  var CLIP = D.clip || null;
  var CDUR = Math.max(0.2, (CLIP && CLIP.dur) || D.segDur || 60);
  var SEGA = D.segA;              // 本段在整场里的起点（秒）
  var playing = false, raf = 0, ready = false;

  // ---- 数据取样 -------------------------------------------------------
  var T = D.t, DIST = D.d, HR = D.hr, CAD = D.cad || [];
  function idxAt(t) {
    var lo = 0, hi = T.length - 1;
    while (lo < hi) { var m = (lo + hi) >> 1; if (T[m] < t) lo = m + 1; else hi = m; }
    return lo;
  }
  function lerp(a, b, f) { return a + (b - a) * f; }
  function sample(t) {
    var i = idxAt(t), j = i > 0 ? i - 1 : 0;
    var span = (T[i] - T[j]) || 1;
    var f = Math.max(0, Math.min(1, (t - T[j]) / span));
    var dist = lerp(DIST[j], DIST[i], f);
    var a = HR[j], b = HR[i];
    var hr = (a && b) ? Math.round(lerp(a, b, f)) : (b || a || null);
    var ca = CAD[j], cb = CAD[i];
    var cad = (ca && cb) ? Math.round(lerp(ca, cb, f)) : (cb || ca || null);
    // 配速：向两侧各张 15 秒算平均。轨迹点在暂停/丢星处可能隔 30 秒才一个，
    // 窗口太窄会取到同一点（dd=0 → 没有配速）。
    var ia = idxAt(Math.max(0, t - 15)), ib = idxAt(Math.min(T[T.length - 1], t + 15));
    var dd = DIST[ib] - DIST[ia], dt = T[ib] - T[ia];
    var pace = (dd > 20 && dt > 0) ? (dt / (dd / 1000)) : null;
    return { t: t, dist: dist, hr: hr, cad: cad, pace: pace };
  }
  function fmtPace(s) {
    if (!s || !isFinite(s)) return '—';
    var m = Math.floor(s / 60), r = Math.round(s % 60);
    if (r === 60) { m++; r = 0; }
    return m + "'" + (r < 10 ? '0' + r : r) + '"';
  }
  function hhmmss(sec) {
    sec = Math.max(0, Math.round(sec));
    var h = Math.floor(sec / 3600), m = Math.floor(sec % 3600 / 60), s = sec % 60;
    return (h < 10 ? '0' : '') + h + ':' + (m < 10 ? '0' + m : m) + ':' + (s < 10 ? '0' + s : s);
  }
  function gapTxt(sec) {
    sec = Math.abs(sec || 0);
    if (sec >= 86400) return Math.round(sec / 86400) + ' 天';
    if (sec >= 3600) return Math.round(sec / 3600) + ' 小时';
    return Math.round(sec / 60) + ' 分钟';
  }
  function mmss(sec) {
    sec = Math.max(0, Math.round(sec));
    return Math.floor(sec / 60) + ':' + String(sec % 60).padStart(2, '0');
  }
  // 拍摄时刻 = 出发时刻 + 本段起点 + 视频内秒数 + 校准
  var T0 = (function () {
    var p = String(D.start || '00:00:00').split(' ').pop().split(':');
    return (+p[0] || 0) * 3600 + (+p[1] || 0) * 60 + (+p[2] || 0);
  })();
  function tActOf(tv) { return SEGA + tv + OFFSET; }

  // ---- 绘制 -----------------------------------------------------------
  function roundRect(x, y, w, h, r) {
    ctx.beginPath();
    ctx.moveTo(x + r, y); ctx.arcTo(x + w, y, x + w, y + h, r);
    ctx.arcTo(x + w, y + h, x, y + h, r); ctx.arcTo(x, y + h, x, y, r);
    ctx.arcTo(x, y, x + w, y, r); ctx.closePath();
  }
  // 版式原则：**视频是主角**，HUD 只贴在画面四边做信息层。
  // 所以没有深色卡片、没有满屏压暗的渐变 —— 只留极淡的上下压边保证文字可读。
  function shade() {
    var g = ctx.createLinearGradient(0, 0, 0, LY.shadeH);
    g.addColorStop(0, 'rgba(3,8,14,.52)'); g.addColorStop(.6, 'rgba(3,8,14,.16)');
    g.addColorStop(1, 'rgba(3,8,14,0)');
    ctx.fillStyle = g; ctx.fillRect(0, 0, W, LY.shadeH);
    var g2 = ctx.createLinearGradient(0, H * LY.shadeFrom, 0, H);
    g2.addColorStop(0, 'rgba(3,8,14,0)'); g2.addColorStop(.45, 'rgba(3,8,14,.40)');
    g2.addColorStop(1, 'rgba(3,8,14,.76)');
    ctx.fillStyle = g2; ctx.fillRect(0, H * LY.shadeFrom, W, H * (1 - LY.shadeFrom));
  }

  // ---- 图标：24×24 线性，stroke 2，圆头（`PanelHud.kt` 里同一组）--------
  // 指标前面一枚小 icon，比「配速 / 心率」这种纯文字标签更快认出来 ——
  // 途中看视频的人是扫一眼，不是读字。坐标只在 24 单位里写，靠 scale 缩。
  var ICONS = {
    gauge: ['M4 16.4a8 8 0 1 1 16 0', 'M12 16.2l3.8-5.4'],
    pin: ['M12 21s-7-6-7-11a7 7 0 0 1 14 0c0 5-7 11-7 11z',
          'M12 12.6a2.6 2.6 0 1 0 0-5.2 2.6 2.6 0 0 0 0 5.2z'],
    clock: ['M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z', 'M12 7.4V12l3.2 2.1'],
    heart: ['M12 20s-7-4.6-7-9a4 4 0 0 1 7-2.4A4 4 0 0 1 19 11c0 4.4-7 9-7 9z'],
    pulse: ['M3 12h4l2.2-6 3.6 12 2.2-6H21'],
    sun: ['M12 16.6a4.6 4.6 0 1 0 0-9.2 4.6 4.6 0 0 0 0 9.2z',
          'M12 2.4v2.4M12 19.2v2.4M2.4 12h2.4M19.2 12h2.4',
          'M5.1 5.1l1.7 1.7M17.2 17.2l1.7 1.7M18.9 5.1l-1.7 1.7M6.8 17.2l-1.7 1.7'],
    cloud: ['M7.6 18.2a4.6 4.6 0 0 1 .2-9.2 6.2 6.2 0 0 1 11.8 1.7 3.6 3.6 0 0 1-.7 7.5z'],
    rain: ['M7.6 15.4a4.4 4.4 0 0 1 .2-8.8A6 6 0 0 1 19 8.2a3.4 3.4 0 0 1-.7 7.2',
           'M8.6 18.2l-1 2.4M13 18.2l-1 2.4M17.4 18.2l-1 2.4'],
    snow: ['M7.6 15.4a4.4 4.4 0 0 1 .2-8.8A6 6 0 0 1 19 8.2a3.4 3.4 0 0 1-.7 7.2',
           'M9 18.6v2.6M7.8 19.9h2.4M15 18.6v2.6M13.8 19.9h2.4'],
    drop: ['M12 3.2s6 6.6 6 10.6a6 6 0 0 1-12 0c0-4 6-10.6 6-10.6z'],
    wind: ['M3 8.4h10.4a2.9 2.9 0 1 0-2.9-2.9', 'M3 12h15.4',
           'M3 15.6h8.6a2.9 2.9 0 1 1-2.9 2.9'],
    flag: ['M6.6 21V3.6', 'M6.6 4.2h11l-3.6 4 3.6 4h-11']
  };
  function icon(name, x, y, size, color, lw) {
    var d = ICONS[name];
    if (!d) return;
    var k = size / 24;
    ctx.save();
    ctx.translate(x, y - size / 2);
    ctx.scale(k, k);
    ctx.strokeStyle = color;
    ctx.lineWidth = (lw || 2) / k;   // 线宽按 CSS px 算，别被 scale 放大
    ctx.lineJoin = 'round'; ctx.lineCap = 'round';
    ctx.shadowBlur = 0;
    for (var i = 0; i < d.length; i++) ctx.stroke(new Path2D(d[i]));
    ctx.restore();
  }
  // 心率区间：按最大心率百分比分档（`docs/HUD叠加层设计.md` §3）。
  // 写死一个红色会让 105 bpm 的恢复跑标成「超限」，看不出强度。
  function zone(hr, hrmax) {
    if (!hr || !hrmax) return null;
    var f = hr / hrmax;
    if (f < .60) return { k: 'Z1', c: INK2 };
    if (f < .70) return { k: 'Z2', c: OK };
    if (f < .80) return { k: 'Z3', c: BRAND };
    if (f < .90) return { k: 'Z4', c: WARN };
    return { k: 'Z5', c: BAD };
  }
  function wxIcon(t) {
    t = String(t || '');
    if (t.indexOf('雨') >= 0) return 'rain';
    if (t.indexOf('雪') >= 0) return 'snow';
    if (t.indexOf('晴') >= 0) return 'sun';
    return 'cloud';
  }
  function txt(s, x, y, size, weight, color, align) {
    ctx.font = weight + ' ' + size + 'px ' + FONT;
    ctx.fillStyle = color;
    ctx.textAlign = align || 'left';
    ctx.textBaseline = 'alphabetic';
    ctx.fillText(s, x, y);
    return ctx.measureText(s).width;
  }

  function drawTop(tAct) {
    ctx.textAlign = 'left'; ctx.textBaseline = 'alphabetic';
    ctx.shadowColor = 'rgba(0,0,0,.62)'; ctx.shadowBlur = 16;
    txt(hhmmss(T0 + tAct), PAD, LY.clockY, LY.clockS, '700', '#F4F8FC');
    if (D.dateLabel) txt(D.dateLabel, PAD, LY.dateY, LY.dateS, '400', 'rgba(206,220,233,.9)');
    var wx = D.weather;
    if (wx && wx.temp != null) {
      // 右上角：温度 · 天气 · 湿度 · 风，每一项都带一枚 icon。
      // 从右往左摆（右缘永远贴 PAD），天气文案长短不会把温度挤歪。
      var x = W - PAD;
      var wt = Math.round(wx.temp) + '℃';
      txt(wt, x, LY.wxY, LY.wxS, '700', '#F4F8FC', 'right');
      x -= ctx.measureText(wt).width + 10;
      if (wx.text) {
        txt(wx.text, x, LY.wxY, LY.wxSubS + 2, '500', 'rgba(214,226,238,.92)', 'right');
        x -= ctx.measureText(wx.text).width + 9;
      }
      icon(wxIcon(wx.text), x - 26, LY.wxY - LY.wxS * .32, 26, WARN, 2);
      var y2 = LY.wxSubY, x2 = W - PAD;
      if (wx.wind != null) {
        var ws = Math.round(wx.wind) + ' m/s';
        txt(ws, x2, y2, LY.wxSubS, '500', 'rgba(198,212,226,.9)', 'right');
        x2 -= ctx.measureText(ws).width + 7;
        icon('wind', x2 - 18, y2 - 6, 18, 'rgba(198,212,226,.9)', 2);
        x2 -= 18 + 16;
      }
      if (wx.hum != null) {
        var hs = Math.round(wx.hum) + '%';
        txt(hs, x2, y2, LY.wxSubS, '500', 'rgba(198,212,226,.9)', 'right');
        x2 -= ctx.measureText(hs).width + 7;
        icon('drop', x2 - 18, y2 - 6, 18, CYAN, 2);
      }
    }
    ctx.shadowColor = 'transparent';
  }

  function drawBottom(tAct) {
    var s = sample(tAct);
    var z = zone(s.hr, D.hrmax);
    ctx.textAlign = 'left'; ctx.textBaseline = 'alphabetic';
    ctx.shadowColor = 'rgba(0,0,0,.62)'; ctx.shadowBlur = 18;

    // 配速：一屏唯一的主数字（里程降为二级，见设计稿 §2）
    icon('gauge', PAD, LY.paceLabY - 7, LY.iconS + 1, CYAN, 2);
    txt('配速', PAD + LY.iconS + 12, LY.paceLabY, LY.labS, '500', CYAN);
    var pace = fmtPace(s.pace);
    txt(pace, PAD, LY.paceY, LY.paceS, '700', INK);
    txt('/km', PAD + ctx.measureText(pace).width + 10, LY.paceY, LY.unitS, '500', INK3);

    // 心率 / 步频：icon 与标签同一支色，数字只有心率随区间走
    var cells = [
      { i: 'heart', t: '心率', v: s.hr ? String(s.hr) : '—', u: 'bpm',
        lab: z ? z.c : INK2, num: z ? z.c : INK2, tag: z ? z.k : '' },
      { i: 'pulse', t: '步频', v: s.cad ? String(s.cad) : '—', u: 'spm',
        lab: VIOLET, num: INK, tag: '' }
    ];
    for (var i = 0; i < cells.length; i++) {
      var c = cells[i], x = PAD + LY.cellW * i;
      icon(c.i, x, LY.cellLabY - 7, LY.iconS, c.lab, 2);
      var lw = txt(c.t, x + LY.iconS + 10, LY.cellLabY, LY.labS, '500', c.lab);
      if (c.tag) {
        // 区间小签：描边不填底，只做「低强度 / 阈值」这类一眼判断
        var tx = x + LY.iconS + 10 + lw + 9, ty = LY.cellLabY - LY.labS + 1;
        ctx.font = '600 ' + (LY.labS - 6) + 'px ' + FONT;
        var tw = ctx.measureText(c.tag).width + 12;
        ctx.strokeStyle = c.lab; ctx.lineWidth = 1; ctx.globalAlpha = .55;
        roundRect(tx, ty, tw, LY.labS + 1, (LY.labS + 1) / 2); ctx.stroke();
        ctx.globalAlpha = 1;
        txt(c.tag, tx + 6, LY.cellLabY - 1, LY.labS - 6, '600', c.lab);
      }
      txt(c.v, x, LY.cellValY, LY.valS, '700', c.num);
      txt(c.u, x + ctx.measureText(c.v).width + 8, LY.cellValY, LY.labS - 3, '500', INK3);
    }

    // 距离 + 用时：同一行，各自带一枚 icon
    icon('pin', PAD, LY.distY - 13, LY.iconS + 1, BRAND, 2);
    var dw = txt((s.dist / 1000).toFixed(2), PAD + LY.iconS + 13, LY.distY,
                 LY.distS, '700', INK);
    var dx = PAD + LY.iconS + 13 + dw + 7;
    txt('km', dx, LY.distY, LY.distUnitS, '500', INK3);
    var tx2 = dx + ctx.measureText('km').width + 34;
    icon('clock', tx2, LY.distY - 12, LY.iconS, 'rgba(198,212,226,.9)', 2);
    var elx = tx2 + LY.iconS + 10;
    elx += txt('用时', elx, LY.distY, LY.labS - 3, '500', INK3) + 8;
    txt(hhmmss(tAct) + ' / ' + hhmmss(D.dur), elx, LY.distY, LY.labS, '500',
        'rgba(214,226,238,.92)');
    ctx.shadowColor = 'transparent';
  }

  function polyPath(pts) {
    ctx.beginPath();
    for (var i = 0; i < pts.length; i++) {
      if (i) ctx.lineTo(pts[i][0], pts[i][1]); else ctx.moveTo(pts[i][0], pts[i][1]);
    }
  }

  // 右下角一块方形小地图：正北朝上、等比 —— 只靠白线/绿线的对比度，
  // 形状不会因为"为了铺满"而被旋转或裁掉（用户报过方向对不上）。
  // 外面只加一层 18% 的极浅托底 + 1px 发丝线：亮部路面（湿沥青反光）
  // 上纯透明会让白轨迹消失，但也不能做成「盖住画面的大面板」。
  function drawCard(tAct) {
    var bx = W - PAD - CARD_W, by = LY.mapY, bw = CARD_W, bh = CARD_H;
    ctx.save();
    ctx.fillStyle = 'rgba(6,10,16,.18)';
    roundRect(bx, by, bw, bh, 18); ctx.fill();
    ctx.strokeStyle = 'rgba(255,255,255,.10)'; ctx.lineWidth = 1;
    roundRect(bx, by, bw, bh, 18); ctx.stroke();
    ctx.restore();

    ctx.save();
    roundRect(bx, by, bw, bh, 18); ctx.clip();
    ctx.translate(bx, by);
    // ① 整场轨迹
    // 未跑部分：34% 白在夜景里几乎看不见（用户说「像一条黑线」），提到 34%
    ctx.strokeStyle = 'rgba(255,255,255,.34)'; ctx.lineWidth = 2.6;
    ctx.lineJoin = 'round'; ctx.lineCap = 'round';
    polyPath(D.track); ctx.stroke();

    var a0 = SEGA, a1 = SEGA + Math.max(CDUR, 1);
    // 拍摄之前跑过的那些公里也是「已完成」，亮绿从起点一直画到播放头
    var doneT = Math.max(a0, Math.min(tAct, a1));
    var segPts = [], donePts = [], cur = null;
    for (var i = 0; i < T.length; i++) {
      var tt = T[i], p = D.track[i];
      if (tt >= a0 && tt <= a1) segPts.push(p);
      if (tt <= doneT) { donePts.push(p); if (tt <= tAct) cur = p; }
    }
    // ② 已播放
    if (donePts.length > 1) {
      ctx.save();
      ctx.shadowColor = 'rgba(63,211,154,.75)'; ctx.shadowBlur = 12;
      ctx.strokeStyle = ACCENT; ctx.lineWidth = 4.4;
      polyPath(donePts); ctx.stroke();
      ctx.restore();
    }
    // ③ 起止点
    // 起止点原来是**深色填充 + 绿描边**：在夜景的暗背景上就是两个黑点，
    // 看着像「路过的位置被标黑了」。起点头改成空心圈，终点保持绿色实心。
    if (segPts.length) {
      var p0 = segPts[0], pN = segPts[segPts.length - 1];
      ctx.strokeStyle = 'rgba(63,211,154,.8)'; ctx.lineWidth = 1.8;
      ctx.beginPath(); ctx.arc(p0[0], p0[1], 4.6, 0, 6.2832); ctx.stroke();
      ctx.fillStyle = 'rgba(63,211,154,.92)';
      ctx.beginPath(); ctx.arc(pN[0], pN[1], 2.6, 0, 6.2832); ctx.fill();
    }
    // ④ 播放头
    if (cur) {
      ctx.save();
      ctx.shadowColor = 'rgba(63,211,154,.65)'; ctx.shadowBlur = 10;
      ctx.beginPath(); ctx.arc(cur[0], cur[1], 5.4, 0, 6.2832);
      ctx.fillStyle = '#fff'; ctx.fill();
      ctx.restore();
      ctx.strokeStyle = ACCENT; ctx.lineWidth = 1.8;
      ctx.beginPath(); ctx.arc(cur[0], cur[1], 5.4, 0, 6.2832); ctx.stroke();
    }
    ctx.restore();

    // 整场进度尺：旗子 icon + 绿→青的填充 + 白色播放头。
    // 尺子右侧留 `LY.barW` 给「全程 N%」，文字挤在尺子下方会贴到画面边缘。
    var rw = W - PAD * 2 - LY.barW - 26;
    var x0 = PAD + 26, ry = LY.barY;
    var ph = Math.max(0, Math.min(1, tAct / D.dur));
    ctx.shadowColor = 'rgba(0,0,0,.55)'; ctx.shadowBlur = 10;
    icon('flag', PAD, ry + 2, 19, OK, 2);
    ctx.shadowColor = 'transparent'; ctx.shadowBlur = 0;

    ctx.fillStyle = 'rgba(255,255,255,.14)';
    roundRect(x0, ry, rw, LY.barH, LY.barH / 2); ctx.fill();
    // 本段覆盖：这段视频拍的是整场里的哪一截。只画进度不画它，观众会以为
    // 「22%」是视频本身播到 22%（本段可能只占整场的 4%）。
    var s0 = Math.max(0, Math.min(1, SEGA / D.dur));
    var s1 = Math.max(0, Math.min(1, (SEGA + CDUR) / D.dur));
    if (s1 > s0) {
      ctx.fillStyle = 'rgba(63,211,154,.32)';
      roundRect(x0 + rw * s0, ry - 1.5, Math.max(3, rw * (s1 - s0)), LY.barH + 3,
                (LY.barH + 3) / 2); ctx.fill();
    }
    // 绿 → 青的渐变：全程进度是「一直往前」的，单一绿色看不出走了多远
    var g = ctx.createLinearGradient(x0, 0, x0 + rw, 0);
    g.addColorStop(0, OK); g.addColorStop(1, CYAN);
    ctx.fillStyle = g;
    roundRect(x0, ry, Math.max(4, rw * ph), LY.barH, LY.barH / 2); ctx.fill();

    ctx.save();
    ctx.shadowColor = 'rgba(63,211,154,.9)'; ctx.shadowBlur = 10;
    ctx.fillStyle = '#fff';
    roundRect(x0 + rw * ph - 1.6, ry - 4, 3.2, LY.barH + 8, 1.6); ctx.fill();
    ctx.restore();

    ctx.shadowColor = 'rgba(0,0,0,.5)'; ctx.shadowBlur = 12;
    ctx.font = '700 ' + LY.pctS + 'px ' + FONT; ctx.fillStyle = OK;
    ctx.textAlign = 'right'; ctx.textBaseline = 'alphabetic';
    ctx.fillText(Math.round(ph * 100) + '%', W - PAD, ry + LY.pctS * .38);
    ctx.shadowColor = 'transparent'; ctx.textAlign = 'left';

    // 只有「位置是估的」才提示：正常片子一个字都不加，别为异常情况常驻一行字
    var warn = '';
    if (D.segWhy === 'before' || D.segWhy === 'after') {
      warn = '⚠ 拍摄时间不在本次活动的时段内（差 ' + gapTxt(D.segGap) + '）· 位置为估算';
    } else if (D.segWhy === 'no_time') {
      warn = '⚠ 素材没有拍摄时间 · 位置为估算';
    }
    if (warn) {
      // 顶部日期下一行：底部每个像素都被数据占着，压上去必然打架
      ctx.textAlign = 'left'; ctx.font = '500 ' + (LY.dateS - 4) + 'px ' + FONT;
      ctx.fillStyle = 'rgba(255,196,120,.95)';
      ctx.shadowColor = 'rgba(0,0,0,.55)'; ctx.shadowBlur = 8;
      ctx.fillText(warn, PAD, LY.warnY);
      ctx.shadowColor = 'transparent';
    }
  }

  // 出不了画面时，把播放器的**真实状态**印在画面上。
  // 这一页已经两次「看不到任何内容」了，每次都是盲猜：这次把
  // readyState / networkState / 已缓冲 / duration / 错误码直接写出来，
  // 用户截一张图就等于给了一份诊断报告。
  function diag() {
    var NS = ['EMPTY', 'IDLE', 'LOADING', 'NO_SOURCE'];
    var buf = '0';
    try {
      buf = v.buffered.length
        ? v.buffered.end(v.buffered.length - 1).toFixed(1) : '0';
    } catch (e) {}
    return 'rs=' + v.readyState + ' ns=' + (NS[v.networkState] || v.networkState)
      + ' buf=' + buf + 's dur=' + (v.duration || 0).toFixed(1)
      + (v.error ? ' err=' + v.error.code : '')
      + (CLIP && CLIP.tc ? ' tc=' + CLIP.tc : '');
  }

  // 「要不要留边」：画布方向已经跟着素材走了（横拍→1920x1080，竖拍→1080x1920），
  // 同向素材直接铺满就行，不必再搞「模糊铺底 + contain」那套。只有素材比例和
  // 画布差得多（4:3、2.35:1 这类）才留边，否则会被裁掉一大块。
  function needBox(vw, vh) {
    if (!vw || !vh) return false;
    var va = vw / vh, ca = W / H;
    return Math.abs(va - ca) / ca > 0.12;
  }

  function paint(tv, panelOnly) {
    ctx.clearRect(0, 0, W, H);
    // 视频**不再画进 canvas**：安卓 WebView 里 drawImage(<video>) 可能整帧全黑
    // （用户 12:02 的截图就是这情况）。现在 canvas 是透明层，只叠 HUD，
    // 画面由下面的 <video> 元素自己显示 —— 合成器负责画，一定有画面。
    if (!panelOnly && !ready) {
      // 还没出画面时才铺一层底和提示，避免透明层压着黑底看不出状态
      ctx.fillStyle = 'rgba(12,23,38,.92)'; ctx.fillRect(0, 0, W, H);
      ctx.textAlign = 'center'; ctx.font = '500 30px ' + FONT;
      ctx.fillStyle = '#5C6C7C';
      ctx.fillText('视频加载中…', W / 2, H / 2 - 10);
      ctx.font = '400 20px ' + FONT; ctx.fillStyle = '#3E4C5C';
      ctx.fillText(diag(), W / 2, H / 2 + 34);
      ctx.textAlign = 'left';
    }
    shade();
    var tAct = tActOf(tv);
    drawTop(tAct); drawBottom(tAct); drawCard(tAct);
  }

  // ---- 播放 / 校准 -----------------------------------------------------
  function paintNow() {
    paint(playing ? v.currentTime : lastT);
    clockEl.textContent = mmss(playing ? v.currentTime : lastT) + ' / ' + mmss(CDUR);
    scrub.value = String(Math.round((playing ? v.currentTime : lastT) / CDUR * 1000));
  }
  var lastT = 0;
  function loop() {
    if (!playing) return;
    paint(v.currentTime);
    lastT = v.currentTime;
    clockEl.textContent = mmss(v.currentTime) + ' / ' + mmss(CDUR);
    scrub.value = String(Math.round(v.currentTime / CDUR * 1000));
    if (v.ended || v.currentTime >= CDUR - .03) { setPlaying(false); return; }
    raf = requestAnimationFrame(loop);
  }
  function setPlaying(on) {
    playing = on;
    btnPlay.textContent = on ? '暂停' : '播放';
    if (on) {
      if (v.currentTime >= CDUR - .05) v.currentTime = 0;
      v.play().catch(function () { setPlaying(false); });
      raf = requestAnimationFrame(loop);
    } else {
      v.pause();
      if (raf) cancelAnimationFrame(raf);
      raf = 0;
      paint(lastT);
    }
  }
  btnPlay.addEventListener('click', function () { setPlaying(!playing); });
  scrub.addEventListener('input', function () {
    var t = (+scrub.value / 1000) * CDUR;
    lastT = t;
    if (v.readyState >= 2) v.currentTime = t;
    paint(t);
  });
  offEl.addEventListener('input', function () {
    OFFSET = +offEl.value;
    offv.textContent = (OFFSET > 0 ? '+' : '') + OFFSET.toFixed(1) + 's';
    if (!playing) paint(lastT);
  });

  // ---- 导出 -----------------------------------------------------------
  function seekTo(t) {
    return new Promise(function (res) {
      var done = false;
      var fin = function () { if (!done) { done = true; v.removeEventListener('seeked', fin); res(); } };
      v.addEventListener('seeked', fin);
      v.currentTime = Math.max(0, Math.min(t, CDUR - 0.001));
      setTimeout(fin, 1200);              // 有些封装 seek 到同一点不触发 seeked
    });
  }
  function say(t, bad) { msg.textContent = t; msg.className = bad ? 'err' : ''; }
  // 量源视频的真实帧率（面板帧按它生成，叠加时 PTS 才对得齐）。
  // 静音播 0.7 秒数帧，再归到常见帧率；拿不到就返回 null（调用方用 25）。
  function measureFps() {
    return new Promise(function (res) {
      if (!v.requestVideoFrameCallback || !CLIP || !CLIP.src) { res(null); return; }
      var n = 0, t0 = null, stop = false;
      v.muted = true;
      seekTo(0).then(function () {
        function cb(now, meta) {
          if (stop) return;
          if (t0 === null) t0 = meta.mediaTime;
          n++;
          var dt = meta.mediaTime - t0;
          if (dt >= 0.7) {
            stop = true;
            try { v.pause(); } catch (e) {}
            var f = n / dt;
            var C = [23.976, 24, 25, 29.97, 30, 48, 50, 59.94, 60], best = C[0];
            for (var q = 1; q < C.length; q++) {
              if (Math.abs(C[q] - f) < Math.abs(best - f)) best = C[q];
            }
            res(Math.abs(best - f) <= 2.2 ? best : Math.max(10, Math.round(f)));
            return;
          }
          v.requestVideoFrameCallback(cb);
        }
        v.play().then(function () { v.requestVideoFrameCallback(cb); })
                .catch(function () { res(null); });
      });
    });
  }
  // ---- 导出：两条面板轨 → 服务端合成 -----------------------------------
  // 不在浏览器里合成了（取视频帧不可靠，见 `garmin_cn/vcompose.py`）。
  // 这里只出两条 H.264：颜色（黑底）和遮罩（灰度 = alpha），服务端
  // alphamerge + overlay 叠到原视频上，成片帧率就是原片的帧率。
  // **不用 WebP 图片序列**：1080×1920 一帧要 190ms 编码，40 秒的片子光编码
  // 就三分钟；H.264 走硬件编码器，同样的片子几秒钟、体积还小十倍。
  // 面板数据是 1Hz（轨迹/心率/配速每秒一个点），只有进度条要连续，
  // 所以 12fps 足够 —— 再高只是多画多传。
  var PANEL_FPS = 12;
  btnExp.addEventListener('click', async function () {
    if (btnExp.disabled) return;
    if (!CLIP || !CLIP.id) {
      say('这次活动还没有视频素材，先去「素材」加一段', true); return;
    }
    setPlaying(false);
    btnExp.disabled = true;
    try {
      if (typeof VideoEncoder === 'undefined') {
        say('这个浏览器不支持视频编码，换最新版 Chrome', true); return;
      }
      var mod;
      try { mod = await import('/app/static/mp4-muxer.mjs'); }
      catch (e) { say('编码组件没加载成功，检查网络后重试', true); return; }
      var pfps = PANEL_FPS;
      var n = Math.max(1, Math.round(CDUR * pfps));
      var durUs = Math.round(1e6 / pfps);
      var codec = null;
      var cands = ['avc1.640028', 'avc1.4D0028', 'avc1.42E01E'];
      for (var i = 0; i < cands.length && !codec; i++) {
        try {
          var r0 = await VideoEncoder.isConfigSupported(
            { codec: cands[i], width: W, height: H, bitrate: 4000000, framerate: pfps });
          if (r0 && r0.supported) codec = cands[i];
        } catch (e) {}
      }
      if (!codec) { say('这个设备没有可用的 H.264 编码器', true); return; }
      var cCv = document.createElement('canvas'); cCv.width = W; cCv.height = H;
      var mCv = document.createElement('canvas'); mCv.width = W; mCv.height = H;
      var cctx = cCv.getContext('2d'), mctx = mCv.getContext('2d');
      var tC = new mod.ArrayBufferTarget(), tM = new mod.ArrayBufferTarget();
      var muxC = new mod.Muxer({ target: tC, fastStart: 'in-memory',
        video: { codec: 'avc', width: W, height: H, frameRate: pfps } });
      var muxM = new mod.Muxer({ target: tM, fastStart: 'in-memory',
        video: { codec: 'avc', width: W, height: H, frameRate: pfps } });
      var bad = null;
      var encC = new VideoEncoder({
        output: function (c, m) { try { muxC.addVideoChunk(c, m); } catch (e) { bad = bad || e; } },
        error: function (e) { bad = bad || e; } });
      var encM = new VideoEncoder({
        output: function (c, m) { try { muxM.addVideoChunk(c, m); } catch (e) { bad = bad || e; } },
        error: function (e) { bad = bad || e; } });
      var cfg = { codec: codec, width: W, height: H, bitrate: 4000000, framerate: pfps };
      encC.configure(cfg); encM.configure(cfg);
      for (var k = 0; k < n && !bad; k++) {
        paint((k + 0.5) / pfps, true);        // true = 只画 HUD（透明底）
        // 颜色轨：黑底 + 面板，等价于「已经乘过 alpha 的颜色」
        cctx.fillStyle = '#000'; cctx.fillRect(0, 0, W, H);
        cctx.drawImage(cv, 0, 0);
        // 遮罩轨：同一张画面压成灰度（透明处黑、不透明处白）当 alpha
        mctx.fillStyle = '#000'; mctx.fillRect(0, 0, W, H);
        mctx.save();
        try { mctx.filter = 'brightness(0) invert(1)'; } catch (e) {}
        mctx.drawImage(cv, 0, 0);
        mctx.restore();
        var ts = Math.round(k * 1e6 / pfps);
        var f1 = new VideoFrame(cCv, { timestamp: ts, duration: durUs });
        var f2 = new VideoFrame(mCv, { timestamp: ts, duration: durUs });
        var key = k % (pfps * 2) === 0;
        encC.encode(f1, { keyFrame: key });
        encM.encode(f2, { keyFrame: key });
        f1.close(); f2.close();
        while ((encC.encodeQueueSize > 8 || encM.encodeQueueSize > 8) && !bad) {
          await new Promise(function (r) { setTimeout(r, 8); });
        }
        if ((k & 3) === 0) say('画面板 ' + Math.round((k + 1) * 100 / n) + '%');
      }
      try { await encC.flush(); } catch (e) { bad = bad || e; }
      try { await encM.flush(); } catch (e) { bad = bad || e; }
      try { encC.close(); } catch (e) {}
      try { encM.close(); } catch (e) {}
      if (bad) { say('编码失败：' + ((bad && bad.message) || bad), true); return; }
      muxC.finalize(); muxM.finalize();
      var cB = new Uint8Array(tC.buffer), mB = new Uint8Array(tM.buffer);
      var hC = new Uint8Array(4), hM = new Uint8Array(4);
      new DataView(hC.buffer).setUint32(0, cB.byteLength, true);
      new DataView(hM.buffer).setUint32(0, mB.byteLength, true);
      var body = new Blob([hC, cB, hM, mB]);
      say('上传面板（' + (body.size / 1048576).toFixed(1) + ' MB）…');
      var qs = '?clip=' + encodeURIComponent(CLIP.id) + '&w=' + W + '&h=' + H;
      var r = await fetch('/app/overlay/compose' + qs, {
        method: 'POST', body: body, credentials: 'same-origin'
      });
      if (!r.ok) {
        var txt = '';
        try { txt = await r.text(); } catch (e) {}
        var why = 'HTTP ' + r.status;
        try { why = (JSON.parse(txt) || {}).error || why; } catch (e) {}
        say('服务端合成失败：' + why, true);
        return;
      }
      say('服务器合成中…（30 秒的片子约 20–40 秒）');
      var out = await r.blob();
      var nm = String(D.title || 'runnercoach')
        .replace(/[\\/:*?"<>|\s]+/g, '-').slice(0, 40);
      var url = URL.createObjectURL(out);
      var a = document.createElement('a');
      a.href = url; a.download = nm + '-面板.mp4';
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(function () { URL.revokeObjectURL(url); }, 120000);
      say('已生成 ' + (out.size / 1048576).toFixed(1) + ' MB');
      paint(lastT);
    } catch (e) {
      say('导出失败：' + ((e && e.message) || e), true);
    } finally {
      btnExp.disabled = false;
    }
  });

  // ---- App 出片：逐帧贴图 → 画 HUD → 整幅 JPEG 交给原生编码 -------------
  // 视频帧由原生解码器抽好（`_frames/<run>/v/<k>.jpg`），浏览器只负责"把图
  // 贴上去 + 画 HUD"。这样面板和视频的帧率天然一致，也不存在"seek 之后
  // drawImage 还是上一帧"的问题。
  function loadFrame(k) {
    return new Promise(function (res) {
      var im = new Image();
      im.onload = function () { res(im); };
      im.onerror = function () { res(null); };
      im.src = FRAMES + k + '.jpg';
    });
  }
  function grabPng() {
    // 必须是 PNG：HUD 是**透明图层**，要交给原生编码器叠到原帧率的视频上。
    // JPEG 没有 alpha，用它就只能整帧合成 —— 那样视频帧率会被 HUD 带下去。
    // `toDataURL` 同步编码：离屏 WebView 里定时器会被节流、`toBlob` 可能
    // 迟迟不回调，整个导出会永久停在那一帧（回放出片踩过这个坑）。
    try {
      var s = cv.toDataURL('image/png');
      var m = /^data:image\/png;base64,(.*)$/.exec(s);
      if (!m) return null;
      var bin = atob(m[1]), u8 = new Uint8Array(bin.length);
      for (var k = 0; k < bin.length; k++) u8[k] = bin.charCodeAt(k);
      return new Blob([u8], { type: 'image/png' });
    } catch (e) { return null; }
  }
  async function postHud(i, blob) {
    if (!blob) return false;
    // `run` 由原生在 URL 上带进来：图层落到 `_frames/<run>/hud_*.png`，
    // 编码线程按帧号取（缺了就等，和视频帧的等待方式一样）。
    var run = '';
    try { run = new URLSearchParams(location.search).get('run') || ''; } catch (e) {}
    for (var k = 0; k < 3; k++) {
      var ac = new AbortController();
      var to = setTimeout(function () { ac.abort(); }, 8000);
      try {
        var r = await fetch('/__hud?i=' + i + (run ? '&run=' + run : ''),
                            { method: 'POST', body: blob, signal: ac.signal });
        clearTimeout(to);
        if (r && r.ok) return true;
      } catch (e) { clearTimeout(to); }
      await new Promise(function (r) { setTimeout(r, 120); });
    }
    return false;
  }
  async function runPanelExport() {
    if (!TOTAL) { say('面板帧数为 0', true); return; }
    // 只画 HUD（透明底）。视频帧由原生按**原片帧率**抽好、由编码器叠在下面，
    // 所以这里既不加载 `_frames/v/*.jpg`，也不做任何整帧合成。
    ready = false;
    var bad = 0, t0 = Date.now(), tPaint = 0, tPost = 0;
    for (var k = 0; k < TOTAL; k++) {
      var a = Date.now();
      paint(k / EXFPS, true);                 // true = 只画 HUD，透明底
      var blob = grabPng();
      tPaint += Date.now() - a;
      var c = Date.now();
      var ok = await postHud(k, blob);
      tPost += Date.now() - c;
      if (!ok && ++bad >= 20) {
        say('连续 ' + bad + ' 层 HUD 没送到，导出中断', true); return;
      }
      if (ok) bad = 0;
      if ((k & 15) === 0) say('画 HUD ' + Math.round((k + 1) * 100 / TOTAL) + '%');
    }
    var ms = Date.now() - t0;
    console.log('panel hud timing frames=' + TOTAL + ' total=' + ms + 'ms'
      + ' paint+png=' + Math.round(tPaint) + ' post=' + Math.round(tPost));
    say('已画 ' + TOTAL + ' 层 HUD（' + (ms / 1000).toFixed(1) + ' 秒）');
    try { await fetch('/__done?run=' + (new URLSearchParams(location.search).get('run') || ''),
                      { method: 'POST', body: '{}' }); } catch (e) {}
  }

  // ---- 启动 -----------------------------------------------------------
  if (EXP) {
    runPanelExport();
    return;                            // 出片模式不接视频元素
  }
  if (!CLIP || !CLIP.src) {
    say('这次活动还没有视频素材：先去「素材」加一段', true);
  } else if (CLIP.tc === 'doing') {
    say('这段视频正在转成 1080p（4K 大视频约 1–3 分钟），转完刷新这一页就能看');
  } else if (CLIP.tc === 'fail') {
    say('转码没成功：' + (CLIP.tcErr || '解码失败')
        + '。可以在相册里导成 H.264 再传一次', true);
  }
  if (CLIP && CLIP.src) {
    v.src = CLIP.src;
    try { v.load(); } catch (e) {}
    function gotFrame() {
      if (ready) return;
      ready = true;
      // 画布已经跟素材同向，直接 cover；只有比例差得多（4:3 等）才留边，
      // 否则会被裁掉一大块。和成片、和 service 端合成是同一条判断。
      try {
        v.style.objectFit = needBox(v.videoWidth, v.videoHeight) ? 'contain' : 'cover';
      } catch (e) {}
      if (!CDUR || CDUR < 0.2) CDUR = v.duration || 60;
      if (msg.className !== 'err') msg.textContent = '';
      // 为了逼出第一帧让它静音播过一下：没在播就把画面停回来
      if (!playing) v.pause();
      paint(lastT);
    }
    // **先花两个字节问一句「这个地址我到底拿得到吗」**。
    // 拿不到（303 → 登录页）就别让 `<video>` 反复重试：那是几十次请求/分钟、
    // 一帧都没有，用户只看到「视频加载中」，服务端日志里却"有请求"。
    // 用 `redirect:'manual'` 才看得见 303（默认会自动跟到登录页，拿到一张 HTML）。
    var authed = true;
    if (window.fetch) {
      fetch(CLIP.src, { method: 'GET', headers: { Range: 'bytes=0-1' },
                        credentials: 'include', redirect: 'manual' })
        .then(function (r) {
          if (r.type === 'opaqueredirect' || (r.status >= 300 && r.status < 400)) {
            authed = false;
            say('视频地址跳去了登录页：刷新一下页面、重新登录再看', true);
          } else if (r.status >= 400) {
            say('视频地址返回 ' + r.status + '，这段素材可能已被清理', true);
          }
        }).catch(function () {});
    }
    v.addEventListener('loadeddata', gotFrame);
    // 有的内核 `loadeddata` 会漏，但 `canplay` 一定会到（readyState 到 4）
    v.addEventListener('canplay', function () { if (v.readyState >= 2) gotFrame(); });
    // **兜底通道：整段 fetch 成 blob 再播。**
    // 已经是 h264 + faststart 了还是「元数据有、画面没有」，那就不是编码问题，
    // 而是这个内核/中间代理不肯按 Range 取媒体数据（夸克这类浏览器的「省流」
    // 会把媒体请求截走，日志里看不到失败、`buffered` 一直空）。blob 地址没有
    // Range 语义，一次取完就全在内存里，绕开这整类问题；素材转完只有十几 MB。
    var blobTried = false, objUrl = '';
    function viaBlob() {
      if (blobTried || ready || !authed) return;
      blobTried = true;
      if (!window.fetch || !CLIP || !CLIP.src) return;
      say('直连取不到画面，改成整段下载…');
      fetch(CLIP.src, { credentials: 'same-origin' }).then(function (r) {
        // 会话过期时这个地址会 303 去登录页：跟过去拿到一张 HTML，`r.ok` 仍是
        // true，最后只会表现成"视频还是黑的"。这里直接认出来。
        if (r.redirected && String(r.url || '').indexOf('/app/login') >= 0) {
          throw new Error('登录已过期，刷新页面重登');
        }
        if (!r.ok) throw new Error('HTTP ' + r.status);
        var total = +(r.headers.get('content-length') || 0), got = 0, chunks = [];
        if (!r.body || !r.body.getReader) return r.blob();
        var rd = r.body.getReader();
        return (function pump() {
          return rd.read().then(function (st) {
            if (st.done) return new Blob(chunks, { type: 'video/mp4' });
            chunks.push(st.value); got += st.value.length;
            if (total) say('下载素材 ' + Math.round(got / total * 100) + '%');
            return pump();
          });
        })();
      }).then(function (b) {
        if (ready) return;
        objUrl = URL.createObjectURL(b);
        v.src = objUrl;
        try { v.load(); } catch (e) {}
        var pr = v.play();
        if (pr && pr.catch) pr.catch(function () {});
      }).catch(function (e) {
        say('素材下载失败：' + ((e && e.message) || e), true);
      });
    }
    // **安卓上 `preload="auto"` 会被降级成 metadata**（蜂窝网络下 Chrome/夸克
    // 只取 moov 不取画面），于是 `buffered` 一直是空、`loadeddata` 永不触发：
    // 元数据（时长/宽高）都有，就是没有一帧。用户看到的就是这一页的黑屏 +
    // 「视频加载中」。所以这里主动静音 `play()` 一下——muted 不需要手势，
    // 播放一开始浏览器就必须取数据，出帧后 `gotFrame` 再把它停住。
    var kicks = 0;
    (function kick() {
      if (ready || !authed) return;
      if (kicks >= 2) { viaBlob(); return; }   // 直连 5 秒还不出帧 → 换通道
      kicks++;
      var pr = v.play();
      if (pr && pr.catch) pr.catch(function () {});
      setTimeout(kick, 2500);
    })();
    v.addEventListener('error', function () {
      if (!ready && !blobTried) { viaBlob(); return; }   // 报错了先换 blob 再下结论
      var e = v.error;
      say('视频读不出来（' + (e ? 'code ' + e.code : '未知') + '）'
          + '：文件可能被清理，或这个浏览器解不了这段编码', true);
    });
    // 大文件 + HEVC 是这一页最常见的两堵墙：moov 在末尾的视频要**下完**才出第一帧，
    // HEVC 还有浏览器解不了的问题。两者都表现为「一直转圈、像没导入」，
    // 所以要给进度和一句能照做的话，而不是干等。
    v.addEventListener('progress', function () {
      if (ready) return;
      try {
        var b = v.buffered;
        if (b.length && v.duration) {
          var pc = Math.round(b.end(b.length - 1) / v.duration * 100);
          say('视频加载中 ' + Math.min(99, pc) + '%（这个文件要先下完才能播）');
        }
      } catch (e) {}
    });
    setTimeout(function () {
      if (ready) return;
      // 20 秒还没出画面：先看转码状态——「还在转」和「转挂了」是两句不同的
      // 话，别让用户去相册里瞎折腾（2026-11-29 那次就是转码根本没跑起来，
      // 页面只说「可能是 HEVC」，用户只能反复重传）。
      if (CLIP && CLIP.tc === 'doing') {
        say('还在转 1080p：4K 大视频要 1–3 分钟，转完刷新这一页', false);
      } else if (CLIP && CLIP.tc === 'fail') {
        say('转码失败：' + (CLIP.tcErr || '解码失败'), true);
      } else {
        say('还没解出画面：可能是 HEVC(H.265) 或文件过大。'
            + '先在相册里导成 H.264 再上传，或者换用 Safari 打开', true);
      }
    }, 20000);
  }
  var pk = document.getElementById('pick');
  if (pk) pk.addEventListener('change', function () {
    var q = new URLSearchParams(location.search);
    q.set('clip', pk.value);
    location.search = q.toString();
  });
  lastT = 0;
  paint(0);
  clockEl.textContent = '0:00 / ' + mmss(CDUR);
})();
</script></body></html>"""


def page(aid: str, clip_id: str = "", back: str = "/app", web: bool = True,
         export: bool = False, total: int = 0, fps: int = 30,
         frames_url: str = "", offset: float = 0.0) -> str:
    """render() 的壳：把 CSS 一起塞进去。"""
    return render(aid, clip_id, back=back, web=web, export=export,
                  total=total, fps=fps, frames_url=frames_url, offset=offset) \
        .replace("__CSS__", _CSS)

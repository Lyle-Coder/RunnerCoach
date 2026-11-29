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
CARD_W, CARD_H = 560, 110          # 进度条卡片里的迷你轨迹框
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
    """把经纬度投影到 bw×bh 的框里，**按主轴旋转**再等比铺满。

    为什么必须旋转：往返跑/环线在几何上是一条细长线，直接等比塞进框里，尺寸
    由**短边**决定 → 缩成一小撮，进度完全看不出来。转到主轴水平之后，
    「进度」就变成「从左往右」，和进度条这个隐喻一致。
    """
    if not track:
        return []
    lat0 = sum(p[0] for p in track) / len(track)
    k = math.cos(math.radians(lat0))
    xs = [p[1] * k for p in track]
    ys = [-p[0] for p in track]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    dx = [x - mx for x in xs]
    dy = [y - my for y in ys]
    sxx = sum(a * a for a in dx)
    syy = sum(b * b for b in dy)
    sxy = sum(a * b for a, b in zip(dx, dy))
    theta = 0.5 * math.atan2(2 * sxy, sxx - syy)
    ct, st = math.cos(-theta), math.sin(-theta)
    rx = [a * ct - b * st for a, b in zip(dx, dy)]
    ry = [a * st + b * ct for a, b in zip(dx, dy)]
    if (max(ry) - min(ry)) > (max(rx) - min(rx)):     # 主轴转到 x 上
        rx, ry = ry, [-x for x in rx]
    if rx[-1] < rx[0]:                                # 终点在左 → 整体镜像
        rx = [-x for x in rx]
    minx, maxx, miny, maxy = min(rx), max(rx), min(ry), max(ry)
    s = min(bw / max(1e-9, maxx - minx), bh / max(1e-9, maxy - miny))
    ox = (bw - (maxx - minx) * s) / 2
    oy = (bh - (maxy - miny) * s) / 2
    return [[round((x - minx) * s + ox, 1), round((y - miny) * s + oy, 1)]
            for x, y in zip(rx, ry)]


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
    """选一段视频。给了 id 就用它，否则挑「有拍摄时间、文件还在」的第一段。"""
    vids = [c for c in clips
            if (c.get("kind") or "").lower() != "image" and c.get("exists")]
    if not vids:
        return None
    if want:
        for c in vids:
            if str(c.get("id") or "") == want:
                return c
    with_t = [c for c in vids if c.get("t_utc")]
    return (with_t or vids)[0]


def load(aid: str) -> tuple[dict, dict] | None:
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
    dur = _f(row.get("duration_s"))
    total = _f(row.get("distance_m"))

    # 视频在整场里的区间（秒）。没有拍摄时间就摆在正中，页面会标「位置为估算」。
    approx = False
    seg_why = ""
    seg_gap = 0.0
    # 起点必须用 `route.t0`（UTC 毫秒）。`start_ts` 存的是**本地时间**字符串，
    # 按 UTC 解析会差出 8 小时 —— 视频区间直接跑到活动外面去（2026-11-29 踩的）。
    base = _f(rt.get("t0"), 0.0) / 1000.0
    if clip and clip.get("t_utc") and base > 0:
        t_a = _utc_sec(clip["t_utc"]) - base
        if t_a < -30 or t_a > dur + 30:
            # 不在本次活动时段内：如实说差多少，别默默居中让人以为对上了
            seg_gap = t_a - min(max(t_a, 0.0), dur)
            seg_why = "before" if t_a < 0 else "after"
            t_a, approx = dur / 2 - 120, True
    else:
        seg_why = "no_time"
        t_a, approx = dur / 2 - 120, True
    c_dur = _f(clip_dur) or _f((clip or {}).get("dur")) or 60.0

    wx = detail.get("weather") or {}
    return {
        "aid": aid, "w": W, "h": H,
        "title": row.get("name") or "跑步",
        "date": str(row.get("date") or ""),
        "start": start_ts,
        "dateLabel": _date_label(str(row.get("date") or ""), t_start),
        "dur": round(dur, 1), "dist": round(total, 1),
        "t": rt["t"], "d": rt["d"], "hr": rt["hr"], "v": rt["v"], "cad": cad,
        "track": project(track, CARD_W, CARD_H),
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
#stage{position:fixed;inset:0;display:flex;align-items:center;
  justify-content:center;overflow:hidden}
/* canvas 是替换元素，固有宽度 1080 会被 flex 的 `min-width:auto` 当成最小尺寸，
   于是不管 width 设多少都会被顶回 1080 → 右边整块被切（HUD 的 ℃ 和 % 都在外面）。 */
#cv{display:block;background:#0A1424;min-width:0;min-height:0;
  max-width:100%;max-height:100%;flex:0 0 auto}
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


def render(aid: str, clip_id: str = "", back: str = "/app", web: bool = True) -> str:
    """整页 HTML。数据在这里算完内联，页面不再请求任何接口。"""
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
                .replace("__TITLE__", str(data.get("title") or "视频面板"))


_HTML = r"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>__TITLE__ · 视频面板</title><style>__CSS__</style></head><body>
<div id="top"><a href="__BACK__">‹ 返回</a><b>__TITLE__</b></div>
<div id="stage"><canvas id="cv" width="1080" height="1920"></canvas></div>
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
<video id="v" playsinline muted preload="auto" style="position:fixed;left:-4px;top:-4px;
  width:2px;height:2px;opacity:.01;pointer-events:none;z-index:-1"></video>
<script>
(function () {
  var D = __DATA__;
  var W = D.w, H = D.h;
  var FONT = '"Microsoft YaHei UI","PingFang SC","Segoe UI",system-ui,sans-serif';
  var ACCENT = '#34D399', SEGD = '#1E8C63';
  var cv = document.getElementById('cv'), ctx = cv.getContext('2d');
  var v = document.getElementById('v');
  var btnPlay = document.getElementById('play');
  var scrub = document.getElementById('scrub');
  var offEl = document.getElementById('off'), offv = document.getElementById('offv');
  var msg = document.getElementById('msg');
  var btnExp = document.getElementById('export');
  var clockEl = document.getElementById('clock');

  // 版式常量：必须和 Python 侧的 `PAD` / `CARD_W` / `CARD_H` 一致。
  // 曾经只写了 Python 那三个，JS 里第一次 fillText 就 ReferenceError——
  // 视频画出来了、HUD 一行都没有，看着像"面板没做"。
  var PAD = 62, CARD_W = 560, CARD_H = 110;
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
    cv.style.width = Math.floor(W * sc) + 'px';
    cv.style.height = Math.floor(H * sc) + 'px';
    stageEl.style.paddingTop = topH + 'px';
    stageEl.style.paddingBottom = barH + 'px';
  }
  window.addEventListener('resize', fit);
  window.addEventListener('orientationchange', fit);
  fit();
  setTimeout(fit, 60);

  var OFFSET = 0;                 // 校准偏移（秒）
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
  function shade() {
    var g = ctx.createLinearGradient(0, 0, 0, 420);
    g.addColorStop(0, 'rgba(4,10,18,.72)'); g.addColorStop(.55, 'rgba(4,10,18,.26)');
    g.addColorStop(1, 'rgba(4,10,18,0)');
    ctx.fillStyle = g; ctx.fillRect(0, 0, W, 420);
    var g2 = ctx.createLinearGradient(0, H * .48, 0, H);
    g2.addColorStop(0, 'rgba(4,10,18,0)'); g2.addColorStop(.45, 'rgba(4,10,18,.62)');
    g2.addColorStop(1, 'rgba(4,10,18,.93)');
    ctx.fillStyle = g2; ctx.fillRect(0, H * .48, W, H * .52);
    var g3 = ctx.createRadialGradient(W / 2, H * .42, W * .32, W / 2, H * .42, W * .92);
    g3.addColorStop(0, 'rgba(0,0,0,0)'); g3.addColorStop(1, 'rgba(0,0,0,.46)');
    ctx.fillStyle = g3; ctx.fillRect(0, 0, W, H);
  }
  function drawTop(tAct) {
    ctx.textAlign = 'left'; ctx.textBaseline = 'alphabetic';
    ctx.shadowColor = 'rgba(0,0,0,.62)'; ctx.shadowBlur = 20;
    ctx.font = '700 58px ' + FONT; ctx.fillStyle = '#F4F8FC';
    ctx.fillText(hhmmss(T0 + tAct), PAD, 132);
    ctx.font = '400 25px ' + FONT; ctx.fillStyle = '#AFC0D0';
    ctx.fillText(D.dateLabel, PAD, 176);
    var wx = D.weather;
    if (wx && wx.temp != null) {
      ctx.textAlign = 'right';
      ctx.font = '700 56px ' + FONT; ctx.fillStyle = '#F4F8FC';
      var tt = Math.round(wx.temp) + '℃';
      ctx.fillText(tt, W - PAD, 132);
      var tw = ctx.measureText(tt).width;
      if (wx.text) {
        ctx.font = '600 27px ' + FONT; ctx.fillStyle = '#DAE6F1';
        ctx.fillText(wx.text, W - PAD - tw - 12, 132);
      }
      ctx.font = '400 24px ' + FONT; ctx.fillStyle = '#AFC0D0';
      var bits = [];
      if (wx.wind != null) bits.push('风 ' + Math.round(wx.wind) + ' m/s');
      if (wx.hum != null) bits.push('湿度 ' + Math.round(wx.hum) + '%');
      if (bits.length) ctx.fillText(bits.join(' · '), W - PAD, 176);
    }
    ctx.shadowColor = 'transparent';
  }
  function drawBottom(tAct) {
    var s = sample(tAct);
    var total = D.dist, durAll = D.dur;
    ctx.textAlign = 'left'; ctx.textBaseline = 'alphabetic';
    // 距离
    ctx.shadowColor = 'rgba(0,0,0,.5)'; ctx.shadowBlur = 26;
    ctx.font = '700 132px ' + FONT; ctx.fillStyle = '#fff';
    var kmTxt = (s.dist / 1000).toFixed(2);
    ctx.fillText(kmTxt, PAD, 1564);
    var kw = ctx.measureText(kmTxt).width;
    ctx.font = '600 36px ' + FONT; ctx.fillStyle = '#AFC0D0';
    ctx.fillText('km', PAD + kw + 11, 1564);
    // 用时 / 全程
    ctx.textAlign = 'right'; ctx.font = '500 25px ' + FONT; ctx.fillStyle = '#9BABBB';
    ctx.fillText('用时 ' + hhmmss(tAct) + ' · 全程 ' + hhmmss(durAll), W - PAD, 1558);
    // 三格
    var cells = [
      ['配速', fmtPace(s.pace), '/km', '#E9EFF6'],
      ['心率', s.hr ? String(s.hr) : '—', 'bpm', '#FF7A6B'],
      ['步频', s.cad ? String(s.cad) : '—', 'spm', '#E9EFF6'],
    ];
    ctx.textAlign = 'left';
    var xs = [PAD, PAD + 236, PAD + 472];
    for (var i = 0; i < cells.length; i++) {
      var c = cells[i], x = xs[i];
      if (i) {
        ctx.fillStyle = 'rgba(255,255,255,.17)';
        ctx.fillRect(x - 30, 1612, 1, 62);
      }
      ctx.font = '500 23px ' + FONT; ctx.fillStyle = '#8E9EAF';
      ctx.fillText(c[0], x, 1628);
      ctx.font = '700 54px ' + FONT; ctx.fillStyle = c[3];
      ctx.fillText(c[1], x, 1680);
      var vw = ctx.measureText(c[1]).width;
      if (c[2]) {
        ctx.font = '500 23px ' + FONT; ctx.fillStyle = '#93A1B0';
        ctx.fillText(c[2], x + vw + 9, 1680);
      }
    }
    ctx.shadowColor = 'transparent';
  }
  function polyPath(pts) {
    ctx.beginPath();
    for (var i = 0; i < pts.length; i++) {
      if (i) ctx.lineTo(pts[i][0], pts[i][1]); else ctx.moveTo(pts[i][0], pts[i][1]);
    }
  }
  function drawCard(tAct) {
    var x = PAD, y = 1700, w = W - PAD * 2, h = 156;
    ctx.save();
    ctx.shadowColor = 'rgba(0,0,0,.45)'; ctx.shadowBlur = 40; ctx.shadowOffsetY = 14;
    roundRect(x, y, w, h, 24); ctx.fillStyle = 'rgba(8,16,28,.52)'; ctx.fill();
    ctx.restore();
    roundRect(x, y, w, h, 24);
    ctx.strokeStyle = 'rgba(255,255,255,.11)'; ctx.lineWidth = 1.5; ctx.stroke();

    var tx = x + 24, ty = y + 15;
    ctx.save();
    ctx.beginPath(); ctx.rect(tx, ty, CARD_W, CARD_H); ctx.clip();
    ctx.translate(tx, ty);
    // ① 整场轨迹
    ctx.strokeStyle = 'rgba(255,255,255,.34)'; ctx.lineWidth = 3.2;
    ctx.lineJoin = 'round'; ctx.lineCap = 'round';
    polyPath(D.track); ctx.stroke();
    // ② 本段覆盖（暗绿粗带）
    var a0 = SEGA, a1 = SEGA + Math.max(CDUR, 1);
    // 拍摄之前跑过的那些公里**也是已完成的**：亮绿要从起点一直画到「本段已
    // 播到的地方」。只画 `tt >= a0` 的话，前面那段留在灰色，看着像没跑完。
    var doneT = Math.max(a0, Math.min(tAct, a1));
    var segPts = [], donePts = [], cur = null;
    for (var i = 0; i < T.length; i++) {
      var tt = T[i], p = D.track[i];
      if (tt >= a0 && tt <= a1) segPts.push(p);
      if (tt <= doneT) { donePts.push(p); if (tt <= tAct) cur = p; }
    }
    if (segPts.length > 1) {
      ctx.strokeStyle = SEGD; ctx.lineWidth = 13;
      polyPath(segPts); ctx.stroke();
    }
    // ③ 已播放（亮绿 + glow）
    if (donePts.length > 1) {
      ctx.save();
      ctx.shadowColor = 'rgba(52,211,153,.9)'; ctx.shadowBlur = 10;
      ctx.strokeStyle = ACCENT; ctx.lineWidth = 4.4;
      polyPath(donePts); ctx.stroke();
      ctx.restore();
    }
    // ③.5 本段起止小方块
    if (segPts.length) {
      ctx.fillStyle = '#0A1424'; ctx.strokeStyle = 'rgba(52,211,153,.9)';
      ctx.lineWidth = 2.2;
      [segPts[0], segPts[segPts.length - 1]].forEach(function (q) {
        ctx.beginPath(); ctx.arc(q[0], q[1], 3.6, 0, 6.2832); ctx.fill(); ctx.stroke();
      });
    }
    // ④ 播放头
    if (cur) {
      ctx.beginPath(); ctx.arc(cur[0], cur[1], 17, 0, 6.2832);
      ctx.fillStyle = 'rgba(52,211,153,.24)'; ctx.fill();
      ctx.beginPath(); ctx.arc(cur[0], cur[1], 8, 0, 6.2832);
      ctx.fillStyle = '#fff'; ctx.fill();
      ctx.strokeStyle = ACCENT; ctx.lineWidth = 2.4; ctx.stroke();
    }
    ctx.restore();

    // 整场线性尺：10 分钟片段只占 45 km 的 4%，光看轨迹就是一个小点
    var ry = ty + CARD_H + 10, rw = CARD_W;
    ctx.fillStyle = 'rgba(255,255,255,.18)';
    roundRect(tx, ry, rw, 6, 3); ctx.fill();
    var p0 = Math.max(0, Math.min(1, a0 / D.dur));
    var p1 = Math.max(0, Math.min(1, (a0 + Math.max(CDUR, 1)) / D.dur));
    ctx.save();
    ctx.shadowColor = 'rgba(52,211,153,.65)'; ctx.shadowBlur = 10;
    ctx.fillStyle = ACCENT;
    roundRect(tx + rw * p0, ry, Math.max(4, rw * (p1 - p0)), 6, 3); ctx.fill();
    ctx.restore();
    var ph = Math.max(0, Math.min(1, tAct / D.dur));
    ctx.fillStyle = '#fff';
    ctx.fillRect(tx + rw * ph - 1.5, ry - 3, 3, 12);

    // 右侧：整场百分比
    var pct = Math.round(Math.max(0, Math.min(1, tAct / D.dur)) * 100);
    ctx.textAlign = 'right';
    ctx.font = '700 66px ' + FONT; ctx.fillStyle = ACCENT;
    ctx.fillText(String(pct), x + w - 24, y + 76);
    var pw = ctx.measureText(String(pct)).width;
    ctx.font = '600 28px ' + FONT; ctx.fillStyle = '#8EE7C4';
    ctx.fillText('%', x + w - 24 + pw - ctx.measureText('%').width + 6, y + 76);
    ctx.font = '500 24px ' + FONT; ctx.fillStyle = '#A5B4C4';
    ctx.fillText((sample(tAct).dist / 1000).toFixed(2) + ' / ' + (D.dist / 1000).toFixed(2) + ' km',
                 x + w - 24, y + 112);

    // 卡片下方一行：本段区间
    ctx.textAlign = 'left'; ctx.font = '400 19px ' + FONT; ctx.fillStyle = '#64727F';
    var da = sample(a0).dist / 1000, db = sample(a0 + CDUR).dist / 1000;
    var tip = '';
    if (D.segWhy === 'before' || D.segWhy === 'after') {
      tip = ' · 不在本次活动的时段内（相差 ' + gapTxt(D.segGap) + '），位置为估算';
    } else if (D.segWhy === 'no_time') {
      tip = ' · 文件里没有拍摄时间，位置为估算';
    }
    ctx.fillText('本段视频 ' + da.toFixed(2) + '–' + db.toFixed(2) + ' km · ' + mmss(CDUR) +
      '（全程 ' + Math.round(p0 * 100) + '%–' + Math.round(p1 * 100) + '%）' + tip,
      PAD, 1894);
    ctx.textAlign = 'right'; ctx.fillStyle = '#4E5A68'; ctx.font = '400 18px ' + FONT;
    ctx.fillText('地图数据 © 高德地图', W - PAD, 1894);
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

  // 视频铺满：竖屏素材照旧 cover 裁满；**横屏素材不能再左右裁**——
  // 1920x1080 塞进 1080x1920 的 cover 会砍掉两侧 70% 的画面（用户直接说
  // 「横屏视频被左右裁」）。改成「模糊放大铺底 + 完整画面 contain 居中」，
  // 上下留的边由铺底补上，看着像正常的竖版成片，而不是被裁过的。
  function drawVideo() {
    var vw = v.videoWidth || 1080, vh = v.videoHeight || 1920;
    var cover = Math.max(W / vw, H / vh);
    if (vw / vh > 1.05) {
      ctx.save();
      try { ctx.filter = 'blur(26px)'; } catch (e) {}
      ctx.globalAlpha = .9;
      ctx.drawImage(v, (W - vw * cover) / 2, (H - vh * cover) / 2,
                    vw * cover, vh * cover);
      ctx.restore();
      ctx.fillStyle = 'rgba(6,12,20,.46)'; ctx.fillRect(0, 0, W, H);
      var fit = Math.min(W / vw, H / vh);
      ctx.drawImage(v, (W - vw * fit) / 2, (H - vh * fit) / 2, vw * fit, vh * fit);
      return;
    }
    ctx.drawImage(v, (W - vw * cover) / 2, (H - vh * cover) / 2,
                  vw * cover, vh * cover);
  }

  function paint(tv) {
    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = '#0A1424'; ctx.fillRect(0, 0, W, H);
    if (ready) {
      drawVideo();
    } else {
      // 还没解出第一帧：给个能看的底，别让人对着黑屏调校准
      ctx.fillStyle = '#0C1726'; ctx.fillRect(0, 0, W, H);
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
  btnExp.addEventListener('click', async function () {
    if (btnExp.disabled) return;
    if (!CLIP || !CLIP.src) { say('这次活动还没有视频素材，先去「素材」加一段', true); return; }
    if (typeof VideoEncoder === 'undefined') {
      say('这个浏览器不支持视频编码，换最新版 Chrome', true); return;
    }
    if (CDUR > 300 && !confirm('这段视频 ' + mmss(CDUR) + '，导出要按原速播一遍'
        + '（约 ' + Math.round(CDUR / 60) + ' 分钟），继续？')) return;
    var mod;
    try { mod = await import('/app/static/mp4-muxer.mjs'); }
    catch (e) { say('编码组件没加载成功，检查网络后重试', true); return; }
    setPlaying(false);
    btnExp.disabled = true;
    // ---- 帧率：跟源视频走 ----------------------------------------------
    // 以前固定 30fps + 「按 1/30 秒 seek 一次」，两处都错：
    //   * 源是 24.9fps（手机常见值）时，30 次采样里有几次落在同一帧上 → 卡顿；
    //   * `currentTime = t` 只能落到最近的解码位置，重复帧更多。
    // 用户看到的就是「网页上很顺，导出来一顿一顿、像帧率不够」。
    // 现在先量一次真实帧率，再按 `requestVideoFrameCallback` 逐帧抓，
    // 时间戳直接用解码器给的 `mediaTime`。
    var bps = 6000000;
    var fps = 30;
    var useRVFC = typeof v.requestVideoFrameCallback === 'function';
    if (useRVFC) {
      try {
        v.muted = true;
        await seekTo(0);
        // 量帧率本身也可能卡住（省电模式/后台标签里不给帧回调），
        // 所以给 3.5 秒上限：量不出来就当 rVFC 不可用，直接走逐帧模式。
        fps = await Promise.race([
          new Promise(function (res) {
            var n = 0, t0 = null, stop = false;
            function cb(now, meta) {
              if (stop) return;
              if (t0 === null) t0 = meta.mediaTime;
              n++;
              var dt = meta.mediaTime - t0;
              if (dt >= 0.7) {
                stop = true;
                try { v.pause(); } catch (e) {}
                var f = n / dt;
                // 归到常见帧率：测量差 ±1 帧很正常，不归就会被写成 24.6 这种值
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
          }),
          new Promise(function (res) { setTimeout(function () { res(null); }, 3500); })
        ]);
      } catch (e) { fps = null; }
      if (fps == null) { fps = 30; useRVFC = false; }
      try { v.pause(); await seekTo(0); } catch (e) {}
    }
    var codec = null;
    var cands = ['avc1.640028', 'avc1.4D0028', 'avc1.42E01E'];
    for (var i = 0; i < cands.length && !codec; i++) {
      try {
        var r = await VideoEncoder.isConfigSupported(
          { codec: cands[i], width: W, height: H, bitrate: bps, framerate: fps });
        if (r && r.supported) codec = cands[i];
      } catch (e) {}
    }
    if (!codec) { say('这个设备没有可用的 H.264 编码器', true); btnExp.disabled = false; return; }
    // ---- 原声 ---------------------------------------------------------
    // 只导画面是不完整的：跑步视频里的呼吸/环境音本身就是内容。
    // 路径：fetch 原文件 → decodeAudioData 解成 PCM → AudioEncoder(AAC) →
    // 和画面一起交给 mp4-muxer。解不出音轨（不少手机竖拍没音轨）就静默跳过，
    // 不能因为没声音让整个导出失败。
    var aInfo = null, audioCodec = null;
    try {
      var ab = await (await fetch(CLIP.src, { credentials: 'same-origin' })).arrayBuffer();
      var AC = window.AudioContext || window.webkitAudioContext;
      var ac = new AC();
      var abuf = await new Promise(function (res, rej) {
        ac.decodeAudioData(ab, res, rej);
      });
      try { ac.close(); } catch (e) {}
      if (abuf && abuf.numberOfChannels > 0 && abuf.length > 0) {
        aInfo = { buf: abuf, sr: abuf.sampleRate,
                  ch: Math.min(2, abuf.numberOfChannels) };
      }
    } catch (e) { aInfo = null; }
    if (aInfo && typeof AudioEncoder !== 'undefined') {
      try {
        var ar = await AudioEncoder.isConfigSupported({
          codec: 'mp4a.40.2', sampleRate: aInfo.sr,
          numberOfChannels: aInfo.ch, bitrate: 128000 });
        if (ar && ar.supported) audioCodec = 'mp4a.40.2';
      } catch (e) {}
    }
    var total = Math.max(1, Math.round(CDUR * fps));
    var target = new mod.ArrayBufferTarget();
    var muxOpts = {
      target: target, fastStart: 'in-memory',
      video: { codec: 'avc', width: W, height: H, frameRate: fps }
    };
    if (audioCodec) {
      muxOpts.audio = { codec: 'aac', sampleRate: aInfo.sr,
                        numberOfChannels: aInfo.ch };
    }
    var muxer = new mod.Muxer(muxOpts);
    var bad = null;
    var enc = new VideoEncoder({
      output: function (c, meta) { try { muxer.addVideoChunk(c, meta); } catch (e) { bad = bad || e; } },
      error: function (e) { bad = bad || e; }
    });
    enc.configure({ codec: codec, width: W, height: H, bitrate: bps, framerate: fps });

    // 音频按「每片 1024 帧」往前推，跟着画面进度喂——交错着交给 muxer，
    // 时间戳各自独立，最后再 flush。全量先编完也行，但交错更省内存、也
    // 不会让某一轨在一段时间里完全没有样本。
    var aenc = null, aPos = 0, aCh0 = null, aCh1 = null, aEnd = 0;
    if (audioCodec) {
      aenc = new AudioEncoder({
        output: function (c, meta) { try { muxer.addAudioChunk(c, meta); } catch (e) { bad = bad || e; } },
        error: function (e) { bad = bad || e; }
      });
      aenc.configure({ codec: audioCodec, sampleRate: aInfo.sr,
                       numberOfChannels: aInfo.ch, bitrate: 128000 });
      aCh0 = aInfo.buf.getChannelData(0);
      aCh1 = aInfo.ch > 1 ? aInfo.buf.getChannelData(1) : null;
      aEnd = Math.min(aInfo.buf.length, Math.ceil(CDUR * aInfo.sr));
    }
    async function feedAudio(untilSec) {
      if (!aenc) return;
      var until = Math.min(aEnd, Math.ceil(untilSec * aInfo.sr));
      while (aPos < until && !bad) {
        var nF = Math.min(1024, until - aPos);
        var pcm = new Float32Array(nF * aInfo.ch);
        pcm.set(aCh0.subarray(aPos, aPos + nF), 0);
        if (aCh1) pcm.set(aCh1.subarray(aPos, aPos + nF), nF);
        var ad = new AudioData({
          format: 'f32-planar', sampleRate: aInfo.sr, numberOfFrames: nF,
          numberOfChannels: aInfo.ch,
          timestamp: Math.round(aPos * 1e6 / aInfo.sr), data: pcm });
        aenc.encode(ad);
        ad.close();
        aPos += nF;
        if (aenc.encodeQueueSize > 24) {
          await new Promise(function (r) { setTimeout(r, 5); });
        }
      }
    }

    var lastTs = -1, frames = 0, durUs = Math.round(1e6 / fps);
    // 兜底通道：逐帧 seek。慢、可能有重复帧，但一定能出片——rVFC 走不通时用它。
    async function seekCapture() {
      for (var k = 0; k < total && !bad; k++) {
        await seekTo(k / fps);
        paint(k / fps);
        var ts2 = Math.round(k * 1e6 / fps);
        if (ts2 <= lastTs) ts2 = lastTs + 1;
        var f2 = new VideoFrame(cv, { timestamp: ts2, duration: durUs });
        frames++;
        enc.encode(f2, { keyFrame: frames % Math.max(1, Math.round(fps * 2)) === 1 });
        f2.close();
        lastTs = ts2;
        await feedAudio((k + 1) / fps);
        var t0 = 0;
        while (enc.encodeQueueSize > 6 && !bad) {
          if (!t0) t0 = Date.now();
          if (Date.now() - t0 > 8000) { bad = new Error('编码器卡住了'); break; }
          await new Promise(function (r) { setTimeout(r, 10); });
        }
        if ((k & 7) === 0) say('编码中 ' + Math.round((k + 1) * 100 / total) + '%');
      }
    }
    var stalled = false;
    if (useRVFC) {
      // 音频另开一路按真实播放位置推进：rVFC 回调里不能 await（会丢帧）
      var aBusy = false;
      var aTimer = setInterval(function () {
        if (aBusy || bad) return;
        aBusy = true;
        Promise.resolve(feedAudio(v.currentTime)).catch(function () {})
          .then(function () { aBusy = false; });
      }, 100);
      var stop = false, lastCb = Date.now(), watch = 0;
      await new Promise(function (resolve) {
        // 看门狗：某些内核播放时不给 rVFC 回调（省电模式/后台标签）。
        // 4 秒一帧都没来就当抓帧不可用，退到逐帧模式，别让用户拿到空文件。
        watch = setInterval(function () {
          if (stop) { clearInterval(watch); return; }
          if (Date.now() - lastCb > 4000) {
            clearInterval(watch); stalled = true; stop = true;
            try { v.pause(); } catch (e) {}
            resolve();
          }
        }, 800);
        function step(now, meta) {
          if (stop) return;
          lastCb = Date.now();
          if (bad) { stop = true; resolve(); return; }
          var mt = (meta && typeof meta.mediaTime === 'number')
            ? meta.mediaTime : v.currentTime;
          if (mt >= CDUR - 0.002) { stop = true; resolve(); return; }
          paint(mt);
          var ts = Math.round(mt * 1e6);
          if (ts <= lastTs) ts = lastTs + 1;        // 时间戳必须严格递增
          var fr = new VideoFrame(cv, { timestamp: ts, duration: durUs });
          frames++;
          enc.encode(fr, { keyFrame: frames % Math.max(1, Math.round(fps * 2)) === 1 });
          fr.close();
          lastTs = ts;
          if (frames % 8 === 0) {
            say('编码中 ' + Math.min(99, Math.round(mt / CDUR * 100)) + '%');
          }
          // 编码器排队太长就先停播；暂停期间不会有新帧回调，所以这里**不要**
          // 再注册，等队列排掉后 play() 再接着注册。
          if (enc.encodeQueueSize > 20) {
            try { v.pause(); } catch (e) {}
            var w = setInterval(function () {
              if (bad || stop) { clearInterval(w); return; }
              if (enc.encodeQueueSize <= 8) {
                clearInterval(w);
                v.play().then(function () { v.requestVideoFrameCallback(step); })
                        .catch(function () { stop = true; resolve(); });
              }
            }, 30);
            return;
          }
          v.requestVideoFrameCallback(step);
        }
        v.addEventListener('ended', function () {
          if (!stop) { stop = true; resolve(); }
        }, { once: true });
        v.play().then(function () { v.requestVideoFrameCallback(step); })
                .catch(function (e) { bad = bad || e; stop = true; resolve(); });
      });
      clearInterval(watch); clearInterval(aTimer);
      try { v.pause(); } catch (e) {}
      if (!bad && stalled && frames < 3) {
        say('播放抓帧没响应，改用逐帧模式…');
        frames = 0; lastTs = -1;
        await seekCapture();
      } else if (!bad && stalled) {
        bad = new Error('抓帧中断（已编 ' + frames + ' 帧）');
      }
    } else {
      await seekCapture();
    }
    await feedAudio(CDUR);
    try { await enc.flush(); } catch (e) { bad = bad || e; }
    try { enc.close(); } catch (e) {}
    if (aenc) {
      try { await aenc.flush(); } catch (e) { bad = bad || e; }
      try { aenc.close(); } catch (e) {}
    }
    btnExp.disabled = false;
    if (bad) { say('编码失败：' + ((bad && bad.message) || bad), true); return; }
    muxer.finalize();
    var blob = new Blob([target.buffer], { type: 'video/mp4' });
    var nm = String(D.title || 'runnercoach').replace(/[\\/:*?"<>|\s]+/g, '-').slice(0, 40);
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href = url; a.download = nm + '-面板.mp4';
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 120000);
    say('已生成 ' + (blob.size / 1048576).toFixed(1) + ' MB'
        + (aenc ? '（含原声）' : '（这段素材没有音轨）'));
    // 导完把播放器和画布退回开头，别停在片尾那一帧
    try { v.currentTime = 0; } catch (e) {}
    lastT = 0;
    paint(0);
  });

  // ---- 启动 -----------------------------------------------------------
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


def page(aid: str, clip_id: str = "", back: str = "/app", web: bool = True) -> str:
    """render() 的壳：把 CSS 一起塞进去。"""
    return render(aid, clip_id, back=back, web=web).replace("__CSS__", _CSS)

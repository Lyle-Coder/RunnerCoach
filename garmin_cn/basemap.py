"""高德静态地图底图（只给本地出的活动图用）。

为什么用静态地图
----------------
`restapi.amap.com/v3/staticmap` 是 Web 服务接口，一次 GET 就能拿回一张带
折线的 PNG，不用自己算瓦片、不用引 JS SDK，也不吃 jscode 安全密钥（那是
JS API 2021-12 之后新 Key 才强制的）。个人认证每日 5000 次，出图这点量用不完。

合规
----
- 底图必须走持证服务商的在线接口。自己画国界/行政区划是红线，接高德不是。
- 返回的图带高德版权水印，不能裁掉，也不能扒下来当自己的素材分发。
- 轨迹 + 底图 = 更精确的个人位置信息，因此只在本地出图，不随日看板上线。

坐标（重要，踩过两次坑）
------------------------
Garmin 返回的经纬度是 **WGS-84**，高德底图是 **GCJ-02**，两者在国内差 400~500 m，
**必须纠偏**（`DATUM` 默认 `wgs84` 就是「输入是 WGS、要转成 GCJ」）。

曾经判断反过一次：当时把高德 POI 的 GCJ 坐标直接投到底图上，落在图标上，就认定
「数据已经是 GCJ」。这个判据是自证的——POI 坐标和底图都是 GCJ，当然对得上。
真正的判据是拿**高德自己的路径规划**（walking，返回的 polyline 必然压在路网上）
去比：不纠偏时轨迹与规划线**平行错开约 400 m（图上 50 px）**，纠偏后两者贴合。
`tools/mapcheck.py --road` 就是这个检查，改坐标系/取景后跑一遍。

若哪天数据源换成已经是 GCJ 的（例如某些国内第三方接口），设 `AMAP_DATUM=gcj`
关掉纠偏。

配置
----
把 Key 写进 `data/amap.json`：

    {"key": "你的 Web 服务 Key"}

或者设环境变量 `AMAP_KEY`。没有 Key 时 `ensure()` 直接返回 None，
调用方自动回落到现在的矢量轨迹，行为完全不变。
"""
from __future__ import annotations

import json
import math
import os
import urllib.parse
import urllib.request
from pathlib import Path

# 手机端（Chaquopy）没有 Pillow，`_stylize` 在设备上会 ModuleNotFoundError。
# 这种情况下把取图地址改到自家服务端 `/v1/basemap`，由服务端取图 + 透明化，
# 客户端只负责缓存（缓存下来的就是成品，后续不再联网）。
try:                                    # noqa: SIM105
    from PIL import Image as _PILImage  # noqa: F401
    _HAS_PIL = True
except Exception:                       # noqa: BLE001
    _HAS_PIL = False


def _proxy_base() -> str:
    try:
        from . import _buildcfg
        return str(getattr(_buildcfg, "PLATFORM_BASE", "") or "").rstrip("/")
    except Exception:                   # noqa: BLE001
        return ""


def _home() -> Path:
    """数据目录：桌面用项目根，APK 里由 Kotlin 侧用 GARMIN_HOME 指到 filesDir。

    和 plan.attach() 同一个坑：APK 里 `__file__` 在 Chaquopy 的只读 assets 内，
    用它推 data/ 会把缓存和 Key 都指到读不到、也写不进的地方。
    """
    env = os.environ.get("GARMIN_HOME")
    return Path(env).expanduser() if env else Path(__file__).resolve().parent.parent


ROOT = _home()
CONF = ROOT / "data" / "amap.json"
CACHE = ROOT / "data" / "basemaps"

API = "https://restapi.amap.com/v3/staticmap"
GEO = "https://restapi.amap.com/v3/geocode/regeo"
GEOCODE = "https://restapi.amap.com/v3/geocode/geo"


def key() -> str | None:
    """读 Key：先看环境变量，再看 data/amap.json。"""
    k = (os.environ.get("AMAP_KEY") or "").strip()
    if k:
        return k
    try:
        data = json.loads(CONF.read_text("utf-8"))
    except Exception:
        return None
    k = str(data.get("key") or "").strip()
    return k or None


def available() -> bool:
    return key() is not None


def _png_size(data: bytes) -> tuple[int, int] | None:
    """PNG 头里的像素尺寸（不依赖 PIL，App 里可能没装）。"""
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        return None
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def _real_size(meta: dict, data: bytes, w: int, h: int) -> dict:
    """按**实际返回的像素**校正 meta——图幅一旦和 meta 对不上，整条轨迹会
    按比例偏移（看起来像「定位漂移」，其实是底图被缩过）。

    正常情况下（请求 size × scale=2）这里什么也不改；只有接口偷偷缩图时
    才把 w/h/s 拉回真实值，宁可图糊一点也不能错位。
    """
    sz = _png_size(data)
    if not sz:
        return meta
    pw, ph = sz
    mw, mh = meta["w"], meta["h"]
    if abs(pw - 2 * mw) <= 2 and abs(ph - 2 * mh) <= 2:
        return meta                       # 2 倍图，尺寸照旧
    if abs(pw - mw) <= 2 and abs(ph - mh) <= 2:
        return meta                       # 没给 2 倍图，逻辑尺寸不变
    lw, lh = max(1, pw // 2), max(1, ph // 2)
    out = dict(meta, w=lw, h=lh)
    out["s"] = round(max(meta.get("s") or 0.0, w / lw, h / lh), 4)
    out["clamped"] = True
    return out


# ------------------------------------------------------------------ 坐标纠偏
_A = 6378245.0
_EE = 0.00669342162296594323


def _out_of_china(lon: float, lat: float) -> bool:
    return not (73.66 < lon < 135.05 and 3.86 < lat < 53.55)


def _t_lat(x: float, y: float) -> float:
    r = (-100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y
         + 0.2 * math.sqrt(abs(x)))
    r += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    r += (20.0 * math.sin(y * math.pi) + 40.0 * math.sin(y / 3.0 * math.pi)) * 2.0 / 3.0
    r += (160.0 * math.sin(y / 12.0 * math.pi) + 320 * math.sin(y * math.pi / 30.0)) * 2.0 / 3.0
    return r


def _t_lon(x: float, y: float) -> float:
    r = (300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y
         + 0.1 * math.sqrt(abs(x)))
    r += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    r += (20.0 * math.sin(x * math.pi) + 40.0 * math.sin(x / 3.0 * math.pi)) * 2.0 / 3.0
    r += (150.0 * math.sin(x / 12.0 * math.pi) + 300.0 * math.sin(x / 30.0 * math.pi)) * 2.0 / 3.0
    return r


def wgs84_to_gcj02(lon: float, lat: float) -> tuple[float, float]:
    if _out_of_china(lon, lat):
        return lon, lat
    dlat = _t_lat(lon - 105.0, lat - 35.0)
    dlon = _t_lon(lon - 105.0, lat - 35.0)
    rad = lat / 180.0 * math.pi
    magic = math.sin(rad)
    magic = 1 - _EE * magic * magic
    sq = math.sqrt(magic)
    dlat = (dlat * 180.0) / ((_A * (1 - _EE)) / (magic * sq) * math.pi)
    dlon = (dlon * 180.0) / (_A / sq * math.cos(rad) * math.pi)
    return lon + dlon, lat + dlat


def gcj02_to_wgs84(lon: float, lat: float) -> tuple[float, float]:
    """GCJ 反算回 WGS-84（高德地址解析给的是 GCJ，我们统一按 WGS 存）。

    反算没有闭式解，用「正算 - 差值」迭代逼近：连做 4 次残差就落到厘米级，
    比查表简单，也不需要引第三方库。下面 geocode() 存的是 WGS，画图时
    `to_px()` 再按 DATUM 转回 GCJ，来回一趟误差远小于一个像素。
    """
    if _out_of_china(lon, lat):
        return lon, lat
    wlon, wlat = lon, lat
    for _ in range(4):
        glon, glat = wgs84_to_gcj02(wlon, wlat)
        wlon += lon - glon
        wlat += lat - glat
    return wlon, wlat


def geocode(addr: str, city: str = "", k: str | None = None) -> dict | None:
    """地址 / 店名 → 坐标。返回 `{"lat","lon","name"}`（**WGS-84**）或 None。

    住宿、领物点这类地方用户只会写「都江堰锦江之星」这种名字，得靠高德的
    地理编码落到点上。接口返回的是 GCJ 坐标，这里立刻反算成 WGS，好让
    它跟轨迹、GPX 走同一套投影——两套坐标系混着存，图上必然错开 400 m。
    """
    addr = (addr or "").strip()
    if not addr:
        return None
    k = k or key()
    if not k:
        return None
    q = {"address": addr, "key": k}
    if city:
        q["city"] = city
    url = GEOCODE + "?" + urllib.parse.urlencode(q)
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            j = json.loads(resp.read().decode("utf-8", "ignore"))
    except Exception:
        return None
    if str(j.get("status")) != "1":
        return None
    geos = j.get("geocodes") or []
    if not geos:
        return None
    loc = str((geos[0] or {}).get("location") or "")
    try:
        glon, glat = (float(x) for x in loc.split(","))
    except Exception:
        return None
    wlon, wlat = gcj02_to_wgs84(glon, glat)
    return {"lat": round(wlat, 6), "lon": round(wlon, 6),
            "name": str(geos[0].get("formatted_address") or addr)}


# ------------------------------------------------------------------ 取图
# 高德静态地图一个 zoom 级别对应 **512** 像素的世界宽度，不是 Web 墨卡托标准的
# 256（等价于别人家的 zoom+1）。这条是实测出来的：把一条已知经纬度的短线交给
# 高德自己画（paths），再和我们算出的像素长度比，比值稳定在 2.0。早前按 256 算，
# 整张底图就比轨迹「放大了一倍」，位置上怎么调都对不上。
WORLD_TILE = 512.0


def _world(lat: float, lon: float, z: int) -> tuple[float, float]:
    """世界坐标（CSS 像素）。高德底图用的就是这套投影，只是世界宽度是 512·2^z。"""
    size = WORLD_TILE * (2 ** z)
    x = (lon + 180.0) / 360.0 * size
    s = math.sin(math.radians(lat))
    y = (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * size
    return x, y


# Garmin 返回 WGS-84，高德底图是 GCJ-02 —— 默认**要纠偏**。
# AMAP_DATUM=gcj 表示「数据已是 GCJ，别再转」（详见文件头「坐标」一节）。
DATUM = (os.environ.get("AMAP_DATUM") or "wgs84").lower()


def to_gcj(lat: float, lon: float) -> tuple[float, float]:
    """统一入口：按 DATUM 决定要不要纠偏，返回 (lat, lon)。"""
    if DATUM == "wgs84":
        glon, glat = wgs84_to_gcj02(lon, lat)
        return glat, glon
    return lat, lon


def _gcj(track: list[list[float]]) -> list[tuple[float, float]]:
    """轨迹点 → 底图坐标系（lon, lat）。"""
    return [to_gcj(p[0], p[1])[::-1] for p in track]


MAX_ZOOM = 17
# 高德静态图的 size 上限（个人认证 1024×1024）。超了它**不报错**，而是把
# 宽高截到 1024 再回图；我们还按请求尺寸算缩放，底图就被整体缩小，
# 轨迹看着「偏了」（2026-12-11 用户报「底图缩放有问题，像定位漂移」）。
MAX_SIZE = 1024
# scale=2 时接口实际封顶在 zoom=16：同一 location/size 下 zoom17&scale=2 与
# zoom16&scale=2 返回同一张图（md5 相同，2027-01-02 实测），范围比 zoom17
# scale=1 大一倍。zoom 到顶只能用 scale=1，否则底图会比按 zoom 算的轨道
# 小一半——田径场这种小轨迹会「底图缩成一小块、轨迹跟操场对不上」，看着像
# 定位漂移（2027-01-02 用户报「活动底图缩放比较小 / 是不是定位有问题」）。
REV = 6          # 取景/坐标版本，变了就让 ensure() 把老缓存重取一遍
                 # rev4：默认改为 WGS→GCJ 纠偏（此前按「已是 GCJ」处理，整条轨迹偏西）
                 # rev5：图幅封顶 1024，超了就退一档 zoom（rev4 的大画幅图是错的）
                 # rev6：zoom=17 改按 scale=1 取，修 scale=2 被封顶到 zoom16 的 2× 错位


def _span(track: list, z: int) -> tuple[float, float]:
    """整条轨迹在 zoom=z 下的外框像素尺寸（宽, 高）。"""
    pts = _gcj(track)
    x0, y0 = _world(max(p[1] for p in pts), min(p[0] for p in pts), z)
    x1, y1 = _world(min(p[1] for p in pts), max(p[0] for p in pts), z)
    return max(x1 - x0, 1e-6), max(y1 - y0, 1e-6)


def fit(track: list[list[float]], w: int, h: int, pad: float = 18.0,
        extra: list | None = None) -> dict:
    """按轨迹范围定取景：算中心经纬度、一个整数 zoom，以及一个回缩比例 s。

    为什么不用「自动取景」（不传 location/zoom）：它留的内边距是黑盒，
    我们没法把自绘的轨迹叠上去——第一版就是这么错开的。现在取景完全由
    location+zoom 决定，几何可算，于是底图只当背景，轨迹由我们自己画。

    缩放一定要往「缩」的方向走
    --------------------------
    整数 zoom 的粒度是 2 倍，所以「刚好装下」的那一档一定留着大半空闲。早前
    为了把轨迹撑满画幅，把底图整体放大（上限 1.2）——底图一放大，路网看着就
    像被「推近」了一层，跟用户脑子里的实际范围对不上，而且放大必糊。

    现在的做法：跳到**深一档** zoom（轨迹比画幅略大），再整体缩小 s≤1 装回来。
    底图只会被缩小（缩不会糊，高德 scale=2 给了 2 倍像素），轨迹占位更满，
    而且底图永远是「够大再裁」的，绝不会因为 s<1 而露出卡片底色。

    `extra` 是必须一起入画的额外坐标（住宿、领物点等 POI）：只按轨迹取景时，
    城里的酒店常常落在画幅外，标不上去。传进来后外框把 POI 也算进去。
    """
    allp = [list(p) for p in track] + [list(e) for e in (extra or [])]
    pts = _gcj(allp)
    if len(pts) < 2:
        raise ValueError("轨迹点不足，无法取景")
    lons = [p[0] for p in pts]
    lats = [p[1] for p in pts]
    cx, cy = (min(lons) + max(lons)) / 2, (min(lats) + max(lats)) / 2
    need_w, need_h = w - 2 * pad, h - 2 * pad

    z = 4
    for cand in range(MAX_ZOOM, 3, -1):
        bw, bh = _span(allp, cand)
        if bw <= need_w and bh <= need_h:
            z = cand
            break
    if z < MAX_ZOOM:
        z += 1                      # 深一档 → 保证下面算出来的 s 落在 (0.5, 1]

    bw, bh = _span(allp, z)
    s = max(min(need_w / bw, need_h / bh, 1.0), 0.5)
    # 底图要按「回缩后的画幅」取，才能整张贴满卡片：s<1 时取更大的图再缩小。
    # 但 **图幅不能超过接口上限**：超了高德只回 1024 宽的图、尺寸参数形同虚设，
    # 而这里仍按请求尺寸算 s，底图就会被整体缩水（轨迹和路网错开）。
    # 处理顺序：先把 s 顶到「图幅刚好 1024」，再看轨迹还装不装得下；
    # 装不下才退一档 zoom（图会比理想的小一圈，但绝不会错位）。
    s = max(s, w / MAX_SIZE, h / MAX_SIZE)
    if s > min(w / bw, h / bh, 1.0) + 1e-6:
        z = max(4, z - 1)
        bw, bh = _span(allp, z)
        s = max(min(need_w / bw, need_h / bh, 1.0), 0.5)
        s = max(s, w / MAX_SIZE, h / MAX_SIZE)
    iw = min(MAX_SIZE, math.ceil(w / s))
    ih = min(MAX_SIZE, math.ceil(h / s))
    s = max(s, w / iw, h / ih)      # 取整之后再确认一次「缩完还盖满画幅」
    return {"fit": "fixed", "rev": REV, "center": [round(cx, 6), round(cy, 6)],
            "zoom": z, "w": iw, "h": ih, "s": round(s, 4),
            "frame": [w, h], "pad": pad}


def to_px(lat: float, lon: float, meta: dict) -> tuple[float, float]:
    """经纬度（WGS-84，跟轨迹数据一致）→ 底图画幅内的 CSS 像素坐标。"""
    glat, glon = to_gcj(lat, lon)
    cx, cy = _world(meta["center"][1], meta["center"][0], meta["zoom"])
    x, y = _world(glat, glon, meta["zoom"])
    return x - cx + meta["w"] / 2, y - cy + meta["h"] / 2


def frame(track: list, meta: dict, w: int, h: int):
    """底图 → 画幅的变换 `p' = p*s + t`，返回 (经纬度映射函数, 几何)。

    底图是按「回缩后的画幅」取的（meta 的 w/h 是**图片**尺寸），所以叠轨迹
    只有一个变换：s 是 fit 定下的回缩比例（永远 ≤1，底图只缩不放），t 把轨迹
    外框中心对到画幅中心，再夹住保证图四边盖满。

    `t` 先按「bbox 中心对到画幅中心」算，再夹住——早前用 translate/scale/
    translate 三段串联，缩放锚点落在图像角上，结果底图只覆盖画幅一角。
    旧页的 SVG 和新页的接口都从这里取，几何只写一遍。
    """
    iw, ih = meta["w"], meta["h"]
    s = meta.get("s") or min(w / iw, h / ih)
    pts0 = [to_px(p[0], p[1], meta) for p in track]
    xs = [p[0] for p in pts0]
    ys = [p[1] for p in pts0]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    tx = min(0.0, max(w - iw * s, w / 2 - cx * s))
    ty = min(0.0, max(h - ih * s, h / 2 - cy * s))

    def at(lat: float, lon: float) -> tuple[float, float]:
        x, y = to_px(lat, lon, meta)
        return x * s + tx, y * s + ty

    return at, {"s": s, "tx": tx, "ty": ty, "w": iw, "h": ih,
                "pts": [(x * s + tx, y * s + ty) for x, y in pts0],
                "transform": "translate(%.2f,%.2f) scale(%.4f)" % (tx, ty, s)}


# ------------------------------------------------------------------ 地名
_SUF = ("维吾尔自治区", "壮族自治区", "回族自治区", "自治区",
        "特别行政区", "省", "市")


def _short(name: str) -> str:
    for suf in _SUF:
        if name.endswith(suf):
            return name[:-len(suf)]
    return name


def regeo(lat: float, lon: float, k: str | None = None) -> str:
    """逆地理编码取「省·市」，如「陕西·西安」。失败返回空串（图上去掉这一段）。"""
    k = k or key()
    if not k:
        return ""
    lat, lon = to_gcj(lat, lon)
    url = f"{GEO}?location={lon:.6f},{lat:.6f}&extensions=base&key={k}"
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            j = json.loads(resp.read().decode("utf-8", "ignore"))
    except Exception:
        return ""
    if str(j.get("status")) != "1":
        return ""
    ac = ((j.get("regeocode") or {}).get("addressComponent") or {})
    prov = _short(str(ac.get("province") or ""))
    city = ac.get("city") or ""
    if isinstance(city, list):          # 直辖市返回空数组
        city = ""
    city = _short(str(city))
    if not prov:
        return city
    if not city or city == prov:
        return prov
    return f"{prov}·{city}"


def _scale(meta: dict) -> int:
    """该取景该用的 scale：zoom 到顶（MAX_ZOOM）时只能用 1。

    scale=2 在接口侧封顶 zoom16，返回的是 zoom16 的范围（只是 2 倍像素）；
    按 zoom17 的几何去叠轨迹就会整体缩一半、看起来像定位漂移。
    """
    return 1 if int(meta.get("zoom") or 0) >= MAX_ZOOM else 2


def static_url(meta: dict, k: str) -> str:
    """按给定取景拼 URL：只有底图，不带 paths（折线我们自己画）。"""
    return (f"{API}?location={meta['center'][0]:.6f},{meta['center'][1]:.6f}"
            f"&zoom={meta['zoom']}&size={meta['w']}*{meta['h']}"
            f"&scale={_scale(meta)}&key={k}")


def save_key(k: str) -> Path:
    """把 Key 写进 data/amap.json（其它字段保留），返回配置文件路径。"""
    data = {}
    try:
        data = json.loads(CONF.read_text("utf-8"))
        if not isinstance(data, dict):
            data = {}
    except Exception:
        pass
    data["key"] = k.strip()
    CONF.parent.mkdir(parents=True, exist_ok=True)
    CONF.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", "utf-8")
    return CONF


# 高德错误码 → 人话。出问题时最常撞的就是前四个。
_ERR = {
    "10001": "Key 无效（或已被删除）",
    "10002": "Key 被停用 / 服务已下架",
    "10003": "当日配额已用完",
    "10004": "单位时间内请求过于频繁",
    "10005": "IP 白名单限制：控制台里把「IP 白名单」改成「无」，或加上本机公网 IP",
    "10006": "绑定的域名 / 数字签名不匹配",
    "10007": "数字签名未通过（Key 配了「数字签名」但没带 sig）",
    "10008": "Key 绑定的平台不对",
    "10009": "Key 类型要选「Web服务」，不能用「Web端(JS API)」",
    "10044": "该 Key 的日调用量已达上限",
    "20003": "缺少必填参数",
}
# 用来探活的一小段折线（上海世纪公园一带），只为让高德回一张图
_PROBE_TRACK = [[31.2190, 121.5520], [31.2210, 121.5560], [31.2230, 121.5600]]


def probe(k: str | None = None, save: Path | None = None) -> tuple[bool, str]:
    """真打一次 staticmap，判断 Key 能不能用。返回 (是否可用, 说明)。"""
    k = (k or key() or "").strip()
    if not k:
        return False, "还没有 Key"
    url = static_url(fit(_PROBE_TRACK, 200, 120), k)
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = resp.read()
    except Exception as e:  # 网络层失败
        return False, f"请求失败：{type(e).__name__} {e}（本机能否访问 restapi.amap.com？）"
    if data.startswith(b"\x89PNG"):
        if save:
            CACHE.mkdir(parents=True, exist_ok=True)
            save.write_bytes(data)
        return True, f"可用（返回 {len(data) // 1024} KB 图片）"
    try:
        j = json.loads(data.decode("utf-8", "ignore"))
    except Exception:
        return False, f"返回了非图片内容：{data[:120]!r}"
    code = str(j.get("infocode") or "")
    return False, f"{_ERR.get(code, j.get('info') or '未知错误')}（infocode={code}）"


def _fp(track: list[list[float]], extra: list | None = None) -> str:
    """点集指纹：抽稀后取 md5。

    缓存文件按 `ident` 命名，而 ident 由调用方给（`rt1-5` 这种）。
    同一条路线重新分享、或某一片格子新增时，**点集会变但 ident 不变**——
    只比对 ident 就会把旧图当新图返回，表现成「新路线的画幅没更新」。

    指纹跟 meta 一起写盘，命中时比对；不同就重取并**覆盖同名文件**，
    所以不会因为点集变化一路堆出新缓存文件。
    """
    import hashlib

    ps = list(track) + list(extra or [])
    if len(ps) > 60:
        step = len(ps) / 60
        ps = [ps[min(int(i * step), len(ps) - 1)] for i in range(60)]
    raw = ";".join(f"{round(float(p[0]), 5)},{round(float(p[1]), 5)}" for p in ps)
    return hashlib.md5(raw.encode()).hexdigest()[:12]


def _covers(meta: dict, track: list[list[float]],
            extra: list | None = None, margin: float = 2.0) -> bool:
    """新点集是否还落在旧底图的画幅里（留一点边）。

    老缓存没有指纹，直接判定「不是同一批点」会把所有图重取一遍——用户的
    高德 key 是有配额的。先用投影试一下：点还在原来那张图里就说明画幅够用，
    补上指纹继续复用；跑出去了才重取。
    """
    try:
        for p in list(track) + list(extra or []):
            x, y = to_px(float(p[0]), float(p[1]), meta)
            if not (-margin <= x <= float(meta["w"]) + margin
                    and -margin <= y <= float(meta["h"]) + margin):
                return False
        return True
    except Exception:      # noqa: BLE001 - 算不出来就当覆盖不了，重取更安全
        return False


# 风格化后的路网颜色（淡青灰）。设计稿的底图就是「深底 + 这层线条」。
# 风格化算法版本。曲线/颜色一改就 +1，调用方拿它拼缓存名强制重取。
STYLE_REV = 3

_STYLE_RGB = (176, 205, 220)


def _stylize(path) -> None:
    """把高德原图转成「透明底 + 淡青路网」，写回同一路径。

    高德底图 77% 的像素是 240+ 的浅灰底，铺在深色卡片上就是一整块灰；
    任何 CSS filter 都只能「灰得更暗」。这里按亮度反算 alpha（越暗越不透明），
    叠在卡片深底上就只剩线条和地名。

    两个必须注意的点（都踩过）：
    · 不能 `out.save(path)` 直接覆盖正在被 `Image.open` 持有的文件 ——
      Android 上会静默失败，文件还是原样，于是「有的活动深底、有的浅灰」。
      改成先读入内存、关掉句柄，再写临时文件 + os.replace 原子替换。
    · 失败必须留痕：以前 except 里直接 pass，排查时完全看不到。
    """
    try:
        import os
        from PIL import Image
        im = Image.open(path)
        mode = im.mode
        size = im.size
        rgb = im.convert("RGB")
        im.close()
        if mode == "RGBA":
            return
        g = rgb.convert("L")
        lut = [max(0, min(255, int((242 - v) * 3.6))) for v in range(256)]
        out = Image.new("RGBA", size, (*_STYLE_RGB, 0))
        out.putalpha(g.point(lut))
        tmp = str(path) + ".tmp.png"
        out.save(tmp)
        os.replace(tmp, str(path))
    except Exception as e:      # noqa: BLE001 - 风格化失败就用原图，不能影响出图
        try:
            from . import diag
            diag.log_exc("basemap.stylize", e)
        except Exception:
            pass


def ensure(track: list[list[float]], w: int, h: int, ident: str = "act",
           timeout: float = 25, extra: list | None = None) -> dict | None:
    """拿一张底图 + 它的取景参数：先看缓存，再打接口。

    返回 `{"png": 路径, "meta": {...}}`；任何一步不顺返回 None，调用方回落到
    矢量轨迹。meta 跟图片一起缓存，因为叠轨迹要靠它算投影。
    """
    if len(track) < 2:
        return None
    fp = _fp(track, extra)
    cache = CACHE / f"{ident}-{w}x{h}.png"
    meta_f = cache.with_name(cache.stem + ".json")
    if cache.exists() and cache.stat().st_size > 1024 and meta_f.exists():
        try:
            meta = json.loads(meta_f.read_text("utf-8"))
            # 只认当前取景算法出的图：老版本是「自动取景」或「放大底图」，
            # 几何对不上，直接重取，免得叠出来的轨迹跟路网错开。
            # 点集指纹也必须一致，否则「新路线」会复用旧画幅（用户报过）。
            if (meta.get("fit") == "fixed" and meta.get("rev") == REV
                    and meta.get("fp") == fp):
                if "region" not in meta:
                    meta["region"] = regeo(meta["center"][1], meta["center"][0])
                    meta_f.write_text(
                        json.dumps(meta, ensure_ascii=False, indent=1) + "\n", "utf-8")
                _stylize(cache)
                return {"png": cache, "meta": meta}
            # 老缓存没有指纹：点还在画幅内就补上继续用，跑出去了才重取
            if (meta.get("fit") == "fixed" and meta.get("rev") == REV
                    and "fp" not in meta and _covers(meta, track, extra)):
                meta["fp"] = fp
                meta_f.write_text(
                    json.dumps(meta, ensure_ascii=False, indent=1) + "\n", "utf-8")
                _stylize(cache)
                return {"png": cache, "meta": meta}
        except Exception:
            pass
    k = key()
    if not k:
        return None
    meta = fit(track, w, h, extra=extra)
    meta["region"] = regeo(meta["center"][1], meta["center"][0])
    meta["fp"] = fp
    try:
        _u = static_url(meta, k)
        if not _HAS_PIL:
            _pb = _proxy_base()
            if _pb and "?" in _u:
                # 服务端会用自己的 Pillow 转「透明底路网」再回传，
                # 参数原样透传（location/zoom/size/scale/key）。
                _u = _pb + "/v1/basemap?" + _u.split("?", 1)[1]
        req = urllib.request.Request(_u, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read()
    except Exception:
        return None
    # 高德出错时返回 JSON 而不是图片，这里挡一下别把 JSON 当 PNG 存下来
    if not data.startswith(b"\x89PNG"):
        return None
    meta = _real_size(meta, data, w, h)
    CACHE.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(data)
    meta_f.write_text(json.dumps(meta, ensure_ascii=False, indent=1) + "\n", "utf-8")
    # 新下载的原图必须在这里就转透明路网：这是最常走的路径，漏了就会出现
    # 「有的活动底图是浅灰、有的是深底」——缓存命中才会走上面那两个分支。
    _stylize(cache)
    return {"png": cache, "meta": meta}

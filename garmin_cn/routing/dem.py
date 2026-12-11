"""DEM 高程校正：用公开地形数据重算边的爬升。

为什么要重算
------------
现在边上的 `ascent_m` 是 GPS 气压高程逐点累加的，噪声极大：全图 1749 km
累出 16.4 万米（106 m/km），而同一条 2775 m 的规划路线导成 GPX 再过一遍
解析器只剩 1512 m —— 两个数差 45%，用户没法信任何一个。

数据源（合法性与授权）
----------------------
- **SRTM 1″（约 30 m）**：NASA/USGS 产出，**公有领域**，商用无限制、无需署名。
  这是首选，也是下面这套采样的实际来源。
- Copernicus DEM GLO-30（ESA）：免费，要求署名，可作为备选。
- AWS `elevation-tiles-prod`：上述公开数据集的 Terrarium 编码镜像，
  公共只读桶、无需 key。这里用它取数，方便按瓦片缓存。
  如果以后要「完全自持」，把 SRTM 原始 GeoTIFF 放进 `dem/` 换成
  `LocalGeoTIFF` 即可，接口不变。

为什么不是直接读 GeoTIFF
------------------------
本地没有 GDAL/rasterio，装它比这个功能本身还重。Terrarium 是 PNG，
PIL 就能解，而且天然分块缓存——只下需要的范围。

编码：`h = R*256 + G + B/256 - 32768`（米）。
"""
from __future__ import annotations

import io
import math
import sys
import urllib.request
from pathlib import Path

try:                          # PIL 是可选的：服务器上可能没装（实测 Debian 没有）
    from PIL import Image
except Exception:             # noqa: BLE001
    Image = None

from .paths import routes_dir

HERE = Path(__file__).resolve().parent
BASE = "https://elevation-tiles-prod.s3.amazonaws.com/terrarium"
UA = {"User-Agent": "RunnerCoach/1.0 (+https://runnercoach.cn)"}


class DEM:
    """按经纬度取高程（双线性插值），瓦片落盘缓存。"""

    @property
    def available(self) -> bool:
        """能不能取高程。没装 PIL 就取不了——调用方据此决定是否回退。"""
        return Image is not None

    def __init__(self, zoom: int = 13, cache: Path | None = None):
        self.z = zoom
        self.cache = Path(cache or (routes_dir() / "dem"))
        self.cache.mkdir(parents=True, exist_ok=True)
        self._tiles: dict[tuple[int, int], Image.Image | None] = {}
        self._pix: dict[tuple[int, int], object] = {}
        self.downloaded = 0
        self.missing = 0

    # ---------- 瓦片 ----------
    def _tile(self, tx: int, ty: int):
        if Image is None:
            return None
        hit = self._tiles.get((tx, ty), "miss")
        if hit != "miss":
            return hit
        path = self.cache / str(self.z) / str(tx) / f"{ty}.png"
        if path.exists():
            try:
                im = Image.open(path).convert("RGB")
                self._tiles[(tx, ty)] = im
                return im
            except Exception:
                pass
        im = self._fetch(tx, ty, path)
        self._tiles[(tx, ty)] = im
        return im

    def _fetch(self, tx: int, ty: int, path: Path):
        n = 2 ** self.z
        if not (0 <= tx < n and 0 <= ty < n):
            self.missing += 1
            return None
        try:
            req = urllib.request.Request(f"{BASE}/{self.z}/{tx}/{ty}.png", headers=UA)
            raw = urllib.request.urlopen(req, timeout=25).read()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
            self.downloaded += 1
            return Image.open(io.BytesIO(raw)).convert("RGB")
        except Exception:
            self.missing += 1
            return None

    # ---------- 采样 ----------
    def _px(self, ix: int, iy: int) -> float | None:
        key = (ix // 256, iy // 256)
        acc = self._pix.get(key)
        if acc is None:
            im = self._tile(key[0], key[1])
            if im is None:
                return None
            # 缓存 PixelAccess：`getpixel` 每次都内部调 load()，逐点采样时
            # 这一步能占到整条规划耗时的七成（一条 100 km 要几万个点）。
            acc = self._pix[key] = im.load()
        r, g, b = acc[ix % 256, iy % 256]
        return (r * 256 + g + b / 256.0) - 32768.0

    def height(self, lat: float, lon: float) -> float | None:
        """双线性插值。直接取最近像素会在 38 m 网格上出现台阶，累加后就是假爬升。"""
        n_px = (2 ** self.z) * 256.0
        gx = (lon + 180.0) / 360.0 * n_px
        gy = (1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * n_px
        x0, y0 = int(math.floor(gx)), int(math.floor(gy))
        fx, fy = gx - x0, gy - y0
        h = []
        for dx, dy in ((0, 0), (1, 0), (0, 1), (1, 1)):
            v = self._px(x0 + dx, y0 + dy)
            if v is None:
                return None
            h.append(v)
        return (h[0] * (1 - fx) * (1 - fy) + h[1] * fx * (1 - fy)
                + h[2] * (1 - fx) * fy + h[3] * fx * fy)

    # ---------- 剖面 ----------
    def profile(self, pts, step_m: float = 30.0) -> list[float]:
        """沿折线等距采样，返回高程序列（跳点会被截断）。"""
        from .graph import haversine

        if not pts:
            return []
        out, last = [], None
        for i, (lat, lon) in enumerate(pts):
            if i == 0:
                h = self.height(lat, lon)
                if h is not None:
                    out.append(h)
                    last = (lat, lon)
                continue
            d = haversine(last[0], last[1], lat, lon)
            if d < step_m and i != len(pts) - 1:
                continue
            h = self.height(lat, lon)
            if h is None:
                continue
            out.append(h)
            last = (lat, lon)
        return out


def ascent_of(profile: list[float], smooth: int = 3,
              min_gain: float = 0.8) -> tuple[float, float]:
    """从高程序列算累计爬升/下降。

    `min_gain` 是单步门槛：DEM 在 30 m 网格上有 ±1 m 级的量化噪声，
    不设门槛的话来回抖动会凭空累出几百米。
    """
    if len(profile) < 2:
        return 0.0, 0.0
    p = list(profile)
    if smooth > 1:
        w = smooth
        p = [sum(p[max(0, i - w):min(len(p), i + w + 1)])
             / len(p[max(0, i - w):min(len(p), i + w + 1)]) for i in range(len(p))]
    up = down = 0.0
    for a, b in zip(p, p[1:]):
        d = b - a
        if d >= min_gain:
            up += d
        elif d <= -min_gain:
            down += -d
    return up, down


if __name__ == "__main__":
    # 三个参照点：家（关中盆地）、库峪口（山前）、秦岭浅山
    d = DEM()
    for name, lat, lon in (("家", 34.13154, 108.82556),
                           ("库峪口", 34.030, 109.020),
                           ("子午峪深处", 34.000, 108.870),
                           ("沣峪分水岭", 33.950, 108.800)):
        h = d.height(lat, lon)
        print(f"{name:10s} {lat:.4f},{lon:.4f} → {h if h is None else round(h)} m")
    print("下载", d.downloaded, "缺", d.missing)

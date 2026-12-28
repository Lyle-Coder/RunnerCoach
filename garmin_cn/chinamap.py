# -*- coding: utf-8 -*-
"""中国省级版图（简化边界）：年报一图流画「跑过哪些省份」用。

由 tools/build_chinamap.py 从阿里云 DataV GeoAtlas 全国省级边界生成，
不要手改。数据来源：DataV GeoAtlas 100000_full（高德底图口径，含台湾省、
香港、澳门与南海诸岛九段线）；Douglas-Peucker 0.12°，量化 0.01°，
delta + varint + base64 存储。只做版图轮廓与点亮，不做导航/量距。
"""
from __future__ import annotations

import base64

SOURCE = "DataV GeoAtlas 100000_full"
TOLERANCE_DEG = 0.12

# 短名，按行政区划码顺序（34 个省级行政区）
ORDER = [
    "北京", "天津", "河北", "山西", "内蒙古", "辽宁", "吉林", "黑龙江",
    "上海", "江苏", "浙江", "安徽", "福建", "江西", "山东", "河南",
    "湖北", "湖南", "广东", "广西", "海南", "重庆", "四川", "贵州",
    "云南", "西藏", "陕西", "甘肃", "青海", "宁夏", "新疆", "台湾",
    "香港", "澳门",
]

# 每个省级行政区的多边形环（含离岛多个环）
ENC = {
    "北京": "AQ+utwG0PxwUaQY9Rj0ZFh+JAS0qN2ctBku+ASlgMBlGchYPVA==",
    "天津": "ARCCuAHIPSAiOQYZRjoKMS5HHwdZQwALrQFkJWAYDx5SUGcWIA4=",
    "河北": "AkbGtwHCPy83bj01FRpFOgUXK4gBVxIsigEuNmpCDj12jQE2TmKxAQYrTiJCIwNDdKsBKxdTYQQpKzUgfUlDBgBkOwZHQwY3RQ8cJycZjgGVAXtBYh0iOythWQFDZQM5eHVJowE7HTRF7AE9chQpRo4BqAGkAWaAAQBCOCYyPzJNDWMmDK4BSyMtHlkNPS4COGguKTiKAS4VIDgYRENsDQWStwHQPlkVGjc6BwJU",
    "山西": "ASG8rAGINu4BMGIsACyOAQ2sAVQUkgEzRjweSqQBd3YEOkRmWgIsYiE8YR58Qk9ODSljI2kEOSdVEkl/VwhHMTW/AUczOn1Tay6VAj3LAQ==",
    "内蒙古": "AZUB6pcB8EKIAeMBKyuMAWcCRUIoGh9KMrwBBAx3kQFNmAJfGls0DhQvWhc8LiMsbh5wH0IulgESFlWbAXULR6QBfbwCTireAX5eSkVhjQGOASGoAWOWAQY2lgGqAagBQAINImAjZkAJKTIIIDBYB0qAAVYRiAJIJbABSBRCfDwFAGNEBX5KNh8qLGIDGFSsASxobyFBMlOkAQUsOiN+NCZ4iQFKUvYBQjAyggIcXlhLLCwcHWo1RqkBMSuCASZKNVJBDCg2tAE9CkhOJCNAeBg7Pg4fSRVzfPAC7gE2TTjCAVIOCLYBoAG8AbkBfI8BTZkCCEmYASAkezRBLYMBQIABXD84ewmpAWcKI4IBCQxLiwFfvwGBAiwrswKBAdkBQrMBvQI5E1JfqgEsdjNWTJgBBeYBnQEmaWsNWySpAicJK5sBDVN3oQE7oQEAtwF/xQJEc5EBaoUBuQFHc23lAUPrAgTrA68BYRACLN0BAP8DngGNAhO9Ayo=",
    "辽宁": "ASWCwQGWPnwHdny+AVAUUGOCAShAe4IBAkRRNyVMXzQtYT0BBR+BAhsvMfUBQUlRM2hDIisZGJ0BbYEBjgE1Om+AASqAAYYBigEEVknLAcEBCCNaARE3ax8KJ9wD0gE=",
    "吉林": "ATXAygGkQjx0TBVKWy88lAEqInBbC1kqB045JxkmiwEpAy1FCWXCAXVXK2ZlARFwvwEGPUaBAg1PQgdo6QErCUfDAToXMUILNlElSSyBAaoBMlCfARM7WAp6eVI4AUN8gQEhW15lKTdcCLIBsAFAP6wBGSosOVS4AQZUVigL",
    "黑龙江": "AUiKwQGcSE4OCGdQQYICDj5FwAEFEm9mAixldlhmwQFGCgQujAEqGiU6KAhNkgErInxDoAFqGk5I1AE/JhYAPJoBpAE22AF4ThNsTiiDA0FxUbECBUdUApoBVwGPAW7TAiI5MA5ShwGkAUfYAb0BvAGTAQT5AVrbAhdLEUA3f1uEAT9CLnwzHyNKlwGaAgeQAU66AXufAbsBB7UBUQ03wQE1Tu8C7QF6fUQYDSA+FQEndxckP0AC",
    "上海": "Agb0vAG8MEpDhgEUCiaBAWxZUwXKvgG0MYEBMicVMil+Cw==",
    "江苏": "ASemtwGANhsZS25DDw8zeDEsP1gHGD9SBitnOAUQUVILHDBCGRNLZRwaMz0xEjtMHxlD7gEVdFGuAZ4BITiaARVrjgFdJIEB1ALVAWICQE0RX3knBy08Rys1Fg==",
    "浙江": "ASCGuQGaLEoJFpsBSAdEMiBHYhg6NS56UgoZOHIeEVIuKB8+SBcGaiEOPi7RAYABJCg3OmExc1I7ByNfJwcgL2cJG3OLAWlYrwE=",
    "安徽": "ATGYtgGSNVc7Jzw7CgNdORELSU0APGtWIzggAJcBURsZP4oBQzs/TK0BYDI4FyNNZEpAQ5wBIXJoAUxoCh8wUmI7KG8NDk5jPkRQGTRmGxRMQRoRK0sDH143BixoUQUXQFcIlwF0NSVQIQQr",
    "福建": "AS34uQGCJw86KDECKjIGHyxMGzYaDyoVJSceMEwXIEYkSTZIIBUzPhgRLFI4JzphFx9IQzFHCCWqAcMBZSskXz0aS3tZCl1dZTOzAWoPGjc6CiCdAUA9rAGQAQc8YgkkNBsMSBg=",
    "江西": "ASvWuAH4LSUkWwI/RGNJJE4tGk05mQEKKysjDAgh2QE9Eys6gwGFAZkBCCcyBgGPATIRHVM4AC0ZDXMUJWQiKB1xcy4lygE6Vi0EggGcAf4BEUh8WiFEaEYsI3w6GDAXYD86IjA=",
    "山东": "ASvqtQGQNhA0RBBMbZwBMi47KAhgemYKOmaCAUwZLiQADR1UEAM0OBAXHqABFEgwaAskYm8icxenAU5jG2FvUQFNUkZESzZHD4EBMFtZfwCjAWV7jQEDpQGYAT7/AdMBUBFCTZwBCg==",
    "河南": "ASqQsAHIMmIOLB8+HBZxlAEPBSc2E0IcHCsoOk4WBJ4BNx9VJDtsUAQKRjoSBVhGAzw3TCILSl9EcwU7TE8SgALUAZMBQRZObxfrAT4TkQFjO9UBCQArYSvtAS+wAdcCtAFjYgE=",
    "湖北": "ATPCrQHqM50CFiMZRg9UV3MFGTsScWo/ClWjAWE9InkhHi0bZywWcpEBOmZ2IDQfNh4bODIK1AEpYEuUATIKQWJSJk8dJzorUkSoARwHIiQLLCx+A0uuATxAXRpVXEEbNRQGKHcBMYQBPRsrIK8BFZUBNmF2",
    "湖南": "ATOErwHUJiJYXgkqLSA8IxxMInQjKIoBLho3AB5UMRICkAExBQcohgGqARNWa1QeKCVQYVEhIhggkwExX0zTASoxCQxFmwEKZ2sNczbVAYUBYYgBChpJPwsBSSgDLFU4QDovRkqGAQsRPzwRZ68BPCIoGQNFZBQ=",
    "广东": "ATe4sQHaIhhoKjliIC4XESQmGiQxPDhOIQ4sJBuIAShMcjwaScwBOQkZOHMGBEVVLsMBOzMoclYFKIUBDQcmUxlBKE8hHFGfATIxYQCLAWtnB3N5QQ1NQQYIPU0BKykYLy9jNo8BVAooKklmMCq2AlIiJp4BCiA6JDM2RA==",
    "广西": "ATiIqwHWKBs7VwMkAgspQRYLPTcuLUFHD21gLUulATcZP6EBSl9LJxYkUUIYLEuUAQwmLxdLVRMNQf4BNTdDHGM8AU5HqAETUCZmFQojeA4gTFgKBz5CBQ5OekIIdGxoEJYBcQ0ERicaOyFosAE7EhJAhQEMRUk5MCVBNRo=",
    "海南": "AQmGrAGmH6EBFYMBcQCrAbwBRbgBZmzeAUVQbRE=",
    "重庆": "ATCapgHKLBQ8MEs+VkgFBEJGBBgvWBgETz4LCzcaIAY1RgkurAEzSBsNM2gfGxkaKlQhJH4sPiFsUiYTEGZVTlkErwFeGys6O0cjQ4sBSQpTnwFBASE6QRlPMikfGE1RWUodFEVSBxhF",
    "四川": "AVmKngHAKgUjSjEVIyY9YiliOhwdOiAXugF6YhBYPhIFRnQHIREoOx8lNiliNDJPugEOBUhxJkJYUjchVFEIE0ZJHlJaJTo4NPYBT1SgAUoJRIwBSCQ5PDI4aRNrTC0TGziBARFLMFcfGS43PW0IRSQaYi82yQEqM2SZAUNEVTc/SRMCYCljZRgIb10EBx0xLjkXLVIfP6sBVFu8AXUYV0lMVUlZCDOgAUeGAcEBOSNIUyjTAyoxBkpAPFxnHyM6VUooWI0B",
    "贵州": "ATreqgHCLCM9PwYLOhkfDDg9DANQVxcXMD0AC0VHBj1VL0wRRVE4RS84T0oJBTuxAQMhSz0PZSQlKS8kQUssaXgkMjdHmwFoUTtlKBVgTKIBSRpApgE4Lkw0TyYWJCdeUkArDD5CFQwqIwFYBCJQLygCSioMBjyRAQSGAWInsgE=",
    "云南": "AVnGpAGkKzFQbSszaCQucwgGRT0RD1d5YRS/ATUZGx6RAT3nAfYCSSc5ViAkW2hRe0HCAQFJRRoSkQE/FxE2Hy8kexgeNhcA0QJPPxsQWWsQLTEVAzswIy8/GBNYMp4BDClFKiMCUYYBNy8lH3OiARU2c0QDbEAUa2wPDl43fBgweAswRmhBOkoqKxYoQDkgPjQXSBwcQlouKikULGQiG26TAQsdRmkCES5EdmdSSJwBMTh3IytqQkwwIyYqZiM+EBg0",
    "西藏": "AWqWjAGyOPcBTs8BCeUBM4UBZ28UsQFNzQEIHzZjCpsBX/sBKn3BAZcBC0tBBFdeXSBzQzUtSj8ZAktCLwB1RElyAUpLxgFFFC06UIgBDRA32gFjQk9oGEhtTCE2FgNDegY4WyY0LDU6KGo5sAEKbDImEwtrKDM0dm5YiAJNKCo8IQNFVA0Ue8gBBo4BHlxupAKMAWwJpAFhOhwkhAFyTyAwEjVAGBGSAUYZHE4dtgJHVDokhQHCAVMkVwgJX3UNDEF1LAU7IyxdDQ1SRxgcGHk2XS97CmM0lwEDjwFM6wEkjwGaAS42G0QcHjkSGUA+NAhKTyI6Dg==",
    "陕西": "ATW8rAGINh04TJYBLZYCVGw5fkg0TKoBFTpXP20kDiE/AakBpwEEUTUGA0mBAQtZNkk3AIsBjAJpB9EBqwEDFj1DEcMBIgg9NSVSKT1bIkF5BjMtKk1TDxQpWCBML4IBEiY9JBpsS2IYogFtPgIIrgF0BosBes4BBCAfQi6DAfgB",
    "甘肃": "AXO2pgHsNx1jXSIgEjksSw4cSEWoAWkqCCpjAJkBWgJsnAF2FVaVARFBLW8gbR0kKzstWRgTMDMNGVyXAmCSAU4LeLsBA0kxGSBBJwFGiwFoLCyHAeQB1QEnCYMBlQFJHyh5M5kBqQGlARFvrQKWARgMM+4BHyZR5AEKcDFSEBhMNgMTeuIBUSYwPBMwIIYCqwENOqoBQzpBoAEZgAF7JRl8lQEZTTELCjcvFCkhFi9fPQI3Qi07MckBNiUnUmeOAQ8BX3ZGP2iaAUQ0Y8oBKTA1GWFGI14NRBwHJloEFjQzJCYkiAEEIUI+XFEqNiYHPsQBIUQSFT6sAQQC3AGFAmAZLm8ADx8NhQFiKwtBQQM=",
    "青海": "AVzWoAHqOEt4Hih3bp8BGjlCqQFEDjmFAqwBLx87FCUv4QFSFHk1BBdLUQ9vMuMBCSVS7QEgCzRxDecDfSIvMhABdW4xLl1xIwIvPAsIV9cBJgspZwVMJQdJPTMaPzoRLZcBXnV2P6gBB5ABS5gBBGQzfAleMHo1GxdIFw5RXg4uKwhCajELQnYOBFxQAUtKUGZLVlhKdhdIoQFmT1odIEBCVyYeMi0IHl4DB3BmFx5WeRpFhAG4AS9oOEEuAThgPhUwaBwXKjIMGk4tGA==",
    "宁夏": "ARfOpwH8OQhmRi7rAWBijgFJRn1dKd0BpQJJTgMHKWopRqcBG0fEAW0OWmQYAEJVGhs+OBwFUnwF",
    "新疆": "AV3OlgHiQtMBhAIQNokBCPEBfo0ELCdORlgEjAGFAbgBoQFQYQndAXYddrkBBz11nQEXJy0H4QF1J4EDSJcBvwI6U5kBJPsCXWY3UKECUx0sG0MLF58BiwOBAUtHsQECb4kBewsVTEcpTw4OI8EBPwJTWStESQdP1AEZBqEBNDN/IQEhtgEXCi1SCTqpAVAUgAFPvAEFFzM0eZgBOZgBHn7CAfwBKZwBYGQJIDXOAQeyAU5oFUwcWFaKAzaaAlEuKrgBMSgSD1I7DAEwciQDHpcBcgJ2MQ8hMM4Dama4AqYBEpoBqgF6NCAnlgFKGIgB",
    "台湾": "AQmYvAGII1ZrzAGOBAZ6SyJnNbcBiwIPfThr",
    "香港": "AQaWsgGUIyM9LBwoGRwuQRA=",
    "澳门": "AQe2sQHGIgoEAwwDBAMAAQcEBQ==",
}

# 南海诸岛九段线（开放折线）
DASH = "CgLuvwG2JjfjAQK+vgH0IZUBswECxLsB4B1vzwEChLoBihkA0QECmrkBhBFa3AEC0rUBvgyPAacBAtSuAagF2AFGApypAbIJDdgBAvyrAcgRNsoBAtSrAdYXb9QB"

# 南海诸岛小岛位置（插图里的点）：(lon, lat)
SOUTH_DOTS = [
    (109.69, 7.47), (110.01, 7.88), (110.49, 7.80), (110.52, 8.12), (110.63, 8.02), (111.49, 8.53),
    (111.51, 17.09), (111.52, 16.45), (111.57, 7.56), (111.59, 7.82), (111.59, 16.46), (111.62, 16.20),
    (111.68, 7.91), (111.68, 8.66), (111.71, 7.69), (111.71, 16.58), (111.76, 16.50), (111.78, 16.23),
    (111.80, 16.05), (111.98, 8.07), (112.03, 16.34), (112.04, 3.85), (112.20, 8.87), (112.23, 8.84),
    (112.23, 15.72), (112.24, 3.88), (112.24, 16.77), (112.24, 16.98), (112.27, 3.96), (112.27, 8.87),
    (112.34, 16.94), (112.37, 5.63), (112.37, 8.93), (112.47, 16.29), (112.49, 5.75), (112.53, 16.03),
    (112.54, 5.65), (112.54, 9.54), (112.54, 16.51), (112.55, 5.79), (112.56, 5.96), (112.58, 5.10),
    (112.59, 8.83), (112.61, 5.52), (112.65, 5.38), (112.66, 16.40), (112.68, 5.08), (112.68, 16.34),
    (112.85, 8.90), (112.92, 7.85), (112.93, 5.02), (112.96, 8.42), (113.23, 6.31), (113.25, 8.09),
    (113.33, 8.20), (113.60, 6.94), (113.62, 10.24), (113.68, 8.99), (113.68, 9.22), (113.80, 7.62),
    (113.82, 7.37), (113.86, 10.07), (113.88, 15.48), (113.92, 8.87), (113.94, 7.98), (113.96, 15.83),
    (113.98, 8.82), (114.02, 8.84), (114.09, 10.93), (114.12, 16.00), (114.18, 9.37), (114.22, 8.75),
    (114.26, 7.74), (114.28, 10.27), (114.28, 16.05), (114.47, 15.59), (114.48, 16.05), (114.53, 10.75),
    (114.54, 10.86), (114.57, 8.13), (114.60, 15.63), (114.64, 8.87), (114.64, 11.48), (114.65, 9.95),
    (114.69, 7.59), (114.70, 9.72), (114.71, 8.20), (114.72, 10.35), (114.72, 11.46), (114.75, 11.06),
    (114.76, 16.20), (114.80, 8.13), (114.85, 7.21), (114.89, 7.99), (114.91, 16.03), (114.93, 10.88),
    (114.98, 7.50), (115.01, 11.08), (115.24, 8.36), (115.28, 8.50), (115.30, 10.19), (115.40, 13.95),
    (115.45, 9.38), (115.54, 8.49), (115.55, 9.90), (115.78, 10.45), (115.79, 10.52), (115.88, 9.73),
    (115.96, 9.29), (116.07, 10.10), (116.18, 9.58), (116.30, 8.89), (116.48, 9.16), (116.49, 9.80),
    (116.54, 10.36), (116.57, 9.73), (116.67, 10.50), (116.72, 9.04), (116.72, 16.34), (116.75, 11.47),
    (116.85, 10.48), (117.20, 10.73), (117.28, 10.33), (117.29, 11.05), (117.35, 10.70), (117.37, 10.08),
    (117.67, 11.03), (117.75, 15.17), (117.80, 10.80),
]

def _uv(buf: bytes, i: int) -> tuple[int, int]:
    """读一个无符号 varint，返回 (值, 新下标)。"""
    n = 0
    shift = 0
    while True:
        b = buf[i]
        i += 1
        n |= (b & 0x7F) << shift
        if not b & 0x80:
            return n, i
        shift += 7


def _sv(buf: bytes, i: int) -> tuple[int, int]:
    n, i = _uv(buf, i)
    return (n >> 1) ^ -(n & 1), i


def _decode(s: str) -> list[list[tuple[float, float]]]:
    """解 base64 折线组：环数 → 每环点数 + 首点绝对、后续 delta（0.01°）。"""
    buf = base64.b64decode(s)
    i = 0
    nr, i = _uv(buf, i)
    out = []
    for _ in range(nr):
        np_, i = _uv(buf, i)
        ring = []
        x = y = 0
        for _j in range(np_):
            dx, i = _sv(buf, i)
            dy, i = _sv(buf, i)
            x += dx
            y += dy
            ring.append((x / 100.0, y / 100.0))
        out.append(ring)
    return out


_CACHE: dict[str, list[list[tuple[float, float]]]] | None = None
_BBOX: dict[str, list[tuple[float, float, float, float]]] | None = None


def polygons() -> dict[str, list[list[tuple[float, float]]]]:
    """{短名: [[(lon, lat), ...], ...]}，首次调用解码后缓存。"""
    global _CACHE
    if _CACHE is None:
        _CACHE = {k: _decode(v) for k, v in ENC.items()}
    return _CACHE


def nine_dash() -> list[list[tuple[float, float]]]:
    return _decode(DASH)


def _pip(x: float, y: float, ring: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / (yj - yi) + xi):
            inside = not inside
        j = i
    return inside


def province_of(lat: float, lon: float) -> str:
    """坐标落在哪个省级行政区（短名）；不在陆地上返回空串。

    只按简化后的省界判定（0.12°），城市里跑步离省界通常几十公里，边界误差不影响。
    """
    global _BBOX
    polys = polygons()
    if _BBOX is None:
        _BBOX = {}
        for k, rings in polys.items():
            _BBOX[k] = [(min(p[0] for p in r), min(p[1] for p in r),
                         max(p[0] for p in r), max(p[1] for p in r)) for r in rings]
    for k in ORDER:
        for (x0, y0, x1, y1), ring in zip(_BBOX.get(k, []), polys.get(k, [])):
            if x0 <= lon <= x1 and y0 <= lat <= y1 and _pip(lon, lat, ring):
                return k
    return ""
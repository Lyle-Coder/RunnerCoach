"""把查看器打成单文件 HTML：Leaflet、路线、几何、路网全部内联。

用途：预览面板按 index.html 打开时可能落到别的页面；单文件独立命名后
可直接双击，或作为独立 artifact 打开，不依赖同目录资源与本地服务器。

用法:
    python preview/routeplanner/build_standalone.py
"""
from __future__ import annotations

import re
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main():
    html = (HERE / "index.html").read_text(encoding="utf-8")
    css = (HERE / "leaflet" / "leaflet.css").read_text(encoding="utf-8")
    leaflet = (HERE / "leaflet" / "leaflet.js").read_text(encoding="utf-8")
    network = (HERE / "network.js").read_text(encoding="utf-8")
    geometry = (HERE / "geometry.js").read_text(encoding="utf-8")
    routes = (HERE / "routes.js").read_text(encoding="utf-8")

    # 内联 CSS 里的图片是 layers/marker 图标，本页不用，去掉避免 404
    css = re.sub(r"url\(images/[^)]+\)", "none", css)

    html = html.replace(
        '<link rel="stylesheet" href="leaflet/leaflet.css">',
        "<style>\n" + css + "\n</style>")
    html = html.replace(
        '<script src="leaflet/leaflet.js"></script>',
        "<script>\n" + leaflet + "\n</script>")
    html = html.replace(
        '<script src="network.js"></script>',
        "<script>\n" + network + "\n</script>")
    html = html.replace(
        '<script src="geometry.js"></script>',
        "<script>\n" + geometry + "\n</script>")
    html = html.replace(
        '<script src="routes.js"></script>',
        "<script>\n" + routes + "\n</script>")

    # 单文件版走在线高德瓦片；离线时仍有浅色网格背景，路线不会消失
    html = html.replace(
        'L.tileLayer("tiles/{z}/{x}/{y}.png", {\n'
        '  minZoom:11, maxZoom:15, maxNativeZoom:15, tileSize:256,\n'
        '  attribution:"© 高德地图 · 本地缓存"\n'
        '}).addTo(map);',
        'L.tileLayer("https://webrd0{s}.is.autonavi.com/appmaptile'
        '?lang=zh_cn&size=1&scale=1&style=7&x={x}&y={y}&z={z}", {\n'
        '  subdomains:"1234", minZoom:10, maxZoom:18, maxNativeZoom:18, tileSize:256,\n'
        '  attribution:"© 高德地图"\n'
        '}).addTo(map);')

    html = html.replace(
        "<title>路径规划样例 · 3–100 km</title>",
        "<title>路径规划样例 · 独立版 · 3–100 km</title>")
    html = html.replace(
        "#map{flex:1;min-height:0;background:#eef1f4}",
        "#map{flex:1;min-height:0;background-color:#eef1f4;"
        "background-image:linear-gradient(#e3e8ee 1px,transparent 1px),"
        "linear-gradient(90deg,#e3e8ee 1px,transparent 1px);"
        "background-size:32px 32px}")

    out = HERE / "route-samples-standalone.html"
    out.write_text(html, encoding="utf-8")
    print("→", out, f"{out.stat().st_size/1024:.0f} KB")


if __name__ == "__main__":
    main()

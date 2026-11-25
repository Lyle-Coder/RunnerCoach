# -*- coding: utf-8 -*-
"""SPA 静态托管：一处实现，两处调用。

两处分别是：

- 云端 `server/spa.py`：根是 `server/web/spa/`，产物由 `npm run build` 写进去
- App 里 `garmin_cn/serve.py`：根是 `garmin_cn/spaweb/`，构建时随 Python 一起
  打进 APK（`android/sync_python.sh` 负责拷）

以前云端那份是自己写的，App 要用就得再写一遍——「同一件事两份实现」正是这轮
重构要消灭的东西，所以抽到这里，两边只传根目录进来。

`inject` 是给 App 用的：同源页面没法知道自己「被装进了 App」，需要宿主注入
一小段运行时配置（旧页面在哪、接口前缀）。云端不传，行为完全不变。
"""
from __future__ import annotations

import mimetypes
import urllib.parse
from pathlib import Path

_MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
    ".map": "application/json; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
}

def _missing_page(root: Path) -> bytes:
    """没找到产物时的那一页。

    把**实际找过的目录**写出来：桌面端是「忘了 npm run build」，App 里则是
    「构建时没把 spaweb 同步进包」。两种原因长得很像，写一行路径能省一次来回。
    """
    from html import escape

    return ("""<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>新版还没构建</title>
<style>body{margin:0;background:#070B12;color:#E9F0F8;font:15px/1.7 -apple-system,
system-ui,"PingFang SC",sans-serif;padding:32px}code{color:#9CC6FF}
a{color:#9CC6FF}.p{color:#7A8DA4;font-size:12px;word-break:break-all}</style>
<h3>新版前端还没有构建产物</h3>
<p>在仓库根目录执行：</p>
<pre><code>cd web &amp;&amp; npm install &amp;&amp; npm run build</code></pre>
<p>产物会写到 <code>server/web/spa/</code>，刷新本页即可。</p>
<p class="p">找的是：""" + escape(str(root)) + """</p>
<p><a href="/app">回到旧版页面</a> · <a href="/">回首页</a></p>""").encode("utf-8")


def inject_into_index(html: str, inject: str) -> str:
    """把一小段 `<script>` 插到 `</head>` 前（没有 head 就插到开头）。"""
    if not inject:
        return html
    if "</head>" in html:
        return html.replace("</head>", inject + "</head>", 1)
    return inject + html


def _send(handler, path: Path, code: int = 200, cache: str = "no-store",
          body: bytes | None = None, root: Path | None = None) -> None:
    if body is None:
        try:
            body = path.read_bytes()
        except OSError:
            body = _missing_page(root or path.parent)
            path = Path("index.html")
            code, cache = 200, "no-store"
    mime = _MIME.get(path.suffix.lower()) or (
        mimetypes.guess_type(path.name)[0] or "application/octet-stream")
    handler.send_response(code)
    handler.send_header("Content-Type", mime)
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", cache)
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.end_headers()
    try:
        handler.wfile.write(body)
    except (BrokenPipeError, ConnectionResetError):
        pass
    handler.close_connection = True


def serve(handler, root: Path, inject: str = "", prefix: str = "/next") -> None:
    """把 `/next/...` 映射到 `root`。未知路径回 `index.html`（history 回退）。"""
    rel = urllib.parse.unquote(urllib.parse.urlsplit(handler.path).path)
    if prefix and rel.startswith(prefix):
        rel = rel[len(prefix):]
    rel = rel.strip("/")

    root = Path(root)
    index = root / "index.html"
    if not rel:
        return _send_index(handler, index, inject)

    # 只认这一层：`assets/x-hash.js` 这种。目录穿越靠 resolve 后校验前缀挡住。
    target = (root / rel).resolve()
    try:
        target.relative_to(root.resolve())
    except ValueError:
        return _send_index(handler, index, inject)
    if target.is_file():
        if target.name == "index.html":
            return _send_index(handler, target, inject)
        # 带 hash 的产物可以长缓存；其余每次协商
        long_cache = rel.startswith("assets/") and "-" in target.stem
        return _send(handler, target,
                     cache="public, max-age=31536000, immutable" if long_cache
                     else "no-store")
    # history 回退：前端路由的深链接（/next/history）不该 404
    return _send_index(handler, index, inject)


def _send_index(handler, index: Path, inject: str) -> None:
    try:
        html = index.read_text(encoding="utf-8")
    except OSError:
        return _send(handler, index, root=index.parent)   # 「还没构建」那一页
    body = inject_into_index(html, inject).encode("utf-8")
    _send(handler, Path("index.html"), body=body)

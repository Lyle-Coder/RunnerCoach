# -*- coding: utf-8 -*-
"""SPA 静态托管：`/next/*` → `server/web/spa/`。

为什么单独一个模块
------------------
`webapp.py` 已经 2000 多行，再往里塞静态文件服务只会更糟。这里只做三件事：
白名单取文件、给对的 Content-Type、SPA 的 history 回退（未知路径一律回
`index.html`，由前端路由决定画哪页）。

构建产物不进仓库：`cd web && npm run build` 会把 dist 直接写到这里。
没有构建产物时给出人话，而不是 404——服务端重启后忘记构建是最常见的一种
「页面打不开」。
"""
from __future__ import annotations

import mimetypes
from pathlib import Path

SPA_DIR = Path(__file__).resolve().parent / "web" / "spa"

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

_MISSING = """<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>新版还没构建</title>
<style>body{margin:0;background:#070B12;color:#E9F0F8;font:15px/1.7 -apple-system,
system-ui,"PingFang SC",sans-serif;padding:32px}code{color:#9CC6FF}
a{color:#9CC6FF}</style>
<h3>新版前端还没有构建产物</h3>
<p>在仓库根目录执行：</p>
<pre><code>cd web &amp;&amp; npm install &amp;&amp; npm run build</code></pre>
<p>产物会写到 <code>server/web/spa/</code>，刷新本页即可。</p>
<p><a href="/app">回到旧版页面</a></p>"""


def _send(handler, path: Path, code: int = 200, cache: str = "no-store",
          head_only: bool = False) -> None:
    try:
        raw = path.read_bytes()
    except OSError:
        raw = _MISSING.encode("utf-8")
        path = Path("index.html")
        code, cache = 200, "no-store"
    mime = _MIME.get(path.suffix.lower()) or (
        mimetypes.guess_type(path.name)[0] or "application/octet-stream")
    handler.send_response(code)
    handler.send_header("Content-Type", mime)
    handler.send_header("Content-Length", str(len(raw)))
    handler.send_header("Cache-Control", cache)
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.end_headers()
    if not head_only:
        try:
            handler.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass
    handler.close_connection = True


def handle(handler) -> None:
    """`/next` 与 `/next/...`。`/next` 前缀由调用方剥掉。"""
    import urllib.parse

    rel = urllib.parse.unquote(urllib.parse.urlsplit(handler.path).path)
    if rel.startswith("/next"):
        rel = rel[len("/next"):]
    rel = rel.strip("/")

    if not rel:
        return _send(handler, SPA_DIR / "index.html")

    # 只认这一层：`assets/x-hash.js` 这种。目录穿越靠 resolve 后校验前缀挡住。
    target = (SPA_DIR / rel).resolve()
    try:
        target.relative_to(SPA_DIR.resolve())
    except ValueError:
        return _send(handler, SPA_DIR / "index.html")
    if target.is_file():
        # 带 hash 的产物可以长缓存；其余（index.html）每次协商
        long_cache = rel.startswith("assets/") and "-" in target.stem
        return _send(handler, target,
                     cache="public, max-age=31536000, immutable" if long_cache
                     else "no-store")
    # history 回退：前端路由的深链接（/next/history）不该 404
    return _send(handler, SPA_DIR / "index.html")

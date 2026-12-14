# -*- coding: utf-8 -*-
"""分享页 `/s/<token>`：给没有装 App 的人看的一张图。

服务端渲染，不依赖 JS——朋友圈、微信里点开就要立刻看到图，弱网下多一次
JS 往返就是一片白。页面里只有：图、几个数字、一句「这是什么」。

两件必须做的事：
- `X-Robots-Tag: noindex` + `<meta name="robots">`：分享是给朋友的，不是发公网
- 不加任何账号信息：别人打开这个链接，拿不到分享者的手机号、组、其他活动
"""
from __future__ import annotations

import html
import urllib.parse

from garmin_cn import i18n as I18N
from pathlib import Path

import share


def _e(v) -> str:
    return html.escape(str(v or ""), quote=True)


def _pace(sec) -> str:
    try:
        s = int(sec)
    except (TypeError, ValueError):
        return ""
    if s <= 0:
        return ""
    return f"{s // 60}'{s % 60:02d}\""


def _dur(sec) -> str:
    """时长：不到一小时给 42'18"，超过给 1:05:30。和卡片上的写法一致。"""
    try:
        s = int(sec)
    except (TypeError, ValueError):
        return ""
    if s <= 0:
        return ""
    if s < 3600:
        return f"{s // 60}'{s % 60:02d}\""
    return f"{s // 3600}:{(s % 3600) // 60:02d}:{s % 60:02d}"


def render(meta: dict, base: str) -> str:
    token = _e(meta.get("token"))
    title = _e(meta.get("title") or "一次跑步")
    km = meta.get("km")
    km_txt = f"{float(km):.2f}" if km else ""
    pace = _pace(meta.get("pace_s"))
    ex = meta.get("extra") if isinstance(meta.get("extra"), dict) else {}
    hr = ex.get("hr")
    asc = ex.get("ascent")
    day = str(ex.get("date") or "")
    day_txt = ""
    if len(day) >= 10:
        try:
            import datetime as _dt
            _d = _dt.date.fromisoformat(day[:10])
            day_txt = f"{_d.month} 月 {_d.day} 日"
        except ValueError:
            day_txt = day[:10]
    img = f"{base}/s/{token}/card.png"
    # 顺序与卡片一致：距离 → 时间 → 配速 → 心率 → 爬升。
    # 图在微信里有时候加载不出来，这几格是别人唯一能看到的东西，不是装饰。
    pairs = (("公里", km_txt), ("时间", _dur(ex.get("dur_s"))),
             ("配速", pace), ("心率", f"{int(hr)}" if hr else ""),
             ("爬升", f"{int(asc)} m" if asc else ""))
    stats = "".join(
        f'<div class="s"><b>{_e(v)}</b><span>{_e(k)}</span></div>'
        for k, v in pairs if v
    )
    # 分享给朋友时这句话就是「这是什么」的答案：没有账号信息，也不提服务器。
    og_desc = " · ".join(x for x in (
        f"{km_txt} 公里" if km_txt else "", pace and f"配速 {pace}" or "",
        "来自 RunnerCoach") if x)
    when_html = (f'<div class="when">{_e(day_txt)}</div>' if day_txt else "")
    return I18N.localize_html(f"""<!doctype html><html lang="zh-CN"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="robots" content="noindex,nofollow">
<meta name="theme-color" content="#070B12">
<meta property="og:type" content="article">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{_e(og_desc)}">
<meta property="og:image" content="{_e(img)}">
<meta name="twitter:card" content="summary_large_image">
<title>{title} · RunnerCoach</title>
<style>
*{{box-sizing:border-box}}
body{{margin:0;background:#070B12;color:#E9F0F8;line-height:1.6;
  font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC",sans-serif;
  -webkit-font-smoothing:antialiased}}
.wrap{{max-width:520px;margin:0 auto;padding:14px 12px 40px}}
img{{width:100%;height:auto;display:block;border-radius:16px;
  border:1px solid rgba(255,255,255,.08)}}
.when{{font-size:12px;color:#7A8DA4;margin:14px 0 0}}
h1{{font-size:16px;font-weight:600;margin:8px 0 2px}}
.stats{{display:flex;flex-wrap:wrap;gap:16px 26px;margin:12px 0 0}}
.s b{{display:block;font-size:24px;line-height:1.2;font-variant-numeric:tabular-nums}}
.s span{{font-size:11px;color:#7A8DA4}}
.what{{margin:18px 0 0;font-size:12px;line-height:1.7;color:#7A8DA4}}
.foot{{margin-top:16px;padding-top:12px;border-top:1px solid rgba(255,255,255,.07);
  font-size:11px;color:#7A8DA4;display:flex;justify-content:space-between;gap:10px}}
a{{color:#9CC6FF;text-decoration:none}}
.miss{{padding:40px 4px;text-align:center;color:#A6B8CD}}
</style></head><body><div class="wrap">
<img src="/s/{token}/card.png" alt="{title}" width="1080" height="1920">
{when_html}
<h1>{title}</h1>
<div class="stats">{stats}</div>
<p class="what">RunnerCoach 把跑步记录整理成一张看得懂的图。图里的数据来自手表，
    这张链接 90 天后失效。</p>
<div class="foot"><span>RunnerCoach</span>
<a href="/app/login">我也想用 ›</a></div>
</div></body></html>""")


MISS = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow"><title>链接已失效</title>
<style>body{margin:0;background:#070B12;color:#A6B8CD;
font-family:-apple-system,"PingFang SC",sans-serif;text-align:center;padding:48px 20px}
b{display:block;color:#E9F0F8;font-size:17px;margin-bottom:8px}</style></head>
<body><b>这个链接打不开了</b>分享可能已经过期（默认保存 90 天），或者地址不完整。</body></html>"""


def _send(handler, raw: bytes, mime: str, code: int = 200,
          cache: str = "no-store") -> None:
    handler.send_response(code)
    handler.send_header("Content-Type", mime)
    handler.send_header("Content-Length", str(len(raw)))
    handler.send_header("Cache-Control", cache)
    # 分享页不该被搜索引擎收录：里面是某个人的训练记录
    handler.send_header("X-Robots-Tag", "noindex, nofollow, noarchive")
    handler.send_header("Referrer-Policy", "no-referrer")
    handler.end_headers()
    try:
        handler.wfile.write(raw)
    except (BrokenPipeError, ConnectionResetError):
        pass
    handler.close_connection = True


def _base(handler) -> str:
    """og:image 必须是绝对地址，抓取器不会补全相对路径。"""
    import os

    env = (os.environ.get("RC_PUBLIC_BASE") or "").strip().rstrip("/")
    if env:
        return env
    host = (handler.headers.get("Host") or "localhost").strip()
    return f"https://{host}"


def _lang(handler) -> str:
    al = (handler.headers.get("Accept-Language") or "").lower()
    return "en" if al.startswith("en") else "zh"


def handle(handler) -> None:
    """`/s/<token>` 与 `/s/<token>/card.png`（`/s/<token>.png` 也认）。"""
    lang = _lang(handler)
    path = urllib.parse.urlsplit(handler.path).path
    rel = path[len("/s"):].strip("/")
    if not rel:
        with I18N.use_lang(lang):
            return _send(handler, I18N.localize_html(MISS).encode("utf-8"),
                         "text/html; charset=utf-8", 404)

    if rel.endswith("/card.png") or rel.endswith(".png"):
        # 两种写法都认：`/s/<t>/card.png`（页面里用的）和 `/s/<t>.png`（手打的）。
        # 先剥后缀再取 token，别对整段做切片——`tok/card.png`[:-4] 会算出空串。
        token = rel[: -len("/card.png")] if rel.endswith("/card.png") else rel[:-4]
        meta = share.get(token, touch=False)
        if not meta:
            with I18N.use_lang(lang):
                return _send(handler, I18N.localize_html(MISS).encode("utf-8"),
                             "text/html; charset=utf-8", 404)
        p = share.png_path(token)
        try:
            raw = Path(p).read_bytes()
        except OSError:
            with I18N.use_lang(lang):
                return _send(handler, I18N.localize_html(MISS).encode("utf-8"),
                             "text/html; charset=utf-8", 404)
        # token 不可变，图片可以长缓存；换图就换 token
        return _send(handler, raw, "image/png", 200,
                     cache="public, max-age=86400")

    meta = share.get(rel, touch=True)
    if not meta:
        with I18N.use_lang(lang):
            return _send(handler, I18N.localize_html(MISS).encode("utf-8"),
                         "text/html; charset=utf-8", 404)
    return _send(handler, render(meta, _base(handler)).encode("utf-8"),
                 "text/html; charset=utf-8", 200, cache="no-store")

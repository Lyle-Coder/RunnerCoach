# -*- coding: utf-8 -*-
"""浏览器端行为测试：站内跳转不整页刷新、返回恢复滚动锚点、返回按钮指向上一级。

    python tools/test_spa_nav.py

为什么需要一个真浏览器
----------------------
这三件事全是浏览器的行为（`pushState` / `popstate` / `scrollY`），Python 侧看不
出来。App 的 WebView 也走同一套，所以这一步过了，手机上基本就是这个行为。

做法
----
起一个**同源代理**：把 `garmin_cn/serve.py` 的响应原样转发，只往 HTML 的
`</body>` 前插一段测试脚本，并在页面里塞一张慢图拖住 `load` 事件——这样
`--dump-dom` 会在脚本跑完之后才取 DOM，结果写在 `<title>` 里。

没有 Chrome 就跳过（不失败）：这套检查在 CI 上跑不了，本地才跑。
"""
from __future__ import annotations

import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from garmin_cn import serve as S      # noqa: E402

CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    "/usr/bin/google-chrome",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
]

# 注入的脚本：滚到 700 → 点第 5 行 → 回退 → 报路径与滚动位置。
TEST_JS = """
<script>
(async function(){
  const out = {};
  const wait = (ms) => new Promise(r => setTimeout(r, ms));
  try {
    await wait(1400);
    const rows = [...document.querySelectorAll('a.histrow')];
    out.rows = rows.length;
    if (rows.length < 6) { out.err = 'too few rows'; }
    else {
      window.scrollTo(0, 700);
      await wait(250);
      out.y0 = Math.round(window.scrollY);
      (rows[4] || rows[0]).click();
      await wait(800);
      out.path1 = location.pathname;
      out.y1 = Math.round(window.scrollY);
      const back = document.querySelector('.backlink');
      out.backLabel = back ? back.textContent.trim() : '';
      out.h1 = (document.querySelector('h1') || {}).textContent || '';
      history.back();
      await wait(900);
      out.path2 = location.pathname;
      out.y2 = Math.round(window.scrollY);
      out.rows2 = document.querySelectorAll('a.histrow').length;
    }
  } catch (e) { out.err = String(e); }
  document.title = 'RESULT ' + JSON.stringify(out);
})();
</script>
"""


def _chrome() -> str:
    for p in CHROME_CANDIDATES:
        if Path(p).is_file():
            return p
    for name in ("chrome", "chromium", "google-chrome"):
        got = shutil.which(name)
        if got:
            return got
    return ""


class Proxy(BaseHTTPRequestHandler):
    """同源代理：转发一切，只在 HTML 里插脚本 + 一张慢图。"""

    protocol_version = "HTTP/1.1"
    app_port = 0

    def log_message(self, *a):
        pass

    def _slow(self) -> None:
        time.sleep(5)
        body = (b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!"
                b"\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01"
                b"\x00\x00\x02\x02D\x01\x00;")
        self.send_response(200)
        self.send_header("Content-Type", "image/gif")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            pass

    def _proxy(self, method: str, body: bytes | None = None) -> None:
        if self.path.startswith("/__slow"):
            return self._slow()
        conn = http.client.HTTPConnection("127.0.0.1", self.app_port, timeout=30)
        try:
            conn.request(method, self.path, body=body,
                         headers={k: v for k, v in self.headers.items()
                                  if k.lower() not in ("host", "connection",
                                                       "content-length")})
            r = conn.getresponse()
            data = r.read()
            ctype = r.getheader("Content-Type") or "application/octet-stream"
            if "text/html" in ctype:
                text = data.decode("utf-8", "replace")
                if "</body>" in text:
                    text = text.replace(
                        "</body>", TEST_JS + '<img src="/__slow" width=1 '
                                             'height=1></body>', 1)
                else:
                    text += TEST_JS
                data = text.encode("utf-8")
            self.send_response(r.status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            if r.status in (302, 303) and r.getheader("Location"):
                self.send_header("Location", r.getheader("Location"))
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                pass      # 页面被关掉（慢图还没传完），不是错误
        finally:
            conn.close()

    def do_GET(self):
        self._proxy("GET")

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self._proxy("POST", self.rfile.read(n) if n else None)


def main() -> int:
    chrome = _chrome()
    if not chrome:
        print("· 没找到 Chrome，跳过（这套检查需要真浏览器）")
        return 0

    app_srv = ThreadingHTTPServer(("127.0.0.1", 0),
                                  partial(S._Handler, directory=str(ROOT)))
    app_srv.token = ""
    app_srv.daemon_threads = True
    Proxy.app_port = app_srv.server_address[1]
    threading.Thread(target=app_srv.serve_forever, daemon=True).start()

    proxy = ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
    proxy.daemon_threads = True
    threading.Thread(target=proxy.serve_forever, daemon=True).start()
    port = proxy.server_address[1]

    url = f"http://127.0.0.1:{port}/next/history"
    print(f"浏览器 {url}")
    prof = tempfile.mkdtemp(prefix="rc-nav-")
    try:
        out = subprocess.run(
            [chrome, "--headless=new", "--disable-gpu", "--no-first-run",
             f"--user-data-dir={prof}", "--dump-dom", url],
            capture_output=True, text=True, timeout=90, errors="replace")
        dom = out.stdout or ""
        title = ""
        i = dom.find("RESULT ")
        if i >= 0:
            title = dom[i + 7:].split("<")[0]
        if not title:
            print("× 没拿到脚本结果（页面可能没渲染出来）")
            print((out.stderr or "")[-400:])
            return 1
        r = json.loads(title)
        print("结果", json.dumps(r, ensure_ascii=False))
        ok = fail = 0

        def check(name: str, cond: bool) -> None:
            nonlocal ok, fail
            if cond:
                ok += 1
                print(f"  [ok] {name}")
            else:
                fail += 1
                print(f"  [x]  {name}")

        check("历史页有足够行", int(r.get("rows") or 0) >= 6)
        check("点日期行进了二级页",
              str(r.get("path1") or "").startswith("/next/day/"))
        check("二级页从顶端开始", int(r.get("y1") or 0) <= 2)
        check("二级页有「‹ 历史」返回", "历史" in str(r.get("backLabel") or ""))
        check("返回回到了历史页", r.get("path2") == "/next/history")
        check("返回后列表还在（不是整页重载）", int(r.get("rows2") or 0) >= 6)
        # 锚点：允许 ±40px 的误差（慢图/字体差异会让高度微动）
        check("返回后滚动位置恢复（±40px）",
              abs(int(r.get("y2") or 0) - int(r.get("y0") or 0)) <= 40)
        print(f"\n通过 {ok} 项，失败 {fail} 项")
        return 0 if not fail else 1
    finally:
        shutil.rmtree(prof, ignore_errors=True)
        proxy.shutdown()
        app_srv.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())

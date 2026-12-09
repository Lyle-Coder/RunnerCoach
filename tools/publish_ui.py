"""发布界面覆盖包：只有一份 CSS，改配色/间距/字号/藏一块，不用发 22 MB APK。

    python tools/publish_ui.py --host 39.106.174.153 --css web/override.css --notes "深色下卡片太亮"

为什么只发 CSS
--------------
代码包下发 Python 是可执行的：服务端被拿下就等于手机执行任意代码。那笔账在内测
阶段愿意付（自己的服务器、基版本校验），但不该为「调一下颜色」再开一条同样的口。
样式表改不了行为，也不允许出现 `url()` / `@import`（见 `garmin_cn/uipack.py`），
所以最坏情况只是「界面难看」，不会是「数据被带走」。

发布什么
--------
1. `ui-<version>.zip`：给客户端下载（里面只有 `ui/override.css`）
2. `override.css`：给浏览器里的 SPA 直接读（服务端 `ui_override.css()`）
3. `latest.json` + `by-base/<APK 版本>.json`：两份索引，和代码包同一个道理
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import subprocess
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REMOTE_DIR = "/opt/runnercoach/uipack"
sys.path.insert(0, str(ROOT))

from garmin_cn import uipack  # noqa: E402


def _gradle_version() -> str:
    f = ROOT / "android" / "app" / "build.gradle.kts"
    for line in f.read_text(encoding="utf-8").splitlines():
        if "versionName" in line:
            return line.split('"')[1]
    return "0.0.0"


def _ssh(a, cmd: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["ssh", "-i", a.key, "-o", "BatchMode=yes",
         "-o", "StrictHostKeyChecking=accept-new", f"{a.user}@{a.host}", cmd],
        capture_output=True, text=True, errors="replace")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True)
    ap.add_argument("--user", default="admin")
    ap.add_argument("--key", default=str(Path.home() / ".ssh" / "runnercoach_ed25519"))
    ap.add_argument("--css", required=True, help="要发布的 .css 文件")
    ap.add_argument("--version", default="", help="如 2.0.3-ui1；默认取 APK 版本 + 时间")
    ap.add_argument("--notes", default="")
    a = ap.parse_args(argv)

    src = Path(a.css)
    if not src.is_file():
        print(f"× 找不到 {src}")
        return 2
    # 和客户端同一套校验：`url()` 之类在发布这一步就拦掉，别等装到手机上才发现
    try:
        css = uipack._check(src.read_text(encoding="utf-8"))
    except ValueError as e:
        print(f"× 样式表不合规：{e}")
        return 2

    base_ver = _gradle_version()
    ver = a.version or f"{base_ver}-ui{int(time.time()) % 100000}"
    fname = f"ui-{ver}.zip"

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        z.writestr("ui/override.css", css)
    data = buf.getvalue()

    out = ROOT / "dist" / fname
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)

    meta = {"version": ver, "file": fname, "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "notes": a.notes, "published": time.strftime("%Y-%m-%d"),
            "base_version": base_ver}
    print(f"包    {fname}  {len(data) / 1024:.1f} KB  ({len(css)} 字符 CSS)")
    print(f"版本  {ver} · 适用 APK {base_ver}")
    print(f"SHA256 {meta['sha256'][:32]}…")

    remote_tmp = f"/tmp/{fname}"
    css_tmp = f"/tmp/ui-{ver}.css"
    up = subprocess.run(
        ["scp", "-i", a.key, "-o", "BatchMode=yes",
         "-o", "StrictHostKeyChecking=accept-new",
         str(out), f"{a.user}@{a.host}:{remote_tmp}"],
        capture_output=True, text=True, errors="replace")
    if up.returncode != 0:
        print("× 上传失败：", (up.stderr or "").strip()[:200])
        return 1
    (ROOT / "dist" / f"ui-{ver}.css").write_text(css, encoding="utf-8")
    up2 = subprocess.run(
        ["scp", "-i", a.key, "-o", "BatchMode=yes",
         "-o", "StrictHostKeyChecking=accept-new",
         str(ROOT / "dist" / f"ui-{ver}.css"), f"{a.user}@{a.host}:{css_tmp}"],
        capture_output=True, text=True, errors="replace")
    if up2.returncode != 0:
        print("× CSS 上传失败：", (up2.stderr or "").strip()[:200])
        return 1

    payload = json.dumps(meta, ensure_ascii=False)
    cmd = (f"sudo install -d -o runnercoach -g runnercoach {REMOTE_DIR} && "
           f"sudo install -d -o runnercoach -g runnercoach {REMOTE_DIR}/by-base && "
           f"sudo mv -f {remote_tmp} {REMOTE_DIR}/{fname} && "
           f"sudo chmod 644 {REMOTE_DIR}/{fname} && "
           # 浏览器里的 SPA 直接读这一份，不用解压
           f"sudo cp -f {css_tmp} {REMOTE_DIR}/override.css && "
           f"sudo chown runnercoach:runnercoach {REMOTE_DIR}/override.css && "
           f"sudo chmod 644 {REMOTE_DIR}/override.css && "
           f"printf '%s' '{payload}' | sudo tee {REMOTE_DIR}/latest.json >/dev/null && "
           f"printf '%s' '{payload}' | sudo tee "
           f"{REMOTE_DIR}/by-base/{base_ver}.json >/dev/null")
    r = _ssh(a, cmd)
    if r.returncode != 0:
        print("× 远端写失败：", (r.stderr or r.stdout or "").strip()[:300])
        return 1

    time.sleep(1)
    r = _ssh(a, f"sudo cat {REMOTE_DIR}/latest.json && sudo wc -c {REMOTE_DIR}/override.css")
    tail = (r.stdout or "").strip()
    print("→ 远端确认：", tail[:120].replace("\n", " "))
    if meta["sha256"] not in tail:
        print("× latest.json 与刚上传的不一致")
        return 1
    print("\n发布完成。生效方式：")
    print("  App：下次后台补传时取到，**重新加载页面**即生效（不用重启）")
    print("  浏览器：刷新页面即生效")
    print("  回滚：把上一版 zip 重新发一次（版本号改成新的），不走删除")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

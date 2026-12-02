# -*- coding: utf-8 -*-
"""把打好的 APK 发布到自己的服务器（替代 Gitee Release）。

    python tools/publish_apk.py --host 39.106.174.153
    python tools/publish_apk.py --host 1.2.3.4 --notes "修了结算页的空行"
    python tools/publish_apk.py --host 39.106.174.153 --prune      # 发完只留 1 个
    python tools/publish_apk.py --host 39.106.174.153 --prune-only  # 只清不发

它做三件事：
1. 从 `android/app/build.gradle.kts` 读出 versionName / versionCode；
2. 把 APK 传到服务器 `/opt/runnercoach/apk/`，顺手算 SHA256；
3. 写 `latest.json`（版本、文件名、大小、SHA256、日期、说明），
   App 打开时读的就是它。

为什么要有这一步而不是直接拷文件：客户端要判断"有没有新版本"，就得有人
告诉它版本号；APK 里虽然有版本，但从服务端解析 AndroidManifest 太重，
发布时写一份小 JSON 最省事，也顺便把 SHA256 落下来。
"""

from __future__ import annotations

import argparse
import hashlib
import base64
import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GRADLE = ROOT / "android" / "app" / "build.gradle.kts"
DEFAULT_APK = ROOT / "android" / "app" / "build" / "outputs" / "apk" / "release" / "app-release.apk"

REMOTE_DIR = "/opt/runnercoach/apk"


def _gradle_versions() -> tuple[str, int]:
    text = GRADLE.read_text(encoding="utf-8")
    name = re.search(r'versionName\s*=\s*"([^"]+)"', text)
    code = re.search(r"versionCode\s*=\s*(\d+)", text)
    if not name or not code:
        raise SystemExit("× 读不到 versionName / versionCode，检查 build.gradle.kts")
    return name.group(1), int(code.group(1))


def _ssh(args: argparse.Namespace, cmd: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["ssh", "-i", args.key, "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
         "-o", "StrictHostKeyChecking=accept-new", f"{args.user}@{args.host}", cmd],
        capture_output=True, text=True, errors="replace")


def _apk_py_version(apk: Path) -> str:
    """读 APK 里实际打包的 `garmin_cn.__version__`。

    `versionName` 只给系统和商店看；**App 里显示、代码包比对基线**用的是
    `garmin_cn.__version__`。两个不一致 = 用户装完还显示旧版本，而且新代码包
    会因「线上包适配 X、当前 Y」被客户端拒收 —— 2026-11-30 真踩过：gradle 写了
    2.1.34，`src/main/python` 里那份没同步，包内还是 2.1.33。
    """
    try:
        import io
        import marshal
        import zipfile

        with zipfile.ZipFile(apk) as z:
            blob = z.read("assets/chaquopy/app.imy")
        with zipfile.ZipFile(io.BytesIO(blob)) as inner:
            pyc = inner.read("garmin_cn/__init__.pyc")
        try:
            code = marshal.loads(pyc[16:])
            for c in code.co_consts:
                if isinstance(c, str) and re.fullmatch(r"\d+\.\d+\.\d+(-\d+)?", c):
                    return c
        except Exception:      # noqa: BLE001 - 解释器小版本不同就退到正则
            pass
        m = re.search(rb"(\d+\.\d+\.\d+(?:-\d+)?)", pyc)
        return m.group(1).decode("ascii", "replace") if m else ""
    except Exception:          # noqa: BLE001 - 读不到就不拦，提示一下
        return ""


def _prune(args: argparse.Namespace, keep_file: str, keep: int) -> int:
    """只保留最近 keep 个 APK，**latest.json 指向的那个永远不删**。

    远端目录属于服务账号，admin 用不了 rm —— 必须 sudo。按 mtime 排（刚发的
    那个最新），`grep -vx` 先把当前版本摘出来再 tail，就不会出现「清理把线上
    那个也删了、App 更新 404」。
    """
    keep = max(1, keep)
    if not keep_file:
        r = _ssh(args, f"sudo cat {REMOTE_DIR}/latest.json")
        try:
            keep_file = json.loads(r.stdout or "{}").get("file", "")
        except ValueError:
            keep_file = ""
        if not keep_file:
            print("× 读不到远端 latest.json，先发一次包再来清理")
            return 1
    print(f"→ 清理历史 APK（保留 {keep} 个，必留 {keep_file}）")
    cmd = ("cd " + REMOTE_DIR + " && "
           f"ls -1t *.apk 2>/dev/null | grep -vx '{keep_file}' | tail -n +{keep} "
           "> /tmp/_prune_apk.txt; "
           "n=$(wc -l < /tmp/_prune_apk.txt); "
           'if [ "$n" -gt 0 ]; then sudo xargs -r -a /tmp/_prune_apk.txt rm -f; fi; '
           "rm -f /tmp/_prune_apk.txt; "
           "echo \"$n\"; ls -1 *.apk | wc -l; du -sh " + REMOTE_DIR)
    r = _ssh(args, cmd)
    if r.returncode != 0:
        print("× 清理失败：", (r.stderr or r.stdout or "").strip()[:200])
        return 1
    lines = [x.strip() for x in (r.stdout or "").splitlines() if x.strip()]
    gone = lines[0] if lines else "?"
    print(f"  删掉 {gone} 个，剩 {lines[1] if len(lines) > 1 else '?'} 个，"
          f"目录 {lines[2] if len(lines) > 2 else '?'}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="发布 APK 到自建服务器")
    ap.add_argument("--host", required=True, help="服务器 IP")
    ap.add_argument("--user", default="admin")
    ap.add_argument("--key", default=str(Path.home() / ".ssh" / "runnercoach_ed25519"))
    ap.add_argument("--apk", default=str(DEFAULT_APK))
    ap.add_argument("--notes", default="", help="更新说明（弹窗里显示）")
    ap.add_argument("--version", default="", help="覆盖版本号（默认读 gradle）")
    ap.add_argument("--public-base", default="https://runnercoach.cn",
                    help="对外地址（写进提示与手动下载链接；走 443，证书可信）")
    ap.add_argument("--prune", nargs="?", type=int, const=1, default=0, metavar="N",
                    help="发布后只保留最近 N 个 APK（默认 1：只留刚发的）；不加就不动历史包")
    ap.add_argument("--prune-only", action="store_true",
                    help="只清理历史 APK，不上传（配合 --prune N）")
    ap.add_argument("--force", action="store_true",
                    help="线上已有同版本且内容不同时仍然覆盖（会让缓存继续发旧包）")
    ap.add_argument("--allow-mismatch", action="store_true",
                    help="包内 __version__ 与 versionName 不一致时仍然发布（不推荐）")
    a = ap.parse_args()

    if a.prune_only:
        return _prune(a, "", a.prune or 1)

    apk = Path(a.apk)
    if not apk.is_file():
        print(f"× 找不到 {apk}\n  先构建：cd android && build.bat assembleRelease")
        return 2

    version, code = _gradle_versions()
    version = a.version or version
    fname = f"RunnerCoach-v{version}-release.apk"
    data = apk.read_bytes()

    # 包内版本号必须和 versionName 一致：不一致的包发出去，用户装完仍显示旧版本，
    # 而且新代码包会被基线比对挡掉（两个 bug 都不报错，只「看起来没更新」）。
    got = _apk_py_version(apk)
    if not got:
        print("⚠ 读不出 APK 内的 garmin_cn.__version__，跳过一致性校验")
    elif got != version:
        print(f"× APK 里打包的 garmin_cn.__version__ 是 {got}，gradle 写的是 {version}")
        print("  多半是 android/app/src/main/python 没同步：")
        print("    cd android && bash sync_python.sh   # 然后重新 assembleRelease")
        if not a.allow_mismatch:
            return 3
        print("  （--allow-mismatch 已指定，继续发布）")
    meta = {"version": version, "version_code": code, "file": fname,
            "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
            "notes": a.notes, "published": time.strftime("%Y-%m-%d")}

    # 同名重发会撞上「永久缓存」：文件名里就是版本号，CDN/浏览器看到同一个名字
    # 就不再回源，用户装到的还是上一份字节。所以先问一句线上是不是已经发过
    # 这个版本、内容一样不一样。
    if not a.force:
        try:
            cur = json.loads((_ssh(a, f"sudo cat {REMOTE_DIR}/latest.json").stdout or "{}"))
        except Exception:      # noqa: BLE001 - 读不到就当没发过
            cur = {}
        if cur.get("version") == version and cur.get("sha256") \
                and cur["sha256"] != meta["sha256"]:
            print(f"× 线上已经有 {version}，但内容不同（sha256 不一致）")
            print("  同名文件会被 CDN/浏览器永久缓存，用户装到的还是旧字节。")
            print("  抬一个版本号再发；确实要覆盖就加 --force。")
            return 4

    print(f"包     {apk.name}  {len(data) / 1048576:.1f} MB")
    print(f"版本   {version} ({code})")
    print(f"SHA256 {meta['sha256'][:32]}…")

    # 先传到 /tmp，再 sudo 挪进目标目录：目标目录属于服务账号，admin 直接 scp
    # 写不进去，而 scp 用不了 sudo。
    remote_tmp = f"/tmp/{fname}"
    print("→ 上传")
    up = subprocess.run(
        ["scp", "-i", a.key, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new",
         str(apk), f"{a.user}@{a.host}:{remote_tmp}"],
        capture_output=True, text=True, errors="replace")
    if up.returncode != 0:
        print("× 上传失败：", (up.stderr or "").strip()[:200])
        return 1

    print("→ 落盘并写 latest.json")
    payload = json.dumps(meta, ensure_ascii=False)
    # 走 base64：备注里有单引号（Let's Encrypt）、中文、换行时，
    # `printf '%s' '{payload}'` 会被 shell 拆坏 —— 报错是
    # `unexpected EOF while looking for matching "'"`。
    b64 = base64.b64encode(payload.encode("utf-8")).decode("ascii")
    cmd = (f"sudo install -d -o runnercoach -g runnercoach {REMOTE_DIR} && "
           f"sudo mv -f {remote_tmp} {REMOTE_DIR}/{fname} && "
           f"sudo chmod 644 {REMOTE_DIR}/{fname} && "
           f"echo {b64} | base64 -d | sudo tee {REMOTE_DIR}/latest.json >/dev/null")
    r = _ssh(a, cmd)
    if r.returncode != 0:
        print("× 远端写失败：", (r.stderr or r.stdout or "").strip()[:300])
        return 1

    # 顺手校验：下这个文件本身（不是 /apk/ 目录——那个按设计就是 404），
    # 并且元数据里的 sha256 要和刚算的一致。
    time.sleep(1)
    r = _ssh(a, f"curl -s -o /dev/null -w '%{{http_code}} %{{size_download}}' -I "
                f"http://127.0.0.1:8088/apk/{fname}; echo; "
                f"sudo cat {REMOTE_DIR}/latest.json")
    out = (r.stdout or "").strip()
    print("→ 远端确认：", out[:60])
    if "200" not in out.split("\n")[0]:
        print(f"× 8088 上取不到 {fname}：检查防火墙是否放行 8088")
        return 1
    if meta["sha256"] not in out:
        print("× latest.json 里的 sha256 和刚上传的不一致")
        return 1

    # ---- CDN 预热 + 发布自检 -------------------------------------------
    # 上传成功 ≠ 用户能拿到。这里真去 CDN 拉一遍、对 sha256，再连查两次
    # 最新版接口确认没被缓存住（缓存住就等于「发版了但没人收到更新」）。
    _cdn_hint = "未配置（下载走主域名）"
    try:
        import cdnwarm

        _base = cdnwarm.remote_cdn_base(a)
        if _base:
            _cdn_hint = f"{_base}/apk/{fname}"
            print()
            print(f"→ CDN 自检（{_base}）")
            _okfile = cdnwarm.warm(a, _base, f"/apk/{fname}",
                                   meta["sha256"], len(data))
            _okapi = cdnwarm.check_latest(a, _base, "/v1/app/latest", version)
            if not (_okfile and _okapi):
                print("× CDN 自检没通过：先别指望客户端能更新到这一版")
                return 5
    except ImportError:
        pass                    # 单独跑脚本时可能没有 cdnwarm，不阻塞发布

    print()
    pub = (a.public_base or "").strip().rstrip("/")
    print("发布完成。客户端下次检查更新会读到：")
    print(f"  版本 {version} ({code})")
    if pub:
        print(f"  地址 {pub}/apk/{fname}")
        print(f"  CDN  {_cdn_hint}")
    else:
        print(f"  地址 http://{a.host}:8088/apk/{fname}")
    print("如果 App 里没弹更新，确认它连的服务端地址正确，且版本低于这个。")

    # 发布脚本默认不删旧包（怕误伤线上那个）：显式 --prune 才清；
    # 没加的话至少把「攒了多少」说出来，别让人一年后才发现目录 355MB。
    if a.prune:
        _prune(a, fname, a.prune)
    else:
        r = _ssh(a, f"ls -1 {REMOTE_DIR}/*.apk 2>/dev/null | wc -l")
        n = int((r.stdout or "0").strip() or 0)
        if n > 1:
            print(f"\n提示：{REMOTE_DIR} 里还有 {n} 个 APK，"
                  f"加 --prune 只保留最新的（--prune-only 可在不发版时清理）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())

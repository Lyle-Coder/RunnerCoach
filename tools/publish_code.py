"""发布代码包：把改动过的模块打成 zip 传到服务器（覆盖式更新）。

    python tools/publish_code.py --version 1.5.0-1 --notes "彩蛋文案"
    python tools/publish_code.py --version 1.5.0-1 --only easteregg   # 只发一个模块

为什么是「覆盖」而不是「替换」：APK 里始终带完整代码，这个包解压到客户端
私有目录后挂在 garmin_cn.__path__ 最前面，同名模块被盖掉，其余照旧。所以
下载失败、包损坏、离线首装，全都退回包里那份。

**只发增量是个陷阱**：`--only` 只用于「验证机制通不通」这种一次性实验。
正常发版请整包发（不加 --only）——半新半旧的模块组合会出「函数签名对不上」
这种最难查的错。
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import subprocess
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "garmin_cn"
REMOTE_DIR = "/opt/runnercoach/codepack"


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


def _prune(a) -> int:
    """只保留 latest.json 与 by-base/*.json 引用到的包。

    代码包是**按 APK 版本各留一份**的：`by-base/2.1.33.json` 指着一个具体
    文件名，删掉它就是让那批还没升级的用户下载 404。所以这里不按数量、
    也不按时间，只按「有没有被索引引用」判——没被引用的包等于没人能取到。
    """
    print("→ 清理历史代码包（只留 latest.json / by-base 引用到的）")
    cmd = ("cd " + REMOTE_DIR + " && "
           "keep=$( { sudo cat latest.json 2>/dev/null; "
           "sudo cat by-base/*.json 2>/dev/null; } | "
           "grep -o '\"file\"[[:space:]]*:[[:space:]]*\"[^\"]*\"' | cut -d'\"' -f4 | sort -u); "
           # 取不到索引就**一个都别删**：keep 为空时下面的循环会把 66 个包全判成
           # 「没被引用」，线上那批还没升级的设备就全下载 404 了。
           "if [ -z \"$keep\" ]; then echo ABORT; exit 3; fi; "
           "for z in code-*.zip; do [ -e \"$z\" ] || continue; "
           "echo \"$keep\" | grep -qx \"$z\" || echo \"$z\"; done > /tmp/_prune_pack.txt; "
           "n=$(wc -l < /tmp/_prune_pack.txt); "
           'if [ "$n" -gt 0 ]; then sudo xargs -r -a /tmp/_prune_pack.txt rm -f; fi; '
           "rm -f /tmp/_prune_pack.txt; "
           "echo \"$n\"; ls -1 code-*.zip 2>/dev/null | wc -l; du -sh " + REMOTE_DIR)
    r = _ssh(a, cmd)
    if r.returncode == 3 or "ABORT" in (r.stdout or ""):
        print("× 没读到 latest.json / by-base/*.json，为安全起见没有删任何包")
        return 1
    if r.returncode != 0:
        print("× 清理失败：", (r.stderr or r.stdout or "").strip()[:200])
        return 1
    lines = [x.strip() for x in (r.stdout or "").splitlines() if x.strip()]
    gone = lines[0] if lines else "?"
    print(f"  删掉 {gone} 个，剩 {lines[1] if len(lines) > 1 else '?'} 个，"
          f"目录 {lines[2] if len(lines) > 2 else '?'}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True)
    ap.add_argument("--user", default="admin")
    ap.add_argument("--key", default=str(Path.home() / ".ssh" / "runnercoach_ed25519"))
    ap.add_argument("--version", default="", help="包版本，如 1.5.0-1；默认取 gradle 版本 + 时间戳")
    ap.add_argument("--notes", default="")
    ap.add_argument("--only", default="", help="逗号分隔的模块名（不含 .py），只发这些")
    ap.add_argument("--prune", action="store_true",
                    help="发布后清掉没被 latest.json / by-base 引用的历史包")
    ap.add_argument("--prune-only", action="store_true",
                    help="只清理历史包，不上传")
    ap.add_argument("--force", action="store_true",
                    help="同版本文件已存在时仍然覆盖（会让缓存继续发旧包）")
    ap.add_argument("--probe", action="store_true",
                    help="额外塞一个 _packprobe.py：只有代码包真的接管导入才 import 得到，"
                         "用来验证机制（正式发版别开）")
    a = ap.parse_args(argv)

    if a.prune_only:
        return _prune(a)

    ver = a.version or f"{_gradle_version()}-{int(time.time()) % 100000}"
    only = {x.strip() for x in a.only.split(",") if x.strip()}

    # codepack.py 永不进包：它是「装载器」，必须始终来自 APK。
    # 否则一个坏包会把装载逻辑自己换掉，下一次连回退的能力都没有。
    ALWAYS_LOCAL = {"codepack.py"}
    # 自检脚本只在桌面端跑（`run.bat selftest` / `python -m garmin_cn.selftest`），
    # App 运行时没有任何地方 import 它；APK 打包脚本（android/sync_python.sh）
    # 早就 `rm -f selftest.py` 了，代码包这边一直忘了排除——白背 ~300KB 压缩体积
    # （占整包 ~14%，2026-12-19 用户反馈代码包越来越大）。
    DEV_ONLY = {"selftest.py"}
    # **必须递归**：`garmin_cn/routing/` 是子包，只 glob("*.py") 会漏掉它，
    # 线上就变成「ModuleNotFoundError: No module named 'garmin_cn.routing'」——
    # 页面明明是新版、引擎却不在包里（2026-12-11 真机撞到）。
    files = sorted(p for p in SRC.rglob("*.py")
                   if p.name not in ALWAYS_LOCAL and p.name not in DEV_ONLY
                   and "__pycache__" not in p.parts)
    if only:
        # 按文件名筛（和以前一样）：`--only routeui,routing` 里 routing 是子包，
        # 命中它目录下的任何一个文件都算带上。
        files = [p for p in files
                 if p.stem in only or p.parent.name in only]
    if not files:
        print("× 没有要发布的模块")
        return 2
    if not only and (SRC / "appapi.py") not in files:
        print("× 整包里没有 appapi.py，客户端会拒收")
        return 2

    fname = f"code-{ver}.zip"
    # 同版本重发：文件名就是版本号，客户端和 CDN 都会永久缓存，覆盖等于白改。
    if not a.force:
        try:
            r = _ssh(a, f"test -f {REMOTE_DIR}/{fname} && echo yes")
            exists = "yes" in (r.stdout or "")
        except Exception:      # noqa: BLE001
            exists = False
        if exists:
            print(f"× 线上已经有 {fname}，同名重发会被缓存住（客户端还会校验 sha256 失败）")
            print("  换个版本号（-N 加一）再发；确实要覆盖就加 --force。")
            return 4
    out = ROOT / "dist" / fname
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for p in files:
            # 子包要带上相对路径；as_posix 保证 Windows 上也用 `/`
            z.write(p, "garmin_cn/" + p.relative_to(SRC).as_posix())
        if a.probe:
            z.writestr("garmin_cn/_packprobe.py",
                       f'"""发布验证用的探针：这个文件只存在于代码包里。"""\n'
                       f'VERSION = "{ver}"\n')

    data = out.read_bytes()
    meta = {"version": ver, "file": fname, "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "notes": a.notes, "published": time.strftime("%Y-%m-%d"),
            "modules": len(files), "partial": bool(only),
            # 这个包是给哪个 APK 版本打的。客户端**必须**拿它和当前
            # __version__ 比对：代码包是覆盖式的，装在旧 APK 上等于把
            # 新 APK 的修复盖回去（实测过——1.5.1-1 盖住 1.5.2，
            # apk_fetch 直接消失，应用内更新报「未知操作」）。
            "base_version": _gradle_version()}
    print(f"包    {fname}  {len(files)} 个模块  {len(data) / 1024:.0f} KB")
    print(f"版本  {ver}" + ("（部分模块）" if only else ""))
    print(f"SHA256 {meta['sha256'][:32]}…")

    remote_tmp = f"/tmp/{fname}"
    up = subprocess.run(
        ["scp", "-i", a.key, "-o", "BatchMode=yes",
         "-o", "StrictHostKeyChecking=accept-new",
         str(out), f"{a.user}@{a.host}:{remote_tmp}"],
        capture_output=True, text=True, errors="replace")
    if up.returncode != 0:
        print("× 上传失败：", (up.stderr or "").strip()[:200])
        return 1

    payload = json.dumps(meta, ensure_ascii=False)
    # 两份索引：
    # - latest.json：最新那份，给**不带 base 参数**的老客户端（行为不变）
    # - by-base/<base>.json：这个 APK 版本的最新包，给新客户端按版本索取。
    #   没有它的话，「发一次新版 APK」等于让老设备从此收不到任何代码包
    #   （它们只会看到「线上包适配 X，当前 Y」，还不知道为什么）。
    base_ver = meta["base_version"]
    # payload 用 base64 传：--notes 里带英文撇号（1'31" 这种配速）或单引号时，
    # 直接塞进单引号 shell 字符串会把后面的命令整段打乱，把 latest.json /
    # by-base 索引写成坏 JSON（2027-01-02 实测踩过）。base64 只有 A-Za-z0-9+/=。
    b64 = base64.b64encode(payload.encode("utf-8")).decode("ascii")
    cmd = (f"sudo install -d -o runnercoach -g runnercoach {REMOTE_DIR} && "
           f"sudo install -d -o runnercoach -g runnercoach {REMOTE_DIR}/by-base && "
           f"sudo mv -f {remote_tmp} {REMOTE_DIR}/{fname} && "
           f"sudo chmod 644 {REMOTE_DIR}/{fname} && "
           f"printf '%s' '{b64}' | base64 -d | sudo tee {REMOTE_DIR}/latest.json >/dev/null && "
           f"printf '%s' '{b64}' | base64 -d | sudo tee "
           f"{REMOTE_DIR}/by-base/{base_ver}.json >/dev/null")
    r = _ssh(a, cmd)
    if r.returncode != 0:
        print("× 远端写失败：", (r.stderr or r.stdout or "").strip()[:300])
        return 1

    time.sleep(1)
    r = _ssh(a, f"sudo cat {REMOTE_DIR}/latest.json")
    out_txt = (r.stdout or "").strip()
    print("→ 远端确认：", out_txt[:80])
    if meta["sha256"] not in out_txt:
        print("× latest.json 与刚上传的不一致")
        return 1
    # ---- CDN 自检 --------------------------------------------------------
    # 代码包目前**仍走主域名**（客户端拿 platform_base 拼相对路径），所以这里
    # 只在 CDN 上做一次「能不能取到 + 字节对不对」的探测：规则先准备好，
    # 等客户端支持绝对地址那天，切过去只需要改一行。取不到不算失败——
    # 这条路径还不承载真实流量，别让发布被一个还没上线的通道卡住。
    try:
        import cdnwarm

        _base = cdnwarm.remote_cdn_base(a)
        if _base:
            print()
            print(f"→ CDN 预检（{_base}，代码包尚未切过去）")
            if not cdnwarm.warm(a, _base, f"/v1/code/{fname}",
                                meta["sha256"], len(data)):
                print("  提示：代码包在 CDN 上取不到，但客户端仍走主域名，不影响本次发布")
    except ImportError:
        pass

    print("\n发布完成。客户端下次启动会取到：")
    print(f"  {ver} / {len(data) / 1024:.0f} KB")
    print(f"  适用 APK {base_ver}（其它版本按 by-base/ 各自的索引取，互不影响）")
    print("  已下载的包**下次启动**生效，运行中不热替换。")

    # 旧包不会自己消失（一个约 1.3MB，攒一年也就几十 MB，但 find/备份都会变慢）。
    # 默认不清：`by-base/*.json` 里引用着的包一个都不能少，先让人看见数量。
    if a.prune:
        _prune(a)
    else:
        r = _ssh(a, f"ls -1 {REMOTE_DIR}/code-*.zip 2>/dev/null | wc -l")
        n = int((r.stdout or "0").strip() or 0)
        if n > 1:
            print(f"\n提示：{REMOTE_DIR} 里还有 {n} 个历史包，"
                  f"加 --prune 清掉没被索引引用的那份。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

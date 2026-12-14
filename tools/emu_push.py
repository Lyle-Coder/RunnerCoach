# -*- coding: utf-8 -*-
"""把本地文件推进 App 私有目录（模拟器调试用）。

    python tools/emu_push.py data/amap.json amap.json

为什么单写：模拟器会周期性 offline，`adb push` 直接失败；而且 /data/data 下的
文件必须 chown 到 App 的 uid，否则 App 读不到（SELinux 在这台模拟器是 permissive，
只要属主对就行）。
"""
from __future__ import annotations

import pathlib
import subprocess
import sys
import time

ADB = r"E:\android-toolchain\sdk\platform-tools\adb.exe"
SERIAL = "emulator-5554"
PKG = "mm.runnercoach.app"


def sh(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([ADB, "-s", SERIAL, *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def online() -> bool:
    for _ in range(15):
        if f"{SERIAL}\tdevice" in sh("devices").stdout:
            return True
        sh("reconnect", "offline")
        time.sleep(1.5)
    return False


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__)
        return 1
    src, dst = sys.argv[1], sys.argv[2]
    p = pathlib.Path(src)
    if not p.exists():
        print("× 没有文件", p)
        return 1

    tmp = "/data/local/tmp/_push_" + p.name
    for _ in range(6):
        if online():
            r = sh("push", str(p.resolve()), tmp)
            if r.returncode == 0:
                break
        time.sleep(1.5)
    else:
        print("× push 失败")
        return 1

    uid = sh("shell", "stat", "-c", "%u", f"/data/data/{PKG}").stdout.strip()
    target = f"/data/data/{PKG}/files/data/{dst}"
    r = sh("shell",
           f"mkdir -p {pathlib.PurePosixPath(target).parent} && "
           f"cp {tmp} {target} && chown {uid}:{uid} {target} && chmod 600 {target} && "
           f"ls -l {target}")
    print(r.stdout.strip() or r.stderr.strip())
    return 0 if "No such" not in (r.stdout + r.stderr) else 1


if __name__ == "__main__":
    sys.exit(main())

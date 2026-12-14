# -*- coding: utf-8 -*-
"""模拟器一键：连上 → 唤醒 → 装包 → 启动 → 截图。

    python tools/emu.py                 # 装最新 release APK 并截一张
    python tools/emu.py --shot only     # 只截图
    python tools/emu.py --serial emulator-5554

为什么单独写：adb 在模拟器休眠时会反复 offline，手动 connect 每次都要试。
这里带重试与唤醒，跑一次能看到结果。
"""
from __future__ import annotations

import argparse
import pathlib
import subprocess
import sys
import time

ADB = r"E:\android-toolchain\sdk\platform-tools\adb.exe"
APK = pathlib.Path("android/app/build/outputs/apk/release/app-release.apk")
PKG = "mm.runnercoach.app"
ACT = f"{PKG}/.MainActivity"


def run(*args: str, serial: str | None = None) -> subprocess.CompletedProcess:
    cmd = [ADB] + ([ "-s", serial] if serial else []) + list(args)
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")


def wait_online(serial: str, seconds: int = 45) -> bool:
    for _ in range(seconds):
        out = run("devices").stdout
        if f"{serial}\tdevice" in out:
            return True
        run("reconnect", "offline")
        time.sleep(1)
    return False


def wake(serial: str) -> None:
    # 模拟器休眠时 adb 会 offline，先唤醒再等它回来
    run("shell", "input", "keyevent", "KEYCODE_WAKEUP", serial=serial)
    run("shell", "wm", "dismiss-keyguard", serial=serial)


def guard(serial: str) -> bool:
    """每次 input 之前确认设备在线。

    模拟器空闲几十秒就会 offline，`adb shell input` 对 offline 设备会**静默失败**
    （退出码 0、没有任何输出），表现就是"点了没反应"。所以每步都查一次。
    """
    for _ in range(6):
        if f"{serial}\tdevice" in run("devices").stdout:
            return True
        run("reconnect", "offline")
        time.sleep(1.5)
    return wait_online(serial, 30)


def input_ok(serial: str, *args: str) -> bool:
    """执行一条 input，失败重试两次。"""
    for _ in range(3):
        if not guard(serial):
            continue
        r = run("shell", "input", *args, serial=serial)
        if r.returncode == 0 and not (r.stderr or "").strip():
            return True
        time.sleep(1.5)
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--serial", default="emulator-5554")
    ap.add_argument("--shot", default="tmp/emu.png")
    ap.add_argument("--only", choices=["install", "shot"], default=None)
    ap.add_argument("--apk", default=str(APK))
    # 可重复：--tap 960,1850 --tap 540,900，按顺序点完再截图
    ap.add_argument("--tap", action="append", default=[])
    # 可重复：--swipe 540,1600,540,600[,毫秒]，滚动/翻页用
    ap.add_argument("--swipe", action="append", default=[])
    a = ap.parse_args()

    if not wait_online(a.serial):
        wake(a.serial)
        if not wait_online(a.serial, 30):
            print(f"× {a.serial} 不在线：先把模拟器窗口点开，再重跑")
            return 1
    print("√ 在线", a.serial)

    if a.only != "shot":
        apk = pathlib.Path(a.apk)
        if not apk.exists():
            print("× 没有 APK：", apk)
            return 1
        r = run("install", "-r", str(apk), serial=a.serial)
        ok = "Success" in r.stdout or "成功" in r.stdout
        print(("√ 已安装 " if ok else "× 安装失败 ") + apk.name)
        if not ok:
            print((r.stdout + r.stderr).strip()[:400])
            return 1
        run("shell", "am", "start", "-n", ACT, serial=a.serial)
        time.sleep(9)

    for w in a.swipe:
        parts = w.split(",")
        if len(parts) < 4:
            print("× --swipe 格式应为 x1,y1,x2,y2[,ms]：", w)
            return 1
        dur = parts[4] if len(parts) > 4 else "400"
        if not input_ok(a.serial, "swipe", parts[0], parts[1], parts[2], parts[3], dur):
            print("× 滑动失败：", w)
            return 1
        time.sleep(1.6)
    if a.swipe:
        time.sleep(1)

    for t in a.tap:
        try:
            x, y = (int(v) for v in t.split(","))
        except ValueError:
            print("× --tap 格式应为 x,y：", t)
            return 1
        if not input_ok(a.serial, "tap", str(x), str(y)):
            print("× 点击失败：", t)
            return 1
        time.sleep(4)
    if a.tap:
        time.sleep(1)

    out = pathlib.Path(a.shot)
    out.parent.mkdir(parents=True, exist_ok=True)
    data = b""
    for _ in range(4):
        if guard(a.serial):
            data = subprocess.run([ADB, "-s", a.serial, "exec-out", "screencap", "-p"],
                                  capture_output=True).stdout
        if data:
            break
        time.sleep(1.5)
    if not data:
        print("× 截图失败")
        return 1
    out.write_bytes(data)
    print("√ 截图", out, len(data) // 1024, "KB")
    return 0


if __name__ == "__main__":
    sys.exit(main())

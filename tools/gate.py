# -*- coding: utf-8 -*-
"""一条命令跑完回归：**按改动挑检查**，并行跑，逐条计时。

为什么要有它
------------
以前改一行代码要记五条命令、跑四个目录，还得判断「这次要不要跑 groups」。
记不住就全跑一遍（实测 43 秒，见下表），或者干脆漏跑，等线上出错。

    cli.py selftest          22.7s  → 现 9.7s（离线化后）
    server/test_web.py       11.3s
    server/test_groups.py     4.1s
    tools/secret_scan.py      1.8s
    tools/text_audit.py       1.4s
    server/test_manage.py     1.2s
    tools/page_golden.py      0.7s
    tools/kernel_golden.py    0.35s

选测的依据是**文件 → 检查**的映射（见 CHECKS），每条检查写明「什么时候必须跑」。
不确定的时候它会**多跑**（比如任何 .py 改动都带上 selftest），宁可慢两秒，
也不要漏一次。

用法
----
    python tools/gate.py                # 只看工作区改动（含未跟踪文件）
    python tools/gate.py --all          # 全量（发版前 / 改公共模块后）
    python tools/gate.py --paths a.py   # 指定文件（给 pre-commit / 手工用）
    python tools/gate.py --net          # selftest 允许联网（默认离线）
    python tools/gate.py --ui           # 额外跑版式体检（两端三档，约 2 分钟）
    python tools/gate.py --list         # 只打印映射表

退出码：0 全过；1 有检查挂了；2 没有改动（什么也没跑）。
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _py(script: str, *args: str) -> list[str]:
    """`_py("cli.py", "selftest")` → [python, <repo>/cli.py, selftest]"""
    return [sys.executable, str(ROOT / script), *args]


# name, 命令, 何时必须跑（返回 True 表示「这次改动碰到了」）, 说明
CHECKS: list[tuple[str, list[str], callable, str]] = []


def _check(name, cmd, match, why):
    CHECKS.append((name, cmd, match, why))


def _any(*prefixes):
    """改动路径里只要有一个以这些前缀开头，就命中。"""
    def _m(files: list[str]) -> bool:
        return any(f.startswith(p) for f in files for p in prefixes)
    return _m


def _never(_files: list[str]) -> bool:
    return False


_check("selftest", _py("cli.py", "selftest"), lambda f: True,
       "客户端全链路（解析/指标/页面/部署守卫），永远要跑")
_check("kernel_golden", _py("tools/kernel_golden.py"),
       _any("kernel/", "garmin_cn/interval.py", "garmin_cn/easteregg.py"),
       "内核纯函数，83 条真实明细锁行为")
_check("homefocus_golden", _py("tools/homefocus_golden.py"),
       _any("garmin_cn/homefocus.py", "tools/homefocus_golden.py"),
       "首页焦点规则快照（信号→排布计划，29 条）")
_check("readiness2_golden", _py("tools/readiness2_golden.py", "--check"),
       _any("garmin_cn/readiness2.py", "garmin_cn/metrics.py",
            "tools/readiness2_golden.py"),
       "恢复度 v2 口径快照（权重回退/敏感度/护栏/减量周，8 条）")
_check("page_golden", _py("tools/page_golden.py", "--check"),
       _any("garmin_cn/ui.py", "garmin_cn/history.py", "garmin_cn/aiui.py",
            "garmin_cn/postureui.py", "garmin_cn/eventui.py",
            "garmin_cn/actcard.py", "garmin_cn/card.py"),
       "页面结构快照（改旧页面前后必跑）")
_check("page_parity", _py("tools/page_parity.py", "--check"),
       _any("garmin_cn/ui.py", "garmin_cn/history.py", "garmin_cn/aiui.py",
            "garmin_cn/postureui.py", "garmin_cn/eventui.py",
            "garmin_cn/trainingui.py", "garmin_cn/groupui.py",
            "garmin_cn/privacytext.py",
            "server/web_render.py", "server/webapp.py"),
       "App 与网页版的**差异**不许变（只改一边会红）")
_check("route_matrix", _py("tools/route_matrix.py", "--check"),
       _any("garmin_cn/serve.py", "server/webapp.py", "server/web.py",
            "server/webgroup.py", "server/api/", "garmin_cn/eventact.py",
            "tools/route_matrix.py"),
       "两端路由差集必须登记（新增路由不登记会红）")
_check("text_audit", _py("tools/text_audit.py"),
       _any("garmin_cn/", "docs/"),
       "文案规范，基线 54 处")
_check("secret_scan", _py("tools/secret_scan.py"), lambda f: True,
       "凭据泄漏（口令类键名 = 字面量、高熵令牌）")
_check("test_webpush", _py("tools/test_webpush.py"),
       _any("server/webpush.py", "tools/test_webpush.py"),
       "推送的密码学：AES-GCM / HKDF / P-256 / RFC 8291 向量")
_check("test_web", _py("server/test_web.py"),
       _any("server/webapp.py", "server/web.py", "server/webgroup.py",
            "server/app.py", "server/api/", "server/share", "server/live.py",
            "server/web_sync.py", "server/web_key.py", "server/web_render.py"),
       "网页版端到端（登录/页面/接口/分享）")
_check("test_manage", _py("server/test_manage.py"),
       _any("server/manage.py", "server/webapp.py", "server/app.py"),
       "后台管理页与权限")
_check("test_mediaclean", _py("server/test_mediaclean.py"),
       _any("server/mediaclean.py", "server/tick.py", "server/api_worker.py"),
       "网页素材保留期（8 小时）：只删该删的，App 导入的不能动")
_check("test_eventact", _py("tools/test_eventact.py"),
       _any("garmin_cn/eventact.py", "garmin_cn/eventui.py", "garmin_cn/event.py",
            "garmin_cn/ingest.py", "garmin_cn/serve.py"),
       why="赛事写动作（App/网页共用）")

_check("test_groups", _py("server/test_groups.py"),
       _any("server/groups.py", "server/ranking.py", "server/live.py",
            "server/web.py", "server/webgroup.py",
            "garmin_cn/group", "garmin_cn/explore.py"),
       "小组接口：榜单/上报/轨迹/赛事")
_check("test_native", _py("tools/test_native.py"),
       _any("garmin_cn/native.py", "garmin_cn/appapi.py"),
       "App 本机接口契约（218 项）")
_check("test_plan_renew", _py("tools/test_plan_renew.py"),
       _any("garmin_cn/appapi.py", "garmin_cn/auth.py", "garmin_cn/plan.py"),
       "票死了先免密码续签再重试（刷新计划/活动明细），续不上才提示登录")
_check("test_bgsync", _py("tools/test_bgsync.py"),
       _any("garmin_cn/bg.py", "garmin_cn/sync.py", "garmin_cn/notify.py",
            "android/"),
       "后台补传 6h 周期与通知去重")
# 慢且依赖浏览器：只在明确要求时跑
_check("audit_ui", _py("tools/audit_ui.py", "--both"),
       _never, "版式体检（字号/触控/溢出），两端三档，--ui 才跑")


def changed_files() -> list[str]:
    """工作区改动 = 已暂存 + 未暂存 + 未跟踪。相对仓库根的 posix 路径。"""
    out = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT,
                         capture_output=True, text=True)
    files: set[str] = set()
    for line in (out.stdout or "").splitlines():
        if len(line) < 4:
            continue
        path = line[3:].strip()
        if "->" in path:              # 重命名：只看新名字
            path = path.split("->", 1)[1].strip()
        files.add(path.strip('"'))
    return sorted(f for f in files if not f.endswith("/"))


def select(files: list[str], ui: bool) -> list[tuple[str, list[str], str]]:
    picked = []
    for name, cmd, match, why in CHECKS:
        if name == "audit_ui" and not ui:
            continue
        # 改了某个测试脚本本身，那一项就一定跑（不然「改测试」没人验）
        script = ""
        try:
            script = Path(cmd[1]).resolve().relative_to(ROOT).as_posix()
        except (ValueError, IndexError):
            pass
        hit = match(files) or (script and script in files)
        if hit:
            picked.append((name, cmd, why))
    return picked


def run_one(name: str, cmd: list[str], net: bool) -> tuple[str, bool, float, str]:
    env = dict(os.environ)
    if not net:
        env.pop("RC_SELFTEST_NET", None)   # 自检默认离线，见 garmin_cn/selftest.py
    t0 = time.time()
    try:
        p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                           timeout=900, env=env)
        out = (p.stdout or "") + (p.stderr or "")
        ok = p.returncode == 0
    except subprocess.TimeoutExpired:
        out, ok = "超时（900s）", False
    return name, ok, time.time() - t0, out


def main() -> int:
    ap = argparse.ArgumentParser(description="按改动跑回归")
    ap.add_argument("--all", action="store_true", help="全量跑")
    ap.add_argument("--paths", nargs="*", default=None, help="指定改动的文件")
    ap.add_argument("--net", action="store_true", help="selftest 允许联网")
    ap.add_argument("--ui", action="store_true", help="加跑版式体检（慢）")
    ap.add_argument("--list", action="store_true", help="只打印映射表")
    ap.add_argument("--jobs", type=int, default=4, help="并行度（默认 4）")
    args = ap.parse_args()

    if args.list:
        for name, cmd, match, why in CHECKS:
            shown = " ".join(Path(c).name if c.endswith(".py") else c
                             for c in cmd[1:])
            print(f"{name:14s} {shown[:62]:62s} {why}")
        return 0

    files = args.paths or (["<all>"] if args.all else changed_files())
    if not files:
        print("· 工作区没有改动，什么也没跑（要全量用 --all）")
        return 2

    picked = select(["<all>"] if args.all else files, args.ui)
    if args.all:      # 全量时把 audit_ui 也带上，发版前就该看这一眼
        picked = [(n, c, w) for n, c, m, w in CHECKS]
    print(f"· 改动 {len(files)} 个文件 → 选中 {len(picked)} 项检查")
    if not args.all and len(files) <= 6:
        print("  " + "、".join(files))

    t0 = time.time()
    results = []
    with cf.ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        futs = {pool.submit(run_one, n, c, args.net): n for n, c, _ in picked}
        for fut in cf.as_completed(futs):
            name, ok, dt, out = fut.result()
            results.append((name, ok, dt, out))
            print(f"  {'√' if ok else '×'} {name:14s} {dt:5.1f}s")

    wall = time.time() - t0
    bad = [r for r in results if not r[1]]
    for name, ok, dt, out in bad:
        print(f"\n===== {name} 失败（{dt:.1f}s）=====")
        lines = [ln for ln in out.strip().splitlines() if ln.strip()]
        print("\n".join(lines[-25:]))
    print(f"\n{'√' if not bad else '×'} 通过 {len(results) - len(bad)}/{len(results)}，"
          f"墙钟 {wall:.1f}s")
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())

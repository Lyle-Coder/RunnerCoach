"""华为运动/体征抓包分析：从 HAR 里筛出健康云请求，按类型分组输出。

用途：第一次用模拟器抓「运动记录 / 日常体征」时，还不知道端点与参数。
本工具把几百条 HAR 请求收敛成一份可读清单，人工确认哪条是跑步记录、
哪条是步数/心率，再把样本留作协议逆向。

不联网、不改凭据；只读 HAR。运行：

    python tools/hw_har_analyze.py output/hw_capture.har            # 概览
    python tools/hw_har_analyze.py output/hw_capture.har --detail   # 含请求/响应体
    python tools/hw_har_analyze.py output/hw_capture.har --type 20001 --detail

HAR 由 mitmdump 的 `--hardump` 生成（见 tools/hw_capture_setup.sh）。
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

# 已知主机（体重调研-confirmed）
KNOWN_HOSTS = {
    "healthsession.things.dbankcloud.cn": "会话/令牌",
    "healthcommon.dbankcloud.cn": "账号资料",
    "healthdata.dbankcloud.cn": "健康数据（体重/运动/体征都在这）",
    "healthcloud.dbankcloud.cn": "健康云（ suspected ）",
    "sports.dbankcloud.cn": "运动（ suspected ）",
}

# 已知数据类型号。体重=10006 已验证；其余是华为 App 常见号段，仅作标注，
# 不能当事实——一切以抓包实际返回为准。
KNOWN_TYPES = {
    10006: "体重/体脂（已验证）",
    10001: "步数（suspected）",
    10002: "心率（suspected）",
    10003: "睡眠（suspected）",
    10004: "血压（suspected）",
    10007: "血氧（suspected）",
}

# 端点关键词 → 人类提示。命中即高亮。
INTEREST = {
    "getHealthDataByVersion": "★ 通用健康数据查询（体重/体征走这条）",
    "getSyncVersions": "★ 同步版本号（判断有无新数据）",
    "sport": "★ 运动记录相关",
    "exercise": "★ 运动/锻炼相关",
    "track": "轨迹相关",
    "detail": "详情相关",
    "heart": "心率相关",
    "sleep": "睡眠相关",
    "step": "步数相关",
    "member": "家庭成员（多账号隔离）",
    "addHealthData": "写入方向（只读可忽略）",
}


def _load(path: Path) -> list[dict]:
    try:
        har = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as e:
        raise SystemExit(f"× 读不了 HAR：{e}")
    entries = ((har.get("log") or {}).get("entries") or [])
    if not entries:
        raise SystemExit("× 这个 HAR 里没有请求记录。抓包时确认 mitmdump 在跑、代理生效")
    return entries


def _req_text(e: dict) -> str:
    return str(((e.get("request") or {}).get("postData") or {}).get("text") or "")


def _resp_text(e: dict) -> str:
    return str(((e.get("response") or {}).get("content") or {}).get("text") or "")


def _type_of(text: str) -> int:
    """从 body 里抠 type 号，兼容字符串/数字。"""
    try:
        d = json.loads(text)
    except Exception:
        return 0
    v = d.get("type") if isinstance(d, dict) else None
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def _short(text: str, n: int) -> str:
    text = text.strip()
    return text if len(text) <= n else text[:n] + f" …(共 {len(text)} 字)"


def _classify(path: str) -> str:
    low = path.lower()
    for kw, label in INTEREST.items():
        if kw in low:
            return label
    return ""


def main() -> int:
    ap = argparse.ArgumentParser(description="华为健康云 HAR 分析")
    ap.add_argument("har", type=Path, help="mitmdump --hardump 生成的 .har")
    ap.add_argument("--detail", action="store_true", help="输出请求/响应体片段")
    ap.add_argument("--type", type=int, default=0, help="只看某个 type 号")
    ap.add_argument("--host", default="", help="只看某主机（子串匹配）")
    ap.add_argument("--max", type=int, default=12000, help="body 片段最大字数")
    args = ap.parse_args()

    if not args.har.exists():
        print(f"× 文件不存在：{args.har}")
        return 2

    entries = _load(args.har)
    print(f"HAR：{args.har.name}　共 {len(entries)} 条请求\n")

    # 先看主机分布，确认抓包是否覆盖到健康云
    hosts = Counter()
    for e in entries:
        url = str((e.get("request") or {}).get("url") or "")
        host = url.split("/")[2] if "//" in url else ""
        hosts[host] += 1
    print("=== 主机分布（Top 15）===")
    for host, n in hosts.most_common(15):
        tag = KNOWN_HOSTS.get(host, "")
        print(f"  {n:4d}  {host}" + (f"  —— {tag}" if tag else ""))
    print()

    # 聚焦健康云请求
    hits = []
    for e in entries:
        req = e.get("request") or {}
        url = str(req.get("url") or "")
        host = url.split("/")[2] if "//" in url else ""
        if "dbankcloud.cn" not in host:
            continue
        if args.host and args.host not in host:
            continue
        path = url.split(host, 1)[-1].split("?", 1)[0]
        rtext = _req_text(e)
        typ = _type_of(rtext)
        if args.type and typ != args.type:
            continue
        hits.append((host, path, req.get("method", ""), typ, rtext, _resp_text(e)))

    print(f"=== 健康云请求 {len(hits)} 条 ===")
    if not hits:
        print("  （无匹配。若主机分布里也没有 dbankcloud.cn，说明没抓到 App 流量，")
        print("    检查模拟器代理、CA 证书、以及是否真的进了数据页面）")
        return 0

    # 按 (主机, 路径, type) 聚合，避免刷屏
    groups: dict[tuple, dict] = {}
    for host, path, method, typ, rtext, rsp in hits:
        key = (host, path, method, typ)
        g = groups.setdefault(key, {"n": 0, "req": rtext, "rsp": rsp})
        g["n"] += 1

    for (host, path, method, typ), g in groups.items():
        label = _classify(path)
        tlabel = KNOWN_TYPES.get(typ, "" if not typ else f"type={typ}（未标注）")
        print(f"\n[{g['n']:3d}×] {method:4s} {host}{path}")
        if label:
            print(f"       {label}")
        if tlabel:
            print(f"       {tlabel}")

        if args.detail:
            if g["req"]:
                print("       REQ : " + _short(g["req"], args.max))
            rsp = g["rsp"]
            if rsp:
                print("       RESP: " + _short(rsp, args.max))

    print("\n=== 下一步 ===")
    print("  1. 找带 getHealthDataByVersion 的请求，看 body 里的 type 号")
    print("  2. --detail 看响应里 samplePoints[].key，那就是数据项的字段名")
    print("  3. 运动记录若走独立端点（含 sport/exercise/track），单独记下 url 与参数")
    print("  4. 把确认type的样本贴给我，我来写解析与入库")
    return 0


if __name__ == "__main__":
    sys.exit(main())

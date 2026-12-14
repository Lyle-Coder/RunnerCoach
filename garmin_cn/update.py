"""应用内检查更新：优先问自己的服务器，失败再回落 Gitee。

为什么改
--------
原来只读 Gitee 的公开 Release。但 Release 挂在源码仓库上——源码一旦转私有，
这个接口就要登录，更新功能立刻失效。而源码该私有（算法是我们的东西）。

所以先问 `{platform_base}/v1/app/latest`（我们自己的服务器，走已内置的
自签证书），拿不到再回落 Gitee。两个来源返回同一个结构，上层不用区分。
自建的那份还多一个 `sha256`，可以核对下载到的包。

隐私边界
--------
请求只带 User-Agent（版本号），**不上报任何用户数据、不做设备指纹、不驻留
长连接**；每次启动最多查一次（App 侧 24 小时节流）。断网、超时、接口改版
一律静默失败，不影响任何功能——检查更新是锦上添花，不能拖慢启动。

纯标准库，零依赖；`parse()` 与 `is_newer()` 不联网，便于离线自检。
"""
from __future__ import annotations

import json
import re
import urllib.request

REPO = "liyufei-lyle/RunnerCoach"
SERVER_LATEST = "/v1/app/latest"
API_LATEST = f"https://gitee.com/api/v5/repos/{REPO}/releases/latest"
PAGE = f"https://gitee.com/{REPO}/releases"
TIMEOUT = 8
# Release 说明太长会把弹窗撑爆；只取前这么多字符（保留换行，App 侧滚动显示）
NOTES_MAX = 900


def version_tuple(text: str | None) -> tuple[int, ...]:
    """'v1.0.10' → (1, 0, 10)。取不到数字的部分忽略，便于 tag 带前后缀。"""
    nums = re.findall(r"\d+", str(text or ""))
    return tuple(int(n) for n in nums[:4]) if nums else ()


def is_newer(latest: str | None, current: str | None) -> bool:
    """latest 是否严格新于 current（按数字段比较，缺位补 0）。"""
    a, b = version_tuple(latest), version_tuple(current)
    if not a or not b:
        return False
    n = max(len(a), len(b))
    a += (0,) * (n - len(a))
    b += (0,) * (n - len(b))
    return a > b


def pick_apk(assets: list | None) -> dict | None:
    """从 Release 附件里挑安装包：优先 release，绝不给 debug（包名同但签名不同）。"""
    cands = []
    for a in assets or []:
        if not isinstance(a, dict):
            continue
        name = str(a.get("name") or "")
        url = a.get("browser_download_url") or a.get("download_url")
        if not url or not name.lower().endswith(".apk"):
            continue
        if "debug" in name.lower():
            continue
        cands.append({"name": name, "url": str(url),
                      "release": "release" in name.lower()})
    if not cands:
        return None
    cands.sort(key=lambda c: not c["release"])   # release 排前面
    return cands[0]


def parse(payload: dict | None, current: str | None) -> dict:
    """Release JSON → 检查结果。纯函数，不联网。"""
    d = payload if isinstance(payload, dict) else {}
    tag = str(d.get("tag_name") or d.get("name") or "").strip()
    apk = pick_apk(d.get("assets"))
    notes = str(d.get("body") or "").strip()
    if len(notes) > NOTES_MAX:
        notes = notes[:NOTES_MAX].rstrip() + "…"
    url = apk["url"] if apk else (f"{PAGE}/tag/{tag}" if tag else PAGE)
    return {
        "ok": bool(tag),
        "current": str(current or ""),
        "latest": tag,
        "newer": bool(tag) and is_newer(tag, current),
        "url": url,
        "page": f"{PAGE}/tag/{tag}" if tag else PAGE,
        "apk": apk["name"] if apk else "",
        "notes": notes,
        "published": str(d.get("created_at") or ""),
        "prerelease": bool(d.get("prerelease")),
    }


def from_server(cur: str, timeout: float = TIMEOUT) -> dict | None:
    """问自建服务器。拿不到就返回 None，交给 Gitee 兜底。

    这条路径要过自签证书，所以先 install 信任链——顺序不能反，
    否则第一条 HTTPS 就 CERTIFICATE_VERIFY_FAILED，然后静默回落。
    """
    from . import llm, tlstrust

    tlstrust.install()
    try:
        base = str(llm.load_config().get("platform_base") or "").rstrip("/")
    except Exception:  # noqa: BLE001
        return None
    if not base.startswith("https://"):
        return None
    req = urllib.request.Request(f"{base}{SERVER_LATEST}",
                                 headers={"User-Agent": f"RunnerCoach/{cur}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read().decode("utf-8", "ignore"))
    except Exception:      # noqa: BLE001 - 服务器没起来 / 没发布过，都算"没有"
        return None
    if not isinstance(d, dict) or not d.get("ok") or not d.get("url"):
        return None
    tag = str(d.get("version") or "").strip()
    return {
        "ok": bool(tag),
        "current": cur,
        "latest": tag,
        "newer": bool(tag) and is_newer(tag, cur),
        "url": str(d.get("url") or ""),
        "page": str(d.get("url") or ""),        # 自建的没有网页，指向同一个包
        "apk": str(d.get("file") or ""),
        "notes": str(d.get("notes") or "")[:NOTES_MAX],
        "published": str(d.get("published") or ""),
        "prerelease": False,
        "sha256": str(d.get("sha256") or ""),
        "size": int(d.get("size") or 0),
        "source": "server",
        # 加密地址：App 内部下载用它。系统下载管理器只信系统根证书，
        # 认不了自签证书；改走明文又会被 networkSecurityConfig 拦掉
        # （targetSdk 34 默认禁明文，DownloadManager 也受这条约束）——
        # 用户看到的就是「下载失败 0.00 B」。所以走 Python + TLS。
        # 相对路径按平台域名拼；绝对 https 原样用（CDN 直连安装包就是这种）。
        # 以前只认相对路径，绝对地址一律置空——服务端切 CDN 后，新客户端会
        # 白丢一个已知可用的地址，只剩 `url` 那条回落。
        "url_tls": (
            f"{base}{d['url_tls']}" if str(d.get("url_tls") or "").startswith("/")
            else (str(d["url_tls"]) if str(d.get("url_tls") or "").startswith("https://")
                  else "")),
    }


def check(current: str | None = None, timeout: float = TIMEOUT) -> dict:
    """联网查最新版本。任何异常都返回 ok=False，调用方按「不提示」处理。"""
    from . import __version__

    cur = current or __version__
    got = from_server(cur, timeout)
    if got:
        return got
    req = urllib.request.Request(
        f"{API_LATEST}?t={int(__import__('time').time())}",   # 绕过中间缓存
        headers={"User-Agent": f"RunnerCoach/{cur}",
                 "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "ignore")
        payload = json.loads(raw)
    except Exception as e:      # 断网 / 超时 / 404（还没有 Release）
        return {"ok": False, "current": cur, "newer": False,
                "error": f"{type(e).__name__}: {e}"[:160]}
    out = parse(payload, cur)
    out.setdefault("current", cur)
    out["source"] = "gitee"
    return out

"""发布后预热 CDN + 校验「用户真的能拿到这一版」。

为什么需要这一步
----------------
静态包（APK / 代码包）现在走 `dl.runnercoach.cn`，边缘缓存一年。新版本文件名不同，
第一次访问由某个节点回源，那个节点上的第一个用户会等一次完整回源（APK 23 MB）。

更重要的不是"快一点"，而是**发布到底成没成**：上传成功、latest.json 写成功、
CDN 能回源拿到、字节和本地一致——这四件事以前只能靠用户报错才知道。这里一次跑完：

1. 拿 CDN 上的文件，算 sha256，和本地包对比
2. 连查两次最新版接口，确认返回的是**刚发的那个版本**（防 CDN 缓存住旧 JSON）
3. 把两次的 X-Cache 打出来：第一次 MISS 正常，第二次应该 HIT

CDN 没配（`RC_CDN_BASE` 为空）时整段跳过，老部署行为不变。
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import time
import urllib.error
import urllib.request

# 预热拿的就是真实文件，23 MB 在服务器回源完之前会一直挂着，
# 超时给足；再长就是真有问题了。
TIMEOUT = 180


def remote_cdn_base(a, key: str = "RC_CDN_BASE") -> str:
    """从服务器的环境变量文件里读 CDN 域名。读不到就当没配。"""
    try:
        r = subprocess.run(
            ["ssh", "-i", a.key, "-o", "BatchMode=yes",
             "-o", "StrictHostKeyChecking=accept-new", f"{a.user}@{a.host}",
             f"sudo grep -E '^{key}=' /etc/runnercoach/env 2>/dev/null | tail -1"],
            capture_output=True, text=True, errors="replace")
    except Exception:          # noqa: BLE001 - 读不到按未配置处理
        return ""
    out = (r.stdout or "").strip()
    if "=" not in out:
        return ""
    val = out.split("=", 1)[1].strip().strip('"').strip("'").rstrip("/")
    return val if val.startswith("https://") else ""


def _fetch(url: str, timeout: int = TIMEOUT) -> tuple[int, dict, bytes]:
    req = urllib.request.Request(url, headers={"User-Agent": "RunnerCoach/publish"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, dict(r.headers), r.read()


def _cache_tag(headers: dict) -> str:
    for k, v in headers.items():
        if k.lower() in ("x-cache", "x-cache-status", "cf-cache-status"):
            return str(v).split()[0][:18]
    return "-"


def warm(a, base: str, path: str, expect_sha: str = "",
         expect_bytes: int = 0) -> bool:
    """拉一遍 CDN 上的文件并核对。返回是否通过。"""
    if not base:
        return True
    url = f"{base}{path}"
    print(f"→ 预热 {url}")
    t0 = time.time()
    try:
        code, headers, body = _fetch(url)
    except urllib.error.HTTPError as e:
        print(f"  × HTTP {e.code}：CDN 取不到这个文件（回源失败？）")
        return False
    except Exception as e:      # noqa: BLE001
        print(f"  × 拉取失败：{type(e).__name__}: {e}")
        return False
    dt = time.time() - t0
    got = hashlib.sha256(body).hexdigest()
    tag = _cache_tag(headers)
    ok = True
    if code != 200:
        print(f"  × 状态码 {code}")
        ok = False
    if expect_sha and got != expect_sha:
        print(f"  × sha256 不一致：CDN 上 {got[:16]}… 本地 {expect_sha[:16]}…")
        ok = False
    if expect_bytes and len(body) != expect_bytes:
        print(f"  × 大小不一致：CDN 上 {len(body)} 本地 {expect_bytes}")
        ok = False
    if ok:
        print(f"  ✓ {len(body) / 1048576:.1f} MB  sha256 一致  X-Cache={tag}  "
              f"{dt:.1f}s")

    # 再拉一次，看是否命中边缘缓存。MISS 不一定是错（有些节点回收快），
    # 只是提示，不判失败。
    try:
        _, h2, _ = _fetch(url)
        tag2 = _cache_tag(h2)
        print(f"  二次请求 X-Cache={tag2}" +
              ("" if tag2.upper().startswith(("HIT", "TCP_HIT")) else "（未命中，可能节点不同）"))
    except Exception as e:      # noqa: BLE001
        print(f"  二次请求失败：{type(e).__name__}")
    return ok


def check_latest(a, base: str, api: str, version: str) -> bool:
    """连查两次最新版接口，确认没有把旧 JSON 缓存住。

    `api` 是 `/v1/app/latest` 或 `/v1/code/latest`。第二次必须还是同一个版本
    ——若返回旧版本，说明 CDN 把动态接口缓存了，用户永远收不到更新。
    """
    if not base:
        return True
    url = f"{base}{api}"
    seen = []
    for i in (1, 2):
        try:
            code, headers, body = _fetch(url, timeout=30)
            d = json.loads(body.decode("utf-8", "ignore"))
        except Exception as e:      # noqa: BLE001
            print(f"  × {api} 第 {i} 次读取失败：{type(e).__name__}: {e}")
            return False
        got = str(d.get("version") or "")
        seen.append(got)
        print(f"  {api} 第 {i} 次 → version={got}  X-Cache={_cache_tag(headers)}")
    if any(v != version for v in seen):
        print(f"  × 最新版接口返回的不是 {version}（可能是 CDN 缓存了旧 JSON）")
        print("    去 CDN 把 `/` 那条规则改成 0 秒、权重 1，然后刷新缓存")
        return False
    return True

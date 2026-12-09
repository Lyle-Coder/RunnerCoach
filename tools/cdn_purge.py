#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""刷新阿里云 CDN 缓存：索引类 URL 被缓存一年，发版后必须手动刷。

背景（2026-12-06）：「下载不到最新代码包」——CDN 上 `/v1/code/` 整段配了
一年缓存，连 `/v1/code/latest` 这个**索引**也一起钉住了。源站早就是
2.1.58-4，CDN 还在发 2.1.58-1（Age 6659 秒）。索引必须走 0 秒缓存，
或者发版后刷一次。

用法（凭据在服务器的 /etc/runnercoach/acme.env，本地一般没有）：

    set -a; . /etc/runnercoach/acme.env; set +a
    python3 tools/cdn_purge.py                     # 默认刷四个索引
    python3 tools/cdn_purge.py https://dl.runnercoach.cn/x.zip

注意：单次最多 100 条 URL。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cdn_cert import _ali_pair, call  # noqa: E402

# 只有 dl 接在 CDN 上；主域直接回源站，刷它会报 InvalidDomain.NotFound
DOMAINS = ("dl.runnercoach.cn",)

# 这些是「告诉客户端该下哪个包」的索引，绝不能有缓存
DEFAULT_PATHS = ("/v1/code/latest", "/v1/app/latest", "/v1/apk/latest",
                 "/v1/ui/latest")


def purge(urls: list[str]) -> int:
    if not urls:
        print("没有要刷新的 URL")
        return 1
    if len(urls) > 100:
        print(f"一次最多 100 条，现在 {len(urls)} 条")
        return 1
    ak, sk = _ali_pair()
    if not (ak and sk):
        print("没有 AK/SK：先 source /etc/runnercoach/acme.env")
        return 1
    out = call("RefreshObjectCaches",
               {"ObjectPath": "\n".join(urls), "ObjectType": "File"}, ak, sk)
    ok = str(out.get("RefreshTaskId") or out.get("RequestId") or "")
    print(f"已提交刷新（task={ok or '?'}）：")
    for u in urls:
        print("  ", u)
    return 0


def main() -> int:
    if len(sys.argv) > 1:
        return purge(sys.argv[1:])
    urls = [f"https://{d}{p}" for d in DOMAINS for p in DEFAULT_PATHS]
    return purge(urls)


if __name__ == "__main__":
    raise SystemExit(main())

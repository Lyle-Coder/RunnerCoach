"""把 Let's Encrypt 证书推到阿里云 CDN（加速域名 `dl.runnercoach.cn`）。

为什么不装 SDK
--------------
服务器上只有 python3 + 标准库。阿里云 RPC 的签名就是二十行 HMAC-SHA1，
为它装一个 `aliyun-python-sdk-cdn`（还拖一堆依赖）不划算，而且 ECS 上
pip 源时不时抽风。

用法
----
    python3 cdn_cert.py upload     # 读证书/私钥上传（acme.sh 续期后调它）
    python3 cdn_cert.py status     # 查 CDN 上当前证书的到期时间

环境变量（`/etc/runnercoach/acme.env`，权限 600）
------------------------------------------------
    ALI_AK / ALI_SK        RAM 子账号，只要 CDN 证书 + 云解析两组权限
    CDN_DOMAIN             默认 dl.runnercoach.cn
    CERT_FILE / KEY_FILE   acme.sh 落盘的全链证书与私钥

为什么证书要自己推
------------------
阿里云免费证书（个人测试证书）只有 3 个月，到期手动换一次；而 CDN 上传的
证书**不会自动更新**——阿里云只在它自己签发的证书上做"云产品一键部署"。
所以走 Let's Encrypt（90 天，自动续）+ 这里主动推，才是真正零维护。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

ENDPOINT = "https://cdn.aliyuncs.com/"
VERSION = "2018-05-10"
TIMEOUT = 25


def _pe(s, *_a, **_kw) -> str:
    """RFC3986 百分号编码。云厂商签名只认这一种（空格 %20，星号不转义）。

    签名本身按 1 个参数调用；`urlencode(quote_via=_pe)` 会按
    `(string, safe, encoding, errors)` 四个位置参数调它，所以后面要留 *args。
    """
    return urllib.parse.quote(str(s), safe="~")


def _sign(params: dict, secret: str) -> str:
    qs = "&".join(f"{_pe(k)}={_pe(v)}" for k, v in sorted(params.items()))
    sts = f"GET&{_pe('/')}&{_pe(qs)}"
    digest = hmac.new((secret + "&").encode(), sts.encode(), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


def call(action: str, params: dict, ak: str, sk: str) -> dict:
    p = dict(params)
    p.update({
        "Action": action,
        "Format": "JSON",
        "Version": VERSION,
        "AccessKeyId": ak,
        "SignatureMethod": "HMAC-SHA1",
        "SignatureVersion": "1.0",
        "SignatureNonce": uuid.uuid4().hex,
        # 必须是 UTC，本地时区会让请求被判「时间戳过期」
        "Timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    })
    p["Signature"] = _sign(p, sk)
    url = ENDPOINT + "?" + urllib.parse.urlencode(p, quote_via=_pe)
    req = urllib.request.Request(url)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return json.loads(r.read().decode("utf-8", "ignore"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "ignore")[:300]
        raise RuntimeError(f"{action} 失败（HTTP {e.code}）：{body}") from None


def _env(k: str, default: str = "") -> str:
    return (os.environ.get(k) or default).strip()


def _ali_pair() -> tuple[str, str]:
    """AK 的两个变量名都认。

    acme.sh 的 dns_ali 插件按约定读 `Ali_Key` / `Ali_Secret`，这里如果另起
    一套名字（ALI_AK/ALI_SK），同一个 env 文件就要写两遍——迟早有一处忘改，
    表现是「签发成功但上传报未配置」。统一读同一组。
    """
    return (_env("ALI_AK") or _env("Ali_Key"),
            _env("ALI_SK") or _env("Ali_Secret"))


def _check_cert(cert: str, key: str) -> None:
    """上传前的自检：两个 PEM 都在、证书里确实有域名。

    这层看着多余，但它拦住过最贵的一类错——把**旧的**证书文件又传了一遍，
    结果 CDN 上换了等于没换，而字面上"上传成功"。
    """
    if "BEGIN CERTIFICATE" not in cert:
        raise SystemExit("× 证书文件不像 PEM（缺 BEGIN CERTIFICATE）")
    if "PRIVATE KEY" not in key:
        raise SystemExit("× 私钥文件不像 PEM（缺 PRIVATE KEY）")
    dom = _env("CDN_DOMAIN", "dl.runnercoach.cn")
    # PEM 是 base64 的 DER，域名**不会以明文出现在文件里**——要在解码后的
    # DER 里找（SAN 存的是 IA5String，就是 ASCII 明文）。第一版直接
    # `dom in cert` 判断，结果每张证书都被判成「拿错了文件」。
    try:
        der = base64.b64decode("".join(
            ln for ln in cert.splitlines() if ln and not ln.startswith("-----")))
    except Exception:      # noqa: BLE001
        raise SystemExit("× 证书不是合法 PEM") from None
    if dom.encode() not in der:
        raise SystemExit(f"× 证书里找不到域名 {dom}，是不是拿错了文件")


def upload() -> int:
    ak, sk = _ali_pair()
    if not ak or not sk:
        print("× 没配 ALI_AK / ALI_SK（/etc/runnercoach/acme.env）")
        return 2
    dom = _env("CDN_DOMAIN", "dl.runnercoach.cn")
    cert_p = Path(_env("CERT_FILE", f"/etc/runnercoach/cert/{dom}.crt"))
    key_p = Path(_env("KEY_FILE", f"/etc/runnercoach/cert/{dom}.key"))
    for p in (cert_p, key_p):
        if not p.is_file():
            print(f"× 找不到 {p}")
            return 2
    cert = cert_p.read_text(encoding="utf-8")
    key = key_p.read_text(encoding="utf-8")
    _check_cert(cert, key)

    r = call("SetCdnDomainSSLCertificate", {
        "DomainName": dom,
        # 名字必须带**到秒**的时间戳：阿里云要求 CertName 唯一，同名会报
        # CertNameAlreadyExists。按天命名时，同一天里重试一次（修 bug、
        # 手工补推）就撞名——而重试恰恰是最需要它成功的时刻。
        "CertName": f"{dom}-le-{time.strftime('%Y%m%d%H%M%S')}",
        "CertType": "upload",
        "SSLProtocol": "on",
        "SSLPub": cert,
        "SSLPri": key,
    }, ak, sk)
    if not r.get("RequestId"):
        print("× 上传没有返回 RequestId：", json.dumps(r, ensure_ascii=False)[:300])
        return 1
    print(f"✓ 已更新 CDN 证书：{dom}  RequestId={r['RequestId']}")
    return status(ak, sk, dom, quiet=False)


def status(ak: str = "", sk: str = "", dom: str = "", quiet: bool = True) -> int:
    if not ak or not sk:
        ak, sk = _ali_pair()
    ak, sk = ak or "", sk or ""
    dom = dom or _env("CDN_DOMAIN", "dl.runnercoach.cn")
    if not ak or not sk:
        print("× 没配 ALI_AK / ALI_SK")
        return 2
    try:
        r = call("DescribeCdnCertificateList", {"DomainName": dom}, ak, sk)
    except RuntimeError as e:
        print(f"× {e}")
        return 1
    lst = (((r.get("CertificateListModel") or {}).get("CertList") or {}).get("Cert") or [])
    if not lst:
        print(f"（{dom} 上没有查到证书）")
        return 0
    # 这个接口返回的条目**没有 DomainName 字段**（实测：只有 CertName /
    # Common / Issuer / LastTime）。按 DomainName 比对会一条都匹配不上，
    # 直接报「没有查到证书」——看着像没配，其实是解析写错了。优先用
    # DomainName，退到证书的 CN（Common）。
    hits = [c for c in lst
            if not dom or dom in (str(c.get("DomainName") or "")
                                  or str(c.get("Common") or ""))]
    if not hits:
        print(f"（{dom} 上没有查到证书）")
        return 1
    # 每推一次就多一张（阿里云按 CertName 留存历史），取最新的那张说话。
    # 同一张证书重推几次，LastTime 完全相同，只比它挑不出最新的那张；
    # CertId 是自增的，拿它做第二排序键才准。
    hit = max(hits, key=lambda c: (int(c.get("LastTime") or 0),
                                   int(c.get("CertId") or 0)))
    try:
        exp = time.strftime("%Y-%m-%d %H:%M",
                            time.localtime(int(hit.get("LastTime") or 0) / 1000))
        left = int((int(hit["LastTime"]) / 1000 - time.time()) // 86400)
    except Exception:      # noqa: BLE001
        exp, left = "?", -1
    tail = f"（账号下同名证书共 {len(hits)} 张，旧的忽略）" if len(hits) > 1 else ""
    print(f"CDN 证书：{hit.get('CertName')}  到期 {exp}（剩 {left} 天）{tail}")
    return 0 if left > 7 else 1


def main() -> int:
    cmd = (sys.argv[1] if len(sys.argv) > 1 else "status").lower()
    return upload() if cmd == "upload" else status(quiet=False)


if __name__ == "__main__":
    raise SystemExit(main())

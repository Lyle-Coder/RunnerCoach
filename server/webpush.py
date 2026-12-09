# -*- coding: utf-8 -*-
"""Web Push 的发送端：VAPID 签名 + RFC 8291 载荷加密，纯 Python。

为什么要自己写
--------------
这个项目的服务端一直是零第三方依赖（没有 cryptography、没有 AES 库），
但推送这件事绕不过两段密码学：

1. **VAPID**（RFC 8292）：每个请求要带一个 ES256 签名的 JWT；
2. **载荷加密**（RFC 8291）：正文必须用 aes128gcm 加密，Apple 和 Google
   都会拒收未加密的载荷（Apple 报 `BadWebPushRequest`）。

所以这里实现三小块，全部有公开测试向量可以逐字节对账（见
`tools/test_webpush.py`）：

- P-256 曲线（点加/倍点/标量乘、ECDH）——ES256 签名和 ECDH 都要；
- HKDF-SHA256（RFC 5869）——RFC 8291 的密钥派生就是它；
- AES-128-GCM（NIST SP 800-38D）——载荷加密。

S 盒不是抄的表，而是按 GF(2^8) 求逆 + 仿射变换现算的：抄错一个字节是
最难查的一类 bug，算出来自带正确性。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import struct
import time
import urllib.error
import urllib.parse
import urllib.request

# ---------------------------------------------------------------- 编码工具


def b64u(raw: bytes) -> str:
    """base64url，不带 padding（JWT / VAPID / 订阅密钥都用这个）。"""
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def b64u_dec(s: str) -> bytes:
    pad = "=" * (-len(s) % 4)
    return base64.urlsafe_b64decode(s + pad)


# ---------------------------------------------------------------- P-256 曲线
_P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
_A = _P - 3
_B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
_GX = 0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296
_GY = 0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5


def _inv(a: int, m: int = _P) -> int:
    return pow(a, -1, m)


def _add(p1, p2):
    """椭圆曲线点加（None 表示无穷远点）。"""
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1 = p1
    x2, y2 = p2
    if x1 == x2 and (y1 + y2) % _P == 0:
        return None
    if p1 == p2:
        lam = (3 * x1 * x1 + _A) * _inv(2 * y1) % _P
    else:
        lam = (y2 - y1) * _inv(x2 - x1) % _P
    x3 = (lam * lam - x1 - x2) % _P
    return x3, (lam * (x1 - x3) - y1) % _P


def _mul(k: int, pt):
    """标量乘（double-and-add）。"""
    out = None
    add = pt
    while k:
        if k & 1:
            out = _add(out, add)
        add = _add(add, add)
        k >>= 1
    return out


def pub_from_priv(d: int) -> bytes:
    """私钥 → 65 字节未压缩公钥（0x04 || X || Y），即订阅里的 p256dh 形态。"""
    pt = _mul(d % _N, (_GX, _GY))
    return b"\x04" + pt[0].to_bytes(32, "big") + pt[1].to_bytes(32, "big")


def ecdh(priv: int, peer_pub: bytes) -> bytes:
    """ECDH：自己的私钥 × 对方的未压缩公钥 → 32 字节共享秘密。"""
    if len(peer_pub) != 65 or peer_pub[0] != 4:
        raise ValueError("对端公钥不是未压缩格式")
    x = int.from_bytes(peer_pub[1:33], "big")
    y = int.from_bytes(peer_pub[33:], "big")
    shared = _mul(priv % _N, (x, y))
    if shared is None:
        raise ValueError("对端公钥在曲线上无效")
    return shared[0].to_bytes(32, "big")


def es256_sign(priv: int, message: bytes) -> bytes:
    """ECDSA P-256 / SHA-256，返回 JWS 要的 64 字节 r||s（不是 DER）。"""
    e = int.from_bytes(hashlib.sha256(message).digest(), "big")
    while True:
        k = secrets.randbelow(_N - 1) + 1
        r, _s = _mul(k, (_GX, _GY))
        r %= _N
        if not r:
            continue
        s = (pow(k, -1, _N) * (e + r * priv)) % _N
        if not s:
            continue
        if s > _N // 2:            # low-S：有的校验器只认这一半
            s = _N - s
        return r.to_bytes(32, "big") + s.to_bytes(32, "big")


# ---------------------------------------------------------------- HKDF-SHA256


def hkdf(salt: bytes, ikm: bytes, info: bytes, length: int) -> bytes:
    """RFC 5869。RFC 8291 的密钥派生全走这一条。"""
    prk = hmac.new(salt or b"\x00" * 32, ikm, hashlib.sha256).digest()
    out, t, i = b"", b"", 1
    while len(out) < length:
        t = hmac.new(prk, t + info + bytes([i]), hashlib.sha256).digest()
        out += t
        i += 1
    return out[:length]


# ---------------------------------------------------------------- AES-128

def _gmul(a: int, b: int) -> int:
    """GF(2^8) 乘法，模 x^8+x^4+x^3+x+1（0x11B）。"""
    r = 0
    for _ in range(8):
        if b & 1:
            r ^= a
        hi = a & 0x80
        a = (a << 1) & 0xFF
        if hi:
            a ^= 0x1B
        b >>= 1
    return r


def _build_sbox():
    """S 盒 = GF(2^8) 求逆 + 仿射变换；现算，不抄表。"""
    inv = [0] * 256
    for a in range(1, 256):
        for b in range(1, 256):
            if _gmul(a, b) == 1:
                inv[a] = b
                break
    sbox = []
    for a in range(256):
        x = inv[a]
        y = x
        for _ in range(4):
            x = ((x << 1) | (x >> 7)) & 0xFF
            y ^= x
        sbox.append(y ^ 0x63)
    return sbox


_SBOX = _build_sbox()
_RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36]


def _expand_key(key: bytes) -> list[list[int]]:
    """AES-128 密钥扩展：11 组轮密钥，每组 16 字节。"""
    if len(key) != 16:
        raise ValueError("AES-128 需要 16 字节密钥")
    w = [list(key[i:i + 4]) for i in range(0, 16, 4)]
    for i in range(4, 44):
        t = list(w[i - 1])
        if i % 4 == 0:
            t = t[1:] + t[:1]
            t = [_SBOX[b] for b in t]
            t[0] ^= _RCON[i // 4 - 1]
        w.append([w[i - 4][j] ^ t[j] for j in range(4)])
    return [sum(w[i:i + 4], []) for i in range(0, 44, 4)]


def _encrypt_block(rk: list[list[int]], block: bytes) -> bytes:
    s = [b ^ k for b, k in zip(block, rk[0])]
    for rnd in range(1, 11):
        s = [_SBOX[b] for b in s]
        # ShiftRows（列主序：[0,1,2,3] 是第一列）
        s = [s[0], s[5], s[10], s[15], s[4], s[9], s[14], s[3],
             s[8], s[13], s[2], s[7], s[12], s[1], s[6], s[11]]
        if rnd != 10:
            mixed = []
            for c in range(4):
                a0, a1, a2, a3 = s[4 * c:4 * c + 4]
                mixed += [
                    _gmul(a0, 2) ^ _gmul(a1, 3) ^ a2 ^ a3,
                    a0 ^ _gmul(a1, 2) ^ _gmul(a2, 3) ^ a3,
                    a0 ^ a1 ^ _gmul(a2, 2) ^ _gmul(a3, 3),
                    _gmul(a0, 3) ^ a1 ^ a2 ^ _gmul(a3, 2),
                ]
            s = mixed
        s = [b ^ k for b, k in zip(s, rk[rnd])]
    return bytes(s)


def _ghash(h: bytes, data: bytes) -> bytes:
    """GHASH：GF(2^128) 上的多项式求值（大端）。"""
    y = 0
    hi = int.from_bytes(h, "big")
    for i in range(0, len(data), 16):
        blk = int.from_bytes(data[i:i + 16].ljust(16, b"\x00"), "big")
        y ^= blk
        # y = y * H in GF(2^128)
        z, v = 0, hi
        for bit in range(127, -1, -1):
            if (y >> bit) & 1:
                z ^= v
            v = (v >> 1) ^ (0xE1 << 120) if v & 1 else v >> 1
        y = z
    return y.to_bytes(16, "big")


def aes128gcm_encrypt(key: bytes, nonce: bytes, plaintext: bytes) -> bytes:
    """返回 密文 || 16 字节 tag。"""
    if len(nonce) != 12:
        raise ValueError("GCM 的 nonce 必须是 12 字节")
    rk = _expand_key(key)
    h = _encrypt_block(rk, b"\x00" * 16)
    ctr = 2
    out = bytearray()
    for i in range(0, len(plaintext), 16):
        block = nonce + struct.pack(">I", ctr)
        ks = _encrypt_block(rk, block)
        chunk = plaintext[i:i + 16]
        out += bytes(a ^ b for a, b in zip(chunk, ks))
        ctr += 1
    ghash_in = out + b"\x00" * (-len(out) % 16)
    lens = struct.pack(">QQ", 0, len(out) * 8)
    s = _ghash(h, ghash_in + lens)
    mask = _encrypt_block(rk, nonce + struct.pack(">I", 1))
    return bytes(out) + bytes(a ^ b for a, b in zip(s, mask))


# ---------------------------------------------------------------- RFC 8291
def encrypt_payload(plaintext: bytes, p256dh_b64: str, auth_b64: str,
                    salt: bytes | None = None,
                    eph_priv: int | None = None) -> bytes:
    """按 RFC 8291 打成推送正文：salt|rs|idlen|as_public|密文+tag。

    `salt` / `eph_priv` 只为测试向量留口子，线上随机。
    """
    salt = salt or secrets.token_bytes(16)
    eph_priv = eph_priv or (secrets.randbelow(_N - 1) + 1)
    as_pub = pub_from_priv(eph_priv)
    ua_pub = b64u_dec(p256dh_b64)
    auth = b64u_dec(auth_b64)
    ecdh_secret = ecdh(eph_priv, ua_pub)

    prk = hmac.new(auth, ecdh_secret, hashlib.sha256).digest()
    info = b"WebPush: info\x00" + ua_pub + as_pub
    ikm = hmac.new(prk, info + b"\x01", hashlib.sha256).digest()
    cek = hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12)
    # 0x02 是 RFC 8188 的最后一条记录标记
    body = aes128gcm_encrypt(cek, nonce, plaintext + b"\x02")
    return salt + struct.pack(">I", 4096) + bytes([len(as_pub)]) + as_pub + body


# ---------------------------------------------------------------- VAPID


def vapid_jwt(priv: int, aud: str, sub: str = "mailto:runnercoach@runnercoach.cn",
              ttl: int = 12 * 3600) -> str:
    """ES256 JWT。aud 是推送服务的 origin（不是订阅地址全路径）。"""
    header = b64u(json.dumps({"typ": "JWT", "alg": "ES256"},
                             separators=(",", ":")).encode())
    payload = b64u(json.dumps({"aud": aud, "exp": int(time.time()) + ttl,
                               "sub": sub}, separators=(",", ":")).encode())
    signing_input = f"{header}.{payload}".encode()
    return f"{header}.{payload}.{b64u(es256_sign(priv, signing_input))}"


# ---------------------------------------------------------------- 密钥与发送
def load_keys(path) -> dict:
    """读/建 VAPID 密钥（私钥只在服务器上，0600）。"""
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        if d.get("priv") and d.get("pub"):
            return d
    except (OSError, ValueError):
        pass
    priv = secrets.randbelow(_N - 1) + 1
    pub = pub_from_priv(priv)
    d = {"priv": b64u(priv.to_bytes(32, "big")), "pub": b64u(pub),
         "created": int(time.time())}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(d), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(path)
    return d


def send(sub: dict, keys: dict, payload: dict | None = None,
         ttl: int = 3600, timeout: float = 10) -> dict:
    """向一个订阅推一条。`sub` 需要 endpoint / p256dh / auth。

    返回 {ok, status, error}。**不抛异常**：推送失败不能影响同步任务。
    """
    url = str(sub.get("endpoint") or "")
    if not url.startswith("https://"):
        return {"ok": False, "status": 0, "error": "endpoint 不是 https"}
    origin = "{0.scheme}://{0.netloc}".format(urllib.request.urlparse(url))
    priv = int.from_bytes(b64u_dec(keys["priv"]), "big")
    body = b""
    headers = {
        "Authorization": f"vapid t={vapid_jwt(priv, origin)}, k={keys['pub']}",
        "TTL": str(int(ttl)),
        "Urgency": "normal",
        "Content-Length": "0",
    }
    if payload is not None:
        body = encrypt_payload(json.dumps(payload, ensure_ascii=False).encode(),
                              str(sub["p256dh"]), str(sub["auth"]))
        headers["Content-Encoding"] = "aes128gcm"
        headers["Content-Type"] = "application/octet-stream"
        headers["Content-Length"] = str(len(body))
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return {"ok": 200 <= r.status < 300, "status": r.status, "error": ""}
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = json.loads(e.read().decode("utf-8", "replace")).get("reason", "")
        except Exception:      # noqa: BLE001
            pass
        return {"ok": False, "status": e.code, "error": detail or str(e)}
    except Exception as e:     # noqa: BLE001 - 网络/证书都算失败
        return {"ok": False, "status": 0, "error": f"{type(e).__name__}: {e}"}

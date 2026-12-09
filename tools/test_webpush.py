# -*- coding: utf-8 -*-
"""Web Push 的密码学自检：每一块都对着**公开测试向量**逐字节对账。

    python tools/test_webpush.py

为什么值得单独写：推送链路（加密 → 签名 → POST）坏掉时，推送服务只会回
一句 `BadWebPushRequest`，你不知道是密钥派生出错、AES 出错、还是 JWT 签名
错了。这里把三块拆开，各自对着标准文档的官方向量比，出错位置一眼就看出来：

- AES-128 分组加密：FIPS-197 附录 C.1
- AES-128-GCM：NIST SP 800-38D 测试向量
- HKDF-SHA256：RFC 5869 附录 A.1
- P-256 + ECDH + aes128gcm 打包：RFC 8291 §5 的完整例子
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))

import webpush as WP  # noqa: E402

ok = fail = 0


def check(name: str, got, want) -> None:
    global ok, fail
    if got == want:
        ok += 1
        print(f"  [ok] {name}")
    else:
        fail += 1
        print(f"  [x]  {name}\n       期望 {want}\n       实际 {got}")


def h(s: str) -> bytes:
    return bytes.fromhex(s.replace(" ", ""))


def main() -> int:
    print("\n1. AES-128 分组加密（FIPS-197 C.1）")
    rk = WP._expand_key(h("000102030405060708090a0b0c0d0e0f"))
    check("单块加密", WP._encrypt_block(rk, h("00112233445566778899aabbccddeeff")).hex(),
          "69c4e0d86a7b0430d8cdb78070b4c55a")

    print("\n2. AES-128-GCM（NIST SP 800-38D）")
    k0 = b"\x00" * 16
    check("空明文的 tag",
          WP.aes128gcm_encrypt(k0, b"\x00" * 12, b"").hex(),
          "58e2fccefa7e3061367f1d57a4e7455a")
    check("16 字节零明文",
          WP.aes128gcm_encrypt(k0, b"\x00" * 12, b"\x00" * 16).hex(),
          "0388dace60b6a392f328c2b971b2fe78"
          "ab6e47d42cec13bdf53a67b21257bddf")

    print("\n3. HKDF-SHA256（RFC 5869 A.1）")
    check("OKM 前 42 字节",
          WP.hkdf(h("000102030405060708090a0b0c"), h("0b" * 22),
                  h("f0f1f2f3f4f5f6f7f8f9"), 42).hex(),
          "3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf"
          "34007208d5b887185865")

    print("\n4. P-256 / ECDH")
    check("私钥 1 的公钥是生成元",
          WP.pub_from_priv(1).hex(),
          "04" + f"{WP._GX:064x}" + f"{WP._GY:064x}")
    _a, _b = 0x1234567890ABCDEF, 0x0FEDCBA987654321
    check("两边算出的共享秘密一致",
          WP.ecdh(_a, WP.pub_from_priv(_b)),
          WP.ecdh(_b, WP.pub_from_priv(_a)))

    print("\n5. RFC 8291 §5 的完整例子")
    ua_priv = WP.b64u_dec("q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94")
    ua_pub = "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
    as_priv = WP.b64u_dec("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw")
    as_pub = WP.b64u_dec("BP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A8")
    auth = WP.b64u_dec("BTBZMqHH6r4Tts7J_aSIgg")
    salt = WP.b64u_dec("DGv6ra1nlYgDCS1FRnbzlw")
    check("ua_public 与 ua_private 配对",
          WP.pub_from_priv(int.from_bytes(ua_priv, "big")), WP.b64u_dec(ua_pub))
    check("as_public 与 as_private 配对",
          WP.pub_from_priv(int.from_bytes(as_priv, "big")), as_pub)

    check("ecdh_secret",
          WP.b64u(WP.ecdh(int.from_bytes(as_priv, "big"), WP.b64u_dec(ua_pub))),
          "kyrL1jIIOHEzg3sM2ZWRHDRB62YACZhhSlknJ672kSs")
    check("as_public 回填进 header",
          WP.b64u(WP.pub_from_priv(int.from_bytes(as_priv, "big"))),
          "BP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A8")

    # 完整打包：同一条明文、同一组密钥、同一个 salt → 必须逐字节相同
    plain = b"When I grow up, I want to be a watermelon"
    body = WP.encrypt_payload(plain, ua_pub, WP.b64u(auth), salt=salt,
                              eph_priv=int.from_bytes(as_priv, "big"))
    check("整条 aead 正文（145 字节）",
          WP.b64u(body),
          "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27ml"
          "mlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPT"
          "pK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN")

    print("\n6. VAPID JWT")
    check("ES256 签名是 64 字节（不是 DER）", len(WP.es256_sign(7, b"hi")), 64)
    _jwt = WP.vapid_jwt(0x1234, "https://push.example.net")
    check("JWT 三段", len(_jwt.split(".")), 3)

    print(f"\n{'√ 全部通过' if not fail else '× 有失败'}：{ok} 项通过，{fail} 项失败")
    return 0 if not fail else 1


if __name__ == "__main__":
    raise SystemExit(main())

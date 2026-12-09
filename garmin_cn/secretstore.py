# -*- coding: utf-8 -*-
"""本机凭据的对称加密：Windows 走 DPAPI，Linux 可选用文件密钥（AES-GCM）。

为什么不用第三方加密库
----------------------
Windows 的 DPAPI（`CryptProtectData`）由系统托管密钥，密文绑定当前用户账户：
复制到别的机器、换个用户都解不开，正好用来存 Keep 这种「只能账密换短效
token、过期必须重登」的凭据。

非 Windows 上原来明确报告不可用，调用方退化为「只存 token，过期要求重新
登录」。但网页版跑在 Linux 服务器上，一台机器几十个用户，明文落盘不合适。
所以加一条可选后端：环境变量 `RC_SECRET_KEY` 指到一个 32 字节的密钥文件
（0600，不存在就自动生成），用 AES-GCM 加密。只有服务器会设这个变量——
安卓和桌面开发机不受影响（没有变量就还是「DPAPI 或不可用」）。

两条后端的密文互相认得：文件密钥的密文带 `f1:` 前缀，DPAPI 的是裸 base64。
"""
from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes as wt
import os
import sys
from pathlib import Path

CRYPTPROTECT_UI_FORBIDDEN = 0x01
KEY_ENV = "RC_SECRET_KEY"
_FILE_PREFIX = "f1:"


class _BLOB(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


if sys.platform == "win32":  # pragma: no cover - 平台分支
    _crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _crypt32.CryptProtectData.restype = wt.BOOL
    _crypt32.CryptUnprotectData.restype = wt.BOOL
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
else:  # pragma: no cover
    _crypt32 = None
    _kernel32 = None


# ---------------------------------------------------------------- 文件密钥后端
def _aesgcm():
    """只有装了 cryptography 才有这条后端；没装就如实不可用。"""
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except Exception:      # noqa: BLE001 - 没装/装坏了都当不可用
        return None
    return AESGCM


def _keyfile() -> Path | None:
    raw = (os.environ.get(KEY_ENV) or "").strip()
    return Path(raw) if raw else None


def _file_ok() -> bool:
    return _keyfile() is not None and _aesgcm() is not None


def _key_bytes() -> bytes:
    p = _keyfile()
    if p is None:
        raise OSError(f"没有设置 {KEY_ENV}")
    if p.is_file():
        b = p.read_bytes()
        if len(b) != 32:
            # 不截断、不重建：损坏的密钥直接报错，否则会「成功」解出一堆乱码
            raise OSError("密钥文件损坏（应正好 32 字节），删掉它会被重新生成")
        return b
    p.parent.mkdir(parents=True, exist_ok=True)
    fresh = os.urandom(32)
    # O_BINARY：Windows 上不加会把随机字节里的 0x0A 翻译成 CRLF，密钥就变成 33 字节
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(p, flags, 0o600)
    except FileExistsError:
        # 另一个进程刚好建好了：用它的，别覆盖（覆盖会让它刚加密的数据解不开）
        b = p.read_bytes()
        if len(b) != 32:
            raise OSError("密钥文件损坏（应正好 32 字节）") from None
        return b
    try:
        os.write(fd, fresh)
    finally:
        os.close(fd)
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return fresh


def _file_protect(text: str) -> str:
    AESGCM = _aesgcm()
    if AESGCM is None:
        raise OSError("没有 cryptography，无法用文件密钥加密")
    nonce = os.urandom(12)
    ct = AESGCM(_key_bytes()).encrypt(nonce, text.encode("utf-8"), b"")
    return _FILE_PREFIX + base64.b64encode(nonce + ct).decode("ascii")


def _file_unprotect(token: str) -> str:
    AESGCM = _aesgcm()
    if AESGCM is None:
        raise OSError("没有 cryptography，无法用文件密钥解密")
    raw = base64.b64decode(token[len(_FILE_PREFIX):])
    return AESGCM(_key_bytes()).decrypt(
        raw[:12], raw[12:], b"").decode("utf-8")


# ---------------------------------------------------------------- DPAPI 后端
def available() -> bool:
    """当前环境有没有可用的加密后端（DPAPI 或文件密钥）。"""
    return _crypt32 is not None or _file_ok()


def _call(fn, data: bytes) -> bytes:
    if fn is None:
        raise OSError("当前平台没有可用的系统加密（DPAPI）")
    if not data:
        raise ValueError("不能加密空内容")
    buf = ctypes.create_string_buffer(data, len(data))
    src = _BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out = _BLOB()
    ok = fn(ctypes.byref(src), None, None, None, None,
            CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out))
    if not ok:
        raise OSError(ctypes.get_last_error(), "DPAPI 调用失败")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        _kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))


def protect(text: str) -> str:
    """明文 → 密文。同一个用户/同一台机器下可解密，搬走就解不开。"""
    if _crypt32 is not None:
        return base64.b64encode(
            _call(_crypt32.CryptProtectData, text.encode("utf-8"))).decode("ascii")
    return _file_protect(text)


def unprotect(token: str) -> str:
    """密文 → 明文；密文损坏或换了账户/密钥文件会抛异常。"""
    tok = (token or "").strip()
    if tok.startswith(_FILE_PREFIX):
        return _file_unprotect(tok)
    raw = _call(_crypt32.CryptUnprotectData, base64.b64decode(tok))
    return raw.decode("utf-8")

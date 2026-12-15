"""Windows 自帶的加密接口（不依賴任何要編譯的庫）：DPAPI、PBKDF2-SHA256、AES-256-GCM。"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os

_crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_bcrypt = ctypes.WinDLL("bcrypt")

_CRYPTPROTECT_UI_FORBIDDEN = 0x1
_BCRYPT_ALG_HANDLE_HMAC_FLAG = 0x8
_STATUS_AUTH_TAG_MISMATCH = 0xC000A002


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.c_void_p)]


def _blob(data: bytes) -> tuple[_Blob, ctypes.Array]:
    buf = ctypes.create_string_buffer(data, max(len(data), 1))
    return _Blob(len(data), ctypes.cast(buf, ctypes.c_void_p)), buf


def _take(b: _Blob) -> bytes:
    try:
        return ctypes.string_at(b.pbData, b.cbData) if b.cbData else b""
    finally:
        if b.pbData:
            _kernel32.LocalFree(ctypes.c_void_p(b.pbData))


def dpapi_protect(data: bytes) -> bytes:
    i, _keep = _blob(data)
    o = _Blob()
    if not _crypt32.CryptProtectData(ctypes.byref(i), None, None, None, None,
                                     _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(o)):
        raise ctypes.WinError(ctypes.get_last_error())
    return _take(o)


def dpapi_unprotect(blob: bytes) -> bytes:
    i, _keep = _blob(blob)
    o = _Blob()
    if not _crypt32.CryptUnprotectData(ctypes.byref(i), None, None, None, None,
                                       _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(o)):
        raise ValueError("無法解密（不是本機本賬號加密的數據，或數據已損壞）")
    return _take(o)


def _check(status: int, what: str) -> None:
    if status != 0:
        raise OSError(f"{what} 失敗：0x{status & 0xFFFFFFFF:08X}")


def pbkdf2_sha256(password: str, salt: bytes, iterations: int = 200_000, length: int = 32) -> bytes:
    h = ctypes.c_void_p()
    _check(_bcrypt.BCryptOpenAlgorithmProvider(ctypes.byref(h), "SHA256", None, _BCRYPT_ALG_HANDLE_HMAC_FLAG),
           "打開 SHA256")
    try:
        pw = password.encode("utf-8")
        out = ctypes.create_string_buffer(length)
        _check(_bcrypt.BCryptDeriveKeyPBKDF2(h, pw, len(pw), salt, len(salt), ctypes.c_ulonglong(iterations),
                                             out, length, 0), "PBKDF2")
        return out.raw
    finally:
        _bcrypt.BCryptCloseAlgorithmProvider(h, 0)


class _AuthInfo(ctypes.Structure):
    _fields_ = [("cbSize", wt.ULONG), ("dwInfoVersion", wt.ULONG),
                ("pbNonce", ctypes.c_void_p), ("cbNonce", wt.ULONG),
                ("pbAuthData", ctypes.c_void_p), ("cbAuthData", wt.ULONG),
                ("pbTag", ctypes.c_void_p), ("cbTag", wt.ULONG),
                ("pbMacContext", ctypes.c_void_p), ("cbMacContext", wt.ULONG),
                ("cbAAD", wt.ULONG), ("cbData", ctypes.c_ulonglong), ("dwFlags", wt.ULONG)]


def _gcm(key: bytes, nonce: bytes, data: bytes, tag: ctypes.Array, encrypt: bool) -> bytes:
    if len(key) != 32:
        raise ValueError("AES 密鑰必須是 32 字節")
    alg, hk = ctypes.c_void_p(), ctypes.c_void_p()
    _check(_bcrypt.BCryptOpenAlgorithmProvider(ctypes.byref(alg), "AES", None, 0), "打開 AES")
    try:
        mode = ctypes.create_unicode_buffer("ChainingModeGCM")
        _check(_bcrypt.BCryptSetProperty(alg, "ChainingMode", mode, ctypes.sizeof(mode), 0), "設置 GCM")
        kbuf = ctypes.create_string_buffer(key, 32)
        _check(_bcrypt.BCryptGenerateSymmetricKey(alg, ctypes.byref(hk), None, 0, kbuf, 32, 0), "生成密鑰")
        try:
            nbuf = ctypes.create_string_buffer(nonce, 12)
            info = _AuthInfo(ctypes.sizeof(_AuthInfo), 1, ctypes.cast(nbuf, ctypes.c_void_p), 12, None, 0,
                             ctypes.cast(tag, ctypes.c_void_p), 16, None, 0, 0, 0, 0)
            n = len(data)
            inb = ctypes.create_string_buffer(data, max(n, 1))
            outb = ctypes.create_string_buffer(max(n, 1))
            cb = wt.ULONG()
            fn = _bcrypt.BCryptEncrypt if encrypt else _bcrypt.BCryptDecrypt
            st = fn(hk, inb, n, ctypes.byref(info), None, 0, outb, n, ctypes.byref(cb), 0)
            if not encrypt and (st & 0xFFFFFFFF) == _STATUS_AUTH_TAG_MISMATCH:
                raise ValueError("密碼錯誤或數據已被篡改")
            _check(st, "AES-GCM")
            return outb.raw[:cb.value]
        finally:
            _bcrypt.BCryptDestroyKey(hk)
    finally:
        _bcrypt.BCryptCloseAlgorithmProvider(alg, 0)


def aes_gcm_encrypt(key: bytes, plaintext: bytes) -> bytes:
    nonce = os.urandom(12)
    tag = ctypes.create_string_buffer(16)
    ct = _gcm(key, nonce, plaintext, tag, True)
    return nonce + tag.raw + ct


def aes_gcm_decrypt(key: bytes, blob: bytes) -> bytes:
    if len(blob) < 28:
        raise ValueError("數據太短")
    tag = ctypes.create_string_buffer(blob[12:28], 16)
    return _gcm(key, blob[:12], blob[28:], tag, False)

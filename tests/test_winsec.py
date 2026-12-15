import pytest

from desens.winsec import aes_gcm_decrypt, aes_gcm_encrypt, dpapi_protect, dpapi_unprotect, pbkdf2_sha256


def test_dpapi_roundtrip():
    assert dpapi_unprotect(dpapi_protect(b"x" * 1000)) == b"x" * 1000


def test_dpapi_empty():
    assert dpapi_unprotect(dpapi_protect(b"")) == b""


def test_pbkdf2_known_vector():
    # RFC 7914 PBKDF2-HMAC-SHA256 測試向量：P="passwd", S="salt", c=1, dkLen=64 的前 32 字節
    k = pbkdf2_sha256("passwd", b"salt", iterations=1, length=32)
    assert k.hex() == "55ac046e56e3089fec1691c22544b605f94185216dde0465e68b9d57c20dacbc"


def test_aes_gcm_roundtrip_and_tamper():
    k = pbkdf2_sha256("pw", b"s" * 16, iterations=1000)
    blob = aes_gcm_encrypt(k, b"hello")
    assert aes_gcm_decrypt(k, blob) == b"hello"
    with pytest.raises(ValueError):
        aes_gcm_decrypt(k, blob[:-1] + bytes([blob[-1] ^ 1]))


def test_aes_gcm_wrong_key():
    blob = aes_gcm_encrypt(b"a" * 32, b"secret")
    with pytest.raises(ValueError):
        aes_gcm_decrypt(b"b" * 32, blob)


def test_aes_gcm_nonce_random():
    assert aes_gcm_encrypt(b"a" * 32, b"x")[:12] != aes_gcm_encrypt(b"a" * 32, b"x")[:12]

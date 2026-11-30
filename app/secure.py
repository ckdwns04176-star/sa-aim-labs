"""Windows DPAPI 로그인 토큰 암호화 (v2.1.5).

PC방 공용 PC 에서 다음 사람이 앱을 켰을 때 앞 손님 계정으로 들어가지 않도록,
'이 PC에서 로그인 유지' 를 켠 경우에만 토큰을 저장하고, 그 값은 **현재 Windows
사용자 범위**로 암호화한다(``CryptProtectData`` · ``CRYPTPROTECT_LOCAL_MACHINE`` 없음).

Windows 가 아니면 DPAPI 자체가 없으므로 기존 방식을 그대로 쓴다(저장소가 판단).
"""
from __future__ import annotations

import base64
import sys

PREFIX = "dpapi:"
CRYPTPROTECT_UI_FORBIDDEN = 0x1


class SecureError(RuntimeError):
    """DPAPI 암호화·복호화 실패."""


def available() -> bool:
    """이 OS 에서 DPAPI 를 쓸 수 있는가."""
    return sys.platform.startswith("win")


def is_protected(blob: str) -> bool:
    return isinstance(blob, str) and blob.startswith(PREFIX)


def protect(text: str) -> str:
    """문자열 → ``dpapi:<base64>``."""
    if not available():
        raise SecureError("DPAPI 는 Windows 에서만 쓸 수 있습니다")
    return PREFIX + base64.b64encode(_protect_bytes(str(text).encode("utf-8"))).decode("ascii")


def unprotect(blob: str) -> str:
    """``dpapi:<base64>`` → 문자열."""
    if not is_protected(blob):
        raise SecureError("암호화되지 않은 값입니다")
    raw = base64.b64decode(blob[len(PREFIX):].encode("ascii"))
    return _unprotect_bytes(raw).decode("utf-8")


# ---------------------------------------------------------------- DPAPI
def _blob_type():
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    return ctypes, DATA_BLOB


def _crypt32(ctypes):
    return ctypes.WinDLL("crypt32", use_last_error=True)


def _kernel32(ctypes):
    return ctypes.WinDLL("kernel32", use_last_error=True)


def _protect_bytes(raw: bytes) -> bytes:
    """CryptProtectData — 현재 사용자 범위."""
    ctypes, DATA_BLOB = _blob_type()
    buf = ctypes.create_string_buffer(raw, max(1, len(raw)))
    data_in = DATA_BLOB(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    data_out = DATA_BLOB()
    ok = _crypt32(ctypes).CryptProtectData(ctypes.byref(data_in), "SA LABS", None, None, None,
                                          CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(data_out))
    if not ok:
        raise SecureError(f"DPAPI 암호화 실패 (code {ctypes.get_last_error()})")
    try:
        return ctypes.string_at(data_out.pbData, data_out.cbData)
    finally:
        _kernel32(ctypes).LocalFree(data_out.pbData)


def _unprotect_bytes(raw: bytes) -> bytes:
    """CryptUnprotectData — 이 Windows 사용자만 풀 수 있다."""
    ctypes, DATA_BLOB = _blob_type()
    buf = ctypes.create_string_buffer(raw, max(1, len(raw)))
    data_in = DATA_BLOB(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    data_out = DATA_BLOB()
    ok = _crypt32(ctypes).CryptUnprotectData(ctypes.byref(data_in), None, None, None, None,
                                            CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(data_out))
    if not ok:
        raise SecureError(f"DPAPI 복호화 실패 (code {ctypes.get_last_error()})")
    try:
        return ctypes.string_at(data_out.pbData, data_out.cbData)
    finally:
        _kernel32(ctypes).LocalFree(data_out.pbData)

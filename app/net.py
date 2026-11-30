"""공용 HTTPS 설정 — 모든 HTTPS 요청이 같은 SSL 컨텍스트를 쓴다 (v2.1.4).

PC방·백신의 HTTPS 검사(SSL 가로채기) 기능은 서버 인증서를 **PC 에 설치된
자기 루트 인증서로 다시 서명한 인증서**로 바꿔 끼운다.  파이썬에 함께 들어
있는 certifi 목록만 믿던 예전 코드는 그 인증서를 알 수 없어 로그인이
`CERTIFICATE_VERIFY_FAILED` 로 실패했다(사용자에게는 영어 원문만 보였다).

이 모듈은 세 가지를 한 곳에서 정한다.

1. **Windows**: ``truststore`` 로 Windows 인증서 저장소와 Windows 검증 정책을
   그대로 쓴다.  PC방·백신이 PC 에 설치한 루트 인증서도 자동으로 신뢰되므로
   HTTPS 검사를 켜 둔 PC방에서도 인증서 검증이 통과한다.
2. **그 밖의 OS 또는 truststore 를 쓸 수 없을 때**: 파이썬 기본 컨텍스트
   (``ssl.create_default_context()`` = certifi/시스템 CA).
3. **약한 인증서 대체 경로**: 기본 컨텍스트가 ``key too weak`` · ``md too weak``
   로 실패할 때**만**, 같은 검증(체인 + 호스트 이름)을 그대로 둔 채 OpenSSL 최소
   보안 수준만 1로 낮춘 컨텍스트로 **한 번** 다시 시도한다.  옛 서버·내부
   장비의 1024비트 RSA 인증서를 받아 주기 위한 것이고, RSA 512 같은 더 약한
   키는 이 경로에서도 거부된다(SECLEVEL 1 = 80비트 보안).

**인증서 검증을 끄는 경로는 이 파일에도, 이 파일을 쓰는 어디에도 없다.**
``CERT_NONE`` · ``check_hostname=False`` · ``verify=False`` ·
``_create_unverified_context`` 를 쓰지 않으며, HTTP 로 우회하지도 않는다.
"""
from __future__ import annotations

import logging
import os
import ssl
import urllib.error
import urllib.request
from typing import Any

log = logging.getLogger("net")

# 사용자에게 보여 줄 안내 — 영어 원문 대신 이 문장을 쓴다.
SSL_HINT = ("PC방·백신의 보안 검사 때문에 서버 인증서를 확인하지 못했습니다. "
            "잠시 후 다시 시도하거나, 백신의 'HTTPS 검사'를 꺼 주세요.")

# OpenSSL 이 "키/서명이 약해서 거부" 할 때 내는 문구 (3.x · 1.1 공통)
_WEAK_MARKERS = ("too weak", "key too small")

DEFAULT_TIMEOUT = 20.0

# weak_ok=False → 기본 컨텍스트 · weak_ok=True → SECLEVEL=1 대체 컨텍스트
_CONTEXTS: dict[bool, Any] = {}


# ------------------------------------------------------------------ 컨텍스트
def truststore_available() -> bool:
    """Windows 에서 truststore 를 실제로 쓸 수 있는지 (import 까지 확인)."""
    if os.name != "nt":
        return False
    try:
        import truststore  # noqa: F401
    except Exception:  # noqa: BLE001 - 없으면 기본 컨텍스트로 간다
        log.warning("truststore 를 불러오지 못했습니다 · 기본 컨텍스트를 사용합니다")
        return False
    return True


def _build_context(weak_ok: bool, *, use_truststore: bool | None = None) -> ssl.SSLContext:
    """새 SSL 컨텍스트를 만든다 (캐시 없음 — 테스트·진단용).

    ``use_truststore`` 를 주지 않으면 Windows 에서만 truststore 를 쓴다.
    """
    want_truststore = truststore_available() if use_truststore is None else bool(use_truststore)
    ctx: Any = None
    if want_truststore:
        try:
            import truststore

            ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        except Exception:  # noqa: BLE001 - truststore 실패는 기본 컨텍스트로
            log.warning("truststore 컨텍스트를 만들지 못해 기본 컨텍스트로 대체합니다",
                        exc_info=True)
            ctx = None
    if ctx is None:
        ctx = ssl.create_default_context()
    # 기본값과 같지만, 이 두 줄이 이 모듈의 약속이다 — 검증은 항상 켜져 있다.
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.check_hostname = True
    if weak_ok:
        # OpenSSL 최소 보안 수준(기본 2)을 1 로 낮춘다.  검증(체인·호스트 이름)은
        # 그대로 유지되며, RSA 1024(80비트)는 통과하고 RSA 512(64비트)는 거부된다.
        try:
            ctx.set_ciphers("DEFAULT@SECLEVEL=1")
        except ssl.SSLError:  # pragma: no cover - openssl 이 SECLEVEL 을 모를 때
            log.warning("SECLEVEL=1 컨텍스트를 만들지 못했습니다", exc_info=True)
    return ctx


def ssl_context(*, weak_ok: bool = False) -> ssl.SSLContext:
    """프로세스 공용 SSL 컨텍스트 (한 번 만들어 재사용)."""
    ctx = _CONTEXTS.get(bool(weak_ok))
    if ctx is not None:
        return ctx
    ctx = _build_context(bool(weak_ok))
    _CONTEXTS[bool(weak_ok)] = ctx
    return ctx


def context_source() -> str:
    """지금 쓰는 컨텍스트가 무엇인지 — 로그·진단용 (`truststore` / `default`)."""
    return "truststore" if truststore_available() else "default"


def reset_contexts() -> None:
    """캐시한 컨텍스트를 버린다 (테스트에서 신뢰 저장소를 바꿀 때)."""
    _CONTEXTS.clear()


# ------------------------------------------------------------------ 요청
def urlopen(request: Any, timeout: float | None = None, **kwargs: Any):
    """HTTPS 요청 — 공용 컨텍스트를 쓰고, 약한 키일 때만 한 번 더 시도한다.

    ``urllib.request.urlopen`` 과 같은 방식으로 쓰고 같은 예외를 올린다.
    """
    if isinstance(request, str):
        request = urllib.request.Request(request)
    limit = DEFAULT_TIMEOUT if timeout is None else timeout
    try:
        return urllib.request.urlopen(request, timeout=limit,
                                      context=ssl_context(), **kwargs)
    except Exception as exc:  # noqa: BLE001 - 약한 키가 아니면 그대로 올린다
        if not is_weak_key_error(exc):
            raise
        log.info("약한 인증서 키로 실패 → SECLEVEL=1 로 1회 재시도 · %s", exc)
        return urllib.request.urlopen(request, timeout=limit,
                                      context=ssl_context(weak_ok=True), **kwargs)


# ------------------------------------------------------------------ 오류 판별
def _chain(exc: BaseException):
    """예외와 그 원인·이유를 중복 없이 훑는다 (URLError.reason 포함)."""
    seen: set[int] = set()
    stack: list[Any] = [exc]
    while stack:
        item = stack.pop()
        if item is None or id(item) in seen:
            continue
        seen.add(id(item))
        yield item
        if isinstance(item, BaseException):
            stack.append(getattr(item, "reason", None))
            stack.append(getattr(item, "__cause__", None))
            stack.append(getattr(item, "__context__", None))


def is_ssl_error(exc: BaseException | None) -> bool:
    """SSL/인증서 검증 오류인지 — URLError 로 감싸여 있어도 찾아낸다."""
    if exc is None:
        return False
    for item in _chain(exc):
        if isinstance(item, ssl.SSLError):
            return True
        if isinstance(item, ssl.CertificateError):  # 3.7+ 에서 SSLCertVerificationError
            return True
        text = str(item).upper()
        if "CERTIFICATE_VERIFY_FAILED" in text or "SSL: " in text or "SSLEERROR" in text:
            return True
    return False


def _weak_key_error(exc: BaseException | None) -> bool:
    """``key too weak`` · ``md too weak`` 로 거부된 경우인지."""
    for item in _chain(exc):
        text = str(item).lower()
        if any(marker in text for marker in _WEAK_MARKERS):
            return True
    return False


def is_weak_key_error(exc: BaseException | None) -> bool:
    """``key too weak`` · ``md too weak`` 인지 — 다른 모듈(requests 어댑터)도 쓴다."""
    return _weak_key_error(exc)


def error_message(exc: BaseException | None, fallback: str = "") -> str:
    """화면에 보여 줄 문장 — SSL 오류면 친절한 안내, 아니면 fallback/원문.

    원문 오류는 로그에 남긴다(사용자 화면에는 영어 원문을 보이지 않는다).
    """
    if is_ssl_error(exc):
        log.warning("SSL 오류 — 안내 문구로 대체 · %r", exc)
        return SSL_HINT
    return fallback or (str(exc) if exc is not None else "")

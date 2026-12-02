"""선택 재조회 OCR 피드백 — 사용자가 고친 칸 그림 + 정답을 익명으로 모은다 (v2.2.7).

왜 모으나
---------
`매치 보드 → 선택 재조회` 는 OCR 이 한 글자 틀린 닉네임을 사용자가 직접 고쳐
넥슨 API 로 확인하는 길이다.  그 순간 "이 그림 → 이 글자" 라는 **실기 정답**이
생기므로, 다음 OCR 학습(C-4 이후)의 실기 데이터로 쓸 수 있다.

무엇을 보내나
-------------
* 그 칸의 **크롭 JPEG**(base64, 보통 3~10KB) 와 **정답 텍스트**, OCR 이 읽었던 글자
* 화면 종류(match10/lobby) · 자리(team/slot) · 화면 크기 · 앱 버전
* 보내지 않는 것: 내 닉네임·계정·API 키·파일 경로.  사용자 식별자는 없다(익명).

언제 보내나
-----------
닉네임을 **고쳐서** 넥슨 조회에 **성공한** 칸만.  실패했거나 그대로 조회한 칸은 보내지
않는다(정답이 확인되지 않은 그림은 학습에 쓸 수 없다).

설정 → F8 스크린샷 → "선택 재조회 오답 익명 수집" 토글로 끌 수 있다.
실패는 조용히 무시한다 — 네트워크·서버 문제가 매치 보드 동작을 막지 않는다.
"""
from __future__ import annotations

import base64
import hashlib
import logging
import threading
from typing import Any, Callable

from . import paths, supabase_sync

log = logging.getLogger(__name__)

SETTING = "ocr_feedback"
DEFAULT_ENABLED = True
RPC = "ocr_feedback_add"
MAX_PER_RUN = 40                 # 한 번 실행에서 보내는 최대 칸 수 (서버 보호)
MAX_IMAGE_BYTES = 120_000        # 크롭 한 장 상한 (약 120KB)
_JPEG_QUALITY = 88

_sent: set[str] = set()
_sent_lock = threading.Lock()
_count = 0
_threads: list[threading.Thread] = []


def enabled(store: Any) -> bool:
    """설정값 (없으면 기본 켜짐).  store 가 없거나 이상해도 기본값."""
    try:
        settings = getattr(store, "settings", None) or {}
    except Exception:  # noqa: BLE001 - 설정을 못 읽으면 기본값
        return DEFAULT_ENABLED
    if not isinstance(settings, dict):
        return DEFAULT_ENABLED
    value = settings.get(SETTING, DEFAULT_ENABLED)
    return bool(value)


def payload_hash(name: str, ocr_text: str, image: bytes) -> str:
    """같은 그림·같은 정답을 두 번 보내지 않기 위한 지문."""
    digest = hashlib.sha256()
    digest.update(str(name or "").encode("utf-8"))
    digest.update(b"\x1f")
    digest.update(str(ocr_text or "").encode("utf-8"))
    digest.update(b"\x1f")
    digest.update(image or b"")
    return digest.hexdigest()


def crop_jpeg(image: Any, rect: Any, *, quality: int = _JPEG_QUALITY) -> bytes | None:
    """PIL 이미지 + (x, y, w, h) → 작은 JPEG 바이트.  실패하면 None."""
    try:
        import io

        x, y, w, h = (int(v) for v in list(rect)[:4])
        if w <= 0 or h <= 0:
            return None
        width, height = image.size
        x = max(0, min(x, width - 1))
        y = max(0, min(y, height - 1))
        box = (x, y, min(width, x + w), min(height, y + h))
        if box[2] <= box[0] or box[3] <= box[1]:
            return None
        crop = image.crop(box)
        buffer = io.BytesIO()
        crop.save(buffer, "JPEG", quality=int(quality))
        data = buffer.getvalue()
        return data if 0 < len(data) <= MAX_IMAGE_BYTES else None
    except Exception:  # noqa: BLE001 - 그림을 못 만들면 보내지 않는다
        log.debug("ocr feedback crop failed", exc_info=True)
        return None


def build_payload(*, name: str, ocr_text: str, image: bytes, layout: str = "",
                  team: str = "", slot: int = 0, size: Any = None,
                  app_version: str = "") -> dict[str, Any]:
    """Supabase RPC(`ocr_feedback_add`) 인자 — 이름은 SQL 함수와 같아야 한다."""
    width = height = 0
    try:
        if size is not None and len(list(size)) >= 2:
            width, height = int(size[0]), int(size[1])
    except (TypeError, ValueError):
        width = height = 0
    return {
        "p_name": str(name or "").strip()[:24],
        "p_ocr_text": str(ocr_text or "").strip()[:24],
        "p_image_b64": base64.b64encode(image or b"").decode("ascii"),
        "p_image_sha": payload_hash(name, ocr_text, image),
        "p_layout": str(layout or "")[:16],
        "p_team": str(team or "")[:8],
        "p_slot": int(slot or 0),
        "p_width": width,
        "p_height": height,
        "p_app_version": str(app_version or "")[:16],
    }


def _send(payload: dict[str, Any],
          client_factory: Callable[[], Any] | None = None) -> dict[str, Any]:
    try:
        if client_factory is not None:
            client = client_factory()
        else:
            config = supabase_sync.load_config()
            client = supabase_sync.SupabaseClient(config.get("url", ""), config.get("anon_key", ""))
        client.rpc(RPC, payload)
        return {"ok": True}
    except Exception as exc:  # noqa: BLE001 - 실패는 조용히 (앱 동작에 영향 없음)
        log.debug("ocr feedback send failed · %s", exc)
        return {"ok": False, "message": str(exc)[:200]}


def submit(store: Any, *, name: str, ocr_text: str, image: bytes, layout: str = "",
           team: str = "", slot: int = 0, size: Any = None,
           client_factory: Callable[[], Any] | None = None,
           sync: bool = False) -> dict[str, Any]:
    """한 칸 피드백 전송.  기본은 백그라운드 스레드 — 결과는 기다리지 않는다.

    ``sync=True`` 는 테스트·진단용으로 그 자리에서 보낸다.
    """
    global _count
    if not enabled(store):
        return {"ok": False, "skipped": "disabled"}
    if not str(name or "").strip() or not image:
        return {"ok": False, "skipped": "empty"}
    if len(image) > MAX_IMAGE_BYTES:
        return {"ok": False, "skipped": "too_large"}
    key = payload_hash(name, ocr_text, image)
    with _sent_lock:
        if key in _sent:
            return {"ok": False, "skipped": "duplicate"}
        if _count >= MAX_PER_RUN:
            return {"ok": False, "skipped": "limit"}
        _sent.add(key)
        _count += 1
    payload = build_payload(name=name, ocr_text=ocr_text, image=image, layout=layout,
                            team=team, slot=slot, size=size,
                            app_version=paths.APP_VERSION)
    if sync:
        return _send(payload, client_factory)
    thread = threading.Thread(target=_send, args=(payload, client_factory),
                              name="ocr-feedback", daemon=True)
    thread.start()
    _threads.append(thread)
    del _threads[:-8]          # 끝난 스레드 참조는 최근 8개만 남긴다
    return {"ok": True, "queued": True}


def wait(timeout: float = 5.0) -> None:
    """테스트용 — 지금까지 띄운 전송 스레드가 끝나기를 기다린다."""
    for thread in list(_threads):
        thread.join(timeout)


def reset_for_tests() -> None:
    global _count
    with _sent_lock:
        _sent.clear()
        _count = 0

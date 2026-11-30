"""PaddleOCR 한국어 인식(rec-only) 엔진 — ONNX Runtime CPU · v2.2.0 C-1.

F8 스크린샷에서 닉네임 칸만 잘라 **글자 인식(rec)만** 돌린다.  검출(det)은 쓰지
않는다 — 화면 배치가 항상 같으므로 칸 좌표는 ``app.ocr_rects`` 가 계산한다.
(전체 화면 det+rec 는 느리고 작은 한글을 놓쳐서 C-1 지시서에서 제외했다.)

* 모델: ``korean_PP-OCRv5_mobile_rec`` ONNX (약 13MB) + ``ppocrv5_korean_dict.txt``
* 전처리: PaddleOCR 표준 — 높이 48 · 비율 유지 · 오른쪽 0 패딩(최소 320) ·
  ``(x/255 - 0.5) / 0.5``
* 디코딩: CTC greedy (blank 0 · 반복 병합) — 글자별 최대 확률의 평균이 신뢰도
* 모델 경로는 인자로 받는다 → C-3 에서 학습한 모델로 갈아끼울 수 있다.

엔진 설정은 두 가지다.

* ``자동(PaddleOCR 우선)`` — v2.2.2 기본값.  새 엔진으로 읽고, 오류·빈 결과·모델 없음이면
  Windows OCR 로 넘어간다(사용자는 아무것도 고르지 않아도 가장 잘 읽는 쪽으로 간다)
* ``Windows OCR`` — Windows 내장 한국어 OCR 만 쓴다(새 엔진을 끄고 싶을 때)

이 모듈은 Windows 없이(Linux·CI)에서도 동작한다.  Windows 내장 OCR 은 여기서
가져다 쓰지 않는다 — 폴백은 호출부(``app.f8watch``)가 ``app.capture`` 로 잇는다.
"""
from __future__ import annotations

import io
import os
import threading
import time
from pathlib import Path
from typing import Any, Iterable, Sequence

MODEL_FILE = "korean_rec.onnx"
DICT_FILE = "korean_dict.txt"

REC_HEIGHT = 48
MIN_WIDTH = 320
MAX_WIDTH = 960           # 아주 넓은 칸에서도 텐서가 커지지 않게
WIDTH_STEP = 8            # 모델 스트라이드(8) 배수
BLANK_INDEX = 0
DEFAULT_BATCH = 8

ENGINE_AUTO = "auto"
ENGINE_WINDOWS = "windows"
ENGINE_PADDLE = "paddle"
DEFAULT_ENGINE = ENGINE_AUTO   # v2.2.2: 자동(PaddleOCR 우선) — 실패하면 Windows OCR 폴백
ENGINE_CHOICES = (ENGINE_AUTO, ENGINE_WINDOWS)
ENGINE_LABELS = {
    ENGINE_AUTO: "자동(PaddleOCR 우선)",
    ENGINE_WINDOWS: "Windows OCR",
}
ENGINE_ORDER = (ENGINE_AUTO, ENGINE_WINDOWS)

_SESSIONS: dict[tuple[str, str], Any] = {}
_SESSION_LOCK = threading.Lock()
_DICTS: dict[str, list[str]] = {}


# ---------------------------------------------------------------- 설정 · 상태
def normalize_engine(value: Any) -> str:
    """설정값 → ``auto`` / ``windows`` (모르는 값·빈 값은 기본값 auto = PaddleOCR 우선)."""
    key = str(value or "").strip().lower()
    return key if key in ENGINE_CHOICES else DEFAULT_ENGINE


def engine_labels() -> list[dict[str, str]]:
    """UI 에 그대로 넘길 선택지 목록."""
    return [{"value": value, "label": ENGINE_LABELS[value]} for value in ENGINE_CHOICES]


def model_path() -> Path:
    override = os.environ.get("SA_AL_OCR_MODEL")
    if override:
        return Path(override).expanduser()
    from . import paths

    return paths.assets_dir() / "ocr" / MODEL_FILE


def dict_path() -> Path:
    override = os.environ.get("SA_AL_OCR_DICT")
    if override:
        return Path(override).expanduser()
    from . import paths

    return paths.assets_dir() / "ocr" / DICT_FILE


def available(model: str | os.PathLike[str] | None = None,
              dictionary: str | os.PathLike[str] | None = None) -> bool:
    """onnxruntime 을 쓸 수 있고 모델·사전 파일이 있는가."""
    target = Path(model) if model else model_path()
    table = Path(dictionary) if dictionary else dict_path()
    try:
        import onnxruntime  # noqa: F401
    except Exception:  # noqa: BLE001 - 없는 환경이 정상일 수 있다
        return False
    return target.is_file() and table.is_file()


def status(engine: Any = None) -> dict[str, Any]:
    """설정·가용성 요약 (UI 표시용)."""
    from . import capture

    model = model_path()
    setting = normalize_engine(engine)
    usable = available(model)
    resolved = ENGINE_PADDLE if setting == ENGINE_AUTO and usable else (
        ENGINE_WINDOWS if setting == ENGINE_AUTO else setting)
    return {
        "engine": setting,
        "engine_label": ENGINE_LABELS[setting],
        "choices": engine_labels(),
        "resolved": resolved,
        "paddle_available": usable,
        "windows_available": bool(capture.available()),
        "model": str(model),
        "model_mb": round(model.stat().st_size / 1048576, 1) if model.is_file() else 0.0,
    }


def resolve_engine(setting: Any) -> str:
    """설정값 → 이번에 실제로 쓸 엔진 (``paddle`` 또는 ``windows``)."""
    name = normalize_engine(setting)
    if name == ENGINE_WINDOWS:
        return ENGINE_WINDOWS
    return ENGINE_PADDLE if available() else ENGINE_WINDOWS


# ---------------------------------------------------------------- 사전
def load_dict(path: str | os.PathLike[str] | None = None) -> list[str]:
    """CTC 클래스 목록 — ``[blank, ...글자, ' ']``.

    PP-OCRv5 한국어 모델은 ``use_space_char: true`` 라 사전 글자 수 + 공백 1개 +
    blank 1개 = 출력 클래스 수가 된다.  사전 파일에 공백 줄이 없으므로 여기서 붙인다.
    """
    key = str(Path(path) if path else dict_path())
    if key in _DICTS:
        return _DICTS[key]
    text = Path(key).read_text(encoding="utf-8")
    chars = [line for line in text.split("\n") if line != ""]
    table = ["<blank>", *chars, " "]
    _DICTS[key] = table
    return table


# ---------------------------------------------------------------- 이미지
def _load_image(image: Any) -> Any:
    """경로 · bytes · PIL.Image · numpy 배열 → PIL.Image (RGB)."""
    try:
        from PIL import Image
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("Pillow 가 없어 이미지를 열 수 없습니다") from exc
    if isinstance(image, Image.Image):
        return image.convert("RGB")
    if isinstance(image, (bytes, bytearray, memoryview)):
        return Image.open(io.BytesIO(bytes(image))).convert("RGB")
    if isinstance(image, (str, os.PathLike)):
        with Image.open(os.fspath(image)) as handle:
            return handle.convert("RGB")
    # numpy 배열 (BGR/BGR 순서는 알 수 없으므로 RGB 로 본다)
    return Image.fromarray(image).convert("RGB")


def _crop(image: Any, rect: Sequence[int]) -> Any:
    x, y, w, h = (int(v) for v in list(rect)[:4])
    width, height = image.size
    x = max(0, min(x, width - 1))
    y = max(0, min(y, height - 1))
    w = max(1, min(w, width - x))
    h = max(1, min(h, height - y))
    return image.crop((x, y, x + w, y + h))


def _resize_width(width: int, height: int, *, max_width: int = MAX_WIDTH) -> int:
    """높이 48 로 줄일 때의 가로 — 최소 320, 8의 배수."""
    if width <= 0 or height <= 0:
        return MIN_WIDTH
    ratio = width / float(height)
    want = int(round(REC_HEIGHT * ratio))
    want = max(MIN_WIDTH if MIN_WIDTH <= max_width else WIDTH_STEP, min(want, max_width))
    return max(WIDTH_STEP, int((want + WIDTH_STEP - 1) // WIDTH_STEP * WIDTH_STEP))


def preprocess(crop: Any, *, max_width: int = MAX_WIDTH) -> Any:
    """PIL 크롭 → ``float32 (3, 48, W)`` — (x/255-0.5)/0.5, 오른쪽 0 패딩."""
    import numpy as np
    from PIL import Image

    image = crop.convert("RGB")
    width, height = image.size
    target = _resize_width(width, height, max_width=max_width)
    keep = min(target, max(WIDTH_STEP, int(round(REC_HEIGHT * (width / float(height))))))
    resized = image.resize((keep, REC_HEIGHT), Image.BILINEAR)
    array = np.asarray(resized, dtype=np.float32) / 255.0
    array = (array - 0.5) / 0.5
    padded = np.zeros((REC_HEIGHT, target, 3), dtype=np.float32)
    padded[:, :keep, :] = array
    return padded.transpose(2, 0, 1)


def batch_input(crops: Sequence[Any], *, max_width: int = MAX_WIDTH) -> Any:
    """여러 크롭 → ``(N, 3, 48, W)`` — 배치 안에서 가장 넓은 칸에 맞춘다."""
    import numpy as np

    if not crops:
        return np.zeros((0, 3, REC_HEIGHT, MIN_WIDTH), dtype=np.float32)
    parts = [preprocess(crop, max_width=max_width) for crop in crops]
    widest = max(part.shape[2] for part in parts)
    widest = max(WIDTH_STEP, int((widest + WIDTH_STEP - 1) // WIDTH_STEP * WIDTH_STEP))
    batch = np.zeros((len(parts), 3, REC_HEIGHT, widest), dtype=np.float32)
    for index, part in enumerate(parts):
        batch[index, :, :, : part.shape[2]] = part
    return batch


# ---------------------------------------------------------------- 세션 · 추론
def _session(model: str | os.PathLike[str] | None = None) -> Any:
    """ONNX 세션 — (모델, 사전) 당 하나씩 만들어 재사용한다 (로딩 0.1~0.3초)."""
    target = Path(model) if model else model_path()
    table = dict_path()
    key = (str(target), str(table))
    with _SESSION_LOCK:
        session = _SESSIONS.get(key)
        if session is not None:
            return session
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = max(1, min(4, os.cpu_count() or 1))
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        session = ort.InferenceSession(str(target), sess_options=options,
                                       providers=["CPUExecutionProvider"])
        load_dict(table)
        _SESSIONS[key] = session
        return session


def input_name(session: Any = None) -> str:
    session = session or _session()
    return session.get_inputs()[0].name


def decode(probs: Any, chars: Sequence[str], *, min_confidence: float = 0.0) -> tuple[str, float]:
    """CTC greedy 디코딩 → (텍스트, 평균 신뢰도).

    ``probs`` = 한 칸의 ``(T, C)`` 확률(또는 로짓).  blank(0) 는 버리고, 같은
    글자가 연속으로 나오면 한 글자로 합친다.  신뢰도는 살아남은 글자의 최대
    확률 평균 — 글자가 없으면 0.0.
    """
    import numpy as np

    array = np.asarray(probs, dtype=np.float32)
    if array.ndim == 3:
        array = array[0]
    if array.ndim != 2 or array.shape[0] == 0:
        return "", 0.0
    # 로짓이 들어오면 softmax 로 확률을 만든다 (ONNX 출력은 확률이다)
    if array.min() < 0.0 or float(array.sum(axis=1).mean()) > 1.5:
        shifted = array - array.max(axis=1, keepdims=True)
        exp = np.exp(shifted)
        array = exp / exp.sum(axis=1, keepdims=True)
    indexes = array.argmax(axis=1)
    scores = array.max(axis=1)
    out: list[str] = []
    kept: list[float] = []
    previous = -1
    for index, score in zip(indexes.tolist(), scores.tolist()):
        if index != previous and index != BLANK_INDEX and index < len(chars):
            out.append(chars[index])
            kept.append(float(score))
        previous = index
    text = "".join(out)
    if not out:
        return "", 0.0
    confidence = sum(kept) / float(len(kept))
    if text.strip() and confidence < float(min_confidence):
        return "", confidence
    return text, confidence


def recognize(image: Any, boxes: Sequence[Any], *, model: str | os.PathLike[str] | None = None,
              dictionary: str | os.PathLike[str] | None = None,
              batch_size: int = DEFAULT_BATCH, max_width: int = MAX_WIDTH,
              min_confidence: float = 0.0) -> dict[str, Any]:
    """이미지 한 장 + 칸 목록 → 칸별 ``(텍스트, 신뢰도)``.

    * ``image`` — 파일 경로 · bytes · PIL.Image · numpy 배열
    * ``boxes`` — ``(x, y, w, h)`` 목록 또는 ``{"id":..., "rect": (...) }`` 목록

    돌려주는 값::

        {"ok": bool, "engine": "paddle", "model": str, "elapsed": float,
         "slots": [{"id", "index", "rect", "text", "confidence"}], "message": str}

    오류는 예외 대신 ``ok=False`` 로 돌려준다 (호출부가 Windows OCR 로 넘어간다).
    """
    started = time.monotonic()
    target = Path(model) if model else model_path()
    table = Path(dictionary) if dictionary else dict_path()
    items = [_box_of(index, box) for index, box in enumerate(boxes or [])]
    base: dict[str, Any] = {"ok": False, "engine": ENGINE_PADDLE, "model": str(target),
                            "elapsed": 0.0, "slots": [], "message": ""}
    if not items:
        return {**base, "ok": True, "elapsed": round(time.monotonic() - started, 3),
                "message": "칸이 없습니다"}
    if not available(target, table):
        return {**base, "message": f"PaddleOCR 모델이 없습니다 · {target}"}
    try:
        picture = _load_image(image)
        crops = [_crop(picture, item["rect"]) for item in items]
        chars = load_dict(table)
        session = _session(target)
        name = input_name(session)
        slots: list[dict[str, Any]] = []
        step = max(1, int(batch_size or DEFAULT_BATCH))
        for start in range(0, len(crops), step):
            chunk = crops[start:start + step]
            feed = batch_input(chunk, max_width=max_width)
            outputs = session.run(None, {name: feed})[0]
            for offset, item in enumerate(items[start:start + step]):
                text, confidence = decode(outputs[offset], chars,
                                          min_confidence=min_confidence)
                slots.append({"id": item["id"], "index": item["index"], "rect": list(item["rect"]),
                              "text": text, "confidence": round(float(confidence), 4)})
        return {**base, "ok": True, "slots": slots,
                "elapsed": round(time.monotonic() - started, 3),
                "message": f"{sum(1 for slot in slots if slot['text'])}/{len(slots)}칸 인식"}
    except Exception as exc:  # noqa: BLE001 - 엔진 오류는 폴백 신호다
        return {**base, "elapsed": round(time.monotonic() - started, 3),
                "message": f"PaddleOCR 실행 실패 · {exc}"[:300]}


def _box_of(index: int, box: Any) -> dict[str, Any]:
    if isinstance(box, dict):
        rect = box.get("rect") or box.get("box") or (box.get("x", 0), box.get("y", 0),
                                                     box.get("w", 0), box.get("h", 0))
        return {"id": str(box.get("id") or index), "index": index,
                "rect": tuple(int(v) for v in list(rect)[:4])}
    return {"id": str(index), "index": index,
            "rect": tuple(int(v) for v in list(box)[:4])}


def recognize_path(path: str | os.PathLike[str], boxes: Sequence[Any], **kwargs: Any) -> dict[str, Any]:
    """파일 경로로 인식 (``recognize`` 와 같다 — 읽는 쪽 이름을 맞춘다)."""
    return recognize(path, boxes, **kwargs)


def warm(model: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """모델을 미리 올려 첫 분석 지연을 없앤다 (실패해도 조용히 넘어간다)."""
    started = time.monotonic()
    try:
        _session(model)
        return {"ok": True, "elapsed": round(time.monotonic() - started, 3)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": str(exc)[:200]}


def release() -> None:
    """세션 캐시를 비운다 (학습한 모델로 갈아끼울 때)."""
    with _SESSION_LOCK:
        _SESSIONS.clear()


def model_info(path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """모델 파일 크기 · 입력/출력 모양 (보고·진단용)."""
    target = Path(path) if path else model_path()
    info: dict[str, Any] = {"path": str(target), "exists": target.is_file(),
                            "size_mb": round(target.stat().st_size / 1048576, 2)
                            if target.is_file() else 0.0}
    try:
        session = _session(target)
        info["input"] = {"name": session.get_inputs()[0].name,
                         "shape": list(session.get_inputs()[0].shape)}
        info["output"] = {"name": session.get_outputs()[0].name,
                          "shape": list(session.get_outputs()[0].shape)}
        info["classes"] = len(load_dict())
    except Exception as exc:  # noqa: BLE001
        info["error"] = str(exc)[:200]
    return info


def text_lines(result: dict[str, Any]) -> list[dict[str, Any]]:
    """``recognize`` 결과 → ``capture.ocr_image`` 와 같은 모양의 줄 목록.

    후처리(``party_lobby.rank_variants`` 등)가 기존 OCR 줄을 그대로 받도록
    ``{"text", "x", "y", "w", "h", "conf"}`` 로 바꾼다.
    """
    out: list[dict[str, Any]] = []
    for slot in (result or {}).get("slots") or []:
        text = str(slot.get("text") or "").strip()
        if not text:
            continue
        x, y, w, h = (int(v) for v in list(slot.get("rect") or (0, 0, 0, 0))[:4])
        out.append({"text": text, "x": x, "y": y, "w": w, "h": h,
                    "conf": float(slot.get("confidence") or 0.0)})
    return out


def as_variants(result: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """``recognize`` 결과 → ``{"paddle": [줄...]}`` (기존 변형 딕셔너리 모양)."""
    return {"paddle": text_lines(result)}


def pick(slots: Iterable[dict[str, Any]], slot_id: str) -> dict[str, Any] | None:
    """칸 id 로 결과 하나 찾기."""
    for slot in slots or []:
        if str(slot.get("id")) == str(slot_id):
            return slot
    return None

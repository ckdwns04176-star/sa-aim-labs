"""10인 매치 팝업 자동 탐지 — 스샷에서 닉네임 띠를 **직접 찾아** 10칸을 만든다.

v2.2.9 까지는 10인 화면의 닉네임 칸을 ``app.ocr_rects`` 의 **고정 좌표**로만
계산했다.  그런데 2026-12-03 서든어택 업데이트 뒤 1280x720 스샷에서 팝업이
오른쪽으로 옮겨지고 카드 줄 간격이 좁아져(팝업 왼쪽 x 180 → 250) 고정 좌표가
상단 닉네임은 글자 위쪽으로, 하단 닉네임은 팝업 밖 무기 HUD 를 잘라 읽었다.

이 모듈은 검출(det) 모델을 새로 올리지 않고, 이미 있는 numpy 만으로 **빠르게**
(1280x720 기준 50~90ms) 다음을 찾는다.

1. 흰색에 가까운(채도 낮은) 글자 픽셀의 **가로 띠** — 닉네임은 검은 카드 위
   흰 글씨라서, 화면의 다른 밝은 요소(카드 테두리·엠블럼)와 달리 "얇고 밝은
   가로 띠"로 잡힌다.
2. 그 띠 안의 **가로 덩어리 5개** — 닉네임 5칸.  글자 사이 작은 틈은 합치고,
   칸 간격(피치)이 일정한지 최소자승으로 맞춰 본다.  닉네임을 가린 스샷처럼
   한 칸이 비어도(4덩어리) 빈 칸 자리에 흔적이 있으면 5칸 격자로 복원한다.
3. 띠 **위쪽의 카드 엠블럼**(채도 높은 색면) — 10인 팝업에만 있는 신호라서,
   앱 화면·다른 화면의 글자 줄을 팝업으로 잘못 잡는 것을 막는다.
4. Red 띠와 Blue 띠의 **간격·피치·시작점**이 서로 맞는지 확인해 짝을 고른다.

찾지 못하면(빈 이미지·앱 화면·닉네임이 전부 가려진 스샷) ``ok=False`` 를
돌려주고, 호출부가 ``ocr_rects.slot_boxes`` 고정 좌표로 넘어간다.

이 모듈은 Windows·PaddleOCR 없이도 돌아간다 (PIL + numpy).
"""
from __future__ import annotations

import os
import time
from typing import Any, Sequence

import numpy as np

from . import ocr_rects

SLOTS_PER_TEAM = 5

# --- 흰 글자 마스크 ------------------------------------------------------
WHITE_MIN_VALUE = 150       # 밝기(최대 채널) 하한
WHITE_MAX_CHROMA = 45       # 채도(최대-최소) 상한 — 유채색 엠블럼·테두리 제외

# --- 가로 띠 찾기 --------------------------------------------------------
BAND_ROW_MIN_FRAC = 0.004   # 띠 후보로 보려면 한 줄에 이만큼은 흰 픽셀이 있어야
BAND_MIN_HEIGHT_FRAC = 0.008
BAND_MAX_HEIGHT_FRAC = 0.06

# --- 5칸 덩어리 ----------------------------------------------------------
CLUSTER_GAPS_FRAC = (0.004, 0.008, 0.012)   # 글자·낱말 사이를 합치는 폭
CLUSTER_MIN_WIDTH_FRAC = 0.004
CLUSTER_COLUMN_FRAC = 0.12                  # 덩어리 열 문턱 = 띠 높이 × 이 값
CLUSTER_WIDEST_PITCH = 0.9                  # 한 덩어리가 피치의 90% 를 넘으면 한 칸이 아니다
CLUSTER_NARROWEST_FRAC = 0.012              # 가장 넓은 덩어리가 이보다 좁으면 글자가 아니다

# --- 5칸 격자 맞춤 -------------------------------------------------------
PITCH_MIN_FRAC = 0.04
PITCH_MAX_FRAC = 0.25
FIT_RMS_FRAC = 0.05         # 격자에서 벗어난 정도(피치 대비)
MISSING_SLOT_INK_FRAC = 0.3 # 빈 칸 자리 확인 폭(피치 대비, 좌우)

# --- 팀 짝짓기 -----------------------------------------------------------
PAIR_MIN_GAP_FRAC = 0.25    # Red·Blue 띠 사이 세로 간격(화면 높이 대비)
PAIR_MAX_GAP_FRAC = 0.7
PAIR_PITCH_TOLERANCE = 0.1  # 두 팀 피치 차이 허용
PAIR_X0_FRAC = 0.5          # 두 팀 시작점 차이 허용(피치 대비)

# --- 엠블럼(팝업 확인) ---------------------------------------------------
EMBLEM_MIN_VALUE = 90
EMBLEM_MIN_CHROMA = 80
EMBLEM_Y_TOP_FRAC = 0.26    # 이름 띠 위 이 구간에서
EMBLEM_Y_BOTTOM_FRAC = 0.03
EMBLEM_MIN_FRAC = 0.07      # 채도 높은 픽셀 비율(중앙값) — 이보다 낮으면 팝업이 아니다

# --- 칸 상자 -------------------------------------------------------------
BOX_WIDTH_PITCH = 0.91      # 칸 너비 = 피치 × 이 값 (카드 테두리를 살짝 비운다)
BOX_Y_TOP_INK = 0.5         # 글자 띠 위로 더 잡는 여백(띠 높이 대비)
BOX_HEIGHT_INK = 1.9        # 칸 높이(띠 높이 대비) — 카드 안쪽 이름 판 높이와 맞춘다

MAX_DETECT_SIDE = 1920      # 이보다 큰 스샷은 줄여서 본다(4K 비용 제한)


def _load(image: Any) -> Any:
    """경로·bytes·PIL·numpy → PIL.Image (RGB)."""
    from PIL import Image

    if isinstance(image, Image.Image):
        return image.convert("RGB")
    if isinstance(image, (bytes, bytearray, memoryview)):
        import io

        with Image.open(io.BytesIO(bytes(image))) as handle:
            return handle.convert("RGB")
    if isinstance(image, (str, os.PathLike)):
        with Image.open(os.fspath(image)) as handle:
            return handle.convert("RGB")
    return Image.fromarray(np.asarray(image)).convert("RGB")


def _runs(flags: Any) -> list[tuple[int, int]]:
    """True 구간 목록 — ``[(start, end), ...]`` (양끝 포함)."""
    padded = np.concatenate(([False], np.asarray(flags, dtype=bool), [False]))
    edges = np.flatnonzero(padded[1:] != padded[:-1])
    return [(int(start), int(end) - 1)
            for start, end in zip(edges[0::2], edges[1::2])]


def _merge(runs: Sequence[tuple[int, int]], gap: int) -> list[tuple[int, int]]:
    """사이 틈이 ``gap`` 이하인 구간을 합친다."""
    if not runs:
        return []
    out = [list(runs[0])]
    for start, end in runs[1:]:
        if start - out[-1][1] - 1 <= gap:
            out[-1][1] = end
        else:
            out.append([start, end])
    return [(int(a), int(b)) for a, b in out]


def _masks(picture: Any) -> tuple[Any, Any, Any, Any]:
    """(밝기 최대, 밝기 최소, 흰글자 마스크, 줄별 흰 픽셀 수)."""
    array = np.asarray(picture, dtype=np.uint8)
    high = array.max(2)
    low = array.min(2)
    chroma = high.astype(np.int16) - low.astype(np.int16)
    white = (high >= WHITE_MIN_VALUE) & (chroma <= WHITE_MAX_CHROMA)
    return high, low, white, white.sum(1).astype(np.int32)


def _bands(rows: Any, width: int, height: int) -> list[tuple[int, int]]:
    """흰 글자가 가로로 늘어선 얇은 띠 후보."""
    threshold = max(3, int(round(width * BAND_ROW_MIN_FRAC)))
    out: list[tuple[int, int]] = []
    for start, end in _runs(rows >= threshold):
        band_height = end - start + 1
        if band_height < max(4, height * BAND_MIN_HEIGHT_FRAC):
            continue
        if band_height > height * BAND_MAX_HEIGHT_FRAC:
            continue
        out.append((start, end))
    return out


def _fit_slots(centers: np.ndarray, width: int) -> tuple[float, float, list[int], float] | None:
    """덩어리 중심들 → 5칸 격자 ``(x0, pitch, 빈 칸, RMS)``.

    5덩어리면 그대로 맞추고, 4덩어리면 어느 칸이 비었는지 5가지 경우를 모두
    맞춰 가장 잘 맞는 것을 고른다(닉네임을 가린 스샷 대응).
    """
    count = len(centers)
    if count < 4 or count > SLOTS_PER_TEAM:
        return None
    patterns: list[list[int]] = [[]] if count == SLOTS_PER_TEAM else [[i] for i in range(SLOTS_PER_TEAM)]
    best: tuple[float, float, list[int], float] | None = None
    for missing in patterns:
        indexes = np.asarray([i for i in range(SLOTS_PER_TEAM) if i not in missing], dtype=np.float64)
        design = np.vstack([np.ones(count), indexes]).T
        (x0, pitch), *_ = np.linalg.lstsq(design, centers.astype(np.float64), rcond=None)
        if pitch <= 0 or not (width * PITCH_MIN_FRAC <= pitch <= width * PITCH_MAX_FRAC):
            continue
        residual = float(np.sqrt(np.mean((x0 + pitch * indexes - centers) ** 2)))
        if residual > pitch * FIT_RMS_FRAC:
            continue
        if best is None or residual < best[3]:
            best = (float(x0), float(pitch), missing, residual)
    return best


def _clusters(white: Any, band: tuple[int, int], width: int) -> dict[str, Any] | None:
    """닉네임 띠 하나 → 5칸 격자와 덩어리 정보."""
    top, bottom = band
    height = bottom - top + 1
    columns = white[top:bottom + 1, :].sum(0)
    threshold = max(1, int(round(height * CLUSTER_COLUMN_FRAC)))
    ink_columns = columns >= threshold
    best: dict[str, Any] | None = None
    for gap_frac in CLUSTER_GAPS_FRAC:
        gap = max(2, int(round(width * gap_frac)))
        runs = _merge(_runs(ink_columns), gap)
        runs = [run for run in runs
                if run[1] - run[0] + 1 >= max(3, width * CLUSTER_MIN_WIDTH_FRAC)]
        if not 4 <= len(runs) <= SLOTS_PER_TEAM:
            continue
        centers = np.array([(start + end) / 2.0 for start, end in runs], dtype=np.float64)
        fit = _fit_slots(centers, width)
        if fit is None:
            continue
        x0, pitch, missing, residual = fit
        widest = max(end - start + 1 for start, end in runs)
        if widest > pitch * CLUSTER_WIDEST_PITCH or widest < width * CLUSTER_NARROWEST_FRAC:
            continue
        slot_x = x0 + pitch * np.arange(SLOTS_PER_TEAM)
        if missing:
            slot = int(missing[0])
            left = max(0, int(slot_x[slot] - pitch * MISSING_SLOT_INK_FRAC))
            right = min(width, int(slot_x[slot] + pitch * MISSING_SLOT_INK_FRAC) + 1)
            if int(white[top:bottom + 1, left:right].sum()) < max(4, height * 2):
                # 빈 칸 자리에 아무 흔적도 없으면 5칸이 아니다 (다른 화면의 글자 줄)
                continue
        candidate = {"runs": runs, "pitch": pitch, "x0": x0, "missing": missing,
                     "residual": residual, "slot_x": slot_x,
                     "ink": int(white[top:bottom + 1, :].sum())}
        if not missing:
            return candidate
        if best is None or residual < best["residual"]:
            best = candidate
    return best


def _emblem_frac(high: Any, low: Any, band: tuple[int, int], slot_x: np.ndarray,
                 pitch: float, width: int, height: int) -> float:
    """이름 띠 위쪽 카드 엠블럼의 채도 높은 픽셀 비율(칸별 중앙값).

    앱 화면처럼 이름처럼 보이는 글자 줄만 있는 그림은 이 값이 0에 가까워
    팝업으로 잘못 잡히지 않는다.
    """
    top = max(0, int(round(band[0] - height * EMBLEM_Y_TOP_FRAC)))
    bottom = max(top + 1, int(round(band[0] - height * EMBLEM_Y_BOTTOM_FRAC)))
    chroma = high.astype(np.int16) - low.astype(np.int16)
    colored = (high > EMBLEM_MIN_VALUE) & (chroma > EMBLEM_MIN_CHROMA)
    half = max(2, int(round(pitch * 0.4)))
    fracs: list[float] = []
    for center in slot_x:
        left = max(0, int(center - half))
        right = min(width, int(center + half))
        part = colored[top:bottom, left:right]
        fracs.append(float(part.mean()) if part.size else 0.0)
    fracs.sort()
    return fracs[len(fracs) // 2]


def _team_pairs(found: list[tuple[tuple[int, int], dict[str, Any]]], width: int,
                height: int) -> list[tuple[float, tuple[int, int], dict[str, Any],
                                          tuple[int, int], dict[str, Any]]]:
    """Red 띠(위) + Blue 띠(아래) 짝 후보 — 간격·피치·시작점이 맞는 것만."""
    pairs = []
    for index in range(len(found)):
        for other in range(index + 1, len(found)):
            (band_a, ink_a), (band_b, ink_b) = found[index], found[other]
            if band_a[0] > band_b[0]:
                band_a, ink_a, band_b, ink_b = band_b, ink_b, band_a, ink_a
            gap = band_b[0] - band_a[1]
            if not (height * PAIR_MIN_GAP_FRAC <= gap <= height * PAIR_MAX_GAP_FRAC):
                continue
            pitch = (ink_a["pitch"] + ink_b["pitch"]) / 2.0
            if abs(ink_a["pitch"] - ink_b["pitch"]) > pitch * PAIR_PITCH_TOLERANCE:
                continue
            if abs(ink_a["x0"] - ink_b["x0"]) > pitch * PAIR_X0_FRAC:
                continue
            pairs.append((float(gap), band_a, ink_a, band_b, ink_b))
    return pairs


def detect_match10_boxes(image: Any, size: Sequence[int] | None = None) -> dict[str, Any]:
    """스샷에서 10인 팝업의 닉네임 10칸을 찾는다.

    ``image`` — 파일 경로·bytes·PIL.Image·numpy 배열.  ``size`` 는 호출부
    호환용이며 비워 두어도 된다 — 실제 크기는 이미지에서 읽는다.
    돌려주는 값::

        {"ok": bool, "boxes": [{"id", "team", "slot", "rect"}, ...],
         "bands": (red, blue), "pitches": (red, blue), "missing": (red, blue),
         "emblem": (red, blue), "size": (w, h), "scale": float,
         "elapsed": 초, "reason": ""}
    """
    started = time.monotonic()
    out: dict[str, Any] = {"ok": False, "boxes": [], "bands": None, "pitches": None,
                           "missing": None, "emblem": None, "size": None, "scale": 1.0,
                           "elapsed": 0.0, "reason": ""}
    try:
        picture = _load(image)
    except Exception as exc:  # noqa: BLE001 - 이미지 오류는 폴백 신호다
        out.update({"elapsed": round(time.monotonic() - started, 3),
                    "reason": f"이미지를 열 수 없습니다 · {exc}"[:200]})
        return out
    full_width, full_height = picture.size
    out["size"] = (full_width, full_height)
    scale = 1.0
    longest = max(full_width, full_height)
    if longest > MAX_DETECT_SIDE:
        from PIL import Image

        scale = longest / float(MAX_DETECT_SIDE)
        picture = picture.resize((max(1, int(round(full_width / scale))),
                                  max(1, int(round(full_height / scale)))),
                                 Image.BILINEAR)
    width, height = picture.size
    out["scale"] = scale
    high, low, white, rows = _masks(picture)

    found: list[tuple[tuple[int, int], dict[str, Any]]] = []
    for band in _bands(rows, width, height):
        ink = _clusters(white, band, width)
        if ink is None:
            continue
        emblem = _emblem_frac(high, low, band, ink["slot_x"], ink["pitch"], width, height)
        if emblem < EMBLEM_MIN_FRAC:
            continue
        ink["emblem"] = emblem
        found.append((band, ink))

    pairs = _team_pairs(found, width, height)
    if not pairs:
        out.update({"elapsed": round(time.monotonic() - started, 3),
                    "reason": "닉네임 띠 두 줄을 찾지 못했습니다" if not found
                              else "Red·Blue 띠 짝을 찾지 못했습니다"})
        return out
    _gap, red_band, red, blue_band, blue = max(
        pairs, key=lambda item: (not item[2]["missing"] and not item[4]["missing"],
                                 item[2]["ink"] + item[4]["ink"], item[0]))

    boxes: list[dict[str, Any]] = []
    for team, band, ink in (("red", red_band, red), ("blue", blue_band, blue)):
        pitch = ink["pitch"]
        box_width = max(8, int(round(pitch * BOX_WIDTH_PITCH)))
        ink_height = band[1] - band[0] + 1
        box_height = max(8, int(round(ink_height * BOX_HEIGHT_INK)))
        top = int(round(band[0] - ink_height * BOX_Y_TOP_INK))
        for slot in range(SLOTS_PER_TEAM):
            center = float(ink["slot_x"][slot])
            left = int(round(center - box_width / 2.0))
            rect = ocr_rects.inset_rect((left, top, box_width, box_height), (width, height))
            boxes.append({"id": f"{team}{slot}", "team": team, "slot": slot, "kind": "name",
                          "rect": rect})
    if scale != 1.0:
        boxes = [{**box, "rect": (int(round(box["rect"][0] * scale)),
                                  int(round(box["rect"][1] * scale)),
                                  max(1, int(round(box["rect"][2] * scale))),
                                  max(1, int(round(box["rect"][3] * scale))))}
                 for box in boxes]
        red_band = (int(red_band[0] * scale), int(red_band[1] * scale))
        blue_band = (int(blue_band[0] * scale), int(blue_band[1] * scale))
    out.update({
        "ok": True, "boxes": boxes, "bands": (red_band, blue_band),
        "pitches": (round(red["pitch"] * scale, 2), round(blue["pitch"] * scale, 2)),
        "missing": (list(red["missing"]), list(blue["missing"])),
        "emblem": (round(red["emblem"], 3), round(blue["emblem"], 3)),
        "elapsed": round(time.monotonic() - started, 3),
    })
    return out


def match10_inputs(image: Any, size: Sequence[int] | None = None) \
        -> tuple[Any, list[dict[str, Any]], dict[str, Any]]:
    """PaddleOCR 에 넘길 ``(이미지, 칸 목록, 탐지 정보)``.

    탐지에 성공하면 원본 이미지와 찾은 10칸을, 실패하면 원본 이미지와
    ``ocr_rects.slot_boxes(SCREEN_MATCH10, size)`` 고정 좌표를 돌려준다.
    """
    info = detect_match10_boxes(image, size)
    if info.get("ok"):
        return image, list(info.get("boxes") or []), info
    return image, ocr_rects.slot_boxes(ocr_rects.SCREEN_MATCH10, size), info

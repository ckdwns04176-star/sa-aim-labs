"""`F8` 스크린샷 폴더 감시 · 대기실/10인 자동 판별 (v2.1.3).

서든어택은 `F8` 을 누르면 스크린샷을 `내 문서\\SuddenAttack\\ScreenShot` 에 남긴다.
이 모듈은 그 폴더를 조용히 지켜보다가 **새 파일이 완성되면 한 번만** 읽어서
화면 종류를 판별하고 닉네임을 뽑는다.

화면 4종
--------
* ``lobby_party``        파티랭크 대기실 — 5칸, ``파티 이탈``·``게임시작``
* ``lobby_tournament``   토너먼트 대기실 — ``공식클랜``·``VS``·``토너먼트``
* ``lobby_clan``         클랜랭크 대기실 — ``파티 전투력``·``용병 초대``
* ``match10``            게임 시작 10인 — ``Red Team`` / ``Blue Team`` 두 줄

판별 원칙
--------
* 대기실 3종은 **비율**로만 자른다 — 5칸 슬롯은 가로 ``3%~97%``, 닉네임 밴드는
  세로 ``46%~54%``.  해상도(16:9·4:3·5:4)가 달라도 카드 배치 비율이 같다.
* 10인은 고정 슬롯을 쓰지 않는다.  화면 가운데를 넓게 한 번 읽고 OCR 이 준
  줄 좌표(`BoundingRect`)를 Y 로 묶어 **인원이 많은 두 줄**을 위/아래로 쓴다.
  해상도·팝업 크기가 달라도 그대로 동작한다.
* 파일은 **쓰기가 끝난 뒤 1회**만 처리한다(크기 안정 + 처리 목록 기록).
* 앱 창을 최상단으로 끌어올리지 않는다 — 게임의 독점 전체화면을 방해하지 않도록
  여기서는 Windows 창 제어를 전혀 하지 않는다.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from . import capture, ocr_popup, ocr_rects, paddle_ocr, party_lobby, paths

log = logging.getLogger("f8watch")

IMAGE_EXTS = capture.IMAGE_EXTS
POLL_SECONDS = 1.2
SETTLE_SECONDS = 0.5
MAX_FILES = 60
KEEP_PROCESSED = 240

# 대기실 5칸 — 카드가 화면 가로 3%~97% 를 5등분한다
LOBBY_X0, LOBBY_X1 = 0.030, 0.970
# v2.1.1 — 닉네임 줄(≈46.5~51.0%)과 클랜 줄(≈51.3~54.5%)을 **함께 자르고**
# 한 슬롯 안에서 위줄=닉네임·아랫줄=클랜으로 나뉜다.  v2.1.0 은 닉네임 읽기가
# 실패하면 아랫줄 클랜명(`마교`)을 `names[0]` 으로 채택했다(제보 #1).
LOBBY_BAND_Y0, LOBBY_BAND_Y1 = 0.462, 0.546
# 한 줄만 읽혔을 때 이 비율(화면 높이) 아래에 있으면 클랜 줄 → 닉네임으로 쓰지 않는다.
LOBBY_NAME_MAX_Y = 0.512
# 같은 슬롯에서 두 줄 중심이 이 비율(화면 높이) 이상 떨어져 있으면 다른 줄(닉네임/클랜).
CLAN_ROW_GAP = 0.024
LOBBY_SLOTS = 5

# 10인 로딩 화면 — 팝업 본문만 본다(왼쪽 채팅창·오른쪽 스카우터 (L) 오버레이 제외)
TEAM_X0, TEAM_X1 = 0.130, 0.870
TEAM_Y0, TEAM_Y1 = 0.060, 0.970
# 팀 라벨(`Red Team`)과 그 아래 닉네임 줄의 간격 — 실측 약 0.33×화면 높이
TEAM_LABEL_OFFSET = 0.33

# 대기실 판별 문구 (공백 제거·소문자로 비교)
CLAN_WORDS = ("파티전투력", "용병초대", "클랜랭크", "클랜랭크전")
TOURNAMENT_WORDS = ("공식클랜", "토너먼트", "대진표", "128강", "64강", "32강")
PARTY_WORDS = ("파티이탈", "게임시작", "랭크전")

# 카드 안에서 닉네임이 아닌 글자
# 한 글자(s·w·l)는 닉네임 안에 들어갈 수 있어 통째로 빼지 않고 아래 정규식으로만 거른다.
# v2.1.2 — 한 글자 UI 문구(승·패·킬·팀)와 버튼 문구 변형(초대하기·파티초대·준비하기·준비취소)을 추가.
NOISE_WORDS = ("초대", "일반초대", "용병초대", "초대하기", "파티초대",
               "파티이탈", "게임시작", "준비", "준비하기", "준비취소",
               "승", "패", "킬", "팀",
               "redteam", "blueteam", "team", "rank", "match", "무기밴", "스나")

# 화면 배치(지오메트리) 만으로 대기실/10인을 가르는 폴백 (v2.2.1)
#   Windows OCR 이 `Red Team`/`Blue Team` 을 못 읽어 classify() 가 None 이 되는 일이
#   있다(제보 — 2026-11-30 23:13 스크린샷).  그때는 **카드 줄이 몇 줄, 어느 높이에
#   있는지**로 가른다.  사용자 아이디어("바 색상말고, 위아래 높이차이로 하면되지
#   않을까?")를 그대로 구현한 것 — 글자를 하나도 읽지 않는다.
#     · 10인 = 카드 줄이 두 줄 (위 ≈ 20~32% / 아래 ≈ 74~86%) — 팝업 폭만큼만 차지
#     · 대기실 = 카드 줄이 한 줄 (≈ 15~38%) — 화면 가로를 거의 다 채운다
LAYOUT_WIDTH = 320         # 분석용 축소 폭 (px)
LAYOUT_VALUE = 90          # 밝기 하한(0~255) — 카드 아트·팀 색 띠는 밝다
LAYOUT_SAT = 120           # 채도 하한 — 회색 배경·모래 바닥을 걸러 낸다
LAYOUT_COVER = 0.15        # 한 줄 폭의 15% 이상이 카드여야 '카드 줄'
LAYOUT_MIN_BAND = 0.030    # 카드 줄 최소 높이(화면 높이의 3%)
LAYOUT_MAX_GAP = 0.020     # 이보다 가까운 띠는 한 줄로 합친다(카드 중간의 어두운 틈)
LAYOUT_CELL_COVER = 0.25   # 칸(카드) 판정 세로 평균
LAYOUT_CELL_MIN = 0.020    # 칸 최소 폭(화면 폭의 2%)

SCREEN_LABEL = {
    "lobby_party": "파티랭크 대기실",
    "lobby_tournament": "토너먼트 대기실",
    "lobby_clan": "클랜랭크 대기실",
    "match10": "10인 매치",
}


# ---------------------------------------------------------------- 폴더
def default_dir() -> Path:
    """`내 문서\\SuddenAttack\\ScreenShot` — Windows Known Folder 우선."""
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class GUID(ctypes.Structure):
                _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                            ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

            folder_id = GUID(0xFDD39AD0, 0x238F, 0x46AF,
                             (ctypes.c_ubyte * 8)(0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7))
            out = ctypes.c_wchar_p()
            shell32 = ctypes.WinDLL("shell32", use_last_error=True)
            ole32 = ctypes.WinDLL("ole32", use_last_error=True)
            get_path = shell32.SHGetKnownFolderPath
            get_path.argtypes = [ctypes.POINTER(GUID), wintypes.DWORD, ctypes.c_void_p,
                                 ctypes.POINTER(ctypes.c_wchar_p)]
            get_path.restype = ctypes.c_long
            free_mem = ole32.CoTaskMemFree
            free_mem.argtypes = [ctypes.c_void_p]
            free_mem.restype = None
            if get_path(ctypes.byref(folder_id), 0, None, ctypes.byref(out)) == 0:
                try:
                    return Path(out.value) / "SuddenAttack" / "ScreenShot"
                finally:
                    free_mem(out)
        except Exception:  # noqa: BLE001 - Known Folder 조회 실패 → 홈 경로
            log.debug("known folder lookup failed", exc_info=True)
    return Path.home() / "Documents" / "SuddenAttack" / "ScreenShot"


def resolve_dir(value: Any) -> Path:
    text = str(value or "").strip()
    if not text:
        return default_dir()
    try:
        return Path(os.path.expandvars(os.path.expanduser(text)))
    except (ValueError, OSError):
        return default_dir()


def is_image(path: Path) -> bool:
    return path.suffix.lower() in IMAGE_EXTS


# ---------------------------------------------------------------- 판별 (순수 함수)
def norm(text: Any) -> str:
    return re.sub(r"\s+", "", str(text or "")).lower()


def has_any(lines: Iterable[dict[str, Any]], words: Sequence[str]) -> bool:
    joined = " ".join(norm((line or {}).get("text")) for line in lines or [])
    packed = joined.replace(" ", "")
    return any(word in packed for word in words)


def classify(lines: Sequence[dict[str, Any]]) -> str | None:
    """OCR 줄들 → 화면 종류.  확신이 없으면 ``None`` (지어내지 않는다)."""
    if not lines:
        return None
    # v2.1.1 — `Red Team` **또는** `Blue Team` 하나만 읽혀도 10인 화면이다.
    # (v2.1.0 은 둘 다 읽혀야 하거나 닉네임 두 줄을 요구해 10인을 못 알아봤다)
    if any(team_label((line or {}).get("text")) for line in lines):
        return "match10"
    packed = " ".join(norm((line or {}).get("text")) for line in lines).replace(" ", "")
    if "redteam" in packed and "blueteam" in packed:
        return "match10"
    if has_any(lines, CLAN_WORDS):
        return "lobby_clan"
    if has_any(lines, TOURNAMENT_WORDS):
        return "lobby_tournament"
    if has_any(lines, PARTY_WORDS):
        return "lobby_party"
    return None


def team_label(text: Any) -> str:
    """OCR 한 줄 → ``"red"`` / ``"blue"`` / ``""`` (``Red Team`` · ``Blue Team`` 라벨).

    `Biue Tean` 처럼 한두 글자가 깨져도 잡되, `Ready` 같은 단어는 팀 라벨이 아니다
    (`team` 계열 철자가 있을 때만 인정).
    """
    letters = re.sub(r"[^a-z]", "", str(text or "").lower())
    if not 3 <= len(letters) <= 14:
        return ""
    has_team = any(part in letters for part in
                   ("team", "tean", "tearn", "teem", "taam", "tcam", "1eam"))
    blue = letters.startswith(("blue", "biue", "b1ue", "blve", "biue"))
    red = letters.startswith(("red", "ned", "rea", "rec", "rer", "jed"))
    if not has_team:
        if letters in ("red", "ned", "blue", "biue", "b1ue"):
            return "red" if letters[0] in "rn" else "blue"
        return ""
    if blue:
        return "blue"
    if red:
        return "red"
    if letters[:1] == "b":
        return "blue"
    if letters[:1] in ("r", "n"):
        return "red"
    return ""


# ---------------------------------------------------------------- 배치 폴백 (v2.2.1)
def _runs(values: Sequence[float], threshold: float) -> list[list[int]]:
    """값이 기준 이상인 구간 목록 — ``[[시작, 끝], ...]``."""
    runs: list[list[int]] = []
    start: int | None = None
    for index, value in enumerate(values):
        if value >= threshold and start is None:
            start = index
        elif value < threshold and start is not None:
            runs.append([start, index])
            start = None
    if start is not None:
        runs.append([start, len(values)])
    return runs


def _card_mask(picture: Any) -> Any:
    """밝고 색이 진 픽셀만 남긴다 — 카드 아트·팀 색 띠가 남고 배경은 빠진다."""
    from PIL import ImageChops

    _hue, sat, val = picture.convert("HSV").split()
    bright = val.point(lambda p: 255 if p >= LAYOUT_VALUE else 0)
    vivid = sat.point(lambda p: 255 if p >= LAYOUT_SAT else 0)
    return ImageChops.multiply(bright, vivid)


def card_bands(path: str | os.PathLike[str], size: tuple[int, int] | None = None
               ) -> list[dict[str, Any]]:
    """화면의 '카드 줄' 목록 — 높이(비율)·칸 수·가로 폭.  글자는 읽지 않는다.

    10인 화면은 카드 줄이 **두 줄**(위 ≈20~32%, 아래 ≈74~86%)이고 팝업 폭만큼만
    차지한다(가로 ≈0.5~0.7).  대기실은 카드 줄이 **한 줄**(≈15~38%)이며 화면
    가로를 거의 다 채운다(≈0.9).  해상도·창 크기가 달라도 비율은 같다.
    ``size`` 는 호출부 호환용 — 실제 크기는 파일에서 읽는다.
    """
    from PIL import Image

    picture = Image.open(path).convert("RGB")
    width, height = picture.size
    if width <= 0 or height <= 0:
        return []
    small_height = max(2, int(round(LAYOUT_WIDTH * height / width)))
    small = picture.resize((LAYOUT_WIDTH, small_height), Image.BOX)
    band_width, rows_px = small.size
    mask = _card_mask(small)
    cover = [value / 255.0 for value in mask.resize((1, rows_px), Image.BOX).tobytes()]
    merged: list[list[int]] = []
    for run in _runs(cover, LAYOUT_COVER):
        if merged and run[0] - merged[-1][1] <= LAYOUT_MAX_GAP * rows_px:
            merged[-1][1] = run[1]
        else:
            merged.append([run[0], run[1]])
    bands: list[dict[str, Any]] = []
    for top, bottom in merged:
        if bottom - top < LAYOUT_MIN_BAND * rows_px:
            continue
        strip = mask.crop((0, top, band_width, bottom))
        columns = [value / 255.0 for value in strip.resize((band_width, 1), Image.BOX).tobytes()]
        cells = [run for run in _runs(columns, LAYOUT_CELL_COVER)
                 if run[1] - run[0] >= LAYOUT_CELL_MIN * band_width]
        left = min((run[0] for run in cells), default=band_width)
        right = max((run[1] for run in cells), default=0)
        bands.append({
            "top": round(top / rows_px, 4), "bottom": round(bottom / rows_px, 4),
            "center": round((top + bottom) / 2.0 / rows_px, 4),
            "height": round((bottom - top) / rows_px, 4),
            "cells": len(cells),
            "span": round(max(0.0, right - left) / band_width, 4),
        })
    return bands


def layout_screen(path: str | os.PathLike[str], size: tuple[int, int] | None = None) -> str | None:
    """카드 줄 배치만으로 화면 종류 추정 — ``match10`` / ``lobby_party`` / ``None``.

    Windows OCR 이 `Red Team`/`Blue Team` 을 못 읽었을 때의 **결정적 폴백**이다.
    근거가 약하면(카드 줄이 하나도 없거나 애매하면) ``None`` — 지어내지 않는다.
    """
    try:
        bands = card_bands(path, size)
    except Exception:  # noqa: BLE001 - 파일·PIL 문제로 판별을 막지 않는다
        log.debug("f8 layout read failed · %s", path, exc_info=True)
        return None
    lower = [band for band in bands
             if 0.62 <= band["center"] <= 0.95 and band["cells"] >= 3
             and band["span"] >= 0.40 and band["height"] <= 0.24]
    if lower:
        return "match10"
    wide = [band for band in bands
            if band["cells"] >= 4 and band["span"] >= 0.75
            and 0.15 <= band["center"] <= 0.58 and band["height"] <= 0.35]
    if len(wide) == 1:
        return "lobby_party"
    return None


def lobby_slot_rects(size: tuple[int, int] | None) -> list[tuple[int, int, int, int]]:
    """대기실 5칸 닉네임+클랜 밴드 — 비율만 쓴다 (해상도 무관).

    v2.1.1 — 밴드를 ``46.2%~54.6%`` 로 잡아 **닉네임 바로 아래 클랜 줄까지** 함께
    가져온다.  닉네임과 클랜을 슬롯 안에서 Y 로 갈라(``lobby_rows``) 클랜명이
    닉네임으로 새는 것을 막는다.
    """
    width, height = (int(size[0]), int(size[1])) if size else (1920, 1080)
    if width <= 0 or height <= 0:
        width, height = 1920, 1080
    span = (LOBBY_X1 - LOBBY_X0) / LOBBY_SLOTS
    y = int(round(height * LOBBY_BAND_Y0))
    h = max(8, int(round(height * (LOBBY_BAND_Y1 - LOBBY_BAND_Y0))))
    rects: list[tuple[int, int, int, int]] = []
    for index in range(LOBBY_SLOTS):
        x0 = int(round(width * (LOBBY_X0 + span * index)))
        x1 = int(round(width * (LOBBY_X0 + span * (index + 1))))
        rects.append((x0, y, max(8, x1 - x0), h))
    return rects


def team_crop(size: tuple[int, int] | None) -> tuple[int, int, int, int]:
    """10인 화면 — 팝업 본문(가로 13%~87%)만 잘라 채팅창·스카우터 오버레이를 뺀다."""
    width, height = (int(size[0]), int(size[1])) if size else (1920, 1080)
    if width <= 0 or height <= 0:
        width, height = 1920, 1080
    x0 = int(round(width * TEAM_X0))
    x1 = int(round(width * TEAM_X1))
    y0 = int(round(height * TEAM_Y0))
    y1 = int(round(height * TEAM_Y1))
    return x0, y0, max(16, x1 - x0), max(16, y1 - y0)


def pad_rect(rect: Sequence[int], size: tuple[int, int] | None, *, pad_x: int = 4,
             pad_y: int = 3) -> tuple[int, int, int, int]:
    """크롭을 살짝 넓혀 글자 끝이 잘리지 않게 한다(화면 밖으로는 안 나감)."""
    x, y, w, h = (int(v) for v in list(rect)[:4])
    width, height = (int(size[0]), int(size[1])) if size else (x + w, y + h)
    nx = max(0, x - pad_x)
    ny = max(0, y - pad_y)
    nw = min(width - nx, w + (x - nx) + pad_x)
    nh = min(height - ny, h + (y - ny) + pad_y)
    return nx, ny, max(8, nw), max(8, nh)


def _band_scale(band_px: int) -> int:
    """글자 줄 높이(픽셀)에 맞는 확대 배율 — 작은 한글은 5배까지 키운다."""
    if band_px <= 40:
        return 5
    if band_px <= 80:
        return 4
    return 3


def is_noise(text: str, *, allow_rank: bool = False) -> bool:
    """카드 안 글자 중 닉네임이 아닌 것 (초대 버튼·팀 라벨·순위 배지).

    v2.1.2 — `NOISE_WORDS` 는 **정확히 일치**할 때만 잡음이다.  v2.1.1 은 부분
    문자열로 봐서 `스나이퍼킹`(`스나`) · `준비완료`(`준비`) · `teamkill`(`team`) ·
    `진짜초대장`(`초대`) 같은 진짜 닉네임을 버렸다.  대신 **한글·한자 한 글자
    닉네임(`솔`·`漢`)은 통과**시킨다(낱개 `s`/`w`/`l` UI 아이콘만 아래에서 계속 거른다).
v2.2.9 — 한자 1글자 닉네임이 잡음으로 버려지지 않게 `\u4e00-\u9fff` 도 허용한다.
    """
    raw = str(text or "").strip()
    clean = party_lobby.clean_ocr_text(raw)
    key = norm(raw)
    packed = key.replace(" ", "")
    # v2.1.2 — 잡음 목록은 **한 글자**(`승`·`패`·`킬`·`팀`)일 수 있으므로 한 글자
    # 닉네임 허용보다 먼저 본다.  (`clean` 도 같이 보아 클랜 태그·기호를 뗀 뒤의
    # 모양이 목록과 같은 경우도 거른다)
    if packed in NOISE_WORDS or clean.lower() in NOISE_WORDS:
        return True
    if len(clean) < 2:
        # 한 글자 한글(솔·김·별)·한자(漢·神)는 닉네임이다. 그 밖의 한 글자는 UI 아이콘·잡음.
        # v2.2.9 — 한자 1글자 닉네임이 통째로 버려지지 않게 \u4e00-\u9fff 도 통과시킨다.
        return re.search(r"[가-힣\u4e00-\u9fff]", clean) is None
    if re.fullmatch(r"[\d.]+", packed):
        return True
    # 낱개 `s`/`w`/`l` 은 UI 아이콘이지만, `ㅎㅎㅋㅋㄴㄴ` 같은 호환용 자모 닉네임은
    # 진짜 닉네임이다(v2.1.1) — 자모만으로 된 두 글자 이상은 통과시킨다.
    if re.fullmatch(r"[sSwWlL]{1,2}", packed):
        return True
    if not allow_rank and re.search(r"\d+위$", packed):
        return True
    return False


def _center_y(line: dict[str, Any]) -> float:
    try:
        return float(int((line or {}).get("y") or 0)) + float(int((line or {}).get("h") or 0)) / 2.0
    except (TypeError, ValueError):
        return 0.0


def _x_of(line: dict[str, Any]) -> int:
    try:
        return int((line or {}).get("x") or 0)
    except (TypeError, ValueError):
        return 0


def _inside_rect(lines: Sequence[dict[str, Any]], rect: Sequence[int]) -> list[dict[str, Any]]:
    x0, y0, w, h = (int(v) for v in list(rect)[:4])
    out: list[dict[str, Any]] = []
    for line in lines or []:
        x, y = _x_of(line), int((line or {}).get("y") or 0)
        if x0 <= x < x0 + w and y0 <= y < y0 + h:
            out.append(line)
    return out


def _cluster_lines_by_y(lines: Sequence[dict[str, Any]], gap: int) -> list[dict[str, Any]]:
    """같은 높이에 놀인 OCR 줄을 한 줄로 묶는다 (특수문자가 따로 읽혀도 한 이름)."""
    rows: list[dict[str, Any]] = []
    for line in sorted(lines or [], key=lambda row: (_center_y(row), _x_of(row))):
        center = _center_y(line)
        if rows and abs(center - rows[-1]["center"]) <= gap:
            rows[-1]["items"].append(line)
            rows[-1]["center"] = sum(_center_y(i) for i in rows[-1]["items"]) / len(rows[-1]["items"])
        else:
            rows.append({"center": center, "items": [line]})
    for row in rows:
        row["items"].sort(key=_x_of)
    return rows


def _row_texts(row: dict[str, Any] | None) -> list[str]:
    """한 줄의 후보 글자 — 왼쪽부터 이어 붙인 것 + 낱개 조각."""
    if not row:
        return []
    items = [item for item in row.get("items") or [] if str(item.get("text") or "").strip()]
    if not items:
        return []
    out = ["".join(str(item.get("text") or "") for item in items)]
    for item in items:
        text = str(item.get("text") or "").strip()
        if text and text not in out:
            out.append(text)
    return out


def _row_gap(height: int | None, band_px: int) -> int:
    if height:
        return max(6, int(round(float(height) * CLAN_ROW_GAP)))
    base = float(band_px) / max(1e-6, LOBBY_BAND_Y1 - LOBBY_BAND_Y0)
    return max(6, int(round(base * CLAN_ROW_GAP)))


def slot_name_texts(lines: Sequence[dict[str, Any]], rect: Sequence[int], *,
                    height: int | None = None) -> tuple[list[str], str]:
    """한 슬롯의 OCR 줄 → (닉네임 후보들, 클랜명).

    * 같은 슬롯에 줄이 둘이면 **윗줄이 닉네임, 아랫줄이 클랜**이다.
    * 한 줄만 읽혔는데 그 줄이 화면 높이 ``51.2%`` 아래에 있으면 **클랜 줄만 읽힌 것**
      이므로 닉네임을 비운다 — v2.1.0 이 `마교`를 닉네임으로 채택한 버그의 이중 안전장치.
    """
    x0, y0, w, h = (int(v) for v in list(rect)[:4])
    inside = [line for line in _inside_rect(lines, rect)
              if not is_noise(str((line or {}).get("text") or ""))]
    rows = _cluster_lines_by_y(inside, _row_gap(height, h))
    if height:
        name_limit = float(height) * LOBBY_NAME_MAX_Y
    else:
        rel = (LOBBY_NAME_MAX_Y - LOBBY_BAND_Y0) / max(1e-6, LOBBY_BAND_Y1 - LOBBY_BAND_Y0)
        name_limit = y0 + h * rel
    name_row = None
    clan_row = None
    if len(rows) >= 2:
        # 두 줄이면 **윗줄이 닉네임, 아랫줄이 클랜** — 절대 좌표가 아니라 순서로 가른다.
        name_row, clan_row = rows[0], rows[1]
    elif rows:
        # 한 줄만 읽혔을 때 아래쪽(클랜 줄)이면 닉네임으로 쓰지 않는다.
        if rows[0]["center"] <= name_limit:
            name_row = rows[0]
        else:
            clan_row = rows[0]
    clan_texts = _row_texts(clan_row)
    return _row_texts(name_row), (clan_texts[0] if clan_texts else "")


def lobby_slot_texts(variant_lines: dict[str, Sequence[dict[str, Any]]], rect: Sequence[int],
                     *, height: int | None = None) -> tuple[dict[str, list[str]], str]:
    """전처리별 OCR 줄 → 전처리별 닉네임 후보 + 클랜명.

    v2.1.2 — 한 줄을 통째로 이어 붙인 후보는 그 경로 가중치로, 낱개 조각(`뽀혜`,
    `♡♡`)은 `method + "#frag"` 키로 넣어 **가중치 0.5배**로만 투표하게 한다.
    (v2.1.1 은 조각도 같은 무게라 `뽀혜♡♡` 가 `뽀혜` 로 잘렸다)
    """
    out: dict[str, list[str]] = {}
    clan = ""
    for method, lines in (variant_lines or {}).items():
        texts, one_clan = slot_name_texts(lines, rect, height=height)
        key = str(method)
        out[key] = texts[:1]
        fragments = texts[1:]
        if fragments:
            out[key + party_lobby.FRAGMENT_SUFFIX] = fragments
        if not clan and one_clan:
            clan = one_clan
    return out, clan


def lobby_rows(lines: Sequence[dict[str, Any]],
               rects: Sequence[Sequence[int]], *,
               height: int | None = None,
               known: Iterable[str] = ()) -> list[dict[str, Any]]:
    """슬롯별 OCR 줄 → `[{slot, name, clan, raw, candidates}]` (닉네임은 윗줄만)."""
    rows: list[dict[str, Any]] = []
    variants = {"raw": list(lines or [])}
    for index, rect in enumerate(rects):
        texts, clan = lobby_slot_texts(variants, rect, height=height)
        name, ordered, _cleaned = party_lobby.pick_line_variants(texts, known)
        inside = _inside_rect(lines, rect)
        rows.append({
            "slot": index, "name": name, "clan": clan,
            "raw": " / ".join(str((line or {}).get("text") or "") for line in inside[:4]),
            "candidates": ordered,
        })
    return rows


def team_rows(lines: Sequence[dict[str, Any]], limit: int = LOBBY_SLOTS,
              *, size: tuple[int, int] | None = None,
              known: Iterable[str] = ()) -> dict[str, Any]:
    """10인 화면 OCR 줄 → 위·아래 팀 줄 (옛 호출 호환 — 전처리 한 경로만)."""
    return team_rows_from_variants({"raw": list(lines or [])}, size=size, limit=limit,
                                   known=known)


def team_rows_from_variants(variants: dict[str, Sequence[dict[str, Any]]], *,
                            size: tuple[int, int] | None = None,
                            limit: int = LOBBY_SLOTS,
                            known: Iterable[str] = ()) -> dict[str, Any]:
    """전처리별 OCR 줄 → 상단/하단 팀 줄.  1~2명만 읽혀도 버리지 않는다.

    * `Red Team` / `Blue Team` 라벨의 Y 로 줄을 찾는다 (라벨 아래 약 33% 높이).
    * 라벨이 없으면 글자가 많은 두 줄을 위/아래로 쓴다.
    * 한 자리에서 여러 전처리가 다르게 읽으면 **가중 투표**로 하나를 고른다.
    """
    height = int(size[1]) if size else 0
    items: list[dict[str, Any]] = []
    labels: dict[str, list[float]] = {"red": [], "blue": []}
    for method, method_lines in (variants or {}).items():
        for line in method_lines or []:
            text = str((line or {}).get("text") or "").strip()
            if not text:
                continue
            tag = team_label(text)
            if tag:
                labels[tag].append(_center_y(line))
                continue
            row = party_lobby._line_row(line)
            if not row or is_noise(row["text"]):
                continue
            items.append({**row, "variant": str(method), "center": _center_y(line)})
    if not height:
        height = max([int(row.get("y") or 0) + int(row.get("h") or 0) for row in items] + [1])
    groups = _cluster_lines_by_y(items, max(8, int(round(height * 0.012))))

    def pick_near(anchor: float) -> dict[str, Any] | None:
        target = anchor + height * TEAM_LABEL_OFFSET
        best: tuple[float, dict[str, Any]] | None = None
        for group in groups:
            dist = abs(float(group["center"]) - target)
            if dist > height * 0.12:
                continue
            if best is None or dist < best[0]:
                best = (dist, group)
        return best[1] if best else None

    top = pick_near(min(labels["red"])) if labels["red"] else None
    bottom = pick_near(min(labels["blue"])) if labels["blue"] else None
    rest = [group for group in groups if group is not top and group is not bottom]
    if top is None and bottom is None:
        rest.sort(key=lambda group: len(group["items"]), reverse=True)
        picked = sorted(rest[:2], key=lambda group: float(group["center"]))
        top = picked[0] if picked else None
        bottom = picked[1] if len(picked) > 1 else None
    elif top is None:
        above = [group for group in rest
                 if float(group["center"]) < float(bottom["center"]) - height * 0.05]
        top = max(above, key=lambda group: len(group["items"])) if above else None
    elif bottom is None:
        below = [group for group in rest
                 if float(group["center"]) > float(top["center"]) + height * 0.05]
        bottom = max(below, key=lambda group: len(group["items"])) if below else None
    if top is not None and bottom is not None and float(top["center"]) > float(bottom["center"]):
        top, bottom = bottom, top

    def group_rows(group: dict[str, Any] | None) -> list[dict[str, Any]]:
        if not group:
            return []
        positions: list[dict[str, Any]] = []
        for item in sorted(group.get("items") or [], key=_x_of):
            x = _x_of(item)
            width = max(1, int(item.get("w") or 0))
            placed = None
            for pos in positions:
                if abs(int(pos["x"]) - x) <= max(14, int(min(pos["w"], width) * 0.45)):
                    placed = pos
                    break
            if placed is None:
                placed = {"x": x, "w": width, "y": int(item.get("y") or 0),
                          "h": int(item.get("h") or 0), "texts": {}}
                positions.append(placed)
            else:
                placed["w"] = max(int(placed["w"]), width)
            placed["texts"].setdefault(str(item.get("variant") or "raw"), []).append(
                str(item.get("text") or ""))
        out: list[dict[str, Any]] = []
        for pos in positions:
            ranked, _cleaned = party_lobby.rank_variants(pos["texts"], known)
            if not ranked:
                continue
            out.append({"slot": len(out), "name": ranked[0][0], "raw": ranked[0][0],
                        "ocr_raw": party_lobby.original_ocr_text(pos["texts"]),
                        "x": int(pos["x"]), "y": int(pos["y"]),
                        "w": int(pos["w"]), "h": int(pos["h"]),
                        "candidates": [name for name, _score in ranked],
                        "variants": {key: list(value) for key, value in pos["texts"].items()}})
        return out[:limit]

    top_rows = group_rows(top)
    bottom_rows = group_rows(bottom)
    return {"top": top_rows, "bottom": bottom_rows,
            "count": len(top_rows) + len(bottom_rows),
            "clusters": groups,
            "labels": {key: list(value) for key, value in labels.items()}}


# ---------------------------------------------------------------- 분석
def _classify_wide(path: str, size: tuple[int, int] | None) -> tuple[str | None, list[dict[str, Any]]]:
    """상단 띠 + 중앙 띠를 2배·다중 전처리로 한 번에 읽어 화면 종류를 정한다.

    v2.1.1 — `Red Team`은 상단(≈5%), `Blue Team`은 중앙(≈59%)에 있다.  한쪽만
    읽혀도 10인으로 판별한다(제보 #2: 10인을 아예 못 읽었다).
    """
    width, height = (int(size[0]), int(size[1])) if size else (1920, 1080)
    jobs = [
        capture.crop_job((0, 0, width, max(24, int(height * 0.14))), scale=2,
                         variants=capture.VARIANTS, label="top"),
        capture.crop_job((0, int(height * 0.50), width, max(24, int(height * 0.18))),
                         scale=2, variants=capture.VARIANTS, label="mid"),
    ]
    got = capture.ocr_crops_batch(path, jobs, timeout=capture.PS_TIMEOUT + 15)
    lines: list[dict[str, Any]] = []
    for row in got:
        lines.extend(row.get("lines") or [])
    return classify(lines), lines


def _lobby_from_batch(path: str, size: tuple[int, int] | None,
                      rects: Sequence[Sequence[int]],
                      *, known: Iterable[str] = ()) -> list[dict[str, Any]]:
    """5칸을 **PowerShell 한 번**으로, 전처리 세 가지씩 읽고 슬롯마다 투표한다."""
    height = int(size[1]) if size else None
    scale = _band_scale(int(rects[0][3]) if rects else 60)
    jobs = [capture.crop_job(rect, scale=scale, variants=capture.VARIANTS, label=f"s{index}")
            for index, rect in enumerate(rects)]
    got = capture.ocr_crops_batch(path, jobs, timeout=capture.PS_TIMEOUT + 20)
    rows: list[dict[str, Any]] = []
    for index, job in enumerate(got):
        rect = rects[index] if index < len(rects) else job.get("crop") or (0, 0, 0, 0)
        variant_lines = job.get("variants") or {}
        texts, clan = lobby_slot_texts(variant_lines, rect, height=height)
        ranked, _cleaned = party_lobby.rank_variants(texts, known)
        rows.append({"slot": index, "name": ranked[0][0] if ranked else "", "clan": clan,
                     "ocr_raw": party_lobby.original_ocr_text(texts),
                     "raw": " / ".join(line.get("text") or "" for line in (job.get("lines") or [])[:4]),
                     "candidates": [name for name, _score in ranked], "ranked": ranked})
    return rows


def _lobby_one_by_one(path: str, size: tuple[int, int] | None,
                      rects: Sequence[Sequence[int]],
                      *, known: Iterable[str] = ()) -> list[dict[str, Any]]:
    """배치 OCR 이 실패했을 때의 옛 경로 — 슬롯마다 따로 읽는다(느리지만 안전)."""
    height = int(size[1]) if size else None
    rows: list[dict[str, Any]] = []
    for index, rect in enumerate(rects):
        shot = capture.ocr_image(path, crop=rect, scale=_band_scale(int(rect[3])), min_lines=2)
        texts, clan = lobby_slot_texts({"raw": shot.get("lines") or []}, rect, height=height)
        ranked, _cleaned = party_lobby.rank_variants(texts, known)
        rows.append({"slot": index, "name": ranked[0][0] if ranked else "", "clan": clan,
                     "ocr_raw": party_lobby.original_ocr_text(texts),
                     "raw": " / ".join(line.get("text") or "" for line in (shot.get("lines") or [])[:4]),
                     "candidates": [name for name, _score in ranked], "ranked": ranked})
    return rows


def _refine_team(path: str, rows: Sequence[dict[str, Any]], size: tuple[int, int] | None,
                 *, known: Iterable[str] = ()) -> list[dict[str, Any]]:
    """찾은 닉네임 박스를 5배로 다시 읽어 후보를 보탠다 (한 번의 PowerShell).

    처음 한 번의 넓은 읽기는 **위치**를 찾기 위한 것이고, 정확도는 이 재읽기가 만든다.
    """
    picked = [row for row in rows if int(row.get("w") or 0) > 0 and int(row.get("h") or 0) > 0]
    if not picked:
        return list(rows)
    width, height = (int(size[0]), int(size[1])) if size else (1920, 1080)
    pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for row in picked:
        x, y = int(row.get("x") or 0), int(row.get("y") or 0)
        w, h = int(row.get("w") or 0), int(row.get("h") or 0)
        pad_x = max(4, int(w * 0.08))
        pad_y = max(3, int(h * 0.45))
        rect = (max(0, x - pad_x), max(0, y - pad_y),
                min(width - 1, w + pad_x * 2), min(height - 1, h + pad_y * 2))
        pairs.append((row, capture.crop_job(rect, scale=5, variants=capture.VARIANTS,
                                            label=f"r{row.get('team', '')}{row.get('slot')}")))
    got = capture.ocr_crops_batch(path, [job for _row, job in pairs], timeout=capture.PS_TIMEOUT + 25)
    by_id = {str(item.get("id") or ""): item for item in got}
    out: list[dict[str, Any]] = []
    for row, job in pairs:
        item = by_id.get(str(job["id"])) or {}
        variants = dict(row.get("variants") or {})
        for method, lines in (item.get("variants") or {}).items():
            texts = [str((line or {}).get("text") or "") for line in lines]
            if texts:
                variants[f"refine_{method}"] = texts
        ranked, _cleaned = party_lobby.rank_variants(variants, known)
        out.append({**row, "name": ranked[0][0] if ranked else row.get("name") or "",
                    "candidates": [name for name, _score in ranked] or row.get("candidates") or [],
                    "ranked": ranked})
    return out


def _match10_rows(path: str, size: tuple[int, int] | None,
                  *, known: Iterable[str] = ()) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    """10인 화면 → (상단 후보들, 하단 후보들, 비고)."""
    crop = team_crop(size)
    jobs = [capture.crop_job(crop, scale=3, variants=("contrast", "mask"), label="team")]
    got = capture.ocr_crops_batch(path, jobs, timeout=capture.PS_TIMEOUT + 20)
    variants = (got[0].get("variants") if got else {}) or {}
    note = ""
    if not any(variants.values()):
        shot = capture.ocr_image(path, crop=crop, scale=3, min_lines=2,
                                 timeout=capture.PS_TIMEOUT + 10)
        variants = {"raw": shot.get("lines") or []}
        note = str(shot.get("message") or "")
    split = team_rows_from_variants(variants, size=size, known=known)
    top = [dict(row, team="top") for row in split["top"]]
    bottom = [dict(row, team="bottom") for row in split["bottom"]]
    if top or bottom:
        refined = _refine_team(path, top + bottom, size, known=known)
        if refined:
            top = [row for row in refined if row.get("team") == "top"]
            bottom = [row for row in refined if row.get("team") == "bottom"]
    return top, bottom, note


# ---------------------------------------------------------------- PaddleOCR 경로 (v2.2.0 C-1)
def paddle_lobby_rows(path: str | os.PathLike[str], size: tuple[int, int] | None,
                      *, known: Iterable[str] = ()) -> list[dict[str, Any]]:
    """대기실 5칸을 **고정 좌표(PaddleOCR rec)** 로 읽는다 — 이름 5 + 클랜 5.

    기존 ``_lobby_from_batch`` 와 같은 모양의 행을 돌려준다(투표·보정·NEXON 확인은
    호출부가 그대로 재사용).  엔진이 실패하면 예외를 올려 Windows OCR 로 넘긴다.
    """
    boxes = ocr_rects.slot_boxes(ocr_rects.SCREEN_LOBBY, size)
    result = paddle_ocr.recognize(path, boxes)
    if not result.get("ok"):
        raise RuntimeError(result.get("message") or "PaddleOCR 결과 없음")
    found = {str(slot.get("id")): slot for slot in (result.get("slots") or [])}
    rows: list[dict[str, Any]] = []
    for index in range(LOBBY_SLOTS):
        name_slot = found.get(f"name{index}") or {}
        clan_slot = found.get(f"clan{index}") or {}
        name = party_lobby.clean_ocr_text(str(name_slot.get("text") or ""))
        clan = party_lobby.clean_ocr_text(str(clan_slot.get("text") or ""))
        if is_noise(name):
            name = ""
        if is_noise(clan):
            clan = ""
        variants = {"paddle": [name]} if name else {}
        ranked, _cleaned = party_lobby.rank_variants(variants, known)
        rows.append({"slot": index, "name": ranked[0][0] if ranked else "", "clan": clan,
                     "ocr_raw": name, "raw": name[:40] or clan[:40],
                     "confidence": float(name_slot.get("confidence") or 0.0),
                     "candidates": [candidate for candidate, _score in ranked],
                     "ranked": ranked})
    return rows


def match10_boxes(path: str | os.PathLike[str],
                  size: tuple[int, int] | None) -> tuple[Any, list[dict[str, Any]], dict[str, Any]]:
    """10인 팝업 칸 — 스샷에서 팝업을 **먼저 찾고**, 못 찾으면 고정 좌표.

    돌려주는 값은 ``(PaddleOCR 에 넘길 이미지, 칸 목록, 탐지 정보)``.  이미지를
    한 번만 열어 탐지와 인식에 함께 넘기므로 PNG 해독이 두 번 들지 않는다.
    탐지 정보의 ``ok`` 가 False 면 고정 좌표를 쓴 것이다.
    """
    picture: Any = path
    try:
        from PIL import Image

        with Image.open(os.fspath(path)) as handle:
            picture = handle.convert("RGB")
    except Exception as exc:  # noqa: BLE001 - 이미지를 못 열면 고정 좌표로
        log.debug("popup detect skipped · %s", exc)
        picture = path
    info = ocr_popup.detect_match10_boxes(picture, size)
    boxes = list(info.get("boxes") or []) if info.get("ok") else \
        ocr_rects.slot_boxes(ocr_rects.SCREEN_MATCH10, size)
    if info.get("ok"):
        log.debug("popup detected · bands=%s pitch=%s elapsed=%.3fs",
                  info.get("bands"), info.get("pitches"), info.get("elapsed") or 0.0)
    return picture, boxes, info


def paddle_match10_rows(path: str | os.PathLike[str], size: tuple[int, int] | None,
                        *, known: Iterable[str] = (),
                        boxes: Sequence[dict[str, Any]] | None = None
                        ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """10인 화면 10칸을 **팝업 자동 탐지**로 읽는다 → (상단=Red, 하단=Blue) 행.

    ``boxes`` 를 주면 그 칸을 그대로 쓴다(호출부가 이미 탐지한 경우).  주지 않으면
    스샷에서 팝업을 찾고, 못 찾았으면 ``ocr_rects`` 고정 좌표로 되돌아간다.
    """
    if boxes is None:
        path, boxes, _info = match10_boxes(path, size)
    result = paddle_ocr.recognize(path, boxes)
    if not result.get("ok"):
        raise RuntimeError(result.get("message") or "PaddleOCR 결과 없음")
    found = {str(slot.get("id")): slot for slot in (result.get("slots") or [])}
    top: list[dict[str, Any]] = []
    bottom: list[dict[str, Any]] = []
    for box in boxes:
        slot_id = str(box.get("id"))
        found_slot = found.get(slot_id) or {}
        raw = party_lobby.clean_ocr_text(str(found_slot.get("text") or ""))
        name = "" if is_noise(raw) else raw
        variants = {"paddle": [name]} if name else {}
        ranked, _cleaned = party_lobby.rank_variants(variants, known)
        team = "top" if box.get("team") == "red" else "bottom"
        row = {"slot": int(box.get("slot") or 0), "team": team,
               "x": int(box["rect"][0]), "y": int(box["rect"][1]),
               "w": int(box["rect"][2]), "h": int(box["rect"][3]),
               "name": ranked[0][0] if ranked else "", "ocr_raw": name,
               "raw": name[:40], "confidence": float(found_slot.get("confidence") or 0.0),
               "candidates": [candidate for candidate, _score in ranked], "ranked": ranked}
        (top if team == "top" else bottom).append(row)
    return top, bottom


def engine_of(setting: Any) -> str:
    """설정값 → 이번에 쓸 엔진.  ``None`` 은 옛 경로(Windows OCR) — 기존 호출부·테스트 호환.

    앱은 항상 설정값(기본 ``windows``)을 넘긴다.  ``windows`` 는 Windows OCR 만 쓰고,
    ``auto`` 는 PaddleOCR 이 준비됐을 때만 새 엔진을 골라 실패하면 Windows OCR 로 넘긴다.
    """
    if setting is None:
        return paddle_ocr.ENGINE_WINDOWS
    return paddle_ocr.resolve_engine(setting)


def _read_lobby(path: str, size: tuple[int, int] | None, *, known: Iterable[str] = (),
                engine: Any = None) -> tuple[list[dict[str, Any]], str, str]:
    """대기실 행 + 실제로 쓴 엔진 + 비고.  새 엔진 오류·빈 결과면 Windows OCR 로 넘어간다."""
    rects = [pad_rect(rect, size) for rect in lobby_slot_rects(size)]
    note = ""
    if engine_of(engine) == paddle_ocr.ENGINE_PADDLE and not ocr_rects.ratio_ok(size):
        # v2.2.4 — 16:10·울트라와이드·창모드는 고정 좌표가 밀린다 → Windows OCR
        note = "PaddleOCR 고정 좌표와 맞지 않는 화면 비율 · Windows OCR 사용"
    elif engine_of(engine) == paddle_ocr.ENGINE_PADDLE:
        try:
            rows = paddle_lobby_rows(path, size, known=known)
            if any(row.get("name") or row.get("clan") for row in rows):
                return rows, paddle_ocr.ENGINE_PADDLE, ""
            note = "PaddleOCR 결과 없음"
        except Exception as exc:  # noqa: BLE001 - 새 엔진 오류는 폴백 신호다
            log.debug("paddle lobby failed · %s", exc)
            note = f"PaddleOCR 실패 · {exc}"
    entries = _lobby_from_batch(path, size, rects, known=known)
    if not any(row.get("name") or row.get("clan") for row in entries):
        fallback = _lobby_one_by_one(path, size, rects, known=known)
        if any(row.get("name") for row in fallback):
            entries = fallback
    return entries, paddle_ocr.ENGINE_WINDOWS, note


def _read_match10(path: str, size: tuple[int, int] | None, *, known: Iterable[str] = (),
                  engine: Any = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str, str]:
    """10인 (상단, 하단) 행 + 엔진 + 비고 — 새 엔진이 비면 Windows OCR 로 되돌린다.

    v2.2.9 후속 — 고정 좌표보다 **팝업 자동 탐지**가 먼저다.  탐지가 되면 16:10·울트라
    와이드처럼 비율이 어긋난 화면도 PaddleOCR 로 읽는다(비율 제한은 폴백에만 적용).
    """
    note = ""
    use_paddle = engine_of(engine) == paddle_ocr.ENGINE_PADDLE
    if use_paddle:
        source, boxes, info = match10_boxes(path, size)
        detected = bool(info.get("ok"))
        if not detected and not ocr_rects.ratio_ok(size):
            # 탐지도 안 되고 고정 좌표를 믿을 수도 없는 비율 → Windows OCR
            note = "PaddleOCR 고정 좌표와 맞지 않는 화면 비율 · Windows OCR 사용"
        else:
            try:
                top, bottom = paddle_match10_rows(source, size, known=known, boxes=boxes)
                if any(row.get("name") for row in top + bottom):
                    return top, bottom, paddle_ocr.ENGINE_PADDLE, ""
                note = "PaddleOCR 결과 없음"
            except Exception as exc:  # noqa: BLE001 - 새 엔진 오류는 폴백 신호다
                log.debug("paddle match10 failed · %s", exc)
                note = f"PaddleOCR 실패 · {exc}"
    top, bottom, windows_note = _match10_rows(path, size, known=known)
    return top, bottom, paddle_ocr.ENGINE_WINDOWS, note or windows_note


def _ask_confirm(verify: Callable[[Sequence[str]], Iterable[str]] | None,
                 ranked_by_key: dict[Any, Sequence[tuple[str, float]]],
                 *, top_n: int = 3) -> set[str]:
    """후보들을 NEXON API 로 **한 번에** 확인한다 (실패는 빈 결과로 무시)."""
    if verify is None:
        return set()
    wanted: list[str] = []
    for ranked in ranked_by_key.values():
        for name, _score in list(ranked or [])[:top_n]:
            if name and name not in wanted:
                wanted.append(name)
    if len(wanted) <= 1:
        return set()
    try:
        got = verify(wanted)
    except Exception:  # noqa: BLE001 - API 문제로 OCR 결과를 잃지 않는다
        log.debug("f8 verify failed", exc_info=True)
        return set()
    return {str(name).strip() for name in (got or []) if str(name or "").strip()}


def _confirm_targets(rows: Sequence[dict[str, Any]], known: Iterable[str]) \
        -> tuple[dict[int, list[tuple[str, float]]], dict[int, str]]:
    """행 목록 → (NEXON 확인 요청, 행별 저장 이름 보정 후보) — v2.1.2 1-1.

    투표 1위가 저장된 이름과 OCR 한 글자 차이면(`메드` vs `데드`) 그 저장 이름을
    **확인 요청에만** 더한다.  투표 순위(`row["ranked"]`)는 그대로 두므로 최종
    채택은 NEXON 이 그 이름을 확인해 줄 때만 일어난다.

    v2.1.2 2-1 — 행의 **OCR 원문**(`row["ocr_raw"]`, 원본 `raw` 경로)도 확인 요청에
    넣는다.  원문이 NEXON 에 있으면 `choose_confirmed` 가 저장 이름 보정을 건너뛴다.
    """
    requested: dict[int, list[tuple[str, float]]] = {}
    extras: dict[int, str] = {}
    # 넘겨받은 `known` 이 제너레이터여도 첫 칸에서 다 써 버리지 않도록 한 번만 읽는다.
    known_names = [str(name) for name in known or () if str(name or "").strip()]
    for index, row in enumerate(rows):
        ranked = list(row.get("ranked") or [])
        suggestion = party_lobby.suggest_known(ranked[0][0], known_names) if ranked else ""
        if suggestion and any(party_lobby.nick_key(name) == party_lobby.nick_key(suggestion)
                              for name, _score in ranked):
            suggestion = ""
        extras[index] = suggestion
        wanted = ranked[:3]
        if suggestion:
            wanted = wanted + [(suggestion, float(ranked[0][1]))]
        original = party_lobby.clean_ocr_text(row.get("ocr_raw") or "")
        if original and not any(party_lobby.nick_key(name) == party_lobby.nick_key(original)
                                for name, _score in wanted):
            wanted = wanted + [(original, 0.0)]
        requested[index] = wanted
    return requested, extras


def analyze(path: str | os.PathLike[str], *, logged: bool = False,
            verify: Callable[[Sequence[str]], Iterable[str]] | None = None,
            known: Iterable[str] = (), engine: Any = None) -> dict[str, Any]:
    """스크린샷 한 장 → 화면 종류 + 닉네임.  OCR 실패는 실패로 돌려준다.

    ``verify`` = 닉네임 후보 목록을 받아 **실제 존재하는 것만** 돌려주는 함수
    (앱은 NEXON API, 테스트는 가짜 함수).  없으면 투표 결과만 쓴다.
    ``known`` = 저장된 닉네임(순위표 · 최근 파티원 · 프리셋 · 내 닉네임).  투표
    동률 처리에 쓰고, 투표 1위와 한 글자 차이인 이름은 NEXON 확인 후보에 더한다.
    ``engine`` = ``windows``(기본 설정) / ``auto``.  생략(None)하면 옛 Windows 경로를
    쓴다 — 앱은 항상 설정값을 넘긴다.  ``auto`` 는 PaddleOCR 우선, 실패하면 Windows.
    """
    started = time.monotonic()
    target = os.fspath(path)
    use_engine = engine_of(engine)
    if not capture.available() and use_engine != paddle_ocr.ENGINE_PADDLE:
        return {"ok": False, "screen": None, "names": [], "path": target,
                "message": "스크린샷 분석은 Windows 에서만 동작합니다"}
    if not capture.available() and not paddle_ocr.available():
        return {"ok": False, "screen": None, "names": [], "path": target,
                "engine": use_engine,
                "message": "글자 인식 엔진을 쓸 수 없습니다 · Windows OCR 없음 · PaddleOCR 모델 없음"}
    size = capture.image_size(target)
    head = capture.ocr_image(target, scale=1, min_lines=0, timeout=capture.PS_TIMEOUT)
    lines = list(head.get("lines") or [])
    head_hint = ""
    if not lines and not head.get("ok"):
        # v2.1.4 — PC방 보안 정책(PowerShell 차단)·한국어 언어팩 없음은
        #   "대기실·10인 화면을 알아보지 못했습니다" 대신 원인과 해결책을 알려 준다.
        hint = capture.failure_hint(str(head.get("message") or ""))
        if hint:
            log.warning("f8 analyze 환경 문제 · %s", head.get("message"))
            if use_engine != paddle_ocr.ENGINE_PADDLE:
                return {"ok": False, "screen": None, "label": "", "path": target,
                        "size": list(size) if size else None, "ocr_lines": 0,
                        "names": [], "rows": [], "message": hint, "engine": use_engine,
                        "reason": str(head.get("message") or "")[:200],
                        "elapsed": round(time.monotonic() - started, 2)}
            # v2.2.4 — Windows OCR 이 막힌 PC(PC방·언어팩 없음)에서도 PaddleOCR 모델이
            #   준비돼 있으면 화면 분류·이름 읽기를 **Paddle 경로로 계속**한다.
            #   예전에는 바로 실패를 돌려줘 모델이 멀쩡한데도 F8 분석 전체가 막혔다.
            #   (한국어 문구는 아래 실패 메시지에 그대로 실어 보낸다)
            head_hint = hint
    screen = classify(lines)
    by = "ocr" if screen else ""
    if screen is None:
        # 전체 읽기에서 확신이 없으면 상단·중앙 띠를 2배 다중 전처리로 다시 읽는다
        screen, wide = _classify_wide(target, size)
        lines = list(wide) + lines
        by = "ocr-wide" if screen else ""
    if screen is None:
        # v2.2.1 — 글자를 못 읽어도 **카드 줄의 높이(한 줄/두 줄)** 만으로 가른다.
        # 사용자 제보: 대기실 10인 화면을 '알아보지 못했습니다'로 놓쳤다.
        screen = layout_screen(target, size)
        by = "layout" if screen else ""
    out: dict[str, Any] = {
        "ok": False, "screen": screen, "label": SCREEN_LABEL.get(screen or "", ""),
        "path": target, "size": list(size) if size else None,
        "ocr_lines": len(lines), "names": [], "rows": [], "engine": "",
        "classify_by": by, "message": "", "elapsed": 0.0,
    }
    if screen is None:
        out["message"] = head_hint or "대기실·10인 화면을 알아보지 못했습니다"
        if head_hint:
            out["reason"] = "Windows OCR 실패 · PaddleOCR 로도 화면을 알아보지 못했습니다"
        out["elapsed"] = round(time.monotonic() - started, 2)
        return out

    if screen == "match10":
        top_rows, bottom_rows, used, note = _read_match10(target, size, known=known, engine=engine)
        out["engine"] = used
        rows = top_rows + bottom_rows
        requested, extras = _confirm_targets(rows, known)
        confirmed = _ask_confirm(verify, requested, top_n=4)
        for index, row in enumerate(rows):
            row["name"] = party_lobby.choose_confirmed(
                row.get("ranked") or [], confirmed, extra=extras.get(index, ""),
                original=row.get("ocr_raw") or "")
            row.pop("ranked", None)
        top = [row["name"] for row in top_rows if row.get("name")]
        bottom = [row["name"] for row in bottom_rows if row.get("name")]
        out.update({"names": top + bottom, "top": top, "bottom": bottom,
                    "rows": top_rows + bottom_rows,
                    "ok": bool(top or bottom),
                    "message": f"상단 {len(top)}명 · 하단 {len(bottom)}명 인식"
                               + (f" · {note}" if note and not (top or bottom) else "")})
    else:
        entries, used, note = _read_lobby(target, size, known=known, engine=engine)
        out["engine"] = used
        requested, extras = _confirm_targets(entries, known)
        confirmed = _ask_confirm(verify, requested, top_n=4)
        for index, row in enumerate(entries):
            row["name"] = party_lobby.choose_confirmed(
                row.get("ranked") or [], confirmed, extra=extras.get(index, ""),
                original=row.get("ocr_raw") or "")
            row.pop("ranked", None)
        names = [row["name"] for row in entries if row.get("name")]
        out.update({"names": names, "rows": entries, "ok": bool(names),
                    "message": f"{len(names)}/{LOBBY_SLOTS}명 인식"
                               + (f" · {note}" if note and not names else "")})
    out["label"] = SCREEN_LABEL.get(out["screen"] or "", "")
    out["elapsed"] = round(time.monotonic() - started, 2)
    if by == "layout":
        # 화면 종류를 글자가 아니라 카드 줄 배치로 정했다는 것을 화면·로그에 남긴다.
        out["message"] = (out.get("message") or "") + " · 배치로 판별"
    if logged:
        log.info("f8 analyze · %s · %s", out.get("screen"), out.get("message"))
    return out


# ---------------------------------------------------------------- 감시기
class ScreenshotWatcher:
    """폴더를 지켜보다 새 스크린샷이 완성되면 한 번만 분석한다."""

    def __init__(self, *, analyze: Callable[[str], dict[str, Any]],
                 on_result: Callable[[dict[str, Any]], None],
                 folder_provider: Callable[[], Path],
                 data_dir: Path | None = None):
        self._analyze = analyze
        self._on_result = on_result
        self._folder_provider = folder_provider
        self._dir = Path(data_dir) if data_dir else paths.data_dir()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        # v2.1.3 2-4 — _processed·_pending·_failed 는 여러 스레드가 같이 만진다.
        # 기록용 락과 '지금 한 번 훑는 중' 락을 _state 락과 따로 둔다.
        self._data_lock = threading.RLock()
        self._scan_lock = threading.Lock()
        self._pending: dict[str, tuple[int, float]] = {}
        self._processed: dict[str, list[int]] = {}
        # v2.1.3 2-3 — 마지막 분석이 실패한 파일.  '지금 확인'(rescan) 때만 다시 읽는다.
        self._failed: set[str] = set()
        self._state: dict[str, Any] = {
            "running": False, "folder": str(folder_provider()), "exists": False,
            "last": None, "busy": False, "analyzed": 0, "error": None,
            "checked_at": None, "started_at": None,
        }
        self._load_seen()

    # ---------------------------------------------------------- 처리 목록
    def _seen_file(self) -> Path:
        return self._dir / "f8_processed.json"

    def _load_seen(self) -> None:
        try:
            raw = json.loads(self._seen_file().read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for key, value in list(raw.items())[-KEEP_PROCESSED:]:
                    if isinstance(value, list) and len(value) >= 2:
                        self._processed[str(key)] = [int(value[0]), int(value[1])]
        except (OSError, ValueError, TypeError):
            self._processed = {}

    def _save_seen(self) -> None:
        try:
            with self._data_lock:
                items = list(self._processed.items())[-KEEP_PROCESSED:]
            self._dir.mkdir(parents=True, exist_ok=True)
            self._seen_file().write_text(json.dumps(dict(items), ensure_ascii=False),
                                         encoding="utf-8")
        except OSError:
            pass

    @staticmethod
    def _key(path: Path) -> str:
        return path.name

    def _stamp(self, path: Path) -> list[int]:
        try:
            stat = path.stat()
            return [int(stat.st_size), int(stat.st_mtime)]
        except OSError:
            return [0, 0]

    def mark_seen(self, path: Path) -> None:
        """이미 있는 파일은 '처리됨'으로 적어 두고 다시 읽지 않는다."""
        with self._data_lock:
            self._processed[self._key(path)] = self._stamp(path)
            self._failed.discard(self._key(path))

    # ---------------------------------------------------------- 공개 상태
    def state(self) -> dict[str, Any]:
        folder = self._folder_provider()
        with self._lock:
            state = dict(self._state)
            state["folder"] = str(folder)
            state["exists"] = folder.is_dir()
            with self._data_lock:
                state["processed"] = len(self._processed)
                state["pending"] = len(self._pending)
            return state

    def _mark_baseline(self, folder: Path) -> None:
        """감시를 시작할 때 이미 있던 스샷을 '처리됨'으로 적는다 (지난 스샷 수백 장 방지).

        v2.2.6 — 예전에는 `sorted(..., key=lambda p: p.stat().st_mtime)` 으로 정렬했다.
        그 정렬 도중 서든·백신이 오래된 스샷을 지우면 `stat()` 이 `OSError` 를 올리고
        **기준선 등록이 통째로 실패**해, 폴더의 지난 스샷이 전부 '새 파일'이 되어
        감시를 켜자마자 한꺼번에 분석됐다.  `_candidates()` 처럼 파일별로 `stat` 하고
        지워진 파일만 건너뛴다.
        """
        for path in self._candidates(folder):
            self.mark_seen(path)
        self._save_seen()

    def start(self) -> bool:
        if self._thread and self._thread.is_alive():
            if not self._stop.is_set():
                return True
            # v2.1.3 2-2 — 정지 중인 옛 스레드가 남아 있으면 끝나기를 기다린다.
            if self._thread is not threading.current_thread():
                self._thread.join(timeout=5)
        folder = self._folder_provider()
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        # 시작 시점에 이미 있던 파일은 건드리지 않는다 (지난 스크린샷 수백 장 방지)
        try:
            self._mark_baseline(folder)
        except OSError:
            log.debug("f8 baseline scan failed", exc_info=True)
        self._stop = threading.Event()
        # v2.1.3 2-2 — 스레드는 자기 Event 를 들고 돈다.  stop() 이 Event 를 set 해도
        # start() 가 새 Event 로 갈아치우면 옛 스레드가 그대로 살아 남았다.
        self._thread = threading.Thread(target=self._loop, args=(self._stop,),
                                        name="sa-f8-watch", daemon=True)
        self._thread.start()
        with self._lock:
            self._state.update({"running": True, "started_at": _now(), "error": None,
                                "folder": str(folder)})
        return True

    def stop(self) -> None:
        """감시를 멈추고, 부르는 쪽이 감시 스레드가 아니면 끝나기를 기다린다."""
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5)
            if thread.is_alive():
                log.warning("f8 watcher thread did not stop in 5s")
        with self._lock:
            self._state["running"] = False

    def is_running(self) -> bool:
        """감시 스레드가 지금 살아 있는가."""
        thread = self._thread
        return bool(thread is not None and thread.is_alive())

    def rescan(self) -> dict[str, Any]:
        """폴더를 한 번 훑어 새 파일을 바로 처리한다 (설정 화면 '지금 확인')."""
        return self._scan_once(force=True)

    def analyze_file(self, path: str | Path) -> dict[str, Any]:
        """파일 하나를 곧바로 분석한다 (사용자가 직접 고른 스크린샷)."""
        target = Path(path)
        result = self._analyze(os.fspath(target))
        self.mark_seen(target)
        self._save_seen()
        result = {**result, "at": _now()}
        with self._lock:
            self._state["last"] = result
            self._state["analyzed"] = int(self._state.get("analyzed") or 0) + 1
        return result

    # ---------------------------------------------------------- 내부
    def _loop(self, stop_event: threading.Event) -> None:
        while not stop_event.is_set():
            try:
                self._scan_once()
            except Exception:  # noqa: BLE001 - 감시는 절대 앱을 죽이지 않는다
                log.exception("f8 scan failed")
                with self._lock:
                    self._state["error"] = "스크린샷 폴더를 읽지 못했습니다"
            if stop_event.wait(POLL_SECONDS):
                return

    def _candidates(self, folder: Path) -> list[Path]:
        try:
            items = [p for p in folder.iterdir() if p.is_file() and is_image(p)]
        except OSError:
            return []
        # v2.2.4 — 목록을 만든 뒤 서든·백신이 오래된 스샷을 지우면 p.stat() 이
        #   OSError 를 올려 스캔 1회가 통째로 실패했다. 지워진 파일은 목록에서 뺀다.
        stamped: list[tuple[float, Path]] = []
        for path in items:
            try:
                stamped.append((path.stat().st_mtime, path))
            except OSError:
                continue
        stamped.sort(key=lambda pair: pair[0], reverse=True)
        return [path for _mtime, path in stamped[:MAX_FILES]]

    def _scan_once(self, force: bool = False) -> dict[str, Any]:
        # v2.1.3 2-4 — 감시 루프와 rescan 이 동시에 훑으면 같은 파일을 두 번 분석한다.
        # 이미 훑는 중이면 이번 호출은 건너뛴다(다음 주기에 다시 본다).
        if not self._scan_lock.acquire(blocking=False):
            return {"ok": True, "handled": 0, "busy": True, "message": "이미 확인 중입니다"}
        try:
            folder = self._folder_provider()
            now = time.time()
            handled = 0
            with self._lock:
                self._state["checked_at"] = _now()
                self._state["exists"] = folder.is_dir()
                self._state["error"] = None
            if not folder.is_dir():
                return {"ok": False, "handled": 0,
                        "message": (f"스크린샷 폴더가 없습니다 · {folder} · "
                                    "설정 → F8 탭에서 서든어택 스크린샷이 저장되는 폴더를 "
                                    "직접 골라 주세요 (PC방에 따라 바탕화면·다른 드라이브)")}
            for path in self._candidates(folder):
                key = self._key(path)
                stamp = self._stamp(path)
                # force(사용자가 '지금 확인')면 실패한 파일만 한 번 다시 읽는다.
                with self._data_lock:
                    already = self._processed.get(key) == stamp
                    retry = force and key in self._failed
                if already and not retry:
                    with self._data_lock:
                        self._pending.pop(key, None)
                    continue
                with self._data_lock:
                    pending = self._pending.get(key)
                    settled = bool(pending and pending[0] == stamp[0]
                                   and now - pending[1] >= SETTLE_SECONDS)
                if force or settled:
                    with self._data_lock:
                        self._pending.pop(key, None)
                    self._process(path, stamp)
                    handled += 1
                    continue
                with self._data_lock:
                    self._pending[key] = (stamp[0],
                                          pending[1] if pending and pending[0] == stamp[0] else now)
            return {"ok": True, "handled": handled, "folder": str(folder)}
        finally:
            self._scan_lock.release()

    def _process(self, path: Path, stamp: list[int]) -> None:
        with self._lock:
            self._state["busy"] = True
        try:
            try:
                result = self._analyze(os.fspath(path))
            except Exception:  # noqa: BLE001 - 분석 실패가 감시를 멈추지 않는다
                # v2.1.3 2-3 — 실패한 파일을 기록하지 않으면 1.2초마다 같은 파일을
                # 무한 재시도한다. 처리 목록에 적고 실패를 한 번만 알린다.
                log.exception("f8 analyze failed · %s", path.name)
                result = {"ok": False, "message": "분석 중 오류"}
                with self._data_lock:
                    self._failed.add(self._key(path))
            else:
                with self._data_lock:
                    self._failed.discard(self._key(path))
            result = {**result, "at": _now(), "file": path.name}
            with self._data_lock:
                self._processed[self._key(path)] = stamp
            self._save_seen()
            with self._lock:
                self._state["last"] = result
                self._state["analyzed"] = int(self._state.get("analyzed") or 0) + 1
            try:
                self._on_result(result)
            except Exception:  # noqa: BLE001 - 화면 반영 실패가 감시를 멈추지 않는다
                log.exception("f8 result handler failed")
        finally:
            with self._lock:
                self._state["busy"] = False


def _now() -> str:
    from datetime import datetime

    return datetime.now().astimezone().isoformat(timespec="seconds")

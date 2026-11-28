"""`F8` 스크린샷 폴더 감시 · 대기실/10인 자동 판별 (v2.1.0).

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

from . import capture, party_lobby, paths

log = logging.getLogger("f8watch")

IMAGE_EXTS = capture.IMAGE_EXTS
POLL_SECONDS = 1.2
SETTLE_SECONDS = 0.5
MAX_FILES = 60
KEEP_PROCESSED = 240

# 대기실 5칸 — 카드가 화면 가로 3%~97% 를 5등분한다
LOBBY_X0, LOBBY_X1 = 0.030, 0.970
LOBBY_BAND_Y0, LOBBY_BAND_Y1 = 0.455, 0.545
LOBBY_SLOTS = 5

# 대기실 판별 문구 (공백 제거·소문자로 비교)
CLAN_WORDS = ("파티전투력", "용병초대", "클랜랭크", "클랜랭크전")
TOURNAMENT_WORDS = ("공식클랜", "토너먼트", "대진표", "128강", "64강", "32강")
PARTY_WORDS = ("파티이탈", "게임시작", "랭크전")

# 카드 안에서 닉네임이 아닌 글자
# 한 글자(s·w·l)는 닉네임 안에 들어갈 수 있어 통째로 빼지 않고 아래 정규식으로만 거른다.
NOISE_WORDS = ("초대", "일반초대", "용병초대", "파티이탈", "게임시작", "준비",
               "redteam", "blueteam", "team", "rank", "match", "무기밴", "스나")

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
    packed = " ".join(norm((line or {}).get("text")) for line in lines).replace(" ", "")
    if "redteam" in packed and "blueteam" in packed:
        return "match10"
    if "redteam" in packed or "blueteam" in packed:
        # 한쪽 라벨만 읽혔어도 닉네임 두 줄이 있으면 10인 화면이다
        if len(team_rows(lines).get("clusters") or []) >= 2:
            return "match10"
    if has_any(lines, CLAN_WORDS):
        return "lobby_clan"
    if has_any(lines, TOURNAMENT_WORDS):
        return "lobby_tournament"
    if has_any(lines, PARTY_WORDS):
        return "lobby_party"
    return None


def lobby_slot_rects(size: tuple[int, int] | None) -> list[tuple[int, int, int, int]]:
    """대기실 5칸 닉네임 밴드 — 비율만 쓴다 (해상도 무관)."""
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
    """10인 화면 — 카드 두 줄이 모두 들어오는 가운데 영역."""
    width, height = (int(size[0]), int(size[1])) if size else (1920, 1080)
    x = int(round(width * 0.01))
    y = int(round(height * 0.06))
    return x, y, max(16, width - x * 2), max(16, height - y - int(round(height * 0.02)))


def is_noise(text: str, *, allow_rank: bool = False) -> bool:
    """카드 안 글자 중 닉네임이 아닌 것 (초대 버튼·팀 라벨·순위 배지)."""
    raw = str(text or "").strip()
    clean = party_lobby.clean_ocr_text(raw)
    if len(clean) < 2:
        return True
    key = norm(raw)
    packed = key.replace(" ", "")
    if any(word in packed for word in NOISE_WORDS):
        return True
    if re.fullmatch(r"[\d.]+", packed):
        return True
    if re.fullmatch(r"[sSwWlL\u3131-\u318E]+", packed):
        return True
    if not allow_rank and re.search(r"\d+위$", packed):
        return True
    return False


def lobby_rows(lines: Sequence[dict[str, Any]],
               rects: Sequence[Sequence[int]]) -> list[dict[str, Any]]:
    """슬롯별 OCR 줄 → `[{slot, name, clan, raw}]` (닉네임은 첫 줄)."""
    rows: list[dict[str, Any]] = []
    for index, rect in enumerate(rects):
        x0, y0, w, h = (int(v) for v in rect)
        inside = [line for line in lines
                  if x0 <= int((line or {}).get("x") or 0) < x0 + w
                  and y0 <= int((line or {}).get("y") or 0) < y0 + h]
        inside.sort(key=lambda row: (int(row.get("y") or 0), int(row.get("x") or 0)))
        names = [line for line in inside if not is_noise(str(line.get("text") or ""))]
        name = party_lobby.clean_ocr_text(names[0].get("text")) if names else ""
        clan = ""
        if name:
            for line in names[1:]:
                other = party_lobby.clean_ocr_text(line.get("text"))
                if other and other != name:
                    clan = other if not clan else clan
                    break
        rows.append({"slot": index, "name": name, "clan": clan,
                     "raw": " / ".join(str(line.get("text") or "") for line in inside[:4])})
    return rows


def team_rows(lines: Sequence[dict[str, Any]], limit: int = LOBBY_SLOTS) -> dict[str, Any]:
    """10인 화면 줄 → 인원이 많은 두 줄(위·아래)을 팀으로 쓴다."""
    clusters = party_lobby.cluster_rows(lines)
    groups: list[dict[str, Any]] = []
    for group in clusters:
        items = party_lobby._dedupe_x([item for item in group.get("items") or []
                                       if not is_noise(str(item.get("text") or ""))])
        if len(items) >= 3:
            groups.append({"center": group.get("center") or 0, "items": items})
    groups.sort(key=lambda group: len(group["items"]), reverse=True)
    picked = sorted(groups[:2], key=lambda group: float(group["center"]))
    top = picked[0]["items"][:limit] if picked else []
    bottom = picked[1]["items"][:limit] if len(picked) > 1 else []

    def _rows(items: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for index, item in enumerate(items):
            out.append({"slot": index, "name": party_lobby.clean_ocr_text(item.get("text")),
                        "raw": str(item.get("text") or ""),
                        "x": int(item.get("x") or 0), "y": int(item.get("y") or 0)})
        return out

    return {"top": _rows(top), "bottom": _rows(bottom),
            "count": len(top) + len(bottom), "clusters": groups}


# ---------------------------------------------------------------- 분석
def analyze(path: str | os.PathLike[str], *, logged: bool = False) -> dict[str, Any]:
    """스크린샷 한 장 → 화면 종류 + 닉네임.  OCR 실패는 실패로 돌려준다."""
    started = time.monotonic()
    target = os.fspath(path)
    if not capture.available():
        return {"ok": False, "screen": None, "names": [], "path": target,
                "message": "스크린샷 분석은 Windows 에서만 동작합니다"}
    size = capture.image_size(target)
    head = capture.ocr_image(target, scale=1, min_lines=0, timeout=capture.PS_TIMEOUT)
    lines = list(head.get("lines") or [])
    screen = classify(lines)
    if screen is None:
        # 전체 읽기에서 확신이 없으면 위쪽 띠(탭·라벨)를 2배로 다시 읽는다
        width, height = (size or (1920, 1080))
        strip = capture.ocr_image(target, crop=(0, 0, width, max(24, int(height * 0.12))),
                                 scale=2, min_lines=4)
        lines = list(strip.get("lines") or []) + lines
        screen = classify(lines)
    out: dict[str, Any] = {
        "ok": False, "screen": screen, "label": SCREEN_LABEL.get(screen or "", ""),
        "path": target, "size": list(size) if size else None,
        "ocr_lines": len(lines), "names": [], "rows": [],
        "message": "", "elapsed": 0.0,
    }
    if screen is None:
        out["message"] = "대기실·10인 화면을 알아보지 못했습니다"
        out["elapsed"] = round(time.monotonic() - started, 2)
        return out

    if screen == "match10":
        crop = team_crop(size)
        shot = capture.ocr_image(target, crop=crop, scale=2, min_lines=12)
        split = team_rows(shot.get("lines") or [])
        top = [row["name"] for row in split["top"] if row.get("name")]
        bottom = [row["name"] for row in split["bottom"] if row.get("name")]
        out.update({"names": top + bottom, "top": top, "bottom": bottom,
                    "rows": split["top"] + split["bottom"],
                    "ok": bool(top or bottom),
                    "message": f"상단 {len(top)}명 · 하단 {len(bottom)}명 인식"})
    else:
        rects = lobby_slot_rects(size)
        names: list[str] = []
        entries: list[dict[str, Any]] = []
        for index, rect in enumerate(rects):
            shot = capture.ocr_image(target, crop=rect, scale=2, min_lines=6)
            got = lobby_rows(shot.get("lines") or [], [rect])
            row = got[0] if got else {"slot": index, "name": "", "clan": "", "raw": ""}
            row["slot"] = index
            entries.append(row)
            if row.get("name"):
                names.append(row["name"])
        out.update({"names": names, "rows": entries, "ok": bool(names),
                    "message": f"{len(names)}/{LOBBY_SLOTS}명 인식"})
    if out["screen"] != "match10":
        out["label"] = SCREEN_LABEL.get(out["screen"] or "", "")
    out["elapsed"] = round(time.monotonic() - started, 2)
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
        self._pending: dict[str, tuple[int, float]] = {}
        self._processed: dict[str, list[int]] = {}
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
        self._processed[self._key(path)] = self._stamp(path)

    # ---------------------------------------------------------- 공개 상태
    def state(self) -> dict[str, Any]:
        folder = self._folder_provider()
        with self._lock:
            state = dict(self._state)
            state["folder"] = str(folder)
            state["exists"] = folder.is_dir()
            state["processed"] = len(self._processed)
            state["pending"] = len(self._pending)
            return state

    def start(self) -> bool:
        if self._thread and self._thread.is_alive():
            return True
        folder = self._folder_provider()
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        # 시작 시점에 이미 있던 파일은 건드리지 않는다 (지난 스크린샷 수백 장 방지)
        try:
            for path in sorted(folder.iterdir(), key=lambda p: p.stat().st_mtime)[-MAX_FILES:]:
                if path.is_file() and is_image(path):
                    self.mark_seen(path)
            self._save_seen()
        except OSError:
            log.debug("f8 baseline scan failed", exc_info=True)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="sa-f8-watch", daemon=True)
        self._thread.start()
        with self._lock:
            self._state.update({"running": True, "started_at": _now(), "error": None})
        return True

    def stop(self) -> None:
        self._stop.set()
        self._thread = None
        with self._lock:
            self._state["running"] = False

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
    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self._scan_once()
            except Exception:  # noqa: BLE001 - 감시는 절대 앱을 죽이지 않는다
                log.exception("f8 scan failed")
                with self._lock:
                    self._state["error"] = "스크린샷 폴더를 읽지 못했습니다"
            if self._stop.wait(POLL_SECONDS):
                return

    def _candidates(self, folder: Path) -> list[Path]:
        try:
            items = [p for p in folder.iterdir() if p.is_file() and is_image(p)]
        except OSError:
            return []
        items.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)
        return items[:MAX_FILES]

    def _scan_once(self, force: bool = False) -> dict[str, Any]:
        folder = self._folder_provider()
        now = time.time()
        handled = 0
        with self._lock:
            self._state["checked_at"] = _now()
            self._state["exists"] = folder.is_dir()
            self._state["error"] = None
        if not folder.is_dir():
            return {"ok": False, "message": "스크린샷 폴더가 없습니다", "handled": 0}
        for path in self._candidates(folder):
            key = self._key(path)
            stamp = self._stamp(path)
            if self._processed.get(key) == stamp:
                self._pending.pop(key, None)
                continue
            pending = self._pending.get(key)
            if force or (pending and pending[0] == stamp[0] and now - pending[1] >= SETTLE_SECONDS):
                self._pending.pop(key, None)
                self._process(path, stamp)
                handled += 1
                continue
            self._pending[key] = (stamp[0], pending[1] if pending and pending[0] == stamp[0] else now)
        return {"ok": True, "handled": handled, "folder": str(folder)}

    def _process(self, path: Path, stamp: list[int]) -> None:
        with self._lock:
            self._state["busy"] = True
        try:
            result = self._analyze(os.fspath(path))
            result = {**result, "at": _now(), "file": path.name}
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

"""The JavaScript ↔ Python bridge exposed to the UI as ``window.pywebview.api``.

Every public method returns plain JSON-serialisable data.  Errors are returned as
``{"ok": False, "message": ...}`` instead of raising, so the UI can show a toast
without losing the page.
"""
from __future__ import annotations

import base64
import datetime as _dt
import functools
import inspect
import json
import logging
import math
import os
import platform
import re
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, wait as futures_wait
from pathlib import Path
from typing import Any, Callable, Sequence

from . import (api_usage, audioeq, auth as auth_mod, banners as banners_mod, barracks as barracks_mod, cloudmerge,
               f8watch, insights, netopt, nexon, nvidia, ocr_feedback, paddle_ocr, party_lobby, paths,
               scouting, supabase_sync, tray, updates, v140, v150, winutil)
from .store import Store, now_iso, scrub_secrets as store_scrub, today_str

# v1.0.1 (#12) — 내 전적 자동 최신화 주기 = 1분 5초
MATCH_REFRESH_SECONDS = 65

log = logging.getLogger("api")


# ======================================================================
# v2.0.9 — 브리지 반환값 JSON 안전 변환
# ======================================================================
# pywebview 는 js_api 메서드의 반환값을 ``json.dumps(result)`` 로 직렬화한다.
# bytes·Path·set·datetime 같은 값이 **어느 한 메서드**에서라도 섞이면 그 호출이
# 통째로 실패하고 UI 에는 "Object of type ... is not JSON serializable" 이 뜬다
# (v2.0.8 에서 사플 EQ 상태의 bytes 로 한 번 터졌다).
# 그래서 개별 메서드를 고치는 대신 공개 메서드 전체에 이 변환기를 씌워
# 어떤 경로에서도 직렬화 오류가 날 수 없게 막는다.
_JSON_MAX_DEPTH = 24
_JSON_MAX_STR = 4000


def json_safe(value: Any, _depth: int = 0, _seen: set[int] | None = None) -> Any:
    """무엇이 오더라도 ``json.dumps`` 가능한 값으로 바꾼다."""
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if _depth > _JSON_MAX_DEPTH:
        return str(value)[:_JSON_MAX_STR]
    if isinstance(value, (bytes, bytearray, memoryview)):
        raw = bytes(value)
        try:
            return raw.decode("utf-8")
        except (UnicodeDecodeError, ValueError):
            return base64.b64encode(raw).decode("ascii")
    if isinstance(value, (Path, os.PathLike)):
        return os.fspath(value)
    if isinstance(value, (_dt.datetime, _dt.date, _dt.time)):
        try:
            return value.isoformat()
        except (ValueError, TypeError):
            return str(value)
    if isinstance(value, _dt.timedelta):
        return value.total_seconds()
    try:
        from decimal import Decimal

        if isinstance(value, Decimal):
            return float(value)
    except Exception:  # noqa: BLE001 - decimal 은 표준 라이브러리지만 방어
        pass
    if isinstance(value, BaseException):
        return str(value)

    _seen = _seen if _seen is not None else set()
    marker = id(value)
    if isinstance(value, (dict, list, tuple, set, frozenset)):
        if marker in _seen:            # 순환 참조 — 문자열로 끊는다
            return "[순환 참조]"
        _seen.add(marker)
        try:
            if isinstance(value, dict):
                out: dict[str, Any] = {}
                for key, item in value.items():
                    name = key if isinstance(key, str) else json_safe(key, _depth + 1, _seen)
                    out[str(name)] = json_safe(item, _depth + 1, _seen)
                return out
            return [json_safe(item, _depth + 1, _seen) for item in value]
        finally:
            _seen.discard(marker)

    # dataclass · Enum · to_dict() 를 가진 객체
    try:
        import dataclasses
        import enum

        if isinstance(value, enum.Enum):
            return json_safe(value.value, _depth + 1, _seen)
        if dataclasses.is_dataclass(value) and not isinstance(value, type):
            return json_safe(dataclasses.asdict(value), _depth + 1, _seen)
    except Exception:  # noqa: BLE001
        pass
    for getter in ("to_dict", "as_dict", "to_json"):
        fn = getattr(value, getter, None)
        if callable(fn):
            try:
                return json_safe(fn(), _depth + 1, _seen)
            except Exception:  # noqa: BLE001 - 변환 실패는 문자열로
                break
    try:
        return str(value)[:_JSON_MAX_STR]
    except Exception:  # noqa: BLE001 - __str__ 마저 터지는 객체
        return f"<{type(value).__name__}>"


def _bridge_json_safe(fn: Callable[..., Any]) -> Callable[..., Any]:
    """공개 브리지 메서드의 반환값을 JSON 안전하게 만든다 (서명은 그대로 유지)."""

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        return json_safe(fn(*args, **kwargs))

    # pywebview 는 ``inspect.getfullargspec`` 으로 JS 쪽 인자 이름을 만든다.
    # ``*args`` 래퍼의 빈 목록이 넘어가지 않도록 원본 서명을 붙여 둔다.
    try:
        wrapper.__signature__ = inspect.signature(fn)  # type: ignore[attr-defined]
    except (TypeError, ValueError):  # noqa: BLE001
        pass
    wrapper._bridge_safe = True  # type: ignore[attr-defined]
    return wrapper

# pywebview builds ``window.pywebview.api`` by walking *every public attribute*
# of the js_api object (``webview.util.inject_pywebview`` → ``get_functions``)
# and recursing into anything that is not callable.  A ``pywebview.Window``
# stored on the instance made that walk read ``window.x`` / ``window.width``
# properties, which block up to 15 s each on ``events.shown`` and marshal into
# the WinForms thread — that alone delayed ``pywebviewready`` past the UI's boot
# timer and left the app on its sample (preview) data.  The window reference now
# lives in this module-level slot: no public attribute is walked.
_WINDOW_REF: Any = None
_TRAY_REF: Any = None


def window_ref() -> Any:
    return _WINDOW_REF


def attach_tray(tray_icon: Any) -> None:
    """main.py 가 만든 트레이 아이콘을 API 가 쓸 수 있게 넘긴다."""
    global _TRAY_REF
    _TRAY_REF = tray_icon


def tray_ref() -> Any:
    return _TRAY_REF


_GUARD_REF: Any = None
_CLOSE_ALLOWED = False


# ======================================================================
# v2.1.0 — 매치 보드 (대기실 5인 · 10인 매치) 페이로드 만들기
# ======================================================================
# 화면(ui/index.html)은 players / teams / maps 만 그린다.  여기서는 병영수첩
# 캐시와 직전 판·대기실 OCR 에서 그 모양을 만든다.
MB_SLOTS = 5
MB_MIN_MAP_GAMES = 3
# v2.2.9 — 대기실 5인/선택 재조회에서 팀원 최근 경기로 맵 패널을 채울 때의 상한.
#   선수당 최근 50판까지 보고, 한 번의 집계에서 새로 읽는 상세는 인당 15판(5인 = 75판)
#   까지다.  화면은 보드를 먼저 띄우고 맵만 뒤에서 채우므로(=_f8_publish → _start_f8_maps)
#   기다리는 시간이 체감되지 않는다.  상세는 30일 디스크 캐시(`match_detail_cached`)에
#   남으므로, 다음 대기실 조회는 **저장된 판을 건너뛰고 그 다음 미조회 판부터** 이어서
#   채운다 (15 → 30 → 45 → 50판).
MB_MAP_LOOKBACK = 50        # 플레이어당 볼 최근 경기 수 (선수당 50판)
MB_MAP_PER_PLAYER = 15      # 한 번의 집계에서 플레이어당 새로 읽는 경기 상세 상한
MB_MAP_DETAIL_MAX = 75      # 5인 × 인당 15판 — 맵 이름을 새로 받는 경기 상세 수 (30일 캐시)
# 맵 패널 표시 기준 — `nexon.aggregate` 의 MAP_MIN(5판) 과 같은 값.  5판 이상인 맵이
#   하나도 없으면 빈 칸 대신 '자료 모으는 중 (m/50판)' 을 보여 준다 (v2.2.9).
MB_MAP_MIN = nexon.MAP_MIN
# v2.2.9 — 2.5초는 직접 API(호출 간격 0.13초)에서 목록 15콜 + 상세 12콜(약 3.5초)을
#   기다리지 못해 상세가 앞 선수에게 몰렸다.  예산은 호출 간격으로 계산하고(=_mb_map_budget)
#   이 값은 그 상한이다.  프록시(0.03초)에서는 예산 안에서 더 빨리 끝난다.
#   선수당 50판으로 늘리면 5인 한 번에 목록 15콜 + 상세 75콜 = 90콜이다.  직접 API 는
#   0.13초 간격만으로 11.7초이고 응답 지연까지 붙으므로(콜당 0.06초 가정) 17.5초가
#   필요하다.  그래서 상한을 18초로 올린다 — 90콜이 예산 때문에 뒤에서 잘려 '확인 0판'
#   선수가 생기는 일을 막고, 그래도 백그라운드 스레드라 화면을 막지 않는다.
MB_MAP_BUDGET = 18.0        # 맵 집계에 쓰는 최대 시간(초) — 백그라운드 데몬 스레드
MB_MAP_BUDGET_FLOOR = 2.5   # 하한 — 프록시(0.03초)에서 예산이 예전(2.5초)보다 줄지 않게
MB_MAP_CALL_INTERVAL = 0.13  # 직접 API 호출 간격 (프록시는 client.min_interval 를 따른다)
MB_MAP_CALL_LATENCY = 0.06   # 콜당 응답 지연 여유(초) — 예산 계산에만 쓴다
# 선택 재조회·탭 조회는 화면이 기다리는 요청이라 맵 집계 예산을 짧게 둔다.
#   모자란 판은 다음 조회가 30일 상세 캐시에서 이어서 채운다 (F8 대기실은 백그라운드).
MB_FOREGROUND_MAP_BUDGET = 8.0
# v2.2.1 — F8 10인 전적 조회 예산(초).  예전 5.0초는 닉네임 해석(최대 1.8초)을 빼면
# 50콜(10명 × basic·tier·솔로·파티·최근정보)에 2.5초도 못 줘서 절반이 '조회 시간 초과'로
# 비었다.  사용자 요청("1번은 전적 다 채우는게 좋을꺼같아")대로 10명이면 12초,
# 10명을 넘길 때는 14초까지 기다린다.
F8_SCOUT_BUDGET = 12.0
F8_SCOUT_BUDGET_MANY = 14.0
# v2.2.4 — _f8_verify 가 "없는 닉네임"을 기억하는 시간(초). 오인식 후보가 매
# 스크린샷마다 프록시 호출을 다시 내보내지 않게 한다.
F8_MISSING_TTL = 30 * 60
# 선택 재조회(체크한 칸만) 예산 — 최대 10칸이지만 보통 1~3칸이다.
MB_REQUERY_BUDGET = 10.0
_MB_MAP_SUFFIX = re.compile(
    r"\s*(\((심플|폭파|폭파미션|클래식|개인전|인질|할로윈|클리어)\)|-(심플|폭파|폭파미션|클래식|개인전|인질|할로윈|클리어))\s*$"
)


def _mb_detail_map(detail: dict[str, Any] | None) -> str:
    """경기 상세 → 맵 이름.  상세가 없거나 맵 이름이 없으면 빈 문자열(집계 제외)."""
    if not isinstance(detail, dict):
        return ""
    return str(detail.get("match_map") or "").strip()


def _mb_map_key(name: str) -> str:
    text = str(name or "").strip()
    return _MB_MAP_SUFFIX.sub("", text).strip()


def _mb_match_key(match: dict[str, Any]) -> tuple[str, str]:
    return str(match.get("date") or match.get("date_match") or ""), str(match.get("time") or "")


def _mb_recent(matches: Sequence[dict[str, Any]], limit: int = 5) -> list[str]:
    rows = [m for m in (matches or []) if isinstance(m, dict)]
    rows.sort(key=_mb_match_key, reverse=True)
    out: list[str] = []
    for m in rows[:limit]:
        out.append("W" if str(m.get("result") or m.get("match_result")) in ("승", "1") else "L")
    return out


def _mb_mode_stats(matches: Sequence[dict[str, Any]], party: bool, limit: int = 60) -> dict[str, Any]:
    rows = [m for m in (matches or [])
            if isinstance(m, dict) and (str(m.get("type") or "") == "파티") == party]
    rows.sort(key=_mb_match_key, reverse=True)
    rows = rows[:max(1, int(limit))]
    games = len(rows)
    if not games:
        return {"win": None, "kd": None, "games": 0}
    wins = sum(1 for m in rows if str(m.get("result") or m.get("match_result")) in ("승", "1"))
    kills = sum(int(float(m.get("k") or 0)) for m in rows)
    deaths = sum(int(float(m.get("d") or 0)) for m in rows)
    return {"win": round(wins / games * 100, 1),
            "kd": round(kills / (kills + deaths) * 100, 1) if (kills + deaths) else None,
            "games": games}


# v2.2.2 — 팀별 ACE 뱃지.  표본이 적은 선수가 한두 판 잘 친 것으로 ACE 가 되면
# 오히려 판단을 흐리므로, 솔로+파티 **합산 10판 이상**인 선수만 후보로 본다.
MB_ACE_MIN_GAMES = 10


def _mb_kd_combined(card: dict[str, Any] | None) -> tuple[float | None, int]:
    """선수 카드 → (솔로+파티 판수 가중 K/D, 합산 판수)."""
    total_games = 0
    weighted = 0.0
    for key in ("solo", "party"):
        part = (card or {}).get(key) or {}
        try:
            games = int(part.get("games") or 0)
        except (TypeError, ValueError):
            games = 0
        kd = part.get("kd")
        if games <= 0 or kd is None or kd == "":
            continue
        try:
            value = float(kd)
        except (TypeError, ValueError):
            continue
        weighted += value * games
        total_games += games
    if total_games <= 0:
        return None, 0
    return round(weighted / total_games, 1), total_games


def _mb_ace_card(players: Sequence[dict[str, Any]],
                 min_games: int = MB_ACE_MIN_GAMES) -> dict[str, Any] | None:
    """팀에서 K/D 가 가장 높은 선수 1명 (동률이면 판수가 많은 쪽, 그다음 이름순)."""
    best: dict[str, Any] | None = None
    best_key: tuple[float, int, str] | None = None
    for card in players or []:
        if not isinstance(card, dict) or card.get("error"):
            continue
        kd, games = _mb_kd_combined(card)
        if kd is None or games < max(1, int(min_games)):
            continue
        key = (kd, games, str(card.get("name") or ""))
        if best_key is None or key > best_key:
            best, best_key = card, key
    return best


def _mb_mark_ace(players: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
    """팀 선수 목록에 ``ace`` · ``kd_total`` 을 붙인다.  뽑힌 선수 카드를 돌려준다."""
    for card in players or []:
        if isinstance(card, dict):
            card.pop("ace", None)
            card.pop("kd_total", None)
    ace = _mb_ace_card(players)
    if ace is not None:
        kd, games = _mb_kd_combined(ace)
        ace["ace"] = True
        ace["kd_total"] = kd
        ace["ace_games"] = games
    return ace


def _mb_weapon(barracks: dict[str, Any], fallback: str = "") -> str:
    recent = (barracks or {}).get("recent") or {}
    sniper = float(recent.get("sniper") or 0)
    assault = float(recent.get("assault") or 0)
    if sniper or assault:
        return "sniper" if sniper >= assault else "rifle"
    return fallback


def _mb_player_from_barracks(name: str, barracks: dict[str, Any] | None, me: str = "") -> dict[str, Any]:
    """병영수첩 캐시 1명 → 매치 보드 선수 카드 (솔로/파티 분리 · 최근 5판)."""
    b = barracks or {}
    tier = b.get("tier") or {}
    matches = b.get("matches") or []
    solo_tier = tier.get("solo") or {}
    party_tier = tier.get("party") or {}
    solo = {"tier": str(solo_tier.get("name") or "언랭크"), "rp": int(solo_tier.get("rp") or 0),
            **_mb_mode_stats(matches, False)}
    party = {"tier": str(party_tier.get("name") or "언랭크"), "rp": int(party_tier.get("rp") or 0),
             **_mb_mode_stats(matches, True)}
    if int(party.get("rp") or 0) <= 0 and not party.get("games"):
        party["tier"] = "언랭크"
    return {
        "name": name, "clan": str((b.get("basic") or {}).get("clan") or ""),
        "me": bool(me) and name == me, "weapon": _mb_weapon(b),
        "solo": solo, "party": party, "recent": _mb_recent(matches),
        "games": int((b.get("stats") or {}).get("games") or 0),
        "source": "cache" if b else "none",
    }


def _mb_player_from_scout(row: dict[str, Any], me: str = "") -> dict[str, Any]:
    """스카우팅 행(v140.scout_player) → 매치 보드 선수 카드."""
    name = str(row.get("name") or "").strip()
    solo_stats = row.get("solo_stats") or {}
    party_stats = row.get("party_stats") or {}
    weapon = row.get("weapon") or {}
    return {
        "name": name, "clan": str(row.get("clan") or ""),
        "me": bool(me) and name == me,
        "weapon": weapon.get("key") if isinstance(weapon, dict) else str(weapon or ""),
        "solo": {"tier": str(solo_stats.get("tier") or row.get("solo_tier") or "언랭크"),
                 "rp": int(row.get("solo") or solo_stats.get("rp") or 0),
                 "win": solo_stats.get("win"), "kd": solo_stats.get("kd"),
                 "games": int(solo_stats.get("games") or 0)},
        "party": {"tier": str(party_stats.get("tier") or row.get("party_tier") or "언랭크"),
                  "rp": int(row.get("party") or party_stats.get("rp") or 0),
                  "win": party_stats.get("win"), "kd": party_stats.get("kd"),
                  "games": int(party_stats.get("games") or 0)},
        "recent": [str(x) for x in (row.get("recent5") or [])][:5],
        "games": int(row.get("games") or 0),
        "error": row.get("error"), "source": "live" if not row.get("error") else "error",
    }


def _mb_maps(barracks_list: Sequence[dict[str, Any]], *,
             min_games: int = MB_MAP_MIN) -> dict[str, Any]:
    """우리 팀 병영수첩의 맵 전적을 모아 강한/약한 맵 TOP 3.

    ``min_games`` — 맵을 보여 주기 위한 최소 판수.  기본값은 ``nexon.MAP_MIN``(5판)이며,
    5판 이상인 맵이 하나도 없으면 ``picks``/``bans`` 가 빈 목록으로 돌아온다 — 화면은
    그때 빈 칸 대신 '자료 모으는 중 (m/50판)' 을 그린다 (v2.2.9).  예전처럼 2·1판짜리
    맵을 TOP3 로 올리지 않는다.
    """
    agg: dict[str, dict[str, Any]] = {}
    for b in barracks_list:
        for m in ((b or {}).get("maps") or []):
            key = _mb_map_key(m.get("map"))
            games = int(m.get("games") or 0)
            if not key or games <= 0:
                continue
            slot = agg.setdefault(key, {"map": key, "games": 0, "wins": 0.0,
                                       "kd_sum": 0.0, "kd_games": 0})
            if key == slot["map"] and str(m.get("map") or "").strip() != key:
                slot["map"] = str(m.get("map")).strip()
            slot["games"] += games
            slot["wins"] += games * float(m.get("win") or 0) / 100
            if m.get("kd") is not None:
                slot["kd_sum"] += games * float(m.get("kd") or 0) / 100
                slot["kd_games"] += games
    rows = []
    for slot in agg.values():
        if slot["games"] < max(1, int(min_games or 1)):
            continue
        rows.append({"map": slot["map"], "games": slot["games"],
                     "win": round(slot["wins"] / slot["games"] * 100, 1),
                     "kd": round(slot["kd_sum"] / slot["kd_games"] * 100, 1) if slot["kd_games"] else None})
    rows.sort(key=lambda r: (-r["win"], -r["games"]))
    picks = rows[:3]
    bans = sorted(rows, key=lambda r: (r["win"], -r["games"]))[:3]
    return {"picks": picks, "bans": bans,
            "sample": sum(r["games"] for r in rows)}


def _mb_barracks_map_rows(entry: dict[str, Any] | None) -> list[dict[str, Any]]:
    """병영수첩 캐시 한 건의 `maps` → 집계용 행 (없으면 빈 목록).

    병영수첩 페이지는 맵별 누적 전적(최대 100판)을 준다.  이 값이 있으면 최근 경기
    상세를 읽지 않고 그대로 맵 패널에 쓴다 (v2.2.9).
    """
    rows: list[dict[str, Any]] = []
    for m in (entry or {}).get("maps") or []:
        if not isinstance(m, dict):
            continue
        name = str(m.get("map") or "").strip()
        try:
            games = int(m.get("games") or 0)
        except (TypeError, ValueError):
            games = 0
        if not name or games <= 0:
            continue
        try:
            win = float(m.get("win") or 0)
        except (TypeError, ValueError):
            win = 0.0
        rows.append({"map": name, "games": games, "win": round(win, 1), "kd": m.get("kd")})
    return rows


def _mb_loose_nick(text: Any) -> str:
    """비교용 닉네임 — 끝에 붙은 마침표·밑줄·공백까지 떼어 낸다 (v2.2.6).

    ``휴가중.`` 처럼 끝점이 든 닉네임을 OCR 이 ``휴가중`` 으로 읽으면 정확한 키도,
    ``nick_key`` 도 서로 달라진다.  그래서 마지막에 한 번 더 관대하게 비교한다.
    """
    return party_lobby.nick_key(text).strip(".·_-")


def _mb_barracks_index(cache: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """병영수첩 캐시 → 접은 이름(`nick_key`) 색인 (v2.2.6).

    대기실 OCR 이 읽은 이름과 저장된 병영수첩 이름은 대소문자·공백·마침표가
    조금씩 다르다(`휴가중.` / `휴가중` / `F1sh` / `fIsh`).  정확히 같은 키만
    찾으면 그 선수의 맵 전적이 통째로 사라지므로, 화면용 조회도 같은 색인을 쓴다.
    """
    index: dict[str, dict[str, Any]] = {}
    for key, entry in (cache or {}).items():
        if not isinstance(entry, dict):
            continue
        folded = party_lobby.nick_key(entry.get("nickname") or key)
        if folded:
            index.setdefault(folded, entry)
    return index


def _mb_cache_lookup(cache: dict[str, Any], name: str,
                     index: dict[str, dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """이름 하나로 병영수첩 캐시 찾기 — 정확한 키 → 접은 이름 순서."""
    entry = (cache or {}).get(name)
    if isinstance(entry, dict):
        return entry
    folded = party_lobby.nick_key(name)
    if not folded:
        return None
    found = (index or {}).get(folded)
    if found is not None:
        return found
    loose = _mb_loose_nick(name)
    for key, item in (cache or {}).items():
        if not isinstance(item, dict):
            continue
        if party_lobby.nick_key(item.get("nickname") or key) == folded:
            return item
        if loose and _mb_loose_nick(item.get("nickname") or key) == loose:
            return item
    return None



def attach_guard(guard: Any) -> None:
    """창 크기 감시자 — 드래그가 시작될 때 잠깐 멈추는 데 쓴다 (v1.3.0)."""
    global _GUARD_REF
    _GUARD_REF = guard


# v2.2.9 점검 — 가입 검증은 넥슨 닉네임 조회보다 **먼저** 한다 (auth._EMAIL 과 같은 규칙).
_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _signup_input_error(email: str, password: str) -> dict[str, Any] | None:
    """가입 입력 → 먼저 돌려줄 오류(없으면 None).  비싼 넥슨 조회 전에 부른다."""
    if not _EMAIL_PATTERN.match(str(email or "").strip()):
        return {"ok": False, "need_nick": False, "field": "email",
                "message": "이메일 주소를 확인해 주세요"}
    if len(str(password or "")) < 6:
        return {"ok": False, "need_nick": False, "field": "password",
                "message": "비밀번호는 6자 이상으로 정해 주세요"}
    return None


class Api:
    def __init__(self, store: Store | None = None):
        self.store = Store() if store is None else store
        # 회원 로그인·등급 — 테스트는 client_factory 로 가짜 Supabase 를 넣는다
        self.account = auth_mod.AccountService(self.store)
        self._drs_state_at = 0.0
        self._drs_state: dict[str, Any] | None = None
        self._perf_state_at = 0.0
        self._perf_state: dict[str, Any] | None = None
        self._busy: str | None = None
        self._last_progress = 0.0
        # v2.2.11 — 조회 중지(✕).  화면이 보낸 토큰 하나에 취소 이벤트 하나.
        #   넥슨 호출은 스레드마다 도므로, 지금 이 스레드가 어느 조회를 하는지는
        #   thread-local 에 둔다 (`_task_local`).  취소는 다른 스레드(UI 의
        #   `cancel_task` 호출)가 그 이벤트를 세워서 알린다.
        self._task_lock = threading.Lock()
        self._task_cancels: dict[str, Any] = {}
        # v2.2.11 — 화면이 조회 시작보다 먼저 ✕ 를 누른 경우(경쟁 상태).
        #   ``{token: monotonic_ts}`` 로 10초만 기억하고, 그 토큰의 조회가
        #   시작되면 곧바로 취소 상태로 출발한다.
        self._pending_cancels: dict[str, float] = {}
        self._task_local = threading.local()
        # v2.0.0 — 클라우드 자동 백업 · 회원 등급
        self._cloud_stop = __import__("threading").Event()
        self._cloud_thread: Any = None
        # v1.5.0 — 모니터 해상도·OS 배율 (main.py 가 창을 만들기 전에 채운다)
        self._display: dict[str, Any] = {"width": 0, "height": 0, "scale": 1.0, "auto_scale": 100}
        # v2.1.0 — 인게임 오버레이·단축키·결과 토스트를 걷어 내고 `F8` 스크린샷 감시로 대체.
        self._last_scan: list[dict[str, Any]] = []
        self._f8: f8watch.ScreenshotWatcher | None = None
        self._f8_board: dict[str, Any] | None = None
        self._f8_lock = __import__("threading").Lock()
        # v2.2.9 — 보드 토큰과 맵 패널 백그라운드 채우기(취소·스레드)
        self._f8_token = 0
        self._f8_map_cancel: Any = None
        self._f8_map_thread: Any = None
        self._f8_map_threads: list[Any] = []
        # v2.2.7 — 선택 재조회에서 '사용자가 고친 칸'의 크롭(익명 피드백용).  보드마다 새로 만든다.
        self._f8_crops: dict[str, dict[str, Any]] = {}
        # v2.2.4 — 없는 닉네임(오인식 후보) 30분 기억 — 매 스크린샷 재조회 방지
        self._f8_missing_cache: dict[str, float] = {}
        self._cache_cleanup: dict[str, Any] | None = None
        # v1.0.1 — 내 전적 65초 자동 최신화 상태
        self._match_refresh: dict[str, Any] = {"checked": False, "at": None, "newest": None,
                                               "updated": None, "error": None, "paused": None}
        self._match_interval = MATCH_REFRESH_SECONDS
        self._match_stop = __import__("threading").Event()
        self._match_thread: Any = None
        # v2.0.3 — 종료는 한 번만.  닫기 창에서 부른 정리와 main.py 의 finally 가
        # 겹쳐 두 번 백업하거나 UI 스레드를 붙잡지 않게 한다.
        self._shutdown_done = False
        self._shutdown_lock = __import__("threading").Lock()
        # v2.0.7 — 네트워크 최적화 · 사플 EQ 상태 캐시 (레지스트리 조회는 비싸다)
        self._net_state: dict[str, Any] | None = None
        self._net_state_at = 0.0
        self._audio_state: dict[str, Any] | None = None
        self._audio_state_at = 0.0
        # v2.0.8 — 창 안 자체 배너 (우측 160×600 · 하단 2칸 각 667×90)
        self.banners = banners_mod.BannerService(self.store)
        try:
            if self.banners.settings().get("banner_source") != "local":
                self.banners.refresh_async()
        except Exception:  # noqa: BLE001 - 배너 갱신 실패가 시작을 막지 않는다
            log.debug("banner refresh could not start", exc_info=True)
        self._cleanup_cache_once()

    def set_display(self, width: int = 0, height: int = 0, scale: float = 1.0) -> dict[str, Any]:
        """모니터 작업 영역·OS 배율을 받아 QHD 자동 보정값을 정한다 (#1)."""
        auto = v150.auto_ui_scale(width, height, scale)
        self._display = {"width": int(width or 0), "height": int(height or 0),
                         "scale": float(scale or 1.0), "auto_scale": auto}
        return dict(self._display)

    set_display._serializable = False  # type: ignore[attr-defined]

    def effective_ui_scale(self) -> int:
        """화면에 적용할 배율 — v2.0.7 부터 **100% 고정**.

        배율을 바꾸면 창 크기·카드 배치가 함께 흔들려서, 사용자 요청으로
        설정 UI 를 숨기고 항상 100% 로 둔다.  (예전 저장값이 남아 있어도 무시)
        """
        return v150.DEFAULT_UI_SCALE

    effective_ui_scale._serializable = False  # type: ignore[attr-defined]

    def start_update_check(self) -> None:
        """앱 시작 시 백그라운드로 새 버전을 조용히 확인한다 (실패해도 무시)."""
        try:
            updates.start_background(paths.APP_VERSION)
        except Exception:  # noqa: BLE001 - 확인 실패는 앱 시작을 막지 않는다
            log.debug("update check could not start", exc_info=True)

    start_update_check._serializable = False  # type: ignore[attr-defined]

    # ------------------------------------------------------------ helpers
    def attach(self, window) -> None:
        """Keep the native window out of the instance dict (see _WINDOW_REF)."""
        global _WINDOW_REF
        _WINDOW_REF = window

    # JS 에서 호출될 이유가 없다 — pywebview 노출 목록에서도 뺀다.
    attach._serializable = False  # type: ignore[attr-defined]

    def attach_guard(self, guard) -> None:
        """창 크기 감시자를 연결한다 — drag_window 가 드래그 중 감시를 잠깐 멈춘다."""
        attach_guard(guard)

    attach_guard._serializable = False  # type: ignore[attr-defined]

    @property
    def _win(self):
        """The pywebview window.  The leading underscore keeps it out of the
        JS API export walk."""
        return _WINDOW_REF

    def _progress(self, done: int, total: int, label: str = "") -> None:
        now = time.monotonic()
        if done < total and now - self._last_progress < 0.25:
            return
        self._last_progress = now
        if not self._win:
            return
        try:
            self._win.evaluate_js(
                f"window.__alProgress && window.__alProgress({int(done)},{int(total)},{json.dumps(label, ensure_ascii=False)})"
            )
        except Exception:  # noqa: BLE001 - UI may be closing
            pass

    def _ok(self, **payload: Any) -> dict[str, Any]:
        return {"ok": True, **payload}

    def _err(self, exc: Exception | str, **payload: Any) -> dict[str, Any]:
        message = str(exc)
        return {"ok": False, "message": message, "quota": bool(getattr(exc, "quota", False)), **payload}

    # ---------------------------------------------------- v2.2.11 · 조회 중지(✕)
    _PENDING_CANCEL_TTL = 10.0   # 화면이 먼저 누른 ✕ 를 기억하는 시간(초)

    def _task_begin(self, task: Any = None) -> tuple[Any, str]:
        """조회 하나에 붙는 중지 토큰을 준비한다 (화면이 보낸 값).

        같은 토큰으로 다시 들어오면 이전 조회를 먼저 취소한다 — 응답이 뒤늦게
        도착해 새 화면을 덮어쓰지 않게 하기 위해서다.

        v2.2.11 — 화면이 조회보다 먼저 ✕ 를 눌렀다면(취소 예정에 토큰이 있으면)
        **처음부터 취소 상태**로 연다.  호출부가 이벤트를 보고 넥슨 호출 0회로
        ``cancelled`` 응답을 돌려준다.
        """
        token = str(task or "").strip()[:64]
        event = threading.Event()
        self._task_local.event = event
        if token:
            with self._task_lock:
                pending_at = self._pending_cancels.pop(token, None)
                if (pending_at is not None
                        and time.monotonic() - pending_at <= self._PENDING_CANCEL_TTL):
                    event.set()
                old = self._task_cancels.get(token)
                if old is not None:
                    old.set()
                self._task_cancels[token] = event
                if len(self._task_cancels) > 40:   # 끝나지 않은 옛 토큰 정리
                    for stale in list(self._task_cancels)[:-40]:
                        self._task_cancels.pop(stale, None)
        return event, token

    _task_begin._serializable = False  # type: ignore[attr-defined]

    def _task_end(self, event: Any, token: str = "") -> None:
        """조회가 끝났다 — 이 스레드의 중지 토큰을 비운다."""
        if getattr(self._task_local, "event", None) is event:
            self._task_local.event = None
        if token:
            with self._task_lock:
                if self._task_cancels.get(token) is event:
                    self._task_cancels.pop(token, None)

    _task_end._serializable = False  # type: ignore[attr-defined]

    def _task_cancelled(self) -> bool:
        """지금 이 스레드의 조회가 중지됐는지 — NexonClient 가 매 호출 전에 묻는다."""
        event = getattr(self._task_local, "event", None)
        return bool(event is not None and event.is_set())

    _task_cancelled._serializable = False  # type: ignore[attr-defined]

    def cancel_task(self, task: Any = None) -> dict[str, Any]:
        """진행 중인 조회 중지 — 응답은 그대로 두고 다음 넥슨 호출부터 멈춘다 (v2.2.11).

        화면은 먼저 대기 표시를 끄고 이 함수를 부른다.  조회가 이미 끝났거나
        토큰이 없으면 ``cancelled`` 가 False 로 돌아온다 (오류 아님).
        """
        token = str(task or "").strip()[:64]
        event = None
        pending = False
        if token:
            with self._task_lock:
                event = self._task_cancels.get(token)
                if event is None:
                    # v2.2.11 — 조회가 아직 시작되지 않았을 수 있다(경쟁 상태).
                    #   예전에는 이 요청을 그냥 버려서, 곧 시작된 조회가 끝까지 돌았다.
                    #   10초 동안 기억했다가 _task_begin 이 그 토큰을 만나면 바로 취소한다.
                    now = time.monotonic()
                    for stale in [k for k, at in self._pending_cancels.items()
                                  if now - at > self._PENDING_CANCEL_TTL]:
                        self._pending_cancels.pop(stale, None)
                    self._pending_cancels[token] = now
                    if len(self._pending_cancels) > 40:
                        for stale in list(self._pending_cancels)[:-40]:
                            self._pending_cancels.pop(stale, None)
                    pending = True
        if event is not None:
            event.set()
        log.info("task cancel · token=%s · found=%s · pending=%s",
                 token or "-", bool(event), pending)
        return {"ok": True, "cancelled": bool(event), "pending": pending, "task": token}

    # ------------------------------------------------------------ window controls
    def minimize_window(self) -> dict[str, Any]:
        if self._win:
            self._win.minimize()
        return self._ok()

    def toggle_maximize(self) -> dict[str, Any]:
        """v1.3.1 — 최대화는 없앴다 (1200×750 고정). UI 에서도 버튼을 제거했고,
        혹시 남아 있는 호출이 와도 창을 건드리지 않고 현재 상태만 돌려준다."""
        return self._ok(maximized=False, fixed=True,
                        message="이 앱은 1440×880 고정 크기로만 동작합니다")

    def close_window(self) -> dict[str, Any]:
        """완전 종료 — **UI 스레드를 붙잡지 않는다** (v2.0.3).

        예전에는 ``destroy()`` 전에 ``shutdown("exit")`` 을 불렀고, 그 안의
        클라우드 업로드가 네트워크를 기다리는 동안 WebView2 스레드가 멈춰
        Windows 가 "응답 없음 → 강제 종료" 창을 띄웠다.  이제 여기서는
        종료 플래그만 즉시 세우고, 창을 바로 숨긴 뒤 destroy 한다.
        마지막 백업·오버레이 정리는 백그라운드 스레드(:meth:`_close_async`)가 맡는다.
        """
        global _CLOSE_ALLOWED
        _CLOSE_ALLOWED = True
        # 감시 스레드 정지 플래그는 여기서 바로 — 네트워크는 기다리지 않는다.
        for name in ("_cloud_stop", "_match_stop"):
            try:
                getattr(self, name).set()
            except Exception:  # noqa: BLE001
                pass
        self._close_async("exit")
        window = self._win
        if window:
            try:
                window.hide()          # 먼저 화면에서 치운다 — 즉시 사라져 보이게
            except Exception:  # noqa: BLE001
                log.debug("window hide during close failed", exc_info=True)
            try:
                window.destroy()
            except Exception:  # noqa: BLE001 - 종료를 막지 않는다
                log.debug("window destroy during close failed", exc_info=True)
        return self._ok()

    def _close_async(self, reason: str = "exit", *, cloud_timeout: float = 1.5) -> None:
        """창이 사라진 뒤 남은 정리 — F8 감시 정지 + 마지막 백업(시간 제한).

        daemon 스레드라 프로세스 종료를 붙잡지 않는다.  백업이 늦으면 그냥
        건너뛰고 다음 실행의 주기 백업에 맡긴다.
        """
        def _run() -> None:
            try:
                self.stop_f8_watch()
            except Exception:  # noqa: BLE001
                log.debug("f8 watcher cleanup on close failed", exc_info=True)
            try:
                self.shutdown(reason, cloud_timeout=cloud_timeout)
            except Exception:  # noqa: BLE001
                log.debug("background shutdown failed", exc_info=True)

        import threading as _threading

        _threading.Thread(target=_run, daemon=True, name="sa-close").start()

    _close_async._serializable = False  # type: ignore[attr-defined]

    def allow_close(self) -> bool:
        """main.py 의 WM_CLOSE / clossing 핸들러가 확인한다 (v1.5.0 · #23)."""
        return bool(_CLOSE_ALLOWED)

    allow_close._serializable = False  # type: ignore[attr-defined]

    def request_close(self) -> dict[str, Any]:
        """작업표시줄 ✕·Alt+F4 로 닫힐 때 화면에 같은 확인 팝업을 띄운다 (v2.2.12).

        main.py 의 closing 핸들러는 **UI 스레드**에서 불리므로, 그 자리에서
        evaluate_js 를 부르면 자기 자신을 기다리는 교착이 생겨 창이 안 닫힌다.
        그쪽은 이 함수를 새 스레드에서 부른다.  화면(WebView2)이 멈춰 응답이
        없으면 2.5초 뒤엔 확인 없이 강제 종료해서 '안 닫히는 창' 을 만들지 않는다.
        """
        window = self._win
        if window is None:
            return self._err("창이 없습니다")
        done = threading.Event()
        box: dict[str, Any] = {}

        def _run() -> None:
            try:
                # 화면이 true → 확인창을 띄웠다 / false → 화면(브리지)이 죽어 띄울 수 없다
                box["answer"] = window.evaluate_js("window.AL && AL.confirmClose ? AL.confirmClose() : false")
                box["ok"] = True
            except Exception as exc:  # noqa: BLE001
                box["error"] = exc
            finally:
                done.set()

        threading.Thread(target=_run, name="sa-close-js", daemon=True).start()
        if not done.wait(2.5):
            log.warning("close confirm did not answer in 2.5s · closing without popup")
            self.close_window()
            return self._ok(forced=True, message="확인 창이 응답하지 않아 종료했습니다")
        if "error" in box:
            return self._err(box["error"])
        if box.get("answer") is False:
            # 알림 창을 띄울 수 없는 상태(브리지 끊김·실패 화면) → 그냥 종료한다
            log.warning("close confirm unavailable (bridge down) · closing window")
            self.close_window()
            return self._ok(forced=True, message="확인 창을 띄울 수 없어 종료했습니다")
        return self._ok()

    request_close._serializable = False  # type: ignore[attr-defined]

    def lock_window_style(self) -> dict[str, Any]:
        """Win32 스타일에서 최대화·크기조절 비트를 지운다 (main.py 가 시작 시 1회)."""
        handle = self._hwnd()
        if not handle:
            return self._ok(supported=False)
        result = winutil.fixed_window_style(handle)
        log.info("window style locked · %s", result)
        return self._ok(**result)

    def start_window_drag(self) -> dict[str, Any]:
        """타이틀바 드래그 — 커서를 따라가는 이동 루프를 별도 스레드에서 돌린다.

        pywebview 의 JS API 호출은 백그라운드 스레드에서 실행되므로
        ``ReleaseCapture()+WM_NCLBUTTONDOWN`` 같은 모달 루프 방식은 실패할 수 있다.
        여기서는 GetCursorPos + GetAsyncKeyState(VK_LBUTTON) 로 마우스를 직접 읽어
        SetWindowPos(SWP_NOSIZE|SWP_NOZORDER|SWP_NOACTIVATE) 로 창만 옮긴다 —
        DOM 이벤트가 끊겨도, IPC 가 느려도 창이 커서를 놓치지 않는다.
        """
        if os.name != "nt" or not self._win:
            return self._ok(supported=False)
        handle = self._hwnd()
        if not handle:
            return self._ok(supported=False)
        guard = _GUARD_REF
        if guard is not None and hasattr(guard, "pause"):
            guard.pause(2.5)
        started = winutil.start_drag_loop(handle)
        if not started.get("ok"):
            return {**started, "supported": False}
        return self._ok(supported=True, mode="win32-cursor")

    def move_window(self, dx: int = 0, dy: int = 0) -> dict[str, Any]:
        """JS mousemove 폴백 — 시작 지점 기준 (dx, dy) CSS px 만큼 창을 옮긴다."""
        if os.name != "nt" or not self._win:
            return self._ok(supported=False)
        handle = self._hwnd()
        if not handle:
            return self._ok(supported=False)
        return self._ok(**winutil.move_window_by(handle, int(dx or 0), int(dy or 0)))

    def end_window_drag(self) -> dict[str, Any]:
        winutil.end_drag_loop()
        return self._ok()

    # ------------------------------------------------------------ v2.2.9 · 창 크기 조절
    def start_window_resize(self, edge: str = "se", min_w: int = 640, min_h: int = 480,
                            max_w: int = 0, max_h: int = 0) -> dict[str, Any]:
        """가장자리·모서리를 끌어 창 크기를 바꾸는 루프를 시작한다 (v2.2.9).

        frameless 창은 OS 크기조절 테두리가 없어 직접 처리한다.  최소 640×480,
        최대는 넘기지 않으면 **앱 시작 크기**(1440×880 × OS DPI 배율, 작업 영역 제한)다.
        드래그 시작 순간의 크기는 상한으로 쓰지 않는다 — 한 번 줄인 창을 다시
        키울 수 없기 때문(v2.2.9 점검).
        """
        if os.name != "nt" or not self._win:
            return self._ok(supported=False)
        handle = self._hwnd()
        if not handle:
            return self._ok(supported=False)
        guard = _GUARD_REF
        if guard is not None and hasattr(guard, "pause"):
            guard.pause(3.0)
        edge_key = str(edge or "se").lower()
        if edge_key not in ("n", "s", "e", "w", "nw", "ne", "sw", "se"):
            edge_key = "se"
        return self._ok(**winutil.start_resize_loop(
            handle, edge_key,
            min_size=(int(min_w or 640), int(min_h or 480)),
            max_size=(int(max_w or 0), int(max_h or 0))))

    def resize_window(self, edge: str = "se", dx: int = 0, dy: int = 0,
                      min_w: int = 640, min_h: int = 480,
                      max_w: int = 0, max_h: int = 0) -> dict[str, Any]:
        """JS mousemove 폴백 — 시작 사각형 기준 (dx, dy) CSS px 만큼 크기를 바꿘다."""
        if os.name != "nt" or not self._win:
            return self._ok(supported=False)
        handle = self._hwnd()
        if not handle:
            return self._ok(supported=False)
        return self._ok(**winutil.resize_window_by(
            handle, str(edge or "se").lower(), int(dx or 0), int(dy or 0),
            min_size=(int(min_w or 640), int(min_h or 480)),
            max_size=(int(max_w or 0), int(max_h or 0))))

    def end_window_resize(self) -> dict[str, Any]:
        winutil.end_resize_loop()
        return self._ok()

    def drag_window(self) -> dict[str, Any]:
        """(예전 경로) WM_NCLBUTTONDOWN 방식 — 네이티브 이동을 쓸 수 있는 환경용 폴백.

        v2.2.12 — SendMessage 대신 SendMessageTimeout(SMTO_ABORTIFHUNG)을 쓴다.  UI
        스레드가 WebView2 일로 묶여 있을 때 이 호출이 영원히 기다리면 안 된다.
        """
        if os.name != "nt" or not self._win:
            return self._ok(supported=False)
        try:
            handle = self._hwnd()
            if not handle:
                return self._ok(supported=False)
            guard = _GUARD_REF
            if guard is not None and hasattr(guard, "pause"):
                guard.pause(1.5)
            winutil.win_lib("user32").ReleaseCapture()  # type: ignore[attr-defined]
            sent = winutil.send_message_timeout(handle, 0x00A1, 2, 0, timeout_ms=1200)  # WM_NCLBUTTONDOWN · HTCAPTION
            if not sent.get("ok"):
                return {**sent, "supported": False}
            return self._ok(supported=True, mode="wm-nclbuttondown")
        except Exception as exc:  # noqa: BLE001 - drag is best effort
            return self._err(exc, supported=False)

    def _hwnd(self) -> int | None:
        native = getattr(self._win, "native", None)
        if native is not None:
            try:
                handle = getattr(native, "Handle", None)
                if handle is not None:
                    return int(handle.ToInt64() if hasattr(handle, "ToInt64") else handle)
                handle = getattr(native, "_hwnd", None)
                if handle:
                    return int(handle)
            except Exception:  # noqa: BLE001
                pass
        # 백엔드가 달라도 우리 창을 제목으로 찾아낸다 (pywebview 내부 구조 의존 제거)
        if os.name == "nt":
            try:
                import ctypes

                found = winutil.win_lib("user32").FindWindowW(None, paths.APP_TITLE)  # type: ignore[attr-defined]
                return int(found) or None
            except Exception:  # noqa: BLE001
                return None
        return None

    def window_bounds(self) -> dict[str, Any]:
        """Position/size helper (DPR-safe centering check)."""
        if not self._win:
            return self._ok()
        try:
            return self._ok(x=self._win.x, y=self._win.y, width=self._win.width, height=self._win.height)
        except Exception:  # noqa: BLE001
            return self._ok()

    # ------------------------------------------------------------ state
    def bootstrap(self) -> dict[str, Any]:
        """First paint payload: everything the UI needs, minus the slow probes.

        The DRS state (tasklist + sha256 over two ~2 MB databases) and the mouse
        registry read are skipped here and fetched right after the window is
        painted through :meth:`get_nvidia_state`, which is what used to make the
        app stutter for a second on launch.

        Every step is logged with its duration: if the UI ever reports a failed
        boot, ``app.log`` shows exactly which stage broke.
        """
        started = time.perf_counter()
        log.info("bootstrap · start")
        t = time.perf_counter()
        try:
            store_ok = bool(self.store)
            log.info("bootstrap · store ready=%s data=%s (%.0f ms)",
                     store_ok, getattr(self.store, "path", "?"), (time.perf_counter() - t) * 1000)
        except Exception:  # noqa: BLE001 - logging must never break boot
            pass
        try:
            state = self._build_state(light=True)
        except Exception as exc:  # noqa: BLE001
            log.exception("bootstrap · state failed after %.0f ms", (time.perf_counter() - started) * 1000)
            traceback.print_exc()
            return self._err(exc, stage="state", log_file=str(paths.log_dir() / "app.log"))
        took = (time.perf_counter() - started) * 1000
        log.info("bootstrap · done in %.0f ms · records=%s", took, state.get("record_count"))
        return self._ok(state=state, ms=round(took), log_file=str(paths.log_dir() / "app.log"))

    def bridge_ping(self) -> dict[str, Any]:
        """Tiny call the UI can use to prove the JS ↔ Python bridge is alive."""
        return {"ok": True, "pong": True, "version": paths.APP_VERSION,
                "log_file": str(paths.log_dir() / "app.log"),
                "data_file": str(getattr(self.store, "path", ""))}

    def get_state(self) -> dict[str, Any]:
        try:
            return self._ok(state=self._build_state())
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            return self._err(exc)

    def _safe_state(self, label: str, fn: Callable[[], Any], default: Any) -> Any:
        """상태 한 조각을 계산하다 터져도 화면 전체를 막지 않는다 (v2.0.9).

        레지스트리 권한·드라이버/DLL 미설치·오디오 장치 없음·파일 잠금 같은
        윈도우 환경 문제로 ``_build_state`` 가 통째로 실패하면 UI 는 아무것도
        못 그린다.  그런 값은 기본값으로 두고 나머지는 정상 표시한다.
        """
        try:
            return fn()
        except Exception:  # noqa: BLE001 - 부분 실패는 기본값으로
            log.exception("state · %s failed", label)
            return default

    def _build_state(self, light: bool = False) -> dict[str, Any]:
        """화면 첫 페인트용 상태 — **서든어택 전적**만 담는다.

        v2.0.0 — 에임 연습(코박스·에임랩) 기록/추천/티어/잔디를 모두 걷어내고,
        홈에 필요한 랭크 · 컨디션 · 플레이 잔디 · 최근 5판 · 약점 맵 TOP3 ·
        오버레이/엔비디아 상태를 한 번에 계산한다.  ``light=True``(bootstrap)는
        DRS·마우스 레지스트리 같은 느린 확인을 건너뛴다.
        """
        store = self.store
        today = _dt.date.today()
        settings = store.public_settings()
        notes: list[str] = []

        # ── 병영수첩 · 순위표 ────────────────────────────────────────
        try:
            cache = store.barracks_cache()
            barracks = cache.get(settings.get("nickname") or "") or None
            if barracks is None and cache:
                barracks = list(cache.values())[-1]
            members = self._ensure_me(barracks)
        except Exception:  # noqa: BLE001 - 전적 캐시가 깨져도 화면은 그린다
            log.exception("state · barracks/leaderboard failed")
            barracks, members = None, []

        matches = list((barracks or {}).get("matches") or [])
        maps = list((barracks or {}).get("maps") or [])
        if isinstance(barracks, dict):
            # 첫 설치 직후에도 '직전 최신화일' 비교가 가능하도록 캐시 시각을 스냅샷으로 남긴다
            try:
                if not store.barracks_history():
                    stamp = str(barracks.get("updated_at") or "")[:10]
                    if stamp:
                        store.barracks_history().append({
                            "date": stamp, "at": str(barracks.get("updated_at") or ""),
                            "nickname": barracks.get("nickname"),
                            "stats": barracks.get("stats") or {},
                            "tier": barracks.get("tier") or {},
                            "basic": {"clan": (barracks.get("basic") or {}).get("clan")},
                        })
                        store.save()
            except Exception:  # noqa: BLE001
                log.debug("state · barracks snapshot seed failed", exc_info=True)
            try:
                barracks["play_coaching"] = insights.play_coaching(barracks)
                barracks["weak_maps"] = insights.weak_maps(maps, 3)
                barracks["form"] = insights.recent_form(matches, 8)
            except Exception:  # noqa: BLE001
                log.exception("state · play insights failed")
                barracks["play_coaching"] = []
                barracks["weak_maps"] = []
                barracks["form"] = insights.recent_form([], 8)
            try:
                store.merge_play_days(matches)
            except Exception:  # noqa: BLE001
                log.debug("state · play days merge failed", exc_info=True)

        # ── 랭크 · 컨디션 ───────────────────────────────────────────
        tier = (barracks or {}).get("tier") or {}
        solo_rp = int(((tier.get("solo") or {}).get("rp") or 0))
        party_rp = int(((tier.get("party") or {}).get("rp") or 0))
        solo_band = insights.band_of(solo_rp)
        party_band = insights.party_band_of(party_rp)
        # v2.0.1 — 아이콘은 RP 가 아니라 **API 티어 이름**을 먼저 따른다.
        #   (별레전드인데 RP 가 낮다고 그마 아이콘이 뜨던 문제)
        solo_name = (tier.get("solo") or {}).get("name") or solo_band["n"]
        party_name = (tier.get("party") or {}).get("name") or party_band["n"]
        rank = {
            "solo": {"rp": solo_rp, "name": solo_name,
                     "band": solo_band["n"], "img": insights.tier_img(solo_name, solo_rp),
                     "progress": insights.band_progress(solo_rp)},
            "party": {"rp": party_rp, "name": party_name,
                      "band": party_band["n"],
                      "img": insights.tier_img(party_name, party_rp, party=True),
                      "progress": insights.band_progress(party_rp, party=True)},
        }
        try:
            condition = v140.rank_condition(matches)
            stored = store.data.get("condition_history") or []
            if condition.get("available"):
                history = v140.condition_history(stored, condition, today=today.isoformat())
                if history != stored:
                    store.data["condition_history"] = history
                    store.save()
            else:
                history = stored
            condition["history"] = history[-14:]
        except Exception:  # noqa: BLE001
            log.exception("state · rank condition failed")
            condition = {"available": False, "verdict": None, "label": "전적 없음", "history": []}
        try:
            grass = insights.play_grass(matches, store.play_days(), weeks=12, today=today)
        except Exception:  # noqa: BLE001
            log.exception("state · play grass failed")
            grass = {"weeks": 12, "cells": [], "total_games": 0, "wins": 0, "active_days": 0}
        try:
            form = insights.recent_form(matches, 8)
        except Exception:  # noqa: BLE001
            form = insights.recent_form([], 8)
        weak_maps = self._safe_state("weak maps", lambda: insights.weak_maps(maps, 3), [])

        # ── 유틸(엔비디아 · 마우스) ──────────────────────────────────
        if light:
            utils_state = {
                "pending": True, "supported": os.name == "nt", "mode": None, "alias": False,
                "backups": [], "points": [], "modes": {}, "missing": [], "last_backup": None,
                "game_running": None, "writable": False, "drs_exists": False, "drs_dir": "",
                "error": None, "needs_admin": False, "accel": None,
                "stairfix": {"ready": False, "applied": False, "value": None, "label": "확인 중",
                             "target": "0x00401241", "verified": False},
                "last_backup_at": store.utils().get("last_backup_at"),
                "last_restore_at": store.utils().get("last_restore_at"),
            }
        else:
            utils_state = self._safe_state("drs summary", self._drs_summary,
                                           {"pending": False, "supported": os.name == "nt",
                                            "mode": None, "alias": False, "backups": [],
                                            "points": [], "modes": {}, "missing": [],
                                            "error": "상태를 읽지 못했습니다", "needs_admin": False})
            try:
                utils_state["accel"] = winutil.get_mouse_accel() if os.name == "nt" else store.utils().get("accel")
            except Exception:  # noqa: BLE001
                log.exception("state · mouse accel failed")
                utils_state["accel"] = None
            utils_state["last_backup_at"] = store.utils().get("last_backup_at")
            utils_state["last_restore_at"] = store.utils().get("last_restore_at")
        utils_state["last_changes"] = (store.utils().get("nvidia") or {}).get("last_changes")

        try:
            cloud_state = self._cloud_state()
        except Exception:  # noqa: BLE001
            log.exception("state · cloud failed")
            cloud_state = {"configured": False, "url": "", "email": None, "user_id": None,
                           "signed_in": False, "last_sync": None}
        try:
            account_state = self.account.state()
        except Exception:  # noqa: BLE001
            log.exception("state · account failed")
            account_state = {"signed_in": False, "email": "", "plan": {"plan": "free"},
                             "quota": {"enforce": False, "allowed": True}, "enforce": False}
        try:
            goals = self._goals(barracks)
        except Exception:  # noqa: BLE001
            log.exception("state · goals failed")
            goals = []
        try:
            digest = self._digest()
        except Exception:  # noqa: BLE001
            log.exception("state · digest failed")
            digest = {"available": False, "reason": "병영수첩 변화를 계산하지 못했습니다"}
        try:
            guides = insights.map_guides(maps)
        except Exception:  # noqa: BLE001
            log.exception("state · map guides failed")
            guides = []
        try:
            gate_state = updates.gate(updates.cached(), paths.APP_VERSION)
        except Exception:  # noqa: BLE001
            gate_state = {"blocked": False, "reason": "unknown"}

        # ── 화면 설정 ───────────────────────────────────────────────
        theme_key = v150.clean_theme(settings.get("theme"))
        ui_scale = self.effective_ui_scale()
        try:
            deltas = v150.delta_badges(store.barracks_history())
        except Exception:  # noqa: BLE001
            deltas = []
        links = self._safe_state("barracks links", lambda: self._barracks_links(barracks), {})
        # v2.1.0 — F8 스크린샷 감시 상태 (오버레이·단축키 대체)
        f8_state = self._safe_state("f8 watch", self.f8_state, {"running": False, "folder": "",
                                                              "exists": False, "last": None})

        # ── v2.0.9 — 윈도우·파일·네트워크를 건드리는 조각은 따로 감싼다.
        #    하나가 실패해도 나머지 화면은 그대로 뜬다.
        plan_name = str(((account_state or {}).get("plan") or {}).get("plan") or "")
        accounts_payload = self._safe_state("accounts", store.accounts_state, {})
        banners_payload = self._safe_state("banners", lambda: self.banners.state(plan_name), {})
        leaderboard_payload = self._safe_state("leaderboard",
                                               lambda: nexon.leaderboard_payload(members), {})
        map_index_payload = self._safe_state("map index", v150.map_index_payload, {})
        update_payload = self._safe_state("update", updates.cached, {})
        tray_payload = self._safe_state("tray", self._tray_state, {})
        steam_ok = self._safe_state("steam", winutil.steam_installed, False)
        admin_ok = self._safe_state("admin", winutil.is_admin, False)
        net_payload = self._safe_state(
            "network state", lambda: self.net_state(pending=light),
            {"supported": os.name == "nt", "pending": bool(light), "applied": False,
             "label": "확인 실패", "counts": {}, "done": 0, "total": 0})
        audio_payload = self._safe_state(
            "audio state", lambda: self.audio_state(pending=light),
            {"supported": os.name == "nt", "pending": bool(light), "applied": False,
             "label": "확인 실패", "counts": {}, "done": 0, "total": 0})

        return {
            "meta": {
                "version": paths.APP_VERSION,
                "platform": platform.system(),
                "platform_raw": os.name,
                "frozen": paths.is_frozen(),
                "portable": paths.portable_mode(),
                "data_dir": str(paths.data_dir()),
                "data_file": str(store.path),
                "is_admin": admin_ok,
                "steam": steam_ok,
                "load_error": store.load_error,
                "now": now_iso(),
                "today": today_str(),
                "log_file": str(paths.log_dir() / "app.log"),
                "bridge": "pywebview",
                "mode": "suddenattack",
            },
            "settings": settings,
            "ocr": paddle_ocr.status(settings.get("ocr_engine")),
            "accounts": accounts_payload,
            "banners": banners_payload,
            "netopt": net_payload,
            "audioeq": audio_payload,
            "nexon": {
                "connected": bool((store.settings.get("api_key") or "").strip()),
                "nickname": store.settings.get("nickname") or "",
                "last_barracks_at": (barracks or {}).get("updated_at"),
                "proxy": nexon.PROXY_URL,
                "endpoint": "proxy" if not (store.settings.get("api_key") or "").strip() else "direct",
                "ready": True,
                "key_required": False,
            },
            "barracks": barracks,
            "leaderboard": leaderboard_payload,
            "home": {
                "rank": rank,
                "condition": condition,
                "grass": grass,
                "recent": matches[:5],
                "weak_maps": weak_maps,
                "form": form,
                "f8": f8_state,
                "stairfix": utils_state.get("stairfix"),
                "nvidia": {"mode": utils_state.get("mode"),
                           "applied": bool(utils_state.get("mode")),
                           "label": nvidia.MODES.get(str(utils_state.get("mode") or ""), "")},
                "accel": utils_state.get("accel"),
                "account": account_state,
                "nickname": (barracks or {}).get("nickname") or (store.settings.get("nickname") or ""),
                "updated_at": (barracks or {}).get("updated_at"),
            },
            "play_grass": grass,
            "weak_maps": weak_maps,
            "map_index": map_index_payload,
            "memos": dict(store.memos()),
            "utils": utils_state,
            "cloud": cloud_state,
            "account": account_state,
            "auth": {"signed_in": account_state.get("signed_in"),
                     "email": account_state.get("email"), "plan": account_state.get("plan")},
            "goals": goals,
            "update": update_payload,
            "tray": tray_payload,
            "digest": digest,
            "map_guides": guides,
            "condition": condition,
            "condition_history": condition.get("history") or [],
            "onboarded": bool(settings.get("onboarded")),
            "onboarding": {
                "needed": (not bool(settings.get("onboarded"))
                           and not settings.get("nickname")
                           and not bool((cloud_state or {}).get("signed_in"))),
                "has_local": bool(settings.get("nickname")),
                "cloud_signed_in": bool((cloud_state or {}).get("signed_in")),
            },
            "cloud_config": {"url": (settings.get("supabase") or {}).get("url", ""),
                             "email": (cloud_state or {}).get("email")},
            "update_gate": gate_state,
            "v2": True,
            "theme": theme_key,
            "themes": [dict(t) for t in v150.THEMES.values()],
            "ui_scale": ui_scale,
            "ui_scale_setting": v150.clean_ui_scale(settings.get("ui_scale")),
            "ui_scale_auto": bool(settings.get("ui_scale_auto", True)),
            "display": dict(self._display),
            "ui_scales": list(v150.UI_SCALES),
            "delta": deltas,
            "barracks_links": links,
            "cloud_auto": {**store.cloud_auto(), "enabled": bool(settings.get("auto_cloud", True))},
            "match_refresh": {"interval": self._match_interval, **self._match_refresh},
            "recency": {"newest_match": (barracks or {}).get("newest_match") or ""},
            "f8": {**f8_state, "last_scan": list(store.scan_cache().get("last_scan") or [])[:5],
                   "last_scan_at": store.scan_cache().get("last_scan_at"),
                   "feedback_form": banners_mod.FEEDBACK_FORM_SHORT_URL},
            "attribution": "Data based on NEXON Open API",
            "cache_cleanup": self._cache_cleanup or {"ok": True, "skipped": True},
            "guest": not bool((store.settings.get("nickname") or "").strip()) and not bool(barracks),
            "notes": notes,
        }

    # ------------------------------------------------------------ v1.3.0 helpers
    def _digest(self) -> dict[str, Any]:
        """오늘 첫 실행용 직전 연습일 대비 병영수첩 변화 + 한마디 총고."""
        digest = insights.barracks_digest(self.store.barracks_history())
        ack = (self.store.ui() or {}).get("digest_ack")
        digest["ack"] = ack == today_str()
        digest["show"] = bool(digest.get("available")) and digest["ack"] is False
        digest["today"] = today_str()
        return digest

    def ack_digest(self) -> dict[str, Any]:
        """오늘의 병영수첩 변화 팝업을 닫았다고 기록 (하루 한 번만 자동 표시)."""
        ui = self.store.ui()
        ui["digest_ack"] = today_str()
        self.store.save()
        return self._ok(state=self._build_state())

    def _goals(self, barracks: dict[str, Any] | None) -> list[dict[str, Any]]:
        g = self.store.settings.get("goals") or {}
        stats = (barracks or {}).get("stats") or {}
        tier = (barracks or {}).get("tier") or {}
        solo_rp = ((tier.get("solo") or {}).get("rp") or 0)
        rows = [
            ("현재 승률", float(stats.get("win") or 0), float(g.get("win") or 55), "%"),
            ("현재 K/D", float(stats.get("kd") or 0), float(g.get("kd") or 60), "%"),
            ("현재 평균 딜량", float(stats.get("dmg") or 0), float(g.get("dmg") or 1400), ""),
            ("현재 솔로 RP", float(solo_rp), float(g.get("rp") or 4000), ""),
        ]
        out = []
        for label, cur, tgt, unit in rows:
            gap = cur - tgt
            target_txt = f"{tgt:,.1f}".rstrip("0").rstrip(".") if unit == "%" else f"{tgt:,.0f}"
            out.append({"label": label, "target": f"(목표 {target_txt}{unit})",
                        "cur": round(cur, 1), "tgt": tgt, "unit": unit,
                        "gap": round(gap, 1), "gaptxt": f"{abs(gap):.1f}".rstrip("0").rstrip(".")})
        return out

    def _cloud_state(self) -> dict[str, Any]:
        cfg = supabase_sync.load_config()
        cloud = self.store.cloud()
        s = self.store.settings.get("supabase") or {}
        return {
            "configured": bool((s.get("url") or cfg["url"]) and (s.get("anon_key") or cfg["anon_key"])),
            "url": s.get("url") or cfg["url"],
            "email": cloud.get("email"),
            "user_id": cloud.get("user_id"),
            "signed_in": self.store.cloud_signed_in(),
            "keep": self.store.cloud_keep_login(),
            "last_sync": cloud.get("last_sync"),
        }

    def _ensure_me(self, barracks: dict[str, Any] | None) -> list[dict[str, Any]]:
        members = [dict(m) for m in self.store.leaderboard()]
        name = ((barracks or {}).get("nickname") or self.store.settings.get("nickname") or "").strip()
        me = next((m for m in members if m.get("me")), None)
        if name:
            if me is None:
                me = {"name": name, "me": True, "ouid": (barracks or {}).get("ouid"),
                      "clan": ((barracks or {}).get("basic") or {}).get("clan") or "리드",
                      "weapon": "sniper", "solo": 0, "party": None, "kd": None, "dmg": None, "win": None}
                members.insert(0, me)
            else:
                me["name"] = name
                if (barracks or {}).get("ouid"):
                    me["ouid"] = barracks["ouid"]
            if barracks:
                st = barracks.get("stats") or {}
                tier = barracks.get("tier") or {}
                me.update({
                    "clan": (barracks.get("basic") or {}).get("clan") or me.get("clan"),
                    "weapon": "sniper" if float(((barracks.get("recent") or {}).get("sniper") or 0)) >=
                    float(((barracks.get("recent") or {}).get("assault") or 0)) else "rifle",
                    "solo": int((tier.get("solo") or {}).get("rp") or 0),
                    "party": int((tier.get("party") or {}).get("rp") or 0) or None,
                    "kd": st.get("kd"), "dmg": st.get("dmg"), "win": st.get("win"),
                    "solo_tier": (tier.get("solo") or {}).get("name"),
                    "party_tier": (tier.get("party") or {}).get("name"),
                    "updated_at": barracks.get("updated_at"),
                })
        # de-duplicate by nickname, ME first
        seen: set[str] = set()
        out: list[dict[str, Any]] = []
        for m in members:
            key = str(m.get("name", "")).strip().lower()
            if not key or key in seen:
                continue
            seen.add(key)
            out.append(m)
        return out[:20]

    # ------------------------------------------------------------ settings
    _MASK_CHARS = ("\u2022", "*", "…")

    @classmethod
    def _looks_masked(cls, value: str) -> bool:
        """Never let the masked preview string overwrite the real secret."""
        text = (value or "").strip()
        return bool(text) and any(ch in text for ch in cls._MASK_CHARS)

    def switch_account(self, index: Any = 0) -> dict[str, Any]:
        """계정 3칸 중 하나로 원클릭 전환 — 홈·병영수첩이 그 닉네임 기준으로 바뀐다."""
        try:
            state = self.store.switch_account(index)
            name = state.get("nickname") or ""
            return {"ok": True, "accounts": state, "nickname": name,
                    "state": self._build_state(light=True),
                    "message": f"{name} 계정으로 전환했습니다" if name else "전환할 계정이 없습니다"}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc, accounts=self.store.accounts_state())

    def save_account(self, index: Any = 0, nickname: Any = "", label: Any = "") -> dict[str, Any]:
        """계정 칸의 닉네임 등록·수정 (빈 값이면 그 칸 비우기)."""
        try:
            # v2.2.2 — 계정 칸도 병영수첩 주소 붙여넣기 허용
            nickname = self._nick_from_input(nickname, field="계정 닉네임", allow_empty=True)[0]
            state = self.store.save_account(index, nickname, label)
            name = state.get("nickname") or ""
            return {"ok": True, "accounts": state, "nickname": name,
                    "state": self._build_state(light=True),
                    "message": f"{name} 계정 저장" if name else "계정을 비웠습니다"}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc, accounts=self.store.accounts_state())

    # ---------------------------------------------------------- v2.0.7 · 네트워크 · 사플 EQ
    def net_state(self, *, force: bool = False, pending: bool = False) -> dict[str, Any]:
        """네트워크 핑 최적화 상태 — 3초 캐시."""
        if pending and self._net_state is not None:
            return dict(self._net_state)
        if pending:
            return {"supported": os.name == "nt", "pending": True, "applied": False,
                    "label": "확인 중", "counts": {}, "done": 0, "total": 0}
        if not force and self._net_state and time.monotonic() - self._net_state_at < 3:
            return dict(self._net_state)
        try:
            state = netopt.state()
        except Exception as exc:  # noqa: BLE001
            state = {"supported": os.name == "nt", "applied": False, "label": "확인 실패",
                     "error": str(exc), "counts": {}, "done": 0, "total": 0}
        state["needs_admin"] = bool(state.get("supported") and not netopt.needs_admin())
        self._net_state, self._net_state_at = state, time.monotonic()
        return dict(state)

    def apply_net_opt(self, elevate: bool = False) -> dict[str, Any]:
        """네트워크 최적화 원클릭 적용 — 권한이 없으면 UAC 로 다시 실행."""
        try:
            if elevate and os.name == "nt" and not netopt.needs_admin():
                return {"ok": True, **netopt.elevate_help("apply"), "elevated": True,
                        "state": self._build_state(light=True)}
            result = netopt.apply()
            if result.get("state"):
                self._net_state = result["state"]
                self._net_state_at = time.monotonic()
            if not result.get("ok") and not result.get("unsupported"):
                admin = any("관리자" in str(e) for e in (result.get("errors") or []))
                if admin and os.name == "nt":
                    return {**result, "needs_admin": True, "can_elevate": True,
                            "message": "관리자 권한이 필요합니다 · UAC 를 승인하면 한 번에 적용됩니다",
                            "state": self._build_state(light=True)}
            return {**result, "state": self._build_state(light=True)}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    def restore_net_opt(self, elevate: bool = False) -> dict[str, Any]:
        try:
            if elevate and os.name == "nt" and not netopt.needs_admin():
                return {"ok": True, **netopt.elevate_help("restore"), "elevated": True,
                        "state": self._build_state(light=True)}
            result = netopt.restore()
            if result.get("state"):
                self._net_state = result["state"]
                self._net_state_at = time.monotonic()
            return {**result, "state": self._build_state(light=True)}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    def wait_netopt_result(self, timeout: float = 30.0) -> dict[str, Any]:
        """UAC 로 적용한 결과 파일을 기다린다 (v1.3.0 방식 · 화면 갱신용)."""
        deadline = time.monotonic() + max(5.0, float(timeout or 30.0))
        while time.monotonic() < deadline:
            result = netopt.read_result()
            if result:
                if result.get("state"):
                    self._net_state = result["state"]
                    self._net_state_at = time.monotonic()
                return {**result, "state": self._build_state(light=True)}
            time.sleep(0.4)
        return {"ok": False, "timeout": True,
                "message": "관리자 권한 적용 결과를 기다리다 시간이 지났습니다 · UAC 창을 승인했는지 확인해 주세요"}

    def audio_state(self, *, force: bool = False, pending: bool = False) -> dict[str, Any]:
        """사플 EQ 상태 — Equalizer APO 감지 · 윈도우 음량 균등화 값."""
        if pending and self._audio_state is not None:
            return dict(self._audio_state)
        if pending:
            return {"supported": os.name == "nt", "pending": True, "label": "확인 중",
                    "apo": {"installed": False, "path": None, "preset": False},
                    "loudness": {"supported": False, "devices": [], "applied": False}}
        if not force and self._audio_state and time.monotonic() - self._audio_state_at < 5:
            return dict(self._audio_state)
        try:
            state = audioeq.state()
        except Exception as exc:  # noqa: BLE001
            state = {"supported": os.name == "nt", "label": "확인 실패", "error": str(exc),
                     "apo": {"installed": False, "path": None, "preset": False},
                     "loudness": {"supported": False, "devices": [], "applied": False}}
        state["needs_admin"] = bool(state.get("supported") and not netopt.needs_admin())
        self._audio_state, self._audio_state_at = state, time.monotonic()
        return dict(state)

    def apply_audio_eq(self, elevate: bool = False) -> dict[str, Any]:
        """사플 EQ 원클릭 — Equalizer APO 프리셋 우선, 없으면 윈도우 음량 균등화."""
        try:
            if elevate and os.name == "nt" and not netopt.needs_admin():
                return {"ok": True, **audioeq.elevate_help("apply"), "elevated": True,
                        "state": self._build_state(light=True)}
            result = audioeq.apply()
            if result.get("state"):
                self._audio_state = result["state"]
                self._audio_state_at = time.monotonic()
            if result.get("needs_admin") and os.name == "nt":
                return {**result, "needs_admin": True, "can_elevate": True,
                        "message": result.get("message") or "관리자 권한이 필요합니다",
                        "state": self._build_state(light=True)}
            return {**result, "state": self._build_state(light=True)}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    def remove_audio_eq(self, elevate: bool = False) -> dict[str, Any]:
        try:
            if elevate and os.name == "nt" and not netopt.needs_admin():
                return {"ok": True, **audioeq.elevate_help("restore"), "elevated": True,
                        "state": self._build_state(light=True)}
            result = audioeq.remove()
            if result.get("state"):
                self._audio_state = result["state"]
                self._audio_state_at = time.monotonic()
            return {**result, "state": self._build_state(light=True)}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    def wait_audioeq_result(self, timeout: float = 30.0) -> dict[str, Any]:
        deadline = time.monotonic() + max(5.0, float(timeout or 30.0))
        while time.monotonic() < deadline:
            result = audioeq.read_result()
            if result:
                if result.get("state"):
                    self._audio_state = result["state"]
                    self._audio_state_at = time.monotonic()
                return {**result, "state": self._build_state(light=True)}
            time.sleep(0.4)
        return {"ok": False, "timeout": True,
                "message": "관리자 권한 적용 결과를 기다리다 시간이 지났습니다 · UAC 창을 승인했는지 확인해 주세요"}

    def open_sound_panel(self) -> dict[str, Any]:
        return audioeq.open_sound_panel()

    # ---------------------------------------------------------- v2.0.7 · 자체 배너
    def banner_state(self, refresh: bool = False) -> dict[str, Any]:
        """배너 상태 — refresh=True 면 원격 JSON 을 새로 받아 본다."""
        try:
            if refresh:
                self.banners.refresh(force=True)
            plan = str(((self.account.state().get("plan") or {}) or {}).get("plan") or "")
            return {"ok": True, "banners": self.banners.state(plan)}
        except Exception as exc:  # noqa: BLE001 - 배너 실패는 앱을 막지 않는다
            return {"ok": False, "message": str(exc)}

    def banner_impression(self, ids: Any = None) -> dict[str, Any]:
        """노출 카운터 — 하루에 같은 배너는 한 번만 세고, **창이 보일 때만** 센다.

        v2.1.0 — 최소화·트레이 숨김 상태에서 화면이 다시 그려져도 노출로 세지 않는다.
        """
        try:
            if isinstance(ids, str):
                ids = [ids]
            if self._window_hidden():
                return {"ok": True, "skipped": "hidden", "kind": "impressions",
                        "ids": [], "message": "창이 숨겨져 있어 노출로 세지 않습니다"}
            return self.banners.record("impressions", list(ids or []))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": str(exc)}

    def banner_click(self, banner_id: str = "", url: str = "") -> dict[str, Any]:
        """배너 클릭 — 카운터를 올리고 링크를 연다 (자사 배너는 문의 창구)."""
        result: dict[str, Any] = {"ok": True}
        try:
            self.banners.record("clicks", [banner_id])
        except Exception:  # noqa: BLE001 - 카운터 실패가 링크를 막지 않는다
            log.debug("banner click count failed", exc_info=True)
        state = {}
        try:
            plan = str(((self.account.state().get("plan") or {}) or {}).get("plan") or "")
            state = self.banners.state(plan)
        except Exception:  # noqa: BLE001
            state = {}
        item = None
        rows: list[dict[str, Any]] = []
        for slot in ("rail", "bottom_left", "bottom_right"):
            rows.extend(state.get(slot) or [])
        for row in rows:
            if str(row.get("id")) == str(banner_id):
                item = row
                break
        target = banners_mod._safe_url(url) or (item or {}).get("url") or ""
        house = bool((item or {}).get("house"))
        if house or not target:
            # 자사 배너 → 광고·클랜·제휴 문의 창구
            return {**result, "house": True, "partner_url": banners_mod.PARTNER_URL,
                    "email": banners_mod.CONTACT_EMAIL, "stats": state.get("stats")}
        opened = winutil.open_target(target)
        return {**result, "house": False, "url": target, "opened": opened,
                "stats": state.get("stats")}

    def save_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        # v2.2.4 — 예전에는 `api_key` 가 allowed 에 없어서 아래 elif 분기가 절대 실행되지
        #   않는 죽은 코드였다(브리지가 보내는 개인 키 저장도 늘 버려졌다).
        allowed = {"nickname", "api_key", "auto_sync", "goals", "cloud_email",
                   "onboarded", "auto_cloud",
                   "theme", "ui_scale", "ui_scale_auto",
                   "f8_watch_enabled", "f8_watch_dir", "ocr_engine", "ocr_feedback",
                   "banner_enabled", "banner_hide_pro", "banner_source", "banner_json_url",
                   "banner_stats", "banner_stats_url",
                   "patchnotes_seen"}
        clean: dict[str, Any] = {}
        for key, value in (patch or {}).items():
            if key not in allowed:
                continue
            if key == "nickname":
                # v2.2.2 — 병영수첩 주소를 붙여넣으면 닉네임으로 바꿔 저장한다
                value = self._nick_from_input(value, field="서든어택 닉네임", allow_empty=True)[0]
            elif key == "api_key":
                value = str(value).strip()
                if not value or self._looks_masked(value):
                    continue      # 화면에 보이는 마스킹 문자열은 저장하지 않는다
            elif key == "goals" and isinstance(value, dict):
                value = {k: float(v) for k, v in value.items() if k in ("win", "kd", "dmg", "rp") and str(v).strip() != ""}
            elif key == "theme":
                value = v150.clean_theme(value)
            elif key == "ui_scale":
                value = v150.clean_ui_scale(value)
                clean["ui_scale_auto"] = False
            elif key == "ui_scale_auto":
                value = bool(value)
            elif key == "f8_watch_dir":
                value = str(value or "").strip()[:400]
            elif key == "f8_watch_enabled":
                value = bool(value)
            elif key == "ocr_engine":
                value = paddle_ocr.normalize_engine(value)
            elif isinstance(value, bool):
                value = bool(value)
            clean[key] = value
        self.store.update_settings(clean)
        if "nickname" in clean:
            # 계정 3칸과 항상 같은 상태를 유지한다 (설정창에서 바꿔도 슬롯에 반영).
            try:
                self.store.remember_account(clean["nickname"])
            except Exception:  # noqa: BLE001 - 계정 동기화 실패가 저장을 막지 않는다
                log.debug("account sync failed", exc_info=True)
        if any(key.startswith("f8_") for key in clean):
            try:
                self.apply_f8_watch()
            except Exception:  # noqa: BLE001 - 감시 토글이 저장을 막지 않는다
                log.debug("f8 watch toggle failed", exc_info=True)
        return self.get_state()

    def save_cloud_config(self, url: str, anon_key: str) -> dict[str, Any]:
        self.store.update_settings({"supabase": {"url": (url or "").strip(), "anon_key": (anon_key or "").strip()}})
        if (url or "").strip() and (anon_key or "").strip():
            try:
                supabase_sync.save_config(url, anon_key)
            except OSError:
                pass
        probe = supabase_sync.probe((url or "").strip(), (anon_key or "").strip()) if url else \
            {"ok": False, "configured": False, "message": "Supabase URL 이 비어 있습니다"}
        return {"ok": True, "probe": probe, "state": self._build_state()}

    def _queue_cloud_backup(self, reason: str = "training") -> dict[str, Any]:
        """저장 직후 백업 — 3초 디바운스로 백그라운드에서 올린다 (화면을 막지 않는다)."""
        if not self.store.settings.get("auto_cloud", True):
            return {"ok": False, "skipped": "자동 백업이 꺼져 있습니다"}
        state = self._cloud_state()
        if not state.get("signed_in"):
            return {"ok": False, "skipped": "클라우드 로그인이 필요합니다"}
        import threading as _threading

        lock = getattr(self, "_cloud_push_lock", None)
        if lock is None:
            lock = self._cloud_push_lock = _threading.Lock()

        def _run() -> None:
            time.sleep(3.0)
            with lock:
                try:
                    self.cloud_auto_sync(reason)
                except Exception:  # noqa: BLE001
                    log.debug("cloud backup after save failed", exc_info=True)

        _threading.Thread(target=_run, daemon=True, name="sa-cloud-save").start()
        return {"ok": True, "queued": True, "reason": reason}

    _queue_cloud_backup._serializable = False  # type: ignore[attr-defined]

    def open_external(self, url: str) -> dict[str, Any]:
        return winutil.open_target(url)

    def open_data_folder(self) -> dict[str, Any]:
        return winutil.open_folder(str(paths.data_dir()))

    # ------------------------------------------------------------ NEXON
    def _client(self, api_key: str | None = None, *, force: bool = False) -> nexon.NexonClient:
        """개인 키가 있으면 직접, 없으면 공용 프록시로.  앱 코드에는 키가 없다."""
        key = (api_key if api_key is not None else self.store.settings.get("api_key") or "").strip()
        if key and self._looks_masked(key):
            key = ""
        if api_key:
            self.store.update_settings({"api_key": key})
        # v2.2.11 — 조회 중지(✕)를 넥슨 호출 단위까지 전달한다 (토큰 없는 호출은 항상 False)
        return nexon.NexonClient(key, progress=self._progress, force=force,
                                 cancel=self._task_cancelled)

    def _usage_bump(self, client: Any = None, before: int = 0) -> None:
        """넥슨 API 조회 1동작을 로그인 사용자의 사용량으로 기록한다 (v2.2.9).

        ``before`` 부터 지금까지의 넥슨 호출 수를 보낸다.  로그인 전이면 보내지 않고,
        네트워크·서버 실패는 조용히 무시한다(백그라운드).  조회 속도에 영향이 없다.
        """
        try:
            calls = int(getattr(client, "calls", 0) or 0) - int(before or 0)
        except Exception:  # noqa: BLE001
            calls = 0
        count = max(1, min(calls if calls > 0 else 1, api_usage.MAX_PER_BUMP))
        try:
            api_usage.bump(self.store, count,
                           token_factory=lambda: self.account.token()[0],
                           client_factory=self.account.client)
        except Exception:  # noqa: BLE001 - 집계 실패가 조회를 막지 않는다
            log.debug("api usage bump failed", exc_info=True)

    # v2.2.2 — 닉네임 입력창 공통 규칙.  본인 등록(온보딩·설정·홈 연결) · 타인 조회 ·
    # 순위표 추가 · 듀오/스카우팅/비교 — 어디에 붙여넣어도 병영수첩 주소
    # (`barracks.sa.nexon.com/{...SA}/detail` · `https://barracks.sa.nexon.com/...`)를
    # 같은 방식으로 읽어 닉네임으로 바꾼 뒤 처리한다.
    NICK_INPUT_HINT = "닉네임 또는 병영수첩 주소(barracks.sa.nexon.com/…)"

    @staticmethod
    def _looks_like_url(text: str) -> bool:
        raw = str(text or "").strip().lower()
        return "://" in raw or raw.startswith("barracks.") or raw.startswith("www.") or "sa.nexon.com" in raw

    # ------------------------------------------------------------ v2.2.9 · 병영주소 보관
    PENDING_SN_KEY = "barracks_pending"
    # v2.2.9 점검 — 보관값은 30분만 유효하다.  하루 전 주소가 다음 가입에 붙는 일을 막고,
    #   실패·취소한 가입 시도도 바로 지운다.  남의 주소를 주울 수 있는 창을 좁힌다.
    PENDING_SN_TTL = 30 * 60

    def _remember_pending_sn(self, sn: str, url: str = "") -> dict[str, Any]:
        """닉네임을 읽지 못한 병영수첩 주소(…SA)를 잃지 않게 저장해 둔다 (v2.2.9).

        병영수첩이 403 으로 막히면 URL 에서 닉네임을 얻을 수 없다.  그래도 주소는
        버리지 않고, 사용자가 이어서 인게임 닉네임을 입력하면 그 주소에 연결한다.
        """
        clean = barracks_mod.parse_sn(sn) or str(sn or "").strip().upper()
        if not clean:
            return {}
        row = {"sn": clean, "url": str(url or "").strip() or barracks_mod.profile_url(clean),
               "at": now_iso()}
        try:
            self.store.data[self.PENDING_SN_KEY] = row
            self._barracks_resolver().remember_url(row["url"], clean)
            self.store.save()
        except Exception:  # noqa: BLE001 - 보관 실패가 입력을 막지 않는다
            log.debug("pending barracks save failed", exc_info=True)
        return row

    def _pending_sn(self) -> dict[str, Any]:
        """보관한 병영주소 — 30분이 지났으면 지우고 빈 값 (v2.2.9 점검)."""
        try:
            row = self.store.data.get(self.PENDING_SN_KEY) or {}
        except Exception:  # noqa: BLE001
            return {}
        if not isinstance(row, dict) or not row.get("sn"):
            return {}
        if self._pending_expired(row):
            self._clear_pending_sn()
            return {}
        return dict(row)

    def _pending_expired(self, row: dict[str, Any]) -> bool:
        raw = str(row.get("at") or "").strip()
        if not raw:
            return True
        try:
            when = _dt.datetime.fromisoformat(raw)
        except ValueError:
            return True
        if when.tzinfo is None:
            when = when.astimezone()
        age = (_dt.datetime.now().astimezone() - when).total_seconds()
        return age > self.PENDING_SN_TTL or age < -60

    def _clear_pending_sn(self) -> None:
        try:
            if self.store.data.pop(self.PENDING_SN_KEY, None) is not None:
                self.store.save()
        except Exception:  # noqa: BLE001
            log.debug("pending barracks clear failed", exc_info=True)

    def clear_pending_barracks(self) -> dict[str, Any]:
        """가입 탭을 떠나거나 취소할 때 보관한 병영주소를 지운다 (v2.2.9 점검 · UI)."""
        self._clear_pending_sn()
        return self._ok()

    def _link_pending_sn(self, real: str) -> tuple[str, dict[str, Any]]:
        """보관한 병영주소를 ``real`` 닉네임에 연결한다 (v2.2.9 점검).

        보관 주소의 닉네임을 읽을 수 있으면(403 차단이 아님) **입력한 닉네임과 같을 때만**
        연결한다 — 남의 병영주소를 내 계정에 붙이지 않기 위해서다.  돌려주는 두 번째
        값은 화면에 남길 표시(`pending_linked`/`pending_skipped`).
        """
        pending = self._pending_sn()
        sn = str(pending.get("sn") or "")
        if not sn or not str(real or "").strip():
            return "", {}
        owner = ""
        try:
            row = self._barracks_resolver().lookup_sn(sn)
            owner = str((row or {}).get("nickname") or "").strip()
        except Exception:  # noqa: BLE001 - 못 읽으면(403 등) 입력한 닉네임을 믿는다
            owner = ""
        if owner and party_lobby.nick_key(owner) != party_lobby.nick_key(real):
            self._clear_pending_sn()
            log.info("pending barracks skipped · owner=%s input=%s", owner, real)
            return "", {"pending_skipped": True, "pending_owner": owner, "pending_sn": sn}
        try:
            self._barracks_resolver().link(real, sn)
        except Exception:  # noqa: BLE001 - 연결 실패가 닉네임 등록을 막지 않는다
            log.debug("pending barracks link failed", exc_info=True)
            self._clear_pending_sn()
            return "", {"pending_skipped": True, "pending_sn": sn}
        self._clear_pending_sn()
        return f"병영수첩 주소로 연결 · {sn}", {"pending_linked": sn}

    def _nick_from_input(self, text: Any, *, field: str = "닉네임",
                         allow_empty: bool = False) -> tuple[str, str]:
        """입력창 값 → (닉네임, 비고).  닉네임 · 병영수첩 주소 · ouid · URL 모두 받는다."""
        raw = str(text or "").strip().strip("\"'").strip()
        if not raw:
            if allow_empty:
                return "", ""
            raise ValueError(f"{field}을 입력해 주세요")
        target = v140.normalize_target(raw)
        if v140.is_sn(target):
            row = self._barracks_resolver().lookup_sn(target)
            nick = str((row or {}).get("nickname") or "").strip()
            if not nick:
                # v2.2.9 — 차단(403)이면 이유를 그대로 알린다.  주소 보관은 '내 닉네임'
                #   경로(connect_nickname · auth_signup)에서만 한다 — 타인 조회 주소를
                #   내 병영주소로 잘못 엮지 않기 위해서다.
                raise ValueError(str((row or {}).get("reason") or barracks_mod.BLOCKED_HINT))
            return nick[:12], f"병영수첩 주소로 연결 · {target}"
        if v140.is_ouid(target):
            try:
                nick = str(self._client(force=True).user_name_of(target) or "").strip()
            except Exception:  # noqa: BLE001 - 못 읽으면 아래에서 안내
                nick = ""
            if not nick:
                raise ValueError("이 병영수첩 주소의 닉네임을 읽지 못했습니다 · 닉네임을 직접 입력해 주세요")
            return nick[:12], f"병영수첩 주소로 연결 · {target}"
        if self._looks_like_url(raw):
            raise ValueError("병영수첩 프로필 주소에서 ID(…SA)를 찾지 못했습니다 · "
                             "본인 병영수첩 주소를 그대로 붙여넣어 주세요")
        return target[:12], ""

    def _nicks_from_inputs(self, text: Any, limit: int = 6) -> list[str]:
        """여러 명 입력(줄바꿈·쉼표·공백) → 닉네임 목록.  병영수첩 주소도 섞어 쓸 수 있다."""
        out: list[str] = []
        for target in v140.split_targets(text, limit=max(1, int(limit))):
            if v140.is_sn(target) or v140.is_ouid(target):
                try:
                    name = self._nick_from_input(target)[0]
                except Exception:  # noqa: BLE001 - 한 명 실패가 나머지를 막지 않는다
                    continue
            else:
                name = target[:12]
            if name and name not in out:
                out.append(name)
        return out[:max(1, int(limit))]

    def _resolve_inputs(self, nickname: str | None, api_key: str | None) -> tuple[str, str | None]:
        """화면 입력값을 우선 쓰고, 저장된 값으로 채운 뒤 함께 저장한다."""
        nick = (self._nick_from_input(nickname, field="서든어택 닉네임", allow_empty=True)[0]
                if str(nickname or "").strip() else "")
        key = (api_key or "").strip()
        if key and self._looks_masked(key):
            key = ""
        saved_nick = (self.store.settings.get("nickname") or "").strip()
        patch: dict[str, Any] = {}
        if nick and nick != saved_nick:
            patch["nickname"] = nick
        if key:
            patch["api_key"] = key
            self.store.update_settings({"api_key": key})
        elif patch:
            self.store.update_settings(patch)
        if not nick:
            nick = saved_nick
        if not nick:
            raise ValueError("서든어택 닉네임을 입력해 주세요")
        return nick, key or None

    def _cancelled_result(self) -> dict[str, Any]:
        """사용자가 중지한 조회의 응답 — 화면은 이 값을 받고 아무 것도 반영하지 않는다."""
        return {"ok": False, "cancelled": True, "message": "조회를 중지했습니다"}

    _cancelled_result._serializable = False  # type: ignore[attr-defined]

    def fetch_barracks(self, nickname: str | None = None, api_key: str | None = None,
                       task: Any = None) -> dict[str, Any]:
        """내 병영수첩 최신화 — 화면에 입력된 닉네임/키도 그대로 받아 쓴다."""
        event, token = self._task_begin(task)
        try:
            # v2.2.11 — 화면이 먼저 ✕ (취소 예정) — 넥슨 호출 없이 바로 돌려준다.
            if event.is_set():
                return self._cancelled_result()
            nick, key = self._resolve_inputs(nickname, api_key)
            client = self._client(key, force=True)
            before_calls = int(getattr(client, "calls", 0) or 0)
            barracks = nexon.build_barracks(client, nick, progress=self._progress)
            self.store.update_settings({"nickname": barracks["nickname"]})
            self.store.barracks_cache()[barracks["nickname"]] = barracks
            self.store.add_barracks_snapshot(barracks)
            try:
                self.store.merge_play_days(barracks.get("matches") or [])
            except Exception:  # noqa: BLE001
                log.debug("play days merge failed after fetch", exc_info=True)
            self.store.save()
            member = self._member_from_barracks(barracks)
            self._upsert_member(member)
            # v2.2.4 — 설정 문구("전적을 불러올 때마다 클라우드에 백업")와 실제 동작을 맞춘다.
            #   예전에는 디바운스 함수만 있고 아무도 부르지 않아 시작·30분·종료 때만 올라았다.
            try:
                self._queue_cloud_backup("barracks")
            except Exception:  # noqa: BLE001 - 백업 예약이 최신화를 막지 않는다
                log.debug("cloud backup after barracks failed", exc_info=True)
            # v1.5.0 — 병영수첩 실제 주소(user_nexon_sn·클랜 ID·프로필 사진)도 함께 연결.
            # 사이트가 막혀 있으면 조용히 넘어간다 (최신화 자체는 성공).
            try:
                if not (self.store.barracks_ids().get(str(barracks["nickname"]).lower()) or {}).get("sn"):
                    self._barracks_resolver().lookup(barracks["nickname"])
            except Exception:  # noqa: BLE001
                log.debug("barracks link resolve skipped", exc_info=True)
            # v1.0.1 — 닉네임을 늦게 연결해도 65초 자동 최신화가 돌게 한다 (이미 돌고 있으면 무시)
            try:
                self.start_match_auto_refresh()
            except Exception:  # noqa: BLE001
                log.debug("match auto refresh not started", exc_info=True)
            # v2.2.9 — 로그인 사용자의 넥슨 호출 수를 기록한다 (백그라운드 · 실패 무시)
            self._usage_bump(client, before_calls)
            return {"ok": True, "barracks": barracks, "state": self._build_state(),
                    "calls": client.calls, "cache": client.cache_stats(),
                    "message": f"{barracks['nickname']} 최신화 완료"}
        except nexon.Cancelled:
            log.info("fetch_barracks · 사용자가 중지 (닉네임=%s)", (nickname or "").strip() or "-")
            return self._cancelled_result()
        except Exception as exc:  # noqa: BLE001
            if self._task_cancelled():
                return self._cancelled_result()
            return self._err(exc)
        finally:
            self._task_end(event, token)

    def search_user(self, nickname: str, api_key: str | None = None,
                    task: Any = None) -> dict[str, Any]:
        """닉네임 검색 1단계 — 가볍게 존재 여부와 기본 정보만 확인한다."""
        event, token = self._task_begin(task)
        try:
            if event.is_set():          # v2.2.11 — 화면이 먼저 ✕
                return self._cancelled_result()
            # v2.2.2 — 닉네임 · 병영수첩 주소를 어디에 붙여넣어도 닉네임으로 바꿔 조회
            nick = self._nick_from_input(nickname, field="검색할 서든어택 닉네임")[0]
            if not nick:
                raise ValueError("검색할 서든어택 닉네임을 입력해 주세요")
            key = (api_key or "").strip()
            if key and self._looks_masked(key):
                key = ""
            client = self._client(key or None, force=True)
            try:
                ouid = nick if v140.is_ouid(nick) else client.resolve_ouid(nick)
            except nexon.NexonError as exc:
                if getattr(exc, "quota", False) or "한도" in str(exc):
                    return self._err(exc)
                return {"ok": True, "found": False, "query": nick,
                        "message": f"'{nick}' 조회 결과 없음"}
            basic = client.user_basic(ouid)
            rank = client.user_rank(ouid)
            tier = client.user_tier(ouid)
            solo = int(tier.get("solo_rank_match_score") or 0)
            party = int(tier.get("party_rank_match_score") or 0)
            return {
                "ok": True, "found": True, "query": nick,
                "user": {
                    "name": basic.get("user_name") or nick,
                    "ouid": ouid,
                    "clan": basic.get("clan_name") or "-",
                    "created": str(basic.get("user_date_create") or "")[:10].replace("-", "."),
                    "manner": basic.get("manner_grade") or "-",
                    "grade": rank.get("grade") or "-",
                    "grade_ranking": rank.get("grade_ranking"),
                    "solo": solo,
                    "party": party,
                    "solo_tier": nexon.kr_tier(tier.get("solo_rank_match_tier")),
                    "party_tier": nexon.kr_tier(tier.get("party_rank_match_tier")),
                },
            }
        except nexon.Cancelled:
            return self._cancelled_result()
        except Exception as exc:  # noqa: BLE001
            if self._task_cancelled():
                return self._cancelled_result()
            return self._err(exc)
        finally:
            self._task_end(event, token)

    def lookup_barracks(self, nickname: str | None = None, ouid: str | None = None,
                        api_key: str | None = None, task: Any = None) -> dict[str, Any]:
        """다른 유저 병영수첩 — 내 data.json 은 건드리지 않는 임시 조회."""
        event, token = self._task_begin(task)
        try:
            if event.is_set():          # v2.2.11 — 화면이 먼저 ✕
                return self._cancelled_result()
            nick = (nickname or "").strip()[:12]
            key = (api_key or "").strip()
            if key and self._looks_masked(key):
                key = ""
            if not ouid and not nick:
                raise ValueError("조회할 닉네임이 없습니다")
            client = self._client(key or None, force=True)
            if ouid:
                basic = client.user_basic(str(ouid).strip())
                nick = str(basic.get("user_name") or "").strip() or nick
            if not nick:
                raise ValueError("해당 ouid 의 닉네임을 찾지 못했습니다")
            barracks = nexon.build_barracks(client, nick, progress=self._progress)
            return {"ok": True, "barracks": barracks, "peek": True, "calls": client.calls}
        except nexon.Cancelled:
            return self._cancelled_result()
        except Exception as exc:  # noqa: BLE001
            if self._task_cancelled():
                return self._cancelled_result()
            return self._err(exc)
        finally:
            self._task_end(event, token)

    def refresh_leaderboard_names(self, force: bool = False) -> dict[str, Any]:
        """순위표 멤버의 **현재 닉네임**만 ouid 로 다시 확인해 목록·메모를 최신화한다.

        v1.0.1 (#9) — 닉네임을 바꾼 친구가 예전 이름으로 남아 있던 문제.
        ouid 가 저장된 멤버는 ``user/basic`` 만 읽어(30분 캐시) 이름·클랜을 갱신하고,
        메모는 바뀐 이름으로 옮긴다.  ouid 가 없으면 닉네임으로 다시 찾는다.
        """
        try:
            members = self._ensure_me(None)
            if not members:
                return {"ok": True, "renamed": [], "message": "순위표가 비어 있습니다"}
            client = self._client(force=force)
            renamed: list[dict[str, Any]] = []
            memos = self.store.memos()
            changed = False
            for i, member in enumerate(members):
                ouid = str(member.get("ouid") or "").strip()
                old = str(member.get("name") or "").strip()
                if not ouid and old:
                    try:
                        ouid = client.resolve_ouid(old)
                        member["ouid"] = ouid
                    except nexon.NexonError:
                        continue
                if not ouid:
                    continue
                try:
                    basic = client.user_basic(ouid)
                except nexon.NexonError:
                    continue
                now_name = str(basic.get("user_name") or "").strip()
                if not now_name or now_name == old:
                    continue
                member["name"] = now_name
                member["renamed_from"] = old
                if basic.get("clan_name"):
                    member["clan"] = basic.get("clan_name")
                members[i] = member
                changed = True
                renamed.append({"from": old, "to": now_name, "ouid": ouid})
                if old in memos:
                    memos[now_name] = memos.pop(old)
                barr = self.store.barracks_cache().pop(old, None)
                if isinstance(barr, dict):
                    barr["nickname"] = now_name
                    self.store.barracks_cache()[now_name] = barr
            if changed:
                self.store.set_leaderboard(members[:20])
                self.store.save()
                self._push_state()
            return {"ok": True, "renamed": renamed, "state": self._build_state(),
                    "message": ("닉네임 변경 " + ", ".join(f"{r['from']} → {r['to']}" for r in renamed[:3]))
                               if renamed else "순위표 닉네임이 최신입니다"}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc, renamed=[])

    def fetch_leaderboard(self, nicknames: list[str] | None = None, api_key: str | None = None,
                          depth: int | None = None, task: Any = None) -> dict[str, Any]:
        event, token = self._task_begin(task)
        try:
            if event.is_set():          # v2.2.11 — 화면이 먼저 ✕
                return self._cancelled_result()
            client = self._client(api_key, force=True)
            members = self._ensure_me(None)
            if nicknames:
                wanted = {str(n).strip().lower() for n in nicknames if str(n).strip()}
                members = [m for m in members if str(m.get("name", "")).strip().lower() in wanted] or members
            if not members:
                raise ValueError("순위표에 등록된 닉네임이 없습니다")
            rows = nexon.build_leaderboard(client, members[:20], progress=self._progress,
                                           depth=nexon.DETAIL_DEPTH if depth is None else int(depth))
            renamed = [r for r in rows if r.get("renamed_from")]
            self.store.set_leaderboard([{**r} for r in rows[:20]])
            message = f"{len(rows)}명 전적 일괄 갱신 완료"
            if renamed:
                message += " · 닉변 " + ", ".join(f"{r['renamed_from']} → {r['name']}" for r in renamed[:3])
            return {"ok": True, "members": rows, "renamed": renamed, "message": message,
                    "state": self._build_state()}
        except nexon.Cancelled:
            return self._cancelled_result()
        except Exception as exc:  # noqa: BLE001
            if self._task_cancelled():
                return self._cancelled_result()
            return self._err(exc)
        finally:
            self._task_end(event, token)

    def add_leaderboard_member(self, nickname: str, depth: int = 0, ouid: str | None = None) -> dict[str, Any]:
        try:
            # v2.2.2 — 닉네임 · 병영수첩 주소를 모두 받아 닉네임으로 등록
            name, _note = self._nick_from_input(nickname, field="닉네임", allow_empty=bool(ouid))
            ouid = str(ouid or "").strip() or None
            if not name and not ouid:
                raise ValueError("닉네임을 입력해 주세요")
            members = self._ensure_me(None)
            if len(members) >= 20:
                raise ValueError("20명이 가득 찼습니다 · 한 명을 삭제한 뒤 등록해 주세요")
            if any((m.get("ouid") and m.get("ouid") == ouid) or str(m.get("name", "")).lower() == name.lower()
                   for m in members):
                raise ValueError("이미 등록된 닉네임입니다")
            client = self._client(force=True)
            row = nexon.fetch_member(client, name, ouid=ouid, depth=int(depth), progress=self._progress)
            if not row.get("ok"):
                raise ValueError(row.get("error") or "전적을 불러오지 못했습니다")
            members.append(row)
            self.store.set_leaderboard(members)
            return {"ok": True, "member": row, "state": self._build_state(),
                    "message": f"'{row['name']}' 순위표에 추가했습니다"}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    def remove_leaderboard_member(self, nickname: str) -> dict[str, Any]:
        members = self._ensure_me(None)
        removed = [m for m in members if str(m.get("name", "")).lower() == str(nickname).lower() and not m.get("me")]
        if not removed:
            return self._err("삭제할 수 없는 항목입니다 (본인 행은 고정)")
        self.store.set_leaderboard([m for m in members if m not in removed])
        return {"ok": True, "state": self._build_state(), "message": f"'{nickname}' 삭제됨"}

    def set_leaderboard_order(self, names: list[str]) -> dict[str, Any]:
        members = self._ensure_me(None)
        index = {str(n).lower(): i for i, n in enumerate(names)}
        members.sort(key=lambda m: index.get(str(m.get("name", "")).lower(), 99))
        self.store.set_leaderboard(members)
        return {"ok": True, "state": self._build_state()}

    def _member_from_barracks(self, barracks: dict[str, Any]) -> dict[str, Any]:
        st = barracks.get("stats") or {}
        tier = barracks.get("tier") or {}
        rec = barracks.get("recent") or {}
        return {
            "name": barracks["nickname"], "ouid": barracks.get("ouid"), "me": True,
            "clan": (barracks.get("basic") or {}).get("clan") or "리드",
            "weapon": "sniper" if float(rec.get("sniper") or 0) >= float(rec.get("assault") or 0) else "rifle",
            "solo": int((tier.get("solo") or {}).get("rp") or 0),
            "party": int((tier.get("party") or {}).get("rp") or 0) or None,
            "kd": st.get("kd"), "dmg": st.get("dmg"), "win": st.get("win"),
            "solo_tier": (tier.get("solo") or {}).get("name"),
            "party_tier": (tier.get("party") or {}).get("name"),
            "updated_at": barracks.get("updated_at"),
        }

    def _upsert_member(self, member: dict[str, Any]) -> None:
        """내 행은 ouid/닉네임이 같으면 갱신, 아니면 맨 앞에 넣는다."""
        members = self._ensure_me(None)
        for i, m in enumerate(members):
            same_ouid = bool(member.get("ouid")) and m.get("ouid") == member.get("ouid")
            same_name = str(m.get("name", "")).lower() == str(member.get("name", "")).lower()
            if same_ouid or same_name or m.get("me"):
                members[i] = {**m, **member, "me": True}
                break
        else:
            members.insert(0, {**member, "me": True})
        self.store.set_leaderboard(members[:20])

    # ------------------------------------------------------------ v1.3.1 · 메모 · 폴더
    def save_member_memo(self, nickname: str, text: str) -> dict[str, Any]:
        """친구 순위표 우클릭 메모 저장 — 닉네임 옆 아이콘으로 다시 본다."""
        try:
            self.store.set_memo(nickname, text)
            body = str(text or "").strip()
            return self._ok(state=self._build_state(), memos=dict(self.store.memos()),
                            message=(f"메모를 저장했습니다 · {nickname}" if body else f"메모를 지웠습니다 · {nickname}"))
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    def open_barracks_page(self, ouid: str | None = None, nickname: str | None = None) -> dict[str, Any]:
        """서든 병영수첩 홈페이지를 기본 브라우저로 연다 (v1.5.0 · user_nexon_sn 사용)."""
        nick = "" if str(nickname or "").strip() in ("내", "me", "ME") else str(nickname or "").strip()
        nick = nick or (self.store.settings.get("nickname") or "").strip()
        target = str(ouid or "").strip()
        sn = barracks_mod.parse_sn(target) or barracks_mod.parse_sn(nick)
        if not sn and nick:
            sn = str((self.store.barracks_ids().get(nick.lower()) or {}).get("sn") or "")
        if not sn and target and not barracks_mod.parse_sn(target):
            # ouid(32자 hex)로는 병영수첩 주소를 만들 수 없다 — 저장된 링크만 쓴다
            cached = self.store.barracks_cache().get(nick, {})
            real = str((cached or {}).get("nickname") or nick)
            sn = str((self.store.barracks_ids().get(real.lower()) or {}).get("sn") or "")
        if not sn:
            lookup = self._barracks_resolver().lookup(nick) if nick else {}
            sn = str((lookup or {}).get("sn") or "")
        if not sn:
            # 마지막 수단 — 병영수첩 검색 페이지 (엉뚱한 주소보다 낫다)
            url = barracks_mod.search_page()
            result = winutil.open_target(url)
            result.setdefault("url", url)
            result.setdefault("message", "병영수첩 주소를 찾지 못해 검색 페이지를 열었습니다")
            return result
        url = barracks_mod.profile_url(sn)
        result = winutil.open_target(url)
        result.setdefault("url", url)
        return result

    def open_clan_page(self, ouid: str | None = None, nickname: str | None = None) -> dict[str, Any]:
        """클랜명 클릭 → 클랜 홈페이지 (v1.5.0 · 실제 clan_id 사용)."""
        nick = str(nickname or "").strip() or (self.store.settings.get("nickname") or "").strip()
        row = self.store.barracks_ids().get(nick.lower()) or {}
        clan_id = str(row.get("clan_id") or "")
        if not clan_id and nick:
            lookup = self._barracks_resolver().lookup(nick)
            clan_id = str((lookup or {}).get("clan_id") or "")
        if not clan_id:
            return {"ok": False, "message": "클랜 주소를 찾지 못했습니다 · 병영수첩을 한 번 최신화해 주세요"}
        url = barracks_mod.clan_url(clan_id)
        result = winutil.open_target(url)
        result.setdefault("url", url)
        return result

    # ============================================================ v1.5.0
    def _barracks_resolver(self) -> barracks_mod.Resolver:
        return barracks_mod.Resolver(self.store.barracks_ids(), save=self.store.save)

    def _barracks_links(self, barracks: dict[str, Any] | None = None) -> dict[str, Any]:
        nick = ((barracks or {}).get("nickname") or self.store.settings.get("nickname") or "").strip()
        row = self.store.barracks_ids().get(nick.lower()) or {}
        sn = str(row.get("sn") or "")
        return {
            "nickname": nick, "sn": sn,
            "profile": barracks_mod.profile_url(sn) if sn else "",
            "match": barracks_mod.profile_url(sn, "match") if sn else "",
            "clan_id": str(row.get("clan_id") or ""),
            "clan_url": barracks_mod.clan_url(row.get("clan_id") or ""),
            "photo": str(row.get("photo") or ""),
            "known": bool(sn), "source": str(row.get("source") or ""),
        }

    def resolve_barracks(self, nickname: str = "", refresh: bool = False) -> dict[str, Any]:
        """닉네임 → user_nexon_sn·클랜 ID·프로필 사진 (#8 · #10)."""
        try:
            nick = str(nickname or "").strip() or (self.store.settings.get("nickname") or "").strip()
            if not nick:
                raise ValueError("닉네임을 먼저 저장해 주세요")
            row = self._barracks_resolver().lookup(nick, refresh=bool(refresh))
            return {"ok": bool(row.get("ok")), **row, "links": self._barracks_links(),
                    "state": self._build_state(),
                    "message": (f"병영수첩 연결 · {row.get('sn')}" if row.get("ok")
                                else row.get("reason") or "병영수첩 주소를 찾지 못했서요")}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    def link_barracks_url(self, text: str = "") -> dict[str, Any]:
        """사용자가 붙여넣은 `/{id}/detail` URL → 닉네임 역조회 후 연결 (#13)."""
        try:
            sn = barracks_mod.parse_sn(text)
            if not sn:
                raise ValueError("병영수첩 주소에서 ID(…SA)를 찾지 못했습니다")
            row = self._barracks_resolver().lookup_sn(sn)
            if row.get("ok"):
                return {"ok": True, **row, "links": self._barracks_links(), "state": self._build_state(),
                        "message": f"병영수첩 연결 · {row.get('nickname')} ({row.get('sn')})"}
            # 역조회가 막혔어도 ID 는 저장해 둔다 — 버튼은 실제 주소를 연다
            self._barracks_resolver().remember_url(text)
            return {"ok": False, "sn": sn, "profile": barracks_mod.profile_url(sn),
                    "message": row.get("reason") or "ID 는 저장했지만 닉네임을 읽지 못했서요",
                    "state": self._build_state()}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    def connect_nickname(self, text: str = "") -> dict[str, Any]:
        """홈에서 한 번에 내 서든 닉네임 연결 — 닉네임 · 병영수첩 주소 · ouid 모두 (#10).

        v1.0.1 — 설정에 들어가지 않고도 홈 팝업에서 연결할 수 있게 한 경로다.
        병영수첩 주소(…SA)는 역조회로 닉네임을 얻고, 닉네임을 바꾼 직후 역조회가
        막히면 ID 만 저장해 두고 닉네임 입력을 다시 받는다.
        """
        try:
            raw = str(text or "").strip().strip("\"'")
            if not raw:
                raise ValueError("서든 닉네임 또는 병영수첩 주소를 입력해 주세요")
            sn = barracks_mod.parse_sn(raw)
            ouid = ""
            nick = ""
            note = ""
            if sn:
                row = self._barracks_resolver().lookup_sn(sn)
                nick = str((row or {}).get("nickname") or "").strip()
                if not nick:
                    # v2.2.9 — 역조회가 막혀도(403 차단) 주소는 저장해 두고, 인게임 닉네임을
                    #   함께 받아 **그 주소에 연결**한다.  주소가 날아가지 않는다.
                    self._remember_pending_sn(sn, raw)
                    reason = str((row or {}).get("reason") or barracks_mod.BLOCKED_HINT)
                    return {"ok": False, "need_nick": True, "blocked": bool((row or {}).get("blocked")),
                            "sn": sn, "message": reason}
                note = f"병영수첩 주소로 연결 · {sn}"
            else:
                target = v140.normalize_target(raw)
                if v140.is_ouid(target):
                    ouid = target
                    nick = self._client(force=True).user_name_of(ouid) or ""
                    if not nick:
                        raise ValueError("이 ID 의 닉네임을 읽지 못했습니다 · 닉네임을 직접 입력해 주세요")
                else:
                    nick = target
            nick = nick[:12]
            check = self.search_user(nick)
            if not check.get("ok"):
                return {**check, "need_nick": True}
            if not check.get("found"):
                return {"ok": False, "need_nick": True, "not_found": True,
                        "message": f"'{nick}' 닉네임을 찾지 못했습니다 · 철자를 확인해 주세요"}
            real = str(((check.get("user") or {}).get("name")) or nick)
            # v2.2.9 — 앞서 병영수첩 주소만 받아 두었으면 이번 닉네임에 연결한다.
            #   v2.2.9 점검 — 보관값은 30분만 유효하고, 주인을 읽을 수 있으면 같은 닉네임일
            #   때만 붙인다(_link_pending_sn).
            extra: dict[str, Any] = {}
            if not sn:
                pending_note, extra = self._link_pending_sn(real)
                note = note or pending_note
            else:
                # 직접 받은 주소를 연결했으면 예전에 보관한 주소는 더 쓸 일이 없다.
                self._clear_pending_sn()
            result = self.fetch_barracks(real)
            if not result.get("ok"):
                return {**result, "need_nick": True, **extra}
            message = f"{real} 연결 완료" + (f" · {note}" if note else "")
            if extra.get("pending_skipped"):
                message += " · 다른 닉네임의 병영주소는 연결하지 않았습니다"
            return {**result, "nickname": real, "message": message, "source": (note or "닉네임"),
                    **extra}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    def party_map_plan(self, names: Any = None, refresh: bool = False) -> dict[str, Any]:
        """파티랭크 5인 맵 밴·픽 추천 — 파티원 맵별 전적 합산 (v1.5.0)."""
        try:
            guard = self._account_guard("mapban")
            if guard:
                return guard
            cache = self.store.barracks_cache()
            my_nick = (self.store.settings.get("nickname") or "").strip()
            # v2.2.2 — 파티원 칸도 닉네임 · 병영수첩 주소를 같이 받는다
            wanted = self._nicks_from_inputs(names, limit=5) if names else []
            if wanted:
                selected = wanted
            else:
                selected = [my_nick] + [str(m.get("name") or "") for m in self.store.leaderboard()
                                       if not m.get("me")]
                selected = [n for n in dict.fromkeys(n.strip() for n in selected if n.strip())][:5]
            if not selected:
                raise ValueError("파티원 닉네임을 입력하거나 순위표에 멤버를 먼저 등록해 주세요")
            stored = self.store.data.setdefault("party_maps", {})
            entries: list[dict[str, Any]] = []
            fetched: list[str] = []
            client = None
            for name in selected[:5]:
                key = name.lower()
                barracks = cache.get(name) or next(
                    (b for b in cache.values() if str((b or {}).get("nickname") or "").lower() == key), None)
                maps = (barracks or {}).get("maps") or []
                source = "cache"
                if not maps:
                    hit = stored.get(key) or {}
                    maps = hit.get("maps") or []
                    source = "saved" if maps else "none"
                if (not maps or refresh) and v140.normalize_target(name):
                    try:
                        client = client or self._client()
                        nick = name if not (v140.is_ouid(name) or v140.is_sn(name)) else client.user_name_of(name)
                        ouid = name if v140.is_ouid(name) else None
                        target = nick or name
                        if not ouid:
                            ouid = client.resolve_ouid(target)
                        rows = client.recent_matches(ouid, 20)
                        details = [client.match_detail(m.get("match_id")) for m in rows[:20]]
                        agg = nexon.aggregate(rows, details, target)
                        maps = agg.get("maps") or []
                        if maps:
                            source = "live"
                            stored[key] = {"at": now_iso(), "name": target, "maps": maps}
                            fetched.append(target if target not in fetched else target)
                    except Exception as exc:  # noqa: BLE001 - 한 명 실패가 나머지를 막지 않는다
                        log.debug("party maps · %s failed: %s", name, exc)
                        source = source if maps else "error"
                entries.append({"name": name, "maps": maps, "source": source})
            if fetched:
                self.store.save()
            plan = v150.party_map_plan(entries)
            plan["members_detail"] = [{"name": e["name"], "maps": len(e["maps"]), "source": e["source"]}
                                       for e in entries]
            plan["calls"] = int(getattr(client, "calls", 0)) if client else 0
            plan["refreshed"] = fetched
            return {"ok": bool(plan.get("available")), **plan,
                    "message": plan.get("headline") or plan.get("reason") or ""}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc, picks=[], bans=[], maps=[], members=[])

    def copy_text(self, text: str = "") -> dict[str, Any]:
        """클립보드 복사 — 내전 팀 결과 등."""
        return winutil.copy_text(text)

    # ---------------------------------------------------------- 클라우드 자동 백업
    def cloud_auto_sync(self, reason: str = "periodic", *,
                        timeout: float | None = None) -> dict[str, Any]:
        """30분 주기 · 앱 시작/종료 자동 백업 (#17).

        ``timeout`` 을 주면 그 시간 안에 끝난 백업만 반영하고 돌아온다 —
        종료할 때 네트워크가 느려도 창이 붙잡히지 않게 하기 위한 것.
        """
        if timeout is not None:
            limit = max(0.2, float(timeout))
            box: dict[str, Any] = {}
            import threading as _threading

            def _bounded() -> None:
                try:
                    box["result"] = self.cloud_auto_sync(reason)
                except Exception as exc:  # noqa: BLE001
                    box["result"] = {"ok": False, "message": str(exc)}

            worker = _threading.Thread(target=_bounded, daemon=True, name="sa-cloud-exit")
            worker.start()
            worker.join(limit)
            if worker.is_alive():
                return {"ok": False, "reason": reason,
                        "skipped": f"종료 시간 초과({limit:.1f}s) · 다음 실행에서 백업"}
            return box.get("result") or {"ok": False, "reason": reason, "skipped": "백업 결과 없음"}
        try:
            if not self.store.settings.get("auto_cloud", True):
                return {"ok": False, "skipped": "자동 백업이 꺼져 있습니다"}
            if not self._cloud_state().get("signed_in"):
                return {"ok": False, "skipped": "클라우드 로그인이 필요합니다"}
            with self._cloud_lock():
                # v2.1.5 — 이번 실행의 첫 동기화가 끝나기 전에는 올리지 않는다
                first: dict[str, Any] | None = None
                if not self._cloud_synced().is_set():
                    first = self.cloud_first_sync(reason)
                    if not first.get("ok"):
                        return {"ok": False, "reason": reason,
                                "skipped": first.get("message") or "클라우드 기록 확인에 실패해 올리지 않았습니다",
                                "check": first}
                if first is not None and first.get("mode") in ("pull", "keep"):
                    result = {"ok": True, "message": first.get("message") or "☁️ 클라우드 기록을 내려받았습니다"}
                else:
                    result = self.cloud_push()
                state = self.store.cloud_auto()
                state["last_at"] = now_iso()
                state["last_reason"] = reason
                self.store.save()
                return {"ok": bool(result.get("ok")), "reason": reason,
                        "message": result.get("message") or "",
                        "skipped": result.get("skipped"),
                        "at": state["last_at"]}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    def start_cloud_auto(self) -> None:
        """앱 시작 시 1회 + 30분 주기 자동 동기화 스레드."""
        import threading

        if self._cloud_thread and self._cloud_thread.is_alive():
            return
        self._cloud_stop.clear()

        def loop() -> None:
            self.cloud_auto_sync("start")
            while not self._cloud_stop.wait(30 * 60):
                self.cloud_auto_sync("periodic")

        self._cloud_thread = threading.Thread(target=loop, name="sa-cloud-auto", daemon=True)
        self._cloud_thread.start()

    start_cloud_auto._serializable = False  # type: ignore[attr-defined]

    def shutdown(self, reason: str = "exit", *, cloud_timeout: float | None = None) -> dict[str, Any]:
        """앱 종료 직전 — 자동 백업 1회 + 감시 정지 (두 번 불러도 한 번만).

        ``cloud_timeout`` 을 주면 그 시간까지만 백업을 기다린다 — 종료 버튼이
        네트워크를 기다리며 멈추지 않게 한다.  이미 정리했으면 즉시 돌아간다.
        """
        out: dict[str, Any] = {}
        lock = getattr(self, "_shutdown_lock", None)
        if lock is not None:
            acquired = lock.acquire(timeout=0.2)
            if not acquired:
                return {"ok": True, "skipped": "종료 정리 중"}
            try:
                if getattr(self, "_shutdown_done", False):
                    return {"ok": True, "skipped": "이미 종료 처리됨"}
                self._shutdown_done = True
            finally:
                lock.release()
        try:
            self._cloud_stop.set()
        except Exception:  # noqa: BLE001
            pass
        try:
            out["cloud"] = self.cloud_auto_sync(reason, timeout=cloud_timeout)
        except Exception:  # noqa: BLE001
            out["cloud"] = {"ok": False}
        try:
            self._match_stop.set()
        except Exception:  # noqa: BLE001
            pass
        # v2.2.6 — 디바운스 중이던 넥슨 디스크 캐시를 마저 쓴다
        try:
            nexon.flush_disk_caches()
        except Exception:  # noqa: BLE001
            log.debug("nexon cache flush failed", exc_info=True)
        # v2.1.5 — 종료 백업을 마친 뒤, '로그인 유지' 가 꺼져 있으면 토큰을 메모리에서도 지운다
        if not self.store.cloud_keep_login():
            try:
                self.store.clear_cloud_tokens()
            except Exception:  # noqa: BLE001
                pass
        return out

    shutdown._serializable = False  # type: ignore[attr-defined]


    # ------------------------------------------------------------ NVIDIA / Windows utils
    def _drs(self) -> nvidia.DrsManager:
        return nvidia.DrsManager()

    def _drs_summary(self) -> dict[str, Any]:
        import time

        if self._drs_state and time.monotonic() - self._drs_state_at < 3:
            return dict(self._drs_state)
        try:
            st = self._drs().state()
        except Exception as exc:  # noqa: BLE001
            st = {"supported": False, "error": str(exc), "backups": [], "modes": {},
                  "mode": None, "game_running": None, "writable": False, "last_backup": None,
                  "drs_exists": False, "drs_dir": "", "missing": [], "accel": None,
                  "needs_admin": False,
                  "stairfix": {"ready": False, "applied": False, "value": None,
                               "label": "확인 실패", "target": "0x00401241", "verified": False}}
        # v2.0.9 — 저장 파일이 깨져 있어도 유틸 상태가 통째로 터지지 않게
        try:
            st["points"] = ((self.store.utils().get("nvidia") or {}).get("points") or [])[:3]
            st["needs_admin"] = bool(st.get("supported") and st.get("drs_exists")
                                     and not st.get("writable"))
        except Exception:  # noqa: BLE001
            log.debug("drs summary · points failed", exc_info=True)
            st.setdefault("points", [])
            st.setdefault("needs_admin", False)
        try:
            pending = nvidia.read_result()
            if pending:
                st["elevated_result"] = pending
        except Exception:  # noqa: BLE001 - 결과 파일 손상은 무시
            log.debug("drs summary · read_result failed", exc_info=True)
        self._drs_state, self._drs_state_at = st, time.monotonic()
        return dict(st)

    def get_nvidia_state(self) -> dict[str, Any]:
        self._drs_state = None
        return {"ok": True, "utils": self._drs_summary(), "state": self._build_state()}

    def apply_nvidia_profile(self, mode: str, elevate: bool = False) -> dict[str, Any]:
        # v2.0.5 — 화면은 '서든어택 그래픽 최적화' 버튼 하나라 mode='rifle' 만 보낸다.
        # 라플·스나 팩의 suddenattack.exe 값이 같아 예전 이름(sniper)도 그대로 받는다.
        mode = str(mode or "").strip()
        if mode == "alias":
            mode = "stairfix"
        try:
            mgr = self._drs()
            if mode not in nvidia.MODES:
                raise nvidia.DrsError(f"알 수 없는 프로필: {mode}")
            if mode == "stairfix":
                # 그래픽 호환 설정 = 내장된 Drs 패치 로직 (프로필 팩 불필요)
                if not mgr.supported:
                    raise nvidia.DrsError("그래픽 호환 설정은 윈도우 NVIDIA 환경에서만 적용됩니다")
                if not mgr.drs_dir.is_dir():
                    raise nvidia.DrsError(
                        "NVIDIA Drs 폴더를 찾지 못했습니다 · NVIDIA 드라이버 설치 후 한 번 실행해 주세요"
                    )
                if not mgr.stairfix_ready():
                    raise nvidia.DrsError(
                        "Drs DB에서 서든어택(suddenattack.exe) 프로필을 찾지 못했습니다 · "
                        "서든어택을 한 번 실행하면 프로필이 생성됩니다"
                    )
                if elevate:
                    return {"ok": True, **(mgr.elevate_help(mode)), "state": self._build_state()}
                result = mgr.apply_stairfix(force=True)
                self._remember_drs("stairfix", result, label="그래픽 호환 설정 적용 전")
                self._drs_state = None
                return {"ok": True, **result, "state": self._build_state()}
            if not mgr.available_modes().get(mode):
                raise nvidia.DrsError(
                    f"{nvidia.MODES[mode]} 데이터를 읽지 못했습니다 · 앱을 다시 설치해 주세요"
                )
            if elevate:
                return {"ok": True, **(mgr.elevate_help(mode)), "state": self._build_state()}
            result = mgr.apply(mode, force=True)
            self._remember_drs(mode, result, label=f"{nvidia.MODES[mode]} 적용 전")
            self._drs_state = None
            return {"ok": True, **result, "state": self._build_state()}
        except nvidia.DrsError as exc:
            message = str(exc)
            needs_admin = "관리자 권한" in message
            return {"ok": False, "message": message, "needs_admin": needs_admin,
                    "can_elevate": needs_admin, "mode": mode, "state": self._build_state()}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    def wait_elevated_result(self, timeout: float = 30.0) -> dict[str, Any]:
        """관리자 권한으로 다시 적용한 결과 파일을 기다린다.

        v1.3.0 은 UAC 창만 띄우고 결과를 읽지 않아, 권한 상승 경로에서는
        변경 내역이 화면에 전혀 나오지 않았다.  여기서 결과 JSON 을 폴링해
        적용 내역·프로필·체크리스트를 그대로 돌려준다.
        """
        deadline = time.monotonic() + max(5.0, float(timeout or 30.0))
        while time.monotonic() < deadline:
            result = nvidia.read_result()
            if result:
                self._drs_state = None
                if result.get("ok"):
                    self._remember_drs(result.get("mode"), result, label="관리자 권한 적용")
                payload = {**result, "state": self._build_state()}
                return payload
            time.sleep(0.4)
        return {"ok": False, "timeout": True,
                "message": "관리자 권한 적용 결과를 기다리다 시간이 지났습니다 · UAC 창을 승인했는지 확인해 주세요"}

    def toggle_nvidia_alias(self, enabled: bool) -> dict[str, Any]:
        if enabled:
            return self.apply_nvidia_profile("stairfix")
        try:
            latest = self._drs().list_backups()
            if not latest:
                raise nvidia.DrsError("복구 지점이 없습니다 · 먼저 프로필을 적용해 주세요")
            result = self._drs().restore(latest[0]["id"])
            self._remember_drs(None, result, label="그래픽 설정 복구")
            self._drs_state = None
            return {"ok": True, **result, "state": self._build_state()}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc, needs_admin="관리자 권한" in str(exc))

    def restore_nvidia_profile(self, backup_id: str | None = None, elevate: bool = False) -> dict[str, Any]:
        try:
            mgr = self._drs()
            if elevate:
                # UAC 로 다시 실행해 백업을 되돌린다 (결과는 wait_elevated_result 로 받는다)
                return {"ok": True, **(mgr.elevate_help("restore", restore=True)), "state": self._build_state()}
            if backup_id:
                result = mgr.restore(str(backup_id), force=True)
            else:
                result = mgr.restore_latest(force=True)
            self._remember_drs(None, result, label="원래 설정 복구")
            self._drs_state = None
            return {"ok": True, **result, "state": self._build_state()}
        except Exception as exc:  # noqa: BLE001
            message = str(exc)
            needs_admin = "관리자 권한" in message
            return self._err(exc, needs_admin=needs_admin, can_elevate=needs_admin)

    def _remember_drs(self, mode: str | None, result: dict[str, Any], label: str) -> None:
        utils = self.store.utils()
        nv = utils.setdefault("nvidia", {"mode": None, "alias": False, "last_backup": None, "points": []})
        if result.get("ok") and not result.get("unchanged"):
            nv["mode"] = mode
            nv["last_backup"] = result.get("applied_at") or now_iso()
            point = {"at": now_iso(), "label": label, "backup": result.get("backup")}
            points = [p for p in (nv.get("points") or []) if p.get("backup") != point["backup"]]
            nv["points"] = [point, *points][:3]
            changes = result.get("changes") or []
            base_changes = result.get("base_changes") or []
            if changes or base_changes or result.get("profile_items"):
                nv["last_changes"] = {"at": now_iso(), "mode": mode, "label": label,
                                      "rows": changes[:40], "base_rows": base_changes[:40],
                                      "count": len(changes) + len(base_changes),
                                      "files": (result.get("files") or [])[:6],
                                      "profile_items": (result.get("profile_items") or [])[:20],
                                      "checklist": (result.get("checklist") or [])[:8],
                                      "reason": result.get("unchanged_reason") or "",
                                      "message": result.get("message") or ""}
        if mode is None:
            nv["mode"] = None
        nv["alias"] = bool(mode == "stairfix")
        self.store.save()

    def set_mouse_accel(self, enabled: bool) -> dict[str, Any]:
        result = winutil.set_mouse_accel(bool(enabled))
        if result.get("ok"):
            self.store.utils()["accel"] = bool(enabled)
            self.store.save()
        return {**result, "state": self._build_state()}

    def get_mouse_accel(self) -> dict[str, Any]:
        return {"ok": True, "enabled": winutil.get_mouse_accel(), "state": self._build_state()}

    # ------------------------------------------------------------ backup / restore
    def export_backup(self) -> dict[str, Any]:
        try:
            path = self.store.export_backup()
            size = path.stat().st_size
            return {"ok": True, "path": str(path), "size": size,
                    "message": f"💾 내 기록 백업 완료 · {path.name} ({size / 1024:.1f}KB)"}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    def import_backup(self, path: str | None = None) -> dict[str, Any]:
        try:
            target = path
            if not target:
                target = self._ask_open_file()
                if not target:
                    return {"ok": False, "cancelled": True, "message": "파일 선택이 취소되었습니다"}
            data = self.store.import_backup(target)
            return {"ok": True, "path": str(target), "state": self._build_state(),
                    "message": f"📂 기록 불러오기 완료 · 훈련 기록 {len(data.get('records', []))}회 복원"}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    def _ask_open_file(self) -> str | None:
        if not self._win:
            return None
        try:
            import webview

            result = self._win.create_file_dialog(
                webview.OPEN_DIALOG, allow_multiple=False, file_types=("SA LABS 백업 (*.json)", "모든 파일 (*.*)")
            )
        except Exception:  # noqa: BLE001
            return None
        if not result:
            return None
        return result[0] if isinstance(result, (list, tuple)) else str(result)

    # ------------------------------------------------------------ cloud sync
    def cloud_signup(self, email: str, password: str, keep: bool | None = None) -> dict[str, Any]:
        return self._cloud_auth("signup", email, password, keep=keep)

    def cloud_signin(self, email: str, password: str, keep: bool | None = None) -> dict[str, Any]:
        return self._cloud_auth("signin", email, password, keep=keep)

    def _cloud_auth(self, action: str, email: str, password: str,
                    keep: bool | None = None) -> dict[str, Any]:
        try:
            url, key = self._cloud_credentials()
            client = supabase_sync.SupabaseClient(url, key)
            if action == "signup":
                session = client.sign_up(email, password)
                if session.get("needs_confirmation"):
                    return {"ok": True, "needs_confirmation": True, "message": session["message"],
                            "state": self._build_state()}
            else:
                session = client.sign_in(email, password)
            cloud = self.store.cloud()
            self._cloud_reset_session()
            cloud.update({
                "email": session.get("email") or email,
                "user_id": session.get("user_id"),
            })
            # v2.1.5 — '이 PC에서 로그인 유지' 가 꺼져 있으면 토큰을 저장하지 않는다(메모리에만)
            self.store.set_cloud_tokens(session.get("access_token"), session.get("refresh_token"),
                                        keep=keep)
            self.store.update_settings({"cloud_email": email})
            # v2.1.5 — 로그인 직후에는 **먼저 클라우드 기록을 확인**한다.
            #  (예전에는 바로 백업해서 빈 PC 의 빈 기록이 클라우드를 덮어썼다)
            sync = self.cloud_first_sync("signin")
            message = "클라우드 로그인 완료" if action == "signin" else "회원가입 완료 · 로그인되었습니다"
            if sync.get("ok") and sync.get("message"):
                message = f"{message} · {sync['message']}"
            return {"ok": True, "session": {k: session.get(k) for k in ("email", "user_id", "expires_in")},
                    "message": message, "sync": sync,
                    "state": self._build_state()}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    def cloud_signout(self) -> dict[str, Any]:
        # v2.2.6 — 로그아웃하면 이번 실행의 '첫 동기화 완료' 표시를 버려야,
        #   다음에 다른 계정으로 로그인했을 때 첫 동기화를 건너뛰지 않는다.
        self._cloud_reset_session()
        cloud = self.store.cloud()
        try:
            url, key = self._cloud_credentials()
            token = self.store.cloud_tokens().get("access_token")
            if token:
                supabase_sync.SupabaseClient(url, key).sign_out(token)
        except Exception:  # noqa: BLE001
            pass
        self.store.clear_cloud_tokens()
        cloud.update({"user_id": None})
        self.store.save()
        return {"ok": True, "message": "클라우드 로그아웃 완료", "state": self._build_state()}

    # ----------------------------------------------------- 클라우드 동기화 (v2.1.5)
    def _cloud_lock(self):
        """첫 동기화·백업·종료가 겹치지 않게 하는 락 (재진입 허용)."""
        import threading as _threading

        lock = getattr(self, "_cloud_sync_lock", None)
        if lock is None:
            lock = self._cloud_sync_lock = _threading.RLock()
        return lock

    def _cloud_synced(self):
        """이번 실행에서 클라우드 기록을 **확인한 뒤에만** 자동 백업이 올리게 하는 표시."""
        event = getattr(self, "_cloud_synced_event", None)
        if event is None:
            import threading as _threading

            event = self._cloud_synced_event = _threading.Event()
        return event

    def _cloud_reset_session(self) -> None:
        """로그아웃·새 로그인 — '첫 동기화 완료' 표시와 원격 사본을 버린다 (v2.2.6).

        예전에는 이 표시가 계정과 무관하게 남아 있어, 로그아웃하고 다른 계정으로
        로그인해도 ``cloud_first_sync`` 가 "이미 첫 동기화를 마쳤습니다"로 건너뛰고
        **앞 계정의 로컬 기록을 새 계정 클라우드에 올렸다**.
        """
        with self._cloud_lock():
            self._cloud_remote_payload = None
            self._cloud_synced().clear()

    # ── 이 PC 의 기록 주인 (v2.2.6) ─────────────────────────────────
    def _cloud_mark_owner(self, user_id: str | None) -> None:
        """클라우드 기록을 주고받은 계정을 이 PC 에 남긴다(로그아웃해도 유지)."""
        if not user_id:
            return
        cloud = self.store.cloud()
        if str(cloud.get("owner_user_id") or "") != str(user_id):
            cloud["owner_user_id"] = str(user_id)
            self.store.save()

    def _cloud_local_is_foreign(self, user_id: str | None) -> bool:
        """이 PC 에 남아 있는 기록이 지금 로그인한 계정의 것이 아닌가."""
        if not user_id:
            return False
        owner = str((self.store.cloud() or {}).get("owner_user_id") or "")
        return bool(owner) and owner != str(user_id)

    def _cloud_payload(self) -> dict[str, Any]:
        """올릴 payload — v2.0.0 백업과 **같은 범위**(비밀 제외 · 에임 기록 없음)."""
        clean = store_scrub(self.store.data)
        return {
            "settings": {k: v for k, v in (clean.get("settings") or {}).items()},
            "leaderboard": nexon.leaderboard_payload(self.store.leaderboard()),
            "barracks": clean.get("barracks") or {},
            "barracks_ids": clean.get("barracks_ids") or {},
            "barracks_history": clean.get("barracks_history") or [],
            "play_days": clean.get("play_days") or {},
            "memos": clean.get("memos") or {},
            "exported_at": now_iso(),
            "app_version": paths.APP_VERSION,
        }

    def _apply_cloud_payload(self, payload: dict[str, Any]) -> None:
        """클라우드 payload 를 로컬 저장소에 반영한다(기기 설정은 로컬 유지)."""
        self.store.data = cloudmerge.apply_payload_to_store(payload or {}, self.store.data)
        self.store.save()

    def _cloud_refresh(self, url: str, key: str, stale_token: str | None,
                       cloud: dict[str, Any] | None = None) -> str:
        """만료된 액세스 토큰 받기 — 앱 전체가 같은 락·함수를 쓴다 (v2.2.6).

        refresh token 은 1회용이라 자동 백업·첫 동기화·등급 조회가 각자 갱신하면
        서로를 지워 로그인이 통째로 풀렸다.
        """
        session = supabase_sync.refresh_session(self.store, url, key, stale_token=stale_token)
        new_token = session.get("access_token")
        if not new_token:
            self.store.set_cloud_tokens(None, None, keep=self.store.cloud_keep_login())
            raise ValueError("클라우드 로그인이 만료되었습니다 · 다시 로그인해 주세요")
        if cloud is not None and session.get("user_id"):
            cloud["user_id"] = session.get("user_id")
        return str(new_token)

    def _cloud_push_payload(self, url: str, key: str, token: str, user_id: str,
                            payload: dict[str, Any]) -> None:
        client = supabase_sync.SupabaseClient(url, key)
        try:
            client.upsert_profile(token, user_id, payload)
        except supabase_sync.SupabaseError as exc:
            # v1.0.1 — 1시간짜리 액세스 토큰이 만료되면 401 이 나고, 예전에는
            # 재시작 전까지 계속 실패했다.  한 번 토큰을 새로 받아 재시도한다.
            if int(getattr(exc, "status", 0) or 0) not in (401, 403):
                raise
            token = self._cloud_refresh(url, key, token)
            client.upsert_profile(token, user_id, payload)

    def _cloud_get_profile(self, url: str, key: str, token: str, user_id: str,
                           cloud: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """내 클라우드 행 읽기 — 액세스 토큰(1시간)이 만료됐으면 한 번 갱신해 재시도한다.

        v2.2.4 — 예전에는 ``_cloud_push_payload`` 만 401 재시도를 갖고 있어서, 앱을
        한 시간 넘게 켜 두었다 다시 켜면 첫 동기화·자동 백업·수동 내려받기가 세션
        내내 401 로 죽었다(화면은 로그인됨으로 보인다).  401/403 이면 refresh token
        으로 새 세션을 받아 **같은 요청을 한 번 더** 보낸다.
        """
        client = supabase_sync.SupabaseClient(url, key)
        try:
            return client.get_profile(token, user_id)
        except supabase_sync.SupabaseError as exc:
            if int(getattr(exc, "status", 0) or 0) not in (401, 403):
                raise
            new_token = self._cloud_refresh(url, key, token, cloud)
            return supabase_sync.SupabaseClient(url, key).get_profile(new_token, user_id)

    def _cloud_guard(self, url: str, key: str, token: str, user_id: str,
                     payload: dict[str, Any]) -> dict[str, Any] | None:
        """명백히 작은 payload 로 클라우드를 덮어쓰지 않는다.

        시작·주기·종료 자동 백업과 수동 올리기에 모두 적용된다.
        """
        remote = getattr(self, "_cloud_remote_payload", None)
        if remote is None:
            if cloudmerge.record_items(payload) > 0:
                return None          # 올릴 기록이 있으면 굳이 한 번 더 읽지 않는다
            try:
                row = self._cloud_get_profile(url, key, token, user_id)
            except Exception:  # noqa: BLE001 - 확인 실패는 기존 동작대로 진행
                return None
            remote = (row or {}).get("payload") or {}
            self._cloud_remote_payload = remote
        if cloudmerge.obviously_smaller(payload, remote):
            skipped = (f"로컬 기록이 비어 있어 올리지 않았습니다 · 클라우드 기록 "
                       f"{cloudmerge.record_items(remote)}건을 보호했습니다")
            log.warning("cloud_push 차단: %s", skipped)
            return {"ok": False, "skipped": skipped, "message": skipped, "guarded": True}
        return None

    def _cloud_push_now(self, reason: str = "periodic") -> dict[str, Any]:
        """실제 올리기 — 첫 동기화를 마친 뒤에만 부른다."""
        try:
            url, key = self._cloud_credentials()
            cloud = self.store.cloud()
            token, user_id = self._cloud_token(cloud, url, key)
            if not token or not user_id:
                raise ValueError("클라우드 로그인이 필요합니다")
            if self._cloud_local_is_foreign(user_id):
                # v2.2.6 — 다른 계정의 기록이 남아 있는 PC 에서 올리면 그 기록이
                #   이 계정 클라우드로 넘어간다.  자동·수동 모두 막는다.
                skipped = ("이 PC에 남아 있는 기록은 다른 계정 것이라 올리지 않았습니다 · "
                           "이 계정 기록으로 바꾸려면 클라우드에서 내려받기를 실행해 주세요")
                log.warning("cloud_push 차단(다른 계정 기록): %s", skipped)
                return {"ok": False, "skipped": skipped, "message": skipped, "guarded": True,
                        "state": self._build_state()}
            payload = self._cloud_payload()
            guarded = self._cloud_guard(url, key, token, user_id, payload)
            if guarded:
                return {**guarded, "state": self._build_state()}
            self._cloud_push_payload(url, key, token, user_id, payload)
            self._cloud_remote_payload = payload
            cloud["last_sync"] = now_iso()
            self.store.save()
            self._cloud_synced().set()
            return {"ok": True, "message": "☁️ 클라우드에 전적·설정을 올렸습니다",
                    "state": self._build_state()}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    def cloud_first_sync(self, reason: str = "login") -> dict[str, Any]:
        """로그인·앱 시작 뒤 **첫 동기화** — 올리기 전에 클라우드를 먼저 확인한다 (v2.1.5).

        · 클라우드 기록 없음        → 로컬을 올린다(이때만)
        · 클라우드만 기록 있음      → 내려받는다
        · 둘 다 기록 있음           → 섹션별로 합친 뒤 올린다
        · 이 PC 기록이 다른 계정 것 → 올리지 않는다(keep) · 클라우드 기록만 내려받는다 (v2.2.6)
        """
        with self._cloud_lock():
            if self._cloud_synced().is_set():
                return {"ok": True, "skipped": "이미 첫 동기화를 마쳤습니다", "reason": reason}
            try:
                url, key = self._cloud_credentials()
                cloud = self.store.cloud()
                token, user_id = self._cloud_token(cloud, url, key)
                if not token or not user_id:
                    raise ValueError("클라우드 로그인이 필요합니다")
                # v2.2.6 — 이 PC 의 기록 주인이 다른 계정이면 그 기록을 올리지 않는다.
                foreign = self._cloud_local_is_foreign(user_id)
                row = self._cloud_get_profile(url, key, token, user_id, cloud)
                remote = (row or {}).get("payload") or {}
                self._cloud_remote_payload = remote
                local = self._cloud_payload()
                if not cloudmerge.has_records(remote):
                    if foreign:
                        mode = "keep"
                        message = ("☁️ 이 PC에 남아 있던 기록은 다른 계정 것이라 "
                                   "클라우드에 올리지 않았습니다")
                    else:
                        self._cloud_push_payload(url, key, token, user_id, local)
                        self._cloud_remote_payload = local
                        mode = "push"
                        message = "☁️ 클라우드에 기록을 처음 올렸습니다"
                elif not cloudmerge.has_records(local) or foreign:
                    # 클라우드에만 기록이 있거나, 다른 계정 기록이 섞여 있으면
                    #   합치지 않고 클라우드 기록만 내려받는다(남의 기록을 올리지 않게).
                    self._apply_cloud_payload(remote)
                    cloud = self.store.cloud()   # v2.2.6 — data 가 새 dict 로 바뀌었다
                    mode = "pull"
                    message = ("☁️ 클라우드 기록을 내려받았습니다 · "
                               f"순위표 {len(remote.get('leaderboard') or [])}명")
                else:
                    merged = cloudmerge.merge_payload(local, remote)
                    self._apply_cloud_payload(merged)
                    cloud = self.store.cloud()   # v2.2.6 — data 가 새 dict 로 바뀌었다
                    self._cloud_push_payload(url, key, token, user_id, merged)
                    self._cloud_remote_payload = merged
                    mode = "merge"
                    message = ("☁️ 클라우드 기록과 합쳤습니다 · "
                               f"순위표 {len(merged.get('leaderboard') or [])}명")
                if mode != "keep":
                    self._cloud_mark_owner(user_id)
                    cloud = self.store.cloud()
                self._cloud_synced().set()
                cloud["last_sync"] = now_iso()
                self.store.save()
                return {"ok": True, "mode": mode, "reason": reason, "message": message,
                        "sync": {"mode": mode, "local": cloudmerge.record_items(local),
                                 "remote": cloudmerge.record_items(remote)},
                        "state": self._build_state()}
            except Exception as exc:  # noqa: BLE001
                log.warning("첫 클라우드 동기화 실패(%s): %s", reason, exc)
                return self._err(exc)

    def cloud_push(self) -> dict[str, Any]:
        """올리기(수동·자동 공통) — 첫 동기화(내려받기·병합)를 먼저 거친다."""
        with self._cloud_lock():
            if not self._cloud_synced().is_set():
                first = self.cloud_first_sync("push")
                if first.get("ok"):
                    return first
                return {**first, "state": self._build_state()}
            return self._cloud_push_now("push")

    def cloud_pull(self) -> dict[str, Any]:
        """내려받기(수동) — 클라우드 기록으로 덮어쓴다. 이전 상태는 백업 파일로 보관.

        v2.2.4 — 첫 동기화·올리기와 **같은클라우드 락** 안에서 돈다.  예전에는 락이
        없어 30분 자동 백업이 도는 사이에 누르면, 내려받은 직후 올리기 스레드가
        이전 payload 를 올려 클라우드가 옛 상태로 되돌아갈 수 있었다.
        """
        with self._cloud_lock():
            try:
                url, key = self._cloud_credentials()
                cloud = self.store.cloud()
                token, user_id = self._cloud_token(cloud, url, key)
                if not token or not user_id:
                    raise ValueError("클라우드 로그인이 필요합니다")
                row = self._cloud_get_profile(url, key, token, user_id, cloud)
                if not row:
                    raise ValueError("클라우드에 저장된 기록이 없습니다 · 먼저 올리기를 실행해 주세요")
                payload = row.get("payload") or {}
                backup = self.store.export_backup()
                self._apply_cloud_payload(payload)
                cloud = self.store.cloud()   # v2.2.6 — data 가 새 dict 로 바뀌었다
                self._cloud_remote_payload = payload
                self._cloud_synced().set()
                self._cloud_mark_owner(user_id)
                cloud = self.store.cloud()
                cloud["last_sync"] = now_iso()
                self.store.save()
                return {"ok": True, "message": f"☁️ 클라우드 기록을 내려받았습니다 · 이전 상태는 {backup.name} 에 보관",
                        "state": self._build_state()}
            except Exception as exc:  # noqa: BLE001
                return self._err(exc)
    def _cloud_credentials(self) -> tuple[str, str]:
        cfg = supabase_sync.load_config()
        s = self.store.settings.get("supabase") or {}
        url = (s.get("url") or cfg["url"] or "").strip()
        key = (s.get("anon_key") or cfg["anon_key"] or "").strip()
        if not url or not key:
            raise ValueError("Supabase URL 과 anon key 를 먼저 설정해 주세요")
        return url, key

    def _cloud_token(self, cloud: dict[str, Any], url: str, key: str) -> tuple[str | None, str | None]:
        tokens = self.store.cloud_tokens()
        token = tokens.get("access_token")
        refresh = tokens.get("refresh_token")
        if not token and refresh:
            session = supabase_sync.SupabaseClient(url, key).refresh(refresh)
            cloud.update({"user_id": session.get("user_id") or cloud.get("user_id")})
            self.store.set_cloud_tokens(session.get("access_token"), session.get("refresh_token"),
                                        keep=self.store.cloud_keep_login())
            token = self.store.cloud_tokens().get("access_token")
        return token, cloud.get("user_id")

    def cloud_status(self) -> dict[str, Any]:
        return {"ok": True, "cloud": self._cloud_state(), "state": self._build_state()}

    # ------------------------------------------------------------ 회원 · 등급 (v2.0.0)
    def auth_login(self, email: str = "", password: str = "",
                   keep: bool | None = None) -> dict[str, Any]:
        """이메일·비밀번호 로그인 → Supabase 세션 + 등급(plan) 조회."""
        try:
            result = self.account.sign_in(email, password, keep)
            # v2.2.6 — 새 로그인은 이번 실행의 '첫 동기화 완료' 표시를 버리고 시작한다.
            #  (예전에는 앞 계정의 표시가 남아 첫 동기화를 건너뛰었다)
            self._cloud_reset_session()
            # v2.1.5 — 회원 로그인 직후에도 클라우드 기록을 먼저 확인한다(빈 기록으로 덮어쓰기 방지)
            sync = self.cloud_first_sync("signin")
            if sync.get("ok") and sync.get("message"):
                result["message"] = f"{result.get('message')} · {sync['message']}"
            return {**result, "sync": sync, "state": self._build_state()}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc, locked=False)

    def auth_signup(self, email: str = "", password: str = "",
                    keep: bool | None = None, nickname: str = "",
                    barracks_url: str = "") -> dict[str, Any]:
        """회원가입 — 서든 닉네임(또는 병영수첩 주소)을 **먼저 검증**하고 저장한다 (v2.2.9).

        * 가입 탭에서 받은 닉네임/주소를 NEXON 에 먼저 확인한다 — 없는 닉네임으로
          가입을 끝내지 않는다.
        * 가입이 끝나면 그 닉네임을 **내 닉네임(1번 칸)** 으로 저장하고, 가능하면
          병영수첩 전적까지 받아 둔다(실패해도 가입은 성공).
        * 병영수첩이 403 으로 막혀 주소에서 닉네임을 못 읽으면 주소를 보관해 두고
          `need_nick` 으로 인게임 닉네임을 함께 받게 돌려준다.
        """
        try:
            # v2.2.9 점검 — 이메일·비밀번호를 **먼저** 검증한다.  예전에는 빈약한 비밀번호로도
            #   넥슨 닉네임 조회(최대 2콜)를 먼저 돌리고 나서 가입이 실패했다.
            input_error = _signup_input_error(email, password)
            if input_error:
                return input_error
            raw_nick = str(nickname or "").strip()
            raw_url = str(barracks_url or "").strip()
            if not raw_nick and not raw_url:
                raise ValueError("서든어택 닉네임을 입력해 주세요")
            target = raw_nick or raw_url
            sn_hint = barracks_mod.parse_sn(target) or barracks_mod.parse_sn(raw_url)
            if sn_hint and not raw_nick:
                # 주소만 준 경우 → 닉네임을 먼저 역조회한다
                target = sn_hint
            try:
                nick, note = self._nick_from_input(target, field="서든어택 닉네임")
            except ValueError as exc:
                if sn_hint:
                    # 가입 화면에서 준 주소는 잃지 않게 보관 — 이어서 닉네임을 입력하면 연결한다.
                    self._remember_pending_sn(sn_hint, raw_url or target)
                return {"ok": False, "need_nick": True, "blocked": bool(sn_hint),
                        "sn": sn_hint, "nickname": "", "message": str(exc)}
            check = self.search_user(nick)
            if not check.get("ok"):
                # v2.2.9 점검 — 넥슨 오류(네트워크·한도 초과)를 '닉네임이 틀렸다'로 돌려주면
                #   화면이 닉네임 칸만 붙잡는다.  구분된 오류로 돌려준다.
                return {**check, "need_nick": False, "nick_check_failed": True}
            if not check.get("found"):
                return {"ok": False, "need_nick": True, "not_found": True,
                        "message": f"'{nick}' 닉네임을 찾지 못했습니다 · 철자를 확인해 주세요"}
            real = str(((check.get("user") or {}).get("name")) or nick).strip()[:12]
            try:
                result = self.account.sign_up(email, password, keep)
            except Exception:
                # 가입이 실패하면 보관한 병영주소도 남기지 않는다 (v2.2.9 점검).
                self._clear_pending_sn()
                raise
            if not result.get("ok", True):
                # 계정 서비스가 실패를 돌려준 경우에도 보관값을 지운다 (v2.2.9 점검).
                self._clear_pending_sn()
                return {**result, "state": self._build_state()}
            # 가입이 끝났으면 닉네임을 내 칸에 저장한다 (확인 메일 대기 중이어도 남겨 둔다).
            try:
                self._apply_signup_nickname(real)
            except Exception:  # noqa: BLE001 - 닉네임 저장 실패가 가입을 막지 않는다
                log.debug("signup nickname save failed", exc_info=True)
            pending_info: dict[str, Any] = {}
            if sn_hint:
                try:
                    self._barracks_resolver().link(real, sn_hint)
                    note = note or f"병영수첩 주소로 연결 · {sn_hint}"
                except Exception:  # noqa: BLE001
                    log.debug("signup barracks link failed", exc_info=True)
                # 가입이 끝났으면(주소를 직접 줬어도) 예전 보관값은 정리한다.
                self._clear_pending_sn()
            else:
                # v2.2.9 — 앞서 병영수첩 주소만 받아 둔 경우(차단), 이번 닉네임에 연결한다.
                #   v2.2.9 점검 — 30분 TTL · 주인이 같은 닉네임일 때만(_link_pending_sn).
                pending_note, pending_info = self._link_pending_sn(real)
                note = note or pending_note
            if pending_info.get("pending_skipped"):
                result["pending_skipped"] = True
                result["pending_owner"] = pending_info.get("pending_owner")
            if not result.get("needs_confirmation"):
                self._cloud_reset_session()
                result["sync"] = self.cloud_first_sync("signup")
                # 가입 직후 전적까지 채워 두면 홈이 비어 있지 않다 (느린 조회가 가입을 막지 않게 따로).
                try:
                    filled = self.fetch_barracks(real)
                    result["barracks_ready"] = bool(filled.get("ok"))
                except Exception:  # noqa: BLE001 - 전적 조회 실패는 가입 결과를 바꾸지 않는다
                    log.debug("signup barracks fetch failed", exc_info=True)
                    result["barracks_ready"] = False
            result["nickname"] = real
            result["nickname_saved"] = True
            result["note"] = note
            base = str(result.get("message") or "회원가입 완료")
            result["message"] = f"{base} · {real} 연결"
            return {**result, "state": self._build_state()}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    def _apply_signup_nickname(self, nick: str) -> dict[str, Any]:
        """가입 닉네임을 내 닉네임(1번 칸)으로 저장한다 (v2.2.9).

        1번 칸에 다른 닉네임이 있으면 그 닉네임은 빈 칸으로 옮겨 보존하고,
        1번 칸을 가입 닉네임으로 바꾼다(지금 조회 기준도 그 닉네임).
        """
        clean = str(nick or "").strip()[:12]
        if not clean:
            return self.store.accounts_state()
        try:
            slots = self.store.account_slots()
            first = str((slots[0] if slots else {}).get("nickname") or "").strip()
            if first and first.lower() != clean.lower():
                for index in range(1, len(slots)):
                    if not str(slots[index].get("nickname") or "").strip():
                        self.store.save_account(index, first)
                        break
            self.store.save_account(0, clean)
            self.store.switch_account(0)
            self.store.update_settings({"nickname": clean})
        except Exception:  # noqa: BLE001 - 칸 저장이 실패해도 설정 닉네임은 남긴다
            log.debug("signup nickname slot save failed", exc_info=True)
            try:
                self.store.update_settings({"nickname": clean})
            except Exception:  # noqa: BLE001
                pass
        return self.store.accounts_state()

    def auth_recover(self, email: str = "") -> dict[str, Any]:
        """비밀번호 찾기 — Supabase 가 재설정 링크 메일을 보낸다.

        v2.0.7 — 발송 한도(429)·잘못된 주소(422)·네트워크 실패를 구분해
        ``status``·``code``·``network`` 를 함께 돌려준다.  화면이 모든 실패를
        "네트워크 오류"로 뭉개지 않고 실제 안내를 띄울 수 있게 하기 위해서다.
        """
        try:
            return self.account.recover(email)
        except supabase_sync.SupabaseError as exc:
            return {**exc.as_dict(), "email": str(email or "").strip()}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    def auth_signout(self) -> dict[str, Any]:
        try:
            # v2.2.6 — 로그아웃하면 이번 실행의 동기화 표시를 버린다(다음 계정 로그인 대비)
            self._cloud_reset_session()
            result = self.account.sign_out()
            return {**result, "state": self._build_state()}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    def account_state(self, refresh_plan: bool = False) -> dict[str, Any]:
        """지금 로그인·등급 상태.  ``refresh_plan`` 이면 subscriptions 를 다시 읽는다."""
        try:
            if refresh_plan:
                self.account.refresh_plan()
            state = self.account.state()
            return {"ok": True, "account": state, "quota": state.get("quota")}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    def _account_guard(self, feature: str) -> dict[str, Any] | None:
        """PRO 기능 잠금 — ``ENFORCE_PRO_LIMIT = False`` 인 지금은 항상 None."""
        try:
            return self.account.guard(feature)
        except Exception:  # noqa: BLE001 - 잠금 확인 실패가 기능을 막지 않는다
            log.debug("account guard failed", exc_info=True)
            return None

    def _account_use(self, feature: str) -> None:
        try:
            self.account.use(feature)
        except Exception:  # noqa: BLE001
            log.debug("account usage bump failed", exc_info=True)

    # ============================================================ v1.2.0
    # 업데이트 · 전원/게임 모드 · 트레이
    def check_update(self, force: bool = True) -> dict[str, Any]:
        try:
            result = updates.check(paths.APP_VERSION, force=bool(force))
            # v2.2.4 — 지난번 자동 교체가 실패했으면 그 사실을 알린다(한 번만).
            failed = updates.read_install_failure()
            if failed:
                result = {**result, "install_failed": failed,
                          "message": (result.get("message") or "") +
                                     f" · 지난 업데이트를 적용하지 못했습니다({failed}) · 다시 시도해 주세요"}
            return result
        except Exception as exc:  # noqa: BLE001 - 확인 실패는 조용히
            return {"ok": False, "newer": False, "current": paths.APP_VERSION, "message": str(exc)}

    # ================================================================ v1.4.0
    # 1) 클랜전 상대 스카우팅
    def scout_team(self, nicknames: Any = None) -> dict[str, Any]:
        """상대 1~5명 비교 — 이미 받은 전적은 캐시, 처음 보는 상대만 최근 10판 상세."""
        import re

        try:
            guard = self._account_guard("scout")
            if guard:
                return guard
            # 닉네임·ouid·병영수첩 URL 을 섞어 붙여넣어도 된다 (최대 6명 = 6:6 상대 팀)
            names = self._nicks_from_inputs(nicknames, limit=6)
            if not names:
                raise ValueError("상대 닉네임을 1명 이상 입력해 주세요 (최대 6명) · 병영수첩 주소도 됩니다")
            client = self._client()
            before_calls = int(getattr(client, "calls", 0) or 0)
            me_rp = 0
            try:
                cached = self.store.barracks_cache().get(self.store.settings.get("nickname") or "", {})
                me_rp = int(((cached or {}).get("tier") or {}).get("solo", {}).get("rp") or 0)
            except (TypeError, ValueError, AttributeError):
                me_rp = 0
            rows: list[dict[str, Any]] = []
            for name in names:
                try:
                    rows.append(v140.scout_player(client, name, me_rp=me_rp))
                except Exception as exc:  # noqa: BLE001 - 한 명 실패가 나머지를 막지 않는다
                    rows.append({"name": name, "error": nexon.friendly_error(str(exc)),
                                 "threat": 0, "threat_label": "정보 없음", "tips": [str(exc)]})
            # v1.4.0 — 서든은 대부분 스나 K/D가 높아 개인별 판별이면 전원이 스나가 된다.
            # 팀 단위로 격차 상위 2명만 추정 스나로 배정한다.
            v140.assign_roles(rows)
            for row in rows:
                if not row.get("error"):
                    row["tips"] = v140.counter_tips(row)
            team = v140.team_summary(rows)
            self._account_use("scout")
            # v2.2.9 — 로그인 사용자의 넥슨 호출 수를 기록한다
            self._usage_bump(client, before_calls)
            found = len([r for r in rows if not r.get("error")])
            return {"ok": found > 0, "rows": rows, "team": team, "calls": int(getattr(client, "calls", 0)),
                    "message": f"스카우팅 {found}/{len(rows)}명 완료 · {team.get('label')} (위협도 {team.get('threat')})"}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc, rows=[], team={})

    # 2) 듀오·깐부 시너지
    def duo_synergy(self, nickname: str = "") -> dict[str, Any]:
        try:
            guard = self._account_guard("duo")
            if guard:
                return guard
            cache = self.store.barracks_cache()
            barracks = cache.get(self.store.settings.get("nickname") or "", None)
            if barracks is None and cache:
                barracks = list(cache.values())[-1]
            matches = (barracks or {}).get("matches") or []
            result = v140.duo_synergy(matches, nickname)
            return {"ok": True, **result, "message": result.get("label") or result.get("reason") or ""}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    def recent_opponents(self, refresh: bool = True) -> dict[str, Any]:
        """전술 도구 하단 '최근 상대 팀' — **지금 서버의 최신 판**을 다시 읽는다.

        v2.0.0 — 캐시된 병영수첩 목록만 보여 주면 방금 끝난 판이 빠진 채로
        계속 같은 상대가 남았다.  그래서 목록은 ``fresh=True`` 로 새로 받고,
        새 데이터가 없거나 실패하면 **저장된 판을 그대로 쓰되 ``stale=True`` 와
        그 판의 시각**을 함께 돌려준다 (최신처럼 보이지 않게).
        """
        try:
            nick = self._store_nick()
            if not nick:
                raise ValueError("설정에서 서든 닉네임을 먼저 연결해 주세요")
            client = self._client()
            rows: list[dict[str, Any]] = []
            error = None
            if refresh:
                try:
                    rows = client.recent_matches(client.resolve_ouid(nick), 5, fresh=True)
                except Exception as exc:  # noqa: BLE001 - 실패하면 저장된 판으로
                    error = nexon.friendly_error(str(exc))
            latest = rows[0] if rows else None
            detail = None
            if latest:
                detail = client.match_detail_cached(latest.get("match_id")) or client.match_detail(latest.get("match_id"))
            cached = self.store.barracks_cache().get(nick) or {}
            cached_matches = list(cached.get("matches") or [])
            stale = False
            if latest:
                match = latest
            else:
                match = cached_matches[0] if cached_matches else None
                stale = bool(match)
            if not match:
                return {"ok": False, "rows": [], "opponents": [], "stale": False,
                        "message": error or "최근 경기를 찾지 못했습니다"}
            if detail:
                players = detail.get("match_detail") or []
                mine = None
                for player in players:
                    if str(player.get("user_name") or "").strip().lower() == nick.lower():
                        mine = player.get("team_id")
                opponents = [str(p.get("user_name") or "").strip() for p in players
                             if mine is not None and p.get("team_id") != mine and str(p.get("user_name") or "").strip()]
                map_name = detail.get("match_map") or "-"
            else:
                opponents = []
                for chunk in (match.get("players") or []):
                    try:
                        name, side = str(chunk[0]).strip(), str(chunk[1])
                    except (IndexError, TypeError):
                        continue
                    if side == "적" and name:
                        opponents.append(name)
                map_name = match.get("map") or "-"
            opponents = list(dict.fromkeys(opponents))[:6]
            stamp = (str(match.get("date_match") or match.get("date") or "")[:10]
                     + " " + str(match.get("time") or "").strip()).strip()
            fetched_at = now_iso()
            payload = {
                "ok": bool(opponents), "opponents": opponents,
                "rows": [{"name": name, "slot": i} for i, name in enumerate(opponents)],
                "match": {"match_id": match.get("match_id"), "map": map_name, "at": stamp,
                          "result": "승" if str(match.get("match_result", match.get("result"))) in ("1", "승") else "패"},
                "fetched_at": fetched_at if not stale else None,
                "stored_at": (cached.get("updated_at") if stale else None),
                "stale": stale, "error": error,
                "message": (f"{map_name} · 상대 {len(opponents)}명" if opponents else "상대 팀을 찾지 못했습니다"),
            }
            if opponents:
                cache = self.store.scan_cache()
                cache["last_opponents"] = {"at": fetched_at, "match": payload["match"],
                                           "rows": payload["rows"], "stale": stale}
                self.store.save()
            return payload
        except Exception as exc:  # noqa: BLE001
            return self._err(exc, rows=[], opponents=[], stale=False)

    def scout_last_match(self) -> dict[str, Any]:
        """방금 끝난 판 상대 팀을 그대로 불러와 분석한다 (타이핑 없음)."""
        try:
            guard = self._account_guard("scout_last")
            if guard:
                return guard
            nick = (self.store.settings.get("nickname") or "").strip()
            if not nick:
                raise ValueError("설정에서 서든 닉네임과 API 키를 먼저 저장해 주세요")
            client = self._client()
            before_calls = int(getattr(client, "calls", 0) or 0)
            ouid = client.resolve_ouid(nick)
            # v1.0.1 (#12·#17) — 10분 목록 캐시를 건너뛰고 지금 바로 최신 판을 본다.
            rows = client.recent_matches(ouid, 1, fresh=True)
            if not rows:
                raise ValueError("최근 경기를 찾지 못했습니다 · 전적을 한 번 최신화해 주세요")
            latest = rows[0]
            detail = client.match_detail_cached(latest.get("match_id")) or client.match_detail(latest.get("match_id"))
            players = (detail or {}).get("match_detail") or []
            my_team = None
            for p in players:
                if str(p.get("user_name") or "").strip().lower() == nick.lower():
                    my_team = p.get("team_id")
            if my_team is None:
                raise ValueError("최근 경기 상세에서 내 팀 정보를 찾지 못했습니다")
            opponents = [str(p.get("user_name") or "").strip() for p in players
                         if p.get("team_id") != my_team and str(p.get("user_name") or "").strip()]
            opponents = list(dict.fromkeys(opponents))[:6]  # 5:5 → 5명, 6:6 → 6명
            if not opponents:
                raise ValueError("상대 팀 닉네임을 찾지 못했습니다")
            me_rp = 0
            try:
                cached = self.store.barracks_cache().get(nick, {})
                me_rp = int(((cached or {}).get("tier") or {}).get("solo", {}).get("rp") or 0)
            except (TypeError, ValueError, AttributeError):
                me_rp = 0
            out: list[dict[str, Any]] = []
            for name in opponents:
                try:
                    out.append(v140.scout_player(client, name, me_rp=me_rp, depth=8))
                except Exception as exc:  # noqa: BLE001
                    out.append({"name": name, "error": nexon.friendly_error(str(exc)),
                                "threat": 0, "threat_label": "정보 없음", "tips": [str(exc)]})
            v140.assign_roles(out)
            for row in out:
                if not row.get("error"):
                    row["tips"] = v140.counter_tips(row)
            team = v140.team_summary(out)
            found = len([r for r in out if not r.get("error")])
            # v2.2.9 — 방금 판 상대 스카우트도 사용량으로 기록
            self._usage_bump(client, before_calls)
            return {"ok": found > 0, "rows": out, "team": team, "opponents": opponents,
                    "map": (detail or {}).get("match_map") or "-",
                    "date": latest.get("date_match") or "",
                    "calls": int(getattr(client, "calls", 0)),
                    "message": f"방금 끝난 판 상대 {found}명 분석 · {team.get('label')} (실전 전력 {((team.get('force') or {}).get('power') or 0)})"}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc, rows=[], team={})

    def _coplayers(self) -> list[dict[str, Any]]:
        """내 최근 매치 캐시에 함께 등장한 플레이어(팀·상대 모두) 집계."""
        cache = self.store.barracks_cache()
        barracks = cache.get(self.store.settings.get("nickname") or "", None)
        if barracks is None and cache:
            barracks = list(cache.values())[-1]
        matches = (barracks or {}).get("matches") or []
        me = (self.store.settings.get("nickname") or "").strip().lower()
        table: dict[str, dict[str, Any]] = {}
        for m in matches:
            won = str(m.get("result")) == "승"
            for p in m.get("players") or []:
                try:
                    name = str(p[0]).strip()
                    k, d, dmg = int(p[2] or 0), int(p[3] or 0), int(p[4] or 0)
                except (IndexError, TypeError, ValueError):
                    continue
                if not name or name.lower() == me:
                    continue
                slot = table.setdefault(name, {"name": name, "games": 0, "k": 0, "d": 0, "dmg": 0, "wins": 0})
                slot["games"] += 1
                slot["k"] += k
                slot["d"] += d
                slot["dmg"] += dmg
                slot["wins"] += 1 if won else 0
        out = []
        for slot in table.values():
            g = slot["games"]
            if g < 1:
                continue
            out.append({
                "name": slot["name"], "games": g,
                "kd": round(slot["k"] / (slot["k"] + slot["d"]) * 100, 1) if (slot["k"] + slot["d"]) else 0.0,
                "dmg": int(round(slot["dmg"] / g)),
                "win": round(slot["wins"] / g * 100, 1),
                "solo": 0, "party": 0, "weapon": "sniper" if slot["k"] >= slot["d"] else "rifle",
                "source": "match",
            })
        out.sort(key=lambda r: -r["games"])
        return out[:30]

    def balance_candidates(self) -> dict[str, Any]:
        """밸런서 후보 — 순위표 멤버 + 최근 매치 동반 플레이어."""
        try:
            members = [{"name": m.get("name"), "solo": m.get("solo"), "party": m.get("party"),
                        "weapon": m.get("weapon"), "kd": m.get("kd"), "dmg": m.get("dmg"),
                        "win": m.get("win"), "me": bool(m.get("me")), "source": "leaderboard"}
                       for m in self.store.leaderboard()]
            names = {str(m.get("name") or "").strip().lower() for m in members}
            coplayers = [c for c in self._coplayers() if c["name"].strip().lower() not in names]
            return self._ok(members=members, coplayers=coplayers,
                            message=f"순위표 {len(members)}명 · 최근 동반 {len(coplayers)}명")
        except Exception as exc:  # noqa: BLE001
            return self._err(exc, members=[], coplayers=[])

    def balance_teams(self, names: Any = None, size: int = 0, roles: Any = None) -> dict[str, Any]:
        """내전 팀 자동 짜기 — 순위표 멤버 + 최근 동반 플레이어로 A/B 균형 분배."""
        try:
            members = [dict(m) for m in self.store.leaderboard()]
            by_name = {str(m.get("name") or "").strip().lower(): m for m in members}
            wanted = v140.split_targets(names, limit=16)
            client = None
            pool = list(members)
            if wanted:
                pool = []
                coplayers = {c["name"].strip().lower(): c for c in self._coplayers()}
                for name in wanted:
                    key = name.lower()
                    if key in by_name:
                        pool.append(by_name[key])
                    elif key in coplayers:
                        pool.append(coplayers[key])
                    elif v140.is_ouid(name):
                        try:
                            client = client or self._client()
                            pool.append(nexon.fetch_member(client, name, ouid=name))
                        except Exception:  # noqa: BLE001 - 한 명 실패는 건너뛴다
                            continue
                    else:
                        # v1.5.0 (#21) — 순위표에 없는 닉네임을 solo:0 으로 넣지 않는다.
                        # 넥슨 API 로 바로 조회해 RP·K/D 를 채운다.
                        try:
                            client = client or self._client()
                            fetched = nexon.fetch_member(client, name)
                            if fetched.get("ok"):
                                pool.append(fetched)
                            else:
                                pool.append({"name": name, "solo": 0, "party": 0, "weapon": "sniper",
                                             "kd": None, "dmg": None, "win": None,
                                             "error": fetched.get("error")})
                        except Exception as exc:  # noqa: BLE001
                            pool.append({"name": name, "solo": 0, "party": 0, "weapon": "sniper",
                                         "kd": None, "dmg": None, "win": None,
                                         "error": str(exc)})
            role_map: dict[str, str] = {}
            if isinstance(roles, dict):
                role_map = {str(k): str(v) for k, v in roles.items() if str(v) in ("sniper", "rifle")}
            result = v140.balance_teams(pool, size=(int(size) or None), roles=role_map)
            return {"ok": bool(result.get("available")), **result,
                    "members": [{"name": m.get("name"), "solo": m.get("solo"), "party": m.get("party"),
                                 "weapon": m.get("weapon"), "me": bool(m.get("me"))} for m in pool]}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    def duo_rank(self, extra: Any = None) -> dict[str, Any]:
        """최고 궁합 깐부 순위 — 순위표 멤버 + 직접 입력 닉네임 (추가 API 0건)."""
        try:
            cache = self.store.barracks_cache()
            barracks = cache.get(self.store.settings.get("nickname") or "", None)
            if barracks is None and cache:
                barracks = list(cache.values())[-1]
            matches = (barracks or {}).get("matches") or []
            me = (self.store.settings.get("nickname") or "").strip().lower()
            names = [str(m.get("name") or "") for m in self.store.leaderboard()
                     if str(m.get("name") or "").strip().lower() != me and not m.get("me")]
            if isinstance(extra, str):
                names += [n.strip() for n in extra.replace("\n", ",").split(",") if n.strip()]
            elif isinstance(extra, (list, tuple)):
                names += [str(n).strip() for n in extra if str(n).strip()]
            result = v140.duo_ranking(matches, names)
            return {"ok": True, **result,
                    "message": (f"최고 궁합 1위 {result['rows'][0]['friend']}" if result.get("rows")
                                else "함께 뛴 판이 2판 이상인 친구를 찾지 못했습니다")}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    # 3) 맞춤형 .plo + AI 코칭
    # 4) 오늘 랭크 컨디션
    def rank_condition(self, force: bool = False) -> dict[str, Any]:
        try:
            cache = self.store.barracks_cache()
            barracks = cache.get(self.store.settings.get("nickname") or "", None)
            if barracks is None and cache:
                barracks = list(cache.values())[-1]
            condition = v140.rank_condition((barracks or {}).get("matches") or [])
            stored = self.store.data.get("condition_history") or []
            history = v140.condition_history(stored, condition, today=today_str()) if condition.get("available") else stored
            if history != stored:
                self.store.data["condition_history"] = history
                self.store.save()
            condition["history"] = history[-14:]
            return self._ok(condition=condition, history=history[-14:])
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    # 6) 원클릭 자동 업데이트 + 구버전 차단
    def update_gate(self, force: bool = False) -> dict[str, Any]:
        try:
            result = updates.check(paths.APP_VERSION, force=bool(force))
            gate_state = updates.gate(result, paths.APP_VERSION)
            return self._ok(gate=gate_state, update=result)
        except Exception as exc:  # noqa: BLE001
            return self._err(exc, gate={"blocked": False, "reason": "error"})

    def install_update(self) -> dict[str, Any]:
        try:
            result = updates.cached() or updates.check(paths.APP_VERSION, force=True)
            gate_state = updates.gate(result, paths.APP_VERSION)
            url = str(gate_state.get("download") or "")
            if not url:
                raise ValueError("새 버전 다운로드 주소가 없습니다 · 릴리스 페이지를 열어 주세요")
            prep = updates.prepare_install(url, digest=result.get("digest"))
            if not prep.get("ok"):
                raise ValueError(prep.get("message") or "업데이트를 내려받지 못했습니다")
            run = updates.run_install(str(prep["script"]))
            if not run.get("ok"):
                raise ValueError(run.get("message") or "업데이트를 실행하지 못했습니다")
            return self._ok(path=prep.get("path"), size=prep.get("size"),
                            verified=prep.get("verified"), sha256=prep.get("sha256"),
                            message=run.get("message"))
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    # 7) 첫 실행 2단계 온보딩
    def complete_onboarding(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            data = payload or {}
            patch: dict[str, Any] = {"onboarded": True}
            # v2.2.2 — 온보딩 닉네임 칸도 병영수첩 주소 붙여넣기 허용
            nick = self._nick_from_input(data.get("nickname"), field="서든어택 닉네임",
                                         allow_empty=True)[0]
            key = str(data.get("api_key") or "").strip()
            if nick:
                patch["nickname"] = nick
            if key and not self._looks_masked(key):
                patch["api_key"] = key
            self.store.update_settings(patch)
            return self._ok(state=self._build_state(), message="환영합니다 · 준비가 끝났습니다")
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    def skip_onboarding(self) -> dict[str, Any]:
        try:
            self.store.update_settings({"onboarded": True})
            return self._ok(state=self._build_state(), message="설정에서 언제든 바꿀 수 있습니다")
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    # ------------------------------------------------------------ 1:1 비교
    def compare_friend(self, nickname: str) -> dict[str, Any]:
        """저장된 순위표 값만으로 나 vs 친구."""
        try:
            members = self._ensure_me(None)
            key = str(nickname or "").strip().lower()
            if not key:
                raise ValueError("비교할 친구를 선택해 주세요")
            target = next((m for m in members if str(m.get("name", "")).strip().lower() == key), None)
            if target is None:
                raise ValueError(f"'{nickname}' 을(를) 순위표에서 찾지 못했습니다")
            me = next((m for m in members if m.get("me")), None)
            if me is None:
                raise ValueError("내 전적이 없습니다 · 병영수첩을 먼저 불러와 주세요")
            compare = insights.friend_compare(me, target)
            return {"ok": True, "compare": compare,
                    "message": f"{compare['me']['name']} vs {compare['friend']['name']} · {compare['verdict']}"}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    # ------------------------------------------------------------ 타인 A + 타인 B 듀오 시너지
    def _recent_for(self, client: nexon.NexonClient, name: str, limit: int = 30) -> tuple[str, list[dict[str, Any]]]:
        """닉네임 → (실제 닉네임, 최근 경기 목록).  ouid·병영 URL 도 받는다."""
        target, _note = self._nick_from_input(name, field="비교할 닉네임")
        if not target:
            raise ValueError("비교할 닉네임을 입력해 주세요")
        real = target
        ouid = client.resolve_ouid(target)
        rows = client.recent_matches(ouid, max(2, int(limit)), fresh=False)
        return real, rows

    def duo_between(self, left: str = "", right: str = "") -> dict[str, Any]:
        """타인 A · 타인 B 가 함께 뛴 판의 공동 승률·K/D·시너지.

        자유 1:1 스탯 비교를 대신하는 기능이다.  두 사람의 최근 경기 목록을
        ``match_id`` 로 맞춰 **같은 판**만 계산하고, 표본이 모자라면 숫자를
        지어내지 않고 이유를 돌려준다.  (내 듀오는 :meth:`duo_synergy`)
        """
        try:
            guard = self.account.guard("duo_between")
            if guard:
                return guard
            names = v140.split_targets([left, right], limit=2) if (left or right) else []
            if len(names) < 2:
                raise ValueError("두 사람의 닉네임을 모두 입력해 주세요")
            client = self._client()
            real_a, rows_a = self._recent_for(client, names[0])
            real_b, rows_b = self._recent_for(client, names[1])
            maps = {}
            for row in list(rows_a) + list(rows_b):
                mid = str(row.get("match_id") or "")
                if mid and mid not in maps:
                    detail = client.match_detail_cached(mid) or {}
                    if detail.get("match_map"):
                        maps[mid] = detail["match_map"]
            result = v140.duo_between(rows_a, rows_b, real_a, real_b, map_lookup=maps)
            self.account.use("duo_between")
            calls = int(getattr(client, "calls", 0))
            return {"ok": bool(result.get("available")), **result, "calls": calls,
                    "as_of": now_iso(),
                    "message": result.get("label") if result.get("available") else result.get("reason")}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    # ------------------------------------------------------------ 전원 · 게임 모드
    def perf_state(self, force: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        if not force and self._perf_state and now - self._perf_state_at < 5:
            return {"ok": True, "perf": dict(self._perf_state)}
        try:
            state = winutil.perf_state()
        except Exception as exc:  # noqa: BLE001
            state = {"supported": False, "label": str(exc), "power": None, "game_mode": {}}
        perf_saved = self.store.utils().get("perf") or {}
        backup = perf_saved.get("backup")
        state["backup"] = backup
        state["applied_at"] = perf_saved.get("applied_at")
        # v1.3.1 — 스위치 ON/OFF 는 GUID 일치가 아니라 '적용해 둔 상태'로 판단한다.
        # (최고 성능이 없어 powercfg /duplicatescheme 으로 새 GUID 를 만들면
        #  GUID 비교가 실패해 스위치가 켜지지 않던 버그)
        state["applied"] = bool(perf_saved.get("applied_at"))
        state["active"] = bool(perf_saved.get("applied_at"))
        state["mode_name"] = perf_saved.get("mode")
        self._perf_state, self._perf_state_at = state, now
        return {"ok": True, "perf": dict(state)}

    def apply_perf_mode(self) -> dict[str, Any]:
        try:
            result = winutil.apply_perf_mode()
            if result.get("ok"):
                utils = self.store.utils()
                utils["perf"] = {"applied_at": now_iso(), "backup": result.get("backup"),
                                 "mode": (result.get("power_now") or {}).get("name")}
                self.store.save()
                try:
                    paths.perf_backup_file().write_text(
                        json.dumps(result.get("backup") or {}, ensure_ascii=False, indent=2), encoding="utf-8")
                except OSError:
                    pass
            self._perf_state = None
            return {**result, "perf": self.perf_state(force=True).get("perf")}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    def restore_perf_mode(self) -> dict[str, Any]:
        try:
            backup = (self.store.utils().get("perf") or {}).get("backup")
            result = winutil.restore_perf_mode(backup)
            if result.get("ok"):
                utils = self.store.utils()
                utils["perf"] = {"applied_at": None, "backup": None,
                                 "restored_at": now_iso(), "mode": None}
                self.store.save()
            self._perf_state = None
            return {**result, "perf": self.perf_state(force=True).get("perf")}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    # ------------------------------------------------------------ 트레이
    def attach_tray(self, tray_icon: Any = None) -> dict[str, Any]:
        """main.py 가 만든 트레이 아이콘을 API 에 연결한다 (v2.2.4).

        v2.2.5 — 전역 단축키(Ctrl+Shift+A) 기능을 사용자 지시로 없앴다.
        트레이는 아이콘 클릭으로만 창을 다시 연다.
        """
        global _TRAY_REF
        _TRAY_REF = tray_icon
        try:
            return self._tray_state()
        except Exception:  # noqa: BLE001
            return {"supported": tray.available(), "icon": bool(tray_icon)}

    attach_tray._serializable = False  # type: ignore[attr-defined]

    def _tray_state(self) -> dict[str, Any]:
        set_ = self.store.settings
        icon = tray_ref()
        state = {"supported": tray.available(), "active": False, "icon": False, "error": None}
        try:
            state.update({k: v for k, v in tray.status(icon).items()})
        except Exception:  # noqa: BLE001
            pass
        state["background"] = bool(set_.get("tray_background"))
        state["hidden"] = bool(getattr(self._win, "_sa_hidden", False))
        return state

    def tray_hide(self) -> dict[str, Any]:
        if not self._win:
            return self._ok(hidden=False, message="앱 창을 찾지 못했습니다")
        try:
            self._win.hide()
            try:
                self._win._sa_hidden = True
            except Exception:  # noqa: BLE001
                pass
            return self._ok(hidden=True,
                            message="트레이로 숨겼습니다 · 트레이 아이콘을 누르면 다시 열립니다")
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    def tray_show(self) -> dict[str, Any]:
        if not self._win:
            return self._ok(hidden=False)
        was_hidden = bool(getattr(self._win, "_sa_hidden", False))
        try:
            self._win.show()
            try:
                self._win._sa_hidden = False
            except Exception:  # noqa: BLE001
                pass
            if was_hidden:
                # v2.0.6 — 숨어 있는 동안 건너뛴 자동 최신화를 다시 보이면 바로 한 번 맞춘다
                self._match_refresh["paused"] = None
                try:
                    __import__("threading").Thread(target=self.refresh_my_matches, daemon=True,
                                                   name="sa-match-resume").start()
                except Exception:  # noqa: BLE001 - 갱신 실패가 창 표시를 막지 않는다
                    log.debug("resume refresh could not start", exc_info=True)
            return self._ok(hidden=False)
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    def tray_state(self) -> dict[str, Any]:
        return {"ok": True, "tray": self._tray_state(), "state": self._build_state()}

    # ------------------------------------------------------------ v1.0.0 · 인게임 오버레이
    def _cleanup_cache_once(self) -> None:
        """하루 한 번, 30일 지난 넥슨 매치 캐시만 정리한다 (기록·잔디 불변)."""
        try:
            last = str(self.store.data.get("cache_cleanup_at") or "")[:10]
            if last == today_str():
                self._cache_cleanup = {"ok": True, "skipped": True}
                return
            self._cache_cleanup = nexon.purge_expired_cache(30)
            self.store.data["cache_cleanup_at"] = now_iso()
            self.store.save()
            log.info("nexon cache cleanup · %s", self._cache_cleanup)
        except Exception:  # noqa: BLE001 - 정리 실패는 앱을 막지 않는다
            log.exception("cache cleanup failed")
            self._cache_cleanup = {"ok": False}

    _cleanup_cache_once._serializable = False  # type: ignore[attr-defined]

    def _known_names(self) -> list[str]:
        """OCR 보정에 쓸 이름 — 순위표 · 최근 파티원 · 내 닉네임."""
        names: list[str] = []
        me = (self.store.settings.get("nickname") or "").strip()
        if me:
            names.append(me)
        for row in self.store.leaderboard():
            name = str((row or {}).get("name") or "").strip()
            if name:
                names.append(name)
        try:
            for row in self._coplayers():
                if row.get("name"):
                    names.append(str(row["name"]))
        except Exception:  # noqa: BLE001
            pass
        return list(dict.fromkeys(n for n in names if n))[:80]

    _known_names._serializable = False  # type: ignore[attr-defined]

    def _map_entries_fast(self, names: list[str]) -> list[dict[str, Any]]:
        """파티원 맵 전적을 저장된 캐시에서만 모은다 (오버레이용 · API 0건)."""
        cache = self.store.barracks_cache()
        stored = self.store.data.get("party_maps") or {}
        entries: list[dict[str, Any]] = []
        for name in names:
            key = str(name or "").strip().lower()
            if not key:
                continue
            barracks = cache.get(name) or next(
                (b for b in cache.values() if str((b or {}).get("nickname") or "").lower() == key), None)
            maps = (barracks or {}).get("maps") or (stored.get(key) or {}).get("maps") or []
            entries.append({"name": name, "maps": maps,
                            "source": "cache" if maps else "none"})
        return entries

    _map_entries_fast._serializable = False  # type: ignore[attr-defined]


    # ---------------------------------------------------------- 내 전적 자동 최신화 (65초)
    def refresh_my_matches(self, force: bool = False) -> dict[str, Any]:
        """1분 5초마다 내 경기 목록을 새로 읽고, 새 판이면 병영수첩까지 다시 받는다.

        v1.0.1 (#12·#17) — 목록은 ``fresh=True`` 로 캐시를 건너뛰고(2콜),
        새 match_id 가 생겼을 때만 무거운 병영수첩 재구성을 한다.
        """
        nick = (self.store.settings.get("nickname") or "").strip()
        if not nick:
            return {"ok": False, "skipped": "닉네임이 없습니다"}
        try:
            client = self._client()
            before_calls = int(getattr(client, "calls", 0) or 0)
            ouid = client.resolve_ouid(nick)
            rows = client.recent_matches(ouid, 8, fresh=True)
        except Exception as exc:  # noqa: BLE001
            self._match_refresh["error"] = str(exc)
            return {"ok": False, "message": nexon.friendly_error(str(exc))}
        newest = str((rows[0] or {}).get("match_id") or "") if rows else ""
        seen = self._match_refresh.get("newest") or self._newest_stored_match(nick)
        stale = bool(getattr(client, "last_list_stale", False))
        self._match_refresh.update({"at": now_iso(), "newest": newest or seen, "checked": True,
                                    "error": None, "stale": stale})
        if not newest or (newest == seen and not force):
            # v2.2.9 — 65초 자동 최신화의 목록 조회도 사용량으로 기록(20초 안의 요청은 모아서)
            self._usage_bump(client, before_calls)
            out = {"ok": True, "changed": False, "newest": newest, "stale": stale}
            if stale:
                out["message"] = ("목록을 새로 받지 못했습니다 · 저장된 기록으로 확인했습니다")
            return out
        try:
            heavy = self._client(force=True)
            heavy_before = int(getattr(heavy, "calls", 0) or 0)
            barracks = nexon.build_barracks(heavy, nick, progress=None)
            self._usage_bump(heavy, heavy_before)
            self.store.barracks_cache()[barracks["nickname"]] = barracks
            self.store.add_barracks_snapshot(barracks)
            try:
                self.store.merge_play_days(barracks.get("matches") or [])
            except Exception:  # noqa: BLE001
                log.debug("play days merge failed after refresh", exc_info=True)
            self.store.save()
            self._upsert_member(self._member_from_barracks(barracks))
            try:
                self._queue_cloud_backup("matches")
            except Exception:  # noqa: BLE001 - 백업 예약이 최신화를 막지 않는다
                log.debug("cloud backup after matches failed", exc_info=True)
            self._match_refresh["newest"] = newest
            self._match_refresh["updated"] = now_iso()
            self._push_state()
            message = f"{barracks['nickname']} 전적 최신화 · {barracks['stats'].get('games')}판"
            if stale:
                message += " · 목록을 새로 받지 못해 저장된 기록 기준"
            return {"ok": True, "changed": True, "newest": newest, "stale": stale,
                    "message": message}
        except Exception as exc:  # noqa: BLE001
            self._match_refresh["error"] = str(exc)
            return {"ok": False, "message": nexon.friendly_error(str(exc))}

    refresh_my_matches._serializable = False  # type: ignore[attr-defined]

    def _newest_stored_match(self, nick: str) -> str:
        try:
            barracks = self.store.barracks_cache().get(nick) or {}
            matches = barracks.get("matches") or []
            return str(barracks.get("newest_match") or (matches[0].get("match_id") if matches else "") or "")
        except Exception:  # noqa: BLE001
            return ""

    _newest_stored_match._serializable = False  # type: ignore[attr-defined]

    def _push_state(self) -> None:
        """백그라운드 갱신 결과를 화면에 밀어 줌 (실패해도 조용히)."""
        window = self._win
        if window is None:
            return
        try:
            window.evaluate_js("window.AL && AL.stateReload ? AL.stateReload() : null")
        except Exception:  # noqa: BLE001
            log.debug("state push failed", exc_info=True)

    _push_state._serializable = False  # type: ignore[attr-defined]

    def _window_hidden(self) -> bool:
        """앱 창이 트레이로 숨겨졌거나 최소화돼 **화면에 보이지 않는지** (v2.0.6).

        보이지 않는 동안은 65초 자동 최신화를 건너뛰어 API 호출을 아낀다.
        창이 없는 테스트 · 헤드리스 환경은 False(막지 않는다).
        """
        window = self._win
        if window is None:
            return False
        if bool(getattr(window, "_sa_hidden", False)):
            return True
        for attr in ("_sa_minimized", "minimized"):
            try:
                if bool(getattr(window, attr, False)):
                    return True
            except Exception:  # noqa: BLE001 - 속성 조회 실패는 무시
                pass
        if os.name != "nt":
            return False
        handle = self._hwnd()
        if not handle:
            return False
        try:
            import ctypes

            user32 = winutil.win_lib("user32")  # type: ignore[attr-defined]
            if user32.IsIconic(ctypes.c_void_p(handle)):
                return True
            if not user32.IsWindowVisible(ctypes.c_void_p(handle)):
                return True
        except Exception:  # noqa: BLE001 - 조회 실패는 '보이는 중'으로 본다
            log.debug("window visibility check failed", exc_info=True)
        return False

    _window_hidden._serializable = False  # type: ignore[attr-defined]

    def start_match_auto_refresh(self, interval: float | None = None) -> None:
        """앱 시작 시 1회 + **65초(1분 5초)** 주기 내 전적 최신화 스레드 (#12).

        v2.0.6 — 창이 트레이·최소화로 가려져 있으면 이 주기의 API 호출을 건너뛰고,
        다시 보일 때부터 정상 주기로 돈다 (`.`match_refresh_state` 의 ``paused``).
        """
        import threading

        if self._match_thread and self._match_thread.is_alive():
            return
        if not (self.store.settings.get("nickname") or "").strip():
            return
        key = (self.store.settings.get("api_key") or "").strip()
        # 사용자 test_ 키(하루 1,000건)면 5분으로 늘려 한도를 지킨다
        base = MATCH_REFRESH_SECONDS if not key.startswith("test_") else 300
        self._match_interval = float(interval) if interval else float(base)
        self._match_stop.clear()

        def loop() -> None:
            while not self._match_stop.is_set():
                if self._window_hidden():
                    self._match_refresh["paused"] = "창 숨김 · 전적 최신화 대기"
                else:
                    self._match_refresh["paused"] = None
                    try:
                        self.refresh_my_matches()
                    except Exception:  # noqa: BLE001
                        log.debug("match auto refresh failed", exc_info=True)
                if self._match_stop.wait(self._match_interval):
                    return

        self._match_thread = threading.Thread(target=loop, name="sa-match-auto", daemon=True)
        self._match_thread.start()

    start_match_auto_refresh._serializable = False  # type: ignore[attr-defined]

    def match_refresh_state(self) -> dict[str, Any]:
        paused = self._window_hidden()
        return {"ok": True, "interval": getattr(self, "_match_interval", MATCH_REFRESH_SECONDS),
                **self._match_refresh, "paused": paused,
                "pause_reason": "창 숨김 · 전적 최신화 대기" if paused else None}

    # ------------------------------------------------------------ 오버레이 공개 API
    def _store_nick(self) -> str:
        return (self.store.settings.get("nickname") or "").strip()

    _store_nick._serializable = False  # type: ignore[attr-defined]

    def _mb_scan_names(self, limit: int = 10) -> list[str]:
        """대기실 OCR 로 마지막에 읽은 5칸 (메모리 → 저장된 스캔)."""
        rows = list(getattr(self, "_last_scan", None) or [])
        if not rows:
            try:
                rows = list(self.store.scan_cache().get("last_scan") or [])
            except Exception:  # noqa: BLE001
                rows = []
        names = [str((r or {}).get("name") or "").strip() for r in rows if isinstance(r, dict)]
        return [n for n in names if n][:limit]

    def _mb_last_teams(self) -> dict[str, Any]:
        me = self._store_nick()
        if not me:
            return {}
        try:
            return party_lobby.last_match_teams(self._client(), me)
        except Exception:  # noqa: BLE001 - API 키 없음·오프라인이면 조용히 비운다
            log.debug("match board last teams failed", exc_info=True)
            return {}

    def _mb_names(self, mode: str, names: Any) -> tuple[list[str], str]:
        """매치 보드에 올릴 닉네임 + 출처(scan·match·manual·leaderboard)."""
        wanted = v140.split_targets(names, limit=10) if names else []
        if wanted:
            return wanted, "manual"
        if mode == "lobby":
            scan = self._mb_scan_names(5)
            if scan:
                return scan, "scan"
            teams = self._mb_last_teams()
            mine = [str(r.get("name") or "").strip() for r in (teams.get("rows") or [])
                    if isinstance(r, dict) and r.get("team") == "mine"]
            mine = [n for n in mine if n][:MB_SLOTS]
            if mine:
                return mine, "match"
        else:
            teams = self._mb_last_teams()
            rows = teams.get("rows") or []
            mine = [str(r.get("name") or "").strip() for r in rows
                    if isinstance(r, dict) and r.get("team") == "mine"]
            opp = [str(r.get("name") or "").strip() for r in rows
                   if isinstance(r, dict) and r.get("team") == "opp"]
            mine, opp = [n for n in mine if n][:MB_SLOTS], [n for n in opp if n][:MB_SLOTS]
            if mine or opp:
                return mine + opp, "match"
        try:
            lb = [str(m.get("name") or "").strip() for m in (self.store.leaderboard() or [])
                  if isinstance(m, dict)]
        except Exception:  # noqa: BLE001
            lb = []
        lb = list(dict.fromkeys([n for n in lb if n]))
        return lb[: (MB_SLOTS if mode == "lobby" else MB_SLOTS * 2)], "leaderboard"

    def match_board(self, mode: str = "lobby", names: Any = None, live: bool = False) -> dict[str, Any]:
        """매치 보드 한 화면분 — 대기실 5인 / 게임 시작 10인.

        · 기본은 저장된 병영수첩 캐시만 쓰고(빠름·호출 0), ``live=True`` 면 없는 이름만
          NEXON API 로 채운다.
        · 왼쪽 레일 '매치 보드' 탭과 F8 스크린샷 감시(``AL.showMatchBoard``)가 함께 쓴다.
        """
        try:
            mode = "match10" if str(mode) == "match10" else "lobby"
            me = self._store_nick()
            wanted, source = self._mb_names(mode, names)
            cache = self.store.barracks_cache()
            client = None
            before_calls = 0
            players: list[dict[str, Any]] = []
            used: list[dict[str, Any]] = []
            for name in wanted[:(MB_SLOTS if mode == "lobby" else MB_SLOTS * 2)]:
                # v2.2.4 — OCR·입력 표기가 저장된 키와 대소문자가 달라도 찾는다
                # v2.2.6 — 공백·마침표까지 접은 이름(`nick_key`)으로 한 곳에서 처리
                barracks = _mb_cache_lookup(cache, name)
                if barracks:
                    used.append(barracks)
                    players.append(_mb_player_from_barracks(name, barracks, me))
                    continue
                if live:
                    try:
                        if client is None:
                            client = self._client()
                            before_calls = int(getattr(client, "calls", 0) or 0)
                        players.append(_mb_player_from_scout(v140.scout_player(client, name, me_rp=0), me))
                        source = "live"
                        continue
                    except Exception as exc:  # noqa: BLE001 - 한 명 실패가 화면을 막지 않는다
                        players.append(_mb_player_from_barracks(name, None, me))
                        players[-1]["error"] = nexon.friendly_error(str(exc))
                        continue
                players.append(_mb_player_from_barracks(name, None, me))
            if client is not None:
                # v2.2.9 — 매치 보드 라이브 조회도 사용량으로 기록
                self._usage_bump(client, before_calls)
            return self._mb_board_payload(mode, players, me, source, used, live=bool(live))
        except Exception as exc:  # noqa: BLE001
            return self._err(exc, players=[], teams={}, maps={"picks": [], "bans": []})

    def _mb_map_budget(self, players: int, *, interval: float | None = None) -> float:
        """맵 집계 시간 예산 — (호출 간격 + 응답 지연 여유) × 예상 호출 수.

        선수당 목록 호출 3회(닉네임 해석 1 + 랭크전 솔로·파티 2)와 상세
        ``min(MB_MAP_DETAIL_MAX, 인당 상한 × 인원)`` 를 더한다.  5인이면 15 + 75 = 90콜이라
        직접 API(0.13초)에서 11.7초이고, 응답 지연(콜당 ``MB_MAP_CALL_LATENCY``)까지
        넣어야 75판을 다 읽는다.  ``MB_MAP_BUDGET`` 이 상한이다 (v2.2.9 확장 · 백그라운드).
        """
        try:
            gap = float(interval if interval is not None else MB_MAP_CALL_INTERVAL)
        except (TypeError, ValueError):
            gap = MB_MAP_CALL_INTERVAL
        count = max(1, int(players or 0))
        detail = min(MB_MAP_DETAIL_MAX, MB_MAP_PER_PLAYER * count)
        planned = count * 3 + detail
        return min(float(MB_MAP_BUDGET),
                   max(float(MB_MAP_BUDGET_FLOOR),
                       (gap + MB_MAP_CALL_LATENCY) * planned + 0.4))

    def _mb_map_rows_live(self, names: Sequence[str], *, budget: float | None = None,
                          client: Any = None,
                          cancel: Any = None) -> list[dict[str, Any]]:
        """플레이어들의 최근 경기 → 병영수첩 모양(`maps`) 행 (v2.2.9 · v2.2.9 점검).

        대기실 5인 F8 · 선택 재조회는 `scouting.quick_scout` 만 돌려 랭크만 받아오고
        맵 전적(`maps`)은 가져오지 않는다.  여기서는 경기 목록(2콜 · 10분 캐시)과
        경기 상세(30일 캐시)로 맵 이름·승패·K/D 를 모아 `_mb_maps` 가 바로 쓰는 모양으로
        돌려준다.

        * 빈 칸·오인식 칸이 섞여 있어도 **조회에 성공한 이름만** 쓴다.
        * 상세 상한(MB_MAP_DETAIL_MAX = 인당 15판 × 5인 = 75)은 **선수별 라운드 로빈**으로 나눈다 —
          최근 경기 한 판씩 돌아가며 받아서, 앞 선수가 예산을 다 쓰고 뒷 선수가 `detail=None` 이
          되는 일을 막는다.  한 선수가 가져가는 상세는 ``MB_MAP_PER_PLAYER`` 판까지다.
        * 상세는 30일 디스크 캐시(`match_detail_cached`)에 남는다.  캐시에 있는 판은 **새 호출
          상한(``detail_calls``)에서 차감하지 않고**, 그 다음 미조회 판부터 이어서 채운다
          (15 → 30 → 45 → 50판).
        * 병영수첩 `maps` 가 있는 선수는 상세를 읽지 않고 그 값을 그대로 쓴다 (`source="barracks"`).
        * 상세를 못 읽은 판은 **집계에서 뺍니다.**  `nexon.aggregate` 가 그것을
          `"기타"` 행으로 만들면 없는 맵 전적이 생기기 때문입니다.
        * 확인 판수(`checked_games`/`total_games`)와 선수별 호출 수를 함께 돌려준다.
        * ``cancel``(``threading.Event``)이 서면 **바로 멈춘다** — 새 F8 스크린샷이 들어와
          이전 맵 계산이 쓸모없어졌을 때 남은 API 콜을 쓰지 않게 한다 (v2.2.9).
        * 실패는 조용히 건너뛴다 — 맵 패널 때문에 F8 분석이 느려지면 안 된다.
        """
        wanted = [str(n or "").strip() for n in names if str(n or "").strip()][:MB_SLOTS]
        if not wanted:
            return []
        started = time.monotonic()
        per_player: list[dict[str, Any]] = []
        rows_by_name: dict[str, dict[str, Any]] = {}
        try:
            client = client or self._client()
        except Exception:  # noqa: BLE001 - 클라이언트를 만들 수 없으면 맵 패널만 빈다
            log.debug("mb live maps · client unavailable", exc_info=True)
            return []
        before_calls = int(getattr(client, "calls", 0) or 0)
        interval = float(getattr(client, "min_interval", MB_MAP_CALL_INTERVAL)
                         or MB_MAP_CALL_INTERVAL)
        if budget is None:
            budget = self._mb_map_budget(len(wanted), interval=interval)
        budget = float(budget)
        detail_calls = 0

        def stopped() -> bool:
            if cancel is not None and bool(getattr(cancel, "is_set", lambda: False)()):
                return True
            return time.monotonic() - started > budget

        # 0) 병영수첩에 맵 전적이 있는 선수는 상세를 읽지 않고 그 값을 그대로 쓴다 (v2.2.9)
        try:
            cache = self.store.barracks_cache() or {}
        except Exception:  # noqa: BLE001 - 캐시를 못 읽으면 최근 경기로 간다
            cache = {}
        index = _mb_barracks_index(cache) if cache else {}
        pending: list[str] = []
        for name in wanted:
            entry = _mb_cache_lookup(cache, name, index) if cache else None
            bmaps = _mb_barracks_map_rows(entry)
            if bmaps:
                rows_by_name[name] = {"nickname": name, "maps": bmaps, "source": "barracks",
                                      "checked_games": 0, "total_games": 0, "detail_calls": 0}
            else:
                pending.append(name)

        # 1) 선수별 최근 경기 목록 (최근 경기부터)
        for name in pending:
            if stopped():
                break
            try:
                ouid = name if v140.is_ouid(name) else client.resolve_ouid(name)
            except Exception:  # noqa: BLE001 - 없는 이름·한도 초과는 건너뛴다
                continue
            rows: list[dict[str, Any]] = []
            try:
                fetcher = getattr(client, "recent_matches", None)
                if callable(fetcher):
                    rows = [m for m in (fetcher(ouid, MB_MAP_LOOKBACK) or [])
                            if isinstance(m, dict)]
                else:
                    for mtype in getattr(nexon, "MATCH_TYPES", ()):  # 옛·테스트 클라이언트
                        rows.extend(client.matches(ouid, mtype))
                rows.sort(key=nexon.match_time, reverse=True)
                rows = rows[:MB_MAP_LOOKBACK]
            except Exception:  # noqa: BLE001
                continue
            if not rows:
                continue
            per_player.append({"name": name, "rows": rows,
                               "details": [None] * len(rows), "detail_calls": 0})

        # 2) 상세는 최근 경기부터 한 판씩 **선수별 라운드 로빈**
        details_left = MB_MAP_DETAIL_MAX
        depth = 0
        while details_left > 0 and per_player and depth < MB_MAP_LOOKBACK:
            if stopped():
                break
            for entry in per_player:
                if depth >= len(entry["rows"]):
                    continue
                # 인당 상한 — 한 선수가 상세를 독식하지 않는다 (v2.2.9)
                if int(entry["detail_calls"]) >= MB_MAP_PER_PLAYER:
                    continue
                mid = str(entry["rows"][depth].get("match_id") or "")
                if not mid:
                    continue
                detail: dict[str, Any] | None = None
                try:
                    cached = getattr(client, "match_detail_cached", None)
                    if callable(cached):
                        detail = cached(mid)
                except Exception:  # noqa: BLE001 - 캐시 조회 실패는 새 조회로 넘긴다
                    detail = None
                if detail is None:
                    if details_left <= 0 or stopped():
                        break
                    try:
                        detail_calls += 1
                        entry["detail_calls"] += 1
                        detail = client.match_detail(mid)
                    except Exception:  # noqa: BLE001 - 상세 하나 실패는 그 판만 건너뛴다
                        detail = None
                    details_left -= 1
                entry["details"][depth] = detail
            depth += 1

        # 3) 상세를 읽은 판만 집계한다 — 못 읽은 판은 "기타" 로 만들지 않고 뺀다.
        #    상세를 하나도 못 읽은 선수도 **진행률을 위해 행은 남긴다** (maps 는 빈 목록).
        for entry in per_player:
            pairs = [(row, det) for row, det in zip(entry["rows"], entry["details"])
                     if _mb_detail_map(det)]
            total = len(entry["rows"])
            checked = len(pairs)
            row = {"nickname": entry["name"], "maps": [], "source": "recent",
                   "checked_games": checked, "total_games": total,
                   "detail_calls": entry["detail_calls"]}
            if not checked:
                log.info("mb live maps · %s detail=0/%d → 맵 없이 진행률만", entry["name"], total)
                rows_by_name[entry["name"]] = row
                continue
            try:
                maps = (nexon.aggregate([p[0] for p in pairs], [p[1] for p in pairs],
                                        entry["name"]) or {}).get("maps") or []
            except Exception:  # noqa: BLE001 - 집계 실패는 그 사람만 건너뛴다
                rows_by_name[entry["name"]] = row
                continue
            cleaned = [{"map": str(m.get("map") or "").strip(),
                        "games": int(m.get("games") or 0),
                        "win": float(m.get("win") or 0),
                        "kd": m.get("kd")}
                       for m in maps if isinstance(m, dict)
                       and str(m.get("map") or "").strip()
                       and str(m.get("map") or "").strip() != "기타"
                       and int(m.get("games") or 0) > 0]
            log.info("mb live maps · %s list=1 detail=%d checked=%d/%d maps=%d",
                     entry["name"], entry["detail_calls"], checked, total, len(cleaned))
            row["maps"] = cleaned
            rows_by_name[entry["name"]] = row
        out = [rows_by_name[name] for name in wanted if name in rows_by_name]
        log.info("mb live maps · players=%d details=%d/%d %.1fs (budget %.1fs, gap %.2fs)",
                 len(per_player), detail_calls, MB_MAP_DETAIL_MAX,
                 time.monotonic() - started, budget, interval)
        # 경기 목록·상세로 실제 호출이 나갔으면 사용량에도 더한다 (v2.2.9).
        try:
            if int(getattr(client, "calls", 0) or 0) > before_calls:
                self._usage_bump(client, before_calls)
        except Exception:  # noqa: BLE001
            log.debug("mb live maps usage bump failed", exc_info=True)
        return out

    def _mb_maps_from_players(self, players: Sequence[dict[str, Any]], me: str,
                              *, cancel: Any = None,
                              budget: float | None = None) -> dict[str, Any] | None:
        """조회 성공한 카드들(또는 내 기록)의 최근 경기로 강한/약한 맵 TOP 3 (v2.2.9).

        * 대상은 **선수당 최근 50판**이고, 한 번에 새로 읽는 상세는 인당 15판(5인 75판)까지다.
          상세는 30일 캐시에 남아 다음 조회에서 저장된 판을 건너뛰고 이어서 채운다.
        * 표시는 ``nexon.MAP_MIN``(5판) 이상인 맵만 — 5판 이상 맵이 하나도 없으면
          ``collecting`` 을 켜고 ``per_player``(확인 m판 / 50판)를 넘겨 화면이
          '자료 모으는 중 (m/50판)' 을 그리게 한다.  2·1판짜리 맵으로 TOP3 를 만들지 않는다.
        * 병영수첩 `maps` 가 있는 선수는 상세를 읽지 않고 그 값이 행에 들어 온다.
        * ``cancel``(``threading.Event``)은 백그라운드 채우기(_f8_maps_worker)가 새 F8
          스크린샷으로 중단될 때 넘어온다 — 서면 상세 조회를 더 하지 않는다 (v2.2.9).
        """
        def stopped() -> bool:
            return cancel is not None and bool(getattr(cancel, "is_set", lambda: False)())

        names = [str((p or {}).get("name") or "").strip() for p in players
                 if isinstance(p, dict) and not p.get("error")]
        names = [n for n in dict.fromkeys(names) if n]
        rows = self._mb_map_rows_live(names, cancel=cancel, budget=budget)
        if stopped():
            return None
        if not rows and me:
            rows = self._mb_map_rows_live([me], cancel=cancel, budget=budget)
        if stopped():
            return None
        if not rows:
            return None
        maps = _mb_maps(rows, min_games=MB_MAP_MIN)
        live_rows = [r for r in rows if str(r.get("source") or "") == "recent"]
        owner_rows = [r for r in rows if r.get("maps")]
        owners = len(owner_rows)
        maps["recent"] = bool(live_rows)
        maps["owners"] = owners
        # v2.2.9 — 상세를 못 읽어 집계에서 뺸 판이 있다.  화면이 '확인 m판 / 50판'을
        #   그릴 수 있게 확인 판수를 함께 넘긴다 (팀 합계 + 선수당 바닥값).
        maps["checked_games"] = sum(int(r.get("checked_games") or 0) for r in live_rows)
        maps["total_games"] = sum(int(r.get("total_games") or 0) for r in live_rows)
        checks = [int(r.get("checked_games") or 0) for r in live_rows]
        totals = [int(r.get("total_games") or 0) for r in live_rows]
        maps["per_player"] = {
            "checked": min(checks) if checks else 0,
            "total": min(MB_MAP_LOOKBACK, min(totals)) if totals else 0,
            "players": len(live_rows),
        }
        # 5판 이상인 맵이 하나도 없으면 TOP3 대신 '자료 모으는 중 (m/50판)'
        maps["collecting"] = not maps.get("picks") and not maps.get("bans")
        basis_names = [str(r.get("nickname") or "") for r in (owner_rows or rows)]
        if me and len(basis_names) == 1 \
                and party_lobby.nick_key(basis_names[0]) == party_lobby.nick_key(me):
            maps["basis"] = "me"
        elif basis_names:
            maps["basis"] = "team"
        else:
            maps["basis"] = "none"
        if maps["basis"] == "me":
            maps["owner"] = me
        return maps

    def _mb_board_payload(self, mode: str, players: list[dict[str, Any]], me: str,
                          source: str, used: Sequence[dict[str, Any]] | None = None,
                          *, live: bool = False, split: dict[str, Any] | None = None,
                          extra: dict[str, Any] | None = None,
                          defer_maps: bool = False) -> dict[str, Any]:
        """선수 카드 목록 → 매치 보드 한 화면분 (탭·F8 이 같은 모양을 쓴다).

        ``split`` = ``{"ours": [...], "theirs": [...]}`` — F8 10인처럼 **팀이 이미
        나뉘어** 있으면 그 목록을 그대로 쓴다.  v2.1.x 는 이름을 한 줄로 펴 놓고
        5명씩 잘라서, 상단에서 1칸이라도 못 읽으면 하단 선수가 상단으로 올라왔다.

        ``defer_maps`` — 대기실 5인에서 **맵만 나중에** 채운다(v2.2.9).  병영 캐시에 맵이
        있으면 그걸 쓰고, 없으면 ``maps:"basis": "pending"`` 으로 표시해 화면이
        '맵 불러오는 중'을 그리게 한다.  실제 채우기는 ``_start_f8_maps`` 가 한다.
        """
        if mode == "match10":
            ours = theirs = None
            if split:
                ours = list(split.get("ours") or [])[:MB_SLOTS]
                theirs = list(split.get("theirs") or [])[:MB_SLOTS]
            if ours is None:
                # 옛 경로(이름만 넘어온 탭 입력) — source 가 f8/match 면 첫 5명이 상단.
                # v2.2.1 — `_f8_build` 는 source="f8-live" 를 쓰므로 앞자리로 본다.
                family = str(source or "").split("-")[0]
                cut = (MB_SLOTS if len(players) >= MB_SLOTS * 2 or family in ("f8", "match")
                       else max(1, (len(players) + 1) // 2))
                ours, theirs = players[:cut][:MB_SLOTS], players[cut:cut + MB_SLOTS]
            teams = {"ours": {"label": "상단 5명", "role": "우리 팀", "players": ours},
                     "theirs": {"label": "하단 5명", "role": "상대 팀", "players": theirs}}
        else:
            teams = {"ours": {"label": "대기실 5인", "role": "우리 팀", "players": players[:MB_SLOTS]},
                     "theirs": {"players": []}}
        # v2.2.1 — 카드마다 (팀, 칸 번호)를 붙인다.  화면이 '이 칸만 재조회'를 부를 때
        # 팀·순서를 그대로 지정할 수 있어, 다시 조회해도 상단/하단 배치가 안 바뀐다.
        for team, bucket in (("ours", teams["ours"].get("players") or []),
                             ("theirs", teams["theirs"].get("players") or [])):
            for index, card in enumerate(bucket):
                if isinstance(card, dict):
                    card["team"], card["slot"] = team, index
        # v2.2.2 — 10인 매치는 상단·하단 팀별로 K/D 최고 선수 1명에게 ACE 뱃지
        # (솔로+파티 합산 10판 이상만 후보 · 팀 정보도 함께 남겨 화면·테스트가 읽는다)
        aces: dict[str, Any] = {}
        if mode == "match10":
            for team, bucket in (("ours", teams["ours"].get("players") or []),
                                 ("theirs", teams["theirs"].get("players") or [])):
                ace = _mb_mark_ace(bucket)
                if ace is not None:
                    aces[team] = {"name": ace.get("name"), "slot": ace.get("slot"),
                                  "kd": ace.get("kd_total"), "games": ace.get("ace_games")}
        used_rows = [b for b in (used or []) if isinstance(b, dict)]
        maps = _mb_maps(used_rows)
        if not maps["picks"] and not maps["bans"] and me:
            # v2.2.6 — 대기실 5인의 병영수첩이 아직 없으면 맵 패널이 통째로 비었다.
            #   그때는 **내 병영수첩** 맵 전적으로 채우고 '내 기록 기준'임을 함께 남긴다
            #   (라이브 스카우팅은 랭크 요약만 돌려줘 맵 전적이 없다).
            own = _mb_cache_lookup(self.store.barracks_cache(), me)
            if own:
                own_maps = _mb_maps([own])
                if own_maps["picks"] or own_maps["bans"]:
                    own_maps["basis"], own_maps["owner"] = "me", me
                    own_maps["owners"] = 1
                    maps = own_maps
        if (not maps["picks"] and not maps["bans"] and live and mode == "lobby"
                and not defer_maps):
            # v2.2.9 — 병영 캐시까지 비면 **조회 성공한 팀원의 최근 경기**로 맵을 모은다.
            #   (빈 칸·오인식 칸이 섞여 있어도 채워진 이름만 쓴다. 상한은 헬퍼 안에)
            try:
                live_maps = self._mb_maps_from_players(players, me,
                                                      budget=MB_FOREGROUND_MAP_BUDGET)
            except Exception:  # noqa: BLE001 - 맵 패널 때문에 보드를 막지 않는다
                log.debug("mb live maps failed", exc_info=True)
                live_maps = None
            if live_maps:
                maps = live_maps
        if "basis" not in maps:
            names = [str((b or {}).get("nickname") or "").strip() for b in used_rows]
            names = [n for n in names if n]
            owners = len(names)
            maps["owners"] = owners
            maps["basis"] = ("me" if owners == 1 and me and party_lobby.nick_key(names[0]) == party_lobby.nick_key(me)
                             else "team" if owners else "none")
            if maps["basis"] == "me":
                maps["owner"] = me
        if (defer_maps and live and mode == "lobby"
                and not maps["picks"] and not maps["bans"]):
            # v2.2.9 — 병영 캐시에도 없으면 기다리지 않는다.  화면은 '맵 불러오는 중'을
            #   먼저 그리고, 맵은 데몬 스레드가 채워 AL.updateMaps 로 패널만 다시 그린다.
            maps = {"picks": [], "bans": [], "sample": 0, "basis": "pending",
                    "owners": len([b for b in used_rows if (b or {}).get("nickname")])}
        found = len([p for p in players if not p.get("error")])
        label = "대기실 5인" if mode == "lobby" else "10인 매치"
        return self._ok(mode=mode, me=me, players=players, teams=teams, maps=maps,
                        source=source, at=now_iso(), live=bool(live), aces=aces,
                        message=f"매치 보드 · {label} · {found}명", **(extra or {}))

    _mb_board_payload._serializable = False  # type: ignore[attr-defined]

    # ------------------------------------------------------------ v2.1.0 · F8 스크린샷
    def f8_dir(self) -> Path:
        """감시 폴더 — 설정값이 비어 있으면 `내 문서\\SuddenAttack\\ScreenShot`."""
        return f8watch.resolve_dir(self.store.settings.get("f8_watch_dir"))

    f8_dir._serializable = False  # type: ignore[attr-defined]

    def f8_state(self) -> dict[str, Any]:
        return self._f8_watcher().state()

    def _f8_watcher(self) -> f8watch.ScreenshotWatcher:
        if self._f8 is None:
            self._f8 = f8watch.ScreenshotWatcher(
                analyze=self._f8_analyze, on_result=self._f8_publish,
                folder_provider=self.f8_dir, data_dir=paths.data_dir())
        return self._f8

    _f8_watcher._serializable = False  # type: ignore[attr-defined]

    def start_f8_watch(self) -> dict[str, Any]:
        """앱 시작 시 스크린샷 감시를 켠다 (설정 ON 일 때만)."""
        settings = self.store.settings
        enabled = bool(settings.get("f8_watch_enabled", True))
        watcher = self._f8_watcher()
        if enabled:
            try:
                watcher.start()
            except Exception:  # noqa: BLE001 - 감시 실패가 앱 시작을 막지 않는다
                log.debug("f8 watcher could not start", exc_info=True)
        else:
            watcher.stop()
        return {"ok": True, "enabled": enabled, "watch": watcher.state()}

    start_f8_watch._serializable = False  # type: ignore[attr-defined]

    def apply_f8_watch(self) -> dict[str, Any]:
        """설정 변경(켜기/끄기·폴더)을 감시기에 바로 반영한다."""
        enabled = bool(self.store.settings.get("f8_watch_enabled", True))
        watcher = self._f8_watcher()
        folder = self.f8_dir()
        if not enabled:
            watcher.stop()
        elif (not watcher.is_running()
              or str(getattr(watcher, "_state", {}).get("folder") or "") != str(folder)):
            # v2.1.3 2-2 — 폴더가 실제로 바뀌었을 때만 재시작한다.
            # (start() 가 _state["folder"] 를 지금 폴더로 다시 적는다)
            watcher.stop()
            watcher.start()
        return {"ok": True, "enabled": enabled, "watch": watcher.state()}

    apply_f8_watch._serializable = False  # type: ignore[attr-defined]

    def stop_f8_watch(self) -> None:
        if self._f8 is not None:
            self._f8.stop()

    stop_f8_watch._serializable = False  # type: ignore[attr-defined]

    def f8_watch_state(self) -> dict[str, Any]:
        """설정 화면용 — 감시 상태 + 마지막 분석 결과."""
        state = self._f8_watcher().state()
        return {"ok": True, "f8": {**state, "default_dir": str(f8watch.default_dir()),
                                   "feedback_form": banners_mod.FEEDBACK_FORM_SHORT_URL,
                                   "supported": os.name == "nt"}}

    def f8_set_dir(self, path: str = "") -> dict[str, Any]:
        """감시 폴더 변경 (빈 값이면 기본 폴더)."""
        value = str(path or "").strip()[:400]
        if value:
            folder = f8watch.resolve_dir(value)
            if not folder.is_dir():
                return self._err(f"폴더를 찾지 못했습니다 · {folder}")
            if not os.access(folder, os.R_OK):
                return self._err(f"폴더를 읽을 수 없습니다 · {folder}")
        self.store.update_settings({"f8_watch_dir": value})
        # v2.1.3 2-1 — 옛 감시기를 그냥 버리면 옛 스레드가 계속 폴더를 훑어
        # 스레드가 2개(이상)로 늘어난다. 교체 전에 멈추고 끝나기를 기다린다.
        old = self._f8
        if old is not None:
            old.stop()
        self._f8 = None
        self.start_f8_watch()
        return {"ok": True, "state": self._build_state(),
                "message": f"감시 폴더 · {self.f8_dir()}"}

    def f8_open_dir(self) -> dict[str, Any]:
        """감시 폴더를 탐색기로 연다 (없으면 만든 뒤 연다)."""
        folder = self.f8_dir()
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return self._err(f"폴더를 만들지 못했습니다 · {exc}")
        result = winutil.open_folder(str(folder))
        return {**result, "folder": str(folder),
                "message": (result.get("message") if isinstance(result, dict) else "") or f"폴더 · {folder}"}

    def f8_scan(self, path: str = "") -> dict[str, Any]:
        """스크린샷 한 장을 지금 분석한다.  path 가 비면 가장 최근 파일."""
        try:
            target = Path(path) if str(path or "").strip() else self._f8_latest()
            if target is None:
                return self._err(f"스크린샷이 없습니다 · {self.f8_dir()} · "
                                "설정 → F8 탭에서 스크린샷 폴더를 확인해 주세요")
            result = self._f8_watcher().analyze_file(target)
            built = self._f8_build(result, live=True)
            return {"ok": bool(result.get("ok")), "analysis": result, "board": built.get("board"),
                    "message": result.get("message") or "",
                    "board_message": built.get("message") or ""}
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    def f8_board(self, path: str = "", *, live: bool = True) -> dict[str, Any]:
        """분석 결과로 매치 보드를 만들어 앱 화면(매치 보드 탭)까지 바꾼다."""
        try:
            target = Path(path) if str(path or "").strip() else self._f8_latest()
            if target is None:
                return self._err("스크린샷이 없습니다")
            result = f8watch.analyze(str(target), verify=self._f8_verify,
                                     known=self._known_names(),
                                     engine=self.store.settings.get("ocr_engine"))
            return self._f8_build(result, live=live)
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    def _f8_latest(self) -> Path | None:
        folder = self.f8_dir()
        try:
            files = [p for p in folder.iterdir() if p.is_file() and f8watch.is_image(p)]
        except OSError:
            return None
        if not files:
            return None
        return max(files, key=lambda p: p.stat().st_mtime)

    _f8_latest._serializable = False  # type: ignore[attr-defined]

    def _f8_analyze(self, path: str) -> dict[str, Any]:
        """감시 스레드가 부르는 분석 — OCR + NEXON 존재 확인(짧게), 스카우팅은 따로."""
        result = f8watch.analyze(path, verify=self._f8_verify, known=self._known_names(),
                                 engine=self.store.settings.get("ocr_engine"))
        if result.get("ok") and result.get("names"):
            rows = [{"slot": i, "name": name, "status": "ocr"}
                    for i, name in enumerate(result.get("names") or [])]
            self._last_scan = rows
            try:
                cache = self.store.scan_cache()
                cache["last_scan"] = rows
                cache["last_scan_at"] = now_iso()
                self.store.save()
            except Exception:  # noqa: BLE001 - 저장 실패가 분석을 막지 않는다
                log.debug("f8 scan cache save failed", exc_info=True)
        return result

    _f8_analyze._serializable = False  # type: ignore[attr-defined]

    def _f8_verify(self, names: Sequence[str]) -> set[str]:
        """OCR 후보 중 **실제 존재하는 닉네임**만 돌려준다 (v2.1.1).

        `디드` vs `메드` 같은 한 글자 오인식을 API 로 가린다.  후보는 슬롯당 3개씩
        최대 24건이고 병렬로 2.5초 안에 끝낸다.  실패·한도 초과는 조용히 무시하고
        OCR 투표 결과를 그대로 쓴다(분석을 막지 않는다).

        v2.2.4 — `nexon.resolve_ouid` 는 **성공만** 캐시하므로, 존재하지 않는 오인식
        후보는 매 스크린샷마다 프록시 호출을 다시 냈다.  없는 이름은 30분 기억해 건넌다.
        """
        wanted = [str(name).strip() for name in (names or []) if str(name or "").strip()][:24]
        if len(wanted) <= 1:
            return set()
        now = time.time()
        missing_cache = self._f8_missing_cache
        for key in [k for k, until in missing_cache.items() if until <= now]:
            missing_cache.pop(key, None)
        wanted = [name for name in wanted if name.lower() not in missing_cache]
        if len(wanted) <= 1:
            return set()
        try:
            client = self._client()
        except Exception:  # noqa: BLE001 - 키·프록시가 없으면 확인만 건너뛴다
            return set()

        def _one(name: str) -> str:
            try:
                client.resolve_ouid(name)
                return name
            except Exception as exc:  # noqa: BLE001 - 없는 닉네임·오류는 '미확인'
                # '없는 닉네임'만 기억한다 — 한도·네트워크 오류로 멀쩡한 이름을 막지 않는다
                if "찾지 못했습니다" in str(exc):
                    missing_cache[name.lower()] = time.time() + F8_MISSING_TTL
                return ""

        found: set[str] = set()
        pool = ThreadPoolExecutor(max_workers=6)
        try:
            futures = [pool.submit(_one, name) for name in wanted]
            done, _pending = futures_wait(futures, timeout=2.5)
            for future in done:
                try:
                    got = future.result()
                except Exception:  # noqa: BLE001
                    got = ""
                if got:
                    found.add(got)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        return found

    _f8_verify._serializable = False  # type: ignore[attr-defined]

    @staticmethod
    def _f8_team_names(mode: str, names: Sequence[str], result: dict[str, Any]) -> dict[str, list[str]]:
        """OCR 결과 → 팀별 닉네임 목록.  10인은 **상단/하단을 절대 섞지 않는다**.

        ``result["top"]``(Red Team 5칸) 과 ``result["bottom"]``(Blue Team 5칸)이
        따로 오면 그대로 팀으로 쓴다.  상단에서 1~2칸을 못 읽어도 하단 선수가
        상단으로 올라가지 않는다.  팀 정보가 없을 때(옛 결과·대기실)만 한 줄로 본다.
        """
        top = [str(n).strip() for n in (result.get("top") or []) if str(n or "").strip()]
        bottom = [str(n).strip() for n in (result.get("bottom") or []) if str(n or "").strip()]
        if mode == "match10" and (top or bottom):
            return {"ours": list(dict.fromkeys(top))[:MB_SLOTS],
                    "theirs": list(dict.fromkeys(bottom))[:MB_SLOTS]}
        return {"ours": list(dict.fromkeys(names))[:MB_SLOTS * 2], "theirs": []}

    @staticmethod
    def _f8_scout_pairs(names: Sequence[str], rows: Sequence[dict[str, Any]]
                        ) -> list[tuple[str, dict[str, Any] | None]]:
        """스카우팅 행을 **요청한 순서**의 닉네임과 짝짓는다.

        v2.2.1 — 예전에는 ``{row["name"]: row}`` 로 이름을 그대로 찾았다.  API 가
        돌려준 정식 표기(`f1sh` → `fIsh`)나 보정된 이름이 조금만 달라도 카드가
        '정보 없음'이 돼, 닉네임은 읽혔는데 전적이 비었다.  이제는 (1) `nick_key`
        로 접은 이름, (2) 개수가 같으면 응답 순서(=요청 순서)로 짝짓는다.
        """
        by_key: dict[str, dict[str, Any]] = {}
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            key = party_lobby.nick_key(row.get("name"))
            if key and key not in by_key:
                by_key[key] = row
        ordered = len(rows or []) == len(names)
        pairs: list[tuple[str, dict[str, Any] | None]] = []
        for index, name in enumerate(names):
            row = by_key.get(party_lobby.nick_key(name))
            if row is None and ordered:
                row = rows[index]
            pairs.append((name, row if isinstance(row, dict) else None))
        return pairs

    def _f8_build(self, result: dict[str, Any], *, live: bool = True,
                  defer_maps: bool = False) -> dict[str, Any]:
        """OCR 결과 → 매치 보드 payload (없는 사람만 NEXON API 로 병렬 조회).

        v2.2.1 — 팀 분리·예산·행 짝짓기를 고쳤다.

        * **팀**: 상단(Red)·하단(Blue) 이름을 따로 모아 카드를 만들고 ``split`` 으로
          넘긴다 — 5명씩 잘라 붙이지 않으므로 한 칸이 비어도 팀이 섞이지 않는다.
        * **전적**: 10명이면 12초(10명 초과 14초)까지 기다린다.  예전 5초는 닉네임
          해석에 절반을 쓰고 50콜을 2.5초에 몰아넣어 절반이 '조회 시간 초과'였다.
        * **짝짓기**: ``quick_scout`` 의 전체 행(``raw``)을 쓴다 — 화면용 슬림 행에는
          최근 5판(`recent5`)이 없어 칩이 비고, 무기도 한글 라벨로 바뀐다.
        * **맵(v2.2.9)**: ``defer_maps`` 면 대기실 5인의 맵 계산을 기다리지 않는다 —
          ``maps.basis="pending"`` 으로 보드를 먼저 내보내고 ``_start_f8_maps`` 가 뒤에서 채운다.
        """
        names = [str(n) for n in (result.get("names") or []) if str(n or "").strip()]
        mode = "match10" if result.get("screen") == "match10" else "lobby"
        if not names and not (result.get("top") or result.get("bottom")):
            return self._err(result.get("message") or "닉네임을 읽지 못했습니다", analysis=result)
        me = self._store_nick()
        wanted = self._f8_team_names(mode, names, result)
        flat = wanted["ours"] + wanted["theirs"]
        cache = self.store.barracks_cache() if live else {}
        index = _mb_barracks_index(cache)
        cards: dict[str, dict[str, Any]] = {}
        used: list[dict[str, Any]] = []
        missing: list[str] = []
        for name in flat:
            if name in cards or name in missing:
                continue
            # v2.2.6 — OCR 이름과 저장 이름의 대소문자·마침표 차이로 맵 전적이
            #   사라지지 않게 접은 이름으로도 찾는다(탭 경로와 같은 규칙).
            barracks = _mb_cache_lookup(cache, name, index) if live else None
            if barracks:
                used.append(barracks)
                cards[name] = _mb_player_from_barracks(name, barracks, me)
            else:
                missing.append(name)
        source = "f8"
        if missing and live:
            budget = F8_SCOUT_BUDGET_MANY if len(missing) > MB_SLOTS else F8_SCOUT_BUDGET
            before_calls = 0
            live_client = None
            try:
                client = self._client()
                live_client = client
                before_calls = int(getattr(client, "calls", 0) or 0)
                got = scouting.quick_scout(client, missing, budget=budget)
                rows = [row for row in (got.get("raw") or got.get("rows") or [])
                        if isinstance(row, dict)]
                for name, row in self._f8_scout_pairs(missing, rows):
                    if row and not row.get("error"):
                        cards[name] = _mb_player_from_scout(row, me)
                        source = "f8-live"
                    else:
                        fallback = _mb_player_from_barracks(name, None, me)
                        fallback["error"] = (row or {}).get("error") or "정보 없음"
                        cards[name] = fallback
                # v2.2.9 — F8 분석 1회를 로그인 사용자의 API 사용량으로 기록
                self._usage_bump(live_client, before_calls)
            except Exception as exc:  # noqa: BLE001 - API 실패는 빈 카드로
                log.debug("f8 live scouting failed", exc_info=True)
                for name in missing:
                    row = _mb_player_from_barracks(name, None, me)
                    row["error"] = nexon.friendly_error(str(exc))
                    cards[name] = row
        # v2.2.4 — live=False(저장된 캐시만)일 때도 빠진 이름을 빈 카드로 채운다.
        #   예전에는 cards[name] 에서 KeyError 로 실패했다(브리지에 공개된 메서드).
        for name in flat:
            if name not in cards:
                cards[name] = _mb_player_from_barracks(name, None, me)
        ours = [cards[name] for name in wanted["ours"]]
        theirs = [cards[name] for name in wanted["theirs"]]
        players = ours + theirs
        payload = self._mb_board_payload(
            mode, players, me, source, used, live=live,
            split={"ours": ours, "theirs": theirs} if mode == "match10" else None,
            defer_maps=bool(defer_maps and mode == "lobby"),
            extra={
                "f8": {"screen": result.get("screen"), "label": result.get("label"),
                       "file": os.path.basename(str(result.get("path") or "")),
                       "at": result.get("at") or now_iso(),
                       "classify_by": result.get("classify_by") or "",
                       "names": names, "size": list(result.get("size") or []),
                       "top": list(wanted["ours"]), "bottom": list(wanted["theirs"])}})
        # v2.2.9 — 맵 백그라운드가 '지금 보드'의 결과인지 가리는 토큰
        payload["token"] = self._next_f8_token()
        with self._f8_lock:
            self._f8_board = payload
        # v2.2.7 — 선택 재조회에서 '사용자가 고친 칸'을 보낼 수 있게 칸 그림을 기억한다.
        self._remember_feedback_crops(result, wanted, mode)
        pending = str((payload.get("maps") or {}).get("basis") or "") == "pending"
        return {"ok": bool(payload.get("ok")), "board": payload,
                "message": payload.get("message") or "", "maps_pending": pending}

    _f8_build._serializable = False  # type: ignore[attr-defined]

    def _remember_feedback_crops(self, result: dict[str, Any], wanted: dict[str, list[str]],
                                 mode: str) -> None:
        """보드에 올라간 칸 그림을 ``team:slot`` 으로 기억한다 (v2.2.7).

        선택 재조회는 화면이 보낸 이름만 받으므로, 그림은 F8 분석 때 잘라 둔 것만 쓸 수
        있다.  보드가 바뀔 때마다 새로 만들고, 실패하면 빈 dict 로 둔다.
        """
        self._f8_crops = {}
        if not ocr_feedback.enabled(self.store):
            return
        path = str(result.get("path") or "")
        rows = [row for row in (result.get("rows") or []) if isinstance(row, dict)]
        if not path or not rows:
            return
        try:
            from PIL import Image

            with Image.open(path) as handle:
                image = handle.convert("RGB")
        except Exception:  # noqa: BLE001 - 그림을 못 열면 피드백만 건너뛴다
            log.debug("f8 feedback crops open failed", exc_info=True)
            return
        by_name: dict[tuple[str, str], dict[str, Any]] = {}
        for row in rows:
            team = "theirs" if mode == "match10" and row.get("team") == "bottom" else "ours"
            by_name.setdefault((team, str(row.get("name") or "").strip()), row)
        crops: dict[str, dict[str, Any]] = {}
        for team in ("ours", "theirs"):
            for slot, name in enumerate(wanted.get(team) or []):
                row = by_name.get((team, str(name).strip()))
                if not row:
                    continue
                rect = (row.get("x"), row.get("y"), row.get("w"), row.get("h"))
                if any(value is None for value in rect):
                    continue
                data = ocr_feedback.crop_jpeg(image, rect)
                if not data:
                    continue
                crops[f"{team}:{slot}"] = {"jpeg": data,
                                           "ocr": str(row.get("ocr_raw") or ""),
                                           "name": str(name)}
        self._f8_crops = crops

    def _send_ocr_feedback(self, team: str, slot: int, previous: str, corrected: str,
                           mode: str) -> None:
        """선택 재조회가 **고친 이름으로 성공**한 칸만 익명 피드백으로 보낸다 (v2.2.7)."""
        try:
            if not corrected or corrected == previous:
                return
            crop = (self._f8_crops or {}).get(f"{team}:{slot}") or {}
            image = crop.get("jpeg")
            if not image:
                return
            f8 = (self._f8_board or {}).get("f8") or {}
            ocr_feedback.submit(self.store, name=corrected,
                                ocr_text=previous or str(crop.get("ocr") or ""),
                                image=image, layout=mode, team=team, slot=slot,
                                size=f8.get("size"))
        except Exception:  # noqa: BLE001 - 피드백이 보드 갱신을 막지 않는다
            log.debug("ocr feedback submit failed", exc_info=True)

    # ------------------------------------------------------------ v2.2.1 · 선택 재조회
    @staticmethod
    def _mb_requery_targets(targets: Any, ours: list[dict[str, Any]],
                            theirs: list[dict[str, Any]]) -> list[tuple[str, int, str]]:
        """화면이 보낸 재조회 대상 → ``[(team, slot, name)]``.

        * 화면은 ``[{"team": "ours", "slot": 0, "name": "고친닉네임"}, ...]`` 를 보낸다.
          ``name`` 이 비면 카드에 있던 이름을 쓴다(OCR 이 1글자 틀렸을 때 고쳐 보낼 수 있음).
        * 아무것도 지정하지 않으면 **실패한 칸(에러 카드)만** 다시 조회한다.
        """
        if isinstance(targets, str):
            try:
                targets = json.loads(targets)
            except ValueError:
                targets = []
        if isinstance(targets, dict):
            targets = [targets]
        asks: list[tuple[str, int, str]] = []
        seen: set[tuple[str, int]] = set()
        for item in targets or []:
            if not isinstance(item, dict):
                continue
            team = "theirs" if str(item.get("team") or "") == "theirs" else "ours"
            bucket = theirs if team == "theirs" else ours
            try:
                slot = int(item.get("slot"))
            except (TypeError, ValueError):
                continue
            if slot < 0 or slot >= len(bucket) or (team, slot) in seen:
                continue
            name = str(item.get("name") or "").strip() or str((bucket[slot] or {}).get("name") or "").strip()
            seen.add((team, slot))
            asks.append((team, slot, name))
        if not asks:
            for team, bucket in (("ours", ours), ("theirs", theirs)):
                for index, card in enumerate(bucket):
                    if (card or {}).get("error") and str((card or {}).get("name") or "").strip():
                        asks.append((team, index, str(card.get("name")).strip()))
        return asks

    def mb_requery(self, targets: Any = None) -> dict[str, Any]:
        """체크한 칸만 NEXON 에서 **다시** 조회해 보드를 그 자리에서 고친다 (v2.2.1).

        사용자 요청: "점수가 애매하게 높은애를 했을수도 있으니까, 칸마다 체크해서
        안뜬사람이랑 같이 재조회".  그래서

        * 요청한 칸의 이름만 골라 ``quick_scout`` 을 10초 예산으로 돌린다.
        * 받은 카드는 **그 칸에만** 넣는다 — 다른 칸과 상단/하단 배치는 그대로다.
        * 병영 캐시를 거치지 않고 ``client.force`` 로 API 캐시까지 건너뛴다.
          (방금 바뀐 랭크·전적을 보려는 것이므로 오래된 캐시는 의미가 없다)
        """
        try:
            with self._f8_lock:
                board = dict(self._f8_board or {})
            if not board:
                return self._err("재조회할 매치 보드가 없습니다 · F8 스크린샷을 먼저 읽어 주세요")
            # v2.2.9 — 재조회는 보드를 새로 만든다.  진행 중인 맵 채우기는 멈춘다.
            self._cancel_f8_maps()
            mode = "match10" if board.get("mode") == "match10" else "lobby"
            teams = board.get("teams") or {}
            ours = [dict(card) for card in ((teams.get("ours") or {}).get("players") or [])
                    if isinstance(card, dict)]
            theirs = [dict(card) for card in ((teams.get("theirs") or {}).get("players") or [])
                      if isinstance(card, dict)]
            asks = self._mb_requery_targets(targets, ours, theirs)
            if not asks:
                return self._err("다시 조회할 칸을 고르지 않았습니다 · 카드의 체크박스를 눌러 주세요")
            names = list(dict.fromkeys(name for _team, _slot, name in asks if name))
            if not names:
                return self._err("닉네임이 비어 있습니다 · 칸의 닉네임을 적어 주세요")
            me = self._store_nick()
            client = self._client()
            before_calls = int(getattr(client, "calls", 0) or 0)
            force = bool(getattr(client, "force", False))
            try:
                setattr(client, "force", True)
                got = scouting.quick_scout(client, names, budget=MB_REQUERY_BUDGET)
            finally:
                try:
                    setattr(client, "force", force)
                except Exception:  # noqa: BLE001 - 원래 값을 못 되돌려도 응답은 준다
                    log.debug("nexon force flag restore failed", exc_info=True)
            rows = [row for row in (got.get("raw") or got.get("rows") or [])
                    if isinstance(row, dict)]
            # v2.2.9 — 선택 재조회 1회를 로그인 사용자의 API 사용량으로 기록
            self._usage_bump(client, before_calls)
            if got.get("busy") or not rows:
                # 같은 이름을 감시기가 지금 조회 중이면 결과가 비어 온다 — 그때 카드를
                # 지우면 잘 보이던 전적이 '정보 없음'으로 바뀌므로 보드를 건드리지 않는다.
                return self._err(got.get("message") or "지금 조회 중입니다 · 잠시 뒤 다시 시도해 주세요")
            found = {name: row for name, row in self._f8_scout_pairs(names, rows)}
            done = 0
            fixed: list[str] = []
            for team, slot, name in asks:
                bucket = theirs if team == "theirs" else ours
                if slot < 0 or slot >= len(bucket):
                    continue
                # v2.2.7 — 카드에 있던 이름(사용자가 고치기 전)과 비교해 '고친 칸'만 피드백한다.
                previous = str((bucket[slot] or {}).get("name") or "").strip()
                row = found.get(name)
                if row and not row.get("error"):
                    card = _mb_player_from_scout(row, me)
                    done += 1
                    self._send_ocr_feedback(team, slot, previous, name, mode)
                else:
                    card = _mb_player_from_barracks(name, None, me)
                    card["error"] = (row or {}).get("error") or "정보 없음"
                card["team"], card["slot"] = team, slot
                bucket[slot] = card
                fixed.append(str(card.get("name") or name))
            payload = self._mb_board_payload(
                mode, ours + theirs, me,
                "f8-live" if done else (board.get("source") or "f8"), [], live=True,
                split={"ours": ours, "theirs": theirs} if mode == "match10" else None,
                extra={"f8": dict(board.get("f8") or {})})
            # v2.2.9 — 대기실 보드는 이전 맵 패널을 그대로 쓰되, 비어 있거나 이번 재조회로
            #   새로 채워진 선수가 있으면 그 선수(또는 내) 최근 경기로 강한/약한 맵을 채운다.
            previous_maps = board.get("maps") or {}
            need_maps = (mode == "lobby" and (not previous_maps.get("picks") or bool(done)))
            live_maps = None
            if need_maps:
                try:
                    live_maps = self._mb_maps_from_players(ours + theirs, me,
                                                           budget=MB_FOREGROUND_MAP_BUDGET)
                except Exception:  # noqa: BLE001 - 재조회 결과를 맵 때문에 버리지 않는다
                    log.debug("mb requery maps failed", exc_info=True)
                    live_maps = None
            # 새로 모은 판이 아직 5판 기준을 못 넘으면(collecting) 이전 TOP3 를 그대로 둔다.
            if live_maps and (not live_maps.get("collecting") or not previous_maps.get("picks")):
                payload["maps"] = live_maps
            elif previous_maps:
                # 맵 패널은 이번 재조회와 무관하다 — 이전 값을 그대로 유지한다.
                payload["maps"] = previous_maps
            # v2.2.9 — 재조회 결과에도 새 토큰 (뒤쳐진 맵 결과가 덮지 않게)
            payload["token"] = self._next_f8_token()
            with self._f8_lock:
                self._f8_board = payload
            return {"ok": True, "board": payload, "requeried": fixed,
                    "message": f"선택 {len(asks)}칸 재조회 · {done}/{len(asks)}명 완료"}
        except Exception as exc:  # noqa: BLE001 - 실패는 화면에 메시지로
            return self._err(exc)

    def _f8_publish(self, result: dict[str, Any]) -> None:
        """감시 결과를 화면에 반영 — OS 창을 끌어올리지 않고 앱 탭만 바꾼다.

        v2.2.9 — 대기실 5인은 **보드를 먼저** 띄우고, 맵 패널(인당 10판 · 최대 50콜)은
        데몬 스레드가 뒤에서 채워 ``AL.updateMaps`` 로 그 패널만 다시 그린다.  예전에는
        맵 계산(최대 9초)이 끝나야 보드가 떠서 F8을 읽자마자 화면이 늦게 바뀌었다.
        """
        board: dict[str, Any] | None = None
        pending_maps = False
        if result.get("ok"):
            try:
                built = self._f8_build(result, live=True, defer_maps=True)
                board = built.get("board")
                pending_maps = bool(built.get("maps_pending"))
            except Exception:  # noqa: BLE001 - 한 장 실패는 다음 스크린샷으로
                log.exception("f8 board build failed")
        window = self._win
        if window is None:
            return
        try:
            if board:
                window.evaluate_js(
                    "window.AL && AL.showF8Board ? AL.showF8Board(%s) : null"
                    % json.dumps(board, ensure_ascii=False))
                if pending_maps:
                    self._start_f8_maps(board)
            else:
                window.evaluate_js(
                    "window.AL && AL.f8Notice ? AL.f8Notice(%s) : null"
                    % json.dumps({"message": result.get("message") or "",
                                  "screen": result.get("screen"),
                                  "label": result.get("label") or ""}, ensure_ascii=False))
        except Exception:  # noqa: BLE001 - 화면이 없으면 조용히
            log.debug("f8 push failed", exc_info=True)

    _f8_publish._serializable = False  # type: ignore[attr-defined]

    # ------------------------------------------------- v2.2.9 · 맵 패널 백그라운드 채우기
    def _next_f8_token(self) -> int:
        """보드마다 새 토큰 — 뒤쳐진 맵 결과가 지금 보드를 덮어쓰지 않게 한다."""
        with self._f8_lock:
            self._f8_token = int(getattr(self, "_f8_token", 0) or 0) + 1
            return self._f8_token

    _next_f8_token._serializable = False  # type: ignore[attr-defined]

    def _cancel_f8_maps(self) -> None:
        """진행 중인 맵 채우기에 중단 신호 — 남은 API 콜을 쓰지 않게 한다."""
        with self._f8_lock:
            event = self._f8_map_cancel
        if event is not None:
            try:
                event.set()
            except Exception:  # noqa: BLE001 - 이미 끝난 이벤트는 무시
                log.debug("f8 map cancel failed", exc_info=True)

    _cancel_f8_maps._serializable = False  # type: ignore[attr-defined]

    def _start_f8_maps(self, board: dict[str, Any]) -> Any:
        """보드를 띄운 뒤 맵 패널만 데몬 스레드로 채운다 (v2.2.9)."""
        self._cancel_f8_maps()
        cancel = __import__("threading").Event()
        with self._f8_lock:
            self._f8_map_cancel = cancel
        token = int(board.get("token") or 0)
        players = [dict(card)
                   for team in ("ours", "theirs")
                   for card in ((((board.get("teams") or {}).get(team) or {}).get("players")) or [])
                   if isinstance(card, dict)]
        me = str(board.get("me") or "")
        thread = __import__("threading").Thread(
            target=self._f8_maps_worker, args=(token, players, me, cancel),
            name="f8-maps", daemon=True)
        with self._f8_lock:
            alive = [t for t in self._f8_map_threads if getattr(t, "is_alive", lambda: False)()]
            self._f8_map_threads = alive + [thread]
            self._f8_map_thread = thread
        thread.start()
        return thread

    _start_f8_maps._serializable = False  # type: ignore[attr-defined]

    def _f8_maps_worker(self, token: int, players: list[dict[str, Any]], me: str,
                        cancel: Any) -> None:
        """데몬 스레드 본체 — 맵을 계산해 지금 보드에만 반영한다."""
        if cancel.is_set():
            return
        try:
            maps = self._mb_maps_from_players(players, me, cancel=cancel)
        except Exception:  # noqa: BLE001 - 맵 패널 때문에 보드를 망치지 않는다
            log.debug("f8 background maps failed", exc_info=True)
            maps = None
        if cancel.is_set():
            return
        payload = maps or {"picks": [], "bans": [], "sample": 0, "basis": "none", "owners": 0}
        if not self._apply_f8_maps(token, payload, cancel=cancel):
            log.info("f8 maps · 토큰 %s 결과는 버림(보드가 이미 바뀜)", token)

    _f8_maps_worker._serializable = False  # type: ignore[attr-defined]

    def _apply_f8_maps(self, token: int, maps: dict[str, Any], *, cancel: Any = None) -> bool:
        """백그라운드 맵 결과를 지금 보드에 반영하고 화면 패널만 다시 그린다.

        ``token`` 이 `지금 보드`(``_f8_board``)와 다르거나 취소됐으면 버리고 False.
        """
        if cancel is not None and bool(getattr(cancel, "is_set", lambda: False)()):
            return False
        with self._f8_lock:
            board = self._f8_board
            if not board or int(board.get("token") or 0) != int(token or 0):
                return False
            board = dict(board)
            board["maps"] = maps
            self._f8_board = board
        window = self._win
        if window is None:
            return True
        try:
            window.evaluate_js(
                "window.AL && AL.updateMaps ? AL.updateMaps(%s, %s) : null"
                % (json.dumps(maps, ensure_ascii=False), json.dumps(int(token or 0))))
        except Exception:  # noqa: BLE001 - 화면이 없으면 조용히 (보드 상태는 이미 갱신)
            log.debug("f8 map update push failed", exc_info=True)
        return True

    _apply_f8_maps._serializable = False  # type: ignore[attr-defined]

    # ------------------------------------------------------------ misc
    def app_info(self) -> dict[str, Any]:
        return {
            "ok": True,
            "version": paths.APP_VERSION,
            "data_dir": str(paths.data_dir()),
            "data_file": str(self.store.path),
            "platform": platform.platform(),
            "python": platform.python_version(),
        }

    def open_devtools(self) -> dict[str, Any]:
        return self._ok()


# ======================================================================
# v2.0.9 — 공개 메서드 전체에 JSON 안전 변환을 씌운다.
#   · ``_serializable = False`` (JS 에 노출하지 않는 메서드) 는 건드리지 않는다.
#   · property·클래스는 제외.  이미 감싼 메서드는 다시 감싸지 않는다.
# ======================================================================
def _wrap_api_for_bridge(cls: type) -> None:
    for name, member in list(vars(cls).items()):
        if name.startswith("_") or isinstance(member, (property, staticmethod, classmethod, type)):
            continue
        if not callable(member):
            continue
        if getattr(member, "_serializable", True) is False:
            continue
        if getattr(member, "_bridge_safe", False):
            continue
        setattr(cls, name, _bridge_json_safe(member))


_wrap_api_for_bridge(Api)

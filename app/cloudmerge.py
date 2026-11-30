"""클라우드 payload 병합 — 로그인 직후 어느 쪽 기록도 지우지 않는다 (v2.1.5).

``cloud_push`` 는 payload 를 통째로 올리므로(upsert), 기록이 빈 PC 에서 로그인하면
클라우드에 있던 순위표·병영 기록·프리셋·메모·플레이 날짜가 그대로 사라졌다.
이 모듈은 **섹션별로** 로컬과 클라우드를 합치는 순수 함수만 둔다(네트워크 없음).

원칙
  · 로컬에 있는 항목은 하나도 사라지지 않는다.
  · 클라우드에만 있는 항목도 하나도 사라지지 않는다.
  · 같은 항목이면 로컬 값을 쓰고, 로컬에 없는 필드만 클라우드 값으로 채운다.
"""
from __future__ import annotations

import copy
import json
from typing import Any, Callable

# 클라우드 payload 에 담기는 기록 섹션 (백업 범위와 같다)
RECORD_SECTIONS = ("leaderboard", "barracks", "barracks_ids", "barracks_history",
                   "play_days", "party_presets", "memos")

# 기기마다 달라야 하는 설정 — 클라우드 값으로 덮지 않는다
DEVICE_SETTINGS = ("supabase", "api_key", "api_key_masked", "f8_watch_dir", "auto_cloud")


def nick_key(value: Any) -> str:
    """닉네임 비교용 키 — 대소문자·앞뒤 공백만 무시한다(서든 표기는 대소문자를 구분한다)."""
    return str(value or "").strip().casefold()


def _blank(value: Any) -> bool:
    return value in (None, "", [], {})


def _fill_missing(base: dict[str, Any], other: dict[str, Any]) -> dict[str, Any]:
    """base 를 유지하고, base 에 없거나 빈 필드만 other 값으로 채운다."""
    out = copy.deepcopy(base)
    for key, value in (other or {}).items():
        if key not in out or _blank(out.get(key)):
            out[key] = copy.deepcopy(value)
        elif isinstance(out[key], dict) and isinstance(value, dict):
            out[key] = _fill_missing(out[key], value)
    return out


def _stick(row: dict[str, Any]) -> str:
    """중복 판별용 — 같은 내용이면 같은 문자열."""
    try:
        return json.dumps(row, ensure_ascii=False, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return str(row)


def _member_key(row: Any) -> str:
    if isinstance(row, dict):
        return nick_key(row.get("nickname") or row.get("name") or row.get("nick"))
    return nick_key(row)


def _history_key(row: Any) -> str:
    if isinstance(row, dict):
        return "|".join([nick_key(row.get("nickname")), str(row.get("date") or ""),
                         str(row.get("at") or "")])
    return _stick(row)


def _preset_key(row: Any) -> str:
    if isinstance(row, dict):
        return nick_key(row.get("name"))
    return _stick(row)


def _merge_rows(local: list[Any], remote: list[Any], key_fn: Callable[[Any], str],
                *, prefer_remote: bool = False) -> list[Any]:
    """행 목록 합치기 — key_fn 이 같은 행은 하나로 합치고(필드 채움) 순서는 로컬 우선."""
    out: list[Any] = []
    index: dict[str, int] = {}
    for row in list(local or []) + list(remote or []):
        if row is None:
            continue
        key = key_fn(row)
        if not key:
            # 키가 없는 행은 내용으로만 중복을 막는다
            key = _stick(row)
        if key in index:
            here = out[index[key]]
            if isinstance(here, dict) and isinstance(row, dict):
                out[index[key]] = _fill_missing(row, here) if prefer_remote else _fill_missing(here, row)
            continue
        index[key] = len(out)
        out.append(copy.deepcopy(row))
    return out


def _merge_play_days(local: dict[str, Any], remote: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(remote or {})
    for day, value in (local or {}).items():
        mine = value if isinstance(value, dict) else {"games": value}
        theirs = out.get(day) if isinstance(out.get(day), dict) else {}
        merged = {**(theirs or {})}
        for key, val in mine.items():
            old = merged.get(key)
            if isinstance(val, (int, float)) and isinstance(old, (int, float)):
                merged[key] = max(old, val)      # 플레이 잔디는 많은 쪽을 남긴다
            else:
                merged[key] = val
        out[day] = merged
    return out


def merge_payload(local: dict[str, Any], remote: dict[str, Any]) -> dict[str, Any]:
    """로컬 payload + 클라우드 payload → 둘 다 살아 있는 payload."""
    local = local or {}
    remote = remote or {}
    out: dict[str, Any] = {}

    out["settings"] = merge_settings(local.get("settings") or {}, remote.get("settings") or {})

    out["leaderboard"] = _merge_rows(local.get("leaderboard") or [], remote.get("leaderboard") or [],
                                     _member_key)

    for key in ("barracks", "barracks_ids"):
        mine = local.get(key) if isinstance(local.get(key), dict) else {}
        theirs = remote.get(key) if isinstance(remote.get(key), dict) else {}
        merged = copy.deepcopy(theirs)
        for name, value in mine.items():
            if name in merged and isinstance(merged[name], dict) and isinstance(value, dict):
                merged[name] = _fill_missing(value, merged[name])
            else:
                merged[name] = copy.deepcopy(value)
        out[key] = merged

    out["memos"] = {**(remote.get("memos") or {}), **(local.get("memos") or {})}

    out["barracks_history"] = _merge_rows(local.get("barracks_history") or [],
                                          remote.get("barracks_history") or [], _history_key)
    out["party_presets"] = _merge_rows(local.get("party_presets") or [],
                                       remote.get("party_presets") or [], _preset_key)[-20:]
    out["play_days"] = _merge_play_days(local.get("play_days") or {}, remote.get("play_days") or {})

    for key in ("exported_at", "app_version"):
        out[key] = local.get(key) or remote.get(key)
    return out


def merge_settings(local: dict[str, Any], remote: dict[str, Any]) -> dict[str, Any]:
    """설정 합치기 — 로컬이 우선, 비어 있는 값만 클라우드로 채운다(기기 설정은 제외)."""
    merged = {k: copy.deepcopy(v) for k, v in (remote or {}).items() if k not in DEVICE_SETTINGS}
    for key, value in (local or {}).items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _fill_missing(value, merged[key])
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def apply_payload_to_store(payload: dict[str, Any], target: dict[str, Any],
                           *, settings: bool = True) -> dict[str, Any]:
    """payload 를 저장소 data 사본에 반영한다(호출 쪽에서 save)."""
    data = copy.deepcopy(target)
    data["leaderboard"] = copy.deepcopy(payload.get("leaderboard") or [])
    for key in ("barracks", "barracks_ids", "play_days", "memos"):
        value = payload.get(key)
        if isinstance(value, dict):
            data[key] = copy.deepcopy(value)
    for key in ("barracks_history", "party_presets"):
        value = payload.get(key)
        if isinstance(value, list):
            data[key] = copy.deepcopy(value)
    if settings and isinstance(payload.get("settings"), dict) and payload["settings"]:
        data["settings"] = merge_settings(data.get("settings") or {}, payload["settings"])
    return data


def has_records(payload: dict[str, Any] | None) -> bool:
    """기록이 하나라도 있는가 (설정만 있는 payload 는 기록 없음)."""
    return record_items(payload) > 0


def record_items(payload: dict[str, Any] | None) -> int:
    payload = payload or {}
    total = 0
    total += len(payload.get("leaderboard") or [])
    for key in ("barracks", "barracks_ids", "play_days", "memos"):
        value = payload.get(key)
        if isinstance(value, dict):
            total += len(value)
    for key in ("barracks_history", "party_presets"):
        value = payload.get(key)
        if isinstance(value, list):
            total += len(value)
    return total


def obviously_smaller(local: dict[str, Any], remote: dict[str, Any]) -> bool:
    """명백히 작은 payload — 클라우드에 기록이 있는데 로컬 기록이 하나도 없을 때.

    (부분 삭제는 사용자의 정상적인 편집일 수 있으므로 막지 않는다.)
    """
    return has_records(remote) and record_items(local) == 0

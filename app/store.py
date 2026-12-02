"""Local JSON storage (``data.json``) — thread-safe, atomic, secret-free backups.

v2.0.0
------
* 에임 연습(코박스·에임랩) 기록 저장을 없앴다.  남는 데이터는 **서든어택 전적
  캐시 · 순위표 · 맵 밴 프리셋 · 설정 · 계정 등급 캐시**뿐이다.
* 모든 읽기/쓰기는 ``RLock`` 으로 감싼다 — 65초 전적 최신화 스레드, 오버레이
  단축키 스레드, 30분 클라우드 백업이 같은 dict 를 동시에 만진다.
* ``export_backup()`` 은 **민감정보를 빼고** 쓴다 (API 키 · Supabase 토큰 ·
  비밀번호).  백업 파일은 사용자가 메일·메신저로 주고받을 수 있는 파일이다.
"""
from __future__ import annotations

import copy
import datetime as _dt
import json
import os
import shutil
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from . import paths, secure
from .supabase_sync import DEFAULT_ANON_KEY, DEFAULT_URL

SCHEMA_VERSION = 2

# 백업 가져오기 상한 — 손상·악성 파일이 앱 데이터를 망가뜨리지 않게
BACKUP_MAX_BYTES = 20 * 1024 * 1024
BACKUP_MAX_DEPTH = 12

# v2.2.3 — 완전히 없앤 기능의 잔재.  예전 data.json·백업·클라우드에 남아 있어도
#   읽는 즉시 걷어 낸다 (연패 브레이크·트레이 알림 · 고정 5인 프리셋).
DEAD_SETTINGS = ("notify", "tilt_watch", "tilt_interval")
DEAD_SECTIONS = ("party_presets",)

# 백업 파일에 절대 들어가면 안 되는 키 (settings 안쪽 이름 기준)
SECRET_KEYS = ("api_key", "access_token", "refresh_token", "token_blob", "password", "anon_key",
               "service_key")

# 한 사람이 쓰는 서든 계정 — 최대 3개까지 저장하고 원클릭으로 전환한다 (v2.0.4).
MAX_ACCOUNTS = 3
NICK_MAX = 12

DEFAULTS: dict[str, Any] = {
    "version": SCHEMA_VERSION,
    "created_at": None,
    "updated_at": None,
    "settings": {
        "nickname": "",
        "auto_sync": True,
        "onboarded": False,
        "goals": {"win": 55.0, "kd": 60.0, "dmg": 1400, "rp": 4000},
        "supabase": {"url": DEFAULT_URL, "anon_key": DEFAULT_ANON_KEY},
        "cloud_email": "",
        # ── 화면 ──
        "theme": "coral",
        "ui_scale": 100,
        "ui_scale_auto": False,
        # ── F8 스크린샷 감시 (v2.1.0 · 인게임 오버레이 대체) ──
        "f8_watch_enabled": True,
        "f8_watch_dir": "",        # 빈 값 = 내 문서\SuddenAttack\ScreenShot
        # v2.2.2 — 글자 인식 엔진: auto(PaddleOCR 우선·기본) / windows(내장 OCR 만)
        "ocr_engine": "auto",
        # v2.2.7 — 선택 재조회로 고친 칸 그림 + 정답을 익명으로 보낸다 (기본 켜짐)
        "ocr_feedback": True,
        "auto_cloud": True,
    },
    "leaderboard": [],
    "memos": {},
    "barracks": {},            # 닉네임 → 병영수첩 캐시
    "barracks_ids": {},        # 닉네임 → {sn, clan_id, photo, profile}
    "barracks_history": [],    # 날짜별 최신화 스냅샷 (변화 비교)
    "condition_history": [],   # 날짜별 랭크 컨디션
    "play_days": {},           # 날짜별 플레이 잔디 {date: {games, wins}}
    "ui": {"digest_ack": None},
    "utils": {
        "nvidia": {"mode": None, "alias": False, "last_backup": None, "points": []},
        "accel": None,
        "perf": {"applied_at": None, "backup": None},
        "last_backup_at": None,
        "last_restore_at": None,
        "last_launch": None,
    },
    "cloud": {"email": None, "user_id": None, "last_sync": None, "keep": False},
    "cloud_auto": {"last_at": None, "last_reason": None},
    "account": {"plan": "free", "pro_until": None, "checked_at": None, "email": None},
    "usage": {"date": None, "count": 0},
    "f8_scan": {"last_scan_at": None, "last_scan": []},
    "cache_cleanup_at": None,
}


def now_iso() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def today_str() -> str:
    return _dt.date.today().isoformat()


def _deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in (patch or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def drop_dead_features(data: dict[str, Any]) -> dict[str, Any]:
    """없앤 기능의 설정값·구역을 데이터에서 걷어 낸다 (제자리 수정)."""
    settings = data.get("settings")
    if isinstance(settings, dict) and settings:
        for key in DEAD_SETTINGS:
            settings.pop(key, None)
    for key in DEAD_SECTIONS:
        data.pop(key, None)
    return data


def scrub_secrets(data: dict[str, Any]) -> dict[str, Any]:
    """민감정보를 지운 사본 — 백업 파일 · 클라우드 payload 공용."""
    clean = copy.deepcopy(data or {})

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            for key in list(node.keys()):
                if str(key) in SECRET_KEYS:
                    node.pop(key, None)
                else:
                    node[key] = walk(node[key])
        elif isinstance(node, list):
            node = [walk(v) for v in node]
        return node

    clean = walk(clean)
    settings = clean.setdefault("settings", {})
    settings.pop("api_key", None)
    settings.pop("api_key_masked", None)
    supabase = settings.get("supabase")
    if isinstance(supabase, dict):
        settings["supabase"] = {"url": supabase.get("url", "")}
    cloud = clean.get("cloud")
    if isinstance(cloud, dict):
        clean["cloud"] = {"email": cloud.get("email"), "user_id": cloud.get("user_id"),
                          "last_sync": cloud.get("last_sync")}
    return clean


def _value_depth(node: Any, depth: int = 0) -> int:
    """중첩 깊이 — 비정상적으로 깊은 JSON 을 걸러낸다."""
    if depth > BACKUP_MAX_DEPTH:
        return depth
    if isinstance(node, dict):
        return max([depth] + [_value_depth(v, depth + 1) for v in node.values()])
    if isinstance(node, list):
        return max([depth] + [_value_depth(v, depth + 1) for v in node])
    return depth


def _validate_backup(data: dict[str, Any], raw: dict[str, Any] | None = None) -> None:
    """가져올 백업 한 건을 검사한다 — 문제가 있으면 ``ValueError``.

    data.json 을 건드리기 전에 호출해야 기존 데이터가 안전하다.
    """
    if not isinstance(data, dict):
        raise ValueError("백업 데이터 형식이 올바르지 않습니다")
    if not ("settings" in data or "leaderboard" in data):
        raise ValueError("SA LABS 백업 파일이 아닙니다 (settings/leaderboard 없음)")
    stamp = (raw or {}).get("version", data.get("version"))
    if stamp not in (None, ""):
        try:
            version = int(stamp)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"백업 version 값이 숫자가 아닙니다 ({stamp!r})") from exc
        if version > SCHEMA_VERSION:
            raise ValueError(
                f"이 백업은 더 새로운 앱(v{version})에서 만든 파일입니다 · 지금 앱(v{SCHEMA_VERSION})에서는 복원할 수 없습니다")
        if version < 1:
            raise ValueError(f"백업 version 값이 올바르지 않습니다 ({version})")
    if _value_depth(data) > BACKUP_MAX_DEPTH:
        raise ValueError("백업 구조가 너무 깊어 읽을 수 없습니다")
    if "settings" in data and not isinstance(data["settings"], dict):
        raise ValueError("백업의 settings 가 객체가 아닙니다")
    settings = data.get("settings") if isinstance(data.get("settings"), dict) else {}
    for key in ("nickname", "theme", "f8_watch_dir"):
        if key in settings and not isinstance(settings[key], str):
            raise ValueError(f"백업 settings.{key} 값이 문자형이 아닙니다")
    for key in ("ui_scale",):
        if key not in settings:
            continue
        value = settings[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"백업 settings.{key} 값이 숫자가 아닙니다")
    if "leaderboard" in data and not isinstance(data["leaderboard"], list):
        raise ValueError("백업의 leaderboard 가 목록이 아닙니다")
    for row in (data.get("leaderboard") or [])[:50]:
        if not isinstance(row, dict) or not isinstance(row.get("name", ""), str):
            raise ValueError("백업의 순위표 행 형식이 올바르지 않습니다")
    for key in ("memos", "barracks", "barracks_ids", "play_days", "utils", "f8_scan", "cloud"):
        if key in data and not isinstance(data[key], dict):
            raise ValueError(f"백업의 {key} 가 객체가 아닙니다")
    for key in ("barracks_history", "condition_history"):
        if key in data and not isinstance(data[key], list):
            raise ValueError(f"백업의 {key} 가 목록이 아닙니다")
    if "account" in data and not isinstance(data["account"], dict):
        raise ValueError("백업의 account 가 객체가 아닙니다")


class Store:
    """Thread-safe local store: every mutation rewrites the whole document."""

    # v2.2.6 — 백신 검사·다른 프로세스가 data.json 을 잠깐 잡고 있을 때를 '손상'으로
    #   오해하지 않도록 읽기는 몇 번 다시 시도하고, 저장(교체)도 잠깐 막히면 다시 한다.
    READ_RETRIES = 5
    READ_RETRY_DELAY = 0.2
    SAVE_RETRIES = 5
    SAVE_RETRY_DELAY = 0.1

    # pywebview walks the js_api object's public attributes and recurses into
    # anything non-callable.  This marker stops that walk at the store.
    _serializable = False

    def __init__(self, path: str | os.PathLike[str] | None = None):
        self.path = Path(path) if path else paths.data_file()
        self.data: dict[str, Any] = {}
        self.load_error: str | None = None
        self._lock = threading.RLock()
        self._preserve_originals = False
        self.load()
        self._cloud_vault_init()

    # ------------------------------------------------------------ io
    def load(self) -> dict[str, Any]:
        with self._lock:
            data: dict[str, Any] = {}
            self._preserve_originals = False
            raw_text: str | None = None
            if self.path.exists():
                try:
                    raw_text = self._read_data_text()
                except OSError as exc:
                    # v2.2.6 — 잠깐 못 읽은 파일을 '손상'으로 보고 빈 상태로 시작하면,
                    #   다음 save() 가 원본과 .bak 을 모두 빈 데이터로 덮어썼다.
                    #   여기서는 원본을 그대로 두고, 첫 save 때 보관본을 남긴다.
                    self.load_error = (f"data.json을 읽지 못했습니다 ({exc}) · "
                                       "잠시 뒤 다시 열어 보세요 (원본은 그대로 두었습니다)")
                    self._preserve_originals = True
            if raw_text is not None:
                try:
                    data = json.loads(raw_text)
                except ValueError as exc:  # corrupted file: try the .bak copy first
                    backup = self._read_backup()
                    if backup is not None:
                        data = backup
                        self.load_error = ("data.json이 손상되어 백업(data.bak)에서 복구했습니다 · "
                                           "이전 상태는 .corrupt.json 에 보관됩니다")
                        self._copy_corrupt()
                    else:
                        self.load_error = f"data.json을 읽지 못했습니다 ({exc})"
                        self._copy_corrupt()
                        self._preserve_originals = True
                        data = {}
            if not isinstance(data, dict):
                # v2.2.4 — `[]`·`"x"`·`42` 처럼 JSON 은 맞지만 객체가 아닌 파일.
                #   예전에는 _deep_merge(DEFAULTS, data) 가 AttributeError 로 터져
                #   앱 시작 자체가 실패했다.  손상 파일로 보관하고 기본값으로 시작한다.
                self.load_error = ("data.json 형식이 올바르지 않습니다 "
                                   f"({type(data).__name__}) · 기본 설정으로 시작합니다")
                self._copy_corrupt()
                self._preserve_originals = True
                data = {}
            self._migrate_scan_cache(data)
            self.data = _deep_merge(DEFAULTS, data)
            # v1 백업/데이터에 남아 있던 에임 연습 구역은 더 이상 쓰지 않는다.
            for legacy in ("records", "rotation", "more", "attendance", "custom_scenarios"):
                self.data.pop(legacy, None)
            # v2.2.3 — 알림·프리셋은 없앴다.  예전 data.json 에 켜짐(True)·목록이 남아 있어도 버린다.
            drop_dead_features(self.data)
            if not self.data.get("created_at"):
                self.data["created_at"] = now_iso()
            return self.data

    def _read_data_text(self) -> str:
        """data.json 읽기 — 잠깐 잠겨 있으면(백신·다른 프로세스) 몇 번 다시 시도한다."""
        last: OSError | None = None
        for attempt in range(self.READ_RETRIES):
            try:
                return self.path.read_text(encoding="utf-8")
            except OSError as exc:
                last = exc
                if attempt + 1 < self.READ_RETRIES:
                    time.sleep(self.READ_RETRY_DELAY)
        raise last if last is not None else OSError("data.json을 읽지 못했습니다")

    def _read_backup(self) -> dict[str, Any] | None:
        """``.bak`` 사본 — JSON 손상 때 복구용.  쓸 만한 내용이 아니면 ``None``."""
        backup = self.path.with_suffix(".bak")
        try:
            rows = json.loads(backup.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return rows if isinstance(rows, dict) and rows else None

    def _copy_corrupt(self) -> None:
        try:
            shutil.copy2(self.path, self.path.with_suffix(".corrupt.json"))
        except OSError:
            pass

    def _preserve_corrupt_originals(self) -> None:
        """읽지 못해 빈 상태로 시작한 경우 — 첫 저장이 원본을 덮기 전에 따로 보관한다.

        v2.2.6 — ``data.corrupt-<연월일_시분초>.json`` (백업 사본은 ``.bak.json``)
        """
        stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        kept: list[str] = []
        for source, suffix in ((self.path, ".json"), (self.path.with_suffix(".bak"), ".bak.json")):
            if not source.exists():
                continue
            target = self.path.with_name(f"{self.path.stem}.corrupt-{stamp}{suffix}")
            try:
                shutil.copy2(source, target)
                kept.append(target.name)
            except OSError:
                continue
        self._preserve_originals = False
        if kept:
            note = f"읽지 못한 원본은 {', '.join(kept)} 로 보관했습니다"
            if self.load_error and note not in self.load_error:
                self.load_error = f"{self.load_error} · {note}"
            elif not self.load_error:
                self.load_error = note

    def _replace_file(self, tmp: str, target: Path) -> None:
        """os.replace — 다른 프로세스가 잠깐 잡고 있으면 조금 기다렸다 다시 한다."""
        last: OSError | None = None
        for attempt in range(self.SAVE_RETRIES):
            try:
                os.replace(tmp, target)
                return
            except PermissionError as exc:
                last = exc
                if attempt + 1 < self.SAVE_RETRIES:
                    time.sleep(self.SAVE_RETRY_DELAY)
        raise last if last is not None else OSError(f"{target} 를 저장하지 못했습니다")

    @staticmethod
    def _migrate_scan_cache(raw: dict[str, Any]) -> None:
        """v2.1.0 — 예전 오버레이 스캔 캐시(``overlay``)를 ``f8_scan`` 으로 옮긴다."""
        if not isinstance(raw, dict):
            return
        old = raw.pop("overlay", None)
        if isinstance(old, dict) and not raw.get("f8_scan"):
            raw["f8_scan"] = {"last_scan_at": old.get("last_scan_at"),
                              "last_scan": old.get("last_scan") or []}

    def save(self) -> None:
        with self._lock:
            self.data["version"] = SCHEMA_VERSION
            self.data["updated_at"] = now_iso()
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self._preserve_originals:
                # 읽기에 실패해 빈 상태로 시작했을 때는 원본을 먼저 보관한다.
                self._preserve_corrupt_originals()
            payload = json.dumps(self.data, ensure_ascii=False, indent=2)
            fd, tmp = tempfile.mkstemp(dir=str(self.path.parent), prefix=".data-", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(payload)
                    fh.flush()
                    os.fsync(fh.fileno())
                if self.path.exists():
                    try:
                        shutil.copy2(self.path, self.path.with_suffix(".bak"))
                    except OSError:
                        pass
                self._replace_file(tmp, self.path)
            finally:
                if os.path.exists(tmp):
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass

    # ------------------------------------------------------------ settings
    @property
    def settings(self) -> dict[str, Any]:
        with self._lock:
            return self.data["settings"]

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self.data["settings"] = _deep_merge(self.data["settings"], patch or {})
            self.save()
            return self.data["settings"]

    # ---------------------------------------------------------------- 서든 계정 (최대 3)
    # v2.0.7 — 칸 번호를 **위치로 고정**한다.  예전에는 빈 칸을 지우고 목록을
    # 압축해서, 3번 칸에 먼저 닉네임을 넣으면 1번 칸으로 옮겨지고 다른 칸의
    # 닉네임까지 사라질 수 있었다.  이제 항상 3칸을 돌려주고 빈 칸은 "",
    # UI·계정 전환은 같은 칸 번호를 쓴다.
    def account_slots(self) -> list[dict[str, Any]]:
        """저장된 3칸 — 빈 칸은 ``nickname`` "" 로 남긴다 (위치 고정)."""
        with self._lock:
            raw = self.data["settings"].get("accounts")
            current = str(self.data["settings"].get("nickname") or "").strip()[:NICK_MAX]
        rows: list[dict[str, Any]] = []
        if isinstance(raw, list):
            for item in raw[:MAX_ACCOUNTS]:
                label = ""
                if isinstance(item, dict):
                    nick = str(item.get("nickname") or "").strip()[:NICK_MAX]
                    label = str(item.get("label") or "").strip()[:16]
                elif isinstance(item, str):
                    nick = item.strip()[:NICK_MAX]
                else:
                    nick = ""
                rows.append({"nickname": nick, "label": label})
        seen: set[str] = set()
        out: list[dict[str, Any]] = []
        for row in rows:
            key = row["nickname"].lower()
            if key and key in seen:
                row = {"nickname": "", "label": row.get("label") or ""}
            elif key:
                seen.add(key)
            out.append(row)
        while len(out) < MAX_ACCOUNTS:
            out.append({"nickname": "", "label": ""})
        if not any(row["nickname"] for row in out) and current:
            # 예전 단일 nickname 설정과 하위 호환 — 첫 칸 계정으로 보여 준다.
            out[0] = {"nickname": current, "label": ""}
        return [dict(row) for row in out[:MAX_ACCOUNTS]]

    def accounts(self) -> list[dict[str, Any]]:
        """닉네임이 있는 칸만 (조회·백업용) — 위치가 필요하면 :meth:`account_slots`."""
        return [dict(row) for row in self.account_slots() if row["nickname"]]

    def active_account_index(self) -> int:
        """지금 조회 기준이 되는 칸 번호 — 현재 닉네임과 같은 칸을 먼저 본다."""
        with self._lock:
            current = str(self.data["settings"].get("nickname") or "").strip().lower()
            try:
                stored = int(self.data["settings"].get("active_account") or 0)
            except (TypeError, ValueError):
                stored = 0
        slots = self.account_slots()
        for index, row in enumerate(slots):
            if row["nickname"] and row["nickname"].lower() == current:
                return index
        if 0 <= stored < len(slots) and slots[stored]["nickname"]:
            return stored
        for index, row in enumerate(slots):
            if row["nickname"]:
                return index
        return 0

    def accounts_state(self) -> dict[str, Any]:
        slots = self.account_slots()
        return {"items": slots, "active": self.active_account_index(), "max": MAX_ACCOUNTS,
                "nickname": str(self.settings.get("nickname") or "")}

    def _write_accounts(self, rows: list[dict[str, Any]], active: int,
                        nickname: str | None = None) -> dict[str, Any]:
        slots = [{"nickname": str((row or {}).get("nickname") or "")[:NICK_MAX],
                  "label": str((row or {}).get("label") or "")[:16]}
                 for row in list(rows)[:MAX_ACCOUNTS]]
        while len(slots) < MAX_ACCOUNTS:
            slots.append({"nickname": "", "label": ""})
        active = max(0, min(int(active), MAX_ACCOUNTS - 1))
        with self._lock:
            settings = self.data["settings"]
            settings["accounts"] = slots
            settings["active_account"] = active
            if nickname is not None:
                settings["nickname"] = str(nickname)[:NICK_MAX]
            else:
                settings["nickname"] = slots[active]["nickname"]
            self.save()
        return self.accounts_state()

    def save_account(self, index: Any = 0, nickname: Any = "", label: Any = "") -> dict[str, Any]:
        """한 칸의 닉네임을 등록·수정한다 (빈 닉네임 = 그 칸 비우기)."""
        nick = str(nickname or "").strip()[:NICK_MAX]
        try:
            slot = int(index)
        except (TypeError, ValueError):
            slot = 0
        slot = max(0, min(MAX_ACCOUNTS - 1, slot))
        slots = self.account_slots()
        active = self.active_account_index()

        if not nick:
            slots[slot] = {"nickname": "", "label": ""}
            if active == slot or not slots[active]["nickname"]:
                active = next((i for i, row in enumerate(slots) if row["nickname"]), 0)
            return self._write_accounts(slots, active, slots[active]["nickname"])

        # 같은 닉네임이 다른 칸에 이미 있으면 그 칸을 비운다 (중복 금지).
        for index_, row in enumerate(slots):
            if index_ != slot and row["nickname"].lower() == nick.lower():
                slots[index_] = {"nickname": "", "label": row.get("label") or ""}
        slots[slot] = {"nickname": nick,
                       "label": str(label or slots[slot].get("label") or "").strip()[:16]}

        if not slots[active]["nickname"]:
            # 지금 활성 칸이 비어 있었다면 — 방금 채운 칸을 활성으로 잡는다.
            active = slot if slots[slot]["nickname"] else \
                next((i for i, row in enumerate(slots) if row["nickname"]), active)
        if active == slot:
            return self._write_accounts(slots, active, nick)
        return self._write_accounts(slots, active)

    def switch_account(self, index: Any = 0) -> dict[str, Any]:
        """계정 전환 — 홈·병영수첩 조회 기준 닉네임이 바로 바뀐다."""
        slots = self.account_slots()
        try:
            slot = int(index)
        except (TypeError, ValueError):
            slot = 0
        slot = max(0, min(slot, MAX_ACCOUNTS - 1))
        if not slots[slot]["nickname"]:
            return self.accounts_state()   # 빈 칸은 전환하지 않는다
        return self._write_accounts(slots, slot, slots[slot]["nickname"])

    def remember_account(self, nickname: Any) -> dict[str, Any]:
        """설정에서 저장한 닉네임을 계정 칸에 반영한다.

        이미 있으면 그 칸을 활성화하고, 없으면 빈 칸에 추가한다.  세 칸이 모두
        차 있으면 지금 활성 칸을 새 닉네임으로 교체한다.
        """
        nick = str(nickname or "").strip()[:NICK_MAX]
        slots = self.account_slots()
        active = self.active_account_index()
        if not nick:
            return self._write_accounts(slots, active, "")
        for index, row in enumerate(slots):
            if row["nickname"].lower() == nick.lower():
                return self._write_accounts(slots, index, nick)
        for index, row in enumerate(slots):
            if not row["nickname"]:
                slots[index] = {"nickname": nick, "label": ""}
                return self._write_accounts(slots, index, nick)
        slots[active] = {"nickname": nick, "label": slots[active].get("label") or ""}
        return self._write_accounts(slots, active, nick)

    def public_settings(self) -> dict[str, Any]:
        """Settings safe to hand to the UI (secrets masked, never raw)."""
        with self._lock:
            s = copy.deepcopy(self.data["settings"])
        key = s.get("api_key") or ""
        s["api_key_set"] = bool(key)
        s["api_key_masked"] = (key[:9] + "•" * 12) if key else ""
        s["api_key"] = ""
        sb = s.get("supabase") or {}
        anon = sb.get("anon_key") or ""
        s["supabase"] = {"url": sb.get("url", ""), "anon_key_set": bool(anon),
                         "anon_key_masked": (anon[:8] + "…") if anon else ""}
        return s

    # ------------------------------------------------------------ leaderboard
    def leaderboard(self) -> list[dict[str, Any]]:
        with self._lock:
            return self.data.setdefault("leaderboard", [])

    def set_leaderboard(self, members: list[dict[str, Any]]) -> None:
        with self._lock:
            self.data["leaderboard"] = members[:20]
            self.save()

    # ------------------------------------------------------------ friend memos
    def memos(self) -> dict[str, str]:
        with self._lock:
            return self.data.setdefault("memos", {})

    def set_memo(self, nickname: str, text: str) -> dict[str, str]:
        name = str(nickname or "").strip()
        if not name:
            raise ValueError("닉네임이 없습니다")
        body = str(text or "").strip()[:400]
        with self._lock:
            table = self.memos()
            if body:
                table[name] = body
            else:
                table.pop(name, None)
            self.save()
            return table

    # ------------------------------------------------------------ misc sections
    def utils(self) -> dict[str, Any]:
        with self._lock:
            return self.data.setdefault("utils", copy.deepcopy(DEFAULTS["utils"]))

    def barracks_cache(self) -> dict[str, Any]:
        with self._lock:
            return self.data.setdefault("barracks", {})

    def barracks_ids(self) -> dict[str, Any]:
        with self._lock:
            return self.data.setdefault("barracks_ids", {})

    def scan_cache(self) -> dict[str, Any]:
        """마지막 스크린샷 스캔 결과 — 매치 보드가 새로 뜰 때 쓴다 (v2.1.0)."""
        with self._lock:
            return self.data.setdefault("f8_scan", {"last_scan_at": None, "last_scan": []})

    # ------------------------------------------------------------ barracks snapshots
    def barracks_history(self) -> list[dict[str, Any]]:
        with self._lock:
            return self.data.setdefault("barracks_history", [])

    def add_barracks_snapshot(self, barracks: dict[str, Any], *, keep: int = 60) -> dict[str, Any] | None:
        """같은 날 같은 최신화 시각의 스냅샷은 하나만 남긴다."""
        if not isinstance(barracks, dict) or not barracks.get("nickname"):
            return None
        snapshot = {
            "date": today_str(),
            "at": str(barracks.get("updated_at") or now_iso()),
            "nickname": barracks.get("nickname"),
            "stats": barracks.get("stats") or {},
            "tier": barracks.get("tier") or {},
            "basic": {"clan": (barracks.get("basic") or {}).get("clan")},
        }
        with self._lock:
            rows = self.barracks_history()
            if rows and rows[-1].get("date") == snapshot["date"] and rows[-1].get("at") == snapshot["at"]:
                return rows[-1]
            rows.append(snapshot)
            self.data["barracks_history"] = rows[-keep:]
            self.save()
            return snapshot

    # ------------------------------------------------------------ play days (잔디)
    def play_days(self) -> dict[str, Any]:
        with self._lock:
            return self.data.setdefault("play_days", {})

    def merge_play_days(self, matches: list[dict[str, Any]]) -> dict[str, Any]:
        from . import insights

        with self._lock:
            merged = insights.merge_play_days(self.play_days(), matches or [])
            if merged != self.data.get("play_days"):
                self.data["play_days"] = merged
                self.save()
            return self.data["play_days"]

    # ------------------------------------------------------------ ui flags
    def ui(self) -> dict[str, Any]:
        with self._lock:
            return self.data.setdefault("ui", {"digest_ack": None})

    # ------------------------------------------------------------ account · usage
    def account(self) -> dict[str, Any]:
        with self._lock:
            return self.data.setdefault("account", copy.deepcopy(DEFAULTS["account"]))

    def set_account(self, plan: str, pro_until: str | None, email: str | None = None) -> dict[str, Any]:
        with self._lock:
            row = self.account()
            row.update({"plan": plan, "pro_until": pro_until, "checked_at": now_iso()})
            if email:
                row["email"] = email
            self.save()
            return row

    def usage(self) -> dict[str, Any]:
        with self._lock:
            row = self.data.setdefault("usage", copy.deepcopy(DEFAULTS["usage"]))
            if row.get("date") != today_str():
                row.update({"date": today_str(), "count": 0})
            return row

    def bump_usage(self, amount: int = 1) -> int:
        with self._lock:
            row = self.usage()
            row["count"] = int(row.get("count") or 0) + int(amount or 0)
            self.save()
            return int(row["count"])

    def cloud(self) -> dict[str, Any]:
        with self._lock:
            return self.data.setdefault("cloud", copy.deepcopy(DEFAULTS["cloud"]))

    def cloud_auto(self) -> dict[str, Any]:
        with self._lock:
            return self.data.setdefault("cloud_auto", copy.deepcopy(DEFAULTS["cloud_auto"]))

    # ------------------------------------------------------- 로그인 토큰 (v2.1.5)
    # PC방 공용 PC 에서 다음 사람이 앞 손님 계정으로 들어가지 않도록, 토큰은
    #   · '이 PC에서 로그인 유지' 꺼짐 → **메모리에만** 둔다(앱을 끄면 사라진다)
    #   · 켜짐 → Windows DPAPI(현재 사용자)로 암호화해 ``cloud.token_blob`` 에 저장
    # 옛 버전이 data.json 에 평문으로 남긴 access/refresh 토큰은 첫 실행에 옮긴다.
    CLOUD_TOKEN_FIELDS = ("access_token", "refresh_token")

    def _cloud_vault_init(self) -> None:
        self._cloud_mem: dict[str, str | None] = {"access_token": None, "refresh_token": None}
        self._cloud_keep = False
        with self._lock:
            cloud = self.data.setdefault("cloud", copy.deepcopy(DEFAULTS["cloud"]))
            blob = cloud.get("token_blob")
            legacy = {field: cloud.get(field) for field in self.CLOUD_TOKEN_FIELDS}
            if isinstance(blob, str) and blob:
                self._cloud_keep = bool(cloud.get("keep", True))
                self._cloud_mem = self._decrypt_tokens(blob)
            if legacy["access_token"] or legacy["refresh_token"]:
                # v2.1.5 이전: data.json 평문 토큰 → 로그인 유지 '켜짐' 으로 보고 암호화해 옮긴다
                self._cloud_keep = True
                self._cloud_mem = {field: legacy[field] for field in self.CLOUD_TOKEN_FIELDS}
                self.set_cloud_tokens(legacy["access_token"], legacy["refresh_token"], keep=True)
                return
            for field in self.CLOUD_TOKEN_FIELDS:
                cloud.pop(field, None)

    @staticmethod
    def _decrypt_tokens(blob: str) -> dict[str, str | None]:
        out: dict[str, str | None] = {"access_token": None, "refresh_token": None}
        try:
            stored = json.loads(secure.unprotect(blob))
        except Exception:  # noqa: BLE001 - 다른 PC·다른 사용자면 풀 수 없다
            return out
        if isinstance(stored, dict):
            out["access_token"] = stored.get("access_token")
            out["refresh_token"] = stored.get("refresh_token")
        return out

    def cloud_tokens(self) -> dict[str, str | None]:
        """현재 세션 토큰 — 메모리 값(켜짐이면 암호문에서 푼 값)을 돌려준다."""
        with self._lock:
            return {field: self._cloud_mem.get(field) for field in self.CLOUD_TOKEN_FIELDS}

    def set_cloud_tokens(self, access_token: str | None, refresh_token: str | None, *,
                         keep: bool | None = None) -> None:
        """로그인 토큰을 보관한다 — keep 이 False 면 저장하지 않는다."""
        with self._lock:
            if keep is not None:
                self._cloud_keep = bool(keep)
            self._cloud_mem = {"access_token": access_token, "refresh_token": refresh_token}
            cloud = self.cloud()
            for field in self.CLOUD_TOKEN_FIELDS:
                cloud.pop(field, None)
            cloud.pop("token_blob", None)
            cloud["keep"] = bool(self._cloud_keep)
            if self._cloud_keep and (access_token or refresh_token):
                raw = json.dumps(self._cloud_mem, ensure_ascii=False)
                if secure.available():
                    try:
                        cloud["token_blob"] = secure.protect(raw)
                    except Exception:  # noqa: BLE001 - 암호화 실패가 로그인을 막지 않는다
                        cloud["access_token"] = access_token
                        cloud["refresh_token"] = refresh_token
                else:
                    # Windows 가 아니면 기존 방식(저장)
                    cloud["access_token"] = access_token
                    cloud["refresh_token"] = refresh_token
            self.save()

    def clear_cloud_tokens(self) -> None:
        with self._lock:
            self.set_cloud_tokens(None, None, keep=False)

    def cloud_signed_in(self) -> bool:
        tokens = self.cloud_tokens()
        return bool(tokens.get("access_token") or tokens.get("refresh_token"))

    def cloud_keep_login(self) -> bool:
        return bool(getattr(self, "_cloud_keep", False))

    # ------------------------------------------------------------ backup / restore
    def export_backup(self, dest: str | os.PathLike[str] | None = None) -> Path:
        dest_path = Path(dest) if dest else paths.backup_dir() / f"sa_aim_backup_{_stamp()}.json"
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            payload = {
                "app": paths.APP_NAME,
                "version": SCHEMA_VERSION,
                "exported_at": now_iso(),
                "data": scrub_secrets(self.data),
                "excluded": ["api_key", "supabase 토큰", "비밀번호"],
            }
            dest_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            self.utils()["last_backup_at"] = now_iso()
            self.save()
            return dest_path

    def import_backup(self, src: str | os.PathLike[str], *, snapshot: bool = True) -> dict[str, Any]:
        """백업 JSON 을 가져온다 — 검증이 끝나기 전에는 현재 데이터를 건드리지 않는다.

        v2.0.1 — 크기 상한 · JSON 구조 · version 호환성 · 주요 필드 자료형을 먼저
        확인한다.  하나라도 걸리면 ``ValueError`` 로 멈추고 data.json 은 그대로 둔다.
        """
        src_path = Path(src)
        try:
            size = src_path.stat().st_size
        except OSError as exc:
            raise ValueError(f"백업 파일을 읽을 수 없습니다 · {exc}") from exc
        if size <= 0:
            raise ValueError("백업 파일이 비어 있습니다")
        if size > BACKUP_MAX_BYTES:
            raise ValueError(f"백업 파일이 너무 큽니다 ({size / 1024 / 1024:.1f}MB · 최대 20MB)")
        try:
            raw = json.loads(src_path.read_text(encoding="utf-8"))
        except UnicodeDecodeError as exc:
            raise ValueError("백업 파일이 UTF-8 JSON 이 아닙니다") from exc
        except json.JSONDecodeError as exc:
            raise ValueError(f"백업 파일의 JSON 이 손상되었습니다 (줄 {exc.lineno}) ") from exc
        if not isinstance(raw, dict):
            raise ValueError("SA LABS 백업 파일이 아닙니다 (JSON 최상위가 객체가 아님)")
        data = raw.get("data") if isinstance(raw.get("data"), dict) else raw
        if not isinstance(data, dict) or not data:
            raise ValueError("SA LABS 백업 파일이 아닙니다 (data 없음)")
        _validate_backup(data, raw)
        with self._lock:
            if snapshot and self.path.exists():
                shutil.copy2(self.path, paths.backup_dir() / f"before_import_{_stamp()}.json")
            merged = _deep_merge(DEFAULTS, data)
            # 백업에는 비밀이 없으니 지금 쓰는 비밀은 유지한다
            current = self.data.get("settings") or {}
            incoming = merged.get("settings") or {}
            for key in ("api_key", "supabase"):
                if key == "supabase":
                    incoming_sb = incoming.get("supabase") or {}
                    current_sb = current.get("supabase") or {}
                    incoming["supabase"] = {
                        "url": incoming_sb.get("url") or current_sb.get("url") or DEFAULT_URL,
                        "anon_key": current_sb.get("anon_key") or DEFAULT_ANON_KEY,
                    }
                elif current.get(key):
                    incoming[key] = current[key]
            merged["settings"] = incoming
            cloud = self.data.get("cloud") or {}
            if self.cloud_signed_in():
                merged["cloud"] = cloud
            for legacy in ("records", "rotation", "more", "attendance", "custom_scenarios"):
                merged.pop(legacy, None)
            drop_dead_features(merged)      # v2.2.3 — 옛 백업의 알림·프리셋 설정도 버린다
            merged["created_at"] = self.data.get("created_at") or merged.get("created_at")
            self.data = merged
            self.utils()["last_restore_at"] = now_iso()
            self.save()
            return self.data

    def reset(self, keep_settings: bool = True) -> None:
        with self._lock:
            settings = copy.deepcopy(self.settings) if keep_settings else copy.deepcopy(DEFAULTS["settings"])
            self.data = _deep_merge(DEFAULTS, {"settings": settings, "created_at": now_iso()})
            self.save()


def _stamp() -> str:
    return _dt.datetime.now().strftime("%Y%m%d_%H%M%S")


def load_settings_only(path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """Used by the headless helper (elevated Drs apply) to read settings fast."""
    p = Path(path) if path else paths.data_file()
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("settings", {})
    except (OSError, ValueError):
        return {}


def new_id() -> str:
    return uuid.uuid4().hex[:12]

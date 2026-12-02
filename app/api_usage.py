"""유저별 넥슨 API 조회 횟수 기록 (v2.2.9).

왜 세나
-------
넥슨 Open API 는 일일 호출 한도가 있고, 앱은 공용 프록시로 대신 조회한다.
어느 계정이 얼마나 쓰는지 세어 두면 한도 안배·악용 차단·요금 설계에 쓸 수 있다.

무엇을 세나
-----------
로그인한 사용자가 **넥슨 API 조회를 한 번 끝낼 때마다** 그 조회에 쓴 호출 수를
``p_count`` 로 보낸다(전적 최신화 1회 · 스카우팅 1회 · F8 분석 1회 · 선택 재조회 1회).
매 호출(콜)마다 보내면 서버·네트워크가 시끄러우므로 **동작 단위로 묶어** 보낸다.

어떻게 보내나
-------------
`public.user_api_usage_bump(p_count int default 1)` RPC — ``security definer`` 가
``auth.uid()`` 로 사용자를 정한다.  access token 을 실어 보내므로 RLS 를 우회하지
않는다(자기 행만 오른다).

실패는 조용히
-------------
백그라운드 스레드 + ``try/except``.  네트워크·서버·함수 미배포(404) 무엇이든
앱 동작과 조회 속도에 영향을 주지 않는다.  로그인 전(토큰 없음)이면 보내지 않는다.
"""
from __future__ import annotations

import datetime as _dt
import logging
import threading
import time
from typing import Any, Callable

from . import supabase_sync

log = logging.getLogger(__name__)

RPC = "user_api_usage_bump"
SETTING = "api_usage_report"
MAX_PER_BUMP = 100          # 한 번에 보내는 상한 (서버 보호)

_threads: list[threading.Thread] = []
_threads_lock = threading.Lock()
_stats: dict[str, Any] = {"queued": 0, "sent": 0, "failed": 0, "held": 0,
                         "last_error": "", "last_at": ""}

# 너무 잦으면 서버가 시끄럽다 — 최소 간격 동안은 모아 두었다가 다음 전송에 합친다.
MIN_INTERVAL = 20.0
_pending = {"count": 0, "last_sent": 0.0}
_pending_lock = threading.Lock()


def enabled(store: Any) -> bool:
    """집계 여부 (기본 켜짐).  store 가 이상해도 기본값."""
    try:
        settings = getattr(store, "settings", None) or {}
    except Exception:  # noqa: BLE001
        return True
    if not isinstance(settings, dict):
        return True
    return bool(settings.get(SETTING, True))


def today() -> str:
    return _dt.date.today().isoformat()


def local_count(store: Any) -> dict[str, Any]:
    """앱 안에서도 오늘·누적 조회 수를 센다 (서버 전송 성공 여부와 무관)."""
    try:
        row = store.data.setdefault("api_usage", {})
    except Exception:  # noqa: BLE001
        return {"day": today(), "today": 0, "total": 0}
    if not isinstance(row, dict):
        row = {}
        try:
            store.data["api_usage"] = row
        except Exception:  # noqa: BLE001
            return {"day": today(), "today": 0, "total": 0}
    if str(row.get("day") or "") != today():
        row["day"] = today()
        row["today"] = 0
    row["total"] = int(row.get("total") or 0)
    row["today"] = int(row.get("today") or 0)
    return row


def add_local(store: Any, count: int) -> dict[str, Any]:
    row = local_count(store)
    row["today"] = int(row.get("today") or 0) + max(1, int(count or 1))
    row["total"] = int(row.get("total") or 0) + max(1, int(count or 1))
    return row


def _token_of(store: Any, token_factory: Callable[[], Any] | None) -> str:
    if callable(token_factory):
        try:
            value = token_factory()
        except Exception:  # noqa: BLE001 - 갱신 실패는 '로그인 전'과 같이 본다
            value = None
        if isinstance(value, (tuple, list)) and value:
            value = value[0]
        if str(value or "").strip():
            return str(value).strip()
    try:
        return str((store.cloud_tokens() or {}).get("access_token") or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def _send(payload: dict[str, Any], token: str,
          client_factory: Callable[[], Any] | None = None) -> dict[str, Any]:
    try:
        if client_factory is not None:
            client = client_factory()
        else:
            config = supabase_sync.load_config()
            client = supabase_sync.SupabaseClient(config.get("url", ""), config.get("anon_key", ""))
        client.rpc(RPC, payload, token=token)
        _stats["sent"] += 1
        _stats["last_at"] = _dt.datetime.now().isoformat(timespec="seconds")
        return {"ok": True}
    except Exception as exc:  # noqa: BLE001 - 실패는 조용히 (앱 동작에 영향 없음)
        _stats["failed"] += 1
        _stats["last_error"] = str(exc)[:200]
        log.debug("api usage bump failed · %s", exc)
        return {"ok": False, "message": str(exc)[:200]}


def bump(store: Any, count: int = 1, *, token: str | None = None,
         token_factory: Callable[[], Any] | None = None,
         client_factory: Callable[[], Any] | None = None,
         sync: bool = False) -> dict[str, Any]:
    """조회 1동작을 기록한다 — 기본은 백그라운드(fire-and-forget).

    ``sync=True`` 는 테스트·진단용으로 그 자리에서 보낸다.
    """
    n = max(1, min(MAX_PER_BUMP, int(count or 1)))
    add_local(store, n)
    if not enabled(store):
        return {"ok": False, "skipped": "disabled"}
    now = time.monotonic()
    with _pending_lock:
        _pending["count"] = int(_pending.get("count") or 0) + n
        if not sync and (_pending["last_sent"] and now - _pending["last_sent"] < MIN_INTERVAL):
            _stats["held"] += 1
            return {"ok": True, "held": True, "pending": _pending["count"]}
        batch = min(MAX_PER_BUMP, int(_pending["count"] or n))
        _pending["count"] = 0
        _pending["last_sent"] = now
    grant = str(token or "").strip()
    if not grant and not callable(token_factory):
        grant = _token_of(store, None)
    if not grant and not callable(token_factory):
        return {"ok": False, "skipped": "signed_out"}      # 로그인 전에는 서버에 안 보낸다
    payload = {"p_count": int(batch)}
    if sync:
        real = grant or _token_of(store, token_factory)
        if not real:
            return {"ok": False, "skipped": "signed_out"}
        return _send(payload, real, client_factory)
    with _threads_lock:
        _stats["queued"] += 1

    def _run() -> None:
        real = grant or _token_of(store, token_factory)
        if not real:
            return
        _send(payload, real, client_factory)

    thread = threading.Thread(target=_run, name="sa-api-usage", daemon=True)
    thread.start()
    with _threads_lock:
        _threads.append(thread)
        del _threads[:-8]          # 끝난 스레드 참조는 최근 8개만
    return {"ok": True, "queued": True, "count": int(batch)}


def stats() -> dict[str, Any]:
    return dict(_stats)


def wait(timeout: float = 5.0) -> None:
    """테스트용 — 지금까지 띄운 전송 스레드가 끝나기를 기다린다."""
    with _threads_lock:
        threads = list(_threads)
    for thread in threads:
        thread.join(timeout)


def reset_for_tests() -> None:
    with _threads_lock:
        _threads.clear()
    with _pending_lock:
        _pending["count"] = 0
        _pending["last_sent"] = 0.0
    for key in list(_stats):
        _stats[key] = 0 if isinstance(_stats[key], int) else ""

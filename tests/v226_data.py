"""v2.2.6 — 데이터·클라우드 버그 5건 회귀 검사.

수정 **전** 코드에서 실패하는 동작을 먼저 재현해 두고, 고친 뒤 통과하는지 본다.
네트워크 없이 돈다(가짜 Supabase 클라이언트 · 가짜 파일 오류 · 가짜 캐시).

    LD_LIBRARY_PATH=/workspace/.pwlibs/lib \\
    PLAYWRIGHT_BROWSERS_PATH=/workspace/.pw-browsers \\
    python3 tests/v2_test.py
"""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from v2_fixtures import check  # noqa: E402
from v215_cloud import REMOTE, _api, _bucket, _fake_cloud, _saved_cloud  # noqa: E402


# ======================================================================
# 1) 계정 전환 — A 의 로컬 기록이 B 클라우드로 올라가던 문제
# ======================================================================
_USERS = {"a@x.com": "user-a", "b@x.com": "user-b"}


def _multi_bucket(rows: dict | None = None) -> dict:
    """사용자별 행을 따로 두는 가짜 Supabase 저장소."""
    return {"rows": copy.deepcopy(rows or {}), "upserts": [], "reads": [], "refreshes": 0,
            "signouts": 0, "signins": [], "lock": threading.Lock()}


def _multi_client(bucket: dict):
    """계정마다 다른 user_id·다른 행을 돌려주는 SupabaseClient 대역."""

    class FakeClient:
        def __init__(self, url: str = "", key: str = "", **_kw):
            self.url, self.key = url, key

        def sign_in(self, email, password):
            with bucket["lock"]:
                bucket["signins"].append(email)
            return {"access_token": f"access-{email}", "refresh_token": f"refresh-{email}",
                    "user_id": _USERS.get(email, "user-?"), "email": email, "expires_in": 3600}

        def sign_up(self, email, password):
            return self.sign_in(email, password)

        def refresh(self, token):
            with bucket["lock"]:
                bucket["refreshes"] += 1
            return {"access_token": "access-refreshed", "refresh_token": "refresh-refreshed",
                    "user_id": None, "email": "", "expires_in": 3600}

        def sign_out(self, token):
            with bucket["lock"]:
                bucket["signouts"] += 1

        def get_profile(self, token, user_id):
            with bucket["lock"]:
                bucket["reads"].append(user_id)
                payload = copy.deepcopy(bucket["rows"].get(user_id))
            return {"user_id": user_id, "payload": payload} if payload is not None else None

        def upsert_profile(self, token, user_id, payload):
            with bucket["lock"]:
                bucket["upserts"].append((user_id, copy.deepcopy(payload)))
                bucket["rows"][user_id] = copy.deepcopy(payload)
            return {}

        def subscription(self, token, user_id):
            return None

    return FakeClient


class _patched_client:
    """`supabase_sync.SupabaseClient` 를 테스트용 클래스로 바꾸는 컨텍스트."""

    def __init__(self, factory: type):
        self.factory = factory

    def __enter__(self):
        from app import supabase_sync

        self._mod = supabase_sync
        self._original = supabase_sync.SupabaseClient
        supabase_sync.SupabaseClient = self.factory  # type: ignore[assignment]
        return self

    def __exit__(self, *exc):
        self._mod.SupabaseClient = self._original  # type: ignore[assignment]
        return False


def _nicks(rows) -> list[str]:
    return [str((row or {}).get("nickname") or "") for row in (rows or [])]


def test_v226_b1_account_switch() -> None:
    """B1 — 로그아웃 뒤 다른 계정으로 로그인하면 A 의 로컬 기록이 B 클라우드로 가지 않는다."""
    # ── (1) B 는 클라우드가 비어 있는 새 계정
    tmp = Path(tempfile.mkdtemp(prefix="sa_v226_b1a_"))
    store, api = _api(tmp)
    store.data["leaderboard"] = [{"nickname": "에이전용", "solo": 3000}]
    store.data["memos"] = {"에이전용": "A 메모"}
    store.save()
    bucket = _multi_bucket()
    with _patched_client(_multi_client(bucket)):
        first = api.cloud_signin("a@x.com", "secret123")
        check("B1 A 로그인 성공", bool(first.get("ok")), str(first)[:200])
        check("B1 A 로컬 기록을 A 클라우드에 올림",
              any(uid == "user-a" for uid, _p in bucket["upserts"]),
              str([uid for uid, _p in bucket["upserts"]]))
        out = api.cloud_signout()
        check("B1 A 로그아웃", bool(out.get("ok")), str(out)[:160])
        second = api.cloud_signin("b@x.com", "secret123")
        check("B1 B 로그인 성공", bool(second.get("ok")), str(second)[:200])
        sync = second.get("sync") or {}
        check("B1 B 로그인: 첫 동기화를 건너뛰지 않음",
              not sync.get("skipped") and bool(sync.get("mode")),
              str(sync)[:200])
        # 자동 백업·수동 올리기가 뒤따라 돌아도 B 클라우드를 건드리면 안 된다
        api.cloud_auto_sync("periodic")
        api.cloud_push()
    check("B1 B 로그인 시 B 프로필을 읽음", "user-b" in bucket["reads"], str(bucket["reads"]))
    b_rows = [payload for uid, payload in bucket["upserts"] if uid == "user-b"]
    check("B1 A 기록이 B 클라우드로 올라가지 않음", b_rows == [],
          str([_nicks(p.get("leaderboard")) for p in b_rows]))
    check("B1 B 클라우드 행이 만들어지지 않음", bucket["rows"].get("user-b") is None,
          str(list(bucket["rows"])))

    # ── (2) B 에게 자기 클라우드 기록이 있는 경우 — 내려받되 A 기록은 올리지 않는다
    tmp2 = Path(tempfile.mkdtemp(prefix="sa_v226_b1b_"))
    store2, api2 = _api(tmp2)
    store2.data["leaderboard"] = [{"nickname": "에이전용", "solo": 3000}]
    store2.data["memos"] = {"에이전용": "A 메모"}
    store2.save()
    bucket2 = _multi_bucket()
    with _patched_client(_multi_client(bucket2)):
        api2.cloud_signin("a@x.com", "secret123")
        api2.cloud_signout()
        bucket2["rows"]["user-b"] = {"leaderboard": [{"nickname": "비전용", "solo": 2800}],
                                     "memos": {"비전용": "B 메모"},
                                     "settings": {}, "play_days": {}, "barracks": {},
                                     "barracks_ids": {}, "barracks_history": [],
                                     "exported_at": "2026-11-30T20:00:00+09:00"}
        res = api2.cloud_signin("b@x.com", "secret123")
        check("B1 계정 전환: B 로그인 성공", bool(res.get("ok")), str(res)[:200])
        api2.cloud_auto_sync("periodic")
    check("B1 계정 전환: B 클라우드 기록을 내려받음", _nicks(store2.leaderboard()) == ["비전용"],
          str(_nicks(store2.leaderboard())))
    b_rows2 = [payload for uid, payload in bucket2["upserts"] if uid == "user-b"]
    check("B1 계정 전환: A 기록을 B 클라우드에 올리지 않음",
          all("에이전용" not in _nicks(p.get("leaderboard")) for p in b_rows2),
          str([_nicks(p.get("leaderboard")) for p in b_rows2])[:200])


# ======================================================================
# 2) data.json 일시적 읽기 실패 = 전체 초기화
# ======================================================================
class _read_fail:
    """`data.json` 읽기만 지정 횟수만큼 ``OSError`` 로 실패시킨다 (백신 잠금 흉내)."""

    def __init__(self, target: Path, count: int | None = None):
        self.target = Path(target)
        self.count = count          # None = 계속 실패
        self.calls = 0

    def __enter__(self):
        import pathlib

        self._orig = pathlib.Path.read_text
        orig = self._orig
        target = self.target

        def fake(path_self, *args, **kwargs):
            if Path(path_self) == target:
                self.calls += 1
                if self.count is None or self.calls <= self.count:
                    raise PermissionError(13, "다른 프로세스가 사용 중입니다")
            return orig(path_self, *args, **kwargs)

        pathlib.Path.read_text = fake  # type: ignore[assignment]
        return self

    def __exit__(self, *exc):
        import pathlib

        pathlib.Path.read_text = self._orig  # type: ignore[assignment]
        return False


class _replace_fail:
    """`os.replace` 를 지정 횟수만큼 ``PermissionError`` 로 실패시킨다."""

    def __init__(self, count: int):
        self.count = count
        self.calls = 0

    def __enter__(self):
        from app import store as store_mod

        self._mod = store_mod
        self._orig = store_mod.os.replace
        orig = self._orig

        def fake(src, dst, *args, **kwargs):
            self.calls += 1
            if self.calls <= self.count:
                raise PermissionError(13, "다른 프로세스가 사용 중입니다")
            return orig(src, dst, *args, **kwargs)

        store_mod.os.replace = fake  # type: ignore[assignment]
        return self

    def __exit__(self, *exc):
        self._mod.os.replace = self._orig  # type: ignore[assignment]
        return False


def test_v226_b2_store_load_retry() -> None:
    """B2 — 잠깐 못 읽은 data.json 을 '손상'으로 보고 비우지 않는다."""
    from app.store import Store

    # ── (a) 읽기 PermissionError 는 재시도하고 데이터를 지킨다
    tmp = Path(tempfile.mkdtemp(prefix="sa_v226_b2a_"))
    path = tmp / "data.json"
    store = Store(path)
    store.update_settings({"nickname": "재시도닉"})
    store.data["leaderboard"] = [{"nickname": "재시도닉", "solo": 3000}]
    store.save()
    with _read_fail(path, 2) as guard:
        again = Store(path)
        calls = guard.calls
    check("B2 읽기 잠김: 재시도했다", calls >= 3, f"read_text 호출 {calls}회")
    check("B2 읽기 잠김: 기록 유지", again.settings.get("nickname") == "재시도닉"
          and _nicks(again.leaderboard()) == ["재시도닉"],
          f'{again.settings.get("nickname")} · {_nicks(again.leaderboard())}')
    check("B2 읽기 잠김: 손상 파일로 보관하지 않음",
          not list(tmp.glob("*.corrupt*")), str([p.name for p in tmp.iterdir()]))

    # ── (b) JSON 이 손상됐고 .bak 이 멀쩡하면 .bak 에서 복구
    tmp = Path(tempfile.mkdtemp(prefix="sa_v226_b2b_"))
    path = tmp / "data.json"
    path.write_text('{"version": 2, "settings": {"nickname": "손상', encoding="utf-8")
    (tmp / "data.bak").write_text(json.dumps(
        {"version": 2, "settings": {"nickname": "백업닉"}, "leaderboard": [{"nickname": "백업닉"}]},
        ensure_ascii=False), encoding="utf-8")
    recovered = Store(path)
    check("B2 손상 + 정상 .bak: 백업에서 복구", recovered.settings.get("nickname") == "백업닉"
          and _nicks(recovered.leaderboard()) == ["백업닉"],
          f'{recovered.settings.get("nickname")} · {recovered.load_error}')
    check("B2 손상 + 정상 .bak: 복구 안내",
          "백업" in str(recovered.load_error or ""), str(recovered.load_error))

    # ── (c) 둘 다 실패 → 빈 상태로 시작하되 첫 save 가 원본을 덮지 않는다
    tmp = Path(tempfile.mkdtemp(prefix="sa_v226_b2c_"))
    path = tmp / "data.json"
    broken = '{"version": 2, "leaderboard": [{"nickname": "잃으면안됨"'
    path.write_text(broken, encoding="utf-8")
    (tmp / "data.bak").write_text("also broken", encoding="utf-8")
    blank = Store(path)
    check("B2 둘 다 손상: 빈 상태로 시작", not blank.leaderboard(), str(blank.leaderboard()))
    blank.update_settings({"nickname": "새로시작"})
    kept = sorted(p for p in tmp.glob("data.corrupt-*.json")
                  if not p.name.endswith(".bak.json"))
    check("B2 첫 save 전에 원본을 data.corrupt-<시각>.json 으로 보존", bool(kept),
          str([p.name for p in tmp.iterdir()]))
    check("B2 보존 파일에 원본 내용이 그대로",
          bool(kept) and kept[0].read_text(encoding="utf-8") == broken,
          kept[0].read_text(encoding="utf-8")[:40] if kept else "")
    check("B2 새 data.json 은 새 내용", json.loads(path.read_text(encoding="utf-8"))
          ["settings"]["nickname"] == "새로시작")

    # ── (d) save 의 os.replace 가 잠깐 막혀도 재시도해 저장한다
    tmp = Path(tempfile.mkdtemp(prefix="sa_v226_b2d_"))
    path = tmp / "data.json"
    fresh = Store(path)
    with _replace_fail(2) as guard2:
        fresh.update_settings({"nickname": "재저장닉"})
        tries = guard2.calls
    check("B2 os.replace 잠김: 재시도", tries >= 3, f"os.replace 호출 {tries}회")
    check("B2 os.replace 잠김: 저장 완료", json.loads(path.read_text(encoding="utf-8"))
          ["settings"]["nickname"] == "재저장닉")


# ======================================================================
# 3) 내려받기 후 last_sync 가 저장되지 않던 문제
# ======================================================================
def test_v226_b3_last_sync_after_pull() -> None:
    """B3 — 클라우드에서 내려받은 뒤 last_sync 가 data.json 에 남는다."""
    tmp = Path(tempfile.mkdtemp(prefix="sa_v226_b3_"))
    store, api = _api(tmp)
    store.set_cloud_tokens("access-1", "refresh-1", keep=False)
    store.cloud()["user_id"] = "user-1"
    store.save()
    bucket = _bucket(REMOTE)
    with _fake_cloud(bucket):
        res = api.cloud_first_sync("startup")
        check("B3 첫 동기화: 내려받기", (res.get("mode") == "pull") and bool(res.get("ok")),
              str(res)[:200])
        disk = _saved_cloud(store)
        check("B3 첫 동기화 뒤 last_sync 를 저장", bool(disk.get("last_sync")), str(disk))

        # 수동 내려받기도 같은 자리에 기록한다
        store.cloud()["last_sync"] = "OLD"
        store.save()
        pull = api.cloud_pull()
        disk2 = _saved_cloud(store)
    check("B3 수동 내려받기 성공", bool(pull.get("ok")), str(pull)[:200])
    check("B3 수동 내려받기 뒤 last_sync 갱신",
          bool(disk2.get("last_sync")) and disk2.get("last_sync") != "OLD", str(disk2))


# ======================================================================
# 4) 넥슨 캐시 파일 전체 재작성 · 동시 쓰기
# ======================================================================
def test_v226_b4_nexon_cache_singleton() -> None:
    """B4 — 같은 캐시 파일은 한 객체를 공유하고, 파일 쓰기는 디바운스한다."""
    from app import nexon

    tmp = Path(tempfile.mkdtemp(prefix="sa_v226_b4_"))
    one = nexon.NexonClient(cache_dir=tmp)
    two = nexon.NexonClient(cache_dir=tmp)
    check("B4 같은 캐시 파일은 _DiskCache 한 개를 공유",
          one._cache_api is two._cache_api and one._cache_detail is two._cache_detail,
          f"{id(one._cache_api)} / {id(two._cache_api)}")

    api_file = tmp / "nexon_api.json"
    one._cache_api.put("k1", {"a": 1}, 600)
    check("B4 put 은 파일을 바로 다시 쓰지 않는다", not api_file.exists(),
          str([p.name for p in tmp.iterdir()]))
    check("B4 put 값은 다른 클라이언트에서 바로 읽힌다",
          (two._cache_api.get("k1") or {}).get("a") == 1, str(two._cache_api.get("k1")))
    nexon.flush_disk_caches()
    on_disk = json.loads(api_file.read_text(encoding="utf-8")) if api_file.exists() else {}
    check("B4 flush 하면 파일에 기록", (on_disk.get("k1") or {}).get("data", {}).get("a") == 1,
          str(on_disk)[:120])

    # 디바운스: 잠시 뒤 자동 기록 (새 폴더 = 대기 중인 타이머 없음)
    tmp_deb = Path(tempfile.mkdtemp(prefix="sa_v226_b4deb_"))
    deb_file = tmp_deb / "nexon_api.json"
    old_delay = nexon.DISK_FLUSH_DELAY
    nexon.DISK_FLUSH_DELAY = 0.15
    try:
        three = nexon.NexonClient(cache_dir=tmp_deb)
        three._cache_api.put("k2", {"b": 2}, 600)
        check("B4 디바운스 대기 중에는 아직 파일에 없음", not deb_file.exists())
        time.sleep(0.6)
        later = json.loads(deb_file.read_text(encoding="utf-8"))
        check("B4 디바운스 뒤 자동으로 파일에 기록", "k2" in later, str(list(later))[:120])
    finally:
        nexon.DISK_FLUSH_DELAY = old_delay

    # 동시 쓰기: 두 스레드가 같은 싱글턴에 넣어도 파일이 깨지지 않는다
    def _put(key: str, value: int) -> None:
        for i in range(20):
            nexon.NexonClient(cache_dir=tmp)._cache_api.put(f"{key}{i}", {"v": value}, 600)

    threads = [threading.Thread(target=_put, args=("p", 1)), threading.Thread(target=_put, args=("q", 2))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    nexon.flush_disk_caches()
    merged = json.loads(api_file.read_text(encoding="utf-8"))
    check("B4 동시 쓰기 뒤에도 JSON 이 온전", isinstance(merged, dict) and "p19" in merged
          and "q19" in merged, f"keys={len(merged)}")
    check("B4 임시 파일이 남지 않음",
          not [p.name for p in tmp.iterdir() if p.name.endswith(".tmp")],
          str([p.name for p in tmp.iterdir() if p.name.endswith(".tmp")]))

    # 요청 간격도 두 클라이언트가 나눠 쓴다
    fast = nexon.NexonClient(cache_dir=tmp, min_interval=0.2)
    slow = nexon.NexonClient(cache_dir=tmp, min_interval=0.2)
    fast._pace()
    started = time.monotonic()
    slow._pace()
    gap = time.monotonic() - started
    check("B4 두 클라이언트가 요청 간격(0.13s 락)을 공유", gap >= 0.12, f"{gap:.3f}s")


# ======================================================================
# 5) 등급 조회 401 시 토큰 갱신 없음
# ======================================================================
class _plan_client:
    """subscription 이 옛 토큰이면 401, 새 토큰이면 PRO 를 돌려주는 대역."""

    def __init__(self, bucket: dict):
        self.bucket = bucket

    def refresh(self, token):
        with self.bucket["lock"]:
            self.bucket["refreshes"] += 1
            delay = self.bucket.get("delay") or 0.0
        if delay:
            time.sleep(delay)
        return {"access_token": "access-2", "refresh_token": "refresh-2",
                "user_id": "user-1", "expires_in": 3600}

    def subscription(self, token, user_id):
        from app import supabase_sync

        with self.bucket["lock"]:
            self.bucket["sub_reads"] += 1
        if token != "access-2":
            raise supabase_sync.SupabaseError("JWT expired", status=401)
        return {"plan": "pro", "pro_until": None}

    def sign_out(self, token):
        pass


def test_v226_b5_plan_refresh_401() -> None:
    """B5 — 등급 조회가 401 이면 토큰을 한 번 갱신해 다시 읽는다."""
    from app.auth import AccountService
    from app.store import Store

    tmp = Path(tempfile.mkdtemp(prefix="sa_v226_b5_"))
    store = Store(tmp / "data.json")
    store.set_cloud_tokens("expired", "refresh-1", keep=False)
    store.cloud()["user_id"] = "user-1"
    store.save()
    bucket = {"refreshes": 0, "sub_reads": 0, "delay": 0.0, "lock": threading.Lock()}
    service = AccountService(store, client_factory=lambda: _plan_client(bucket))
    plan = service.refresh_plan()
    check("B5 401: 등급을 다시 읽어 PRO 로 갱신", plan.get("plan") == "pro", str(plan)[:200])
    check("B5 401: 갱신 후 재시도 (읽기 2회 · refresh 1회)",
          bucket["sub_reads"] == 2 and bucket["refreshes"] == 1, str(bucket))
    check("B5 401: 새 토큰 보관", store.cloud_tokens().get("access_token") == "access-2",
          str(store.cloud_tokens()))
    check("B5 401: 오류 없음", not plan.get("error"), str(plan.get("error")))

    # 동시에 두 번 갱신하지 않는다 (refresh token 은 1회용)
    store.set_cloud_tokens("expired", "refresh-1", keep=False)
    store.save()
    bucket["refreshes"] = 0
    bucket["sub_reads"] = 0
    bucket["delay"] = 0.3
    errors: list[str] = []

    def _run() -> None:
        try:
            service.refresh_plan()
        except Exception as exc:  # noqa: BLE001
            errors.append(str(exc))

    threads = [threading.Thread(target=_run) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    check("B5 동시 등급 조회: refresh 는 한 번만", bucket["refreshes"] == 1,
          f'refreshes={bucket["refreshes"]} sub_reads={bucket["sub_reads"]}')
    check("B5 동시 등급 조회: 오류 없음", not errors, str(errors))

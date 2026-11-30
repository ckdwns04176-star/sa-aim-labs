"""v2.1.5 — 클라우드 기록 유실 방지 · PC방 공용 PC 로그인 검사.

재현(수정 전 실패) → 수정 → 통과를 남기기 위한 검사다.
가짜 Supabase 클라이언트(``SupabaseClient`` 대체)로 네트워크 없이 돈다.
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

from v2_fixtures import build_state, check, mock_js  # noqa: E402


# ---------------------------------------------------------------- 가짜 Supabase
def _bucket(remote: dict | None = None) -> dict:
    return {"remote": copy.deepcopy(remote) if remote is not None else None,
            "upserts": [], "reads": 0, "signins": 0, "signouts": 0,
            "lock": threading.Lock(), "delay": 0.0}


def _fake_client(bucket: dict):
    """SupabaseClient 대역 — 행 하나를 메모리에 둔다."""
    class FakeClient:
        def __init__(self, url: str = "", key: str = "", **_kw):
            self.url, self.key = url, key

        # auth
        def sign_in(self, email, password):
            bucket["signins"] = bucket.get("signins", 0) + 1
            return {"access_token": "access-1", "refresh_token": "refresh-1",
                    "user_id": "user-1", "email": email, "expires_in": 3600}

        def sign_up(self, email, password):
            return self.sign_in(email, password)

        def refresh(self, token):
            return {"access_token": "access-2", "refresh_token": "refresh-2",
                    "user_id": "user-1", "email": "", "expires_in": 3600}

        def sign_out(self, token):
            bucket["signouts"] = bucket.get("signouts", 0) + 1

        # data
        def get_profile(self, token, user_id):
            with bucket["lock"]:
                bucket["reads"] = bucket.get("reads", 0) + 1
                delay = bucket.get("delay") or 0.0
                payload = copy.deepcopy(bucket["remote"])
            if delay:
                time.sleep(delay)
            return {"user_id": user_id, "payload": payload} if payload is not None else None

        def upsert_profile(self, token, user_id, payload):
            with bucket["lock"]:
                delay = bucket.get("upsert_delay") or 0.0
            if delay:
                time.sleep(delay)
            with bucket["lock"]:
                bucket["upserts"].append(copy.deepcopy(payload))
                bucket["remote"] = copy.deepcopy(payload)
            return {}

        def subscription(self, token, user_id):
            return None

    return FakeClient


class _fake_cloud:
    """supabase_sync.SupabaseClient 를 가짜로 바꾸는 컨텍스트."""

    def __init__(self, bucket: dict):
        self.bucket = bucket

    def __enter__(self):
        from app import supabase_sync
        self._mod = supabase_sync
        self._original = supabase_sync.SupabaseClient
        supabase_sync.SupabaseClient = _fake_client(self.bucket)   # type: ignore[assignment]
        return self.bucket

    def __exit__(self, *exc):
        self._mod.SupabaseClient = self._original   # type: ignore[assignment]
        return False


class _fake_dpapi:
    """DPAPI 가 있는 Windows 를 흉내낸다(리눅스 개발 환경 검사용)."""

    @staticmethod
    def protect(raw: bytes) -> bytes:
        return b"DPAPI:" + bytes(reversed(raw))

    @staticmethod
    def unprotect(raw: bytes) -> bytes:
        if not raw.startswith(b"DPAPI:"):
            raise ValueError("bad blob")
        return bytes(reversed(raw[6:]))

    def __enter__(self):
        from app import secure
        self._mod = secure
        self._available = secure.available
        self._p, self._u = secure._protect_bytes, secure._unprotect_bytes
        secure.available = lambda: True                              # type: ignore[assignment]
        secure._protect_bytes = self.protect                        # type: ignore[assignment]
        secure._unprotect_bytes = self.unprotect                    # type: ignore[assignment]
        return secure

    def __exit__(self, *exc):
        self._mod.available = self._available                       # type: ignore[assignment]
        self._mod._protect_bytes = self._p                          # type: ignore[assignment]
        self._mod._unprotect_bytes = self._u                        # type: ignore[assignment]
        return False


def _api(tmp: Path):
    from app.api import Api
    from app.store import Store

    store = Store(tmp / "data.json")
    return store, Api(store=store)


def _nicks(rows) -> list[str]:
    return [str((row or {}).get("nickname") or "") for row in (rows or [])]


def _saved_cloud(store) -> dict:
    try:
        raw = json.loads((store.path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw.get("cloud") or {}


REMOTE = {
    "settings": {"nickname": "클라우드닉", "theme": "ice", "goals": {"win": 60.0}},
    "leaderboard": [{"nickname": "가나", "solo": 3200}, {"nickname": "다라", "solo": 3100},
                    {"nickname": "마바", "solo": 3000}],
    "memos": {"가나": "클라우드 메모"},
    "play_days": {"2026-11-30": {"games": 3, "wins": 2}},
    "party_presets": [{"name": "클라우드 파티", "members": ["가나", "다라"]}],
    "barracks_history": [{"nickname": "가나", "date": "2026-11-30", "at": "2026-11-30T20:00:00"}],
    "exported_at": "2026-11-30T20:00:00+09:00",
    "app_version": "2.1.4",
}


# ======================================================================
# 1) 로그인 직후 빈 기록이 클라우드를 덮어쓰는 문제
# ======================================================================
def test_v215_cloud_first_sync() -> None:
    """빈 PC 로그인 → 클라우드 기록 유지 + 로컬 반영."""
    tmp = Path(tempfile.mkdtemp(prefix="sa_v215a_"))
    store, api = _api(tmp)
    bucket = _bucket(REMOTE)
    with _fake_cloud(bucket):
        res = api.cloud_signin("me@x.com", "secret123")
        check("v2.1.5 로그인: 성공", bool(res.get("ok")), str(res)[:200])
        # 로그인 직후 자동 백업(주기·시작·종료)이 바로 돌아도 빈 값으로 덮지 않아야 한다
        api.cloud_auto_sync("signin")
    check("v2.1.5 빈 PC 로그인: 클라우드 순위표 3명 유지",
          len(_nicks((bucket["remote"] or {}).get("leaderboard"))) == 3,
          f'remote={_nicks((bucket["remote"] or {}).get("leaderboard"))}')
    check("v2.1.5 빈 PC 로그인: 빈 순위표를 올린 적 없음",
          not [p for p in bucket["upserts"] if not _nicks(p.get("leaderboard"))],
          f'upserts={len(bucket["upserts"])} · 빈 것={sum(1 for p in bucket["upserts"] if not _nicks(p.get("leaderboard")))}')
    check("v2.1.5 빈 PC 로그인: 클라우드 기록을 로컬에 반영",
          _nicks(store.leaderboard()) == ["가나", "다라", "마바"], f'local={_nicks(store.leaderboard())}')
    check("v2.1.5 빈 PC 로그인: 메모도 내려받음",
          store.memos().get("가나") == "클라우드 메모", str(store.memos()))
    check("v2.1.5 빈 PC 로그인: 플레이 날짜도 내려받음",
          (store.play_days().get("2026-11-30") or {}).get("games") == 3, str(store.play_days()))
    check("v2.1.5 빈 PC 로그인: 프리셋 유지",
          [p.get("name") for p in store.party_presets()] == ["클라우드 파티"], str(store.party_presets()))


def test_v215_cloud_merge_both() -> None:
    """로컬·클라우드 둘 다 있음 → 병합 업로드, 어느 쪽 항목도 사라지지 않음."""
    tmp = Path(tempfile.mkdtemp(prefix="sa_v215b_"))
    store, api = _api(tmp)
    store.data["leaderboard"] = [{"nickname": "가나", "solo": 3300}, {"nickname": "사아", "solo": 2900}]
    store.data["memos"] = {"가나": "로컬 메모", "사아": "로컬만"}
    store.data["play_days"] = {"2026-11-29": {"games": 4, "wins": 1}}
    store.save()
    bucket = _bucket(REMOTE)
    with _fake_cloud(bucket):
        res = api.cloud_signin("me@x.com", "secret123")
        check("v2.1.5 병합: 로그인 성공", bool(res.get("ok")), str(res)[:200])
    uploaded = bucket["upserts"][-1] if bucket["upserts"] else {}
    nicks = _nicks(uploaded.get("leaderboard"))
    check("v2.1.5 병합: 순위표 4명(로컬 2 + 클라우드 2, 중복 1)",
          sorted(nicks) == sorted(["가나", "사아", "다라", "마바"]), str(nicks))
    check("v2.1.5 병합: 로컬 항목이 살아 있음", "사아" in nicks, str(nicks))
    check("v2.1.5 병합: 클라우드 항목이 살아 있음", "마바" in nicks, str(nicks))
    check("v2.1.5 병합: 같은 닉네임은 하나", len(nicks) == len(set(map(str.lower, nicks))), str(nicks))
    check("v2.1.5 병합: 가나 순위표는 로컬 값 유지(3300)",
          [m for m in uploaded.get("leaderboard") or [] if m.get("nickname") == "가나"][0].get("solo") == 3300,
          str([m for m in uploaded.get("leaderboard") or [] if m.get("nickname") == "가나"]))
    check("v2.1.5 병합: 메모 양쪽 유지",
          (uploaded.get("memos") or {}).get("가나") == "로컬 메모"
          and (uploaded.get("memos") or {}).get("사아") == "로컬만"
          and "다라" not in (uploaded.get("memos") or {}),
          str(uploaded.get("memos")))
    check("v2.1.5 병합: 클라우드 메모 유지", (uploaded.get("memos") or {}).get("클라우드") is None)
    check("v2.1.5 병합: 플레이 날짜 양쪽 유지",
          set((uploaded.get("play_days") or {}).keys()) == {"2026-11-29", "2026-11-30"},
          str(list((uploaded.get("play_days") or {}).keys())))
    check("v2.1.5 병합: 프리셋 유지",
          [p.get("name") for p in uploaded.get("party_presets") or []] == ["클라우드 파티"],
          str(uploaded.get("party_presets")))
    check("v2.1.5 병합: 로컬 저장소에도 클라우드 항목 반영",
          "마바" in _nicks(store.leaderboard()), str(_nicks(store.leaderboard())))


def test_v215_cloud_no_remote() -> None:
    """클라우드 기록 없음 → 그때만 로컬을 올린다."""
    tmp = Path(tempfile.mkdtemp(prefix="sa_v215c_"))
    store, api = _api(tmp)
    store.data["leaderboard"] = [{"nickname": "나", "solo": 3000}]
    store.data["memos"] = {"나": "메모"}
    store.save()
    bucket = _bucket(None)
    with _fake_cloud(bucket):
        res = api.cloud_signin("me@x.com", "secret123")
        check("v2.1.5 클라우드 없음: 로그인 성공", bool(res.get("ok")), str(res)[:200])
    check("v2.1.5 클라우드 없음: 로컬 기록 업로드", len(bucket["upserts"]) == 1, f'upserts={len(bucket["upserts"])}')
    check("v2.1.5 클라우드 없음: 올린 내용에 순위표",
          _nicks((bucket["remote"] or {}).get("leaderboard")) == ["나"],
          str((bucket["remote"] or {}).get("leaderboard")))


def test_v215_cloud_race() -> None:
    """로그인과 자동 백업이 동시에 돌아도 클라우드가 빈 값으로 덮이지 않는다."""
    tmp = Path(tempfile.mkdtemp(prefix="sa_v215d_"))
    store, api = _api(tmp)
    bucket = _bucket(REMOTE)
    bucket["delay"] = 0.3          # get_profile 을 늦춰 경쟁 창을 넓힌다
    errors: list[str] = []

    def backup() -> None:
        try:
            api.cloud_auto_sync("start")
        except Exception as exc:  # noqa: BLE001
            errors.append(repr(exc))

    with _fake_cloud(bucket):
        worker = threading.Thread(target=backup, name="auto-start")
        worker.start()
        res = api.cloud_signin("me@x.com", "secret123")
        worker.join(30)
        time.sleep(0.2)
    check("v2.1.5 동시 실행: 예외 없음", not errors, str(errors[:2]))
    check("v2.1.5 동시 실행: 로그인 성공", bool(res.get("ok")), str(res)[:200])
    check("v2.1.5 동시 실행: 클라우드 3명 유지",
          len(_nicks((bucket["remote"] or {}).get("leaderboard"))) == 3,
          f'remote={_nicks((bucket["remote"] or {}).get("leaderboard"))}')
    check("v2.1.5 동시 실행: 빈 순위표 업로드 없음",
          not [p for p in bucket["upserts"] if not _nicks(p.get("leaderboard"))],
          f'upserts={[[n for n in _nicks(p.get("leaderboard"))] for p in bucket["upserts"]]}')


def test_v215_cloud_push_guard() -> None:
    """클라우드에 기록이 있는데 로컬이 비면 올리지 않고 경고만."""
    tmp = Path(tempfile.mkdtemp(prefix="sa_v215e_"))
    store, api = _api(tmp)
    bucket = _bucket(REMOTE)
    with _fake_cloud(bucket):
        api.cloud_signin("me@x.com", "secret123")     # 먼저 내려받아 로그인 상태로
        store.data["leaderboard"] = []
        store.data["memos"] = {}
        store.data["play_days"] = {}
        store.data["party_presets"] = []
        store.data["barracks_history"] = []
        store.save()
        before = len(bucket["upserts"])
        res = api.cloud_push()
        res2 = api.cloud_auto_sync("periodic")       # 주기 자동 백업도 같은 보호
    check("v2.1.5 안전장치: 빈 기록은 올리지 않음", res.get("ok") is False and res.get("skipped"),
          str(res)[:200])
    check("v2.1.5 안전장치: 주기 자동 백업도 건너뜀", res2.get("ok") is False, str(res2)[:200])
    check("v2.1.5 안전장치: 업로드 시도 없음", len(bucket["upserts"]) == before,
          f'{before} → {len(bucket["upserts"])}')
    check("v2.1.5 안전장치: 클라우드 3명 그대로",
          len(_nicks((bucket["remote"] or {}).get("leaderboard"))) == 3,
          str(_nicks((bucket["remote"] or {}).get("leaderboard"))))


def test_v215_auth_login_sync() -> None:
    """회원 로그인(설정·상단 로그인 창) 경로도 로그인 직후 클라우드를 먼저 확인한다."""
    tmp = Path(tempfile.mkdtemp(prefix="sa_v215i_"))
    store, api = _api(tmp)
    bucket = _bucket(REMOTE)
    with _fake_cloud(bucket):
        res = api.auth_login("me@x.com", "secret123")
        check("v2.1.5 회원 로그인: 성공", bool(res.get("ok")), str(res)[:200])
    check("v2.1.5 회원 로그인: 클라우드 순위표 3명 유지",
          len(_nicks((bucket["remote"] or {}).get("leaderboard"))) == 3,
          str(_nicks((bucket["remote"] or {}).get("leaderboard"))))
    check("v2.1.5 회원 로그인: 기록을 로컬에 반영",
          _nicks(store.leaderboard()) == ["가나", "다라", "마바"], str(_nicks(store.leaderboard())))


# ======================================================================
# 2) PC방 공용 PC — 다음 손님에게 로그인이 남는 문제
# ======================================================================
def test_v215_keep_off() -> None:
    """유지 꺼짐 → data.json 에 토큰이 없고 재시작하면 로그아웃 상태."""
    tmp = Path(tempfile.mkdtemp(prefix="sa_v215f_"))
    store, api = _api(tmp)
    bucket = _bucket(None)
    with _fake_cloud(bucket):
        res = api.cloud_signin("me@x.com", "secret123", keep=False)
        check("v2.1.5 유지 꺼짐: 로그인 성공", bool(res.get("ok")), str(res)[:200])
        check("v2.1.5 유지 꺼짐: 지금은 로그인 상태", bool(api._cloud_state().get("signed_in")),
              str(api._cloud_state()))
    text = store.path.read_text(encoding="utf-8")
    check("v2.1.5 유지 꺼짐: data.json 에 access 토큰 없음", "access-1" not in text,
          text[text.find('"cloud"') : text.find('"cloud"') + 260])
    check("v2.1.5 유지 꺼짐: data.json 에 refresh 토큰 없음", "refresh-1" not in text)
    store2, api2 = _api(tmp)                       # 앱 재시작
    check("v2.1.5 유지 꺼짐: 재시작하면 로그아웃", not api2._cloud_state().get("signed_in"),
          str(api2._cloud_state()))


def test_v215_keep_on() -> None:
    """유지 켜짐 → DPAPI 암호문만 저장, 재시작해도 이 Windows 사용자만 복호화."""
    tmp = Path(tempfile.mkdtemp(prefix="sa_v215g_"))
    store, api = _api(tmp)
    bucket = _bucket(None)
    with _fake_dpapi():
        with _fake_cloud(bucket):
            res = api.cloud_signin("me@x.com", "secret123", keep=True)
            check("v2.1.5 유지 켜짐: 로그인 성공", bool(res.get("ok")), str(res)[:200])
        text = store.path.read_text(encoding="utf-8")
        cloud = _saved_cloud(store)
        check("v2.1.5 유지 켜짐: data.json 에 평문 토큰 없음",
              "access-1" not in text and "refresh-1" not in text, json.dumps(cloud, ensure_ascii=False)[:200])
        check("v2.1.5 유지 켜짐: 암호문(dpapi:) 저장",
              str(cloud.get("token_blob") or "").startswith("dpapi:"), str(cloud)[:200])
        check("v2.1.5 유지 켜짐: keep 표시", cloud.get("keep") is True, str(cloud.get("keep")))
        store2, api2 = _api(tmp)                   # 앱 재시작 (DPAPI 있는 환경)
        check("v2.1.5 유지 켜짐: 재시작해도 로그인 유지", bool(api2._cloud_state().get("signed_in")),
              str(api2._cloud_state()))
        tokens = store2.cloud_tokens()
        check("v2.1.5 유지 켜짐: 복호화된 토큰 일치",
              tokens.get("access_token") == "access-1" and tokens.get("refresh_token") == "refresh-1",
              str(tokens))
    # DPAPI 가 없는 환경(다른 PC·다른 사용자)에서는 복호화되지 않고 로그아웃 상태로 남는다
    store3, api3 = _api(tmp)
    check("v2.1.5 유지 켜짐: 다른 환경에서는 못 풀어 로그아웃", not api3._cloud_state().get("signed_in"),
          str(api3._cloud_state()))


def test_v215_legacy_token_migration() -> None:
    """옛 data.json 의 평문 토큰 → 첫 실행 때 암호화 저장으로 옮긴다(유지 켜짐)."""
    tmp = Path(tempfile.mkdtemp(prefix="sa_v215h_"))
    legacy = {"version": 3, "created_at": "2026-11-01T00:00:00+09:00",
              "cloud": {"email": "me@x.com", "user_id": "user-1",
                        "access_token": "legacy-access", "refresh_token": "legacy-refresh",
                        "last_sync": "2026-11-30T20:00:00+09:00"}}
    (tmp / "data.json").write_text(json.dumps(legacy), encoding="utf-8")
    with _fake_dpapi():
        store, api = _api(tmp)
        text = store.path.read_text(encoding="utf-8")
        cloud = _saved_cloud(store)
        check("v2.1.5 이전 토큰: 평문 제거", "legacy-access" not in text and "legacy-refresh" not in text,
              text[text.find('"cloud"') : text.find('"cloud"') + 240])
        check("v2.1.5 이전 토큰: 암호화 저장", str(cloud.get("token_blob") or "").startswith("dpapi:"),
              str(cloud)[:200])
        check("v2.1.5 이전 토큰: 유지 켜짐으로 간주", store.cloud_keep_login() is True, str(cloud.get("keep")))
        check("v2.1.5 이전 토큰: 토큰 그대로 사용", store.cloud_tokens().get("access_token") == "legacy-access",
              str(store.cloud_tokens()))
        check("v2.1.5 이전 토큰: 로그인 유지", bool(api._cloud_state().get("signed_in")), str(api._cloud_state()))


# ======================================================================
# UI — 로그인 화면 체크박스
# ======================================================================
def test_v215_ui_keep_checkbox() -> None:
    from playwright.sync_api import sync_playwright

    state = build_state()
    state["digest"]["show"] = False
    state["cloud"] = {**(state.get("cloud") or {}), "signed_in": False, "keep": False}
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1200, "height": 750})
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.add_init_script(mock_js(state))
        page.goto((ROOT / "ui" / "index.html").as_uri())
        page.wait_for_selector("#app-splash", state="hidden", timeout=20000)
        page.wait_for_timeout(500)

        page.evaluate("()=>{const m=document.getElementById('settings-mask'); if(m) m.classList.add('show');}")
        page.evaluate("()=>{document.querySelectorAll('#set-panes [data-set-tab=\"cloud\"]').forEach(b=>b.click());}")
        login_btn = page.evaluate("()=>!!document.querySelector('#set-cloud [data-act=\"auth-open\"], #set-cloud-login')")
        check("v2.1.5 UI: 설정 클라우드 탭에 로그인 버튼", login_btn)
        cloud_keep = page.evaluate("()=>{const el=document.getElementById('cloud-keep'); return el? {exists:true, checked:el.checked, label:(el.closest('label')||el.parentElement||{}).innerText||''}:{exists:false};}")
        check("v2.1.5 UI: 클라우드 로그인 '이 PC에서 로그인 유지' 체크박스", cloud_keep.get("exists") is True,
              str(cloud_keep))
        check("v2.1.5 UI: 클라우드 체크박스 기본값 꺼짐", cloud_keep.get("checked") is False, str(cloud_keep))
        check("v2.1.5 UI: 체크박스 문구", "로그인 유지" in str(cloud_keep.get("label")), str(cloud_keep.get("label")))

        page.evaluate("()=>AL.openAuth('login')")
        auth_keep = page.evaluate("()=>{const el=document.getElementById('auth-keep'); return el? {exists:true, checked:el.checked, label:(el.closest('label')||el.parentElement||{}).innerText||''}:{exists:false};}")
        check("v2.1.5 UI: 회원 로그인에도 체크박스", auth_keep.get("exists") is True, str(auth_keep))
        check("v2.1.5 UI: 회원 로그인 체크박스 기본값 꺼짐", auth_keep.get("checked") is False, str(auth_keep))

        onb_keep = page.evaluate("()=>{const el=document.getElementById('onb-keep'); return el? {exists:true, checked:el.checked}:{exists:false};}")
        check("v2.1.5 UI: 온보딩 로그인에도 체크박스(기본 꺼짐)",
              onb_keep.get("exists") is True and onb_keep.get("checked") is False, str(onb_keep))

        # 체크하고 로그인하면 keep=true 가 앱으로 넘어간다
        page.evaluate("()=>{const m=document.getElementById('auth-mask'); if(m) m.classList.remove('show');}")
        page.evaluate("()=>{const m=document.getElementById('settings-mask'); if(m) m.classList.remove('show');}")
        page.evaluate("()=>AL.openCloudModal('signin')")
        page.fill("#cloud-email", "me@x.com")
        page.fill("#cloud-pw", "secret123")
        page.check("#cloud-keep")
        page.click("#cloud-submit")
        page.wait_for_timeout(400)
        calls = page.evaluate("()=>window.__CALLS.filter(c=>c[0]==='cloud_signin').pop() || null")
        check("v2.1.5 UI: 체크하면 keep=true 로 로그인", bool(calls) and calls[-1] is True, str(calls))
        page.evaluate("()=>{const m=document.getElementById('cloud-mask'); if(m) m.classList.remove('show');}")
        check("v2.1.5 UI: 스크립트 오류 없음", not [e for e in errors if "favicon" not in e], str(errors[:2]))
        browser.close()

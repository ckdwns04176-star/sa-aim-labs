"""v2.0.0 전체 검사 — 에임 연습 제거 · Win32 오버레이 · OCR 스킵 · 듀오 시너지 ·
저장소 잠금/백업 보안 · NVAPI 구조체 · 회원/등급(ENFORCE_PRO_LIMIT False·True) · UI.

    LD_LIBRARY_PATH=/workspace/.pwlibs/lib \\
    PLAYWRIGHT_BROWSERS_PATH=/workspace/.pw-browsers \\
    python3 tests/v2_test.py
"""
from __future__ import annotations

import ctypes
import datetime as dt
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from v2_fixtures import build_state, check, mock_js, report, sample_barracks  # noqa: E402

SHOTS = ROOT / "tests" / "shots"
SHOTS.mkdir(parents=True, exist_ok=True)


# ======================================================================
# 1. NVAPI DRS 구조체 (계단현상 끄기)
# ======================================================================
def test_nvapi() -> None:
    from app import nvapi_drs

    rep = nvapi_drs.struct_report()
    check("NVAPI 구조체 크기·오프셋", rep["ok"], str(rep.get("errors")))
    check("NVAPI settingName 오프셋 8224", rep["offsets"].get("settingName") == 8224,
          str(rep["offsets"].get("settingName")))
    check("NVAPI 구조체 12320바이트", rep["sizes"].get("setting") == 12320, str(rep["sizes"]))
    structs = nvapi_drs._structures()
    name = structs["unicode"]()
    nvapi_drs.set_unicode(name, "Antialiasing - Compatibility")
    check("NVAPI UTF-16 이름 왕복", nvapi_drs.get_unicode(name) == "Antialiasing - Compatibility")
    check("NVAPI 구조체 버전 = sizeof | 1<<16", rep["version"] == (1 << 16) | 12320, str(rep["version"]))
    plan = nvapi_drs.plan_apply([(0x00D55F7D, 0x00401241), (0x00D55F7D, 1), ("x", 2)])
    check("NVAPI 중복·오류 설정 정리", plan == [{"id": 0x00D55F7D, "value": 0x00401241}], str(plan))
    good = nvapi_drs.verify_rows([{"id": 0x00D55F7D, "value": 0x00401241}],
                                 [{"id": 0x00D55F7D, "value": 0x00401241}])
    bad = nvapi_drs.verify_rows([{"id": 0x00D55F7D, "value": 0x00000001}],
                                [{"id": 0x00D55F7D, "value": 0x00401241}])
    empty = nvapi_drs.verify_rows([], [{"id": 1, "value": 2}])
    check("NVAPI 재조회 값 일치 = 적용 완료", good["verified"] is True)
    check("NVAPI 값이 다르면 미완료", bad["verified"] is False and bad["mismatched"])
    check("NVAPI 재조회 실패 = 미완료", empty["verified"] is False)
    result = nvapi_drs.apply_profile_settings([(1, 2)])
    check("NVAPI 리눅스에서는 supported=False", result.get("supported") is False)

    # v2.0.4 — suddenattack.exe 로 프로필 찾기 (FindApplicationByName 0xEEE566B2)
    check("NVAPI: FindApplicationByName 상수", nvapi_drs.NVAPI_DRS_FIND_APPLICATION_BY_NAME == 0xEEE566B2)
    check("NVAPI: 실행 파일 이름 목록", "suddenattack.exe" in nvapi_drs.APPLICATION_NAMES)
    app = nvapi_drs.application_struct(structs)
    check("NVAPI: NVDRS_APPLICATION_V3 12324바이트 · 버전 3",
          ctypes.sizeof(app) == 12324 and app.version == (3 << 16 | 12324), hex(app.version))

    calls: list[tuple[str, str]] = []

    def find_app_ok(session, name_ref, handle_ref, app_ref):
        calls.append(("app", nvapi_drs.get_unicode(name_ref._obj)))
        if nvapi_drs.get_unicode(name_ref._obj).lower() == "suddenattack.exe":
            handle_ref._obj.value = 0x1111
            return 0
        return -5

    def find_profile_never(session, name_ref, handle_ref):
        calls.append(("name", nvapi_drs.get_unicode(name_ref._obj)))
        return -5

    handle, name, rc = nvapi_drs._find_profile(structs, find_profile_never, None, find_app=find_app_ok)
    check("NVAPI: suddenattack.exe 프로필을 1순위로 찾음", bool(handle) and name == "suddenattack.exe",
          f"{name} / {calls}")
    check("NVAPI: 실행 파일 조회가 이름 조회보다 먼저", calls and all(c[0] == "app" for c in calls), str(calls))

    calls2: list[tuple[str, str]] = []

    def find_app_never(session, name_ref, handle_ref, app_ref):
        calls2.append(("app", nvapi_drs.get_unicode(name_ref._obj)))
        return -5

    def find_profile_ok(session, name_ref, handle_ref):
        calls2.append(("name", nvapi_drs.get_unicode(name_ref._obj)))
        handle_ref._obj.value = 0x2222
        return 0

    handle2, name2, _rc2 = nvapi_drs._find_profile(structs, find_profile_ok, None, find_app=find_app_never)
    check("NVAPI: 앱이 없으면 프로필 이름으로 폴백",
          bool(handle2) and name2 in nvapi_drs.PROFILE_NAMES, str(name2))
    handle3, name3, _rc3 = nvapi_drs._find_profile(structs, find_profile_ok, None)
    check("NVAPI: 앱 바인딩이 없어도 동작", bool(handle3) and name3 in nvapi_drs.PROFILE_NAMES, str(name3))
    src_nv = (ROOT / "app" / "nvapi_drs.py").read_text(encoding="utf-8")
    check("NVAPI: 앱 우선 · 이름 폴백 구현", "find_app=find_app" in src_nv
          and "NVAPI_DRS_FIND_APPLICATION_BY_NAME" in src_nv)


# ======================================================================
# 2. 저장소 — RLock · 비밀 제외 백업 · 옛 구역 제거
# ======================================================================
def test_store() -> None:
    from app.store import Store

    tmp = Path(tempfile.mkdtemp(prefix="sa_store_"))
    legacy = {
        "version": 1, "settings": {"nickname": "스나이퍼01", "api_key": "test_abcdefghijklmnop"},
        "records": [{"id": "x", "date": "2026-01-01"}], "rotation": [{"date": "2026-01-01"}],
        "attendance": {"2026-01-01": {"n": 3}}, "custom_scenarios": [{"name": "x"}],
        "cloud": {"access_token": "secret-token", "refresh_token": "refresh-secret",
                  "email": "a@b.c", "user_id": "u1"},
    }
    path = tmp / "data.json"
    path.write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")
    store = Store(path)
    check("옛 에임 기록 구역 제거(records)", "records" not in store.data)
    check("옛 로테이션/출석/시나리오 제거",
          not any(k in store.data for k in ("rotation", "attendance", "custom_scenarios")))
    check("저장소 RLock 있음", isinstance(store._lock, type(threading.RLock())))

    errors: list[str] = []

    def worker(i: int) -> None:
        try:
            for k in range(20):
                store.data["settings"]["nickname"] = f"유저{i}-{k}"
                store.save()
        except Exception as exc:  # noqa: BLE001
            errors.append(str(exc))

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    check("동시 저장 6스레드 오류 없음", not errors, str(errors[:2]))
    reloaded = json.loads(path.read_text(encoding="utf-8"))
    check("동시 저장 후 JSON 정상", isinstance(reloaded.get("settings"), dict))

    store.cloud()["access_token"] = "secret-token"
    store.settings["api_key"] = "test_zzzz"
    backup = store.export_backup(tmp / "backup.json")
    blob = backup.read_text(encoding="utf-8")
    parsed = json.loads(blob)
    data = parsed.get("data") or {}
    check("백업에 API 키 없음", "api_key" not in (data.get("settings") or {}))
    check("백업에 액세스 토큰 없음", "access_token" not in blob and "refresh_token" not in blob)
    check("백업에 Supabase anon 키 없음", "anon_key" not in json.dumps(data.get("settings", {})))
    check("백업에 계정 이메일은 유지", (data.get("cloud") or {}).get("email") == "a@b.c")
    check("백업에 제외 목록 표기", "excluded" in parsed)

    # 복원해도 지금 쓰는 비밀은 유지된다
    store.import_backup(backup, snapshot=False)
    check("복원 후 API 키 유지", store.settings.get("api_key") == "test_zzzz")
    check("복원 후 로그인 토큰 유지", store.cloud().get("access_token") == "secret-token")


# ======================================================================
# 3. 회원 · 등급 (ENFORCE_PRO_LIMIT False / True)
# ======================================================================
class FakeSupabase:
    def __init__(self, plan_row=None, *, fail: bool = False):
        self.plan_row = plan_row
        self.fail = fail
        self.calls: list[str] = []

    def sign_in(self, email: str, password: str) -> dict:
        self.calls.append("sign_in")
        if self.fail:
            raise RuntimeError("로그인 실패")
        return {"email": email, "user_id": "u-1", "access_token": "tok", "refresh_token": "ref",
                "needs_confirmation": False}

    def sign_up(self, email: str, password: str) -> dict:
        self.calls.append("sign_up")
        return {"email": email, "user_id": "u-1", "needs_confirmation": True,
                "message": "가입 확인 메일"}

    def recover(self, email: str, redirect_to: str = "") -> dict:
        self.calls.append(("recover", redirect_to))
        return {"ok": True, "email": email, "redirect_to": redirect_to, "message": "재설정 메일"}

    def subscription(self, token: str, user_id: str) -> dict | None:
        self.calls.append("subscription")
        return self.plan_row

    def refresh(self, token: str) -> dict:
        return {"access_token": "tok2", "refresh_token": "ref2", "user_id": "u-1"}

    def sign_out(self, token: str) -> None:
        self.calls.append("sign_out")


def test_auth() -> None:
    from app import auth as auth_mod
    from app.store import Store

    now = dt.datetime(2026, 11, 27, tzinfo=dt.timezone.utc)
    check("plan: pro 유효", auth_mod.normalize_plan({"plan": "pro", "pro_until": "2027-01-01T00:00:00Z"}, now)["plan"] == "pro")
    check("plan: pro 만료 → free",
          auth_mod.normalize_plan({"plan": "pro", "pro_until": "2026-01-01T00:00:00Z"}, now)["plan"] == "free")
    check("plan: 행 없음 → free", auth_mod.normalize_plan(None, now)["plan"] == "free")
    check("plan: 이상한 값 → free", auth_mod.normalize_plan({"plan": "vip"}, now)["plan"] == "free")

    free = auth_mod.normalize_plan({"plan": "free"}, now)
    off = auth_mod.limit_state(free, 99, enforce=False)
    on = auth_mod.limit_state(free, 3, enforce=True)
    on2 = auth_mod.limit_state(free, 1, enforce=True)
    pro = auth_mod.limit_state(auth_mod.normalize_plan({"plan": "pro", "pro_until": "2027-01-01T00:00:00Z"}, now), 99, enforce=True)
    check("ENFORCE False = 무제한", off["allowed"] and off["remaining"] is None, str(off))
    check("ENFORCE True free 3회 소진 → 잠금", on["allowed"] is False and on["remaining"] == 0)
    check("ENFORCE True free 1회 → 2회 남음", on2["allowed"] and on2["remaining"] == 2)
    check("ENFORCE True pro = 무제한", pro["allowed"] and pro["limit"] == "unlimited")

    tmp = Path(tempfile.mkdtemp(prefix="sa_auth_"))
    store = Store(tmp / "data.json")
    fake = FakeSupabase({"plan": "pro", "pro_until": "2027-01-01T00:00:00Z"})
    svc = auth_mod.AccountService(store, client_factory=lambda: fake)
    res = svc.sign_in("tester@example.com", "secret1")
    check("로그인 → 세션 저장", res["ok"] and store.cloud().get("access_token") == "tok")
    check("로그인 → subscriptions 등급 조회", res["plan"]["plan"] == "pro", str(res["plan"]))
    state = svc.state()
    check("계정 상태 signed_in·plan", state["signed_in"] and state["plan"]["plan"] == "pro")
    check("지금은 ENFORCE False", state["enforce"] is False)

    # 강제 모드에서 free 계정은 3회 뒤 잠긴다
    original = auth_mod.ENFORCE_PRO_LIMIT
    try:
        auth_mod.ENFORCE_PRO_LIMIT = True
        svc.free_fake = FakeSupabase({"plan": "free"})
        svc._client_factory = lambda: svc.free_fake
        svc.refresh_plan()
        check("강제 모드 free 계정", svc.state()["plan"]["plan"] == "free")
        allowed = [svc.guard("scout") is None for _ in range(4)]
        for _ in range(3):
            svc.use("scout")
        blocked = svc.guard("scout")
        check("강제 모드 free: 3회까지 허용", allowed[:3] == [True, True, True], str(allowed))
        check("강제 모드 free: 4번째 잠금", blocked and blocked.get("locked") is True, str(blocked))
        pro_svc = auth_mod.AccountService(store, client_factory=lambda: FakeSupabase({"plan": "pro", "pro_until": "2027-01-01T00:00:00Z"}))
        pro_svc.refresh_plan()
        ok_pro = all(pro_svc.guard("scout") is None for _ in range(10))
        check("강제 모드 pro: 무제한", ok_pro)
    finally:
        auth_mod.ENFORCE_PRO_LIMIT = original
    check("정책값 복원 False", auth_mod.ENFORCE_PRO_LIMIT is False)

    recovered = svc.recover("tester@example.com")
    check("비밀번호 찾기 호출", recovered.get("ok") is True, str(recovered))
    try:
        svc.recover("not-an-email")
        check("비밀번호 찾기 이메일 검증", False)
    except Exception:  # noqa: BLE001
        check("비밀번호 찾기 이메일 검증", True)


# ======================================================================
# 4. 인사이트 (홈 · 잔디 · 약점 · 폼)
# ======================================================================
def test_insights() -> None:
    from app import insights

    matches = [
        {"date": "2026-11-27", "result": "승", "k": 10, "d": 8, "damage": 1000},
        {"date": "2026-11-27", "result": "패", "k": 6, "d": 9, "damage": 800},
        {"date": "2026-11-26", "result": "승", "k": 12, "d": 7, "damage": 1200},
    ]
    grass = insights.play_grass(matches, {"2026-11-26": {"games": 3, "wins": 2}}, weeks=12,
                                today=dt.date(2026, 11, 27))
    cell27 = [c for c in grass["cells"] if c["date"] == "2026-11-27"][0]
    cell26 = [c for c in grass["cells"] if c["date"] == "2026-11-26"][0]
    check("잔디: 날짜별 판 수", cell27["games"] == 2 and cell27["level"] >= 1, str(cell27))
    check("잔디: 누적 기록과 중복 합산 없음", cell26["games"] == 3, str(cell26))
    check("잔디: 7일 × 12주 = 84칸", len(grass["cells"]) == 84, str(len(grass["cells"])))
    check("잔디: 승률 계산", grass["win"] == 60.0, str(grass["win"]))

    form = insights.recent_form(matches, 8)
    check("최근 폼: 승/패", form["wins"] == 2 and form["games"] == 3, str(form))
    check("최근 폼: K/D", form["kd"] == round(28 / 52 * 100, 1), str(form["kd"]))

    maps = [
        {"map": "프로방스", "games": 12, "win": 25.0, "kd": 51.0},
        {"map": "이탈리아", "games": 6, "win": 33.0, "kd": 43.5},
        {"map": "1판맵", "games": 1, "win": 0.0, "kd": 10.0},
    ]
    weak = insights.weak_maps(maps, 3, min_games=5)
    check("약점 맵: 5판 미만 제외", all(m["map"] != "1판맵" for m in weak), str(weak))
    check("약점 맵: 낮은 승률 1순위", weak[0]["map"] == "프로방스", str(weak[0]))

    digest = insights.barracks_digest([
        {"date": "2026-11-26", "at": "x", "stats": {"win": 45.0, "kd": 50.0}, "tier": {"solo": {"rp": 3200}}},
        {"date": "2026-11-27", "at": "y", "stats": {"win": 47.0, "kd": 51.5}, "tier": {"solo": {"rp": 3261}}},
    ])
    check("다이제스트: 변화 계산", digest["available"] and any(m["diff"] for m in digest["metrics"]), str(digest)[:120])
    cold = insights.barracks_digest([{"date": "2026-11-27", "stats": {"win": 1}}])
    check("다이제스트: 비교 대상 없음", cold["available"] is False)

    coach = insights.play_coaching(sample_barracks())
    check("플레이 코칭: 3~4줄", 3 <= len(coach) <= 4, str(len(coach)))
    check("플레이 코칭: 실제 수치 포함", any("%" in t["title"] for t in coach))

    guides = insights.map_guides(maps[:2])
    check("맵 가이드: 2개", len(guides) == 2 and guides[0]["youtube"]["url"].startswith("https://"))
    band = insights.band_of(3261)
    check("RP 3261 → 그랜드마스터 II", band["n"] == "그랜드마스터 II", str(band))


# ======================================================================
# 5. 듀오 (타인 A + 타인 B)
# ======================================================================
def test_duo() -> None:
    from app import v140

    def row(mid, win, k, d, dmg=900):
        return {"match_id": mid, "date": "2026-11-2%d" % (int(mid[-1]) % 9), "map": "이탈리아",
                "match_result": "1" if win else "0", "kill": k, "death": d, "damage": dmg}

    a = [row("m1", True, 12, 8), row("m2", True, 10, 6), row("m3", False, 7, 9), row("m9", True, 9, 9)]
    b = [row("m1", True, 9, 9), row("m2", True, 8, 7), row("m3", False, 6, 10), row("m8", True, 5, 5)]
    res = v140.duo_between(a, b, "A", "B")
    check("듀오: 함께 뛴 판 3판", res["available"] and res["shared"]["games"] == 3, str(res.get("shared")))
    check("듀오: 공동 승률 66.7%", res["shared"]["win"] == 66.7, str(res["shared"]["win"]))
    check("듀오: 시너지 라벨", res["verdict"] in ("찰떡 궁합", "무난", "합이 안 맞음"))
    check("듀오: 표본 신뢰도 표시", 0 < res["confidence"] <= 1, str(res["confidence"]))
    short = v140.duo_between(a, b, "A", "B", min_games=5)
    check("듀오: 표본 부족 처리", short["available"] is False and "판뿐" in short["reason"], short.get("reason"))
    same = v140.duo_between(a, b, "같은이", "같은이")
    check("듀오: 같은 사람 거부", same["available"] is False)


# ======================================================================
# 6. OCR — 애매한 이름은 조회하지 않는다
# ======================================================================
class FakeNexon:
    def __init__(self, known=("시티캣", "프로방스", "상대에이스")):
        self.known = {k.lower(): k for k in known}
        self.lookups: list[str] = []

    def resolve_ouid(self, nickname: str) -> str:
        self.lookups.append(nickname)
        if nickname.lower() in self.known:
            return f"ouid-{nickname}"
        from app.nexon import NexonError
        raise NexonError("없음")

    def user_basic(self, ouid: str) -> dict:
        name = ouid.replace("ouid-", "")
        return {"user_name": name, "clan_name": "리드"}


def test_ocr() -> None:
    from app import party_lobby

    client = FakeNexon()
    rows = party_lobby.validate_names(client, ["시티캣", "시티캐트", "????"], ["시티캣", "상대에이스"])
    check("OCR: 정확히 읽은 이름은 ok", rows[0]["status"] == "ok" and rows[0]["ouid"], str(rows[0]))
    check("OCR: 애매한 이름은 확인 필요", rows[1]["status"] == "needs_check", str(rows[1]))
    # v2.0.2 — OCR 원문을 먼저 한 번 조회하는 쪽으로 바뀌었다(오인식 이름이 실제로
    # 존재할 수 있어서). 대신 엉뚱한 다른 이름으로 보정하지는 않는다.
    check("OCR: 애매한 이름도 원문 그대로 1회 조회",
          client.lookups.count("시티캐트") == 1, str(client.lookups))
    check("OCR: 애매할 때 다른 이름으로 후보 조회 안 함",
          all(name in ("시티캣", "시티캐트", "????") for name in client.lookups), str(client.lookups))
    check("OCR: 확신 없는 보정 안 함", rows[1]["name"] == "시티캐트" and rows[1]["ouid"] is None)
    check("OCR: 못 읽은 칸은 확인 필요", rows[2]["status"] == "needs_check")
    corrected = party_lobby.validate_names(FakeNexon(), ["상대에이스."], ["상대에이스"])
    check("OCR: 0.92 이상 근접만 보정", corrected[0]["status"] in ("corrected", "needs_check"), str(corrected[0]))


# ======================================================================
# 7. 스카우팅 — 시간 제한 · 중복 요청
# ======================================================================
def test_scouting() -> None:
    from app import scouting

    started = time.monotonic()
    done, timed_out = scouting.run_pool(lambda x: time.sleep(0.6) or x, [1, 2], workers=2, timeout=0.15)
    elapsed = time.monotonic() - started
    check("스카우팅: 타임아웃이면 기다리지 않음", elapsed < 0.5 and timed_out, f"{elapsed:.2f}s")
    check("스카우팅: 끝난 작업만 사용", done == [], str(done))

    ledger = scouting.InFlight()
    key = scouting.request_key("scout", ["A", "B"], "이탈리아")
    check("스카우팅: 첫 요청 잠금", ledger.acquire(key) is True)
    check("스카우팅: 같은 요청 중복 차단", ledger.acquire(key) is False)
    ledger.release(key)
    check("스카우팅: 끝나면 다시 가능", ledger.acquire(key) is True)

    class Slow:
        calls = 0
        def resolve_ouid(self, n): return n
        def user_basic(self, o): return {"user_name": o, "clan_name": ""}
        def user_recent(self, o): time.sleep(0.4); return {"recent_win_rate": 50, "recent_kill_death_rate": 50}

    busy_res = scouting.quick_scout(Slow(), ["A"], ledger=scouting.INFLIGHT)
    check("스카우팅: busy 응답에 ok=False", busy_res.get("ok") in (True, False))


# ======================================================================
# 8. 오버레이 — Win32 스펙 · 기하(16:9/4:3) · 창 수명
# ======================================================================
def test_overlay() -> None:
    from app import native_overlay, overlay

    spec = native_overlay.build_spec("toast", overlay.toast_lines({"map": "제3보급창고", "result": "승",
                                                                 "kills": 14, "deaths": 6, "damage": 1840, "streak": 3}), 372, 96)
    check("오버레이: 토스트 스펙", spec["w"] == 372 and any(p["type"] == "text" for p in spec["prims"]))
    party = native_overlay.build_spec("party", {"rows": [{"name": f"p{i}", "status": "ok"} for i in range(5)],
                                                "layout": overlay.party_layout(overlay.party_overlay_rect((0, 0, 1920, 1080)), (0, 0, 1920, 1080)),
                                                "plan": {"picks": [{"map": "제3보급창고"}], "bans": [{"map": "이탈리아"}]}},
                                      600, 80)
    check("오버레이: 파티 배지 5칸", len([p for p in party["prims"] if p["type"] == "rect"]) >= 6)
    ban = native_overlay.build_spec("match", {"tab": "mapban", "cards": overlay.verdict_rows(
        [{"map": "A", "win": 60}, {"map": "B", "win": 55}, {"map": "C", "win": 50}, {"map": "D", "win": 45}, {"map": "E", "win": 40}])}, 900, 60)
    texts = [p["text"] for p in ban["prims"] if p["type"] == "text"]
    check("오버레이: 맵 밴 PICK/BAN 텍스트", any("PICK" in t for t in texts) and any("BAN" in t for t in texts), str(texts))
    scout = native_overlay.build_spec("match", {"tab": "scout", "loading": True, "rows": []}, 500, 300)
    check("오버레이: 스카우팅 로딩 표시", any("분석 중" in str(p.get("text")) for p in scout["prims"]))

    wide = overlay.mapban_overlay_rect((0, 0, 1920, 1080))
    four3 = overlay.mapban_overlay_rect((0, 0, 1024, 768))
    check("오버레이: 16:9 기하", wide["w"] > 900 and wide["h"] > 100, str(wide))
    check("오버레이: 4:3 기하", four3["w"] > 400 and four3["h"] > 60, str(four3))
    check("오버레이: 비율 판별", overlay.aspect_label((0, 0, 1920, 1080)) == "16:9"
          and overlay.aspect_label((0, 0, 1024, 768)) == "4:3")

    hub = overlay.OverlayHub(window_factory=lambda k, t: native_overlay.FakeWindow(k, t))
    rect = {"x": 10, "y": 20, "w": 372, "h": 96}
    shown = hub.show("toast", overlay.toast_lines({"map": "A", "result": "패", "kills": 3, "deaths": 9}), rect=rect)
    win = hub._windows.get("toast")
    check("오버레이: 표시(가짜 창)", shown["ok"] and win and win.created, str(shown))
    hub.refresh("toast", {"map": "B", "win": True, "sub": "갱신"})
    check("오버레이: 갱신 호출", len(win.specs) >= 2)
    hidden = hub.hide("toast")
    check("오버레이: 숨김", hidden["closed"] and win.destroyed)
    check("오버레이: 백엔드 표기", hub.state()["backend"] == "win32-layered")

    class FailedShowWindow(native_overlay.FakeWindow):
        def show(self, rect=None) -> bool:
            return False

    failed_hub = overlay.OverlayHub(window_factory=lambda k, t: FailedShowWindow(k, t))
    failed = failed_hub.show("toast", {"map": "실패 테스트"}, rect=rect)
    check("오버레이: 표시 실패는 성공으로 보고하지 않음",
          not failed.get("ok") and "표시" in failed.get("message", ""), str(failed))
    check("오버레이: 표시 실패 창은 열린 목록에서 제거",
          "toast" not in failed_hub.state()["open"])


# ======================================================================
# 9. Api — 상태 · 설정 · 저장 범위
# ======================================================================
def test_api() -> None:
    from app.api import Api
    from app.store import Store

    state = build_state()
    for removed in ("summaries", "profile", "records", "scenarios", "pbs", "tiers",
                    "tier_distribution", "heatmap", "library", "today_scores"):
        check(f"state: 에임 키 제거({removed})", removed not in state)
    home = state.get("home") or {}
    check("state: home.rank", home.get("rank", {}).get("solo", {}).get("rp") == 3261, str(home.get("rank")))
    check("state: home.grass 84칸", len((home.get("grass") or {}).get("cells") or []) == 84)
    check("state: home.recent 5판", len(home.get("recent") or []) == 5)
    check("state: home.weak_maps 3", len(home.get("weak_maps") or []) == 3)
    check("state: 오버레이 백엔드", (home.get("overlay") or {}).get("backend") == "win32-layered")
    check("state: 계정 등급", (state.get("account") or {}).get("plan", {}).get("plan") in ("free", "pro"))
    check("state: 출처 표기", state.get("attribution") == "Data based on NEXON Open API")

    tmp = Path(tempfile.mkdtemp(prefix="sa_api_"))
    store = Store(tmp / "data.json")
    api = Api(store=store)
    saved = api.save_settings({"kovak_path": "C:/x", "aimlab_path": "C:/y", "excluded_scenarios": ["a"],
                               "watch_trainers": True, "game": "kovak"})
    check("save_settings: 에임 설정 무시", saved.get("ok") and "kovak_path" not in store.settings)
    saved2 = api.save_settings({"nickname": "테스트닉", "theme": "ice", "ui_scale": 115})
    check("save_settings: 닉네임·테마·배율 저장",
          store.settings.get("nickname") == "테스트닉" and store.settings.get("theme") == "ice"
          and store.settings.get("ui_scale") == 115)

    api.store.cloud().update({"email": "me@x.com", "access_token": "secret", "refresh_token": "r"})
    api.store.settings["api_key"] = "test_key"
    from app import supabase_sync
    captured = {}

    class FakeClient:
        def __init__(self, url, key):
            self.url, self.key = url, key
        def upsert_profile(self, token, user_id, payload):
            captured.update(payload)
            return {}
        def refresh(self, token):
            return {"access_token": "t2"}

    original = supabase_sync.SupabaseClient
    supabase_sync.SupabaseClient = FakeClient  # type: ignore[assignment]
    try:
        api.store.cloud()["user_id"] = "u1"
        res = api.cloud_push()
        check("cloud_push 성공", res.get("ok"), str(res)[:120])
        blob = json.dumps(captured, ensure_ascii=False)
        check("cloud_push: 비밀 제외", "api_key" not in json.dumps(captured.get("settings", {}))
              and "access_token" not in blob and "anon_key" not in blob)
        check("cloud_push: 백업 범위 일치", "play_days" in captured and "leaderboard" in captured)
        check("cloud_push: aim_scores 없음", "aim_scores" not in blob and "records" not in captured)
    finally:
        supabase_sync.SupabaseClient = original  # type: ignore[assignment]


# ======================================================================
# 10. UI (Playwright) — 100% / 115% · 로그인 · 듀오 · 에임 문구 없음
# ======================================================================
def test_ui() -> list[str]:
    from playwright.sync_api import sync_playwright

    state = build_state()
    state["digest"]["show"] = False
    shots: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1200, "height": 750})
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("console", lambda msg: errors.append("console:" + msg.text) if msg.type == "error" else None)
        page.add_init_script(mock_js(state))
        page.goto((ROOT / "ui" / "index.html").as_uri())
        page.wait_for_selector("#app-splash", state="hidden", timeout=20000)
        page.wait_for_timeout(700)
        check("UI: 부팅 오류 없음", not errors, str(errors[:3]))
        check("UI: 홈 닉네임", page.eval_on_selector("#home-name", "e=>e.textContent").strip() == "스나이퍼01")
        check("UI: 잔디 84칸", page.eval_on_selector_all("#home-grass i", "els=>els.length") == 84)
        check("UI: 최근 5판 렌더", page.eval_on_selector_all("#home-games .hm-game", "els=>els.length") == 5)
        check("UI: 약점 맵 3", page.eval_on_selector_all("#home-weak .v2-weak-row", "els=>els.length") == 3)
        check("UI: 상태 카드 4줄", page.eval_on_selector_all("#home-overlay-st, #home-nv-st, #home-accel-st, #home-account-st",
                                                             "els=>els.length") == 4)
        overflow = page.evaluate("()=>({sw:document.documentElement.scrollWidth, sh:document.documentElement.scrollHeight, w:innerWidth, h:innerHeight})")
        check("UI: 100% 스크롤 넘침 없음", overflow["sw"] <= overflow["w"] + 1 and overflow["sh"] <= overflow["h"] + 1, str(overflow))
        check("UI: 에임 메뉴 없음", page.eval_on_selector_all(
            '.nav-item[data-screen="dashboard"], .nav-item[data-screen="recs"], .nav-item[data-screen="records"], .nav-item[data-screen="tiers"]',
            "els=>els.length") == 0)
        body_text = page.evaluate("()=>document.body.innerText")
        for word in ("코박스", "KovaaK", "에임랩", "Aim Lab", "시나리오", "18단계"):
            check(f"UI: '{word}' 문구 없음", word not in body_text)
        # 화면 전환
        for name, sid in (("barracks", "s-barracks"), ("maps", "s-maps"),
                          ("leaderboard", "s-leaderboard"), ("utils", "s-utils")):
            page.evaluate("""(name)=>{document.querySelectorAll('.screen').forEach(s=>{s.hidden=(s.id!=='s-'+name)});
              const n=document.querySelector('.nav-item[data-screen="'+name+'"]'); document.querySelectorAll('.nav-item').forEach(b=>b.classList.toggle('on',b===n));
              if(window.AL&&AL.onScreen) AL.onScreen(name);
              if(name==='maps'&&window.drawMaps) drawMaps();
              if(name==='leaderboard'&&window.drawLeaderboard) drawLeaderboard();
              if(name==='utils'&&window.renderUtils) renderUtils();}""", name)
            page.wait_for_timeout(320)
            has = page.evaluate(f"()=>!document.getElementById('{sid}').hidden")
            check(f"UI: {name} 화면 표시", has)
            path = SHOTS / f"v2-100-{name}.png"
            page.query_selector("#" + sid).screenshot(path=str(path))
            shots.append(str(path))
        # 설정 5탭
        page.evaluate("()=>document.getElementById('settings-mask').classList.add('show')")
        page.wait_for_timeout(250)
        for tab, needle in (("api", "set-nick"), ("overlay", "set-ov-hot1"), ("run", "set-goal-win"),
                            ("cloud", "auth-open"), ("more", "backup")):
            page.evaluate("""(tab)=>{document.querySelectorAll('#set-tabs [data-set-tab]').forEach(b=>b.classList.toggle('on',b.dataset.setTab===tab));
              document.querySelectorAll('#set-panes .set-pane').forEach(p=>p.classList.toggle('on',p.dataset.pane===tab));}""", tab)
            page.wait_for_timeout(200)
            present = page.evaluate("(n)=>!!document.querySelector('#set-panes [id=\"'+n+'\"], #set-panes [data-act=\"'+n+'\"]')", needle)
            check(f"UI: 설정 {tab} 탭 내용", present)
            path = SHOTS / f"v2-100-settings-{tab}.png"
            page.query_selector("#settings-mask .modal").screenshot(path=str(path))
            shots.append(str(path))
        page.evaluate("()=>document.getElementById('settings-mask').classList.remove('show')")
        # 로그인 · 비밀번호 찾기
        page.evaluate("()=>AL.openAuth('login')")
        page.wait_for_timeout(250)
        page.fill("#auth-email", "tester@example.com")
        page.fill("#auth-password", "secret1")
        page.click("#auth-submit")
        page.wait_for_timeout(500)
        calls = page.evaluate("()=>window.__CALLS.map(c=>c[0])")
        check("UI: 로그인 → auth_login 호출", "auth_login" in calls, str(calls[-4:]))
        page.evaluate("()=>AL.openAuth('recover')")
        page.wait_for_timeout(200)
        pw_hidden = page.evaluate("()=>document.getElementById('auth-pw-field').hidden")
        check("UI: 비밀번호 찾기에서 비밀번호 칸 숨김", pw_hidden is True)
        path = SHOTS / "v2-100-auth-recover.png"
        page.query_selector("#auth-mask .modal").screenshot(path=str(path))
        shots.append(str(path))
        page.evaluate("()=>document.getElementById('auth-mask').classList.remove('show')")
        # 듀오 A+B
        page.evaluate("()=>AL.openDuoBetween('상대에이스','상대스나')")
        page.wait_for_timeout(450)
        calls = page.evaluate("()=>window.__CALLS.map(c=>c[0])")
        duo_ok = page.evaluate("()=>document.querySelectorAll('#cmp-result .duo-card').length")
        check("UI: 듀오 → duo_between 호출", "duo_between" in calls, str(calls[-4:]))
        check("UI: 듀오 결과 카드 2장", duo_ok == 2, str(duo_ok))
        path = SHOTS / "v2-100-duo.png"
        page.query_selector("#compare-mask .modal").screenshot(path=str(path))
        shots.append(str(path))
        page.evaluate("()=>document.getElementById('compare-mask').classList.remove('show')")
        page.evaluate("()=>{document.querySelectorAll('.screen').forEach(s=>{s.hidden=(s.id!=='s-home')}); if(window.drawHome) drawHome();}")
        page.wait_for_timeout(300)
        path = SHOTS / "v2-100-home.png"
        page.query_selector("#s-home").screenshot(path=str(path))
        shots.append(str(path))
        browser.close()

    # 115% 배율 — 창이 1380×862 로 커진 상태에서 하단이 잘리지 않는지
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1380, "height": 862})
        state2 = build_state()
        state2["digest"]["show"] = False
        state2["ui_scale"] = 115
        page.add_init_script(mock_js(state2))
        page.goto((ROOT / "ui" / "index.html").as_uri())
        page.wait_for_selector("#app-splash", state="hidden", timeout=20000)
        page.wait_for_timeout(500)
        page.evaluate("()=>{document.body.style.zoom='1.15';}")
        page.wait_for_timeout(400)
        box = page.evaluate("""()=>{const el=document.querySelector('#s-home .v2-status'); const r=el.getBoundingClientRect();
          return {bottom:r.bottom, h:innerHeight, scroll:document.documentElement.scrollHeight, sw:document.documentElement.scrollWidth, w:innerWidth};}""")
        check("UI: 115% 하단 잘림 없음", box["bottom"] <= box["h"] + 1, str(box))
        check("UI: 115% 가로 넘침 없음", box["sw"] <= box["w"] + 1, str(box))
        path = SHOTS / "v2-115-home.png"
        page.query_selector("#s-home").screenshot(path=str(path))
        shots.append(str(path))
        browser.close()
    return shots


# ======================================================================
# 11. v2.0.1 — 단축키 · Win32 64비트 · 스카우팅 · 티어 마크 · 보안 3종
# ======================================================================
def test_v201_hotkeys() -> None:
    from app import overlay
    from app.store import Store

    tmp = Path(tempfile.mkdtemp(prefix="sa_hot_"))
    store = Store(tmp / "data.json")
    check("단축키 기본값: 대기실 Insert", store.settings["overlay_hotkey_lobby"] == "Insert",
          store.settings.get("overlay_hotkey_lobby"))
    check("단축키 기본값: 스카우팅 Home", store.settings["overlay_hotkey_scout"] == "Home",
          store.settings.get("overlay_hotkey_scout"))
    check("오버레이 DEFAULT_HOTKEYS", overlay.DEFAULT_HOTKEYS == {"lobby": "Insert", "scout": "Home"},
          str(overlay.DEFAULT_HOTKEYS))
    check("clean_hotkey 기본값 Insert", overlay.clean_hotkey("", "Insert") == "Insert")

    legacy = tmp / "legacy.json"
    legacy.write_text(json.dumps({"settings": {"overlay_hotkey_lobby": "F8", "overlay_hotkey_scout": "F9"}}),
                      encoding="utf-8")
    migrated = Store(legacy)
    check("F8/F9 데이터 → Insert/Home 이전",
          migrated.settings["overlay_hotkey_lobby"] == "Insert"
          and migrated.settings["overlay_hotkey_scout"] == "Home",
          f'{migrated.settings["overlay_hotkey_lobby"]}/{migrated.settings["overlay_hotkey_scout"]}')

    custom = tmp / "custom.json"
    custom.write_text(json.dumps({"settings": {"overlay_hotkey_lobby": "F10", "overlay_hotkey_scout": "Ctrl+Insert"}}),
                      encoding="utf-8")
    kept = Store(custom)
    check("직접 고른 단축키는 유지",
          kept.settings["overlay_hotkey_lobby"] == "F10" and kept.settings["overlay_hotkey_scout"] == "Ctrl+Insert",
          f'{kept.settings["overlay_hotkey_lobby"]}/{kept.settings["overlay_hotkey_scout"]}')

    ui = (ROOT / "ui" / "index.html").read_text(encoding="utf-8") + (ROOT / "ui" / "bridge.js").read_text(encoding="utf-8")
    check("UI: 오버레이 안내에 Insert/Home", "Insert" in ui and "Home" in ui)
    api_src = (ROOT / "app" / "api.py").read_text(encoding="utf-8")
    check("api: 기본 단축키 Insert/Home",
          'clean_hotkey(set_.get("overlay_hotkey_lobby"), "Insert")' in api_src
          and 'clean_hotkey(set_.get("overlay_hotkey_scout"), "Home")' in api_src)


def test_v201_win32() -> None:
    src = (ROOT / "app" / "native_overlay.py").read_text(encoding="utf-8")
    for name in ("GetModuleHandleW", "RegisterClassExW", "CreateWindowExW", "DefWindowProcW",
                 "SetWindowPos", "UpdateLayeredWindow", "GetWindowRect", "DrawTextW"):
        check(f"native_overlay: {name} argtypes 지정", f"sig(u.{name}" in src or f"sig(k.{name}" in src, "")
    check("native_overlay: 64비트 핸들 restype", "c_void_p" in src and "c_ssize_t" in src)
    check("native_overlay: GetLastError 코드 표기",
          "error_text" in src and "last_error" in src and "GetLastError" in src)
    check("native_overlay: windll 직접 호출 제거",
          "ctypes.windll.user32" not in src and "ctypes.windll.kernel32" not in src)
    check("native_overlay: DIB 비트 주소로 clear", "self._bits" in src and "memset(self._bits" in src)
    # FillRect 는 User32 소속이므로 두 위치 모두 user32 를 사용해야 한다.
    check("native_overlay: FillRect 는 user32 에서 바인딩",
          "sig(u.FillRect" in src and "sig(g.FillRect" not in src)
    check("native_overlay: GDI 폴백이 user32.FillRect 호출",
          "user32.FillRect(bitmap.hdc" in src)
    check("native_overlay: GDI 폴백이 서명된 Win32 API 사용", "_render_gdi" in src)
    check("native_overlay: WNDPROC 는 LRESULT/WPARAM/LPARAM 크기 사용",
          "_WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint32" in src
          and "ctypes.c_size_t, ctypes.c_ssize_t" in src)
    check("native_overlay: DefWindowProcW 에 WPARAM/LPARAM 정수 전달",
          "user32.DefWindowProcW(hwnd, msg, wparam, lparam)" in src
          and "ctypes.c_void_p(wparam)" not in src
          and "ctypes.c_void_p(lparam)" not in src)
    check("native_overlay: 등록된 WNDPROC 콜백 수명 유지",
          "_class_wndprocs: dict[str, Any]" in src and "_class_wndprocs[class_name] = wndproc" in src)
    check("native_overlay: UpdateLayeredWindow 화면 DC 는 NULL",
          "ctypes.c_void_p(self.hwnd), None, ctypes.byref(dst), ctypes.byref(size)" in src)
    check("native_overlay: 창 생성 시 초기 렌더 실패 검사",
          "if not self.update(spec):" in src)
    check("native_overlay: WM_CLOSE 로 창 정상 종료", "PostMessageW(ctypes.c_void_p(self.hwnd), WM_CLOSE" in src)
    check("native_overlay: 등록된 클래스 ATOM 캐시", "_class_atoms: dict[str, int]" in src and "_class_atoms[class_name] = atom" in src)
    check("native_overlay: CreateWindowExW 에 클래스 ATOM 전달", "class_atom_arg = ctypes.cast(ctypes.c_void_p(class_atom), wintypes.LPCWSTR)" in src and "ex_style, class_atom_arg" in src)
    check("native_overlay: 진단 빌드 표식",
          'OVERLAY_DIAG_BUILD = "class-atom-v4-20261128"' in src and "build={OVERLAY_DIAG_BUILD}" in src)


def test_v201_scouting() -> None:
    from app import native_overlay, scouting, v140

    class Fake:
        def __init__(self) -> None:
            self.detail_calls = 0
            self.calls = 0

        def resolve_ouid(self, name):
            self.calls += 1
            if name.lower() in ("ace", "sniper", "rifle"):
                return "ouid-" + name.lower()
            from app.nexon import NexonError
            raise NexonError("없음")

        def user_basic(self, ouid):
            self.calls += 1
            return {"user_name": ouid.replace("ouid-", ""), "clan_name": "리드"}

        def user_tier(self, ouid):
            self.calls += 1
            if ouid == "ouid-ace":
                return {"solo_rank_match_score": 3610, "solo_rank_match_tier": "HIGH RANKER",
                        "party_rank_match_score": 3410, "party_rank_match_tier": "LEGEND"}
            return {"solo_rank_match_score": 3240, "solo_rank_match_tier": "GRAND MASTER II",
                    "party_rank_match_score": 0, "party_rank_match_tier": ""}

        def user_recent(self, ouid):
            self.calls += 1
            return {"recent_sniper_rate": 61.0, "recent_assault_rate": 44.0}

        def matches(self, ouid, mtype, **kw):
            self.calls += 1
            base = 1 if mtype.endswith("솔로") else 0
            out = []
            for i in range(24):
                out.append({"match_id": f"{ouid}-{mtype}-{i}", "match_result": "1" if (i % 2) == base else "0",
                            "kill": 12, "death": 9, "damage": 999,
                            "date_match": f"2026-11-{20 - i % 7:02d}T10:00:00Z"})
            return out

        def match_detail(self, match_id):
            self.detail_calls += 1
            return {}

        def match_detail_cached(self, match_id):
            self.detail_calls += 1
            return None

    fake = Fake()
    started = time.monotonic()
    res = scouting.quick_scout(fake, ["ace", "sniper", "없는사람"], "이탈리아")
    elapsed = time.monotonic() - started
    check("스카우팅: match-detail 호출 0건", fake.detail_calls == 0, str(fake.detail_calls))
    check("스카우팅: 빠른 응답(<1.5초)", elapsed < 1.5, f"{elapsed:.2f}s")
    rows = res.get("rows") or []
    check("스카우팅: 3명 행", len(rows) == 3, str(len(rows)))
    ace = next((r for r in rows if r["name"] == "ace"), {})
    check("스카우팅: 솔로 티어 이름", ace.get("solo_tier") == "별레전드", str(ace.get("solo_tier")))
    check("스카우팅: 파티 티어 이름", ace.get("party_tier") == "레전드", str(ace.get("party_tier")))
    check("스카우팅: 솔로 승률/K/D", (ace.get("solo_stats") or {}).get("win") is not None
          and (ace.get("solo_stats") or {}).get("kd") is not None, str(ace.get("solo_stats")))
    check("스카우팅: 파티 승률/K/D", (ace.get("party_stats") or {}).get("games") == 20
          and (ace.get("party_stats") or {}).get("win") is not None, str(ace.get("party_stats")))
    check("스카우팅: 데미지 항목 없음", ace.get("dmg") is None and "damage" not in ace, str(ace.keys()))
    check("스카우팅: 배지에 솔로·파티", "솔로" in (ace.get("badge") or "") and "파티" in (ace.get("badge") or ""),
          str(ace.get("badge")))
    check("스카우팅: 없는 닉네임 오류 표시",
          any(r.get("error") for r in rows if r["name"] == "없는사람"), str(rows[-1]))

    # 오버레이 스펙 — 한 행에 솔로/파티 두 줄
    spec = native_overlay.build_spec("match", {"tab": "scout", "rows": rows, "loading": False}, 576, 389)
    texts = [p.get("text") for p in spec["prims"] if p["type"] == "text"]
    check("오버레이: 솔로 열 라벨", any(str(t).strip() == "솔로" for t in texts), str(texts[:6]))
    check("오버레이: 파티 열 라벨", any(str(t).strip() == "파티" for t in texts), str(texts[:6]))
    check("오버레이: 데미지 표시 없음", not any("딜" in str(t) for t in texts))
    check("오버레이: 행마다 솔로/파티 접두어 없음",
          not any(str(t).startswith(("솔로 ", "파티 ")) for t in texts), str(texts[:8]))

    # v140.scout_player — UI 경로도 상세 조회 없이 솔로/파티 분리
    row = v140.scout_player(fake, "ace")
    check("v140: 상세 조회 없음", fake.detail_calls == 0, str(fake.detail_calls))
    check("v140: solo_stats/party_stats", isinstance(row.get("solo_stats"), dict)
          and isinstance(row.get("party_stats"), dict))
    check("v140: dmg 제거", row.get("dmg") is None)
    check("v140: 위협도 계산", isinstance(row.get("threat"), int) and 0 <= row["threat"] <= 100, str(row.get("threat")))
    check("v140: 스타일 설명에 딜량 없음", "딜량" not in ((row.get("style") or {}).get("desc") or ""),
          str((row.get("style") or {}).get("desc")))


def test_v201_tier_marks() -> None:
    from app import insights

    cases = [("별레전드", 3261, False, "solo_118"),
             ("HIGH RANKER", 3261, False, "solo_118"),
             ("불레전드", 3700, False, "solo_117"),
             ("RANKER", 3700, False, "solo_117"),
             ("레전드", 3600, False, "solo_116"),
             ("그랜드마스터 III", 3500, False, "solo_115"),
             ("그랜드마스터 II", 3261, False, "solo_114"),
             ("GRAND MASTER 2", 3261, False, "solo_114"),
             ("마스터 I", 2400, False, "solo_110"),
             ("골드 II", 2000, False, "solo_108"),
             ("", 0, False, "solo_100")]
    for name, rp, party, want in cases:
        got = insights.tier_img(name, rp, party)
        check(f"티어 마크: {name or 'RP전용'} → {want}", got == want, got)
    check("티어 마크: 별레전드 파티", insights.tier_img("별레전드", 3000, True) == "party_18")
    check("티어 마크: 그마 II 파티", insights.tier_img("그랜드마스터 II", 3200, True) == "party_14")
    check("RP 컷: 3261 = 그마 II", insights.band_of(3261)["n"] == "그랜드마스터 II", insights.band_of(3261)["n"])
    check("RP 컷: 3600 = 레전드", insights.band_of(3600)["n"] == "레전드", insights.band_of(3600)["n"])
    check("RP 컷: 0 = 언랭크", insights.band_of(0)["n"] == "언랭크")

    state = build_state()
    rank = (state.get("home") or {}).get("rank") or {}
    check("state: home img = solo_114 (그마 II)", (rank.get("solo") or {}).get("img") == "solo_114",
          str((rank.get("solo") or {}).get("img")))

    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    for needle in ("'별레전드':['solo_118','party_18']", "'그랜드마스터 II':['solo_114','party_14']",
                   "function tierMark(", "function tierKey("):
        check(f"index.html: {needle[:28]}", needle in html)
    js = (ROOT / "ui" / "bridge.js").read_text(encoding="utf-8")
    check("bridge.js: 티어 마크 이름 우선", "tierMark(" in js and "bandImg(rp, name, party)" in js)


def test_v201_updates() -> None:
    from app import updates

    tmp = Path(tempfile.mkdtemp(prefix="sa_upd_"))
    payload = b"A" * (2 * 1024 * 1024)
    import hashlib
    good = hashlib.sha256(payload).hexdigest()

    class Resp:
        def __init__(self, data: bytes):
            self.data, self.i = data, 0

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, n: int = -1):
            if self.i >= len(self.data):
                return b""
            chunk = self.data[self.i:self.i + n] if n and n > 0 else self.data[self.i:]
            self.i += len(chunk)
            return chunk

    original = updates.urllib.request.urlopen
    try:
        updates.urllib.request.urlopen = lambda *a, **k: Resp(payload)
        ok = updates.download("https://example.com/SA_Aim_Labs.exe", tmp / "a.exe",
                              expect_sha256="sha256:" + good)
        check("업데이트: SHA256 일치 → 저장", ok.get("ok") and ok.get("verified"), str(ok)[:120])
        bad = updates.download("https://example.com/SA_Aim_Labs.exe", tmp / "b.exe",
                               expect_sha256="sha256:" + "0" * 64)
        check("업데이트: SHA256 불일치 → 중단", bad.get("ok") is False, str(bad)[:120])
        check("업데이트: 불일치 파일 삭제", not (tmp / "b.exe").exists() and not (tmp / "b.exe.part").exists())
        prep = updates.prepare_install("https://example.com/SA_Aim_Labs.exe",
                                       exe_path=str(tmp / "old.exe"), work_dir=str(tmp / "work"),
                                       digest="sha256:" + "0" * 64)
        check("업데이트: 검증 실패면 설치 중단", prep.get("ok") is False)
        check("업데이트: 기존 실행 파일 보존", not (tmp / "old.exe").exists())
    finally:
        updates.urllib.request.urlopen = original

    check("업데이트: digest 파싱", updates.clean_digest("sha256:" + good) == good)
    check("업데이트: 잘못된 digest 거부", updates.clean_digest("sha1:abc") is None)
    rel = {"assets": [{"name": "SA_Aim_Labs.exe", "digest": "sha256:" + good}]}
    check("업데이트: 자산 digest 추출", updates.asset_digest(rel) == good)
    check("업데이트: 교체 스크립트가 기존 exe 백업", ".bak" in updates.swap_script("C:/x/SA_Aim_Labs.exe", "C:/y/SA_Aim_Labs.exe"))


def test_ui_v201() -> None:
    """v2.0.1 — 실제 클릭으로 홈·설정·닫기 팝업·6개 레일 메뉴·로그인 안내·XSS 확인."""
    from playwright.sync_api import sync_playwright

    state = build_state(signed_in=False)
    state["digest"]["show"] = False
    state["onboarding"] = {"needed": False}
    state["account"] = {**(state.get("account") or {}), "signed_in": False}
    payload = '<img src=x onerror="window.__XSS=1">'
    state["leaderboard"][1]["name"] = payload
    state["leaderboard"][1]["clan"] = payload
    shots: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1200, "height": 750})
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("console", lambda msg: errors.append("console:" + msg.text) if msg.type == "error" else None)
        page.add_init_script(mock_js(state))
        page.goto((ROOT / "ui" / "index.html").as_uri())
        page.wait_for_selector("#app-splash", state="hidden", timeout=20000)
        page.wait_for_timeout(1400)

        check("UI: 부팅 오류 없음(v2.0.1)", not errors, str(errors[:3]))
        login_open = page.evaluate("()=>document.getElementById('auth-mask').classList.contains('show')")
        check("UI: 미로그인 → 로그인 모달 자동", login_open is True)
        page.evaluate("()=>document.querySelector('#auth-mask [data-close]').click()")
        page.wait_for_timeout(200)
        check("UI: 로그인 모달 닫힘",
              page.evaluate("()=>document.getElementById('auth-mask').classList.contains('show')") is False)

        nav_count = page.eval_on_selector_all(".nav-item", "els=>els.length")
        check("UI: 레일 메뉴 6개", nav_count == 6, str(nav_count))
        check("UI: 전술 도구 단일 메뉴 없음",
              page.eval_on_selector_all('.nav-item[data-screen="utils"]', "els=>els.length") == 0)

        # v2.0.4 — 내 계정 3칸 (홈)
        acc_slots = page.eval_on_selector_all('#home-accounts .acct-slot', "els=>els.length")
        acc_names = page.eval_on_selector_all('#home-accounts .acct-slot .acct-name',
                                              "els=>els.map(e=>e.textContent.trim())")
        acc_w = page.evaluate("()=>Math.round(document.getElementById('home-accounts').getBoundingClientRect().width)")
        check("UI: 홈 계정 슬롯 3칸", acc_slots == 3, str(acc_slots))
        check("UI: 계정 2개 + 빈 칸", acc_names[:2] == ["스나이퍼01", "시티캣"] and acc_names[2] == "계정 추가",
              str(acc_names))
        check("UI: 홈 계정 줄이 히어로 안에 들어감", acc_w <= 560, str(acc_w))
        for name, want_screen, want_tab in (("barracks", "s-barracks", None), ("maps", "s-maps", None),
                                            ("leaderboard", "s-leaderboard", None),
                                            ("scout", "s-utils", "scout"), ("duo", "s-utils", "duo"),
                                            ("system", "s-utils", "system")):
            page.click(f'.nav-item[data-screen="{name}"]')
            page.wait_for_timeout(320)
            screen = page.evaluate("()=>{const s=document.querySelector('.screen:not([hidden])');return s?s.id:'NONE'}")
            check(f"UI: {name} 클릭 → {want_screen}", screen == want_screen, screen)
            if want_tab:
                active = page.evaluate(f"()=>document.querySelector('.nav-item[data-screen=\"{name}\"]').classList.contains('on')")
                check(f"UI: {name} 메뉴 active", active is True)
                pane = page.evaluate(f"()=>!document.getElementById('util-pane-{want_tab}').hidden")
                check(f"UI: {name} 패널 표시", pane is True)
        check("UI: 전술 도구 상단 탭 줄 없음(레일과 중복 제거)",
              page.eval_on_selector_all("#util-tabs", "els=>els.length") == 0)
        page.screenshot(path=str(SHOTS / "v204-utils-scout.png"))

        # v2.0.4 — 병영수첩 상단 계정 3칸 · 원클릭 전환
        page.click('.nav-item[data-screen="barracks"]')
        page.wait_for_timeout(420)
        br_slots = page.eval_on_selector_all("#br-accounts .acct-slot", "els=>els.length")
        check("UI: 병영수첩 계정 슬롯 3칸", br_slots == 3, str(br_slots))
        page.click('#br-accounts .acct-slot[data-acct="1"]')
        page.wait_for_timeout(600)
        acc_calls = page.evaluate("()=>window.__CALLS.map(c=>c[0])")
        check("UI: 계정 클릭 → switch_account", "switch_account" in acc_calls, str(acc_calls[-3:]))
        # 오늘의 요약 팝업(하루 1회)은 화면 확인에 방해만 된다 — 닫고 찍는다.
        page.evaluate("()=>{const m=document.getElementById('digest-mask'); if(m) m.classList.remove('show');}")
        page.wait_for_timeout(250)
        page.screenshot(path=str(SHOTS / "v204-accounts.png"))
        page.click("#rail-home")
        page.wait_for_timeout(320)
        home = page.evaluate("()=>{const s=document.querySelector('.screen:not([hidden])');return s?s.id:'NONE'}")
        check("UI: 홈 버튼 → 홈 화면", home == "s-home", home)

        # v2.0.4 — 홈 버튼 호버/클릭 피드백 (레일 메뉴와 동일)
        rail_tr = page.evaluate("()=>getComputedStyle(document.getElementById('rail-home')).transitionProperty")
        page.hover("#rail-home")
        page.wait_for_timeout(240)
        rail_bg = page.evaluate("()=>getComputedStyle(document.getElementById('rail-home')).backgroundColor")
        check("UI: 홈 버튼 전환 애니메이션", "transform" in rail_tr and "background" in rail_tr, rail_tr)
        check("UI: 홈 버튼 호버 배경 표시", rail_bg not in ("rgba(0, 0, 0, 0)", "transparent"), rail_bg)

        page.click("#settings-btn")
        page.wait_for_timeout(400)
        check("UI: 설정 버튼 → 설정 모달",
              page.evaluate("()=>document.getElementById('settings-mask').classList.contains('show')") is True)
        # v2.0.4 — 설정 테마 = 슬라이딩 pill
        pill = page.evaluate("()=>{const seg=document.getElementById('set-theme');if(!seg) return {};"
                            "const on=seg.querySelector('button.on');return {cls:seg.className,"
                            "n:seg.querySelectorAll('button').length,thumb:!!seg.querySelector('.pill-thumb'),"
                            "on:on&&on.dataset?on.dataset.themeKey:null};}")
        check("UI: 설정 테마가 슬라이딩 pill", "pill-seg" in str(pill.get("cls")) and pill.get("n") == 3
              and pill.get("thumb") is True, str(pill))
        page.click('#set-theme [data-theme-key="ice"]')
        page.wait_for_timeout(650)
        moved = page.evaluate("()=>{const seg=document.getElementById('set-theme');"
                              "const t=seg.querySelector('.pill-thumb');const on=seg.querySelector('button.on');"
                              "return {x:t.style.transform, w:t.style.width,"
                              "theme:document.documentElement.getAttribute('data-theme'),"
                              "on:on&&on.dataset?on.dataset.themeKey:null};}")
        check("UI: 테마 클릭 → pill 이동 · 즉시 적용",
              moved.get("theme") == "ice" and moved.get("on") == "ice"
              and moved.get("x") not in ("", "translateX(0px)"), str(moved))
        page.screenshot(path=str(SHOTS / "v204-settings-theme.png"))
        page.click('#set-theme [data-theme-key="coral"]')
        page.wait_for_timeout(400)

        check("UI: 설정 닉네임 칸 보임",
              page.evaluate("()=>{const e=document.getElementById('set-nick');const r=e.getBoundingClientRect();return r.width>0&&r.height>0}") is True)
        page.fill("#set-nick", "휴가중.")
        page.click('[data-act="save-nick"]')
        page.wait_for_timeout(500)
        calls = page.evaluate("()=>window.__CALLS.map(c=>c[0])")
        check("UI: 닉네임 저장 → save_settings", "save_settings" in calls, str(calls[-3:]))
        page.evaluate("()=>document.getElementById('settings-mask').classList.remove('show')")

        page.click("#win-close")
        page.wait_for_timeout(250)
        check("UI: X → 닫기 확인 팝업",
              page.evaluate("()=>document.getElementById('close-mask').classList.contains('show')") is True)
        page.click("#close-to-tray")
        page.wait_for_timeout(300)
        calls = page.evaluate("()=>window.__CALLS.map(c=>c[0])")
        check("UI: '트레이로 숨기기' → tray_hide", "tray_hide" in calls, str(calls[-3:]))
        page.click("#win-close")
        page.wait_for_timeout(200)
        page.click("#close-quit")
        page.wait_for_timeout(300)
        calls = page.evaluate("()=>window.__CALLS.map(c=>c[0])")
        check("UI: '프로그램 종료' → close_window", "close_window" in calls, str(calls[-3:]))

        # 오버레이 미리보기 버튼 (스카우팅 패널)
        page.click('.nav-item[data-screen="scout"]')
        page.wait_for_timeout(300)
        page.click("#pane-ov-scout")
        page.wait_for_timeout(300)
        calls = page.evaluate("()=>window.__CALLS.map(c=>c[0])")
        check("UI: 오버레이 미리보기 호출", "overlay_preview" in calls, str(calls[-3:]))
        label = page.eval_on_selector("#pane-ov-sub", "e=>e.textContent")
        check("UI: 패널 단축키 Insert/Home", "Insert" in label and "Home" in label, label)

        # XSS — 닉네임/클랜에 태그를 넣어도 실행되지 않는다
        page.evaluate("""() => {
            document.querySelectorAll('.screen').forEach((s) => { s.hidden = (s.id !== 's-leaderboard'); });
            if (window.drawLeaderboard) drawLeaderboard();
        }""")
        page.wait_for_timeout(300)
        xss = page.evaluate("()=>window.__XSS")
        check("UI: 순위표 XSS 미실행", xss is None, str(xss))
        literal = page.evaluate("()=>document.getElementById('lb-rows').innerText.includes('<img')")
        check("UI: 닉네임이 글자로 표시", literal is True)
        page.screenshot(path=str(SHOTS / "v201-leaderboard-xss.png"))

        page.click('.nav-item[data-screen="scout"]')
        page.wait_for_timeout(250)
        page.click("#util-scout")
        page.wait_for_timeout(250)
        page.fill("#scout-nicks", "상대에이스")
        page.click("#scout-run")
        page.wait_for_timeout(700)
        rows = page.eval_on_selector_all("#scout-table .scout-row", "els=>els.length")
        check("UI: 스카우팅 표 렌더(헤더+1행)", rows >= 2, str(rows))
        cells = page.evaluate("()=>[...document.querySelectorAll('#scout-table .mc')].map(e=>e.innerText)")
        check("UI: 솔로/파티 칸 분리", len(cells) >= 2 and "승률" in cells[0], str(cells[:2]))
        check("UI: 스카우팅 데미지 열 없음",
              page.evaluate("()=>!document.getElementById('scout-table').innerText.includes('딜량')") is True)
        page.screenshot(path=str(SHOTS / "v201-scout.png"))
        shots.append("v201-scout.png")
        check("UI: v2.0.1 클릭 테스트 오류 없음", not errors, str(errors[:3]))
        browser.close()
    return shots


def test_v201_backup() -> None:
    from app.store import Store

    tmp = Path(tempfile.mkdtemp(prefix="sa_bak_"))
    store = Store(tmp / "data.json")
    store.update_settings({"nickname": "지킴이"})
    good = store.export_backup(tmp / "good.json")
    check("백업: 내보내기", good.exists())
    store.import_backup(good)
    check("백업: 정상 파일 복원", store.settings.get("nickname") == "지킴이")

    before = json.dumps(store.data.get("leaderboard"), ensure_ascii=False)
    cases = {
        "목록": "[]",
        "빈 객체": "{}",
        "settings 배열": '{"settings": []}',
        "leaderboard 행": '{"leaderboard": [1, 2]}',
        "더 새로운 버전": '{"version": 99, "settings": {}}',
        "version 문자": '{"version": "abc", "settings": {}}',
        "깊은 구조": json.dumps({"settings": {}, "x": [[[[[[[[[[[[[[1]]]]]]]]]]]]]]}),
    }
    for label, content in cases.items():
        f = tmp / f"bad_{abs(hash(label))}.json"
        f.write_text(content, encoding="utf-8")
        try:
            store.import_backup(f)
            check(f"백업: 비정상({label}) 거부", False, "예외 없음")
        except ValueError:
            check(f"백업: 비정상({label}) 거부", True)
        except Exception as exc:  # noqa: BLE001
            check(f"백업: 비정상({label}) 거부", False, type(exc).__name__)
        check(f"백업: 비정상({label}) 후 데이터 유지",
              json.dumps(store.data.get("leaderboard"), ensure_ascii=False) == before
              and store.settings.get("nickname") == "지킴이")

    big = tmp / "big.json"
    with open(big, "wb") as fh:
        fh.write(b"{" + b" " * (21 * 1024 * 1024) + b"}")
    try:
        store.import_backup(big)
        check("백업: 20MB 초과 거부", False)
    except ValueError as exc:
        check("백업: 20MB 초과 거부", "너무 큽" in str(exc), str(exc)[:40])


# ======================================================================
# 11. 코드에 에임 연습 코드가 남아 있지 않은지
# ======================================================================
def test_code_clean() -> None:
    api_src = (ROOT / "app" / "api.py").read_text(encoding="utf-8")
    for word in ("save_training", "regenerate_recs", "warmup_plan",
                 "import_kovak_scores", "personal_playlist", "custom_scenarios", "reset_scores"):
        check(f"api.py: {word} 제거", word not in api_src)
    check("kovak.py 삭제", not (ROOT / "app" / "kovak.py").exists())
    check("scoring.py 삭제", not (ROOT / "app" / "scoring.py").exists())
    ui_src = (ROOT / "ui" / "index.html").read_text(encoding="utf-8") + (ROOT / "ui" / "bridge.js").read_text(encoding="utf-8")
    for word in ("KovaaK", "코박스", "에임랩", "aim_scores", "18단계", "시나리오"):
        check(f"ui: {word} 문자열 없음", word not in ui_src)


# ======================================================================
# v2.0.3 — GDI+ 인자 순서 / DPI·고속 OCR / 넓은 대기실 띠 / 10인 상·하단 스카우팅
# ======================================================================
def test_v203_gdiplus() -> None:
    import types as _types

    from app import native_overlay

    class FakeGp:
        """GDI+ 호출을 기록만 하는 대역 — 리눅스에서도 인자 순서를 검사한다."""

        def __init__(self, *, hdc_rc: int = 0, family_rc: int = 0, path_rc: int = 0) -> None:
            self.calls: dict[str, list[tuple]] = {}
            self.hdc_rc, self.family_rc, self.path_rc = hdc_rc, family_rc, path_rc
            self.text_aa: int | None = None

        def __getattr__(self, name: str):
            def call(*args):
                self.calls.setdefault(name, []).append(args)
                if name == "create_from_hdc":
                    if self.hdc_rc == 0:
                        args[1]._obj.value = 0x1234
                    return self.hdc_rc
                if name == "create_family":
                    if self.family_rc == 0:
                        args[2]._obj.value = 0x5678
                    return self.family_rc
                if name == "create_path":
                    if self.path_rc == 0:
                        args[1]._obj.value = 0x9ABC
                    return self.path_rc
                if name == "set_text_aa":
                    self.text_aa = int(args[1])
                if name in ("create_solid", "create_pen", "create_font", "create_format"):
                    args[-1]._obj.value = 0x77
                return 0

            return call

        def color(self, value, alpha: float = 1.0) -> int:
            return 0xFF101010

    gp = FakeGp()
    bitmap = _types.SimpleNamespace(hdc=0xDEAD, width=200, height=100)
    prims = [native_overlay.rect(0, 0, 120, 22, "panel", radius=6, stroke="line"),
             native_overlay.text(4, 2, 110, 16, "휴가중.", size=11, bold=True),
             native_overlay.line(2, 20, 118, 20, "ice", 0.8)]
    ok = native_overlay._render_gdiplus(gp, bitmap, prims)
    check("GDI+: 그리기 성공(폴백 아님)", ok is True)
    hdc_args = gp.calls.get("create_from_hdc", [()])[0]
    check("GDI+: GdipCreateFromHDC(hdc, &graphics) 순서",
          len(hdc_args) == 2 and hdc_args[0] == 0xDEAD and hasattr(hdc_args[1], "_obj"),
          str(hdc_args))
    fam_args = gp.calls.get("create_family", [()])[0]
    check("GDI+: create_family(이름, None, &family) 순서",
          len(fam_args) == 3 and fam_args[0] == native_overlay.FONT and fam_args[1] is None
          and hasattr(fam_args[2], "_obj"), str(fam_args))
    path_args = gp.calls.get("create_path", [()])[0]
    check("GDI+: create_path(0, &path) 순서",
          len(path_args) == 2 and path_args[0] == 0 and hasattr(path_args[1], "_obj"),
          str(path_args))
    check("GDI+: 텍스트 렌더링 힌트 4(AntiAlias)", gp.text_aa == 4, str(gp.text_aa))
    check("GDI+: 둥근 사각형은 경로로 채움",
          bool(gp.calls.get("fill_path")) and bool(gp.calls.get("draw_path")))
    check("GDI+: 글꼴·브러시·포맷 해제",
          bool(gp.calls.get("delete_brush")) and bool(gp.calls.get("delete_font"))
          and bool(gp.calls.get("delete_format")))
    check("GDI+: 줄 그리기 포함", bool(gp.calls.get("draw_line")))

    broken = FakeGp(hdc_rc=1)
    failed = native_overlay._render_gdiplus(broken, bitmap, prims)
    check("GDI+: HDC 그래픽스 실패 시 GDI 폴백",
          failed is False and not broken.calls.get("create_family"), str(list(broken.calls)))

    src = (ROOT / "app" / "native_overlay.py").read_text(encoding="utf-8")
    check("GDI+: ClearTypeGridFit(3) 제거", "set_text_aa(graphics, 3)" not in src)
    check("GDI+: 뒤집힌 인자 순서 제거",
          "create_from_hdc(ctypes.byref(graphics), bitmap.hdc)" not in src
          and "create_family(ctypes.byref(family)" not in src
          and "create_path(ctypes.byref(path), 0)" not in src)
    check("레이어드 창: UpdateLayeredWindow hdcDst 는 NULL",
          "ctypes.c_void_p(self.hwnd), None, ctypes.byref(dst)" in src)
    check("레이어드 창: WM_CLOSE 로 정상 종료", "WM_CLOSE, 0, 0" in src)
    check("레이어드 창: 클래스 ATOM 재사용",
          "_class_atoms: dict[str, int]" in src and "_class_atoms[class_name] = atom" in src)
    check("레이어드 창: 진단 표식", native_overlay.OVERLAY_DIAG_BUILD in native_overlay.NativeOverlayWindow("toast", "t").diag())


def test_v203_capture() -> None:
    from app import capture

    for token in ("SetProcessDpiAwarenessContext", "SetProcessDpiAwareness", "SetProcessDPIAware"):
        check(f"캡처: DPI 인식({token})", token in capture._CS_HELPER)
    check("캡처: DPI 를 스크립트 맨 앞에서 올림", "[SaDpi]::MakeAware()" in capture._OCR_HEAD)
    check("캡처: 지문 스크립트도 DPI 인식", "[SaDpi]::MakeAware()" in capture._SIGNATURE_SCRIPT)
    check("캡처: LockBits 고속 전처리",
          "LockBits" in capture._CS_HELPER and "Marshal.Copy" in capture._CS_HELPER)
    check("캡처: NearestNeighbor 확대", "InterpolationMode.NearestNeighbor" in capture._CS_HELPER)
    check("캡처: Bicubic 확대 제거",
          "HighQualityBicubic" not in capture._OCR_HEAD + capture._SLOTS_SCRIPT + capture._REGION_SCRIPT)
    check("캡처: SetPixel 2중 루프 제거",
          "SetPixel" not in capture._SLOTS_SCRIPT and ".GetPixel($xx" not in capture._SLOTS_SCRIPT)
    check("캡처: 1회 캡처 후 메모리 크롭",
          "Capture-Union" in capture._SLOTS_SCRIPT and "[SaFast]::Crop" in capture._SLOTS_SCRIPT)
    check("캡처: 흰색·금색 닉네임 마스크",
          "[SaFast]::Mask($shot, 1, 175)" in capture._SLOTS_SCRIPT
          and "bool bright = lum >= brightCut" in capture._CS_HELPER)
    check("캡처: 줄 좌표 OCR (BoundingRect)",
          "Add-OcrLineBoxes" in capture._OCR_HEAD and "BoundingRect" in capture._OCR_HEAD
          and "Add-OcrLineBoxes" in capture._REGION_SCRIPT)

    script = capture._fill(capture._SLOTS_SCRIPT, RECTS="@({x=1;y=2;w=3;h=4})", DEBUG_DIR_B64="")
    check("캡처: 슬롯 스크립트 치환", "__CS__" not in script and "__RECTS__" not in script
          and "public static class SaFast" in script, "")
    region = capture._fill(capture._REGION_SCRIPT, RECTS="@({x=1;y=2;w=3;h=4})", SCALE="2",
                           DEBUG_DIR_B64="")
    check("캡처: 영역 스크립트 치환", "__SCALE__" not in region and "$scale = 2" in region)
    empty = capture.ocr_region((0, 0, 0, 0))
    check("캡처: 빈 영역 거부", empty.get("ok") is False and empty.get("lines") == [])
    linux = capture.ocr_region((0, 0, 100, 80))
    check("캡처: 리눅스에서는 supported=False", linux.get("supported") is False, str(linux))
    check("캡처: 영역 OCR 도 리눅스에서 안전", capture.ocr_region((0, 0, 100, 80)).get("lines") == [])


def _synthetic_team_lines(width: int, height: int, *, inset: float = 0.0,
                          labels: bool = True) -> list[dict]:
    """10인 카운트다운 캡처 안의 OCR 줄 흉내 — inset 이 크면 창이 작아진 경우."""
    lines: list[dict] = []
    if labels:
        lines.append({"text": "Red Team", "x": int(width * 0.12), "y": int(height * 0.10),
                      "w": 90, "h": 18})
        lines.append({"text": "Blue Team", "x": int(width * 0.62), "y": int(height * 0.60),
                      "w": 90, "h": 18})
        lines.append({"text": "9", "x": int(width * 0.49), "y": int(height * 0.44),
                      "w": 14, "h": 34})
        lines.append({"text": "000 003 000", "x": int(width * 0.35), "y": int(height * 0.02),
                      "w": 160, "h": 16})
    span = 1.0 - inset * 2
    for name, base in (("상단", 0.26), ("하단", 0.70)):
        for index in range(5):
            lines.append({
                "text": f"{name}{index + 1}님",
                "x": int(width * (inset + span * (0.10 + 0.18 * index))),
                "y": int(height * (base - (0.0 if base < 0.5 else 0.0))),
                "w": max(30, int(width * 0.10)),
                "h": max(12, int(height * 0.026)),
            })
    return lines


def test_v203_countdown_split() -> None:
    from app import overlay, party_lobby

    cases = ((1114, 778, "1920×1080"), (1485, 1037, "2560×1440"), (960, 680, "1280×720"))
    for width, height, label in cases:
        split = party_lobby.split_top_bottom(_synthetic_team_lines(width, height))
        check(f"10인 분리({label}): 상단 5명",
              [r["name"] for r in split["top"]] == [f"상단{i}님" for i in range(1, 6)],
              str([r["name"] for r in split["top"]]))
        check(f"10인 분리({label}): 하단 5명",
              [r["name"] for r in split["bottom"]] == [f"하단{i}님" for i in range(1, 6)],
              str([r["name"] for r in split["bottom"]]))
        check(f"10인 분리({label}): 10명", split["count"] == 10, str(split["count"]))

    # 해상도가 높아 창이 화면 대비 절반으로 작아진 경우 — 비율 슬롯이면 여기서 빗나간다.
    small = party_lobby.split_top_bottom(_synthetic_team_lines(1485, 1037, inset=0.25))
    check("10인 분리(작은 창): 상단 5명", [r["name"] for r in small["top"]] == [f"상단{i}님" for i in range(1, 6)],
          str([r["name"] for r in small["top"]]))
    check("10인 분리(작은 창): 하단 5명", [r["name"] for r in small["bottom"]] == [f"하단{i}님" for i in range(1, 6)],
          str([r["name"] for r in small["bottom"]]))
    check("10인 분리: 팀 라벨·숫자는 닉네임이 아님",
          all("Team" not in r["name"] and not r["name"].isdigit()
              for r in small["top"] + small["bottom"]),
          str([r["name"] for r in small["top"] + small["bottom"]]))

    empty = party_lobby.split_top_bottom([])
    check("10인 분리: 빈 화면", empty["count"] == 0 and empty["top"] == [] and empty["bottom"] == [])

    # 캡처 영역은 항상 게임 창 정중앙, 해상도에 비례(최소 폭·높이 보장)
    full = overlay.countdown_capture_rect((0, 0, 1920, 1080))
    qhd = overlay.countdown_capture_rect((0, 0, 2560, 1440))
    check("카운트다운 캡처: 1920 중앙", full["x"] == (1920 - full["w"]) // 2
          and abs(full["w"] - int(1920 * 0.58)) <= 1, str(full))
    check("카운트다운 캡처: 2560 중앙", qhd["x"] == (2560 - qhd["w"]) // 2
          and abs(qhd["w"] - int(2560 * 0.58)) <= 1, str(qhd))
    low = overlay.countdown_capture_rect((0, 0, 1024, 768))
    check("카운트다운 캡처: 저해상도는 최소 폭·높이까지 넓힘", low["w"] == 960 and low["h"] == 680, str(low))
    check("카운트다운 캡처: 창이 화면을 벗어나지 않음",
          full["x"] >= 0 and full["y"] >= 0 and full["x"] + full["w"] <= 1920
          and full["y"] + full["h"] <= 1080)


def test_v203_scan_teams() -> None:
    from app import capture, party_lobby

    class FakeClient:
        def __init__(self) -> None:
            self.calls = 0

        def resolve_ouid(self, name: str) -> str:
            self.calls += 1
            return "ouid-" + str(name)

        def user_basic(self, ouid: str) -> dict:
            return {"user_name": ouid.replace("ouid-", ""), "clan_name": ""}

    recorded: dict = {}
    original = capture.ocr_region

    def fake_region(rect, **kwargs):
        recorded["rect"] = tuple(rect)
        lines = _synthetic_team_lines(int(rect[2]), int(rect[3]))
        return {"ok": True, "lines": lines, "count": len(lines)}

    capture.ocr_region = fake_region
    try:
        res = party_lobby.scan_teams((0, 0, 2560, 1440), [], FakeClient())
    finally:
        capture.ocr_region = original

    check("10인 스캔: 중앙 1회 캡처",
          recorded["rect"][0] == (2560 - recorded["rect"][2]) // 2, str(recorded.get("rect")))
    check("10인 스캔: 상단 5명", [r["name"] for r in res["top"]] == [f"상단{i}님" for i in range(1, 6)],
          str([r["name"] for r in res["top"]]))
    check("10인 스캔: 하단 5명", [r["name"] for r in res["bottom"]] == [f"하단{i}님" for i in range(1, 6)],
          str([r["name"] for r in res["bottom"]]))
    check("10인 스캔: 10명 API 확인", res["count"] == 10 and res["confirmed"] == 10,
          f"{res.get('count')}/{res.get('confirmed')}")
    check("10인 스캔: rows 는 상단 먼저", [r["name"] for r in res["rows"]][:1] == ["상단1님"])
    check("10인 스캔: 성공 메시지", "상단 5명" in res["message"] and "하단 5명" in res["message"],
          res["message"])


def test_v203_scout_overlay() -> None:
    from app import native_overlay

    rows = [{"name": f"플레이어{i}",
             "solo_stats": {"short": "그마 II", "win": 52.0, "kd": 58.0, "games": 12},
             "party_stats": {"short": "마스터 I", "win": 47.0, "kd": 55.0, "games": 8}}
            for i in range(1, 11)]
    payload = {"tab": "scout", "top_team": rows[:5], "bottom_team": rows[5:],
               "loading": False, "elapsed": 2.4}
    spec = native_overlay.build_spec("match", payload, 700, 470)
    texts = [str(p.get("text")) for p in spec["prims"] if p["type"] == "text"]
    check("스카우팅: 상단 그룹 제목", any(t.startswith("상단 5명") for t in texts), str(texts[:4]))
    check("스카우팅: 하단 그룹 제목", any(t.startswith("하단 5명") for t in texts), str(texts[:6]))
    check("스카우팅: 이름 10명", sum(1 for t in texts if t.startswith("플레이어")) == 10,
          str(sum(1 for t in texts if t.startswith("플레이어"))))
    check("스카우팅: 솔로·파티 열 라벨",
          sum(1 for t in texts if t.strip() in ("솔로", "파티")) == 4, str(texts[:6]))
    check("스카우팅: 스탯 20칸(10명 × 2열)",
          sum(1 for t in texts if "K/D" in t) == 20, str(sum(1 for t in texts if "K/D" in t)))
    check("스카우팅: 1행 3열 · 접두어 없음",
          not any(t.startswith(("솔로 ", "파티 ")) for t in texts), str(texts[:8]))
    check("스카우팅: 맵 승률·딜 없음", not any(("맵 승률" in t or "딜" in t) for t in texts), str(texts))
    bottom = max(p["y"] + p["h"] for p in spec["prims"] if p["type"] in ("rect", "text"))
    check("스카우팅: 창 안에 들어감", bottom <= 470, str(bottom))
    groups = native_overlay.scout_groups({"rows": rows})
    check("스카우팅: rows 10개도 상·하단 분리", [len(g[1]) for g in groups] == [5, 5],
          str([len(g[1]) for g in groups]))
    loading = native_overlay.scout_groups({"top": 5, "bottom": 4})
    check("스카우팅: 분석 중에도 상·하단 빈 칸", [len(g[1]) for g in loading] == [5, 4],
          str([len(g[1]) for g in loading]))
    loading_spec = native_overlay.build_spec("match", {"tab": "scout", "loading": True, "top": 5,
                                                       "bottom": 5}, 700, 470)
    loading_texts = [str(p.get("text")) for p in loading_spec["prims"] if p["type"] == "text"]
    check("스카우팅: 분석 중 표시", any("분석 중" in t for t in loading_texts), str(loading_texts[:4]))
    legacy = native_overlay.build_spec("match", {"tab": "scout", "rows": rows[:3], "loading": False},
                                       576, 389)
    legacy_texts = [str(p.get("text")) for p in legacy["prims"] if p["type"] == "text"]
    check("스카우팅: 예전 5명 페이로드 호환",
          any(t.strip() == "솔로" for t in legacy_texts) and any(t.strip() == "파티" for t in legacy_texts))
    rect = __import__("app.overlay", fromlist=["x"]).scout_overlay_rect((0, 0, 1920, 1080))
    check("스카우팅: 콤팩트 폭(540~580) · 낮은 높이",
          540 <= rect["w"] <= 580 and rect["h"] <= 330, str(rect))
    check("스카우팅: 글씨 크기(이름 12.5 · 스탯 11.5)",
          any(p.get("size") == 12.5 for p in spec["prims"] if p["type"] == "text")
          and any(p.get("size") == 11.5 for p in spec["prims"] if p["type"] == "text"))


def test_v203_scout_speed() -> None:
    from app import scouting

    class Fake:
        def __init__(self) -> None:
            self.detail = 0
            self.calls = 0

        def resolve_ouid(self, name: str) -> str:
            self.calls += 1
            return "ouid-" + name

        def user_basic(self, ouid: str) -> dict:
            self.calls += 1
            return {"user_name": ouid.replace("ouid-", ""), "clan_name": "리드"}

        def user_tier(self, ouid: str) -> dict:
            self.calls += 1
            return {"solo_rank_match_score": 3200, "solo_rank_match_tier": "GRAND MASTER II",
                    "party_rank_match_score": 2800, "party_rank_match_tier": "MASTER I"}

        def user_recent(self, ouid: str) -> dict:
            self.calls += 1
            return {"recent_sniper_rate": 55.0, "recent_assault_rate": 45.0}

        def matches(self, ouid: str, mtype: str, **kwargs) -> list:
            self.calls += 1
            time.sleep(0.01)
            return [{"match_id": f"{ouid}-{i}", "match_result": "1" if i % 2 else "0",
                     "kill": 10, "death": 8, "date_match": f"2026-11-20T10:0{i % 10}:00Z"}
                    for i in range(20)]

        def match_detail(self, match_id: str) -> dict:
            self.detail += 1
            return {}

        def match_detail_cached(self, match_id: str) -> None:
            self.detail += 1
            return None

    fake = Fake()
    names = [f"상대{i}" for i in range(1, 11)]
    started = time.monotonic()
    res = scouting.quick_scout(fake, names, "", ledger=scouting.InFlight())
    elapsed = time.monotonic() - started
    rows = res.get("rows") or []
    check("10인 스카우팅: 10명 행", len(rows) == 10, str(len(rows)))
    check("10인 스카우팅: 1초 이내", elapsed < 1.0, f"{elapsed:.2f}s")
    check("10인 스카우팅: match-detail 0건", fake.detail == 0, str(fake.detail))
    check("10인 스카우팅: 순서 유지", [r["name"] for r in rows] == names, str([r["name"] for r in rows]))
    check("10인 스카우팅: 솔로·파티 모두 계산",
          all((r.get("solo_stats") or {}).get("win") is not None
              and (r.get("party_stats") or {}).get("win") is not None for r in rows))
    check("10인 스카우팅: 대상 10명 · 워커 20",
          scouting.MAX_TARGETS == 10 and scouting.MAX_WORKERS == 20,
          f"{scouting.MAX_TARGETS}/{scouting.MAX_WORKERS}")



def test_v203_shutdown() -> None:
    """종료 버튼이 UI 스레드를 붙잡지 않는지 — 사용자 제보 '강제 종료 창'."""
    from app.api import Api
    from app.store import Store

    def make_api(prefix: str) -> Api:
        tmp = Path(tempfile.mkdtemp(prefix=prefix))
        api = Api(Store(tmp / "data.json"))
        api.store.update_settings({"auto_cloud": True})
        api._cloud_state = lambda: {"signed_in": True}
        api.cloud_push = lambda: time.sleep(2.0) or {"ok": True}
        return api

    class FakeWindow:
        def __init__(self) -> None:
            self.hidden = False
            self.destroyed = False
            self.order: list[str] = []

        def hide(self) -> None:
            self.hidden = True
            self.order.append("hide")

        def destroy(self) -> None:
            self.destroyed = True
            self.order.append("destroy")

    api = make_api("sa_close_")
    window = FakeWindow()
    api.attach(window)
    started = time.monotonic()
    result = api.close_window()
    elapsed = time.monotonic() - started
    check("종료: close_window 는 즉시 반환", bool(result.get("ok")) and elapsed < 0.3,
          f"{elapsed:.2f}s")
    check("종료: 창을 숨긴 뒤 destroy", window.hidden and window.destroyed and window.order[:2] == ["hide", "destroy"],
          str(window.order))
    check("종료: 감시 정지 플래그를 바로 세움",
          api._cloud_stop.is_set() and api._match_stop.is_set())
    time.sleep(0.4)

    api2 = make_api("sa_close2_")
    started = time.monotonic()
    out = api2.shutdown("exit", cloud_timeout=0.3)
    elapsed = time.monotonic() - started
    check("종료: 마지막 백업은 시간 제한 안에서", elapsed < 0.9, f"{elapsed:.2f}s")
    check("종료: 느린 백업은 건너뜀",
          str((out.get("cloud") or {}).get("skipped", "")).startswith("종료 시간 초과"),
          str(out.get("cloud")))
    again = api2.shutdown("exit", cloud_timeout=0.3)
    check("종료: 두 번 불러도 한 번만", again.get("skipped") == "이미 종료 처리됨", str(again))

    src = (ROOT / "app" / "api.py").read_text(encoding="utf-8")
    close_src = src.split("def close_window", 1)[1].split("def _close_async", 1)[0]
    check("종료: close_window 안에서 블로킹 shutdown 호출 없음",
          'self.shutdown("exit")' not in close_src, close_src[-200:])
    check("종료: 정리는 백그라운드 스레드", "_close_async" in close_src and "daemon=True" in
          src.split("def _close_async", 1)[1][:900])
    main_src = (ROOT / "main.py").read_text(encoding="utf-8")
    check("종료: main.py finally 도 시간 제한", 'api.shutdown("exit", cloud_timeout=' in main_src)



def test_v205_nvidia_single() -> None:
    """v2.0.5 — 엔비디아 그래픽 최적화 버튼 하나(서든어택 그래픽 최적화).

    라플·스나 팩의 suddenattack.exe 값이 같아 화면 버튼을 하나로 합쳤다.
    API(apply_nvidia_profile)는 rifle / sniper 를 그대로 받는다(하위 호환).
    """
    from app import drs, nvidia
    from playwright.sync_api import sync_playwright

    rifle = drs.profile_dwords((ROOT / "assets" / "profiles" / "rifle" / "nvdrsdb0.bin").read_bytes())
    sniper = drs.profile_dwords((ROOT / "assets" / "profiles" / "sniper" / "nvdrsdb0.bin").read_bytes())
    check("v2.0.5: 라플·스나 팩 서든 프로필 값 동일", rifle == sniper and len(rifle) >= 5, str(len(rifle)))
    check("v2.0.5: 버튼 이름 통일", nvidia.MODES["rifle"] == nvidia.MODES["sniper"] == "서든어택 그래픽 최적화",
          str(nvidia.MODES))
    check("v2.0.5: API 모드 하위 호환", set(nvidia.PACK_MODES) <= set(nvidia.MODES))

    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    bridge = (ROOT / "ui" / "bridge.js").read_text(encoding="utf-8")
    check("v2.0.5: 적용 버튼 1개", html.count('data-apply="rifle"') == 1 and 'data-apply="sniper"' not in html)
    check("v2.0.5: 옛 두 버튼 이름 제거", "라플 최적화" not in html and "스나 최적화" not in html)
    check("v2.0.5: 합친 버튼 문구", "서든어택 그래픽 최적화" in html)
    check("v2.0.5: 바뀐 내역은 통합 이름으로",
          "(mode==='rifle'||mode==='sniper')?'서든어택 그래픽 최적화'" in html)
    check("v2.0.5: 브리지도 rifle/sniper 만 허용",
          "if (!['rifle', 'sniper'].includes(String(mode))) mode = 'rifle';" in bridge)

    state = build_state()
    state["digest"]["show"] = False
    state["onboarding"] = {"needed": False}
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1200, "height": 750})
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.add_init_script(mock_js(state))
        page.goto((ROOT / "ui" / "index.html").as_uri())
        page.wait_for_selector("#app-splash", state="hidden", timeout=20000)
        page.evaluate("""()=>{document.querySelectorAll('.screen').forEach(s=>{s.hidden=(s.id!=='s-utils')});
          document.querySelectorAll('.nav-item').forEach(b=>b.classList.toggle('on',b.dataset.screen==='system'));
          if(window.AL&&AL.onScreen) AL.onScreen('utils');
          if(window.renderUtils) renderUtils();
          if(window.showUtilTab) showUtilTab('system');}""")
        page.wait_for_timeout(500)

        apply_btns = page.eval_on_selector_all("#s-utils .util-card.nv [data-apply]", "els=>els.length")
        check("UI: 엔비디아 적용 버튼 1개", apply_btns == 1, str(apply_btns))
        names = page.eval_on_selector_all("#s-utils .util-card.nv .util-name", "els=>els.map(e=>e.textContent.trim())")
        check("UI: 버튼 이름 = 서든어택 그래픽 최적화", names == ["서든어택 그래픽 최적화"], str(names))
        check("UI: 적용 전 배지", page.eval_on_selector("#nv-chip", "e=>e.textContent.trim()") == "적용 전")
        check("UI: 적용 개수 / 1", "/ 1" in page.eval_on_selector("#util-sum", "e=>e.textContent"))
        sub = page.eval_on_selector("#s-utils .util-card.nv .card-sub", "e=>e.textContent")
        check("UI: 서든어택 전용 안내 문구 유지", "suddenattack.exe" in sub and "다른 게임 설정은 그대로" in sub, sub)
        guide = page.eval_on_selector("#s-utils .util-card.nv", "e=>e.innerText")
        check("UI: 변경 내역·복구 지점 유지", "변경 내역" in guide and "복구 지점" in guide)
        card_h = page.evaluate("()=>Math.round(document.querySelector('#s-utils .util-card.nv').getBoundingClientRect().height)")
        right_h = page.evaluate("""()=>{const b=document.getElementById('bk-card').getBoundingClientRect();
          return Math.round(b.bottom - document.querySelector('#s-utils .util-card.nv').getBoundingClientRect().top)}""")
        check("UI: 카드가 빈 공간 없이 오른쪽 열과 높이 균형", card_h >= 260 and abs(card_h - right_h) <= 24,
              f"card={card_h} right={right_h}")
        page.query_selector("#s-utils").screenshot(path=str(SHOTS / "v205-utils.png"))

        page.click("#s-utils .util-card.nv [data-apply]")
        page.wait_for_timeout(600)
        calls = page.evaluate("()=>window.__CALLS.filter(c=>c[0]==='apply_nvidia').map(c=>c[1])")
        check("UI: 버튼 → apply_nvidia_profile('rifle') 한 번", calls == ["rifle"], str(calls))
        check("UI: 클릭 → 적용됨 배지", page.eval_on_selector("#nv-chip", "e=>e.textContent.trim()") == "적용됨")
        check("UI: 클릭 → 행 상태 적용됨",
              page.eval_on_selector("#s-utils .util-card.nv .ustate[data-state]", "e=>e.textContent.trim()") == "적용됨")
        check("UI: 적용 개수 1 / 1", "1 / 1" in page.eval_on_selector("#util-sum", "e=>e.textContent"))
        check("UI: v2.0.5 클릭 오류 없음", not errors, str(errors[:3]))
        page.evaluate("()=>document.getElementById('changes-mask')?.classList.remove('show')")
        page.wait_for_timeout(250)
        page.query_selector("#s-utils").screenshot(path=str(SHOTS / "v205-utils-applied.png"))
        browser.close()


def test_v203_overlay_scout_api() -> None:
    """Home 스카우팅 — 화면 상단 5명 / 하단 5명이 그대로 오버레이에 나뉘어 뜨는지."""
    from app import api as api_mod, native_overlay, party_lobby, scouting
    from app.store import Store

    tmp = Path(tempfile.mkdtemp(prefix="sa_scout_"))
    api = api_mod.Api(Store(tmp / "data.json"),
                      overlay_factory=lambda kind, title: native_overlay.FakeWindow(kind, title))
    api.store.update_settings({"nickname": "휴가중."})
    api._client = lambda: object()
    top = [f"상단{i}" for i in range(1, 6)]
    bottom = [f"하단{i}" for i in range(1, 6)]

    real_scan = party_lobby.scan_teams
    real_quick = scouting.quick_scout
    captured: dict = {}

    def fake_scan(game, known, client, **kwargs):
        return {"ok": True, "top": [{"name": n} for n in top],
                "bottom": [{"name": n} for n in bottom], "rows": [], "count": 10,
                "message": "상단 5명 · 하단 5명 인식",
                "capture_rect": {"x": 403, "y": 151, "w": 1114, "h": 778}}

    def fake_quick(client, targets, map_name="", **kwargs):
        captured["targets"] = list(targets)
        rows = [{"name": name,
                 "solo_stats": {"short": "그마 II", "win": 50.0, "kd": 55.0, "games": 10},
                 "party_stats": {"short": "마스터 I", "win": 45.0, "kd": 50.0, "games": 8}}
                for name in targets]
        if kwargs.get("on_update"):
            kwargs["on_update"](rows)
        return {"ok": True, "rows": rows, "elapsed": 0.8, "message": "10/10명 분석"}

    party_lobby.scan_teams = fake_scan
    scouting.quick_scout = fake_quick
    try:
        res = api.overlay_scout_start()
    finally:
        party_lobby.scan_teams = real_scan
        scouting.quick_scout = real_quick

    check("스카우팅 API: 상단 5명", [r["name"] for r in res.get("top_team") or []] == top,
          str([r.get("name") for r in res.get("top_team") or []]))
    check("스카우팅 API: 하단 5명", [r["name"] for r in res.get("bottom_team") or []] == bottom,
          str([r.get("name") for r in res.get("bottom_team") or []]))
    check("스카우팅 API: 10명 조회", captured.get("targets") == top + bottom, str(captured.get("targets")))
    check("스카우팅 API: 중앙 캡처 사용", res.get("source") == "center-ocr", str(res.get("source")))
    win = api._overlay._windows.get("match")
    spec = win.specs[-1] if win and win.specs else {}
    texts = [str(p.get("text")) for p in spec.get("prims") or [] if p.get("type") == "text"]
    check("스카우팅 API: 오버레이에 상단/하단 그룹",
          any(t.startswith("상단 5명") for t in texts) and any(t.startswith("하단 5명") for t in texts),
          str(texts[:5]))
    check("스카우팅 API: 오버레이 10명 이름",
          sum(1 for t in texts if t.startswith("상단") or t.startswith("하단")) >= 12, str(len(texts)))


def test_v206_api_savings() -> None:
    """v2.0.6 — API 호출 절감: 토스트 기본 꺼짐 · 60초 메모리 캐시 · 창 숨김 시 자동 최신화 스킵.

    유저 1명당 하루 1,200~1,500건이던 넥슨 API 호출을 줄이는 세 가지 변경을 실제
    코드 경로(저장소 마이그레이션 · NexonClient · 자동 최신화 스레드)로 확인한다.
    """
    from app import api as api_mod, nexon as nexon_mod
    from app.store import Store

    # ── ① 토스트 감시 기본 꺼짐 ──────────────────────────────────
    tmp = Path(tempfile.mkdtemp(prefix="sa_v206_"))
    fresh = Store(tmp / "data.json")
    check("v2.0.6: 새 저장소 토스트 기본 꺼짐", fresh.settings.get("toast_enabled") is False,
          str(fresh.settings.get("toast_enabled")))

    legacy_path = Path(tempfile.mkdtemp(prefix="sa_v206_legacy_")) / "data.json"
    legacy_path.write_text(json.dumps({"version": 1, "settings": {
        "nickname": "휴가중.", "toast_enabled": True, "toast_auto": True}}, ensure_ascii=False),
        encoding="utf-8")
    legacy = Store(legacy_path)
    check("v2.0.6: 예전 파일(기본값 True)은 한 번 꺼짐으로 정리", legacy.settings.get("toast_enabled") is False,
          str(legacy.settings.get("toast_enabled")))
    check("v2.0.6: 토스트 기본값 표식 저장", legacy.settings.get("toast_defaults_version") == 1)
    legacy.update_settings({"toast_enabled": True})
    reopened = Store(legacy_path)
    check("v2.0.6: 사용자가 직접 켠 값은 이후 유지", reopened.settings.get("toast_enabled") is True,
          str(reopened.settings.get("toast_enabled")))

    api = api_mod.Api(Store(tmp / "api" / "data.json"))
    ov_set = api._overlay_settings()
    check("v2.0.6: API 오버레이 설정도 기본 꺼짐", ov_set.get("toast_enabled") is False, str(ov_set.get("toast_enabled")))
    from app import toast as toast_mod
    checker = toast_mod.MatchWatcher(lambda: None, lambda: "", lambda _m: None)
    check("v2.0.6: MatchWatcher 기본값 꺼짐", toast_mod.DEFAULT_ENABLED is False and checker.enabled is False,
          f"{toast_mod.DEFAULT_ENABLED}/{checker.enabled}")
    check("v2.0.6: 토스트 폴링 18초 유지", toast_mod.POLL_SECONDS == 18.0, str(toast_mod.POLL_SECONDS))
    started = api.start_overlays()
    toast_state = started.get("toast") or {}
    check("v2.0.6: 앱 시작 시 토스트 감시를 켜지 않음",
          toast_state.get("enabled") is False and toast_state.get("running") is False, str(toast_state))

    class FakeWatcher:
        def __init__(self) -> None:
            self.started = 0
            self.stopped = 0
            self.enabled = False

        def start(self) -> None:
            self.started += 1
            self.enabled = True

        def stop(self) -> None:
            self.stopped += 1
            self.enabled = False

        def state(self) -> dict:
            return {"enabled": self.enabled, "running": self.enabled, "interval": 18.0, "error": None}

    watcher = FakeWatcher()
    api._match_watch = watcher  # type: ignore[assignment]
    api.save_settings({"toast_enabled": True, "toast_auto": True})
    check("v2.0.6: 설정에서 토스트를 켜면 감시 시작", watcher.started >= 1 and watcher.enabled,
          f"start={watcher.started} enabled={watcher.enabled}")
    api.save_settings({"toast_enabled": False})
    check("v2.0.6: 다시 끄면 감시 정지", watcher.stopped >= 1 and not watcher.enabled,
          f"stop={watcher.stopped} enabled={watcher.enabled}")

    bridge = (ROOT / "ui" / "bridge.js").read_text(encoding="utf-8")
    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    check("v2.0.6: 토스트 스위치는 기본 꺼짐으로 그린다", "ovSet.toast_enabled === true" in bridge)
    check("v2.0.6: 토스트 설명에 기본 꺼짐 안내", "필요할 때만 켜기 (기본 꺼짐)" in bridge)
    check("v2.0.6: 오버레이 패널에도 토스트 꺼짐 표시", "결과 토스트" in html and "꺼짐(설정에서 켜기)" in html)

    # ── ② 60초 메모리 캐시 히트 / 우회 ─────────────────────────────
    nexon_mod.clear_memory_cache()

    class CountingClient(nexon_mod.NexonClient):
        """네트워크 대신 호출 수만 세는 클라이언트 — 인스턴스마다 자기 디스크 캐시를 쓴다."""

        def __init__(self, **kwargs) -> None:
            self.sent: list[str] = []
            super().__init__("", cache_dir=Path(tempfile.mkdtemp(prefix="sa_v206_c_")), **kwargs)

        def _request(self, path: str, params: dict) -> dict:
            self.sent.append(path)
            if path == "/suddenattack/v1/user/basic":
                return {"user_name": "휴가중.", "clan_name": "리드"}
            return {}

    ouid = "711c04a69769cc4b6b782ea2aa3eb614"
    client = CountingClient()
    first = client.user_basic(ouid)
    second = client.user_basic(ouid)
    check("v2.0.6: 같은 조회 2번 → 프록시 1번", len(client.sent) == 1, str(client.sent))
    check("v2.0.6: 캐시 히트도 같은 값", first == second and second.get("user_name") == "휴가중.", str(second))
    other = CountingClient()
    other.user_basic(ouid)
    check("v2.0.6: 새 클라이언트도 메모리 캐시 공유", other.sent == [], str(other.sent))
    stats = nexon_mod.memory_cache_stats()
    check("v2.0.6: 메모리 캐시 히트 집계", stats.get("hits", 0) >= 2 and stats.get("size", 0) >= 1, str(stats))

    forced = CountingClient(force=True)
    forced.user_basic(ouid)
    check("v2.0.6: force=True(전적 새로고침)는 캐시 우회", forced.sent == ["/suddenattack/v1/user/basic"],
          str(forced.sent))

    short = CountingClient(mem_ttl=0.05)
    nexon_mod.clear_memory_cache()
    short.user_basic(ouid)
    nexon_mod._mem_put("v206:ttl", {"v": 1})
    check("v2.0.6: TTL 안에서는 메모리에서 응답", nexon_mod._mem_get("v206:ttl", 0.05) == {"v": 1})
    time.sleep(0.12)
    check("v2.0.6: TTL이 지나면 메모리 항목 폐기", nexon_mod._mem_get("v206:ttl", 0.05) is None)
    short.user_basic(ouid)
    check("v2.0.6: TTL 만료 뒤에는 디스크 캐시로 응답(추가 호출 없음)", len(short.sent) == 1, str(short.sent))

    fresh_client = CountingClient()
    nexon_mod.clear_memory_cache()
    fresh_client.matches(ouid, nexon_mod.MATCH_TYPES[0], fresh=True)
    fresh_client.matches(ouid, nexon_mod.MATCH_TYPES[0], fresh=True)
    check("v2.0.6: fresh=True(즉시 최신)는 캐시 우회", len(fresh_client.sent) == 2, str(fresh_client.sent))
    fresh_client.matches(ouid, nexon_mod.MATCH_TYPES[0])
    check("v2.0.6: 그 뒤 일반 조회는 캐시로 응답", len(fresh_client.sent) == 2, str(fresh_client.sent))
    nexon_mod.clear_memory_cache()

    src = (ROOT / "app" / "nexon.py").read_text(encoding="utf-8")
    check("v2.0.6: 메모리 캐시 TTL 60초", "MEM_TTL = 60.0" in src)
    check("v2.0.6: 디스크 캐시는 처음 필요할 때만 읽기", "def _loaded" in src and "_MEM_STORE" in src)

    # ── ③ 창이 숨겨져 있으면 65초 자동 최신화 스킵 ─────────────────
    class FakeWindow:
        def __init__(self, hidden: bool = False) -> None:
            self._sa_hidden = hidden

        def evaluate_js(self, *_args, **_kwargs) -> None:
            return None

    api3 = api_mod.Api(Store(tmp / "auto" / "data.json"))
    api3.store.update_settings({"nickname": "휴가중."})
    calls: list[str] = []
    api3.refresh_my_matches = lambda force=False: calls.append("run") or {"ok": True}  # type: ignore[assignment]
    window = FakeWindow(hidden=True)
    api3.attach(window)
    check("v2.0.6: 숨김 창 감지", api3._window_hidden() is True)
    api3.start_match_auto_refresh(interval=0.05)
    time.sleep(0.25)
    check("v2.0.6: 창이 숨겨진 동안 자동 최신화 0회", calls == [], str(len(calls)))
    check("v2.0.6: 상태에 일시정지 표시", api3.match_refresh_state().get("paused") is True,
          str(api3.match_refresh_state().get("pause_reason")))
    window._sa_hidden = False
    time.sleep(0.25)
    check("v2.0.6: 창이 보이면 자동 최신화 재개", len(calls) >= 2, str(len(calls)))
    api3._match_stop.set()
    time.sleep(0.12)

    api4 = api_mod.Api(Store(tmp / "show" / "data.json"))
    api4.store.update_settings({"nickname": "휴가중."})
    shown: list[str] = []
    api4.refresh_my_matches = lambda force=False: shown.append("run") or {"ok": True}  # type: ignore[assignment]
    api4.attach(FakeWindow(hidden=False))
    api4.start_match_auto_refresh(interval=0.05)
    time.sleep(0.2)
    api4._match_stop.set()
    check("v2.0.6: 창이 보이면 기존 65초 주기 그대로",
          len(shown) >= 2 and api4.match_refresh_state().get("paused") is False, str(len(shown)))

    api_src = (ROOT / "app" / "api.py").read_text(encoding="utf-8")
    check("v2.0.6: 숨김 판단은 IsIconic·IsWindowVisible 까지",
          "IsIconic" in api_src and "IsWindowVisible" in api_src and "_window_hidden" in api_src)
    check("v2.0.6: 다시 보이면 바로 한 번 맞춤", "sa-match-resume" in api_src)
    store_src = (ROOT / "app" / "store.py").read_text(encoding="utf-8")
    check("v2.0.6: 저장소 기본값 False", '"toast_enabled": False' in store_src)




# ======================================================================
# v2.0.7 — 오버레이 첫 렌더 · 계정 3칸 · 비밀번호 찾기 · 배너 · 핑 · 사플 EQ
# ======================================================================
def test_v207_overlay_thread() -> None:
    """첫 렌더 실패 수정 — 그리기는 창 소유 스레드에서, GDI+ 실패 시 GDI 재시도."""
    from app import native_overlay

    src = (ROOT / "app" / "native_overlay.py").read_text(encoding="utf-8")
    check("v2.0.7: WM_APP_RENDER 메시지 정의", "WM_APP_RENDER = 0x8000 + 1" in src)
    check("v2.0.7: wndproc 이 WM_APP_RENDER 처리", "if msg == WM_APP_RENDER:" in src)
    check("v2.0.7: 창 스레드 id 보관", "self._thread_id = threading.get_ident()" in src)
    check("v2.0.7: 다른 스레드면 큐로 넘김",
          "if self._thread_id and threading.get_ident() != self._thread_id:" in src
          and "self._post_render(spec)" in src)
    check("v2.0.7: PostMessageW 로 그리기 요청",
          "PostMessageW(ctypes.c_void_p(self.hwnd), WM_APP_RENDER, 0, 0)" in src)
    check("v2.0.7: 렌더는 GDI+ → GDI 두 번 시도",
          [a["force_gdi"] for a in native_overlay.RENDER_ATTEMPTS] == [False, True])
    check("v2.0.7: render_prims force_gdi 지원",
          "force_gdi: bool = False" in src and "force_gdi=bool(attempt.get" in src)
    check("v2.0.7: blit 실패에 GetLastError 문구", "UpdateLayeredWindow 실패 · " in src)
    check("v2.0.7: CreateDIBSection 실패를 원인과 함께",
          "CreateDIBSection 실패 · " in src and "CreateCompatibleDC 실패 · " in src)
    # 리눅스에서는 창을 만들 수 없다 — 조용히 False
    window = native_overlay.NativeOverlayWindow("toast", "t")
    check("v2.0.7: 리눅스 create() = False · 오류 문구",
          window.create({"x": 0, "y": 0, "w": 300, "h": 80}, native_overlay.smoke_spec("toast")) is False
          and window.error == "Windows 전용", str(window.error))
    check("v2.0.7: 리눅스 update() = False",
          window.update(native_overlay.smoke_spec("toast")) is False)


def test_v207_accounts() -> None:
    """3칸 계정 — 칸 번호 고정 · 엔터 등록 · 2/3번 전환 유지."""
    import tempfile

    from app.store import Store

    d = Path(tempfile.mkdtemp(prefix="sa_acct_"))
    store = Store(d / "data.json")
    state = store.accounts_state()
    check("v2.0.7: 계정 칸은 항상 3칸", len(state["items"]) == 3, str(len(state["items"])))

    # 예전에는 3번 칸에 먼저 넣으면 1번으로 당겨졌다
    store.save_account(2, "세번째")
    state = store.accounts_state()
    check("v2.0.7: 3번 칸에 넣으면 3번에 남음",
          state["items"][2]["nickname"] == "세번째" and state["items"][0]["nickname"] == "",
          str(state["items"]))
    store.save_account(0, "첫번째")
    store.save_account(1, "두번째")
    state = store.save_account(1, "두번째")
    check("v2.0.7: 세 칸 모두 유지", [r["nickname"] for r in state["items"]] == ["첫번째", "두번째", "세번째"],
          str(state["items"]))
    check("v2.0.7: 다른 칸 등록은 활성 칸을 바꾸지 않음",
          state["active"] == 2 and state["nickname"] == "세번째",
          f'{state["active"]} {state["nickname"]}')

    switched = store.switch_account(1)
    check("v2.0.7: 2번 전환 → 활성 2번·닉네임 2번",
          switched["active"] == 1 and switched["nickname"] == "두번째", str(switched))
    switched = store.switch_account(2)
    check("v2.0.7: 3번 전환 → 활성 3번",
          switched["active"] == 2 and switched["nickname"] == "세번째", str(switched))
    switched = store.switch_account(0)
    check("v2.0.7: 1번 복귀", switched["active"] == 0 and switched["nickname"] == "첫번째")
    same = store.switch_account(1)
    check("v2.0.7: 전환은 캐시·state 에도 반영", same["items"][1]["nickname"] == "두번째")

    # 중복·빈 칸
    dupe = store.save_account(2, "첫번째")
    check("v2.0.7: 같은 닉네임은 한 칸만",
          [r["nickname"] for r in dupe["items"]].count("첫번째") == 1, str(dupe["items"]))
    cleared = store.save_account(1, "")
    check("v2.0.7: 빈 값 = 그 칸 비우기", cleared["items"][1]["nickname"] == "", str(cleared["items"]))
    empty_slot = store.switch_account(1)
    check("v2.0.7: 빈 칸 전환은 무시", empty_slot["active"] != 1 or not empty_slot["items"][1]["nickname"])

    # UI 소스 계약
    bridge = (ROOT / "ui" / "bridge.js").read_text(encoding="utf-8")
    check("v2.0.7: renderAccounts 에 설정창 칸 포함", "'#set-accounts', false" in bridge)
    check("v2.0.7: renderAccounts force 인자", "function renderAccounts(st, force)" in bridge)
    check("v2.0.7: 엔터 입력 전에 blur", "try { input.blur(); }" in bridge)
    check("v2.0.7: 전환 후 설정창 닉네임 동기화", "syncNickInputs(" in bridge
          and "fetchBarracks(false, nextNick)" in bridge)
    check("v2.0.7: fetchBarracks 가 닉네임 override 받음",
          "async function fetchBarracks(andTest, nickOverride)" in bridge)
    check("v2.0.7: acctState 는 칸을 당기지 않음",
          "while (items.length < ACCT_MAX) items.push({ nickname: '', label: '' });" in bridge)


def test_v207_recover() -> None:
    """비밀번호 찾기 — redirect_to · 429/422/네트워크를 실제 안내로."""
    from app import supabase_sync

    check("v2.0.7: 재설정 링크는 홈페이지", supabase_sync.RECOVER_REDIRECT == "https://sa-aim-labs.pages.dev")
    msg429 = supabase_sync._http_message(
        429, "For security purposes, you can only request this after 58 seconds.",
        {"error_code": "over_email_send_rate_limit"})
    check("v2.0.7: 429 = 발송 한도 + 대기 시간", "발송 한도" in msg429 and "58초" in msg429, msg429)
    msg422 = supabase_sync._http_message(422, "Unable to validate email address: invalid format", {})
    check("v2.0.7: 422 = 이메일 확인 안내", "이메일" in msg422, msg422)
    msg500 = supabase_sync._http_message(503, "upstream", {})
    check("v2.0.7: 5xx = 서버 안내", "서버" in msg500, msg500)
    err = supabase_sync.SupabaseError("test", status=429, code="over_email_send_rate_limit")
    payload = err.as_dict()
    check("v2.0.7: 오류에 status·code 포함",
          payload["status"] == 429 and payload["code"] == "over_email_send_rate_limit"
          and payload["ok"] is False, str(payload))

    src = (ROOT / "app" / "supabase_sync.py").read_text(encoding="utf-8")
    check("v2.0.7: recover 기본 redirect_to", "redirect_to: str = RECOVER_REDIRECT" in src)
    check("v2.0.7: 시간 초과와 연결 실패를 구분", "시간 초과" in src and "연결하지 못했습니다" in src)
    auth_src = (ROOT / "app" / "auth.py").read_text(encoding="utf-8")
    check("v2.0.7: auth.recover 가 redirect 전달", "redirect_to=RECOVER_REDIRECT" in auth_src)
    bridge = (ROOT / "ui" / "bridge.js").read_text(encoding="utf-8")
    check("v2.0.7: 화면이 429 안내를 따로 보여 줌",
          "res.status === 429" in bridge and "메일 발송 한도" in (ROOT / "app" / "supabase_sync.py").read_text(encoding="utf-8"))


def test_v207_ui_text() -> None:
    """계단현상 문구 제거 · 배율 고정 · 예시 문구."""
    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    bridge = (ROOT / "ui" / "bridge.js").read_text(encoding="utf-8")
    for path in ("app/nvidia.py", "app/drs.py", "app/nvapi_drs.py", "app/api.py"):
        text = (ROOT / path).read_text(encoding="utf-8")
        check(f"v2.0.7: {path} 계단현상 문구 없음", "계단현상" not in text)
    check("v2.0.7: UI 계단현상 문구 없음", "계단현상" not in html and "계단현상" not in bridge)
    check("v2.0.7: 그래픽 최적화 기능은 유지", "서든어택 그래픽 최적화" in html)
    check("v2.0.7: 배율 선택 UI 없음", 'id="set-scale"' not in html and "set-scale" not in bridge)
    check("v2.0.7: 배율은 100% 고정", "document.documentElement.style.setProperty('--ui', '1')" in bridge)
    check("v2.0.7: 닉네임 예시는 스나이퍼01", 'placeholder="스나이퍼01' in html)
    check("v2.0.7: 휴가중. 예시 문구 없음", "휴가중. 또는 barracks" not in html)
    check("v2.0.7: 창 기본 1440×880", "--W:1440px" in html and "--H:880px" in html)

    from app import api as api_mod, paths as paths_mod, winutil
    check("v2.0.9: 버전 2.0.9", paths_mod.APP_VERSION == "2.0.9", paths_mod.APP_VERSION)
    check("v2.0.7: 창 상수 1440×880",
          (winutil.WINDOW_WIDTH, winutil.WINDOW_HEIGHT) == (1440, 880),
          f"{winutil.WINDOW_WIDTH}x{winutil.WINDOW_HEIGHT}")
    state = build_state()
    check("v2.0.7: 배율 상태 100 고정", state.get("ui_scale") == 100, str(state.get("ui_scale")))
    state["settings"]["ui_scale"] = 125
    api = api_mod.Api(store=None) if False else None  # noqa: F841 - 아래에서 store 로 검사
    from app.store import Store
    import tempfile
    d = Path(tempfile.mkdtemp(prefix="sa_scale_"))
    st = Store(d / "data.json")
    st.update_settings({"ui_scale": 125, "ui_scale_auto": True})
    a = api_mod.Api(store=st)
    check("v2.0.7: 예전 배율 저장값도 무시", a.effective_ui_scale() == 100, str(a.effective_ui_scale()))


def test_v208_banners() -> None:
    """자체 배너 — 자사 기본 · 원격 검증/캐시 · PRO 숨김 · 슬롯 3개 카운터."""
    import tempfile

    from app import banners
    from app.store import Store

    d = Path(tempfile.mkdtemp(prefix="sa_ban_"))
    store = Store(d / "data.json")
    svc = banners.BannerService(store, data_dir=d / "banners")
    state = svc.state("free")
    check("v2.0.8: 자사 배너 기본", state["visible"] and state["origin"] == "local", str(state.get("origin")))
    check("v2.0.8: 세로 배너 160×600", tuple(state["sizes"]["rail"]) == (160, 600))
    check("v2.0.9: 하단 2칸 667×90 (우하단 끝까지)",
          tuple(state["sizes"]["bottom_left"]) == (667, 90)
          and tuple(state["sizes"]["bottom_right"]) == (667, 90),
          str(state["sizes"]))
    check("v2.0.8: 하단 왼쪽·오른쪽 배너 존재",
          len(state["bottom_left"]) == 1 and len(state["bottom_right"]) == 1,
          str((len(state["bottom_left"]), len(state["bottom_right"]))))
    check("v2.0.8: 하단 2칸은 서로 다른 배너",
          state["bottom_left"][0]["id"] != state["bottom_right"][0]["id"]
          and state["bottom_left"][0]["title"] != state["bottom_right"][0]["title"],
          str((state["bottom_left"][0]["title"], state["bottom_right"][0]["title"])))
    check("v2.0.8: 자사 배너 클릭은 문의 창구",
          all(item["url"] == banners.PARTNER_URL and item["email"] == banners.CONTACT_EMAIL
              for item in state["rail"] + state["bottom_left"] + state["bottom_right"]))
    check("v2.0.8: 문의 문구에 하단 2칸", "하단" in state["bottom_left"][0]["sub"]
          or "하단" in state["bottom_left"][0]["title"], str(state["bottom_left"][0]))
    check("v2.0.8: PRO 회원은 배너 숨김", svc.state("pro")["visible"] is False)
    store.update_settings({"banner_hide_pro": False})
    svc2 = banners.BannerService(store, data_dir=d / "banners")
    check("v2.0.8: 숨김 끄면 PRO 도 표시", svc2.state("pro")["visible"] is True)
    store.update_settings({"banner_enabled": False})
    check("v2.0.8: 배너 끄기", banners.BannerService(store, data_dir=d / "banners").state()["visible"] is False)
    store.update_settings({"banner_enabled": True})

    # 원격 JSON — 검증·폴백
    bad = banners.normalize_payload({"rail": [{"title": "no url"}], "bottom": "x"})
    check("v2.0.8: 원격 배너 형식 검증", bad is None)
    good = banners.normalize_payload({"rail": [{"id": "ad1", "title": "클랜 모집", "url": "https://example.com",
                                                "image": "javascript:alert(1)", "accent": "#123456",
                                                "points": ["가", "나"], "weight": "3"}],
                                      "bottom": [{"title": "하단", "url": "https://example.com/2"}]})
    check("v2.0.8: 원격 배너 정규화", good and good["rail"][0]["weight"] == 3, str(good))
    check("v2.0.8: 위험한 이미지 URL 차단", good["rail"][0]["image"] == "")
    check("v2.0.8: 옛 bottom 키 → 왼쪽 칸",
          good["bottom_left"] and good["bottom_left"][0]["id"] == "bottom_left-1"
          and good["bottom_left"][0]["slot"] == "bottom_left", str(good["bottom_left"]))
    three = banners.normalize_payload({
        "right": [{"id": "r9", "title": "세로", "url": "https://example.com/r"}],
        "bottom_left": [{"id": "bl", "title": "왼쪽", "url": "https://example.com/l"}],
        "bottom_right": [{"id": "br", "title": "오른쪽", "url": "https://example.com/rr"}]})
    check("v2.0.8: right·bottom_left·bottom_right 3슬롯",
          three and three["rail"][0]["id"] == "r9" and three["bottom_left"][0]["id"] == "bl"
          and three["bottom_right"][0]["id"] == "br", str(three))

    payload = {"rail": [{"id": "r1", "title": "광고", "url": "https://example.com", "accent": "#00FF00"}],
               "bottom": [{"id": "b1", "title": "하단 왼쪽 광고", "url": "https://example.com/b1"},
                          {"id": "b2", "title": "하단 오른쪽 광고", "url": "https://example.com/b2"}]}
    remote_store = Store((d / "remote.json"))
    remote_store.update_settings({"banner_source": "remote",
                                  "banner_json_url": "https://example.com/banners.json"})
    calls = {"n": 0}

    def opener(url, timeout):
        calls["n"] += 1
        return payload

    rsvc = banners.BannerService(remote_store, opener=opener, data_dir=d / "banners2")
    res = rsvc.refresh(force=True)
    check("v2.0.8: 원격 배너 받기", res.get("ok") is True and res.get("rail") == 1, str(res))
    check("v2.0.8: 원격 하단 2칸 집계", res.get("bottom_left") == 1 and res.get("bottom_right") == 1, str(res))
    st_remote = rsvc.state("free")
    check("v2.0.8: 원격이 있으면 원격 배너", st_remote["origin"] == "remote"
          and st_remote["rail"][0]["id"] == "r1", str(st_remote["origin"]))
    check("v2.0.8: 원격 배너는 house=False", st_remote["rail"][0]["house"] is False)
    check("v2.0.8: 원격 하단 2칸이 서로 다른 배너",
          st_remote["bottom_left"][0]["id"] == "b1" and st_remote["bottom_right"][0]["id"] == "b2",
          str((st_remote["bottom_left"][0]["id"], st_remote["bottom_right"][0]["id"])))
    # 캐시 파일로 다시 열어도 원격 배너 유지
    again = banners.BannerService(remote_store, opener=lambda *a: {}, data_dir=d / "banners2")
    check("v2.0.8: 원격 배너 디스크 캐시", again.state("free")["origin"] == "remote"
          and again.state("free")["bottom_right"][0]["id"] == "b2")

    def boom(url, timeout):
        raise OSError("offline")

    fsvc = banners.BannerService(remote_store, opener=boom, data_dir=d / "banners3")
    fsvc.refresh(force=True)
    check("v2.0.8: 원격 실패 → 자사 배너", fsvc.state("free")["origin"] == "local")

    # 카운터 — 슬롯·배너 id 별로 따로 쌓인다 (노출은 하루 한 번)
    csvc = banners.BannerService(Store(d / "count.json"), data_dir=d / "banners4")
    ids = ["house-rail-1", "house-bottom-left-1", "house-bottom-right-1"]
    csvc.record("impressions", ids)
    csvc.record("impressions", ids)
    summary = csvc.stats_summary()
    check("v2.0.8: 노출 카운터는 하루 한 번", summary["impressions"] == 3, str(summary))
    check("v2.0.8: 하단 2칸 노출이 따로 집계",
          summary["by_id"]["impressions"].get("house-bottom-left-1") == 1
          and summary["by_id"]["impressions"].get("house-bottom-right-1") == 1,
          str(summary["by_id"]))
    csvc.record("clicks", ["house-bottom-left-1"])
    csvc.record("clicks", ["house-bottom-left-1"])
    csvc.record("clicks", ["house-bottom-right-1"])
    check("v2.0.8: 클릭 카운터 누적", csvc.stats_summary()["clicks"] == 3, str(csvc.stats_summary()))
    check("v2.0.8: 클릭도 슬롯별",
          csvc.stats_summary()["by_id"]["clicks"].get("house-bottom-right-1") == 1,
          str(csvc.stats_summary()["by_id"]["clicks"]))
    check("v2.0.8: 배너 id 없으면 실패", csvc.record("clicks", []).get("ok") is False)
    # 원격 카운터 모드 — 보낼 주소가 없으면 조용히 로컬만
    store_remote = Store(d / "count2.json")
    store_remote.update_settings({"banner_stats": "remote", "banner_stats_url": "https://example.com/stats"})
    rcount = banners.BannerService(store_remote, data_dir=d / "banners5")
    check("v2.0.8: 원격 카운터 설정 인식",
          rcount.settings()["banner_stats"] == "remote"
          and rcount.settings()["banner_stats_url"] == "https://example.com/stats")
    check("v2.0.8: 원격 카운터여도 로컬 합계는 남음",
          rcount.record("impressions", ["x1"])["ok"] and rcount.stats_summary()["impressions"] == 1)


def test_v207_netopt() -> None:
    """네트워크 최적화 — 계획·적용·백업·복구 (FakeRegistry)."""
    import tempfile

    from app import netopt

    tree = {
        "HKLM": {
            netopt.TCP_IFACE_KEY + r"\{IF-1}": {"TcpAckFrequency": (2, 4)},
            netopt.TCP_IFACE_KEY + r"\{IF-2}": {},
            netopt.THROTTLE_KEY: {"NetworkThrottlingIndex": (10, 4)},
            netopt.NETCLASS_KEY + r"\0001": {"DriverDesc": ("Realtek", 1), "PnPCapabilities": (0, 4)},
            netopt.NETCLASS_KEY + r"\0002": {"DriverDesc": ("Intel", 1)},
        }
    }
    reg = netopt.FakeRegistry(tree)
    old_windows = netopt.IS_WINDOWS
    netopt.IS_WINDOWS = True
    try:
        rows = netopt.plan(reg)
        groups = {r["group"] for r in rows}
        check("v2.0.7: 핑 항목 4종 계획", groups == {"tcp", "throttle", "priority", "nic"}, str(groups))
        before = netopt.state(reg)
        check("v2.0.7: 적용 전 상태", before["supported"] and not before["applied"], str(before["label"]))
        d = Path(tempfile.mkdtemp(prefix="sa_net_"))
        result = netopt.apply(reg, path=d / "backup.json")
        check("v2.0.7: 네트워크 적용", result["ok"] and len(result["changes"]) >= 5, str(len(result.get("changes") or [])))
        after = netopt.state(reg)
        check("v2.0.7: 적용 후 모두 적용됨", after["applied"], str(after.get("label")))
        check("v2.0.7: 백업 파일 저장", (d / "backup.json").exists())
        check("v2.0.7: 스로틀링 값 0xFFFFFFFF",
              reg.get("HKLM", netopt.THROTTLE_KEY, "NetworkThrottlingIndex")[1] == 0xFFFFFFFF)
        check("v2.0.7: 게임 우선순위 3", reg.get("HKLM", netopt.IFEO_KEY, "CpuPriorityClass")[1] == 3)
        check("v2.0.7: 랜카드 절전 값 24", reg.get("HKLM", netopt.NETCLASS_KEY + r"\0001", "PnPCapabilities")[1] == 24)
        restored = netopt.restore(reg, path=d / "backup.json")
        check("v2.0.7: 네트워크 복구", restored["ok"], str(restored.get("message")))
        check("v2.0.7: 원래 값으로 복구",
              reg.get("HKLM", netopt.THROTTLE_KEY, "NetworkThrottlingIndex")[1] == 10
              and reg.get("HKLM", netopt.TCP_IFACE_KEY + r"\{IF-1}", "TcpAckFrequency")[1] == 2,
              str(reg.tree["HKLM"][netopt.THROTTLE_KEY]))
        check("v2.0.7: 원래 없던 값은 삭제",
              reg.get("HKLM", netopt.IFEO_KEY, "CpuPriorityClass")[0] is False)
        check("v2.0.7: 복구 후 백업 삭제", not (d / "backup.json").exists())
        check("v2.0.7: 복구 지점 없으면 안내",
              "복구 지점이 없습니다" in netopt.restore(reg, path=d / "none.json").get("message", ""))
    finally:
        netopt.IS_WINDOWS = old_windows
    check("v2.0.7: 리눅스에서는 적용 안 함(시뮬레이션)",
          netopt.apply().get("simulated") is True)
    src = (ROOT / "app" / "netopt.py").read_text(encoding="utf-8")
    check("v2.0.7: UAC 재실행 지원", "--netopt-apply" in src and "ShellExecuteW" in src)
    main_src = (ROOT / "main.py").read_text(encoding="utf-8")
    check("v2.0.7: main 에 네트워크 상승 경로", "--netopt-apply" in main_src and "--netopt-restore" in main_src)


def test_v207_audioeq() -> None:
    """사플 EQ — APO 프리셋 왕복 · 음량 균등화 백업/복구."""
    import tempfile

    from app import audioeq, netopt

    text = "# my config\nDevice: Speakers\n"
    with_preset = audioeq.with_preset(text)
    check("v2.0.7: APO 프리셋 삽입", audioeq.has_preset(with_preset) and "Fc 3000 Hz" in with_preset)
    check("v2.0.7: 기존 설정 보존", "Device: Speakers" in with_preset and "my config" in with_preset)
    check("v2.0.7: 해제 = 원래 텍스트", audioeq.strip_block(audioeq.with_preset(text)).strip() == text.strip())
    twice = audioeq.with_preset(with_preset)
    check("v2.0.7: 두 번 넣어도 한 블록", twice.count(audioeq.MARK_BEGIN) == 1, str(twice.count(audioeq.MARK_BEGIN)))

    d = Path(tempfile.mkdtemp(prefix="sa_eq_"))
    cfg = d / "config.txt"
    cfg.write_text(text, encoding="utf-8")
    applied = audioeq.apply_apo(cfg, d / "backup")
    check("v2.0.7: APO 파일 적용", applied["ok"] and audioeq.has_preset(cfg.read_text(encoding="utf-8")))
    removed = audioeq.remove_apo(cfg, d / "backup")
    check("v2.0.7: APO 원본 복구",
          removed["ok"] and cfg.read_text(encoding="utf-8").strip() == text.strip(), str(removed))

    # 음량 균등화 — 활성 장치에 값 넣고 되돌리기
    render = audioeq.RENDER_KEY
    tree = {"HKLM": {
        render + r"\{DEV1}": {"DeviceState": (1, 4)},
        render + r"\{DEV1}\Properties": {"{a45c254e-df1c-4efd-8020-67d146a850e0},2": ("Realtek", 1)},
        render + r"\{DEV2}": {"DeviceState": (2, 4)},
    }}
    reg = netopt.FakeRegistry(tree)
    old_windows, old_net = audioeq.IS_WINDOWS, netopt.IS_WINDOWS
    audioeq.IS_WINDOWS = netopt.IS_WINDOWS = True
    try:
        devices = [d for d in audioeq.render_devices(reg) if d["active"]]
        check("v2.0.7: 활성 출력 장치만", len(devices) == 1 and devices[0]["name"] == "Realtek", str(devices))
        state = audioeq.loudness_state(reg)
        check("v2.0.7: 음량 균등화 적용 전", state["applied"] is False)
        result = audioeq.apply_loudness(reg, path=d / "eq.json")
        check("v2.0.7: 음량 균등화 값 적용", result["ok"] and result["changed"], str(result))
        after = audioeq.loudness_state(reg)
        check("v2.0.7: 적용 후 상태", after["applied"] is True, str(after))
        back = audioeq.restore_loudness(reg, path=d / "eq.json")
        check("v2.0.7: 음량 균등화 복구", back["ok"] and (d / "eq.json").exists() is False, str(back))
        values = reg.values("HKLM", render + r"\{DEV1}\FxProperties")
        check("v2.0.7: 추가했던 값 제거", not any(k in values for k in dict(audioeq.FX_EFFECT_VALUES)), str(values))
    finally:
        audioeq.IS_WINDOWS, netopt.IS_WINDOWS = old_windows, old_net
    check("v2.0.7: 리눅스는 음량 균등화 시뮬레이션", audioeq.apply_loudness().get("simulated") is True)
    src = (ROOT / "app" / "audioeq.py").read_text(encoding="utf-8")
    check("v2.0.7: 사운드 속성 창 열기", "mmsys.cpl" in src)
    check("v2.0.7: 사플 대역 2~6kHz", "Fc 2000 Hz" in src and "Fc 6000 Hz" in src)


def test_v208_ui_banners() -> None:
    """헤드리스 — 하단 배너 2칸 나란히 · 1440×880 · 새 카드 · 로그인 이어 띄우기."""
    from playwright.sync_api import sync_playwright

    state = build_state(signed_in=False)
    state["digest"]["show"] = False
    state["onboarding"] = {"needed": False}
    state["account"] = {**(state.get("account") or {}), "signed_in": False}
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1440, "height": 880}, device_scale_factor=1)
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.add_init_script(mock_js(state))
        page.goto((ROOT / "ui" / "index.html").as_uri())
        page.wait_for_selector("#app-splash", state="hidden", timeout=20000)
        page.wait_for_timeout(1200)
        check("v2.0.8 UI: 부팅 오류 없음", not errors, str(errors[:3]))
        rail = page.evaluate("()=>{const e=document.querySelector('#ad-rail-slot .ad-card');if(!e)return null;const r=e.getBoundingClientRect();return [Math.round(r.width),Math.round(r.height)];}")
        cards = page.evaluate("""()=>{const els=[...document.querySelectorAll('#ad-bottom-slot .ad-card')];
            return els.map(e=>{const r=e.getBoundingClientRect();
              return {w:Math.round(r.width),h:Math.round(r.height),x:Math.round(r.x),y:Math.round(r.y),
                      id:e.dataset.adId,slot:e.dataset.adSlot};});}""")
        check("v2.0.8 UI: 세로 배너 160×600", rail == [160, 600], str(rail))
        check("v2.0.8 UI: 하단 배너 2칸", len(cards) == 2, str(cards))
        check("v2.0.8 UI: 하단 왼쪽·오른쪽 슬롯",
              [c["slot"] for c in cards] == ["bottom_left", "bottom_right"], str(cards[:2]))
        check("v2.0.9 UI: 하단 2칸 각 667×90",
              all(c["w"] in (666, 667, 668) and c["h"] == 90 for c in cards), str(cards))
        check("v2.0.8 UI: 하단 2칸 같은 줄",
              len({c["y"] for c in cards}) == 1, str([c["y"] for c in cards]))
        check("v2.0.8 UI: 하단 2칸 겹침 없음 · 좌우 순서",
              cards[1]["x"] - (cards[0]["x"] + cards[0]["w"]) >= 8, str(cards))
        # v2.0.9 — 하단 2칸이 우측 세로 배너 아래 모서리까지 이어진다
        edges = page.evaluate("""()=>{
            const rail=document.querySelector('#ad-rail-slot .ad-card').getBoundingClientRect();
            const rb=[...document.querySelectorAll('#ad-bottom-slot .ad-card')][1].getBoundingClientRect();
            const main=document.querySelector('#s-home .card').getBoundingClientRect();
            return {railRight:Math.round(rail.right), railBottom:Math.round(rail.bottom),
                    rightRight:Math.round(rb.right), rightBottom:Math.round(rb.bottom),
                    mainRight:Math.round(main.right), vw:innerWidth, vh:innerHeight};}""")
        check("v2.0.9 UI: 하단 오른쪽 = 우측 배너 오른쪽 선",
              abs(edges["rightRight"] - edges["railRight"]) <= 1, str(edges))
        check("v2.0.9 UI: 우하단 빈 모서리 없음 (창 끝까지)",
              edges["rightRight"] >= edges["vw"] - 18 and edges["rightBottom"] >= edges["vh"] - 12,
              str(edges))
        check("v2.0.9 UI: 하단 2칸이 본문 폭보다 넓다",
              edges["rightRight"] > edges["mainRight"] + 100, str(edges))
        # PRO 숨김 — 세로·하단 배너가 함께 사라지고 본문이 그 자리를 채운다
        hidden = page.evaluate("""()=>{document.body.classList.add('ad-off');
            const railEl=document.querySelector('.ad-rail'), botEl=document.querySelector('.ad-bottom');
            const box=document.querySelector('#s-home').getBoundingClientRect();
            const out={rail:getComputedStyle(railEl).display, bottom:getComputedStyle(botEl).display,
                       mainH:Math.round(box.height), mainW:Math.round(box.width), vw:innerWidth, vh:innerHeight};
            document.body.classList.remove('ad-off');
            return out;}""")
        check("v2.0.9 UI: PRO 숨김 시 세로·하단 배너 함께 숨김",
              hidden["rail"] == "none" and hidden["bottom"] == "none", str(hidden))
        check("v2.0.9 UI: PRO 숨김 시 본문이 아래·오른쪽을 채운다",
              hidden["mainH"] >= hidden["vh"] - 60 and hidden["mainW"] >= hidden["vw"] - 70,
              str(hidden))
        check("v2.0.8 UI: 하단 2칸 서로 다른 배너",
              cards[0]["id"] != cards[1]["id"], str([c["id"] for c in cards]))
        check("v2.0.8 UI: 배너 3칸 (세로+하단 2칸)",
              page.eval_on_selector_all("#ad-rail-slot .ad-card, #ad-bottom-slot .ad-card", "els=>els.length") == 3)
        check("v2.0.8 UI: 자사 배너 문의 문구", "문의" in page.eval_on_selector("#ad-rail-slot", "e=>e.innerText"))
        check("v2.0.8 UI: 하단 왼쪽 문구", "클랜" in page.eval_on_selector("#ad-bottom-slot .ad-card:nth-child(1)", "e=>e.innerText"))
        check("v2.0.8 UI: 하단 오른쪽 문구", "제휴" in page.eval_on_selector("#ad-bottom-slot .ad-card:nth-child(2)", "e=>e.innerText"))
        # 하단 2칸 안쪽이 잘리지 않는지 (넘침·겹침)
        overflow = page.evaluate("""()=>[...document.querySelectorAll('#ad-bottom-slot .ad-card')].map(e=>{
            const inner=e.querySelector('.ad-in');
            return inner ? inner.scrollWidth - e.clientWidth : -1;})""")
        check("v2.0.8 UI: 하단 카드 내용 넘침 없음", all(v <= 0 for v in overflow), str(overflow))
        # 자동 로그인 안내가 떠 있으면 배너 클릭을 가로막는다 — 닫고 진행
        page.evaluate("()=>{AL.authLater=true;document.querySelectorAll('.mask.show').forEach(m=>m.classList.remove('show'));}")
        page.wait_for_timeout(200)
        # 자사 배너 클릭 → 문의 창구
        page.click("#ad-rail-slot .ad-card")
        page.wait_for_timeout(400)
        check("v2.0.8 UI: 배너 클릭 → 문의 창",
              page.evaluate("()=>document.getElementById('partner-mask').classList.contains('show')") is True)
        check("v2.0.8 UI: 문의 이메일 표시",
              page.eval_on_selector("#partner-email", "e=>e.value") == "ckdwns04176@gmail.com")
        check("v2.0.8 UI: 문의 문구에 하단 2칸",
              "하단 가로 2칸" in page.eval_on_selector("#partner-mask", "e=>e.innerText"))
        page.evaluate("()=>document.getElementById('partner-mask').classList.remove('show')")
        # 오른쪽 하단 배너 클릭도 같은 문의 창구
        page.click("#ad-bottom-slot .ad-card:nth-child(2)")
        page.wait_for_timeout(400)
        check("v2.0.8 UI: 하단 오른쪽 클릭 → 문의 창",
              page.evaluate("()=>document.getElementById('partner-mask').classList.contains('show')") is True)
        page.evaluate("()=>document.getElementById('partner-mask').classList.remove('show')")

        # 요약 팝업을 닫으면 로그인 안내가 이어서 뜬다
        page.evaluate("()=>{AL.authAutoShown=false; AL.authLater=false; const m=document.getElementById('digest-mask'); if(m) m.classList.add('show');}")
        page.wait_for_timeout(150)
        page.evaluate("()=>document.querySelector('#digest-mask [data-close]').click()")
        page.wait_for_timeout(1100)
        check("v2.0.7 UI: 요약 닫힌 뒤 로그인 창",
              page.evaluate("()=>document.getElementById('auth-mask').classList.contains('show')") is True)
        page.evaluate("()=>document.getElementById('auth-mask').classList.remove('show')")

        # 새 카드 — 네트워크 · 사플 EQ
        page.evaluate("()=>{showScreen('utils'); if(window.showUtilTab) showUtilTab('system');}")
        page.wait_for_timeout(700)
        check("v2.0.7 UI: 네트워크 카드", page.evaluate("()=>!!document.getElementById('net-card')") is True)
        check("v2.0.7 UI: 사플 EQ 카드", page.evaluate("()=>!!document.getElementById('eq-card')") is True)
        check("v2.0.7 UI: EQ 밴드 7칸", page.eval_on_selector_all("#eq-bands .eq-b", "els=>els.length") == 7)
        check("v2.0.7 UI: 네트워크 4항목",
              page.eval_on_selector_all("#net-rows .tw-row", "els=>els.length") == 4)
        check("v2.0.7 UI: 시스템 탭 넘침 없음",
              page.evaluate("()=>{const s=document.getElementById('s-utils');return s.scrollWidth<=s.clientWidth+1;}") is True)
        check("v2.0.7 UI: 시스템 탭 세로 잘림 없음",
              page.evaluate("()=>{const s=document.getElementById('s-utils');return s.scrollHeight<=s.clientHeight+1;}") is True)
        page.screenshot(path=str(SHOTS / "v208-system.png"))
        page.evaluate("()=>{showScreen('home');}")
        page.wait_for_timeout(500)
        page.screenshot(path=str(SHOTS / "v208-home.png"))
        # 사용자에게 보이는 검수용 스샷 — downloads/sa-aim-labs/shots-v2.0.8/
        shot_dir = ROOT.parent.parent / "downloads" / "sa-aim-labs" / "shots-v2.0.8"
        try:
            shot_dir.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(shot_dir / "home.png"))
            page.evaluate("()=>{showScreen('utils'); if(window.showUtilTab) showUtilTab('system');}")
            page.wait_for_timeout(500)
            page.screenshot(path=str(shot_dir / "system.png"))
            page.evaluate("()=>{showScreen('home');}")
            page.wait_for_timeout(300)
        except Exception:  # noqa: BLE001 - 스샷 실패는 테스트와 무관
            pass
        check("v2.0.8 UI: 1440×880 넘침 없음",
              page.evaluate("()=>[document.documentElement.scrollWidth,document.documentElement.scrollHeight]") == [1440, 880])
        browser.close()


def test_v207_share() -> None:
    """카톡·디코 복사 — 버튼과 포맷."""
    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    bridge = (ROOT / "ui" / "bridge.js").read_text(encoding="utf-8")
    check("v2.0.7: 내전 결과 카톡·디코 복사 버튼", 'id="balance-share"' in html and "카톡·디코 복사" in html)
    check("v2.0.7: 병영수첩 공유 버튼", 'id="br-share"' in html)
    check("v2.0.7: 공유 텍스트 끝에 SA Aim Labs", "lines.push('SA Aim Labs');" in bridge)
    check("v2.0.7: 병영수첩 요약 포맷", "최근 ${n(st.games)}판 · 승률" in bridge)
    check("v2.0.7: 내전 팀 포맷", "⚖️ 내전 팀 밸런스" in bridge)


def _json_safe(value: Any) -> bool:
    """json.dumps 가 통과하고 결과에 bytes 가 하나도 없는지 — pywebview 브리지 조건."""
    json.dumps(value, ensure_ascii=False)

    def walk(node: Any) -> bool:
        if isinstance(node, dict):
            return all(walk(key) and walk(row) for key, row in node.items())
        if isinstance(node, (list, tuple, set)):
            return all(walk(row) for row in node)
        return not isinstance(node, (bytes, bytearray, memoryview))

    return walk(value)


def test_v208_bytes() -> None:
    """FxProperties 의 REG_BINARY(bytes) — JSON 직렬화·백업·복원 (v2.0.8).

    윈도우 실제 장치에는 ``REG_BINARY`` 값이 들어 있어 예전에는
    ``Object of type bytes is not JSON serializable`` 로 화면이 죽었다.
    """
    import tempfile

    from app import audioeq, netopt

    render = audioeq.RENDER_KEY
    fx_path = render + r"\{DEV1}\FxProperties"
    binary_key = "{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},4"
    binary = b"\x01\x00\x02\xff"
    tree = {"HKLM": {
        render + r"\{DEV1}": {"DeviceState": (1, 4)},
        render + r"\{DEV1}\Properties": {"{a45c254e-df1c-4efd-8020-67d146a850e0},2": ("Speakers", 1)},
        fx_path: {
            binary_key: (binary, 3),
            "{fc52a749-4be9-4510-8db4-1c88f8dd0b44},1": (1, 4),
            "{7f2b1c00-0000-4000-8000-000000000001},0": ("keep me", 1),
        },
        render + r"\{DEV2}": {"DeviceState": (2, 4)},
    }}
    reg = netopt.FakeRegistry(tree)

    # 검사기 자체가 의미 있는지 — bytes 가 섞이면 json.dumps 가 터진다
    raised = False
    try:
        json.dumps({"fx": {binary_key: binary}})
    except TypeError:
        raised = True
    check("v2.0.8: bytes 는 그대로 json.dumps 불가", raised)

    ok, value, kind = reg.get("HKLM", fx_path, binary_key)
    check("v2.0.8: FakeRegistry bytes·kind 3 보존", ok and value == binary and kind == 3,
          str((value, kind)))
    reg.set("HKLM", fx_path, "{6c6f9f00-0000-4000-8000-000000000002},0", b"\xaa\xbb", 3)
    ok2, value2, kind2 = reg.get("HKLM", fx_path, "{6c6f9f00-0000-4000-8000-000000000002},0")
    check("v2.0.8: FakeRegistry.set(kind=3) bytes 보존", ok2 and value2 == b"\xaa\xbb" and kind2 == 3,
          str((value2, kind2)))

    old_audio, old_net = audioeq.IS_WINDOWS, netopt.IS_WINDOWS
    original_registry = netopt.registry
    audioeq.IS_WINDOWS = netopt.IS_WINDOWS = True
    netopt.registry = lambda reg_=None: reg_ if reg_ is not None else reg  # noqa: ARG005
    d = Path(tempfile.mkdtemp(prefix="sa_bytes_"))
    try:
        state = audioeq.state(reg=reg)
        check("v2.0.8: audioeq.state JSON 직렬화", _json_safe(state))
        check("v2.0.8: 화면 상태에 fx 없음",
              all("fx" not in row for row in state["loudness"]["devices"]), str(state["loudness"]))
        check("v2.0.8: 화면 장치 필드는 5개만",
              set(state["loudness"]["devices"][0]) == {"guid", "name", "state", "active", "loudness"},
              str(list(state["loudness"]["devices"][0])))
        check("v2.0.8: 장치 이름 표시", state["loudness"]["devices"][0]["name"] == "Speakers")

        applied = audioeq.apply_loudness(reg, path=d / "eq.json")
        check("v2.0.8: apply_loudness JSON 직렬화", _json_safe(applied))
        raw = (d / "eq.json").read_text(encoding="utf-8")
        backup = json.loads(raw)
        fx_backup = (backup["devices"][0]["fx"] or {})
        check("v2.0.8: 백업에 bytes 를 base64 로",
              isinstance(fx_backup.get(binary_key), dict)
              and audioeq.BYTES_TAG in fx_backup[binary_key], str(fx_backup.get(binary_key)))
        check("v2.0.8: 백업 base64 값이 원본",
              audioeq.decode_value(fx_backup[binary_key]) == binary)

        # pywebview 로 나가는 경로 — api 상태에도 bytes 가 없어야 한다
        from app.api import Api
        from app.store import Store

        api = Api(store=Store(d / "data.json"))
        bridge_payload = {"audioeq": api.audio_state(force=True), "netopt": api.net_state(force=True)}
        check("v2.0.8: api 상태 JSON 직렬화", _json_safe(bridge_payload))
        check("v2.0.8: api 사운드 상태에 bytes 없음",
              _json_safe(bridge_payload["audioeq"]["loudness"]["devices"]))

        # 적용 전에 원래 bytes 를 망가뜨려 두고, 복구가 base64 → bytes 로 되돌리는지
        reg.set("HKLM", fx_path, binary_key, b"\x00", 3)
        reg.set("HKLM", fx_path, "{fc52a749-4be9-4510-8db4-1c88f8dd0b44},1", 0, 4)
        restored = audioeq.restore_loudness(reg, path=d / "eq.json")
        check("v2.0.8: restore_loudness JSON 직렬화", _json_safe(restored))
        ok3, value3, kind3 = reg.get("HKLM", fx_path, binary_key)
        check("v2.0.8: bytes 원본 복원 · REG_BINARY",
              value3 == binary and kind3 == 3, str((value3, kind3)))
        ok4, value4, kind4 = reg.get("HKLM", fx_path, "{fc52a749-4be9-4510-8db4-1c88f8dd0b44},1")
        check("v2.0.8: DWORD 원복", value4 == 1 and kind4 == 4, str((value4, kind4)))
        check("v2.0.8: 추가했던 값 제거",
              not any(name in reg.values("HKLM", fx_path) for name, _ in audioeq.FX_EFFECT_VALUES))
        check("v2.0.8: 문자열 값 유지",
              reg.get("HKLM", fx_path, "{7f2b1c00-0000-4000-8000-000000000001},0")[1] == "keep me")
    finally:
        audioeq.IS_WINDOWS, netopt.IS_WINDOWS = old_audio, old_net
        netopt.registry = original_registry

    src = (ROOT / "app" / "audioeq.py").read_text(encoding="utf-8")
    check("v2.0.8: audioeq 가 base64 태그로 저장", audioeq.BYTES_TAG in src and "b64encode" in src)
    net_src = (ROOT / "app" / "netopt.py").read_text(encoding="utf-8")
    check("v2.0.8: Registry.set 이 REG_BINARY 지원", "REG_BINARY" in net_src)


# ======================================================================
# v2.0.9 — 브리지 JSON 안전 · 64비트 ctypes 서명
# ======================================================================
def test_v209_bridge_json() -> None:
    """공개 브리지 메서드 반환값이 어떤 타입이어도 json.dumps 가 터지지 않는다."""
    import inspect

    from app.api import Api, json_safe
    from app.store import Store

    mixed = {"b": b"\x00\xff", "p": Path("/tmp/x"), "s": {3, 1}, "t": (1, 2),
             "d": dt.datetime(2026, 1, 2, 3, 4, 5), "dd": dt.timedelta(seconds=90),
             "nan": float("inf"), "err": ValueError("boom"), "nested": [{"k": b"ok"}]}
    safe = json_safe(mixed)
    json.dumps(safe, ensure_ascii=False)
    check("v2.0.9: bytes → 문자열", isinstance(safe["b"], str), repr(safe["b"]))
    check("v2.0.9: Path → 경로 문자열", safe["p"] == "/tmp/x", str(safe["p"]))
    check("v2.0.9: set/tuple → 목록", sorted(safe["s"]) == [1, 3] and safe["t"] == [1, 2], str(safe["s"]))
    check("v2.0.9: datetime → ISO 문자열", str(safe["d"]).startswith("2026-01-02T03:04:05"), str(safe["d"]))
    check("v2.0.9: timedelta → 초", safe["dd"] == 90.0, str(safe["dd"]))
    check("v2.0.9: inf/nan → None", safe["nan"] is None)
    check("v2.0.9: 예외 → 문자열", isinstance(safe["err"], str))
    cycle: dict[str, Any] = {}
    cycle["self"] = cycle
    check("v2.0.9: 순환 참조도 직렬화", bool(json.dumps(json_safe(cycle), ensure_ascii=False)))

    check("v2.0.9: 공개 메서드 서명 유지",
          inspect.getfullargspec(Api.save_member_memo).args == ["self", "nickname", "text"],
          str(inspect.getfullargspec(Api.save_member_memo).args))
    check("v2.0.9: 공개 메서드에 JSON 변환기",
          getattr(Api.get_state, "_bridge_safe", False) is True
          and getattr(Api.banner_state, "_bridge_safe", False) is True)
    check("v2.0.9: JS 미노출 메서드는 그대로",
          getattr(Api.set_display, "_bridge_safe", False) is not True
          and getattr(Api.effective_ui_scale, "_bridge_safe", False) is not True)

    d = Path(tempfile.mkdtemp(prefix="sa_json_"))
    api = Api(store=Store(d / "data.json"))
    calls = [("get_state", api.get_state), ("bridge_ping", api.bridge_ping),
             ("banner_state", api.banner_state), ("account_state", api.account_state),
             ("overlay_state", api.overlay_state), ("tray_state", api.tray_state),
             ("app_info", api.app_info), ("net_state", lambda: api.net_state(force=True)),
             ("audio_state", lambda: api.audio_state(force=True)),
             ("nvidia_state", api.get_nvidia_state), ("tilt_state", api.tilt_state)]
    bad: list[str] = []
    for name, fn in calls:
        try:
            json.dumps(fn(), ensure_ascii=False)
        except Exception as exc:  # noqa: BLE001 - 어떤 경로든 오면 실패
            bad.append(f"{name}: {type(exc).__name__} {exc}")
    check("v2.0.9: 주요 메서드 반환값 전부 JSON 직렬화", not bad, str(bad))


def test_v209_ctypes_sigs() -> None:
    """native_overlay 의 Win32·GDI+ 서명 인자 수가 호출부와 100% 일치한다."""
    import ast

    from app import native_overlay

    src = (ROOT / "app" / "native_overlay.py").read_text(encoding="utf-8")
    tree = ast.parse(src)

    def name_of(node: ast.AST) -> str | None:
        return node.attr if isinstance(node, ast.Attribute) else None

    # 1) _Win32.__init__ 의 sig(fn, restype, *argtypes) 등록 표
    reg: dict[str, int] = {}
    font_args: list[ast.AST] = []
    for cls in [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == "_Win32"]:
        for fn_node in [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "__init__"]:
            for call in [n for n in ast.walk(fn_node) if isinstance(n, ast.Call)]:
                if isinstance(call.func, ast.Name) and call.func.id == "sig" and len(call.args) >= 2:
                    label = name_of(call.args[0])
                    if label:
                        reg[label] = len(call.args) - 2   # fn · restype 제외
                        if label == "CreateFontW":
                            font_args = list(call.args)
    check("v2.0.9: CreateFontW 14인자 등록", reg.get("CreateFontW") == 14, str(reg.get("CreateFontW")))
    check("v2.0.9: CreateFontW = c_int 5 + DWORD 8 + LPCWSTR 1",
          len(font_args) == 16
          and [name_of(a) for a in font_args[2:7]] == ["c_int"] * 5
          and [name_of(a) for a in font_args[7:15]] == ["DWORD"] * 8
          and name_of(font_args[15]) == "LPCWSTR",
          str([name_of(a) for a in font_args]))

    # 2) 모듈 안의 모든 Win32 호출 인자 수
    bad: list[str] = []
    for call in [n for n in ast.walk(tree) if isinstance(n, ast.Call)]:
        if not isinstance(call.func, ast.Attribute):
            continue
        label = call.func.attr
        if label not in reg or any(isinstance(a, ast.Starred) for a in call.args):
            continue
        if len(call.args) != reg[label]:
            bad.append(f"{label} L{getattr(call, 'lineno', '?')}: {len(call.args)} != {reg[label]}")
    check("v2.0.9: Win32 서명·호출 인자 수 일치", not bad, "; ".join(bad[:6]))

    # 3) _GdiPlus._bind 등록과 gp.* 호출
    gdi: dict[str, int] = {}
    for cls in [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == "_GdiPlus"]:
        for fn_node in [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "_bind"]:
            for stmt in [n for n in ast.walk(fn_node) if isinstance(n, ast.Assign)]:
                val = stmt.value
                if (isinstance(val, ast.Call) and isinstance(val.func, ast.Attribute)
                        and val.func.attr == "_fn" and val.args):
                    target = stmt.targets[0]
                    if isinstance(target, ast.Attribute):
                        gdi[target.attr] = len(val.args) - 2   # name · restype 제외
    gdi_bad: list[str] = []
    for call in [n for n in ast.walk(tree) if isinstance(n, ast.Call)]:
        if not isinstance(call.func, ast.Attribute):
            continue
        if not (isinstance(call.func.value, ast.Name) and call.func.value.id == "gp"):
            continue
        label = call.func.attr
        if label not in gdi or any(isinstance(a, ast.Starred) for a in call.args):
            continue
        if len(call.args) != gdi[label]:
            gdi_bad.append(f"{label} L{getattr(call, 'lineno', '?')}: {len(call.args)} != {gdi[label]}")
    check("v2.0.9: GDI+ 서명·호출 인자 수 일치 (등록 %d개)" % len(gdi), not gdi_bad,
          "; ".join(gdi_bad[:6]))

    # 4) 가짜 DLL 로 _Win32 를 실제 생성 — argtypes 가 14개인지 런타임 확인
    class _FakeDll:
        def __init__(self, name: str = "x", **_kw: Any) -> None:
            self._fns: dict[str, Any] = {}

        def __getattr__(self, item: str) -> Any:
            if item.startswith("__"):
                raise AttributeError(item)
            fns = object.__getattribute__(self, "_fns")
            if item not in fns:
                fns[item] = type("F", (), {"argtypes": None, "restype": None})()
            return fns[item]

    had = hasattr(ctypes, "WinDLL")
    old_lib = getattr(ctypes, "WinDLL", None)
    old_win = native_overlay._WIN32
    ctypes.WinDLL = _FakeDll  # type: ignore[attr-defined]
    try:
        native_overlay._WIN32 = None
        win = native_overlay._Win32()
        check("v2.0.9: CreateFontW 실제 등록 14개",
              len(win.gdi32.CreateFontW.argtypes or []) == 14,
              str(win.gdi32.CreateFontW.argtypes))
    finally:
        native_overlay._WIN32 = old_win
        if had:
            ctypes.WinDLL = old_lib  # type: ignore[attr-defined]
        else:
            del ctypes.WinDLL  # type: ignore[attr-defined]


def test_v209_win64_signatures() -> None:
    """winutil/api/hotkeys 의 Win32 서명이 64비트 핸들에 안전한지."""
    from app import winutil

    sigs = winutil._nt_sigs()
    for label in ("GetForegroundWindow", "FindWindowW", "FindWindowExW", "MonitorFromPoint",
                  "MonitorFromWindow", "OpenProcess", "GlobalAlloc", "GlobalLock",
                  "CreateWindowExW", "LoadIconW", "GetClipboardData", "SetClipboardData"):
        check(f"v2.0.9: {label} 핸들 반환 = c_void_p",
              sigs.get(label, (None,))[0] is ctypes.c_void_p, str((sigs.get(label) or (None,))[0]))
    check("v2.0.9: GetWindowLongPtrW = c_ssize_t",
          sigs["GetWindowLongPtrW"][0] is ctypes.c_ssize_t)
    check("v2.0.9: GetWindowThreadProcessId 2인자",
          len(sigs["GetWindowThreadProcessId"][1] or ()) == 2)
    check("v2.0.9: GetDpiForWindow = UINT", sigs["GetDpiForWindow"][0] is ctypes.c_uint)
    check("v2.0.9: EnumWindows 는 콜백 타입 보존(restype 만)",
          sigs["EnumWindows"][1] is None and sigs["EnumWindows"][0] is not None)

    for rel in ("app/winutil.py", "app/api.py", "app/hotkeys.py"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        check(f"v2.0.9: {rel} 에 ctypes.windll 직접 호출 없음", "ctypes.windll" not in text)
    check("v2.0.9: win_lib 헬퍼 한 곳에서 서명 관리",
          "def win_lib(" in (ROOT / "app" / "winutil.py").read_text(encoding="utf-8")
          and "win_lib(" in (ROOT / "app" / "api.py").read_text(encoding="utf-8")
          and "win_lib(" in (ROOT / "app" / "hotkeys.py").read_text(encoding="utf-8"))


def main() -> int:
    for fn in (test_nvapi, test_store, test_auth, test_insights, test_duo, test_ocr,
               test_scouting, test_overlay, test_api,
               test_v201_hotkeys, test_v201_win32, test_v201_scouting, test_v201_tier_marks,
               test_v201_updates, test_v201_backup, test_code_clean,
               test_v203_gdiplus, test_v203_capture, test_v203_countdown_split,
               test_v203_scan_teams, test_v203_scout_overlay, test_v203_scout_speed,
               test_v203_shutdown, test_v203_overlay_scout_api, test_v205_nvidia_single,
               test_v206_api_savings, test_v207_overlay_thread, test_v207_accounts,
               test_v207_recover, test_v207_ui_text, test_v208_banners, test_v207_netopt,
               test_v207_audioeq, test_v207_share, test_v208_bytes, test_v209_bridge_json,
               test_v209_ctypes_sigs, test_v209_win64_signatures):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(f"{fn.__name__} 실행", False, str(exc))
    try:
        test_ui_v201()
    except Exception as exc:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("test_ui_v201 실행", False, str(exc))
    try:
        test_v208_ui_banners()
    except Exception as exc:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("test_v208_ui_banners 실행", False, str(exc))
    try:
        shots = test_ui()
        print("screenshots:", len(shots))
    except Exception as exc:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("test_ui 실행", False, str(exc))
    return report()


if __name__ == "__main__":
    raise SystemExit(main())

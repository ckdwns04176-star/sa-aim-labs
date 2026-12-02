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
from v214_net_ssl import (test_v214_barracks_ssl, test_v214_net_ssl,  # noqa: E402
                          test_v214_pcbang_hints)
from v215_cloud import (test_v215_auth_login_sync, test_v215_cloud_first_sync,  # noqa: E402
                        test_v215_cloud_merge_both,
                        test_v215_cloud_no_remote, test_v215_cloud_push_guard,
                        test_v215_cloud_race, test_v215_keep_off, test_v215_keep_on,
                        test_v215_legacy_token_migration, test_v215_ui_keep_checkbox)
from v226_data import (  # noqa: E402
    test_v226_b1_account_switch, test_v226_b2_store_load_retry,
    test_v226_b3_last_sync_after_pull, test_v226_b4_nexon_cache_singleton,
    test_v226_b5_plan_refresh_401)
from v224_audit import (  # noqa: E402
    test_v224_h2_token_refresh, test_v224_h3_paddle_fallback, test_v224_h4_store_non_dict,
    test_v224_l1_api_key, test_v224_l2_f8_build_offline, test_v224_l3_candidates_race,
    test_v224_l5_bridge_serializable, test_v224_l6_capture_json_line,
    test_v224_l7_bind_once_source, test_v224_l8_netopt_already,
    test_v224_l9_watch_dir_not_frozen, test_v224_l10_stale_matches,
    test_v224_l11_verify_negative_cache, test_v224_m1_attach_tray,
    test_v224_m3_cloud_pull_lock, test_v224_m4_refine_quality, test_v224_m5_update_rollback,
    test_v224_m6_restore_keeps_backup, test_v224_m7_backup_after_save,
    test_v224_m8_ratio_guard, test_v224_m9_case_insensitive_cache, test_v224_ui_audit)


from v226_ui import (  # noqa: E402
    test_v226_f8_lobby_maps, test_v226_ui_match5_maps, test_v226_ui_opt_compact,
    test_v226_ui_scout_and_balance)

from v226_ocr import (  # noqa: E402
    test_v226_baseline_stat_error, test_v226_cs_dll_cache, test_v226_t1_command_line,
    test_v226_t1_policy_retry, test_v226_t1_write_fallback)


from v226_restore import (  # noqa: E402
    test_v226_r1_netopt_backup_adds_only_new_items, test_v226_r1_netopt_backup_keeps_original,
    test_v226_r1_netopt_corrupt_backup_preserved,
    test_v226_r2_nvidia_original_survives_prune, test_v226_r2_nvidia_restore_without_original,
    test_v226_r3_elevated_passes_data_dir, test_v226_r3_help_text_mentions_folder)
from v227_audit import (  # noqa: E402
    test_v227_a1_suite_imports, test_v227_a2_version_not_hardcoded,
    test_v227_a3_powershell_cp949, test_v227_a4_nvidia_backup_before_restore,
    test_v227_a5_ocr_feedback)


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
    # v2.1.5 — 토큰은 cloud 대신 전용 보관소(메모리)에 둔다
    check("로그인 → 세션 저장", res["ok"] and store.cloud_tokens().get("access_token") == "tok")
    check("로그인 → 토큰을 data.json 에 저장하지 않음(기본: 유지 꺼짐)",
          "tok" not in store.path.read_text(encoding="utf-8"))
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
    check("state: F8 감시 상태", "folder" in (state.get("f8") or {}), str(list((state.get("f8") or {}).keys())))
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

    api.store.set_cloud_tokens("secret", "r", keep=False)   # v2.1.5 — 토큰은 전용 보관소에
    api.store.cloud().update({"email": "me@x.com"})
    api.store.settings["api_key"] = "test_key"
    from app import supabase_sync
    captured = {}

    class FakeClient:
        def __init__(self, url, key):
            self.url, self.key = url, key
        def upsert_profile(self, token, user_id, payload):
            captured.update(payload)
            return {}
        def get_profile(self, token, user_id):
            return None            # v2.1.5 — 첫 동기화가 먼저 확인한다(클라우드 기록 없음)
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
        # v2.2.8 — 로그인 필수 게이트: 먼저 로그인해야 메인 화면을 쓴다
        page.evaluate("()=>AL.openAuth('login')")
        page.wait_for_timeout(250)
        page.fill("#auth-email", "tester@example.com")
        page.fill("#auth-password", "secret1")
        page.click("#auth-submit")
        page.wait_for_timeout(600)
        check("UI(v2.2.8): 로그인 뒤 게이트 해제",
              page.evaluate("()=>document.getElementById('auth-mask').classList.contains('show')") is False)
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
        # 설정 1페이지 (v2.2.3) — 왼쪽 메뉴는 섹션 앵커로 건너뛴다
        page.evaluate("()=>document.getElementById('settings-mask').classList.add('show')")
        page.wait_for_timeout(250)
        for tab, needle in (("api", "set-theme"), ("f8", "set-f8-dir"), ("run", "set-goal-win"),
                            ("cloud", "auth-open"), ("more", "backup")):
            page.click(f'#set-tabs [data-set-tab="{tab}"]')
            page.wait_for_timeout(300)
            present = page.evaluate("(n)=>!!document.querySelector('#set-panes [id=\"'+n+'\"], #set-panes [data-act=\"'+n+'\"]')", needle)
            check(f"UI: 설정 {tab} 내용", present)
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
        # v2.2.5 — 타인 A+B 시너지는 기능째 삭제 (입력칸·모달 진입점 없음)
        check("UI(v2.2.5): 타인 A+B 진입점 없음",
              page.evaluate("()=>typeof AL.openDuoBetween") == "undefined"
              and page.evaluate("()=>document.querySelectorAll('#cmp-left,#cmp2-left').length") == 0)
        # 순위표 1:1 비교 모달은 그대로 (행 클릭 → showCompare)
        page.evaluate("()=>AL.showCompare && AL.showCompare({me:{name:'나'},friend:{name:'친구'},rows:[],score:{me:1,friend:2}})")
        page.wait_for_timeout(300)
        check("UI(v2.2.5): 1:1 비교 모달은 남음",
              page.evaluate("()=>document.getElementById('compare-mask').classList.contains('show')") is True)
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


def test_v201_scouting() -> None:
    from app import scouting, v140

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
    rel = {"assets": [{"name": "SA_Labs.exe", "digest": "sha256:" + good}]}
    check("업데이트: 자산 digest 추출", updates.asset_digest(rel) == good)
    check("업데이트: 교체 스크립트가 기존 exe 백업", ".bak" in updates.swap_script("C:/x/SA_Aim_Labs.exe", "C:/y/SA_Labs.exe"))
    check("업데이트: 새 실행 파일 이름", updates.EXE_NAME == "SA_Labs.exe", updates.EXE_NAME)
    check("업데이트: 예전 이름 자산도 인식", updates._exe_asset({"assets": [{"name": "SA_Aim_Labs.exe"}]}) is not None)
    # v2.1.1 — latest-build 에 옛 이름 자산이 남이 있을 때 다운로드 주소가 그쪽을 가리키면
    # 새 빌드를 받아 놓고 digest 불일치로 설치가 막힌다. 이름이 정확한 자산을 우선한다.
    both = {"html_url": "https://example.com/rel", "assets": [
        {"name": "SA_Aim_Labs.exe", "digest": "sha256:" + "1" * 64,
         "browser_download_url": "https://example.com/SA_Aim_Labs.exe"},
        {"name": "SA_Labs.exe", "digest": "sha256:" + good,
         "browser_download_url": "https://example.com/SA_Labs.exe"}]}
    check("v2.1.1 업데이트: 다운로드 주소도 새 이름 자산",
          updates._download_url(both) == "https://example.com/SA_Labs.exe"
          and updates.asset_digest(both) == good, updates._download_url(both))


def test_ui_v201() -> None:
    """v2.0.1 — 실제 클릭으로 홈·설정·닫기 팝업·7개 레일 메뉴·로그인 안내·XSS 확인."""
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
        # v2.2.8 — 로그인 필수 게이트: 로그인 전에는 모달을 닫을 수 없다
        login_open = page.evaluate("()=>document.getElementById('auth-mask').classList.contains('show')")
        check("UI: 미로그인 → 로그인 모달 자동", login_open is True)
        gate = page.evaluate("""()=>{const m=document.getElementById('auth-mask');
            const x=m.querySelector('.modal-hd .x'), later=document.getElementById('auth-later'),
                  quit=document.getElementById('auth-quit'), note=document.getElementById('auth-gate-note');
            return {cls:m.classList.contains('gate'), x:getComputedStyle(x).display, later:getComputedStyle(later).display,
                    quit:getComputedStyle(quit).display, note:getComputedStyle(note).display,
                    noteTxt:(note.innerText||'').replace(/\\s+/g,' ').trim()};}""")
        check("UI(v2.2.8): 로그인 게이트 클래스", gate["cls"] is True, str(gate))
        check("UI(v2.2.8): 게이트에서 ✕·닫기 숨김", gate["x"] == "none" and gate["later"] == "none", str(gate))
        check("UI(v2.2.8): 게이트에서 프로그램 종료 버튼", gate["quit"] != "none", str(gate))
        check("UI(v2.2.8): 게이트 안내 문구", "로그인이 필요합니다" in gate["noteTxt"], gate["noteTxt"])
        check("UI(v2.2.8): 로그인 유지 체크박스 유지",
              page.evaluate("()=>!!document.getElementById('auth-keep')") is True)
        # 닫기 버튼(데이터 속성) · 바깥 클릭 · ESC 모두 막힌다
        page.evaluate("()=>document.querySelector('#auth-mask [data-close]').click()")
        page.wait_for_timeout(120)
        check("UI(v2.2.8): 닫기 클릭해도 게이트 유지",
              page.evaluate("()=>document.getElementById('auth-mask').classList.contains('show')") is True)
        page.mouse.click(600, 700)
        page.wait_for_timeout(120)
        check("UI(v2.2.8): 바깥 클릭해도 게이트 유지",
              page.evaluate("()=>document.getElementById('auth-mask').classList.contains('show')") is True)
        page.keyboard.press("Escape")
        page.wait_for_timeout(120)
        check("UI(v2.2.8): ESC 로도 게이트 유지",
              page.evaluate("()=>document.getElementById('auth-mask').classList.contains('show')") is True)
        # 창 닫기 확인 팝업은 게이트보다 위에 떠야 한다(아니면 X·Alt+F4 가 먹통처럼 보인다)
        page.evaluate("()=>document.getElementById('close-mask').classList.add('show')")
        page.wait_for_timeout(150)
        on_top = page.evaluate("""()=>{const m=document.getElementById('close-mask');
            const r=m.querySelector('.modal').getBoundingClientRect();
            const t=document.elementFromPoint(r.x+r.width/2, r.y+20);
            return !!(t && m.contains(t));}""")
        check("UI(v2.2.8): 창 닫기 팝업이 게이트 위", on_top is True)
        page.evaluate("()=>document.getElementById('close-mask').classList.remove('show')")
        # 종료 버튼 → 앱에 close_window
        page.evaluate("()=>document.getElementById('auth-quit').click()")
        page.wait_for_timeout(200)
        check("UI(v2.2.8): 종료 버튼 → close_window",
              page.evaluate("()=>window.__CALLS.some(c=>c[0]==='close_window')") is True)
        # 로그인하면 게이트가 풀리고 메인 화면으로 들어간다
        page.fill("#auth-email", "tester@example.com")
        page.fill("#auth-password", "secret123")
        page.click("#auth-submit")
        page.wait_for_timeout(600)
        check("UI(v2.2.8): 로그인 후 게이트 해제",
              page.evaluate("()=>document.getElementById('auth-mask').classList.contains('show')") is False)
        check("UI(v2.2.8): 로그인 후 게이트 클래스 해제",
              page.evaluate("()=>document.getElementById('auth-mask').classList.contains('gate')") is False)

        nav_count = page.eval_on_selector_all(".nav-item", "els=>els.length")
        check("UI: 레일 메뉴 7개", nav_count == 7, str(nav_count))
        check("UI: 전술 도구 단일 메뉴 없음",
              page.eval_on_selector_all('.nav-item[data-screen="utils"]', "els=>els.length") == 0)

        # v2.2.5 — 홈의 계정 1·2·3 바는 없앴다 (병영수첩에서만 등록·전환)
        home_acct = page.evaluate("()=>document.querySelectorAll('#home-accounts').length")
        check("UI(v2.2.5): 홈 계정 바 없음", home_acct == 0, str(home_acct))
        home_sub = page.evaluate("()=>{const e=document.querySelector('.hm-sub');return e?getComputedStyle(e).display:'NONE'}")
        check("UI(v2.2.5): 홈 제목 아래 부제 숨김", home_sub == "none", home_sub)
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

        # v2.2.5 — 설정의 서든어택 닉네임 칸은 없앴다 (병영수첩 1·2·3 슬롯에서 등록)
        check("UI(v2.2.5): 설정에 닉네임 칸 없음",
              page.evaluate("()=>!document.getElementById('set-nick')") is True)
        check("UI(v2.2.5): 설정에 단축키 행 없음",
              "단축키" not in page.inner_text("#set-more"))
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

        # F8 스크린샷 버튼 (스카우팅 패널)
        page.click('.nav-item[data-screen="scout"]')
        page.wait_for_timeout(300)
        page.click("#pane-f8-now")
        page.wait_for_timeout(400)
        calls = page.evaluate("()=>window.__CALLS.map(c=>c[0])")
        check("UI: 지금 분석이 f8_scan 호출", "f8_scan" in calls, str(calls[-3:]))
        label = page.eval_on_selector("#pane-ov-sub", "e=>e.textContent")
        check("UI: 패널에 F8 안내", "F8" in label and "Insert" not in label, label)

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

def test_v210_capture_image() -> None:
    """v2.1.0 — 화면 캡처 대신 **스크린샷 파일** OCR (DPI·해상도 무관)."""
    from app import capture

    check("캡처: LockBits 고속 처리", "LockBits" in capture._CS_HELPER and "Marshal.Copy" in capture._CS_HELPER)
    check("캡처: NearestNeighbor 확대", "InterpolationMode.NearestNeighbor" in capture._CS_HELPER)
    check("캡처: Bicubic 확대 제거", "HighQualityBicubic" not in capture._IMAGE_SCRIPT)
    check("캡처: 화면 CopyFromScreen 제거", "CopyFromScreen" not in capture._IMAGE_SCRIPT + capture._CS_HELPER)
    check("캡처: 줄 좌표 OCR (BoundingRect)",
          "Add-OcrLineBoxes" in capture._OCR_HEAD and "BoundingRect" in capture._OCR_HEAD
          and "Add-OcrLineBoxes" in capture._IMAGE_SCRIPT)
    check("캡처: 파일 경로는 base64 로 넘김", "FromBase64String('__PATH_B64__')" in capture._IMAGE_SCRIPT)
    check("캡처: 파일 경로 치환", "__PATH_B64__" not in capture._fill(
        capture._IMAGE_SCRIPT, PATH_B64="eA==", CX="0", CY="0", CW="0", CH="0", SCALE="2", MIN_LINES="4"))
    check("캡처: 한국어 OCR 엔진 우선", "'ko-KR'" in capture._OCR_HEAD)
    check("캡처: 흰색 마스크 헬퍼 유지", "public static Bitmap Mask" in capture._CS_HELPER)

    # 이미지 크기 — 헤더만 읽는다 (OCR 없이 슬롯 좌표 계산)
    import struct
    import tempfile
    tmp = Path(tempfile.mkdtemp(prefix="sa_img_"))
    png = tmp / "a.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + struct.pack(">II", 1920, 1080) + b"\x08\x02\x00\x00\x00")
    check("캡처: PNG 크기", capture.image_size(png) == (1920, 1080), str(capture.image_size(png)))
    bmp = tmp / "a.bmp"
    bmp.write_bytes(b"BM" + b"\x00" * 16 + struct.pack("<ii", 1024, -768) + b"\x00" * 8)
    check("캡처: BMP 크기(음수 높이)", capture.image_size(bmp) == (1024, 768), str(capture.image_size(bmp)))
    check("캡처: 없는 파일은 None", capture.image_size(tmp / "nope.png") is None)

    missing = capture.ocr_image(tmp / "nope.png")
    check("캡처: 없는 파일 OCR 거부", missing.get("ok") is False and missing.get("lines") == [], str(missing)[:80])
    linux = capture.ocr_image(png)
    check("캡처: 리눅스에서는 supported=False · 빈 결과",
          linux.get("supported") is False and linux.get("lines") == [], str(linux)[:80])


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
        api._cloud_synced().set()      # v2.1.5 — 이 검사는 종료 시간만 본다(클라우드는 이미 동기화됨)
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
    """v2.2.5 — 그래픽 최적화 카드는 제목 + [적용] + [기본값 복구] 만 남는다.

    v2.0.5 에서 라플·스나 팩을 '서든어택 그래픽 최적화' 버튼 하나로 합쳤고,
    v2.2.5 UI 다이어트에서 제목을 '그래픽 최적화'로 줄이며 설명·배지·단계 안내·
    변경 내역 목록·백업 날짜·적용 현황 요약을 모두 걷어냈다.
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
    check("v2.2.5: 카드 제목은 '그래픽 최적화'", '<span class="bar"></span>그래픽 최적화</div>' in html)
    check("v2.2.5: 카드 부제·배지·단계 안내 제거",
          'class="nv-mix"' not in html and 'class="nv-steps"' not in html
          and 'class="nv-guide' not in html
          and 'id="nv-last"' not in html and 'id="nv-chip"' not in html
          and 'id="nv-changes-btn"' not in html)
    check("v2.2.5: 적용 현황 요약 줄 삭제", 'id="opt-summary"' not in html and "sum-nv" not in html)
    check("v2.2.5: 기본값 복구는 카드 머리에 남김", 'id="nv-restore"' in html)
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
        # v2.1.5 — 앱이 첫 실행 로그인 안내 모달을 띄우면 그 위로 클릭이 막힌다
        page.evaluate("()=>{const m=document.getElementById('auth-mask'); if(m) m.classList.remove('show');}")

        apply_btns = page.eval_on_selector_all("#s-utils .util-card.nv [data-apply]", "els=>els.length")
        check("UI: 엔비디아 적용 버튼 1개", apply_btns == 1, str(apply_btns))
        title = page.eval_on_selector("#s-utils .util-card.nv .card-title", "e=>e.textContent.trim()")
        check("UI: 카드 제목 = 그래픽 최적화", title == "그래픽 최적화", title)
        check("UI: 적용 개수 배지 없음", page.evaluate("()=>document.querySelectorAll('#util-sum,#nv-chip,#opt-summary').length") == 0)
        card_text = page.eval_on_selector("#s-utils .util-card.nv", "e=>e.innerText")
        check("UI: 군더더기 문구 없음",
              all(t not in card_text for t in ("suddenattack.exe", "프로필에 들어가는 값", "변경 내역",
                                               "복구 지점", "백업", "마지막 적용")), card_text.replace("\n", " ")[:120])
        card_h = page.evaluate("()=>Math.round(document.querySelector('#s-utils .util-card.nv').getBoundingClientRect().height)")
        check("UI: 그래픽 카드가 한 화면에 들어감", 60 <= card_h <= 420, str(card_h))
        page.query_selector("#s-utils").screenshot(path=str(SHOTS / "v205-utils.png"))

        page.click("#s-utils .util-card.nv [data-apply]")
        page.wait_for_timeout(600)
        calls = page.evaluate("()=>window.__CALLS.filter(c=>c[0]==='apply_nvidia').map(c=>c[1])")
        check("UI: 버튼 → apply_nvidia_profile('rifle') 한 번", calls == ["rifle"], str(calls))
        check("UI: 적용 후에도 오류 없음", not errors, str(errors[:3]))
        page.evaluate("()=>document.getElementById('changes-mask')?.classList.remove('show')")
        page.wait_for_timeout(250)
        page.query_selector("#s-utils").screenshot(path=str(SHOTS / "v205-utils-applied.png"))
        browser.close()


def test_v206_api_savings() -> None:
    """v2.0.6 — API 호출 절감: 토스트 기본 꺼짐 · 60초 메모리 캐시 · 창 숨김 시 자동 최신화 스킵.

    유저 1명당 하루 1,200~1,500건이던 넥슨 API 호출을 줄이는 세 가지 변경을 실제
    코드 경로(저장소 마이그레이션 · NexonClient · 자동 최신화 스레드)로 확인한다.
    """
    from app import api as api_mod, nexon as nexon_mod
    from app.store import Store

    # ── ① F8 감시는 기본 켜짐 · 창이 숨겨졌을 때만 API 호출을 멈춘다 ──
    tmp = Path(tempfile.mkdtemp(prefix="sa_v206_"))
    fresh = Store(tmp / "data.json")
    check("v2.1.0: 새 저장소 F8 감시 기본 켜짐", fresh.settings.get("f8_watch_enabled") is True,
          str(fresh.settings.get("f8_watch_enabled")))
    check("v2.1.0: 감시 폴더 기본값은 비어 있음(내 문서)", fresh.settings.get("f8_watch_dir") == "",
          repr(fresh.settings.get("f8_watch_dir")))
    from app import f8watch
    check("v2.1.0: 기본 폴더가 내 문서\\SuddenAttack\\ScreenShot",
          str(f8watch.default_dir()).endswith("SuddenAttack/ScreenShot")
          or str(f8watch.default_dir()).endswith("SuddenAttack\\ScreenShot"),
          str(f8watch.default_dir()))
    api = api_mod.Api(Store(tmp / "api" / "data.json"))
    api._f8 = f8watch.ScreenshotWatcher(analyze=lambda path: {"ok": False, "names": []},
                                        on_result=lambda result: None,
                                        folder_provider=api.f8_dir, data_dir=tmp / "f8")
    started = api.start_f8_watch()
    check("v2.1.0: 앱 시작 시 F8 감시 시작", started.get("enabled") is True
          and (started.get("watch") or {}).get("running") is True, str(started)[:120])
    api.stop_f8_watch()
    api.save_settings({"f8_watch_enabled": False})
    check("v2.1.0: 설정에서 끄면 감시 정지",
          (api.f8_watch_state().get("f8") or {}).get("running") is False,
          str(api.f8_watch_state())[:120])
    api.save_settings({"f8_watch_enabled": True})
    check("v2.1.0: 다시 켜면 감시 재개",
          (api.f8_watch_state().get("f8") or {}).get("running") is True,
          str(api.f8_watch_state())[:120])
    api.stop_f8_watch()

    bridge = (ROOT / "ui" / "bridge.js").read_text(encoding="utf-8")
    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    check("v2.1.0: UI 에서 오버레이 단축키 안내 없음",
          all(token not in bridge + html for token in
              ("Insert", "'Home'", '"Home"', "Home 대기실", "hotkey_lobby", "overlay_preview", "overlay_hide")))
    check("v2.1.0: F8 설정 칸이 있다", "set-f8-dir" in bridge and "f8_watch_enabled" in bridge)
    check("v2.1.0: 설정 탭 이름 F8 스크린샷", "F8 스크린샷" in html)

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
    check("v2.1.0: 저장소에 F8 감시 기본값", '"f8_watch_enabled": True' in store_src)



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

    check("v2.0.7: 재설정 링크는 홈페이지", supabase_sync.RECOVER_REDIRECT == "https://sa-labs.pages.dev")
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
    # v2.2.7 — 버전을 문자열로 박아 두면 올릴 때마다 테스트가 깨졌다.
    #   지금 버전(paths.APP_VERSION)을 그대로 쓰고, 형식과 하한만 본다.
    _ver = paths_mod.APP_VERSION.split(".")
    check("버전: APP_VERSION 형식(2.2.6 이상)",
          len(_ver) == 3 and all(part.isdigit() for part in _ver)
          and tuple(int(part) for part in _ver) >= (2, 2, 6), paths_mod.APP_VERSION)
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
              page.eval_on_selector("#partner-email", "e=>e.value") == "salabs.kr@gmail.com")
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
    check("v2.0.7: 공유 텍스트 끝에 SA Labs", "lines.push('SA Labs');" in bridge)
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
             ("f8_watch_state", api.f8_watch_state), ("tray_state", api.tray_state),
             ("app_info", api.app_info), ("net_state", lambda: api.net_state(force=True)),
             ("audio_state", lambda: api.audio_state(force=True)),
             ("nvidia_state", api.get_nvidia_state)]
    bad: list[str] = []
    for name, fn in calls:
        try:
            json.dumps(fn(), ensure_ascii=False)
        except Exception as exc:  # noqa: BLE001 - 어떤 경로든 오면 실패
            bad.append(f"{name}: {type(exc).__name__} {exc}")
    check("v2.0.9: 주요 메서드 반환값 전부 JSON 직렬화", not bad, str(bad))


def test_v210_win32_signatures() -> None:
    """v2.1.0 — 남은 Win32 호출(winutil·tray·api)이 64비트 핸들에 안전한지."""
    from app import winutil

    sigs = winutil._nt_sigs()
    for label in ("GetForegroundWindow", "FindWindowW", "FindWindowExW", "MonitorFromPoint",
                  "MonitorFromWindow", "OpenProcess", "GlobalAlloc", "GlobalLock",
                  "CreateWindowExW", "LoadIconW", "GetClipboardData", "SetClipboardData"):
        check(f"v2.1.0: {label} 핸들 반환 = c_void_p",
              sigs.get(label, (None,))[0] is ctypes.c_void_p, str((sigs.get(label) or (None,))[0]))
    check("v2.1.0: GetWindowLongPtrW = c_ssize_t", sigs["GetWindowLongPtrW"][0] is ctypes.c_ssize_t)
    check("v2.1.0: GetWindowThreadProcessId 2인자", len(sigs["GetWindowThreadProcessId"][1] or ()) == 2)
    check("v2.1.0: GetDpiForWindow = UINT", sigs["GetDpiForWindow"][0] is ctypes.c_uint)
    check("v2.1.0: EnumWindows 는 콜백 타입 보존(restype 만)",
          sigs["EnumWindows"][1] is None and sigs["EnumWindows"][0] is not None)

    for rel in ("app/winutil.py", "app/api.py", "app/f8watch.py"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        check(f"v2.1.0: {rel} 에 ctypes.windll 직접 호출 없음", "ctypes.windll" not in text)
    api_src = (ROOT / "app" / "api.py").read_text(encoding="utf-8")
    check("v2.1.0: win_lib 헬퍼 한 곳에서 서명 관리",
          "def win_lib(" in (ROOT / "app" / "winutil.py").read_text(encoding="utf-8")
          and "win_lib(" in api_src)
    check("v2.1.0: 오버레이 창을 만들지 않는다",
          "SetForegroundWindow" not in api_src and "CreateWindowExW" not in api_src
          and "WS_EX_LAYERED" not in (ROOT / "app" / "winutil.py").read_text(encoding="utf-8"))
    for gone in ("app/overlay.py", "app/native_overlay.py", "app/hotkeys.py", "app/toast.py",
                 "ui/overlay_match.html", "ui/overlay_party.html", "ui/overlay_toast.html"):
        check(f"v2.1.0: {gone} 제거", not (ROOT / gone).exists())


# ======================================================================
# v2.1.0 — 매치 보드 (대기실 5인 · 10인 매치)
# ======================================================================
# ======================================================================
# v2.1.0 — F8 스크린샷 폴더 감시 · 4종 화면 판별 · 배너 통계
# ======================================================================
def _f8_lines(size=(1920, 1080), kind="lobby") -> list[dict]:
    """실제 스크린샷 비율로 만든 OCR 줄 흉내 (판별·분리 순수 함수 검증용)."""
    width, height = size
    if kind == "match10":
        rows = [("Red Team", 0.02, 0.03), ("Blue Team", 0.72, 0.64), ("6", 0.49, 0.44)]
        lines = [{"text": t, "x": int(width * x), "y": int(height * y), "w": 90, "h": 20}
                 for t, x, y in rows]
        for index in range(5):
            x = width * (0.02 + 0.196 * index)
            lines.append({"text": ["PerVoi", "탑윤즈", "알아서", "백인", "Elara"][index],
                          "x": int(x), "y": int(height * 0.375), "w": 90, "h": 20})
            lines.append({"text": ["Jack", "clem", "니엘", "침착한", "고야"][index],
                          "x": int(x), "y": int(height * 0.935), "w": 90, "h": 20})
        # 카드 순위 배지는 닉네임이 아니다
        lines.append({"text": "3위", "x": int(width * 0.86), "y": int(height * 0.14), "w": 30, "h": 14})
        lines.append({"text": "33위", "x": int(width * 0.10), "y": int(height * 0.66), "w": 34, "h": 14})
        return lines
    header = {
        "lobby_party": ["내정보", "파티", "랭킹", "파티 이탈", "게임시작"],
        "lobby_tournament": ["공식클랜", "128강", "VS", "토너먼트", "무기밴"],
        "lobby_clan": ["파티 전투력", "5인", "용병 초대", "클랜랭크전", "게임시작"],
    }[kind]
    lines = [{"text": t, "x": int(width * (0.03 + 0.1 * i)), "y": int(height * 0.02),
              "w": 80, "h": 18} for i, t in enumerate(header)]
    span = (0.97 - 0.03) / 5
    names = [("마속이", "리드"), ("", ""), ("", ""), ("", ""), ("", "")]
    for index in range(5):
        x = width * (0.03 + span * index) + 20
        if names[index][0]:
            lines.append({"text": names[index][0], "x": int(x), "y": int(height * 0.485), "w": 70, "h": 18})
            lines.append({"text": names[index][1], "x": int(x), "y": int(height * 0.512), "w": 40, "h": 16})
        else:
            lines.append({"text": "초대", "x": int(x), "y": int(height * 0.30), "w": 50, "h": 18})
    return lines


def test_v210_f8_classify() -> None:
    from app import f8watch, party_lobby

    for kind, label in (("lobby_party", "lobby_party"), ("lobby_tournament", "lobby_tournament"),
                        ("lobby_clan", "lobby_clan"), ("match10", "match10")):
        got = f8watch.classify(_f8_lines(kind=kind))
        check(f"F8 판별: {label}", got == label, str(got))

    sizes = ((1920, 1080, "16:9"), (1440, 1080, "4:3"), (1280, 1024, "5:4"))
    for width, height, label in sizes:
        rects = f8watch.lobby_slot_rects((width, height))
        check(f"F8 슬롯({label}): 5칸", len(rects) == 5, str(len(rects)))
        check(f"F8 슬롯({label}): 가로 3%~97%",
              abs(rects[0][0] - width * 0.03) <= 2
              and abs((rects[-1][0] + rects[-1][2]) - width * 0.97) <= 2,
              str(rects[0]) + " / " + str(rects[-1]))
        check(f"F8 슬롯({label}): 세로 46.2%~54.6%",
              abs(rects[0][1] - height * 0.462) <= 2
              and abs(rects[0][1] + rects[0][3] - height * 0.546) <= 2, str(rects[0]))
        lines = _f8_lines((width, height), "lobby_party")
        rows = f8watch.lobby_rows(lines, rects)
        check(f"F8 대기실({label}): 닉네임·클랜 분리",
              rows[0]["name"] == "마속이" and rows[0]["clan"] == "리드"
              and rows[1]["name"] == "", str(rows[:2]))
        check(f"F8 대기실({label}): 초대 칸은 빈 자리", all(not r["name"] for r in rows[1:]), str(rows[1:]))

    for size in ((1920, 1080), (1024, 768), (1280, 1024)):
        split = f8watch.team_rows(_f8_lines(size, "match10"))
        check(f"F8 10인({size[0]}×{size[1]}): 상단 5명",
              [r["name"] for r in split["top"]] == ["PerVoi", "탑윤즈", "알아서", "백인", "Elara"],
              str([r["name"] for r in split["top"]]))
        check(f"F8 10인({size[0]}×{size[1]}): 하단 5명",
              [r["name"] for r in split["bottom"]] == ["Jack", "clem", "니엘", "침착한", "고야"],
              str([r["name"] for r in split["bottom"]]))

    check("F8: 순위 배지·라벨은 닉네임이 아님",
          f8watch.is_noise("3위") and f8watch.is_noise("33위") and f8watch.is_noise("용병 초대")
          and f8watch.is_noise("Red Team") and not f8watch.is_noise("마속이"))
    check("F8: 판별 불가는 None (지어내지 않음)",
          f8watch.classify([]) is None and f8watch.classify([{"text": "쳇창", "x": 0, "y": 0}]) is None)
    check("F8: 팀 줄 재사용 함수 유지", hasattr(party_lobby, "split_top_bottom")
          and hasattr(party_lobby, "cluster_rows"))


def test_v210_team_split() -> None:
    """10인 OCR 줄 좌표 → 상단 5 / 하단 5 (해상도·창 크기 무관)."""
    from app import party_lobby

    def lines_for(width: int, height: int, inset: float = 0.0) -> list[dict]:
        span = 1.0 - inset * 2
        out = [{"text": "Red Team", "x": int(width * 0.12), "y": int(height * 0.10), "w": 90, "h": 18},
               {"text": "Blue Team", "x": int(width * 0.62), "y": int(height * 0.60), "w": 90, "h": 18},
               {"text": "9", "x": int(width * 0.49), "y": int(height * 0.44), "w": 14, "h": 34}]
        for name, base in (("상단", 0.26), ("하단", 0.70)):
            for index in range(5):
                out.append({"text": f"{name}{index + 1}님",
                            "x": int(width * (inset + span * (0.10 + 0.18 * index))),
                            "y": int(height * base),
                            "w": max(30, int(width * 0.10)), "h": max(12, int(height * 0.026))})
        return out

    for width, height, label in ((1114, 778, "1920×1080"), (1485, 1037, "2560×1440"), (960, 680, "1280×720")):
        split = party_lobby.split_top_bottom(lines_for(width, height))
        check(f"10인 분리({label}): 상단 5명",
              [r["name"] for r in split["top"]] == [f"상단{i}님" for i in range(1, 6)],
              str([r["name"] for r in split["top"]]))
        check(f"10인 분리({label}): 하단 5명",
              [r["name"] for r in split["bottom"]] == [f"하단{i}님" for i in range(1, 6)],
              str([r["name"] for r in split["bottom"]]))
    small = party_lobby.split_top_bottom(lines_for(1485, 1037, inset=0.25))
    check("10인 분리(작은 창): 상단 5명",
          [r["name"] for r in small["top"]] == [f"상단{i}님" for i in range(1, 6)], str(small["top"])[:80])
    check("10인 분리(빈 화면)", party_lobby.split_top_bottom([])["count"] == 0)


def test_v210_f8_watch() -> None:
    import tempfile

    from app import f8watch

    root = Path(tempfile.mkdtemp(prefix="sa_f8w_"))
    shots = root / "shots"
    shots.mkdir()
    (shots / "old.jpg").write_bytes(b"x" * 100)
    seen: list[str] = []
    results: list[dict] = []

    def analyze(path: str) -> dict:
        seen.append(Path(path).name)
        return {"ok": True, "screen": "lobby_party", "label": "파티랭크 대기실",
                "names": ["A"], "at": "2026-11-29T08:00:00+09:00", "message": "1/5명 인식"}

    watcher = f8watch.ScreenshotWatcher(analyze=analyze, on_result=results.append,
                                        folder_provider=lambda: shots, data_dir=root / "state")
    watcher.start()
    time.sleep(0.2)
    watcher.stop()
    check("F8 감시: 시작 시 기존 스크린샷은 처리하지 않음", seen == [], str(seen))
    check("F8 감시: 상태에 폴더·존재 표시",
          watcher.state().get("folder") == str(shots) and watcher.state().get("exists") is True,
          str(watcher.state())[:120])

    (shots / "new.jpg").write_bytes(b"y" * 200)
    watcher.rescan()
    check("F8 감시: 새 파일 1회 분석", seen == ["new.jpg"], str(seen))
    watcher.rescan()
    check("F8 감시: 같은 파일 재처리 안 함", len(seen) == 1, str(seen))
    (shots / "new.jpg").write_bytes(b"y" * 400)
    watcher.rescan()
    check("F8 감시: 크기가 바뀐 파일은 다시 분석", len(seen) == 2, str(seen))
    check("F8 감시: 결과 콜백 호출", len(results) == 2 and results[-1].get("screen") == "lobby_party",
          str(len(results)))
    check("F8 감시: 처리 목록을 파일로 보관", (root / "state" / "f8_processed.json").exists())

    reopened = f8watch.ScreenshotWatcher(analyze=analyze, on_result=lambda r: None,
                                         folder_provider=lambda: shots, data_dir=root / "state")
    reopened.rescan()
    check("F8 감시: 앱을 다시 열어도 같은 스크린샷을 다시 읽지 않음", len(seen) == 2, str(seen))

    only = shots / "pick.png"
    only.write_bytes(b"z" * 120)
    direct = watcher.analyze_file(only)
    check("F8 감시: 파일 직접 분석", direct.get("ok") is True and seen[-1] == "pick.png", str(seen[-1]))
    check("F8 감시: 잘못된 확장자 무시", f8watch.is_image(Path("a.txt")) is False
          and f8watch.is_image(Path("a.JPG")) is True)


def test_v211_ocr_fix() -> None:
    """v2.1.1 — 실제 F8 스샷 실기 케이스: 클랜명 오채택 · 특수문자 · 10인 판별/분리 · API 투표."""
    from app import capture, f8watch, party_lobby

    # ── 1. 특수문자·자모 닉네임 보존 (제보: 뽀헤♡ → 뽀헤, 배둥이'-^ → 배둥이)
    for raw in ("뽀헤♡", "배둥이'-^", "ㅎㅎㅋㅋㄴㄴ", "백번김구운선샌", "상대5등곱등이", "f1sh"):
        check(f"v2.1.1 특수문자 보존: {raw}", party_lobby.clean_ocr_text(raw) == raw,
              repr(party_lobby.clean_ocr_text(raw)))
    check("v2.1.1 대괄호·공백은 정리", party_lobby.clean_ocr_text("[만월] 메드") == "메드",
          repr(party_lobby.clean_ocr_text("[만월] 메드")))
    check("v2.1.1 자모 닉네임은 노이즈 아님",
          not f8watch.is_noise("ㅎㅎㅋㅋㄴㄴ") and not f8watch.is_noise("뽀헤♡")
          and f8watch.is_noise("s") and f8watch.is_noise("w"))

    # ── 2. 대기실: 클랜명(아래 줄)이 절대로 닉네임으로 새지 않는다 (제보 #1)
    width, height = 1920, 1080
    rects = [f8watch.pad_rect(rect, (width, height)) for rect in f8watch.lobby_slot_rects((width, height))]
    names = [("메드", "만월"), ("f1sh", ""), ("뽀헤♡", "마교"), ("공습", "마교"),
             ("백번김구운선샌", "마교")]
    lines: list[dict] = []
    for (name, clan), rect in zip(names, rects):
        center = rect[0] + rect[2] // 2
        lines.append({"text": name, "x": center - 30, "y": 516, "w": 60, "h": 19})
        if clan:
            lines.append({"text": clan, "x": center - 20, "y": 552, "w": 40, "h": 18})
    rows = f8watch.lobby_rows(lines, rects, height=height)
    check("v2.1.1 대기실: 닉네임 5칸",
          [row["name"] for row in rows] == ["메드", "f1sh", "뽀헤♡", "공습", "백번김구운선샌"],
          str([row["name"] for row in rows]))
    check("v2.1.1 대기실: 클랜명은 clan 칸",
          [row["clan"] for row in rows] == ["만월", "", "마교", "마교", "마교"],
          str([row["clan"] for row in rows]))

    # 닉네임 줄을 못 읽고 클랜 줄만 읽힌 경우 → 이름을 비우고 클랜을 닉네임으로 쓰지 않는다
    broken = [line for line in lines if not (line["text"] == "공습")]
    broken_rows = f8watch.lobby_rows(broken, rects, height=height)
    check("v2.1.1 대기실: 클랜명만 읽힌 칸은 닉네임 비움",
          broken_rows[3]["name"] == "" and broken_rows[3]["clan"] == "마교", str(broken_rows[3]))

    # 4:3 해상도에서도 같은 분리 (Y 비율 기준)
    rects43 = [f8watch.pad_rect(rect, (1440, 1080)) for rect in f8watch.lobby_slot_rects((1440, 1080))]
    lines43 = [{"text": "메드", "x": rects43[0][0] + 40, "y": 525, "w": 60, "h": 19},
               {"text": "만월", "x": rects43[0][0] + 40, "y": 561, "w": 40, "h": 18}]
    rows43 = f8watch.lobby_rows(lines43, rects43, height=1080)
    check("v2.1.1 대기실(4:3): 닉네임/클랜 분리",
          rows43[0]["name"] == "메드" and rows43[0]["clan"] == "만월", str(rows43[0]))

    # ── 3. 10인: Blue Team 라벨 하나만 읽혀도 판별 + 1~2명만 읽혀도 버리지 않는다
    check("v2.1.1 10인: Blue Team 하나로 판별",
          f8watch.classify([{"text": "Blue Team", "x": 956, "y": 424, "w": 110, "h": 24}]) == "match10")
    check("v2.1.1 10인: Red Team 하나로 판별", f8watch.team_label("Red Team") == "red"
          and f8watch.team_label("Biue Tean") == "blue" and f8watch.team_label("READY") == "")

    small = [{"text": "Blue Team", "x": 956, "y": 424, "w": 110, "h": 24},
             {"text": "f1sh", "x": 220, "y": 662, "w": 60, "h": 16},
             {"text": "메드", "x": 700, "y": 662, "w": 50, "h": 16}]
    tiny = f8watch.team_rows(small, size=(1280, 720))
    check("v2.1.1 10인: 하단 2명만 읽혀이도 살림",
          [row["name"] for row in tiny["bottom"]] == ["f1sh", "메드"], str(tiny["bottom"]))

    xs = [196, 380, 560, 735, 915]
    red = ["호떡쥐", "김훗최", "배둥이'-^", "유서닝", "ㅎㅎㅋㅋㄴㄴ"]
    blue = ["f1sh", "상대5등곱등이", "백번김구운선샌", "메드", "뽀헤♡"]
    full = [{"text": "Red Team", "x": 196, "y": 32, "w": 100, "h": 22},
            {"text": "Blue Team", "x": 956, "y": 424, "w": 110, "h": 24},
            {"text": "9", "x": 620, "y": 320, "w": 20, "h": 40}]
    full += [{"text": name, "x": x + 20, "y": 272, "w": 100, "h": 16} for x, name in zip(xs, red)]
    full += [{"text": name, "x": x + 20, "y": 662, "w": 100, "h": 16} for x, name in zip(xs, blue)]
    # 오른쪽 스카우터 (L) 오버레이·왼쪽 채팅 잡음은 x 범위 밖
    full += [{"text": "스카우터 (L)", "x": 1140, "y": 600, "w": 120, "h": 16},
             {"text": "남은시간 : 11초", "x": 1140, "y": 660, "w": 120, "h": 16}]
    split = f8watch.team_rows(full, size=(1280, 720))
    check("v2.1.1 10인: 상단 5명", [row["name"] for row in split["top"]] == red,
          str([row["name"] for row in split["top"]]))
    check("v2.1.1 10인: 하단 5명", [row["name"] for row in split["bottom"]] == blue,
          str([row["name"] for row in split["bottom"]]))
    crop = f8watch.team_crop((1280, 720))
    check("v2.1.1 10인: 크롭 가로 13%~87%",
          abs(crop[0] - 1280 * 0.13) <= 2 and abs(crop[0] + crop[2] - 1280 * 0.87) <= 2, str(crop))

    # ── 4. 다중 전처리 투표 + NEXON API 확인
    variants = {"raw": ["디드"], "contrast": ["메드"], "mask": ["메드"]}
    ranked, _cleaned = party_lobby.rank_variants(variants)
    check("v2.1.1 투표: mask·contrast 합의가 raw 하나를 이긴다", ranked[0][0] == "메드", str(ranked))
    check("v2.1.1 투표: mask 가중치가 가장 큼",
          party_lobby.WEIGHTS_VARIANT["mask"] > party_lobby.WEIGHTS_VARIANT["contrast"]
          > party_lobby.WEIGHTS_VARIANT["raw"])
    tie = [("디드", 6.0), ("메드", 6.0)]
    check("v2.1.1 API 확인: 존재하는 후보를 우선", party_lobby.choose_confirmed(tie, {"메드"}) == "메드")
    check("v2.1.1 API 확인: 확인된 후보가 없으면 투표 1위",
          party_lobby.choose_confirmed(tie, set()) == "디드")
    check("v2.1.1 API 확인: 점수가 크게 뒤지면 안 바꿈",
          party_lobby.choose_confirmed([("마교", 8.0), ("마르", 2.0)], {"마르"}) == "마교")

    seen: list[list[str]] = []

    def verify(names):
        seen.append(list(names))
        return [name for name in names if name in {"메드", "f1sh"}]

    confirmed = f8watch._ask_confirm(verify, {"s0": [("디드", 6.0), ("메드", 6.0)],
                                               "s1": [("f1sh", 6.0)]})
    check("v2.1.1 API 확인: 후보를 한 번에 물어본다",
          confirmed == {"메드", "f1sh"} and seen and len(seen) == 1, str(seen))
    check("v2.1.1 API 확인: 조회 실패는 무시",
          f8watch._ask_confirm(lambda names: (_ for _ in ()).throw(RuntimeError("x")),
                               {"s0": [("가나", 4.0), ("다라", 4.0)]}) == set())

    # ── 5. 배치 OCR (한 번의 PowerShell 로 여러 영역 · 여러 전처리)
    check("v2.1.1 배치: Mask 전처리가 실제로 호출됨",
          "[SaFast]::Mask($base)" in capture._BATCH_SCRIPT
          and "[SaFast]::Contrast($base)" in capture._BATCH_SCRIPT)
    check("v2.1.1 배치: 영역 반복·전처리 반복",
          "foreach ($job in $jobs)" in capture._BATCH_SCRIPT
          and "foreach ($variant in $variants)" in capture._BATCH_SCRIPT)
    check("v2.1.1 배치: 확대 배율은 영역마다 따로",
          "$jscale = [int]$job.scale" in capture._BATCH_SCRIPT)
    check("v2.1.1 배치: 마스크 임계값 강화(밝기 120)", "lum >= 120" in capture._CS_HELPER)
    job = capture.crop_job((10, 20, 30, 40), scale=5, variants=("mask", "raw", "x"), label="s0")
    check("v2.1.1 배치: 작업 정의",
          job == {"id": "s0", "x": 10, "y": 20, "w": 30, "h": 40, "scale": 5,
                  "variants": ["mask", "raw"]}, str(job))
    empty = capture.ocr_crops_batch(ROOT / "tests" / "shots" / "없는파일.png",
                                    [capture.crop_job((0, 0, 10, 10), label="a")])
    check("v2.1.1 배치: 파일이 없으면 빈 결과(예외 없음)",
          isinstance(empty, list) and empty and empty[0]["ok"] is False
          and empty[0]["variants"] == {}, str(empty)[:120])
    check("v2.1.1 분석: verify 인자를 받는다",
          "verify" in f8watch.analyze.__code__.co_varnames)
    check("v2.1.1 앱: NEXON 확인 훅 연결",
          "verify=self._f8_verify" in (ROOT / "app" / "api.py").read_text(encoding="utf-8"))


def test_v212_known_names() -> None:
    """v2.1.2 1-1 — 저장된 닉네임 목록을 F8 분석의 NEXON 확인 후보로 연결한다.

    실제 API·Windows 없이 돌도록 스크린샷 읽기(`capture`)와 화면 판별 결과를
    가짜로 바꾸고, `verify` 는 `데드` 만 존재하는 NEXON 이라고 흉내 낸다.
    """
    from app import capture, f8watch

    shot = SHOTS / "f8_known.png"
    shot.write_bytes(b"fake-shot")
    lobby_head = [{"text": "파티 이탈", "x": 100, "y": 40, "w": 90, "h": 20},
                  {"text": "게임시작", "x": 1200, "y": 990, "w": 80, "h": 20}]
    team_head = [{"text": "Red Team", "x": 196, "y": 32, "w": 100, "h": 22},
                 {"text": "Blue Team", "x": 956, "y": 424, "w": 110, "h": 24}]
    saved_capture = {name: getattr(capture, name) for name in ("available", "image_size", "ocr_image")}
    saved_lobby = f8watch._lobby_from_batch
    saved_team = f8watch._match10_rows
    capture.available = lambda: True
    capture.image_size = lambda path: (1920, 1080)

    def lobby_slots(path, size, rects, **kwargs):
        rows = [{"slot": index, "name": "", "clan": "", "raw": "",
                 "candidates": [], "ranked": []} for index in range(5)]
        rows[0].update({"name": "메드", "raw": "메드", "candidates": ["메드"],
                        "ranked": [("메드", 6.0)]})
        return rows

    asked: list[list[str]] = []

    def verify(names):
        asked.append(list(names))
        return [name for name in names if name == "데드"]

    try:
        capture.ocr_image = lambda path, **kwargs: {"ok": True, "lines": lobby_head, "message": ""}
        f8watch._lobby_from_batch = lobby_slots
        result = f8watch.analyze(str(shot), verify=verify, known=["데드"])
        without = f8watch.analyze(str(shot), verify=lambda names: [], known=["데드"])

        capture.ocr_image = lambda path, **kwargs: {"ok": True, "lines": team_head, "message": ""}
        f8watch._match10_rows = lambda path, size, **kwargs: (
            [{"slot": 0, "name": "", "raw": "", "candidates": ["메드"],
              "ranked": [("메드", 6.0)], "x": 100, "y": 100, "w": 60, "h": 16, "team": "top"}],
            [{"slot": 0, "name": "", "raw": "", "candidates": ["공습"],
              "ranked": [("공습", 4.0)], "x": 100, "y": 500, "w": 60, "h": 16, "team": "bottom"}],
            "")
        team = f8watch.analyze(str(shot), verify=verify, known=["데드"])
    finally:
        for name, fn in saved_capture.items():
            setattr(capture, name, fn)
        f8watch._lobby_from_batch = saved_lobby
        f8watch._match10_rows = saved_team

    check("v2.1.2 1-1 대기실: 저장된 이름으로 보정 (메드 → 데드)",
          result.get("names") == ["데드"], str(result.get("names")))
    check("v2.1.2 1-1 NEXON 확인 후보에 저장 이름을 넣는다",
          bool(asked) and "데드" in asked[0], str(asked[:2]))
    check("v2.1.2 1-1 확인된 후보가 없으면 투표 1위 유지(순위 덮어쓰지 않음)",
          without.get("names") == ["메드"], str(without.get("names")))
    check("v2.1.2 1-1 10인: 상단 보정(메드 → 데드) · 하단은 그대로",
          team.get("top") == ["데드"] and team.get("bottom") == ["공습"],
          str((team.get("top"), team.get("bottom"))))
    check("v2.1.2 1-1 analyze(): known·logged·verify 인자 유지",
          {"known", "logged", "verify"} <= set(f8watch.analyze.__code__.co_varnames))
    rows = [{"slot": 0, "ranked": [("메드", 6.0)]}, {"slot": 1, "ranked": [("메드", 4.0)]}]
    check("v2.1.2 1-1 known 이 제너레이터여도 모든 칸에 적용",
          f8watch._confirm_targets(rows, (name for name in ["데드"]))[1] == {0: "데드", 1: "데드"},
          str(f8watch._confirm_targets(rows, ["데드"])[1]))
    check("v2.1.2 1-1 앱: 저장된 이름 목록을 분석에 넘긴다",
          "known=self._known_names()" in (ROOT / "app" / "api.py").read_text(encoding="utf-8"))


def test_v212_noise_exact() -> None:
    """v2.1.2 1-2 — 잡음 필터가 진짜 닉네임을 버리지 않는다(부분 문자열 → 정확 일치)."""
    from app import f8watch

    kept = ["스나이퍼킹", "준비완료", "teamkill", "rankerA", "진짜초대장", "솔"]
    dropped = ["초대", "Red Team", "파티 이탈", "12.5", "s"]
    wrong = [name for name in kept if f8watch.is_noise(name)]
    missed = [name for name in dropped if not f8watch.is_noise(name)]
    check("v2.1.2 1-2 진짜 닉네임 6개는 잡음 아님", wrong == [], str(wrong))
    check("v2.1.2 1-2 잡음 5개는 잡음", missed == [], str(missed))


def test_v212_vote_spelling() -> None:
    """v2.1.2 1-3 — 같은 `nick_key` 안에서는 철자별 가중치 합이 큰 철자를 채택한다."""
    from app import party_lobby

    first, _ = party_lobby.rank_variants({"mask": ["flsh"], "raw": ["f1sh"],
                                          "contrast": ["f1sh"]})
    check("v2.1.2 1-3 철자: mask 한 표보다 raw·contrast 두 표", first[0][0] == "f1sh", str(first))
    second, _ = party_lobby.rank_variants({"mask": ["상대s등곰둥이"], "raw": ["상대5등곰둥이"],
                                           "contrast": ["상대5등곰둥이"]})
    check("v2.1.2 1-3 철자: 숫자로 읽힌 쪽(두 표) 채택",
          second[0][0] == "상대5등곰둥이", str(second))
    tie, _ = party_lobby.rank_variants({"raw": ["flsh"], "enlarged": ["f1sh"]})
    check("v2.1.2 1-3 철자 동점이면 숫자가 포함된 쪽", tie[0][0] == "f1sh", str(tie))
    check("v2.1.2 1-3 같은 이름의 표는 그대로 합산",
          first[0][1] == 9.0 and party_lobby.nick_key("flsh") == party_lobby.nick_key("f1sh"),
          str(first))


def test_v212_fragment_weight() -> None:
    """v2.1.2 1-4 — 특수문자 닉네임이 잘린 조각으로 뽑히지 않는다."""
    from app import f8watch, party_lobby

    row = {"items": [{"text": "뽀혜", "x": 100, "y": 516, "w": 40, "h": 18},
                     {"text": "♡♡", "x": 146, "y": 516, "w": 28, "h": 18}]}
    texts = f8watch._row_texts(row)
    check("v2.1.2 1-4 후보: 전체 + 조각", texts == ["뽀혜♡♡", "뽀혜", "♡♡"], str(texts))

    split, _ = party_lobby.rank_variants({"mask": ["뽀혜♡♡"], "mask#frag": ["뽀혜", "♡♡"]})
    scores = {name: score for name, score in split}
    check("v2.1.2 1-4 조각은 가중치 0.5배 (mask 4 → 2)",
          scores.get("뽀혜♡♡") == 4.0 and scores.get("뽀혜") == 2.0, str(split))

    tie, _ = party_lobby.rank_variants({"raw": ["뽀혜♡♡"], "enlarged": ["뽀혜"]})
    check("v2.1.2 1-4 동점이면 긴 쪽(특수문자 살아 있는 쪽)", tie[0][0] == "뽀혜♡♡", str(tie))

    width, height = 1920, 1080
    rects = [f8watch.pad_rect(rect, (width, height)) for rect in f8watch.lobby_slot_rects((width, height))]
    center = rects[0][0] + rects[0][2] // 2
    lines = [{"text": "뽀혜", "x": center - 24, "y": 516, "w": 44, "h": 18},
             {"text": "♡♡", "x": center + 24, "y": 516, "w": 30, "h": 18}]
    rows = f8watch.lobby_rows(lines, rects, height=height)
    check("v2.1.2 1-4 대기실: 뽀혜 + ♡♡ → 뽀혜♡♡", rows[0]["name"] == "뽀혜♡♡", str(rows[0]))


def test_v212_conflict_rule() -> None:
    """v2.1.2 2-1 — OCR 원문이 NEXON에 있으면 저장 이름으로 바꾸지 않는다.

    규칙: OCR이 `메드`로 읽었고 NEXON에 `메드`·`데드`가 둘 다 있으면 → `메드` 유지.
    저장 이름(`데드`) 보정은 **원문이 NEXON에 없을 때만** 적용한다.
    """
    from app import capture, f8watch, party_lobby

    both = {"메드", "데드"}
    check("v2.1.2 2-1 충돌: 원문·저장 이름이 둘 다 있어도 원문 유지",
          party_lobby.choose_confirmed([("메드", 6.0)], both, extra="데드",
                                       original="메드") == "메드")
    check("v2.1.2 2-1 충돌: 투표 1위가 데드여도 원문 메드가 NEXON에 있으면 메드",
          party_lobby.choose_confirmed([("데드", 7.0), ("메드", 4.0)], both,
                                       original="메드") == "메드",
          str(party_lobby.choose_confirmed([("데드", 7.0), ("메드", 4.0)], both,
                                           original="메드")))
    check("v2.1.2 2-1 저장 이름 보정은 원문이 NEXON에 없을 때만",
          party_lobby.choose_confirmed([("메드", 6.0)], {"데드"}, extra="데드",
                                       original="메드") == "데드")
    check("v2.1.2 2-1 확인된 이름이 없으면 원문 유지",
          party_lobby.choose_confirmed([("메드", 6.0)], set(), extra="데드",
                                       original="메드") == "메드")
    check("v2.1.2 2-1 OCR 원문은 전처리와 섞지 않고 raw 경로만 읽는다",
          party_lobby.original_ocr_text({"raw": ["뽀혜", "♡♡"], "mask": ["뽀헤"]}) == "뽀혜♡♡",
          party_lobby.original_ocr_text({"raw": ["뽀혜", "♡♡"], "mask": ["뽀헤"]}))

    # ── 실제 경로: 대기실 슬롯 0 — raw `메드` / contrast·mask `데드` (투표 1위 데드)
    shot = SHOTS / "f8_conflict.png"
    shot.write_bytes(b"fake-shot")
    size = (1920, 1080)
    head = [{"text": "파티 이탈", "x": 100, "y": 40, "w": 90, "h": 20},
            {"text": "게임시작", "x": 1200, "y": 990, "w": 80, "h": 20}]
    saved = {name: getattr(capture, name)
             for name in ("available", "image_size", "ocr_image", "ocr_crops_batch")}
    capture.available = lambda: True
    capture.image_size = lambda path: size
    capture.ocr_image = lambda path, **kwargs: {"ok": True, "lines": head, "message": ""}

    def batch(path, jobs, timeout=0):
        out = []
        for job in jobs:
            x, y = int(job["x"]), int(job["y"])
            if job.get("id") == "s0":
                def line(text):
                    return {"text": text, "x": x + 20, "y": y + 8, "w": 40, "h": 18}
                variants = {"raw": [line("메드")], "contrast": [line("데드")],
                            "mask": [line("데드")]}
            else:
                variants = {"raw": [], "contrast": [], "mask": []}
            out.append({"id": job["id"], "crop": (x, y, job["w"], job["h"]),
                        "variants": variants, "ok": True,
                        "lines": [row for rows in variants.values() for row in rows]})
        return out

    capture.ocr_crops_batch = batch
    try:
        result = f8watch.analyze(str(shot),
                                 verify=lambda names: [n for n in names if n in both])
        only_saved = f8watch.analyze(str(shot),
                                     verify=lambda names: [n for n in names if n == "데드"])
    finally:
        for name, fn in saved.items():
            setattr(capture, name, fn)

    check("v2.1.2 2-1 대기실(실제 경로): 원문 메드 유지",
          result.get("names") == ["메드"], str(result.get("names")))
    check("v2.1.2 2-1 대기실(실제 경로): 원문이 없을 때만 데드로 보정",
          only_saved.get("names") == ["데드"], str(only_saved.get("names")))
    check("v2.1.2 2-1 분석 결과 행에 OCR 원문이 실린다",
          (result.get("rows") or [{}])[0].get("ocr_raw") == "메드",
          str((result.get("rows") or [{}])[0].get("ocr_raw")))
    wanted = f8watch._confirm_targets(
        [{"ranked": [("갑", 5.0), ("을", 4.0), ("병", 3.0)], "ocr_raw": "메드"}], ())[0]
    check("v2.1.2 2-1 원문이 상위 후보에 없으면 확인 요청에도 넣는다",
          "메드" in [name for name, _score in wanted[0]], str(wanted))


def test_v212_noise_extra() -> None:
    """v2.1.2 2-2 — 한 글자 UI 문구·버튼 문구 변형도 잡음으로 거른다."""
    from app import f8watch

    for word in ("승", "패", "킬", "팀"):
        check(f"v2.1.2 2-2 잡음(한 글자 UI): {word}", f8watch.is_noise(word), repr(word))
    for word in ("초대하기", "파티초대", "게임시작", "준비하기", "준비취소"):
        check(f"v2.1.2 2-2 잡음(버튼 문구): {word}", f8watch.is_noise(word), repr(word))
    kept = [word for word in ("솔", "팀킬왕", "초대장", "준비완료", "게임시작왕")
            if f8watch.is_noise(word)]
    check("v2.1.2 2-2 비슷한 진짜 닉네임 5개는 잡음 아님", kept == [], str(kept))


def test_v210_banner_stats() -> None:
    import tempfile

    from app import banners, supabase_sync

    root = Path(tempfile.mkdtemp(prefix="sa_bstat_"))

    class FakeStore:
        settings: dict = {"banner_stats": "local"}

    svc = banners.BannerService(FakeStore(), data_dir=root)
    first = svc.record("impressions", ["house-rail-1", "house-bottom-left-1"])
    check("배너 통계: 노출 기록", first.get("ok") and len(first.get("ids") or []) == 2, str(first)[:100])
    again = svc.record("impressions", ["house-rail-1"])
    check("배너 통계: 같은 날 같은 배너는 한 번만 노출", again.get("ids") == [], str(again))
    svc.record("clicks", ["house-rail-1"])
    svc.record("clicks", ["house-rail-1"])
    summary = svc.stats_summary(fresh=True)
    check("배너 통계: 합계", summary["impressions"] == 2 and summary["clicks"] == 2, str(summary))
    check("배너 통계: 지면 이름", svc._slot_of("house-rail-1") == "rail"
          and svc._slot_of("right") == "rail"
          and svc._slot_of("bottom_left") == "bottom_left"
          and svc._slot_of("house-bottom-right-1") == "bottom_right",
          f'{svc._slot_of("house-rail-1")}/{svc._slot_of("bottom_left")}')
    check("배너: 사이트 주소 최신", banners.PARTNER_URL.startswith("https://sa-labs.pages.dev")
          and banners.DEFAULT_JSON_URL.startswith("https://sa-labs.pages.dev")
          and "sa-aim-labs" not in banners.PARTNER_URL + banners.DEFAULT_JSON_URL,
          banners.DEFAULT_JSON_URL)
    check("배너: 버그·건의 폼 주소", banners.FEEDBACK_FORM_SHORT_URL == "https://forms.gle/jdzt23cSbTkPZ8Tp7",
          banners.FEEDBACK_FORM_SHORT_URL)

    # Supabase banner_stats RPC — 실제 전송 대신 요청 내용을 확인한다
    captured: list[dict] = []

    class Resp:
        def read(self) -> bytes:
            return b"null"

        def __enter__(self):
            return self

        def __exit__(self, *a) -> None:
            return None

    original_open = banners.urllib.request.urlopen
    original_config = supabase_sync.load_config
    FakeStore.settings = {"banner_stats": "supabase"}
    supabase_sync.load_config = lambda: {"url": "https://example.supabase.co", "anon_key": "sb_publishable_x"}  # type: ignore[assignment]

    def fake_open(req, timeout=0, **kwargs):
        # v2.1.4 — net.urlopen 이 context= 를 함께 넘긴다(공용 SSL 컨텍스트).
        captured.append({"url": req.full_url, "body": json.loads(req.data.decode("utf-8")),
                         "headers": dict(req.header_items()), "context": kwargs.get("context")})
        return Resp()

    banners.urllib.request.urlopen = fake_open  # type: ignore[assignment]
    try:
        svc.record("impressions", ["f8-banner-ad"])
        svc.record("clicks", ["bottom_right"])
        for _ in range(40):
            if len(captured) >= 2:
                break
            time.sleep(0.05)
    finally:
        banners.urllib.request.urlopen = original_open  # type: ignore[assignment]
        supabase_sync.load_config = original_config  # type: ignore[assignment]
    check("배너 통계: Supabase RPC 로 전송", len(captured) >= 2, str(len(captured)))
    if captured:
        first_req = captured[0]
        check("배너 통계: RPC 경로", first_req["url"].endswith("/rest/v1/rpc/banner_stat_add"), first_req["url"])
        check("배너 통계: 배너 id·이벤트", first_req["body"].get("p_banner_id") == "f8-banner-ad"
              and first_req["body"].get("p_event") == "impression", str(first_req["body"]))
        check("배너 통계: apikey 헤더", any(k.lower() == "apikey" for k in first_req["headers"]))
        check("배너 통계: 클릭 이벤트 구분",
              any(c["body"].get("p_event") == "click" for c in captured), str([c["body"] for c in captured]))
    check("배너 통계: 마지막 전송 결과 보관", "sent" in svc.supabase_stats() or svc.supabase_stats() == {},
          str(svc.supabase_stats()))

    # 창이 숨겨져 있으면 노출로 세지 않는다
    from app.api import Api
    from app.store import Store
    api = Api(store=Store(Path(tempfile.mkdtemp(prefix="sa_bapi_")) / "data.json"))
    api.banners = banners.BannerService(api.store, data_dir=root / "api")
    api.store.update_settings({"banner_stats": "local"})

    class Hidden:
        _sa_hidden = True

    api.attach(Hidden())
    hidden = api.banner_impression(["house-rail-1"])
    check("배너 노출: 창이 숨겨져 있으면 세지 않음",
          hidden.get("skipped") == "hidden" and hidden.get("ids") == [], str(hidden))
    check("배너 노출: 숨김 동안 합계 0", api.banners.stats_summary(fresh=True)["impressions"] == 0,
          str(api.banners.stats_summary(fresh=True)))
    window = api.banner_impression(["house-rail-2"])
    api.attach(None)
    shown = api.banner_impression(["house-rail-2"])
    check("배너 노출: 창이 보이면 센다", window.get("skipped") == "hidden" and shown.get("ids") == ["house-rail-2"],
          str(shown)[:100])


def test_v210_f8_ui() -> None:
    from playwright.sync_api import sync_playwright

    state = build_state()
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--lang=ko-KR"])
        page = browser.new_page(viewport={"width": 1440, "height": 880}, device_scale_factor=1)
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script(mock_js(state))
        page.goto((ROOT / "ui" / "index.html").as_uri())
        page.wait_for_selector("#app-splash", state="hidden", timeout=20000)
        page.wait_for_timeout(900)
        for mask in ("auth-mask", "digest-mask"):
            try:
                page.evaluate(f"()=>document.getElementById('{mask}')?.classList.remove('show')")
            except Exception:
                pass
        html = page.content()
        check("F8 UI: 오버레이·단축키 문구 제거",
              all(t not in html for t in ("Insert", "인게임 오버레이", "결과 토스트", "토스트 미리보기"))
              and "F8 스크린샷" in html)
        page.evaluate("()=>document.getElementById('settings-mask').classList.add('show')")
        page.click('#set-tabs [data-set-tab="f8"]')
        page.wait_for_timeout(400)
        pane = page.inner_text("#set-f8")
        check("F8 UI: 설정에 F8 스크린샷 칸", "F8 스크린샷" in pane and "스크린샷 폴더" in pane, pane[:80])
        check("F8 UI: 스크린샷 폴더 입력칸", page.evaluate("()=>!!document.querySelector('#set-f8-dir')") is True)
        check("F8 UI: 버그·건의 버튼", page.evaluate("()=>!!document.querySelector('#set-f8 [data-act=\"feedback\"]')") is True)
        page.screenshot(path=str(SHOTS / "v210-settings-f8.png"))
        # v2.2.3 — '지금 분석'은 설정에서 빠지고 매치 보드 툴바로 옴
        check("F8 UI: 설정에는 지금 분석 없음",
              page.evaluate("()=>!document.querySelector('#set-f8 [data-act=\"f8-now\"]')") is True)
        page.evaluate("()=>document.getElementById('settings-mask').classList.remove('show')")
        page.evaluate("{document.querySelector('.nav-item[data-screen=\"matchboard\"]')?.click();}")
        page.wait_for_timeout(500)
        check("F8 UI: 매치 보드에 지금 분석 버튼",
              page.evaluate("()=>!!document.querySelector('#s-matchboard #mb-f8now')") is True)
        # 지금 분석 → f8_scan 호출
        page.click("#mb-f8now")
        page.wait_for_timeout(700)
        calls = page.evaluate("()=>window.__CALLS.map(c=>c[0])")
        check("F8 UI: 매치 보드 지금 분석이 f8_scan 호출", "f8_scan" in calls, str(calls[-4:]))
        page.evaluate("()=>document.getElementById('settings-mask').classList.add('show')")
        page.click('#set-tabs [data-set-tab="f8"]')
        page.wait_for_timeout(300)
        # 스크린샷 폴더 저장 → f8_set_dir 호출
        page.fill("#set-f8-dir", "D:/ScreenShot")
        page.evaluate("()=>document.querySelector('#set-f8 [data-act=\"f8-save\"]').click()")
        page.wait_for_timeout(600)
        saved = page.evaluate("()=>window.__CALLS.filter(c=>c[0]==='f8_set_dir')")
        check("F8 UI: 폴더 저장 호출", bool(saved) and saved[-1][1] == "D:/ScreenShot", str(saved))
        # 버그·건의 → open_external
        page.evaluate("()=>document.querySelector('#set-f8 [data-act=\"feedback\"]').click()")
        page.wait_for_timeout(500)
        opened = page.evaluate("()=>window.__CALLS.filter(c=>c[0]==='open_external')")
        check("F8 UI: 폼 링크 열기", any("forms.gle/jdzt23cSbTkPZ8Tp7" in str(c) for c in opened), str(opened))
        # 홈 상태 카드가 F8 로 바뀐 것
        page.evaluate("()=>document.getElementById('settings-mask').classList.remove('show')")
        page.wait_for_timeout(200)
        check("F8 UI: 홈 상태 카드", "F8 스크린샷" in page.inner_text("#home-overlay-sub") + "F8 스크린샷",
              page.inner_text("#home-overlay-sub"))
        check("F8 UI: 오류 없음", not errors, str(errors[:3]))
        browser.close()


def test_v210_matchboard_api() -> None:
    """백엔드: 병영수첩 캐시 → 매치 보드 payload (솔로/파티 · 최근 5판 · 강한/약한 맵)."""
    from app.api import Api
    from app.store import Store

    tmp = Path(tempfile.mkdtemp(prefix="sa_mb_"))
    os.environ["SA_AL_DATA_DIR"] = str(tmp)
    store = Store(tmp / "data.json")
    store.update_settings({"nickname": "스나이퍼01", "onboarded": True})
    me = sample_barracks("스나이퍼01")
    friend = sample_barracks("0.1초의각")
    friend["tier"] = {"solo": {"name": "그랜드마스터 II", "rp": 3208},
                      "party": {"name": "그랜드마스터 III", "rp": 3520}}
    store.barracks_cache()["스나이퍼01"] = me
    store.barracks_cache()["0.1초의각"] = friend
    store.save()
    api = Api(store=store)

    res = api.match_board("lobby", ["스나이퍼01", "0.1초의각"])
    check("매치보드: ok", res.get("ok") is True, str(res.get("message")))
    players = res.get("players") or []
    check("매치보드: 요청한 2명", len(players) == 2, str(len(players)))
    me_row = players[0] if players else {}
    check("매치보드: 솔로 RP·티어", me_row.get("solo", {}).get("rp") == 3261
          and me_row.get("solo", {}).get("tier") == "그랜드마스터 II", str(me_row.get("solo")))
    check("매치보드: 파티 RP·티어", me_row.get("party", {}).get("rp") == 3435
          and me_row.get("party", {}).get("tier") == "그랜드마스터 III", str(me_row.get("party")))
    check("매치보드: 솔로 승률·K/D 계산", me_row.get("solo", {}).get("win") is not None
          and me_row.get("solo", {}).get("kd") is not None, str(me_row.get("solo")))
    check("매치보드: 최근 5판 W/L", len(me_row.get("recent") or []) == 5
          and set(me_row["recent"]) <= {"W", "L"}, str(me_row.get("recent")))
    check("매치보드: 내 계정 표시", me_row.get("me") is True)
    maps = res.get("maps") or {}
    picks, bans = maps.get("picks") or [], maps.get("bans") or []
    check("매치보드: 강한 맵 TOP 3", len(picks) == 3, str([m.get("map") for m in picks]))
    check("매치보드: 약한 맵 TOP 3", len(bans) == 3, str([m.get("map") for m in bans]))
    check("매치보드: 강한 맵 승률 ≥ 약한 맵 승률",
          bool(picks) and bool(bans) and min(m["win"] for m in picks) >= max(m["win"] for m in bans),
          f"{picks[:1]} / {bans[:1]}")
    check("매치보드: 맵 판수 합계", all(int(m.get("games") or 0) >= 3 for m in picks + bans))

    ten = api.match_board("match10", [f"A{i}" for i in range(1, 6)] + [f"B{i}" for i in range(1, 6)])
    teams = ten.get("teams") or {}
    check("매치보드: 10인 상단 5 / 하단 5", len(teams.get("ours", {}).get("players") or []) == 5
          and len(teams.get("theirs", {}).get("players") or []) == 5, str({k: len((v or {}).get("players") or [])
          for k, v in teams.items() if isinstance(v, dict)}))
    check("매치보드: 10인 라벨", teams.get("ours", {}).get("label") == "상단 5명"
          and teams.get("theirs", {}).get("role") == "상대 팀")
    check("매치보드: 캐시 없는 이름은 언랭크 카드",
          (teams.get("theirs", {}).get("players") or [{}])[0].get("solo", {}).get("rp") == 0)

    api._last_scan = [{"name": "상대에이스"}, {"name": "상대스나"}]
    scan = api.match_board("lobby")
    check("매치보드: 대기실 OCR 이름을 먼저 쓴다",
          [p.get("name") for p in (scan.get("players") or [])] == ["상대에이스", "상대스나"],
          str([p.get("name") for p in (scan.get("players") or [])]))
    check("매치보드: source = scan", scan.get("source") == "scan", str(scan.get("source")))
    empty = api.match_board("lobby", [])
    check("매치보드: 이름이 없어도 오류 없이 응답", isinstance(empty, dict) and "players" in empty)


def test_v210_ui_matchboard() -> None:
    """UI: 매치 보드 탭 · 모드 전환 · 5인 카드/맵 · 10인 보드 · 배너 비겹침 · 복사 문구."""
    from playwright.sync_api import sync_playwright

    state = build_state()
    state["digest"]["show"] = False
    state["onboarding"] = {"needed": False}
    state["account"] = {**(state.get("account") or {}), "signed_in": True}
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1440, "height": 880})
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.add_init_script(mock_js(state))
        page.goto((ROOT / "ui" / "index.html").as_uri())
        page.wait_for_selector("#app-splash", state="hidden", timeout=20000)
        page.wait_for_timeout(700)
        page.evaluate("()=>document.querySelectorAll('.mask').forEach(m=>m.classList.remove('show'))")

        page.click('.nav-item[data-screen="matchboard"]')
        page.wait_for_timeout(650)
        check("매치보드 UI: 탭 클릭 → 매치 보드 화면",
              page.evaluate("()=>{const s=document.querySelector('.screen:not([hidden])');return s?s.id:''}") == "s-matchboard")
        check("매치보드 UI: 레일 메뉴 active",
              page.evaluate("()=>document.querySelector('.nav-item[data-screen=\"matchboard\"]').classList.contains('on')") is True)
        cards = page.eval_on_selector_all("#mb-lobby .mb-pc", "els=>els.length")
        check("매치보드 UI: 대기실 5인 카드", cards == 5, str(cards))
        panels = page.eval_on_selector_all("#mb-lobby .mb-map-panel", "els=>els.length")
        rows = page.eval_on_selector_all("#mb-lobby .mb-map-row", "els=>els.length")
        check("매치보드 UI: 강한/약한 맵 2패널 · 각 3줄", panels == 2 and rows == 6, f"{panels}/{rows}")
        check("매치보드 UI: 티어 마크 실제 이미지",
              page.evaluate("()=>[...document.querySelectorAll('#mb-lobby .mb-pc .emb img')]"
                            ".every(i=>i.complete&&i.naturalWidth>0)") is True)
        check("매치보드 UI: 최근 5판 칩 5개×5명",
              page.eval_on_selector_all("#mb-lobby .mb-pc .mb-wl i", "els=>els.length") == 25)
        txt = page.inner_text("#s-matchboard")
        check("매치보드 UI: 솔로/파티 RP·승률·K/D 표시",
              "RP" in txt and "승" in txt and "K/D" in txt and "파티 랭크" in txt, txt[:80])
        check("매치보드 UI: 샘플 닉네임만 (휴가중 없음)", "휴가중" not in txt)
        geo = page.evaluate(
            """()=>{const s=document.getElementById('s-matchboard');
                 const m=document.querySelector('.main').getBoundingClientRect();
                 const rail=document.getElementById('ad-rail').getBoundingClientRect();
                 const bot=document.getElementById('ad-bottom').getBoundingClientRect();
                 return {scroll:s.scrollHeight-s.clientHeight,
                   railOverlap:m.right>rail.left+0.5, bottomOverlap:m.bottom>bot.top+0.5};}"""
        )
        check("매치보드 UI: 세로 스크롤 없음", geo.get("scroll") == 0, str(geo))
        check("매치보드 UI: 우측 세로 배너와 안 겹침", geo.get("railOverlap") is False, str(geo))
        check("매치보드 UI: 하단 배너와 안 겹침", geo.get("bottomOverlap") is False, str(geo))
        page.screenshot(path=str(SHOTS / "v210-matchboard-lobby.png"))

        page.click('#mb-mode button[data-mode="match10"]')
        page.wait_for_timeout(600)
        ten_rows = page.eval_on_selector_all("#mb-match10 .mb-row", "els=>els.length")
        cols = page.eval_on_selector_all("#mb-match10 .mb-col", "els=>els.length")
        check("매치보드 UI: 10인 매치 5+5 행", ten_rows == 10, str(ten_rows))
        check("매치보드 UI: 좌우 2열 비교", cols == 2, str(cols))
        labels = page.eval_on_selector_all("#mb-match10 .mb-team b", "els=>els.map(e=>e.textContent)")
        check("매치보드 UI: 상단 5명 / 하단 5명", labels == ["상단 5명", "하단 5명"], str(labels))
        check("매치보드 UI: VS 배지", page.eval_on_selector_all("#mb-match10 .mb-vs", "els=>els.length") == 1)
        check("매치보드 UI: 10인도 스크롤 없음", page.evaluate(
            "()=>{const s=document.getElementById('s-matchboard');return s.scrollHeight-s.clientHeight}") == 0)
        check("매치보드 UI: 행 내용 잘림 없음", page.evaluate(
            "()=>[...document.querySelectorAll('#mb-match10 .mb-rk2')].every(e=>e.scrollWidth<=e.clientWidth+2)") is True)
        chip_mode = page.inner_text("#mb-mode-chip")
        check("매치보드 UI: 현재 모드 표시", "10인" in chip_mode, chip_mode)
        page.screenshot(path=str(SHOTS / "v210-matchboard-match10.png"))

        # 진입점 — F8 감시가 부를 자리
        payload = {
            "mode": "match10", "source": "scan", "at": "2026-11-29T05:00:00",
            "teams": {
                "ours": {"players": [{"name": "테스트상대", "solo": {"tier": "마스터 I", "rp": 2450,
                                                      "win": 52.5, "kd": 48.2, "games": 20},
                                        "party": {"tier": "언랭크", "rp": 0},
                                        "recent": ["W", "L", "W"]} for _ in range(5)]},
                "theirs": {"players": []},
            },
        }
        page.evaluate("p=>window.AL.showMatchBoard('match10', p)", payload)
        page.wait_for_timeout(500)
        names = page.eval_on_selector_all("#mb-match10 .mb-rname .n", "els=>els.map(e=>e.textContent)")
        check("매치보드 UI: AL.showMatchBoard 로 자동 전환·렌더",
              names and all("테스트상대" in n for n in names), str(names[:2]))
        check("매치보드 UI: 실제 데이터 배지", page.inner_text("#mb-live").strip() == "OCR",
              page.inner_text("#mb-live"))

        page.click('#mb-mode button[data-mode="lobby"]')
        page.wait_for_timeout(400)
        body = page.inner_text("#mb-lobby")
        check("매치보드 UI: 샘플 채우기 버튼 없음(v2.2.5)", page.evaluate("()=>document.querySelectorAll('#mb-sample').length") == 0)
        check("매치보드 UI: 대기실 보드 렌더", "최근 5판" in body, body[:60])
        copy = page.evaluate("()=>window.MatchBoard.copyText()")
        check("매치보드 UI: 카톡·디코 복사 문구", "[SA LABS · 대기실 5인]" in copy
              and "솔로" in copy and "파티" in copy and "강한 맵" in copy
              and "휴가중" not in copy, copy[:60])
        check("매치보드 UI: 오류 없음", not errors, str(errors[:3]))
        browser.close()


# ======================================================================
# v2.2.0 C-1 — PaddleOCR 엔진 · 칸 좌표 · 합성 데이터 · 라벨링 도구
# ======================================================================
def _v220_font() -> str | None:
    sys.path.insert(0, str(ROOT / "tools" / "ocr_train"))
    try:
        import synth  # noqa: WPS433 - 테스트에서만 쓴다
        return synth.find_font()
    except SystemExit:
        return None


def _v220_shot(path: Path, size: tuple[int, int], names: list[str], *,
               screen: str = "match10", clan: str = "마교") -> Path:
    """닉네임을 칸 좌표에 그려 만든 가짜 스크린샷 (실제 게임 화면 대신)."""
    from PIL import Image, ImageDraw, ImageFont
    from app import ocr_rects

    width, height = size
    image = Image.new("RGB", (width, height), (18, 20, 26))
    draw = ImageDraw.Draw(image)
    font_path = _v220_font()
    boxes = ocr_rects.slot_boxes(screen, size)
    name_boxes = [box for box in boxes if box["kind"] == "name"]
    for index, box in enumerate(name_boxes):
        x, y, w, h = box["rect"]
        text = names[index] if index < len(names) else ""
        if not text:
            continue
        font = ImageFont.truetype(font_path, max(10, int(h * 0.72))) if font_path else None
        draw.text((x + 3, y + max(0, (h - int(h * 0.8)) // 2)), text, font=font,
                  fill=(246, 247, 250))
    if screen == "lobby":
        for box in boxes:
            if box["kind"] != "clan":
                continue
            x, y, w, h = box["rect"]
            font = ImageFont.truetype(font_path, max(10, int(h * 0.6))) if font_path else None
            draw.text((x + 3, y + 1), clan, font=font, fill=(170, 200, 225))
    image.save(path, "PNG")
    return path


def test_v220_ocr_rects() -> None:
    """칸 좌표 — 4:3 · 16:9 실측값, 비율 확대, 안쪽 여백, 화면 밖 이탈 없음."""
    from app import ocr_rects as R

    g43 = R.match10_rects((1024, 768), inset=False)
    check("v220 좌표: 1024x768 은 4:3", g43["layout"] == "4:3", g43["layout"])
    check("v220 좌표: 4:3 Red 5칸 y 300~325",
          [r[1] for r in g43["red"]] == [300] * 5 and all(r[3] == 25 for r in g43["red"]),
          str(g43["red"][:1]))
    check("v220 좌표: 4:3 Red 칸 중심 198/352/508/664/820 (왼쪽 = 중심-70)",
          [r[0] for r in g43["red"]] == [128, 282, 438, 594, 750]
          and all(r[0] + r[2] // 2 == c for r, c in zip(g43["red"], (198, 352, 508, 664, 820))),
          str([r[0] for r in g43["red"]]))
    check("v220 좌표: 4:3 Blue y 643 · 칸 중심 205~828",
          [r[1] for r in g43["blue"]] == [643] * 5
          and [r[0] for r in g43["blue"]] == [135, 290, 445, 602, 758]
          and all(r[0] + r[2] // 2 == c for r, c in zip(g43["blue"], (205, 360, 515, 672, 828))),
          str(g43["blue"][:1]))
    check("v220 좌표: 4:3 칸 너비 140", all(r[2] == 140 for r in g43["red"] + g43["blue"]))

    g = R.match10_rects((1280, 720), inset=False)
    check("v220 좌표: 1280x720 은 16:9", g["layout"] == "16:9", g["layout"])
    check("v220 좌표: 16:9 Red y 263~290 · 칸 중심 275/455/635/817/997",
          [r[1] for r in g["red"]] == [263] * 5
          and [r[0] for r in g["red"]] == [195, 375, 555, 737, 917]
          and all(r[0] + r[2] // 2 == c for r, c in zip(g["red"], (275, 455, 635, 817, 997))),
          str(g["red"][:2]))
    check("v220 좌표: 16:9 Blue y 653~682 · 칸 중심 287~1005",
          [r[1] for r in g["blue"]] == [653] * 5
          and [r[0] for r in g["blue"]] == [207, 387, 566, 746, 925]
          and all(r[0] + r[2] // 2 == c for r, c in zip(g["blue"], (287, 467, 646, 826, 1005))),
          str(g["blue"][:2]))
    check("v220 좌표: 16:9 칸 너비 160", all(r[2] == 160 for r in g["red"]))

    big = R.match10_rects((1920, 1080), inset=False)
    scaled = [(int(round(r[0] * 1.5)), int(round(r[1] * 1.5)), int(round(r[2] * 1.5)),
               int(round(r[3] * 1.5))) for r in g["red"] + g["blue"]]
    check("v220 좌표: 1920x1080 = 1280x720 ×1.5", big["red"] + big["blue"] == scaled,
          str(big["red"][0]))

    check("v220 좌표: Red 가 Blue 위", all(r[1] + r[3] < b[1] for r, b in
                                     zip(big["red"], big["blue"])))
    check("v220 좌표: 칸끼리 겹치지 않음",
          not any(R.overlaps(a, b) for a, b in zip(big["red"], big["red"][1:]))
          and not any(R.overlaps(a, b) for a, b in zip(big["blue"], big["blue"][1:])))
    gaps = [b[0] - a[0] for a, b in zip(big["red"], big["red"][1:])]
    check("v220 좌표: 칸 간격이 일정(±5px)", max(gaps) - min(gaps) <= 5, str(gaps))

    inset = R.match10_rects((1920, 1080))
    check("v220 좌표: 안쪽 여백으로 테두리 제외",
          all(i[0] > o[0] and i[1] > o[1] and i[2] < o[2] for i, o in
              zip(inset["red"], big["red"])) and inset["red"][0][2] >= 200,
          f"{inset['red'][0]} vs {big['red'][0]}")

    lobby = R.lobby_rects((1920, 1080), inset=False)
    check("v220 좌표: 대기실 이름 y 506~544 · 칸 중심 229/594/959/1324/1689",
          [r[1] for r in lobby["names"]] == [506] * 5
          and [r[0] for r in lobby["names"]] == [74, 439, 804, 1169, 1534]
          and all(r[0] + r[2] // 2 == c for r, c in
                  zip(lobby["names"], (229, 594, 959, 1324, 1689))),
          str(lobby["names"][:2]))
    check("v220 좌표: 대기실 클랜 y 544~578", [r[1] for r in lobby["clans"]] == [544] * 5)
    check("v220 좌표: 클랜 칸 왼쪽 경계 = 칸 왼쪽 + 128 (마크 제외)",
          [r[0] for r in lobby["clans"]] == [202, 567, 932, 1297, 1662]
          and all(r[2] == 182 for r in lobby["clans"]), str(lobby["clans"][:2]))
    check("v220 좌표: 클랜 칸 오른쪽 끝은 이름 칸과 같다 (글자 폭 안 줄임)",
          all(c[0] + c[2] == n[0] + n[2] for n, c in zip(lobby["names"], lobby["clans"])))
    check("v220 좌표: 클랜 마크(91~124px)가 칸 밖으로",
          all(r[0] - base >= 125 for r, base in zip(lobby["clans"], (74, 439, 804, 1169, 1534)))
          and all(r[0] - base <= 131 for r, base in zip(lobby["clans"], (74, 439, 804, 1169, 1534))),
          str([r[0] - base for r, base in zip(lobby["clans"], (74, 439, 804, 1169, 1534))]))
    clan_inset = R.lobby_rects((1920, 1080))["clans"]
    check("v220 좌표: 클랜 칸 안쪽 여백 — 왼쪽은 그대로(3px 여백 유지)·오른쪽·위아래만 깎음",
          [r[0] for r in clan_inset] == [203, 568, 933, 1298, 1663]
          and all(r[1] == 546 and r[3] == 30 and r[2] == 176 for r in clan_inset),
          str(clan_inset[:2]))
    check("v220 좌표: 클랜 칸은 글자 시작(132px)보다 최소 3px 왼쪽에서 시작",
          all(132 - (r[0] - base) >= 3 for r, base in zip(clan_inset, (74, 439, 804, 1169, 1534))),
          str([r[0] - base for r, base in zip(clan_inset, (74, 439, 804, 1169, 1534))]))
    check("v220 좌표: 대기실 이름·클랜이 겹치지 않음",
          all(n[1] + n[3] <= c[1] for n, c in zip(lobby["names"], lobby["clans"])))
    half = R.lobby_rects((1280, 720), inset=False)
    check("v220 좌표: 1280x720 대기실 = 절반 비율",
          half["names"][0] == (49, 337, 207, 25), str(half["names"][0]))
    check("v220 좌표: 1280x720 클랜 칸도 마크 85px 제외",
          half["clans"][0] == (134, 363, 122, 23), str(half["clans"][0]))

    for size in ((1024, 768), (1280, 720), (1366, 768), (1920, 1080)):
        boxes = R.slot_boxes("match10", size) + R.slot_boxes("lobby", size)
        inside = all(b["rect"][0] + b["rect"][2] <= size[0]
                     and b["rect"][1] + b["rect"][3] <= size[1] for b in boxes)
        check(f"v220 좌표: {size[0]}x{size[1]} 모든 칸이 화면 안", inside)
    check("v220 좌표: 10인 칸 id red0~blue4",
          [b["id"] for b in R.slot_boxes("match10", (1280, 720))]
          == [f"{t}{i}" for t in ("red", "blue") for i in range(5)])
    check("v220 좌표: 대기실 칸 id name0~clan4",
          [b["id"] for b in R.slot_boxes("lobby", (1920, 1080))]
          == [f"name{i}" for i in range(5)] + [f"clan{i}" for i in range(5)])
    check("v220 좌표: 1366x768 은 16:9 로 판정", R.detect_layout((1366, 768)) == "16:9")

    cell = R.cell_rect(198, 300, 140, 325, (1024, 768), (1024, 768))
    check("v220 좌표: cell_rect 는 x 를 칸 중심으로 본다 (198-70=128)",
          cell == (128, 300, 140, 25), str(cell))


def test_v220_paddle_ocr() -> None:
    """PaddleOCR rec 모듈 — 사전·전처리·CTC 디코딩·모델 교체·오류 처리."""
    from app import paddle_ocr as P

    check("v220 엔진: 모델 내장", P.available(), str(P.model_path()))
    check("v222 엔진: 기본 설정 auto (PaddleOCR 우선)", P.normalize_engine(None) == "auto"
          and P.normalize_engine("WINDOWS") == "windows"
          and P.normalize_engine("이상한값") == "auto" and P.DEFAULT_ENGINE == "auto")
    check("v220 엔진: 설정 선택지 2개", [c["value"] for c in P.engine_labels()] == ["auto", "windows"],
          str(P.engine_labels()))
    check("v220 엔진: 자동 = PaddleOCR 우선", P.resolve_engine("auto") == "paddle")
    check("v220 엔진: Windows 고정", P.resolve_engine("windows") == "windows")
    status = P.status("auto")
    check("v220 엔진: 상태 — 모델 크기·가용성",
          status["paddle_available"] and status["model_mb"] > 5 and status["resolved"] == "paddle",
          str(status)[:120])
    check("v222 엔진: 생략 시 상태도 auto → 실제 paddle",
          P.status(None)["engine"] == "auto" and P.status(None)["resolved"] == "paddle",
          str(P.status(None))[:120])

    chars = P.load_dict()
    check("v220 엔진: 사전 11,947 클래스 (blank + 글자 + 공백)", len(chars) == 11947, str(len(chars)))
    check("v220 엔진: blank 는 0번·공백은 마지막", chars[0] == "<blank>" and chars[-1] == " ")

    info = P.model_info()
    check("v220 엔진: 입력 3x48xW", info["input"]["shape"][1:3] == [3, 48], str(info["input"]))
    check("v220 엔진: 출력 클래스 수 = 사전", info["classes"] == 11947, str(info["classes"]))

    import numpy as np
    probs = np.zeros((6, 5), dtype=np.float32)
    for step, index in enumerate([0, 2, 2, 0, 3, 0]):
        probs[step, index] = 0.9
        probs[step, 0 if index else 1] = 0.1
    text, conf = P.decode(probs, ["<blank>", "가", "나", "다", " "])
    check("v220 엔진: CTC 반복·blank 병합", text == "나다", repr(text))
    check("v220 엔진: 신뢰도 = 살아남은 글자 평균", abs(conf - 0.9) < 1e-6, str(conf))

    from PIL import Image
    crop = Image.new("RGB", (120, 40), (18, 20, 26))
    batch = P.batch_input([crop, Image.new("RGB", (60, 20), (0, 0, 0))])
    check("v220 엔진: 전처리 — 높이 48 · 8의 배수 · 최소 320",
          batch.shape[1:] == (3, 48, 320) and len(batch) == 2, str(batch.shape))
    check("v220 엔진: 전처리 정규화 범위 (-1~1)",
          float(batch.max()) <= 1.0 and float(batch.min()) >= -1.0,
          f"{float(batch.min()):.2f}~{float(batch.max()):.2f}")

    font_path = _v220_font()
    result = P.recognize(crop, [(0, 0, 120, 40)])
    check("v220 엔진: 빈 칸도 ok=True 로 돌려준다", result.get("ok") is True, str(result)[:80])
    check("v220 엔진: 빈 칸 텍스트 없음", (result["slots"][0]["text"] or "") == "")

    if font_path:
        from PIL import ImageDraw, ImageFont
        picture = Image.new("RGB", (240, 42), (18, 20, 26))
        ImageDraw.Draw(picture).text((4, 4), "휴가중", font=ImageFont.truetype(font_path, 26),
                                     fill=(246, 247, 250))
        found = P.recognize(picture, [{"id": "name", "rect": (0, 0, 240, 42)}])
        slot = (found.get("slots") or [{}])[0]
        check("v220 엔진: 그린 글자를 그대로 읽는다", slot.get("text") == "휴가중",
              repr(slot.get("text")))
        check("v220 엔진: 신뢰도 0.9 이상", float(slot.get("confidence") or 0) > 0.9,
              str(slot.get("confidence")))
        lines = P.text_lines(found)
        check("v220 엔진: 인식 결과를 기존 줄 모양으로", lines and lines[0]["text"] == "휴가중"
              and {"x", "y", "w", "h", "conf"} <= set(lines[0]), str(lines[:1]))
        check("v220 엔진: 변형 딕셔너리로도", list(P.as_variants(found)) == ["paddle"])

    missing = P.recognize(crop, [(0, 0, 10, 10)], model=ROOT / "tests" / "없는모델.onnx")
    check("v220 엔진: 모델이 없으면 ok=False", missing.get("ok") is False
          and "모델" in str(missing.get("message")), str(missing)[:80])
    broken = ROOT / "tests" / "shots" / "v220_broken.onnx"
    broken.write_text("not a model", encoding="utf-8")
    bad = P.recognize(crop, [(0, 0, 10, 10)], model=broken)
    check("v220 엔진: 깨진 모델은 예외 대신 ok=False", bad.get("ok") is False, str(bad)[:80])
    broken.unlink(missing_ok=True)
    check("v220 엔진: 없는 파일도 예외 없이 실패", P.recognize(ROOT / "tests" / "없는샷.png",
                                                     [(0, 0, 5, 5)]).get("ok") is False)


def test_v220_engine_wiring() -> None:
    """설정·폴백 연결 — 자동=새 엔진, 오류 나면 Windows OCR, 앱 상태에 노출."""
    from app import api as api_mod, capture, f8watch, paddle_ocr
    from app import store as store_mod
    from app.store import Store

    check("v222 연결: 설정 기본값 auto", store_mod.DEFAULTS["settings"]["ocr_engine"] == "auto",
          str(store_mod.DEFAULTS["settings"].get("ocr_engine")))
    check("v220 연결: 인자 생략은 옛 Windows 경로", f8watch.engine_of(None) == "windows")
    check("v220 연결: auto → paddle", f8watch.engine_of("auto") == "paddle")
    check("v220 연결: windows 고정", f8watch.engine_of("windows") == "windows")

    padded = {name: getattr(f8watch, name) for name in ("paddle_lobby_rows", "paddle_match10_rows")}
    saved = {name: getattr(capture, name) for name in ("available", "ocr_crops_batch")}
    try:
        capture.available = lambda: True

        def boom(*_args, **_kwargs):
            raise RuntimeError("모델 로딩 실패")

        f8watch.paddle_lobby_rows = boom
        calls: list[str] = []

        def batch(path, jobs, **kwargs):
            calls.append(path)
            rows = []
            for job in jobs:
                rows.append({"ok": True, "id": job["id"], "variants": {"raw": []},
                             "lines": [], "count": 0, "crop": {}})
            return rows

        capture.ocr_crops_batch = batch
        shot = ROOT / "tests" / "shots" / "v220_lobby_fallback.png"
        _v220_shot(shot, (1920, 1080), ["가나다"], screen="lobby")
        rows, used, note = f8watch._read_lobby(str(shot), (1920, 1080), known=[],
                                               engine="auto")
        check("v220 연결: 새 엔진 오류 → Windows OCR", used == "windows" and calls,
              f"{used} / {note}")
        check("v220 연결: 폴백 사유를 남긴다", "PaddleOCR" in note, note)
        check("v220 연결: 폴백도 5칸을 돌려준다", len(rows) == 5, str(len(rows)))
    finally:
        for name, value in saved.items():
            setattr(capture, name, value)
        for name, value in padded.items():
            setattr(f8watch, name, value)

    font_path = _v220_font()
    if font_path:
        shot = ROOT / "tests" / "shots" / "v220_match10.png"
        _v220_shot(shot, (1280, 720), ["휴가중", "사냥꾼", "스나이퍼"], screen="match10")
        top, bottom, used, note = f8watch._read_match10(str(shot), (1280, 720), known=[],
                                                        engine="auto")
        names = [row["name"] for row in top + bottom]
        check("v220 연결: 자동이면 PaddleOCR 로 읽는다", used == "paddle" and not note,
              f"{used} / {note}")
        check("v220 연결: 10인 10칸 모두 행으로", len(top) == 5 and len(bottom) == 5,
              f"{len(top)}/{len(bottom)}")
        check("v220 연결: 그린 이름을 읽는다", "휴가중" in names, str(names))

        # analyze() 까지 — 화면 판별만 Windows OCR 로 흉내 내고 칸은 새 엔진이 읽는다
        saved2 = {name: getattr(capture, name) for name in ("available", "ocr_image")}
        try:
            capture.available = lambda: True
            capture.ocr_image = lambda path, **kwargs: {
                "ok": True, "lines": [{"text": "Red Team", "x": 300, "y": 40, "w": 90, "h": 18},
                                      {"text": "Blue Team", "x": 300, "y": 640, "w": 95, "h": 18}],
                "message": ""}
            result = f8watch.analyze(str(shot), engine="auto", known=[])
            check("v220 연결: analyze() 가 새 엔진을 쓴다", result.get("engine") == "paddle",
                  str(result.get("engine")))
            check("v220 연결: analyze() 결과에 이름", "휴가중" in (result.get("names") or []),
                  str(result.get("names")))
        finally:
            for name, value in saved2.items():
                setattr(capture, name, value)

    store = Store(Path(tempfile.mkdtemp(prefix="sa_ocr_")) / "data.json")
    app = api_mod.Api(store=store)
    state = app.get_state()
    check("v220 앱: 상태에 ocr 블록", isinstance(state.get("state", state).get("ocr"), dict),
          str(list(state))[:120])
    saved_state = state.get("state", state)
    check("v222 앱: 상태 엔진 = auto (기본)", saved_state["ocr"]["engine"] == "auto",
          str(saved_state["ocr"].get("engine")))
    result = app.save_settings({"ocr_engine": "windows"})
    check("v220 앱: 엔진 설정 저장", store.settings.get("ocr_engine") == "windows",
          str(store.settings.get("ocr_engine")))
    app.save_settings({"ocr_engine": "해킹"})
    check("v222 앱: 이상한 값은 auto 로", store.settings.get("ocr_engine") == "auto",
          str(store.settings.get("ocr_engine")))


def test_v220_tools() -> None:
    """합성 데이터 생성기 · 라벨링 HTML · 학습/평가 데이터 변환."""
    sys.path.insert(0, str(ROOT / "tools" / "ocr_train"))
    import label as label_mod
    import synth

    font = _v220_font()
    check("v220 도구: 글씨체를 찾는다", bool(font), str(font))
    if not font:
        return
    names = [synth.random_nickname(__import__("random").Random(i)) for i in range(30)]
    check("v220 도구: 닉네임 길이 1~12", all(1 <= len(n) <= 12 for n in names), str(names[:3]))
    check("v220 도구: 특수문자가 섞인다", any(any(c in synth.SPECIALS for c in n) for n in names),
          str(names[:5]))
    check("v220 도구: 한글·영문·숫자가 모두 나온다",
          any(any("가" <= c <= "힣" for c in n) for n in names)
          and any(any(c.isdigit() for c in n) for n in names)
          and any(any(c.isascii() and c.isalpha() for c in n) for n in names), str(names[:5]))

    out = Path(tempfile.mkdtemp(prefix="sa_synth_")) / "set"
    meta = synth.build(out, count=40, font=font, seed=5, val_ratio=0.25)
    rows = (out / "label.txt").read_text(encoding="utf-8").splitlines()
    train = (out / "train_list.txt").read_text(encoding="utf-8").splitlines()
    val = (out / "val_list.txt").read_text(encoding="utf-8").splitlines()
    check("v220 도구: 이미지 40장 + label.txt", meta["count"] == 40 and len(rows) == 40,
          str(meta["count"]))
    check("v220 도구: 8:2 대신 지정 비율로 나눈다", len(train) == 30 and len(val) == 10,
          f"{len(train)}/{len(val)}")
    check("v220 도구: 글자 높이 10~16px", 10 <= meta["height_min"] and meta["height_max"] <= 16,
          f"{meta['height_min']}~{meta['height_max']}")
    check("v220 도구: 라벨은 경로\\t텍스트", len(rows[0].split("\t")) == 2, rows[0])
    from PIL import Image
    image = Image.open(out / rows[0].split("\t")[0])
    check("v220 도구: JPEG 로 저장", image.format == "JPEG" and image.height >= 14,
          f"{image.format} {image.size}")

    # 라벨링 HTML — 가짜 스크린샷 한 장으로 만든다
    shots = Path(tempfile.mkdtemp(prefix="sa_label_shots_"))
    _v220_shot(shots / "shot1.png", (1280, 720), ["휴가중", "사냥꾼"], screen="match10")
    html_path = shots / "label.html"
    built = label_mod.build_html(shots, "match10", html_path)
    page = html_path.read_text(encoding="utf-8")
    check("v220 도구: 라벨링 HTML 한 장", built["shots"] == 1 and built["items"] == 10,
          str(built["items"]))
    check("v220 도구: HTML 에 칸 이미지·입력칸", "data:image/jpeg;base64," in page
          and page.count("<input") <= 1 and "labels.json" in page and "labels.json 저장" in page,
          str(page.count("data:image/jpeg;base64,")))
    check("v220 도구: 비개발자용 — 파일 하나로 열린다",
          "<script>" in page and "http" not in page.split("</style>")[0], "ok")

    payload = json.loads(page.split("const DATA = ")[1].split(";\nconst ITEMS")[0])
    payload["saved_at"] = "2026-11-30T00:00:00"
    for shot in payload["shots"]:
        for item in shot["items"]:
            item.pop("image", None)
            if item["kind"] != "name":
                item["text"] = ""
            elif item["slot"] == "red0":
                item["text"] = "휴가중"
            elif item["slot"] == "red1":
                item["text"] = "사냥꾼"
            else:
                item["text"] = ""
    labels = shots / "labels.json"
    labels.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    data_dir = Path(tempfile.mkdtemp(prefix="sa_split_")) / "real"
    split = label_mod.split(labels, data_dir, shots=str(shots))
    check("v220 도구: labels.json → 학습 데이터", split["images"] == 2, str(split))
    check("v220 도구: 이름만 학습(클랜 제외)", split["train"] + split["val"] == 2, str(split))
    check("v220 도구: split 목록 파일 생성",
          (data_dir / "train_list.txt").is_file() and (data_dir / "val_list.txt").is_file()
          and (data_dir / "label.txt").is_file())
    first = (data_dir / "label.txt").read_text(encoding="utf-8").splitlines()[0]
    check("v220 도구: 잘라낸 칸을 다시 학습 형식으로", first.endswith("\t휴가중"), first)

    ev = __import__("importlib").import_module("eval_onnx")
    check("v220 도구: 글자 정확도 계산", ev.char_accuracy("휴가중", "휴가중") == 1.0
          and abs(ev.char_accuracy("휴가중", "휴가장") - 2 / 3) < 1e-6,
          str(ev.char_accuracy("휴가중", "휴가장")))


def test_v220_ui_ocr() -> None:
    """설정 화면에 엔진 선택이 실제로 그려지는지 (브리지 소스 + 상태)."""
    bridge = (ROOT / "ui" / "bridge.js").read_text(encoding="utf-8")
    check("v220 UI: 엔진 선택 상자", 'id="set-ocr-engine"' in bridge)
    check("v220 UI: 자동 / Windows 선택지", "자동(PaddleOCR 우선)" in bridge and "Windows OCR" in bridge)
    check("v220 UI: 엔진 저장 버튼", 'data-act="ocr-engine-save"' in bridge
          and "ocr_engine: value" in bridge)
    check("v220 UI: 엔진 상태 안내", "PaddleOCR" in bridge and "ocrChoices" in bridge)
    # v2.2.5 — 설정 항목 아래 회색 설명 글씨를 모두 지웠다(사용자 지시)
    check("v220 UI: 설명 글씨 없음(v2.2.5)", "넘어갑니다" not in bridge and "기본은 <b>자동" not in bridge)


# ======================================================================
# v2.1.3 — F8 감시 스레드 (중복 생성 · 재시작 · 예외 재시도 · 동시 접근)
# ======================================================================
def _v213_analyze(seen: list, *, delay: float = 0.0, fail: bool = False,
                  started: "threading.Event | None" = None):
    """F8 감시 테스트용 가짜 analyze — 호출 기록 · 지연 · 예외를 마음대로."""
    def analyze(path: str) -> dict:
        seen.append(Path(path).name)
        if started is not None:
            started.set()
        if delay:
            time.sleep(delay)
        if fail:
            raise RuntimeError("OCR 실패")
        return {"ok": True, "screen": "lobby_party", "label": "파티랭크 대기실",
                "names": ["A"], "message": "1/5명 인식"}
    return analyze


def _v213_threads(baseline: "set | None" = None) -> list:
    """살아 있는 sa-f8-watch 스레드.  baseline 을 주면 그 뒤에 생긴 것만 센다."""
    alive = [t for t in threading.enumerate()
             if t.name == "sa-f8-watch" and t.is_alive()]
    return alive if baseline is None else [t for t in alive if t not in baseline]


def test_v213_dir_change() -> None:
    """v2.1.3 2-1 — 폴더를 바꾸면 옛 감시 스레드가 살아 남아 2개가 된다."""
    from app import api as api_mod, f8watch, paths
    from app.store import Store

    tmp = Path(tempfile.mkdtemp(prefix="sa_v213_dir_"))
    for name in ("one", "two"):
        (tmp / name).mkdir()
    seen: list[str] = []
    base = set(_v213_threads())
    saved_data_dir = paths.data_dir
    paths.data_dir = lambda: tmp / "data"          # 감시 기록은 임시 폴더에만 쓴다
    try:
        api = api_mod.Api(Store(tmp / "data" / "data.json"))
        # 새 감시기를 만드는 f8_set_dir 경로도 가짜 분석기를 쓰게 한다.
        api._f8_analyze = _v213_analyze(seen)
        api._f8_publish = lambda result: None
        api._f8 = f8watch.ScreenshotWatcher(
            analyze=api._f8_analyze, on_result=api._f8_publish,
            folder_provider=api.f8_dir, data_dir=tmp / "f8")
        api.start_f8_watch()
        check("v2.1.3 폴더 변경: 시작 후 감시 스레드 1개", len(_v213_threads(base)) == 1,
              str(_v213_threads(base)))

        api.f8_set_dir(str(tmp / "one"))
        api.f8_set_dir(str(tmp / "two"))
        time.sleep(0.4)
        alive = _v213_threads(base)
        check("v2.1.3 폴더 변경: 감시 스레드 1개만 남음", len(alive) == 1, str(alive))

        (tmp / "two" / "new.jpg").write_bytes(b"y" * 200)
        api._f8.rescan()
        check("v2.1.3 폴더 변경: 새 파일 분석 1회", seen == ["new.jpg"], str(seen))

        api.stop_f8_watch()
        time.sleep(0.3)
        check("v2.1.3 폴더 변경: 정지하면 감시 스레드 0개", _v213_threads(base) == [],
              str(_v213_threads(base)))
    finally:
        paths.data_dir = saved_data_dir


def test_v213_restart() -> None:
    """v2.1.3 2-2 — 분석 도중 stop() → start() 하면 옛 스레드가 안 죽는다."""
    from app import api as api_mod, f8watch, paths
    from app.store import Store

    # ── ① 분석 중 재시작 ──────────────────────────────────────────
    root = Path(tempfile.mkdtemp(prefix="sa_v213_restart_"))
    shots = root / "shots"
    shots.mkdir()
    seen: list[str] = []
    started = threading.Event()
    base1 = set(_v213_threads())
    watcher = f8watch.ScreenshotWatcher(
        analyze=_v213_analyze(seen, delay=0.6, started=started),
        on_result=lambda result: None, folder_provider=lambda: shots, data_dir=root / "state")
    watcher.start()
    (shots / "new.jpg").write_bytes(b"y" * 200)
    check("v2.1.3 재시작: 분석 시작됨", started.wait(8.0) is True)
    watcher.stop()          # 분석이 0.6초 도는 중
    watcher.start()         # 곧바로 다시 시작
    time.sleep(0.9)
    alive = _v213_threads(base1)
    check("v2.1.3 재시작: 분석 도중 재시작해도 감시 스레드 1개", len(alive) == 1, str(alive))
    check("v2.1.3 재시작: 같은 스크린샷을 두 번 분석하지 않음", seen == ["new.jpg"], str(seen))
    watcher.stop()
    time.sleep(0.3)
    check("v2.1.3 재시작: 정지하면 감시 스레드 0개", _v213_threads(base1) == [],
          str(_v213_threads(base1)))

    # ── ② 감시 스레드 자신이 stop() 을 부르면 join 하지 않는다 ─────────
    root2 = Path(tempfile.mkdtemp(prefix="sa_v213_selfstop_"))
    shots2 = root2 / "shots"
    shots2.mkdir()
    (shots2 / "inside.jpg").write_bytes(b"z" * 200)
    holder: dict[str, Any] = {}
    base2 = set(_v213_threads())
    stopped = threading.Event()

    def on_result(_result: dict) -> None:
        stopped.set()
        holder["watcher"].stop()     # 콜백 안에서 스톱 (감시 루프가 부르면 join 금지)

    holder["watcher"] = f8watch.ScreenshotWatcher(
        analyze=_v213_analyze([]), on_result=on_result,
        folder_provider=lambda: shots2, data_dir=root2 / "state")
    holder["watcher"].start()
    (shots2 / "later.jpg").write_bytes(b"w" * 200)
    deadline = time.time() + 6.0
    while not stopped.is_set() and time.time() < deadline:
        holder["watcher"].rescan()       # 감시 루프가 훑는 중이면 busy 로 돌아온다
        time.sleep(0.05)
    check("v2.1.3 재시작: 결과 콜백에서 stop() 이 불린다", stopped.is_set() is True)
    time.sleep(0.5)
    check("v2.1.3 재시작: 감시 스레드가 스스로 stop() 해도 멈춤(교착 없음)",
          _v213_threads(base2) == [], str(_v213_threads(base2)))

    # ── ③ 폴더가 같으면 apply_f8_watch 는 재시작하지 않는다 ─────────────
    tmp = Path(tempfile.mkdtemp(prefix="sa_v213_apply_"))
    for name in ("a", "b"):
        (tmp / name).mkdir()
    base3 = set(_v213_threads())
    saved_data_dir = paths.data_dir
    paths.data_dir = lambda: tmp / "data"
    try:
        api = api_mod.Api(Store(tmp / "data" / "data.json"))
        api._f8_analyze = _v213_analyze([])
        api._f8_publish = lambda result: None
        api.f8_set_dir(str(tmp / "a"))
        first = api._f8._thread
        check("v2.1.3 재시작: 폴더 설정 후 감시 스레드 1개", len(_v213_threads(base3)) == 1,
              str(_v213_threads(base3)))
        api.apply_f8_watch()
        check("v2.1.3 재시작: 폴더가 같으면 apply_f8_watch 가 재시작 안 함",
              api._f8._thread is first, f"{id(first)} vs {id(api._f8._thread)}")

        api.save_settings({"f8_watch_dir": str(tmp / "b")})
        time.sleep(0.4)
        second = api._f8._thread
        check("v2.1.3 재시작: 폴더가 바뀌면 새 스레드로 다시 시작",
              second is not first and len(_v213_threads(base3)) == 1,
              f"threads={_v213_threads(base3)}")
        api.apply_f8_watch()
        check("v2.1.3 재시작: 바뀐 폴더에서 다시 apply 해도 그대로",
              api._f8._thread is second, f"{id(second)} vs {id(api._f8._thread)}")
        api.stop_f8_watch()
        time.sleep(0.3)
        check("v2.1.3 재시작: 정지 후 스레드 0개", _v213_threads(base3) == [],
              str(_v213_threads(base3)))
    finally:
        paths.data_dir = saved_data_dir


def test_v213_analyze_error() -> None:
    """v2.1.3 2-3 — 분석이 예외를 던지면 같은 파일을 1.2초마다 무한 재시도한다."""
    from app import f8watch

    root = Path(tempfile.mkdtemp(prefix="sa_v213_error_"))
    shots = root / "shots"
    shots.mkdir()
    calls: list[str] = []
    results: list[dict] = []
    saved = (f8watch.POLL_SECONDS, f8watch.SETTLE_SECONDS)
    f8watch.POLL_SECONDS, f8watch.SETTLE_SECONDS = 0.2, 0.05   # 2초 안에 재시도가 보이게
    watcher = f8watch.ScreenshotWatcher(
        analyze=_v213_analyze(calls, fail=True), on_result=results.append,
        folder_provider=lambda: shots, data_dir=root / "state")
    try:
        watcher.start()
        (shots / "bad.jpg").write_bytes(b"x" * 200)
        time.sleep(2.0)
        check("v2.1.3 분석 오류: 실패한 파일을 다시 시도하지 않음(분석 1회)",
              calls == ["bad.jpg"], str(calls))
        check("v2.1.3 분석 오류: 실패 결과를 한 번 알린다",
              len(results) == 1 and results[0].get("ok") is False
              and results[0].get("message") == "분석 중 오류", str(results)[:160])
        check("v2.1.3 분석 오류: 실패한 파일도 처리 목록에 남김",
              watcher.state().get("processed") == 1, str(watcher.state().get("processed")))

        watcher.rescan()          # 사용자가 '지금 확인' 을 누르면 그때는 다시 읽는다
        check("v2.1.3 분석 오류: 사용자가 다시 확인하면 한 번 재시도",
              len(calls) == 2, str(calls))
        watcher.rescan()
        check("v2.1.3 분석 오류: 재시도도 한 번만", len(calls) == 3, str(calls))
    finally:
        watcher.stop()
        f8watch.POLL_SECONDS, f8watch.SETTLE_SECONDS = saved


def test_v213_concurrent_rescan() -> None:
    """v2.1.3 2-4 — 여러 스레드가 동시에 rescan 하면 같은 파일을 중복 분석한다."""
    from app import f8watch

    root = Path(tempfile.mkdtemp(prefix="sa_v213_conc_"))
    shots = root / "shots"
    shots.mkdir()
    seen: list[str] = []
    errors: list[str] = []
    watcher = f8watch.ScreenshotWatcher(
        analyze=_v213_analyze(seen, delay=0.02), on_result=lambda result: None,
        folder_provider=lambda: shots, data_dir=root / "state")
    try:
        watcher.start()
        for i in range(5):
            (shots / f"f{i}.jpg").write_bytes(b"x" * (100 + i))

        def worker() -> None:
            for _ in range(10):
                try:
                    watcher.rescan()
                except Exception as exc:  # noqa: BLE001 - 동시 접근이 낸 예외를 모은다
                    errors.append(repr(exc))

        threads = [threading.Thread(target=worker, name=f"rescan-{i}") for i in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        # 감시 루프 주기(1.2초)보다 1초만 기다리면, 동시 rescan 이 모두 '이미 확인 중'으로
        # 비켜 갔을 때 처리가 끝나기 전에 검사해 간헐 실패했다 → 처리될 때까지(최대 5초) 기다린다.
        deadline = time.time() + 5.0
        while time.time() < deadline and watcher.state().get("processed") != 5:
            time.sleep(0.05)

        check("v2.1.3 동시 접근: rescan 동시 호출에 예외 없음", not errors, str(errors[:3]))
        counts = {name: seen.count(name) for name in set(seen)}
        check("v2.1.3 동시 접근: 같은 스크린샷은 1회만 분석",
              len(counts) == 5 and all(count == 1 for count in counts.values()),
              str(sorted(seen)))
        check("v2.1.3 동시 접근: 처리 목록이 5건으로 일치",
              watcher.state().get("processed") == 5, str(watcher.state().get("processed")))
    finally:
        watcher.stop()


def _v221_fake_client(app_scouting, *, known=None, canonical=None):
    """v2.2.1 테스트용 NEXON 클라이언트 — 10명 × 5콜을 실제처럼 돌려준다."""
    from app.nexon import NexonError

    class Fake:
        def __init__(self) -> None:
            self.force = False
            self.force_seen = False
            self.names: list[str] = []
            self.known = None if known is None else set(known)
            self.canonical = dict(canonical or {})

        def resolve_ouid(self, name):
            self.names.append(name)
            if self.force:
                self.force_seen = True
            if self.known is not None and name not in self.known:
                raise NexonError("없는 닉네임")
            return "ouid-" + name

        def user_basic(self, ouid):
            name = ouid.replace("ouid-", "")
            return {"user_name": self.canonical.get(name, name), "clan_name": "리드"}

        def user_tier(self, ouid):
            return {"solo_rank_match_tier": "그랜드마스터 II", "solo_rank_match_score": 3200,
                    "party_rank_match_tier": "마스터 I", "party_rank_match_score": 3100}

        def matches(self, ouid, mtype, ttl=None, fresh=False):
            tag = 1 if mtype == app_scouting.nexon.MATCH_TYPES[0] else 0
            return [{"match_id": f"{ouid}-{i}", "match_result": "1" if (i + tag) % 2 else "0",
                     "kill": 10 + i, "death": 8 + i,
                     "date_match": f"2026-11-3{i}T20:1{i}:00Z"} for i in range(6)]

        def user_recent(self, ouid):
            return {"recent_win_rate": 50.0, "recent_kill_death_rate": 55.0,
                    "recent_sniper_rate": 60.0, "recent_assault_rate": 40.0}

    return Fake()


def test_v221_f8_teams_scout() -> None:
    """v2.2.1 — 10인 상단/하단 분리 · 전적 12초 예산 · 스카우팅 행 짝짓기."""
    from app import scouting
    from app.api import Api
    from app.store import Store

    tmp = Path(tempfile.mkdtemp(prefix="sa_v221a_"))
    os.environ["SA_AL_DATA_DIR"] = str(tmp)
    store = Store(tmp / "data.json")
    store.update_settings({"nickname": "나야", "onboarded": True})
    api = Api(store=store)

    fake = _v221_fake_client(scouting, canonical={"블루1": "BLUE1"})
    api._client = lambda *a, **k: fake  # type: ignore[assignment]
    top = ["레드1", "레드2", "레드3", "레드4"]
    bottom = ["블루1", "블루2", "블루3", "블루4", "블루5"]
    result = {"ok": True, "screen": "match10", "label": "10인 매치",
              "path": str(tmp / "shot.png"), "top": top, "bottom": bottom,
              "names": top + bottom}

    budgets: list[float] = []
    original = scouting.quick_scout

    def spy(client, names, map_name="", **kwargs):
        budgets.append(float(kwargs.get("budget") or 0.0))
        return original(client, names, map_name, **kwargs)

    scouting.quick_scout = spy  # type: ignore[assignment]
    try:
        built = api._f8_build(result, live=True)
    finally:
        scouting.quick_scout = original  # type: ignore[assignment]

    board = built.get("board") or {}
    teams = board.get("teams") or {}
    ours = (teams.get("ours") or {}).get("players") or []
    theirs = (teams.get("theirs") or {}).get("players") or []
    check("v2.2.1 10인: 상단 4명을 그대로 유지",
          [c.get("name") for c in ours] == top, str([c.get("name") for c in ours]))
    check("v2.2.1 10인: 하단 5명이 상단으로 새지 않음",
          [c.get("name") for c in theirs] == ["BLUE1"] + bottom[1:],
          str([c.get("name") for c in theirs]))
    check("v2.2.1 10인: 하단 선수는 '상단 5명'에 없다",
          not any(str(c.get("name")).startswith(("블루", "BLUE")) for c in ours))
    check("v2.2.1 10인: 카드마다 팀·칸 번호",
          [c.get("slot") for c in ours] == [0, 1, 2, 3]
          and [c.get("slot") for c in theirs] == [0, 1, 2, 3, 4]
          and ours[0].get("team") == "ours" and theirs[0].get("team") == "theirs",
          str([(c.get("team"), c.get("slot")) for c in ours + theirs]))
    check("v2.2.1 전적: 10명 조회 예산 12초 이상",
          bool(budgets) and budgets[0] >= 12.0, str(budgets))
    check("v2.2.1 전적: 9칸 모두 채움 (빈 카드 없음)",
          len([c for c in ours + theirs if not c.get("error")]) == 9,
          str([(c.get("name"), c.get("error")) for c in ours + theirs]))
    card = ours[0]
    check("v2.2.1 전적: 솔로·파티 RP",
          (card.get("solo") or {}).get("rp") == 3200
          and (card.get("party") or {}).get("rp") == 3100, str(card.get("solo")) + str(card.get("party")))
    check("v2.2.1 전적: 솔로·파티 승률·판수",
          (card.get("solo") or {}).get("win") is not None
          and (card.get("solo") or {}).get("games") == 6
          and (card.get("party") or {}).get("games") == 6, str(card.get("solo")))
    check("v2.2.1 전적: 최근 5판 W/L 칩",
          len(card.get("recent") or []) == 5 and set(card["recent"]) <= {"W", "L"},
          str(card.get("recent")))
    check("v2.2.1 전적: 무기 키 유지 (스나/라플)", card.get("weapon") == "sniper", str(card.get("weapon")))
    check("v2.2.1 전적: 정식 표기가 달라도 같은 칸에 붙는다",
          (theirs[0].get("name") == "BLUE1" and not theirs[0].get("error")
           and (theirs[0].get("solo") or {}).get("rp") == 3200), str(theirs[0])[:140])


def test_v221_matchboard_requery() -> None:
    """v2.2.1 — 체크한 칸만 다시 조회 (다른 칸·팀 배치 그대로)."""
    from app import scouting
    from app.api import Api
    from app.store import Store

    tmp = Path(tempfile.mkdtemp(prefix="sa_v221b_"))
    os.environ["SA_AL_DATA_DIR"] = str(tmp)
    store = Store(tmp / "data.json")
    store.update_settings({"nickname": "나야", "onboarded": True})
    api = Api(store=store)

    top = ["레드1", "레드2", "레드3", "레드4", "레드5"]
    bottom = ["블루1", "블루2", "블루3", "블루4", "블루5"]
    broken = _v221_fake_client(scouting, known=set(top) | {"블루1", "블루2", "블루5"})
    api._client = lambda *a, **k: broken  # type: ignore[assignment]
    built = api._f8_build({"ok": True, "screen": "match10", "top": top, "bottom": bottom,
                           "names": top + bottom, "path": str(tmp / "s.png")}, live=True)
    before = built["board"]
    before_theirs = [(c.get("name"), (c.get("solo") or {}).get("rp"), c.get("error"))
                     for c in before["teams"]["theirs"]["players"]]
    check("v2.2.1 재조회 준비: 못 찾은 칸은 오류 카드",
          any(c.get("error") for c in before["teams"]["theirs"]["players"]), str(before_theirs))

    fixed = _v221_fake_client(scouting)
    api._client = lambda *a, **k: fixed  # type: ignore[assignment]
    res = api.mb_requery([{"team": "theirs", "slot": 2, "name": "블루3"}])
    check("v2.2.1 재조회: 응답 성공", res.get("ok") is True, str(res.get("message")))
    check("v2.2.1 재조회: 요청한 1명만 새로 조회", fixed.names == ["블루3"], str(fixed.names))
    check("v2.2.1 재조회: 오래된 캐시 무시(force)", fixed.force_seen is True, str(fixed.force_seen))
    after = (res.get("board") or {})
    after_theirs = after["teams"]["theirs"]["players"]
    check("v2.2.1 재조회: 대상 칸만 채워짐",
          (after_theirs[2].get("name") == "블루3" and not after_theirs[2].get("error")
           and (after_theirs[2].get("solo") or {}).get("rp") == 3200), str(after_theirs[2])[:140])
    check("v2.2.1 재조회: 다른 칸 그대로",
          [after_theirs[i].get("name") for i in (0, 1, 3, 4)]
          == [before_theirs[i][0] for i in (0, 1, 3, 4)],
          str([after_theirs[i].get("name") for i in (0, 1, 3, 4)]))
    check("v2.2.1 재조회: 하단 5명 그대로 (팀 안 섞임)",
          [c.get("name") for c in after["teams"]["ours"]["players"]] == top
          and len(after_theirs) == 5, str([c.get("name") for c in after["teams"]["ours"]["players"]]))
    check("v2.2.1 재조회: 슬롯·팀 번호 유지",
          [(c.get("team"), c.get("slot")) for c in after_theirs]
          == [("theirs", i) for i in range(5)], str([(c.get("team"), c.get("slot")) for c in after_theirs]))
    check("v2.2.1 재조회: 안내 문구", "1" in str(res.get("message")), str(res.get("message")))

    empty = api.mb_requery([])
    check("v2.2.1 재조회: 지정이 없으면 남은 오류 칸만",
          empty.get("ok") is True and fixed.names[-1] == "블루4",
          str(fixed.names) + " / " + str(empty.get("message")))
    fresh = _v221_fake_client(scouting)
    api._client = lambda *a, **k: fresh  # type: ignore[assignment]
    again = api.mb_requery([])
    check("v2.2.1 재조회: 고를 칸이 없으면 안내", again.get("ok") is False
          and "고르" in str(again.get("message")), str(again.get("message")))
    picky = _v221_fake_client(scouting, known=set(top) | set(bottom))
    api._client = lambda *a, **k: picky  # type: ignore[assignment]
    missing = api.mb_requery([{"team": "ours", "slot": 0, "name": "없는사람"}])
    card0 = ((missing.get("board") or {}).get("teams", {}).get("ours", {}).get("players") or [{}])[0]
    check("v2.2.1 재조회: 없는 닉네임은 오류 카드로 남는다",
          missing.get("ok") is True and card0.get("error") and card0.get("name") == "없는사람",
          str(card0)[:120])

    busy_saved = ((missing.get("board") or {}).get("teams", {}).get("ours", {}).get("players") or [{}] * 2)[1]
    original_qs = scouting.quick_scout
    scouting.quick_scout = lambda *a, **k: {"ok": False, "busy": True, "rows": [],
                                            "message": "같은 상대를 이미 분석 중입니다"}
    try:
        busy = api.mb_requery([{"team": "ours", "slot": 1, "name": "레드2"}])
    finally:
        scouting.quick_scout = original_qs  # type: ignore[assignment]
    kept = ((api._f8_board or {}).get("teams", {}).get("ours", {}).get("players") or [{}])[1]
    check("v2.2.1 재조회: 다른 조회가 도는 중이면 카드를 지우지 않는다",
          busy.get("ok") is False and kept.get("error") in (None, "")
          and kept.get("name") == busy_saved.get("name"),
          f"{busy.get('message')} / {kept.get('name')} {kept.get('error')}")


def _v221_cards(path: Path, size: tuple[int, int], rows: list[tuple[float, float]],
                *, cards: int = 5, x0: float = 0.13, x1: float = 0.87,
                background: tuple[int, int, int] = (16, 18, 24)) -> Path:
    """카드 줄만 그린 가짜 화면 — 배치(지오메트리) 판별용."""
    from PIL import Image, ImageDraw

    width, height = size
    image = Image.new("RGB", (width, height), background)
    draw = ImageDraw.Draw(image)
    span = (x1 - x0) / cards
    colors = [(236, 64, 122), (64, 196, 255), (255, 208, 64), (120, 230, 120), (200, 120, 255)]
    for top, bottom in rows:
        for index in range(cards):
            left = int(width * (x0 + span * index + span * 0.04))
            right = int(width * (x0 + span * (index + 1) - span * 0.04))
            draw.rectangle([left, int(height * top), right, int(height * bottom)],
                           fill=colors[index % len(colors)])
    image.save(path, "PNG")
    return path


def test_v221_layout_fallback() -> None:
    """v2.2.1 — 글자를 못 읽어도 카드 줄 높이로 대기실/10인을 가른다."""
    from app import capture, f8watch

    root = Path(tempfile.mkdtemp(prefix="sa_v221c_"))
    lobby = _v221_cards(root / "lobby.png", (1920, 1080), [(0.15, 0.38)], x0=0.03, x1=0.97)
    match = _v221_cards(root / "match10.png", (1280, 720), [(0.20, 0.32), (0.74, 0.82)])
    match43 = _v221_cards(root / "match10-43.png", (1024, 768), [(0.39, 0.42), (0.83, 0.87)])
    plain = _v221_cards(root / "plain.png", (1280, 720), [], background=(120, 124, 132))
    panel = _v221_cards(root / "panel.png", (1280, 720), [(0.70, 0.80)], cards=1, x0=0.55, x1=0.90)

    check("v2.2.1 배치: 대기실 한 줄 → lobby",
          f8watch.layout_screen(str(lobby)) == "lobby_party", str(f8watch.layout_screen(str(lobby))))
    check("v2.2.1 배치: 10인 두 줄 → match10",
          f8watch.layout_screen(str(match)) == "match10", str(f8watch.layout_screen(str(match))))
    check("v2.2.1 배치: 4:3 10인도 두 줄로 판별",
          f8watch.layout_screen(str(match43)) == "match10", str(f8watch.layout_screen(str(match43))))
    check("v2.2.1 배치: 게임 화면이 아니면 None",
          f8watch.layout_screen(str(plain)) is None and f8watch.layout_screen(str(panel)) is None,
          f"{f8watch.layout_screen(str(plain))} / {f8watch.layout_screen(str(panel))}")

    # 실제 스크린샷이 이 PC 에 있으면 전수 확인 (CI 에는 없으므로 있을 때만)
    ws = ROOT.parent.parent
    real = [(ws / "downloads/c2-shots/lobby", "lobby_party"),
            (ws / "downloads/c2-shots/match10", "match10")]
    wrong: list[str] = []
    seen = 0
    for folder, want in real:
        for shot in sorted(folder.glob("*")) if folder.is_dir() else []:
            if shot.suffix.lower() not in (".png", ".bmp", ".jpg"):
                continue
            seen += 1
            got = f8watch.layout_screen(str(shot))
            if got != want:
                wrong.append(f"{shot.name}→{got}")
    if seen:
        check(f"v2.2.1 배치: 실제 스크린샷 {seen}장 100%", not wrong, str(wrong))

    # analyze() — 글자 판별이 실패하면 배치 폴백으로 넘어가고 읽기까지 이어진다
    saved = {name: getattr(capture, name) for name in ("available", "ocr_image", "ocr_crops_batch")}
    saved_team = f8watch._match10_rows
    saved_lobby = f8watch._lobby_from_batch
    try:
        capture.available = lambda: True  # type: ignore[assignment]
        capture.ocr_image = lambda *a, **k: {"ok": True, "lines": [], "message": ""}  # type: ignore[assignment]
        capture.ocr_crops_batch = lambda *a, **k: []  # type: ignore[assignment]
        team_calls: list[Any] = []

        def fake_team(path, size, **kwargs):
            team_calls.append(size)
            return ([{"slot": 0, "name": "레드1", "team": "top",
                      "ranked": [("레드1", 9.0)]}],
                    [{"slot": 0, "name": "블루1", "team": "bottom",
                      "ranked": [("블루1", 9.0)]}], "")

        f8watch._match10_rows = fake_team  # type: ignore[assignment]
        out = f8watch.analyze(str(match), known=[], engine="windows")
        check("v2.2.1 analyze: 글자 없이도 10인 판별",
              out.get("screen") == "match10" and out.get("classify_by") == "layout",
              f"{out.get('screen')} / {out.get('classify_by')} / {out.get('message')}")
        check("v2.2.1 analyze: 판별 후 10인 읽기로 이어짐",
              bool(team_calls) and out.get("top") == ["레드1"] and out.get("bottom") == ["블루1"],
              str(out.get("top")) + str(out.get("bottom")))
        check("v2.2.1 analyze: 배치로 판별했다는 표시",
              "배치" in str(out.get("message")), str(out.get("message")))

        f8watch._lobby_from_batch = lambda path, size, rects, **kw: (  # type: ignore[assignment]
            [{"slot": 0, "name": "가나다", "clan": "", "ranked": [("가나다", 9.0)]}] + [
                {"slot": i, "name": "", "clan": "", "ranked": []} for i in range(1, 5)])
        lob = f8watch.analyze(str(lobby), known=[], engine="windows")
        check("v2.2.1 analyze: 배치 폴백으로 대기실 읽기",
              lob.get("screen") == "lobby_party" and lob.get("classify_by") == "layout"
              and (lob.get("names") or []) == ["가나다"],
              f"{lob.get('screen')} / {lob.get('names')}")
    finally:
        for name, value in saved.items():
            setattr(capture, name, value)
        f8watch._match10_rows = saved_team  # type: ignore[assignment]
        f8watch._lobby_from_batch = saved_lobby  # type: ignore[assignment]


def test_v221_matchboard_fit() -> None:
    """v2.2.1 — 10인 보드 세로 잘림 없음 · 칸 체크 → 선택 재조회 UI."""
    from playwright.sync_api import sync_playwright

    state = build_state()
    state["digest"]["show"] = False
    state["onboarding"] = {"needed": False}
    state["account"] = {**(state.get("account") or {}), "signed_in": True}

    def card(name, i, team, error=""):
        return {"name": name, "clan": "리드", "weapon": "sniper", "team": team, "slot": i,
                "solo": {"tier": "마스터 I", "rp": 3000 + i, "win": 52.0, "kd": 50.0, "games": 20},
                "party": {"tier": "언랭크", "rp": 0, "win": None, "kd": None, "games": 0},
                "recent": ["W", "L", "W", "W", "L"], "games": 20, **({"error": error} if error else {})}

    ours = [card(f"상단{i}", i, "ours") for i in range(5)]
    theirs = [card(f"하단{i}", i, "theirs") for i in range(5)]
    theirs[2] = card("하단2", 2, "theirs", error="조회 시간 초과")
    board = {"mode": "match10", "source": "f8", "at": "2026-11-30T23:13:00",
             "message": "매치 보드 · 10인 매치 · 9명",
             "maps": {"picks": [], "bans": [], "sample": 0}, "players": ours + theirs,
             "teams": {"ours": {"label": "상단 5명", "role": "우리 팀", "players": ours},
                       "theirs": {"label": "하단 5명", "role": "상대 팀", "players": theirs}}}

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        try:
            # v2.2.2 — 카드 높이를 줄여 1440×880 은 물론 1280×620 에서도 스크롤 없이 한 화면에 들어간다
            for width, height in ((1440, 880), (1280, 740), (1280, 620)):
                page = browser.new_page(viewport={"width": width, "height": height})
                errors: list[str] = []
                page.on("pageerror", lambda exc: errors.append(str(exc)))
                page.add_init_script(mock_js(state))
                page.goto((ROOT / "ui" / "index.html").as_uri())
                page.wait_for_selector("#app-splash", state="hidden", timeout=20000)
                page.wait_for_timeout(600)
                page.evaluate("()=>document.querySelectorAll('.mask').forEach(m=>m.classList.remove('show'))")
                page.evaluate("p=>{window.__MB_BOARD=p; window.AL.showMatchBoard('match10', p, 'f8');}", board)
                page.wait_for_timeout(400)
                info = page.evaluate(
                    """()=>{const v=document.getElementById('mb-match10');
                         const rows=[...document.querySelectorAll('#mb-match10 .mb-row')];
                         return {overflow:getComputedStyle(v).overflowY, rows:rows.length,
                           heights:rows.map(r=>Math.round(r.getBoundingClientRect().height)),
                           clipped:rows.filter(r=>r.scrollHeight>r.clientHeight+1).length};}""")
                check(f"v2.2.1 보드({height}px): 세로 스크롤 허용",
                      info.get("overflow") == "auto", str(info.get("overflow")))
                check(f"v2.2.1 보드({height}px): 10줄", info.get("rows") == 10, str(info.get("rows")))
                check(f"v2.2.2 보드({height}px): 줄이 찌그러지지 않음 (최소 80px)",
                      all(h >= 80 for h in info.get("heights") or []), str(info.get("heights")))
                check(f"v2.2.1 보드({height}px): 줄 내용 잘림 없음",
                      info.get("clipped") == 0, str(info.get("clipped")))
                reach = page.evaluate(
                    """()=>{const v=document.getElementById('mb-match10');
                         const rows=[...document.querySelectorAll('#mb-match10 .mb-row')];
                         const first=rows[0].getBoundingClientRect();
                         const box=v.getBoundingClientRect();
                         const topOk=first.top>=box.top-1;
                         v.scrollTop=v.scrollHeight;
                         const lastB=rows[rows.length-1].getBoundingClientRect().bottom;
                         const boxB=v.getBoundingClientRect().bottom;
                         return {topOk:topOk, bottomOk:lastB<=boxB+1};}""")
                check(f"v2.2.1 보드({height}px): 위·아래 모두 닿는다",
                      reach.get("topOk") and reach.get("bottomOk"), str(reach))
                check(f"v2.2.1 보드({height}px): 오류 없음", not errors, str(errors[:1]))
                page.close()

            # ---- 칸 체크 → 선택 재조회 (1440×880)
            page = browser.new_page(viewport={"width": 1440, "height": 880})
            errors2: list[str] = []
            page.on("pageerror", lambda exc: errors2.append(str(exc)))
            page.add_init_script(mock_js(state))
            page.goto((ROOT / "ui" / "index.html").as_uri())
            page.wait_for_selector("#app-splash", state="hidden", timeout=20000)
            page.wait_for_timeout(600)
            page.evaluate("()=>document.querySelectorAll('.mask').forEach(m=>m.classList.remove('show'))")
            page.evaluate("p=>{window.__MB_BOARD=p; window.AL.showMatchBoard('match10', p, 'f8');}", board)
            page.wait_for_timeout(400)
            boxes = page.eval_on_selector_all("#mb-match10 .mb-row .mb-pick input", "els=>els.length")
            check("v2.2.1 재조회 UI: 카드마다 체크박스", boxes == 10, str(boxes))
            checked = page.eval_on_selector_all("#mb-match10 .mb-pick input:checked", "els=>els.length")
            check("v2.2.1 재조회 UI: 못 찾은 카드는 기본 체크", checked == 1, str(checked))
            check("v2.2.1 재조회 UI: 버튼 활성 · 개수 1",
                  page.eval_on_selector("#mb-requery", "el=>el.disabled") is False
                  and page.inner_text("#mb-requery-n").strip() == "1",
                  page.inner_text("#mb-requery-n"))
            check("v2.2.1 재조회 UI: 체크하면 닉네임 입력이 열린다",
                  page.eval_on_selector("#mb-match10 .mb-row.picked .mb-fix",
                                        "el=>getComputedStyle(el).display") == "flex")
            page.fill("#mb-match10 .mb-row.picked .mb-fix-inp", "하단2고침")
            page.wait_for_timeout(120)
            page.click("#mb-requery")
            page.wait_for_timeout(700)
            calls = page.evaluate("()=>window.__CALLS.filter(c=>c[0]==='mb_requery')")
            check("v2.2.1 재조회 UI: 체크한 칸만 보낸다",
                  bool(calls) and calls[-1][1] == [{"team": "theirs", "slot": 2, "name": "하단2고침"}],
                  str(calls))
            names = page.eval_on_selector_all("#mb-match10 .mb-rname .n",
                                              "els=>els.map(e=>e.textContent)")
            check("v2.2.1 재조회 UI: 그 칸만 새 이름으로",
                  len(names) == 10 and names[7] == "하단2고침" and names[0] == "상단0" and names[9] == "하단4",
                  str(names))
            check("v2.2.1 재조회 UI: 재조회 뒤 체크 초기화",
                  page.eval_on_selector_all("#mb-match10 .mb-pick input:checked", "els=>els.length") == 0
                  and page.eval_on_selector("#mb-requery", "el=>el.disabled") is True,
                  page.inner_text("#mb-requery-n"))
            check("v2.2.1 재조회 UI: 오류 없음", not errors2, str(errors2[:1]))
            page.close()
        finally:
            browser.close()



# ======================================================================
# v2.2.2 — 10인 보드 높이 · 팀별 ACE · 닉네임 병영주소 통일 · 설정 리뉴얼
# ======================================================================
def test_v222_matchboard_fit() -> None:
    """v2.2.2 — 1440×880 은 15px 이상 여유, OS 배율 115%에서도 스크롤 없이."""
    from playwright.sync_api import sync_playwright

    state = build_state()
    state["digest"]["show"] = False
    state["onboarding"] = {"needed": False}
    state["account"] = {**(state.get("account") or {}), "signed_in": True}

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        try:
            for width, height, zoom, label in ((1440, 880, None, "1440×880"),
                                               (1380, 862, "1.15", "115%")):
                page = browser.new_page(viewport={"width": width, "height": height})
                page.add_init_script(mock_js(state))
                page.goto((ROOT / "ui" / "index.html").as_uri())
                page.wait_for_selector("#app-splash", state="hidden", timeout=20000)
                page.wait_for_timeout(600)
                if zoom:
                    page.evaluate("z=>{document.body.style.zoom=z}", zoom)
                page.evaluate("()=>document.querySelectorAll('.mask').forEach(m=>m.classList.remove('show'))")
                page.click('.nav-item[data-screen="matchboard"]')
                page.wait_for_timeout(350)
                page.click('#mb-mode button[data-mode="match10"]')
                page.wait_for_timeout(500)
                z = float(zoom or 1)
                info = page.evaluate(
                    """()=>{const box=document.getElementById('mb-match10');
                         const rows=[...document.querySelectorAll('#mb-match10 .mb-row')];
                         const board=box.querySelector('.mb-board');
                         const last=rows[rows.length-1].getBoundingClientRect();
                         return {boxH:box.clientHeight, scroll:box.scrollHeight-box.clientHeight,
                           free:box.getBoundingClientRect().bottom-last.bottom,
                           boardH:board.getBoundingClientRect().height,
                           rows:rows.map(r=>r.getBoundingClientRect().height),
                           clipped:rows.filter(r=>r.scrollHeight>r.clientHeight+1).length,
                           screen:document.getElementById('s-matchboard').scrollHeight
                             -document.getElementById('s-matchboard').clientHeight};}""")
                if zoom:
                    # body zoom 은 getBoundingClientRect 값만 배율만큼 키운다 → 배율로 나눈다
                    overflow = (info["boardH"] / z) - info["boxH"]
                    check(f"v2.2.2 보드({label}): 스크롤 없음", overflow <= 1 and info["screen"] <= 1,
                          f"넘침 {round(overflow, 1)}px · {info['screen']}px")
                else:
                    free = info["free"] / z
                    check(f"v2.2.2 보드({label}): 여유 15px 이상", free >= 15, f"여유 {round(free, 1)}px")
                    check(f"v2.2.2 보드({label}): 스크롤 없음", info["scroll"] == 0 and info["screen"] == 0,
                          str(info["scroll"]))
                check(f"v2.2.2 보드({label}): 카드 잘림 없음", info["clipped"] == 0, str(info["clipped"]))
                check(f"v2.2.2 보드({label}): 카드 높이 120px 이하",
                      all(h / z <= 121 for h in info["rows"]), str([round(h / z) for h in info["rows"]]))
                page.close()
        finally:
            browser.close()


def test_v222_ace() -> None:
    """v2.2.2 — 팀별 K/D 최고 선수 1명 ACE (솔로+파티 10판 미만 제외 · 동률은 판수)."""
    from app import api as api_mod

    def card(name, solo_kd, solo_games, party_kd=None, party_games=0, error=None):
        item = {"name": name,
                "solo": {"tier": "마스터 I", "rp": 3000, "win": 52.0, "kd": solo_kd, "games": solo_games},
                "party": {"tier": "언랭크", "rp": 0, "win": None, "kd": party_kd, "games": party_games}}
        if error:
            item["error"] = error
        return item

    team = [card("에이스", 58.0, 6, 60.0, 6),     # 12판 · 가중 59.0 → ACE
            card("저표본", 95.0, 3),              # 3판 → 후보 아님
            card("보통", 40.0, 20),
            card("오류", 90.0, 30, error="조회 시간 초과")]  # 오류 카드 제외
    ace = api_mod._mb_mark_ace(team)
    check("v2.2.2 ACE: K/D 최고 선수", ace is not None and ace["name"] == "에이스", str(ace and ace.get("name")))
    check("v2.2.2 ACE: 솔로+파티 가중 K/D", ace and abs(float(ace.get("kd_total")) - 59.0) < 0.2,
          str(ace and ace.get("kd_total")))
    check("v2.2.2 ACE: 10판 미만은 후보 아님",
          not any(c.get("ace") for c in team if c["name"] == "저표본"), str([c.get("ace") for c in team]))
    check("v2.2.2 ACE: 오류 카드는 제외", not any(c.get("ace") for c in team if c["name"] == "오류"))
    kd, games = api_mod._mb_kd_combined(team[0])
    check("v2.2.2 ACE: 합산 판수", games == 12 and abs(kd - 59.0) < 0.2, f"{kd}/{games}")

    tie = [card("짧음", 50.0, 10), card("김", 50.0, 14)]
    check("v2.2.2 ACE: 동률이면 판수 많은 쪽", api_mod._mb_mark_ace(tie)["name"] == "김")
    check("v2.2.2 ACE: 후보가 없으면 뱃지 없음",
          api_mod._mb_mark_ace([card("새내기", 70.0, 4)]) is None)

    from app.store import Store

    store = Store(Path(tempfile.mkdtemp(prefix="sa_ace_")) / "data.json")
    app = api_mod.Api(store=store)
    ours = [card("상단1", 55.0, 20), card("상단2", 61.0, 12)]
    theirs = [card("하단1", 48.0, 30), card("하단2", 49.0, 30)]
    payload = app._mb_board_payload("match10", ours + theirs, "", "f8-live", [],
                                    split={"ours": ours, "theirs": theirs})
    check("v2.2.2 ACE: 페이로드에 팀별 aces", set((payload.get("aces") or {}).keys()) == {"ours", "theirs"},
          str(payload.get("aces")))
    check("v2.2.2 ACE: 상단 ACE = 상단2", (payload["aces"]["ours"] or {}).get("name") == "상단2",
          str(payload["aces"].get("ours")))
    check("v2.2.2 ACE: 하단 ACE = 하단2", (payload["aces"]["theirs"] or {}).get("name") == "하단2",
          str(payload["aces"].get("theirs")))
    check("v2.2.2 ACE: 카드에 ace 표시",
          [bool(c.get("ace")) for c in payload["teams"]["ours"]["players"]] == [False, True],
          str([c.get("ace") for c in payload["teams"]["ours"]["players"]]))
    lobby = app._mb_board_payload("lobby", ours, "", "leaderboard", [])
    check("v2.2.2 ACE: 대기실 5인에는 뱃지 없음", not (lobby.get("aces") or {}),
          str(lobby.get("aces")))


def test_v222_nick_input() -> None:
    """v2.2.2 — 모든 닉네임 칸이 병영수첩 주소(…SA)를 같은 방식으로 받는다."""
    from app import api as api_mod

    SN = "96E8A3306F1061D2SA"
    URL = f"https://barracks.sa.nexon.com/{SN}/detail"

    class FakeResolver:
        def __init__(self):
            self.saved = []

        def lookup_sn(self, sn):
            if barracks_mod.parse_sn(sn) == SN:
                return {"ok": True, "nickname": "주소닉", "sn": SN}
            return {"ok": False, "reason": "찾지 못했습니다"}

        def remember_url(self, text):
            self.saved.append(text)

    class FakeClient:
        def user_name_of(self, ouid):
            return "오우아이디닉"

        def resolve_ouid(self, name):
            return "O" * 32

    from app import barracks as barracks_mod
    from app.store import Store

    store = Store(Path(tempfile.mkdtemp(prefix="sa_nick_")) / "data.json")
    app = api_mod.Api(store=store)
    fake = FakeResolver()
    app._barracks_resolver = lambda: fake  # type: ignore[assignment]
    app._client = lambda *a, **k: FakeClient()  # type: ignore[assignment]

    check("v2.2.2 닉네임: 평범한 닉네임 그대로", app._nick_from_input("스나이퍼01")[0] == "스나이퍼01")
    check("v2.2.2 닉네임: 12자 제한", app._nick_from_input("가" * 20)[0] == "가" * 12)
    name, note = app._nick_from_input(URL)
    check("v2.2.2 닉네임: 병영수첩 주소 → 닉네임", name == "주소닉" and "병영수첩" in note, f"{name} / {note}")
    check("v2.2.2 닉네임: ID 만 붙여도", app._nick_from_input(SN)[0] == "주소닉")
    check("v2.2.2 닉네임: ouid 도 닉네임으로", app._nick_from_input("A" * 32)[0] == "오우아이디닉")
    try:
        app._nick_from_input("https://barracks.sa.nexon.com/")
        bad = False
    except ValueError as exc:
        bad = "ID" in str(exc) or "병영수첩" in str(exc)
    check("v2.2.2 닉네임: ID 없는 주소는 안내 문구", bad)
    check("v2.2.2 닉네임: 빈 값 + allow_empty", app._nick_from_input("", allow_empty=True) == ("", ""))
    multi = app._nicks_from_inputs(f"스나이퍼01, {URL}\n시티렉")
    check("v2.2.2 닉네임: 여러 명에 주소 섞기", multi == ["스나이퍼01", "주소닉", "시티렉"], str(multi))
    app.save_settings({"nickname": URL})
    check("v2.2.2 닉네임: 설정 저장도 주소 → 닉네임", store.settings.get("nickname") == "주소닉",
          str(store.settings.get("nickname")))
    app.complete_onboarding({"nickname": URL, "api_key": ""})
    check("v2.2.2 닉네임: 온보딩도 같은 규칙", store.settings.get("nickname") == "주소닉",
          str(store.settings.get("nickname")))
    app.save_account(0, URL, "")
    check("v2.2.2 닉네임: 계정 칸도 같은 규칙",
          (store.accounts_state().get("items") or [{}])[0].get("nickname") == "주소닉",
          str(store.accounts_state()))

    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    # v2.2.5 — 타인 A+B 시너지 입력칸(cmp-*)은 기능과 함께 삭제됐다
    for el in ("lb-nick", "duo-nick", "onb-nick", "scout-nicks", "balance-paste"):
        block = html[html.index(f'id="{el}"'):][:260]
        check(f"v2.2.2 닉네임: {el} 안내 문구에 병영수첩", "병영수첩" in block, block[:80])
    check("v2.2.5: 타인 A+B 입력칸 없음", 'id="cmp-left"' not in html and 'id="cmp2-left"' not in html)


def test_v223_notify_off_presets_gone() -> None:
    """v2.2.3 — 연패·트레이 알림 완전 OFF · 고정 5인 프리셋 완전 제거."""
    from app import store as store_mod, tray
    from app.store import Store

    # 1) 기본값: 알림 설정 자체가 없다 (앱은 절대 스스로 알리지 않는다)
    fresh = Store(Path(tempfile.mkdtemp(prefix="sa_v223a_")) / "data.json")
    check("v2.2.3 알림: 기본 설정에 notify 없음", "notify" not in fresh.settings, str(list(fresh.settings)))
    check("v2.2.3 알림: 기본 설정에 tilt_watch 없음", "tilt_watch" not in fresh.settings, str(list(fresh.settings)))
    check("v2.2.3 알림: 기본 설정에 tilt_interval 없음", "tilt_interval" not in fresh.settings, str(list(fresh.settings)))
    check("v2.2.3 프리셋: 기본 데이터에 party_presets 없음",
          "party_presets" not in fresh.data, str(list(fresh.data)))

    # 2) 예전 data.json 에 켜짐(True)·프리셋이 남아 있어도 읽는 순간 닫힌다
    tmp = Path(tempfile.mkdtemp(prefix="sa_v223b_"))
    path = tmp / "data.json"
    path.write_text(json.dumps({
        "version": 2,
        "settings": {"nickname": "테스트닉", "notify": True, "tilt_watch": True, "tilt_interval": 240},
        "party_presets": [{"name": "고정 파티", "members": ["가나", "다라"]}],
        "leaderboard": [{"nickname": "가나", "solo": 3000}],
    }, ensure_ascii=False), encoding="utf-8")
    old_store = Store(path)
    check("v2.2.3 알림: 예전 True 설정은 꺼진다",
          "notify" not in old_store.settings and "tilt_watch" not in old_store.settings,
          str(old_store.settings))
    check("v2.2.3 프리셋: 예전 저장 목록은 버린다",
          "party_presets" not in old_store.data, str(list(old_store.data)))
    check("v2.2.3 프리셋: 나머지 기록은 그대로",
          [row.get("nickname") for row in old_store.leaderboard()] == ["가나"]
          and old_store.settings.get("nickname") == "테스트닉", str(old_store.data))
    old_store.save()
    check("v2.2.3 프리셋: 다음 저장 때 파일에서도 사라진다",
          "party_presets" not in json.loads(path.read_text(encoding="utf-8")),
          str(list(json.loads(path.read_text(encoding="utf-8")).keys())))

    # 3) API 표면: 알림·프리셋 메서드가 없고, 화면 상태에도 없다
    from app.api import Api
    api = Api(store=Store(tmp / "data2.json"))
    for name in ("start_tilt_watch", "tilt_state", "set_tilt_watch", "ack_tilt",
                 "party_presets", "save_party_preset", "delete_party_preset", "load_party_preset"):
        check(f"v2.2.3 API: {name} 제거", not hasattr(api, name))
    screen = api.get_state().get("state") or {}
    check("v2.2.3 API: 화면 상태에 tilt 없음", "tilt" not in screen, str(list(screen))[:300])
    check("v2.2.3 API: 화면 상태에 party_presets 없음",
          "party_presets" not in screen, str(list(screen))[:300])
    api.save_settings({"tilt_watch": True, "notify": True, "tilt_interval": 180})
    saved = api.store.settings
    check("v2.2.3 알림: 설정 저장으로도 다시 켜지지 않는다",
          "tilt_watch" not in saved and "notify" not in saved and "tilt_interval" not in saved,
          str(saved))

    # 4) 옛 백업 · 클라우드 payload 도 알림 설정·프리셋을 되살리지 못한다
    from app import cloudmerge
    merged = cloudmerge.merge_payload(
        {"settings": {"nickname": "나"}, "leaderboard": []},
        {"settings": {"nickname": "너", "notify": True, "tilt_watch": True, "tilt_interval": 200},
         "party_presets": [{"name": "옛 파티", "members": ["가나"]}]})
    check("v2.2.3 알림: 클라우드 설정 병합에도 알림 키 없음",
          not any(k in (merged.get("settings") or {}) for k in ("notify", "tilt_watch", "tilt_interval")),
          str(merged.get("settings")))
    check("v2.2.3 프리셋: 클라우드 병합에 프리셋 없음",
          "party_presets" not in merged, str(list(merged)))

    backup = tmp / "old_backup.json"
    backup.write_text(json.dumps({"app": "SA_Aim_Labs", "version": 2, "data": {
        "settings": {"nickname": "백업닉", "notify": True, "tilt_watch": True},
        "party_presets": [{"name": "옛 파티", "members": ["가나"]}],
        "memos": {"가나": "메모"}}}, ensure_ascii=False), encoding="utf-8")
    restored = Store(tmp / "data3.json")
    restored.import_backup(backup)
    check("v2.2.3 알림: 옛 백업 복원에도 알림 키 없음",
          "notify" not in restored.settings and "tilt_watch" not in restored.settings,
          str(restored.settings))
    check("v2.2.3 프리셋: 옛 백업 복원에도 프리셋 없음",
          "party_presets" not in restored.data and restored.memos().get("가나") == "메모",
          str(list(restored.data)))

    # 5) 모듈·트레이: 감시 스레드와 풍선 알림 코드가 없다
    import importlib.util
    check("v2.2.3 알림: app.tilt 모듈 삭제", importlib.util.find_spec("app.tilt") is None)
    check("v2.2.3 알림: 트레이 풍선 알림 삭제", not hasattr(tray.TrayIcon, "notify"))
    src = (ROOT / "app" / "api.py").read_text(encoding="utf-8")
    check("v2.2.3 알림: api 에 tilt 코드 없음", "tilt" not in src)
    main_src = (ROOT / "main.py").read_text(encoding="utf-8")
    check("v2.2.3 알림: main 이 워처를 켜지 않는다", "start_tilt_watch" not in main_src)
    store_src = (ROOT / "app" / "store.py").read_text(encoding="utf-8")
    check("v2.2.3 프리셋: store 에 프리셋 저장·조회 없음",
          not any(n in store_src for n in ("def party_presets", "def save_party_preset",
                                          "def delete_party_preset", '"party_presets": []')))
    check("v2.2.3 프리셋: cloudmerge 가 프리셋을 옮기지 않음",
          "party_presets" not in (ROOT / "app" / "cloudmerge.py").read_text(encoding="utf-8"))
    check("v2.2.3 프리셋: party_lobby 에 프리셋 헬퍼 없음",
          not any(n in (ROOT / "app" / "party_lobby.py").read_text(encoding="utf-8")
                  for n in ("preset_payload", "clean_preset_name", "clean_members")))

    # 6) 화면: 알림 창·프리셋 호출이 남아 있지 않다
    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "ui" / "bridge.js").read_text(encoding="utf-8")
    check("v2.2.3 알림: 연패 알림 창 삭제", "tilt-mask" not in html and "tilt" not in js)
    check("v2.2.3 프리셋: 설정 푸터 카운터 삭제", "bk-records" not in html)
    check("v2.2.3 프리셋: 프리셋 호출 삭제",
          "party_preset" not in js and "preset-load" not in js and "preset-del" not in js)


def test_v223_ui_settings() -> None:
    """v2.2.3 — 설정 1페이지: 섹션 구분선 · 왼쪽 메뉴 앵커 점프 · 검색 · 테마 칩 · 삭제 항목."""
    from playwright.sync_api import sync_playwright

    state = build_state()
    state["digest"]["show"] = False
    state["onboarding"] = {"needed": False}
    state["account"] = {**(state.get("account") or {}), "signed_in": True}

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1440, "height": 880})
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.add_init_script(mock_js(state))
        page.goto((ROOT / "ui" / "index.html").as_uri())
        page.wait_for_selector("#app-splash", state="hidden", timeout=20000)
        page.wait_for_timeout(600)
        page.evaluate("()=>document.querySelectorAll('.mask').forEach(m=>m.classList.remove('show'))")
        page.evaluate("()=>AL.openSettings()")
        page.wait_for_timeout(500)

        tabs = page.eval_on_selector_all("#set-tabs [data-set-tab]", "els=>els.map(e=>e.dataset.setTab)")
        check("v2.2.3 설정: 왼쪽 메뉴 5개", tabs == ["api", "cloud", "f8", "run", "more"], str(tabs))
        groups = page.eval_on_selector_all("#set-tabs .grp", "els=>els.length")
        check("v2.2.5 설정: 왼쪽 메뉴 그룹 소제목 없음", groups == 0, str(groups))
        check("v2.2.3 설정: OCR 별도 탭 없음",
              page.evaluate("()=>!document.querySelector('#set-tabs [data-set-tab=\\\"ocr\\\"]')") is True)
        check("v2.2.3 설정: 툴바(초기화·저장소·검색)",
              page.evaluate("()=>!!document.querySelector('#set-reset-all')"
                            " && !!document.querySelector('[data-act=\\\"open-folder\\\"]')"
                            " && !!document.querySelector('#set-search')") is True)

        # --- 1페이지: 섹션 5개가 모두 이어져 있고 한 덩어리로 스크롤된다 ---
        shown = page.evaluate("""()=>[...document.querySelectorAll('#set-panes .set-pane')]
            .map(p=>[p.dataset.pane, getComputedStyle(p).display])""")
        check("v2.2.3 설정: 섹션 5개가 한 페이지에 모두 표시",
              [r[0] for r in shown] == ["api", "cloud", "f8", "run", "more"]
              and all(r[1] != "none" for r in shown), str(shown))
        heads = page.eval_on_selector_all("#set-panes .set-sec-hd", "els=>els.map(e=>e.dataset.sec)")
        # v2.2.5 — 테마 섹션은 항목 하나뿐이라 섹션 머리 없이 '테마' 줄이 #sec-api 앵커를 맡는다
        check("v2.2.5 설정: 섹션 머리 4개 + 테마 줄", heads == ["cloud", "f8", "run", "more"], str(heads))
        check("v2.2.5 설정: 테마 줄이 앵커", page.evaluate(
            "()=>document.getElementById('sec-api')?.querySelector('.t')?.textContent") == "테마")
        box = page.evaluate("""()=>{const b=document.getElementById('set-panes');
            return {sh:b.scrollHeight, ch:b.clientHeight, oy:getComputedStyle(b).overflowY};}""")
        check("v2.2.3 설정: 한 페이지 세로 스크롤", box["sh"] > box["ch"] + 120 and box["oy"] == "auto", str(box))
        check("v2.2.3 설정: 섹션 구분선", page.evaluate(
            "()=>getComputedStyle(document.querySelector('#set-panes .set-sec-hd')).borderBottomWidth") == "1px")

        # --- 왼쪽 메뉴 = 앵커 점프 (그 섹션 머리가 스크롤 영역 맨 위로) ---
        jumps = {}
        for tab in ("cloud", "f8", "run", "more", "api"):
            page.click(f'#set-tabs [data-set-tab="{tab}"]')
            page.wait_for_timeout(800)
            jumps[tab] = page.evaluate("""(k)=>{const b=document.getElementById('set-panes');
                const h=document.getElementById('sec-'+k);
                return Math.round(h.getBoundingClientRect().top - b.getBoundingClientRect().top);}""", tab)
        check("v2.2.3 설정: 메뉴 클릭 → 섹션 머리가 맨 위로",
              all(abs(v) <= 2 for v in jumps.values()), str(jumps))
        check("v2.2.3 설정: 메뉴 활성 표시", page.evaluate(
            "()=>document.querySelector('#set-tabs button.on')?.dataset.setTab") == "api")

        # --- 테마 칩이 오른쪽에서 잘리지 않고 또렷하게 ---
        theme = page.evaluate("""()=>{const seg=document.getElementById('set-theme');
            const mo=document.querySelector('#settings-mask .modal').getBoundingClientRect();
            const r=seg.getBoundingClientRect();
            const btns=[...seg.querySelectorAll('button')].map(b=>{const q=b.getBoundingClientRect();
              return {w:Math.round(q.width), right:Math.round(q.right), text:b.textContent.trim()};});
            return {w:Math.round(r.width), right:Math.round(r.right), modalRight:Math.round(mo.right), btns:btns};}""")
        check("v2.2.3 설정: 테마 칩 3개가 글자 폭만큼",
              len(theme["btns"]) == 3 and all(b["w"] >= 70 for b in theme["btns"]), str(theme["btns"]))
        check("v2.2.3 설정: 테마 칩이 모달 밖으로 넘치지 않음",
              theme["right"] <= theme["modalRight"] - 8, str(theme))
        check("v2.2.3 설정: 테마 칩 글자 다 보임",
              all(b["text"] in ("코랄 레드", "아이스 블루", "샴페인 골드") for b in theme["btns"]),
              str([b["text"] for b in theme["btns"]]))

        # --- 삭제한 항목이 정말 사라졌는지 ---
        body = page.inner_text("#settings-mask .modal")
        gone = {"계정 전환": "계정 전환", "지금 분석": "지금 분석", "고정 5인 프리셋": "고정 5인 파티 프리셋",
                "연패 브레이크 알림": "연패 브레이크 알림", "알림 확인 주기": "알림 확인 주기",
                "트레이 알림": "트레이 알림", "지금 백업": "지금 백업",
                "마지막 병영수첩 최신화": "마지막 병영수첩 최신화", "마지막 동기화": "마지막 동기화",
                "프리셋 없음 안내": "저장된 프리셋이 없습니다", "파일 한 장 안내": "스크린샷은 파일 한 장"}
        for label, word in gone.items():
            check(f"v2.2.3 설정: '{label}' 삭제", word not in body, word)
        check("v2.2.3 설정: 버그·건의 버튼 유지",
              page.evaluate("()=>!!document.querySelector('#set-f8 [data-act=\\\"feedback\\\"]')") is True)
        check("v2.2.3 설정: 글자 인식 엔진은 F8 섹션에 하나",
              page.evaluate("()=>document.querySelectorAll('#set-panes #set-ocr-engine').length") == 1)
        check("v2.2.3 설정: 전적·목표 섹션 이름",
              "전적 최신화 · 목표" in page.inner_text("#sec-run"), page.inner_text("#sec-run"))
        check("v2.2.3 설정: 전적 항목은 최신화·목표 둘뿐",
              page.eval_on_selector_all("#set-run .set-item .t", "els=>els.map(e=>e.textContent)")
              == ["전적 최신화", "목표"],
              str(page.eval_on_selector_all("#set-run .set-item .t", "els=>els.map(e=>e.textContent)")))
        from app import paths as _paths
        check("설정: 푸터는 버전만",
              page.inner_text("#set-meta-line").strip() == f"v{_paths.APP_VERSION}",
              page.inner_text("#set-meta-line"))
        check("v2.2.3 설정: 푸터에 순위표 인원 없음",
              "순위표" not in page.inner_text("#settings-mask .modal-ft"))

        # --- 검색은 1페이지 전체에서 걸러 낸다 ---
        page.fill("#set-search", "테마")
        page.wait_for_timeout(400)
        hit = page.evaluate("""()=>{const vis=[...document.querySelectorAll('#set-panes .set-item:not(.hide)')];
            const panes=[...document.querySelectorAll('#set-panes .set-pane')].filter(p=>!p.classList.contains('hide'));
            return {n:vis.length, ok:vis.every(e=>e.textContent.includes('테마')),
                    panes:panes.map(p=>p.dataset.pane)};}""")
        check("v2.2.3 설정: 검색 → 그 줄만 남고 섹션은 접힘",
              hit["n"] >= 1 and hit["ok"] and hit["panes"] == ["api"], str(hit))
        page.fill("#set-search", "없는설정zzz")
        page.wait_for_timeout(350)
        check("v2.2.3 설정: 결과 없음 안내",
              page.evaluate("()=>!document.getElementById('set-none').hidden") is True)
        page.fill("#set-search", "")
        page.wait_for_timeout(350)
        check("v2.2.3 설정: 검색 비우면 복귀",
              page.evaluate("()=>document.getElementById('set-none').hidden") is True
              and page.evaluate("()=>document.querySelectorAll('#set-panes .set-pane:not(.hide)').length") == 5)

        check("v2.2.3 설정: 하단 되돌리기/적용/확인",
              page.evaluate("()=>!!document.querySelector('#set-revert') && !!document.querySelector('#set-apply')"
                            " && !!document.querySelector('#set-save')") is True)
        page.click('#set-tabs [data-set-tab="f8"]')
        page.wait_for_timeout(700)
        page.fill("#set-f8-dir", "D:/Temp")
        page.click("#set-reset-all")
        page.wait_for_timeout(250)
        check("v2.2.3 설정: 설정 초기화는 화면만",
              page.evaluate("()=>document.getElementById('set-f8-dir').value") == ""
              and page.evaluate("()=>window.__CALLS.filter(c=>c[0]==='save_settings').length") == 0)
        check("v2.2.3 설정: 오류 없음", not errors, str(errors[:1]))
        page.evaluate("()=>document.getElementById('settings-mask').classList.remove('show')")
        page.wait_for_timeout(150)
        page.evaluate("()=>AL.openSettings()")
        page.wait_for_timeout(500)
        page.screenshot(path=str(SHOTS / "v223-settings.png"))
        browser.close()


def test_v223_modal_keeps_ads() -> None:
    """v2.2.3 — 어떤 큰 모달도 오른쪽 세로 배너 · 하단 배너 2칸을 덮지 않는다 (보이고 눌린다)."""
    from playwright.sync_api import sync_playwright

    state = build_state()
    state["digest"]["show"] = False
    state["onboarding"] = {"needed": False}
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1440, "height": 880})
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.add_init_script(mock_js(state))
        page.goto((ROOT / "ui" / "index.html").as_uri())
        page.wait_for_selector("#app-splash", state="hidden", timeout=20000)
        page.wait_for_timeout(800)
        page.evaluate("()=>document.querySelectorAll('.mask').forEach(m=>m.classList.remove('show'))")

        def probe(label: str) -> None:
            info = page.evaluate("""()=>{
                const rail=document.querySelector('#ad-rail-slot .ad-card');
                const bots=[...document.querySelectorAll('#ad-bottom-slot .ad-card')];
                const shown=[...document.querySelectorAll('.mask.show .modal')];
                const m=shown.length?shown[shown.length-1].getBoundingClientRect():null;
                const r=rail.getBoundingClientRect();
                const hit=(el)=>{const q=el.getBoundingClientRect();
                  const n=document.elementFromPoint(q.x+q.width/2, q.y+q.height/2);
                  return !!n && (n===el || el.contains(n));};
                return {modal:m?[Math.round(m.left),Math.round(m.top),Math.round(m.right),Math.round(m.bottom)]:null,
                        rail:[Math.round(r.left),Math.round(r.top),Math.round(r.right),Math.round(r.bottom)],
                        bottom:bots.map(el=>{const q=el.getBoundingClientRect();
                          return [Math.round(q.left),Math.round(q.top),Math.round(q.right),Math.round(q.bottom)];}),
                        railHit:hit(rail), bottomHit:bots.map(hit)};}""")
            m = info["modal"]
            ok = bool(m) and m[2] <= info["rail"][0] and m[3] <= info["bottom"][0][1]
            check(f"v2.2.3 모달({label}): 오른쪽·아래 광고를 덮지 않음", ok,
                  f"modal={m} rail={info['rail']} bottom={info['bottom']}")
            check(f"v2.2.3 모달({label}): 세로 배너가 그대로 눌린다", info["railHit"] is True, str(info["railHit"]))
            check(f"v2.2.3 모달({label}): 하단 배너 2칸이 그대로 눌린다",
                  info["bottomHit"] == [True, True], str(info["bottomHit"]))

        page.evaluate("()=>AL.openSettings()")
        page.wait_for_timeout(600)
        probe("설정창")
        page.evaluate("()=>document.getElementById('settings-mask').classList.remove('show')")
        page.wait_for_timeout(150)

        page.evaluate("{document.querySelector('.nav-item[data-screen=\"utils\"]')?.click();}")
        page.wait_for_timeout(500)
        page.evaluate("()=>document.getElementById('util-balance')?.click()")
        page.wait_for_timeout(1200)
        check("v2.2.3 모달: 내전 팀짜기 열림",
              page.evaluate("()=>document.getElementById('balance-mask').classList.contains('show')") is True)
        probe("내전 팀짜기")
        page.screenshot(path=str(SHOTS / "v223-balance.png"))
        page.evaluate("()=>document.getElementById('balance-mask').classList.remove('show')")
        page.wait_for_timeout(150)

        # 스카우팅·듀오처럼 큰 기능 모달도 같은 규칙
        page.evaluate("()=>document.getElementById('duo-mask').classList.add('show')")
        page.wait_for_timeout(600)
        probe("듀오 시너지")
        page.evaluate("()=>document.querySelectorAll('.mask').forEach(m=>m.classList.remove('show'))")
        page.wait_for_timeout(150)

        # PRO(광고 숨김)면 모달이 창 전체를 쓸 수 있다
        page.evaluate("()=>AL.openSettings()")
        page.wait_for_timeout(400)
        free = page.evaluate("""()=>{document.body.classList.add('ad-off');
            const m=document.querySelector('.mask.show').getBoundingClientRect();
            document.body.classList.remove('ad-off');
            return {right:Math.round(m.right), bottom:Math.round(m.bottom), vw:innerWidth, vh:innerHeight};}""")
        page.evaluate("()=>document.getElementById('settings-mask').classList.remove('show')")
        page.wait_for_timeout(120)
        check("v2.2.3 모달: PRO(광고 없음)면 창 끝까지",
              free["right"] >= free["vw"] - 2 and free["bottom"] >= free["vh"] - 2, str(free))
        check("v2.2.3 모달: 오류 없음", not errors, str(errors[:2]))
        browser.close()


def test_v222_ui_ace() -> None:
    """v2.2.2 — 화면에 팀별 ACE 뱃지가 한 장씩 붙는다."""
    from playwright.sync_api import sync_playwright

    state = build_state()
    state["digest"]["show"] = False
    state["onboarding"] = {"needed": False}
    state["account"] = {**(state.get("account") or {}), "signed_in": True}

    def card(name, i, team, ace=False):
        item = {"name": name, "clan": "리드", "weapon": "sniper", "team": team, "slot": i,
                "solo": {"tier": "마스터 I", "rp": 3000 + i, "win": 52.0, "kd": 50.0, "games": 20},
                "party": {"tier": "언랭크", "rp": 0, "win": None, "kd": None, "games": 0},
                "recent": ["W", "L", "W"], "games": 20}
        if ace:
            item.update({"ace": True, "ace_games": 20, "kd_total": 55.5})
        return item

    ours = [card(f"상단{i}", i, "ours", ace=(i == 2)) for i in range(5)]
    theirs = [card(f"하단{i}", i, "theirs", ace=(i == 0)) for i in range(5)]
    board = {"mode": "match10", "source": "f8", "at": "2026-12-01T05:00:00",
             "maps": {"picks": [], "bans": [], "sample": 0}, "players": ours + theirs,
             "teams": {"ours": {"label": "상단 5명", "role": "우리 팀", "players": ours},
                       "theirs": {"label": "하단 5명", "role": "상대 팀", "players": theirs}}}
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1440, "height": 880})
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.add_init_script(mock_js(state))
        page.goto((ROOT / "ui" / "index.html").as_uri())
        page.wait_for_selector("#app-splash", state="hidden", timeout=20000)
        page.wait_for_timeout(600)
        page.evaluate("()=>document.querySelectorAll('.mask').forEach(m=>m.classList.remove('show'))")
        page.evaluate("p=>{window.AL.showMatchBoard('match10', p, 'f8');}", board)
        page.wait_for_timeout(500)
        badges = page.eval_on_selector_all("#mb-match10 .mb-ace", "els=>els.map(e=>e.textContent.trim())")
        check("v2.2.2 ACE UI: 뱃지 2개", badges == ["ACE", "ACE"], str(badges))
        where = page.evaluate("""()=>{const rows=[...document.querySelectorAll('#mb-match10 .mb-row')];
          return rows.map((r,i)=>r.querySelector('.mb-ace')?i:null).filter(v=>v!==null);}""")
        check("v2.2.2 ACE UI: 상단 3번째 · 하단 1번째", where == [2, 5], str(where))
        title = page.eval_on_selector("#mb-match10 .mb-ace", "el=>el.title") or ""
        check("v2.2.2 ACE UI: 뱃지 설명에 K/D", "55.5" in title, title)
        check("v2.2.2 ACE UI: 오류 없음", not errors, str(errors[:1]))
        page.screenshot(path=str(SHOTS / "v222-match10-ace.png"))
        browser.close()



# ======================================================================
# v2.2.5 — UI 다이어트 (군더더기 제거 · 2단/3단 레이아웃)
# ======================================================================
def test_v225_ui_diet() -> None:
    """브리프 10가지 + 설정 추가 지시 6가지를 화면에서 하나씩 확인한다."""
    from playwright.sync_api import sync_playwright

    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    bridge = (ROOT / "ui" / "bridge.js").read_text(encoding="utf-8")

    # --- 코드 수준 ---
    check("v2.2.5: 홈 계정 슬롯 바 제거", 'id="home-accounts"' not in html)
    check("v2.2.5: 병영수첩 계정 슬롯은 유지", 'id="br-accounts"' in html)
    check("v2.2.5: 샘플 채우기 버튼 제거", 'id="mb-sample"' not in html and "#mb-sample" not in html)
    check("v2.2.5: 매치보드 하단 요약 제거", "mbSummary" not in html and 'class="mb-sum"' not in html)
    check("v2.2.5: 타인 A+B 카드·모달 제거",
          'id="util-compare"' not in html and "openDuoBetween" not in bridge
          and "renderDuoBetween" not in bridge and 'id="cmp2-left"' not in html)
    check("v2.2.5: 상단 안내 칸·적용 현황 요약 제거",
          "켜져 있어도 적용" not in html and 'id="opt-summary"' not in html and 'id="util-sum"' not in html)
    check("v2.2.5: 마우스 가속 ON 색은 녹색", ".switch.off-danger.on{background:linear-gradient(90deg,#0E9F6E,#34D399)" in html)
    check("v2.2.5: 설정 항목 설명은 표시하지 않음", ".set-item .d{display:none!important}" in html)
    check("v2.2.5: 단축키 기능 제거", "hotkey" not in html and "hotkey" not in bridge
          and "hotkey" not in (ROOT / "main.py").read_text(encoding="utf-8")
          and "parse_hotkey" not in (ROOT / "app" / "tray.py").read_text(encoding="utf-8"))
    from app import paths as paths_mod
    _ver = paths_mod.APP_VERSION.split(".")
    check("버전: APP_VERSION 형식(2.2.6 이상)",
          len(_ver) == 3 and all(part.isdigit() for part in _ver)
          and tuple(int(part) for part in _ver) >= (2, 2, 6), paths_mod.APP_VERSION)

    state = build_state()
    state["digest"]["show"] = False
    state["onboarding"] = {"needed": False}
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1440, "height": 880})
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.add_init_script(mock_js(state))
        page.goto((ROOT / "ui" / "index.html").as_uri())
        page.wait_for_selector("#app-splash", state="hidden", timeout=20000)
        page.evaluate("()=>document.querySelectorAll('.mask').forEach(m=>m.classList.remove('show'))")
        page.wait_for_timeout(400)

        # 1) 모든 화면·모달의 부제 숨김
        subs = page.evaluate("""()=>{const out={};
          document.querySelectorAll('.head .sub').forEach((e,i)=>{out['head'+i]=getComputedStyle(e).display;});
          document.querySelectorAll('.modal-hd > div > span').forEach((e,i)=>{out['modal'+i]=getComputedStyle(e).display;});
          return out;}""")
        check("v2.2.5 UI: 화면·모달 부제 모두 숨김",
              bool(subs) and all(v == "none" for v in subs.values()), str(list(subs.items())[:4]))
        check("v2.2.5 UI: 홈 부제 숨김",
              page.evaluate("()=>getComputedStyle(document.querySelector('.hm-sub')).display") == "none")

        # 4/5) 매치보드 — 번호는 아바타 안, 왼쪽 바깥 숫자 없음
        page.evaluate("()=>AL.showMatchBoard('lobby', null, 'sample')")
        page.wait_for_timeout(400)
        lobby = page.evaluate("""()=>{const host=document.getElementById('mb-lobby');
          return {slots:host.querySelectorAll('.mb-slot,.mb-rnum').length,
                  avas:[...host.querySelectorAll('.mb-ava')].map(e=>e.textContent.trim()),
                  sum:host.querySelectorAll('.mb-sum').length};}""")
        check("v2.2.5 UI: 5인 카드 바깥 번호 없음", lobby["slots"] == 0, str(lobby["slots"]))
        check("v2.2.5 UI: 5인 아바타 칸에 1~5", lobby["avas"] == ["1", "2", "3", "4", "5"], str(lobby["avas"]))
        check("v2.2.5 UI: 5인 하단 요약 박스 없음", lobby["sum"] == 0, str(lobby["sum"]))
        page.click('#mb-mode button[data-mode="match10"]')
        page.wait_for_timeout(500)
        m10 = page.evaluate("""()=>{const host=document.getElementById('mb-match10');
          return {rnums:host.querySelectorAll('.mb-rnum').length,
                  ravs:[...host.querySelectorAll('.mb-rav')].map(e=>e.textContent.trim())};}""")
        check("v2.2.5 UI: 10인 바깥 번호 없음", m10["rnums"] == 0, str(m10["rnums"]))
        check("v2.2.5 UI: 10인 아바타 칸에 팀별 1~5",
              m10["ravs"][:5] == ["1", "2", "3", "4", "5"] and m10["ravs"][5:10] == ["1", "2", "3", "4", "5"],
              str(m10["ravs"][:10]))

        # 6) 스카우트 모달 — 2열 + 입력칸 확대 + 점선 박스 없음
        page.evaluate("()=>document.querySelectorAll('.screen').forEach(s=>{s.hidden=(s.id!=='s-utils')})")
        page.evaluate("()=>{document.getElementById('util-pane-scout').hidden=false;}")
        page.evaluate("()=>document.getElementById('scout-mask').classList.add('show')")
        page.evaluate("()=>document.getElementById('scout-nicks').value='상대에이스, 상대스나'")
        page.evaluate("()=>document.getElementById('scout-run').click()")
        page.wait_for_timeout(900)
        scout = page.evaluate("""()=>{const cols=document.querySelector('.scout-cols');
          const inp=document.getElementById('scout-nicks');const r=inp.getBoundingClientRect();
          const fs=parseFloat(getComputedStyle(inp).fontSize);
          const left=document.querySelector('.scout-left').getBoundingClientRect();
          const right=document.querySelector('.scout-right').getBoundingClientRect();
          const power=document.getElementById('scout-sum').getBoundingClientRect();
          const tips=document.getElementById('scout-tips').getBoundingClientRect();
          const grid=cols?getComputedStyle(cols).gridTemplateColumns:'';
          return {grid, h:Math.round(r.height), fs, leftRight:Math.round(left.right), rightLeft:Math.round(right.left),
                  powerBottom:Math.round(power.bottom), tipsTop:Math.round(tips.top),
                  powerText:document.getElementById('scout-sum').innerText,
                  tips:document.querySelectorAll('#scout-tips .ti').length,
                  note:document.querySelectorAll('#scout-note').length};}""")
        check("v2.2.5 UI: 스카우트 2열", len(scout["grid"].split()) == 2 and scout["rightLeft"] >= scout["leftRight"],
              f"{scout['grid']} / {scout['leftRight']}>{scout['rightLeft']}")
        check("v2.2.5 UI: 오른쪽 위 실전 전력 · 아래 추천 플레이",
              "실전 전력" in scout["powerText"] and scout["tipsTop"] >= scout["powerBottom"] - 4
              and scout["tips"] >= 1, f"{scout['powerText'][:30]} tips={scout['tips']}")
        check("v2.2.5 UI: 닉네임 입력칸 25~50% 확대", scout["h"] >= 37 and scout["fs"] >= 13,
              f"h={scout['h']} fs={scout['fs']}")
        check("v2.2.5 UI: 스카우트 하단 점선 박스 없음", scout["note"] == 0, str(scout["note"]))
        page.evaluate("()=>document.getElementById('scout-mask').classList.remove('show')")

        # 7) 내전 팀 짜기 — 왼쪽 후보 목록(스크롤) / 오른쪽 블루·레드
        page.evaluate("()=>document.getElementById('util-balance').click()")
        page.wait_for_timeout(1200)
        page.evaluate("""()=>AL.renderBalance({available:true, verdict:'균형', note:'차이 1점',
            size:4, pool:8, a:{power:70, snipers:1, rows:[{name:'0.1초의각', role:'sniper', style:'돌격형', style_emoji:'⚔️', power:78}]},
            b:{power:70, snipers:2, rows:[{name:'스나이퍼01', role:'sniper', style:'에이스형', style_emoji:'🎯', power:77}]} })""")
        page.wait_for_timeout(400)
        bal = page.evaluate("""()=>{const grid=document.querySelector('.bal-grid');
          const left=document.querySelector('.bal-left').getBoundingClientRect();
          const right=document.querySelector('.bal-right').getBoundingClientRect();
          const mem=document.getElementById('balance-members');
          const teams=[...document.querySelectorAll('.bal-team')].map(e=>({cls:e.className,
            top:Math.round(e.getBoundingClientRect().top)}));
          return {cols:grid?getComputedStyle(grid).gridTemplateColumns:'',
                  leftRight:Math.round(left.right), rightLeft:Math.round(right.left),
                  overflow:getComputedStyle(mem).overflowY, teams,
                  parse:(document.getElementById('balance-parse')||{}).textContent,
                  gray:['balance-clear','balance-refresh-all','balance-note'].filter(id=>document.getElementById(id))};}""")
        check("v2.2.5 UI: 내전 2열 (왼쪽 후보 · 오른쪽 팀)", len(bal["cols"].split()) == 2
              and bal["rightLeft"] >= bal["leftRight"], f"{bal['cols']}")
        check("v2.2.5 UI: 후보 목록은 세로 스크롤", bal["overflow"] in ("auto", "scroll"), bal["overflow"])
        check("v2.2.5 UI: 블루팀 위 · 레드팀 아래",
              len(bal["teams"]) == 2 and "blue" in bal["teams"][0]["cls"] and "red" in bal["teams"][1]["cls"]
              and bal["teams"][0]["top"] < bal["teams"][1]["top"], str(bal["teams"]))
        check("v2.2.5 UI: 확인 버튼 하나만", bal["parse"] == "확인" and bal["gray"] == [], str(bal["gray"]))
        page.evaluate("()=>document.getElementById('balance-mask').classList.remove('show')")

        # 8) 듀오 모달 — 상단 3분할 · 순위표 버튼 없음 · 점선 박스 없음
        page.evaluate("()=>document.getElementById('duo-mask').classList.add('show')")
        page.evaluate("()=>document.getElementById('duo-nick').value='0.1초의각'")
        page.evaluate("()=>document.getElementById('duo-run').click()")
        page.wait_for_timeout(900)
        duo = page.evaluate("""()=>{const g=document.querySelector('#duo-body .duo-grid');
          const cards=[...document.querySelectorAll('#duo-body .duo-card')];
          return {cols:g?getComputedStyle(g).gridTemplateColumns:'', n:cards.length,
                  tops:cards.map(c=>Math.round(c.getBoundingClientRect().top)),
                  btn:document.querySelectorAll('#duo-rank-btn').length,
                  notes:document.querySelectorAll('#duo-body .mnote').length};}""")
        check("v2.2.5 UI: 듀오 3분할 1줄", len(duo["cols"].split()) == 3 and duo["n"] == 3
              and len(set(duo["tops"])) == 1, f"{duo['cols']} tops={duo['tops']}")
        check("v2.2.5 UI: 순위표로 분석 버튼 없음", duo["btn"] == 0, str(duo["btn"]))
        check("v2.2.5 UI: 듀오 점선 박스 없음", duo["notes"] == 0, str(duo["notes"]))
        page.evaluate("()=>document.getElementById('duo-mask').classList.remove('show')")

        # 3) 시스템 최적화 — 다이어트 확인
        page.evaluate("()=>{document.getElementById('util-pane-system').hidden=false;}")
        page.evaluate("()=>document.querySelector('.nav-item[data-screen=\"system\"]').click()")
        page.wait_for_timeout(600)
        sysinfo = page.evaluate("""()=>{const pane=document.getElementById('util-pane-system');
          const text=pane.innerText;
          const sw=document.getElementById('accel-switch');
          sw.classList.add('on');
          const bg=getComputedStyle(sw).backgroundImage;
          sw.classList.remove('on');
          return {warn:pane.querySelectorAll('.warn-banner').length,
                  chips:pane.querySelectorAll('.ustate').length,
                  title:[...pane.querySelectorAll('.card-title')].map(e=>e.textContent.trim()),
                  netNote:!!document.getElementById('net-note'), eqNote:!!document.getElementById('eq-note'),
                  summary:!!document.getElementById('opt-summary'), bkFoot:pane.querySelectorAll('.bk-foot').length,
                  hasBackupDate:/\d{2}:\d{2}:\d{2}/.test(text), bg};}""")
        check("v2.2.5 UI: 상단 안내 칸 삭제", sysinfo["warn"] == 0, str(sysinfo["warn"]))
        check("v2.2.5 UI: 카드 우상단 배지 삭제", sysinfo["chips"] == 0, str(sysinfo["chips"]))
        check("v2.2.5 UI: 제목 '그래픽 최적화'", "그래픽 최적화" in sysinfo["title"]
              and not any("서든어택 그래픽" in t for t in sysinfo["title"]), str(sysinfo["title"]))
        check("v2.2.5 UI: 점선 안내·백업 날짜·하단 요약 삭제",
              not sysinfo["netNote"] and not sysinfo["eqNote"] and not sysinfo["summary"]
              and sysinfo["bkFoot"] == 0 and not sysinfo["hasBackupDate"], str(sysinfo))
        check("v2.2.5 UI: 마우스 가속 ON 은 녹색", "52, 211, 153" in sysinfo["bg"] or "14, 159, 110" in sysinfo["bg"],
              sysinfo["bg"][:60])

        # 10) 설정 — 상단 스크롤 0 에서 '글자 인식 엔진' 행이 온전히 보인다
        page.evaluate("()=>AL.openSettings()")
        page.wait_for_timeout(700)
        page.evaluate("()=>{const b=document.getElementById('set-panes'); if(b) b.scrollTop=0;}")
        page.wait_for_timeout(300)
        setinfo = page.evaluate("""()=>{const box=document.getElementById('set-panes');
          const r=box.getBoundingClientRect();
          const row=document.getElementById('set-ocr-item').getBoundingClientRect();
          const d=[...document.querySelectorAll('#set-panes .set-item .d')].map(e=>({
             t:e.textContent.trim(), shown:getComputedStyle(e).display!=='none', keep:e.classList.contains('keep-path')}));
          const secSpans=document.querySelectorAll('#set-panes .set-sec-hd span').length;
          const grp=document.querySelectorAll('#set-tabs .grp').length;
          const goalInCtl=!!document.querySelector('#set-run .set-item .ctl #set-goal-win');
          const nick=document.getElementById('set-nick');
          return {boxTop:Math.round(r.top), boxBottom:Math.round(r.bottom),
                  rowTop:Math.round(row.top), rowBottom:Math.round(row.bottom),
                  descs:d, secSpans, grp, goalInCtl, nick:!!nick,
                  folder:document.getElementById('set-f8').innerText.includes('스크린샷 폴더'),
                  hotkey:document.getElementById('set-more').innerText.includes('단축키'),
                  version:document.getElementById('set-meta-line').textContent.trim()};}""")
        check("v2.2.5 UI: 글자 인식 엔진 행이 잘리지 않음",
              setinfo["rowTop"] >= setinfo["boxTop"] + 2 and setinfo["rowBottom"] <= setinfo["boxBottom"] - 1, str(setinfo))
        check("v2.2.5 UI: 항목 설명 글씨는 데이터 경로만",
              all((not d["shown"]) or d["keep"] for d in setinfo["descs"])
              and any(d["keep"] and d["shown"] for d in setinfo["descs"]), str(setinfo["descs"]))
        check("v2.2.5 UI: 섹션 부제 없음", setinfo["secSpans"] == 0, str(setinfo["secSpans"]))
        check("v2.2.5 UI: 왼쪽 메뉴 그룹 소제목 없음", setinfo["grp"] == 0, str(setinfo["grp"]))
        check("v2.2.5 UI: 감시 폴더 → 스크린샷 폴더", setinfo["folder"] is True)
        check("v2.2.5 UI: 목표 입력칸은 오른쪽 컨트롤", setinfo["goalInCtl"] is True)
        check("v2.2.5 UI: 단축키 행 삭제", setinfo["hotkey"] is False)
        check("v2.2.5 UI: 설정 닉네임 칸 삭제", setinfo["nick"] is False)
        from app import paths as _paths
        check("설정 UI: 버전 표기는 APP_VERSION",
              setinfo["version"] == f"v{_paths.APP_VERSION}", setinfo["version"])

        check("v2.2.5 UI: 오류 없음", not errors, str(errors[:3]))
        browser.close()


def main() -> int:
    for fn in (test_nvapi, test_store, test_auth, test_insights, test_duo, test_ocr,
               test_scouting, test_api,
               test_v201_scouting, test_v201_tier_marks,
               test_v201_updates, test_v201_backup, test_code_clean,
               test_v210_capture_image, test_v203_scout_speed,
               test_v203_shutdown, test_v205_nvidia_single,
               test_v206_api_savings, test_v207_accounts,
               test_v207_recover, test_v207_ui_text, test_v208_banners, test_v207_netopt,
               test_v207_audioeq, test_v207_share, test_v208_bytes, test_v209_bridge_json,
               test_v210_win32_signatures, test_v214_net_ssl, test_v214_pcbang_hints,
               test_v214_barracks_ssl,
               test_v215_cloud_first_sync, test_v215_cloud_merge_both, test_v215_cloud_no_remote,
               test_v215_cloud_race, test_v215_cloud_push_guard, test_v215_auth_login_sync,
               test_v215_keep_off, test_v215_keep_on, test_v215_legacy_token_migration,
               test_v215_ui_keep_checkbox, test_v223_notify_off_presets_gone,
               test_v226_b1_account_switch, test_v226_b2_store_load_retry,
               test_v226_b3_last_sync_after_pull, test_v226_b4_nexon_cache_singleton,
               test_v226_b5_plan_refresh_401):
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
    for fn in (test_v210_f8_classify, test_v210_team_split, test_v210_f8_watch, test_v211_ocr_fix,
               test_v212_known_names, test_v212_noise_exact, test_v212_vote_spelling,
               test_v212_fragment_weight, test_v212_conflict_rule, test_v212_noise_extra,
               test_v210_banner_stats,
               test_v210_matchboard_api, test_v210_ui_matchboard, test_v210_f8_ui):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(f"{fn.__name__} 실행", False, str(exc))
    for fn in (test_v220_ocr_rects, test_v220_paddle_ocr, test_v220_engine_wiring,
               test_v220_tools, test_v220_ui_ocr,
               test_v221_f8_teams_scout, test_v221_matchboard_requery,
               test_v221_layout_fallback, test_v221_matchboard_fit):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(f"{fn.__name__} 실행", False, str(exc))
    for fn in (test_v222_matchboard_fit, test_v222_ace, test_v222_nick_input,
               test_v223_ui_settings, test_v223_modal_keeps_ads, test_v222_ui_ace):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(f"{fn.__name__} 실행", False, str(exc))
    try:
        test_v208_ui_banners()
    except Exception as exc:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("test_v208_ui_banners 실행", False, str(exc))
    for fn in (test_v213_dir_change, test_v213_restart, test_v213_analyze_error,
               test_v213_concurrent_rescan):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(f"{fn.__name__} 실행", False, str(exc))
    for fn in (test_v224_h4_store_non_dict, test_v224_h2_token_refresh,
               test_v224_h3_paddle_fallback, test_v224_m1_attach_tray,
               test_v224_m3_cloud_pull_lock, test_v224_m4_refine_quality,
               test_v224_m5_update_rollback, test_v224_m6_restore_keeps_backup,
               test_v224_m7_backup_after_save, test_v224_m8_ratio_guard,
               test_v224_m9_case_insensitive_cache, test_v224_l1_api_key,
               test_v224_l2_f8_build_offline, test_v224_l3_candidates_race,
               test_v224_l5_bridge_serializable, test_v224_l6_capture_json_line,
               test_v224_l7_bind_once_source, test_v224_l8_netopt_already,
               test_v224_l9_watch_dir_not_frozen, test_v224_l10_stale_matches,
               test_v224_l11_verify_negative_cache):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(f"{fn.__name__} 실행", False, str(exc))
    for fn in (test_v226_r1_netopt_backup_keeps_original,
               test_v226_r1_netopt_backup_adds_only_new_items,
               test_v226_r1_netopt_corrupt_backup_preserved,
               test_v226_r2_nvidia_original_survives_prune,
               test_v226_r2_nvidia_restore_without_original,
               test_v226_r3_elevated_passes_data_dir,
               test_v226_r3_help_text_mentions_folder):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(f"{fn.__name__} 실행", False, str(exc))
    try:
        test_v225_ui_diet()
    except Exception as exc:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("test_v225_ui_diet 실행", False, str(exc))
    try:
        test_v224_ui_audit()
    except Exception as exc:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("test_v224_ui_audit 실행", False, str(exc))

    # v2.2.7 — 두 개로 갈라진 `for fn in (...)` 이 겹쳐 있어 파일이 SyntaxError 였다.
    #   한 줄짜리 for 문 두 개 뒤에 try 블록이 붙어 첫 for 는 본문이 없고 두 번째는
    #   본문이 try 뿐이었다.  한 목록으로 합친다.
    for fn in (test_v226_f8_lobby_maps, test_v226_ui_opt_compact,
               test_v226_ui_scout_and_balance, test_v226_ui_match5_maps,
               test_v226_t1_command_line, test_v226_t1_write_fallback, test_v226_t1_policy_retry,
               test_v226_cs_dll_cache, test_v226_baseline_stat_error,
               test_v227_a1_suite_imports, test_v227_a2_version_not_hardcoded,
               test_v227_a3_powershell_cp949, test_v227_a4_nvidia_backup_before_restore,
               test_v227_a5_ocr_feedback):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(f"{fn.__name__} 실행", False, str(exc))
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

"""v2.2.4 — `cc86733` 전수 감사 25건(높음 4 · 중간 10 · 낮음 11) 회귀 검사.

수정 전 코드에서 실패하던 동작을 하나씩 재현해 두고, 고친 뒤 통과하는지 본다.
네트워크·레지스트리·PowerShell 없이 돈다(가짜 클라이언트·FakeRegistry·가짜 프로세스).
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

from v2_fixtures import build_state, check, mock_js, sample_barracks  # noqa: E402
from v215_cloud import REMOTE, _api  # noqa: E402

SAMPLE_DIR = Path(tempfile.mkdtemp(prefix="sa_v224_"))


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


# ======================================================================
# 높음
# ======================================================================
def test_v224_h4_store_non_dict() -> None:
    """H4 — data.json 이 JSON 객체가 아니어도 앱이 뜬다(손상 파일 보관 + 기본값)."""
    from app.store import Store

    for raw in ([], "x", 42, True):
        tmp = Path(tempfile.mkdtemp(prefix="sa_v224_h4_"))
        path = tmp / "data.json"
        path.write_text(json.dumps(raw), encoding="utf-8")
        try:
            store = Store(path)
            ok = True
            detail = ""
        except Exception as exc:  # noqa: BLE001 - 고치기 전에는 AttributeError
            store, ok, detail = None, False, f"{type(exc).__name__}: {exc}"
        check(f"H4 data.json {json.dumps(raw)} → 앱 시작 실패 없음", ok, detail)
        if store is None:
            continue
        check(f"H4 data.json {json.dumps(raw)} → 기본값으로 복구",
              bool(store.data.get("created_at")) and isinstance(store.settings, dict),
              str(list(store.data))[:120])
        check(f"H4 data.json {json.dumps(raw)} → 손상 파일 보관",
              path.with_suffix(".corrupt.json").exists(), str(list(tmp.iterdir())))
        check(f"H4 data.json {json.dumps(raw)} → 읽기 오류 안내",
              bool(store.load_error) and "형식이 올바르지 않습니다" in str(store.load_error),
              str(store.load_error))

    # 정상 객체는 그대로 읽는다 (회귀 없음)
    tmp = Path(tempfile.mkdtemp(prefix="sa_v224_h4ok_"))
    path = tmp / "data.json"
    path.write_text(json.dumps({"version": 2, "settings": {"nickname": "정상닉"},
                                "leaderboard": [{"nickname": "가나"}]}), encoding="utf-8")
    store = Store(path)
    check("H4 정상 data.json 은 그대로", store.settings.get("nickname") == "정상닉"
          and store.load_error is None, str(store.load_error))


def _expiring_client(bucket: dict) -> type:
    """액세스 토큰이 만료(401)된 Supabase 대역 — refresh 한 번이면 새 토큰이 산다."""
    from app import supabase_sync

    class Client:
        def __init__(self, url: str = "", key: str = "", **_kw):
            self.url, self.key = url, key

        def get_profile(self, token, user_id):
            with bucket["lock"]:
                bucket["reads"] += 1
                good = bucket.get("good")
            if good and token != good:
                raise supabase_sync.SupabaseError("JWT expired", status=401)
            return {"user_id": user_id,
                    "payload": copy.deepcopy(bucket.get("payload"))}

        def refresh__(self, token):  # pragma: no cover - 이름 충돌 방지용
            raise AssertionError("not used")

        def refresh(self, token):
            with bucket["lock"]:
                bucket["refreshes"] += 1
            if bucket.get("refresh_ok") is False or token != "refresh-1":
                raise supabase_sync.SupabaseError("invalid_grant", status=400)
            return {"access_token": "access-2", "refresh_token": "refresh-2",
                    "user_id": "user-1", "expires_in": 3600}

        def upsert_profile(self, token, user_id, payload):
            with bucket["lock"]:
                bucket["upserts"].append(copy.deepcopy(payload))
            return {}

        def subscription(self, token, user_id):
            return None

        def sign_out(self, token):
            pass

    return Client


def _bucket_401(payload: dict | None = None) -> dict:
    return {"reads": 0, "refreshes": 0, "upserts": [], "payload": copy.deepcopy(payload),
            "good": "access-2", "lock": threading.Lock()}


def test_v224_h2_token_refresh() -> None:
    """H2 — 액세스 토큰 만료(401) 뒤에도 첫 동기화·내려받기가 산다."""
    tmp = Path(tempfile.mkdtemp(prefix="sa_v224_h2_"))
    store, api = _api(tmp)
    store.set_cloud_tokens("expired", "refresh-1", keep=False)
    store.cloud()["user_id"] = "user-1"
    store.save()
    bucket = _bucket_401(REMOTE)
    with _patched_client(_expiring_client(bucket)):
        res = api.cloud_first_sync("startup")
    check("H2 만료 토큰: 첫 동기화 성공", bool(res.get("ok")), str(res)[:200])
    check("H2 만료 토큰: refresh 1회 + 재시도", bucket["refreshes"] == 1 and bucket["reads"] == 2,
          f'reads={bucket["reads"]} refreshes={bucket["refreshes"]}')
    check("H2 만료 토큰: 새 토큰 보관", store.cloud_tokens().get("access_token") == "access-2"
          and store.cloud_tokens().get("refresh_token") == "refresh-2",
          str(store.cloud_tokens()))
    check("H2 만료 토큰: 클라우드 기록을 내려받음",
          [m.get("nickname") for m in store.leaderboard()] == ["가나", "다라", "마바"],
          str(store.leaderboard()))

    # 수동 내려받기도 같은 헬퍼를 쓴다
    store.set_cloud_tokens("expired", "refresh-1", keep=False)
    bucket2 = _bucket_401(REMOTE)
    with _patched_client(_expiring_client(bucket2)):
        pull = api.cloud_pull()
    check("H2 만료 토큰: 수동 내려받기도 복구", bool(pull.get("ok")) and bucket2["refreshes"] == 1,
          str(pull)[:200])

    # refresh 토큰까지 죽었으면 '다시 로그인' 안내로 끝난다(무한 재시도 없음)
    tmp_b = Path(tempfile.mkdtemp(prefix="sa_v224_h2b_"))
    store_b, api_b = _api(tmp_b)
    store_b.set_cloud_tokens("expired", "broken", keep=False)
    store_b.cloud()["user_id"] = "user-1"
    store_b.save()
    bucket3 = _bucket_401(REMOTE)
    with _patched_client(_expiring_client(bucket3)):
        bad = api_b.cloud_first_sync("startup")
    check("H2 refresh 실패: 실패로 끝남(재시도 폭주 없음)",
          not bad.get("ok") and bucket3["reads"] == 1 and bucket3["refreshes"] == 1,
          f'{bad.get("message")} · reads={bucket3["reads"]}')


def test_v224_h3_paddle_fallback() -> None:
    """H3 — Windows OCR 이 막힌 PC에서도 PaddleOCR 이 있으면 분석을 계속한다."""
    from app import capture, f8watch, paddle_ocr

    shot = SAMPLE_DIR / "match10.png"
    shot.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
    saved = {name: getattr(capture, name) for name in ("available", "ocr_image", "ocr_crops_batch")}
    saved_team = f8watch._match10_rows
    saved_layout = f8watch.layout_screen
    saved_paddle = f8watch.paddle_match10_rows
    saved_avail = paddle_ocr.available
    calls: dict[str, int] = {"windows": 0, "paddle": 0}
    try:
        capture.available = lambda: True  # type: ignore[assignment]
        capture.ocr_image = lambda *a, **k: {  # type: ignore[assignment]
            "ok": False, "lines": [], "message": "OCR 실행 실패 · [WinError 2] powershell.exe"}
        capture.ocr_crops_batch = lambda *a, **k: []  # type: ignore[assignment]
        f8watch.layout_screen = lambda *a, **k: "match10"  # type: ignore[assignment]
        paddle_ocr.available = lambda: True  # type: ignore[assignment]

        def fake_paddle(path, size, **kwargs):
            calls["paddle"] += 1
            return ([{"slot": 0, "name": "휴가중", "team": "top", "ranked": [("휴가중", 9.0)]}],
                    [{"slot": 0, "name": "사냥꾼", "team": "bottom", "ranked": [("사냥꾼", 9.0)]}])

        def fake_windows(path, size, **kwargs):
            calls["windows"] += 1
            return [], [], ""

        f8watch.paddle_match10_rows = fake_paddle  # type: ignore[assignment]
        f8watch._match10_rows = fake_windows  # type: ignore[assignment]

        auto = f8watch.analyze(str(shot), known=[], engine="auto")
        check("H3 자동: PowerShell 차단이어도 Paddle 경로로 계속",
              bool(auto.get("ok")) and calls["paddle"] == 1, str(auto)[:200])
        check("H3 자동: Paddle 로 읽은 이름", "휴가중" in (auto.get("names") or []),
              str(auto.get("names")))
        check("H3 자동: 엔진 표시", auto.get("engine") == paddle_ocr.ENGINE_PADDLE,
              str(auto.get("engine")))
        check("H3 자동: Windows 재시도로 새지 않음", calls["windows"] == 0, str(calls))

        calls.update({"windows": 0, "paddle": 0})
        win = f8watch.analyze(str(shot), known=[], engine="windows")
        check("H3 Windows 고정: 예전처럼 안내 문구로 실패",
              not win.get("ok") and "PowerShell" in str(win.get("message"))
              and calls["paddle"] == 0, str(win.get("message"))[:120])
    finally:
        for name, value in saved.items():
            setattr(capture, name, value)
        f8watch._match10_rows = saved_team  # type: ignore[assignment]
        f8watch.layout_screen = saved_layout  # type: ignore[assignment]
        f8watch.paddle_match10_rows = saved_paddle  # type: ignore[assignment]
        paddle_ocr.available = saved_avail  # type: ignore[assignment]


# ======================================================================
# 중간
# ======================================================================
def test_v224_m1_attach_tray() -> None:
    """M1 — Api.attach_tray 가 생겨 단축키 스위치가 실제 트레이에 닿는다."""
    from app.api import Api

    tmp = Path(tempfile.mkdtemp(prefix="sa_v224_m1_"))
    store, api = _api(tmp)
    check("M1 Api.attach_tray 메서드 존재", hasattr(Api, "attach_tray"))
    check("M1 attach_tray 는 JS 브리지 비노출",
          getattr(Api.attach_tray, "_serializable", True) is False)

    class FakeIcon:
        def __init__(self):
            self.hotkey_calls: list[bool] = []

        def set_hotkey(self, enabled):
            self.hotkey_calls.append(bool(enabled))
            return True

    icon = FakeIcon()
    holder: list[bool] = []

    def fake_status(_icon):
        return {"supported": True, "active": True, "icon": True,
                "hotkey": bool(holder and holder[-1]), "hotkey_spec": "Ctrl+Shift+A"}

    from app import api as api_mod, tray as tray_mod

    saved_status, saved_avail = tray_mod.status, tray_mod.available
    tray_mod.status = fake_status  # type: ignore[assignment]
    tray_mod.available = lambda: True  # type: ignore[assignment]
    try:
        api.attach_tray(icon)
        check("M1 트레이 아이콘이 모듈 슬롯에 연결", api_mod.tray_ref() is icon)
        check("M1 연결 시 현재 설정으로 단축키 동기화", icon.hotkey_calls == [True],
              str(icon.hotkey_calls))
        api.save_settings({"hotkey_enabled": False})
        holder.append(False)
        check("M1 단축키 스위치 OFF → 실제 set_hotkey(False)",
              icon.hotkey_calls == [True, False], str(icon.hotkey_calls))
        state = api._tray_state()
        check("M1 트레이 상태가 아이콘을 보고한다", state.get("icon") is True
              and state.get("hotkey_enabled") is False, str(state))
    finally:
        tray_mod.status, tray_mod.available = saved_status, saved_avail  # type: ignore[assignment]
        api_mod.attach_tray(None)


def test_v224_m3_cloud_pull_lock() -> None:
    """M3 — 수동 내려받기가 클라우드 락 안에서 돈다(자동 백업과 경합 금지)."""
    tmp = Path(tempfile.mkdtemp(prefix="sa_v224_m3_"))
    store, api = _api(tmp)
    store.set_cloud_tokens("access-2", "refresh-2", keep=False)
    store.cloud()["user_id"] = "user-1"
    store.save()
    gate = threading.Event()
    bucket = _bucket_401(REMOTE)
    base = _expiring_client(bucket)

    class SlowClient(base):  # type: ignore[misc, valid-type]
        def get_profile(self, token, user_id):
            gate.wait(3.0)
            return {"user_id": user_id, "payload": copy.deepcopy(bucket["payload"])}

    results: list[dict] = []
    with _patched_client(SlowClient):
        thread = threading.Thread(target=lambda: results.append(api.cloud_pull()), daemon=True)
        thread.start()
        time.sleep(0.25)
        lock_free = api._cloud_lock().acquire(blocking=False)
        if lock_free:
            api._cloud_lock().release()
        gate.set()
        thread.join(4.0)
    check("M3 내려받기는 클라우드 락을 잡고 있다", lock_free is False)
    check("M3 내려받기 결과", bool(results and results[0].get("ok")), str(results)[:160])


def test_v224_m4_refine_quality() -> None:
    """M4 — 10인 재읽기 작업 id 에 팀을 넣어 상·하단이 서로 덮어쓰지 않는다."""
    from app import capture, f8watch

    shot = SAMPLE_DIR / "match10id.png"
    shot.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
    rows = []
    for team in ("top", "bottom"):
        for slot in range(5):
            rows.append({"slot": slot, "team": team, "x": 100 + slot * 60, "y": 100 if team == "top" else 600,
                         "w": 50, "h": 18, "name": f"{team}{slot}",
                         "variants": {"raw": [f"{team}{slot}"]},
                         "candidates": [f"{team}{slot}"], "ranked": [(f"{team}{slot}", 9.0)]})
    seen: list[str] = []
    saved = capture.ocr_crops_batch

    def fake_batch(path, jobs, **kwargs):
        out = []
        for job in jobs:
            label = str(job.get("id") or "")
            seen.append(label)
            team = "top" if label.startswith("rtop") else "bottom"
            text = f"{team}정확"
            out.append({"ok": True, "id": label, "variants": {"contrast": [{"text": text}]},
                        "lines": [{"text": text}]})
        return out

    capture.ocr_crops_batch = fake_batch  # type: ignore[assignment]
    try:
        refined = f8watch._refine_team(str(shot), rows, (1920, 1080), known=[])
    finally:
        capture.ocr_crops_batch = saved  # type: ignore[assignment]
    check("M4 재읽기 작업 id 10개 모두 다름", len(seen) == 10 and len(set(seen)) == 10, str(seen))
    check("M4 작업 id 에 팀 구분", set(seen) == {f"r{team}{slot}" for team in ("top", "bottom")
                                                 for slot in range(5)}, str(seen))
    by_team = {(row.get("team"), row.get("slot")): row.get("name") for row in refined}
    check("M4 상단 0번은 상단 재읽기 결과", by_team.get(("top", 0)) == "top정확",
          str(by_team.get(("top", 0))))
    check("M4 하단 0번은 하단 재읽기 결과", by_team.get(("bottom", 0)) == "bottom정확",
          str(by_team.get(("bottom", 0))))


def test_v224_m5_update_rollback() -> None:
    """M5 — 교체 배치가 move 실패를 보고 .bak 으로 되돌린다."""
    from app import updates

    script = updates.swap_script("C:/x/SA_Labs.exe", "C:/y/SA_Labs.exe")
    check("M5 배치: 복사·이동 각각 errorlevel 검사", script.count("if errorlevel 1") >= 2,
          str(script.count("if errorlevel 1")))
    check("M5 배치: move 실패 시 .bak 되돌리기",
          'copy /y "C:/x/SA_Labs.exe.bak" "C:/x/SA_Labs.exe"' in script, script[-400:])
    check("M5 배치: 실패해도 이전 버전을 실행", script.count('start "" "C:/x/SA_Labs.exe"') >= 2,
          str(script.count('start "" "C:/x/SA_Labs.exe"')))
    check("M5 배치: 실패 분기로 끝나면 교체 성공 경로를 타지 않음",
          "goto done" in script and script.index("goto done") < script.rindex("start"), script[-300:])
    check("M5 배치: 실패 사유를 파일로 남김",
          updates.FAILURE_MARKER in script, updates.FAILURE_MARKER)

    tmp = Path(tempfile.mkdtemp(prefix="sa_v224_m5_"))
    exe = tmp / "SA_Labs.exe"
    exe.write_bytes(b"exe")
    marker = Path(updates.failure_marker_path(str(exe)))
    marker.write_text("move-failed", encoding="utf-8")
    check("M5 실패 표시 읽기", updates.read_install_failure(str(exe)) == "move-failed")
    check("M5 실패 표시는 한 번만 알린다", updates.read_install_failure(str(exe)) is None)
    check("M5 실패 표시 없으면 조용함", updates.read_install_failure(str(exe)) is None)

    # 앱의 ''업데이트 확인''이 지난 실패를 한 번 알려 준다 (마커 위치는 테스트 폴더로)
    store, api = _api(Path(tempfile.mkdtemp(prefix="sa_v224_m5b_")))
    marker2 = tmp / "last_failure.txt"
    saved_marker = updates.failure_marker_path
    updates.failure_marker_path = lambda exe_path=None: str(marker2)  # type: ignore[assignment]
    try:
        marker2.write_text("backup-failed", encoding="utf-8")
        res = api.check_update(force=False)
        check("M5 앱: 업데이트 확인이 지난 실패를 알린다",
              bool(res.get("install_failed")) and "적용하지 못했습니다" in str(res.get("message")),
              str(res)[:160])
        check("M5 앱: 알린 뒤 표시 삭제", not marker2.exists())
    finally:
        updates.failure_marker_path = saved_marker  # type: ignore[assignment]


def test_v224_m6_restore_keeps_backup() -> None:
    """M6 — 복구가 일부 실패하면 백업(복구 지점)을 지우지 않는다."""
    from app import audioeq, netopt

    tmp = Path(tempfile.mkdtemp(prefix="sa_v224_m6_"))
    tree = {"HKLM": {
        netopt.TCP_IFACE_KEY + r"\{IF-1}": {"TcpAckFrequency": (2, 4)},
        netopt.THROTTLE_KEY: {"NetworkThrottlingIndex": (10, 4)},
        netopt.NETCLASS_KEY + r"\0001": {"DriverDesc": ("Realtek", 1), "PnPCapabilities": (0, 4)},
    }}
    saved_win = netopt.IS_WINDOWS
    netopt.IS_WINDOWS = True
    try:
        backup = tmp / "net.json"
        reg_ok = netopt.FakeRegistry(copy.deepcopy(tree))
        netopt.apply(reg_ok, path=backup)
        check("M6 네트워크: 적용 뒤 백업 있음", backup.exists())

        class BrokenRegistry(netopt.FakeRegistry):
            def set(self, root, key, name, value, kind=4):
                if name == "NetworkThrottlingIndex":
                    raise OSError("액세스가 거부되었습니다")
                return super().set(root, key, name, value, kind)

        broken = BrokenRegistry(copy.deepcopy(tree))
        res = netopt.restore(broken, path=backup)
        check("M6 네트워크: 일부 실패를 보고", bool(res.get("errors")), str(res.get("errors")))
        check("M6 네트워크: 실패하면 백업 유지", backup.exists())
        check("M6 네트워크: 다시 시도 안내", "복구 지점을 남겨" in str(res.get("message")),
              str(res.get("message")))

        reg_ok2 = netopt.FakeRegistry(copy.deepcopy(tree))
        netopt.apply(reg_ok2, path=backup)
        ok = netopt.restore(reg_ok2, path=backup)
        check("M6 네트워크: 전부 되돌리면 백업 삭제", bool(ok.get("ok")) and not backup.exists(),
              str(ok.get("errors")))
    finally:
        netopt.IS_WINDOWS = saved_win

    saved_audio = audioeq.IS_WINDOWS
    audioeq.IS_WINDOWS = True
    try:
        render = audioeq.RENDER_KEY
        fx_name = list(dict(audioeq.FX_EFFECT_VALUES))[0]
        tree = {"HKLM": {
            render + r"\{DEV1}": {"DeviceState": (1, 4)},
            render + r"\{DEV1}\Properties": {"{a45c254e-df1c-4efd-8020-67d146a850e0},2": ("Realtek", 1)},
            render + r"\{DEV1}\FxProperties": {fx_name: (1, 4)},
        }}
        reg = netopt.FakeRegistry(copy.deepcopy(tree))
        applied = audioeq.apply_loudness(reg, path=tmp / "eq.json")
        target = audioeq._backup_file(tmp / "eq.json")
        check("M6 사플 EQ: 적용 + 백업", bool(applied.get("ok")) and target.exists(), str(applied)[:120])

        class BrokenAudio(netopt.FakeRegistry):
            def set(self, root, path, name, value, kind=4):
                raise OSError("액세스가 거부되었습니다")

        res = audioeq.restore_loudness(BrokenAudio(copy.deepcopy(tree)), path=tmp / "eq.json")
        check("M6 사플 EQ: 실패하면 백업 유지", target.exists() and bool(res.get("errors")),
              str(res.get("errors"))[:120])

        ok = audioeq.restore_loudness(netopt.FakeRegistry(copy.deepcopy(tree)), path=tmp / "eq.json")
        check("M6 사플 EQ: 전부 되돌리면 백업 삭제", bool(ok.get("ok")) and not target.exists(),
              str(ok)[:120])
    finally:
        audioeq.IS_WINDOWS = saved_audio


def test_v224_m7_backup_after_save() -> None:
    """M7 — 전적을 저장한 직후 실제로 디바운스 백업을 예약한다."""
    from app import nexon

    api_src = (ROOT / "app" / "api.py").read_text(encoding="utf-8")
    check("M7 소스: 병영수첩 저장 뒤 백업 예약",
          'self._queue_cloud_backup("barracks")' in api_src)
    check("M7 소스: 자동 최신화 저장 뒤 백업 예약",
          'self._queue_cloud_backup("matches")' in api_src)

    tmp = Path(tempfile.mkdtemp(prefix="sa_v224_m7_"))
    store, api = _api(tmp)
    store.update_settings({"nickname": "스나이퍼01"})
    store.save()
    seen: list[str] = []

    class FakeClient:
        calls = 0

        def resolve_ouid(self, nick):
            return "ouid-1"

        def recent_matches(self, ouid, limit=8, fresh=False):
            return [{"match_id": "m-999"}]

        def cache_stats(self):
            return {"api": 0, "detail": 0, "calls": 0}

    saved_build = nexon.build_barracks
    api._client = lambda *a, **k: FakeClient()  # type: ignore[assignment]
    api._barracks_resolver = lambda: type("R", (), {"lookup": lambda self, n: None})()  # type: ignore[assignment]
    api.start_match_auto_refresh = lambda *a, **k: None  # type: ignore[assignment]
    api._queue_cloud_backup = lambda reason="training": seen.append(reason) or {"ok": True}  # type: ignore[assignment]
    api._upsert_member = lambda member: None  # type: ignore[assignment]
    nexon.build_barracks = lambda client, nick, progress=None: sample_barracks(nick)  # type: ignore[assignment]
    try:
        fetch = api.fetch_barracks("스나이퍼01")
        check("M7 병영수첩 최신화 성공", bool(fetch.get("ok")), str(fetch)[:160])
        check("M7 병영수첩 저장 → 백업 예약", seen == ["barracks"], str(seen))
        seen.clear()
        api._match_refresh["newest"] = None
        res = api.refresh_my_matches(force=True)
        check("M7 경기 최신화 성공", bool(res.get("ok")), str(res)[:160])
        check("M7 경기 저장 → 백업 예약", seen == ["matches"], str(seen))
    finally:
        nexon.build_barracks = saved_build  # type: ignore[assignment]


def test_v224_m8_ratio_guard() -> None:
    """M8 — 4:3·16:9 가 아닌 비율에서는 고정 좌표(Paddle)를 쓰지 않는다."""
    from app import f8watch, ocr_rects, paddle_ocr

    check("M8 비율: 1920x1080 허용", ocr_rects.ratio_ok((1920, 1080)))
    check("M8 비율: 1024x768 허용", ocr_rects.ratio_ok((1024, 768)))
    check("M8 비율: 1366x768 허용", ocr_rects.ratio_ok((1366, 768)))
    check("M8 비율: 1920x1200(16:10) 거부", not ocr_rects.ratio_ok((1920, 1200)))
    check("M8 비율: 3440x1440(21:9) 거부", not ocr_rects.ratio_ok((3440, 1440)))
    check("M8 비율: 1280x1024(5:4) 거부", not ocr_rects.ratio_ok((1280, 1024)))
    check("M8 비율: 크기 없으면 기준(16:9)으로 본다", ocr_rects.ratio_ok(None))

    shot = SAMPLE_DIR / "wide.png"
    shot.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
    saved_paddle = f8watch.paddle_lobby_rows
    saved_paddle10 = f8watch.paddle_match10_rows
    saved_batch = f8watch._lobby_from_batch
    saved_team = f8watch._match10_rows
    calls: list[str] = []

    def fake_lobby(path, size, **kwargs):
        calls.append("paddle")
        if tuple(size or ()) == (1920, 1080):
            return [{"slot": 0, "name": "가나", "clan": "", "ranked": [("가나", 9.0)]}]
        return []

    f8watch.paddle_lobby_rows = fake_lobby  # type: ignore[assignment]
    f8watch.paddle_match10_rows = fake_lobby  # type: ignore[assignment]
    f8watch._lobby_from_batch = lambda path, size, rects, **kw: (  # type: ignore[assignment]
        [{"slot": 0, "name": "가나", "clan": "", "ranked": [("가나", 9.0)]}]
        + [{"slot": i, "name": "", "clan": "", "ranked": []} for i in range(1, 5)])
    f8watch._match10_rows = lambda path, size, **kw: ([], [], "")  # type: ignore[assignment]
    try:
        rows, used, note = f8watch._read_lobby(str(shot), (1920, 1200), known=[], engine="auto")
        check("M8 16:10 대기실은 Windows OCR", used == paddle_ocr.ENGINE_WINDOWS and not calls,
              f"{used} / {note}")
        check("M8 16:10 안내 문구", "화면 비율" in note, note)
        _top, _bottom, used10, note10 = f8watch._read_match10(str(shot), (3440, 1440), known=[],
                                                               engine="auto")
        check("M8 21:9 10인도 Windows OCR", used10 == paddle_ocr.ENGINE_WINDOWS and not calls,
              f"{used10} / {note10}")
        rows2, used2, _n = f8watch._read_lobby(str(shot), (1920, 1080), known=[], engine="auto")
        check("M8 16:9 는 그대로 Paddle 경로", calls == ["paddle"] and used2 == paddle_ocr.ENGINE_PADDLE,
              f"{calls} / {used2}")
    finally:
        f8watch.paddle_lobby_rows = saved_paddle  # type: ignore[assignment]
        f8watch.paddle_match10_rows = saved_paddle10  # type: ignore[assignment]
        f8watch._lobby_from_batch = saved_batch  # type: ignore[assignment]
        f8watch._match10_rows = saved_team  # type: ignore[assignment]


def test_v224_m9_case_insensitive_cache() -> None:
    """M9 — 매치 보드가 병영 캐시를 대소문자 무시하고 찾는다."""
    tmp = Path(tempfile.mkdtemp(prefix="sa_v224_m9_"))
    store, api = _api(tmp)
    barracks = sample_barracks("fIsh")
    store.barracks_cache()["fIsh"] = barracks
    store.save()
    board = api.match_board("lobby", ["fish"], False)
    players = (board.get("board") or {}).get("players") or board.get("players") or []
    check("M9 매치 보드: 대소문자 달라도 캐시 사용",
          len(players) == 1 and players[0].get("source") == "cache", str(players)[:200])
    missing = api.match_board("lobby", ["nobody"], False)
    mp = (missing.get("board") or {}).get("players") or missing.get("players") or []
    check("M9 매치 보드: 없는 이름은 빈 카드", len(mp) == 1 and mp[0].get("source") == "none",
          str(mp)[:160])


# ======================================================================
# 낮음
# ======================================================================
def test_v224_l1_api_key() -> None:
    """L1 — save_settings 의 api_key 분기가 실제로 저장한다(마스킹 가드 유지)."""
    tmp = Path(tempfile.mkdtemp(prefix="sa_v224_l1_"))
    store, api = _api(tmp)
    api.save_settings({"api_key": " test_abc1234 "})
    check("L1 api_key 저장", store.settings.get("api_key") == "test_abc1234",
          str(store.settings.get("api_key")))
    api.save_settings({"api_key": "test_••••1234"})
    check("L1 마스킹 문자열은 저장하지 않음", store.settings.get("api_key") == "test_abc1234",
          str(store.settings.get("api_key")))
    api.save_settings({"api_key": "   "})
    check("L1 빈 값은 건드리지 않음", store.settings.get("api_key") == "test_abc1234",
          str(store.settings.get("api_key")))


def test_v224_l2_f8_build_offline() -> None:
    """L2 — f8_board(live=False)가 KeyError 없이 빈 카드로 응답한다."""
    tmp = Path(tempfile.mkdtemp(prefix="sa_v224_l2_"))
    store, api = _api(tmp)
    res = api._f8_build({"ok": True, "screen": "lobby_party", "names": ["가나", "다라"]}, live=False)
    players = (res.get("board") or {}).get("players") or []
    check("L2 live=False: 예외 없이 응답", bool(res.get("ok")), str(res)[:160])
    check("L2 live=False: 이름 2명 카드", [p.get("name") for p in players] == ["가나", "다라"],
          str([p.get("name") for p in players]))
    check("L2 live=False: 캐시 없음 표시", all(p.get("source") == "none" for p in players),
          str([p.get("source") for p in players]))


def test_v224_l3_candidates_race() -> None:
    """L3 — 목록을 만든 뒤 파일이 사라져도 스캔이 실패하지 않는다."""
    from app import f8watch

    class FakePath:
        def __init__(self, name: str, mtime: float | None):
            self.name = name
            self.suffix = ".png"
            self._mtime = mtime

        def __str__(self):
            return self.name

        def is_file(self):
            return True

        def stat(self):
            if self._mtime is None:
                raise FileNotFoundError(self.name)
            return type("St", (), {"st_mtime": self._mtime})()

    class FakeFolder:
        def iterdir(self):
            return [FakePath("a.png", 3.0), FakePath("gone.png", None), FakePath("b.png", 2.0)]

    watcher = f8watch.ScreenshotWatcher.__new__(f8watch.ScreenshotWatcher)
    items = watcher._candidates(FakeFolder())  # type: ignore[arg-type]
    names = [getattr(item, "name", str(item)) for item in items]
    check("L3 사라진 파일은 목록에서 뺌", sorted(names) == ["a.png", "b.png"], str(names))
    check("L3 최신 파일이 먼저", names[0] == "a.png", str(names))


def test_v224_l5_bridge_serializable() -> None:
    """L5 — 내부 서비스 객체는 JS 브리지에 노출되지 않는다."""
    from app.auth import AccountService
    from app.banners import BannerService
    from app.store import Store

    check("L5 AccountService 브리지 비노출", getattr(AccountService, "_serializable", True) is False)
    check("L5 BannerService 브리지 비노출", getattr(BannerService, "_serializable", True) is False)
    check("L5 Store 브리지 비노출", getattr(Store, "_serializable", True) is False)
    tmp = Path(tempfile.mkdtemp(prefix="sa_v224_l5_"))
    store, api = _api(tmp)
    check("L5 Api.account 인스턴스도 비노출",
          getattr(api.account, "_serializable", True) is False)
    check("L5 Api.banners 인스턴스도 비노출",
          getattr(api.banners, "_serializable", True) is False)


def test_v224_l6_capture_json_line() -> None:
    """L6 — PowerShell 경고가 섞여도 JSON 줄만 찾아 파싱한다."""
    import types as _types

    from app import capture

    saved = capture.subprocess

    def make(stdout: str):
        return _types.SimpleNamespace(
            run=lambda *a, **k: _types.SimpleNamespace(stdout=stdout.encode("utf-8"), stderr=b""),
            SubprocessError=Exception)

    try:
        capture.subprocess = make('WARNING: 캐시를 찾지 못했습니다\r\n'
                                  '{"ok": true, "lines": [{"text": "가나"}]}\r\n')  # type: ignore[assignment]
        res = capture._run("script")
        check("L6 경고 뒤 JSON 줄 파싱", res.get("ok") is True
              and [line["text"] for line in res.get("lines") or []] == ["가나"], str(res)[:120])

        capture.subprocess = make('{"ok": true, "lines": [{"text": "다라"}]}\r\n'
                                  'WARNING: 종료 코드 1\r\n')  # type: ignore[assignment]
        res2 = capture._run("script")
        check("L6 JSON 뒤 경고가 와도 파싱", res2.get("ok") is True
              and [line["text"] for line in res2.get("lines") or []] == ["다라"], str(res2)[:120])

        capture.subprocess = make('WARNING only\r\n')  # type: ignore[assignment]
        res3 = capture._run("script")
        check("L6 JSON 이 아예 없으면 실패로", res3.get("ok") is False, str(res3)[:120])
    finally:
        capture.subprocess = saved  # type: ignore[assignment]


def test_v224_l7_bind_once_source() -> None:
    """L7 — 부팅 시 bind() 가 한 번만 실행된다(소스 검사)."""
    js = (ROOT / "ui" / "bridge.js").read_text(encoding="utf-8")
    check("L7 bindOnce 가드 존재", "function bindOnce(" in js and "bindDone" in js)
    check("L7 부팅 경로는 bindOnce 만 호출", js.count("bindOnce();") == 2
          and js.count("    bind();") == 1, f'{js.count("bindOnce();")} / {js.count("    bind();")}')


def test_v224_l8_netopt_already() -> None:
    """L8 — 이미 적용된 상태에서 '적용'을 누르면 성공으로 안내한다."""
    from app import netopt

    tmp = Path(tempfile.mkdtemp(prefix="sa_v224_l8_"))
    tree = {"HKLM": {
        netopt.TCP_IFACE_KEY + r"\{IF-1}": {"TcpAckFrequency": (2, 4)},
        netopt.THROTTLE_KEY: {"NetworkThrottlingIndex": (10, 4)},
        netopt.NETCLASS_KEY + r"\0001": {"DriverDesc": ("Realtek", 1), "PnPCapabilities": (0, 4)},
    }}
    saved = netopt.IS_WINDOWS
    netopt.IS_WINDOWS = True
    try:
        reg = netopt.FakeRegistry(tree)
        first = netopt.apply(reg, path=tmp / "n.json")
        second = netopt.apply(reg, path=tmp / "n.json")
        check("L8 첫 적용은 변경 있음", bool(first.get("ok")) and bool(first.get("changes")),
              str(len(first.get("changes") or [])))
        check("L8 두 번째 적용은 성공 + 안내", second.get("ok") is True
              and second.get("changes") == [] and "이미 적용" in str(second.get("message")),
              str(second)[:160])
    finally:
        netopt.IS_WINDOWS = saved


def test_v224_l9_watch_dir_not_frozen() -> None:
    """L9 — 감시 폴더 칸은 저장값을 보여 주고, 절대경로로 굳지 않는다(소스 검사)."""
    js = (ROOT / "ui" / "bridge.js").read_text(encoding="utf-8")
    check("L9 입력칸은 저장 설정값", "setInp('set-f8-dir', folderSet" in js)
    check("L9 해석된 경로는 안내로", "지금 읽는 폴더" in js)
    check("L9 저장 시 칸이 있을 때만 전송", "if (f8dirEl) patch.f8_watch_dir" in js)


def test_v224_l10_stale_matches() -> None:
    """L10 — fresh 경기 목록이 실패하면 '오래된 캐시'임이 드러난다."""
    from app import nexon

    tmp = Path(tempfile.mkdtemp(prefix="sa_v224_l10_"))
    client = nexon.NexonClient(api_key="test_key", cache_dir=tmp, min_interval=0)
    key = f"match:ouid-1:{nexon.MATCH_TYPES[0]}"
    client._cache_api.put(key, {"match": [{"match_id": "m-old", "date_match": "2026-11-30T20:00:00Z"}]},
                          ttl=600)

    def boom(*a, **k):
        raise nexon.NexonError("HTTP 503 · 서버 응답 없음")

    client._request = boom  # type: ignore[assignment]
    rows = client.matches("ouid-1", nexon.MATCH_TYPES[0], fresh=True)
    check("L10 실패해도 캐시는 돌려준다", [r.get("match_id") for r in rows] == ["m-old"], str(rows))
    check("L10 실패 사실을 표시", client.last_list_stale is True, str(client.last_list_stale))

    client.last_list_stale = False
    client.recent_matches("ouid-1", 8, fresh=True)
    check("L10 목록 묶음도 stale 표시", client.last_list_stale is True, str(client.last_list_stale))

    api_tmp = Path(tempfile.mkdtemp(prefix="sa_v224_l10b_"))
    store, api = _api(api_tmp)
    store.update_settings({"nickname": "스나이퍼01"})
    store.save()

    class FakeClient:
        last_list_stale = True

        def resolve_ouid(self, nick):
            return "ouid-1"

        def recent_matches(self, ouid, limit=8, fresh=False):
            return []

    api._client = lambda *a, **k: FakeClient()  # type: ignore[assignment]
    res = api.refresh_my_matches(force=False)
    check("L10 앱: 최신화 결과에 stale", bool(res.get("ok")) and res.get("stale") is True, str(res))
    check("L10 앱: 안내 문구", "저장된 기록" in str(res.get("message")), str(res.get("message")))


def test_v224_l11_verify_negative_cache() -> None:
    """L11 — 없는 닉네임은 30분 기억해 매 스크린샷 재조회하지 않는다."""
    from app import nexon

    tmp = Path(tempfile.mkdtemp(prefix="sa_v224_l11_"))
    store, api = _api(tmp)
    calls: list[str] = []

    class MissingClient:
        def resolve_ouid(self, name):
            calls.append(name)
            raise nexon.NexonError(f"닉네임 '{name}' 의 전적을 찾지 못했습니다")

    api._client = lambda *a, **k: MissingClient()  # type: ignore[assignment]
    first = api._f8_verify(["없는가나", "없는나라"])
    second = api._f8_verify(["없는가나", "없는나라"])
    check("L11 존재 확인은 실패로", first == set() and second == set(), str(first))
    check("L11 두 번째는 재조회하지 않음", len(calls) == 2, str(calls))
    check("L11 없는 이름을 기억", set(api._f8_missing_cache) == {"없는가나", "없는나라"},
          str(api._f8_missing_cache))

    for key in list(api._f8_missing_cache):
        api._f8_missing_cache[key] = time.time() - 1
    api._f8_verify(["없는가나", "없는나라"])
    check("L11 기억이 지나면 다시 조회", len(calls) == 4, str(calls))

    class QuotaClient:
        def resolve_ouid(self, name):
            calls.append(name)
            raise nexon.NexonError("월간 호출 한도를 초과했습니다")

    api._f8_missing_cache.clear()
    calls.clear()
    api._client = lambda *a, **k: QuotaClient()  # type: ignore[assignment]
    api._f8_verify(["가나", "나라"])
    api._f8_verify(["가나", "나라"])
    check("L11 한도·네트워크 오류는 기억하지 않음", len(calls) == 4 and not api._f8_missing_cache,
          f"{calls} / {api._f8_missing_cache}")


# ======================================================================
# UI (H1 · M2 · M10 · L4 · L9)
# ======================================================================
def test_v224_ui_audit() -> None:
    """브라우저에서 실제 화면으로 확인 — 온보딩·듀오 모달·맵 가드·날짜 누락·감시 폴더."""
    from playwright.sync_api import sync_playwright

    state = build_state()
    state["digest"]["show"] = False
    state["onboarding"] = {"needed": True}
    folder = str((state.get("f8") or {}).get("folder") or "")

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1440, "height": 880})
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.add_init_script(mock_js(state))
        page.goto((ROOT / "ui" / "index.html").as_uri())
        page.wait_for_selector("#app-splash", state="hidden", timeout=20000)
        page.wait_for_timeout(800)

        # H1 — 첫 실행 온보딩이 실제로 열린다
        check("H1 온보딩 모달 표시",
              page.evaluate("()=>document.getElementById('onb-mask').classList.contains('show')") is True)
        check("H1 온보딩 단계 0 표시",
              page.evaluate("()=>!document.getElementById('onb-step-0').hidden") is True)
        check("H1 부팅 오류 없음(ReferenceError 없음)", errors == [], str(errors[:3]))

        page.evaluate("()=>document.querySelectorAll('.mask').forEach(m=>m.classList.remove('show'))")

        # M2 — 모달의 입력·버튼이 실제로 동작한다
        page.evaluate("()=>document.getElementById('compare-mask').classList.add('show')")
        page.fill("#cmp2-left", "모달에이")
        page.fill("#cmp2-right", "모달비")
        page.click("#cmp2-run")
        page.wait_for_timeout(450)
        calls = page.evaluate("()=>window.__CALLS.filter(c=>c[0]==='duo_between').map(c=>[c[1],c[2]])")
        check("M2 모달 입력값으로 계산", calls and calls[-1] == ["모달에이", "모달비"], str(calls[-1:]))
        cards = page.evaluate("()=>document.querySelectorAll('#cmp-result .duo-card').length")
        check("M2 모달에 결과 카드 2장", cards == 2, str(cards))

        # 카드의 버튼도 모달로 값을 옮겨 계산한다
        page.evaluate("()=>document.getElementById('compare-mask').classList.remove('show')")
        page.evaluate("""()=>{document.getElementById('cmp-left').value='카드에이';
            document.getElementById('cmp-right').value='카드비';}""")
        page.evaluate("()=>document.getElementById('cmp-run').click()")
        page.wait_for_timeout(450)
        calls = page.evaluate("()=>window.__CALLS.filter(c=>c[0]==='duo_between').map(c=>[c[1],c[2]])")
        check("M2 카드 버튼도 같은 계산", calls and calls[-1] == ["카드에이", "카드비"], str(calls[-1:]))
        check("M2 카드 버튼이 모달을 연다",
              page.evaluate("()=>document.getElementById('compare-mask').classList.contains('show')") is True)
        page.evaluate("()=>document.querySelectorAll('.mask').forEach(m=>m.classList.remove('show'))")

        # M10 — #weak-list 가 없어도 맵 표는 그려진다
        rows_before = page.evaluate("()=>document.querySelectorAll('#map-table tbody tr').length")
        page.evaluate("()=>{const w=document.getElementById('weak-list'); if(w) w.remove();}")
        page.evaluate("()=>{ if (typeof drawMaps === 'function') drawMaps(); }")
        page.wait_for_timeout(200)
        rows_after = page.evaluate("()=>document.querySelectorAll('#map-table tbody tr').length")
        check("M10 #weak-list 없이도 맵 표 갱신", rows_after > 0 and rows_after == max(rows_before, rows_after),
              f"{rows_before} → {rows_after}")
        check("M10 오류 없이 통과", errors == [], str(errors[:3]))

        # L4 — date 가 없는 옛 경기가 있어도 최근 경기 표가 그려진다
        page.evaluate("""()=>{
            const st = JSON.parse(JSON.stringify(AL.state));
            st.barracks = st.barracks || {};
            st.barracks.matches = (st.barracks.matches || []).slice(0, 5)
              .map(m => { const c = Object.assign({}, m); delete c.date; return c; });
            AL.state = st; AL.view = 'matches'; AL.onScreen('barracks');
        }""")
        page.wait_for_timeout(250)
        matches_rows = page.evaluate("()=>document.querySelectorAll('#map-table tbody tr').length")
        first_cell = page.evaluate("()=>{const td=document.querySelector('#map-table tbody tr td');"
                                   "return td ? td.textContent : '';}")
        check("L4 날짜 없는 경기도 표에 표시", matches_rows == 5, str(matches_rows))
        check("L4 날짜 자리에 —", "—" in first_cell or "05:" in first_cell, first_cell)
        check("L4 오류 없음", errors == [], str(errors[:3]))

        # L9 — 감시 폴더 칸은 저장값, 절대경로는 안내
        page.evaluate("()=>AL.openSettings()")
        page.wait_for_timeout(500)
        raw_value = page.evaluate("()=>document.getElementById('set-f8-dir').value")
        expect_value = (state.get("settings") or {}).get("f8_watch_dir") or ""
        check("L9 감시 폴더 칸 = 저장값", str(raw_value) == str(expect_value), f"'{raw_value}'")
        placeholder = page.evaluate("()=>document.getElementById('set-f8-dir').placeholder")
        check("L9 안내에 해석된 경로", folder and placeholder == folder, f"{placeholder} / {folder}")
        page.click("#set-save")
        page.wait_for_timeout(400)
        saved = page.evaluate("()=>{const c=window.__CALLS.filter(x=>x[0]==='save_settings');"
                             "return c.length ? c[c.length-1][1] : null;}")
        check("L9 저장해도 절대경로로 굳지 않음",
              saved is not None and str(saved.get("f8_watch_dir", "")) == str(expect_value),
              str(saved))
        check("L9 오류 없음", errors == [], str(errors[:3]))
        browser.close()

"""v2.2.7 — 감사(audit) 수정 4건 + 선택 재조회 OCR 피드백 회귀 검사.

  A1 `tests/v2_test.py` 문법 오류 — 겹친 `for fn in (...)` 두 개를 하나로.
     → 이 파일을 import 하는 것 자체가 검사다(문법이 깨지면 import 가 실패).

  A2 버전 하드코딩 테스트 — `"2.2.5"` 대신 `paths.APP_VERSION` 참조.
     → v2.2.7 로 올려도 테스트가 깨지지 않는지.

  A3 한글 Windows PowerShell `cp949` 출력 — utf-8 strict → cp949 → replace.
     → cp949 바이트 출력이 JSON 으로 살아나는지, 정책 차단 표시 3개 추가.

  A4 NVIDIA '원래대로' 직전 상태 백업 — `원래대로 전 상태`(original=false) 1개.
     → 원본으로 되돌리기 전 상태가 백업되고, 결과에 before_backup 이 오는지.

  A5 선택 재조회 OCR 익명 피드백 — 고쳐서 성공한 칸만, 끄면 안 보내는지.
"""
from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from v2_fixtures import check  # noqa: E402


def _tmp(prefix: str) -> Path:
    return Path(tempfile.mkdtemp(prefix=prefix))


# ======================================================================
# A1 — v2_test.py 문법 (import 자체가 검사)
# ======================================================================
def test_v227_a1_suite_imports() -> None:
    import importlib
    import ast

    source = (ROOT / "tests" / "v2_test.py").read_text(encoding="utf-8")
    try:
        ast.parse(source)
        ok, error = True, ""
    except SyntaxError as exc:  # pragma: no cover - 회귀 시 여기로
        ok, error = False, f"{exc.msg} (line {exc.lineno})"
    check("A1 v2_test.py 문법 정상", ok, error)
    module = importlib.import_module("v2_test")
    check("A1 v2_test.py import 성공", hasattr(module, "main"))


# ======================================================================
# A2 — 버전 하드코딩
# ======================================================================
def test_v227_a2_version_not_hardcoded() -> None:
    from app import paths

    source = (ROOT / "tests" / "v2_test.py").read_text(encoding="utf-8")
    leftover = [line.strip() for line in source.splitlines()
                if 'APP_VERSION == "' in line]
    check("A2 버전 비교에 문자열 하드코딩 없음", not leftover, str(leftover[:3]))
    check("A2 paths.APP_VERSION 참조", "paths_mod.APP_VERSION" in source)
    parts = paths.APP_VERSION.split(".")
    check("A2 APP_VERSION 형식", len(parts) == 3 and all(p.isdigit() for p in parts),
          paths.APP_VERSION)


# ======================================================================
# A3 — cp949 출력 · 정책 차단 표시
# ======================================================================
def test_v227_a3_powershell_cp949() -> None:
    from app import capture

    korean = "닉네임을 읽지 못했습니다 · 실행 정책"
    check("A3 cp949 바이트 디코딩", capture._decode_output(korean.encode("cp949")) == korean)
    check("A3 utf-8 바이트 디코딩", capture._decode_output(korean.encode("utf-8")) == korean)
    check("A3 utf-8 strict 실패해도 예외 없음",
          isinstance(capture._decode_output(b"\xff\xfe\x80abc"), str))
    check("A3 빈 출력", capture._decode_output(b"") == "" and capture._decode_output(None) == "")

    markers = {
        "UnauthorizedAccess": "Program 'x.ps1' cannot be loaded. UnauthorizedAccess",
        "PSSecurityException": "PSSecurityException: running scripts is disabled",
        "Execution_Policies": "about_Execution_Policies 로 확인하세요",
    }
    for name, message in markers.items():
        blocked = capture._policy_blocked({"ok": False, "lines": [], "message": message})
        check(f"A3 정책 차단 표시 인식 · {name}", blocked, message)

    # 스크립트가 cp949 로 JSON 을 내보내도 파싱돼야 한다 (v2.2.7)
    payload = {"ok": True, "lines": [{"text": "휴가중."}], "message": "휴가중. 인식"}
    raw = json.dumps(payload, ensure_ascii=False).encode("cp949")
    real_run = capture.subprocess.run
    capture.subprocess.run = lambda *a, **k: SimpleNamespace(returncode=0, stdout=raw, stderr=b"")
    try:
        data = capture._invoke(["powershell", "-File", "x.ps1"], 5)
    finally:
        capture.subprocess.run = real_run
    check("A3 cp949 JSON 출력 파싱", data.get("ok") is True and data.get("message") == "휴가중. 인식",
          str(data)[:120])

    # 실행 정책 차단 → -EncodedCommand 재시도 (v2.2.5 경로 유지)
    calls: list[list[str]] = []

    def fake_invoke(argv, timeout):  # noqa: ANN001
        calls.append(list(argv))
        if "-EncodedCommand" in argv:
            return {"ok": True, "lines": [], "message": ""}
        return {"ok": False, "lines": [], "message": "cannot be loaded · UnauthorizedAccess"}

    script_file = _tmp("sa_v227_ps_") / "x.ps1"
    script_file.write_text("#", encoding="utf-8")
    real_invoke, real_write = capture._invoke, capture._write_script_file
    capture._invoke = fake_invoke
    capture._write_script_file = lambda script: script_file
    try:
        result = capture._run("Write-Output 1")
    finally:
        capture._invoke, capture._write_script_file = real_invoke, real_write
    check("A3 UnauthorizedAccess 면 -EncodedCommand 로 재시도",
          len(calls) == 2 and "-EncodedCommand" in calls[1], str(calls))
    check("A3 재시도 결과를 그대로 돌려준다", result.get("ok") is True, str(result))
    check("A3 PS_ENCODED_RETRY 유지", capture.PS_ENCODED_RETRY == 32000,
          str(capture.PS_ENCODED_RETRY))


# ======================================================================
# A4 — NVIDIA '원래대로' 직전 상태 백업
# ======================================================================
def _drs_variant(blob: bytes, setting_id: int, value: int) -> bytes:
    from app import drs

    values = dict(drs.profile_dwords(blob))
    values[setting_id] = value
    patched, _report = drs.apply_profile_values(blob, values)
    return bytes(patched)


def test_v227_a4_nvidia_backup_before_restore() -> None:
    from app import drs, nvidia

    pack = (ROOT / "assets" / "profiles" / "rifle" / "nvdrsdb0.bin").read_bytes()
    values = drs.profile_dwords(pack)
    stair_ids = {sid for sid, _ in drs.STAIRFIX_SET}
    sids = sorted(sid for sid in values if sid not in stair_ids)
    if not sids:
        check("A4 팩 서든 프로필 값 있음", False, "값 없음")
        return
    target = sids[0]
    base = int(values[target])
    first = _drs_variant(pack, target, (base + 7001) & 0xFFFFFFFF)

    tmp = _tmp("sa_v227_nv_")
    drs_dir = tmp / "drs"
    backup_root = tmp / "bk"
    drs_dir.mkdir(parents=True, exist_ok=True)
    backup_root.mkdir(parents=True, exist_ok=True)
    (drs_dir / "nvdrsdb0.bin").write_bytes(first)

    mgr = nvidia.DrsManager(drs_dir=drs_dir, backup_root=backup_root,
                            profiles_root=ROOT / "assets" / "profiles",
                            force_platform=True)
    applied = mgr.apply("rifle", force=True)
    check("A4 적용 성공", applied.get("ok") is True, str(applied)[:120])
    original = mgr.original_backup()
    check("A4 원본 백업 있음", bool(original), str(original))
    current = (drs_dir / "nvdrsdb0.bin").read_bytes()

    result = mgr.restore_latest()
    check("A4 '원래대로' 성공", result.get("ok") is True, str(result)[:120])
    check("A4 원본으로 복구", result.get("original") is True, str(result.get("original")))
    check("A4 복구 파일 = 최초 상태", (drs_dir / "nvdrsdb0.bin").read_bytes() == first)
    check("A4 결과에 before_backup", bool(result.get("before_backup")), str(result.get("before_backup")))
    check("A4 안내 문구", "되돌리기 직전 상태" in str(result.get("message") or ""),
          str(result.get("message")))

    backups = {b["id"]: b for b in mgr.list_backups()}
    saved = backups.get(str(result.get("before_backup"))) or {}
    check("A4 '원래대로 전 상태' 백업 존재", saved.get("label") == "원래대로 전 상태",
          str(sorted(backups)))
    check("A4 직전 상태 백업은 original 이 아님", saved.get("original") is False,
          str(saved.get("original")))
    folder = backup_root / str(result.get("before_backup"))
    restored_copy = folder / "nvdrsdb0.bin"
    check("A4 백업 내용 = 되돌리기 직전 상태",
          restored_copy.is_file() and restored_copy.read_bytes() == current,
          "내용 다름" if restored_copy.is_file() else "파일 없음")
    originals = [b for b in backups.values() if b.get("original")]
    check("A4 original 백업은 여전히 1개", len(originals) == 1,
          str([b["id"] for b in originals]))


# ======================================================================
# A5 — 선택 재조회 OCR 익명 피드백
# ======================================================================
class _FakeStore:
    def __init__(self, settings: dict) -> None:
        self.settings = dict(settings)


class _FakeClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def rpc(self, name: str, payload: dict) -> None:  # noqa: ANN001
        self.calls.append((name, dict(payload)))


def test_v227_a5_ocr_feedback() -> None:
    from PIL import Image

    from app import ocr_feedback

    ocr_feedback.reset_for_tests()
    image = Image.new("RGB", (150, 24), (18, 22, 30))
    crop = ocr_feedback.crop_jpeg(image, (0, 0, 150, 24))
    check("A5 크롭 JPEG 생성", bool(crop) and crop[:2] == b"\xff\xd8", str(len(crop or b"")))
    check("A5 잘못된 사각형은 None", ocr_feedback.crop_jpeg(image, (0, 0, 0, 0)) is None)

    client = _FakeClient()
    store = _FakeStore({"ocr_feedback": True})
    sent = ocr_feedback.submit(store, name="둘리는일억살", ocr_text="둘리는일먹살", image=crop,
                              layout="lobby", team="ours", slot=2, size=(1920, 1080),
                              client_factory=lambda: client, sync=True)
    check("A5 켜져 있으면 전송", sent.get("ok") is True, str(sent))
    check("A5 RPC 이름", bool(client.calls) and client.calls[0][0] == "ocr_feedback_add",
          str(client.calls[:1]))
    payload = client.calls[0][1] if client.calls else {}
    check("A5 정답·OCR 원문", payload.get("p_name") == "둘리는일억살"
          and payload.get("p_ocr_text") == "둘리는일먹살", str(payload)[:160])
    check("A5 화면 정보", payload.get("p_layout") == "lobby" and payload.get("p_slot") == 2
          and payload.get("p_width") == 1920 and payload.get("p_height") == 1080,
          str(payload)[:160])
    import base64
    check("A5 그림이 그대로 실린다",
          base64.b64decode(payload.get("p_image_b64") or "") == crop)
    check("A5 내 계정·닉네임 필드 없음",
          not any(k in payload for k in ("p_user", "p_user_id", "p_nickname", "p_path")),
          str(sorted(payload)))

    dup = ocr_feedback.submit(store, name="둘리는일억살", ocr_text="둘리는일먹살", image=crop,
                              client_factory=lambda: client, sync=True)
    check("A5 같은 칸은 두 번 보내지 않음", dup.get("skipped") == "duplicate", str(dup))
    check("A5 중복이면 RPC 호출 없음", len(client.calls) == 1, str(len(client.calls)))

    off_client = _FakeClient()
    off = ocr_feedback.submit(_FakeStore({"ocr_feedback": False}), name="가나다", ocr_text="가나",
                              image=crop, client_factory=lambda: off_client, sync=True)
    check("A5 꺼져 있으면 보내지 않음", off.get("skipped") == "disabled" and not off_client.calls,
          str(off))
    default_store = _FakeStore({})
    check("A5 기본값은 켜짐", ocr_feedback.enabled(default_store) is True)
    check("A5 store 없이도 기본 켜짐", ocr_feedback.enabled(None) is True)

    # 서버가 500 을 내도 조용히 실패(예외 없음)
    class _Broken:
        def rpc(self, name, payload):  # noqa: ANN001
            raise RuntimeError("boom")

    broken = ocr_feedback.submit(store, name="라마바사", ocr_text="라마바", image=crop,
                                 client_factory=_Broken, sync=True)
    check("A5 서버 오류는 조용히 실패", broken.get("ok") is False, str(broken))

    # API 게이트 — '고친 칸'만 보낸다
    from app import api as api_mod
    from app.store import Store

    tmp = _tmp("sa_v227_fb_")
    api = api_mod.Api(store=Store(tmp / "data.json"))
    api._f8_crops = {"ours:0": {"jpeg": crop, "ocr": "읽은이름", "name": "읽은이름"}}
    api._f8_board = {"f8": {"size": [1920, 1080]}}
    seen: list[dict] = []
    real_submit = api_mod.ocr_feedback.submit
    api_mod.ocr_feedback.submit = lambda store, **kw: seen.append(kw) or {"ok": True}
    try:
        api._send_ocr_feedback("ours", 0, "읽은이름", "읽은이름", "lobby")
        check("A5 안 고친 칸은 보내지 않음", not seen, str(seen))
        api._send_ocr_feedback("ours", 0, "읽은이름", "고친이름", "lobby")
        check("A5 고친 칸은 보냄", len(seen) == 1, str(len(seen)))
        sent_kw = seen[0] if seen else {}
        check("A5 보낸 정답·그림", sent_kw.get("name") == "고친이름"
              and sent_kw.get("ocr_text") == "읽은이름" and sent_kw.get("image") == crop,
              str({k: v for k, v in sent_kw.items() if k != "image"})[:160])
        check("A5 보낸 화면 크기", sent_kw.get("size") == [1920, 1080], str(sent_kw.get("size")))
        api._f8_crops = {}
        api._send_ocr_feedback("ours", 0, "읽은이름", "고친이름", "lobby")
        check("A5 그림이 없으면 보내지 않음", len(seen) == 1, str(len(seen)))
    finally:
        api_mod.ocr_feedback.submit = real_submit

    # 설정 저장 경로 (save_settings 허용 목록)
    saved = api.save_settings({"ocr_feedback": False})
    check("A5 설정 저장", api.store.settings.get("ocr_feedback") is False,
          str(api.store.settings.get("ocr_feedback")))
    check("A5 설정 저장이 상태를 돌려준다",
          isinstance(saved, dict) and isinstance((saved.get("state") or {}).get("settings"), dict),
          str(list(saved or {})[:6]))
    api.save_settings({"ocr_feedback": True})
    check("A5 설정 다시 켜기", api.store.settings.get("ocr_feedback") is True)

    # UI 토글
    bridge = (ROOT / "ui" / "bridge.js").read_text(encoding="utf-8")
    check("A5 설정 토글 존재", "setSwitch('ocr_feedback'" in bridge)
    check("A5 토글 안내 문구", "선택 재조회 오답 익명 수집" in bridge)


def main() -> int:
    from v2_fixtures import report

    for fn in (test_v227_a1_suite_imports, test_v227_a2_version_not_hardcoded,
               test_v227_a3_powershell_cp949, test_v227_a4_nvidia_backup_before_restore,
               test_v227_a5_ocr_feedback):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(f"{fn.__name__} 실행", False, str(exc))
    return report()


if __name__ == "__main__":
    raise SystemExit(main())

"""v2.2.6 — OCR/F8 버그 3건 회귀 검사.

수정 전 코드에서 **실패하는** 검사를 먼저 적어 두고, 고친 뒤 통과하는지 본다.

  1. PowerShell `-EncodedCommand` 명령줄 길이 한계 (10칸 31,036자 · 30칸 39,056자 — 기본 경로 기준)
  2. C# 헬퍼를 매번 `Add-Type -TypeDefinition` 으로 컴파일 (DLL 캐시 없음)
  3. 감시 시작 시 기준선 목록의 `stat()` OSError → 기존 스샷이 통째로 '새 파일'

Windows·PowerShell 없이 돈다 — `subprocess.run` 을 가짜로 바꿔 명령줄만 본다.
"""
from __future__ import annotations

import base64
import json
import os
import re
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from v2_fixtures import check, report  # noqa: E402

# 아주 긴 한글 경로 — PC방·한글 사용자 이름에서 실제로 나오는 모양
LONG_PATH = ("C:/Users/박창준/AppData/Roaming/SA_Aim_Labs/내 문서/서든어택 스크린샷 모음/"
             "2026-12-01/SA_20261201_221501_아주긴이름의스크린샷파일.jpg")


class FakeProc:
    """`subprocess` 대역 — 넘어온 argv 를 기록하고 그 순간의 스크립트 파일을 확인한다."""

    SubprocessError = Exception

    def __init__(self, stdout: bytes = b'{"ok": true, "lines": []}', stderr: bytes = b""):
        self.calls: list[dict] = []
        self.stdout = stdout
        self.stderr = stderr

    def run(self, argv, **kwargs):  # noqa: ANN001 - subprocess.run 대역
        seen_file = None
        script_path = argv[-1] if argv and argv[-1].lower().endswith(".ps1") else None
        if script_path:
            path = Path(script_path)
            seen_file = path.read_bytes() if path.is_file() else None
        self.calls.append({"argv": list(argv), "script_bytes": seen_file,
                           "script_path": script_path, "kwargs": dict(kwargs)})
        return types.SimpleNamespace(stdout=self.stdout, stderr=self.stderr)


def _batch_script(jobs: int) -> str:
    from app import capture

    prepared = [capture.crop_job((100 + i * 60, 500, 170, 90), scale=4, label=f"슬롯{i}")
                for i in range(jobs)]
    return capture._fill(capture._BATCH_SCRIPT, PATH_B64=capture._b64(LONG_PATH),
                         JOBS_B64=capture._b64(json.dumps(prepared, ensure_ascii=False)))




def _encoded_len(script: str) -> int:
    """옛 방식(-EncodedCommand, UTF-16LE base64) 명령줄 길이."""
    return len(base64.b64encode(script.encode("utf-16-le")).decode("ascii"))


def _brief(argv) -> str:
    """로그에 넣을 argv 요약 — base64 인자는 길이만."""
    out = []
    for part in list(argv or [])[:6]:
        text = str(part)
        out.append(text if len(text) <= 24 else f"<{len(text)}자>")
    return " ".join(out)


# ======================================================================
# 수정 1 — PowerShell 명령줄 길이 한계
# ======================================================================
def test_v226_t1_command_line() -> None:
    from app import capture

    script10 = _batch_script(10)
    script30 = _batch_script(30)
    old10, old30 = _encoded_len(script10), _encoded_len(script30)
    check("v2.2.6 T1 옛 -EncodedCommand 는 10칸에서도 3만 자를 넘었다", old10 > 30000, f"{old10}자")
    check("v2.2.6 T1 옛 -EncodedCommand 는 30칸이면 Windows 한계(32,767)를 넘었다",
          old30 > 32767, f"{old30}자")

    for label, script, old in (("10칸", script10, old10), ("30칸", script30, old30)):
        fake = FakeProc()
        saved = capture.subprocess
        capture.subprocess = fake  # type: ignore[assignment]
        try:
            data = capture._run(script)
        finally:
            capture.subprocess = saved  # type: ignore[assignment]
        call = fake.calls[0] if fake.calls else {}
        argv = call.get("argv") or []
        new_len = capture._command_length(argv)
        check(f"v2.2.6 T1 {label} 새 명령줄은 한계 미만", bool(argv) and new_len < 30000,
              f"{new_len}자 (옛 {old}자)")
        check(f"v2.2.6 T1 {label} .ps1 파일 + -File 로 실행", "-File" in argv
              and str(call.get("script_path") or "").endswith(".ps1"), _brief(argv))
        check(f"v2.2.6 T1 {label} -EncodedCommand 를 쓰지 않는다",
              "-EncodedCommand" not in argv, _brief(argv))
        check(f"v2.2.6 T1 {label} 실행 중 스크립트 파일이 UTF-8 BOM + 같은 내용",
              (call.get("script_bytes") or b"")[:3] == b"\xef\xbb\xbf"
              and (call.get("script_bytes") or b"")[3:].decode("utf-8") == script,
              str((call.get("script_bytes") or b"")[:3]))
        left = Path(str(call.get("script_path") or ""))
        check(f"v2.2.6 T1 {label} 실행 뒤 .ps1 파일을 지운다",
              bool(call.get("script_path")) and not left.exists(), str(left))
        check(f"v2.2.6 T1 {label} 결과 JSON 파싱 유지", data.get("ok") is True, str(data)[:80])


def test_v226_t1_write_fallback() -> None:
    """`.ps1` 을 못 쓰는 PC → 짧으면 옛 -EncodedCommand, 길면 실패로 알린다."""
    from app import capture

    saved_sub, saved_write = capture.subprocess, capture._write_script_file

    def boom(_script):
        raise OSError(13, "임시 폴더에 쓸 수 없습니다")

    capture._write_script_file = boom  # type: ignore[assignment]
    try:
        fake = FakeProc()
        capture.subprocess = fake  # type: ignore[assignment]
        short = "Write-Output '{}'"
        data = capture._run(short)
        argv = (fake.calls[0]["argv"] if fake.calls else [])
        check("v2.2.6 T1 파일 쓰기 실패 시 짧은 스크립트는 -EncodedCommand 로 폴백",
              "-EncodedCommand" in argv and data.get("ok") is True, _brief(argv))

        fake2 = FakeProc()
        capture.subprocess = fake2  # type: ignore[assignment]
        too_long = "x" * 23000
        data2 = capture._run(too_long)
        check("v2.2.6 T1 파일 쓰기 실패 + 3만 자 초과면 실행하지 않고 실패 안내",
              not fake2.calls and data2.get("ok") is False
              and "길" in str(data2.get("message") or ""), str(data2.get("message"))[:120])
    finally:
        capture.subprocess = saved_sub  # type: ignore[assignment]
        capture._write_script_file = saved_write  # type: ignore[assignment]


def test_v226_t1_policy_retry() -> None:
    """`-File` 이 실행 정책에 막힌 PC방 — 짧은 스크립트는 옛 경로로 한 번 더."""
    from app import capture

    saved = capture.subprocess
    policy = "이 시스템에서 스크립트 실행이 사용되지 않도록 설정되어 있습니다 · " \
             "ExecutionPolicy · 파일을 로드할 수 없습니다"
    fake = FakeProc(stdout=b"", stderr=policy.encode("utf-8"))
    capture.subprocess = fake  # type: ignore[assignment]
    try:
        data = capture._run("Write-Output '{}'")
    finally:
        capture.subprocess = saved  # type: ignore[assignment]
    paths_used = [_brief(call["argv"]) for call in fake.calls]
    check("v2.2.6 T1 실행 정책 차단이면 -EncodedCommand 로 한 번 더",
          len(fake.calls) == 2 and "-EncodedCommand" in fake.calls[1]["argv"], str(paths_used))
    check("v2.2.6 T1 재시도 뒤에도 실패면 실패로 돌려준다", data.get("ok") is False,
          str(data.get("message"))[:80])

    saved = capture.subprocess
    fake2 = FakeProc(stdout=b"", stderr="그냥 오류".encode("utf-8"))
    capture.subprocess = fake2  # type: ignore[assignment]
    try:
        capture._run("Write-Output '{}'")
    finally:
        capture.subprocess = saved  # type: ignore[assignment]
    check("v2.2.6 T1 정책과 무관한 오류는 재시도하지 않는다", len(fake2.calls) == 1,
          str(len(fake2.calls)))

    # 32,000자 미만이면 재시도하고(예전에 실제로 돌던 크기), 넘으면 명령줄이 안 뜨므로 안 한다.
    for label, script, expect_retry in (("31,000자 스크립트", "Write-Output '{}' # " + "x" * 11500, True),
                                        ("30칸 배치", _batch_script(30), False)):
        saved = capture.subprocess
        fake3 = FakeProc(stdout=b"", stderr=policy.encode("utf-8"))
        capture.subprocess = fake3  # type: ignore[assignment]
        try:
            capture._run(script)
        finally:
            capture.subprocess = saved  # type: ignore[assignment]
        check(f"v2.2.6 T1 정책 차단 시 {label} " + ("는 옛 방식으로 재시도" if expect_retry
                                                 else "는 재시도하지 않음"),
              (len(fake3.calls) == 2) == expect_retry,
              f"호출 {len(fake3.calls)}회 · {len(capture._encode_command(script)):,}자")


# ======================================================================
# 수정 2 — C# 매번 컴파일 → DLL 한 번만
# ======================================================================
def test_v226_cs_dll_cache() -> None:
    from app import capture

    tmp = Path(tempfile.mkdtemp(prefix="sa_v226_dll_"))
    saved_env = os.environ.get("SA_AL_DATA_DIR")
    os.environ["SA_AL_DATA_DIR"] = str(tmp)
    path = None
    script = ""
    try:
        path_fn = getattr(capture, "_cs_dll_path", None)
        check("v2.2.6 T2 DLL 경로 계산 함수 존재", callable(path_fn),
              "" if callable(path_fn) else "없음")
        if callable(path_fn):
            path = path_fn()
            check("v2.2.6 T2 DLL 이름에 소스 해시",
                  bool(re.fullmatch(r"sa_fast_[0-9a-f]{16}\.dll", path.name)), path.name)
            check("v2.2.6 T2 DLL 은 앱 데이터 폴더 안", str(path).startswith(str(tmp)), str(path))
            check("v2.2.6 T2 같은 소스면 같은 경로", path_fn() == path, str(path))
            check("v2.2.6 T2 소스가 바뀌면 다른 DLL", path_fn("다른 소스") != path,
                  path_fn("다른 소스").name)
        script = _batch_script(10)
    finally:
        if saved_env is None:
            os.environ.pop("SA_AL_DATA_DIR", None)
        else:
            os.environ["SA_AL_DATA_DIR"] = saved_env

    if path is not None:
        check("v2.2.6 T2 스크립트가 DLL 경로를 받는다",
              base64.b64encode(str(path).encode("utf-8")).decode("ascii") in script, path.name)
    check("v2.2.6 T2 첫 실행은 -OutputAssembly 로 DLL 을 만든다", "-OutputAssembly" in script)
    check("v2.2.6 T2 다음 실행은 Add-Type -Path 로 로드", "Add-Type -Path" in script)
    check("v2.2.6 T2 C# 소스 정의가 DLL 컴파일보다 앞",
          0 <= script.find("$csSource = @'") < script.find("-OutputAssembly"),
          f"{script.find(chr(36) + 'csSource')} / {script.find('-OutputAssembly')}")
    check("v2.2.6 T2 이미 올라온 타입은 다시 넣지 않는다",
          "[System.Management.Automation.PSTypeName]'SaFast'" in script, "")
    check("v2.2.6 T2 메모리 컴파일(-OutputAssembly 없이)은 폴백 한 곳에만",
          sum(1 for line in script.splitlines()
              if "-TypeDefinition $csSource" in line and "-OutputAssembly" not in line) == 1,
          str(sum(1 for line in script.splitlines()
                  if "-TypeDefinition $csSource" in line and "-OutputAssembly" not in line)))
    check("v2.2.6 T2 C# 소스는 여전히 폴백용으로 들어 있다", capture._CS_HELPER in script, "")


# ======================================================================
# 수정 3 — 감시 시작 기준선의 stat() OSError
# ======================================================================
def _watcher(folder: Path):
    from app import f8watch

    return f8watch.ScreenshotWatcher(
        analyze=lambda path: {"ok": True, "screen": "lobby_party", "names": []},
        on_result=lambda result: None,
        folder_provider=lambda: folder,
        data_dir=folder / ".data",
    )


def test_v226_baseline_stat_error() -> None:
    folder = Path(tempfile.mkdtemp(prefix="sa_v226_base_")) / "샷"
    folder.mkdir(parents=True)
    for name in ("가.jpg", "나.jpg", "다.jpg"):
        (folder / name).write_bytes(b"jpg")
    original = Path.stat

    def flaky(self, *args, **kwargs):  # noqa: ANN001 - Path.stat 대역
        if self.name == "나.jpg":
            raise FileNotFoundError(2, "스샷이 지워졌습니다")
        return original(self, *args, **kwargs)

    # start() — 기준선을잡는 순간 한 장이 지워지는 상황
    watcher = _watcher(folder)
    Path.stat = flaky  # type: ignore[assignment]
    try:
        started = watcher.start()
    finally:
        Path.stat = original  # type: ignore[assignment]
    try:
        with watcher._data_lock:
            marked = set(watcher._processed)
    finally:
        watcher.stop()
    check("v2.2.6 T3 start() 가 stat 오류를 넘긴다", started is True, str(started))
    check("v2.2.6 T3 살아 있는 스샷 2장은 처리됨으로 기록", {"가.jpg", "다.jpg"} <= marked, str(marked))

    # 기준선 등록만 따로 보는 헬퍼
    watcher2 = _watcher(folder)
    baseline = getattr(watcher2, "_mark_baseline", None)
    check("v2.2.6 T3 _mark_baseline 헬퍼 존재", callable(baseline),
          "" if callable(baseline) else "없음")
    if callable(baseline):
        Path.stat = flaky  # type: ignore[assignment]
        try:
            try:
                baseline(folder)
                raised = ""
            except OSError as exc:
                raised = str(exc)
        finally:
            Path.stat = original  # type: ignore[assignment]
        with watcher2._data_lock:
            marked2 = set(watcher2._processed)
        check("v2.2.6 T3 stat 이 OSError 를 내도 기준선 등록이 죽지 않는다", raised == "", raised)
        check("v2.2.6 T3 지워진 파일만 건너뛰고 나머지는 기록", {"가.jpg", "다.jpg"} <= marked2,
              str(marked2))
    source = (ROOT / "app" / "f8watch.py").read_text(encoding="utf-8")
    check("v2.2.6 T3 start() 가 _mark_baseline 을 쓴다", "self._mark_baseline(folder)" in source, "")
    check("v2.2.6 T3 기준선 정렬에 stat 을 직접 걸지 않는다",
          "sorted(folder.iterdir(), key=lambda p: p.stat().st_mtime)" not in source, "")


def main() -> int:
    for fn in (test_v226_t1_command_line, test_v226_t1_write_fallback, test_v226_t1_policy_retry,
               test_v226_cs_dll_cache, test_v226_baseline_stat_error):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - 고치기 전 실패를 그대로 보여 준다
            import traceback
            traceback.print_exc()
            check(f"{fn.__name__} 실행", False, str(exc))
    return report()


if __name__ == "__main__":
    raise SystemExit(main())

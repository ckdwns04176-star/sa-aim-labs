"""v2.2.6 — 시스템 복구(백업) 버그 3건 회귀 검사.

수정 전 코드에서 **실패**하는 순서를 그대로 재현해 둔다.

  R1 네트워크 최적화 백업 덮어쓰기 (`app/netopt.py` apply → _save_backup)
     예전에는 적용할 때마다 백업을 새로 써서, 두 번째 '적용'에서 이미 최적화된
     값(1 / 0xFFFFFFFF / 24)이 '원본'으로 백업됐다.  그 뒤 복구하면 최적화 값이
     그대로 남아 되돌리기가 무효가 된다.
     → apply → apply → restore 가 **최초 값**으로 돌아가고, 없던 값은 지워지는지.
     → 적용 사이에 새 랜카드가 생겨도 백업에는 **없던 항목만 추가**되는지.

  R2 NVIDIA 최초 원본 백업 삭제 (`app/nvidia.py` _make_backup / _prune / restore_latest)
     예전에는 최근 3개만 남겨서 네 번째 적용부터 '앱 쓰기 전 원본' 백업이 지워졌다.
     → 적용 5회 뒤에도 original 백업이 남아 있고, '원래대로'가 그 원본으로 복구하는지.

  R3 관리자(UAC) 실행 시 백업 위치 (`app/netopt.py` · `app/nvidia.py` elevate_help)
     다른 관리자 계정으로 승격하면 %APPDATA% 가 그 계정 폴더라 백업이 엉뚱한 곳에
     쌓인다.  승격 프로세스에 `--data-dir` 로 **일반 실행 쪽 데이터 폴더**를 넘기고,
     main.py 가 그 값을 존중하는지 (리눅스 실측 · Windows 는 미확인).

레지스트리는 FakeRegistry, Drs 는 임시 폴더의 실제 파일로만 검증한다 — 이 프로세스는
레지스트리도 NVIDIA 폴더도 건드리지 않는다.
"""
from __future__ import annotations

import copy
import hashlib
import itertools
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from v2_fixtures import check  # noqa: E402


def _tmp(prefix: str) -> Path:
    return Path(tempfile.mkdtemp(prefix=prefix))


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _net_tree() -> dict[str, dict[str, dict[str, tuple[Any, int]]]]:
    """원본 레지스트리 — TcpAckFrequency 2 · 스로틀 10 · 랜카드 절전 0."""
    from app import netopt

    return {"HKLM": {
        netopt.TCP_IFACE_KEY + r"\{IF-1}": {"TcpAckFrequency": (2, 4)},
        netopt.THROTTLE_KEY: {"NetworkThrottlingIndex": (10, 4)},
        netopt.NETCLASS_KEY + r"\0001": {"DriverDesc": ("Realtek", 1), "PnPCapabilities": (0, 4)},
    }}


def _backup_values(path: Path) -> dict[tuple[str, str], dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return {(v.get("key"), v.get("name")): v for v in payload.get("values") or []}


# ======================================================================
# R1 — 네트워크 최적화 백업 덮어쓰기
# ======================================================================
def test_v226_r1_netopt_backup_keeps_original() -> None:
    """R1 — 두 번 적용해도 백업은 '최초 값'이고, 복구하면 최초 값으로 돌아간다."""
    from app import netopt

    tmp = _tmp("sa_v226_r1_")
    backup = tmp / "netopt_backup.json"
    tree = _net_tree()
    saved = netopt.IS_WINDOWS
    netopt.IS_WINDOWS = True
    try:
        reg = netopt.FakeRegistry(copy.deepcopy(tree))
        first = netopt.apply(reg, path=backup)
        check("R1 첫 적용은 변경 있음", bool(first.get("ok")) and bool(first.get("changes")),
              str(len(first.get("changes") or [])))
        check("R1 첫 적용 뒤 백업 파일 있음", backup.exists())
        before = _backup_values(backup)
        check("R1 백업에 최초 TCP 값(2)",
              before[(netopt.TCP_IFACE_KEY + r"\{IF-1}", "TcpAckFrequency")]["value"] == 2,
              str(before.get((netopt.TCP_IFACE_KEY + r"\{IF-1}", "TcpAckFrequency"))))
        check("R1 백업에 최초 스로틀 값(10)",
              before[(netopt.THROTTLE_KEY, "NetworkThrottlingIndex")]["value"] == 10,
              str(before.get((netopt.THROTTLE_KEY, "NetworkThrottlingIndex"))))
        check("R1 백업에 최초 랜카드 값(0)",
              before[(netopt.NETCLASS_KEY + r"\0001", "PnPCapabilities")]["value"] == 0,
              str(before.get((netopt.NETCLASS_KEY + r"\0001", "PnPCapabilities"))))
        check("R1 원래 없던 항목은 exists=False 로",
              before[(netopt.IFEO_KEY, "CpuPriorityClass")]["exists"] is False)

        second = netopt.apply(reg, path=backup)
        check("R1 두 번째 적용도 성공", second.get("ok") is True, str(second)[:120])
        again = _backup_values(backup)
        check("R1 두 번째 적용 뒤에도 백업 = 최초 값 (덮어쓰지 않음)",
              again[(netopt.THROTTLE_KEY, "NetworkThrottlingIndex")]["value"] == 10
              and again[(netopt.TCP_IFACE_KEY + r"\{IF-1}", "TcpAckFrequency")]["value"] == 2
              and again[(netopt.NETCLASS_KEY + r"\0001", "PnPCapabilities")]["value"] == 0,
              str({k: v["value"] for k, v in again.items()}))
        check("R1 백업 항목 수가 늘지 않음(중복 추가 없음)", len(again) == len(before),
              f"{len(before)} → {len(again)}")

        restored = netopt.restore(reg, path=backup)
        check("R1 복구 성공", restored.get("ok") is True, str(restored.get("message")))
        check("R1 복구 후 TCP ACK = 최초 값 2",
              reg.get("HKLM", netopt.TCP_IFACE_KEY + r"\{IF-1}", "TcpAckFrequency")[1] == 2,
              str(reg.get("HKLM", netopt.TCP_IFACE_KEY + r"\{IF-1}", "TcpAckFrequency")))
        check("R1 복구 후 스로틀 = 최초 값 10",
              reg.get("HKLM", netopt.THROTTLE_KEY, "NetworkThrottlingIndex")[1] == 10,
              str(reg.get("HKLM", netopt.THROTTLE_KEY, "NetworkThrottlingIndex")))
        check("R1 복구 후 랜카드 절전 = 최초 값 0",
              reg.get("HKLM", netopt.NETCLASS_KEY + r"\0001", "PnPCapabilities")[1] == 0,
              str(reg.get("HKLM", netopt.NETCLASS_KEY + r"\0001", "PnPCapabilities")))
        check("R1 원래 없던 값은 복구 뒤 삭제",
              reg.get("HKLM", netopt.IFEO_KEY, "CpuPriorityClass")[0] is False)
        check("R1 복구 성공 뒤 백업 파일 삭제", not backup.exists())
    finally:
        netopt.IS_WINDOWS = saved


def test_v226_r1_netopt_backup_adds_only_new_items() -> None:
    """R1 — 적용 사이에 생긴 새 항목만 백업에 추가되고, 기존 원본은 유지된다."""
    from app import netopt

    tmp = _tmp("sa_v226_r1b_")
    backup = tmp / "netopt_backup.json"
    tree = _net_tree()
    saved = netopt.IS_WINDOWS
    netopt.IS_WINDOWS = True
    try:
        reg = netopt.FakeRegistry(copy.deepcopy(tree))
        netopt.apply(reg, path=backup)
        before = _backup_values(backup)

        # 새 가상 랜카드 인터페이스가 생기고, 사용자가 스로틀 값을 직접 되돌렸다.
        reg.tree["HKLM"][netopt.TCP_IFACE_KEY + r"\{IF-9}"] = {}
        reg.set("HKLM", netopt.THROTTLE_KEY, "NetworkThrottlingIndex", 10, 4)
        netopt.apply(reg, path=backup)

        after = _backup_values(backup)
        check("R1b 새 항목이 백업에 추가됨",
              (netopt.TCP_IFACE_KEY + r"\{IF-9}", "TcpAckFrequency") in after,
              str(sorted(k[0][-8:] for k in after)))
        check("R1b 새 항목은 exists=False",
              after[(netopt.TCP_IFACE_KEY + r"\{IF-9}", "TcpAckFrequency")]["exists"] is False)
        check("R1b 기존 원본 값은 그대로(2)",
              after[(netopt.TCP_IFACE_KEY + r"\{IF-1}", "TcpAckFrequency")]["value"] == 2,
              str(after[(netopt.TCP_IFACE_KEY + r"\{IF-1}", "TcpAckFrequency")]["value"]))
        check("R1b 백업이 통째로 다시 쓰이지 않음(최초 항목 유지)",
              set(before) <= set(after) and len(after) > len(before),
              f"{len(before)} → {len(after)}")

        restored = netopt.restore(reg, path=backup)
        check("R1b 복구 성공", restored.get("ok") is True, str(restored.get("message")))
        check("R1b 새 항목이 복구 때 삭제됨",
              reg.get("HKLM", netopt.TCP_IFACE_KEY + r"\{IF-9}", "TcpAckFrequency")[0] is False)
        check("R1b 기존 항목은 최초 값(2)",
              reg.get("HKLM", netopt.TCP_IFACE_KEY + r"\{IF-1}", "TcpAckFrequency")[1] == 2,
              str(reg.get("HKLM", netopt.TCP_IFACE_KEY + r"\{IF-1}", "TcpAckFrequency")))
    finally:
        netopt.IS_WINDOWS = saved


def test_v226_r1_netopt_corrupt_backup_preserved() -> None:
    """R1 — 읽을 수 없는 백업 파일은 지우지 않고 옆에 보관한 뒤 새로 만든다."""
    from app import netopt

    tmp = _tmp("sa_v226_r1c_")
    backup = tmp / "netopt_backup.json"
    backup.write_text("{ 깨진 json", encoding="utf-8")
    tree = _net_tree()
    saved = netopt.IS_WINDOWS
    netopt.IS_WINDOWS = True
    try:
        reg = netopt.FakeRegistry(copy.deepcopy(tree))
        result = netopt.apply(reg, path=backup)
        check("R1c 손상 백업이 있어도 적용", bool(result.get("ok")), str(result)[:120])
        broken = sorted(tmp.glob("netopt_backup.broken-*.json"))
        check("R1c 손상 백업은 옆에 보관", len(broken) == 1, str([p.name for p in tmp.iterdir()]))
        check("R1c 보관된 파일은 원래 바이트 그대로",
              bool(broken) and broken[0].read_text(encoding="utf-8") == "{ 깨진 json")
        check("R1c 새 백업은 정상 JSON",
              _backup_values(backup)
              .get((netopt.THROTTLE_KEY, "NetworkThrottlingIndex"), {}).get("value") == 10,
              str(_backup_values(backup))[:120])
        restored = netopt.restore(reg, path=backup)
        check("R1c 새 백업으로 복구", restored.get("ok") is True, str(restored.get("message")))
    finally:
        netopt.IS_WINDOWS = saved


# ======================================================================
# R2 — NVIDIA 최초 원본 백업이 지워짐
# ======================================================================
def _drs_variant(pack: bytes, setting_id: int, value: int) -> bytes:
    from app import drs

    patched, _ = drs.apply_profile_values(pack, {setting_id: value})
    return bytes(patched)


def test_v226_r2_nvidia_original_survives_prune() -> None:
    """R2 — 적용 5회 뒤에도 original 백업이 남고, '원래대로'가 그 원본으로 복구한다."""
    from app import drs, nvidia

    pack_path = ROOT / "assets" / "profiles" / "rifle" / "nvdrsdb0.bin"
    pack = pack_path.read_bytes()
    pack_values = drs.profile_dwords(pack)
    stair_ids = {sid for sid, _ in drs.STAIRFIX_SET}
    sids = sorted(sid for sid in pack_values if sid not in stair_ids)
    check("R2 팩 서든 프로필 값 5개 이상", len(sids) >= 5, str(len(sids)))
    if not sids:
        return
    target = sids[0]
    base = int(pack_values[target])
    variants = [_drs_variant(pack, target, (base + 1000 + i) & 0xFFFFFFFF) for i in range(5)]

    tmp = _tmp("sa_v226_r2_")
    drs_dir = tmp / "drs"
    backup_root = tmp / "bk"
    drs_dir.mkdir(parents=True, exist_ok=True)
    backup_root.mkdir(parents=True, exist_ok=True)

    mgr = nvidia.DrsManager(drs_dir=drs_dir, backup_root=backup_root,
                            profiles_root=ROOT / "assets" / "profiles",
                            force_platform=True)
    counter = itertools.count(1)
    saved_stamp = nvidia._stamp
    nvidia._stamp = lambda: f"20261201_{next(counter):06d}"   # 같은 초에 겹치지 않게
    applied: list[str] = []
    try:
        for index, blob in enumerate(variants):
            (drs_dir / "nvdrsdb0.bin").write_bytes(blob)
            res = mgr.apply("rifle", force=True)
            applied.append(str(res.get("ok")))
    finally:
        nvidia._stamp = saved_stamp

    check("R2 적용 5회 모두 성공", applied == ["True"] * 5, str(applied))

    backups = mgr.list_backups()
    check("R2 백업이 3개보다 많이 남음(원본 보존)", len(backups) >= 4, str(len(backups)))
    originals = [b for b in backups if b.get("original")]
    check("R2 original 백업이 정확히 1개", len(originals) == 1,
          str([(b["id"], b.get("original")) for b in backups]))
    if not originals:
        return
    folder = backup_root / originals[0]["id"]
    check("R2 original 백업 폴더가 실제로 존재", folder.is_dir(), str(folder))
    copied = folder / "nvdrsdb0.bin"
    check("R2 original 백업 = 첫 적용 전 상태",
          copied.is_file() and _sha(copied.read_bytes()) == _sha(variants[0]),
          "" if copied.is_file() else "파일 없음")

    result = mgr.restore_latest()
    check("R2 복구 성공", result.get("ok") is True, str(result)[:120])
    check("R2 '원래대로'가 최신이 아니라 original 로 복구",
          (drs_dir / "nvdrsdb0.bin").read_bytes() == variants[0],
          "최신 백업으로 복구됨" if (drs_dir / "nvdrsdb0.bin").read_bytes() == variants[-1] else "다른 값")
    check("R2 복구 결과에 original 표시", result.get("original") is True, str(result.get("original")))


def test_v226_r2_nvidia_restore_without_original() -> None:
    """R2 — original 백업이 없으면(옛 버전이 만든 백업) 최신 백업으로 복구한다."""
    from app import drs, nvidia

    pack = (ROOT / "assets" / "profiles" / "rifle" / "nvdrsdb0.bin").read_bytes()
    values = drs.profile_dwords(pack)
    stair_ids = {sid for sid, _ in drs.STAIRFIX_SET}
    sids = sorted(sid for sid in values if sid not in stair_ids)
    if not sids:
        check("R2b 팩 프로필 값 있음", False)
        return
    base = int(values[sids[0]])
    older = _drs_variant(pack, sids[0], (base + 2000) & 0xFFFFFFFF)
    latest = _drs_variant(pack, sids[0], (base + 3000) & 0xFFFFFFFF)

    tmp = _tmp("sa_v226_r2b_")
    drs_dir = tmp / "drs"
    backup_root = tmp / "bk"
    drs_dir.mkdir(parents=True, exist_ok=True)
    for name, blob, created in (("20260101_000000_old", older, "2026-01-01T00:00:00+09:00"),
                                ("20260202_000000_new", latest, "2026-02-02T00:00:00+09:00")):
        folder = backup_root / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "nvdrsdb0.bin").write_bytes(blob)
        (folder / "meta.json").write_text(json.dumps({"id": name, "label": "옛 백업",
                                                      "created": created}), encoding="utf-8")
    (drs_dir / "nvdrsdb0.bin").write_bytes(pack)

    mgr = nvidia.DrsManager(drs_dir=drs_dir, backup_root=backup_root,
                            profiles_root=ROOT / "assets" / "profiles",
                            force_platform=True)
    check("R2b original 없는 백업 목록", [b.get("original") for b in mgr.list_backups()]
          == [None, None], str(mgr.list_backups()))
    result = mgr.restore_latest()
    check("R2b original 이 없으면 최신 백업으로",
          result.get("ok") is True and (drs_dir / "nvdrsdb0.bin").read_bytes() == latest,
          str(result)[:120])
    check("R2b original 표시 없음", not result.get("original"), str(result.get("original")))


# ======================================================================
# R3 — 관리자 실행 시 백업 위치
# ======================================================================
def test_v226_r3_elevated_passes_data_dir() -> None:
    """R3 — UAC 승격 인자에 데이터 폴더가 실려 나가고, main.py 가 그 폴더를 쓴다."""
    from app import audioeq, netopt, nvidia, paths

    data = paths.data_dir()
    extra = f'--data-dir "{data}"'
    check("R3 paths 에 승격 인자 도우미", getattr(paths, "data_dir_arg", None) is not None)
    check("R3 승격 인자 = 현재 데이터 폴더", paths.data_dir_arg() == extra, paths.data_dir_arg())

    for name, module, flag in (("네트워크", netopt, "--netopt-apply"),
                               ("엔비디아", nvidia, '--drs-apply "rifle"'),
                               ("사플", audioeq, "--audioeq-apply")):
        builder = getattr(module, "elevated_command", None)
        check(f"R3 {name} 승격 명령 도우미", builder is not None)
        if builder is None:
            continue
        exe, args = builder(flag, data / "result.json")
        check(f"R3 {name} 승격 인자에 --data-dir", "--data-dir" in args, args)
        check(f"R3 {name} 승격 인자에 현재 데이터 폴더", f'"{data}"' in args, args)
        check(f"R3 {name} 승격 인자에 결과 파일", str(data / "result.json") in args, args)
        check(f"R3 {name} 승격 플래그 유지", flag in args, args)

    # main.py 가 --data-dir 를 받아 그 폴더에 결과를 쓴다 (승격 헬퍼의 실제 동작).
    out = _tmp("sa_v226_r3_")
    proc = subprocess.run([sys.executable, str(ROOT / "main.py"), "--netopt-apply",
                           "--data-dir", str(out)],
                          capture_output=True, text=True, timeout=120, cwd=str(ROOT))
    written = out / "netopt_result.json"
    check("R3 --data-dir 로 띄운 헬퍼 실행", proc.returncode in (0, 1),
          f"rc={proc.returncode} err={proc.stderr[-200:]}")
    check("R3 헬퍼가 넘겨받은 폴더에 결과 파일 기록", written.exists(), str(list(out.iterdir())))
    if written.exists():
        payload = json.loads(written.read_text(encoding="utf-8"))
        check("R3 결과에 승격 실행 표시", payload.get("elevated") is True, str(payload)[:160])


def test_v226_r3_help_text_mentions_folder() -> None:
    """R3 — 승격 안내·문서에 데이터 폴더 인자가 남아 있다(소스 검사)."""
    src = (ROOT / "app" / "netopt.py").read_text(encoding="utf-8")
    nv = (ROOT / "app" / "nvidia.py").read_text(encoding="utf-8")
    main_src = (ROOT / "main.py").read_text(encoding="utf-8")
    check("R3 main.py --data-dir 인자", '"--data-dir"' in main_src)
    check("R3 main.py 가 SA_AL_DATA_DIR 로 반영", "SA_AL_DATA_DIR" in main_src)
    check("R3 netopt 승격이 데이터 폴더를 넘김", "data_dir_arg" in src)
    check("R3 nvidia 승격이 데이터 폴더를 넘김", "data_dir_arg" in nv)


def main() -> int:
    from v2_fixtures import report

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
    return report()


if __name__ == "__main__":
    raise SystemExit(main())

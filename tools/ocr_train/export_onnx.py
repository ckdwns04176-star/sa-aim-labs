"""학습한 Paddle 가중치 → 추론 모델 → ONNX 변환 — v2.2.0 C-1.

    # 1) 학습 결과(latest.pdparams) → Paddle 추론 모델
    # 2) 추론 모델 → ONNX (앱이 그대로 쓰는 형식)
    python tools/ocr_train/export_onnx.py --ppocr .ppocr \\
        --config tools/ocr_train/out/synth/shard6/train_config.yml \\
        --weights tools/ocr_train/out/synth/shard6/latest.pdparams \\
        --out tools/ocr_train/out/korean_sudden.onnx

``paddle2onnx`` 가 없으면 ``pip install paddle2onnx onnx`` 로 받으라고 알려 주고
멈춘다.  변환 뒤에는 ONNX Runtime 으로 한 번 돌려 보아 입력/출력 모양과 문장
하나를 확인한다 (앱과 같은 경로).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Sequence

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _env() -> dict:
    """paddle CPU 가 요구하는 libgomp 를 따로 둔 환경을 위한 보조(리눅스)."""
    env = dict(os.environ)
    if os.name != "nt":
        for base in (Path("/usr/lib/x86_64-linux-gnu"),
                     Path("/workspace/.tmpdl/root/usr/lib/x86_64-linux-gnu")):
            if (base / "libgomp.so.1").is_file():
                env["LD_LIBRARY_PATH"] = str(base) + (
                    ":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
                break
    return env


def export_paddle(*, ppocr: Path, config: Path, weights: Path, save_dir: Path) -> dict:
    """``tools/export_model.py`` 로 추론 모델을 만든다."""
    script = ppocr / "tools" / "export_model.py"
    if not script.is_file():
        raise SystemExit(f"PaddleOCR export_model.py 가 없습니다 · {script}")
    save_dir.mkdir(parents=True, exist_ok=True)
    command = [sys.executable, str(script), "-c", str(config), "-o",
               f"Global.pretrained_model={weights}", f"Global.save_inference_dir={save_dir}"]
    print("추론 모델 변환 ·", " ".join(command))
    code = subprocess.run(command, cwd=str(ppocr), env=_env()).returncode
    found = inference_files(save_dir)
    if code != 0 or not found:
        raise SystemExit(f"추론 모델 변환이 실패했습니다 (코드 {code}) · {save_dir}")
    return {"model": str(found[0]), "params": str(found[1]), "code": code}


def inference_files(save_dir: Path) -> tuple[Path, Path] | None:
    """Paddle 3 은 inference.json(PIR), 2.x 는 inference.pdmodel 을 쓴다."""
    for name in ("inference.pdmodel", "inference.json"):
        model = save_dir / name
        params = save_dir / "inference.pdiparams"
        if model.is_file() and params.is_file():
            return model, params
    return None


def _paddle2onnx() -> str:
    tool = shutil.which("paddle2onnx")
    if tool:
        return tool
    beside = Path(sys.executable).parent / ("paddle2onnx.exe" if os.name == "nt" else "paddle2onnx")
    if beside.is_file():
        return str(beside)
    raise SystemExit("paddle2onnx 가 없습니다 · pip install paddle2onnx onnx")


def to_onnx(*, model_dir: Path, out: Path, opset: int = 11) -> Path:
    """paddle2onnx 로 ONNX 를 만든다."""
    found = inference_files(model_dir)
    if not found:
        raise SystemExit(f"추론 모델 파일이 없습니다 · {model_dir}")
    model, params = found
    command = [_paddle2onnx(), "--model_dir", str(model_dir),
               "--model_filename", model.name, "--params_filename", params.name,
               "--save_file", str(out), "--opset_version", str(int(opset)),
               "--enable_onnx_checker", "True"]
    print("ONNX 변환 ·", " ".join(command))
    proc = subprocess.run(command, capture_output=True, text=True, env=_env())
    if proc.returncode != 0 or not out.is_file():
        tail = (proc.stderr or proc.stdout or "")[-600:]
        raise SystemExit(f"ONNX 변환이 실패했습니다 (코드 {proc.returncode}) · {tail}")
    return out


def verify(onnx_path: Path) -> dict:
    """앱과 같은 경로로 한 번 돌려 본다 — 모양·클래스 수·동작 확인."""
    from app import paddle_ocr

    info = paddle_ocr.model_info(onnx_path)
    sample = None
    try:
        from PIL import Image, ImageDraw, ImageFont

        font = ImageFont.truetype("/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.otf", 26) \
            if Path("/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.otf").is_file() else None
        image = Image.new("RGB", (220, 40), (18, 20, 26))
        ImageDraw.Draw(image).text((4, 4), "휴가중.사냥1", font=font, fill=(245, 246, 250))
        result = paddle_ocr.recognize(image, [(0, 0, 220, 40)], model=onnx_path)
        sample = {"ok": result.get("ok"), "text": (result.get("slots") or [{}])[0].get("text"),
                  "confidence": (result.get("slots") or [{}])[0].get("confidence")}
    except Exception as exc:  # noqa: BLE001 - 확인 실패는 변환 실패가 아니다
        sample = {"ok": False, "message": str(exc)[:200]}
    return {**info, "sample": sample}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Paddle 학습 결과 → ONNX")
    parser.add_argument("--ppocr", required=True, help="PaddleOCR 저장소 경로")
    parser.add_argument("--config", required=True, help="학습에 쓴 train_config.yml")
    parser.add_argument("--weights", required=True, help="latest.pdparams / best_accuracy.pdparams")
    parser.add_argument("--out", required=True, help="저장할 .onnx 경로")
    parser.add_argument("--save-dir", default=None, help="추론 모델 폴더 (기본: onnx 옆 inference/)")
    parser.add_argument("--opset", type=int, default=11)
    parser.add_argument("--skip-export", action="store_true", help="추론 모델이 이미 있을 때")
    args = parser.parse_args(list(argv) if argv is not None else None)

    ppocr = Path(os.path.expanduser(args.ppocr)).resolve()
    config = Path(os.path.expanduser(args.config)).resolve()
    weights = Path(os.path.expanduser(args.weights)).resolve()
    out = Path(os.path.expanduser(args.out)).resolve()
    save_dir = Path(os.path.expanduser(args.save_dir)).resolve() if args.save_dir else out.parent / "inference"
    for path, label in ((config, "설정"), (weights, "가중치")):
        if not path.is_file():
            raise SystemExit(f"{label} 파일이 없습니다 · {path}")
    out.parent.mkdir(parents=True, exist_ok=True)
    if not args.skip_export:
        export_paddle(ppocr=ppocr, config=config, weights=weights, save_dir=save_dir)
    to_onnx(model_dir=save_dir, out=out, opset=args.opset)
    report = verify(out)
    print(json.dumps(report, ensure_ascii=False, indent=1))
    size_mb = out.stat().st_size / 1048576
    print(f"완료 · {out} ({size_mb:.2f}MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

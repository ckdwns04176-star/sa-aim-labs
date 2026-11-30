"""ONNX 인식 모델 int8 동적 양자화 — 실행 파일 크기 줄이기 (v2.2.0 C-1 · C-3).

fp32 ONNX(13MB)를 int8(8.5MB)로 줄여 ``SA_Labs.exe`` 가 49.5MB 안에 들어오게 한다.
``MatMul``/``Gemm`` 가중치만 양자화한다 — Conv 까지 넣으면 3.6MB 로 작아지지만
실기 정확도가 크게 떨어져(4/30) 쓰지 않는다.

    python tools/ocr_train/quantize_onnx.py \\
        --src tools/ocr_train/out/korean_sudden.onnx \\
        --out assets/ocr/korean_rec.onnx

양자화 뒤에는 ``eval_onnx.py`` 로 fp32 와 같은 숫자가 나오는지 확인한다.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Sequence


def quantize(src: str | os.PathLike[str], out: str | os.PathLike[str], *,
             ops: Sequence[str] = ("MatMul", "Gemm")) -> dict:
    """MatMul/Gemm 가중치를 int8 로 (per-channel) 바꾼다."""
    try:
        from onnxruntime.quantization import QuantType, quantize_dynamic
    except ImportError as exc:  # noqa: BLE001
        raise SystemExit(f"onnxruntime.quantization 을 쓸 수 없습니다 · {exc} "
                         "(pip install onnxruntime onnx)")
    source = Path(os.path.expanduser(str(src))).resolve()
    target = Path(os.path.expanduser(str(out))).resolve()
    for path, label in ((source, "원본 ONNX"),):
        if not path.is_file():
            raise SystemExit(f"{label} 파일이 없습니다 · {path}")
    target.parent.mkdir(parents=True, exist_ok=True)
    quantize_dynamic(str(source), str(target), weight_type=QuantType.QInt8,
                     per_channel=True, reduce_range=False,
                     op_types_to_quantize=list(ops),
                     extra_options={"MatMulConstBOnly": True})
    before, after = source.stat().st_size, target.stat().st_size
    return {"src": str(source), "out": str(target), "ops": list(ops),
            "before": before, "after": after,
            "ratio": round(after / before, 4) if before else 0.0}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ONNX int8 동적 양자화 (MatMul/Gemm)")
    parser.add_argument("--src", required=True, help="fp32 .onnx")
    parser.add_argument("--out", required=True, help="저장할 int8 .onnx")
    parser.add_argument("--ops", default="MatMul,Gemm",
                        help="양자화할 연산자 (기본 MatMul,Gemm)")
    args = parser.parse_args(list(argv) if argv is not None else None)
    result = quantize(args.src, args.out, ops=[part.strip() for part in args.ops.split(",") if part.strip()])
    print(f"완료 · {result['out']} · {result['before']:,}B → {result['after']:,}B "
          f"({result['ratio'] * 100:.1f}%)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

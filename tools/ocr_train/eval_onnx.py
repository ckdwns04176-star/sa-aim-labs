"""ONNX 모델 평가 — 완전 일치율 · 글자 정확도 · 틀린 예시 20개 (v2.2.0 C-1).

앱이 실제로 쓰는 경로(``app.paddle_ocr``)로 재기 때문에, 여기서 나온 숫자가
곧 앱의 숫자다.  학습 전 모델과 학습 후 모델을 같은 평가 목록으로 비교한다::

    python tools/ocr_train/eval_onnx.py --data tools/ocr_train/data/synth --split val
    python tools/ocr_train/eval_onnx.py --data tools/ocr_train/data/synth --split val \\
        --model tools/ocr_train/out/korean_sudden.onnx --out report.json

``--split`` 은 ``val`` / ``train`` / ``all``, 또는 직접 만든 목록 파일 경로.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Sequence

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import paddle_ocr  # noqa: E402

SPLITS = {"val": "val_list.txt", "train": "train_list.txt", "all": "label.txt"}


def read_list(path: str | os.PathLike[str]) -> list[tuple[Path, str]]:
    target = Path(path)
    if not target.is_file():
        raise SystemExit(f"목록 파일이 없습니다 · {target}")
    rows: list[tuple[Path, str]] = []
    base = target.parent
    for line in target.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        rows.append((base / parts[0], "\t".join(parts[1:])))
    return rows


def edit_distance(a: str, b: str) -> int:
    """레벤슈타인 거리 (글자 정확도 계산용)."""
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        current = [i]
        for j, cb in enumerate(b, start=1):
            current.append(min(previous[j] + 1, current[j - 1] + 1,
                               previous[j - 1] + (ca != cb)))
        previous = current
    return previous[-1]


def char_accuracy(truth: str, guess: str) -> float:
    if not truth:
        return 1.0 if not guess else 0.0
    return max(0.0, 1.0 - edit_distance(truth, guess) / float(len(truth)))


def evaluate(data: str | os.PathLike[str], *, split: str = "val", model: str | None = None,
             limit: int = 0, examples: int = 20, min_confidence: float = 0.0) -> dict[str, Any]:
    root = Path(os.path.expanduser(str(data)))
    listed = SPLITS.get(str(split), str(split))
    rows = read_list(root / listed if not Path(listed).is_absolute() else listed)
    if limit:
        rows = rows[: int(limit)]
    if not rows:
        return {"ok": False, "message": f"평가할 이미지가 없습니다 · {root / listed}"}
    started = time.monotonic()
    total = len(rows)
    exact = 0
    char_sum = 0.0
    wrong: list[dict[str, Any]] = []
    missing = 0
    for path, truth in rows:
        if not path.is_file():
            missing += 1
            continue
        result = paddle_ocr.recognize(path, [{"id": "line", "rect": (0, 0, 100000, 100000)}],
                                      model=model, min_confidence=min_confidence)
        if not result.get("ok"):
            return {"ok": False, "message": result.get("message") or "인식 실패"}
        guess = (result.get("slots") or [{}])[0].get("text") or ""
        conf = float((result.get("slots") or [{}])[0].get("confidence") or 0.0)
        score = char_accuracy(truth, guess)
        char_sum += score
        if guess == truth:
            exact += 1
        else:
            wrong.append({"image": str(path.relative_to(root)) if root in path.parents else str(path),
                          "truth": truth, "guess": guess, "confidence": round(conf, 3),
                          "char_accuracy": round(score, 3)})
    checked = total - missing
    summary = {
        "ok": True,
        "model": model or str(paddle_ocr.model_path()),
        "data": str(root),
        "split": str(split),
        "total": checked,
        "exact": exact,
        "exact_rate": round(exact / checked, 4) if checked else 0.0,
        "char_accuracy": round(char_sum / checked, 4) if checked else 0.0,
        "wrong": wrong[: max(0, int(examples))],
        "wrong_count": len(wrong),
        "missing": missing,
        "seconds": round(time.monotonic() - started, 2),
        "per_image_ms": round((time.monotonic() - started) * 1000.0 / max(1, checked), 1),
    }
    return summary


def format_report(result: dict[str, Any]) -> str:
    if not result.get("ok"):
        return f"평가 실패 · {result.get('message')}"
    lines = [
        f"모델 · {result['model']}",
        f"평가 · {result['split']} {result['total']}장 · {result['seconds']}초 "
        f"({result['per_image_ms']}ms/장)",
        f"완전 일치 {result['exact']}/{result['total']} "
        f"({result['exact_rate'] * 100:.1f}%) · 글자 정확도 {result['char_accuracy'] * 100:.2f}%",
    ]
    if result.get("missing"):
        lines.append(f"파일 없음 {result['missing']}장 (건너뜀)")
    if result.get("wrong"):
        lines.append(f"틀린 예시 {len(result['wrong'])}개:")
        for index, row in enumerate(result["wrong"], start=1):
            lines.append(f"{index:2d}. {row['truth']!r} → {row['guess']!r} "
                         f"(글자 {row['char_accuracy'] * 100:.0f}% · 신뢰 {row['confidence']})")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ONNX 인식 모델 평가 (완전 일치·글자 정확도)")
    parser.add_argument("--data", required=True, help="데이터 폴더 (train_list.txt 가 있는 곳)")
    parser.add_argument("--split", default="val", help="val / train / all 또는 목록 파일")
    parser.add_argument("--model", default=None, help="ONNX 경로 (기본: 앱 내장 모델)")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--examples", type=int, default=20)
    parser.add_argument("--min-confidence", type=float, default=0.0)
    parser.add_argument("--out", default=None, help="결과 JSON 저장 경로")
    args = parser.parse_args(list(argv) if argv is not None else None)
    result = evaluate(args.data, split=args.split, model=args.model, limit=args.limit,
                      examples=args.examples, min_confidence=args.min_confidence)
    print(format_report(result))
    if args.out:
        Path(args.out).write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({key: result.get(key) for key in
                      ("ok", "exact", "total", "exact_rate", "char_accuracy")},
                     ensure_ascii=False))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())

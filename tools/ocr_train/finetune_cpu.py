"""CPU 저사양(2코어·3GB)용 fine-tune 실행기 — 학습 목록을 여러 조각으로 나눠 이어서 학습.

``tools/ocr_train/train.py`` 는 PaddleOCR 공식 학습기를 그대로 부르지만, 메모리가
3GB 안팎인 CPU 환경에서는 batch 8 만 되어도 OOM 이 난다.  그래서 학습 목록을
N조각으로 나누고 **조각마다 이전 조각의 가중치를 이어받아** 한 바퀴를 돈다.

    # 6조각 중 1~3조각만 (한 번에 5분 안쪽으로 끊어 돌릴 때)
    python tools/ocr_train/finetune_cpu.py --data tools/ocr_train/data/synth \\
        --ppocr .ppocr --pretrained korean_pretrained.pdparams \\
        --out tools/ocr_train/out/synth --shards 6 --start 1 --end 3

    # 전부
    python tools/ocr_train/finetune_cpu.py ... --shards 6

결과는 ``out/shard{i}/latest.pdparams`` 에 남고, 마지막 조각의 가중치를
``export_onnx.py`` 에 넘기면 된다.  (메모리가 넉넉한 PC 라면 train.py 하나로
"--epochs 3 --batch 16" 을 그대로 돌리는 쪽이 낫다.)
"""
from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path
from typing import Sequence

HERE = Path(__file__).resolve().parent
TRAIN = HERE / "train.py"


def shard_lists(data: str | os.PathLike[str], shards: int, *, seed: int = 42,
                source: str = "train_list.txt") -> list[Path]:
    """학습 목록을 N조각으로 나눠 ``shard{i}_list.txt`` 로 쓰고 경로 목록을 준다."""
    root = Path(os.path.expanduser(str(data)))
    rows = [line for line in (root / source).read_text(encoding="utf-8").splitlines() if line.strip()]
    if not rows:
        raise SystemExit(f"학습 목록이 비었습니다 · {root / source}")
    order = list(range(len(rows)))
    random.Random(seed).shuffle(order)
    per = max(1, (len(rows) + shards - 1) // shards)
    paths: list[Path] = []
    for index in range(shards):
        picked = order[index * per:(index + 1) * per]
        target = root / f"shard{index + 1}_list.txt"
        target.write_text("".join(rows[i] + "\n" for i in picked), encoding="utf-8")
        paths.append(target)
    return paths


def run_shards(*, data: str, ppocr: str, pretrained: str, out: str, shards: int,
               start: int = 1, end: int = 0, batch: int = 4, lr: float = 0.0002,
               warmup: int = 0, epochs: int = 1, eval_step: int = 100000,
               dict_path: str | None = None, seed: int = 42) -> dict:
    out_dir = Path(os.path.expanduser(out)).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    lists = shard_lists(data, shards, seed=seed)
    first = max(1, int(start))
    last = min(int(shards), int(end) or int(shards))
    log: list[dict] = []
    for index in range(first, last + 1):
        previous = Path(os.path.expanduser(pretrained)).resolve() if index == 1 else (
            out_dir / f"shard{index - 1}" / "latest.pdparams")
        if not previous.is_file():
            raise SystemExit(f"이어받을 가중치가 없습니다 · {previous} "
                             f"(앞 조각을 먼저 돌리세요 · --start {index - 1})")
        command = [sys.executable, str(TRAIN), "--data", str(data), "--ppocr", str(ppocr),
                   "--pretrained", str(previous), "--out", str(out_dir / f"shard{index}"),
                   "--epochs", str(epochs), "--batch", str(batch), "--lr", f"{lr:.8f}",
                   "--warmup", str(warmup), "--eval-step", str(eval_step),
                   "--train-list", lists[index - 1].name]
        if dict_path:
            command += ["--dict", str(dict_path)]
        started = time.monotonic()
        print(f"\n=== 조각 {index}/{last} · {lists[index - 1].name} · 이어받기 {previous.name} ===")
        code = subprocess.run(command).returncode
        log.append({"shard": index, "code": code,
                    "seconds": round(time.monotonic() - started, 1),
                    "weights": str(out_dir / f"shard{index}" / "latest.pdparams")})
        if code != 0:
            raise SystemExit(f"조각 {index} 학습이 실패했습니다 (코드 {code})")
    report = {"shards": shards, "ran": [first, last], "batch": batch, "lr": lr,
              "log": log, "last": str(out_dir / f"shard{last}" / "latest.pdparams")}
    (out_dir / "finetune_cpu.json").write_text(json.dumps(report, ensure_ascii=False, indent=1),
                                               encoding="utf-8")
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CPU 저사양용 조각 학습 (이어받기)")
    parser.add_argument("--data", required=True)
    parser.add_argument("--ppocr", required=True)
    parser.add_argument("--pretrained", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--shards", type=int, default=6)
    parser.add_argument("--start", type=int, default=1)
    parser.add_argument("--end", type=int, default=0, help="0 이면 마지막 조각까지")
    parser.add_argument("--batch", type=int, default=4)
    parser.add_argument("--lr", type=float, default=0.0002)
    parser.add_argument("--warmup", type=int, default=0)
    parser.add_argument("--epochs", type=int, default=1)
    parser.add_argument("--eval-step", type=int, default=100000)
    parser.add_argument("--dict", default=None)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args(list(argv) if argv is not None else None)
    report = run_shards(data=args.data, ppocr=args.ppocr, pretrained=args.pretrained,
                        out=args.out, shards=args.shards, start=args.start, end=args.end,
                        batch=args.batch, lr=args.lr, warmup=args.warmup,
                        epochs=args.epochs, eval_step=args.eval_step,
                        dict_path=args.dict, seed=args.seed)
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())

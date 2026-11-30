"""PaddleOCR 한국어 인식 모델 fine-tune 실행기 (CPU 전용) — v2.2.0 C-1.

PaddleOCR 공식 학습기(``tools/train.py``)를 그대로 부르고, 설정만 이 앱에 맞게
채운다.  가중치는 Paddle 공식 한국어 학습 가중치
(``korean_PP-OCRv5_mobile_rec_pretrained.pdparams``)에서 이어서 학습한다.

준비::

    pip install paddlepaddle==3.0.0        # CPU
    git clone --depth 1 https://github.com/PaddlePaddle/PaddleOCR.git .ppocr
    curl -L -o korean_pretrained.pdparams \\
      https://paddle-model-ecology.bj.bcebos.com/paddlex/official_pretrained_model/korean_PP-OCRv5_mobile_rec_pretrained.pdparams

실행::

    python tools/ocr_train/train.py --data tools/ocr_train/data/synth \\
        --ppocr .ppocr --pretrained korean_pretrained.pdparams \\
        --out tools/ocr_train/out/synth --epochs 3 --batch 8

학습이 끝나면 ``out/<run>/best_accuracy.{pdparams,pdopt}`` 가 생긴다.
ONNX 변환은 ``tools/ocr_train/export_onnx.py`` 가 한다.

가중치를 내려받지 못하면 **멈추고 주소와 오류를 그대로 보여 준다** — 대신 다른
가중치로 학습하거나 결과를 지어내지 않는다.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Sequence

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = Path(__file__).resolve().parent / "configs" / "korean_finetune.yml"
DEFAULTS: dict[str, str] = {
    "EPOCHS": "3",
    "BATCH": "8",
    "LR": "0.0001",
    "WARMUP": "1",
    "DICT": "",
    "PRETRAINED": "",
    "SAVE_DIR": "",
    "SAVE_EPOCH": "1",
    "EVAL_STEP": "50",
    "DATA_DIR": "",
    "TRAIN_LIST": "",
    "VAL_LIST": "",
}


def fill(template: str, values: dict[str, str]) -> str:
    out = template
    for key, value in {**DEFAULTS, **values}.items():
        out = out.replace(f"@@{key}@@", str(value))
    left = [part for part in out.split("@@")[1::2]]
    if left:
        raise SystemExit(f"설정에 채우지 않은 값이 있습니다 · {sorted(set(left))}")
    return out


def build_config(*, data: Path, out_dir: Path, ppocr: Path, pretrained: Path,
                 epochs: int, batch: int, lr: float, warmup: int, dict_path: Path,
                 eval_step: int = 50, train_list: str = "train_list.txt",
                 val_list: str = "val_list.txt") -> Path:
    """설정 파일을 out_dir 에 쓰고 경로를 돌려준다."""
    out_dir.mkdir(parents=True, exist_ok=True)
    values = {
        "EPOCHS": str(int(epochs)),
        "BATCH": str(int(batch)),
        "LR": f"{float(lr):.8f}",
        "WARMUP": str(int(warmup)),
        "DICT": str(dict_path),
        "PRETRAINED": str(pretrained),
        "SAVE_DIR": str(out_dir),
        "SAVE_EPOCH": "1",
        "EVAL_STEP": str(int(eval_step)),
        "DATA_DIR": str(data),
        "TRAIN_LIST": str(data / train_list),
        "VAL_LIST": str(data / val_list),
    }
    config = fill(TEMPLATE.read_text(encoding="utf-8"), values)
    target = out_dir / "train_config.yml"
    target.write_text(config, encoding="utf-8")
    return target


def check_inputs(data: Path, ppocr: Path, pretrained: Path, dict_path: Path) -> None:
    problems = []
    if not (data / "train_list.txt").is_file():
        problems.append(f"학습 목록이 없습니다 · {data / 'train_list.txt'}")
    if not (data / "val_list.txt").is_file():
        problems.append(f"평가 목록이 없습니다 · {data / 'val_list.txt'}")
    if not (ppocr / "tools" / "train.py").is_file():
        problems.append(f"PaddleOCR 저장소가 아닙니다 · {ppocr} (tools/train.py 없음)")
    if not pretrained.is_file():
        problems.append(f"학습 가중치가 없습니다 · {pretrained}")
    if not dict_path.is_file():
        problems.append(f"글자 사전이 없습니다 · {dict_path}")
    if problems:
        raise SystemExit("준비가 덜 됐습니다:\n - " + "\n - ".join(problems))


def find_windows_lib() -> str | None:
    """리눅스에서 libgomp 를 따로 둔 경우를 위한 LD_LIBRARY_PATH 보조."""
    for base in (Path("/usr/lib/x86_64-linux-gnu"), Path("/workspace/.tmpdl/root/usr/lib/x86_64-linux-gnu")):
        if (base / "libgomp.so.1").is_file():
            return str(base)
    return None


def run(*, data: str, ppocr: str, pretrained: str, out: str, epochs: int = 3,
        batch: int = 8, lr: float = 0.0001, warmup: int = 1, eval_step: int = 50,
        dict_path: str | None = None, dry_run: bool = False,
        train_list: str = "train_list.txt", val_list: str = "val_list.txt") -> dict:
    data_dir = Path(os.path.expanduser(data)).resolve()
    repo = Path(os.path.expanduser(ppocr)).resolve()
    weights = Path(os.path.expanduser(pretrained)).resolve()
    out_dir = Path(os.path.expanduser(out)).resolve()
    table = Path(dict_path).resolve() if dict_path else repo / "ppocr" / "utils" / "dict" / "ppocrv5_korean_dict.txt"
    check_inputs(data_dir, repo, weights, table)
    if not (data_dir / train_list).is_file():
        raise SystemExit(f"학습 목록이 없습니다 · {data_dir / train_list}")
    config = build_config(data=data_dir, out_dir=out_dir, ppocr=repo, pretrained=weights,
                          epochs=epochs, batch=batch, lr=lr, warmup=warmup,
                          dict_path=table, eval_step=eval_step,
                          train_list=train_list, val_list=val_list)
    command = [sys.executable, str(repo / "tools" / "train.py"), "-c", str(config),
               "-o", f"Global.use_gpu=False", f"Global.distributed=False"]
    report = {"config": str(config), "command": command, "out": str(out_dir)}
    if dry_run:
        report["dry_run"] = True
        print(" ".join(command))
        print(f"설정 · {config}")
        return report
    env = dict(os.environ)
    extra = find_windows_lib()
    if extra and os.name != "nt":
        env["LD_LIBRARY_PATH"] = extra + (":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
    env.setdefault("FLAGS_allocator_strategy", "auto_growth")
    started = time.monotonic()
    print("학습 시작 ·", " ".join(command))
    proc = subprocess.run(command, cwd=str(repo), env=env)
    report.update({"code": proc.returncode, "seconds": round(time.monotonic() - started, 1),
                   "best": str(out_dir / "best_accuracy.pdparams")})
    if proc.returncode != 0:
        raise SystemExit(f"학습이 실패했습니다 (종료 코드 {proc.returncode}) · 설정 {config}")
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PaddleOCR 한국어 rec fine-tune (CPU)")
    parser.add_argument("--data", required=True, help="train_list.txt / val_list.txt 가 있는 폴더")
    parser.add_argument("--ppocr", required=True, help="PaddleOCR 저장소 경로 (tools/train.py)")
    parser.add_argument("--pretrained", required=True, help="korean_PP-OCRv5_mobile_rec_pretrained.pdparams")
    parser.add_argument("--out", required=True, help="결과 폴더")
    parser.add_argument("--epochs", type=int, default=3)
    parser.add_argument("--batch", type=int, default=8)
    parser.add_argument("--lr", type=float, default=0.0001)
    parser.add_argument("--warmup", type=int, default=1)
    parser.add_argument("--eval-step", type=int, default=50)
    parser.add_argument("--dict", default=None, help="글자 사전 (기본: PaddleOCR 한국어 사전)")
    parser.add_argument("--train-list", default="train_list.txt", help="data 폴더 기준 학습 목록 파일")
    parser.add_argument("--val-list", default="val_list.txt", help="data 폴더 기준 평가 목록 파일")
    parser.add_argument("--dry-run", action="store_true", help="설정만 만들고 실행하지 않는다")
    args = parser.parse_args(list(argv) if argv is not None else None)
    report = run(data=args.data, ppocr=args.ppocr, pretrained=args.pretrained, out=args.out,
                 epochs=args.epochs, batch=args.batch, lr=args.lr, warmup=args.warmup,
                 eval_step=args.eval_step, dict_path=args.dict, dry_run=args.dry_run,
                 train_list=args.train_list, val_list=args.val_list)
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())

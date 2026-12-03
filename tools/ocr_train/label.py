"""실제 스크린샷 라벨링 도구 — v2.2.0 C-1.

두 단계로 쓴다.

1) **라벨링 HTML 만들기** (비개발자도 더블클릭으로 연다)::

       python tools/ocr_train/label.py make --shots "내 문서\\SuddenAttack\\ScreenShot" \\
           --layout match10 --out tools/ocr_train/data/label_match10.html

   스크린샷마다 칸(10인 10칸 / 대기실 이름 5칸 + 클랜 5칸)을 잘라 **현재 모델 예측**을
   입력칸에 채워 넣은 HTML 한 장을 만든다.  틀린 칸만 고치고 `labels.json 저장` 을
   누르면 브라우저가 `labels.json` 을 내려받는다 (서버 없음 · 파일 하나).

2) **학습/평가 데이터로 바꾸기**::

       python tools/ocr_train/label.py split --labels labels.json \\
           --shots "내 문서\\SuddenAttack\\ScreenShot" --out tools/ocr_train/data/real

   스크린샷 단위로 8:2 를 나눠(같은 판이 학습·평가에 동시에 들어가지 않게)
   `images/` + `label.txt` + `train_list.txt` + `val_list.txt` 를 만든다.

실제 닉네임이 담긴 결과물은 **레포에 커밋하지 않는다** — `.gitignore` 가
`tools/ocr_train/data/` 와 `*.labels.json` 을 막는다.
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import html
import io
import json
import os
import random
import sys
from pathlib import Path
from typing import Any, Sequence

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import ocr_rects  # noqa: E402

IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".bmp")
LAYOUTS = {"match10": ocr_rects.SCREEN_MATCH10, "lobby": ocr_rects.SCREEN_LOBBY}
THUMB_SCALE = 2.0        # 칸 이미지를 2배로 키워 HTML 에 넣는다 (작은 글씨 확인용)
THUMB_QUALITY = 85


# ---------------------------------------------------------------- 준비
def shot_files(folder: str | os.PathLike[str], *, limit: int = 0) -> list[Path]:
    root = Path(os.path.expanduser(str(folder)))
    if not root.is_dir():
        raise SystemExit(f"스크린샷 폴더가 없습니다 · {root}")
    files = sorted((p for p in root.iterdir() if p.suffix.lower() in IMAGE_EXTS),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    if limit:
        files = files[: int(limit)]
    return files


def crop_items(path: Path, layout: str, *, model: str | None = None,
               predict: bool = True) -> dict[str, Any]:
    """스크린샷 한 장 → 칸별 크롭(base64) + 예측."""
    from PIL import Image

    screen = LAYOUTS.get(str(layout or "").lower())
    if screen is None:
        raise SystemExit("--layout 은 match10 또는 lobby 입니다")
    with Image.open(path) as handle:
        image = handle.convert("RGB")
    size = image.size
    if screen == ocr_rects.SCREEN_MATCH10:
        # v2.2.9 후속 — 새 스샷은 팝업 위치가 달라졌다.  찾으면 그 칸으로 자르고,
        # 못 찾으면(합성·다른 화면) 예전처럼 고정 좌표로 돌아간다.
        from app import ocr_popup

        _image, boxes, _info = ocr_popup.match10_inputs(image, size)
    else:
        boxes = ocr_rects.slot_boxes(screen, size)
    predictions: dict[str, dict[str, Any]] = {}
    if predict:
        from app import paddle_ocr

        result = paddle_ocr.recognize(image, boxes, model=model) if paddle_ocr.available(model) else {}
        predictions = {str(slot.get("id")): slot for slot in (result.get("slots") or [])}
    items: list[dict[str, Any]] = []
    for box in boxes:
        x, y, w, h = box["rect"]
        crop = image.crop((x, y, x + w, y + h))
        crop = crop.resize((max(8, int(w * THUMB_SCALE)), max(8, int(h * THUMB_SCALE))),
                           Image.LANCZOS)
        buffer = io.BytesIO()
        crop.save(buffer, "JPEG", quality=THUMB_QUALITY)
        found = predictions.get(str(box["id"])) or {}
        items.append({
            "shot": path.name,
            "slot": box["id"],
            "kind": box.get("kind") or "name",
            "team": box.get("team") or "",
            "index": int(box.get("slot") or 0),
            "rect": [int(v) for v in box["rect"]],
            "pred": str(found.get("text") or ""),
            "conf": float(found.get("confidence") or 0.0),
            "text": str(found.get("text") or ""),
            "image": base64.b64encode(buffer.getvalue()).decode("ascii"),
        })
    return {"shot": path.name, "size": [int(size[0]), int(size[1])], "items": items}


# ---------------------------------------------------------------- HTML
PAGE_HEAD = """<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<title>SA LABS · 닉네임 라벨링</title>
<style>
  :root{--bg:#0b0d12;--card:#151922;--line:#262d3a;--txt:#e8ecf4;--mut:#8b98ad;
        --ac:#ffcf3a;--ok:#4ade80;--bad:#ef4444}
  *{box-sizing:border-box}
  body{margin:0;background:var(--bg);color:var(--txt);
       font-family:"Malgun Gothic","Apple SD Gothic Neo",sans-serif;font-size:14px}
  header{position:sticky;top:0;z-index:5;background:#0b0d12ee;border-bottom:1px solid var(--line);
         padding:12px 18px;display:flex;gap:14px;align-items:center;flex-wrap:wrap;
         backdrop-filter:blur(6px)}
  h1{font-size:15px;margin:0;letter-spacing:.02em}
  .hint{color:var(--mut);font-size:12px;line-height:1.5}
  .count{margin-left:auto;font-weight:700;color:var(--ac)}
  .btn{background:var(--ac);color:#201800;border:0;border-radius:8px;padding:9px 14px;
       font-weight:800;cursor:pointer}
  .btn.ghost{background:#1d2330;color:var(--txt);border:1px solid var(--line)}
  main{padding:16px 18px 80px;max-width:1100px;margin:0 auto}
  .shot{margin:18px 0 8px;color:var(--mut);font-size:12px;border-top:1px solid var(--line);
        padding-top:12px;display:flex;gap:10px;align-items:center}
  .shot b{color:var(--txt);font-size:13px}
  .row{display:grid;grid-template-columns:26px 110px 190px 1fr;gap:10px;align-items:center;
       background:var(--card);border:1px solid var(--line);border-radius:10px;
       padding:8px 10px;margin-bottom:6px}
  .slot{color:var(--mut);font-size:11px}
  .slot.clan{color:#9ab}
  img{display:block;max-width:190px;image-rendering:pixelated;background:#000;border-radius:4px}
  input{width:100%;background:#0d1118;color:var(--txt);border:1px solid var(--line);
        border-radius:7px;padding:7px 9px;font-size:14px;font-family:inherit}
  input.changed{border-color:var(--bad);box-shadow:0 0 0 2px #ef444433}
  input:focus{outline:none;border-color:var(--ac)}
  .conf{font-size:10px;color:var(--mut);margin-top:2px}
  footer{position:fixed;bottom:0;left:0;right:0;background:#0b0d12f2;border-top:1px solid var(--line);
         padding:10px 18px;display:flex;gap:12px;align-items:center}
</style>
</head>
<body>
<header>
  <h1>SA LABS · 닉네임 라벨링 (__LAYOUT__)</h1>
  <span class="hint">예측이 맞으면 그대로, <b>틀린 칸만</b> 고치세요. 빈 칸은 학습에서 빠집니다.</span>
  <span class="count" id="count">0 장</span>
</header>
<main id="list"></main>
<footer>
  <button class="btn" id="save">labels.json 저장</button>
  <span class="hint" id="status">아직 저장하지 않았습니다</span>
</footer>
<script>
const DATA = __DATA__;
const ITEMS = DATA.shots.flatMap(s => s.items);
const changed = new Set();
const list = document.getElementById('list');
DATA.shots.forEach((shot) => {
  const head = document.createElement('div');
  head.className = 'shot';
  head.innerHTML = '<b>' + shot.shot + '</b><span>' + shot.size[0] + 'x' + shot.size[1] + '</span>';
  list.appendChild(head);
  shot.items.forEach((it) => {
    const row = document.createElement('div');
    row.className = 'row';
    const label = it.kind === 'clan' ? '클랜' : (it.team ? it.team.toUpperCase() : '이름');
    row.innerHTML = '<div class="slot ' + it.kind + '">' + (it.index + 1) + '</div>'
      + '<div class="slot ' + it.kind + '">' + label + '</div>'
      + '<img alt="" src="data:image/jpeg;base64,' + it.image + '">'
      + '<div><input value="' + (it.text || '').replace(/"/g, '&quot;') + '" '
      + 'data-shot="' + it.shot + '" data-slot="' + it.slot + '">'
      + '<div class="conf">예측 ' + (it.pred || '—') + (it.conf ? ' · ' + Math.round(it.conf * 100) + '%' : '')
      + '</div></div>';
    list.appendChild(row);
  });
});
const inputs = [...document.querySelectorAll('input')];
function refresh() {
  let partial = 0;
  inputs.forEach((el) => {
    const key = el.dataset.shot + '|' + el.dataset.slot;
    const orig = (ITEMS.find(i => i.shot === el.dataset.shot && i.slot === el.dataset.slot) || {}).pred || '';
    const diff = el.value.trim() !== orig;
    el.classList.toggle('changed', diff);
    if (diff) changed.add(key); else changed.delete(key);
    if (el.value.trim()) partial += 1;
  });
  document.getElementById('count').textContent = partial + ' / ' + inputs.length + '칸';
}
inputs.forEach((el) => el.addEventListener('input', refresh));
inputs.forEach((el, idx) => el.addEventListener('keydown', (ev) => {
  if (ev.key === 'Enter') { ev.preventDefault(); (inputs[idx + 1] || el).focus(); }
}));
refresh();
document.getElementById('save').addEventListener('click', () => {
  const out = JSON.parse(JSON.stringify(DATA));
  const byKey = {};
  inputs.forEach((el) => { byKey[el.dataset.shot + '|' + el.dataset.slot] = el.value.trim(); });
  out.shots.forEach((shot) => shot.items.forEach((it) => {
    const key = it.shot + '|' + it.slot;
    it.text = byKey[key] !== undefined ? byKey[key] : it.text;
    delete it.image;
  }));
  out.saved_at = new Date().toISOString();
  const blob = new Blob([JSON.stringify(out, null, 1)], {type: 'application/json'});
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = DATA.file_name || 'labels.json';
  a.click();
  document.getElementById('status').textContent = '내려받았습니다 · ' + a.download;
});
</script>
</body>
</html>
"""


def build_html(shots: str | os.PathLike[str], layout: str, out: str | os.PathLike[str], *,
               model: str | None = None, limit: int = 0, predict: bool = True) -> dict[str, Any]:
    """스크린샷 폴더 → 라벨링 HTML 한 장."""
    screen = LAYOUTS.get(str(layout or "").lower())
    if screen is None:
        raise SystemExit("--layout 은 match10 또는 lobby 입니다")
    files = shot_files(shots, limit=limit)
    if not files:
        raise SystemExit(f"스크린샷이 없습니다 · {shots}")
    shots_data = [crop_items(path, layout, model=model, predict=predict) for path in files]
    payload = {
        "version": 1,
        "layout": str(layout).lower(),
        "shots_dir": str(Path(os.path.expanduser(str(shots))).resolve()),
        "created": dt.datetime.now().isoformat(timespec="seconds"),
        "file_name": f"labels_{str(layout).lower()}.json",
        "shots": shots_data,
    }
    data = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    label_text = "10인 화면" if screen == ocr_rects.SCREEN_MATCH10 else "파티 대기실"
    # str.format/`%` 는 CSS 의 `%` 와 부딪히므로 자리표시자만 바꿔 끼운다
    page = PAGE_HEAD.replace("__DATA__", data).replace("__LAYOUT__", label_text)
    target = Path(out)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(page, encoding="utf-8")
    return {"out": str(target), "shots": len(shots_data),
            "items": sum(len(shot["items"]) for shot in shots_data),
            "bytes": target.stat().st_size}


# ---------------------------------------------------------------- split
def load_labels(path: str | os.PathLike[str]) -> dict[str, Any]:
    target = Path(os.path.expanduser(str(path)))
    if not target.is_file():
        raise SystemExit(f"labels.json 이 없습니다 · {target}")
    data = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not data.get("shots"):
        raise SystemExit("labels.json 형식이 아닙니다 (shots 가 없습니다)")
    return data


def split(labels: str | os.PathLike[str], out: str | os.PathLike[str], *,
          shots: str | None = None, val_ratio: float = 0.2, seed: int = 20261130,
          min_conf: float = 0.0) -> dict[str, Any]:
    """labels.json → images/ + label.txt + train_list.txt + val_list.txt (스크린샷 단위 8:2)."""
    from PIL import Image

    data = load_labels(labels)
    root_dir = Path(os.path.expanduser(str(shots or data.get("shots_dir") or ".")))
    out_dir = Path(os.path.expanduser(str(out)))
    images_dir = out_dir / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    rows: list[tuple[str, str, str]] = []      # (shot, rel path, text)
    made = 0
    for shot in data.get("shots") or []:
        name = str(shot.get("shot") or "")
        source = root_dir / name
        size = shot.get("size") or []
        items = [item for item in (shot.get("items") or [])
                 if str(item.get("text") or "").strip() and str(item.get("kind") or "name") == "name"]
        if not items:
            continue
        try:
            with Image.open(source) as handle:
                image = handle.convert("RGB")
        except OSError:
            print(f"건너뜀 · 스크린샷을 열 수 없습니다 · {source}")
            continue
        if size and list(image.size) != [int(size[0]), int(size[1])]:
            print(f"주의 · 해상도가 다릅니다 {name} · {image.size} vs {tuple(size)}")
        for item in items:
            x, y, w, h = (int(v) for v in (item.get("rect") or (0, 0, 0, 0))[:4])
            if float(item.get("conf") or 0.0) < float(min_conf):
                continue
            crop = image.crop((max(0, x), max(0, y), min(image.width, x + w), min(image.height, y + h)))
            made += 1
            rel = f"images/{Path(name).stem}_{item.get('slot')}_{made:05d}.jpg"
            crop.save(out_dir / rel, "JPEG", quality=95)
            rows.append((name, rel, str(item["text"]).strip()))
    shots_seen = sorted({row[0] for row in rows})
    rng = random.Random(seed)
    shuffled = shots_seen[:]
    rng.shuffle(shuffled)
    cut = max(1, int(round(len(shuffled) * (1.0 - float(val_ratio))))) if shuffled else 0
    train_shots, val_shots = set(shuffled[:cut]), set(shuffled[cut:])
    train = [(rel, text) for shot, rel, text in rows if shot in train_shots]
    val = [(rel, text) for shot, rel, text in rows if shot in val_shots]
    write_list(out_dir / "label.txt", [(rel, text) for _shot, rel, text in rows])
    write_list(out_dir / "train_list.txt", train)
    write_list(out_dir / "val_list.txt", val)
    meta = {"labels": str(labels), "shots": len(shots_seen), "images": made,
            "train": len(train), "val": len(val), "train_shots": len(train_shots),
            "val_shots": len(val_shots), "layout": data.get("layout") or ""}
    (out_dir / "split_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2),
                                             encoding="utf-8")
    return meta


def write_list(path: Path, rows: Sequence[tuple[str, str]]) -> None:
    path.write_text("".join(f"{rel}\t{text}\n" for rel, text in rows), encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="실제 스크린샷 라벨링 (HTML) · 학습 데이터 변환")
    sub = parser.add_subparsers(dest="cmd", required=True)

    make = sub.add_parser("make", help="라벨링 HTML 만들기")
    make.add_argument("--shots", required=True, help="스크린샷 폴더")
    make.add_argument("--layout", required=True, choices=sorted(LAYOUTS), help="match10 / lobby")
    make.add_argument("--out", required=True, help="만들 HTML 경로")
    make.add_argument("--model", default=None, help="예측에 쓸 ONNX (기본: 앱 내장 모델)")
    make.add_argument("--limit", type=int, default=0, help="최근 N장만 (0 = 전부)")
    make.add_argument("--no-predict", action="store_true", help="예측 없이 빈 칸으로 시작")

    part = sub.add_parser("split", help="labels.json → 학습/평가 데이터")
    part.add_argument("--labels", required=True)
    part.add_argument("--out", required=True)
    part.add_argument("--shots", default=None, help="스크린샷 폴더 (labels.json 의 경로를 덮어쓴다)")
    part.add_argument("--val-ratio", type=float, default=0.2)
    part.add_argument("--min-conf", type=float, default=0.0)
    part.add_argument("--seed", type=int, default=20261130)

    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.cmd == "make":
        result = build_html(args.shots, args.layout, args.out, model=args.model,
                            limit=args.limit, predict=not args.no_predict)
        print(json.dumps(result, ensure_ascii=False, indent=1))
        print(f"완료 · {result['shots']}장 {result['items']}칸 → {result['out']}")
        print("브라우저에서 열어 틀린 칸만 고친 뒤 [labels.json 저장] 을 누르세요.")
        return 0
    result = split(args.labels, args.out, shots=args.shots, val_ratio=args.val_ratio,
                   min_conf=args.min_conf, seed=args.seed)
    print(json.dumps(result, ensure_ascii=False, indent=1))
    if not result["images"]:
        print("학습할 칸이 없습니다 · 라벨링 HTML 에서 이름을 채웠는지 확인하세요")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""합성 닉네임 학습 데이터 생성기 (PaddleOCR rec 학습 형식) — v2.2.0 C-1.

실제 스크린샷을 모으기 전에, 서든어택 닉네임처럼 생긴 글자를 **글씨체로 그려서**
학습/평가용 이미지를 만든다.  게임 화면과 같은 조건을 흉내 낸다.

* 길이 1~12 · 한글 음절 · 영문 · 숫자 · 특수문자(`♡♥★☆'^!~@#$%&+=,.-_`) 섞기
* 글자 높이 10~16px · 흰색/하늘색 글자 · 어두운 카드 배경 · 약한 그림자
* 약한 흐림 · JPEG 압축(품질 60~95) · 확대·축소
* 출력: ``images/*.jpg`` + ``label.txt`` (``경로\\t텍스트``) + 8:2 ``train_list.txt`` / ``val_list.txt``

쓰는 법::

    python tools/ocr_train/synth.py --out tools/ocr_train/data/synth --count 1000
    python tools/ocr_train/synth.py --out ... --font /path/NanumGothicBold.ttf

``--font`` 를 주지 않으면 나눔고딕 Bold → Noto Sans CJK KR → 시스템 한글 글씨체
순서로 찾는다.  글씨체를 못 찾으면 멈추고 알려 준다(빈 이미지로 대신하지 않는다).
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path
from typing import Sequence

# 닉네임에 실제로 쓰이는 특수문자 (party_lobby.NICK_SPECIALS 와 같은 집합)
SPECIALS = "♡♥★☆'^!~@#$%&+=,.-_"
LATIN = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
DIGITS = "0123456789"
HANGUL = (
    "가나다라마바사아자차카타파하"
    "고구기노누니도두디로루리모무미보부비소수시오우이조주지초추치코쿠키토투티포푸피호후히"
    "강검격결경고공과광구군권귀규극근글금급기김"
    "냥넬녀노뇨뉘늑니닉단달담당대덕도독동두드득들등디"
    "람랑래랭러레렉로록론룡루류률륭리린림립"
    "만매맹먼메명모목무문물미민박반발방배백버번벌범법베변별병보복본봉부북분불비빈빛"
    "사산살삼상새생서석선설섬성세센셜소속손솔송수숙순술숭스승시식신실심"
    "아악안알암애액야약양어억언얼엄업에여역연열염엽영예오옥온올옹와완왕외요욕용우운울움웅워원월위유육윤율융은을음응의이익인일임입"
    "자작잔잠장재쟁저적전절점접정제조족존종좌죄주죽준줄중즉증지직진질집징"
    "차착찬찰참창채책처천철첨첩청체초촉촌총최추축춘출충취측층치칙친칠침칭"
    "카칸칼캠커컬케코콘콜쿠쿤퀘크큰킬타탁탄탈탐탑탕태택터턴테토톤통투툰트특팀"
    "파판팔패팽퍼퍼펙펜평포폭표푸품풍프플피필"
    "하학한할함합항해핵행향허헌험혁현혈협형혜호혹혼홍화확환황회획효후훈훼휘휴흑흔흘흥희힘"
    "긔뷔쉬쥐츄튜퓌희쁘찌또꼬"
)

SKY = (150, 205, 255)
WHITE = (245, 246, 250)
INK = (10, 12, 16)
CARD_TOP = (26, 30, 38)
CARD_BOTTOM = (12, 14, 18)


# ---------------------------------------------------------------- 글씨체
FONT_CANDIDATES = (
    "NanumGothicBold.ttf", "NanumGothic.ttf", "NanumBarunGothicBold.ttf",
    "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
    "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.otf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "C:/Windows/Fonts/NanumGothicBold.ttf",
    "C:/Windows/Fonts/malgunbd.ttf",
    "/System/Library/Fonts/AppleSDGothicNeo.ttc",
)


def find_font(explicit: str | None = None) -> str:
    """--font → 나눔고딕 Bold → Noto → 시스템 순서로 한글 글씨체를 찾는다."""
    from PIL import ImageFont

    tries: list[str] = []
    if explicit:
        tries.append(str(explicit))
    tries.extend(FONT_CANDIDATES)
    for name in tries:
        path = Path(name)
        if path.is_file():
            try:
                ImageFont.truetype(str(path), 16)
                return str(path)
            except OSError:
                continue
    # 마지막 — matplotlib 등이 들고 있는 글씨체를 훑는다 (없으면 실패)
    for root in ("/usr/share/fonts", str(Path.home() / ".fonts")):
        base = Path(root)
        if not base.is_dir():
            continue
        for path in base.rglob("*"):
            if path.suffix.lower() in (".ttf", ".otf", ".ttc") and path.is_file():
                low = path.name.lower()
                if any(key in low for key in ("nanum", "noto", "gothic", "malgun", "cjk")):
                    try:
                        ImageFont.truetype(str(path), 16)
                        return str(path)
                    except OSError:
                        continue
    raise SystemExit("한글 글씨체를 찾지 못했습니다 · --font 로 .ttf/.otf 경로를 주세요")


# ---------------------------------------------------------------- 닉네임
def random_nickname(rng: random.Random, *, min_len: int = 1, max_len: int = 12) -> str:
    """서든어택 닉네임처럼 생긴 문자열 — 한글·영문·숫자·특수문자를 섞는다."""
    length = rng.randint(min_len, max_len)
    pools: list[tuple[str, float]] = [(HANGUL, 0.62), (LATIN, 0.17), (DIGITS, 0.14),
                                      (SPECIALS, 0.07)]
    chars: list[str] = []
    for _ in range(length):
        roll = rng.random()
        acc = 0.0
        for pool, weight in pools:
            acc += weight
            if roll <= acc:
                chars.append(rng.choice(pool))
                break
        else:
            chars.append(rng.choice(HANGUL))
    text = "".join(chars)
    # 특수문자만 있는 닉네임은 실제로 거의 없다 — 한 글자 이상은 글자로 시작
    if all(ch in SPECIALS for ch in text):
        text = rng.choice(HANGUL) + text
    return text


def nickname_ok(text: str) -> bool:
    """학습 라벨로 쓸 수 있는가 (빈 문자열·제어문자 제외)."""
    if not text or len(text) > 12:
        return False
    return all(ch.isprintable() and ch not in "\t\n\r" for ch in text)


# ---------------------------------------------------------------- 그리기
def _card(rng: random.Random, width: int, height: int) -> "object":
    """어두운 카드 배경 (위→아래 그라데이션 + 약한 잡음)."""
    from PIL import Image, ImageDraw

    top = tuple(min(255, max(0, c + rng.randint(-8, 8))) for c in CARD_TOP)
    bottom = tuple(min(255, max(0, c + rng.randint(-8, 8))) for c in CARD_BOTTOM)
    card = Image.new("RGB", (width, height), top)
    draw = ImageDraw.Draw(card)
    for y in range(height):
        mix = y / float(max(1, height - 1))
        color = tuple(int(top[i] * (1 - mix) + bottom[i] * mix) for i in range(3))
        draw.line([(0, y), (width, y)], fill=color)
    return card


def render_sample(rng: random.Random, text: str, font_path: str, *,
                  target_height: int | None = None) -> tuple["object", int]:
    """닉네임 한 줄을 게임 카드처럼 그린다 → (이미지, 실제 글자 높이 px)."""
    from PIL import Image, ImageDraw, ImageFilter, ImageFont

    scale = 4  # 크게 그린 뒤 줄여서 작은 글씨의 계단 현상을 흉내 낸다
    zoom = rng.uniform(0.9, 1.15)          # 마지막 확대·축소
    wanted = int(target_height or rng.randint(10, 16))
    font_size = rng.randint(26, 34) * 1
    font = ImageFont.truetype(font_path, font_size)
    probe = Image.new("RGB", (8, 8))
    box = ImageDraw.Draw(probe).textbbox((0, 0), text, font=font)
    glyph_h = max(1, box[3] - box[1])
    # 최종 크기가 10~16px 이 되도록 확대·축소 전 크기를 역산한다
    target = max(6.0, wanted / zoom)
    factor = target / float(glyph_h)

    large = Image.new("RGBA", (max(8, box[2] - box[0] + 12), max(8, glyph_h + 12)),
                      (0, 0, 0, 0))
    color = SKY if rng.random() < 0.35 else WHITE
    if rng.random() < 0.18:
        color = tuple(min(255, c + rng.randint(-20, 12)) for c in color)
    draw = ImageDraw.Draw(large)
    # 그림자(1~2px) — 게임 UI 글씨의 검은 테두리 느낌
    shadow = rng.choice([(1, 1), (2, 1), (1, 2)])
    draw.text((6 - box[0] + shadow[0], 6 - box[1] + shadow[1]), text, font=font, fill=INK + (220,))
    draw.text((6 - box[0], 6 - box[1]), text, font=font, fill=color + (255,))
    small_w = max(4, int(round(large.width * factor)))
    small_h = max(4, int(round(large.height * factor)))
    small = large.resize((small_w, small_h), Image.LANCZOS)

    pad_x = rng.randint(3, 10)
    pad_y = rng.randint(2, 6)
    card_h = max(18, small_h + pad_y * 2)
    card_w = max(24, small_w + pad_x * 2)
    card = _card(rng, card_w, card_h)
    card.paste(small.convert("RGB"), (pad_x, max(0, (card_h - small_h) // 2)),
               small.split()[-1])

    # 약한 흐림 · 밝기/대비 흔들기 · 확대·축소
    if rng.random() < 0.55:
        card = card.filter(ImageFilter.GaussianBlur(radius=rng.uniform(0.2, 0.7)))
    if rng.random() < 0.5:
        from PIL import ImageEnhance

        card = ImageEnhance.Brightness(card).enhance(rng.uniform(0.85, 1.12))
    if abs(zoom - 1.0) > 0.02:
        card = card.resize((max(16, int(card.width * zoom)), max(14, int(card.height * zoom))),
                           Image.BILINEAR)
    return card, int(round(target * zoom))


def glyph_height(image: "object", text: str, font_path: str) -> int:
    """이미지에서 실제로 그려진 글자 높이를 재는 대신, 렌더 단계 값을 쓴다.

    (테스트·보고용 — ``render_sample`` 이 돌려주는 두 번째 값과 같은 규칙)
    """
    from PIL import ImageFont

    font = ImageFont.truetype(font_path, 30)
    from PIL import Image, ImageDraw

    box = ImageDraw.Draw(Image.new("RGB", (8, 8))).textbbox((0, 0), text, font=font)
    return max(1, box[3] - box[1])


# ---------------------------------------------------------------- 저장
def build(out: str | Path, *, count: int = 1000, font: str | None = None,
          seed: int = 20261130, val_ratio: float = 0.2,
          min_len: int = 1, max_len: int = 12) -> dict:
    """합성 데이터를 만들어 ``label.txt`` · ``train_list.txt`` · ``val_list.txt`` 를 쓴다."""
    rng = random.Random(seed)
    font_path = font or find_font()
    root = Path(out)
    images = root / "images"
    images.mkdir(parents=True, exist_ok=True)
    rows: list[tuple[str, str]] = []
    heights: list[int] = []
    for index in range(int(count)):
        text = random_nickname(rng, min_len=min_len, max_len=max_len)
        if not nickname_ok(text):
            continue
        image, height = render_sample(rng, text, font_path)
        name = f"{index:06d}.jpg"
        quality = rng.randint(60, 95)
        image.save(images / name, "JPEG", quality=quality)
        # PaddleOCR 는 라벨 파일 기준 상대경로를 쓴다
        rows.append((f"images/{name}", text))
        heights.append(height)
    clean = [(path, text) for path, text in rows if text.strip()]
    split = max(1, int(round(len(clean) * (1.0 - float(val_ratio))))) if clean else 0
    train, val = clean[:split], clean[split:]
    _write_list(root / "label.txt", clean)
    _write_list(root / "train_list.txt", train)
    _write_list(root / "val_list.txt", val)
    meta = {"count": len(clean), "train": len(train), "val": len(val), "font": font_path,
            "seed": seed, "height_min": min(heights) if heights else 0,
            "height_max": max(heights) if heights else 0,
            "specials": SPECIALS}
    (root / "synth_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
    return meta


def _write_list(path: Path, rows: Sequence[tuple[str, str]]) -> None:
    path.write_text("".join(f"{rel}\t{text}\n" for rel, text in rows), encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="합성 닉네임 학습 데이터 생성 (PaddleOCR rec)")
    parser.add_argument("--out", required=True, help="출력 폴더")
    parser.add_argument("--count", type=int, default=1000, help="이미지 장수 (기본 1000)")
    parser.add_argument("--font", default=None, help="한글 글씨체 경로 (.ttf/.otf)")
    parser.add_argument("--seed", type=int, default=20261130)
    parser.add_argument("--val-ratio", type=float, default=0.2, help="평가 비율 (기본 0.2)")
    parser.add_argument("--min-len", type=int, default=1)
    parser.add_argument("--max-len", type=int, default=12)
    args = parser.parse_args(list(argv) if argv is not None else None)
    meta = build(args.out, count=args.count, font=args.font, seed=args.seed,
                 val_ratio=args.val_ratio, min_len=args.min_len, max_len=args.max_len)
    print(json.dumps(meta, ensure_ascii=False))
    print(f"완료 · {meta['count']}장 (학습 {meta['train']} · 평가 {meta['val']}) → {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

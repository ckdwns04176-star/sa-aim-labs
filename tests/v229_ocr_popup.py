"""v2.2.9 후속 — 10인 매치 팝업 자동 탐지 (`app.ocr_popup`) 회귀 검사.

2026-12-03 서든어택 업데이트로 1280x720 의 10인 팝업이 오른쪽·아래로 옮겨져
고정 좌표가 빗나갔다.  이제 스샷에서 Red/Blue 닉네임 띠를 찾아 10칸을 만들고,
못 찾으면 `ocr_rects.slot_boxes` 고정 좌표로 돌아간다.

검사는 실제 게임 스샷 대신 **합성 팝업**을 쓴다(개인 닉네임을 저장소에 넣지 않는다).
Windows·PowerShell 없이 돌고, PaddleOCR 모델이 없으면 그 검사만 건너뛴다.
"""
from __future__ import annotations

import random
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from v2_fixtures import check, report  # noqa: E402

NAMES = ["가나다라", "테스트1", "별빛", "바람", "노을",
         "겨울", "Alpha", "고요", "새벽", "하늘"]

FONT_CANDIDATES = (
    "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.otf",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "C:/Windows/Fonts/malgun.ttf",
)


def _font_path() -> str:
    for path in FONT_CANDIDATES:
        if Path(path).is_file():
            return path
    return ""


def _font(size: int) -> ImageFont.ImageFont:
    path = _font_path()
    if path:
        try:
            return ImageFont.truetype(path, max(8, size))
        except Exception:  # noqa: BLE001 - 글씨체가 깨졌으면 기본 글씨
            pass
    return ImageFont.load_default()


def make_popup(size: tuple[int, int] = (1280, 720), *, left: int = 250, top: int = 66,
               width: int = 784, height: int = 582, names: list[str] | None = None,
               masked: tuple[str, int] | None = None) -> Image.Image:
    """10인 팝업을 그린 합성 스샷 — 실제 배치(카드 5개 · 이름 띠 · 엠블럼)를 단순화."""
    width_px, height_px = size
    rng = random.Random(7)
    image = Image.new("RGB", (width_px, height_px), (58, 60, 62))
    draw = ImageDraw.Draw(image)
    for y in range(0, height_px, 7):  # 흐릿한 배경
        shade = 52 + int(18 * rng.random())
        draw.line([(0, y), (width_px, y)], fill=(shade, shade + 2, shade + 3))
    draw.rectangle([left, top, left + width, top + height], fill=(15, 15, 15),
                   outline=(80, 55, 80))
    draw.rectangle([left, top + 8, left + int(width * 0.42), top + 40], fill=(150, 20, 28))
    draw.text((left + 12, top + 14), "Red Team", font=_font(int(height_px * 0.028)),
              fill=(250, 240, 238))
    blue_top = top + int(height * 0.58)
    draw.rectangle([left + width - int(width * 0.42), blue_top, left + width, blue_top + 30],
                   fill=(15, 40, 90))
    draw.text((left + width - int(width * 0.42) + 10, blue_top + 5), "Blue Team",
              font=_font(int(height_px * 0.027)), fill=(220, 235, 250))

    cell = width / 5.0
    colors = [(60, 190, 80), (40, 80, 220), (200, 40, 190), (230, 180, 40), (60, 200, 200)]
    chosen = names or NAMES
    for team, name_y, emblem_top in (("red", top + int(height * 0.375), top + int(height * 0.10)),
                                     ("blue", top + int(height * 0.93), top + int(height * 0.60))):
        for slot in range(5):
            center_x = left + cell * (slot + 0.5)
            x0 = int(center_x - cell / 2 + 6)
            x1 = int(center_x + cell / 2 - 6)
            draw.rectangle([x0, emblem_top, x1, name_y + int(height_px * 0.03)],
                           outline=(120, 120, 130))
            radius = int(cell * 0.30)
            middle_y = emblem_top + int(cell * 0.85) // 2
            draw.ellipse([center_x - radius, middle_y - radius, center_x + radius, middle_y + radius],
                         fill=colors[(slot + (0 if team == "red" else 2)) % len(colors)],
                         outline=(240, 210, 90), width=max(1, height_px // 240))
            draw.ellipse([center_x - radius // 2, middle_y - radius // 2,
                          center_x + radius // 2, middle_y + radius // 2], fill=(30, 60, 40))
            label = "-------" if masked == (team, slot) else chosen[slot + (0 if team == "red" else 5)]
            font = _font(int(height_px * 0.016))
            text_width = draw.textlength(label, font=font)
            draw.text((center_x - text_width / 2, name_y), label, font=font, fill=(246, 247, 250))
    return image


def _centers(boxes: list[dict]) -> dict[str, list[float]]:
    out: dict[str, list[float]] = {"red": [], "blue": []}
    for box in boxes:
        rect = box["rect"]
        out[box["team"]].append(rect[0] + rect[2] / 2.0)
    return out


def _spread(values: list[float]) -> float:
    return max(values) - min(values) if values else 0.0


# ---------------------------------------------------------------- A 팝업 이동
def test_popup_detects_moved_popup() -> None:
    from app import ocr_popup

    for left, top, width in ((250, 66, 784), (150, 0, 980), (200, 20, 900)):
        image = make_popup(left=left, top=top, width=width)
        result = ocr_popup.detect_match10_boxes(image)
        cells = _centers(result.get("boxes") or [])
        expected = [left + width / 5.0 * (slot + 0.5) for slot in range(5)]
        check(f"팝업 탐지: left={left} top={top} 찾음", bool(result.get("ok")), result.get("reason"))
        check(f"팝업 탐지: left={left} 10칸", len(result.get("boxes") or []) == 10,
              str(len(result.get("boxes") or [])))
        check(f"팝업 탐지: left={left} 칸 중심이 그린 자리와 일치",
              all(abs(got - want) <= 8 for got, want in zip(cells["red"], expected))
              and all(abs(got - want) <= 8 for got, want in zip(cells["blue"], expected)),
              f"{[round(v) for v in cells['red']]} vs {[round(v) for v in expected]}")
        check(f"팝업 탐지: left={left} 칸 id red0~blue4",
              [box["id"] for box in result["boxes"]]
              == [f"{team}{slot}" for team in ("red", "blue") for slot in range(5)],
              str([box["id"] for box in result["boxes"]])[:80])
        red_band, blue_band = result["bands"]
        check(f"팝업 탐지: left={left} Red 띠가 Blue 띠 위",
              red_band[1] < blue_band[0], f"{red_band} {blue_band}")


# ---------------------------------------------------------------- B 해상도
def test_popup_resolutions() -> None:
    from app import ocr_popup

    base = ocr_popup.detect_match10_boxes(make_popup())
    base_pitch = base["pitches"][0]
    check("해상도: 1280x720 피치 ≈ 155", 140 <= base_pitch <= 165, str(base_pitch))
    for size, factor, box in (((1920, 1080), 1.5, (360, 100, 1176, 870)),
                              ((1024, 768), 0.8, (160, 80, 700, 600)),
                              ((1600, 900), 1.25, (300, 80, 980, 730))):
        left, top, width, height = box
        image = make_popup(size, left=left, top=top, width=width, height=height)
        result = ocr_popup.detect_match10_boxes(image)
        pitch = result.get("pitches")[0] if result.get("ok") else 0
        check(f"해상도 {size[0]}x{size[1]}: 팝업 찾음", bool(result.get("ok")), result.get("reason"))
        check(f"해상도 {size[0]}x{size[1]}: 피치 ×{factor}",
              abs(pitch - base_pitch * factor) <= base_pitch * 0.12,
              f"{pitch} vs {base_pitch:.1f}×{factor}")
        inside = all(0 <= rect[0] and 0 <= rect[1]
                     and rect[0] + rect[2] <= size[0] and rect[1] + rect[3] <= size[1]
                     for rect in (item["rect"] for item in result.get("boxes") or []))
        check(f"해상도 {size[0]}x{size[1]}: 10칸이 모두 화면 안", inside)

    big = make_popup((3840, 2160), left=750, top=200, width=2350, height=1740)
    result = ocr_popup.detect_match10_boxes(big)
    check("해상도 3840x2160(4K): 줄여서 찾는다", bool(result.get("ok")) and result["scale"] > 1.5,
          f"{result.get('scale')} / {result.get('reason')}")
    if result.get("ok"):
        rect = result["boxes"][0]["rect"]
        check("해상도 4K: 칸 좌표를 원본 크기로 되돌린다",
              700 <= rect[0] <= 900 and 600 <= rect[1] <= 1100 and rect[2] >= 300,
              str(rect))


# ---------------------------------------------------------------- C 가린 닉네임
def test_popup_masked_slot() -> None:
    from app import ocr_popup

    image = make_popup(masked=("red", 4))
    result = ocr_popup.detect_match10_boxes(image)
    check("가린 칸: 팝업을 찾는다", bool(result.get("ok")), result.get("reason"))
    check("가린 칸: 그래도 10칸", len(result.get("boxes") or []) == 10,
          str(len(result.get("boxes") or [])))
    if result.get("ok"):
        centers = _centers(result["boxes"])["red"]
        expected = [250 + 784 / 5.0 * (slot + 0.5) for slot in range(5)]
        check("가린 칸: 빈 칸 자리를 격자로 복원", abs(centers[4] - expected[4]) <= 10,
              f"{centers[4]:.1f} vs {expected[4]:.1f}")


# ---------------------------------------------------------------- D 폴백
def test_popup_fallback() -> None:
    from app import ocr_popup, ocr_rects

    rng = np.random.default_rng(3)
    noise = Image.fromarray(rng.integers(0, 255, (720, 1280, 3), dtype=np.uint8))
    app_like = Image.new("RGB", (1280, 720), (18, 22, 30))
    draw = ImageDraw.Draw(app_like)
    for row in range(2):
        for slot in range(5):
            x, y = 40 + slot * 240, 60 + row * 300
            draw.rectangle([x, y, x + 220, y + 260], outline=(60, 70, 90))
            draw.text((x + 12, y + 12), f"선수{slot + 1}", font=_font(16), fill=(240, 240, 240))
            draw.text((x + 12, y + 40), "마스터 3,000 RP", font=_font(14), fill=(220, 200, 120))
    for label, image in (("검은 화면", Image.new("RGB", (1280, 720), (0, 0, 0))),
                         ("회색 화면", Image.new("RGB", (1280, 720), (60, 60, 60))),
                         ("잡음", noise), ("앱 화면", app_like),
                         ("작은 화면", Image.new("RGB", (320, 200), (10, 10, 10)))):
        result = ocr_popup.detect_match10_boxes(image)
        check(f"폴백 {label}: 팝업 아님", result.get("ok") is False and bool(result.get("reason")),
              f"{result.get('ok')} / {result.get('reason')}")
        _picture, boxes, info = ocr_popup.match10_inputs(image, (1280, 720))
        fixed = ocr_rects.slot_boxes(ocr_rects.SCREEN_MATCH10, (1280, 720))
        check(f"폴백 {label}: 고정 좌표 10칸", [box["id"] for box in boxes]
              == [box["id"] for box in fixed], str([box["id"] for box in boxes])[:60])
        check(f"폴백 {label}: 고정 좌표와 같은 사각형",
              [box["rect"] for box in boxes] == [box["rect"] for box in fixed],
              str(boxes[0]["rect"]) + " / " + str(fixed[0]["rect"]))
        check(f"폴백 {label}: 탐지 실패 정보를 남긴다", info.get("ok") is False, str(info)[:80])

    # 이미지가 아예 안 열려도 예외 없이 폴백
    broken = ocr_popup.detect_match10_boxes(ROOT / "tests" / "없는스샷.png")
    check("폴백: 없는 파일도 예외 없이 ok=False", broken.get("ok") is False
          and bool(broken.get("reason")), str(broken)[:100])


# ---------------------------------------------------------------- E 고정 좌표 최신화
def test_popup_fixed_reference() -> None:
    from app import ocr_rects as R

    ref = R.MATCH10_REF[R.LAYOUT_16_9]
    check("고정 좌표: 16:9 기준 화면 1280x720", ref["size"] == (1280, 720), str(ref["size"]))
    check("고정 좌표: Red y 275~298", ref["red"]["y"] == (275, 298), str(ref["red"]["y"]))
    check("고정 좌표: Red 칸 중심 329~929 · 간격 150",
          ref["red"]["x"] == (329, 479, 629, 779, 929)
          and {b - a for a, b in zip(ref["red"]["x"], ref["red"]["x"][1:])} == {150},
          str(ref["red"]["x"]))
    check("고정 좌표: Blue y 608~632", ref["blue"]["y"] == (608, 632), str(ref["blue"]["y"]))
    check("고정 좌표: Blue 칸 중심 335~935 · 간격 150",
          ref["blue"]["x"] == (335, 485, 635, 785, 935),
          str(ref["blue"]["x"]))
    check("고정 좌표: 칸 너비 136",
          ref["red"]["width"] == 136 and ref["blue"]["width"] == 136,
          f"{ref['red']['width']}/{ref['blue']['width']}")
    boxes = R.slot_boxes(R.SCREEN_MATCH10, (1280, 720), inset=False)
    check("고정 좌표: 상단 0번 왼쪽 261 · 하단 0번 왼쪽 267",
          boxes[0]["rect"][:2] == (261, 275) and boxes[5]["rect"][:2] == (267, 608),
          f"{boxes[0]['rect']} / {boxes[5]['rect']}")
    check("고정 좌표: 상단과 하단이 겹치지 않는다",
          all(row["rect"][1] + row["rect"][3] < low["rect"][1]
              for row, low in zip(boxes[:5], boxes[5:])),
          "")


# ---------------------------------------------------------------- F 속도
def test_popup_speed() -> None:
    from app import ocr_popup

    image = make_popup((1920, 1080), left=360, top=100, width=1176, height=870)
    started = time.perf_counter()
    result = ocr_popup.detect_match10_boxes(image)
    elapsed = time.perf_counter() - started
    check("속도: 1920x1080 탐지 1초 이내", elapsed < 1.0, f"{elapsed * 1000:.0f}ms")
    check("속도: 1920x1080 도 찾는다", bool(result.get("ok")), result.get("reason"))


# ---------------------------------------------------------------- G 합성 OCR
def test_popup_ocr_synthetic() -> None:
    from app import ocr_popup, paddle_ocr

    if not _font_path():
        check("합성 OCR: 글씨체 없음 — 건너뜀", True, "")
        return
    if not paddle_ocr.available():
        check("합성 OCR: 모델 없음 — 건너뜀", True, "")
        return
    image = make_popup()
    result = ocr_popup.detect_match10_boxes(image)
    check("합성 OCR: 팝업 찾음", bool(result.get("ok")), result.get("reason"))
    if not result.get("ok"):
        return
    read = paddle_ocr.recognize(image, result["boxes"])
    texts = [slot.get("text") or "" for slot in read.get("slots") or []]
    check("합성 OCR: 10칸을 읽는다", len(texts) == 10, str(len(texts)))
    check("합성 OCR: 그린 이름을 그대로", texts[:5] == NAMES[:5] and texts[5:] == NAMES[5:],
          str(texts))
    check("합성 OCR: 상자 순서 = red0~blue4",
          [slot["id"] for slot in read["slots"]]
          == [f"{team}{slot}" for team in ("red", "blue") for slot in range(5)],
          str([slot["id"] for slot in read["slots"]])[:80])


# ---------------------------------------------------------------- H 연결
def test_popup_wiring() -> None:
    from app import f8watch, ocr_popup, ocr_rects, paddle_ocr

    shot = ROOT / "tests" / "shots" / "v229_popup_wiring.png"
    make_popup(left=150, top=0, width=980).save(shot, "PNG")
    saved = paddle_ocr.recognize
    captured: dict[str, list] = {}

    def fake_recognize(image, boxes, **kwargs):
        captured["boxes"] = list(boxes)
        return {"ok": True, "engine": paddle_ocr.ENGINE_PADDLE, "elapsed": 0.01, "message": "",
                "slots": [{"id": str(box["id"]), "rect": list(box["rect"]),
                           "text": f"이름{index}", "confidence": 0.9}
                          for index, box in enumerate(boxes)]}

    try:
        paddle_ocr.recognize = fake_recognize  # type: ignore[assignment]
        top, bottom = f8watch.paddle_match10_rows(str(shot), (1280, 720), known=[])
        check("연결: 10인 행 5+5", len(top) == 5 and len(bottom) == 5,
              f"{len(top)}/{len(bottom)}")
        fixed = ocr_rects.slot_boxes(ocr_rects.SCREEN_MATCH10, (1280, 720))
        check("연결: 고정 좌표가 아니라 탐지한 칸을 넘긴다",
              captured["boxes"][0]["rect"] != fixed[0]["rect"]
              and captured["boxes"][0]["rect"][0] < fixed[0]["rect"][0],
              f"{captured['boxes'][0]['rect']} vs {fixed[0]['rect']}")

        # 21:9 처럼 비율이 어긋나도 팝업을 찾으면 Paddle 로 읽는다 (예전엔 무조건 Windows)
        wide = make_popup((3440, 1440), left=600, top=150, width=2100, height=1150)
        wide_path = ROOT / "tests" / "shots" / "v229_popup_wide.png"
        wide.save(wide_path, "PNG")
        _top, _bottom, used, note = f8watch._read_match10(str(wide_path), (3440, 1440),
                                                          known=[], engine="auto")
        check("연결: 21:9 도 팝업을 찾으면 Paddle", used == paddle_ocr.ENGINE_PADDLE and not note,
              f"{used} / {note}")

        blank = ROOT / "tests" / "shots" / "v229_popup_blank.png"
        Image.new("RGB", (3440, 1440), (0, 0, 0)).save(blank, "PNG")
        saved_windows = f8watch._match10_rows
        f8watch._match10_rows = lambda *a, **k: ([], [], "")  # type: ignore[assignment]
        try:
            _top, _bottom, used2, note2 = f8watch._read_match10(str(blank), (3440, 1440),
                                                                known=[], engine="auto")
        finally:
            f8watch._match10_rows = saved_windows  # type: ignore[assignment]
        check("연결: 21:9 + 팝업 못 찾음 → Windows OCR", used2 == paddle_ocr.ENGINE_WINDOWS,
              f"{used2} / {note2}")
        check("연결: 알맞은 안내 문구", "화면 비율" in note2, note2)

        # 팝업 정보가 그대로 남는다
        info = ocr_popup.detect_match10_boxes(shot)
        check("연결: 탐지 정보에 띠·피치·엠블럼", bool(info.get("bands")) and bool(info.get("pitches"))
              and bool(info.get("emblem")), str(info.get("bands")))
    finally:
        paddle_ocr.recognize = saved  # type: ignore[assignment]
        shot.unlink(missing_ok=True)
        (ROOT / "tests" / "shots" / "v229_popup_wide.png").unlink(missing_ok=True)
        (ROOT / "tests" / "shots" / "v229_popup_blank.png").unlink(missing_ok=True)


def main() -> int:
    for function in (test_popup_detects_moved_popup, test_popup_resolutions,
                     test_popup_masked_slot, test_popup_fallback, test_popup_fixed_reference,
                     test_popup_speed, test_popup_ocr_synthetic, test_popup_wiring):
        try:
            function()
        except Exception as exc:  # noqa: BLE001 - 한 검사가 죽어도 나머지를 본다
            import traceback
            traceback.print_exc()
            check(f"{function.__name__} 실행", False, str(exc))
    return report()


if __name__ == "__main__":
    raise SystemExit(main())

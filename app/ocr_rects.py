"""닉네임 칸 영역 좌표 (det 없이 고정 배치로 계산) — v2.2.0 C-1.

PaddleOCR 인식(rec)만 쓰기 때문에 "글자가 어디 있는지"는 화면 배치로 정한다.
이 모듈은 **순수 함수**만 둔다 — 이미지도, OCR 도, 파일도 건드리지 않으므로
해상도별 좌표를 테스트로 바로 검증할 수 있다.

기준 좌표(실측):
* 10인 화면 1024x768 (4:3)
  - Red  y 300~325 · x 198/352/508/664/820 · 칸 너비 140
  - Blue y 643~668 · x 205/360/515/672/828 · 칸 너비 140
* 10인 화면 1280x720 (16:9) — 2026-12-03 업데이트 실측
  - Red  y 275~298 · x 329/479/629/779/929 · 칸 너비 136
  - Blue y 608~632 · x 335/485/635/785/935 · 칸 너비 136
  - 2026-11-30 까지의 팝업(Red x 275~997 · Blue y 653~682)은 업데이트로
    오른쪽으로 옮겨지고(x 275 → 329) 카드 줄 간격이 좁아졌다.  그때 좌표는 상단이 글자 위로, 하단이 팝업 밖
    무기 HUD 를 잘랐다.  그래서 **먼저** ``app.ocr_popup.detect_match10_boxes``
    가 스샷에서 팝업을 찾고, 이 좌표는 못 찾았을 때의 폴백이다.
* 파티 대기실 1920x1080
  - 이름 y 506~544 · 클랜 y 544~578 · x 229/594/959/1324/1689 · 칸 너비 310
  - 클랜 줄은 칸 왼쪽 128px(`left_trim`)을 잘라 낸다 — 그 자리에 있는 클랜 마크
    (초록 별 엠블럼, 실측 91~124px)가 글자로 읽혀 "마교"가 "법업마교"처럼
    되던 문제(v2.2.0 C-1 후속).  마크가 없는 클랜("만월")도 글자는 같은 132px
    자리에서 시작하므로 128px 을 비우면 두 경우 모두 글자가 잘리지 않는다.

**x 값은 칸의 왼쪽 끝이 아니라 칸 중심이다.**  칸 영역은 ``x - w/2 ~ x + w/2``
(``y`` 는 위쪽 끝, 높이는 ``y1 - y0``).  이전 구현은 x 를 왼쪽 끝으로 읽어
칸이 반 칸 오른쪽으로 밀렸고, 그 탓에 닉네임 오른쪽이 잘리고 왼쪽에 앞 칸
잔재가 섞였다(v2.2.0 C-1 후속 수정).

다른 해상도는 같은 비율 화면의 기준 좌표를 가로·세로로 늘려 쓴다.
4:3 은 1024x768, 16:9 는 1280x720 을 기준으로 삼는다(실측이 있는 해상도).
"""
from __future__ import annotations

from typing import Iterable, Sequence

SCREEN_MATCH10 = "match10"
SCREEN_LOBBY = "lobby"

LAYOUT_16_9 = "16:9"
LAYOUT_4_3 = "4:3"

# 10인 화면 기준 좌표 — (가로, 세로) 기준 해상도 + 팀별 y 범위·x 칸 중심·칸 너비
MATCH10_REF: dict[str, dict] = {
    LAYOUT_4_3: {
        "size": (1024, 768),
        "red": {"y": (300, 325), "x": (198, 352, 508, 664, 820), "width": 140},
        "blue": {"y": (643, 668), "x": (205, 360, 515, 672, 828), "width": 140},
    },
    LAYOUT_16_9: {
        "size": (1280, 720),
        "red": {"y": (275, 298), "x": (329, 479, 629, 779, 929), "width": 136},
        "blue": {"y": (608, 632), "x": (335, 485, 635, 785, 935), "width": 136},
    },
}

# 파티 대기실 기준 좌표 — 1920x1080 실측
LOBBY_REF = {
    "size": (1920, 1080),
    "names": {"y": (506, 544), "x": (229, 594, 959, 1324, 1689), "width": 310},
    "clans": {"y": (544, 578), "x": (229, 594, 959, 1324, 1689), "width": 310,
              "left_trim": 128},
}

# 클랜 줄 왼쪽에서 잘라 낼 폭(기준 1920px) — 클랜 마크(엠블럼) 자리
CLAN_LEFT_TRIM = LOBBY_REF["clans"]["left_trim"]

# 칸 테두리·카드 모서리가 글자와 함께 잘리지 않도록 안쪽으로 밀어 넣는 비율
INSET_X = 0.03
INSET_Y = 0.06
INSET_MIN_PX = 1

Rect = tuple[int, int, int, int]


def _size(size: Sequence[int] | None) -> tuple[int, int]:
    try:
        width, height = int(size[0]), int(size[1])  # type: ignore[index]
    except (TypeError, ValueError, IndexError):
        return 1920, 1080
    if width <= 0 or height <= 0:
        return 1920, 1080
    return width, height


def detect_layout(size: Sequence[int] | None) -> str:
    """화면 비율로 4:3 / 16:9 를 고른다 (가까운 쪽 — 16:10 은 16:9 로 본다)."""
    width, height = _size(size)
    ratio = width / float(height)
    return LAYOUT_4_3 if abs(ratio - 4 / 3) <= abs(ratio - 16 / 9) else LAYOUT_16_9


# 고정 좌표를 믿을 수 있는 비율 허용 폭 (±3%)
RATIO_TOLERANCE = 0.03
LAYOUT_RATIOS = ((LAYOUT_4_3, 4 / 3), (LAYOUT_16_9, 16 / 9))


def ratio_ok(size: Sequence[int] | None) -> bool:
    """화면 비율이 4:3·16:9 중 하나에서 ±3% 안에 있는지 (v2.2.4).

    고정 좌표(PaddleOCR 경로)는 기준 화면의 칸 좌표를 가로·세로로 **따로** 늘린다.
    16:10 노트북(1920x1200)·울트라와이드(3440x1440)·창모드처럼 어중간한 비율에서는
    sx 와 sy 가 달라져 칸이 좌우로 밀린다.  그런 화면은 고정 좌표를 쓰지 않고
    비율 밴드로 자르는 Windows OCR 경로로 보낸다.
    """
    width, height = _size(size)
    ratio = width / float(height)
    for _layout, base in LAYOUT_RATIOS:
        if abs(ratio - base) / base <= RATIO_TOLERANCE:
            return True
    return False


def scaled(rect: Sequence[int], size: Sequence[int] | None, ref: Sequence[int]) -> Rect:
    """기준 해상도 좌표를 현재 해상도로 늘린다 (가로·세로 따로)."""
    width, height = _size(size)
    ref_w, ref_h = max(1, int(ref[0])), max(1, int(ref[1]))
    x, y, w, h = (float(v) for v in list(rect)[:4])
    sx, sy = width / ref_w, height / ref_h
    return (int(round(x * sx)), int(round(y * sy)),
            max(1, int(round(w * sx))), max(1, int(round(h * sy))))


def inset_rect(rect: Sequence[int], size: Sequence[int] | None = None, *,
               x_frac: float = INSET_X, y_frac: float = INSET_Y,
               left_frac: float | None = None,
               min_px: int = INSET_MIN_PX) -> Rect:
    """칸 안쪽으로 조금 밀어 넣는다 — 카드 테두리가 글자 인식에 섞이지 않게.

    ``left_frac`` 를 주면 왼쪽 여백만 따로 정한다(오른쪽은 ``x_frac``).  이미
    왼쪽을 잘라 낸 클랜 칸은 ``left_frac=0`` 으로 왼쪽 여백을 더 주지 않는다
    — 4px 남짓인 글자 여백을 또 깎으면 첫 글자가 잘린다.
    """
    x, y, w, h = (int(v) for v in list(rect)[:4])
    dx = max(int(min_px), int(round(w * float(x_frac))))
    dxl = dx if left_frac is None else max(int(min_px), int(round(w * float(left_frac))))
    dy = max(int(min_px), int(round(h * float(y_frac))))
    dx = min(dx, max(0, (w - 8) // 2))
    dxl = min(dxl, max(0, w - 8))
    dy = min(dy, max(0, (h - 8) // 2))
    nx, ny = x + dxl, y + dy
    nw, nh = max(8, w - dxl - dx), max(8, h - dy * 2)
    if size is not None:
        width, height = _size(size)
        nx = max(0, min(nx, width - 8))
        ny = max(0, min(ny, height - 8))
        nw = min(nw, width - nx)
        nh = min(nh, height - ny)
    return nx, ny, max(8, nw), max(8, nh)


def trim_left(rect: Sequence[int], size: Sequence[int] | None, ref: Sequence[int],
              px: float) -> Rect:
    """칸 **왼쪽**을 기준 해상도 ``px`` 만큼 잘라 낸다 — 클랜 마크(엠블럼) 제외용.

    잘라 낸 뒤에도 오른쪽 끝은 그대로라 글자 폭은 줄지 않는다.
    """
    width_px = _size(size)[0]
    ref_w = max(1, int(ref[0]))
    cut = int(round(float(px) * width_px / float(ref_w)))
    x, y, w, h = (int(v) for v in list(rect)[:4])
    cut = max(0, min(cut, w - 8))
    return x + cut, y, w - cut, h


def cell_rect(center_x: float, y0: float, width: float, y1: float,
              size: Sequence[int] | None, ref: Sequence[int]) -> Rect:
    """칸 **중심 x** + 위쪽 y + 칸 너비 → 현재 해상도의 ``(left, top, w, h)``.

    중심을 기준으로 잡기 때문에 칸 영역은 ``center_x - w/2 ~ center_x + w/2`` 가
    된다.  가로·세로를 따로 늘리므로 16:9·4:3 어느 쪽이든 같은 비율로 커진다.
    """
    width_px, height_px = _size(size)
    ref_w, ref_h = max(1, int(ref[0])), max(1, int(ref[1]))
    sx, sy = width_px / float(ref_w), height_px / float(ref_h)
    cell_w = max(1, int(round(float(width) * sx)))
    cell_h = max(1, int(round(float(y1 - y0) * sy)))
    left = int(round(float(center_x) * sx - cell_w / 2.0))
    top = int(round(float(y0) * sy))
    return left, top, cell_w, cell_h


def match10_rects(size: Sequence[int] | None, *, inset: bool = True) -> dict:
    """10인 화면 닉네임 10칸 — ``{"layout", "red": [5], "blue": [5]}``.

    기준 x 는 칸 중심이라 결과 사각형의 왼쪽은 ``x - 너비/2`` 다.
    ``inset=True``(기본)면 칸 테두리가 들어가지 않게 안쪽 여백을 준다.
    """
    layout = detect_layout(size)
    ref = MATCH10_REF[layout]
    ref_size = ref["size"]
    out: dict = {"layout": layout, "red": [], "blue": [], "size": list(_size(size))}
    for team in ("red", "blue"):
        spec = ref[team]
        y0, y1 = spec["y"]
        for x in spec["x"]:
            rect = cell_rect(x, y0, spec["width"], y1, size, ref_size)
            out[team].append(inset_rect(rect, size) if inset else rect)
    return out


def lobby_rects(size: Sequence[int] | None, *, inset: bool = True) -> dict:
    """파티 대기실 5칸 — ``{"names": [5], "clans": [5]}``. 이름 줄·클랜 줄을 따로 준다.

    기준 x 는 칸 중심이다 (``x - 너비/2`` 가 왼쪽).  클랜 칸은 왼쪽 ``left_trim``
    만큼 잘라 클랜 마크가 인식에 섞이지 않게 한다(글자 자리는 그대로 남는다).
    """
    ref_size = LOBBY_REF["size"]
    out: dict = {"layout": "lobby", "names": [], "clans": [], "size": list(_size(size))}
    for key in ("names", "clans"):
        spec = LOBBY_REF[key]
        y0, y1 = spec["y"]
        trim = float(spec.get("left_trim") or 0)
        for x in spec["x"]:
            rect = cell_rect(x, y0, spec["width"], y1, size, ref_size)
            if trim:
                rect = trim_left(rect, size, ref_size, trim)
            if inset:
                rect = inset_rect(rect, size, left_frac=0.0) if trim else inset_rect(rect, size)
            out[key].append(rect)
    return out


def slot_boxes(screen: str, size: Sequence[int] | None, *, inset: bool = True) -> list[dict]:
    """OCR 에 넘길 칸 목록 — ``[{"id": "red0", "team": "red", "slot": 0, "rect": [...], "kind": "name"}]``.

    10인 화면은 팀별 5칸, 대기실은 이름 5칸 + 클랜 5칸을 한 목록으로 펼친다.
    """
    boxes: list[dict] = []
    if str(screen or "") == SCREEN_LOBBY:
        groups = lobby_rects(size, inset=inset)
        for index, rect in enumerate(groups["names"]):
            boxes.append({"id": f"name{index}", "kind": "name", "slot": index, "rect": rect})
        for index, rect in enumerate(groups["clans"]):
            boxes.append({"id": f"clan{index}", "kind": "clan", "slot": index, "rect": rect})
        return boxes
    groups = match10_rects(size, inset=inset)
    for team in ("red", "blue"):
        for index, rect in enumerate(groups[team]):
            boxes.append({"id": f"{team}{index}", "kind": "name", "team": team,
                          "slot": index, "rect": rect})
    return boxes


def clamps(rect: Sequence[int], size: Sequence[int] | None) -> Rect:
    """화면 밖으로 나간 사각형을 화면 안으로 잘라 넣는다."""
    width, height = _size(size)
    x, y, w, h = (max(0, int(v)) for v in list(rect)[:4])
    x = min(x, width - 1)
    y = min(y, height - 1)
    return x, y, max(1, min(w, width - x)), max(1, min(h, height - y))


def overlaps(a: Sequence[int], b: Sequence[int]) -> bool:
    ax, ay, aw, ah = (int(v) for v in list(a)[:4])
    bx, by, bw, bh = (int(v) for v in list(b)[:4])
    return ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah


def flat_rects(groups: Iterable[Sequence[int]]) -> list[Rect]:
    """(x,y,w,h) 목록을 그대로 복사한다 (테스트·호출부 편의)."""
    return [(int(r[0]), int(r[1]), int(r[2]), int(r[3])) for r in groups]

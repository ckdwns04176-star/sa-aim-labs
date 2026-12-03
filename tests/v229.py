"""v2.2.9 — 가입 닉네임 필수 · 한자 1글자 · 병영 403 폴백 · 맵 패널 · 창 축소 · 후원 · API 사용량.

  N1 회원가입 — 서든 닉네임(또는 병영수첩 주소) **필수**, 확인 후 1번 칸 저장
  N2 한글·한자 1글자 닉네임이 OCR 잡음으로 걸러지지 않는다
  N3 병영수첩 403 — 주소를 보관하고 인게임 닉네임을 받아 연결한다
  N4 대기실 5인 F8 · 선택 재조회 — 팀원 최근 경기로 강한/약한 맵을 채운다
  N5 창 크기 조절(최소 640×480) + 비율 유지 축소 (광고 4개 유지)
  N6 Buy Me a Coffee 자율 후원 버튼 (조용한 스타일)
  N7 유저별 API 조회 수 — Supabase RPC 백그라운드 기록 (실패 무시)
  N8 버전 2.2.9
  N20 맵 집계 선수당 최근 50판 · 한 번에 인당 15판(5인 75콜)
  N21 이어서 채우기 15→30→45→50판 · 2번째 조회에 TOP3
  N22 새 F8 취소 · N23 병영수첩 maps 우선 · N24 사용량 · N25 '자료 모으는 중' 표시
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from v2_fixtures import build_state, check, mock_js, report  # noqa: E402


def _new_api(nick: str = "나야"):
    from app.api import Api
    from app.store import Store

    tmp = Path(tempfile.mkdtemp(prefix="sa_v229_"))
    os.environ["SA_AL_DATA_DIR"] = str(tmp)
    store = Store(tmp / "data.json")
    store.update_settings({"nickname": nick, "onboarded": True})
    store.save()
    return Api(store=store), store


# ---------------------------------------------------------------- N1
def test_v229_n1_signup_nickname() -> None:
    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    bridge = (ROOT / "ui" / "bridge.js").read_text(encoding="utf-8")
    check("N1 가입 닉네임 입력칸", 'id="auth-nick"' in html and 'id="auth-nick-field"' in html
          and 'id="auth-barracks"' in html, "")
    check("N1 가입 탭에서만 보이는 필드", "nickField.hidden = mode !== 'signup'" in bridge
          and "barrField.hidden = mode !== 'signup'" in bridge)
    check("N1 가입 닉네임 필수 검증", "서든어택 닉네임을 입력해 주세요 · 가입에 꼭 필요합니다" in bridge)
    check("N1 가입 호출에 닉네임·주소 전달", "call('auth_signup', email, pw, keep, nick, barr)" in bridge)
    check("N1 자동 닉네임 팝업 제거", "safeRender('nick link'" not in bridge)
    check("N1 수동 연결 경로 유지", "AL.openNickLink = openNickLink" in bridge)

    from app import paths
    api, store = _new_api()
    calls: list[tuple] = []

    class FakeAccount:
        _serializable = False

        def sign_up(self, email, password, keep=None):
            calls.append(("sign_up", email))
            return {"ok": True, "needs_confirmation": False, "message": "회원가입 완료"}

        def token(self):
            return None, None

        def client(self):
            return None

    api.account = FakeAccount()  # type: ignore[assignment]
    api._cloud_reset_session = lambda: None  # type: ignore[assignment]
    api.cloud_first_sync = lambda kind: {"ok": True}  # type: ignore[assignment]
    api.search_user = lambda nick, api_key=None: (  # type: ignore[assignment]
        {"ok": True, "found": True, "user": {"name": nick}} if nick == "스나이퍼01"
        else {"ok": True, "found": False, "message": "없음"})
    fetched: list[str] = []

    def fake_fetch(nickname=None, api_key=None):
        fetched.append(str(nickname))
        return {"ok": True, "barracks": {"nickname": nickname}, "state": {}}

    api.fetch_barracks = fake_fetch  # type: ignore[assignment]

    bad = api.auth_signup("new@example.com", "secret123", False, "없는닉")
    check("N1 없는 닉네임은 가입 중단", bad.get("ok") is False and not calls,
          str(bad.get("message")))
    empty = api.auth_signup("new@example.com", "secret123", False, "")
    check("N1 닉네임 없으면 가입 거부", empty.get("ok") is False and not calls,
          str(empty.get("message")))

    ok = api.auth_signup("new@example.com", "secret123", False, "스나이퍼01")
    check("N1 가입 성공", ok.get("ok") is True and calls == [("sign_up", "new@example.com")],
          str(ok.get("message")))
    slots = store.account_slots()
    check("N1 가입 닉네임이 1번 칸에 저장", slots[0]["nickname"] == "스나이퍼01", str(slots[:1]))
    check("N1 가입 닉네임이 현재 닉네임", store.settings.get("nickname") == "스나이퍼01",
          str(store.settings.get("nickname")))
    check("N1 가입 직후 병영수첩 조회", fetched == ["스나이퍼01"], str(fetched))
    check("N1 응답에 닉네임", ok.get("nickname") == "스나이퍼01" and ok.get("nickname_saved") is True)
    # v2.2.10 이후 빌드에서도 이 회귀 검사는 유지된다 — 하한만 본다.
    _parts = [int(p) for p in paths.APP_VERSION.split(".") if p.isdigit()]
    check("N1 버전 2.2.9 이상", _parts >= [2, 2, 9], paths.APP_VERSION)


# ---------------------------------------------------------------- N2
def test_v229_n2_single_char_names() -> None:
    from app import f8watch, party_lobby

    check("N2 한자 1글자 청소", party_lobby.clean_ocr_text("漢") == "漢",
          repr(party_lobby.clean_ocr_text("漢")))
    check("N2 한글 1글자 청소", party_lobby.clean_ocr_text("솔") == "솔")
    check("N2 한자 1글자 잡음 아님", f8watch.is_noise("漢") is False)
    check("N2 한글 1글자 잡음 아님", f8watch.is_noise("솔") is False)
    check("N2 라틴 1글자는 여전히 잡음", f8watch.is_noise("s") is True)
    check("N2 숫자 1글자는 잡음", f8watch.is_noise("1") is True)
    check("N2 잡음 단어는 그대로", f8watch.is_noise("승") is True and f8watch.is_noise("팀") is True)
    ranked, _ = party_lobby.rank_variants({"raw": ["漢"]}, [])
    check("N2 한자 1글자가 투표 후보에 남음", bool(ranked) and ranked[0][0] == "漢", str(ranked))
    ranked2, _ = party_lobby.rank_variants({"raw": ["솔"]}, [])
    check("N2 한글 1글자가 투표 후보에 남음", bool(ranked2) and ranked2[0][0] == "솔", str(ranked2))
    check("N2 한자 1글자 한글 선호", party_lobby.short_name_ok("漢") is True
          and party_lobby.short_name_ok("s") is False)

    api, _store = _new_api()
    nick, note = api._nick_from_input("漢")
    check("N2 api 닉네임 입력 1글자 허용", nick == "漢", f"{nick} / {note}")
    nick2, _ = api._nick_from_input("솔")
    check("N2 api 한글 1글자 허용", nick2 == "솔", nick2)


# ---------------------------------------------------------------- N3
class _Resp:
    def __init__(self, status: int) -> None:
        self.status_code = status

    def json(self):
        return {}


def test_v229_n3_barracks_403() -> None:
    from app import barracks as barracks_mod

    sn = "0123456789ABCDEFSA"
    resolver = barracks_mod.Resolver({})
    resolver._request = lambda *a, **k: _Resp(403)  # type: ignore[assignment]
    row = resolver.lookup_sn(sn)
    check("N3 403 이면 차단 안내", row.get("blocked") is True
          and row.get("reason") == barracks_mod.BLOCKED_HINT, str(row))
    check("N3 실패해도 주소는 저장", resolver.get(sn).get("sn") == sn, str(resolver.get(sn)))
    check("N3 차단 상태 표시", resolver.blocked is True)
    check("N3 안내 문구", "인게임 닉네임" in barracks_mod.BLOCKED_HINT)

    api, store = _new_api()
    blocked = barracks_mod.Resolver(store.barracks_ids(), save=store.save)
    blocked._request = lambda *a, **k: _Resp(403)  # type: ignore[assignment]
    api._barracks_resolver = lambda: blocked  # type: ignore[assignment]
    api.search_user = lambda nick, api_key=None: {"ok": True, "found": True,  # type: ignore[assignment]
                                                  "user": {"name": nick}}
    api.fetch_barracks = lambda nickname=None, api_key=None: {  # type: ignore[assignment]
        "ok": True, "barracks": {"nickname": nickname}, "state": {}}

    first = api.connect_nickname(f"https://barracks.sa.nexon.com/{sn}/detail")
    check("N3 연결 시 닉네임 요구", first.get("ok") is False and first.get("need_nick") is True,
          str(first.get("message")))
    check("N3 차단 표시를 응답에", first.get("blocked") is True, str(first))
    pending = store.data.get("barracks_pending") or {}
    check("N3 보류 주소 저장", str(pending.get("sn")) == sn, str(pending))

    second = api.connect_nickname("휴가중.")
    check("N3 닉네임 입력이면 연결", second.get("ok") is True, str(second.get("message")))
    linked = (store.barracks_ids().get("휴가중.") or {}).get("sn")
    check("N3 입력한 주소가 닉네임에 연결", linked == sn, str(linked))
    check("N3 보류 주소 정리", not (store.data.get("barracks_pending") or {}).get("sn"),
          str(store.data.get("barracks_pending")))


# ---------------------------------------------------------------- N4
_MAPS = ["이탈리아-폭파", "프로방스(심플)", "시티캣-심플"]


class _MapFake:
    """최근 경기 15판 + 경기 상세(맵 이름) 를 돌려주는 테스트 클라이언트."""

    rows = 15

    def __init__(self) -> None:
        self.calls = 0
        self.detail_calls = 0
        self.force = False

    def resolve_ouid(self, name):
        return f"ouid-{name}"

    def recent_matches(self, ouid, limit=10, fresh=False):
        name = str(ouid).replace("ouid-", "")
        # 15판 — 3개 맵에 5판씩(맵 표시 기준 MAP_MIN=5) 돌아간다.
        return [{"match_id": f"{name}-{i}", "match_result": "1" if i % 2 else "0",
                 "kill": 10 + i, "death": 8 + i,
                 "date_match": f"2026-11-30T20:{i:02d}:00Z"} for i in range(15)]

    def match_detail_cached(self, match_id):
        return None

    def match_detail(self, match_id):
        self.detail_calls += 1
        name, _, idx = str(match_id).partition("-")
        return {"match_map": _MAPS[int(idx) % len(_MAPS)],
                "match_detail": [{"user_name": name, "damage": 900}]}


def test_v229_n4_map_panel() -> None:
    from app import scouting

    api, store = _new_api()
    fake = _MapFake()
    api._client = lambda *a, **k: fake  # type: ignore[assignment]

    players = [{"name": "가람"}, {"name": "", "error": "정보 없음"},
               {"name": "나래", "error": "정보 없음"}, {"name": "다온"}]
    maps = api._mb_maps_from_players(players, "나야")
    check("N4 조회 성공한 팀원으로 맵 계산", bool(maps and maps.get("picks")), str(maps)[:180])
    check("N4 강한/약한 맵 3개", len((maps or {}).get("picks") or []) >= 3
          and len((maps or {}).get("bans") or []) >= 3, str((maps or {}).get("picks")))
    check("N4 최근 경기 기준 표시", (maps or {}).get("recent") is True
          and (maps or {}).get("basis") == "team", str({k: maps.get(k) for k in ("basis", "owners")}) if maps else "")
    check("N4 빈 칸·오류 칸은 제외", (maps or {}).get("owners") == 2, str((maps or {}).get("owners")))
    check("N4 맵 이름이 실제 경기 맵", {m["map"] for m in (maps or {}).get("picks", [])} <= set(_MAPS),
          str((maps or {}).get("picks")))
    check("N4 경기 상세 조회 상한", fake.detail_calls == 2 * _MapFake.rows, str(fake.detail_calls))

    # F8 대기실 5인 — 스카우팅 성공 + 병영 캐시 없음 → 맵 패널이 채워진다
    original = scouting.quick_scout
    try:
        def fake_scout(client, names, map_name="", **kwargs):
            return {"ok": True, "raw": [{"name": n, "solo_stats": {"games": 5, "win": 50.0, "kd": 55.0},
                                         "party_stats": {}, "weapon": "sniper"} for n in names],
                    "rows": [], "message": "ok"}

        scouting.quick_scout = fake_scout  # type: ignore[assignment]
        api.store.barracks_cache().clear()
        built = api._f8_build({"ok": True, "screen": "lobby", "label": "파티랭크 대기실",
                               "names": ["가람", "나래", "다온"], "path": ""}, live=True)
    finally:
        scouting.quick_scout = original  # type: ignore[assignment]
    board = (built or {}).get("board") or {}
    bmaps = board.get("maps") or {}
    check("N4 대기실 F8 맵 패널 채움", bool(bmaps.get("picks")), str(bmaps)[:180])
    check("N4 대기실 F8 맵 근거 표시", bmaps.get("recent") is True, str(bmaps.get("basis")))

    # 선택 재조회 — 이전 맵이 비어 있으면 그 자리에서 채운다
    api._f8_board = {
        "ok": True, "mode": "lobby", "me": "나야", "source": "f8-live",
        "teams": {"ours": {"label": "대기실 5인", "players": [
            {"name": "가람", "team": "ours", "slot": 0, "error": "정보 없음"}]},
            "theirs": {"players": []}},
        "maps": {"picks": [], "bans": [], "owners": 0, "basis": "none"},
    }
    try:
        def fake_scout2(client, names, map_name="", **kwargs):
            return {"ok": True, "raw": [{"name": n, "solo_stats": {"games": 3, "win": 50.0, "kd": 50.0},
                                         "party_stats": {}, "weapon": "sniper"} for n in names],
                    "rows": [], "message": "ok"}

        scouting.quick_scout = fake_scout2  # type: ignore[assignment]
        res = api.mb_requery([{"team": "ours", "slot": 0, "name": "가람"}])
    finally:
        scouting.quick_scout = original  # type: ignore[assignment]
    rmaps = ((res.get("board") or {}).get("maps") or {})
    check("N4 선택 재조회가 맵 패널을 채움", res.get("ok") is True and bool(rmaps.get("picks")),
          str(rmaps)[:180])


# ---------------------------------------------------------------- N5
def test_v229_n5_window_resize() -> None:
    from app import winutil

    main_src = (ROOT / "main.py").read_text(encoding="utf-8")
    bridge = (ROOT / "ui" / "bridge.js").read_text(encoding="utf-8")
    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    check("N5 최소 크기 640×480", "min_size=(int(640 * zoom), int(480 * zoom))" in main_src)
    check("N5 크기조절 스타일 적용", "winutil.resizable_window_style(" in main_src)
    style = winutil.WS_THICKFRAME | winutil.WS_MAXIMIZEBOX | winutil.WS_MAXIMIZE | 0x00CF0000
    after = winutil.resizable_style(style)
    check("N5 크기조절 테두리 유지", bool(after & winutil.WS_THICKFRAME), hex(after))
    check("N5 최대화는 차단", not (after & (winutil.WS_MAXIMIZEBOX | winutil.WS_MAXIMIZE)), hex(after))

    box = winutil.resize_rect((100, 100, 1440, 880), "se", -400, -300,
                              min_size=(640, 480), max_size=(1440, 880))
    check("N5 모서리 축소", box == (100, 100, 1040, 580), str(box))
    box = winutil.resize_rect((100, 100, 1440, 880), "w", 200, 0,
                              min_size=(640, 480), max_size=(1440, 880))
    check("N5 왼쪽 가장자리는 오른쪽 고정", box == (300, 100, 1240, 880), str(box))
    box = winutil.resize_rect((100, 100, 1000, 700), "e", -2000, 0,
                              min_size=(640, 480), max_size=(1440, 880))
    check("N5 최소 640 아래로 안 줄어듬", box == (100, 100, 640, 700), str(box))
    box = winutil.resize_rect((100, 100, 1000, 700), "se", 900, 900,
                              min_size=(640, 480), max_size=(1440, 880))
    check("N5 최대 기본 크기 유지", box == (100, 100, 1440, 880), str(box))
    plan = winutil.window_size_plan((0, 0, 900, 600))
    check("N5 범위 안이면 건드리지 않음", plan["resize"] is False, str(plan))
    plan = winutil.window_size_plan((0, 0, 1600, 1000))
    check("N5 기본보다 커지면 되돌림", plan["resize"] is True and plan["width"] == winutil.WINDOW_WIDTH,
          str(plan))
    plan = winutil.window_size_plan((0, 0, 400, 300))
    check("N5 최소보다 작으면 늘림", plan["width"] == 640 and plan["height"] == 480, str(plan))

    check("N5 비율 유지 축소 함수", "function fitWindowZoom()" in bridge
          and "Math.min(iw / FIT_W, ih / FIT_H)" in bridge)
    check("N5 크기 변경 리스너", "window.addEventListener('resize', refit)" in bridge)
    check("N5 가장자리 손잡이", html.count('class="wres') >= 8 and "start_window_resize" in bridge)


# ---------------------------------------------------------------- N6
def test_v229_n6_support_button() -> None:
    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    bridge = (ROOT / "ui" / "bridge.js").read_text(encoding="utf-8")
    check("N6 후원 버튼 마크업", 'id="support-btn"' in html)
    check("N6 후원 문구", "개발자 응원하기" in html and "Buy Me a Coffee" in html)
    check("N6 후원 링크", "https://buymeacoffee.com/salabs" in bridge)
    check("N6 외부 브라우저로 열기", "call('open_external', url)" in bridge)
    check("N6 강제 아님 안내", "강제·유료화가 아니다" in html)


# ---------------------------------------------------------------- N7
def test_v229_n7_api_usage() -> None:
    from app import api_usage
    from app.supabase_sync import SupabaseClient

    api, store = _new_api()

    class FakeSupabase:
        def __init__(self) -> None:
            self.calls: list[tuple] = []

        def rpc(self, name, payload=None, token=None):
            self.calls.append((name, payload, token))
            return None

    api_usage.reset_for_tests()
    fake = FakeSupabase()
    sent = api_usage.bump(store, 4, token="tok", client_factory=lambda: fake, sync=True)
    check("N7 RPC 로 전송", sent.get("ok") is True and fake.calls, str(sent))
    check("N7 RPC 이름·횟수·토큰", fake.calls[0] == ("user_api_usage_bump", {"p_count": 4}, "tok"),
          str(fake.calls[:1]))
    usage = api_usage.local_count(store)
    check("N7 앱 안 오늘/누적 카운트", usage.get("today") == 4 and usage.get("total") == 4, str(usage))

    api_usage.reset_for_tests()
    signed_out = api_usage.bump(store, 1, sync=True)
    store.clear_cloud_tokens()
    signed_out = api_usage.bump(store, 1, sync=True)
    check("N7 로그인 전에는 보내지 않음", signed_out.get("skipped") == "signed_out", str(signed_out))

    api_usage.reset_for_tests()
    held = FakeSupabase()
    api_usage.bump(store, 2, token="tok", client_factory=lambda: held)
    second = api_usage.bump(store, 2, token="tok", client_factory=lambda: held)
    api_usage.wait(2.0)
    check("N7 너무 잦으면 모아 둠", second.get("held") is True or len(held.calls) <= 1, str(second))

    seen: dict = {}
    client = SupabaseClient("https://example.supabase.co", "anon")
    client._request = lambda method, path, body=None, token=None, **kw: (  # type: ignore[assignment]
        seen.update({"method": method, "path": path, "body": body, "token": token}))

    class _C:
        def rpc(self, name, payload=None, token=None):
            client.rpc(name, payload, token=token)

    api_usage.reset_for_tests()
    api_usage.bump(store, 1, token="user-token", client_factory=lambda: client, sync=True)
    check("N7 access token 으로 RPC", seen.get("token") == "user-token"
          and seen.get("path") == "/rest/v1/rpc/user_api_usage_bump", str(seen))

    sql = (ROOT / "supabase" / "api_usage.sql").read_text(encoding="utf-8")
    check("N7 서버 함수 SQL", "user_api_usage_bump" in sql and "auth.uid()" in sql
          and "security definer" in sql)

    api_usage.reset_for_tests()
    calls: list[int] = []
    api._client = lambda *a, **k: _MapFake()  # type: ignore[assignment]
    original_bump = api_usage.bump

    def spy(store_, count=1, **kwargs):
        calls.append(int(count))
        return {"ok": True}

    api_usage.bump = spy  # type: ignore[assignment]
    try:
        api._usage_bump(_MapFake(), 0)
    finally:
        api_usage.bump = original_bump  # type: ignore[assignment]
    check("N7 조회 동작이 사용량 기록을 부른다", calls == [1], str(calls))


# ---------------------------------------------------------------- N10 (v2.2.9 점검 · 수정 1)
def test_v229_n10_window_resize_ceiling() -> None:
    """창을 줄인 뒤 다시 키울 수 있어야 한다 — 상한은 '앱 시작 크기' 고정."""
    from app import winutil

    winutil.reset_start_size()
    winutil.set_start_size(1440, 880)
    mn, mx = winutil.resize_limits(dpi=96)
    check("N10 기본 상한 = 시작 크기 1440×880", mn == (640, 480) and mx == (1440, 880),
          f"{mn} {mx}")
    box = winutil.resize_rect((100, 100, 1440, 880), "se", -740, -360,
                              min_size=mn, max_size=mx)
    check("N10 시작 1440×880 → 700×520", box == (100, 100, 700, 520), str(box))
    grown = winutil.resize_rect(box, "e", 300, 0, min_size=mn, max_size=mx)
    check("N10 줄인 뒤 오른쪽 +300 → 1000×520", grown == (100, 100, 1000, 520), str(grown))
    capped = winutil.resize_rect(grown, "e", 5000, 0, min_size=mn, max_size=mx)
    check("N10 상한 초과 요청은 상한에서 멈춤", capped == (100, 100, 1440, 520), str(capped))
    capped2 = winutil.resize_rect((100, 100, 700, 520), "se", 5000, 5000,
                                  min_size=mn, max_size=mx)
    check("N10 상한까지 다시 키움", capped2 == (100, 100, 1440, 880), str(capped2))

    # 드래그 시작 사각형이 작아도 상한은 낮아지지 않는다 (이번 수정의 핵심)
    mn3, mx3 = winutil.resize_limits(dpi=96, start=(100, 100, 700, 520))
    check("N10 작은 창에서 시작해도 상한 유지", mx3 == (1440, 880), str(mx3))

    for dpi, expect in ((120, (1800, 1100)), (144, (2160, 1320))):
        mn2, mx2 = winutil.resize_limits(dpi=dpi)
        check(f"N10 {int(dpi / 96 * 100)}% 배율 상한", mx2 == expect, f"{mx2}")
        start = (0, 0, expect[0], expect[1])
        first = winutil.resize_rect(start, "se", 0, 0, min_size=mn2, max_size=mx2)
        check(f"N10 {int(dpi / 96 * 100)}% 첫 드래그에 창이 줄지 않음", first == start, str(first))
        shrunk = winutil.resize_rect(start, "e", -600, 0, min_size=mn2, max_size=mx2)
        check(f"N10 {int(dpi / 96 * 100)}% 줄인 뒤 다시 키움",
              winutil.resize_rect(shrunk, "e", 600, 0, min_size=mn2, max_size=mx2) == start,
              str((shrunk, winutil.resize_rect(shrunk, "e", 600, 0, min_size=mn2, max_size=mx2))))

    _mn, work_capped = winutil.resize_limits(dpi=96, work=(0, 0, 1280, 720))
    check("N10 작업 영역보다 큰 상한은 작업 영역으로 제한", work_capped == (1280, 720), str(work_capped))
    _mn, keep = winutil.resize_limits(dpi=96, start=(0, 0, 1440, 880), work=(0, 0, 1280, 720))
    check("N10 시작 창이 작업 영역보다 크면 줄이지 않음", keep == (1440, 880), str(keep))

    main_src = (ROOT / "main.py").read_text(encoding="utf-8")
    api_src = (ROOT / "app" / "api.py").read_text(encoding="utf-8")
    win_src = (ROOT / "app" / "winutil.py").read_text(encoding="utf-8")
    check("N10 main 이 시작 크기를 넘김", "winutil.set_start_size(win_w, win_h)" in main_src)
    check("N10 드래그 시작 크기를 상한으로 쓰지 않음",
          "max_px = (int(rect[2]), int(rect[3]))" not in win_src
          and "max_size = (int(rect[2]), int(rect[3]))" not in win_src)
    check("N10 api 가 시작 크기 기준 상한을 씀", "def resize_limits(" in win_src
          and "앱 시작 크기" in api_src and "start_window_resize" in api_src)


# ---------------------------------------------------------------- N11 (v2.2.9 점검 · 수정 2)
class _FairMapFake:
    """선수마다 최근 N판 · 경기 상세는 요청받은 만큼만 세는 테스트 클라이언트."""

    def __init__(self, rows: int = 10, none_for: tuple[str, ...] = (), cached: bool = False) -> None:
        self.rows = int(rows)
        self.none_for = tuple(none_for)
        self.cached = bool(cached)
        self.detail_calls = 0
        self.per_player: dict[str, int] = {}
        self.order: list[str] = []
        self.calls = 0

    def resolve_ouid(self, name):
        self.calls += 1
        return f"ouid-{name}"

    def recent_matches(self, ouid, limit=10, fresh=False):
        self.calls += 1
        name = str(ouid).replace("ouid-", "")
        return [{"match_id": f"{name}-{i}", "match_result": "1" if i % 2 else "0",
                 "kill": 10 + i, "death": 9 + i,
                 "date_match": f"2026-11-30T20:{59 - i:02d}:00Z"} for i in range(self.rows)]

    def match_detail_cached(self, match_id):
        if not self.cached:
            return None
        name, _, idx = str(match_id).partition("-")
        return {"match_map": _MAPS[int(idx) % len(_MAPS)],
                "match_detail": [{"user_name": name, "damage": 900}]}

    def match_detail(self, match_id):
        name, _, idx = str(match_id).partition("-")
        self.calls += 1
        self.detail_calls += 1
        self.per_player[name] = self.per_player.get(name, 0) + 1
        self.order.append(name)
        if name in self.none_for:
            return None
        return {"match_map": _MAPS[int(idx) % len(_MAPS)],
                "match_detail": [{"user_name": name, "damage": 900}]}


def test_v229_n11_map_detail_fair() -> None:
    """상세 12콜을 5명에게 라운드 로빈으로 나누고, 못 읽은 판은 집계에서 뺀다."""
    from app import api as api_mod

    api, store = _new_api()
    names = ["가람", "나래", "다온", "라온", "마루"]

    fake = _FairMapFake(rows=10)
    out = api._mb_map_rows_live(names, budget=60.0, client=fake)
    check("N11 5명 모두 행이 생김", len(out) == 5,
          str([(r.get("nickname"), len(r.get("maps") or [])) for r in out]))
    check("N11 상세 호출은 선수별 상한까지", fake.detail_calls == 10 * len(names),
          str(fake.detail_calls))
    counts = [int(r.get("detail_calls") or 0) for r in out]
    check("N11 상세가 선수별로 고르게 배분", bool(counts) and max(counts) - min(counts) <= 1, str(counts))
    check("N11 상세 0건 선수 없음", min(counts) >= 1 if counts else False, str(counts))
    check("N11 확인 판수 전달", all(int(r.get("checked_games") or 0) >= 1
                                 and int(r.get("total_games") or 0) == 10 for r in out),
          str([(r.get("checked_games"), r.get("total_games")) for r in out]))
    check("N11 '기타' 가짜 행 없음", all(str(m.get("map")) != "기타"
                                    for r in out for m in (r.get("maps") or [])),
          str([[m.get("map") for m in (r.get("maps") or [])] for r in out]))
    fake_panel = _FairMapFake(rows=10)
    api._client = lambda *a, **k: fake_panel  # type: ignore[assignment]
    maps = api._mb_maps_from_players([{"name": n} for n in names], "나야") or {}
    check("N11 패널에도 '기타' 없음", all(str(m.get("map")) != "기타"
                                    for m in (maps.get("picks") or []) + (maps.get("bans") or [])),
          str(maps.get("picks")))
    check("N11 패널에 확인 판수", int(maps.get("checked_games") or 0) == 50
          and int(maps.get("total_games") or 0) == 50,
          str({k: maps.get(k) for k in ("checked_games", "total_games")}))

    # 상세를 못 읽은 선수는 '빈 맵' 행만 남기고 집계·소유자에서 뺀다 (진행률에는 남는다)
    fake2 = _FairMapFake(rows=4, none_for=("다온",))
    out2 = api._mb_map_rows_live(["가람", "다온", "나래"], budget=60.0, client=fake2)
    by2 = {r.get("nickname"): r for r in out2}
    check("N11 상세 0건인 선수는 빈 맵 행", "다온" in by2 and not (by2["다온"] or {}).get("maps")
          and int((by2["다온"] or {}).get("checked_games") or 0) == 0, str(by2.get("다온")))
    check("N11 나머지 선수는 맵 행 유지", all((by2.get(n) or {}).get("maps") for n in ("가람", "나래")),
          str({k: len((v or {}).get("maps") or []) for k, v in by2.items()}))

    # 상세 캐시가 차 있으면 호출 0건
    fake3 = _FairMapFake(rows=6, cached=True)
    out3 = api._mb_map_rows_live(["가람", "나래"], budget=60.0, client=fake3)
    check("N11 캐시가 있으면 상세 호출 0건", fake3.detail_calls == 0, str(fake3.detail_calls))
    check("N11 캐시만으로도 맵 계산", len(out3) == 2 and all(r.get("maps") for r in out3),
          str([(r.get("nickname"), len(r.get("maps") or [])) for r in out3]))

    # 예산은 호출 간격 × 예상 호출 수로 계산한다
    budget = api._mb_map_budget(5, interval=0.13)
    check("N11 예산이 호출 간격에 맞춰 늘어남", budget >= 0.13 * 27, str(budget))
    check("N11 예산 기본 상한", budget <= api_mod.MB_MAP_BUDGET + 1e-6, str(budget))
    check("N11 예산 상한이 예전 2.5초보다 큼", api_mod.MB_MAP_BUDGET > 2.5, str(api_mod.MB_MAP_BUDGET))
    proxy_budget = api._mb_map_budget(5, interval=0.03)
    check("N11 프록시 예산은 하한(2.5초) 아래로 줄지 않음",
          proxy_budget >= api_mod.MB_MAP_BUDGET_FLOOR, str(proxy_budget))


# ---------------------------------------------------------------- N12 (v2.2.9 점검 · 수정 3)
def test_v229_n12_pending_barracks_ttl() -> None:
    """보관한 병영주소는 30분만 유효 · 포기/실패하면 지우고, 남의 주소는 붙이지 않는다."""
    import datetime as dt

    api, store = _new_api()
    sn = "0123456789ABCDEFSA"
    api._remember_pending_sn(sn, f"https://barracks.sa.nexon.com/{sn}/detail")
    old = (dt.datetime.now().astimezone() - dt.timedelta(minutes=31)).isoformat(timespec="seconds")
    store.data["barracks_pending"]["at"] = old
    check("N12 31분 지난 보관값은 무시", api._pending_sn() == {}, str(api._pending_sn()))
    check("N12 31분 지난 값은 삭제", "barracks_pending" not in store.data, str(store.data.get("barracks_pending")))

    api._remember_pending_sn(sn, f"https://barracks.sa.nexon.com/{sn}/detail")
    fresh = store.data["barracks_pending"]["at"]
    check("N12 방금 보관한 값은 유효", api._pending_sn().get("sn") == sn, str(fresh))
    check("N12 보관 유효기간 30분 상수", getattr(api, "PENDING_SN_TTL", 0) == 30 * 60,
          str(getattr(api, "PENDING_SN_TTL", None)))

    # 가입 시도가 실패하면 보관값을 지운다
    class FailingAccount:
        _serializable = False

        def sign_up(self, email, password, keep=None):
            raise ValueError("이미 가입된 이메일입니다")

    api.account = FailingAccount()  # type: ignore[assignment]
    api.search_user = lambda nick, api_key=None: {"ok": True, "found": True,
                                                  "user": {"name": nick}}  # type: ignore[assignment]
    api.fetch_barracks = lambda nickname=None, api_key=None: {  # type: ignore[assignment]
        "ok": True, "barracks": {"nickname": nickname}, "state": {}}
    failed = api.auth_signup("taken@example.com", "secret123", False, "스나이퍼01")
    check("N12 가입 실패는 실패로 돌려줌", failed.get("ok") is False, str(failed.get("message")))
    check("N12 가입 실패 후 보관값 삭제", not (store.data.get("barracks_pending") or {}).get("sn"),
          str(store.data.get("barracks_pending")))

    # 포기한 주소가 다음 가입에 붙지 않는다
    api._remember_pending_sn(sn, f"https://barracks.sa.nexon.com/{sn}/detail")
    api._clear_pending_sn()
    api.account = type("Ok", (), {"_serializable": False,
                                  "sign_up": lambda self, e, p, keep=None: {"ok": True,
                                                                            "needs_confirmation": False,
                                                                            "message": "ok"},
                                  "token": lambda self: (None, None),
                                  "client": lambda self: None})()
    api._cloud_reset_session = lambda: None  # type: ignore[assignment]
    api.cloud_first_sync = lambda kind: {"ok": True}  # type: ignore[assignment]
    ok = api.auth_signup("other@example.com", "secret123", False, "휴가중.")
    linked = (store.barracks_ids().get("휴가중.") or {}).get("sn")
    check("N12 포기한 주소는 다음 가입에 연결 안 됨", ok.get("ok") is True and linked != sn, str(linked))

    # 보관 주소의 닉네임을 읽을 수 있으면(403 아님) 같은 닉네임일 때만 연결
    class OwnerResolver:
        def __init__(self, owner: str) -> None:
            self.owner = owner
            self.links: list[tuple[str, str]] = []
            self.blocked = False

        def lookup_sn(self, sn_):
            return {"ok": True, "sn": sn_, "nickname": self.owner}

        def link(self, nick, sn_):
            self.links.append((nick, sn_))
            return {"ok": True}

        def remember_url(self, url, nick=""):
            return {}

        def get(self, nick):
            return {}

    owner = OwnerResolver("다른사람")
    api._barracks_resolver = lambda: owner  # type: ignore[assignment]
    api.search_user = lambda nick, api_key=None: {"ok": True, "found": True,
                                                  "user": {"name": nick}}  # type: ignore[assignment]
    api._remember_pending_sn(sn, f"https://barracks.sa.nexon.com/{sn}/detail")
    res = api.connect_nickname("휴가중.")
    check("N12 주인이 다른 주소는 연결하지 않음", res.get("ok") is True and owner.links == [],
          str(owner.links))
    check("N12 주인이 다른 주소는 보관값도 정리", not (store.data.get("barracks_pending") or {}).get("sn"),
          str(store.data.get("barracks_pending")))
    check("N12 연결 거절을 응답에 남김", bool(res.get("pending_skipped")),
          str({k: res.get(k) for k in ("ok", "pending_skipped", "message")}))

    # 주소를 직접 준 가입이 끝나면 보관값도 정리된다
    api._barracks_resolver = lambda: OwnerResolver("휴가중.")  # type: ignore[assignment]
    api._remember_pending_sn(sn, f"https://barracks.sa.nexon.com/{sn}/detail")
    done = api.connect_nickname(f"https://barracks.sa.nexon.com/{sn}/detail")
    check("N12 주소를 직접 연결하면 보관값 정리", done.get("ok") is True
          and not (store.data.get("barracks_pending") or {}).get("sn"),
          str(store.data.get("barracks_pending")))

    same = OwnerResolver("휴가중.")
    api._barracks_resolver = lambda: same  # type: ignore[assignment]
    api._remember_pending_sn(sn, f"https://barracks.sa.nexon.com/{sn}/detail")
    res2 = api.connect_nickname("휴가중.")
    check("N12 주인이 같으면 연결", res2.get("ok") is True and same.links == [("휴가중.", sn)],
          str(same.links))

    bridge = (ROOT / "ui" / "bridge.js").read_text(encoding="utf-8")
    check("N12 가입 탭을 떠나면 보관값 정리 호출", "call('clear_pending_barracks')" in bridge)


# ---------------------------------------------------------------- N13 (v2.2.9 점검 · 수정 4)
def test_v229_n13_signup_validation_order() -> None:
    """이메일·비밀번호를 먼저 검증하고, 넥슨 오류를 '닉네임 틀림'으로 돌려주지 않는다."""
    api, store = _new_api()
    searched: list[str] = []
    signed: list[str] = []

    class FakeAccount:
        _serializable = False

        def sign_up(self, email, password, keep=None):
            signed.append(email)
            return {"ok": True, "needs_confirmation": False, "message": "완료"}

        def token(self):
            return None, None

        def client(self):
            return None

    api.account = FakeAccount()  # type: ignore[assignment]
    api._cloud_reset_session = lambda: None  # type: ignore[assignment]
    api.cloud_first_sync = lambda kind: {"ok": True}  # type: ignore[assignment]
    api.fetch_barracks = lambda nickname=None, api_key=None: {  # type: ignore[assignment]
        "ok": True, "barracks": {"nickname": nickname}, "state": {}}

    def search(nick, api_key=None):
        searched.append(nick)
        return {"ok": True, "found": True, "user": {"name": nick}}

    api.search_user = search  # type: ignore[assignment]

    bad_email = api.auth_signup("not-an-email", "secret123", False, "스나이퍼01")
    check("N13 잘못된 이메일은 먼저 거절", bad_email.get("ok") is False, str(bad_email.get("message")))
    check("N13 잘못된 이메일이면 넥슨 호출 0회", searched == [], str(searched))
    check("N13 이메일 오류는 need_nick=False", bad_email.get("need_nick") is False,
          str({k: bad_email.get(k) for k in ("ok", "need_nick", "field", "message")}))
    check("N13 이메일 칸을 알려 줌", bad_email.get("field") == "email",
          str(bad_email.get("field")))

    bad_pw = api.auth_signup("new@example.com", "123", False, "스나이퍼01")
    check("N13 짧은 비밀번호는 먼저 거절", bad_pw.get("ok") is False and searched == [],
          f"{bad_pw.get('message')} {searched}")
    check("N13 비밀번호 오류는 need_nick=False", bad_pw.get("need_nick") is False
          and bad_pw.get("field") == "password",
          str({k: bad_pw.get(k) for k in ("ok", "need_nick", "field", "message")}))

    api.search_user = lambda nick, api_key=None: {"ok": False, "message": "넥슨 API 한도 초과",
                                                  "quota": True}  # type: ignore[assignment]
    net = api.auth_signup("new@example.com", "secret123", False, "스나이퍼01")
    check("N13 넥슨 오류는 가입 실패로", net.get("ok") is False, str(net.get("message")))
    check("N13 넥슨 오류에 need_nick=False", net.get("need_nick") is False,
          str({k: net.get(k) for k in ("ok", "need_nick", "not_found", "nick_check_failed")}))
    check("N13 넥슨 오류를 닉네임 오류로 표시하지 않음", net.get("not_found") is not True
          and net.get("nick_check_failed") is True,
          str({k: net.get(k) for k in ("ok", "need_nick", "not_found", "nick_check_failed")}))
    check("N13 넥슨 오류면 가입 안 됨", signed == [], str(signed))

    api.search_user = lambda nick, api_key=None: {"ok": True, "found": False,  # type: ignore[assignment]
                                                  "message": "없음"}
    missing = api.auth_signup("new@example.com", "secret123", False, "없는닉")
    check("N13 없는 닉네임은 need_nick=True", missing.get("need_nick") is True
          and missing.get("not_found") is True,
          str({k: missing.get(k) for k in ("ok", "need_nick", "not_found", "message")}))

    api.search_user = search  # type: ignore[assignment]
    good = api.auth_signup("new@example.com", "secret123", False, "스나이퍼01")
    check("N13 정상 가입", good.get("ok") is True and signed == ["new@example.com"],
          str(good.get("message")))

    bridge = (ROOT / "ui" / "bridge.js").read_text(encoding="utf-8")
    check("N13 화면도 이메일 형식 검사", "이메일 주소를 확인해 주세요" in bridge)
    check("N13 화면도 비밀번호 길이 검사", "비밀번호는 6자 이상으로 정해 주세요" in bridge
          and "length < 6" in bridge)
    check("N13 넥슨 오류는 다른 안내", "nick_check_failed" in bridge)

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    check("N13 README 본인 확인 한계 메모", "계정 소유자 본인 확인" in readme
          and "닉네임 존재 여부" in readme)


# ---------------------------------------------------------------- N14 (v2.2.9 점검 · 수정 2 화면)
def test_v229_n14_map_checked_badge() -> None:
    """맵 패널이 '확인 m판 / 50판'을 보여 준다 — 상세를 못 읽은 판을 숨기지 않는다."""
    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    check("N14 확인 판수 배지", "checked_games" in html and "total_games" in html and "확인" in html)
    check("N14 확인 m판 / 50판 규칙", "확인 ${ppChecked}판 / ${ppTotal}판" in html, "")
    check("N14 팀이면 선수당 기준 표기", "'선수당 '" in html, "")
    check("N14 자료 모으는 중 문구", "자료 모으는 중" in html, "")
    check("N14 배지를 패널 머리에", "${own}${recent}${seen}" in html, "")


# ---------------------------------------------------------------- N15 (대기실 맵 인당 10판)
def test_v229_n15_map_detail_per_player() -> None:
    """5인 콜드 캐시 — 인당 15판씩 최대 75콜을 라운드 로빈으로 나눈다."""
    from app import api as api_mod

    api, _store = _new_api()
    check("N15 인당 상한 15판 상수", getattr(api_mod, "MB_MAP_PER_PLAYER", None) == 15,
          str(getattr(api_mod, "MB_MAP_PER_PLAYER", None)))
    check("N15 상세 상한 75 (5인 × 15판)", api_mod.MB_MAP_DETAIL_MAX == 75,
          str(api_mod.MB_MAP_DETAIL_MAX))
    check("N15 상한이 인당 상한 × 자리수",
          api_mod.MB_MAP_DETAIL_MAX == api_mod.MB_MAP_PER_PLAYER * api_mod.MB_SLOTS,
          str(api_mod.MB_MAP_DETAIL_MAX))
    check("N15 최근 경기 조회 깊이가 대상 판수",
          api_mod.MB_MAP_LOOKBACK == 50, str(api_mod.MB_MAP_LOOKBACK))

    names = ["가람", "나래", "다온", "라온", "마루"]
    fake = _FairMapFake(rows=20)
    out = api._mb_map_rows_live(names, budget=120.0, client=fake)
    check("N15 5인 콜드 캐시에서 상세 75콜", fake.detail_calls == 75, str(fake.detail_calls))
    check("N15 인당 15판씩 배분", sorted(fake.per_player.values()) == [15] * 5, str(fake.per_player))
    check("N15 카드마다 상세 15콜", [int(r.get("detail_calls") or 0) for r in out] == [15] * 5,
          str([r.get("detail_calls") for r in out]))
    check("N15 확인 15/20", all(int(r.get("checked_games") or 0) == 15
                               and int(r.get("total_games") or 0) == 20 for r in out),
          str([(r.get("checked_games"), r.get("total_games")) for r in out]))
    check("N15 라운드 로빈 순서", fake.order == names * 15, str(fake.order[:12]))


# ---------------------------------------------------------------- N16 (맵 예산)
def test_v229_n16_map_budget_for_fifty() -> None:
    """예산은 75콜 + 목록 15콜을 직접 API(0.13초)·프록시(0.03초) 모두에서 담는다."""
    from app import api as api_mod

    api, _store = _new_api()
    direct = api._mb_map_budget(5, interval=0.13)
    check("N16 직접 API 예산이 90콜을 담음", direct >= 0.13 * 90, str(direct))
    check("N16 응답 지연 여유까지 더함", direct > 0.13 * 90, str(direct))
    check("N16 예산 상한 안", direct <= api_mod.MB_MAP_BUDGET + 1e-6, str(direct))
    check("N16 상한이 15초 이상", api_mod.MB_MAP_BUDGET >= 15.0, str(api_mod.MB_MAP_BUDGET))
    check("N16 상한에도 한계가 있음", api_mod.MB_MAP_BUDGET <= 30.0, str(api_mod.MB_MAP_BUDGET))
    proxy = api._mb_map_budget(5, interval=0.03)
    check("N16 프록시 예산이 90콜을 담음", proxy >= 0.03 * 90, str(proxy))
    check("N16 프록시 예산은 여전히 하한 위", proxy >= api_mod.MB_MAP_BUDGET_FLOOR, str(proxy))
    single = api._mb_map_budget(1, interval=0.13)
    check("N16 한 명일 때 예산이 더 짧음", single < direct, f"{single} {direct}")
    check("N16 한 명 예산은 인당 상한까지만", single >= 0.13 * (3 + api_mod.MB_MAP_PER_PLAYER),
          str(single))


# ---------------------------------------------------------------- N17 (F8 보드 먼저 · 맵은 뒤에서)
class _FakeWindow:
    """evaluate_js 만 기록하는 가짜 pywebview 창."""

    def __init__(self) -> None:
        self.js: list[str] = []
        self._lock = threading.Lock()
        self.board_shown = 0

    def evaluate_js(self, js: str) -> None:
        with self._lock:
            self.js.append(js)
            if "showF8Board" in js:
                self.board_shown += 1

    def calls(self, needle: str) -> list[str]:
        with self._lock:
            return [js for js in self.js if needle in js]


def _scout_ok(client, names, map_name="", **kwargs):
    return {"ok": True,
            "raw": [{"name": n, "solo_stats": {"games": 5, "win": 50.0, "kd": 55.0},
                     "party_stats": {}, "weapon": "sniper"} for n in names],
            "rows": [], "message": "ok"}


def test_v229_n17_f8_board_first() -> None:
    """F8 보드는 맵 계산 전에 먼저 뜨고, 맵 패널은 백그라운드 updateMaps 로 채운다."""
    from app import scouting

    api, store = _new_api()
    store.barracks_cache().clear()
    win = _FakeWindow()
    api.attach(win)  # type: ignore[arg-type]
    api._client = lambda *a, **k: _MapFake()  # type: ignore[assignment]
    order: list[int] = []
    seen: dict[str, object] = {}

    def fake_maps(players, me, cancel=None):
        order.append(win.board_shown)
        seen["names"] = [p.get("name") for p in players]
        seen["cancel"] = cancel
        return {"picks": [{"map": "지하철", "games": 6, "win": 61.0, "kd": 57.1}],
                "bans": [{"map": "프로방스", "games": 5, "win": 22.0, "kd": 44.1}],
                "basis": "team", "recent": True, "owners": 3,
                "checked_games": 42, "total_games": 50}

    original_maps = api._mb_maps_from_players
    api._mb_maps_from_players = fake_maps  # type: ignore[assignment]
    original = scouting.quick_scout
    try:
        scouting.quick_scout = _scout_ok  # type: ignore[assignment]
        api._f8_publish({"ok": True, "screen": "lobby", "label": "파티랭크 대기실",
                         "names": ["가람", "나래", "다온"], "path": ""})
        first = win.calls("showF8Board")
        check("N17 보드를 먼저 띄움", len(first) == 1, str(len(first)))
        check("N17 첫 보드는 맵 대기 상태", bool(first) and '"basis": "pending"' in first[0],
              first[0][-200:] if first else "")
        check("N17 맵 계산 전에 보드가 이미 떠 있음", order == [1], str(order))
        check("N17 취소 이벤트를 백그라운드에 전달", seen.get("cancel") is not None,
              str(seen.get("cancel")))
        thread = api._f8_map_thread
        check("N17 데몬 스레드로 실행", thread is not None and thread.daemon is True, str(thread))
        if thread is not None:
            thread.join(10)
        updates = win.calls("updateMaps")
        check("N17 백그라운드가 updateMaps 로 채움", len(updates) == 1, str(len(updates)))
        token = int((api._f8_board or {}).get("token") or 0)
        check("N17 updateMaps 에 맵·토큰", bool(updates) and "지하철" in updates[0]
              and f", {token})" in updates[0], updates[0][:160] if updates else "")
        board = api._f8_board or {}
        check("N17 보드 상태도 갱신",
              ((board.get("maps") or {}).get("picks") or [{}])[0].get("map") == "지하철",
              str((board.get("maps") or {}).get("picks")))
        check("N17 선수 카드는 그대로", [c.get("name") for c in (board.get("players") or [])]
              == ["가람", "나래", "다온"], str([c.get("name") for c in (board.get("players") or [])]))
        check("N17 조회한 선수 목록", seen.get("names") == ["가람", "나래", "다온"],
              str(seen.get("names")))

        # 2) 실제 _mb_maps_from_players 로도 같은 흐름이 도는지 (가짜 클라이언트 · 경기 6판씩)
        api._mb_maps_from_players = original_maps  # type: ignore[assignment]
        win2 = _FakeWindow()
        api.attach(win2)  # type: ignore[arg-type]
        api._f8_publish({"ok": True, "screen": "lobby", "label": "파티랭크 대기실",
                         "names": ["가람", "나래"], "path": ""})
        real_thread = api._f8_map_thread
        if real_thread is not None:
            real_thread.join(20)
        real_ups = win2.calls("updateMaps")
        check("N17 실제 계산도 updateMaps 로 채움", len(real_ups) == 1
              and '"basis": "team"' in real_ups[0], real_ups[0][:200] if real_ups else "")
        real_board = api._f8_board or {}
        check("N17 실제 맵이 보드에", bool((real_board.get("maps") or {}).get("picks")),
              str((real_board.get("maps") or {}).get("picks")))
        check("N17 실제 확인 판수", int((real_board.get("maps") or {}).get("checked_games") or 0) == 30
              and int((real_board.get("maps") or {}).get("total_games") or 0) == 30,
              str({k: (real_board.get("maps") or {}).get(k)
                   for k in ("checked_games", "total_games", "owners")}))

        before = len(api._f8_map_threads)
        top = ["레드1", "레드2", "레드3", "레드4", "레드5"]
        bottom = ["블루1", "블루2", "블루3", "블루4", "블루5"]
        api._f8_publish({"ok": True, "screen": "match10", "label": "10인 매치", "path": "",
                         "top": top, "bottom": bottom, "names": top + bottom})
        check("N17 10인 매치는 맵 백그라운드를 안 띄움", len(api._f8_map_threads) == before,
              str(len(api._f8_map_threads) - before))
    finally:
        scouting.quick_scout = original  # type: ignore[assignment]
        api.attach(None)  # type: ignore[arg-type]


# ---------------------------------------------------------------- N18 (레이스 · 취소)
def test_v229_n18_stale_maps_dropped() -> None:
    """새 F8 스크린샷(새 토큰)이 오면 이전 백그라운드 맵 결과는 버린다."""
    from app import scouting

    api, store = _new_api()
    store.barracks_cache().clear()
    win = _FakeWindow()
    api.attach(win)  # type: ignore[arg-type]
    api._client = lambda *a, **k: _MapFake()  # type: ignore[assignment]
    gate = threading.Event()
    started: list[int] = []

    def slow_maps(players, me, cancel=None):
        started.append(1)
        who = str((players[0] or {}).get("name") or "?")
        gate.wait(5.0)
        return {"picks": [{"map": f"맵-{who}", "games": 6, "win": 61.0}], "bans": [],
                "basis": "team", "recent": True}

    api._mb_maps_from_players = slow_maps  # type: ignore[assignment]
    original = scouting.quick_scout
    try:
        scouting.quick_scout = _scout_ok  # type: ignore[assignment]
        api._f8_publish({"ok": True, "screen": "lobby", "label": "대기실 A", "path": "",
                         "names": ["가람", "나래"]})
        for _ in range(150):
            if started:
                break
            time.sleep(0.02)
        check("N18 첫 백그라운드 시작", bool(started), str(started))
        token_a = int((api._f8_board or {}).get("token") or 0)
        cancel_a = api._f8_map_cancel
        api._f8_publish({"ok": True, "screen": "lobby", "label": "대기실 B", "path": "",
                         "names": ["다온", "라온"]})
        token_b = int((api._f8_board or {}).get("token") or 0)
        check("N18 새 보드에 새 토큰", token_b > token_a, f"{token_a} → {token_b}")
        check("N18 이전 백그라운드에 취소 요청", cancel_a is not None and cancel_a.is_set(),
              str(cancel_a))
        gate.set()
        for thread in list(api._f8_map_threads):
            thread.join(10)
        updates = win.calls("updateMaps")
        check("N18 살아 있는 보드만 한 번 갱신", len(updates) == 1 and f", {token_b})" in updates[0]
              and "맵-다온" in updates[0] and "맵-가람" not in updates[0],
              str([js[-60:] for js in updates]))
        dropped = api._apply_f8_maps(token_a, {"picks": [{"map": "올드타운"}], "bans": []})
        check("N18 토큰이 다른 결과는 무시", dropped is False
              and len(win.calls("updateMaps")) == 1, str(dropped))
        check("N18 새 보드 결과만 남음",
              ((api._f8_board or {}).get("maps") or {}).get("picks", [{}])[0].get("map") == "맵-다온",
              str((api._f8_board or {}).get("maps")))
    finally:
        scouting.quick_scout = original  # type: ignore[assignment]
        api.attach(None)  # type: ignore[arg-type]


# ---------------------------------------------------------------- N19 (pending 화면)
def test_v229_n19_pending_maps_ui() -> None:
    """'맵 불러오는 중' 표시 → updateMaps 로 패널만 갱신 (오래된 토큰 무시)."""
    from playwright.sync_api import sync_playwright

    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    bridge = (ROOT / "ui" / "bridge.js").read_text(encoding="utf-8")
    check("N19 맵 로딩 문구", "맵 불러오는 중" in html)
    check("N19 updateMaps 훅", "AL.updateMaps = function (maps, token)" in html)
    check("N19 토큰 비교", "d.token" in html and "!== String(token)" in html)
    check("N19 bridge pending 판정", "AL.f8MapsPending" in bridge and "basis === 'pending'" in bridge)

    state = build_state()
    state["digest"]["show"] = False
    state["onboarding"] = {"needed": False}
    state["account"] = {**(state.get("account") or {}), "signed_in": True, "email": "t@example.com"}
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1440, "height": 880})
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.add_init_script(mock_js(state))
        page.goto((ROOT / "ui" / "index.html").as_uri())
        page.wait_for_selector("#app-splash", state="hidden", timeout=20000)
        page.wait_for_timeout(700)
        page.evaluate("""()=>{AL.showMatchBoard('lobby', {mode:'lobby', token:7,
            at:'2026-12-03T06:20:00', source:'f8',
            players:[{name:'가람', team:'ours', slot:0,
                      solo:{games:5, win:50, kd:55, rp:3100, tier:'그랜드마스터 II'}},
                     {name:'나래', team:'ours', slot:1,
                      solo:{games:4, win:45, kd:51, rp:3000, tier:'그랜드마스터 III'}}],
            teams:{ours:{label:'대기실 5인', players:[]}, theirs:{players:[]}},
            maps:{picks:[], bans:[], basis:'pending', owners:2}}, 'f8');}""")
        pending = page.inner_text("#mb-lobby")
        check("N19 대기 중 문구 표시", "맵 불러오는 중" in pending, pending[:160])
        page.evaluate("""()=>AL.updateMaps({picks:[{map:'지하철',games:6,win:61.0,kd:57.1}],
            bans:[{map:'프로방스',games:5,win:22.0,kd:44.1}], basis:'team', recent:true,
            checked_games:42, total_games:50, owners:1,
            per_player:{checked:42,total:50,players:1}}, 7)""")
        filled = page.inner_text("#mb-lobby")
        check("N19 맵이 패널에 채워짐", "지하철" in filled and "프로방스" in filled, filled[:160])
        check("N19 '확인 42판 / 50판' 배지", "확인 42판 / 50판" in filled, filled[:240])
        check("N19 카드 체크 상태 유지", page.evaluate(
            "()=>!!document.querySelector('#mb-lobby .mb-pc')") is True)
        page.evaluate("""()=>AL.updateMaps({picks:[{map:'올드타운',games:3,win:30.0}],
            bans:[], basis:'team'}, 6)""")
        stale = page.inner_text("#mb-lobby")
        check("N19 오래된 토큰은 무시", "올드타운" not in stale and "지하철" in stale, stale[:160])
        check("N19 UI 오류 없음", not errors, str(errors[:3]))
        browser.close()


# ---------------------------------------------------------------- N20 (선수당 50판)
_MAPS25 = [f"맵{i:02d}" for i in range(25)]


class _FiftyFake:
    """선수당 최근 50판 · 30일 상세 캐시 · 25개 맵 풀(선수마다 다른 순서) 가짜 클라이언트."""

    def __init__(self, rows: int = 50, maps: int = 25) -> None:
        self.rows = int(rows)
        self.maps = int(maps)
        self.calls = 0
        self.detail_calls = 0
        self.per_player: dict[str, int] = {}
        self.order: list[str] = []
        self.limits: list[int] = []
        self.cache: dict[str, dict] = {}
        self.players: list[str] = []
        self.on_call = None

    def _idx(self, name: str) -> int:
        return self.players.index(name) if name in self.players else 0

    def resolve_ouid(self, name):
        self.calls += 1
        if name not in self.players:
            self.players.append(name)
        return f"ouid-{name}"

    def recent_matches(self, ouid, limit=10, fresh=False):
        import datetime as dt

        self.calls += 1
        self.limits.append(int(limit))
        name = str(ouid).replace("ouid-", "")
        base = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)
        return [{"match_id": f"{name}-{i}", "match_result": "1" if i % 2 else "0",
                 "kill": 10 + (i % 7), "death": 8 + (i % 5),
                 "date_match": (base - dt.timedelta(hours=i)).isoformat().replace("+00:00", "Z")}
                for i in range(min(self.rows, int(limit)))]

    def match_detail_cached(self, match_id):
        return self.cache.get(str(match_id))

    def match_detail(self, match_id):
        mid = str(match_id)
        if mid in self.cache:
            return self.cache[mid]
        self.calls += 1
        self.detail_calls += 1
        name, _, idx = mid.rpartition("-")
        self.per_player[name] = self.per_player.get(name, 0) + 1
        self.order.append(name)
        det = {"match_map": _MAPS25[(int(idx) + 5 * self._idx(name)) % self.maps],
               "match_detail": [{"user_name": name, "damage": 900}]}
        self.cache[mid] = det
        if self.on_call is not None:
            self.on_call(self)
        return det


def test_v229_n20_fifty_games_lookback() -> None:
    """5인 × 50판 콜드 — 한 번에 인당 15판, 총 75콜까지만 새로 읽는다."""
    from app import api as api_mod

    check("N20 대상 판수 50", api_mod.MB_MAP_LOOKBACK == 50, str(api_mod.MB_MAP_LOOKBACK))
    check("N20 인당 상한 15판", api_mod.MB_MAP_PER_PLAYER == 15, str(api_mod.MB_MAP_PER_PLAYER))
    check("N20 상세 상한 75", api_mod.MB_MAP_DETAIL_MAX == 75, str(api_mod.MB_MAP_DETAIL_MAX))

    api, _store = _new_api()
    names = ["가람", "나래", "다온", "라온", "마루"]
    fake = _FiftyFake(rows=50)
    out = api._mb_map_rows_live(names, budget=120.0, client=fake)
    check("N20 한 번에 새 상세 75콜", fake.detail_calls == 75, str(fake.detail_calls))
    check("N20 선수별 15콜 균등", sorted(fake.per_player.values()) == [15] * 5, str(fake.per_player))
    check("N20 경기 목록은 50판까지", set(fake.limits) == {50}, str(sorted(set(fake.limits))))
    check("N20 라운드 로빈 · 최근 경기부터", fake.order == names * 15, str(fake.order[:10]))
    check("N20 확인 15 / 50", [(int(r.get("checked_games") or 0), int(r.get("total_games") or 0))
                            for r in out] == [(15, 50)] * 5,
          str([(r.get("checked_games"), r.get("total_games")) for r in out]))
    check("N20 상세 없는 판은 '기타' 로 안 묶음", all(str(m.get("map")) != "기타"
                                          for r in out for m in (r.get("maps") or [])), "")


def test_v229_n21_resume_fill() -> None:
    """같은 5인을 이어서 조회 — 15 → 30 → 45 → 50판, 2번째 조회에 TOP3."""
    api, _store = _new_api()
    names = ["가람", "나래", "다온", "라온", "마루"]
    fake = _FiftyFake(rows=50)
    api._client = lambda *a, **k: fake  # type: ignore[assignment]
    players = [{"name": n} for n in names]
    runs: list[dict] = []
    calls: list[int] = []
    for _ in range(5):
        before = fake.detail_calls
        runs.append(api._mb_maps_from_players(players, "나야") or {})
        calls.append(fake.detail_calls - before)

    progress = [(int((m.get("per_player") or {}).get("checked") or 0),
                 int((m.get("per_player") or {}).get("total") or 0)) for m in runs]
    check("N21 이어서 15→30→45→50", progress == [(15, 50), (30, 50), (45, 50), (50, 50), (50, 50)],
          str(progress))
    check("N21 1회차는 자료 모으는 중", bool(runs[0].get("collecting"))
          and not runs[0].get("picks") and not runs[0].get("bans"), str(runs[0])[:200])
    check("N21 1회차 확인 75 / 250판", int(runs[0].get("checked_games") or 0) == 75
          and int(runs[0].get("total_games") or 0) == 250,
          str({k: runs[0].get(k) for k in ("checked_games", "total_games")}))
    check("N21 2번째 조회에 TOP3", bool(runs[1].get("picks")) and bool(runs[1].get("bans"))
          and not runs[1].get("collecting"), str(runs[1].get("picks"))[:200])
    check("N21 TOP3 는 5판 이상 맵만", all(int(m.get("games") or 0) >= 5
                                     for m in (runs[1].get("picks") or []) + (runs[1].get("bans") or [])),
          str(runs[1].get("picks")))
    check("N21 새 호출 75/75/75/25/0", calls == [75, 75, 75, 25, 0], str(calls))
    check("N21 모두 채우면 250콜", fake.detail_calls == 250, str(fake.detail_calls))
    check("N21 다 채운 뒤에도 TOP3", bool(runs[4].get("picks")) and not runs[4].get("collecting"),
          str(runs[4].get("picks"))[:160])


def test_v229_n22_cancel_stops_fill() -> None:
    """새 F8 이 들어와 취소되면 남은 상세 콜을 쓰지 않는다."""
    api, _store = _new_api()
    names = ["가람", "나래", "다온", "라온", "마루"]
    fake = _FiftyFake(rows=50)
    cancel = threading.Event()
    fake.on_call = lambda f: cancel.set() if f.detail_calls >= 7 else None
    out = api._mb_map_rows_live(names, budget=120.0, client=fake, cancel=cancel)
    check("N22 취소 뒤 남은 콜 중단", fake.detail_calls <= 12, str(fake.detail_calls))
    check("N22 취소 전에 읽은 결과는 반환", bool(out) and sum(int(r.get("checked_games") or 0)
                                                  for r in out) >= 1,
          str([(r.get("nickname"), r.get("checked_games")) for r in out]))
    fake2 = _FiftyFake(rows=50)
    cancel2 = threading.Event()
    cancel2.set()
    check("N22 이미 취소면 목록도 안 읽음", not api._mb_map_rows_live(names, budget=120.0,
                                                             client=fake2, cancel=cancel2)
          and fake2.calls == 0, str(fake2.calls))


def test_v229_n23_barracks_maps_first() -> None:
    """병영수첩 maps 가 있는 선수는 경기 상세를 읽지 않고 그 값을 우선 쓴다."""
    from app import scouting

    api, store = _new_api()
    store.barracks_cache()["가람"] = {
        "nickname": "가람", "saved_at": "2026-12-02T10:00:00",
        "maps": [{"map": "프로방스(심플)", "games": 12, "win": 66.7, "kd": 58.2},
                 {"map": "지하철", "games": 7, "win": 28.6, "kd": 44.0}]}
    fake = _FiftyFake(rows=50)
    out = api._mb_map_rows_live(["가람", "나래"], budget=120.0, client=fake)
    by = {r.get("nickname"): r for r in out}
    check("N23 병영수첩 선수는 상세 0건", "가람" not in fake.per_player, str(fake.per_player))
    check("N23 병영수첩 maps 그대로 사용", (by.get("가람") or {}).get("source") == "barracks"
          and len((by.get("가람") or {}).get("maps") or []) == 2,
          str(by.get("가람"))[:200])
    check("N23 나머지 선수는 15판까지", int((fake.per_player or {}).get("나래") or 0) == 15,
          str(fake.per_player))

    # 병영수첩 맵이 이미 있으면 F8 보드는 백그라운드를 띄우지 않는다 (상세 호출 0건)
    win = _FakeWindow()
    api.attach(win)  # type: ignore[arg-type]
    store.barracks_cache().clear()
    for n in ("가람", "나래", "다온"):
        store.barracks_cache()[n] = {
            "nickname": n, "maps": [{"map": "지하철", "games": 9, "win": 60.0, "kd": 55.0},
                                       {"map": "프로방스", "games": 6, "win": 30.0, "kd": 45.0}]}
    fake2 = _FiftyFake(rows=50)
    api._client = lambda *a, **k: fake2  # type: ignore[assignment]
    original = scouting.quick_scout
    try:
        scouting.quick_scout = _scout_ok  # type: ignore[assignment]
        api._f8_publish({"ok": True, "screen": "lobby", "label": "파티랭크 대기실",
                         "names": ["가람", "나래", "다온"], "path": ""})
    finally:
        scouting.quick_scout = original  # type: ignore[assignment]
        api.attach(None)  # type: ignore[arg-type]
    board = api._f8_board or {}
    check("N23 병영수첩 맵으로 바로 표시", bool((board.get("maps") or {}).get("picks")), str(board.get("maps"))[:200])
    check("N23 상세 호출 0건", fake2.detail_calls == 0, str(fake2.detail_calls))
    check("N23 백그라운드를 안 띄움", not [t for t in api._f8_map_threads
                                     if getattr(t, "is_alive", lambda: False)()],
          str(len(api._f8_map_threads)))
    check("N23 업데이트 푸시 없음", not win.calls("updateMaps"), str(len(win.calls("updateMaps"))))


def test_v229_n24_usage_counts_map_calls() -> None:
    """맵 집계가 실제로 낸 호출 수가 사용량 기록에 그대로 들어간다."""
    from app import api_usage

    api, _store = _new_api()
    names = ["가람", "나래", "다온", "라온", "마루"]
    fake = _FiftyFake(rows=50)
    seen: list[int] = []
    original = api_usage.bump
    api_usage.bump = lambda store_, count=1, **kw: (seen.append(int(count)), {"ok": True})[1]
    try:
        api._mb_map_rows_live(names, budget=120.0, client=fake)
    finally:
        api_usage.bump = original  # type: ignore[assignment]
    check("N24 실제 호출 수(5 id + 5 목록 + 75 상세)", bool(seen) and seen[-1] == 85,
          f"{seen} / client.calls={fake.calls}")
    check("N24 기록이 한 번", len(seen) == 1, str(len(seen)))


def test_v229_n25_map_progress_ui() -> None:
    """'자료 모으는 중 (m/50판)' · '선수당 확인 m판 / 50판' 이 화면에 그대로 나온다."""
    from playwright.sync_api import sync_playwright

    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    check("N25 자료 모으는 중 문구", "자료 모으는 중" in html)
    check("N25 확인 판수 표기", "확인 ${ppChecked}판 / ${ppTotal}판" in html)
    check("N25 선수당 표기", "'선수당 '" in html)

    state = build_state()
    state["digest"]["show"] = False
    state["onboarding"] = {"needed": False}
    state["account"] = {**(state.get("account") or {}), "signed_in": True, "email": "t@example.com"}
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1440, "height": 880})
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.add_init_script(mock_js(state))
        page.goto((ROOT / "ui" / "index.html").as_uri())
        page.wait_for_selector("#app-splash", state="hidden", timeout=20000)
        page.wait_for_timeout(700)
        page.evaluate("""()=>{AL.showMatchBoard('lobby', {mode:'lobby', token:11,
            at:'2026-12-03T06:30:00', source:'f8',
            players:[{name:'가람', team:'ours', slot:0,
                      solo:{games:5, win:50, kd:55, rp:3100, tier:'그랜드마스터 II'}}],
            teams:{ours:{label:'대기실 5인', players:[]}, theirs:{players:[]}},
            maps:{picks:[], bans:[], basis:'team', recent:true, collecting:true, owners:5,
                  checked_games:75, total_games:250,
                  per_player:{checked:15, total:50, players:5}}}, 'f8');}""")
        collecting = page.inner_text("#mb-lobby")
        check("N25 자료 모으는 중 (15/50판)", "자료 모으는 중 (15/50판)" in collecting, collecting[:200])
        check("N25 선수당 확인 15판 / 50판", "선수당 확인 15판 / 50판" in collecting, collecting[:240])
        page.evaluate("""()=>AL.updateMaps({picks:[{map:'지하철',games:6,win:61.0,kd:57.1}],
            bans:[{map:'프로방스',games:5,win:22.0,kd:44.1}], basis:'team', recent:true, owners:5,
            checked_games:150, total_games:250,
            per_player:{checked:30, total:50, players:5}}, 11)""")
        filled = page.inner_text("#mb-lobby")
        check("N25 TOP3 표시", "지하철" in filled and "프로방스" in filled, filled[:200])
        check("N25 선수당 확인 30판 / 50판", "선수당 확인 30판 / 50판" in filled, filled[:240])
        check("N25 UI 오류 없음", not errors, str(errors[:3]))
        browser.close()


# ---------------------------------------------------------------- UI
def test_v229_n8_ui_scale_and_support() -> None:
    from playwright.sync_api import sync_playwright

    state = build_state()
    state["digest"]["show"] = False
    state["onboarding"] = {"needed": False}
    state["account"] = {**(state.get("account") or {}), "signed_in": True, "email": "t@example.com"}
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1000, "height": 640})
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.add_init_script(mock_js(state))
        page.goto((ROOT / "ui" / "index.html").as_uri())
        page.wait_for_selector("#app-splash", state="hidden", timeout=20000)
        page.wait_for_timeout(900)
        zoom = page.evaluate("()=>getComputedStyle(document.documentElement).getPropertyValue('--ui').trim()")
        check("N5 좁은 창에서 비율 축소", abs(float(zoom) - 0.781) < 0.02, zoom)
        box = page.evaluate("""()=>{const b=document.body;
            return {w:innerWidth,h:innerHeight,sw:document.documentElement.scrollWidth,
                    sh:document.documentElement.scrollHeight};}""")
        check("N5 가로 넘침 없음", box["sw"] <= box["w"] + 1, str(box))
        ads = page.evaluate("""()=>{const out=[];
            const rail=document.querySelector('.ad-rail');
            if(rail){const r=rail.getBoundingClientRect(); out.push({name:'rail',w:r.width,h:r.height,right:r.right,bottom:r.bottom,vis:getComputedStyle(rail).display!=='none'});}
            const bottom=document.querySelector('.ad-bottom');
            if(bottom){const r=bottom.getBoundingClientRect(); out.push({name:'bottom',w:r.width,h:r.height,right:r.right,bottom:r.bottom,vis:getComputedStyle(bottom).display!=='none'});}
            document.querySelectorAll('.ad-bottom-slot > *').forEach((el,i)=>{const r=el.getBoundingClientRect();
              out.push({name:'bottom-'+i,w:r.width,h:r.height,right:r.right,bottom:r.bottom,vis:getComputedStyle(el).display!=='none'});});
            return out;}""")
        check("N5 광고 지면 4개 유지", len(ads) >= 4 and all(a["vis"] and a["w"] > 0 and a["h"] > 0
                                                    for a in ads), str(ads))
        check("N5 광고가 화면 안", all(a["right"] <= 1002 and a["bottom"] <= 642 for a in ads), str(ads))
        page.click("#support-btn")
        page.wait_for_timeout(250)
        calls = page.evaluate("()=>window.__CALLS.filter(c=>c[0]==='open_external')")
        check("N6 후원 버튼 → 외부 브라우저", calls and calls[-1][1] == "https://buymeacoffee.com/salabs",
              str(calls))
        page.set_viewport_size({"width": 1440, "height": 880})
        page.wait_for_timeout(350)
        zoom2 = page.evaluate("()=>getComputedStyle(document.documentElement).getPropertyValue('--ui').trim()")
        check("N5 기본 크기에서는 100%", abs(float(zoom2) - 1.0) < 0.01, zoom2)
        check("N5 UI 오류 없음", not errors, str(errors[:3]))
        browser.close()


def test_v229_n9_signup_ui() -> None:
    from playwright.sync_api import sync_playwright

    state = build_state(signed_in=False)
    state["digest"]["show"] = False
    state["onboarding"] = {"needed": False}
    state["account"] = {**(state.get("account") or {}), "signed_in": False}
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1200, "height": 750})
        page.add_init_script(mock_js(state))
        page.goto((ROOT / "ui" / "index.html").as_uri())
        page.wait_for_selector("#app-splash", state="hidden", timeout=20000)
        page.wait_for_timeout(1200)
        page.click('#auth-tabs [data-auth-tab="signup"]')
        page.wait_for_timeout(200)
        visible = page.evaluate("""()=>({nick:!document.getElementById('auth-nick-field').hidden,
            barr:!document.getElementById('auth-barracks-field').hidden})""")
        check("N1 가입 탭에 닉네임 칸", visible["nick"] is True and visible["barr"] is True, str(visible))
        page.click('#auth-tabs [data-auth-tab="login"]')
        page.wait_for_timeout(150)
        hidden = page.evaluate("()=>document.getElementById('auth-nick-field').hidden")
        check("N1 로그인 탭에서는 숨김", hidden is True)
        page.click('#auth-tabs [data-auth-tab="signup"]')
        page.wait_for_timeout(150)
        page.evaluate("""()=>{window.__SIGNUP=[]; window.pywebview.api.auth_signup=async function(...a){
            window.__SIGNUP.push(a); return {ok:true, message:'회원가입 완료', state:window.__PY_STATE};};}""")
        page.fill("#auth-email", "new@example.com")
        page.fill("#auth-password", "secret123")
        page.click("#auth-submit")
        page.wait_for_timeout(300)
        calls = page.evaluate("()=>window.__SIGNUP")
        check("N1 닉네임 없이 가입 요청 안 감", not calls, str(calls))
        page.fill("#auth-nick", "휴가중.")
        page.fill("#auth-barracks", "https://barracks.sa.nexon.com/0123456789ABCDEFSA/detail")
        page.click("#auth-submit")
        page.wait_for_timeout(400)
        calls = page.evaluate("()=>window.__SIGNUP")
        check("N1 닉네임·주소를 함께 보냄", len(calls) == 1 and calls[0][3] == "휴가중."
              and "0123456789ABCDEFSA" in str(calls[0][4]), str(calls))
        browser.close()


def main() -> int:
    for fn in (test_v229_n1_signup_nickname, test_v229_n2_single_char_names,
               test_v229_n3_barracks_403, test_v229_n4_map_panel,
               test_v229_n5_window_resize, test_v229_n6_support_button,
               test_v229_n7_api_usage, test_v229_n10_window_resize_ceiling,
               test_v229_n11_map_detail_fair, test_v229_n12_pending_barracks_ttl,
               test_v229_n13_signup_validation_order, test_v229_n14_map_checked_badge,
               test_v229_n15_map_detail_per_player, test_v229_n16_map_budget_for_fifty,
               test_v229_n17_f8_board_first, test_v229_n18_stale_maps_dropped,
               test_v229_n19_pending_maps_ui, test_v229_n20_fifty_games_lookback,
               test_v229_n21_resume_fill, test_v229_n22_cancel_stops_fill,
               test_v229_n23_barracks_maps_first, test_v229_n24_usage_counts_map_calls,
               test_v229_n25_map_progress_ui,
               test_v229_n8_ui_scale_and_support, test_v229_n9_signup_ui):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(f"{fn.__name__} 실행", False, str(exc))
    return report()


if __name__ == "__main__":
    raise SystemExit(main())

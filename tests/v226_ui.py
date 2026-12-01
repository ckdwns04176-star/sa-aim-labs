"""v2.2.6 — 대기실 5인 강한맵·약한맵 복구 + UI 3건 회귀 테스트.

* `_f8_build` 는 대부분의 대기실 5인을 **라이브 스카우팅**(랭크 요약만)으로 채운다.
  그래서 병영수첩 캐시에 맵 전적이 있는 사람이 한 명도 없으면 강한/약한 맵 패널이
  통째로 비었다.   v2.2.6 은 (1) 이름 표기가 조금 달라도 캐시를 찾고,
  (2) 그래도 맵 전적이 없으면 내 병영수첩으로 채우고 '내 기록 기준'을 남긴다.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from v2_fixtures import build_state, check, mock_js, sample_barracks  # noqa: E402

ME = "휴가중."


def _fake_row(name: str) -> dict:
    """quick_scout 이 돌려주는 raw 행 모양 — 맵 전적은 없다."""
    return {"name": name, "clan": "리드", "solo_tier": "그랜드마스터 II", "solo": 3200,
            "party_tier": "언랭크", "party": 0,
            "solo_stats": {"tier": "그랜드마스터 II", "rp": 3200, "win": 50.0, "kd": 52.0, "games": 40},
            "party_stats": {"tier": "언랭크", "rp": 0, "win": None, "kd": None, "games": 0},
            "weapon": {"key": "sniper"}, "recent5": ["W", "L", "W", "W", "L"], "games": 40}


def _make_api(cached: dict[str, dict]):
    from app.store import Store
    from app.api import Api

    tmp = Path(tempfile.mkdtemp(prefix="sa_v226_"))
    store = Store(tmp / "data.json")
    store.update_settings({"nickname": ME, "onboarded": True})
    for key, value in cached.items():
        store.barracks_cache()[key] = value
    store.save()
    api = Api(store=store)

    class _Client:
        force = False

    api._client = lambda *a, **k: _Client()  # type: ignore[assignment]
    return api


def _patch_scout():
    import app.scouting as scouting

    saved = scouting.quick_scout

    def fake(client, names, map_name="", *, depth=0, budget=0.0, on_update=None, ledger=None):
        rows = [_fake_row(str(n)) for n in names]
        return {"ok": True, "rows": rows, "raw": rows, "elapsed": 0.1, "message": "ok"}

    scouting.quick_scout = fake  # type: ignore[assignment]
    return lambda: setattr(scouting, "quick_scout", saved)


def test_v226_f8_lobby_maps() -> None:
    """대기실 5인 F8 보드에서 강한/약한 맵이 항상 나온다."""
    restore = _patch_scout()
    try:
        # 1) 내 병영수첩만 있고 팀원 4명은 라이브 조회 → 내 기록으로 맵 패널을 채운다
        api = _make_api({ME: sample_barracks(ME)})
        names = [ME, "가나다", "라마바", "사아자", "차카타"]
        board = api._f8_build({"ok": True, "screen": "lobby_party", "names": names}, live=True)["board"]
        maps = board.get("maps") or {}
        check("v2.2.6 맵: 내 병영 + 라이브 팀원 → 강한 맵 3", len(maps.get("picks") or []) == 3,
              str([m.get("map") for m in maps.get("picks") or []]))
        check("v2.2.6 맵: 내 병영 + 라이브 팀원 → 약한 맵 3", len(maps.get("bans") or []) == 3,
              str([m.get("map") for m in maps.get("bans") or []]))
        check("v2.2.6 맵: 내 기록 기준 표시", maps.get("basis") == "me" and maps.get("owner") == ME,
              f"{maps.get('basis')} / {maps.get('owner')}")
        check("v2.2.6 맵: 강한 맵 평균 승률 ≥ 약한 맵 평균 승률",
              bool(maps.get("picks")) and bool(maps.get("bans"))
              and min(m["win"] for m in maps["picks"]) >= max(m["win"] for m in maps["bans"]),
              f"{maps['picks'][:1]} / {maps['bans'][:1]}")

        # 2) 팀원 중 한 명은 캐시에 있고 OCR 표기만 다름(끝점) → 캐시 카드 + 맵 합산
        friend = sample_barracks("친구닉")
        api = _make_api({ME + ".": sample_barracks(ME + "."), "친구닉": friend})
        board = api._f8_build({"ok": True, "screen": "lobby_party",
                               "names": ["휴가중", "친구닉", "가나다", "라마바", "사아자"]}, live=True)["board"]
        first = (board.get("players") or [{}])[0]
        check("v2.2.6 맵: 끝점만 다른 OCR 이름도 병영수첩 캐시를 쓴다",
              first.get("name") == "휴가중" and first.get("source") == "cache"
              and not first.get("error"), str(first)[:120])
        maps = board.get("maps") or {}
        check("v2.2.6 맵: 팀원 2명 맵 전적 합산 표시", maps.get("owners") == 2 and maps.get("basis") == "team",
              f"{maps.get('owners')} / {maps.get('basis')}")

        # 3) 내가 대기실 5인에 없어도 내 병영수첩으로 채운다(빈 패널 방지)
        api = _make_api({ME: sample_barracks(ME)})
        board = api._f8_build({"ok": True, "screen": "lobby_party",
                               "names": ["가나다", "라마바", "사아자", "차카타", "파타하"]}, live=True)["board"]
        maps = board.get("maps") or {}
        check("v2.2.6 맵: 내가 없어도 빈 패널 대신 내 기록 사용",
              len(maps.get("picks") or []) == 3 and maps.get("basis") == "me", str(maps)[:160])

        # 4) 캐시가 아예 비면 예전처럼 빈 패널(오류 없이)
        api = _make_api({})
        board = api._f8_build({"ok": True, "screen": "lobby_party",
                               "names": ["가나다", "라마바", "사아자", "차카타", "파타하"]}, live=True)["board"]
        maps = board.get("maps") or {}
        check("v2.2.6 맵: 캐시가 없으면 빈 패널 · 오류 없음",
              (maps.get("picks") or []) == [] and (maps.get("bans") or []) == []
              and maps.get("basis") == "none", str(maps)[:120])

        # 5) 탭 경로(저장 캐시만)에서도 맵이 나온다
        api = _make_api({ME: sample_barracks(ME)})
        res = api.match_board("lobby", [ME, "가나다"], live=False)
        check("v2.2.6 맵: 탭 경로도 강한/약한 맵 3", len((res.get("maps") or {}).get("picks") or []) == 3
              and len((res.get("maps") or {}).get("bans") or []) == 3, str(res.get("maps"))[:120])
    finally:
        restore()


def test_v226_ui_opt_compact() -> None:
    """시스템 최적화 — 번개 오른쪽 제목 복원 · 카드가 화면에 맞춰 늘어나지 않음."""
    from playwright.sync_api import sync_playwright

    state = build_state()
    state["digest"]["show"] = False
    state["onboarding"] = {"needed": False}
    state["account"] = {**(state.get("account") or {}), "signed_in": True}
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 880})
            errors: list[str] = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.add_init_script(mock_js(state))
            page.goto((ROOT / "ui" / "index.html").as_uri())
            page.wait_for_selector("#app-splash", state="hidden", timeout=30000)
            page.wait_for_timeout(600)
            page.evaluate("()=>document.querySelectorAll('.mask').forEach(m=>m.classList.remove('show'))")
            page.evaluate("""()=>{document.querySelectorAll('.screen').forEach(s=>{s.hidden=(s.id!=='s-utils')});
              if(window.AL&&AL.onScreen) AL.onScreen('utils');
              if(window.renderUtils) renderUtils();
              if(window.showUtilTab) showUtilTab('system');}""")
            page.wait_for_timeout(500)
            info = page.evaluate("""()=>{const card=document.querySelector('#s-utils .util-card.nv');
              const ic=card.querySelector('.util-ic').getBoundingClientRect();
              const ti=card.querySelector('.card-title').getBoundingClientRect();
              const pane=document.getElementById('util-pane-system').getBoundingClientRect();
              const cols=[...document.querySelectorAll('#util-pane-system .util-col')]
                .map(c=>Math.round(c.getBoundingClientRect().height));
              const cards=[...document.querySelectorAll('#util-pane-system .util-card')]
                .map(e=>Math.round(e.getBoundingClientRect().height));
              return {card:Math.round(card.getBoundingClientRect().height),
                      titleRightOfIcon: ti.left >= ic.right - 2,
                      title:card.querySelector('.card-title').textContent.trim(),
                      cards, cols, pane:Math.round(pane.height),
                      apply:card.querySelectorAll('[data-apply]').length,
                      restore:!!card.querySelector('#nv-restore')};}""")
            check("v2.2.6 UI: 번개 아이콘 오른쪽에 '그래픽 최적화' 제목",
                  info["titleRightOfIcon"] and info["title"] == "그래픽 최적화", str(info)[:140])
            check("v2.2.6 UI: 그래픽 카드는 콤팩트 높이(≤120px)", info["card"] <= 120, str(info["card"]))
            check("v2.2.6 UI: 적용 1개 · 기본값 복구 유지", info["apply"] == 1 and info["restore"])
            check("v2.2.6 UI: 카드가 화면 높이를 억지로 채우지 않는다",
                  max(info["cols"]) < info["pane"] - 60, f"cols {info['cols']} / pane {info['pane']}")
            check("v2.2.6 UI: 최적화 화면 오류 없음", not errors, str(errors[:2]))
        finally:
            browser.close()


SCOUT_ROWS = [
    {"name": "상대에이스", "clan": "언더독", "solo": 3610, "solo_tier": "별레전드", "party": 3400,
     "party_tier": "그랜드마스터 III",
     "solo_stats": {"tier": "별레전드", "rp": 3610, "win": 57.1, "kd": 61.2, "games": 33},
     "party_stats": {"tier": "그랜드마스터 III", "rp": 3400, "win": 48.3, "kd": 55.0, "games": 12},
     "weapon": {"key": "sniper", "label": "스나", "estimate": "추정 스나", "sniper_kd": 63.1, "assault_kd": 44.2},
     "games": 33, "threat": 88, "threat_label": "위협",
     "form": {"games": 33, "streak": 3}, "style": {"label": "돌격형", "emoji": "⚔️", "desc": ""}},
    {"name": "상대스나", "clan": "-", "solo": 3240, "solo_tier": "그랜드마스터 II", "party": 0,
     "party_tier": "언랭크",
     "solo_stats": {"tier": "그랜드마스터 II", "rp": 3240, "win": 44.0, "kd": 52.9, "games": 25},
     "party_stats": {"tier": "언랭크", "rp": 0, "win": None, "kd": None, "games": 0},
     "weapon": {"key": "rifle", "label": "라플", "estimate": "추정 라플", "sniper_kd": 41.0, "assault_kd": 56.0},
     "games": 25, "threat": 64, "threat_label": "경계", "form": {"games": 25, "streak": 0}, "style": None},
    {"name": "상대라플", "clan": "언더독", "solo": 3010, "solo_tier": "그랜드마스터 I", "party": 3155,
     "party_tier": "그랜드마스터 I",
     "solo_stats": {"tier": "그랜드마스터 I", "rp": 3010, "win": 47.6, "kd": 50.4, "games": 41},
     "party_stats": {"tier": "그랜드마스터 I", "rp": 3155, "win": 45.2, "kd": 53.8, "games": 31},
     "weapon": {"key": "rifle", "label": "라플", "estimate": "추정 라플", "sniper_kd": 39.8, "assault_kd": 58.4},
     "games": 41, "threat": 61, "threat_label": "경계", "form": {"games": 41, "streak": 0}, "style": None},
    {"name": "연막장인", "clan": "언더독", "solo": 2870, "solo_tier": "마스터 III", "party": 3005,
     "party_tier": "마스터 III",
     "solo_stats": {"tier": "마스터 III", "rp": 2870, "win": 51.9, "kd": 48.2, "games": 38},
     "party_stats": {"tier": "마스터 III", "rp": 3005, "win": 50.0, "kd": 51.7, "games": 22},
     "weapon": {"key": "rifle", "label": "라플", "estimate": "추정 라플", "sniper_kd": 37.2, "assault_kd": 52.9},
     "games": 38, "threat": 58, "threat_label": "경계", "form": {"games": 38, "streak": 0}, "style": None},
    {"name": "헤드샷장인", "clan": "언더독", "solo": 3450, "solo_tier": "그랜드마스터 III", "party": 3502,
     "party_tier": "그랜드마스터 II",
     "solo_stats": {"tier": "그랜드마스터 III", "rp": 3450, "win": 54.4, "kd": 59.8, "games": 29},
     "party_stats": {"tier": "그랜드마스터 II", "rp": 3502, "win": 56.1, "kd": 61.5, "games": 35},
     "weapon": {"key": "sniper", "label": "스나", "estimate": "추정 스나", "sniper_kd": 61.9, "assault_kd": 47.1},
     "games": 29, "threat": 79, "threat_label": "위협",
     "form": {"games": 29, "streak": 2}, "style": {"label": "돌격형", "emoji": "⚔️", "desc": ""}},
]

BAL_MEMBERS = [{"name": f"후보{i:02d}", "solo": 2800 + i * 30, "weapon": "sniper" if i % 3 == 0 else "rifle"}
               for i in range(1, 17)]


def _summary(rows):
    out = [{"name": r["name"], "rp": r["solo"], "power": 70, "role": r["weapon"], "style": "안정형",
            "style_emoji": "🛡️", "me": False, "manual": False} for r in rows]
    return {"count": len(out), "power": 70, "total": 70 * len(out),
            "snipers": len([x for x in out if x["role"] == "sniper"]), "styles": {}, "rows": out}


def test_v226_ui_scout_and_balance() -> None:
    """상대 스카우트 2줄 카드 · 내전 후보 목록 단독 스크롤 박스."""
    from playwright.sync_api import sync_playwright

    state = build_state()
    state["digest"]["show"] = False
    state["onboarding"] = {"needed": False}
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 880})
            errors: list[str] = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.add_init_script(mock_js(state))
            page.goto((ROOT / "ui" / "index.html").as_uri())
            page.wait_for_selector("#app-splash", state="hidden", timeout=30000)
            page.wait_for_timeout(600)
            page.evaluate("()=>document.querySelectorAll('.mask').forEach(m=>m.classList.remove('show'))")

            # --- 상대 스카우트 5명
            page.evaluate("""(rows)=>{const api=window.pywebview.api;
              api.scout_team=async()=>({ok:true, rows, team:{threat:71,label:'위협',
                tips:['첫 교전을 피하세요']}, message:'5/5명'});}""", SCOUT_ROWS)
            page.evaluate("()=>document.getElementById('util-scout').click()")
            page.wait_for_timeout(300)
            page.fill("#scout-nicks", "상대에이스, 상대스나, 상대라플, 연막장인, 헤드샷장인")
            page.click("#scout-run")
            page.wait_for_timeout(700)
            scout = page.evaluate("""()=>{const rows=[...document.querySelectorAll('#scout-table .scout-row:not(.hd)')];
              return {n:rows.length,
                twoLine:rows.every(r=>{const t=r.querySelector('.sr-top'),b=r.querySelector('.sr-bot');
                  return !!t&&!!b&&b.getBoundingClientRect().top>=t.getBoundingClientRect().bottom-1;}),
                heights:rows.map(r=>Math.round(r.getBoundingClientRect().height)),
                trunc:rows.filter(r=>{const bot=r.querySelector('.sr-bot');
                  return bot&&[...bot.querySelectorAll('i')].some(i=>i.scrollWidth>i.clientWidth+2);}).length,
                names:rows.map(r=>(r.querySelector('.sr-top b')||{}).textContent||''),
                solo:rows[0]?rows[0].querySelector('.sr-bot .mc').innerText.replace(/\\n/g,' '):''};}""")
            check("v2.2.6 UI: 스카우트 5명 카드 = 2줄(윗줄 닉네임 / 아랫줄 세부)",
                  scout["n"] == 5 and scout["twoLine"] is True, str(scout)[:160])
            check("v2.2.6 UI: 스카우트 카드 높이 약 2배(60~100px)",
                  all(60 <= h <= 100 for h in scout["heights"]), str(scout["heights"]))
            check("v2.2.6 UI: 세부사항이 잘리지 않는다", scout["trunc"] == 0 and "승" in scout["solo"],
                  f"trunc={scout['trunc']} solo={scout['solo']}")
            page.evaluate("()=>document.getElementById('scout-mask').classList.remove('show')")

            # --- 내전 후보 16명 → 박스 안에서만 스크롤
            page.evaluate("""(data)=>{const api=window.pywebview.api;
              api.balance_candidates=async()=>({ok:true, members:data.members, coplayers:[]});
              api.balance_teams=async()=>({ok:true, available:true, a:data.a, b:data.b,
                diff:0, verdict:'완전 균형', size:5, pool:16,
                note:'5 : 5 · 평균 실전 전력 차 0점 · 스나 A 2 / B 2'});}""",
                          {"members": BAL_MEMBERS, "a": _summary(BAL_MEMBERS[:5]), "b": _summary(BAL_MEMBERS[5:10])})
            page.evaluate("()=>document.getElementById('util-balance').click()")
            page.wait_for_timeout(700)
            bal = page.evaluate("""()=>{const box=document.querySelector('#balance-mask .bal-box');
              const list=document.getElementById('balance-members');
              const modal=document.querySelector('#balance-mask .modal').getBoundingClientRect();
              const r=box.getBoundingClientRect();
              return {box:Math.round(r.height), border:getComputedStyle(box).borderTopWidth,
                bg:getComputedStyle(box).backgroundColor,
                overflow:getComputedStyle(list).overflowY,
                scrolls:list.scrollHeight>list.clientHeight+2,
                inside:r.bottom<=modal.bottom+1 && r.top>=modal.top};}""")
            check("v2.2.6 UI: 내전 후보는 테두리 박스 안", bal["border"] != "0px" and bal["bg"] != "rgba(0, 0, 0, 0)",
                  str(bal)[:140])
            check("v2.2.6 UI: 후보 박스 안에서만 휠 스크롤", bal["overflow"] == "auto" and bal["scrolls"] is True,
                  str(bal)[:140])
            check("v2.2.6 UI: 박스가 모달 안에 들어감", bal["inside"] is True, str(bal)[:120])
            check("v2.2.6 UI: 스카우트·내전 오류 없음", not errors, str(errors[:2]))
        finally:
            browser.close()


def test_v226_ui_match5_maps() -> None:
    """대기실 5인 보드가 강한/약한 맵 3+3(내 기록 기준)을 그린다."""
    from playwright.sync_api import sync_playwright

    state = build_state()
    state["digest"]["show"] = False
    state["onboarding"] = {"needed": False}

    def card(name, i, me=False):
        return {"name": name, "me": me, "clan": "리드", "weapon": "sniper", "team": "ours", "slot": i,
                "solo": {"tier": "그랜드마스터 II", "rp": 3200 - i * 10, "win": 50.0, "kd": 52.0, "games": 40},
                "party": {"tier": "언랭크", "rp": 0, "win": None, "kd": None, "games": 0},
                "recent": ["W", "L", "W", "W", "L"], "games": 40}

    board = {"mode": "lobby", "source": "f8", "at": "2026-12-01T20:00:00",
             "message": "매치 보드 · 대기실 5인 · 5명",
             "maps": {"basis": "me", "owner": "스나이퍼01", "owners": 1, "sample": 89,
                      "picks": [{"map": "제5보급-심플", "win": 63.6, "games": 11, "kd": 49.5},
                                {"map": "듀오 릭", "win": 57.1, "games": 7, "kd": 58.2},
                                {"map": "지하철-심플", "win": 55.6, "games": 9, "kd": 55.2}],
                      "bans": [{"map": "프로방스(심플)", "win": 25.0, "games": 12, "kd": 51.0},
                               {"map": "이탈리아-폭파", "win": 33.3, "games": 6, "kd": 43.5},
                               {"map": "올드타운(심플)", "win": 37.5, "games": 8, "kd": 56.1}]},
             "players": [card("스나이퍼01", 0, me=True), card("0.1초의각", 1), card("탄피수집가", 2),
                         card("무빙샷장인", 3), card("지하철의신", 4)]}
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 880})
            errors: list[str] = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.add_init_script(mock_js(state))
            page.goto((ROOT / "ui" / "index.html").as_uri())
            page.wait_for_selector("#app-splash", state="hidden", timeout=30000)
            page.wait_for_timeout(600)
            page.evaluate("()=>document.querySelectorAll('.mask').forEach(m=>m.classList.remove('show'))")
            page.evaluate("p=>window.AL.showMatchBoard('lobby', p, 'f8')", board)
            page.wait_for_timeout(500)
            mb = page.evaluate("""()=>{const rows=[...document.querySelectorAll('#mb-lobby .mb-map-row')];
              const own=document.querySelector('#mb-lobby .mb-own');
              const maps=document.querySelector('#mb-lobby .mb-maps').getBoundingClientRect();
              return {rows:rows.length, names:rows.map(r=>(r.querySelector('.mb-mn b')||{}).textContent),
                own:own?own.textContent:'', bottom:Math.round(maps.bottom),
                vh:window.innerHeight, empty:document.querySelectorAll('#mb-lobby .mb-map-empty').length};}""")
            check("v2.2.6 UI: 대기실 5인 강한·약한 맵 6행", mb["rows"] == 6, str(mb)[:160])
            check("v2.2.6 UI: 빈 패널 없음", mb["empty"] == 0)
            check("v2.2.6 UI: '내 기록 기준' 표시", mb["own"] == "내 기록 기준", mb["own"])
            check("v2.2.6 UI: 맵 패널이 880 화면 안에 들어감", mb["bottom"] <= mb["vh"], str(mb)[:120])
            check("v2.2.6 UI: 매치 보드 오류 없음", not errors, str(errors[:2]))
        finally:
            browser.close()

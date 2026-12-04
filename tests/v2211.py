"""v2.2.11 — 구글폼으로 들어온 2건.

① 내 계정 2번째 칸에 닉네임을 적고 엔터 → 1번까지 같이 초기화 + '계정을 비웠습니다'
② 아이디(병영수첩) 조회가 길다 — 진행 표시에서 ✕ 로 중지

네트워크 없이 돈다(넥슨 대신 가짜 클라이언트 · 브리지 mock).

    LD_LIBRARY_PATH=/workspace/.pwlibs/lib \\
    PLAYWRIGHT_BROWSERS_PATH=/workspace/.pw-browsers \\
    python3 tests/v2211.py
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from v2_fixtures import build_state, check, mock_js  # noqa: E402

BAR = "#br-accounts"


# ======================================================================
# 브라우저 띄우기 — 병영수첩 화면 + 계정 칸
# ======================================================================
def _boot(page, state: dict, extra_js: str = ""):
    page.add_init_script(mock_js(state))
    if extra_js:
        page.add_init_script(extra_js)
    page.goto((ROOT / "ui" / "index.html").as_uri())
    page.wait_for_selector("#app-splash", state="hidden", timeout=20000)
    page.wait_for_timeout(650)
    page.evaluate("()=>{const m=document.getElementById('auth-mask'); if(m) m.classList.remove('show');}")
    page.evaluate("""()=>{document.querySelectorAll('.screen').forEach(s=>{s.hidden=(s.id!=='s-barracks')});
      document.querySelectorAll('.nav-item').forEach(b=>b.classList.toggle('on',b.dataset.screen==='barracks'));
      if(window.AL&&AL.onScreen) AL.onScreen('barracks');}""")
    page.wait_for_timeout(300)
    return page


def _acct(page) -> dict:
    return page.evaluate("""()=>{
      const inputs=[...document.querySelectorAll('#br-accounts input')];
      return {
        inputs: inputs.map(i=>{const r=i.getBoundingClientRect(); const s=i.closest('.acct-slot').getBoundingClientRect();
          return {v:i.value, inside:(r.left>=s.left-0.5 && r.right<=s.right+0.5 && r.top>=s.top-0.5 && r.bottom<=s.bottom+0.5)};}),
        slots: [...document.querySelectorAll('#br-accounts .acct-slot')].map(b=>b.textContent),
        calls: window.__CALLS.filter(c=>String(c[0])==='save_account'),
        state: window.__PY_STATE.accounts.items.map(r=>r.nickname),
        toast: document.getElementById('app-toast').textContent,
        errors: window.__ERRORS || [],
      };
    }""")


def _new_state() -> dict:
    state = build_state()          # 1번 스나이퍼01 · 2번 시티캣 · 3번 빈칸
    state["digest"]["show"] = False
    return state


# ======================================================================
# ① 계정 칸 — 저장소/API 단위
# ======================================================================
def test_v2211_s1_store_slot_isolation() -> None:
    from app.store import Store

    tmp = Path(tempfile.mkdtemp(prefix="sa_v2211_"))
    store = Store(tmp / "data.json")
    store.save_account(0, "첫째")
    store.save_account(1, "둘째")
    store.save_account(1, "둘째바뀜")
    state = store.accounts_state()
    check("S1 2번 칸 수정 → 1번 칸 그대로",
          [r["nickname"] for r in state["items"]] == ["첫째", "둘째바뀜", ""], str(state["items"]))
    check("S1 2번 칸 수정 → 활성 계정 유지", state["active"] == 0 and state["nickname"] == "첫째",
          f'{state["active"]} {state["nickname"]}')
    cleared = store.save_account(1, "")
    check("S1 2번 칸 비우기 → 1번 칸 그대로",
          [r["nickname"] for r in cleared["items"]] == ["첫째", "", ""], str(cleared["items"]))
    check("S1 2번 칸 비우기 → 활성은 1번", cleared["active"] == 0 and cleared["nickname"] == "첫째",
          f'{cleared["active"]} {cleared["nickname"]}')
    # 3번 칸에 넣어도 1·2번이 남아야 한다 (칸 번호 고정)
    store.save_account(2, "셋째")
    state = store.accounts_state()
    check("S1 3번 칸 등록 → 1·2번 유지",
          [r["nickname"] for r in state["items"]] == ["첫째", "", "셋째"], str(state["items"]))


def test_v2211_s2_api_save_account_index() -> None:
    from app.api import Api
    from app.store import Store

    tmp = Path(tempfile.mkdtemp(prefix="sa_v2211api_"))
    store = Store(tmp / "data.json")
    store.save_account(0, "첫째")
    store.save_account(1, "둘째")
    api = Api(store=store)
    result = api.save_account(1, "둘째새이름")
    items = [r["nickname"] for r in result["accounts"]["items"]]
    check("S2 API 2번 칸 저장 → 1번 칸 유지", items == ["첫째", "둘째새이름", ""], str(items))
    check("S2 API 저장 메시지", result.get("ok") and "계정 저장" in str(result.get("message")),
          str(result.get("message")))
    # API 는 명시적으로 빈 값을 받으면 그 칸만 비운다 (UI 는 빈 값을 보내지 않는다)
    result = api.save_account(1, "")
    items = [r["nickname"] for r in result["accounts"]["items"]]
    check("S2 API 빈 값 → 그 칸만 비움 · 1번 유지", items == ["첫째", "", ""], str(items))


# ======================================================================
# ① 계정 칸 — 화면(Playwright)
# ======================================================================
def test_v2211_u1_enter_saves_second_slot_only() -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1200, "height": 750})
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        _boot(page, _new_state())
        page.click(f'{BAR} [data-acct-edit="1"]')
        page.wait_for_timeout(150)
        page.keyboard.press("Control+a")
        page.keyboard.type("새닉네임", delay=35)
        page.keyboard.press("Enter")
        page.wait_for_timeout(700)
        got = _acct(page)
        check("U1 2번 칸 엔터 → 그 칸만 저장",
              got["calls"] == [["save_account", 1, "새닉네임"]], str(got["calls"]))
        check("U1 1번 칸 유지 (구글폼 버그)", got["state"] == ["스나이퍼01", "새닉네임", ""], str(got["state"]))
        check("U1 '계정을 비웠습니다' 없음", "비웠습니다" not in got["toast"], got["toast"])
        check("U1 오류 없음", not errors, str(errors[:2]))
        browser.close()


def test_v2211_u2_click_inside_input_keeps_text() -> None:
    """편집 중인 입력칸을 다시 누르면 예전에는 입력칸이 새로 만들어져 치던 값이 사라졌다."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1200, "height": 750})
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        _boot(page, _new_state())
        page.click(f'{BAR} [data-acct-edit="2"]')       # 3번 빈 칸
        page.wait_for_timeout(150)
        page.keyboard.type("새칸닉", delay=35)
        rect = page.evaluate("()=>{const i=document.querySelector('#br-accounts input');"
                             "const r=i.getBoundingClientRect();"
                             "return {x:r.x,y:r.y,w:r.width,h:r.height,top:(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)||{}).tagName};}")
        page.mouse.click(rect["x"] + rect["w"] / 2, rect["y"] + rect["h"] / 2)
        page.wait_for_timeout(200)
        after = page.evaluate("()=>{const i=document.querySelector('#br-accounts input'); return i? i.value : null;}")
        check("U2 입력칸 위를 누른 자리에 입력칸이 있다 (옆 칸을 덮지 않음)", rect["top"] == "INPUT", str(rect))
        check("U2 재편집으로 치던 값이 사라지지 않음", after == "새칸닉", str(after))
        page.keyboard.type("완성", delay=35)
        page.keyboard.press("Enter")
        page.wait_for_timeout(700)
        got = _acct(page)
        check("U2 한 번만 저장 · 3번 칸",
              got["calls"] == [["save_account", 2, "새칸닉완성"]], str(got["calls"]))
        check("U2 1·2번 칸 그대로", got["state"] == ["스나이퍼01", "시티캣", "새칸닉완성"], str(got["state"]))
        check("U2 오류 없음", not errors, str(errors[:2]))
        browser.close()


def test_v2211_u3_empty_value_never_saved() -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1200, "height": 750})
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        _boot(page, _new_state())
        # (1) 기존 칸을 지우고 엔터 — 예전에는 '계정을 비웠습니다'
        page.click(f'{BAR} [data-acct-edit="1"]')
        page.wait_for_timeout(150)
        page.keyboard.press("Control+a")
        page.keyboard.press("Delete")
        page.keyboard.press("Enter")
        page.wait_for_timeout(500)
        got = _acct(page)
        check("U3 지우고 엔터 → 저장 호출 없음", got["calls"] == [], str(got["calls"]))
        check("U3 1·2번 칸 그대로", got["state"] == ["스나이퍼01", "시티캣", ""], str(got["state"]))
        check("U3 안내 문구", "입력" in got["toast"], got["toast"])
        # (2) 빈 칸에 아무것도 안 쓰고 엔터
        page.click(f'{BAR} [data-acct-edit="2"]')
        page.wait_for_timeout(150)
        page.keyboard.press("Enter")
        page.wait_for_timeout(500)
        got = _acct(page)
        check("U3 빈 칸 그대로 엔터 → 저장 호출 없음", got["calls"] == [], str(got["calls"]))
        check("U3 빈 칸 그대로 엔터 → 칸 유지", got["state"] == ["스나이퍼01", "시티캣", ""], str(got["state"]))
        check("U3 오류 없음", not errors, str(errors[:2]))
        browser.close()


def test_v2211_u4_input_fits_inside_slot() -> None:
    """19px ✎ 안에 들어가 옆 칸 버튼을 덮던 레이아웃 — 입력칸이 칸 안에 있어야 한다."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1200, "height": 750})
        _boot(page, _new_state())
        page.click(f'{BAR} [data-acct-edit="1"]')
        page.wait_for_timeout(200)
        got = _acct(page)
        check("U4 입력칸이 슬롯 안에 있음 (넘침 없음)",
              bool(got["inputs"]) and all(i["inside"] for i in got["inputs"]), str(got["inputs"]))
        # 빈 칸(버튼 자체가 편집칸)도 같다
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)
        page.click(f'{BAR} [data-acct-edit="2"]')
        page.wait_for_timeout(200)
        got = _acct(page)
        check("U4 빈 칸 입력칸도 슬롯 안에 있음",
              bool(got["inputs"]) and all(i["inside"] for i in got["inputs"]), str(got["inputs"]))
        browser.close()


def test_v2211_u5_escape_and_blur() -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1200, "height": 750})
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        _boot(page, _new_state())
        page.click(f'{BAR} [data-acct-edit="2"]')
        page.wait_for_timeout(150)
        page.keyboard.type("버림", delay=30)
        page.keyboard.press("Escape")
        page.wait_for_timeout(400)
        got = _acct(page)
        check("U5 Esc → 저장하지 않음", got["calls"] == [], str(got["calls"]))
        check("U5 Esc → 칸 그대로", got["state"] == ["스나이퍼01", "시티캣", ""], str(got["state"]))
        # 밖을 누르면(blur) 값이 있으면 저장 — 원래 동작 유지
        page.click(f'{BAR} [data-acct-edit="2"]')
        page.wait_for_timeout(150)
        page.keyboard.type("블러저장", delay=30)
        page.mouse.click(600, 420)
        page.wait_for_timeout(700)
        got = _acct(page)
        check("U5 다른 곳 클릭 → 값이 있으면 저장",
              got["calls"] == [["save_account", 2, "블러저장"]], str(got["calls"]))
        check("U5 오류 없음", not errors, str(errors[:2]))
        browser.close()


def test_v2211_u6_switch_account_still_works() -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1200, "height": 750})
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        _boot(page, _new_state())
        page.click(f'{BAR} .acct-slot[data-acct="1"]')
        page.wait_for_timeout(600)
        calls = page.evaluate("()=>window.__CALLS.filter(c=>String(c[0])==='switch_account')")
        state = page.evaluate("()=>window.__PY_STATE.accounts")
        check("U6 2번 칸 클릭 → 계정 전환", calls and calls[0][1] == 1, str(calls))
        check("U6 전환 후 활성 2번", state.get("active") == 1, json.dumps(state, ensure_ascii=False))
        check("U6 오류 없음", not errors, str(errors[:2]))
        browser.close()


def test_v2211_u7_source_contract() -> None:
    bridge = (ROOT / "ui" / "bridge.js").read_text(encoding="utf-8")
    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    check("U7 편집 재진입 가드", "acctEditBusy" in bridge and "acctEdit.input.isConnected" in bridge)
    check("U7 입력칸 클릭 차단", "input.addEventListener(type, (ev) => { ev.stopPropagation(); });" in bridge)
    check("U7 빈 값 저장 금지", "if (!value) {" in bridge and "save_account(index, \"\")" in bridge)
    check("U7 갱신이 편집칸을 지우지 않음", "box.contains(acctEdit.input)) return;" in bridge)
    check("U7 진행 표시 중지 버튼", 'id="busy-cancel"' in html and "bz-cancel" in html)
    check("U7 중지 토큰 전달", "opStart(" in bridge and "cancel_task" in bridge)
    check("U7 빈 값 저장 금지 (v2.0.7 blur 계약 유지)", "try { input.blur(); }" in bridge)
    check("U7 renderAccounts(force) 유지", "function renderAccounts(st, force)" in bridge)
    # v2.2.11 — 계정 칸 비우기(✕) · 취소 예정 · 취소 뒤 상태 동기화
    check("U7 칸 비우기 버튼", "data-acct-del" in bridge and "acct-del" in html)
    check("U7 1번 칸은 삭제 버튼 없음", "const del = i >= 1" in bridge)
    check("U7 비우기는 확인창 1회", "window.confirm(" in bridge and "번 칸의 닉네임" in bridge)
    check("U7 1번 칸 비우기 차단", "index >= 1 && index < ACCT_MAX" in bridge)
    check("U7 취소 예정 10초 기억",
          "_PENDING_CANCEL_TTL = 10.0" in (ROOT / "app" / "api.py").read_text(encoding="utf-8"))
    check("U7 취소 뒤 상태 동기화", "syncAfterDiscard" in bridge and "syncStateQuietly" in bridge
          and "call('get_state')" in bridge)


# ======================================================================
# ② 조회 중지 — 백엔드
# ======================================================================
def _client(cancel=None):
    from app import nexon

    return nexon.NexonClient("", proxy="", cancel=cancel)


def test_v2211_c1_nexon_client_cancel() -> None:
    from app import nexon

    flag = {"stop": False}
    client = _client(lambda: flag["stop"])
    check("C1 처음엔 중지 아님", client.cancelled() is False)
    flag["stop"] = True
    check("C1 중지 확인", client.cancelled() is True)
    raised = None
    try:
        client._request("/suddenattack/v1/id", {"user_name": "x"})
    except Exception as exc:  # noqa: BLE001
        raised = exc
    check("C1 중지면 네트워크를 보내지 않고 Cancelled", isinstance(raised, nexon.Cancelled), type(raised).__name__)
    check("C1 Cancelled 는 NexonError 가 아니다 (기존 except 에 안 삼켜짐)",
          not issubclass(nexon.Cancelled, nexon.NexonError))
    # 경기 상세는 NexonError 를 None 으로 삼키지만, 중지는 그대로 올라와야 한다
    raised = None
    try:
        client.match_detail("m-1")
    except Exception as exc:  # noqa: BLE001
        raised = exc
    check("C1 match_detail 도 중지는 숨기지 않음", isinstance(raised, nexon.Cancelled), type(raised).__name__)
    # progress/throttle 대기에서도 멈춘다
    raised = None
    try:
        client._pace()
    except Exception as exc:  # noqa: BLE001
        raised = exc
    check("C1 _pace 에서도 중지 확인", isinstance(raised, nexon.Cancelled), type(raised).__name__)


def test_v2211_c2_task_registry() -> None:
    from app.api import Api
    from app.store import Store

    tmp = Path(tempfile.mkdtemp(prefix="sa_v2211task_"))
    api = Api(store=Store(tmp / "data.json"))
    unknown = api.cancel_task("없는토큰")
    check("C2 모르는 토큰 취소는 오류 아님", unknown.get("ok") and unknown.get("cancelled") is False, str(unknown))
    event, token = api._task_begin("t-1")
    check("C2 토큰 등록", token == "t-1" and api._task_cancels.get("t-1") is event)
    check("C2 이 스레드는 아직 중지 아님", api._task_cancelled() is False)
    done = api.cancel_task("t-1")
    check("C2 중지 호출", done.get("cancelled") is True and event.is_set(), str(done))
    check("C2 이 스레드 중지 확인", api._task_cancelled() is True)
    api._task_end(event, token)
    check("C2 끝나면 토큰 정리", "t-1" not in api._task_cancels and api._task_cancelled() is False)


def test_v2211_c3_fetch_barracks_returns_cancelled() -> None:
    """조회 도중 중지 — API 응답이 cancelled 로 돌아오고 토큰이 정리된다."""
    from app import nexon
    from app.api import Api
    from app.store import Store

    tmp = Path(tempfile.mkdtemp(prefix="sa_v2211c3_"))
    store = Store(tmp / "data.json")
    store.update_settings({"nickname": "스나이퍼01"})
    store.save_account(0, "스나이퍼01")
    api = Api(store=store)
    original = nexon.build_barracks
    seen: dict = {}

    def slow_build(client, nick, progress=None):
        seen["client"] = client
        for _ in range(60):                      # 3초까지 버틴다
            if client.cancelled():
                raise nexon.Cancelled()
            time.sleep(0.05)
        return {"nickname": nick, "stats": {}, "tier": {}, "maps": [], "matches": []}

    nexon.build_barracks = slow_build
    try:
        box: dict = {}

        def run():
            box["result"] = api.fetch_barracks("스나이퍼01", None, "tok-9")

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        for _ in range(40):
            if seen.get("client") is not None:
                break
            time.sleep(0.02)
        check("C3 조회가 client 를 만들었다", seen.get("client") is not None)
        time.sleep(0.1)
        api.cancel_task("tok-9")
        thread.join(timeout=3)
        result = box.get("result") or {}
        check("C3 응답이 cancelled", result.get("ok") is False and result.get("cancelled") is True, str(result)[:160])
        check("C3 중지 후 토큰 정리", "tok-9" not in api._task_cancels, str(list(api._task_cancels)))
        check("C3 상태를 저장하지 않음", not (store.barracks_cache() or {}).get("스나이퍼01"),
              str(list((store.barracks_cache() or {}).keys())))
    finally:
        nexon.build_barracks = original


def test_v2211_c4_fetch_barracks_no_task_still_works() -> None:
    from app import nexon
    from app.api import Api
    from app.store import Store

    tmp = Path(tempfile.mkdtemp(prefix="sa_v2211c4_"))
    store = Store(tmp / "data.json")
    store.update_settings({"nickname": "스나이퍼01"})
    api = Api(store=store)
    original = nexon.build_barracks
    nexon.build_barracks = lambda client, nick, progress=None: {
        "nickname": nick, "stats": {"games": 0}, "tier": {}, "maps": [], "matches": []}
    try:
        result = api.fetch_barracks("스나이퍼01")     # 토큰 없는 예전 호출
        check("C4 토큰 없이도 정상", result.get("ok") is True, str(result)[:120])
    finally:
        nexon.build_barracks = original


def test_v2211_c5_pending_cancel_before_task() -> None:
    """✕ 가 조회 시작보다 먼저 온 경우 — 그 토큰의 조회는 넥슨 호출 0회로 취소된다."""
    from app import nexon
    from app.api import Api
    from app.store import Store

    tmp = Path(tempfile.mkdtemp(prefix="sa_v2211c5_"))
    store = Store(tmp / "data.json")
    store.update_settings({"nickname": "스나이퍼01"})
    api = Api(store=store)
    pre = api.cancel_task("tok-early")
    check("C5 빈 토큰 취소 → '취소 예정'으로 기억",
          pre.get("ok") is True and pre.get("cancelled") is False and pre.get("pending") is True, str(pre))
    check("C5 취소 예정 목록에 토큰", "tok-early" in api._pending_cancels, str(list(api._pending_cancels)))
    called = {"client": 0, "build": 0}
    original_build = nexon.build_barracks
    original_client = api._client

    def _fake_client(*_a, **_k):
        called["client"] += 1
        raise AssertionError("취소 예정인 조회는 클라이언트를 만들지 않는다")

    def _fake_build(*_a, **_k):
        called["build"] += 1
        return {"nickname": "스나이퍼01", "stats": {}, "tier": {}, "maps": [], "matches": []}

    api._client = _fake_client          # type: ignore[method-assign]
    nexon.build_barracks = _fake_build
    try:
        result = api.fetch_barracks("스나이퍼01", None, "tok-early")
    finally:
        api._client = original_client   # type: ignore[method-assign]
        nexon.build_barracks = original_build
    check("C5 취소로 시작 — cancelled 응답",
          result.get("ok") is False and result.get("cancelled") is True, str(result)[:160])
    check("C5 넥슨 호출 0회 (client·build 둘 다 안 부름)",
          called["client"] == 0 and called["build"] == 0, str(called))
    check("C5 취소 예정·진행 토큰 모두 정리",
          "tok-early" not in api._pending_cancels and "tok-early" not in api._task_cancels,
          str((list(api._pending_cancels), list(api._task_cancels))))
    check("C5 중지 상태도 초기화", api._task_cancelled() is False)
    check("C5 저장하지 않음", not (store.barracks_cache() or {}).get("스나이퍼01"),
          str(list((store.barracks_cache() or {}).keys())))


def test_v2211_c6_pending_cancel_expires() -> None:
    """10초가 지난 '취소 예정'은 버려진다 — 오래된 ✕ 가 다음 조회를 막지 않는다."""
    from app import nexon
    from app.api import Api
    from app.store import Store

    tmp = Path(tempfile.mkdtemp(prefix="sa_v2211c6_"))
    store = Store(tmp / "data.json")
    store.update_settings({"nickname": "스나이퍼01"})
    api = Api(store=store)
    api.cancel_task("tok-old")
    api._pending_cancels["tok-old"] = time.monotonic() - (api._PENDING_CANCEL_TTL + 1)
    original = nexon.build_barracks
    seen = {"build": 0}

    def _fake_build(_client, nick, progress=None):
        seen["build"] += 1
        return {"nickname": nick, "stats": {}, "tier": {}, "maps": [], "matches": []}

    nexon.build_barracks = _fake_build
    try:
        result = api.fetch_barracks("스나이퍼01", None, "tok-old")
    finally:
        nexon.build_barracks = original
    check("C6 만료된 취소 예정은 무시 — 정상 조회",
          result.get("ok") is True and seen["build"] == 1, f'{result.get("message")} {seen}')
    check("C6 만료 토큰은 같이 지움", "tok-old" not in api._pending_cancels)


def test_v2211_c7_no_task_registry_leak() -> None:
    """취소 예정은 최대 40개만 — 오래된 항목은 밀려난다."""
    from app.api import Api
    from app.store import Store

    tmp = Path(tempfile.mkdtemp(prefix="sa_v2211c7_"))
    api = Api(store=Store(tmp / "data.json"))
    for i in range(45):
        api.cancel_task(f"tok-{i}")
    check("C7 취소 예정 목록 상한 40", len(api._pending_cancels) <= 40, str(len(api._pending_cancels)))
    check("C7 최근 토큰은 남아 있음", "tok-44" in api._pending_cancels, str(sorted(api._pending_cancels)[-3:]))


# ======================================================================
# ② 조회 중지 — 화면(Playwright)
# ======================================================================
_CANCEL_JS = r"""
window.__CANCEL = {task: null, resolve: null, saveResolve: null};
(function () {
  const api = window.pywebview.api;
  api.fetch_barracks = function (nick, key, task) {
    window.__CALLS.push(['fetch_barracks', nick, key, task]);
    window.__CANCEL.task = task;
    return new Promise((resolve) => { window.__CANCEL.resolve = resolve; });
  };
  api.cancel_task = function (task) {
    window.__CALLS.push(['cancel_task', task]);
    return { ok: true, cancelled: true, task: task };
  };
})();
"""


def test_v2211_u8_busy_cancel_button() -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1200, "height": 750})
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        state = _new_state()
        _boot(page, state, _CANCEL_JS)
        page.click("#br-refresh")
        page.wait_for_timeout(350)
        shown = page.evaluate("()=>({show:document.getElementById('busy').classList.contains('show'),"
                              "cancel:document.getElementById('busy').classList.contains('cancellable'),"
                              "btn:(getComputedStyle(document.getElementById('busy-cancel')).display)})")
        calls = page.evaluate("()=>window.__CALLS.filter(c=>String(c[0])==='fetch_barracks')")
        task = page.evaluate("()=>window.__CANCEL.task")
        check("U8 조회 중 진행 표시", shown["show"] is True, str(shown))
        check("U8 ✕ 버튼이 보인다", shown["cancel"] is True and shown["btn"] != "none", str(shown))
        check("U8 조회에 중지 토큰을 넘긴다", bool(task) and calls and calls[0][3] == task, str((task, calls)))
        page.click("#busy-cancel")
        page.wait_for_timeout(350)
        after = page.evaluate("()=>({show:document.getElementById('busy').classList.contains('show'),"
                              "calls:window.__CALLS.filter(c=>String(c[0])==='cancel_task'),"
                              "toast:document.getElementById('app-toast').textContent})")
        check("U8 ✕ → 진행 표시 즉시 꺼짐", after["show"] is False, str(after))
        check("U8 ✕ → 백엔드 cancel_task 같은 토큰", after["calls"] == [["cancel_task", task]], str(after["calls"]))
        check("U8 ✕ → 안내 문구", "중지" in after["toast"], after["toast"])
        # 늦게 온 응답(백엔드도 중지)은 화면에 반영하지도, 상태를 다시 받지도 않는다
        page.evaluate("""()=>{const st=window.__PY_STATE;
            st.settings=Object.assign({}, st.settings, {nickname:'늦은응답'});
            st.accounts={items:[{nickname:'늦은응답'},{nickname:'시티캣'},{nickname:''}],active:0,max:3,nickname:'늦은응답'};
            window.__CANCEL.resolve({ok:false, cancelled:true, message:'조회를 중지했습니다'});}""")
        page.wait_for_timeout(500)
        final = page.evaluate("()=>({nick:(AL.state&&AL.state.settings||{}).nickname,"
                              "getstate:window.__CALLS.filter(c=>String(c[0])==='get_state').length,"
                              "digest:document.getElementById('digest-mask')&&document.getElementById('digest-mask').classList.contains('show')})")
        check("U8 중지 뒤 늦은 응답은 화면에 반영 안 됨", final["nick"] == "스나이퍼01", str(final))
        check("U8 cancelled 응답에는 상태를 다시 받지 않음", final["getstate"] == 0, str(final))
        check("U8 중지 뒤 변화 팝업 없음", final["digest"] is False, str(final))
        check("U8 오류 없음", not errors, str(errors[:2]))
        browser.close()


def test_v2211_u9_no_cancel_for_short_busy() -> None:
    """계정 저장 같은 짧은 작업에는 ✕ 를 보이지 않는다 (멈출 수 있는 조회가 아님)."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1200, "height": 750})
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        _boot(page, _new_state(), r"""
          window.__SAVE = {resolve: null};
          const api = window.pywebview.api;
          api.save_account = function (p) {
            window.__CALLS.push(['save_account', p && p.index, p && p.nickname]);
            return new Promise((resolve) => { window.__SAVE.resolve = resolve; });
          };
        """)
        page.click(f'{BAR} [data-acct-edit="2"]')
        page.wait_for_timeout(150)
        page.keyboard.type("짧은작업", delay=30)
        page.keyboard.press("Enter")
        page.wait_for_timeout(300)
        shown = page.evaluate("()=>({show:document.getElementById('busy').classList.contains('show'),"
                              "cancel:document.getElementById('busy').classList.contains('cancellable'),"
                              "display:getComputedStyle(document.getElementById('busy-cancel')).display})")
        check("U9 저장 중 진행 표시", shown["show"] is True, str(shown))
        check("U9 저장에는 ✕ 없음", shown["cancel"] is False and shown["display"] == "none", str(shown))
        page.evaluate("()=>window.__SAVE.resolve({ok:true, state:window.__PY_STATE, message:'짧은작업 계정 저장'})")
        page.wait_for_timeout(300)
        check("U9 오류 없음", not errors, str(errors[:2]))
        browser.close()


def test_v2211_u10_delete_button_clears_only_that_slot() -> None:
    """[✕] 버튼 — 2·3번 칸만, 확인창 1회 뒤 그 칸만 비운다 (1번 칸은 버튼 없음)."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1200, "height": 750})
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        mode = {"accept": True}
        page.on("dialog", lambda d: d.accept() if mode["accept"] else d.dismiss())
        _boot(page, _new_state())
        dels = page.evaluate("()=>[...document.querySelectorAll('#br-accounts [data-acct-del]')]"
                             ".map(e=>e.dataset.acctDel)")
        check("U10 2번 칸에만 ✕ (1번 칸 없음)", dels == ["1"], str(dels))
        # ① 확인 → 2번 칸만 비운다
        page.click(f'{BAR} [data-acct-del="1"]')
        page.wait_for_timeout(700)
        got = _acct(page)
        check("U10 확인 → 2번 칸만 비우기 저장",
              got["calls"] == [["save_account", 1, ""]], str(got["calls"]))
        check("U10 1번 칸 유지 · 3번 빈칸", got["state"] == ["스나이퍼01", "", ""], str(got["state"]))
        check("U10 계정 전환으로 새지 않음",
              page.evaluate("()=>window.__CALLS.filter(c=>String(c[0])==='switch_account').length") == 0)
        check("U10 안내·오류", "비웠습니다" in got["toast"] and not errors, f'{got["toast"]} {errors[:2]}')
        # ② 3번 칸을 채우고, 확인창에서 '취소' → 그대로
        page.click(f'{BAR} [data-acct-edit="2"]')
        page.wait_for_timeout(150)
        page.keyboard.type("셋째닉", delay=30)
        page.keyboard.press("Enter")
        page.wait_for_timeout(700)
        before = len(_acct(page)["calls"])
        mode["accept"] = False
        page.click(f'{BAR} [data-acct-del="2"]')
        page.wait_for_timeout(500)
        got = _acct(page)
        check("U10 확인창 취소 → 저장 호출 없음", len(got["calls"]) == before, str(got["calls"]))
        check("U10 확인창 취소 → 칸 그대로", got["state"] == ["스나이퍼01", "", "셋째닉"], str(got["state"]))
        # ③ 다시 확인 → 3번 칸만 빈 칸
        mode["accept"] = True
        page.click(f'{BAR} [data-acct-del="2"]')
        page.wait_for_timeout(700)
        got = _acct(page)
        check("U10 3번 칸 비우기", got["calls"][-1] == ["save_account", 2, ""], str(got["calls"]))
        check("U10 1번 칸 유지", got["state"] == ["스나이퍼01", "", ""], str(got["state"]))
        check("U10 오류 없음", not errors, str(errors[:2]))
        browser.close()


_SYNC_JS = r"""
window.__SYNC = {state: null};
(function () {
  const api = window.pywebview.api;
  api.get_state = function () {
    window.__CALLS.push(['get_state']);
    return {ok: true, state: window.__SYNC.state || window.__PY_STATE};
  };
})();
"""


def test_v2211_u11_finished_after_cancel_syncs_state() -> None:
    """중지했는데 백엔드가 이미 저장까지 끝냈으면(ok:true, cancelled 아님) 화면을 상태로 맞춘다."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1200, "height": 750})
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        _boot(page, _new_state(), _CANCEL_JS + _SYNC_JS)
        page.click("#br-refresh")
        page.wait_for_timeout(350)
        page.click("#busy-cancel")
        page.wait_for_timeout(300)
        page.evaluate("""()=>{
          const saved = JSON.parse(JSON.stringify(window.__PY_STATE));
          saved.settings = Object.assign({}, saved.settings, {nickname:'저장끝'});
          saved.accounts = {items:[{nickname:'저장끝'},{nickname:'시티캣'},{nickname:''}],active:0,max:3,nickname:'저장끝'};
          saved.digest = Object.assign({}, saved.digest, {show:false, available:false});
          window.__SYNC.state = saved;
          const late = JSON.parse(JSON.stringify(window.__PY_STATE));
          late.settings = Object.assign({}, late.settings, {nickname:'늦은응답'});
          late.digest = Object.assign({}, late.digest, {show:true, available:true});
          window.__CANCEL.resolve({ok:true, state:late, message:'최신화', barracks:{nickname:'늦은응답'}});
        }""")
        page.wait_for_timeout(800)
        final = page.evaluate("""()=>({nick:(AL.state&&AL.state.settings||{}).nickname,
                              getstate:window.__CALLS.filter(c=>String(c[0])==='get_state').length,
                              digest:document.getElementById('digest-mask')&&document.getElementById('digest-mask').classList.contains('show'),
                              slots:[...document.querySelectorAll('#br-accounts .acct-name')].map(e=>e.textContent)})""")
        check("U11 늦은 응답 본문은 반영 안 됨", final["nick"] != "늦은응답", str(final))
        check("U11 저장된 상태로 한 번 동기화", final["getstate"] == 1 and final["nick"] == "저장끝", str(final))
        check("U11 계정 칸도 저장된 상태", final["slots"] == ["저장끝", "시티캣", "계정 추가"], str(final["slots"]))
        check("U11 변화 팝업 없음", final["digest"] is False, str(final))
        check("U11 오류 없음", not errors, str(errors[:2]))
        browser.close()


def main() -> int:
    for fn in (test_v2211_s1_store_slot_isolation, test_v2211_s2_api_save_account_index,
               test_v2211_u1_enter_saves_second_slot_only, test_v2211_u2_click_inside_input_keeps_text,
               test_v2211_u3_empty_value_never_saved, test_v2211_u4_input_fits_inside_slot,
               test_v2211_u5_escape_and_blur, test_v2211_u6_switch_account_still_works,
               test_v2211_u7_source_contract, test_v2211_c1_nexon_client_cancel,
               test_v2211_c2_task_registry, test_v2211_c3_fetch_barracks_returns_cancelled,
               test_v2211_c4_fetch_barracks_no_task_still_works,
               test_v2211_c5_pending_cancel_before_task, test_v2211_c6_pending_cancel_expires,
               test_v2211_c7_no_task_registry_leak,
               test_v2211_u8_busy_cancel_button, test_v2211_u9_no_cancel_for_short_busy,
               test_v2211_u10_delete_button_clears_only_that_slot,
               test_v2211_u11_finished_after_cancel_syncs_state):
        fn()
    from v2_fixtures import report

    return report()


if __name__ == "__main__":
    raise SystemExit(main())

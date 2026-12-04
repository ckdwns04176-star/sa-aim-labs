"""v2.2.8 — 로그인 필수 게이트 회귀 검사.

  G1 `ui/bridge.js` — 로그인 전에는 닫기가 막히고, ESC·바깥 클릭도 막히며,
     '프로그램 종료' 만 앱을 끝낸다(close_window).
  G2 `ui/index.html` — 게이트 CSS(✕·닫기 숨김 · 종료 버튼 · 안내 문구)가 있다.
  G3 버전 — `paths.APP_VERSION` 이 2.2.8 이상.
  G4 UI — 첫 실행(온보딩 대기 + 비로그인): 로그인이 온보딩보다 먼저 뜬다.
     (v2.2.9 부터 가입에서 닉네임을 필수로 받으므로 자동 닉네임 팝업은 없다)
  G5 UI — 이메일 확인이 필요한 가입은 게이트를 유지하고 확인 메일을 안내한다.
  G6 UI — 로그인한 사용자가 여는 로그인 창(계정 설정)은 예전처럼 닫을 수 있다.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from v2_fixtures import build_state, check, mock_js, report  # noqa: E402


def test_v228_g1_bridge_gate() -> None:
    bridge = (ROOT / "ui" / "bridge.js").read_text(encoding="utf-8")
    check("G1 게이트 상태 함수", "function setAuthGate(" in bridge and "AL.authGate = !!on;" in bridge)
    check("G1 로그인 여부 판정", "function authSignedIn()" in bridge and "acc.signed_in" in bridge)
    check("G1 닫기 차단", "if (id === 'auth-mask' && AL.authGate) return;" in bridge)
    check("G1 바깥 클릭 차단", "if (mask.id === 'auth-mask' && AL.authGate) return;" in bridge)
    check("G1 ESC 차단", "e.key !== 'Escape' || !AL.authGate" in bridge)
    check("G1 종료 버튼 → close_window", "const authQuit = $('#auth-quit');" in bridge
          and "call('close_window');" in bridge)
    check("G1 로그인 전 온보딩 보류", "if (!authSignedIn()) return;" in bridge)
    check("G1 로그아웃 시 게이트 재설정", "AL.authWasSignedIn" in bridge)
    check("G1 확인 메일 가입은 게이트 유지", "인증 전에는 앱을 쓸 수 없습니다" in bridge)


def test_v228_g2_html_gate() -> None:
    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    # v2.2.12 — 게이트가 제목줄(38px)까지 덮으면 창을 끌거나 ✕·— 를 누를 수 없다.
    #   그래서 제목줄 아래부터 덮는다 (인셋 38px · 높이는 앱의 슬림 타이틀바와 같다).
    check("G2 게이트 클래스 CSS", "#auth-mask.gate{inset:38px 0 0 0;" in html)
    check("G2 게이트에서 ✕ 숨김", "#auth-mask.gate .modal-hd .x{display:none}" in html)
    check("G2 게이트에서 닫기 숨김", "#auth-mask.gate #auth-later{display:none}" in html)
    check("G2 게이트에서 종료 버튼 노출", "#auth-mask.gate #auth-quit{display:inline-flex}" in html)
    check("G2 종료 버튼 마크업", 'id="auth-quit">프로그램 종료' in html)
    check("G2 안내 문구", "서든 랩스를 이용하려면 로그인이 필요합니다" in html)
    check("G2 이전 '닫으면 그대로 쓸 수 있다' 문구 제거", "auth-auto-note" not in html)
    check("G2 로그인 유지 옵션 유지", 'id="auth-keep"' in html and "이 PC에서 로그인 유지" in html)
    check("G2 창 닫기·업데이트 경고가 게이트 위", "#close-mask, #update-mask{z-index:80}" in html)


def test_v228_g3_version() -> None:
    from app import paths

    # v2.2.9 이후 버전에서도 이 회귀 검사는 유지된다 — 하위 호환으로 2.2.8 이상.
    parts = [int(p) for p in paths.APP_VERSION.split(".") if p.isdigit()]
    check("G3 버전 2.2.8 이상", parts >= [2, 2, 8], paths.APP_VERSION)


def _boot(page_mod, state: dict, wait_ms: int = 1300):
    page = page_mod
    page.add_init_script(mock_js(state))
    page.goto((ROOT / "ui" / "index.html").as_uri())
    page.wait_for_selector("#app-splash", state="hidden", timeout=20000)
    page.wait_for_timeout(wait_ms)
    return page


def test_v228_g4_first_run_gate_then_onboarding() -> None:
    from playwright.sync_api import sync_playwright

    state = build_state(signed_in=False)
    state["digest"]["show"] = False
    state["onboarding"] = {"needed": True, "weapon": "sniper", "game": "kovak"}
    state["account"] = {**(state.get("account") or {}), "signed_in": False}
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1200, "height": 750})
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        _boot(page, state, 1500)
        shown = page.evaluate("()=>[...document.querySelectorAll('.mask.show')].map(m=>m.id)")
        check("G4 첫 실행: 로그인이 먼저", shown == ["auth-mask"], str(shown))
        check("G4 첫 실행: 온보딩은 로그인 뒤로", "onb-mask" not in shown, str(shown))
        page.fill("#auth-email", "tester@example.com")
        page.fill("#auth-password", "secret123")
        page.click("#auth-submit")
        page.wait_for_timeout(900)
        after = page.evaluate("()=>[...document.querySelectorAll('.mask.show')].map(m=>m.id)")
        check("G4 로그인 뒤 온보딩", after == ["onb-mask"], str(after))
        # (v2.2.9) 가입에서 닉네임을 필수로 받으므로 자동 닉네임 팝업은 없다.
        #   수동 경로(설정 닉네임 칸 · 병영수첩 슬롯 · AL.openNickLink)는 그대로다.
        page.evaluate("""()=>{const s=window.__PY_STATE;
            s.account={...(s.account||{}), signed_in:true, email:'tester@example.com'};
            s.nexon={...(s.nexon||{}), nickname:''}; s.settings={...(s.settings||{}), nickname:''};
            s.barracks={}; AL.nickAutoShown=false; AL.nickLater=false;}""")
        page.evaluate("()=>document.getElementById('onb-skip').click()")
        page.wait_for_timeout(1300)
        nick = page.evaluate("()=>document.getElementById('nick-mask').classList.contains('show')")
        check("G4 로그인 뒤 닉네임 팝업 자동 오픈 없음 (v2.2.9)", nick is False,
              page.evaluate("()=>JSON.stringify({m:[...document.querySelectorAll('.mask.show')].map(x=>x.id),signed:AL.authSignedIn()})"))
        check("G4 수동 닉네임 연결 경로 유지",
              page.evaluate("()=>typeof AL.openNickLink === 'function'") is True)
        check("G4 오류 없음", not errors, str(errors[:3]))
        browser.close()


def test_v228_g5_signup_confirmation_keeps_gate() -> None:
    from playwright.sync_api import sync_playwright

    state = build_state(signed_in=False)
    state["digest"]["show"] = False
    state["onboarding"] = {"needed": False}
    state["account"] = {**(state.get("account") or {}), "signed_in": False}
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1200, "height": 750})
        _boot(page, state, 1300)
        page.click('#auth-tabs [data-auth-tab="signup"]')
        page.fill("#auth-email", "new@example.com")
        page.fill("#auth-password", "secret123")
        page.click("#auth-submit")
        page.wait_for_timeout(500)
        check("G5 확인 메일 가입: 게이트 유지",
              page.evaluate("()=>document.getElementById('auth-mask').classList.contains('show')") is True)
        note = page.eval_on_selector("#auth-note", "e=>e.innerText")
        check("G5 확인 메일 안내", "인증" in note, note)
        check("G5 게이트 클래스 유지",
              page.evaluate("()=>document.getElementById('auth-mask').classList.contains('gate')") is True)
        browser.close()


def test_v228_g6_signed_in_modal_closes() -> None:
    from playwright.sync_api import sync_playwright

    state = build_state()          # 기본값 = 로그인된 상태
    state["account"] = {**(state.get("account") or {}), "signed_in": True, "email": "tester@example.com"}
    state["digest"]["show"] = False
    state["onboarding"] = {"needed": False}
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1200, "height": 750})
        _boot(page, state, 1200)
        check("G6 로그인 상태: 자동 로그인 창 없음",
              page.evaluate("()=>document.getElementById('auth-mask').classList.contains('show')") is False)
        page.evaluate("()=>AL.openAuth('login')")
        page.wait_for_timeout(200)
        gate = page.evaluate("()=>document.getElementById('auth-mask').classList.contains('gate')")
        check("G6 로그인 상태: 게이트 아님", gate is False)
        page.evaluate("()=>document.getElementById('auth-later').click()")
        page.wait_for_timeout(150)
        check("G6 로그인 상태: 닫기 가능",
              page.evaluate("()=>document.getElementById('auth-mask').classList.contains('show')") is False)
        browser.close()


def main() -> int:
    for fn in (test_v228_g1_bridge_gate, test_v228_g2_html_gate, test_v228_g3_version,
               test_v228_g4_first_run_gate_then_onboarding, test_v228_g5_signup_confirmation_keeps_gate,
               test_v228_g6_signed_in_modal_closes):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(f"{fn.__name__} 실행", False, str(exc))
    return report()


if __name__ == "__main__":
    raise SystemExit(main())

"""v2.2.10 — 업데이트 내역(패치노트) 팝업 회귀 검사.

  P1 버전 — `paths.APP_VERSION` 이 2.2.10.
  P2 HTML — 모달(`#patchnotes-mask`)·타임라인 CSS·제목 배지(`#tb-ver`)·확인 버튼.
  P3 브리지 — 날짜·버전·한 줄 내역 7줄, 저장 키 `sa_patchnotes_seen_v2210`,
     닫으면 다시 안 뜨는 로직(localStorage + 설정).
  P4 UI — 로그인한 사용자: 홈 진입 뒤 업데이트 내역이 **한 번** 뜨고 7줄이 그려진다.
  P5 UI — 확인을 누르면 localStorage·설정에 본 버전이 남고, 새로 열면 다시 뜨지 않는다.
  P6 UI — 로그인 전에는 업데이트 내역이 로그인 창보다 먼저 뜨지 않는다.
  P7 UI — 첫 실행(온보딩 필요)에는 온보딩이 먼저고 업데이트 내역은 양보한다.
  P8 UI — 제목 배지(버전)를 누르면 언제든 다시 열린다.
  P9 UI — 자바스크립트 오류 없음.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from v2_fixtures import build_state, check, mock_js, report  # noqa: E402

PN_KEY = "sa_patchnotes_seen_v2210"


def test_p1_version() -> None:
    from app import paths

    parts = [int(x) for x in paths.APP_VERSION.split(".")[:3]]
    check("P1 버전 2.2.10 이상", parts >= [2, 2, 10], paths.APP_VERSION)


def test_p2_html() -> None:
    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    check("P2 업데이트 내역 모달", 'id="patchnotes-mask"' in html)
    check("P2 제목", ">업데이트 내역<" in html)
    check("P2 타임라인 CSS", ".pn-row{" in html and ".pn-ver{" in html and ".pn-what{" in html)
    check("P2 최신 줄 강조", ".pn-row.new .pn-what{" in html)
    check("P2 제목 배지", 'id="tb-ver"' in html and "업데이트 내역 보기" in html)
    check("P2 배지 CSS", ".tb-ver{" in html and ".tb-ver:hover{" in html)
    check("P2 확인 버튼", 'id="pn-ok"' in html and ">확인<" in html)
    check("P2 목록 컨테이너", 'id="pn-list"' in html)
    check("P2 닫기(✕·바깥 클릭) 경로", 'data-close="patchnotes-mask"' in html)
    check("P2 안내 문구", "버전마다 한 번만 보여" in html)


def test_p3_bridge() -> None:
    bridge = (ROOT / "ui" / "bridge.js").read_text(encoding="utf-8")
    check("P3 내역 상수", "const PATCHNOTES = [" in bridge)
    for ver in ("v2.2.11", "v2.2.10", "v2.2.9", "v2.2.8", "v2.2.2~v2.2.7",
                "v2.1.3~v2.1.5", "v2.1.0~v2.1.2", "v2.0.0"):
        check(f"P3 내역 버전 {ver}", ver in bridge)
    for day in ("12/04", "12/03", "12/02", "12/01", "11/30", "11/28", "11/27"):
        check(f"P3 날짜 {day}", f"date: '{day}'" in bridge)
    check("P3 저장 키", "sa_patchnotes_seen_v2210" in bridge)
    check("P3 로그인 뒤에만", "function maybeShowPatchNotes" in bridge and "if (!authSignedIn()) return;" in bridge)
    check("P3 온보딩 양보", "if ((st.onboarding || {}).needed) return;" in bridge)
    check("P3 다른 창과 충돌 없음", "if ($$('.mask.show').length) return;" in bridge)
    check("P3 두 번 저장(localStorage+설정)", "localStorage.setItem(PN_KEY, cur)" in bridge
          and "call('save_settings', { patchnotes_seen: cur })" in bridge)
    check("P3 언제든 다시 열기", "AL.openPatchNotes = openPatchNotes" in bridge
          and "tbVerBtn.addEventListener" in bridge)
    check("P3 배지 버전 표시", "tbVer.textContent = `v${pnVersion()}`" in bridge)
    check("P3 한 줄 원칙(내용에 개발 용어 없음)",
          "ocr_feedback" not in bridge.split("const PATCHNOTES = [")[1].split("];")[0])


def _unseen(state: dict) -> dict:
    """기본 fixture 는 '이미 본 사용자'라서, 안 본 상태로 되돌린다."""
    state["settings"] = {**(state.get("settings") or {}), "patchnotes_seen": ""}
    return state


def _boot(page, state: dict, wait_ms: int = 2200):
    page.add_init_script(mock_js(state))
    page.goto((ROOT / "ui" / "index.html").as_uri())
    page.wait_for_selector("#app-splash", state="hidden", timeout=20000)
    page.wait_for_timeout(wait_ms)
    return page


def _open_masks(page) -> list[str]:
    return page.evaluate("()=>[...document.querySelectorAll('.mask.show')].map(m=>m.id)")


def test_p4_ui_auto_show_after_login() -> None:
    from playwright.sync_api import sync_playwright

    from app import paths

    cur = paths.APP_VERSION
    state = build_state(signed_in=True)
    state["digest"]["show"] = False
    state["onboarding"] = {"needed": False}
    state["account"] = {**(state.get("account") or {}), "signed_in": True}
    _unseen(state)
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        _boot(page, state)
        shown = _open_masks(page)
        check("P4 로그인 뒤 자동 표시", shown == ["patchnotes-mask"], str(shown))
        rows = page.evaluate("()=>[...document.querySelectorAll('#pn-list .pn-row')].map(r=>r.innerText.replace(/\\n/g,' '))")
        check("P4 내역 7줄 이상", len(rows) >= 7, str(len(rows)))
        check("P4 첫 줄이 현재 버전", f"v{cur}" in (rows[0] if rows else ""), rows[0] if rows else "")
        check("P4 최신 줄 NEW 표시", page.evaluate("()=>!!document.querySelector('#pn-list .pn-row.new')") is True)
        check("P4 제목에 현재 버전", f"v{cur}" in (page.inner_text("#pn-sub")))
        check("P4 첫 줄 오늘 날짜", (rows[0] if rows else "").startswith("12/04"), rows[0] if rows else "")
        check("P4 배지도 현재 버전", page.inner_text("#tb-ver").strip() == f"v{cur}", page.inner_text("#tb-ver"))
        check("P4 오류 없음", not errors, str(errors[:3]))
        browser.close()


def test_p5_ui_close_persists() -> None:
    from playwright.sync_api import sync_playwright

    from app import paths

    cur = paths.APP_VERSION
    state = build_state(signed_in=True)
    state["digest"]["show"] = False
    state["onboarding"] = {"needed": False}
    state["account"] = {**(state.get("account") or {}), "signed_in": True}
    _unseen(state)
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        _boot(page, state)
        check("P5 열림", _open_masks(page) == ["patchnotes-mask"], str(_open_masks(page)))
        page.click("#pn-ok")
        page.wait_for_timeout(300)
        check("P5 확인으로 닫힘", "patchnotes-mask" not in _open_masks(page), str(_open_masks(page)))
        stored = page.evaluate(f"()=>localStorage.getItem('{PN_KEY}')")
        check("P5 localStorage 저장", stored == cur, str(stored))
        saved = page.evaluate("()=>window.__CALLS.filter(c=>c[0]==='save_settings').map(c=>c[1])")
        check("P5 설정 저장 호출", any((c or {}).get("patchnotes_seen") == cur for c in saved), str(saved[-2:]))
        page.reload()
        page.wait_for_selector("#app-splash", state="hidden", timeout=20000)
        page.wait_for_timeout(2200)
        check("P5 새로 열어도 다시 안 뜸", _open_masks(page) == [], str(_open_masks(page)))
        browser.close()


def test_p6_ui_not_before_login() -> None:
    from playwright.sync_api import sync_playwright

    state = build_state(signed_in=False)
    state["digest"]["show"] = False
    state["onboarding"] = {"needed": False}
    state["account"] = {**(state.get("account") or {}), "signed_in": False}
    _unseen(state)
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        _boot(page, state)
        shown = _open_masks(page)
        check("P6 로그인 전에는 로그인 창만", shown == ["auth-mask"], str(shown))
        page.fill("#auth-email", "tester@example.com")
        page.fill("#auth-password", "secret123")
        page.click("#auth-submit")
        page.wait_for_timeout(1500)
        after = _open_masks(page)
        check("P6 로그인 뒤에 업데이트 내역", after == ["patchnotes-mask"], str(after))
        browser.close()


def test_p7_ui_onboarding_first() -> None:
    from playwright.sync_api import sync_playwright

    state = build_state(signed_in=False)
    state["digest"]["show"] = False
    state["onboarding"] = {"needed": True, "weapon": "sniper", "game": "kovak"}
    state["account"] = {**(state.get("account") or {}), "signed_in": False}
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        _boot(page, state)
        page.fill("#auth-email", "tester@example.com")
        page.fill("#auth-password", "secret123")
        page.click("#auth-submit")
        page.wait_for_timeout(1600)
        after = _open_masks(page)
        check("P7 첫 실행은 온보딩이 먼저", after == ["onb-mask"], str(after))
        check("P7 온보딩 중 업데이트 내역 없음", "patchnotes-mask" not in after, str(after))
        browser.close()


def test_p8_ui_badge_reopens() -> None:
    from playwright.sync_api import sync_playwright

    from app import paths

    state = build_state(signed_in=True)
    state["digest"]["show"] = False
    state["onboarding"] = {"needed": False}
    state["settings"] = {**(state.get("settings") or {}), "patchnotes_seen": paths.APP_VERSION}
    state["account"] = {**(state.get("account") or {}), "signed_in": True}
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        _boot(page, state)
        check("P8 이미 본 버전은 자동으로 안 뜸", _open_masks(page) == [], str(_open_masks(page)))
        page.click("#tb-ver")
        page.wait_for_timeout(250)
        check("P8 배지로 다시 열림", _open_masks(page) == ["patchnotes-mask"], str(_open_masks(page)))
        check("P8 다시 열어도 7줄 이상", page.evaluate("()=>document.querySelectorAll('#pn-list .pn-row').length") >= 7)
        check("P8 오류 없음", not errors, str(errors[:3]))
        browser.close()


if __name__ == "__main__":
    test_p1_version()
    test_p2_html()
    test_p3_bridge()
    for fn in (test_p4_ui_auto_show_after_login, test_p5_ui_close_persists,
               test_p6_ui_not_before_login, test_p7_ui_onboarding_first,
               test_p8_ui_badge_reopens):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 — 한 검사가 죽어도 나머지를 본다
            check(fn.__name__ + " 실행", False, repr(exc))
    raise SystemExit(report())

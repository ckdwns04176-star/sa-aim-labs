"""v2.2.12 — 서든 실행 시 창 먹통(움직이지도 닫히지도 않음) + 로그인 게이트 창 제어.

  P1 소스 계약 — winutil: 배경 스레드의 SetWindowPos 는 SWP_ASYNCWINDOWPOS(0x4000),
     '응답 없음' 창은 IsHungAppWindow 로 건너뛴다.
  P2 동작 — 가짜 user32 로 감시 루프: ASYNC 플래그 · 같은 보정 반복 시 간격 늘림 ·
     응답 없음 창 건너뜀.
  P3 기타 배경 SetWindowPos(_place · _set_rect)도 ASYNC.
  P4 닫기 — main.py 의 closing 핸들러는 UI 스레드에서 evaluate_js 를 부르지 않는다.
  P5 Api.request_close — 화면이 응답하지 않으면 2.5초 뒤 확인 없이 종료(안 닫히는 창 방지).
  P6 버전·패치노트 — 2.2.12 · 앱/웹 목록 맨 위 · 정적 배지.
  U1 UI — 로그인 게이트가 떠 있어도 제목줄(드래그)·최소화·닫기가 눌린다.
  U2 UI — 게이트 위에서 ✕ → 창 닫기 확인창(#close-mask).
  U3 UI — 제목줄 드래그 mousedown → start_window_drag.
  U4 UI — 업데이트 내역 첫 줄이 v2.2.12.
  U5 UI — 부팅 실패 표시(앱 연결 실패)로 바뀌고, 상태가 오면 풀린다.

네트워크 없이 돈다.

    LD_LIBRARY_PATH=/workspace/.pwlibs/lib PLAYWRIGHT_BROWSERS_PATH=/workspace/.pw-browsers \
    python3 tests/v2212.py
"""
from __future__ import annotations

import ctypes  # noqa: F401  — 아래에서 os.name='nt' 로 패치하므로 **먼저** 불러 둔다
import ctypes.wintypes  # noqa: F401
import sys
import threading
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from v2_fixtures import build_state, check, mock_js, report  # noqa: E402

ASYNC = 0x4000


# ======================================================================
# P1 · 소스 계약
# ======================================================================
def test_v2212_p1_source_contract() -> None:
    win = (ROOT / "app" / "winutil.py").read_text(encoding="utf-8")
    check("P1 SWP_ASYNCWINDOWPOS 상수", "SWP_ASYNCWINDOWPOS = 0x4000" in win)
    check("P1 IsHungAppWindow 서명", '"IsHungAppWindow": (wintypes.BOOL, (H,))' in win)
    check("P1 감시 루프 응답 없음 건너뜀", 'skipped": "not-responding' in win)
    check("P1 감시 루프 ASYNC 플래그",
          "SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOMOVE | SWP_ASYNCWINDOWPOS" in win)
    check("P1 반복 보정 백오프", "self._fix_repeat >= 3" in win and "2.0 ** (self._fix_repeat - 2)" in win)
    check("P1 이동 ASYNC", "SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS" in win)
    check("P1 크기조절 ASYNC", "SWP_NOZORDER | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS))" in win)


# ======================================================================
# P2 · 가짜 user32 로 감시 루프 동작
# ======================================================================
class _FakeUser32:
    """WindowGuard 가 부르는 함수만 흉내내는 가짜 DLL."""

    def __init__(self, size=(1600, 1000), apply=False, hung=0):
        self.size = tuple(size)
        self.apply = bool(apply)
        self.hung = int(hung)
        self.calls: list[tuple] = []

    # 창 찾기 · 상태
    def FindWindowW(self, *_a):
        return 4321

    def IsIconic(self, *_a):
        return 0

    def IsZoomed(self, *_a):
        return 0

    def IsHungAppWindow(self, *_a):
        return self.hung

    def GetWindowRect(self, _h, ref):
        rect = ref._obj
        rect.left, rect.top = 10, 10
        rect.right, rect.bottom = 10 + self.size[0], 10 + self.size[1]
        return 1

    def GetDpiForWindow(self, *_a):
        return 96

    def SetWindowPos(self, _h, _after, _x, _y, w, h, flags):
        self.calls.append((int(w), int(h), int(flags)))
        if self.apply:
            self.size = (int(w), int(h))
        return 1

    def MonitorFromPoint(self, *_a):
        return 0


def _patch_nt(winutil):
    """os.name 만 'nt' 로 — DLL 캐시(_NT_LIBS)에 가짜를 넣어 두고 부른다."""
    return mock.patch.object(winutil.os, "name", "nt")


def test_v2212_p2_guard_loop() -> None:
    from app import winutil

    fake = _FakeUser32(size=(1600, 1000), apply=False)
    winutil._NT_LIBS["user32"] = fake
    guard = winutil.WindowGuard("SA LABS", 1440, 880)
    with _patch_nt(winutil):
        first = guard.fix_once()
        check("P2 범위를 넘은 창은 줄인다",
              bool(first and first.get("resize") and fake.calls), str(first))
        check("P2 첫 보정에 ASYNC 플래그", bool(fake.calls) and fake.calls[0][2] & ASYNC == ASYNC,
              str(fake.calls[:1]))
        check("P2 보정 크기는 최대 크기", fake.calls[0][:2] == (1440, 880), str(fake.calls[:1]))
        # 비동기로 적용되므로 바로 읽으면 아직 큰 창이다 — 그래도 연달아 쌓지 않는다
        check("P2 쿨다운 중에는 건너뜀", (guard.fix_once() or {}).get("skipped") == "moving",
              str(guard.last))
        guard._pause_until = 0.0
        guard.fix_once()          # 같은 보정 2회차
        guard._pause_until = 0.0
        guard.fix_once()          # 같은 보정 3회차
        check("P2 같은 보정 3회 → 간격 늘림", guard._pause_until > time.monotonic() + 0.5,
              f"pause_until=+{guard._pause_until - time.monotonic():.2f}s")
        n = len(fake.calls)
        check("P2 백오프 중에는 SetWindowPos 를 보내지 않음",
              (guard.fix_once() or {}).get("skipped") == "moving" and len(fake.calls) == n)

    fake.size = (1600, 1000)      # SetWindowPos 가 먹히는 환경
    fake.apply = True
    fake.calls.clear()
    fake.hung = 1
    guard2 = winutil.WindowGuard("SA LABS", 1440, 880)
    with _patch_nt(winutil):
        check("P2 응답 없음 창은 건너뜀",
              guard2.fix_once() == {"skipped": "not-responding"}, str(guard2.last))
        check("P2 응답 없음일 땐 이동도 안 함", not fake.calls, str(fake.calls[:2]))


def test_v2212_p3_background_places_are_async() -> None:
    from app import winutil

    fake = _FakeUser32(size=(1200, 800), apply=True)
    winutil._NT_LIBS["user32"] = fake
    with _patch_nt(winutil):
        ok = winutil._place(4321, 40, 50)
        check("P3 _place 이동 성공", ok is True)
        check("P3 _place ASYNC 플래그", fake.calls and fake.calls[-1][2] & ASYNC == ASYNC,
              str(fake.calls[-1:]))
        ok = winutil._set_rect(4321, 40, 50, 1000, 700)
        check("P3 _set_rect 크기조절 성공", ok is True)
        check("P3 _set_rect ASYNC 플래그", fake.calls[-1][2] & ASYNC == ASYNC, str(fake.calls[-1:]))


# ======================================================================
# P4 · 닫기 핸들러 (UI 스레드 교착 방지)
# ======================================================================
def test_v2212_p4_closing_handler() -> None:
    main = (ROOT / "main.py").read_text(encoding="utf-8")
    block = main.split("def _on_closing()", 1)[-1].split("try:", 1)[0]
    check("P4 닫기 확인은 다른 스레드", 'name="sa-close-prompt"' in main)
    check("P4 UI 스레드에서 evaluate_js 를 부르지 않음", "api.request_close()\n" not in block,
          block.strip()[:120])
    check("P4 로드 뒤 스타일은 시작과 같은 함수",
          "winutil.resizable_window_style(api._hwnd() or 0)" in main
          and "winutil.fixed_window_style(api._hwnd() or 0)" not in main)


# ======================================================================
# P5 · request_close 폴백
# ======================================================================
class _SlowWindow:
    def __init__(self, delay: float):
        self.delay = delay
        self.destroyed = False

    def evaluate_js(self, _js):
        time.sleep(self.delay)
        return None

    def hide(self):
        self.hidden = True

    def destroy(self):
        self.destroyed = True


def test_v2212_p5_request_close_fallback() -> None:
    from app.api import Api

    api = Api.__new__(Api)
    api.attach(_SlowWindow(10.0))         # 화면(WebView2)이 멈춘 상황
    closed: dict[str, int] = {"n": 0}
    api.close_window = lambda: closed.__setitem__("n", closed["n"] + 1) or {"ok": True}

    started = time.monotonic()
    res = api.request_close()
    took = time.monotonic() - started
    check("P5 응답 없으면 강제 종료", bool(res.get("ok")) and res.get("forced") is True, str(res))
    check("P5 close_window 호출", closed["n"] == 1, str(closed))
    check("P5 2.5초 안에 결정", took < 4.0, f"{took:.2f}s")

    api2 = Api.__new__(Api)
    api2.attach(_SlowWindow(0.0))          # 정상 화면
    closed2: dict[str, int] = {"n": 0}
    api2.close_window = lambda: closed2.__setitem__("n", closed2["n"] + 1) or {"ok": True}
    res2 = api2.request_close()
    check("P5 정상이면 강제 종료 아님", res2.get("ok") is True and not res2.get("forced"), str(res2))
    check("P5 정상이면 close_window 안 부름", closed2["n"] == 0, str(closed2))


# ======================================================================
# P6 · 버전 · 패치노트
# ======================================================================
def test_v2212_p6_version_and_patchnotes() -> None:
    import re

    from app import paths

    check("P6 paths 버전 2.2.12", paths.APP_VERSION == "2.2.12", paths.APP_VERSION)
    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    bridge = (ROOT / "ui" / "bridge.js").read_text(encoding="utf-8")
    check("P6 정적 배지 v2.2.12", 'id="tb-ver" type="button" title="업데이트 내역 보기">v2.2.12<' in html)

    def _first_note(text: str) -> str:
        rows = re.findall(r"\{\s*date:[^\n]*\}", text)
        return rows[0] if rows else ""

    top = _first_note(bridge)
    check("P6 패치노트 맨 위 v2.2.12", "v2.2.12" in top, top[:90])
    check("P6 패치노트 문구", "서든 실행·해상도 전환 때 창이 멈추던 문제" in top, top[:90])
    check("P6 버전 폴백 2.2.12", "String(v || '2.2.12')" in bridge)
    web = ROOT.parent / "sa-aim-web" / "assets" / "patchnotes.js"
    if web.exists():
        notes = web.read_text(encoding="utf-8")
        wtop = _first_note(notes)
        check("P6 웹 현재 버전 2.2.12", "CURRENT = '2.2.12'" in notes,
              notes.split("CURRENT", 1)[-1][:40].strip())
        check("P6 웹 패치노트 맨 위", "v2.2.12" in wtop and wtop == top.replace("ver: 'v2.2.12'", "ver: 'v2.2.12'"),
              wtop[:90])
        check("P6 웹 패치노트 문구 같음", wtop.count("what:") == 1 and
              "서든 실행·해상도 전환 때 창이 멈추던 문제" in wtop, wtop[:90])


def test_v2212_p7_message_timeout() -> None:
    """P7 — SendMessage 대신 SendMessageTimeout(SMTO_ABORTIFHUNG) 를 쓴다."""
    from app import winutil

    win = (ROOT / "app" / "winutil.py").read_text(encoding="utf-8")
    api = (ROOT / "app" / "api.py").read_text(encoding="utf-8")
    check("P7 SendMessageTimeoutW 서명", '"SendMessageTimeoutW"' in win)
    check("P7 SMTO_ABORTIFHUNG", "SMTO_ABORTIFHUNG = 0x0002" in win)
    check("P7 api.drag_window 가 시간 제한 판을 씀",
          "winutil.send_message_timeout(handle, 0x00A1, 2, 0" in api)
    check("P7 api.drag_window 에 맨 SendMessageW 없음", "SendMessageW(  # type: ignore" not in api)

    class _FakeMsg:
        def __init__(self, ret=1):
            self.ret = ret
            self.args = None

        def SendMessageTimeoutW(self, *a):
            self.args = a
            return self.ret

        def ReleaseCapture(self):
            return 1

    fake = _FakeMsg(1)
    winutil._NT_LIBS["user32"] = fake
    with _patch_nt(winutil):
        fn = getattr(winutil, "send_message_timeout", None)
        check("P7 send_message_timeout 추가", callable(fn))
        if callable(fn):
            ok = fn(4321, 0x00A1, 2, 0)
            check("P7 메시지 전송 성공", ok.get("ok") is True, str(ok))
            flags = fake.args[4] if fake.args else 0
            check("P7 플래그에 ABORTIFHUNG", bool(flags & 0x0002), f"flags=0x{flags:04X}")
            fake.ret = 0
            bad = fn(4321, 0x00A1, 2, 0)
            check("P7 응답 없음이면 실패로 돌려줌", bad.get("ok") is False, str(bad))


# ======================================================================
# UI
# ======================================================================
def _boot(page, state: dict, extra_js: str = "", wait_ms: int = 1300):
    page.add_init_script(mock_js(state))
    if extra_js:
        page.add_init_script(extra_js)
    page.goto((ROOT / "ui" / "index.html").as_uri())
    page.wait_for_selector("#app-splash", state="hidden", timeout=20000)
    page.wait_for_timeout(wait_ms)
    return page


def _unsigned_state() -> dict:
    state = build_state(signed_in=False)
    state["digest"]["show"] = False
    state["account"] = {**(state.get("account") or {}), "signed_in": False}
    state["onboarding"] = {**(state.get("onboarding") or {}), "needed": False}
    return state


_EXTRA = """
window.__CALLS = window.__CALLS || [];
const _api = window.pywebview.api;
['minimize_window','start_window_drag','end_window_drag','move_window'].forEach((name) => {
  const orig = _api[name];
  _api[name] = async (...args) => { window.__CALLS.push([name].concat(args)); return orig ? orig(...args) : {ok:true}; };
});
"""


def test_v2212_u1_gate_keeps_titlebar() -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1200, "height": 750})
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        _boot(page, _unsigned_state(), _EXTRA, 1400)
        geo = page.evaluate("""() => {
          const bar = document.getElementById('titlebar').getBoundingClientRect();
          const hit = (x, y) => { const e = document.elementFromPoint(x, y); return e ? (e.closest('#titlebar') ? 'titlebar' : (e.id || e.tagName)) : 'none'; };
          const close = document.getElementById('win-close').getBoundingClientRect();
          const min = document.getElementById('win-min').getBoundingClientRect();
          return {
            gate: document.getElementById('auth-mask').classList.contains('gate'),
            shown: document.getElementById('auth-mask').classList.contains('show'),
            maskTop: document.getElementById('auth-mask').getBoundingClientRect().top,
            barBottom: bar.bottom,
            barHit: hit(bar.left + 6, bar.top + bar.height / 2),
            closeHit: (() => { const e = document.elementFromPoint(close.left + close.width/2, close.top + close.height/2);
                               return e ? !!e.closest('#win-close') : false; })(),
            minHit: (() => { const e = document.elementFromPoint(min.left + min.width/2, min.top + min.height/2);
                             return e ? !!e.closest('#win-min') : false; })(),
          };
        }""")
        check("U1 로그인 게이트가 떠 있다", geo["gate"] and geo["shown"], str(geo))
        check("U1 게이트는 제목줄 아래부터", abs(geo["maskTop"] - geo["barBottom"]) <= 1.5, str(geo))
        check("U1 제목줄이 클릭된다", geo["barHit"] == "titlebar", str(geo))
        check("U1 ✕ 버튼이 눌린다", geo["closeHit"] is True, str(geo))
        check("U1 — 버튼이 눌린다", geo["minHit"] is True, str(geo))

        try:
            page.click("#win-min", timeout=1500)
        except Exception as exc:  # v2.2.11 처럼 게이트가 가로채는 경우
            check("U1 최소화 버튼 클릭 가능", False, str(exc).splitlines()[0][:80])
        page.wait_for_timeout(250)
        calls = page.evaluate("() => window.__CALLS.map(c => c[0])")
        check("U1 게이트 위에서 최소화", "minimize_window" in calls, str(calls))
        check("U1 오류 없음", not errors, str(errors[:2]))
        browser.close()


def test_v2212_u2_close_confirm_above_gate() -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1200, "height": 750})
        _boot(page, _unsigned_state(), _EXTRA, 1400)
        try:
            page.click("#win-close", timeout=1500)
        except Exception as exc:
            check("U2 ✕ 버튼 클릭 가능", False, str(exc).splitlines()[0][:80])
        page.wait_for_timeout(300)
        shown = page.evaluate("""() => {
          const m = document.getElementById('close-mask');
          const r = m.getBoundingClientRect();
          const e = document.elementFromPoint(r.left + r.width/2, r.top + 8);
          return {show: m.classList.contains('show'), z: getComputedStyle(m).zIndex, top: !!e};
        }""")
        check("U2 게이트 위에서 ✕ → 확인창", shown["show"] is True, str(shown))
        check("U2 확인창이 게이트보다 위", int(shown["z"]) > 70, str(shown))
        browser.close()


def test_v2212_u3_titlebar_drag() -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1200, "height": 750})
        _boot(page, _unsigned_state(), _EXTRA, 1400)
        bar = page.evaluate("""() => { const r = document.getElementById('titlebar').getBoundingClientRect();
          return {x: r.left + 8, y: r.top + r.height / 2}; }""")
        page.mouse.move(bar["x"], bar["y"])
        page.mouse.down()
        page.mouse.move(bar["x"] + 30, bar["y"] + 20, steps=4)
        page.wait_for_timeout(200)
        page.mouse.up()
        page.wait_for_timeout(200)
        calls = page.evaluate("() => window.__CALLS.map(c => c[0])")
        check("U3 게이트 위에서 제목줄 드래그", "start_window_drag" in calls, str(calls))
        browser.close()


def test_v2212_u4_patchnotes_top() -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1200, "height": 750})
        _boot(page, build_state(), _EXTRA, 1200)
        page.evaluate("() => window.AL.openPatchNotes()")
        page.wait_for_timeout(300)
        rows = page.evaluate("""() => [...document.querySelectorAll('#pn-list .pn-row')].map(r => ({
            ver: (r.querySelector('.pn-ver')||{}).textContent, what: (r.querySelector('.pn-what')||{}).textContent,
            isNew: r.classList.contains('new') }))""")
        check("U4 내역 첫 줄 v2.2.12", bool(rows) and rows[0]["ver"] == "v2.2.12", str(rows[:2]))
        check("U4 첫 줄이 새 버전 표시", bool(rows) and rows[0]["isNew"] is True, str(rows[:1]))
        check("U4 둘째 줄 v2.2.11", len(rows) > 1 and rows[1]["ver"] == "v2.2.11", str(rows[:2]))
        badge = page.evaluate("() => document.getElementById('tb-ver').textContent")
        check("U4 배지 v2.2.12", badge.strip() == "v2.2.12", badge)
        browser.close()


def test_v2212_u5_bridge_pill() -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1200, "height": 750})
        _boot(page, build_state(), _EXTRA, 1200)
        try:
            page.evaluate("() => window.AL.setBridgePill('앱 연결 실패')")
        except Exception as exc:
            check("U5 setBridgePill 존재", False, str(exc).splitlines()[0][:80])
        off = page.evaluate("""() => ({text: document.getElementById('tb-pill-text').textContent,
            off: document.getElementById('tb-pill').classList.contains('off')})""")
        check("U5 실패 표시", off["text"] == "앱 연결 실패" and off["off"] is True, str(off))
        page.evaluate("() => window.AL.applyState(window.AL.state)")
        page.wait_for_timeout(150)
        back = page.evaluate("""() => ({text: document.getElementById('tb-pill-text').textContent,
            off: document.getElementById('tb-pill').classList.contains('off')})""")
        check("U5 상태가 오면 해제", back["off"] is False and back["text"] != "앱 연결 실패", str(back))
        browser.close()


_FAIL_BOOT = """
window.__BOOTN = 0;
(() => {
  const api = (window.pywebview || {}).api || {};
  api.bootstrap = async () => { window.__BOOTN += 1; return {ok: false, message: '앱 데이터를 불러오지 못했습니다'}; };
  window.pywebview = window.pywebview || {};
  window.pywebview.api = api;
})();
"""


def test_v2212_u6_boot_failure_pill_retry() -> None:
    """U6 — 부팅 실패: '연결 확인 중' 에 머무르지 않고 '연결 실패 · 다시 시도' · 누르면 재시도."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1200, "height": 750})
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.add_init_script(mock_js(build_state()))
        page.add_init_script(_EXTRA)
        page.add_init_script(_FAIL_BOOT)
        page.goto((ROOT / "ui" / "index.html").as_uri() + "?boottimeout=3000")
        page.wait_for_timeout(2500)
        st = page.evaluate("""() => ({text: document.getElementById('tb-pill-text').textContent,
            off: document.getElementById('tb-pill').classList.contains('off'),
            err: (() => { const e = document.getElementById('al-bridge-error');
                          return !!e && e.style.display !== 'none'; })(),
            real: window.AL.real, bootn: window.__BOOTN}) """)
        check("U6 실패 시 '연결 실패 · 다시 시도'", st["text"] == "연결 실패 · 다시 시도", str(st))
        check("U6 실패 배지 off 표시", st["off"] is True, str(st))
        check("U6 오류 화면도 뜼다", st["err"] is True, str(st))
        check("U6 AL.real=false", st["real"] is False, str(st))

        try:
            page.click("#tb-pill", timeout=1500)
        except Exception as exc:
            check("U6 배지 클릭 가능", False, str(exc).splitlines()[0][:80])
        page.wait_for_timeout(900)
        st2 = page.evaluate("""() => ({text: document.getElementById('tb-pill-text').textContent,
            bootn: window.__BOOTN}) """)
        check("U6 배지를 누르면 다시 연결", st2["bootn"] >= 2, str(st2))
        check("U6 재시도 중 표시 또는 재실패", st2["text"] in ("다시 연결 중…", "연결 실패 · 다시 시도"), str(st2))

        # 브리지 함수는 살아 있으니 부팅이 실패해도 창은 움직인다
        bar = page.evaluate("""() => { const r = document.getElementById('titlebar').getBoundingClientRect();
            return {x: r.left + 6, y: r.top + r.height / 2}; }""")
        page.mouse.move(bar["x"], bar["y"])
        page.mouse.down()
        page.mouse.move(bar["x"] + 25, bar["y"] + 15, steps=3)
        page.mouse.up()
        page.wait_for_timeout(200)
        calls = page.evaluate("() => window.__CALLS.map(c => c[0])")
        check("U6 부팅 실패에도 창 드래그", "start_window_drag" in calls, str(calls))

        conf = page.evaluate("() => window.AL.confirmClose()")
        check("U6 브리지 죽으면 확인창 대신 닫게 둠", conf is False, str(conf))
        check("U6 오류 없음", not errors, str(errors[:2]))
        browser.close()


def test_v2212_u7_close_always_possible() -> None:
    """U7 — 게이트·부팅 실패와 무관하게 ✕ 는 항상 반응하고, '프로그램 종료' 가 먹힌다."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1200, "height": 750})
        _boot(page, _unsigned_state(), _EXTRA, 1200)
        for sel in ("#win-close", "#close-quit"):
            try:
                page.click(sel, timeout=1500)
            except Exception as exc:
                check("U7 " + sel + " 클릭 가능", False, str(exc).splitlines()[0][:80])
            page.wait_for_timeout(250)
        page.wait_for_timeout(350)
        calls = page.evaluate("() => window.__CALLS.map(c => c[0])")
        check("U7 게이트 위 '프로그램 종료' → close_window", "close_window" in calls, str(calls))
        browser.close()


def main() -> int:
    for fn in (test_v2212_p1_source_contract, test_v2212_p2_guard_loop,
               test_v2212_p3_background_places_are_async, test_v2212_p4_closing_handler,
               test_v2212_p5_request_close_fallback, test_v2212_p6_version_and_patchnotes,
               test_v2212_p7_message_timeout,
               test_v2212_u1_gate_keeps_titlebar, test_v2212_u2_close_confirm_above_gate,
               test_v2212_u3_titlebar_drag, test_v2212_u4_patchnotes_top,
               test_v2212_u5_bridge_pill, test_v2212_u6_boot_failure_pill_retry,
               test_v2212_u7_close_always_possible):
        fn()
    return report()


if __name__ == "__main__":
    raise SystemExit(main())

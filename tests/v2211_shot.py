"""v2.2.11 화면 캡처 — 내 계정 칸 편집(2번째 칸) · 저장 후 · 조회 중지(✕).

    LD_LIBRARY_PATH=/workspace/.pwlibs/lib \\
    PLAYWRIGHT_BROWSERS_PATH=/workspace/.pw-browsers \\
    python3 tests/v2211_shot.py

결과는 downloads/v2211-*.png 에 저장한다.  가명 데이터만 쓴다.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from v2_fixtures import build_state, mock_js  # noqa: E402

OUT = Path("/workspace/downloads")
OUT.mkdir(parents=True, exist_ok=True)

BAR = "#br-accounts"

_CANCEL_JS = r"""
window.__CANCEL = {task: null, resolve: null};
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


def _boot(page, state: dict, extra_js: str = "") -> None:
    page.add_init_script(mock_js(state))
    if extra_js:
        page.add_init_script(extra_js)
    page.goto((ROOT / "ui" / "index.html").as_uri())
    page.wait_for_selector("#app-splash", state="hidden", timeout=20000)
    page.wait_for_timeout(700)
    page.evaluate("()=>{const m=document.getElementById('auth-mask'); if(m) m.classList.remove('show');}")
    page.evaluate("""()=>{document.querySelectorAll('.screen').forEach(s=>{s.hidden=(s.id!=='s-barracks')});
      document.querySelectorAll('.nav-item').forEach(b=>b.classList.toggle('on',b.dataset.screen==='barracks'));
      if(window.AL&&AL.onScreen) AL.onScreen('barracks');}""")
    page.wait_for_timeout(350)


def capture() -> list[str]:
    from playwright.sync_api import sync_playwright

    state = build_state()
    state["digest"]["show"] = False
    produced: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])

        # ---------- ① 계정 칸 편집 (2번째 칸) ----------
        page = browser.new_page(viewport={"width": 1200, "height": 750}, device_scale_factor=2)
        _boot(page, state)
        page.click(f'{BAR} [data-acct-edit="1"]')
        page.wait_for_timeout(200)
        page.keyboard.press("Control+a")
        page.keyboard.type("새계정02", delay=30)
        page.wait_for_timeout(200)
        path = OUT / "v2211-acct-edit.png"
        page.query_selector(BAR).screenshot(path=str(path))
        produced.append(str(path))
        page.screenshot(path=str(OUT / "v2211-acct-edit-full.png"))
        produced.append(str(OUT / "v2211-acct-edit-full.png"))

        # ---------- ② 엔터로 저장된 뒤 ----------
        page.keyboard.press("Enter")
        page.wait_for_timeout(800)
        path = OUT / "v2211-acct-saved.png"
        page.query_selector(BAR).screenshot(path=str(path))
        produced.append(str(path))
        page.close()

        # ---------- ③ 조회 중지(✕) ----------
        page = browser.new_page(viewport={"width": 1200, "height": 750}, device_scale_factor=2)
        _boot(page, state, _CANCEL_JS)
        page.click("#br-refresh")
        page.wait_for_timeout(400)
        path = OUT / "v2211-cancel-busy.png"
        page.screenshot(path=str(path))
        produced.append(str(path))
        path = OUT / "v2211-cancel-card.png"
        page.query_selector("#busy .bz-card").screenshot(path=str(path))
        produced.append(str(path))
        page.click("#busy-cancel")
        page.wait_for_timeout(400)
        path = OUT / "v2211-cancel-done.png"
        page.screenshot(path=str(path))
        produced.append(str(path))
        page.close()
        browser.close()
    return produced


if __name__ == "__main__":
    for item in capture():
        print(item)

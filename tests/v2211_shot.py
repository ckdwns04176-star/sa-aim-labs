"""v2.2.11 — 내 계정 칸 [✕ 비우기] 버튼 화면 캡처 (검수용).

    LD_LIBRARY_PATH=/workspace/.pwlibs/lib \
    PLAYWRIGHT_BROWSERS_PATH=/workspace/.pw-browsers \
    python3 tests/v2211_shot.py [출력경로]
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from v2_fixtures import build_state, mock_js  # noqa: E402


def capture(out: Path) -> Path:
    from playwright.sync_api import sync_playwright

    state = build_state()                    # 가명 닉네임(스나이퍼01·시티캣)
    state["digest"]["show"] = False
    state["onboarding"] = {"needed": False}
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1440, "height": 880})
        page.add_init_script(mock_js(state))
        page.goto((ROOT / "ui" / "index.html").as_uri())
        page.wait_for_selector("#app-splash", state="hidden", timeout=20000)
        page.wait_for_timeout(700)
        page.evaluate("()=>{const m=document.getElementById('auth-mask'); if(m) m.classList.remove('show');"
                      "document.querySelectorAll('.mask.show').forEach(m=>m.classList.remove('show'));}")
        page.evaluate("""()=>{document.querySelectorAll('.screen').forEach(s=>{s.hidden=(s.id!=='s-barracks')});
          document.querySelectorAll('.nav-item').forEach(b=>b.classList.toggle('on',b.dataset.screen==='barracks'));
          if(window.AL&&AL.onScreen) AL.onScreen('barracks');}""")
        page.wait_for_timeout(400)
        page.hover('#br-accounts .acct-slot[data-acct="1"]')   # 2번 칸 — ✕ 가 보이게
        page.wait_for_timeout(350)
        out.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(out))
        browser.close()
    return out


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/workspace/downloads/v2211-acct-delete.png")
    print(capture(target))

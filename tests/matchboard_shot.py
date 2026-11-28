"""v2.1.0 매치 보드 시안 캡처 — 1440×880 (대기실 5인 · 10인 매치).

    LD_LIBRARY_PATH=/workspace/.pwlibs/lib \
    PLAYWRIGHT_BROWSERS_PATH=/workspace/.pw-browsers \
    python3 tests/matchboard_shot.py

결과: downloads/sa-aim-labs/shots-matchboard/lobby.png · match10.png
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from v2_fixtures import build_state, mock_js  # noqa: E402

OUT = Path("/workspace/downloads/sa-aim-labs/shots-matchboard")


def settle(page) -> None:
    page.wait_for_selector("#app-splash", state="hidden", timeout=20000)
    page.wait_for_timeout(700)
    for mask in ("digest-mask", "onb-mask", "update-mask", "nick-mask", "auth-mask"):
        if page.evaluate(f"()=>document.getElementById('{mask}')?.classList.contains('show')"):
            btn = page.query_selector(f"#{mask} [data-close], #{mask} .x")
            if btn:
                btn.click()
                page.wait_for_timeout(200)


def main() -> int:
    from playwright.sync_api import sync_playwright

    OUT.mkdir(parents=True, exist_ok=True)
    state = build_state()
    state["digest"]["show"] = False
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1440, "height": 880}, device_scale_factor=1)
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("console", lambda msg: errors.append("console:" + msg.text) if msg.type == "error" else None)
        page.add_init_script(mock_js(state))
        page.goto((ROOT / "ui" / "index.html").as_uri())
        settle(page)

        page.click('.nav-item[data-screen="matchboard"]')
        page.wait_for_timeout(650)
        bad = [e for e in errors if "match_board" not in e]
        page.screenshot(path=str(OUT / "lobby.png"))
        info_lobby = page.evaluate(
            """()=>{const s=document.getElementById('s-matchboard');
                 const m=document.querySelector('.main').getBoundingClientRect();
                 const rail=document.getElementById('ad-rail').getBoundingClientRect();
                 const bot=document.getElementById('ad-bottom').getBoundingClientRect();
                 const head=document.querySelector('#s-matchboard .head').getBoundingClientRect();
                 const cards=[...document.querySelectorAll('#mb-lobby .mb-pc')].map(e=>Math.round(e.getBoundingClientRect().height));
                 const rows=[...document.querySelectorAll('#mb-lobby .mb-map-row')].map(e=>Math.round(e.getBoundingClientRect().height));
                 return {scroll:s.scrollHeight-s.clientHeight, clientH:s.clientHeight,
                   main:{w:Math.round(m.width),h:Math.round(m.height)},
                   rail:{x:Math.round(rail.x),w:Math.round(rail.width),h:Math.round(rail.height)},
                   bottom:{y:Math.round(bot.y),h:Math.round(bot.height),w:Math.round(bot.width)},
                   head:{w:Math.round(head.width),h:Math.round(head.height)},
                   cards,rows,
                   viewW:innerWidth,viewH:innerHeight};}"""
        )

        page.click('#mb-mode button[data-mode="match10"]')
        page.wait_for_timeout(620)
        page.screenshot(path=str(OUT / "match10.png"))
        info_match = page.evaluate(
            """()=>{const s=document.getElementById('s-matchboard');
                 const rows=[...document.querySelectorAll('#mb-match10 .mb-row')].map(e=>Math.round(e.getBoundingClientRect().height));
                 const cols=[...document.querySelectorAll('#mb-match10 .mb-col')].map(e=>Math.round(e.getBoundingClientRect().width));
                 const overflow=[...document.querySelectorAll('#mb-match10 .mb-row')].filter(e=>e.scrollWidth>e.clientWidth+1).length;
                 const names=[...document.querySelectorAll('#mb-match10 .mb-rname .n')].map(e=>e.textContent);
                 const chips=[...document.querySelectorAll('#mb-match10 .mb-wl i')].length;
                 const badNames=names.filter(n=>n.includes('휴가중'));
                 return {scroll:s.scrollHeight-s.clientHeight, rows, cols, overflow, names, chips, badNames};}"""
        )
        page.click('#mb-mode button[data-mode="lobby"]')
        page.wait_for_timeout(400)
        copy = page.evaluate("()=>window.MatchBoard ? window.MatchBoard.copyText().slice(0,400) : 'NO'")
        print("lobby:", json.dumps(info_lobby, ensure_ascii=False))
        print("match10:", json.dumps(info_match, ensure_ascii=False))
        print("copy:", copy.replace("\n", " | "))
        print("errors:", bad[:5])
        browser.close()
    print(OUT / "lobby.png")
    print(OUT / "match10.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Alert pool at 390x844 and 1280x800, offline: list, settings, badge, and a tap that ends at the pool on its own chain.
Run: python3 lp_terminal/tests/check_alerts_layout.py [screenshot-dir]
"""
import json
import os
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
os.environ.update(LP_OFFLINE="1", LP_PRACTICE_MODE="true")

from lp_terminal import web  # noqa: E402
from lp_terminal.core import pool_alerts  # noqa: E402
from lp_terminal.tests.check_arena_layout import CONTRAST, FIT, TOUCH  # noqa: E402


def row(pool, sym, h1, h24, tvl, level="OPEN"):
    return {"pool": pool, "token": "T" + pool, "symbol": sym, "feePctDay": {"1h": h1, "24h": h24}, "tvlUsd": tvl, "verdict": {"level": level}}


def main(shots: Path | None) -> int:
    from playwright.sync_api import sync_playwright
    fails = []

    def ok(cond, name):
        if not cond:
            fails.append(name)

    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        web.init_runtime()
        web.DATA = Path(tmp)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{srv.server_port}/"
        browser = pw.chromium.launch(headless=True, executable_path=os.getenv("CHROME_BIN"))
        for w, h in ((390, 844), (1280, 800)):
            (web.DATA / "pool_alerts.json").unlink(missing_ok=True)
            page = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=2 if shots else 1).new_page()
            page.set_default_timeout(8000)
            page.on("pageerror", lambda e: fails.append("pageerror " + str(e)))
            page.route("**/api/trade/**", lambda r: (fails.append("sent " + r.request.url), r.abort()))

            def look(name):
                page.wait_for_timeout(150)
                for label, js in (("overflow", FIT), ("contrast", CONTRAST), *((("touch", TOUCH),) if w < 761 else ())):
                    bad = page.evaluate(js, "#modalCard")
                    ok(not bad, f"{w} {name} {label} {bad}")
                if shots:
                    page.screenshot(path=str(shots / f"alerts-{name}-{w}.png"))

            def opener():
                if w < 761:
                    page.click("#bottomnav [data-view=notes]")
                    page.click("#viewNotes [data-openalerts]")
                else:
                    page.click("nav:not(.bottomnav) [data-view=pools]")
                    page.click("#viewPools [data-openalerts]")
                page.wait_for_selector("#palSave")

            page.goto(url)
            page.wait_for_function("() => window.__elyStarted && state.cfg")
            opener()
            ok("Belum ada pool" in page.inner_text("#modalCard"), f"{w} empty")
            look("kosong")
            page.click("#palClose")
            pool_alerts.check(web.DATA, "solana", [row("solpool", "NAMAKOINPANJANGSEKALIBANGET", 58.5, 12, 1234567), row("b", "KOIN", 20, 14, 8000, "CAREFUL")])
            page.reload()
            page.wait_for_function("() => [...document.querySelectorAll('[data-alertcount]')].some(b => b.textContent === '2')")
            opener()
            text = page.inner_text("#modalCard")
            ok("KOIN" in text and "14%" in text and text.count("baru\n") + text.count("baru ") >= 1 and "ada catatan risiko" in text, f"{w} list {text[:300]}")
            ok(page.evaluate("[...document.querySelectorAll('[data-alertcount]')].every(b => !b.textContent)"), f"{w} badge gone once seen")
            look("daftar")
            page.fill("#palFee", "abc")
            page.click("#palSave")
            page.wait_for_selector("#palMsg.warn")
            ok(page.input_value("#palFee") == "abc", f"{w} a mistake keeps the form")
            page.fill("#palFee", "12,5")
            page.uncheck("#palC_ink")
            page.click("#palSave")
            page.wait_for_selector("#palMsg >> text=Tersimpan")
            cfg = json.loads((web.DATA / "pool_alerts.json").read_text())["config"]
            ok(cfg["minFeePctDay"] == 12.5 and "ink" not in cfg["chains"] and len(cfg["chains"]) == 4, f"{w} saved {cfg}")
            look("simpan")
            page.click("[data-pal=solpool]")
            page.wait_for_selector("html[data-chain=solana]")
            page.wait_for_function("() => window.__elyStarted && state.view === 'pools' && document.querySelector('#q').value === 'solpool'")
            page.wait_for_timeout(300)
            ok(page.locator("#modal").is_hidden(), f"{w} ends at the pool")
            page.context.close()
        browser.close()
        srv.shutdown()
    print("FAIL\n  " + "\n  ".join(fails) if fails else "PASS alerts")
    return int(bool(fails))


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]) if len(sys.argv) > 1 else None))

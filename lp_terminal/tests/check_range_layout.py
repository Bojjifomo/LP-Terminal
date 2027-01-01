"""The open-LP form with measured ranges in a real browser at 390x844 and 1280x800, offline.

Run: python3 lp_terminal/tests/check_range_layout.py [screenshot-dir]
"""
import os
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
os.environ.update(LP_OFFLINE="1", LP_PRACTICE_MODE="true")

from lp_terminal import web  # noqa: E402
from lp_terminal.core import paper_arena as pa, ta_range  # noqa: E402
from lp_terminal.tests.check_arena_layout import CANNED, CONTRAST, FIT, ROW, TOUCH  # noqa: E402


def main(shots: Path | None):
    from playwright.sync_api import sync_playwright
    failed = False
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        web.init_runtime()
        web.DATA = Path(tmp)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{srv.server_port}/"
        browser = pw.chromium.launch(headless=True, executable_path=os.getenv("CHROME_BIN"))
        for w, h in ((390, 844), (1280, 800)):
            web._ARENA.clear()
            bars = pa.sample_candles(bars=700, t_end=time.time(), sec=3600)
            feed = ta_range.CandleFeed(lambda c, p, t, tf: bars, spacing=0)
            web.get_arena().feed = feed
            web._POOL_CACHE["elysium"] = {"rows": [ROW] + [{**ROW, "pool": f"0x{i}"} for i in range(12)]}
            feed.fetch("elysium", ROW["pool"], ROW["token"], "1h")
            fails, override = [], {}
            page = browser.new_page(viewport={"width": w, "height": h}, device_scale_factor=2 if shots else 1)
            page.on("pageerror", lambda e: fails.append("pageerror " + str(e)))
            page.on("dialog", lambda d: (fails.append("dialog " + d.message), d.dismiss()))

            def route(r):
                path = "/" + r.request.url.split("/", 3)[3].split("?")[0]
                if not r.request.url.startswith(url) or path.startswith("/api/trade/"):
                    fails.append("forbidden request " + r.request.url)
                    return r.abort()
                got = override.get(path) or CANNED.get(path)
                return r.fulfill(json=got) if got else r.continue_()

            def ok(cond, name):
                if not cond:
                    fails.append(name)

            def look(name):
                for label, js in (("overflow", FIT), ("contrast", CONTRAST), *((("touch", TOUCH),) if w < 761 else ())):
                    bad = page.evaluate(js, "#zBench")
                    ok(not bad, f"{name} {label} {bad}")
                if shots:
                    page.locator("#modalCard").screenshot(path=str(shots / f"{name}-{w}.png"))

            page.route("**/*", route)
            page.goto(url)
            if w < 761:                                    # the phone starts on its positions
                page.wait_for_selector("#viewHome .sk-hero")
                page.click("#bottomnav [data-view=pools]")
            page.wait_for_selector(".pcard" if w < 761 else "#pools tr[data-pool]")
            page.evaluate("openZap(state.data.rows[0], 1500)")
            page.wait_for_selector(".rb-pick")
            ok(page.locator(".rb-pick").count() == 3, "three ranges")
            ok(page.locator("#zCounterThesis,#zVolTriage,#zRegime").count() == 0, "no reason fields")
            look("range")
            page.locator(".rb-pick").nth(1).click()
            page.wait_for_selector(".rb-pick:nth-child(2)[aria-pressed=true]")
            ok(page.input_value("#zBottom") == page.locator(".rb-pick").nth(1).get_attribute("data-bottom"), "pick fills the form")
            ok("dari 100 hari" in page.inner_text("#rbBody"), "says how often it held")
            page.click(".rb summary")
            look("range-source")
            page.click("#zSkip")                          # logs without asking for a reason
            page.wait_for_selector("#zMsg >> text=Logged")
            for name, body in (("loading", {"ok": False, "status": "loading", "lossPct": 20}), ("error", {"ok": False, "status": "error", "error": "Data harga gagal diambil.", "lossPct": 20}),
                               ("new", {"ok": False, "status": "ok", "error": "Baru ada 20 jam data harga, butuh minimal 72 jam buat dibandingin.", "lossPct": 20})):
                override["/api/range-bench"] = body
                page.evaluate("openZap(state.data.rows[0], 1500)")
                page.wait_for_selector("#rbLoss b")
                ok(page.locator("#rbRetry").count() == (0 if name == "loading" else 1), name + " retry")
                look("range-" + name)
            page.evaluate("openZap(state.data.rows[0], 1500); openRiskRoadmap()")
            page.wait_for_timeout(600)                    # the replaced form's delayed ladder plan must stay quiet
            page.wait_for_selector("#rrOut")
            ok(page.locator("#rrRegime,#rrAtr").count() == 0, "calculator has no invented regime")
            page.evaluate("""() => { window.__done = false; confirmLive("open", { symbol: "ABC", usd: 5000 }).then(() => { window.__done = true; }); }""")
            ok(page.locator("#signOff").is_enabled() and page.locator("#liveReview input").count() == 0, "live confirm needs no notes")
            page.click("#signOff")
            ok(page.evaluate("window.__done"), "live confirm resolves")
            page.evaluate("""() => { confirmLive("swap", { symbol: "ABC", slippage: 9 }).catch(() => {}); }""")
            ok(page.locator("#signOff").is_disabled(), "slippage limit still blocks")
            print(f"{w}x{h}", "PASS" if not fails else fails)
            failed |= bool(fails)
            page.close()
        browser.close()
        srv.shutdown()
    return 1 if failed else 0


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if out:
        out.mkdir(parents=True, exist_ok=True)
    sys.exit(main(out))

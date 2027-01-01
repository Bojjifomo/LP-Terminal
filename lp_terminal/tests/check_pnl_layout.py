"""Catatan: the profit curve, the calendar and the PnL alert, 390x844 and 1280x800, offline.
Run: python3 lp_terminal/tests/check_pnl_layout.py [screenshot-dir]
"""
import json
import os
import random
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
os.environ.update(LP_OFFLINE="1", LP_PRACTICE_MODE="true")

from lp_terminal import web  # noqa: E402
from lp_terminal.tests.check_arena_layout import CONTRAST, FIT, TOUCH  # noqa: E402
from lp_terminal.tests.check_phone_layout import BOOK, NOW, pf, pos  # noqa: E402
from lp_terminal.tests.test_pnl_calendar import seed  # noqa: E402

COINS = ("CONTOHA", "CONTOHB", "CONTOHC", "NAMAKOINPANJANGSEKALI", "CONTOHD")
RULE = {"alertUp": 15, "alertDown": -10, "alertTold": {"down": -10}, "sl": -20, "status": "armed", "checkedAt": NOW - 12}


def sample():
    rnd, day = random.Random(4), 86400
    book = [(rnd.choice(COINS), 400, 400 + rnd.gauss(3, 26), rnd.uniform(0.02, 17) * day) for _ in range(26)] + [("CONTOHA", 400, 612.4, 6.2 * day), ("CONTOHB", 400, 281, 9.4 * day)]
    old = [{"ts": NOW - rnd.uniform(18, 70) * day, "chain": "rh", "symbol": rnd.choice(COINS), "pnlUsd": round(rnd.gauss(0, 30), 2)} for _ in range(45)]
    return book, old + [{"ts": NOW - 35 * day, "chain": "solana", "symbol": "CONTOHD", "pnlUsd": -1234.5}]


def main(shots: Path | None) -> int:
    from playwright.sync_api import sync_playwright
    fails = []

    def ok(cond, name):
        if not cond:
            fails.append(name)

    book, old = sample()
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        web.init_runtime()
        web.DATA = Path(tmp)
        seed(web.DATA, book)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{srv.server_port}/"
        browser = pw.chromium.launch(headless=True, executable_path=os.getenv("CHROME_BIN"))
        saved, asked = [], []

        def portfolio(route):
            chain = route.request.url.split("chain=")[1].split("&")[0]
            route.fulfill(json=pf([pos("e1", "CONTOHA", 1150, -11.2)], {"e1": RULE}) if chain == "elysium" else {**BOOK["xlayer"], "rows": []})

        def config(route):
            got = route.fetch()
            route.fulfill(json={**got.json(), "wallet": "0x1", "trade": {"enabled": True, "wallet": "0x1", "local": True, "practice": False}})

        def rule(route):
            saved.append(route.request.post_data_json)
            route.fulfill(json={"ok": True, "auto": {"rules": {"e1": RULE}, "global": {}}})

        for name, w, h in (("phone", 390, 844), ("wide", 1280, 800)):
            page = browser.new_page(viewport={"width": w, "height": h}, device_scale_factor=2 if shots else 1)
            page.set_default_timeout(8000)
            page.on("pageerror", lambda e: fails.append("pageerror " + str(e)))
            page.on("dialog", lambda d: (asked.append(d.message), d.accept()))
            page.route("**/api/portfolio*", portfolio)
            page.route("**/api/config*", config)
            page.route("**/api/auto/rule*", rule)
            page.route("**/api/execution?*", lambda r: r.fulfill(json={"ok": True, "practice": False, "paused": False, "items": []}))
            page.route("**/api/trade/**", lambda r: (fails.append("sent " + r.request.url), r.fulfill(json={"ok": False})))

            def look(label, box):
                page.wait_for_timeout(120)
                for kind, js in (("overflow", FIT), ("contrast", CONTRAST)) + ((("touch", TOUCH),) if name == "phone" else ()):
                    bad = page.evaluate(js, box)
                    ok(not bad, f"{name} {label} {kind} {bad}")

            def shoot(label):
                if shots:
                    page.evaluate("document.querySelectorAll('#toasts > *, .toast').forEach(t => t.remove())")
                    page.screenshot(path=str(shots / f"pnl-{name}-{label}.png"))

            page.goto(url)
            page.wait_for_function("() => window.__elyStarted && state.cfg && state.pf && state.pf.rows.length")
            text = page.inner_text("#viewHome" if name == "phone" else "#pfCards")
            ok("Kabar PnL di +15% atau −10% (udah dikabarin)" in text, f"{name} the position says what it waits for {text[:300]}")
            page.evaluate("window.scrollTo(0, 0)")
            shoot("posisi")
            page.evaluate("openAuto(rowOf('e1'))")
            page.wait_for_selector("#aUp")
            look("auto", "#modal")
            ok(page.input_value("#aUp") == "15" and page.input_value("#aDown") == "10", f"{name} saved limits are filled in")
            shoot("auto")
            page.fill("#aSl", "")
            page.fill("#aUp", "25")
            asked.clear()
            page.click("#aSave")
            page.wait_for_timeout(200)
            ok(not asked, f"{name} an alert alone asks nothing {asked}")
            ok(saved and saved[-1]["alertUp"] == "25" and saved[-1]["alertDown"] == "10", f"{name} alert saved {saved[-1:]}")
            page.evaluate("document.querySelectorAll('dialog[open]').forEach(d => d.close()); document.getElementById('modal').classList.add('hidden')")

            with patch.object(web, "_closed_positions", lambda *a, **k: (old, [{"chain": "bnb", "kind": "journal"}])):
                page.click(("#bottomnav" if name == "phone" else "nav:not(.bottomnav)") + " [data-view=notes]")
                page.wait_for_selector(".pd-grid")
                page.wait_for_selector(".nj-big")
                box = page.locator("#pnlDays")
                ok("Bin bergaris" in box.inner_text() and "Tanpa" in box.inner_text(), f"{name} sources and best coin {box.inner_text()[:200]}")
                look("catatan", "#viewNotes")
                shoot("catatan")
                page.locator("#pdCurve").scroll_into_view_if_needed()
                b = page.locator("#pdCurve").bounding_box()
                rest = page.inner_text("#pdRead")
                page.mouse.move(b["x"] + b["width"] * .6, b["y"] + 60)
                ok(page.inner_text("#pdRead") != rest, f"{name} the curve can be read")
                page.mouse.move(b["x"] + b["width"] * .6, b["y"] - 40)
                ok(page.inner_text("#pdRead") == rest, f"{name} and goes back")
                # the days of every month together are the trades
                page.click("[data-days='0']")
                page.wait_for_function("() => document.querySelector('#notesMain [data-days=\"0\"]').className.includes('on')")
                while page.locator("[data-pd=prev]").is_enabled():
                    page.click("[data-pd=prev]")
                ok("rb" in page.inner_text("#pdCal") or page.locator("[data-pd=next]").is_enabled(), f"{name} months")
                page.evaluate("document.activeElement.blur()")
                while page.locator("[data-pd=next]").is_enabled():
                    page.click("[data-pd=next]")
                if page.locator("button.pd-day").count() < 4:       # early in the month
                    page.click("[data-pd=prev]")
                n = page.locator("button.pd-day").count()
                ok(n > 0, f"{name} days with trades {n}")
                page.locator("button.pd-day").last.click()
                page.wait_for_selector(".pd-list li")
                page.locator("button.pd-day").last.hover()
                look("hari", "#viewNotes")
                page.locator(".pd-month").scroll_into_view_if_needed()
                page.evaluate("document.querySelector('.pd-month').scrollIntoView({block: 'start'}); window.scrollBy(0, -150)")
                shoot("hari")
                page.locator("button.pd-day[aria-pressed=true]").click()
                ok(page.locator(".pd-list").count() == 0, f"{name} second tap closes it")
            page.close()
        # nothing closed yet, and a failed read
        for f in ("cash_ops.jsonl", "cash_tx.json"):
            (web.DATA / f).unlink()
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.on("pageerror", lambda e: fails.append("pageerror " + str(e)))
        page.goto(url)
        page.wait_for_function("() => window.__elyStarted && state.cfg")
        page.click("#bottomnav [data-view=notes]")
        page.wait_for_selector("#pnlDays >> text=muncul setelah ada posisi")
        page.route("**/api/pnl-days*", lambda r: r.abort())
        page.reload()
        page.wait_for_function("() => window.__elyStarted && state.cfg")
        page.click("#bottomnav [data-view=notes]")
        page.wait_for_selector("#pnlDays [data-pd=again]", timeout=8000)
        browser.close()
        srv.shutdown()
    print("FAIL\n  " + "\n  ".join(fails) if fails else "PASS pnl")
    return int(bool(fails))


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]) if len(sys.argv) > 1 else None))

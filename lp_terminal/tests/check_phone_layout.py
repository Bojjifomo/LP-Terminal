"""The phone: it opens on the positions of every chain, has four tabs, and a tap on a card ends at that position.
390x844 (and 1280x800 for the Catatan tab), offline.   Run: python3 lp_terminal/tests/check_phone_layout.py [screenshot-dir]
"""
import json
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
from lp_terminal.tests.check_arena_layout import CONTRAST, FIT, TOUCH  # noqa: E402

NOW = time.time()


def pos(pid, sym, usd, pct, state="in", quote="USDC"):
    return {"id": pid, "pool": "pool" + pid, "symbol": sym, "price": 98 if state == "in" else 80, "rangeMin": 90, "rangeMax": 120, "quoteSymbol": quote, "state": state,
            "valueUsd": usd, "depositUsd": usd, "feesUsd": 4, "claimedUsd": 0, "ilUsd": -2, "pnlUsd": usd * pct / 100, "pnlPct": pct,
            "positions": [{"tokenId": "123"}], "posCount": 1, "events": [], "inRangeCount": 1}


def pf(rows, rules=None, **more):
    return {"t": NOW, "rows": rows, "valueUsd": sum(r["valueUsd"] for r in rows), "pnlUsd": sum(r["pnlUsd"] for r in rows), "feesUsd": 4 * len(rows),
            "auto": {"rules": rules or {}, "global": {}}, "balances": {}, "phone": [], "autoCheckSec": 60, **more}


SL = {"sl": -20, "status": "armed", "checkedAt": NOW - 12}
BOOK = {
    "elysium": pf([pos("e1", "BESAR", 2060, 3.1)], {"e1": SL}),
    "rh": pf([pos("r1", "KELUAR", 1000, 6.9, "below", "ETH")], {"r1": {"trailStart": 5, "trailDrop": 2, "status": "armed", "checkedAt": NOW - 9}}),
    "solana": pf([pos("s1", "MACET", 1150, -18.4, quote="SOL")], {"s1": {**SL, "trouble": {"code": "price", "hit": False, "since": NOW - 240, "tries": 0}}}),
    "bnb": pf([], partial=True), "ink": pf([pos("i1", "POLOS", 12.5, 0.4)]), "xlayer": pf([]),
}


def seed_book(data: Path) -> None:
    """Two finished positions on Robinhood: one re-entered, one closed in another app."""
    usdg = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    ops, tx = [], {}
    for i, (act, pid, usd, mark, more) in enumerate([
            ("open", "a1", -500, {}, {"strategy": "Ladder 0 sampai -60%"}), ("reenter", "a1", 0, {"feesUsd": 9, "ilUsd": -4}, {"auto": True}),
            ("closeswap", "a1", 521.5, {"feesUsd": 14, "ilUsd": -6}, {"auto": True}), ("open", "b1", -300, {}, {"strategy": "Tight 2%", "symbol": "NAMAKOINPANJANGSEKALI"}),
            ("close", "b1", 270, {"feesUsd": 2, "ilUsd": -20}, {"outside": True, "symbol": "NAMAKOINPANJANGSEKALI"})]):
        ops.append({"op": str(i), "ts": NOW - 90000 + i * 9000, "chain": "rh", "wallet": "0x1", "action": act, "ok": True, "auto": False, "ids": [pid], "pool": "0x" + pid,
                    "symbol": "KOIN", "token": "0xt", "strategy": "", "hashes": [f"h{i}"], "px": {"native": 2000, "token": 1}, "mark": mark, **more})
        tx[f"rh:h{i}"] = {"native": -0.0002, "gas": 0.0002, "tokens": {usdg: usd}, "block": i, "ok": True, "exact": True}
    (data / "cash_ops.jsonl").write_text("".join(json.dumps(o) + "\n" for o in ops))
    (data / "cash_tx.json").write_text(json.dumps(tx))


def main(shots: Path | None) -> int:
    from playwright.sync_api import sync_playwright
    fails = []

    def ok(cond, name):
        if not cond:
            fails.append(name)

    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        web.init_runtime()
        web.DATA = Path(tmp)
        seed_book(web.DATA)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{srv.server_port}/"
        browser = pw.chromium.launch(headless=True, executable_path=os.getenv("CHROME_BIN"))
        page = browser.new_page(viewport={"width": 390, "height": 844}, device_scale_factor=2 if shots else 1)
        page.set_default_timeout(8000)
        page.on("pageerror", lambda e: fails.append("pageerror " + str(e)))
        page.on("dialog", lambda d: (seen.append(d.message), d.dismiss()))
        seen, prefs = [], []

        def portfolio(route):
            chain = route.request.url.split("chain=")[1].split("&")[0]
            route.fulfill(json=BOOK[chain])

        def config(route):
            got = route.fetch()
            route.fulfill(json={**got.json(), "wallet": "0x1", "trade": {"enabled": True, "wallet": "0x1", "local": True, "practice": False}})
        page.route("**/api/portfolio*", portfolio)
        page.route("**/api/config*", config)
        page.route("**/api/execution?*", lambda r: r.fulfill(json={"ok": True, "practice": False, "paused": False, "items": []}))
        page.route("**/api/trade/**", lambda r: (fails.append("sent " + r.request.url), r.fulfill(json={"ok": False})))
        page.on("request", lambda r: prefs.append(r.post_data) if "/api/prefs" in r.url and r.method == "POST" else None)

        def look(name, box):
            page.wait_for_timeout(150)
            for label, js in (("overflow", FIT), ("contrast", CONTRAST), ("touch", TOUCH)):
                bad = page.evaluate(js, box)
                ok(not bad, f"{name} {label} {bad}")
            if shots:
                page.screenshot(path=str(shots / f"phone-{name}.png"))

        page.goto(url)
        page.wait_for_function("() => document.querySelectorAll('.ph-card').length === 4")
        names = [t.split(" / ")[0] for t in page.locator(".ph-card .ph-row b:first-child").all_inner_texts()]
        ok(names == ["MACET", "KELUAR", "BESAR", "POLOS"], f"what needs the owner comes first {names}")
        text = page.inner_text("#viewHome")
        ok("$4.223" in text and "Lagi nggak jaga" in text and "Tanpa stop loss" in text and "BNB belum kebaca penuh" in text, "summary and warnings " + text[:200])
        ok(page.locator("#bottomnav button").count() == 4 and page.locator("#bottomnav .on").inner_text().endswith("Posisi"), "four tabs, the first is on")
        first = page.locator(".ph-card").nth(1).bounding_box()
        ok(first["y"] + first["height"] < 844 - 70, f"two positions fit on the first screen {first}")
        look("posisi", "#viewHome")

        # another chain: one tap, it switches by itself and ends at the same question the card itself asks
        page.locator(".ph-card", has_text="MACET").locator("[data-do=swap]").click()
        page.wait_for_selector("html[data-chain=solana]")
        page.wait_for_selector(".lcard.picked")
        page.wait_for_selector("#liveReview[open]")
        ok(not seen and "closeswap" in page.inner_text("#liveDetails"), f"one confirmation {seen}")
        ok(page.evaluate("localStorage.getItem('lpterm.then')") is None, "the tap is not kept")
        page.evaluate("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
        look("kartu", "#pfCards")
        page.click("#backHome")
        page.wait_for_selector(".ph-card")
        seen.clear()
        page.locator(".ph-card", has_text="MACET").locator("[data-do=auto]").click()
        page.wait_for_selector("#aSl")
        page.click("#aClose")
        page.evaluate("localStorage.setItem('lpterm.then', JSON.stringify({c: 'solana', id: 's1', act: 'swap', at: Date.now() - 90000}))")
        page.goto(url)
        page.wait_for_function("() => document.querySelectorAll('.ph-card').length === 4")
        page.wait_for_timeout(400)
        ok(not seen and page.locator("dialog[open]").count() == 0, "an old tap never comes back")

        page.click("#bottomnav [data-view=pools]")
        ok(page.locator("#tvl").is_hidden() and page.locator("#q").is_visible(), "filters are behind one button")
        look("pool", "#viewPools .filters")
        page.click("#filtBtn")
        ok(page.locator("#tvl").is_visible(), "the button opens them")
        look("saring", "#viewPools .filters")
        page.click("#poolTabs [data-m=watch]")
        ok(page.evaluate("state.mode") == "watch", "kinds of pool")
        page.click("#bottomnav [data-view=arena]")
        ok(page.locator("#viewArena").is_visible(), "Latihan")
        page.click("#bottomnav [data-view=notes]")
        page.wait_for_selector(".nj-big")
        text = page.inner_text("#notesMain")
        ok("-$10,50" in text and "Ladder 0 sampai -60%" in text and "Batas total" in text, "net result " + text[:160])
        page.locator("#notesMain summary", has_text="KOIN").last.click()
        ok("re-entry" in page.inner_text("#notesMain"), "the steps of one position")
        look("catatan", "#viewNotes")
        page.fill("#njLoss", "75")
        page.click("[data-nj=save]")
        page.wait_for_selector("#njMsg >> text=Tersimpan")
        ok(json.loads((web.DATA / "limits.json").read_text())["maxLossDayUsd"] == 75, "limit saved")
        ok(not any('"view"' in (p or "") for p in prefs), "the phone does not move the Mac to another view")
        with browser.new_page(viewport={"width": 1280, "height": 800}) as wide:
            wide.on("pageerror", lambda e: fails.append("pageerror " + str(e)))
            wide.goto(url)
            wide.wait_for_function("() => window.__elyStarted && state.cfg")
            wide.click("nav:not(.bottomnav) [data-view=notes]")
            wide.wait_for_selector(".nj-big")
            ok(not wide.evaluate(FIT, "#viewNotes") and wide.locator("#poolTabs").is_hidden(), "desktop Catatan")
            if shots:
                wide.screenshot(path=str(shots / "phone-wide.png"))
        icon = json.loads(page.evaluate("fetch('/manifest.json').then(r => r.text())"))
        ok(icon["display"] == "standalone" and page.locator("link[rel=apple-touch-icon]").count() == 1, "can be put on the home screen")
        browser.close()
        srv.shutdown()
    print("FAIL\n  " + "\n  ".join(fails) if fails else "PASS phone")
    return int(bool(fails))


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]) if len(sys.argv) > 1 else None))

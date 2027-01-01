"""Opening a ladder always shows its range: on the button, after a pick replaces a typed number, and in the last
confirmation. 390x844 and 1280x800, offline.   Run: python3 lp_terminal/tests/check_open_layout.py [screenshot-dir]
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
from lp_terminal.tests.check_arena_layout import CONTRAST, FIT, ROW, TOUCH  # noqa: E402

PLAN = {"ok": True, "plan": {"total": 1, "quoteSymbol": "USDC", "tickSpacing": 60, "realEnd": 65, "slices": [{"nearPct": i * 20, "farPct": i * 20 + 20, "amount": i + 1} for i in range(3)]}}


def main(shots: Path | None) -> int:
    from playwright.sync_api import sync_playwright
    failed = False
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        web.init_runtime()
        web.DATA = Path(tmp)
        web.UPDATE_NOTE = "Update gagal, ini masih versi lama. Ada file yang berubah di Mac: dlmm_terminal/executor/package-lock.json"
        srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        browser = pw.chromium.launch(headless=True, executable_path=os.getenv("CHROME_BIN"))
        for w, h in ((390, 844), (1280, 800)):
            web._ARENA.clear()
            bars = pa.sample_candles(bars=700, t_end=time.time(), sec=3600)
            web.get_arena().feed = feed = ta_range.CandleFeed(lambda c, p, t, tf: bars, spacing=0)
            web._POOL_CACHE["elysium"] = {"rows": [ROW] + [{**ROW, "pool": f"0x{i}"} for i in range(12)]}
            feed.fetch("elysium", ROW["pool"], ROW["token"], "1h")
            fails, sent = [], []
            page = browser.new_page(viewport={"width": w, "height": h}, device_scale_factor=2 if shots else 1)
            page.set_default_timeout(8000)
            page.on("pageerror", lambda e: fails.append("pageerror " + str(e)))
            page.on("dialog", lambda d: (fails.append("second dialog " + d.message), d.dismiss()))
            page.route("**/api/ladder/plan*", lambda r: r.fulfill(json=PLAN))

            def ok(cond, name):
                if not cond:
                    fails.append(name)

            def look(name, box):
                for label, js in (("overflow", FIT), ("contrast", CONTRAST), *((("touch", TOUCH),) if w < 761 else ())):
                    bad = page.evaluate(js, box)
                    ok(not bad, f"{name} {label} {bad}")
                if shots:
                    page.screenshot(path=str(shots / f"open-{name}-{w}.png"))

            def refuse(r):
                sent.append(r.request.post_data_json)
                r.fulfill(json={"ok": False, "error": "test"})

            page.route("**/api/trade/open*", refuse)
            page.route("**/api/wire*", lambda r: r.fulfill(json={"ok": True, "signal": {"key": "defensive", "label": "Defensif", "headline": "Dolar kuat dan arus ETF keluar menekan pasar.",
                "best": [{"name": "AI", "pct": 4.2}], "worst": [{"name": "Meme", "pct": -6.1}], "ageMin": 4}}))
            page.goto(f"http://127.0.0.1:{srv.server_port}/")
            page.wait_for_selector("#updateNote:not(.hidden)")      # an old version says so on the first screen
            ok("masih versi lama" in page.inner_text("#updateNote"), "update note text")
            look("update-note", "#updateNote")
            if w < 761:                                    # the phone starts on its positions
                page.wait_for_selector("#viewHome .sk-hero")
                page.click("#bottomnav [data-view=pools]")
            page.wait_for_selector(".pcard" if w < 761 else "#pools tr[data-pool]")
            page.wait_for_function("() => trade.info")     # a late /api/config would undo the settings below
            # live wording, but nothing can be sent: the trade route above always refuses
            page.evaluate("""() => { trade.ready = () => true; trade.why = () => ""; window.practice = () => false; window.quoteFunds = async () => null;
                trade.info = { ...trade.info, practice: false, wallet: "0x1", local: true }; window.syncDesk = async () => ({ practice: false, items: [] }); window.locked = () => ""; }""")
            page.evaluate("() => { state.data.maxPositionUsd = 500; openZap(state.data.rows[0], 100); }")
            page.wait_for_selector(".rb-pick")
            ok(page.locator("#rbKeep").count() == 0, "no question before anything is typed")
            page.wait_for_selector("#zWire >> text=Defensif")
            ok(page.input_value("#zAuto") == "" and page.locator("#zAuto option").count() == 5, "auto starts off")
            page.select_option("#zAuto", "scalp")
            look("pick", "#modalCard")
            page.fill("#zBottom", "65")
            page.wait_for_selector("#rbBody >> text=Range lu −65%")
            ok("→ −65%" in page.inner_text("#zOpen"), "button names the typed range")
            page.locator(".rb-pick").first.click()
            page.wait_for_selector("#rbKeep")
            ok(page.input_value("#zBottom") == "65", "one tap never replaces a typed range")
            look("ask", "#zBench")
            page.click("#rbKeep")
            ok(page.locator("#rbSwap").count() == 0 and page.input_value("#zBottom") == "65", "keeping it changes nothing")
            page.locator(".rb-pick").first.click()
            with page.expect_response("**/api/ladder/plan*"):
                page.click("#rbSwap")
            small = page.input_value("#zBottom")
            ok(small != "65" and f"→ −{small}%" in page.inner_text("#zOpen"), "button names the picked range")
            page.wait_for_timeout(300)
            page.click("#zOpen")
            page.wait_for_selector("#narrowOk")
            ok(page.locator("#signOff").is_disabled(), "a narrow range cannot be sent without the tick")
            page.wait_for_timeout(200)
            look("narrow", "#liveReview")
            page.check("#narrowOk")
            page.click("#signOff")
            page.wait_for_selector("#zMsg .neg")
            ok(len(sent) == 1 and sent[0]["narrowOk"] == float(small) == sent[0]["bottom"], f"the tick names the range {sent}")
            sent.clear()
            # one click while the range is still being worked out: it waits, then goes on to the confirmation
            shown = "document.querySelector('#liveReview').open"
            held = []
            page.route("**/api/ladder/plan*", lambda r: held.append(r))

            def answer(body):
                for _ in range(100):
                    if held:
                        break
                    page.wait_for_timeout(20)
                while held:
                    held.pop(0).fulfill(json=body)

            page.fill("#zBottom", "64")
            page.click("#zOpen")
            ok("Menghitung range" in page.inner_text("#zMsg") and not page.evaluate(shown), "waits for the range")
            page.fill("#zBottom", "63")
            ok(page.inner_text("#zMsg") == "", "editing cancels the waiting click")
            answer({"ok": True, "plan": {**PLAN["plan"], "realEnd": 11}})
            page.wait_for_timeout(100)
            ok("11.0%" not in page.inner_text("#zLadder"), "a late answer for the old range is ignored")
            answer(PLAN)
            page.wait_for_selector("#zLadder table")
            page.wait_for_timeout(200)
            ok(not page.evaluate(shown), "nothing pops up after an edit")
            page.fill("#zBottom", "64")
            page.click("#zOpen")
            answer({"ok": False, "error": "RPC"})
            page.wait_for_selector("#zMsg >> text=Range gagal dihitung")
            page.fill("#zBottom", "65")
            page.fill("#zSize", "999999")
            page.click("#zOpen")
            answer(PLAN)
            page.wait_for_selector("#liveReview[open]")
            ok(page.inner_text("#zMsg").startswith("Approve") and not sent, "one click reaches the confirmation, nothing sent yet")
            ok("di atas cap loss budget" in page.inner_text(".liveNote"), "the entry warning is in the same confirmation")
            text = page.inner_text("#liveDetails")
            ok("harga sekarang → −65%" in text and "Range" in text and "Slice" in text, "last confirmation names the range")
            ok(page.locator("#narrowOk").count() == 0, "a normal range needs no tick")
            look("confirm", "#liveReview")
            page.click("#signOff")
            page.wait_for_selector("#zMsg .neg")
            ok(len(sent) == 1 and sent[0]["bottom"] == 65 and "narrowOk" not in sent[0], f"sends the shown range {sent}")
            for body, want in (("{}", "→ −60%"), ("{bottom: 20, top: -5, slices: 2}", "−5% → −20%")):
                page.evaluate(f"() => {{ confirmLive('open', {{ symbol: 'ABC', usd: 1, ...{body} }}).catch(() => {{}}); }}")
                ok(want in page.inner_text("#liveDetails"), f"confirmation {want}")
                page.evaluate("document.querySelector('#liveReview').close()")
            ok(page.evaluate("[narrowDepth('reenter', {}, { widthPct: 12.96, posCount: 3, kind: 'ladder' }) > 11, narrowDepth('reenter', {}, { widthPct: 5, posCount: 1, kind: 'tight' }), narrowDepth('close', {}, null)]") == [True, None, None], "re-entry of a narrow ladder asks too")
            ok(page.evaluate("[openedRange({ plan: { realEnd: 64.9 } }, 65).includes('neg'), openedRange({ plan: { realEnd: 11.5 } }, 65).includes('neg'), openedRange({}, 65)]") == [False, True, ""], "a range that differs is said")
            # a confirmation opened right as an earlier one closes must stay, and cancelling says nothing more
            page.evaluate("""() => { confirmLive("open", { symbol: "ABC", usd: 1 }).catch(() => {}); document.querySelector("#liveReview").close();
                state.wallet = trade.info.wallet; window.cleanBtn = document.createElement("button"); cleanupWallet(cleanBtn); }""")
            page.wait_for_selector("#liveReview[open]")
            page.wait_for_timeout(150)
            ok(page.evaluate("cleanBtn.disabled"), "an earlier close does not cancel a new confirmation")
            ok("CLEANUP" in page.inner_text(".liveNote") and "Lanjut?" not in page.inner_text(".liveNote"), "cleanup asks once")
            look("cleanup", "#liveReview")
            page.click("#liveReview [data-dismiss]")
            page.wait_for_timeout(150)
            ok(not page.evaluate("cleanBtn.disabled"), "cancelled cleanup can be started again")
            # auto rules: a trailing stop that can beat the TP is said, a finished rule shows nothing as on
            page.evaluate("""() => { closeModal(); const row = { id: "r", symbol: "ABC", quoteSymbol: "SOL", positions: [{ tokenId: "1" }], posCount: 1, pnlPct: 1 };
                const rule = { status: "armed", tp: 10, trailStart: 5, trailDrop: 2, beAt: 4, peakPnlPct: 1 };
                state.pf = { rows: [row], auto: { rules: { r: rule }, global: {} } }; window.autoRow = row; window.autoRule = rule;
                document.querySelector("#modalCard").innerHTML = autoCell(row); document.querySelector("#modal").classList.remove("hidden"); }""")
            ok("trailing +5% / −2% bisa nutup duluan, dari sekitar +3%" in page.inner_text("#modalCard"), "trailing before TP is said")
            ok(not page.evaluate(FIT, "#modalCard"), "auto row fits")
            if shots:
                page.screenshot(path=str(shots / f"open-auto-{w}.png"))
            ok(page.evaluate("[trailFirst({ trailStart: 10, trailDrop: 3 }, 10), trailFirst({}, 10)]") == ["", ""], "no warning when TP comes first")
            page.evaluate("() => { autoRule.status = 'done'; openAuto(autoRow); }")
            ok(page.evaluate("['#aTp', '#aTrDrop', '#aBe'].map(s => document.querySelector(s).value)") == ["", "", ""], "a finished rule is not filled in again")
            # a closed position says when and why, also when nothing is open any more
            page.evaluate("""() => { closeModal(); const now = Date.now() / 1000; setView("portfolio");
                state.pf = { rows: [], auto: { rules: {}, global: {} }, closed: [
                  { ts: now - 60, symbol: "LONGNAMECOIN", how: "closeswap", auto: true, why: "breakeven stop: PnL -0.35% ≤ 0% (pernah +4.50% ≥ +4%)", pnlPct: -0.35 },
                  { ts: now - 200, symbol: "ABC", how: "closeswap", auto: false, pnlPct: 1.07 }] }; renderPortfolio(); }""")
            note = page.inner_text("#pfClosed")
            ok("ditutup otomatis: breakeven stop" in note and "dari tombol Close + swap" in note and "−0,35%" in note, f"closed note {note}")
            look("closed", "#pfClosed")
            page.evaluate("() => { state.pf.closed = []; renderPortfolio(); }")
            ok(page.locator("#pfClosed").is_hidden(), "no note without a recent close")
            page.evaluate("setView('pools')")
            page.wait_for_timeout(700)                   # the chosen view is saved for the next page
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

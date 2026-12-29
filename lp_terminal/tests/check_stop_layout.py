"""The stop loss line on a position card: on guard, blind, fired without closing, paused, not checked for long.
390x844 and 1280x800, offline.   Run: python3 lp_terminal/tests/check_stop_layout.py [screenshot-dir]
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
from lp_terminal.tests.check_arena_layout import CONTRAST, FIT, TOUCH  # noqa: E402

NOW = time.time()
RULE = {"sl": -20, "tp": 10, "status": "armed", "checkedAt": NOW - 12}
CASES = {
    "jaga": (RULE, "Jaga: stop loss -20%"),
    "buta": ({**RULE, "trouble": {"code": "price", "hit": False, "since": NOW - 240, "tries": 0}}, "Lagi nggak jaga. PnL posisi nggak kebaca, sudah 4 menit"),
    "kena": ({**RULE, "trouble": {"code": "failed", "hit": True, "since": NOW - 130, "tries": 4}}, "Udah kena, belum nutup. percobaan nutup gagal"),
    "lama": ({**RULE, "checkedAt": NOW - 3600}, "Belum dicek 60 menit"),
    "zstop": ({**RULE, "status": "failed", "msg": "revert"}, "Nggak jaga lagi."),
    "tanpa": ({"above": "reentry", "status": "armed"}, None),
}


def main(shots: Path | None) -> int:
    from playwright.sync_api import sync_playwright
    failed = False
    rows = [{"id": k, "pool": "pool" + k, "symbol": k.upper(), "price": 98, "rangeMin": 95, "rangeMax": 120, "quoteSymbol": "USDC", "state": "in",
             "valueUsd": 90, "depositUsd": 100, "feesUsd": 4, "claimedUsd": 0, "ilUsd": -2, "pnlUsd": -6, "pnlPct": -6, "positions": [{"tokenId": "123"}],
             "posCount": 1, "events": [], "inRangeCount": 1} for k in CASES]
    pf = {"t": NOW, "rows": rows, "auto": {"rules": {k: v[0] for k, v in CASES.items()}, "global": {}}, "balances": {}, "phone": [], "autoCheckSec": 60}
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        web.init_runtime()
        web.DATA = Path(tmp)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        browser = pw.chromium.launch(headless=True, executable_path=os.getenv("CHROME_BIN"))
        for w, h in ((390, 844), (1280, 800)):
            fails = []
            page = browser.new_page(viewport={"width": w, "height": h}, device_scale_factor=2 if shots else 1)
            page.set_default_timeout(8000)
            page.on("pageerror", lambda e: fails.append("pageerror " + str(e)))
            page.goto(f"http://127.0.0.1:{srv.server_port}/")
            page.wait_for_function("() => window.__elyStarted && trade.info")
            page.evaluate("pf => { window.loadPortfolio = async () => {}; state.wallet = '0x1'; state.pf = pf; setView('portfolio'); renderPortfolio(); }", pf)
            box = "#pfCards" if w < 761 else "#positions"
            for name, (_, want) in CASES.items():
                card = page.locator(f"{box} {'.lcard' if w < 761 else 'tbody tr'}", has_text=name.upper()).first
                line = card.locator(".stopline")
                if want is None:
                    ok = line.count() == 0
                else:
                    ok = line.count() == 1 and line.is_visible() and want in line.inner_text().replace("\n", " ")
                if not ok:
                    fails.append(f"{name}: {line.all_inner_texts()}")
            for label, js in (("overflow", FIT), ("contrast", CONTRAST)):
                bad = page.evaluate(js, f"{box} .stopline")
                if bad:
                    fails.append(f"{label} {bad}")
            if shots:
                page.screenshot(path=str(shots / f"stop-{w}.png"), full_page=True)
            page.evaluate("() => { state.pf.auto.global.paused = true; renderPortfolio(); openAutoSettings(); }")
            if "Semua auto lagi lo jeda" not in page.locator(f"{box} .stopline").first.inner_text():
                fails.append("paused is said")
            page.wait_for_selector("#gNotify")
            if "Notif HP belum diisi" not in page.inner_text("#modalCard"):
                fails.append("no phone alert is said")
            if w < 761:
                bad = [b for b in page.evaluate(TOUCH, "#modalCard") if "gNotify" in b]
                if bad:
                    fails.append(f"touch {bad}")
            if shots:
                page.screenshot(path=str(shots / f"auto-{w}.png"))
            print(("FAIL" if fails else "PASS"), f"{w}x{h}", *fails, sep="\n  " if fails else " ")
            failed |= bool(fails)
            page.close()
        browser.close()
        srv.shutdown()
    return int(failed)


if __name__ == "__main__":
    where = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    sys.exit(main(where))

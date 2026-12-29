"""📊 Review says where its trades come from, fills in when the background read is done, and fits. 390x844 and
1280x800, offline.   Run: python3 lp_terminal/tests/check_review_layout.py [screenshot-dir]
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
from lp_terminal.core import journal  # noqa: E402
from lp_terminal.tests.check_arena_layout import CONTRAST, FIT, TOUCH  # noqa: E402

NOW = time.time()


def rows(n):
    pnl = [51.55, -0.0, -3.01, 9.42, 12.14, -23.09]
    return [{"ts": NOW - i * 9000, "chain": "ink", "symbol": ("ALPHA", "BETA", "<b>LONGSYMBOL")[i % 3], "how": "close", "depositUsd": 1200, "pnlUsd": pnl[i % 6],
             "pnlPct": pnl[i % 6] / 12, "heldHours": [0.4, 15.7, 80][i % 3], "even": pnl[i % 6] == 0} for i in reversed(range(n))]


def answer(n, **src):
    return {**journal.review(rows(n)), "sources": [{"chain": "ink", "kind": "chain", "since": NOW - 4e5, "syncing": False, "error": None, "at": NOW, **src}]}


def main(shots: Path | None) -> int:
    from playwright.sync_api import sync_playwright
    failed = False
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        web.init_runtime()
        web.DATA = Path(tmp)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        browser = pw.chromium.launch(headless=True, executable_path=os.getenv("CHROME_BIN"))
        for w, h in ((390, 844), (1280, 800)):
            fails, now = [], {}
            page = browser.new_page(viewport={"width": w, "height": h}, device_scale_factor=2 if shots else 1)
            page.set_default_timeout(15000)
            page.on("pageerror", lambda e: fails.append("pageerror " + str(e)))
            page.route("**/api/review*", lambda r: r.fulfill(json=now["r"]))

            def show(name, r, want, never=()):
                now["r"] = r
                page.evaluate("() => openReview(0)")
                page.wait_for_selector("#rClose")
                check(name, want, never)

            def check(name, want, never=()):
                text = page.inner_text("#modalCard")
                fails.extend(f"{name}: no '{x}'" for x in want if x not in text)
                fails.extend(f"{name}: '{x}'" for x in (*never, "NaN", "undefined", "null") if x in text)
                for label, js in (("overflow", FIT), ("contrast", CONTRAST), *((("touch", TOUCH),) if w < 761 else ())):
                    bad = page.evaluate(js, "#modalCard")
                    if bad:
                        fails.append(f"{name} {label} {bad}")
                if shots:
                    page.screenshot(path=str(shots / f"review-{name}-{w}.png"))

            page.goto(f"http://127.0.0.1:{srv.server_port}/")
            page.wait_for_function("() => trade.info")
            show("empty", {**journal.review([]), "sources": [{"chain": "rh", "kind": "journal"}]}, ["Belum ada posisi", "Robinhood: dari catatan terminal"])
            show("failed", answer(2, kind="journal", error="RPC ink: rate limit"), ["Update terakhir gagal", "rate limit"])
            show("reading", answer(2, kind="journal", syncing=True), ["masih sementara"])
            now["r"] = answer(21)                          # the background read is done: no reload needed
            page.wait_for_function("() => /dibaca langsung dari chain/.test(document.getElementById('modalCard').innerText)")
            check("full", ["Trade terakhir", "impas", "<b>LONGSYMBOL"], ["masih sementara"])
            two = journal.review([{"ts": NOW, "chain": "ink", "symbol": s, "pnlUsd": u, "pnlPct": p} for s, u, p in (("A", -1.57, -0.13), ("B", -12.34, -1.22))])
            show("two-losses", {**two, "sources": []}, ["NEGATIVE EXPECTANCY"], ["Win rate tinggi"])
            page.close()
            print(f"{w}x{h}:", "OK" if not fails else fails)
            failed |= bool(fails)
        browser.close()
        srv.shutdown()
    return int(failed)


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if out:
        out.mkdir(parents=True, exist_ok=True)
    sys.exit(main(out))

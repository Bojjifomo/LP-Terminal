"""The swap dialog on every chain names what the executor buys, and sends the chosen share. 390x844 and 1280x800, offline.

Run: python3 lp_terminal/tests/check_swap_layout.py [screenshot-dir]
"""
import os
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
os.environ.update(LP_OFFLINE="1", LP_PRACTICE_MODE="true")

from lp_terminal import web  # noqa: E402
from lp_terminal.core import chains  # noqa: E402

BUYS = {"elysium": "USDC", "rh": "USDG/ETH", "solana": "SOL", "bnb": "USDT", "ink": "USDC"}
MINT, CA = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263", "0x" + "ab" * 20


def main(shots: Path | None) -> int:
    from playwright.sync_api import sync_playwright
    failed = False
    with sync_playwright() as pw, tempfile.TemporaryDirectory() as tmp:
        web.DATA = Path(tmp)
        web.init_runtime()
        srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        browser = pw.chromium.launch(headless=True, executable_path=os.getenv("CHROME_BIN"))
        for w, h in ((390, 844), (1280, 800)):
            fails = []
            page = browser.new_page(viewport={"width": w, "height": h})
            page.on("pageerror", lambda e: fails.append(str(e)))
            now = {}

            def tokens(route):
                rows = [{"token": now["ca"], "symbol": "ABC", "balance": 1000, "valueUsd": 12.5}]
                route.fulfill(json={"ok": True, "chain": now["chain"], "swapLabel": chains.CHAINS[now["chain"]]["swapLabel"], "tokens": rows, "slippagePct": 1, "maxBelowMarketPct": 15, "practice": False})

            def quote(route):
                if now["chain"] == "rh":
                    return route.fulfill(json={"ok": True, "quote": "USDG", "kyber": None, "error": "x"})
                route.fulfill(json={"ok": True, "amount": 250, "quote": BUYS[now["chain"]], "slippagePct": 1, "kyber": {"out": 3, "min": 2.9, "dexes": ["D"], "gasUsd": None}, "outUsd": 3})

            page.route("**/api/swap/tokens*", tokens)
            page.route("**/api/swap/quote*", quote)
            page.goto(f"http://127.0.0.1:{srv.server_port}/")
            page.wait_for_timeout(1200)                   # the first config read; the page's CSP allows no polling by string
            page.evaluate("() => { window.guard = () => true; trade.call = async (u, b) => { window.__sent = b; return { ok: true }; }; }")
            for chain, buys in BUYS.items():
                now.update(chain=chain, ca=MINT if chain == "solana" else CA)
                page.evaluate("c => { window.__lpChain = c; openSwap(); }", chain)
                page.wait_for_selector("#swGo")
                page.click("[data-swpct='25']")
                page.wait_for_selector("#swQuote .swbig, #swQuote .warn")
                text = page.inner_text("#modalCard")
                others = {"USDC", "USDT", "SOL", "USDG/ETH"} - {buys}
                checks = {
                    "button": page.inner_text("#swGo") == f"Swap → {buys}",
                    "no other target": not any(f"→ {x}" in text or f"Dijual ke {x}" in text for x in others),
                    "slippage only where it counts": page.locator("#swSlip").count() == (0 if chain in ("solana", "rh") else 1),
                    "fits": page.evaluate("document.documentElement.scrollWidth <= innerWidth && document.querySelector('#modalCard').scrollWidth <= document.querySelector('#modalCard').clientWidth"),
                }
                if shots:
                    page.locator("#modalCard").screenshot(path=str(shots / f"swap-{chain}-{w}.png"))
                pasted = "So" + MINT[2:] if chain == "solana" else "0x" + "CD" * 20
                page.fill("#swCustom", pasted)
                page.click("#swGo")
                page.wait_for_selector("#modal", state="hidden")
                sent = page.evaluate("(() => { const s = window.__sent; window.__sent = null; return s; })()")
                checks["sends the share"] = sent["pct"] == 25 and sent["token"] == (pasted if chain == "solana" else pasted.lower())
                p = {"quoteSymbol": {"bnb": "WBNB", "rh": "USDG", "solana": "SOL"}.get(chain, "USDC")}
                want = {"solana": ["SOL", "SOL"], "bnb": ["WBNB", "USDT"], "rh": ["USDG", "USDG"]}.get(chain, ["USDC", "USDC"])
                checks["auto wording"] = page.evaluate("p => [swapTo(p), claimTo(p)]", p) == want
                fails += [f"{chain}: {k}" for k, v in checks.items() if not v]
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

"""Ink in a real browser at 390x844 and 1280x800, against the real server code, offline.

Run: python3 lp_terminal/tests/check_ink_layout.py [screenshot-dir]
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
from lp_terminal.cli import load_chain_config  # noqa: E402
from lp_terminal.core import filters  # noqa: E402
from lp_terminal.tests.check_arena_layout import CONTRAST, FIT, TOUCH  # noqa: E402

WINDOWS = ("5m", "1h", "6h", "24h")
LADDER = {"ok": True, "plan": {"total": 0.1, "quoteSymbol": "ETH", "tickSpacing": 200, "realEnd": 60, "slices": [{"nearPct": 1, "farPct": 60, "amount": 0.1, "usd": 200}]}}
BALANCES = {"ok": True, "usdc": 900, "hype": 0.01, "whype": 0, "gasReserveHype": 0.0003, "byQuote": {"USDT0": 900, "USDC": 0, "ETH": 0.0097}}


def pool(i: int, symbol: str, quote: str, dex: str, blocked: bool = False) -> dict:
    r = {"chain": "ink", "pool": "0x" + f"{i:064x}", "dex": dex, "symbol": symbol, "token": "0x" + f"{i:040x}", "quoteSymbol": quote, "quote": "0x" + "0" * 40, "quoteUsd": 2000 if quote == "ETH" else 1,
         "priceUsd": 0.01, "tvlUsd": 60_000, "mcapUsd": 900_000, "lpFeePct": 1.0, "dynamicFee": dex == "aero-v3", "hooks": "0x" + "0" * 40, "lpBlocked": blocked, "tick": 0, "tickSpacing": 200,
         "ageHours": 90, "vol": dict.fromkeys(WINDOWS, 50_000), "fees": dict.fromkeys(WINDOWS, 500), "feePctDay": dict.fromkeys(WINDOWS, 5.0), "chg": dict.fromkeys(WINDOWS, 1.0),
         "swaps": {"1h": 40}, "txns": {"h1": {"buys": 20, "sells": 20}, "h24": {"buys": 200, "sells": 200}}, "url": "#"}
    cfg = load_chain_config("ink")
    verdict = filters.evaluate(r, cfg, time.time(), size_usd=filters.planned_size_usd(cfg))
    return {**r, "verdict": {**verdict, "level": "SKIP", "gatesFailed": ["hook"]} if blocked else verdict}


def seed(data: Path):
    cfg = load_chain_config("ink")
    rows = [pool(1, "ABC", "ETH", "v4"), pool(2, "LONGNAMECOINXYZ", "USDT0", "aero-v3"), pool(3, "HOOKED", "ETH", "v4", True)]
    (data / "ink").mkdir(parents=True)
    (data / "ink" / "pools_cache.json").write_text(json.dumps({"chain": "ink", "t": time.time(), "rows": rows, "ping": {"rows": [], "cfg": cfg["ping"]}, "pingCfg": cfg["ping"], "ethUsd": 2000,
                                                            "sizeUsd": 200, "maxPositionUsd": 400, "index": {"pools": 3, "poolsV4": 2, "poolsV3": 1, "coverageHours": 24}}))


def main(shots: Path | None):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        web.init_runtime()
        srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{srv.server_port}/"
        browser = pw.chromium.launch(headless=True, executable_path=os.getenv("CHROME_BIN"))
        for w, h in ((390, 844), (1280, 800)):
            with tempfile.TemporaryDirectory() as tmp:
                web.DATA = Path(tmp)
                web._POOL_CACHE.clear()
                web._PF_CACHE.clear()
                seed(web.DATA)
                fails = []
                ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=2 if shots else 1)
                page = ctx.new_page()
                page.on("pageerror", lambda e: fails.append("pageerror " + str(e)))
                page.on("console", lambda m: fails.append("console " + m.text) if m.type == "error" else None)

                def route(r):
                    path = "/" + r.request.url.split("/", 3)[3].split("?")[0]
                    if not r.request.url.startswith(url) or path.startswith("/api/trade/"):
                        fails.append("forbidden request " + r.request.url)
                        return r.abort()
                    canned = {"/api/ladder/plan": LADDER, "/api/balances": BALANCES}.get(path)
                    return r.fulfill(json=canned) if canned else r.continue_()

                def ok(cond, name):
                    if not cond:
                        fails.append(name)

                page.route("**/*", route)
                page.goto(url)
                page.keyboard.press("5")
                page.wait_for_selector("html[data-chain=ink]")
                row = ".pcard" if w < 761 else "#pools tr[data-pool]"
                if w < 761:                                    # the phone starts on its positions
                    page.wait_for_selector("#viewHome .ph-top")
                    page.click("#bottomnav [data-view=pools]")
                page.wait_for_selector(row)
                ok(page.locator("#chainSwitch button").count() == 5, "five chains")
                for label, js in (("overflow", FIT), ("contrast", CONTRAST), *((("touch", TOUCH),) if w < 761 else ())):
                    bad = page.evaluate(js, "#chainSwitch")
                    ok(not bad, f"switch {label} {bad}")
                wide = page.evaluate("[...document.querySelectorAll('body *')].filter(e => e.getBoundingClientRect().right > innerWidth + 1 && e.offsetParent).slice(0, 4).map(e => e.tagName + '.' + e.className + '#' + e.id)")
                ok(page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"page overflow {wide}")
                ok(page.locator(row).count() == 2, "hooked pool is hidden with the other SKIPs")
                ok("Ξ ETH" in page.inner_text("#unit"), "native unit")
                ok(page.evaluate("[...document.querySelectorAll('#quote option')].map(o => o.value).join()") == ",ETH,WETH,USDT0,USDC,USDG", "quote filter")

                # detail: tight works on a dynamic-fee pool, never on a pool whose hook touches liquidity
                has_tight = "p => !!document.querySelector(`[data-tightopen='${p}']`)"
                page.locator(row, has_text="LONGNAMECOINXYZ").first.evaluate("e => (e.querySelector('td') || e).click()")
                page.wait_for_selector(f"[data-tightopen='0x{2:064x}']", state="attached")
                ok(page.evaluate(has_tight, f"0x{2:064x}"), "tight on Slipstream")
                if shots:
                    page.screenshot(path=str(shots / f"ink-{w}.png"))

                # money check reads the balance of the pool's own quote
                funds = page.evaluate("async () => { const f = q => quoteFunds({quoteSymbol: q, quoteUsd: q === 'ETH' ? 2000 : 1}); return [(await f('USDT0')).have, (await f('USDC')).have, (await f('ETH')).usd] }")
                ok(funds[:2] == [900, 0] and abs(funds[2] - 19.4) < 1e-6, f"funds {funds}")
                ctx.close()
                print(f"{w}x{h}", "PASS" if not fails else "FAIL " + "; ".join(fails), flush=True)
                if fails:
                    raise SystemExit(1)
        browser.close()
        srv.shutdown()


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if out:
        out.mkdir(parents=True, exist_ok=True)
    main(out)

"""Ink and X Layer (one engine) in a real browser at 390x844 and 1280x800, against the real server code, offline.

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
# chain: key on the keyboard, native coin, its button, its price, its v3-style venue, its quotes
CHAINS = {"ink": ("5", "ETH", "Ξ ETH", 2000, "aero-v3", ",ETH,WETH,USDT0,USDC,USDG", "Ink"), "xlayer": ("6", "OKB", "✕ OKB", 90, "uni-v3", ",OKB,WOKB,USDT0,USDC,USDG", "X Layer")}
LADDER = {"ok": True, "plan": {"total": 0.1, "quoteSymbol": "", "tickSpacing": 200, "realEnd": 60, "slices": [{"nearPct": 1, "farPct": 60, "amount": 0.1, "usd": 200}]}}


def balances(cid: str) -> dict:
    return {"ok": True, "usdc": 900, "hype": 0.01, "whype": 0, "gasReserveHype": 0.0003, "byQuote": {"USDT0": 900, "USDC": 0, CHAINS[cid][1]: 0.0097}}


def pool(cid: str, i: int, symbol: str, quote: str, dex: str, blocked: bool = False) -> dict:
    native, usd = CHAINS[cid][1], CHAINS[cid][3]
    r = {"chain": cid, "pool": "0x" + f"{i:064x}", "dex": dex, "symbol": symbol, "token": "0x" + f"{i:040x}", "quoteSymbol": quote, "quote": "0x" + "0" * 40, "quoteUsd": usd if quote == native else 1,
         "priceUsd": 0.01, "tvlUsd": 60_000, "mcapUsd": 900_000, "lpFeePct": 1.0, "dynamicFee": dex == "aero-v3", "hooks": "0x" + "0" * 40, "lpBlocked": blocked, "tick": 0, "tickSpacing": 200,
         "ageHours": 90, "vol": dict.fromkeys(WINDOWS, 50_000), "fees": dict.fromkeys(WINDOWS, 500), "feePctDay": dict.fromkeys(WINDOWS, 5.0), "chg": dict.fromkeys(WINDOWS, 1.0),
         "swaps": {"1h": 40}, "txns": {"h1": {"buys": 20, "sells": 20}, "h24": {"buys": 200, "sells": 200}}, "url": "#"}
    cfg = load_chain_config(cid)
    verdict = filters.evaluate(r, cfg, time.time(), size_usd=filters.planned_size_usd(cfg))
    return {**r, "verdict": {**verdict, "level": "SKIP", "gatesFailed": ["hook"]} if blocked else verdict}


def seed(data: Path, cid: str):
    _, native, _, usd, v3, _, _ = CHAINS[cid]
    cfg = load_chain_config(cid)
    rows = [pool(cid, 1, "ABC", native, "v4"), pool(cid, 2, "LONGNAMECOINXYZ", "USDT0", v3), pool(cid, 3, "HOOKED", native, "v4", True)]
    (data / cid).mkdir(parents=True)
    (data / cid / "pools_cache.json").write_text(json.dumps({"chain": cid, "t": time.time(), "rows": rows, "ping": {"rows": [], "cfg": cfg["ping"]}, "pingCfg": cfg["ping"], "ethUsd": usd,
                                                            "sizeUsd": 200, "maxPositionUsd": 400, "index": {"pools": 3, "poolsV4": 2, "poolsV3": 1, "coverageHours": 24}}))


def main(shots: Path | None):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        web.init_runtime()
        srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{srv.server_port}/"
        browser = pw.chromium.launch(headless=True, executable_path=os.getenv("CHROME_BIN"))
        for cid, w, h in [(c, *size) for c in CHAINS for size in ((390, 844), (1280, 800))]:
            key, native, unit, usd, _, quotes, name = CHAINS[cid]
            with tempfile.TemporaryDirectory() as tmp:
                web.DATA = Path(tmp)
                web._POOL_CACHE.clear()
                web._PF_CACHE.clear()
                seed(web.DATA, cid)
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
                    canned = {"/api/ladder/plan": LADDER, "/api/balances": balances(cid)}.get(path)
                    return r.fulfill(json=canned) if canned else r.continue_()

                def ok(cond, name):
                    if not cond:
                        fails.append(name)

                page.route("**/*", route)
                page.goto(url)
                page.keyboard.press(key)
                page.wait_for_selector(f"html[data-chain={cid}]")
                row = ".pcard" if w < 761 else "#pools tr[data-pool]"
                if w < 761:                                    # the phone starts on its positions
                    page.wait_for_selector("#viewHome .sk-hero")
                    page.click("#bottomnav [data-view=pools]")
                page.wait_for_selector(row)
                ok(page.locator("#chainSwitch button").count() == 6, "six chains")
                for label, js in (("overflow", FIT), ("contrast", CONTRAST), *((("touch", TOUCH),) if w < 761 else ())):
                    bad = page.evaluate(js, "#chainSwitch")
                    ok(not bad, f"switch {label} {bad}")
                wide = page.evaluate("[...document.querySelectorAll('body *')].filter(e => e.getBoundingClientRect().right > innerWidth + 1 && e.offsetParent).slice(0, 4).map(e => e.tagName + '.' + e.className + '#' + e.id)")
                ok(page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"page overflow {wide}")
                ok(page.locator(row).count() == 2, "hooked pool is hidden with the other SKIPs")
                ok(unit in page.inner_text("#unit"), "native unit")
                ok(page.evaluate("[...document.querySelectorAll('#quote option')].map(o => o.value).join()") == quotes, "quote filter")

                # detail: tight works on a dynamic-fee pool, never on a pool whose hook touches liquidity
                has_tight = "p => !!document.querySelector(`[data-tightopen='${p}']`)"
                page.locator(row, has_text="LONGNAMECOINXYZ").first.evaluate("e => (e.querySelector('td') || e).click()")
                page.wait_for_selector(f"[data-tightopen='0x{2:064x}']", state="attached")
                ok(page.evaluate(has_tight, f"0x{2:064x}"), "tight on Slipstream")
                if shots:
                    page.screenshot(path=str(shots / f"{cid}-{w}.png"))

                # money check reads the balance of the pool's own quote
                funds = page.evaluate("async ([n, usd]) => { const f = q => quoteFunds({quoteSymbol: q, quoteUsd: q === n ? usd : 1}); return [(await f('USDT0')).have, (await f('USDC')).have, (await f(n)).usd] }", [native, usd])
                ok(funds[:2] == [900, 0] and abs(funds[2] - 0.0097 * usd) < 1e-6, f"funds {funds}")
                said = page.evaluate("[document.querySelector('#chainSwitch .on')?.innerText, poolUrl('0x1')]")
                ok(name.lower() in (said[0] or "").lower() and ("geckoterminal.com/x-layer" if cid == "xlayer" else "dexscreener.com/ink") in said[1], f"names {said}")
                ctx.close()
                print(f"{cid} {w}x{h}", "PASS" if not fails else "FAIL " + "; ".join(fails), flush=True)
                if fails:
                    raise SystemExit(1)
        browser.close()
        srv.shutdown()


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if out:
        out.mkdir(parents=True, exist_ok=True)
    main(out)

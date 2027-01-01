"""Arena, Edge Lab and payoff simulator in a real browser, against the real server code, offline.

Run: python3 lp_terminal/tests/check_arena_layout.py [screenshot-dir]
Candles are made up and fed in-process. Pool and wallet endpoints are canned. Any request that
leaves the local server fails the run.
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
from lp_terminal.core import journal, paper_arena as pa, ta_range  # noqa: E402

CHAINS = ("elysium", "rh", "solana", "bnb")
NOW = time.time()
ROW = {"pool": "0xpool", "token": "0xtoken", "symbol": "LONGNAMECOIN", "quoteSymbol": "USDC", "lpFeePct": 1, "tvlUsd": 45000, "tickSpacing": 60,
       "priceUsd": 0.5, "mcapUsd": 1e6, "ageHours": 50, "chg": {"1h": 2, "24h": -4}, "vol": {"1h": 9000}, "fees": {"5m": 1, "1h": 90, "24h": 900}, "swaps": {},
       "feePctDay": {"1h": 4, "24h": 2}, "feeApr": 700, "verdict": {"level": "OPEN", "score": 3, "reasons": [], "gatesFailed": [], "flags": []}, "dex": "v3"}
CANNED = {
    "/api/execution": {"practice": True, "paused": False, "items": [], "ok": True},
    "/api/config": {"practice": True, "wallet": "demo", "cfg": {"trade": {"maxLossPct": 5, "slippagePct": 1}, "position": {"ladderSlices": 5, "rangeTopPct": 0, "rangeBottomPct": -60}},
                    "trade": {"local": True, "practice": True, "enabled": True, "wallet": "demo"}},
    "/api/portfolio": {"t": NOW, "rows": [], "auto": {"rules": {}, "global": {}}, "balances": {}},
    "/api/pools": {"rows": [ROW], "ping": {"rows": []}, "index": {}, "sizeUsd": 400, "maxPositionUsd": 1000, "t": NOW},
    "/api/overview": {"byChain": {}}, "/api/activity": {"items": [], "tasks": []}, "/api/prefs": {"view": "pools"},
    "/api/ladder/plan": {"ok": False, "error": "offline"}, "/api/risk-roadmap": {"ok": False}, "/api/series": {"points": []}, "/api/narrative": {"ok": True},
    "/api/smart-ranges": {"ok": True, "rows": [{"wallet": "w", "grade": "S", "score": 82, "loPct": -9, "hiPct": 1}], "note": ""},
}
FIT = """root => { const bad = [];
  if (document.documentElement.scrollWidth > innerWidth) bad.push("document " + document.documentElement.scrollWidth);
  for (const el of document.querySelectorAll(root + "," + root + " *")) { const b = el.getBoundingClientRect();
    if (b.width && !el.closest("thead") && !el.closest("option") && (b.right > innerWidth + 1 || b.left < -1)) bad.push(el.tagName + "." + (el.className.baseVal ?? el.className) + " " + Math.round(b.left) + ".." + Math.round(b.right)); }
  return bad.slice(0, 5); }"""
TOUCH = """root => [...document.querySelectorAll(root + " :is(button,select,summary,input:not([type=checkbox]),label.chk),#bottomnav button")]
  .filter(e => { const b = e.getBoundingClientRect(); return b.width && (b.height < 43.5 || (b.width < 43.5)); }).map(e => e.outerHTML.slice(0, 80))"""
# WCAG AA for every text node on its first solid background
CONTRAST = """root => { const rgb = s => (s.match(/[\\d.]+/g) || []).map(Number), lum = c => { const f = c.slice(0, 3).map(v => { v /= 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }); return .2126 * f[0] + .7152 * f[1] + .0722 * f[2]; };
  const bad = []; for (const el of document.querySelectorAll(root + " *")) { if (!el.getBoundingClientRect().width || el.closest("[disabled]") || el.closest("svg") || ![...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())) continue;
    let p = el, bg = null; while (p && !bg) { const c = rgb(getComputedStyle(p).backgroundColor); if (c.length === 3 || c[3] > .95) bg = c; p = p.parentElement; }
    const a = lum(rgb(getComputedStyle(el).color)), b = lum(bg || [8, 11, 16]), r = (Math.max(a, b) + .05) / (Math.min(a, b) + .05); if (r < 4.5) bad.push(el.textContent.trim().slice(0, 30) + " " + r.toFixed(2)); }
  return bad.slice(0, 5); }"""


def seed(data: Path):
    """Nine finished races, one running, one waiting; a real journal of its own."""
    hist, _ = pa.sample_results(9)
    for i, r in enumerate(hist):
        r["id"], r["source"], r["symbol"] = f"done{i}", "practice", f"COIN{i}"
    (data / "paper_arena_history.jsonl").write_text("".join(json.dumps(r) + "\n" for r in hist))
    for i in range(24):
        journal.record(data, {"ts": NOW - i, "chain": "rh", "symbol": f"REAL{i % 9}", "how": "close", "pnlUsd": 4.0 - i % 5, "pnlPct": 2.0 - i % 5,
                              "pricePath": [[5, 1, 0], [60, 1, -6.0], [300, 1, 2.0 - i % 5]]})
    c15, c5 = pa.sample_candles(bars=700, t_end=NOW), pa.sample_candles(seed=31, bars=500, t_end=NOW, sec=300, start=0.9)
    feed = ta_range.CandleFeed(lambda c, p, t, tf: c15 if tf == "15m" else c5, spacing=0)
    web._ARENA.clear()
    arena = web.get_arena()
    arena.feed = feed
    facts = pa.pool_facts("rh", ROW)
    live = pa.start_race(facts, c15, 500, NOW - 20 * 3600, setup={"kind": "ladder", "top": 0, "bottom": 60, "slices": 5}, source="real")
    live["id"] = "live0"
    pa.advance(live, c5, NOW)
    arena.races.append(live)
    arena.pending.append({"id": "wait0", "facts": facts, "capitalUsd": 500, "setup": None, "source": "standalone", "link": {}, "t0": NOW, "note": "Nunggu candle…"})
    for c in CHAINS:
        web._POOL_CACHE[c] = {"rows": [ROW]}
        feed.fetch(c, ROW["pool"], ROW["token"], "15m")
    return arena


def main(shots: Path | None):
    from playwright.sync_api import sync_playwright
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        web.init_runtime()
        web.DATA = Path(tmp)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{srv.server_port}/"
        browser = pw.chromium.launch(headless=True, executable_path=os.getenv("CHROME_BIN"))
        for w, h in ((390, 844), (1280, 800)):
            arena = seed(Path(tmp))
            fails, override = [], {}
            page = browser.new_page(viewport={"width": w, "height": h}, device_scale_factor=2 if shots else 1)
            page.on("pageerror", lambda e: fails.append("pageerror " + str(e)))
            page.on("console", lambda m: fails.append("console " + m.text) if m.type == "error" and "status of 5" not in m.text else None)

            def route(r):
                path = "/" + r.request.url.split("/", 3)[3].split("?")[0]
                if not r.request.url.startswith(url):
                    fails.append("external request " + r.request.url)
                    return r.abort()
                if path.startswith("/api/trade/"):
                    fails.append("trade request " + path)
                    return r.abort()
                got = override.get(path) or (CANNED.get(path) and (200, CANNED[path]))
                return r.fulfill(status=got[0], json=got[1]) if got else r.continue_()

            def ok(cond, name):
                if not cond:
                    fails.append(name)

            def look(name, root="#viewArena"):
                for label, js in (("overflow", FIT), ("contrast", CONTRAST), *((("touch", TOUCH),) if w < 761 else ())):
                    bad = page.evaluate(js, root)
                    ok(not bad, f"{name} {label} {bad}")
                if shots:
                    page.screenshot(path=str(shots / f"{name}-{w}.png"), full_page=True)

            page.route("**/*", route)
            nav = "#bottomnav" if w < 761 else "nav:not(.bottomnav)"
            page.goto(url)
            if w < 761:                                    # the phone starts on its positions
                page.wait_for_selector("#viewHome .sk-hero")
                page.click("#bottomnav [data-view=pools]")
            page.wait_for_selector(".pcard" if w < 761 else "#pools tr[data-pool]")

            # payoff simulator in the pool detail, on each chain's sign convention
            page.locator(".pcard" if w < 761 else "#pools tr[data-pool]").first.click()
            page.wait_for_selector("#detail .ps svg")
            ok(page.evaluate("document.querySelector('.ps').nextElementSibling.className") == "zapbig", "simulator sits before Zap")
            page.click("#psSmart")
            page.wait_for_selector(".ps rect title", state="attached")
            page.locator("#psN").focus()
            page.keyboard.press("ArrowRight")
            page.wait_for_selector(".ps >> text=gas 4 slice")
            before = page.inner_text("#psRead")
            page.locator(".ps svg").focus()
            for _ in range(4):
                page.keyboard.press("ArrowLeft")
            ok(page.inner_text("#psRead") != before, "keyboard readout")
            look("payoff", "#detail .ps")
            for chain in CHAINS:
                page.evaluate("c => { window.__lpChain = c; renderDetail(state.data.rows[0]); }", chain)
                page.wait_for_selector("#psApply:not([disabled])")
                page.wait_for_selector("#detail .ps svg")
                page.click("#psApply")
                form = page.evaluate("['#zTop','#zBottom','#zSlices'].map(s => Number(document.querySelector(s).value))")
                ok(form[0] == 0 and 0 < form[1] <= 98 and form[2] == 4, f"apply on {chain}: {form}")
                page.click("#zClose")
            page.evaluate("document.body.classList.remove('sheet')")

            # arena: success
            page.click(f"{nav} [data-view=arena]")
            page.wait_for_selector("#paCurve svg")
            text = page.inner_text("#paMain")
            ok("PAPER ARENA" in text and "REAL JOURNAL" not in text, "paper label")
            ok(page.locator("#paMain .pa-table").first.locator("tbody tr").count() == 6, "six strategies ranked")
            ok(page.locator("#paCurve path").count() == 6 and page.locator("#paBands rect").count() > 6, "charts drawn")
            ok("paper-only" in text, "paper-only badge")
            ok("tabular-nums" in page.evaluate("getComputedStyle(document.querySelector('.pa-table td.n')).fontVariantNumeric"), "tabular numbers")
            look("arena")
            page.click("[data-focus=s3]")
            ok(page.locator("#paCurve path.dim").count() == 5, "highlight")
            page.click("#paNew summary")
            page.fill("#paUsd", "1000")
            look("arena-form")
            page.click("[data-a=launch]")
            page.wait_for_selector("#paMsg >> text=antrean")
            ok(arena.pending[-1]["capitalUsd"] == 1000 and arena.pending[-1]["setup"]["bottom"] == 60, "launch reached the arena")
            page.click("#paMain [data-close=live0]")
            page.wait_for_selector("[data-race=live0] >> text=terkunci")
            ok(not arena.races, "closed")

            # edge lab: the two sources stay apart
            page.click("[data-t=edge]")
            page.wait_for_selector("#paEdge .pa-table")
            text = page.inner_text("#paEdge")
            ok("REAL JOURNAL" in text and "REAL1" in text and "COIN" not in text, "real only")
            look("edge-real")
            page.click("[data-src=paper]")
            page.wait_for_selector("#paEdge .pa-src.paper")
            page.wait_for_selector("#paEdge .pa-table")
            text = page.inner_text("#paEdge")
            ok("PAPER ARENA" in text and "COIN1" in text and "REAL1" not in text, "paper only")
            look("edge-paper")

            # empty, sample, error, loading
            for f in Path(tmp).glob("*.jsonl"):
                f.unlink()
            arena.races, arena.pending = [], []
            page.click("[data-src=real]")
            page.wait_for_selector("#paEdge .pa-state [data-e=sample]")
            look("edge-empty")
            page.click("[data-t=arena]")
            page.wait_for_selector("#paMain .pa-state [data-a=sample]")
            look("arena-empty")
            page.click("[data-a=sample]")
            page.wait_for_selector("#paCurve svg")
            ok("SAMPLE" in page.inner_text("#paMain") and page.locator("[data-a=launch]").count() == 0, "sample is marked and read-only")
            look("arena-sample")
            page.click("[data-a=sample]")
            page.wait_for_selector("#paMain .pa-state")
            ok(not list(Path(tmp).glob("*.jsonl")), "sample left no file")
            override["/api/paper-arena"] = (502, {"ok": False, "error": "boom"})
            page.reload()
            if w < 761:                                    # the phone starts on its positions
                page.wait_for_selector("#viewHome .sk-hero")
                page.click("#bottomnav [data-view=pools]")
            page.wait_for_selector(".pcard" if w < 761 else "#pools tr[data-pool]")
            page.click(f"{nav} [data-view=arena]")
            page.wait_for_selector("#paMain .pa-state.err")
            look("arena-error")
            override.clear()
            page.click("[data-a=retry]")
            page.wait_for_selector("#paMain .pa-state [data-a=sample]")
            page.evaluate("window._f = window.fetch; window.fetch = u => String(u).includes('edge-lab') ? new Promise(() => {}) : window._f(u); document.querySelector('[data-t=edge]').click()")
            ok(page.locator("#paEdge [aria-busy=true]").count() == 1, "loading state")
            look("edge-loading")
            page.click(f"{nav} [data-view={'home' if w < 761 else 'portfolio'}]")
            ok(page.locator("#viewArena").is_hidden(), "leaves cleanly")
            page.close()
            assert not fails, f"{w}x{h}: " + "\n".join(fails)
            print(f"PASS {w}x{h}")
        browser.close()
        srv.shutdown()


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if out:
        out.mkdir(parents=True, exist_ok=True)
    main(out)

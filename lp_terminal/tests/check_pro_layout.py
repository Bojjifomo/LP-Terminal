"""DLMM Pro section in a real browser at 390x844 and 1280x800, against the real server code, offline.

Run: python3 lp_terminal/tests/check_pro_layout.py [screenshot-dir]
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

from dlmm_pro import engine  # noqa: E402
from lp_terminal import web  # noqa: E402
from lp_terminal.tests.check_arena_layout import CONTRAST, FIT, TOUCH  # noqa: E402
from lp_terminal.tests.test_dlmm_pro import COIN, POOL, TWIN, WALLET, api_pool  # noqa: E402

NOW = time.time()


def pools() -> list[dict]:
    rows = []
    for i, over in enumerate(({}, {"fees": {**api_pool()["fees"], "4h": 9.0}}, {"tvl": 900.0}, {"add_liquidity_enabled": False})):
        p = api_pool([POOL, TWIN, WALLET, COIN][i], created_at=(NOW - 3e5) * 1000, **over)
        p["token_x"] = {**p["token_x"], "symbol": ["LONGNAMECOINXYZ", "FADE", "TINY", "SHUT"][i]}
        r = engine.normalize(p, NOW)
        rows.append({**r, "verdict": engine.judge(r, engine.config(), NOW)})
    return rows


def canned() -> dict:
    rows = pools()
    days = [{"t": 1_797_292_800 + i * 86400, "feesUsd": 1234.5 / (i + 1), "volUsd": 9e4} for i in range(7)]
    side = {"netUsd": -12.34, "netPct": -2.4, "feesUsd": 8.1, "ilUsd": -20.0, "gasUsd": 0.1, "tirPct": 60.0, "exit": "open"}
    race = {"id": "r1", "symbol": "LONGNAMECOINXYZ", "quoteSymbol": "SOL", "capitalUsd": 500, "hours": 5.2, "live": True, "reason": "open", "late": True, "error": None, "token": COIN,
            "pro": side, "dlmm": {**side, "netUsd": 4.2}, "twinNote": None, "diffUsd": -16.54}
    pos = {"id": TWIN, "pool": POOL, "symbol": "LONGNAMECOINXYZ/SOL", "slices": 5, "loPct": -94.96, "hiPct": 3348.51, "inRange": False, "openedAt": NOW, "depositUsd": 154653.7, "withdrawnUsd": 0,
           "valueUsd": 153967.4, "unclaimedUsd": 613.3, "claimedUsd": 0, "pnlUsd": -72.9, "pnlPct": -0.05, "url": "#"}
    return {"pools": {"ok": True, "t": NOW, "rows": rows, "minTvlUsd": 500, "gates": engine.config()["gates"], "stats": {"tvlUsd": 7e5, "vol24hUsd": 1.5e7, "fee24hUsd": 3.4e4, "pools": 3900}},
            "pool": {"ok": True, "row": rows[1], "twin": {**rows[0], "venue": "dlmm"}, "days": days, "twinDays": days[1:], "notes": [], "presets": engine.config()["presets"]},
            "portfolio": {"ok": True, "t": NOW, "wallet": WALLET, "rows": [pos, {**pos, "pnlUsd": None, "pnlPct": None, "inRange": True}], "total": {"valueUsd": 3e5, "unclaimedUsd": 1226, "claimedUsd": 0, "pnlUsd": -72.9, "depositUsd": 3e5},
                          "closed": {"positions": 486, "pnlUsd": 2593.9, "feesUsd": 5556.0, "depositUsd": 2e5}, "notes": ["1 posisi belum punya nilai terbaru dari API, jadi nggak ikut dijumlah."]},
            "arena": {"ok": True, "paper": True, "t": NOW, "offline": False, "headline": "Belum bisa dijawab: baru 1 dari 8 koin yang selesai dibandingin.", "coins": 1, "need": 8, "diffUsd": -3.0, "wins": 0, "finished": 1,
                      "rows": [race, {**race, "id": "r2", "live": False, "late": False, "pro": {**side, "exit": "stop-loss"}}], "pending": [{"id": "p1", "source": "pro", "symbol": "WAITCOIN", "capitalUsd": 500, "note": "Nunggu candle…", "failed": False}],
                      "strategies": [{"name": "Setup lu", "netUsd": -3, "netPct": -0.6, "feesUsd": 4, "tirPct": 50, "races": 1}]},
            "simulate": {"ok": True, "dryRun": True, "open": {"ok": True}, "deposit": {"ok": True}, "slices": 5, "usd": 500}, "race": {"ok": True, "id": "r1", "note": None}, "race/close": {"ok": True}}


def main(shots: Path | None):
    from playwright.sync_api import sync_playwright
    data = canned()
    with sync_playwright() as pw, tempfile.TemporaryDirectory() as tmp:
        web.init_runtime()
        srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{srv.server_port}/"
        browser = pw.chromium.launch(headless=True, executable_path=os.getenv("CHROME_BIN"))
        for w, h in ((390, 844), (1280, 800)):
            web.DATA = Path(tmp) / str(w)                                 # the last view is remembered on disk
            web.DATA.mkdir()
            fails, posted, mode = [], [], {"v": "live"}
            ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=2 if shots else 1)
            page = ctx.new_page()
            page.set_default_timeout(8000)
            page.on("pageerror", lambda e: fails.append("pageerror " + str(e)))
            page.on("console", lambda m: fails.append("console " + m.text) if m.type == "error" else None)

            def route(r):
                path = "/" + r.request.url.split("/", 3)[3].split("?")[0]
                if not r.request.url.startswith(url) or path.startswith("/api/trade/"):
                    fails.append("forbidden request " + r.request.url)
                    return r.abort()
                if path == "/api/activity":                                # the app's own floating panel, checked elsewhere
                    return r.fulfill(json={"items": [], "tasks": []})
                if path.startswith("/api/pro/") and mode["v"] == "live":
                    if r.request.method == "POST":
                        posted.append((path, json.loads(r.request.post_data)))
                    return r.fulfill(json=data[path[9:]])
                return r.continue_()

            def ok(cond, name):
                if not cond:
                    fails.append(name)

            def until(js):                                                # wait_for_function needs eval, which the CSP forbids
                for _ in range(80):
                    if page.evaluate(js):
                        return
                    page.wait_for_timeout(100)
                fails.append("never true: " + js)

            def look(name):
                for label, js in (("overflow", FIT), ("contrast", CONTRAST), *((("touch", TOUCH),) if w < 761 else ())):
                    bad = page.evaluate(js, "#viewPro")
                    ok(not bad, f"{name} {label} {bad}")
                if shots:
                    page.screenshot(path=str(shots / f"pro-{name}-{w}.png"), full_page=True)

            nav = "#bottomnav" if w < 761 else "nav:not(.bottomnav)"
            page.route("**/*", route)
            page.goto(url)
            page.wait_for_selector("html[data-chain=elysium]")
            ok(not page.locator(f"{nav} [data-view=pro]").is_visible(), "tab only on Solana")
            page.keyboard.press("3")
            page.wait_for_selector("html[data-chain=solana]")
            until("typeof state !== 'undefined' && state.cfg")  # the app restores its last view while it boots

            # real server, offline: a clear error with a way out
            mode["v"] = "real"
            if page.locator("#actPanel .actlist").is_visible():
                page.click("#actPanel [data-acttoggle]") if page.locator("#actPanel [data-acttoggle]").count() else page.locator("#actPanel > *").first.click()
            page.click(f"{nav} [data-view=pro]")
            page.wait_for_selector("#viewPro .pa-state.err")
            ok("offline" in page.inner_text("#dpMain"), "offline message")
            look("error")
            page.click("#dpTabs [data-t=pf]")
            page.wait_for_selector("#dpAddr")
            ok("belum diisi" in page.inner_text("#dpMain"), "empty wallet state")
            page.fill("#dpAddr", "5" * 88)
            page.click("#dpWallet button")
            ok(page.input_value("#dpAddr") == "" and page.evaluate("localStorage.getItem('lpterm.proWallet')") is None, "pasted key is dropped")
            look("wallet")
            page.click("#dpTabs [data-t=arena]")
            page.wait_for_selector("#viewPro .pa-state")
            look("arena-empty")

            mode["v"] = "live"
            page.click("#dpTabs [data-t=pools]")
            page.wait_for_selector("[data-pool]")
            ok(page.locator("#dpMain tbody tr").count() == 2, "only passing pools by default")
            look("pools")
            page.check("#dpAll")
            ok(page.locator("#dpMain tbody tr").count() == 4, "all pools")
            page.click(f"[data-pool='{TWIN}']")
            page.wait_for_selector("#dpUsd")
            ok(page.input_value("#dpBot") == "45" and page.input_value("#dpSl") == "10", "wallet preset first")
            page.click("[data-preset='1']")
            ok(page.input_value("#dpBot") == "60" and page.input_value("#dpSl") == "", "wide preset")
            page.click("[data-preset='0']")
            page.click("[data-do=sim]")
            page.wait_for_selector("#dpMsg.pos")
            page.click("[data-do=race]")
            until("document.querySelector('#dpMsg').textContent.includes('Race dimulai')")
            ok([p for p, _ in posted] == ["/api/pro/simulate", "/api/pro/race"] and posted[0][1]["pool"] == TWIN and posted[1][1]["holdMinutes"] == 60 and posted[1][1]["stopLossPct"] == 10, f"posts {posted}")
            look("detail")
            page.click("#dpTabs [data-t=pf]")
            page.wait_for_selector("#dpMain tbody tr")
            look("portfolio")
            page.click("#dpTabs [data-t=arena]")
            page.wait_for_selector("[data-stop=r1]")
            page.click("[data-stop=r1]")
            ok(len(posted) == 2 and "Yakin" in page.inner_text("[data-stop=r1]"), "closing asks first")
            look("arena")
            page.click("[data-stop=r1]")
            page.wait_for_timeout(200)
            ok(posted[-1] == ("/api/pro/race/close", {"id": "r1"}), "close sent")
            ok(not page.locator("#stWallet").is_visible(), "regular wallet numbers hidden here")
            page.click(f"{nav} [data-view=portfolio]")
            ok(not page.locator("#viewPro").is_visible() and page.evaluate("!document.body.classList.contains('prov')"), "leaving the section")

            # remembered view must not open a section another chain doesn't have
            page.click(f"{nav} [data-view=pro]")
            page.keyboard.press("5")
            page.wait_for_selector("html[data-chain=ink]")
            page.wait_for_timeout(300)
            ok(not page.locator("#viewPro").is_visible(), "not on Ink")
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

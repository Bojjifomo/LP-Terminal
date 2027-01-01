"""Backlog dialog in a real browser, against the real server code, offline.

Run: python3 lp_terminal/tests/check_backlog_layout.py [screenshot-dir]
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
from lp_terminal.core import backlog  # noqa: E402
from lp_terminal.tests.check_arena_layout import CANNED, CONTRAST, FIT, TOUCH  # noqa: E402

FEED = {"items": [{"id": 1, "chain": "solana", "kind": "reenter", "title": "[SOL] reenter LONGNAMECOIN", "status": "failed", "startedAt": 1, "endedAt": 9,
                   "steps": [], "result": {"error": "Execution outcome unknown."}}], "tasks": []}


def seed(data: Path):
    h = backlog.begin(data, "solana", "reenter", {"symbol": "LONGNAMECOIN", "pool": "8" * 44, "id": "sol-demo"}, False)
    h[0]["start"] -= 74
    backlog.step(h[0], "Close 2 posisi terkonfirmasi", "5" * 88, True)
    h[0]["steps"][0]["t"] -= 61
    backlog.step(h[0], "Swap kedaluwarsa sebelum masuk blok", ok=False)
    backlog.exception(RuntimeError("Blockhash not found"))
    backlog.end(h, {"ok": False, "status": "partial", "stage": "swap", "error": "Swap kedaluwarsa. Close sudah masuk."})
    backlog.end(backlog.begin(data, "rh", "open", {"symbol": "OKCOIN", "usd": 50}, False), {"ok": True, "hash": "0x" + "a" * 64})
    for _ in range(4):
        backlog.error("scan pool", "bnb", TimeoutError("read timed out <img src=x onerror=alert(1)>"))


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
                backlog.bind(web.DATA)
                fails, override = [], {"/api/activity": (200, FEED)}
                ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=2 if shots else 1, accept_downloads=True)
                ctx.grant_permissions(["clipboard-read", "clipboard-write"])
                page = ctx.new_page()
                page.on("pageerror", lambda e: fails.append("pageerror " + str(e)) if "sengaja" not in str(e) else None)
                page.on("console", lambda m: fails.append("console " + m.text) if m.type == "error" and "status of 5" not in m.text else None)
                page.on("dialog", lambda d: d.accept())

                def route(r):
                    path = "/" + r.request.url.split("/", 3)[3].split("?")[0]
                    if not r.request.url.startswith(url) or path.startswith("/api/trade/"):
                        fails.append("forbidden request " + r.request.url)
                        return r.abort()
                    got = override.get(path) or (CANNED.get(path) and (200, CANNED[path]))
                    return r.fulfill(status=got[0], json=got[1]) if got else r.continue_()

                def ok(cond, name):
                    if not cond:
                        fails.append(name)

                def look(name, root="#backlog"):
                    for label, js in (("overflow", FIT), ("contrast", CONTRAST), *((("touch", TOUCH),) if w < 761 else ())):
                        bad = page.evaluate(js, root)
                        ok(not bad, f"{name} {label} {bad}")
                    if shots:
                        page.screenshot(path=str(shots / f"backlog-{name}-{w}.png"))

                page.route("**/*", route)
                page.goto(url)
                if w < 761:                                    # the phone starts on its positions
                    page.wait_for_selector("#viewHome .sk-hero")
                    page.click("#bottomnav [data-view=pools]")
                page.wait_for_selector(".pcard" if w < 761 else "#pools tr[data-pool]")
                look("ops", "#ops")
                ok(page.evaluate("document.querySelector('#ops').offsetHeight") <= (110 if w < 761 else 60), "ops bar height")

                # empty, then real records
                page.click("#backlogBtn")
                page.wait_for_selector("#blList >> text=Belum ada aksi")
                look("empty")
                page.click("[data-b=close]")
                seed(web.DATA)
                page.evaluate("setTimeout(() => { throw new Error('sengaja') }, 0)")
                for _ in range(50):
                    if any("sengaja" in e["msg"] for e in backlog.view()["errors"]):
                        break
                    page.wait_for_timeout(50)
                if w < 761:                                    # on the phone the log opens from Catatan
                    page.click("#bottomnav [data-view=notes]")
                    page.click("#viewNotes [data-do=activity]")
                page.click("#actPanel [data-backlog]")
                page.wait_for_selector("#blList details")
                ok(page.inner_text("#backlogBtn") == "Backlog · 2", "badge " + page.inner_text("#backlogBtn"))
                ok(page.locator("#blList img").count() == 0, "text is escaped")
                look("list")
                page.locator("#blList summary").first.click()
                page.wait_for_selector("#blList pre >> text=Blockhash not found")
                look("detail")
                page.fill("#blNote", "re-entry macet habis close")
                page.click("[data-b=copy]")
                page.wait_for_selector("#blMsg >> text=kesalin")
                text = page.evaluate("navigator.clipboard.readText()")
                for part in ("re-entry macet habis close", "Blockhash not found", "61.0 detik", "sengaja", "scan pool", "klik "):
                    ok(part in text, "report has " + part)
                with page.expect_download() as d:
                    page.click("[data-b=file]")
                ok(d.value.suggested_filename == f"backlog-{backlog.today()}.md" and "Blockhash" in Path(d.value.path()).read_text(), "download")
                ok(len(backlog._data["notes"]) == 1, "note saved once")

                # a phone on plain http has no clipboard API
                page.evaluate("Object.defineProperty(navigator, 'clipboard', {value: undefined}); document.execCommand = () => false")
                page.click("[data-b=copy]")
                page.wait_for_selector("#blText")
                page.wait_for_selector("#blMsg >> text=Belum kesalin")
                ok("Blockhash" in page.input_value("#blText"), "manual copy")
                look("manual")

                page.click("[data-b=clear]")
                page.wait_for_selector("#blList >> text=Belum ada aksi")
                ok(backlog.view()["problems"] == 0 and page.inner_text("#backlogBtn") == "Backlog", "cleared")
                override["/api/backlog"] = (502, {"error": "boom"})
                page.click("[data-b=close]")
                page.click("#backlogBtn")
                page.wait_for_selector("#blList >> text=gagal dibaca")
                look("error")
                override.pop("/api/backlog")
                page.click("[data-b=retry]")
                page.wait_for_selector("#blList >> text=Belum ada aksi")
                ctx.close()
                assert not fails, f"{w}x{h}: " + "\n".join(fails)
                print(f"PASS {w}x{h}")
        browser.close()
        srv.shutdown()


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if out:
        out.mkdir(parents=True, exist_ok=True)
    main(out)

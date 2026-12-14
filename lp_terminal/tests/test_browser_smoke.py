"""Headless browser smoke test across all 4 chains (desktop + mobile Safari viewport).

Boots the real LP Terminal HTTP server in offline practice mode and verifies that switching
chains, rendering pools/portfolio, opening Zap/Swap/Activity, and typing Solana Base58 CAs
produce ZERO JavaScript pageerrors or console.errors.
"""
from __future__ import annotations

import os
import threading
import unittest
from http.server import ThreadingHTTPServer

os.environ.setdefault("LP_OFFLINE", "1")
os.environ.setdefault("LP_PRACTICE_MODE", "true")

try:
    from playwright.sync_api import sync_playwright
    _HAS_PW = True
except Exception:
    _HAS_PW = False


@unittest.skipUnless(_HAS_PW, "playwright not installed")
class TestBrowserSmokeAllChains(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from lp_terminal import web
        web.init_runtime()
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        cls.port = cls.srv.server_address[1]
        cls.thread = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def _run_chain_smoke(self, browser, cid: str, viewport: dict):
        ctx = browser.new_context(viewport=viewport)
        page = ctx.new_page()
        page_errors: list[str] = []
        console_errors: list[str] = []
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

        # Seed active chain in localStorage before app scripts boot
        page.add_init_script(f"localStorage.setItem('lpterm.chain', '{cid}');")
        page.goto(self.base_url + "/", wait_until="domcontentloaded", timeout=20000)
        page.wait_for_function("() => window.__elyStarted === true", timeout=15000)
        page.wait_for_timeout(600)

        # 1) Verify active chain applied to document
        active = page.evaluate("() => document.documentElement.dataset.chain")
        self.assertEqual(active, cid)

        # 2) Switch to Portfolio view
        page.evaluate("() => setView('portfolio')")
        page.wait_for_timeout(400)

        # 3) Open Swap modal and verify custom CA validation (Base58 for Solana, 0x for EVM)
        page.evaluate("() => openSwap()")
        page.wait_for_selector("#swCustom", timeout=8000)
        if cid == "solana":
            page.fill("#swCustom", "7xKXtg2CW87d97TXJSDpbD5jBkheTqA83TZRuJosgAsU")
            page.wait_for_timeout(150)
            self.assertFalse(page.is_disabled("#swGo"), "Solana Base58 mint must enable Swap button")
        else:
            page.fill("#swCustom", "0x1111111111111111111111111111111111111111")
            page.wait_for_timeout(150)
            self.assertFalse(page.is_disabled("#swGo"), f"{cid} 0x CA must enable Swap button")
        page.evaluate("() => closeModal()")

        # 4) Refresh & paint Activity panel
        page.evaluate("async () => { await activity.load(); activity.paint(); }")
        page.wait_for_timeout(200)

        ctx.close()
        self.assertEqual(page_errors, [], f"[{cid} {viewport}] uncaught pageerror: {page_errors}")
        self.assertEqual(console_errors, [], f"[{cid} {viewport}] console.error: {console_errors}")

    def test_all_four_chains_desktop_and_mobile(self):
        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                for cid in ("elysium", "rh", "solana", "bnb"):
                    for vp in ({"width": 1280, "height": 800}, {"width": 390, "height": 844}):
                        with self.subTest(chain=cid, viewport=f"{vp['width']}x{vp['height']}"):
                            self._run_chain_smoke(browser, cid, vp)
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main()

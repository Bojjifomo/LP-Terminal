"""A ladder much narrower than usual never opens unless that exact range was confirmed. Offline."""
import json
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from unittest.mock import patch

from lp_terminal import web
from lp_terminal.cli import load_chain_config
from lp_terminal.core import chains, range_guard, settings
from lp_terminal.tests.test_arena_web import Base

POS = {"rangeTopPct": 0, "rangeBottomPct": -60, "minRangePct": 30}


class Rule(unittest.TestCase):
    def test_the_range_of_2026_12_25(self):
        self.assertIn("−11.5%", range_guard.refusal({"bottom": 11.5, "top": 0, "slices": 3}, POS))
        self.assertIsNone(range_guard.refusal({"bottom": 65, "top": 0}, POS))

    def test_depth_counts_from_the_start(self):
        self.assertTrue(range_guard.refusal({"bottom": 60, "top": 45}, POS))
        self.assertTrue(range_guard.refusal({"bottom": 60, "top": -45}, POS))      # BNB writes the start as a signed percent
        self.assertIsNone(range_guard.refusal({"bottom": 30}, POS))

    def test_confirmation_only_covers_the_range_that_was_shown(self):
        self.assertIsNone(range_guard.refusal({"bottom": 11.5, "narrowOk": 11.5}, POS))
        for seen in (True, 12, "x", None, float("nan")):
            self.assertTrue(range_guard.refusal({"bottom": 11.5, "narrowOk": seen}, POS), seen)

    def test_missing_values_use_the_configured_ladder(self):
        for body in ({}, {"bottom": None, "top": ""}, {"bottom": 0}):
            self.assertIsNone(range_guard.refusal(body, POS))

    def test_own_narrow_default_and_switched_off(self):
        self.assertIsNone(range_guard.refusal({"bottom": 20}, {**POS, "rangeBottomPct": -20}))
        self.assertTrue(range_guard.refusal({"bottom": 10}, {**POS, "rangeBottomPct": -20}))
        for off in (None, 0, ""):
            self.assertIsNone(range_guard.refusal({"bottom": 1}, {**POS, "minRangePct": off}))

    def test_every_chain_has_it_and_settings_can_change_it(self):
        for cid in chains.CHAINS:
            self.assertEqual(load_chain_config(cid)["position"]["minRangePct"], 30, cid)
        self.assertEqual((settings.clean("position.minRangePct", "15"), settings.clean("position.minRangePct", "")), (15.0, None))


class Server(Base):
    def post(self, action, body, practice=False):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with patch.object(web, "practice_mode", return_value=practice), patch.object(web, "start_trade_job", return_value={"ok": True, "pending": True}) as job, \
                    patch.object(web, "run_trade_action", return_value={"ok": True}) as run:
                req = urllib.request.Request(f"http://127.0.0.1:{srv.server_port}/api/trade/{action}?chain=solana", json.dumps(body).encode(), {"Content-Type": "application/json", "X-LP-Trade": "1"})
                with urllib.request.urlopen(req, timeout=10) as r:
                    return json.load(r), job.called or run.called
        finally:
            srv.shutdown()
            srv.server_close()

    def test_an_old_page_cannot_skip_the_rule(self):
        for extra in ({"async": True}, {}):
            res, started = self.post("open", {"pool": "p", "bottom": 11.5, "sol": 12, **extra})
            self.assertEqual((res["ok"], res["sent"], started), (False, False, False))

    def test_everything_else_goes_through(self):
        for action, body, practice in (("open", {"bottom": 65}, False), ("open", {"bottom": 11.5, "narrowOk": 11.5}, False), ("open", {"bottom": 11.5}, True),
                                       ("tight-open", {"widthPct": 2}, False), ("close", {"id": "x"}, False)):
            self.assertTrue(self.post(action, body, practice)[1], (action, body))


if __name__ == "__main__":
    unittest.main()

"""A finished rule never comes back when a new one is set. Solana rules are keyed by pool, so ids repeat. Offline."""
import json
import threading
import time
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from unittest.mock import patch

from lp_terminal import web
from lp_terminal.core import auto
from lp_terminal.tests.test_arena_web import Base

ID = "sol-DGWYaFwGEU"
ROW = {"id": ID, "pool": "x", "state": "in", "kind": "ladder", "valueUsd": 700, "feesUsd": 0}


class Leftover(Base):
    def setUp(self):
        super().setUp()
        self.store = auto.Store(self.dir / "solana")
        swap = patch.dict(web.STORES, {"solana": self.store})
        swap.start()
        self.addCleanup(swap.stop)

    def post(self, path, body):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            req = urllib.request.Request(f"http://127.0.0.1:{srv.server_port}/api/auto/{path}?chain=solana", json.dumps({"id": ID, **body}).encode(),
                                         {"Content-Type": "application/json", "X-LP-Trade": "1", "X-ELY-Trade": "1"})
            with urllib.request.urlopen(req, timeout=10) as r:
                return json.load(r)["auto"]["rules"][ID]
        finally:
            srv.shutdown()
            srv.server_close()

    def old(self, status):
        self.store.set_rule(ID, {k: v for k, v in web.AUTO_PRESETS["safe"].items() if k != "label"}, {"pool": "x"}, time.time())
        self.store.patch(ID, {"status": status, "peakPnlPct": 6.6, "trailStopPct": 4.6, "dayCount": 2, "lastFire": 5.0})

    def test_only_the_new_take_profit_after_a_finished_rule(self):
        self.old("done")
        rule = self.post("rule", {"merge": True, "tp": 10})
        self.assertEqual((rule["tp"], rule["trailDrop"], rule["beAt"], rule["above"], rule["claimMode"]), (10, None, None, "hold", "off"))
        self.assertEqual((rule["dayCount"], rule["lastFire"], rule["status"]), (2, 5.0, "armed"))      # daily limits stay
        self.assertEqual(auto.decide(rule, {**ROW, "pnlPct": 5.0}, auto.clean_global({}), time.time())["action"], "none")
        self.assertEqual(auto.decide(rule, {**ROW, "pnlPct": 10.0}, auto.clean_global({}), time.time())["trigger"], "tp")

    def test_an_old_peak_does_not_close_the_new_position(self):
        for path, body in (("preset", {"preset": "safe"}), ("rule", {"tp": 10, "trailStart": 5, "trailDrop": 2})):
            self.old("done")
            rule = self.post(path, body)
            self.assertNotIn("peakPnlPct", rule)
            self.assertEqual(auto.decide(rule, {**ROW, "pnlPct": 0.1}, auto.clean_global({}), time.time())["action"], "none")

    def test_changing_a_running_rule_keeps_its_other_parts(self):
        self.old("armed")
        rule = self.post("rule", {"merge": True, "tp": 20})
        self.assertEqual((rule["tp"], rule["trailStart"], rule["trailDrop"], rule["peakPnlPct"]), (20, 5, 2, 6.6))


if __name__ == "__main__":
    unittest.main()

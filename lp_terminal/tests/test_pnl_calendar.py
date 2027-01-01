"""The curve and calendar of Catatan, and the PnL alerts that only tell. Offline."""
import json
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from lp_terminal import web
from lp_terminal.core import auto, chains, notify, pnl_calendar
from lp_terminal.tests.test_arena_web import Base

NOW = time.time()
USDG = chains.CHAINS["rh"]["contracts"]["usdc"].lower()


def seed(data: Path, trades, chain="rh", usd=USDG):
    """trades: (symbol, in, out, closed seconds ago). Each was opened an hour before."""
    ops, tx = [], {}
    for i, (sym, paid, got, ago) in enumerate(trades):
        for act, amount, ts in (("open", -paid, NOW - ago - 3600), ("closeswap", got, NOW - ago)):
            h = f"{act}{i}"
            ops.append({"op": h, "ts": ts, "chain": chain, "wallet": "0x1", "action": act, "ok": True, "auto": False, "ids": [f"p{i}"], "pool": f"0xpool{i}",
                        "symbol": sym, "token": f"0xt{i}", "strategy": "Ladder", "hashes": [h], "px": {"native": 2000, "token": 1}, "mark": {}})
            tx[f"{chain}:{h}"] = {"native": 0, "gas": 0, "tokens": {usd: amount}, "block": i, "ok": True, "exact": True}
    (data / "cash_ops.jsonl").write_text("".join(json.dumps(o) + "\n" for o in sorted(ops, key=lambda o: o["ts"])))
    (data / "cash_tx.json").write_text(json.dumps(tx))


class Calendar(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        seed(self.dir, [("AAA", 100, 160, 5 * 86400), ("BBB", 100, 80, 3 * 86400), ("AAA", 100, 90, 3 * 86400 - 60)])

    def test_history_only_fills_the_time_before_the_book(self):
        hist = [{"ts": NOW - 40 * 86400, "chain": "rh", "symbol": "OLD", "pnlUsd": 7}, {"ts": NOW - 3 * 86400, "chain": "rh", "symbol": "BBB", "pnlUsd": -20},
                {"ts": NOW - 2 * 86400, "chain": "solana", "symbol": "SOLCOIN", "pnlUsd": -5}, {"ts": NOW - 86400, "chain": "solana", "symbol": "X", "pnlUsd": None}]
        v = pnl_calendar.view(self.dir, hist, 30, NOW)
        self.assertEqual([(t["symbol"], t["old"]) for t in v["trades"]], [("OLD", True), ("AAA", False), ("BBB", False), ("AAA", False), ("SOLCOIN", True)])
        self.assertEqual((v["range"]["netUsd"], v["range"]["bookUsd"], v["range"]["oldUsd"], v["range"]["n"], v["range"]["oldN"]), (25, 30, -5, 4, 1))
        self.assertEqual(pnl_calendar.view(self.dir, hist, 0, NOW)["range"]["netUsd"], 32)

    def test_every_chain_gets_its_own_start(self):
        hist = [{"ts": NOW - 4 * 86400, "chain": c, "symbol": c, "pnlUsd": 1} for c in chains.ALL_CHAINS]
        old = {t["chain"] for t in pnl_calendar.trades(self.dir, hist) if t["old"]}
        self.assertEqual(old, set(chains.ALL_CHAINS) - {"rh"})

    def test_what_is_left_without_the_best_coin(self):
        self.assertEqual(pnl_calendar.view(self.dir, [], 30, NOW)["range"]["best"], {"chain": "rh", "symbol": "AAA", "netUsd": 50, "restUsd": -20, "coins": 2})
        self.assertIsNone(pnl_calendar.view(self.dir, [], 4, NOW)["range"]["best"])            # no coin earned anything

    def test_days_are_local_days_and_match_the_total(self):
        v = pnl_calendar.view(self.dir, [], 30, NOW)
        self.assertEqual(v["trades"][0]["day"], time.strftime("%Y-%m-%d", time.localtime(NOW - 5 * 86400)))
        self.assertEqual(v["today"], time.strftime("%Y-%m-%d", time.localtime(NOW)))

    def test_nothing_yet(self):
        with tempfile.TemporaryDirectory() as empty:
            v = pnl_calendar.view(Path(empty), [], 30, NOW)
        self.assertEqual((v["trades"], v["range"]["n"], v["range"]["best"]), ([], 0, None))


class Served(Base):
    def setUp(self):
        super().setUp()
        srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.url = f"http://127.0.0.1:{srv.server_port}"

    def call(self, path, body=None):
        req = urllib.request.Request(self.url + path, json.dumps(body).encode() if body else None, {"Content-Type": "application/json", "X-LP-Trade": "1"})
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.load(r)


class Endpoint(Served):
    def test_pnl_days(self):
        seed(self.dir, [("AAA", 100, 130, 7200)])
        v = self.call("/api/pnl-days?days=30")
        self.assertEqual((v["ok"], v["reading"], v["range"]["netUsd"], v["trades"][0]["symbol"]), (True, [], 30, "AAA"))


class Alert(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store, self.said, self.sent, self.t = auto.Store(Path(tmp.name)), [], [], 1000.0

    def tick(self, pnl, answer=True, **more):
        self.t += 60
        row = {"id": "p1", "pool": "0xp", "symbol": "KOIN", "pnlPct": pnl, "valueUsd": 1150, "state": "in", "positions": [{"tokenId": "1"}], **more}

        def say(text):
            self.said.append(text)
            return answer
        return auto.run_once(self.store, [row], False, self.t, lambda *a: self.sent.append(a) or {"ok": True}, say=say)

    def rule(self, **body):
        return self.store.set_rule("p1", body, {"pool": "0xp", "symbol": "KOIN"}, self.t)

    def test_tells_once_and_never_trades(self):
        self.rule(alertUp=15, alertDown=10)
        for pnl in (3, 15.2, 15.4, 16, 4, 15.5, 17):
            self.tick(pnl)
        self.assertEqual(len(self.said), 1)
        self.assertIn("+15.4%", self.said[0])
        self.assertIn("nggak ditutup", self.said[0])
        self.tick(-10.5), self.tick(-11)
        self.assertEqual(len(self.said), 2)
        self.assertIn("-10%", self.said[1])
        self.assertEqual(self.sent, [])
        self.assertEqual(self.store.view()["rules"]["p1"]["status"], "armed")

    def test_one_odd_price_stays_quiet(self):
        self.rule(alertUp=15)
        for pnl in (2, 90, 2, None, 90, 2):
            self.tick(pnl)
        self.assertEqual(self.said, [])

    def test_saved_again_is_not_said_again_but_a_new_limit_is(self):
        self.rule(alertUp=15)
        self.tick(16), self.tick(16)
        self.rule(alertUp=15, sl=20)
        self.tick(16), self.tick(16)
        self.assertEqual(len(self.said), 1)
        self.rule(alertUp=16)
        self.tick(17), self.tick(17)
        self.assertEqual(len(self.said), 2)

    def test_a_message_that_did_not_arrive_is_tried_again_a_few_times(self):
        self.rule(alertUp=15)
        with patch.object(notify, "channels", return_value=["ntfy"]):
            for _ in range(30):
                self.tick(16, answer=False)
        self.assertEqual(len(self.said), auto.ALERT_TRIES)

    def test_the_stop_still_closes_next_to_an_alert(self):
        self.rule(alertDown=10, sl=20)
        self.tick(-25)
        self.assertEqual([a[0] for a in self.sent], ["exit"])
        self.assertFalse(any("Cuma kabar" in s for s in self.said))

    def test_paused_and_a_new_position_say_nothing(self):
        self.rule(alertUp=15)
        self.store.set_global({"paused": True})
        self.tick(16), self.tick(16)
        self.assertEqual(self.said, [])
        self.store.set_global({"paused": False})
        self.tick(5)
        self.tick(16, positions=[{"tokenId": "2"}]), self.tick(16, positions=[{"tokenId": "2"}])
        self.assertFalse(any("Cuma kabar" in s for s in self.said))

    def test_an_alert_is_not_a_stop(self):
        rule = self.rule(alertDown=10)
        self.assertEqual(rule["alertDown"], -10)
        self.assertFalse(auto.has_stop(rule))
        self.assertFalse(auto.is_empty(auto.clean_rule({"alertUp": 5})))
        self.assertTrue(auto.is_empty(auto.clean_rule({"alertUp": "abc", "alertDown": 0})))


class AlertWeb(Served):
    def test_merge_keeps_the_alert_and_a_preset_does_too(self):
        post = self.call
        for chain in chains.ALL_CHAINS:
            p = patch.dict(web.STORES, {chain: auto.Store(self.dir / chain)})
            p.start()
            self.addCleanup(p.stop)
        for chain in chains.ALL_CHAINS:
            post("/api/auto/rule", {"chain": chain, "id": "x", "alertDown": 10, "alertUp": 15, "symbol": "K"})
            post("/api/auto/rule", {"chain": chain, "id": "x", "tp": 30, "merge": True})
            r = web.STORES[chain].view()["rules"]["x"]
            self.assertEqual((r["alertUp"], r["alertDown"], r["tp"]), (15, -10, 30), chain)
            post("/api/auto/preset", {"chain": chain, "id": "x", "preset": "scalp"})
            r = web.STORES[chain].view()["rules"]["x"]
            self.assertEqual((r["alertUp"], r["alertDown"], r["sl"]), (15, -10, -10), chain)
            post("/api/auto/preset", {"chain": chain, "id": "x", "preset": "clear"})
            self.assertNotIn("x", web.STORES[chain].view()["rules"], chain)


if __name__ == "__main__":
    unittest.main()

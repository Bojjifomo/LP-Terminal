"""Unit and HTTP integration tests for LP Terminal (core + adapters + web API)."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from lp_terminal import cli, web
from lp_terminal.adapters import base
from lp_terminal.core import auto, chains, feed, filters, journal, settings


class TestCore(unittest.TestCase):
    def test_chain_registry_and_config_overrides(self):
        self.assertEqual(chains.CHAIN_ORDER, ("elysium", "rh", "solana"))
        ely = cli.load_chain_config("elysium", overlay=False)
        rh = cli.load_chain_config("rh", overlay=False)
        sol = cli.load_chain_config("solana", overlay=False)
        self.assertEqual(ely["universe"]["quotes"], "USDC")
        self.assertEqual(rh["universe"]["quotes"], "USDG")
        self.assertEqual(sol["universe"]["quotes"], "USDC+SOL")
        self.assertEqual(sol["gates"]["minFeePctDay"], 2.74)

    def test_auto_trailing_and_breakeven(self):
        with tempfile.TemporaryDirectory() as td:
            st = auto.Store(Path(td))
            st.set_global({"holdSec": 0, "cooldownSec": 60, "maxPerDay": 5})
            r = {"id": "p1", "pool": "0x1", "symbol": "MEME", "state": "in", "pnlPct": 8.0, "valueUsd": 300}
            st.set_rule("p1", {"trailStart": 5, "trailDrop": 2, "beAt": 4}, r, 10)
            calls = []
            auto.run_once(st, [r], False, 100, lambda a, rl, rw, d: (calls.append(a), {"ok": True})[1])
            self.assertEqual(calls, [])
            rule = st.view()["rules"]["p1"]
            self.assertEqual((rule["peakPnlPct"], rule["trailStopPct"]), (8.0, 6.0))
            r_drop = {**r, "pnlPct": 5.8}
            auto.run_once(st, [r_drop], False, 200, lambda a, rl, rw, d: (calls.append(a), {"ok": True})[1])
            self.assertEqual(calls, ["exit"])
            self.assertEqual(st.view()["rules"]["p1"]["status"], "done")

    def test_filters_and_ping_and_clones(self):
        cfg = cli.load_chain_config("elysium", overlay=False)
        rows = [
            {"chain": "elysium", "pool": "0xa", "token": "0x1", "symbol": "FOO", "lpFeePct": 1.0,
             "tvlUsd": 25000, "mcapUsd": 500000, "ageHours": 24, "fees": {"1h": 30, "24h": 700},
             "feePctDay": {"1h": 2.88, "24h": 2.8}, "vol": {"1h": 3000, "24h": 70000}, "chg": {"1h": 2.0, "6h": 0}, "txns": {}},
            {"chain": "elysium", "pool": "0xb", "token": "0x2", "symbol": "FOO", "lpFeePct": 1.0,
             "tvlUsd": 25000, "mcapUsd": 500000, "ageHours": 2, "fees": {"1h": 30, "24h": 700},
             "feePctDay": {"1h": 2.88, "24h": 2.8}, "vol": {"1h": 3000, "24h": 70000}, "chg": {"1h": 2.0, "6h": 0}, "txns": {}},
        ]
        base.mark_clones(rows)
        self.assertIsNone(rows[0].get("clone"))
        self.assertIsNotNone(rows[1].get("clone"))
        for r in rows:
            r["verdict"] = filters.evaluate(r, cfg, 1_700_000_000, size_usd=400)
        self.assertEqual(rows[0]["verdict"]["level"], "OPEN")
        ping = base.rank_ping(rows, cfg)
        self.assertEqual([p["pool"] for p in ping], ["0xa"])

    def test_journal_multi_chain_review_and_csv(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            journal.record(d, {"ts": 1000, "chain": "elysium", "symbol": "AAA", "pnlUsd": 45, "pnlPct": 10.0, "flags": ["pool muda"]})
            journal.record(d, {"ts": 1001, "chain": "solana", "symbol": "BBB", "pnlUsd": -15, "pnlPct": -3.0, "flags": []})
            all_rev = journal.review(journal.load(d, "all"))
            self.assertEqual(all_rev["n"], 2)
            self.assertEqual(all_rev["pnlUsd"], 30.0)
            self.assertEqual(all_rev["winRatePct"], 50.0)
            self.assertIn("elysium", all_rev["chains"])
            self.assertIn("solana", all_rev["chains"])
            csv_txt = journal.to_csv(journal.load(d, "all"))
            self.assertIn("chain,symbol,pool", csv_txt)

    def test_settings_overlay_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "settings.json"
            base_cfg = cli.load_chain_config("elysium", overlay=False)
            ov = settings.save_overlay(p, base_cfg, {"trade.slippagePct": "2.5", "filterPreset": "strict"})
            self.assertEqual(ov["trade.slippagePct"], 2.5)
            self.assertEqual(ov["filterPreset"], "strict")
            applied = settings.apply(cli.load_chain_config("elysium", overlay=False), settings.load_overlay(p))
            self.assertEqual(applied["trade"]["slippagePct"], 2.5)
            self.assertEqual(applied["gates"]["minFeePctDay"], 2.74)


class TestWebServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        web.DATA = Path(cls.tmp.name)
        cli.DATA = Path(cls.tmp.name)
        web.ADAPTERS.clear()
        web.STORES.clear()
        web.init_runtime()
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        cls.port = cls.srv.server_address[1]
        cls.th = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.th.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.tmp.cleanup()

    def _get(self, path: str):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=5) as r:
            return r.status, r.read()

    def _post(self, path: str, body: dict):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "X-LP-Trade": "1"},
        )
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())

    def test_static_and_config_and_practice_trades(self):
        st, html = self._get("/")
        self.assertEqual(st, 200)
        self.assertIn(b"LP Terminal", html)

        st, raw = self._get("/api/config")
        self.assertEqual(st, 200)
        cfg = json.loads(raw)
        self.assertEqual(cfg["order"], ["elysium", "rh", "solana"])
        self.assertTrue(cfg["practice"])

        # Practice trade across all 3 chains logs to unified activity feed
        for cid in ("elysium", "rh", "solana"):
            st, res = self._post("/api/trade/swap", {"chain": cid, "token": "0x" + "1" * 40, "amount": "all", "slippage": 1})
            self.assertEqual(st, 200)
            self.assertTrue(res["ok"])
            self.assertTrue(res["dryRun"])

        st, raw = self._get("/api/activity?chain=all")
        act = json.loads(raw)
        self.assertEqual(len(act["items"]), 3)
        self.assertEqual({x["chain"] for x in act["items"]}, {"elysium", "rh", "solana"})

        # Auto rule with trailing stop + breakeven merges cleanly
        st, res = self._post("/api/auto/rule", {"chain": "elysium", "id": "v4-1", "tp": 10, "trailStart": 5, "trailDrop": 2, "beAt": 4, "merge": True})
        self.assertEqual(st, 200)
        rl = res["auto"]["rules"]["v4-1"]
        self.assertEqual((rl["tp"], rl["trailStart"], rl["trailDrop"], rl["beAt"]), (10.0, 5.0, 2.0, 4.0))


if __name__ == "__main__":
    unittest.main()

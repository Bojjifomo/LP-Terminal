"""web.py wiring: journal snapshot, trade isolation, and arena routes that never wait on candles."""
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from lp_terminal import web
from lp_terminal.core import journal, paper_arena as pa, ta_range as ta

CHAINS = ("elysium", "rh", "solana", "bnb")
ACTIONS = ("open", "close", "closeswap", "reenter", "flip")
ENGINE = {"elysium": "execute_elysium", "rh": "execute_rh", "solana": "execute_solana", "bnb": "execute_bnb"}


def wait_for(fn, sec=5):
    end = time.monotonic() + sec
    while time.monotonic() < end:
        if fn():
            return True
        time.sleep(0.01)
    return False


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        web.init_runtime()
        env = patch.dict(os.environ, {"LP_OFFLINE": "1", "LP_PRACTICE_MODE": "true"})
        for p in (env, patch.object(web, "DATA", self.dir), patch.object(web, "_POOL_CACHE", {}), patch.object(web, "_PF_CACHE", {}),
                  patch.object(web, "_ARENA", {}), patch.object(web.notify, "critical", lambda *a: None)):
            p.start()
            self.addCleanup(p.stop)
        for ad in web.ADAPTERS.values():
            p = patch.object(ad, "wallet_from_env", return_value="0xWallet")
            p.start()
            self.addCleanup(p.stop)

    def portfolio(self, chain, **kw):
        row = {"id": "g1", "pool": "0xp", "symbol": "ABC", "token": "0xt", "price": 1.0, "depositUsd": 100.0, "pnlUsd": -7.5, "pnlPct": -7.5,
               "heldHours": 3.0, "feesUsd": 1.2, "lpFeePct": 1, "positions": [{"tokenId": 1}, {"tokenId": 2}], **kw}
        web._PF_CACHE[f"{chain}:0xwallet"] = {"t": time.time() - 40, "rows": [row]}

    def live(self, chain, action, result, **params):
        """The whole live path around a mocked engine."""
        with patch.object(web, "practice_mode", return_value=False), patch.object(web.preflight, "gate", return_value=None), \
                patch.object(web.engines, ENGINE[chain], return_value=result):
            return web.run_trade_action(chain, action, {"id": "g1", "pool": "0xp", "symbol": "ABC", **params})


class Snapshot(Base):
    def test_close_records_labelled_mark_on_every_chain(self):
        for chain in CHAINS:
            for action in ("close", "closeswap"):
                with self.subTest(chain=chain, action=action):
                    self.portfolio(chain)
                    self.assertTrue(self.live(chain, action, {"ok": True, "hash": "0x1"}, operationId=action)["ok"])
                    row = journal.load(self.dir)[-1]
                    self.assertEqual((row["pnlUsd"], row["pnlPct"], row["depositUsd"], row["heldHours"]), (-7.5, -7.5, 100.0, 3.0))
                    self.assertEqual(row["pnlBasis"], "pre_close_mtm")
                    self.assertAlmostEqual(row["markAgeSec"], 40, delta=5)
        self.assertEqual(journal.review(journal.load(self.dir))["n"], 8)

    def test_auto_exit_gets_the_snapshot_too(self):
        self.portfolio("rh")
        self.live("rh", "closeswap", {"ok": True, "hash": "0x1"}, _auto=True, ids=[1, 2])
        row = journal.load(self.dir)[-1]
        self.assertEqual((row["auto"], row["pnlUsd"]), (True, -7.5))

    def test_unknown_position_writes_the_old_row_and_caller_figures_win(self):
        self.live("rh", "close", {"ok": True, "hash": "0x1"})
        row = journal.load(self.dir)[-1]
        self.assertIsNone(row["pnlUsd"])
        self.assertNotIn("pnlBasis", row)
        self.portfolio("rh")
        self.live("rh", "close", {"ok": True, "hash": "0x2"}, pnlUsd=3, pnlPct=1, operationId="b")
        row = journal.load(self.dir)[-1]
        self.assertEqual(row["pnlUsd"], 3)
        self.assertNotIn("pnlBasis", row)

    def test_failed_or_simulated_close_writes_nothing(self):
        self.portfolio("rh")
        self.live("rh", "close", {"ok": False, "sent": False, "retryable": True, "error": "x"})
        web.run_trade_action("rh", "close", {"id": "g1", "pool": "0xp"})
        self.assertEqual(journal.load(self.dir), [])

    def test_path_goes_to_the_journal_and_csv_keeps_its_columns(self):
        self.portfolio("rh", heldHours=0.1)
        rec, pf = web.get_paths(), web._PF_CACHE["rh:0xwallet"]
        for i in range(400):
            rec.observe("rh", "0xwallet", {**pf, "t": pf["t"] + i * 300})
        self.live("rh", "close", {"ok": True, "hash": "0x1"})
        rows = journal.load(self.dir)
        self.assertTrue(60 < len(rows[-1]["pricePath"]) <= 240)
        lines = journal.to_csv(rows).splitlines()
        self.assertEqual(lines[0], "ts,chain,symbol,pool,how,auto,depositUsd,pnlUsd,pnlPct,heldHours,level,flags,counterThesis,volTriageNote")
        self.assertEqual(len(lines), 2)
        self.assertEqual(journal.to_csv([{"ts": 1, "chain": "rh"}]).splitlines()[0], lines[0])


class Isolation(Base):
    def result(self, action):
        return {"ok": True, "hash": "0x1", "positions": [5]}

    def test_nothing_in_the_arena_can_change_a_trade_result(self):
        boom = Exception("arena broke")
        clean, hit = {}, 0
        for chain in CHAINS:
            for action in ACTIONS:
                self.portfolio(chain)
                clean[chain, action] = self.live(chain, action, self.result(action), operationId="clean", usd=100)
        targets = ((web, "get_arena"), (web, "get_paths"), (web, "_position_row"), (web, "_cached_pool_row"), (web, "_trade_setup"),
                   (web.journal, "record"), (pa.Arena, "on_trade"), (web.threading, "Thread"))
        for obj, name in targets:
            for chain in CHAINS:
                for action in ACTIONS:
                    self.portfolio(chain)
                    with self.subTest(broken=name, chain=chain, action=action), patch.object(obj, name, side_effect=boom):
                        res = self.live(chain, action, self.result(action), operationId=f"{name}", usd=100)
                    self.assertEqual({**res, "operationId": 0}, {**clean[chain, action], "operationId": 0})
                    self.assertTrue(res["ok"])
                    hit += 1
        self.assertEqual(hit, len(targets) * len(CHAINS) * len(ACTIONS))

    def test_a_hanging_arena_does_not_delay_the_trade(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        with patch.object(pa.Arena, "on_trade", side_effect=lambda *a, **k: gate.wait(20)):
            t = time.monotonic()
            self.assertTrue(self.live("rh", "open", self.result("open"), usd=100)["ok"])
            self.assertLess(time.monotonic() - t, 2)

    def test_failed_trades_are_returned_unchanged_and_start_nothing(self):
        with patch.object(pa.Arena, "on_trade") as hook:
            res = self.live("bnb", "open", {"ok": False, "sent": False, "retryable": True, "error": "no"}, usd=100)
            self.assertEqual((res["ok"], res["error"]), (False, "no"))
            unknown = self.live("bnb", "open", {"ok": True, "status": "confirmation_unknown", "requiresAttention": True}, usd=100, operationId="u")
            self.assertFalse(unknown["ok"])
            time.sleep(0.05)
            hook.assert_not_called()

    def test_hook_passes_your_real_shape_with_each_chains_sign(self):
        row = {"pool": "0xp", "token": "0xt", "symbol": "ABC", "quoteSymbol": "USDC", "lpFeePct": 1, "tvlUsd": 9000}
        hist = pa.sample_candles(bars=400, t_end=time.time())
        for chain, top in (("elysium", 4), ("rh", 4), ("solana", 4), ("bnb", -4)):
            with self.subTest(chain=chain):
                web._POOL_CACHE[chain] = {"rows": [row]}
                arena = web.get_arena()
                arena.feed = ta.CandleFeed(lambda *a: hist, spacing=0)
                with patch.object(web.engines, "ensure_elysium", return_value=None), patch.object(web.engines, "ensure_rh", return_value=None):
                    self.live(chain, "open", self.result("open"), usd=250, slices=2, top=top, bottom=20)
                    self.assertTrue(wait_for(lambda: any(p["facts"]["chain"] == chain for p in arena.pending)))
                arena.tick()
                race = next(r for r in arena.races if r["facts"]["chain"] == chain)
                you = race["strategies"][0]
                self.assertEqual((you["id"], len(you["slices"]), race["capitalUsd"], race["source"]), ("you", 2, 250, "real"))
                self.assertAlmostEqual(you["hiPct"], -4, delta=0.6)
                self.assertAlmostEqual(you["loPct"], -20, delta=0.6)


class Routes(Base):
    def setUp(self):
        super().setUp()
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.row = {"pool": "0xp", "token": "0xt", "symbol": "ABC", "quoteSymbol": "USDC", "lpFeePct": 1, "tvlUsd": 9000}

    def call(self, path, body=None, headers=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.srv.server_port}{path}", None if body is None else json.dumps(body).encode(), headers or {})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def test_offline_states_on_all_chains(self):
        for chain in CHAINS:
            web._POOL_CACHE[chain] = {"rows": [self.row]}
            code, d = self.call(f"/api/ta-range?chain={chain}&pool=0xp")
            self.assertEqual((code, d["ok"], d["status"]), (200, False, "offline"))
            code, d = self.call(f"/api/payoff?chain={chain}", {"pool": "0xp", "usd": 500, "slices": 3})
            self.assertEqual((code, d["status"]), (200, "offline"))
            self.assertEqual(self.call(f"/api/paper-arena/launch?chain={chain}", {"pool": "0xp", "usd": 500})[0], 400)
        code, d = self.call("/api/paper-arena")
        self.assertEqual((code, d["offline"], d["leaderboard"]["rows"]), (200, True, []))
        self.assertTrue(self.call("/api/paper-arena?sample=1")[1]["sample"])
        self.assertEqual(self.call("/api/edge-lab?source=real")[1]["verdict"], "NO DATA")
        self.assertEqual(self.call("/api/edge-lab?source=both")[0], 400)

    def test_requests_answer_at_once_while_the_candle_api_hangs(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        web.get_arena().feed = ta.CandleFeed(lambda *a: gate.wait(20) and [], spacing=0)
        web._POOL_CACHE["rh"] = {"rows": [self.row]}
        t = time.monotonic()
        self.assertEqual(self.call("/api/ta-range?chain=rh&pool=0xp")[1]["status"], "loading")
        self.assertEqual(self.call("/api/payoff?chain=rh", {"pool": "0xp"})[1]["status"], "loading")
        self.assertEqual(self.call("/api/paper-arena/launch?chain=rh", {"pool": "0xp", "usd": 500})[1]["status"], "pending")
        self.assertEqual(self.call("/api/paper-arena")[0], 200)
        self.assertLess(time.monotonic() - t, 3)

    def test_ta_and_payoff_and_a_full_race(self):
        now = time.time()
        hist = pa.sample_candles(bars=600, t_end=now)
        web.get_arena().feed = ta.CandleFeed(lambda c, p, t, tf: hist, spacing=0)
        for chain in CHAINS:
            web.get_arena().feed.fetch(chain, "0xp", "0xt", "15m")
            web._POOL_CACHE[chain] = {"rows": [self.row]}
            d = self.call(f"/api/ta-range?chain={chain}&pool=0xp&usd=800")[1]
            self.assertEqual([len(s["slices"]) for s in d["strategies"]], [1, 2, 3, 4, 5])
            self.assertEqual((d["apply"]["top"], d["apply"]["upsideDropped"]), (0, d["ta"]["topPct"] > 0))
            for shape in ("ta", "bid"):
                p = self.call(f"/api/payoff?chain={chain}", {"pool": "0xp", "usd": 800, "slices": 4, "hours": 12, "shape": shape, "widthPct": 20})[1]
                self.assertEqual(len(p["slices"]), 4)
                self.assertAlmostEqual(p["sim"]["capitalUsd"], 800)
                self.assertAlmostEqual(p["loPct"], -20, delta=0.8)
                self.assertEqual(p["apply"]["top"], 0)
            self.assertEqual(p["openable"], "ladder")
        rid = self.call("/api/paper-arena/launch?chain=rh", {"pool": "0xp", "usd": 500, "setup": {"slices": 3, "bottom": 25}})[1]["id"]
        web.get_arena().tick()
        self.assertEqual(len(self.call(f"/api/paper-arena/race?id={rid}")[1]["race"]["bands"]), 6)
        self.assertEqual(self.call("/api/paper-arena/close", {"id": rid})[1]["result"]["reason"], "manual")
        self.assertEqual(self.call("/api/edge-lab?source=paper&strategy=s2")[1]["base"]["n"], 1)
        self.assertEqual(journal.load(self.dir), [])

    def test_bad_input_and_foreign_origin(self):
        web._POOL_CACHE["rh"] = {"rows": [self.row]}
        self.assertEqual(self.call("/api/paper-arena/settings", {"stopLossPct": 500})[0], 400)
        self.assertEqual(self.call("/api/paper-arena/nope", {})[0], 400)
        self.assertEqual(self.call("/api/payoff?chain=rh", {"pool": "0xp", "slices": 9})[0], 400)
        self.assertEqual(self.call("/api/paper-arena/settings", {"autoShadow": False}, {"Origin": "http://evil.example"})[0], 403)
        self.assertTrue(web.get_arena().settings["autoShadow"])

    def test_review_does_not_ship_price_paths(self):
        journal.record(self.dir, {"ts": time.time(), "chain": "rh", "symbol": "A", "pnlPct": 1, "pnlUsd": 1, "pricePath": [[1, 1, 1]] * 240})
        d = self.call("/api/review?chain=rh")[1]
        self.assertEqual(d["n"], 1)
        self.assertNotIn("pricePath", d["recent"][0])


if __name__ == "__main__":
    unittest.main()

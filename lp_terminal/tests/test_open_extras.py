"""What the open form adds: rules picked for the new position, another wallet's range on paper, The Wire's mood."""
import json
import sqlite3
import time
import unittest
from unittest.mock import patch

from lp_terminal import web
from lp_terminal.core import lptape, paper_arena, wallet_copy, wire_signal
from lp_terminal.tests.test_arena_web import CHAINS, Base

ME, USDG, TOK = "0x" + "1" * 40, "0x5fc5360d0400a0fd4f2af552add042d716f1d168", "0x" + "2" * 40
POOL = "0x" + "a" * 64


class Rules(Base):
    def opened(self, chain, action="open", **params):
        return self.live(chain, action, {"ok": True, "hash": "0x1", "positions": ["7", "8"]}, id=None, usd=50, **params)

    def see(self, chain, gid="new", ids=("7", "8"), pool="0xp"):
        web._grant_rules(chain, "0xWallet", {"rows": [{"id": "old", "pool": pool, "positions": [{"tokenId": "1"}]},
                                                      {"id": gid, "pool": pool, "symbol": "ABC", "positions": [{"tokenId": i} for i in ids]}]})
        return web.STORES[chain].view()["rules"]

    def setUp(self):
        super().setUp()
        for chain in list(web.STORES):
            p = patch.dict(web.STORES, {chain: web.auto.Store(self.dir / chain)})
            p.start()
            self.addCleanup(p.stop)

    def test_the_preset_lands_on_the_new_position_only(self):
        for chain in [c for c in CHAINS if c not in ("rh", "solana")]:
            with self.subTest(chain=chain):
                self.assertTrue(self.opened(chain, autoPreset="scalp")["ruleArmed"])
                self.assertEqual(self.see(chain, "x", ("99",)), {})                    # not on chain yet
                rules = self.see(chain)
                self.assertEqual((list(rules), rules["new"]["tp"], rules["new"]["sl"], rules["new"]["status"]), (["new"], 5, -10, "armed"))
                web.STORES[chain].set_rule("new", {}, None, time.time())
                self.assertEqual(self.see(chain), {})                                  # given once

    def test_rules_of_the_tight_form(self):
        self.opened("elysium", "tight-open", widthPct=2, rule={"above": "hold", "below": "close", "sl": "8", "tp": ""})
        rule = self.see("elysium")["new"]
        self.assertEqual((rule["sl"], rule["below"]), (-8, "close"))

    def test_off_by_default_and_never_from_a_simulation(self):
        self.assertNotIn("ruleArmed", self.opened("elysium"))
        self.assertNotIn("ruleArmed", self.opened("elysium", "tight-open", rule={"above": "hold", "below": "hold"}))
        res = self.live("elysium", "open", {"ok": True, "dryRun": True}, id=None, usd=50, autoPreset="safe")
        self.assertNotIn("ruleArmed", res)
        self.assertEqual(self.see("elysium"), {})

    def test_a_pool_keyed_chain_drops_the_wish_of_a_closed_position(self):
        self.opened("rh", autoPreset="scalp")
        self.live("rh", "close", {"ok": True, "hash": "0x2"})
        self.opened("rh")
        self.assertEqual(self.see("rh", "rh-0xp", ()), {})


def evm_db(path, side=0):
    """One ladder of two bands under spot and one range around it. Token price 0.001 USDG, tokens 18 and 6 decimals."""
    import math
    q0 = side == 0
    tick = round(math.log((1 / 0.001 if q0 else 0.001) * 10 ** (12 if q0 else -12)) / math.log(1.0001))
    con = sqlite3.connect(path)
    con.executescript("""CREATE TABLE events (block INTEGER, log_index INTEGER, ts INTEGER, token_id INTEGER, pool TEXT, tl INTEGER, tu INTEGER, a0 REAL, a1 REAL, u0 REAL, u1 REAL, PRIMARY KEY (block, log_index));
        CREATE TABLE positions (token_id INTEGER, owner TEXT, launch INTEGER, dep_usd REAL, pnl_usd REAL);
        CREATE TABLE pools (id TEXT, c0 TEXT, c1 TEXT); CREATE TABLE tokens (addr TEXT, symbol TEXT, decimals INTEGER);""")
    con.execute("INSERT INTO pools VALUES (?,?,?)", (POOL, *((USDG, TOK) if q0 else (TOK, USDG))))
    con.executemany("INSERT INTO tokens VALUES (?,?,?)", [(USDG, "USDG", 6), (TOK, "KOIN", 18)])
    half, down = 6932, (lambda a, b: (tick + a, tick + b)) if q0 else (lambda a, b: (tick - b, tick - a))   # 6932 ticks: price halves
    legs = [(1, 100, *down(0, half)), (2, 100, *down(half, 2 * half)), (3, 90, tick - 953, tick + 953)]
    for i, (tid, block, tl, tu) in enumerate(legs):
        con.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?)", (block, i, 1000 + block, tid, POOL, tl, tu, 10, 0, 1.0 if q0 else 0.001, 0.001 if q0 else 1.0))
        con.execute("INSERT INTO positions VALUES (?,?,0,10,1)", (tid, ME))
    con.commit()
    con.close()


class Wallets(Base):
    def test_range_in_percent_whatever_side_the_quote_is_on(self):
        for side in (0, 1):
            db = self.dir / f"w{side}.db"
            evm_db(db, side)
            with patch.object(lptape, "discover_wallet_finder_db", return_value=db):
                ladder, around = wallet_copy.last_opens(self.dir, "rh", ME.upper().replace("0X", "0x"))
            self.assertEqual((ladder["symbol"], ladder["setup"]["slices"], around["setup"]["slices"]), ("KOIN", 2, 1))
            self.assertAlmostEqual(ladder["setup"]["lo"], -75, delta=.1)
            self.assertAlmostEqual(ladder["setup"]["hi"], 0, delta=.1)
            self.assertAlmostEqual(around["setup"]["lo"], -9.1, delta=.1)
            self.assertAlmostEqual(around["setup"]["hi"], 10, delta=.1)

    def test_solana_finder_board_and_range(self):
        db = self.dir / "sol.db"
        con = sqlite3.connect(db)
        con.executescript("""CREATE TABLE wallets (addr TEXT, venue TEXT, last_seen INTEGER, score REAL); CREATE TABLE labels (addr TEXT, label TEXT, starred INTEGER, ref TEXT);
            CREATE TABLE pools (id TEXT, name TEXT);
            CREATE TABLE positions (owner TEXT, pool TEXT, pmin REAL, pmax REAL, entry_px REAL, slices INTEGER, open_ts INTEGER, close_ts INTEGER, dep_usd REAL, fee_usd REAL, pnl_usd REAL);
            INSERT INTO wallets VALUES ('WaLLet','meteora',5,82.4),('WaLLet','other',6,40),('zero','meteora',5,NULL);
            INSERT INTO positions VALUES ('WaLLet','P1',0.4,1.0,1.0,3,50,60,100,9,5),('WaLLet','P1',0.9,1.2,1.0,1,70,NULL,40,1,NULL);""")
        con.commit()
        con.close()
        with patch.object(lptape, "discover_wallet_finder_db", return_value=db):
            board = lptape.get_smart_wallets(self.dir, "solana")
            opens = wallet_copy.last_opens(self.dir, "solana", "WaLLet")
        row = board["rows"][0]
        self.assertEqual((len(board["rows"]), row["grade"], row["nPos"], row["nOpen"], row["winRate"], row["pnlUsd"], row["feeUsd"]), (1, "S", 2, 1, 100.0, 5, 10))
        self.assertEqual([(o["setup"]["lo"], o["setup"]["hi"], o["setup"]["slices"]) for o in opens], [(-10, 20, 1), (-60, 0, 3)])

    def test_one_tap_starts_a_race_that_stays_out_of_your_record(self):
        db = self.dir / "w.db"
        evm_db(db)
        bars = paper_arena.sample_candles(bars=700, t_end=time.time(), sec=900)
        arena = web.get_arena()
        arena.feed = paper_arena.ta_range.CandleFeed(lambda c, p, t, tf: bars, spacing=0)
        web._POOL_CACHE["rh"] = {"rows": [{"pool": POOL, "token": TOK, "symbol": "KOIN", "quoteSymbol": "USDG", "priceUsd": .001, "lpFeePct": 1, "tvlUsd": 50000, "tickSpacing": 200}]}
        with patch.object(lptape, "discover_wallet_finder_db", return_value=db):
            got = web.arena_post("rh", "/api/paper-arena/wallet", {"wallet": ME})
        self.assertEqual((got["ok"], got["symbol"], got["slices"]), (True, "KOIN", 2))
        arena._activate(arena.pending[0])
        race = arena.races[0]
        own = race["strategies"][0]
        self.assertTrue(own["name"].startswith("Wallet 0x1111") and own["openable"] and abs(own["loPct"] + 75) < 3, own)
        self.assertEqual(arena.view()["liveBoard"]["races"], 0)
        with self.assertRaises(ValueError):
            web.arena_post("rh", "/api/paper-arena/wallet", {"wallet": "0xnobody"})


class Wire(unittest.TestCase):
    RAW = {"generated_at": 1000, "hub": {"stance": {"key": "defensive", "label": "Defensif", "headline": "x"}},
           "market": {"sectors": [{"name": n, "change_24h_pct": p} for n, p in (("AI", 4.21), ("L2", 2), ("RWA", 0), ("Meme", -6))]}}

    def test_only_a_few_fields_and_one_read_per_five_minutes(self):
        calls = []
        with patch.dict(wire_signal._kept, {"t": 0.0, "wait": 0, "data": None}):
            for t in (1240, 1300):
                got = wire_signal.read(t, lambda: calls.append(1) or self.RAW)["signal"]
            self.assertEqual((len(calls), got["label"], got["ageMin"], got["best"][0], [s["name"] for s in got["worst"]]), (1, "Defensif", 4, {"name": "AI", "pct": 4.2}, ["RWA", "Meme"]))

    def test_not_running_or_empty_is_no_signal(self):
        with patch.dict(wire_signal._kept, {"t": 0.0, "wait": 0, "data": None}):
            self.assertEqual(wire_signal.read(1000, lambda: 1 / 0), {"ok": True, "signal": None})
        for raw in ({}, {"hub": None, "market": {"sectors": None}}, json.loads('{"hub":{"stance":{"key":"unknown"}}}')):
            self.assertIsNone(wire_signal.trim(raw, 1))


if __name__ == "__main__":
    unittest.main()

"""DLMM Pro section: pool facts, own wallet slot, candles, paper twin, simulator isolation. No network."""
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from dlmm_pro import api, engine
from lp_terminal.core import paper_arena, ta_range

NOW = 1_800_000_000.0
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
COIN, COIN2 = "2s9ycNwMgVCB4SWtXmTu14w1ospd88MVYZdHLVEHLdVC", "7bRLMFnPFr6knHUbq9PhUMrXGtbf2nap97h1GUeQpump"
POOL, TWIN = "GfY2vXuSQ5FiGyvp7xHEDoGz4bbQmMVYsTyEM7f4YBXL", "EWhJZaM3t89x8d8wUJ5WrP1TMW8CBFJuySF837EBD5Wo"
WALLET, SOL_WALLET = "8dBk1zWoygLveuwG36jvdReVhXvNAbbPkyiiDfs7BuGc", "CuvN5ooqypvvMRaiNJnKVbxdfZ9aKvr9Fs99QPmrDWxd"


def api_pool(address=POOL, x=COIN, y=engine.SOL, **over):
    price = {engine.SOL: 60.0, USDC: 1.0}
    w = lambda d: {k: d * engine.HOURS[k] / 24 for k in engine.WINDOWS}  # noqa: E731
    p = {"address": address, "token_x": {"address": x, "symbol": "ABC", "price": price.get(x, 0.6), "market_cap": 1e6, "freeze_authority_disabled": True, "is_verified": True},
         "token_y": {"address": y, "symbol": "SOL", "price": price.get(y, 0.6), "market_cap": 1e6, "freeze_authority_disabled": True},
         "created_at": (NOW - 5 * 86400) * 1000, "tvl": 50_000.0, "current_price": 0.01, "dynamic_fee_pct": 0.5, "volume": w(100_000), "fees": w(2_500),
         "pool_config": {"tick_spacing": 256, "base_fee_pct": 1.5, "protocol_fee_pct": 10.0, "is_fee_scheduler_active": False}, "add_liquidity_enabled": True, "remove_liquidity_enabled": True}
    return {**p, **over}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        for p in (patch.dict(os.environ, {"LP_OFFLINE": "1", "SOLANA_WALLET": SOL_WALLET}), patch.object(api, "_SLOT", {}),
                  *(patch.object(engine, n, engine.Cache(60)) for n in ("POOLS", "PORTFOLIO", "TWINS", "HISTORY"))):
            p.start()
            self.addCleanup(p.stop)
        for k in ("DLMM_PRO_WALLET", "DLMM_PRO_RPC_URL"):
            os.environ.pop(k, None)

    def feed(self, answers):
        """Canned API answers by (venue, path). Unlisted paths fail loudly."""
        self.asked = []

        def fake(venue, path, **params):
            self.asked.append((venue, path, params))
            got = answers[(venue, path)]
            if isinstance(got, Exception):
                raise got
            return got(params) if callable(got) else got
        p = patch.object(engine, "fetch", fake)
        p.start()
        self.addCleanup(p.stop)

    def call(self, method, path, **args):
        return api.handle(method, "/api/pro/" + path, args, self.dir)[0]


class PoolFacts(Base):
    def test_fee_price_and_age(self):
        r = engine.normalize(api_pool(), NOW)
        self.assertEqual((r["lpFeePct"], r["protocolCut"], r["quoteSymbol"], r["inverted"]), (2.0, 0.1, "SOL", False))
        self.assertAlmostEqual(r["feePctDay"]["24h"], 5.0)
        self.assertAlmostEqual(r["feePctDay"]["4h"], 5.0)
        self.assertAlmostEqual(r["pace4h"], 1.0)
        self.assertAlmostEqual(r["ageHours"], 120)

    def test_a_quote_on_side_x_is_read_the_right_way_up(self):
        r = engine.normalize(api_pool(x=engine.SOL, y=COIN, current_price=200.0), NOW)
        self.assertTrue(r["inverted"])
        self.assertEqual((r["token"], r["price"]), (COIN, 1 / 200))

    def test_sol_usdc_is_priced_in_usdc(self):
        r = engine.normalize(api_pool(x=engine.SOL, y=USDC), NOW)
        self.assertEqual((r["token"], r["quoteSymbol"]), (engine.SOL, "USDC"))

    def test_a_pair_without_a_known_quote_is_left_out(self):
        self.assertIsNone(engine.normalize(api_pool(x=COIN, y=COIN2), NOW))

    def level(self, **over):
        r = engine.normalize(api_pool(**over), NOW)
        return engine.judge(r, engine.config(), NOW)

    def test_verdicts(self):
        self.assertEqual(self.level()["level"], "OPEN")
        self.assertEqual(self.level(add_liquidity_enabled=False)["level"], "SKIP")
        self.assertEqual(self.level(tvl=1000.0)["level"], "WAIT")
        fees = {**api_pool()["fees"], "4h": 10.0}
        faded = self.level(fees=fees)
        self.assertEqual(faded["level"], "CAREFUL")
        self.assertTrue(any("meredup" in f for f in faded["flags"]))

    def test_one_broken_pool_does_not_hide_the_rest_and_a_failed_refresh_keeps_old_rows(self):
        self.feed({("pro", "pools"): {"data": [{"address": "x"}, api_pool()]}, ("pro", "stats/protocol_metrics"): OSError("down")})
        self.assertEqual([r["pool"] for r in self.call("GET", "pools")["rows"]], [POOL])
        self.feed({("pro", "pools"): OSError("down")})
        engine.POOLS.data["all"]["t"] -= 100
        again = self.call("GET", "pools")
        self.assertTrue(again["ok"] and again["stale"])
        self.assertEqual(len(again["rows"]), 1)

    def test_a_changed_api_is_an_error_message_not_a_crash(self):
        self.feed({("pro", "pools"): {"renamed": []}})
        got = self.call("GET", "pools")
        self.assertFalse(got["ok"])
        self.assertIn("beta", got["error"])


class Wallet(Base):
    def test_never_falls_back_to_the_regular_solana_wallet(self):
        self.assertEqual(engine.wallet_from_env(), "")
        self.assertEqual(self.call("GET", "portfolio"), {"ok": True, "needsWallet": True})
        self.assertFalse(self.call("POST", "simulate", pool=POOL)["ok"])

    def test_a_pasted_key_is_refused_without_repeating_it(self):
        key = "5" * 88
        got = self.call("GET", "portfolio", wallet=key)
        self.assertFalse(got["ok"])
        self.assertNotIn(key, json.dumps(got))
        for bad in ("abc", "0" * 40, WALLET[:-6], None):
            with self.assertRaises(engine.ProError):
                engine.address(bad)
        self.assertEqual(engine.address(f" {WALLET} "), WALLET)

    def test_portfolio_totals_skip_unknown_values_and_say_so(self):
        usd = lambda v: {"total": {"usd": v}}  # noqa: E731
        group = {"pool_address": POOL, "token_x": COIN, "token_y": engine.SOL, "pool": {"pool_price": 1.0}}
        pos = {"position_address": TWIN, "current_ranges": [{"min_price": 0.5, "max_price": 1.1}], "out_of_range": False, "created_at": 5, "all_time_deposits": usd(100),
               "all_time_withdrawals": usd(0), "all_time_fees": usd(1), "pnl_usd": 7.0, "pnl_pct_change": 7.0, "unrealized_pnl": {"balances": 104.0, "unclaimed_fee_token_x": {"usd": 1.0}, "unclaimed_fee_token_y": {"usd": 1.0}}}
        done = {"positions_closed": 3, "pnl_usd": -4.0, "all_time_fees": usd(2), "all_time_deposits": usd(50)}
        base = f"wallets/{WALLET}/positions/pools"
        self.feed({("pro", "pools"): {"data": [api_pool()]}, ("pro", "stats/protocol_metrics"): {}, ("pro", f"{base}/{POOL}"): {"data": [pos, {**pos, "pnl_usd": None, "unrealized_pnl": None}]},
                   ("pro", base): lambda q: {"total": 1, "data": [group if q["status"] == "open" else done]}})
        with patch.dict(os.environ, {"DLMM_PRO_WALLET": WALLET}):
            got = self.call("GET", "portfolio")
        self.assertEqual((got["wallet"], got["rows"][0]["symbol"], got["rows"][0]["loPct"], got["rows"][0]["hiPct"]), (WALLET, "ABC/SOL", -50.0, 10.0))
        self.assertEqual((got["total"]["pnlUsd"], got["total"]["unclaimedUsd"], got["closed"]["pnlUsd"], got["closed"]["positions"]), (7.0, 2.0, -4.0, 3))
        self.assertTrue(any("1 posisi" in n for n in got["notes"]))


def candle(t, o=1.0, h=2.0, l=0.5, c=1.0, v=60.0):  # noqa: E741
    return {"timestamp": t, "open": o, "high": h, "low": l, "close": c, "volume": v}


class CandleReads(Base):
    def make(self, inverted=False):
        self.now, self.pages = NOW + 100, []

        def read(venue, path, **q):
            self.pages.append((q["start_time"], q["end_time"]))
            return {"data": [candle(t) for t in range((q["start_time"] + 299) // 300 * 300, q["end_time"] + 1, 300)]}
        c = engine.Candles(read, lambda: self.now)
        c.learn({"venue": "pro", "pool": POOL, "inverted": inverted, "quoteUsd": 60.0, "createdAt": None})
        return c

    def test_pages_fit_the_api_limit_without_holes_then_only_the_new_part_is_read(self):
        c = self.make()
        rows = c("solana", POOL, COIN, "5m")
        self.assertTrue(all((b - a) / 300 < 100 for a, b in self.pages))
        self.assertEqual({b["t"] - a["t"] for a, b in zip(rows, rows[1:])}, {300})
        self.assertGreaterEqual(len(rows), 72 * 12 - 1)
        self.assertEqual(rows[-1]["v"], 1.0)                              # USD volume in quote units
        self.assertLessEqual(rows[-1]["t"] + 300, self.now)               # never a half-finished candle
        self.pages.clear()
        self.now += 600
        again = c("solana", POOL, COIN, "5m")
        self.assertEqual((len(self.pages), len(again)), (1, len(rows) + 2))
        self.assertEqual({b["t"] - a["t"] for a, b in zip(again, again[1:])}, {300})

    def test_inverted_pool_flips_high_and_low(self):
        r = self.make(True)("solana", POOL, COIN, "15m")[5]
        self.assertEqual((r["h"], r["l"]), (2.0, 0.5))
        self.assertEqual(r["v"], 3.0)

    def test_unknown_pool_is_refused(self):
        with self.assertRaises(ValueError):
            self.make()("solana", TWIN, COIN, "5m")


class Race(Base):
    def setUp(self):
        super().setUp()
        self.feed({("pro", "pools"): {"data": [api_pool()]}, ("pro", "stats/protocol_metrics"): {},
                   ("dlmm", "pools"): {"data": [api_pool(TWIN, pool_config={"bin_step": 100, "base_fee_pct": 2.0, "protocol_fee_pct": 10.0}, tvl=100_000.0),
                                                 api_pool(WALLET, y=USDC, tvl=900_000.0)]}})
        self.now = time.time()
        hist = [{**c, "c": c["c"]} for c in paper_arena.sample_candles(bars=600, t_end=self.now)]
        later = paper_arena.sample_candles(seed=9, bars=24, t_end=self.now + 7500, sec=300, start=hist[-1]["c"])
        feed = ta_range.CandleFeed(lambda ch, p, t, tf: hist if tf == "15m" else later, clock=lambda: self.now, spacing=0)
        self.arena = paper_arena.Arena(self.dir / "dlmm_pro", feed, clock=lambda: self.now)
        api._SLOT.update(dir=self.dir / "dlmm_pro", arena=self.arena, candles=engine.Candles())

    def test_twin_same_money_same_range_and_closed_together(self):
        got = self.call("POST", "race", pool=POOL, usd=500, top=0, bottom=60, slices=5)
        self.assertTrue(got["ok"], got)
        self.arena.tick()
        pro, dlmm = self.arena.races
        self.assertEqual((pro["facts"]["pool"], dlmm["facts"]["pool"], dlmm["source"]), (POOL, TWIN, "dlmm:" + got["id"]))
        self.assertEqual((pro["setup"], pro["capitalUsd"]), (dlmm["setup"], dlmm["capitalUsd"]))
        self.now += 7800
        self.arena.tick()
        row = self.call("GET", "arena")["rows"][0]
        self.assertAlmostEqual(row["diffUsd"], row["pro"]["netUsd"] - row["dlmm"]["netUsd"])
        self.assertGreater(row["pro"]["feesUsd"], 0)
        self.call("POST", "race/close", id=got["id"])
        self.assertEqual(self.arena.races, [])
        v = self.call("GET", "arena")
        self.assertEqual((v["finished"], v["coins"], len(v["rows"])), (1, 1, 1))
        self.assertIn("Belum bisa dijawab", v["headline"])

    def test_hold_limit_and_stop_loss_belong_to_one_race(self):
        self.call("POST", "race", pool=POOL, usd=200, top=0, bottom=45, slices=5, holdMinutes=60, stopLossPct=10)
        self.call("POST", "race", pool=POOL, usd=200, top=0, bottom=60, slices=5)
        self.arena.tick()
        self.assertEqual([(r["maxHoldHours"], r["stopLossPct"]) for r in self.arena.races], [(1.0, 10.0)] * 2 + [(168.0, None)] * 2)
        self.now += 7800
        self.arena.tick()
        self.assertEqual([r["maxHoldHours"] for r in self.arena.races], [168.0] * 2)      # the short pair closed itself
        done = next(r for r in self.call("GET", "arena")["rows"] if not r["live"])
        self.assertEqual((done["hours"] <= 1.1, done["pro"]["exit"], done["diffUsd"] is not None), (True, "max-hold", True))
        for bad in ({"holdMinutes": 5}, {"holdMinutes": 99999}, {"stopLossPct": 99}, {"stopLossPct": "x"}):
            self.assertFalse(self.call("POST", "race", pool=POOL, usd=200, top=0, bottom=45, slices=5, **bad)["ok"], bad)

    def test_shipped_presets_are_valid(self):
        for p in engine.config()["presets"]:
            engine.ladder(p), engine.race_rules(p)

    def test_races_live_in_their_own_folder(self):
        self.call("POST", "race", pool=POOL, usd=500, top=0, bottom=60, slices=5)
        self.assertEqual([p.name for p in self.dir.iterdir()], ["dlmm_pro"])

    def test_bad_input_starts_nothing(self):
        for body in ({"usd": 0}, {"usd": "x"}, {"usd": 100, "bottom": 99}, {"usd": 100, "bottom": 10, "top": 20}, {"usd": 100, "bottom": 60, "slices": 2.5}, {"usd": 100, "bottom": 60, "slices": 99}):
            self.assertFalse(self.call("POST", "race", pool=POOL, **body)["ok"], body)
        self.assertEqual(self.arena.pending, [])


class Simulator(Base):
    def test_no_private_key_reaches_node_and_nothing_is_signed(self):
        self.feed({("pro", "pools"): {"data": [api_pool()]}, ("pro", "stats/protocol_metrics"): {}})
        done = subprocess.CompletedProcess([], 0, json.dumps({"ok": True, "dryRun": True, "open": {"ok": True}, "deposit": {"ok": True}, "plan": []}), "")
        secrets = {"SOLANA_PRIVATE_KEY": "secret-a", "DLMM_PRO_PRIVATE_KEY": "secret-b", "INK_PRIVATE_KEY": "secret-c", "DLMM_PRO_WALLET": WALLET}
        with patch.dict(os.environ, secrets), patch.object(ta_range, "offline", return_value=False), patch.object(Path, "is_dir", return_value=True), \
                patch.object(engine.subprocess, "run", return_value=done) as run:
            got = self.call("POST", "simulate", pool=POOL, usd=300, top=0, bottom=60, slices=5)
        self.assertTrue(got["ok"], got)
        self.assertNotIn("secret-", json.dumps([run.call_args.kwargs["env"], run.call_args.kwargs["input"]]))
        job = json.loads(run.call_args.kwargs["input"])
        self.assertEqual((job["wallet"], len(job["ranges"]), job["ranges"][0]["quote"]), (WALLET, 5, "1.000000"))
        code = (engine.EXECUTOR / "simulate.mjs").read_text()
        for forbidden in ("sendTransaction", "sendRawTransaction", ".sign(", "fromSecretKey", "PRIVATE_KEY"):
            self.assertNotIn(forbidden, code)


class Web(Base):
    def test_unknown_path_and_crash_stay_inside_the_section(self):
        self.assertEqual(api.handle("GET", "/api/pro/nope", {}, self.dir)[1], 404)
        with patch.object(api, "view", side_effect=RuntimeError("boom")):
            self.assertFalse(self.call("GET", "arena")["ok"])


if __name__ == "__main__":
    unittest.main()

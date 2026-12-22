"""Paper Arena: same entry for all, no look-ahead, atomic state, once-only closes, honest ranking."""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from lp_terminal.core import paper_arena as pa, ta_range as ta

CHAINS = ("elysium", "rh", "solana", "bnb")
T0 = 1_760_000_000 // 900 * 900
SETUP = {"kind": "ladder", "top": 0, "bottom": 30, "slices": 5}


def facts(chain="rh", pool="0xpool", **kw):
    return pa.pool_facts(chain, {"pool": pool, "token": "0xtok" + pool, "symbol": "ABC", "quoteSymbol": "USDC", "lpFeePct": 1, "tvlUsd": 50_000,
                                 "tickSpacing": 60, "binStep": 80 if chain == "solana" else None, **kw})


HIST = pa.sample_candles(bars=600, t_end=T0)
PATH5 = pa.sample_candles(seed=99, bars=400, t_end=T0 + 401 * 300, sec=300, start=HIST[-1]["c"])


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir, self.now = Path(tmp.name), T0 + 5
        self.calls, self.down = [], False

    def fetch(self, chain, pool, token, tf):
        self.calls.append((pool, tf))
        if self.down:
            raise ta.RateLimited()
        return HIST if tf == "15m" else [c for c in PATH5 if c["t"] <= self.now]

    def clock(self):
        return self.now

    def arena(self):
        return pa.Arena(self.dir, ta.CandleFeed(self.fetch, self.clock, lambda s: None, spacing=0), self.clock)

    def later(self, arena, sec):
        self.now += sec
        arena.tick()


class Race(Base):
    def test_all_six_share_entry_time_pool_and_capital_on_every_chain(self):
        for chain in CHAINS:
            a = pa.start_race(facts(chain), HIST, 1000, T0 + 5, setup=SETUP)
            self.assertEqual([s["id"] for s in a["strategies"]], list(pa.ORDER))
            for s in a["strategies"]:
                self.assertAlmostEqual(sum(x["usd"] for x in s["slices"]), 1000)
            self.assertEqual(a["entry"], HIST[-1]["c"])
            self.assertEqual([s["openable"] for s in a["strategies"]][0], "ladder")
            self.assertLess(max(s["mark"]["netUsd"] for s in a["strategies"]), 0)       # costs count from second one

    def test_no_look_ahead(self):
        future = [{**c, "h": c["h"] * 9, "c": c["c"] * 9} for c in pa.sample_candles(seed=5, bars=50, t_end=T0 + 50 * 900 + 900)]
        a, b = (pa.start_race(facts(), h, 500, T0 + 5) for h in (HIST, HIST + [c for c in future if c["t"] > T0 + 5]))
        self.assertEqual((a["entry"], a["ta"]), (b["entry"], b["ta"]))
        r = pa.start_race(facts(), HIST, 500, T0 + 5)
        pa.advance(r, PATH5, T0 + 700)
        self.assertEqual(r["lastT"], T0 + 300)                    # only closed candles after the entry bucket

    def test_replay_is_idempotent_and_split_playback_equals_one_go(self):
        a, b = (pa.start_race(facts(), HIST, 500, T0 + 5, setup=SETUP) for _ in range(2))
        end = T0 + 200 * 300
        pa.advance(a, PATH5, end)
        self.assertEqual(pa.advance(a, PATH5, end), 0)
        for t in range(T0, end + 1, 1500):
            pa.advance(b, PATH5, t)
        for x, y in zip(a["strategies"], b["strategies"]):
            self.assertAlmostEqual(x["mark"]["netUsd"], y["mark"]["netUsd"])
            self.assertAlmostEqual(x["inSec"], y["inSec"])

    def test_fees_use_quote_price_and_unknown_inputs_earn_nothing(self):
        def fees(**kw):
            r = pa.start_race(facts(**kw), HIST, 500, T0 + 5)
            pa.advance(r, PATH5, T0 + 9000)
            return r["strategies"][-1]["feesUsd"], r["warnings"]
        usd, _ = fees()
        sol, _ = fees(quoteSymbol="SOL", quoteUsd=150)
        self.assertAlmostEqual(sol / usd, 150)
        derived, _ = fees(quoteSymbol="SOL", priceUsd=HIST[-1]["c"] * 150)
        self.assertAlmostEqual(derived, sol)
        for kw in ({"tvlUsd": None}, {"quoteSymbol": "SOL"}):
            got, warn = fees(**kw)
            self.assertEqual(got, 0)
            self.assertTrue(warn)

    def test_quiet_gap_counts_time_but_not_fees(self):
        r = pa.start_race(facts(), HIST, 500, T0 + 5)
        flat = {"t": T0 + 3600, **{k: r["entry"] for k in "ohlc"}, "v": 0}
        pa.advance(r, [flat], T0 + 9000)
        s1 = r["strategies"][0]
        self.assertGreater(s1["inSec"], 3000)
        self.assertEqual(s1["feesUsd"], 0)

    def test_curve_is_bounded(self):
        r = pa.start_race(facts(), HIST, 500, T0 + 5, settings={"maxHoldHours": None})
        long = [{"t": T0 + i * 300, "o": 1, "h": 1.01, "l": 0.99, "c": r["entry"], "v": 1} for i in range(1, 3000)]
        pa.advance(r, long, T0 + 10 ** 7)
        self.assertLessEqual(len(r["curve"]), pa.MAX_CURVE)
        self.assertEqual(r["curve"][-1][0], T0 + 3000 * 300)
        self.assertLessEqual(len(pa.result_of(r, "x", 0)["curve"]), 120)

    def test_capital_is_validated(self):
        for bad in (0, -5, "x", float("nan"), float("inf"), 1e9):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.arena().launch(facts(), bad)


class Lifecycle(Base):
    def test_launch_tick_close_and_restart(self):
        a = self.arena()
        rid = a.launch(facts(), 500, setup=SETUP)["id"]
        a.tick()
        self.later(a, 3600)
        self.assertEqual(len(a.view()["open"][0]["strategies"]), 6)
        b = self.arena()                                           # a restart continues where it stopped
        self.later(b, 3600)
        self.assertAlmostEqual(b.view()["open"][0]["hours"], 2, delta=0.1)
        res = b.close(rid)["result"]
        self.assertEqual({s["exit"] for s in res["strategies"]}, {"manual"})
        self.assertTrue(b.close(rid)["already"])
        self.assertEqual(len(pa.load_history(self.dir)), 1)
        self.assertEqual(self.arena().view()["open"], [])

    def test_crash_between_result_and_state_does_not_count_twice(self):
        a = self.arena()
        rid = a.launch(facts(), 500)["id"]
        a.tick()
        before = (self.dir / "paper_arena.json").read_text()
        a.close(rid)
        (self.dir / "paper_arena.json").write_text(before)
        b = self.arena()
        self.assertEqual(b.races, [])
        self.assertEqual(b.view()["leaderboard"]["races"], 1)

    def test_torn_history_line_and_corrupt_state(self):
        a = self.arena()
        ids = [a.launch(facts(pool=f"0x{i}"), 500)["id"] for i in range(2)]
        a.tick()
        a.close(ids[0])
        with a.hist.open("a") as f:
            f.write('{"id": "torn')
        a.close(ids[1])
        self.assertEqual([r["id"] for r in pa.load_history(self.dir)], ids)
        a.file.write_text("{broken")
        self.assertEqual(self.arena().races, [])
        self.assertEqual(len(list(self.dir.glob("*.corrupt"))), 1)            # kept, not overwritten

    def test_atomic_write_failure_keeps_the_old_file(self):
        p = self.dir / "x.json"
        pa.atomic_write(p, {"a": 1})
        with patch.object(pa.os, "replace", side_effect=OSError), self.assertRaises(OSError):
            pa.atomic_write(p, {"a": 2})
        self.assertEqual(json.loads(p.read_text()), {"a": 1})
        self.assertEqual(list(self.dir.glob("*.tmp")), [])

    def test_rate_limit_delays_start_but_not_the_entry(self):
        a = self.arena()
        self.down = True
        a.launch(facts(), 500)
        a.tick()
        self.assertIn("membatasi", a.view()["pending"][0]["note"])
        n = len(self.calls)
        a.tick()
        self.assertEqual(len(self.calls), n)
        self.down = False
        self.later(a, 1200)
        self.assertEqual(a.races[0]["t0"], T0 + 5)
        self.assertEqual(a.races[0]["entry"], HIST[-1]["c"])

    def test_stop_loss_freezes_one_strategy_and_max_hold_locks_all(self):
        a = self.arena()
        a.set_settings({"stopLossPct": 1.0, "maxHoldHours": 10})
        a.launch(facts(), 500, setup=SETUP)
        a.tick()
        self.later(a, 6 * 3600)
        r = a.races[0]
        stopped = [s for s in r["strategies"] if s["exit"]]
        self.assertTrue(stopped and len(stopped) < 6)
        frozen = dict(stopped[0]["mark"])
        self.later(a, 3600)
        self.assertEqual(stopped[0]["mark"], frozen)
        self.later(a, 4 * 3600)
        done = pa.load_history(self.dir)[0]
        self.assertEqual(done["reason"], "max-hold")
        self.assertLessEqual(done["hours"], 10.1)
        self.assertEqual({s["exit"] for s in done["strategies"]}, {"max-hold", "stop-loss"})

    def test_one_broken_race_does_not_stop_the_others(self):
        a = self.arena()
        for i in range(2):
            a.launch(facts(pool=f"0x{i}"), 500)
        a.tick()
        a.races[0]["entry"] = 0
        self.later(a, 1200)
        self.assertIn("error", a.races[0])
        self.assertGreater(a.races[1]["elapsedSec"], 0)

    def test_settings_validation(self):
        a = self.arena()
        for bad in ({"autoShadow": "yes"}, {"stopLossPct": 200}, {"maxHoldHours": -0.1}, {"maxHoldHours": "abc"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                a.set_settings(bad)
        s = a.set_settings({"stopLossPct": "", "gas": {"rh": {"openSlice": 2, "evil": 1, "swap": -4}, "nope": {}}})
        self.assertIsNone(s["stopLossPct"])
        self.assertEqual(s["gas"], {"rh": {"openSlice": 2.0}})
        self.assertEqual(self.arena().settings, s)

    def test_offline_launch_is_refused(self):
        with patch.dict("os.environ", {"LP_OFFLINE": "1"}), self.assertRaises(ValueError):
            pa.Arena(self.dir).launch(facts(), 500)


class Shadow(Base):
    def go(self, a, action, result, ids=(), pool="0xpool", chain="rh", usd=400):
        return a.on_trade(chain, action, {"pool": pool}, result, facts(chain, pool), SETUP, usd, list(ids))

    def test_only_confirmed_opens_start_a_race(self):
        a = self.arena()
        for res in ({"ok": False}, {"ok": True, "noop": True}, {"ok": True, "requiresAttention": True}, {"ok": True, "status": "partial"},
                    {"ok": True, "status": "confirmation_unknown"}):
            self.assertEqual(self.go(a, "open", res), "ignored")
        self.assertEqual(self.go(a, "claim", {"ok": True}), "ignored")
        self.assertEqual(a.pending, [])
        self.assertEqual(self.go(a, "open", {"ok": True, "positions": [7]}), "launched")
        a.tick()
        self.assertEqual((a.races[0]["source"], a.races[0]["capitalUsd"]), ("real", 400))
        a.set_settings({"autoShadow": False})
        self.assertEqual(self.go(a, "open", {"ok": True, "positions": [8]}), "skipped")

    def test_close_matches_ids_source_and_never_guesses(self):
        a = self.arena()
        self.go(a, "open", {"ok": True, "positions": [1, 2]})
        self.go(a, "open", {"ok": True, "positions": [3]})
        self.go(a, "open", {"ok": True, "dryRun": True})
        a.tick()
        self.assertEqual(self.go(a, "close", {"ok": True}, ids=["99"]), "no-match")
        self.assertEqual(self.go(a, "close", {"ok": True}), "no-match")
        self.assertEqual(self.go(a, "closeswap", {"ok": True}, ids=["2"]), "closed")
        self.assertEqual({tuple(r["link"]["ids"]) for r in a.races}, {("3",), ()})
        self.assertEqual(self.go(a, "close", {"ok": True, "dryRun": True}, ids=["3"]), "closed")      # practice closes practice
        self.assertEqual([r["source"] for r in a.races], ["real"])

    def test_reenter_locks_and_restarts_flip_only_locks(self):
        a = self.arena()
        self.go(a, "open", {"ok": True, "positions": [1]}, usd=777)
        a.tick()
        self.go(a, "reenter", {"ok": True, "positions": [2]}, ids=["1"])
        a.tick()
        self.assertEqual((a.races[0]["link"]["ids"], a.races[0]["capitalUsd"]), (["2"], 777))
        self.go(a, "flip", {"ok": True, "positions": [3]}, ids=["2"])
        self.assertEqual((a.races, a.pending), ([], []))
        self.assertEqual(len(pa.load_history(self.dir)), 2)


def result(token, you, **others):
    row = lambda i, n: {"id": i, "netUsd": n, "feesUsd": 5, "ilUsd": -2, "gasUsd": 1, "swapUsd": 1, "tirPct": 50, "maxDdPct": 3, "openable": "ladder"}  # noqa: E731
    return {"id": f"{token}-{you}-{others}", "chain": "rh", "token": token, "symbol": token, "capitalUsd": 100,
            "strategies": [row("you", you), *[row(k, v) for k, v in others.items()]]}


class Ranking(unittest.TestCase):
    def by(self, rows):
        b = pa.leaderboard(rows)
        return b, {r["id"]: r for r in b["rows"]}

    def test_thin_data_never_declares_a_winner(self):
        b, r = self.by([result(f"t{i}", 0, s1=50) for i in range(7)])
        self.assertEqual((b["state"], r["s1"]["verdict"]), ("thin", "DATA KURANG"))
        b, _ = self.by([result("same", 0, s1=50)] * 30)               # many races on one coin is still one coin
        self.assertEqual(b["state"], "thin")

    def test_one_lucky_coin_is_not_an_edge(self):
        rows = [result(f"t{i}", 1, s1=0, s2=2) for i in range(8)] + [result("moon", 0, s1=500, s2=1)]
        b, r = self.by(rows)
        self.assertEqual((r["s1"]["verdict"], r["s2"]["verdict"], b["state"]), ("SATU KOIN", "UNGGUL", "yes"))
        self.assertEqual(r["s1"]["deltaUsd"], 492)
        self.assertEqual(r["s1"]["deltaWithoutBestUsd"], -8)
        self.assertAlmostEqual(r["s1"]["winPct"], 100 / 9)
        self.assertAlmostEqual(r["s2"]["feeIl"], 2.5)

    def test_races_without_your_setup_stay_out_of_the_comparison(self):
        solo = result("x", 0, s1=999)
        solo["strategies"] = solo["strategies"][1:]
        _, r = self.by([solo, result("y", 10, s1=5)])
        self.assertEqual(r["s1"]["deltaUsd"], -5)
        self.assertEqual(self.by([])[0]["rows"], [])


class Paths(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir, self.now = Path(tmp.name), 1e6
        self.rec = pa.PathRecorder(self.dir, lambda: self.now)

    def see(self, pnl=1.0, held=0.1, rid="g1", rec=None):
        return (rec or self.rec).observe("rh", "0xW", {"t": self.now, "rows": [{"id": rid, "price": 2.0, "pnlPct": pnl, "heldHours": held}]})

    def test_interval_cap_and_extremes_over_a_long_hold(self):
        for i in range(30 * 24 * 60):                                     # 30 days, one look per minute
            self.see(pnl=-42.0 if i == 20_000 else 33.0 if i == 900 else 1.0, held=i / 60 + 0.01) if i % 5 == 0 else None
            self.now += 60
        pts = self.rec.path("rh", "0xw", "g1")
        self.assertLessEqual(len(pts), 240)
        self.assertGreater(len(pts), 60)
        self.assertTrue(all(b[0] - a[0] >= 5 for a, b in zip(pts, pts[1:])))
        self.assertLess((self.dir / "position_paths.json").stat().st_size, 12_000)

    def test_minimum_interval(self):
        self.assertEqual(self.see(), 1)
        self.now += 299
        self.assertEqual(self.see(), 0)
        self.now += 1
        self.assertEqual(self.see(), 1)

    def test_only_new_positions_and_survives_restart(self):
        self.see(held=30, rid="old")
        self.assertIsNone(self.rec.path("rh", "0xw", "old"))
        self.see(held=None, rid="late")                                   # unknown age, but it appeared after the baseline
        self.assertTrue(self.rec.path("rh", "0xw", "late"))
        again = pa.PathRecorder(self.dir, lambda: self.now)
        self.assertTrue(again.path("rh", "0xw", "late"))
        fresh = pa.PathRecorder(self.dir / "b", lambda: self.now)
        self.see(held=None, rid="x", rec=fresh)                           # first look ever: age unknown, so not new
        self.assertIsNone(fresh.path("rh", "0xw", "x"))

    def test_extremes_survive_thinning(self):
        rows = [[i, 1, 0.0] for i in range(241)]
        rows[77][2], rows[130][2] = -50.0, 60.0
        got = pa.thin(rows, 120, {77, 130})
        self.assertLessEqual(len(got), 120)
        self.assertTrue({0, 77, 130, 240} <= {r[0] for r in got})


class Sample(unittest.TestCase):
    def test_sample_is_labelled_and_never_written(self):
        with tempfile.TemporaryDirectory() as d, patch.object(pa, "atomic_write", side_effect=AssertionError):
            v = pa.sample_view()
            self.assertTrue(v["sample"] and all(r["sample"] for r in v["closed"]))
            self.assertIn("SAMPLE", v["leaderboard"]["headline"])
            self.assertEqual(list(Path(d).iterdir()), [])


class Threads(Base):
    def test_views_stay_quick_while_a_candle_read_hangs(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        a = pa.Arena(self.dir, ta.CandleFeed(lambda *x: gate.wait(10) and HIST, spacing=0), self.clock)
        a.launch(facts(), 500)
        t = threading.Thread(target=a.tick, daemon=True)
        t.start()
        done = threading.Event()
        threading.Thread(target=lambda: (a.view(), a.set_settings({"autoShadow": True}), done.set()), daemon=True).start()
        self.assertTrue(done.wait(2))
        gate.set()
        t.join(5)


if __name__ == "__main__":
    unittest.main()

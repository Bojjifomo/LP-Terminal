"""Measured ladder bottoms: arithmetic, honesty on thin data, and a route that never waits."""
import math
import random
import unittest
from unittest.mock import patch

from lp_terminal import web
from lp_terminal.core import range_bench as rb, ta_range as ta
from lp_terminal.tests.test_arena_web import Base

NOW = 1_800_000_000


def candles(hours=900, vol=0.01, seed=3, last_vol=None):
    rnd, p, out = random.Random(seed), 1.0, []
    for i in range(hours):
        v = last_vol if last_vol and i >= hours - 24 else vol
        c = p * math.exp(rnd.gauss(0, v))
        out.append({"t": NOW - (hours - i) * 3600, "o": p, "h": max(p, c) * (1 + v / 4), "l": min(p, c) * (1 - v / 4), "c": c, "v": 1.0})
        p = c
    return out


class Measure(unittest.TestCase):
    def test_bottoms_widen_with_target_and_with_volatility(self):
        calm, wild = rb.measure(candles(), NOW), rb.measure(candles(last_vol=0.04), NOW)
        b = [r["bottom"] for r in calm["ranges"]]
        self.assertEqual([r["stay"] for r in calm["ranges"]], [50, 80, 95])
        self.assertTrue(b[0] < b[1] < b[2])
        self.assertEqual(wild["state"], "LIAR")
        self.assertGreater(wild["volRatio"], 2)
        self.assertGreater(wild["ranges"][1]["bottom"], b[1])

    def test_stay_agrees_with_offered_ranges(self):
        for target in (50, 80, 95):
            bottom = next(r["bottom"] for r in rb.measure(candles(), NOW)["ranges"] if r["stay"] == target)
            self.assertAlmostEqual(rb.measure(candles(), NOW, bottom)["yours"]["stay"], target, delta=2)
        self.assertEqual(rb.measure(candles(), NOW, 90)["yours"]["stay"], 99)     # never a promise
        self.assertLess(rb.measure(candles(), NOW, 0.1)["yours"]["stay"], 15)

    def test_no_future_no_open_bar_and_quiet_hours_are_flat(self):
        rows = candles(100)
        bars = rb.hourly(rows + [{**rows[-1], "t": NOW, "l": 0.0001}], NOW)
        self.assertEqual(len(bars), 100)
        gap = rb.hourly(rows[:50] + rows[60:], NOW)
        self.assertEqual(len(gap), 100)
        self.assertEqual(gap[55], (rows[49]["c"],) * 3)

    def test_short_history_gives_no_number(self):
        r = rb.measure(candles(60), NOW)
        self.assertFalse(r["ok"])
        self.assertIn("60 jam", r["error"])
        self.assertTrue(rb.measure(candles(100), NOW)["thin"])
        self.assertFalse(rb.measure([], NOW)["ok"])

    def test_dead_flat_pool(self):
        flat = [{"t": NOW - (200 - i) * 3600, "o": 1, "h": 1, "l": 1, "c": 1, "v": 0} for i in range(200)]
        r = rb.measure(flat, NOW, 5)
        self.assertEqual([x["bottom"] for x in r["ranges"]], [1.0, 1.0, 1.0])

    def test_peers_need_a_real_sample(self):
        self.assertNotIn("peers", rb.measure(candles(), NOW, None, [1, -2], 3))
        self.assertEqual(rb.measure(candles(), NOW, None, [-4.0] * 12, -9.0)["peers"], {"n": 12, "median": 4.0, "mine": 9.0})

    def test_ladder_loss(self):
        self.assertAlmostEqual(rb.ladder_loss(0, 50, 1), (1 - 0.5 / math.sqrt(0.5)) * 100, places=1)
        self.assertLess(rb.ladder_loss(0, 50, 5), rb.ladder_loss(0, 50, 1))       # more money sits lower
        self.assertEqual(rb.ladder_loss(-10, 50, 5), rb.ladder_loss(10, 50, 5))   # BNB signs its top
        for bad in ((50, 50, 5), (0, 100, 5), (0, 50, 0)):
            self.assertIsNone(rb.ladder_loss(*bad))


class Route(Base):
    ROW = {"pool": "0xp", "token": "0xt", "symbol": "ABC", "quoteSymbol": "USDC", "lpFeePct": 1, "tvlUsd": 5e4, "tickSpacing": 60, "priceUsd": 1.0, "chg": {"24h": -4}}

    def test_states(self):
        self.assertIn("cache", web.range_view("rh", {"bottom": "60"})["error"])
        web._POOL_CACHE["rh"] = {"rows": [self.ROW]}
        off = web.range_view("rh", {"pool": "0xp", "top": "0", "bottom": "60", "slices": "5"})
        self.assertEqual((off["ok"], off["status"]), (False, "offline"))
        self.assertGreater(off["lossPct"], 0)
        feed = ta.CandleFeed(lambda *a: candles(), spacing=0)
        feed.fetch("rh", "0xp", "0xt", "1h")
        with patch.object(web.get_arena(), "feed", feed), patch.object(web.time, "time", return_value=NOW):
            r = web.range_view("rh", {"pool": "0xp", "bottom": "30"})
        self.assertTrue(r["ok"])
        self.assertEqual(r["yours"]["bottom"], 30)


if __name__ == "__main__":
    unittest.main()

"""TA formulas, candle cache behaviour, and the TA -> live ladder translation on all four chains."""
import json
import math
import re
import shutil
import subprocess
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from lp_terminal.core import paper_arena, ta_range as ta

ROOT = Path(__file__).resolve().parents[2]
CHAINS = ("elysium", "rh", "solana", "bnb")


def bar(t, o, h, l, c, v=1.0):
    return {"t": t, "o": o, "h": h, "l": l, "c": c, "v": v}


class Indicators(unittest.TestCase):
    def test_atr_wilder_by_hand(self):
        rows = [bar(0, 10, 10, 10, 10), bar(1, 10, 12, 9, 11), bar(2, 11, 13, 11, 12), bar(3, 12, 12, 6, 7)]
        # TR = 3, 2, max(6, |12-12|, |6-12|) = 6; seed (3+2)/2 = 2.5; then (2.5 + 6) / 2
        self.assertAlmostEqual(ta.atr(rows, 2), 4.25)
        self.assertIsNone(ta.atr(rows, 14))

    def test_vwap_and_ema_by_hand(self):
        self.assertAlmostEqual(ta.vwap([bar(0, 1, 3, 1, 2, 1), bar(1, 1, 6, 3, 3, 3)]), (2 + 12) / 4)
        self.assertIsNone(ta.vwap([bar(0, 1, 1, 1, 1, 0)]))
        self.assertAlmostEqual(ta.ema([1, 2, 3, 6], 3), 2 + (6 - 2) * 0.5)

    def test_pivots_need_two_closed_bars_so_they_never_repaint(self):
        lows = [5, 4, 3, 4, 5, 2]
        rows = [bar(i, x + 1, x + 2, x, x + 1) for i, x in enumerate(lows)]
        self.assertEqual(ta.pivots(rows)["lows"], [3])          # the 2 at the end is not confirmed
        for n in range(5, len(rows) + 1):
            self.assertEqual(ta.pivots(rows[:n])["lows"], [3])

    def test_regimes(self):
        self.assertEqual(ta.regime_of(1.5, 0.7, 0), "CALM")
        self.assertEqual(ta.regime_of(3.0, 1.0, 0), "NORMAL")
        self.assertEqual(ta.regime_of(3.0, 1.6, 0), "VOLATILE")
        self.assertEqual(ta.regime_of(7.0, None, None), "VOLATILE")
        self.assertEqual(ta.regime_of(9.0, 3.0, 4.0), "BLOWOFF")

    def test_bounds_match_the_approved_example_and_blowoff_has_no_upside(self):
        lo, hi = ta.bounds(3.8, 11.4, 20.0, "NORMAL")
        self.assertAlmostEqual(lo, -11.97)
        self.assertAlmostEqual(hi, 6.08)
        self.assertEqual(ta.bounds(3.8, 11.4, 20.0, "BLOWOFF")[1], 0)

    def test_analysis_ignores_the_unit_and_direction_is_the_token_price(self):
        c = paper_arena.sample_candles(bars=900)
        a = ta.analyze(c)
        b = ta.analyze([{**x, **{k: x[k] * 1e-7 for k in "ohlc"}} for x in c])
        self.assertTrue(a["ok"])
        self.assertAlmostEqual(a["bottomPct"], b["bottomPct"])
        self.assertLess(a["bottomPct"], 0)
        self.assertGreaterEqual(a["topPct"], 0)
        self.assertIn("ATR(14)", a["rationale"])

    def test_open_candle_does_not_move_the_indicators(self):
        c = paper_arena.sample_candles(bars=900)
        now = c[-1]["t"] + 60
        wild = [*c[:-1], {**c[-1], "h": c[-1]["h"] * 3}]
        self.assertEqual(ta.analyze(c, now)["atrPct"], ta.analyze(wild, now)["atrPct"])

    def test_short_or_broken_history(self):
        self.assertFalse(ta.analyze([])["ok"])
        self.assertFalse(ta.analyze(paper_arena.sample_candles(bars=10))["ok"])
        self.assertEqual(ta.analyze(paper_arena.sample_candles(bars=40))["confidence"], "low")
        dirty = [[1, 1, 1, 1, "x", 1], [2, 1, float("nan"), 1, 1, 1], None, [3, 1, 0.5, 2, 1, 1], [3, 1, 2, 1, 1, 1]]
        self.assertEqual(ta.clean_candles(dirty), [bar(3, 1, 2, 1, 1, 1)])


class Ladders(unittest.TestCase):
    TA = {"atrPct": 3.8, "bottomPct": -11.97, "topPct": 6.08, "regime": "NORMAL"}

    def test_five_challengers_same_capital_contiguous_and_on_grid(self):
        for grid, step in ((1.0001 ** 60, None), (1.008, 80), (1.0001 ** 200, None)):
            for t in (self.TA, {**self.TA, "atrPct": 0.3, "bottomPct": -0.5, "topPct": 0.1}, {**self.TA, "bottomPct": -90, "atrPct": 60},
                      {**self.TA, "topPct": 0.0, "regime": "BLOWOFF"}):
                out = ta.build_ladders(t, 500, grid=grid, bin_step=step)
                self.assertEqual([len(s["slices"]) for s in out], [1, 2, 3, 4, 5])
                for s in out:
                    self.assertAlmostEqual(sum(x["usd"] for x in s["slices"]), 500)
                    for x in s["slices"]:
                        self.assertGreater(x["hi"], x["lo"])
                        k = math.log(x["lo"]) / math.log(grid)
                        self.assertAlmostEqual(k, round(k), places=6)
                    for a, b in zip(s["slices"], s["slices"][1:]):
                        self.assertAlmostEqual(a["lo"], b["hi"])

    def test_paper_only_badge(self):
        two_sided = ta.build_ladders(self.TA, 500, grid=1.006)
        self.assertTrue(all(ta.openable(s["slices"]) == "paper-only" for s in two_sided))
        blow = ta.build_ladders({**self.TA, "topPct": 0.0, "regime": "BLOWOFF"}, 500, grid=1.006)
        self.assertTrue(all(ta.openable(s["slices"]) == "ladder" for s in blow))


@unittest.skipUnless(shutil.which("node"), "node is needed to run the shipped planners")
class SignConvention(unittest.TestCase):
    """The translated numbers are fed to the planner code each chain really runs."""

    @classmethod
    def setUpClass(cls):
        def cut(path, start, end):
            src = (ROOT / path).read_text()
            i = src.index(start)
            return src[i:src.index(end, i)].replace("export ", "")
        LIBS = {"elysium": "lp_terminal/executors/evm/lib.mjs", "rh": "lp_terminal/executors/evm/rh/lib.mjs"}
        evm = {c: cut(LIBS[c], "export function planLadder(", "\n}\n") + "\n}" for c in ("elysium", "rh")}
        bnb_file = "lp_terminal/executors/evm/bnb_v3.mjs"
        bnb = cut(bnb_file, "function alignDown", "async function fetchBnbUsd")
        cls.js = f"""
import {{ planLadder as solPlan }} from {json.dumps((ROOT / 'lp_terminal/executors/solana/ladder.mjs').as_uri())};
const sqrtAt = t => Math.pow(1.0001, t / 2), ticksBelow = p => Math.log(1 / (1 - p / 100)) / Math.log(1.0001);
const evm = {{ elysium: (() => {{ {evm['elysium']}; return planLadder; }})(), rh: (() => {{ {evm['rh']}; return planLadder; }})() }};
const STABLES = new Set(["usdt"]);
const ladderUnits = (u, n) => Array.from({{ length: n }}, (_, i) => u * BigInt(i + 1) / BigInt(n * (n + 1) / 2));
{bnb}
const cases = JSON.parse(process.argv[2]), out = [];
for (const c of cases) {{
  const a = {{ slices: c.slices, top: c.top, bottom: c.bottom }}; let s;
  // [near, far] as signed percent of the TOKEN price from spot, read back from the ticks or bins
  if (c.chain === "solana") {{
    s = solPlan({{ activeId: 0, binStep: 20, solIsX: c.flip, lamports: 10n ** 9n, slices: a.slices, top: a.top, range: a.bottom }}).slices
      .map(x => c.flip ? [-x.lo, -x.hi] : [x.hi, x.lo]).map(r => r.map(b => (Math.pow(1.002, b) - 1) * 100));
  }} else {{
    const tick = 1003, meta = {{ tickSpacing: 10, quote: "usdt", quoteDec: 18, quoteSymbol: "USDT", tick, quoteIs0: c.flip }};
    const plan = c.chain === "bnb" ? buildLadderSlices(meta, 500, a.slices, a.top, a.bottom, 600)
      : evm[c.chain]({{ tickSpacing: 10 }}, tick, 10n ** 9n, c.flip, a);
    s = plan.slices.map(x => c.flip ? [tick - x.tickLower, tick - x.tickUpper] : [x.tickUpper - tick, x.tickLower - tick])
      .map(r => r.map(t => (Math.pow(1.0001, t) - 1) * 100));
  }}
  out.push(s);
}}
console.log(JSON.stringify(out));
"""

    def plan(self, cases):
        r = subprocess.run(["node", "--input-type=module", "-", json.dumps(cases)], input=self.js, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        return json.loads(r.stdout)

    def test_literal_parameters_per_chain(self):
        for chain in CHAINS:
            with self.subTest(chain=chain):
                up = ta.ladder_params(chain, -12, 6, 3)
                self.assertEqual((up["top"], up["bottom"], up["slices"], up["upsideDropped"]), (0.0, 12.0, 3, True))
                self.assertEqual(math.copysign(1, up["top"]), 1)            # never "-0"
        # a range fully below spot is where the chains disagree
        for chain, top in (("elysium", 2.0), ("rh", 2.0), ("solana", 2.0), ("bnb", -2.0)):
            with self.subTest(chain=chain):
                self.assertEqual(ta.ladder_params(chain, -12, -2, 2)["top"], top)

    def test_shipped_planners_place_the_range_where_ta_said(self):
        cases, want = [], []
        for chain in CHAINS:
            for flip in (False, True):
                for bottom, top in ((-12, 6), (-12, 0), (-12, 40), (-30, -4)):
                    p = ta.ladder_params(chain, bottom, top, 3)
                    cases.append({"chain": chain, "flip": flip, **{k: p[k] for k in ("top", "bottom", "slices")}})
                    want.append((bottom, min(0, top)))
        for case, (bottom, near), got in zip(cases, want, self.plan(cases)):
            with self.subTest(case=case):
                self.assertEqual(len(got), 3)
                self.assertTrue(all(a <= 1e-9 and b < 0 for a, b in got), got)     # nothing above spot
                self.assertAlmostEqual(got[0][0], near, delta=0.45)                 # starts where it should
                self.assertAlmostEqual(got[-1][1], bottom, delta=0.8)
                self.assertTrue(all(a > b for a, b in got))

    def test_the_trap_is_real(self):
        """Why the translation exists: the raw +6 moves an EVM or Solana ladder 6% DOWN."""
        got = self.plan([{"chain": c, "flip": False, "top": 6, "bottom": 12, "slices": 2} for c in ("elysium", "rh", "solana")])
        for g in got:
            self.assertLess(g[0][0], -5)

    def test_refuses_what_it_cannot_place(self):
        for chain in CHAINS:
            for lo, hi in ((0, 6), (2, 6), (-5, -5), (-5, -9), (float("nan"), 1), (-0.5, -5)):
                with self.subTest(chain=chain, lo=lo, hi=hi), self.assertRaises(ValueError):
                    ta.ladder_params(chain, lo, hi)
        with self.assertRaises(ValueError):
            ta.ladder_params("base", -12, 0)
        self.assertEqual(ta.ladder_params("rh", -99.9, 0)["bottom"], 98.0)
        self.assertGreater(ta.ladder_params("rh", -0.4, 0)["bottom"], 0)           # 0 would mean "use the default -60%"


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


CANDLE = [[300, 1, 1, 1, 1, 1]]


class Feed(unittest.TestCase):
    def feed(self, fn):
        clock = Clock()
        return ta.CandleFeed(fn, clock, clock.sleep, spacing=6), clock

    def test_ttl(self):
        calls = []
        feed, clock = self.feed(lambda *a: calls.append(a) or CANDLE)
        for tf, ttl in (("5m", 300), ("15m", 900), ("1h", 900)):
            calls.clear()
            feed.fetch("rh", "0xA", "0xT", tf)
            clock.t += ttl - 1
            feed.fetch("rh", "0xa", "0xt", tf)                 # same pool in another case
            self.assertEqual(len(calls), 1, tf)
            clock.t += 2
            feed.fetch("rh", "0xa", "0xt", tf)
            self.assertEqual(len(calls), 2, tf)
        self.assertGreaterEqual(ta.TTL["5m"], 300)
        self.assertGreaterEqual(ta.TTL["1h"], 900)

    def test_get_never_waits_and_reads_are_single_flight(self):
        gate, calls = threading.Event(), []

        def slow(*a):
            calls.append(a)
            gate.wait(5)
            return CANDLE
        feed = ta.CandleFeed(slow, spacing=0)
        t = time.monotonic()
        views = [feed.get("bnb", "0xp", "0xt", "5m") for _ in range(50)]
        self.assertLess(time.monotonic() - t, 1)
        self.assertEqual({v["status"] for v in views}, {"loading"})
        waiters = [threading.Thread(target=feed.fetch, args=("bnb", "0xp", "0xt", "5m")) for _ in range(5)]
        [w.start() for w in waiters]
        gate.set()
        [w.join(5) for w in waiters]
        self.assertEqual(len(calls), 1)
        self.assertEqual(feed.get("bnb", "0xp", "0xt", "5m")["status"], "ok")

    def test_429_pauses_every_pool_doubles_and_keeps_old_data(self):
        calls, limited = [], [False]

        def fn(*a):
            calls.append(a)
            if limited[0]:
                raise ta.RateLimited()
            return CANDLE
        feed, clock = self.feed(fn)
        feed.fetch("rh", "0xa", "", "5m")
        limited[0] = True
        clock.t += 400
        got = feed.fetch("rh", "0xa", "", "5m")
        self.assertEqual((got["status"], got["stale"], len(got["candles"])), ("ok", True, 1))
        n = len(calls)
        for _ in range(100):
            self.assertEqual(feed.fetch("rh", "0xb", "", "5m")["status"], "rate_limited")
        self.assertEqual(len(calls), n)                          # no retry loop while paused
        waits = []
        for _ in range(7):
            waits.append(feed._pause_until - clock.t)
            clock.t = feed._pause_until + 1
            feed.fetch("rh", "0xb", "", "5m")
        self.assertEqual([round(w) for w in waits], [60, 120, 240, 480, 960, 1800, 1800])
        limited[0] = False
        clock.t = feed._pause_until + 1
        self.assertEqual(feed.fetch("rh", "0xb", "", "5m")["status"], "ok")
        self.assertEqual(feed._strikes, 0)

    def test_retry_after_is_honoured_and_other_errors_back_off_per_pool(self):
        def limited(*a):
            raise ta.RateLimited(500)
        feed, clock = self.feed(limited)
        feed.fetch("rh", "0xa", "", "5m")
        self.assertEqual(round(feed._pause_until - clock.t), 500)
        calls = []

        def broken(chain, pool, *a):
            calls.append(pool)
            if pool == "0xbad":
                raise OSError("boom")
            return CANDLE
        feed, clock = self.feed(broken)
        for _ in range(20):
            self.assertEqual(feed.fetch("rh", "0xbad", "", "5m")["status"], "error")
        self.assertEqual(calls, ["0xbad"])
        self.assertEqual(feed.fetch("rh", "0xgood", "", "5m")["status"], "ok")

    def test_requests_are_spaced(self):
        at = []
        feed, clock = self.feed(lambda *a: at.append(clock.t) or CANDLE)
        for i in range(4):
            feed.fetch("rh", f"0x{i}", "", "5m")
        self.assertTrue(all(b - a >= 6 for a, b in zip(at, at[1:])))

    def test_http_429_is_recognised_and_token_side_is_requested(self):
        err = urllib.error.HTTPError("u", 429, "x", {"Retry-After": "90"}, None)
        with patch("lp_terminal.adapters.base.http_json", side_effect=err), self.assertRaises(ta.RateLimited) as c:
            ta.fetch_gecko("rh", "0xp", "0xt", "5m")
        self.assertEqual(c.exception.retry_after, 90)
        reply = {"data": {"attributes": {"ohlcv_list": [[600, 1, 2, 1, 2, 5], [300, 1, 1, 1, 1, 3]]}}}
        with patch("lp_terminal.adapters.base.http_json", return_value=reply) as g:
            rows = ta.fetch_gecko("bnb", "0xp", "0xt", "15m")
        self.assertEqual([r["t"] for r in rows], [300, 600])
        self.assertTrue(re.search(r"networks/bsc/pools/0xp/ohlcv/minute\?aggregate=15&.*currency=token&token=0xt", g.call_args[0][0]))
        err.close()

    def test_offline_never_reads(self):
        with patch.dict("os.environ", {"LP_OFFLINE": "1"}), patch.object(ta, "fetch_gecko", side_effect=AssertionError):
            feed = ta.CandleFeed()
            for c in CHAINS:
                self.assertEqual(feed.get(c, "p", "t", "15m")["status"], "offline")
                self.assertEqual(feed.fetch(c, "p", "t", "15m")["status"], "offline")


if __name__ == "__main__":
    unittest.main()

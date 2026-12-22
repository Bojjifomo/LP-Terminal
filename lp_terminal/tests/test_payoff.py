"""Concentrated-liquidity accounting: identities that must hold whatever the numbers are."""
import math
import unittest

from lp_terminal.core import payoff as pf

GAS = pf.gas_table("bnb", 600)
V3 = [{"lo": 0.88, "hi": 1.06, "usd": 500.0}]
PRICES = (0.3, 0.8, 0.88, 0.95, 1.0, 1.03, 1.06, 1.5)


class Value(unittest.TestCase):
    def test_v3_against_closed_form(self):
        s = {"lo": 0.81, "hi": 1.21, "usd": 100.0}          # square roots 0.9 and 1.1
        L = 100 / ((1 - 0.9) + (1 - 1 / 1.1))
        self.assertAlmostEqual(pf.value([s], 1.0), 100)
        self.assertAlmostEqual(pf.value([s], 2.0), L * 0.2)                       # all quote
        self.assertAlmostEqual(pf.value([s], 0.5), L * (1 / 0.9 - 1 / 1.1) * 0.5)  # all token
        self.assertAlmostEqual(pf.value([s], 0.9025), L * ((0.95 - 0.9) + 0.9025 * (1 / 0.95 - 1 / 1.1)))

    def test_dlmm_against_bin_by_bin_sum(self):
        step, n = 1.01, 20
        for a, b in ((-20, 0), (-10, 10), (0, 20), (3, 23)):
            s = {"lo": step ** a, "hi": step ** b, "usd": 200.0, "binStep": 100}
            each = 200 / n
            for p in (0.7, 0.93, 1.0, 1.057, 1.4):
                want = 0.0
                for k in range(a, b):
                    pk = step ** k
                    q = each if k < 0 else each * pk            # quote the bin holds once price is above it
                    want += q if p >= pk * (1 - 1e-9) else q / pk * p
                self.assertAlmostEqual(pf.value([s], p), want, places=6, msg=(a, b, p))

    def test_il_is_never_positive_and_zero_at_entry(self):
        for s in (V3, [{**V3[0], "binStep": 50}], [{"lo": 0.7, "hi": 1.0, "usd": 9}]):
            self.assertAlmostEqual(pf.value(s, 1.0), pf.hodl(s, 1.0))
            for p in PRICES:
                self.assertLessEqual(pf.value(s, p), pf.hodl(s, p) + 1e-6)

    def test_equal_liquidity_split_is_the_same_position_before_gas(self):
        L = pf.liquidity(V3[0])
        edges = [0.88, 0.91, 0.96, 1.01, 1.06]
        split = []
        for a, b in zip(edges, edges[1:]):
            one = {"lo": a, "hi": b, "usd": 1.0}
            split.append({**one, "usd": L / pf.liquidity(one)})
        self.assertAlmostEqual(sum(s["usd"] for s in split), 500)
        for p in PRICES:
            self.assertAlmostEqual(pf.value(split, p), pf.value(V3, p))
        kw = dict(fee_pct=1, protocol_cut=0.1, pool_liq=5e4, tvl_usd=1e9)
        one, many = (pf.fee_income(x, 0.9, 1.05, 1000, **kw) for x in (V3, split))
        self.assertAlmostEqual(one, many)
        a = pf.mark(V3, 0.95, 0, pf.entry_costs(V3, fee_pct=1, tvl_usd=1e5, gas=GAS), fee_pct=1, tvl_usd=1e5, gas=GAS)
        b = pf.mark(split, 0.95, 0, pf.entry_costs(split, fee_pct=1, tvl_usd=1e5, gas=GAS), fee_pct=1, tvl_usd=1e5, gas=GAS)
        self.assertAlmostEqual(a["netUsd"] - b["netUsd"], 3 * (GAS["openSlice"] + GAS["closeSlice"]))


class CostsAndFees(unittest.TestCase):
    KW = dict(fee_pct=1.0, protocol_cut=0.1, pool_liq=1e5, tvl_usd=20_000)

    def test_net_identity(self):
        for p in PRICES:
            e = pf.entry_costs(V3, fee_pct=1, tvl_usd=20_000, gas=GAS)
            m = pf.mark(V3, p, 7.5, e, fee_pct=1, tvl_usd=20_000, gas=GAS)
            self.assertAlmostEqual(m["netUsd"], (m["hodlUsd"] - 500) + m["ilUsd"] + 7.5 - m["gasUsd"] - m["swapUsd"])

    def test_every_slice_costs_more_gas_on_every_chain(self):
        for chain in ("elysium", "rh", "solana", "bnb"):
            g = pf.gas_table(chain)
            self.assertEqual(g["source"], "assumed")
            costs = [pf.open_gas(n, g, False) + pf.close_gas(n, g, False) for n in range(1, 6)]
            self.assertTrue(all(b > a for a, b in zip(costs, costs[1:])), chain)
        self.assertEqual(pf.gas_table("bnb", 600, {"openSlice": 9})["openSlice"], 9)
        self.assertEqual(pf.gas_table("bnb", 600, {"openSlice": float("nan")})["source"], "assumed")

    def test_two_sided_entry_pays_a_swap_and_bid_only_does_not(self):
        e = pf.entry_costs(V3, fee_pct=1, tvl_usd=20_000, gas=GAS)
        tok = pf.token_usd(V3, 1.0)
        self.assertGreater(tok, 50)
        self.assertGreaterEqual(e["swapInUsd"], tok * (1 + pf.MIN_IMPACT_PCT) / 100 - 1e-9)
        bid = pf.entry_costs([{"lo": 0.88, "hi": 1.0, "usd": 500}], fee_pct=1, tvl_usd=20_000, gas=GAS)
        self.assertEqual(bid["swapInUsd"], 0)

    def test_no_fees_out_of_range_or_with_unknown_liquidity(self):
        self.assertEqual(pf.fee_income(V3, 0.5, 0.8, 1e6, **self.KW), 0)
        self.assertEqual(pf.fee_income(V3, 1.06, 1.2, 1e6, **self.KW), 0)
        self.assertEqual(pf.fee_income(V3, 0.9, 1.0, 1e6, **{**self.KW, "pool_liq": None}), 0)
        self.assertEqual(pf.fee_income(V3, 0.9, 1.0, 1e6, **{**self.KW, "tvl_usd": None}), 0)

    def test_share_never_beats_plain_tvl_share(self):
        hair = {"lo": 0.999, "hi": 1.001, "usd": 500.0}
        got = pf.fee_income([hair], 1.0, 1.0, 10_000, **{**self.KW, "pool_liq": 1e-6})
        self.assertAlmostEqual(got, 10_000 * 0.01 * 0.9 * 500 / 20_500 * pf.FEE_HAIRCUT)

    def test_wider_range_earns_less_per_volume_in_range(self):
        core = {"lo": 0.95, "hi": 1.03, "usd": 1}
        kw = {**self.KW, "pool_liq": pf.pool_density(20_000, core)}
        w = [pf.fee_income([{"lo": 1 - x, "hi": 1 + x, "usd": 500}], 0.99, 1.01, 1e4, **kw) for x in (0.05, 0.12, 0.3, 0.6)]
        self.assertTrue(all(b < a for a, b in zip(w, w[1:])), w)

    def test_onchain_liquidity_can_only_lower_the_share(self):
        core = {"lo": 0.95, "hi": 1.03, "usd": 1}
        base = pf.pool_density(20_000, core)
        self.assertEqual(pf.pool_density(20_000, core, base / 10), base)
        self.assertEqual(pf.pool_density(20_000, core, base * 10), base * 10)
        self.assertIsNone(pf.pool_density(None, core))


class Simulator(unittest.TestCase):
    def sim(self, slices=V3, **kw):
        return pf.simulate(slices, **{**dict(hours=24, vol_usd_hour=2000, sigma_hour=0.012, fee_pct=1, protocol_cut=0.1, tvl_usd=20_000,
                                             pool_liq=1e5, gas=GAS, stop_loss_pct=10), **kw})

    def test_breakevens_and_stop_sit_on_the_curve(self):
        s = self.sim(vol_usd_hour=3000)
        self.assertTrue(s["breakevens"])
        self.assertIsNotNone(s["stopPct"])
        pts = s["curve"]
        for x, level in [(b, 0) for b in s["breakevens"]] + [(s["stopPct"], -50)]:
            i = next(i for i, p in enumerate(pts) if p["pct"] >= x)
            self.assertLessEqual((pts[i - 1]["netUsd"] - level) * (pts[i]["netUsd"] - level), 1e-6)

    def test_no_volume_has_negative_ev_and_everything_is_finite(self):
        for sl in (V3, [{**V3[0], "binStep": 80}], [{"lo": 0.4, "hi": 1.0, "usd": 500}]):
            s = self.sim(sl, vol_usd_hour=0)
            self.assertLess(s["evUsd"], 0)
            self.assertTrue(all(math.isfinite(v) for p in s["curve"] for v in p.values()))

    def test_longer_hold_earns_more_fees_but_less_than_linearly(self):
        a, b = (self.sim(hours=h, pool_liq=1e6)["scenarios"]["base"] for h in (6, 96))
        self.assertGreater(b["feesUsd"], a["feesUsd"])
        self.assertLess(b["feesUsd"], a["feesUsd"] * 16)

    def test_smart_ranges_only_grade_s_and_a_adds(self):
        row = lambda **k: {"kind": "add", "wallet": "w", "loPct": -5, "hiPct": 2, "smart": {"score": 82, "grade": "S"}, **k}
        out = pf.smart_ranges({"rows": [row(), row(kind="remove"), row(smart={"score": 55}), row(smart=None), row(full=True)]})
        self.assertEqual(len(out["rows"]), 1)
        sol = pf.smart_ranges({"rows": [row(loPct=None, hiPct=None)]})
        self.assertEqual((sol["rows"], sol["gradedAdds"]), ([], 1))
        self.assertIn("nggak tersedia", sol["note"])


if __name__ == "__main__":
    unittest.main()

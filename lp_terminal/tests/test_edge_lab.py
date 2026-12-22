"""Edge Lab: LOTO, held-out exit rules, and a hard wall between real and paper trades."""
import json
import tempfile
import unittest
from pathlib import Path

from lp_terminal.core import edge_lab as lab, journal, paper_arena as pa


def trade(token, pct, path=()):
    return {"token": token, "symbol": token, "pct": pct, "usd": pct, "hours": 1, "path": list(path)}


def run(trades):
    return lab.analyse({"source": "real", "trades": trades, "missingPnl": 0})


class Loto(unittest.TestCase):
    def test_one_coin_edge_is_exposed(self):
        out = run([trade(f"t{i}", -1) for i in range(20)] + [trade("moon", 200)])
        self.assertGreater(out["base"]["expPct"], 0)
        self.assertEqual(out["worstWithoutPct"], -1)
        self.assertEqual(out["loto"][0]["token"], "moon")
        self.assertEqual(out["verdict"], "TERGANTUNG SATU KOIN")
        self.assertEqual(run([trade(f"t{i % 9}", 2) for i in range(27)])["verdict"], "EDGE BERTAHAN")
        self.assertEqual(run([trade(f"t{i % 9}", -2) for i in range(27)])["verdict"], "EKSPEKTASI NEGATIF")

    def test_thin_and_empty(self):
        self.assertEqual(run([])["verdict"], "NO DATA")
        self.assertEqual(run([trade("a", 50)] * 40)["verdict"], "DATA KURANG")


class Replay(unittest.TestCase):
    def test_gap_through_the_stop_costs_the_gap(self):
        t = trade("a", 5, [(0, 0), (1, -3), (2, -27), (3, 5)])
        self.assertEqual(lab.replay(t, 10, None), -27)
        self.assertEqual(lab.replay(t, None, 1), -3)
        self.assertEqual(lab.replay(t, 30, 99), 5)

    def test_rule_is_picked_without_the_token_it_is_scored_on(self):
        # On every coin but X a 5% stop helps. On X it hurts, and X must be scored WITH that stop.
        crash = [trade(f"t{i}", -40, [(0, 0), (1, -6), (2, -40)]) for i in range(5)]
        x = trade("X", 30, [(0, 0), (1, -6), (2, 30)])
        held = run(crash + [x])["replay"]["heldOut"]
        self.assertEqual(held["topRule"]["stop"], 5.0)
        self.assertAlmostEqual(held["expPct"], -6)
        self.assertAlmostEqual(held["baselinePct"], (-200 + 30) / 6)
        self.assertFalse(held["enough"])

    def test_no_path_no_replay(self):
        out = run([trade("a", 1), trade("b", 2)])
        self.assertEqual((out["withPath"], out["replay"]["grid"], out["replay"]["heldOut"]), (0, [], None))


class Wall(unittest.TestCase):
    def test_sources_never_mix(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            journal.record(d, {"chain": "rh", "symbol": "REAL", "pnlUsd": 11, "pnlPct": 1.0, "pricePath": [[5, 1.0, 0.5], [10, 1.0, 1.0]]})
            journal.record(d, {"chain": "rh", "symbol": "OLD", "pnlUsd": None, "pnlPct": None})
            paper, _ = pa.sample_results(2)
            (d / "paper_arena_history.jsonl").write_text("\n".join(json.dumps(r) for r in paper) + "\n")
            real, fake = lab.view(d, "real"), lab.view(d, "paper", "s3")
            self.assertEqual((real["base"]["n"], real["missingPnl"], real["withPath"]), (1, 1, 1))
            self.assertEqual({r["symbol"] for r in real["loto"]}, {"REAL"})
            self.assertEqual((fake["base"]["n"], fake["withPath"]), (2, 2))
            self.assertTrue(all(r["symbol"].startswith("SAMPLE") for r in fake["loto"]))
            for bad in (("all", "you"), ("paper", "s9")):
                with self.assertRaises(ValueError):
                    lab.view(d, *bad)
            self.assertEqual(journal.review(journal.load(d))["n"], 1)      # paper never reaches Review
        self.assertTrue(lab.sample_view("real")["sample"])


if __name__ == "__main__":
    unittest.main()

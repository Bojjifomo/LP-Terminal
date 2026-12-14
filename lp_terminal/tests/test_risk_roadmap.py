"""Unit & endpoint tests for lp_terminal.core.risk_roadmap and journal/web integrations."""
from __future__ import annotations

import json
import os
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

os.environ.setdefault("LP_OFFLINE", "1")
os.environ.setdefault("LP_PRACTICE_MODE", "true")


class TestRiskRoadmap(unittest.TestCase):
    def test_recovery_math(self):
        from lp_terminal.core.risk_roadmap import recovery_math
        self.assertEqual(recovery_math(-20), 25.0)
        self.assertEqual(recovery_math(-50), 100.0)
        self.assertEqual(recovery_math(-90), 900.0)
        self.assertEqual(recovery_math(0), 0.0)

    def test_suggest_range_width_regimes(self):
        from lp_terminal.core.risk_roadmap import suggest_range_width

        calm = suggest_range_width(3.0, regime="calm")
        self.assertEqual(calm["recommendedHalfWidthPct"], {"min": 4.5, "max": 9.0})
        self.assertTrue(calm["tightBinsAllowed"])

        calm_high_atr = suggest_range_width(5.0, regime="calm")
        self.assertFalse(calm_high_atr["tightBinsAllowed"])

        normal = suggest_range_width(4.0, regime="normal")
        self.assertEqual(normal["recommendedHalfWidthPct"], {"min": 7.5, "max": 15.0})
        self.assertFalse(normal["tightBinsAllowed"])

        high_vol = suggest_range_width(5.0, regime="high_vol")
        self.assertEqual(high_vol["recommendedHalfWidthPct"], {"min": 12.0, "max": 24.0})

        stress = suggest_range_width(4.0, regime="bond_stress")
        self.assertEqual(stress["recommendedHalfWidthPct"], {"min": 10.5, "max": 21.0})
        self.assertFalse(stress["tightBinsAllowed"])

    def test_size_position_with_stop(self):
        from lp_terminal.core.risk_roadmap import size_position_with_stop

        # Constrained by stop-loss risk budget: (10000 * 1.5%) / 20% = $750 (< $1500 sleeve cap)
        s1 = size_position_with_stop(10000, 20.0, max_risk_pct=1.5, max_sleeve_pct=15.0)
        self.assertEqual(s1["recommendedPositionUsd"], 750.0)
        self.assertEqual(s1["positionSleevePct"], 7.5)
        self.assertEqual(s1["maxLossUsd"], 150.0)
        self.assertEqual(s1["stopRecoveryGainPct"], 25.0)

        # Constrained by max_sleeve_pct cap: (10000 * 1.5%) / 5% = $3000 -> capped at $1500
        s2 = size_position_with_stop(10000, 5.0, max_risk_pct=1.5, max_sleeve_pct=15.0)
        self.assertEqual(s2["recommendedPositionUsd"], 1500.0)
        self.assertEqual(s2["positionSleevePct"], 15.0)
        self.assertEqual(s2["maxLossUsd"], 75.0)

    def test_journal_expectancy_and_csv_columns(self):
        from lp_terminal.core import journal
        rows = [
            {"ts": 1000, "chain": "solana", "symbol": "PUNCH", "pnlUsd": 20.0, "pnlPct": 2.0, "counterThesis": "vol could dry up", "volTriageNote": "normal"},
            {"ts": 1001, "chain": "solana", "symbol": "WIF", "pnlUsd": 25.0, "pnlPct": 2.5},
            {"ts": 1002, "chain": "elysium", "symbol": "HYPE", "pnlUsd": 15.0, "pnlPct": 1.5},
            {"ts": 1003, "chain": "rh", "symbol": "MRV", "pnlUsd": 20.0, "pnlPct": 2.0},
            {"ts": 1004, "chain": "solana", "symbol": "RUG", "pnlUsd": -200.0, "pnlPct": -20.0},
        ]
        rev = journal.review(rows)
        exp = rev["expectancy"]
        self.assertEqual(exp["winRatePct"], 80.0)
        self.assertTrue(exp["investorATrap"])
        self.assertEqual(exp["worstLossPct"], -20.0)
        self.assertEqual(exp["recoveryNeededPct"], 25.0)
        self.assertLess(exp["expectancyUsd"], 0.0)

        csv_text = journal.to_csv(rows)
        header = csv_text.splitlines()[0]
        self.assertIn("counterThesis", header)
        self.assertIn("volTriageNote", header)
        self.assertIn("vol could dry up", csv_text)

    def test_validate_pretrade_checklist(self):
        from lp_terminal.core.risk_roadmap import validate_pretrade_checklist

        small = validate_pretrade_checklist(500.0)
        self.assertTrue(small["ok"])
        self.assertFalse(small["requiresCounterThesis"])

        large_missing = validate_pretrade_checklist(1500.0)
        self.assertFalse(large_missing["ok"])
        self.assertIn("counter_thesis", large_missing["missing"])

        hv_missing = validate_pretrade_checklist(500.0, high_vol_mode=True)
        self.assertFalse(hv_missing["ok"])
        self.assertIn("vol_triage_note", hv_missing["missing"])

        both_ok = validate_pretrade_checklist(1500.0, counter_thesis="pool TVL could drain", vol_triage_note="fee/TVR spiking", high_vol_mode=True)
        self.assertTrue(both_ok["ok"])

    def test_api_risk_roadmap_endpoint(self):
        from lp_terminal import web
        web.init_runtime()
        srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            url = f"http://127.0.0.1:{port}/api/risk-roadmap?atr_pct=4&regime=bond_stress&sleeve_usd=10000&stop_loss_pct=20&max_risk_pct=1.5"
            with urllib.request.urlopen(url, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(data["ok"])
            self.assertEqual(data["range"]["regime"], "bond_stress")
            self.assertEqual(data["range"]["recommendedHalfWidthPct"], {"min": 10.5, "max": 21.0})
            self.assertEqual(data["sizing"]["recommendedPositionUsd"], 750.0)
            self.assertEqual(data["sizing"]["stopRecoveryGainPct"], 25.0)
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()

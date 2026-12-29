"""Offline coverage for grouped DLMM claims, including zero-fee slices."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from lp_terminal.adapters.solana import node
from lp_terminal import engines, web
from lp_terminal.core import auto, execution


def empty():
    return dict(ok=True, noop=True, sent=False, signatures=[], received={})


def paid(amount):
    return dict(ok=True, signatures=["fixture"], received={"mint": str(amount)})


class TestClaim(unittest.TestCase):
    def claim(self, ids, responses):
        with patch.object(engines, "ensure_solana", return_value=(object(), {})), \
             patch.object(engines, "practice_mode", return_value=False), \
             patch.object(engines, "_sync_solana_env"), \
             patch.object(node, "trade_wallet", return_value={"ok": True, "pubkey": "mock"}), \
             patch.object(node, "run", side_effect=responses) as run:
            result = engines.execute_solana("claim", {"ids": ids, "pool": "pool"}, "mock", {})
        return result, [call.args[1][-1] for call in run.call_args_list]

    def test_only_third_has_fees(self):
        result, visited = self.claim(["a", "b", "c", "c"], [empty(), empty(), paid(1)])
        self.assertEqual(visited, ["a", "b", "c"])
        self.assertTrue(result["ok"])
        self.assertFalse(result.get("noop"))
        self.assertIn("1/3", result["note"])
        self.assertEqual(result["received"], {"mint": "1"})

    def test_gap_does_not_lose_exact_receipts(self):
        result, _ = self.claim(["a", "b", "c"], [paid(2**60), empty(), paid(1)])
        self.assertEqual(result["received"], {"mint": str(2**60 + 1)})
        self.assertIn("2/3", result["note"])

    def test_empty_then_unsent_is_retryable(self):
        result, visited = self.claim(["a", "b", "c"], [empty(), dict(ok=False, sent=False, retryable=True)])
        self.assertEqual(visited, ["a", "b"])
        self.assertFalse(result["sent"])
        self.assertTrue(result["retryable"])
        self.assertFalse(result.get("requiresAttention"))
        self.assertEqual(result["failedPosition"], "b")

    def test_empty_then_unknown_stops_before_next_slice(self):
        result, visited = self.claim(["a", "b", "c"], [empty(), execution.unknown("claim")])
        self.assertEqual(visited, ["a", "b"])
        self.assertEqual(result["status"], "confirmation_unknown")
        self.assertEqual(result["completedStages"], [])
        self.assertTrue(result["requiresAttention"])

    def test_success_without_receipt_is_not_a_claim(self):
        result, visited = self.claim(["a", "b"], [dict(ok=True, signatures=[])])
        self.assertEqual(visited, ["a"])
        self.assertFalse(result["ok"])
        self.assertTrue(result["requiresAttention"])

    def test_partial_only_counts_real_submissions(self):
        result, _ = self.claim(["a", "b", "c"], [empty(), paid(7), dict(ok=False, sent=False, retryable=True)])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["completedStages"], ["b"])
        self.assertEqual(result["failedPosition"], "c")
        self.assertTrue(result["requiresAttention"])

    def test_all_empty_never_swaps_or_locks_another_claim(self):
        result, _ = self.claim(["a", "b"], [empty(), empty()])
        self.assertTrue(result["noop"])
        self.assertFalse(result["sent"])
        with TemporaryDirectory() as tmp, patch.object(web, "DATA", Path(tmp)), \
             patch.object(web, "init_runtime"), patch.object(web, "practice_mode", return_value=False), \
             patch.object(web, "_dispatch", side_effect=[result, paid(4)]) as dispatch, \
             patch.object(web.notify, "critical") as alert:
            params = {"id": "p", "_convert": True, "token": "mint"}
            self.assertTrue(web.run_trade_action("solana", "claim", params)["noop"])
            dispatch.assert_called_once()
            alert.assert_not_called()
            dispatch.side_effect = [paid(4), {"ok": True}]
            self.assertTrue(web.run_trade_action("solana", "claim", params)["ok"])
            self.assertEqual(dispatch.call_args.args[1], "swap")
            self.assertEqual(dispatch.call_args.args[2]["_raw"], "4")

    def test_stale_fee_estimate_does_not_increment_auto_claim(self):
        with TemporaryDirectory() as tmp:
            store = auto.Store(Path(tmp))
            store.set_rule("a", {"claimMode": "claim", "claimMinUsd": 5}, {}, 1)
            row = {"id": "a", "state": "in", "pnlPct": 1, "feesUsd": 17}
            execute = Mock(return_value={**empty(), "note": "Tidak ada fee."})
            auto.run_once(store, [row], False, 100000, execute, say=lambda _: None)
            execute.assert_called_once()
            rule = store.view()["rules"]["a"]
            self.assertEqual(rule["status"], "armed")
            self.assertEqual(rule["msg"], "Tidak ada fee.")
            self.assertFalse(rule.get("claimCount"))
            self.assertFalse(rule.get("lastClaimAt"))
